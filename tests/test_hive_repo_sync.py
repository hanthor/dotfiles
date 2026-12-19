"""Unit tests for talos-k8s/hive/ops/scripts/hive-repo-sync.sh.

The script discovers repos the hive GitHub App can see, drops the ones a hive
already manages, asks an AI CLI inside the pod which hive each new repo belongs
to, and (on `apply`) PUTs the merged repo list back. Everything it does goes
through `kubectl`, so a single `kubectl` stub on PATH stands in for the cluster.
It answers from files in STUB_DIR, so each test sets up exactly the state it
needs and nothing touches a cluster, the network or GitHub:

  pod_<ns>, token_<ns>      `get pods` / dashboard-token `get secret`
  config_<ns>.json          GET /api/config inside that hive's pod
  org_repos                 repos the App installation can see (one per line)
  meta_<repo>.json          GitHub metadata the classifier prompt is built from
  agy_<repo>, claude_<repo> what each classifier CLI prints for a repo
  put_response              body of the PUT reply (default {"status":"updated"})

The stub records the PUT body to put_<ns>.json, every classifier call to
attempts.log, and the classifier prompt to prompts.log.
"""
import json
import subprocess

import pytest

from conftest import REPO, write_stub

SYNC = REPO / "talos-k8s/hive/ops/scripts/hive-repo-sync.sh"

KUBECTL = r"""
D="$STUB_DIR"
echo "$*" >> "$D/kubectl.log"
case "$1" in
  get)
    ns="$4"
    case "$2" in
      pods) [ -f "$D/pod_$ns" ] && cat "$D/pod_$ns" ;;
      secret)
        case "$*" in
          *HIVE_DASHBOARD_TOKEN*) [ -f "$D/token_$ns" ] && base64 -w0 "$D/token_$ns" ;;
          *GH_APP_ID*) printf 1 | base64 ;;
          *) printf 2 | base64 ;;
        esac ;;
    esac ;;
  exec)
    ns="$3"
    shift 5
    case "$1" in
      curl)
        method=GET; body=""; url=""
        while [ $# -gt 0 ]; do
          case "$1" in
            -X) method="$2"; shift ;;
            -d) body="$2"; shift ;;
            http*) url="$1" ;;
          esac
          shift
        done
        case "$method $url" in
          "PUT "*/api/config/governor/repos)
            printf '%s' "$body" > "$D/put_$ns.json"
            if [ -f "$D/put_response" ]; then cat "$D/put_response"
            else echo '{"status":"updated"}'; fi ;;
          "GET "*/api/config)
            if [ -f "$D/config_$ns.json" ]; then cat "$D/config_$ns.json"
            else echo "curl: (7) connection refused"; fi ;;
        esac ;;
      sh)
        script="$3"
        case "$script" in
          *installation/repositories*) [ -f "$D/org_repos" ] && cat "$D/org_repos" ;;
          *api.github.com/repos/*)
            repo=$(printf '%s' "$script" | sed -E 's#.*/repos/[^/]+/##')
            cat "$D/meta_$repo.json" 2>/dev/null ;;
        esac ;;
      su)
        cmd="${@: -1}"
        repo=$(printf '%s' "$cmd" | sed -E 's/.*Repository:[\\ ]+([A-Za-z0-9._-]+).*/\1/')
        case "$cmd" in
          *"agy --print"*) who=agy ;;
          *"claude -p"*) who=claude ;;
          *) who=other ;;
        esac
        echo "$who $repo" >> "$D/attempts.log"
        printf '%s\n' "$cmd" >> "$D/prompts.log"
        [ -f "$D/${who}_$repo" ] && cat "$D/${who}_$repo" ;;
    esac ;;
esac
"""


GUARD_BUG = pytest.mark.xfail(
    strict=True,
    reason="hanthor/dotfiles#446: empty `declare -A` arrays are 'unbound' under "
           "set -u on bash 5.2, so this guard never fires. Delete this marker "
           "in the PR that fixes the script.")


