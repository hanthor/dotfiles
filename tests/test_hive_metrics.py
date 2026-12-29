"""Unit tests for talos-k8s/hive/ops/scripts/hive-metrics.sh.

The collector mints a GitHub App token through `kubectl exec`, counts PRs and
issues per day with the GitHub search API (`curl`), and publishes the series as
a ConfigMap. `kubectl`, `curl` and `sleep` are stubs on PATH, so nothing touches
a cluster, the network, or the clock. The stubs record their calls under the
bin directory so the tests can assert on what was queried and published.
"""
import datetime
import json
import subprocess
from urllib.parse import parse_qs, urlparse

import pytest

from conftest import REPO, write_stub

METRICS = REPO / "talos-k8s/hive/ops/scripts/hive-metrics.sh"

# Fixed answers keyed on the query shape the script sends.
COUNTS = {"pr_opened": 5, "pr_merged": 3, "issues_opened": 2, "issues_closed": 1}


@pytest.fixture
def env(stub_env):
    bindir, e = stub_env
    e.pop("KUBERNETES_SERVICE_HOST", None)
    e.pop("KUBECONFIG", None)
    for k in ("HIVE_METRICS_DAYS", "HIVE_METRICS_ORG", "HIVE_METRICS_BOT"):
        e.pop(k, None)
    e["HIVE_METRICS_DAYS"] = "2"
    # sleep must not slow the suite; record what the script asked to wait for
    write_stub(bindir, "sleep", f'echo "$1" >> "{bindir}/sleeps"\n')
    write_stub_kubectl(bindir)
    write_stub_curl(bindir)
    return bindir, e


def write_stub_kubectl(bindir, pod="hive-0", token="ghs_testtoken", apply_rc=0,
                       show_output=""):
    """kubectl stub: logs every call and answers the handful the script makes."""
    write_stub(bindir, "kubectl", f"""
echo "KUBECONFIG=${{KUBECONFIG-<unset>}} $*" >> "{bindir}/kubectl.log"
case "$1 $2" in
  "get pods") printf '%s' '{pod}' ;;
  "get secret") printf '12345' | base64 ;;
  "exec "*) printf '%s' '{token}' ;;
  "get configmap") printf '%s' '{show_output}' ;;
  "create configmap")
    for a in "$@"; do
      case "$a" in --from-literal=series.json=*)
        printf '%s' "${{a#--from-literal=series.json=}}" > "{bindir}/series.json" ;;
      esac
    done
    echo "kind: ConfigMap" ;;
  "apply -f") cat > "{bindir}/applied.yaml"; exit {apply_rc} ;;
esac
""")


def write_stub_curl(bindir, body=None):
    """curl stub for the search API: total_count depends on the query shape.

    Every request is appended to curl.log as `<auth header>\\t<url>`. Pass
    `body` to answer every call with a fixed string instead (rate limits, junk).
    """
    if body is not None:
        answer = f"printf '%s' '{body}'"
    else:
        answer = f"""
case "$url" in
  *is%3Amerged*) n={COUNTS['pr_merged']} ;;
  *is%3Aclosed*) n={COUNTS['issues_closed']} ;;
  *type%3Aissue*) n={COUNTS['issues_opened']} ;;
  *) n={COUNTS['pr_opened']} ;;
esac
printf '{{"total_count": %s}}' "$n"
"""
    write_stub(bindir, "curl", f"""
auth=""; url=""
while [ $# -gt 0 ]; do
  case "$1" in
    -H) case "$2" in Authorization:*) auth="$2" ;; esac; shift ;;
    --max-time) shift ;;
    -*) ;;
    *) url="$1" ;;
  esac
  shift
done
printf '%s\\t%s\\n' "$auth" "$url" >> "{bindir}/curl.log"
{answer}
""")


def run(env_pair, *args, **extra):
    _, e = env_pair
    e = {**e, **extra}
    return subprocess.run(["bash", str(METRICS), *args], capture_output=True,
                          text=True, timeout=60, env=e)


def queries(bindir):
    """(auth header, decoded `q` search string) for every curl call."""
    out = []
    for line in (bindir / "curl.log").read_text().splitlines():
        auth, url = line.split("\t")
        out.append((auth, parse_qs(urlparse(url).query)["q"][0]))
    return out


def utc_day(offset):
    now = datetime.datetime.now(datetime.timezone.utc)
    return (now - datetime.timedelta(days=offset)).strftime("%Y-%m-%d")


# ── argument handling and `show` ──────────────────────────────────────────