class Fleet:
    """Builds the STUB_DIR state and runs the script against it."""

    def __init__(self, tmp_path, stub_env):
        self.bindir, self.env = stub_env
        self.dir = tmp_path / "stub"
        self.dir.mkdir()
        write_stub(self.bindir, "kubectl", KUBECTL)
        self.env["STUB_DIR"] = str(self.dir)
        for var in ("KUBERNETES_SERVICE_HOST", "HIVE_REPO_SYNC_EXCLUDE",
                    "HIVE_REPO_SYNC_ORG", "HIVE_ROUTER_HIVES"):
            self.env.pop(var, None)

    def hive(self, ns, repos, pod=None, token="tok", config=True):
        if pod is not False:
            (self.dir / f"pod_{ns}").write_text(pod or f"{ns}-0")
        if token:
            (self.dir / f"token_{ns}").write_text(token)
        if config:
            (self.dir / f"config_{ns}.json").write_text(json.dumps({"repos": repos}))

    def org(self, repos):
        (self.dir / "org_repos").write_text("\n".join(repos) + "\n")

    def meta(self, repo, **fields):
        (self.dir / f"meta_{repo}.json").write_text(json.dumps(fields))

    def answer(self, who, repo, text):
        (self.dir / f"{who}_{repo}").write_text(text)

    def put_reply(self, text):
        (self.dir / "put_response").write_text(text)

    def run(self, *args, **extra):
        return subprocess.run(["bash", str(SYNC), *args], capture_output=True,
                              text=True, timeout=60, env={**self.env, **extra})

    def put(self, ns):
        p = self.dir / f"put_{ns}.json"
        return json.loads(p.read_text()) if p.exists() else None

    def attempts(self):
        p = self.dir / "attempts.log"
        return p.read_text().splitlines() if p.exists() else []

    def prompts(self):
        p = self.dir / "prompts.log"
        return p.read_text() if p.exists() else ""


@pytest.fixture
def fleet(tmp_path, stub_env):
    f = Fleet(tmp_path, stub_env)
    # `hive` is the tunaos hive's namespace, `hive-reef` the reef hive's.
    f.hive("hive", ["tunaos", "bootc"])
    f.hive("hive-reef", ["gnome-app"])
    f.org(["tunaos", "bootc", "gnome-app"])
    return f


# ── argument handling and hard failures ───────────────────────────────────

def test_unknown_action_is_usage_error(fleet):
    r = fleet.run("bogus")
    assert r.returncode == 2
    assert "usage:" in r.stderr
    # It must reject before touching the cluster.
    assert not (fleet.dir / "kubectl.log").exists()


def test_no_hive_pod_is_an_error(tmp_path, stub_env):
    f = Fleet(tmp_path, stub_env)  # no pod_hive file: `get pods` prints nothing
    r = f.run("plan")
    assert r.returncode == 1
    assert "no hive pod found" in r.stderr


def test_missing_dashboard_token_is_an_error(fleet):
    (fleet.dir / "token_hive").unlink()
    r = fleet.run("plan")
    assert r.returncode == 1
    assert "no HIVE_DASHBOARD_TOKEN in hive/hive-secrets" in r.stderr


@GUARD_BUG
def test_no_reachable_hives_is_an_error(fleet):
    (fleet.dir / "config_hive.json").unlink()
    (fleet.dir / "config_hive-reef.json").unlink()
    r = fleet.run("plan")
    assert r.returncode == 1
    assert "could not read config for 'tunaos'" in r.stderr
    assert "no reachable hives" in r.stderr


def test_unlistable_installation_repos_is_an_error(fleet):
    (fleet.dir / "org_repos").unlink()
    r = fleet.run("plan")
    assert r.returncode == 1
    assert "could not list installation repos" in r.stderr


# ── what counts as a new repo ─────────────────────────────────────────────

def test_nothing_new_when_every_org_repo_is_managed(fleet):
    r = fleet.run("apply")
    assert r.returncode == 0
    assert "tunaos   2 repos" in r.stdout
    assert "reef     1 repos" in r.stdout
    assert "no new repos" in r.stdout
    assert fleet.attempts() == []
    assert fleet.put("hive") is None and fleet.put("hive-reef") is None


def test_repo_name_comparison_ignores_case(fleet):
    # GitHub says "tunaOS"; hive stores "tunaos". Not a new repo.
    fleet.org(["tunaOS", "BootC", "gnome-app"])
    r = fleet.run("plan")
    assert "no new repos" in r.stdout


def test_repo_managed_by_the_other_hive_is_not_new(fleet):
    fleet.org(["gnome-app", "tunaos"])
    r = fleet.run("plan")
    assert "no new repos" in r.stdout


def test_excluded_repo_is_never_added(fleet):
    fleet.org(["tunaos", "bootc", "gnome-app", "sandbox", "scratch"])
    r = fleet.run("plan", HIVE_REPO_SYNC_EXCLUDE="sandbox,scratch")
    assert "no new repos" in r.stdout
    assert fleet.attempts() == []


def test_exclude_matches_whole_names_only(fleet):
    fleet.org(["tunaos", "bootc", "gnome-app", "sandbox-tools"])
    fleet.answer("agy", "sandbox-tools", "tunaos")
    r = fleet.run("plan", HIVE_REPO_SYNC_EXCLUDE="sandbox")
    assert "+ sandbox-tools" in r.stdout


# ── plan ──────────────────────────────────────────────────────────────────

def test_plan_routes_new_repo_without_writing(fleet):
    fleet.org(["tunaos", "bootc", "gnome-app", "new-app"])
    fleet.meta("new-app", description="A GTK editor", language="Rust",
               topics=["gtk", "libadwaita"])
    fleet.answer("agy", "new-app", "reef\n")
    r = fleet.run("plan")
    assert r.returncode == 0
    assert "new repo(s):" in r.stdout
    assert "+ new-app" in r.stdout and "-> reef" in r.stdout
    assert "run '" in r.stdout and "apply' to add them" in r.stdout
    assert fleet.put("hive-reef") is None and fleet.put("hive") is None


def test_classifier_prompt_carries_repo_metadata_and_every_charter(fleet):
    fleet.org(["tunaos", "bootc", "gnome-app", "new-app"])
    fleet.meta("new-app", description="A GTK editor", language="Rust",
               topics=["gtk", "libadwaita"])
    fleet.answer("agy", "new-app", "reef")
    fleet.run("plan")
    prompt = fleet.prompts()
    assert "new-app" in prompt
    assert "Rust" in prompt and "A GTK editor" in prompt and "gtk, libadwaita" in prompt
    assert "- tunaos:" in prompt and "- reef:" in prompt
    assert "bootable container images" in prompt
    assert "end-user applications" in prompt


def test_chatty_answer_still_routes_and_is_case_folded(fleet):
    fleet.org(["tunaos", "bootc", "gnome-app", "new-app"])
    fleet.answer("agy", "new-app", "I think the Reef fleet is the right home.")
    r = fleet.run("plan")
    assert "-> reef" in r.stdout


@GUARD_BUG
def test_answer_naming_no_hive_leaves_repo_unassigned(fleet):
    fleet.org(["tunaos", "bootc", "gnome-app", "odd-repo"])
    fleet.answer("agy", "odd-repo", "no idea")
    fleet.answer("claude", "odd-repo", "no idea")
    r = fleet.run("apply")
    assert r.returncode == 0
    assert "? odd-repo" in r.stdout and "could not classify" in r.stdout
    assert "nothing routable" in r.stdout
    assert fleet.put("hive") is None and fleet.put("hive-reef") is None


def test_quota_refusal_falls_through_to_next_backend(fleet):
    fleet.org(["tunaos", "bootc", "gnome-app", "new-os-tool"])
    fleet.answer("agy", "new-os-tool", "Individual quota reached for this account")
    fleet.answer("claude", "new-os-tool", "tunaos")
    r = fleet.run("plan")
    assert fleet.attempts() == ["agy new-os-tool", "claude new-os-tool"]
    assert "+ new-os-tool" in r.stdout and "-> tunaos" in r.stdout


@pytest.mark.parametrize("refusal", ["usage limit hit", "Please run /login", "Not logged in"])
def test_auth_and_limit_refusals_are_not_answers(fleet, refusal):
    fleet.org(["tunaos", "bootc", "gnome-app", "new-app"])
    fleet.answer("agy", "new-app", refusal)
    fleet.answer("claude", "new-app", "reef")
    r = fleet.run("plan")
    assert fleet.attempts() == ["agy new-app", "claude new-app"]
    assert "-> reef" in r.stdout