def test_unknown_action_is_usage_error(env):
    r = run(env, "bogus")
    assert r.returncode == 2
    assert "usage:" in r.stderr
    assert not (env[0] / "kubectl.log").exists()


def test_show_pretty_prints_published_series(env):
    bindir, _ = env
    write_stub_kubectl(bindir, show_output='{"series.json":"x"}')
    r = run(env, "show")
    assert r.returncode == 0
    assert json.loads(r.stdout) == {"series.json": "x"}
    assert not (bindir / "curl.log").exists()


def test_show_reports_unpublished_when_output_is_not_json(env):
    bindir, _ = env
    write_stub_kubectl(bindir, show_output="Error from server (NotFound)")
    r = run(env, "show")
    assert r.returncode == 0
    assert "not published yet" in r.stdout


# ── preconditions ─────────────────────────────────────────────────────────

def test_no_hive_pod_fails_before_querying_github(env):
    bindir, _ = env
    write_stub_kubectl(bindir, pod="")
    r = run(env, "collect")
    assert r.returncode == 1
    assert "no hive pod found" in r.stderr
    assert not (bindir / "curl.log").exists()


def test_token_mint_failure_fails_before_querying_github(env):
    bindir, _ = env
    write_stub_kubectl(bindir, token="")
    r = run(env, "collect")
    assert r.returncode == 1
    assert "could not mint a GitHub App installation token" in r.stderr
    assert not (bindir / "curl.log").exists()


# ── kubeconfig selection ──────────────────────────────────────────────────

def test_workstation_run_defaults_kubeconfig(env):
    bindir, e = env
    run(env, "collect")
    first = (bindir / "kubectl.log").read_text().splitlines()[0]
    assert first.startswith(f"KUBECONFIG={e['HOME']}/.kube/config-aws-migration ")


def test_workstation_run_keeps_caller_kubeconfig(env):
    bindir, _ = env
    run(env, "collect", KUBECONFIG="/custom/kubeconfig")
    first = (bindir / "kubectl.log").read_text().splitlines()[0]
    assert first.startswith("KUBECONFIG=/custom/kubeconfig ")


def test_in_cluster_run_unsets_kubeconfig(env):
    bindir, _ = env
    # a KUBECONFIG leaking into the pod must not survive: kubectl has to fall
    # back to the in-cluster service account
    run(env, "collect", KUBERNETES_SERVICE_HOST="10.0.0.1", KUBECONFIG="/stale/path")
    lines = [ln for ln in (bindir / "kubectl.log").read_text().splitlines()
             if ln.startswith("KUBECONFIG=")]  # exec's script body spans lines
    assert lines
    for line in lines:
        assert line.startswith("KUBECONFIG=<unset> ")


# ── collect: queries ──────────────────────────────────────────────────────

def test_collect_issues_four_queries_per_day_with_bearer_token(env):
    bindir, _ = env
    r = run(env, "collect")
    assert r.returncode == 0, r.stderr
    qs = queries(bindir)
    assert len(qs) == 8  # 2 days x (PRs opened/merged, issues opened/closed)
    assert {auth for auth, _ in qs} == {"Authorization: Bearer ghs_testtoken"}
    today, yesterday = utc_day(0), utc_day(1)
    for day in (yesterday, today):
        day_qs = [q for _, q in qs if q.endswith(day)]
        assert sorted(day_qs) == sorted([
            f"org:tuna-os author:app/hanthor-hive-agent type:pr created:{day}",
            f"org:tuna-os author:app/hanthor-hive-agent type:pr is:merged merged:{day}",
            f"org:tuna-os author:app/hanthor-hive-agent type:issue created:{day}",
            f"org:tuna-os author:app/hanthor-hive-agent type:issue is:closed closed:{day}",
        ])


def test_collect_honours_org_and_bot_overrides(env):
    bindir, _ = env
    r = run(env, "collect", HIVE_METRICS_DAYS="1",
            HIVE_METRICS_ORG="acme", HIVE_METRICS_BOT="app/other-bot")
    assert r.returncode == 0, r.stderr
    assert {q.split(" type:")[0] for _, q in queries(bindir)} == {
        "org:acme author:app/other-bot"}
    assert json.loads((bindir / "series.json").read_text())["org"] == "acme"


# ── collect: published payload ────────────────────────────────────────────