def test_empty_answer_falls_through_to_next_backend(fleet):
    fleet.org(["tunaos", "bootc", "gnome-app", "new-app"])
    # agy prints nothing at all (no answer file); claude answers.
    fleet.answer("claude", "new-app", "reef")
    r = fleet.run("plan")
    assert fleet.attempts() == ["agy new-app", "claude new-app"]
    assert "-> reef" in r.stdout


def test_first_backend_answer_stops_the_search(fleet):
    fleet.org(["tunaos", "bootc", "gnome-app", "new-app"])
    fleet.answer("agy", "new-app", "reef")
    fleet.answer("claude", "new-app", "tunaos")
    r = fleet.run("plan")
    assert fleet.attempts() == ["agy new-app"]
    assert "-> reef" in r.stdout


# ── apply ─────────────────────────────────────────────────────────────────

def test_apply_puts_current_repos_plus_new_ones(fleet):
    fleet.org(["tunaos", "bootc", "gnome-app", "new-app"])
    fleet.answer("agy", "new-app", "reef")
    r = fleet.run("apply")
    assert r.returncode == 0
    assert "reef     added 1 repo(s)" in r.stdout
    assert fleet.put("hive-reef") == {"repos": ["gnome-app", "new-app"]}
    # The hive that gained nothing is not rewritten.
    assert fleet.put("hive") is None


def test_apply_writes_each_hive_its_own_repos(fleet):
    fleet.org(["tunaos", "bootc", "gnome-app", "os-tool", "app-a", "app-b"])
    fleet.answer("agy", "os-tool", "tunaos")
    fleet.answer("agy", "app-a", "reef")
    fleet.answer("agy", "app-b", "reef")
    r = fleet.run("apply")
    assert "tunaos   added 1 repo(s)" in r.stdout
    assert "reef     added 2 repo(s)" in r.stdout
    assert fleet.put("hive") == {"repos": ["tunaos", "bootc", "os-tool"]}
    assert sorted(fleet.put("hive-reef")["repos"]) == ["app-a", "app-b", "gnome-app"]
    # A new repo goes to exactly one hive, never both.
    assert "os-tool" not in fleet.put("hive-reef")["repos"]


def test_apply_reports_a_failed_update(fleet):
    fleet.org(["tunaos", "bootc", "gnome-app", "new-app"])
    fleet.answer("agy", "new-app", "reef")
    fleet.put_reply('{"error":"forbidden"}')
    r = fleet.run("apply")
    assert "update failed" in r.stderr and "forbidden" in r.stderr
    assert "added" not in r.stdout


def test_apply_skips_a_hive_without_a_dashboard_token(fleet):
    # reef has no token: its repos are still counted (so they are not
    # re-discovered as new) but it cannot be written to.
    (fleet.dir / "token_hive-reef").unlink()
    fleet.org(["tunaos", "bootc", "gnome-app", "new-app"])
    fleet.answer("agy", "new-app", "reef")
    r = fleet.run("apply")
    assert "reef     1 repos" in r.stdout
    assert "read-only: no dashboard token for 'reef'" in r.stderr
    assert "cannot write" in r.stderr
    assert fleet.put("hive-reef") is None


def test_unreadable_hive_is_skipped_with_a_warning(fleet):
    (fleet.dir / "pod_hive-reef").unlink()
    fleet.org(["tunaos", "bootc"])
    r = fleet.run("plan")
    assert r.returncode == 0
    assert "no pod for hive 'reef'" in r.stderr
    assert "tunaos   2 repos" in r.stdout
    assert "no new repos" in r.stdout


def test_unreadable_hive_config_is_skipped_with_a_warning(fleet):
    (fleet.dir / "config_hive-reef.json").unlink()
    fleet.org(["tunaos", "bootc"])
    r = fleet.run("plan")
    assert "could not read config for 'reef'" in r.stderr
    assert "no new repos" in r.stdout