def test_collect_publishes_series_oldest_day_first(env):
    bindir, _ = env
    r = run(env, "collect")
    assert r.returncode == 0, r.stderr
    payload = json.loads((bindir / "series.json").read_text())
    assert payload["days"] == [utc_day(1), utc_day(0)]
    assert payload["pr_opened"] == [COUNTS["pr_opened"]] * 2
    assert payload["pr_merged"] == [COUNTS["pr_merged"]] * 2
    assert payload["issues_opened"] == [COUNTS["issues_opened"]] * 2
    assert payload["issues_closed"] == [COUNTS["issues_closed"]] * 2
    assert payload["org"] == "tuna-os"
    datetime.datetime.strptime(payload["updated_at"], "%Y-%m-%dT%H:%M:%SZ")


def test_collect_applies_configmap_into_hive_namespace(env):
    bindir, _ = env
    run(env, "collect")
    log = (bindir / "kubectl.log").read_text()
    assert "create configmap hive-activity-series -n hive" in log
    assert "--dry-run=client -o yaml" in log
    assert (bindir / "applied.yaml").read_text().strip() == "kind: ConfigMap"


def test_collect_summary_totals_each_series(env):
    r = run(env, "collect")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "published 2 days for tuna-os",
        f"  PRs opened    {COUNTS['pr_opened'] * 2}",
        f"  PRs merged    {COUNTS['pr_merged'] * 2}",
        f"  Issues opened {COUNTS['issues_opened'] * 2}",
        f"  Issues closed {COUNTS['issues_closed'] * 2}",
    ]


def test_collect_paces_requests_nine_seconds_per_day(env):
    bindir, _ = env
    run(env, "collect")
    assert (bindir / "sleeps").read_text().split() == ["9", "9"]


# ── collect: failure handling (never publish invented zeros) ──────────────

def test_rate_limited_query_is_retried_not_counted_as_zero(env):
    bindir, _ = env
    write_stub(bindir, "curl", f"""
printf 'x\\t%s\\n' "${{@: -1}}" >> "{bindir}/curl.log"
n=$(wc -l < "{bindir}/curl.log")
if [ "$n" -eq 1 ]; then
  printf '{{"message": "You have exceeded a secondary rate limit"}}'
else
  printf '{{"total_count": 4}}'
fi
""")
    r = run(env, "collect", HIVE_METRICS_DAYS="1")
    assert r.returncode == 0, r.stderr
    payload = json.loads((bindir / "series.json").read_text())
    assert payload["pr_opened"] == [4]  # the retry answered, not a zero
    # first wait is the 25s rate-limit back-off, then the per-day pacing sleep
    assert (bindir / "sleeps").read_text().split() == ["25", "9"]


def test_other_failures_back_off_five_seconds(env):
    bindir, _ = env
    write_stub_curl(bindir, body="<html>502 Bad Gateway</html>")
    r = run(env, "collect", HIVE_METRICS_DAYS="1")
    assert r.returncode == 1
    assert (bindir / "sleeps").read_text().split() == ["5"] * 4
    assert len(queries_raw(bindir)) == 4  # retry budget is four attempts


def queries_raw(bindir):
    return (bindir / "curl.log").read_text().splitlines()


@pytest.mark.parametrize("body", [
    '{"total_count": "many"}',      # non-numeric
    '{"total_count": null}',        # null is "unknown", not zero
    '{"items": []}',                # field missing
    '',                             # empty response
])
def test_unanswerable_query_aborts_without_publishing(env, body):
    bindir, _ = env
    write_stub_curl(bindir, body=body)
    r = run(env, "collect", HIVE_METRICS_DAYS="1")
    assert r.returncode == 1
    assert "ERROR: search failed for created:" in r.stderr
    assert "(type:pr)" in r.stderr
    assert not (bindir / "series.json").exists()
    assert not (bindir / "applied.yaml").exists()


def test_failure_on_a_later_query_still_publishes_nothing(env):
    bindir, _ = env
    # first two answers fine, then the search API dies: no partial series
    write_stub(bindir, "curl", f"""
echo x >> "{bindir}/count"
if [ "$(wc -l < "{bindir}/count")" -le 2 ]; then
  printf '{{"total_count": 7}}'
else
  printf '{{"message": "Server Error"}}'
fi
""")
    r = run(env, "collect", HIVE_METRICS_DAYS="1")
    assert r.returncode == 1
    assert "ERROR: search failed" in r.stderr
    assert not (bindir / "series.json").exists()


def test_publish_failure_is_reported(env):
    bindir, _ = env
    write_stub_kubectl(bindir, apply_rc=1)
    r = run(env, "collect", HIVE_METRICS_DAYS="1")
    assert r.returncode == 1
    assert "could not publish hive-activity-series" in r.stderr
    assert "published" not in r.stdout
