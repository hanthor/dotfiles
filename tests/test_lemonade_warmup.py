"""talos-k8s/ai/lemonade-warmup.sh: model-list parsing, reachability guard and
pull failure accounting, driven with a stubbed curl (no network)."""
import shutil
import subprocess

from conftest import REPO, write_stub

SCRIPT = REPO / "talos-k8s/ai/lemonade-warmup.sh"

# Records every call; the pull body decides the outcome by model name.
CURL = r'''
echo "$*" >> "$CURL_LOG"
case "$*" in
  */api/version) exit "${VERSION_RC:-0}" ;;
esac
data="${@: -1}"
case "$data" in
  *netfail*) echo "curl: (22) HTTP 500"; exit 22 ;;
  *badmodel*) echo '{"error":"model not found"}'; exit 0 ;;
esac
echo '{"status":"success"}'
'''


def run(stub_env, tmp_path, models, *args, version_rc=0):
    """Run a copy of the script next to a models file made from `models`."""
    bindir, env = stub_env
    write_stub(bindir, "curl", CURL)
    work = tmp_path / "ai"
    work.mkdir()
    script = work / SCRIPT.name
    shutil.copy(SCRIPT, script)
    if models is not None:
        (work / "lemonade-models.txt").write_text(models)
    env = dict(env, CURL_LOG=str(tmp_path / "curl.log"),
               VERSION_RC=str(version_rc))
    r = subprocess.run(["bash", str(script), *args], env=env,
                       capture_output=True, text=True, timeout=30)
    log = tmp_path / "curl.log"
    calls = log.read_text().splitlines() if log.exists() else []
    return r, calls


def pulls(calls):
    return [c for c in calls if "/api/pull" in c]


def test_missing_models_file_fails_before_any_request(stub_env, tmp_path):
    r, calls = run(stub_env, tmp_path, None)
    assert r.returncode == 1
    assert "lemonade-models.txt not found" in r.stderr
    assert calls == []


def test_unreachable_server_fails_without_pulling(stub_env, tmp_path):
    r, calls = run(stub_env, tmp_path, "model-a\n", version_rc=7)
    assert r.returncode == 1
    assert "unreachable at https://lemonade.manatee-basking.ts.net/api/version" in r.stderr
    assert pulls(calls) == []


def test_pulls_each_model_skipping_comments_and_blanks(stub_env, tmp_path):
    models = "# header\n\n  model-a  \nmodel-b # trailing note\n   \n# model-c\n"
    r, calls = run(stub_env, tmp_path, models, "http://lemonade.lan:8000")
    assert r.returncode == 0
    p = pulls(calls)
    assert len(p) == 2
    assert all("http://lemonade.lan:8000/api/pull" in c for c in p)
    assert '{"model": "model-a"}' in p[0]
    assert '{"model": "model-b"}' in p[1]
    assert "model-c" not in "".join(calls)
    assert "Warmup complete: 2/2 models pulled successfully." in r.stdout


def test_default_base_url_is_tailscale_ingress(stub_env, tmp_path):
    r, calls = run(stub_env, tmp_path, "model-a\n")
    assert r.returncode == 0
    assert calls[0].endswith("https://lemonade.manatee-basking.ts.net/api/version")
    assert "https://lemonade.manatee-basking.ts.net/api/pull" in calls[1]


def test_empty_model_list_succeeds_with_zero_total(stub_env, tmp_path):
    r, calls = run(stub_env, tmp_path, "# nothing yet\n")
    assert r.returncode == 0
    assert pulls(calls) == []
    assert "Warmup complete: 0/0 models pulled successfully." in r.stdout


def test_request_error_is_counted_and_later_models_still_pulled(stub_env, tmp_path):
    r, calls = run(stub_env, tmp_path, "netfail-1\nmodel-ok\n")
    assert r.returncode == 1
    assert len(pulls(calls)) == 2
    assert "FAILED: netfail-1 (request error)" in r.stderr
    assert "Warmup complete: 1/2 models pulled successfully." in r.stdout
    assert "1 model(s) failed" in r.stderr


def test_error_in_200_body_is_counted_as_failure(stub_env, tmp_path):
    r, _ = run(stub_env, tmp_path, "badmodel-1\nmodel-ok\n")
    assert r.returncode == 1
    assert "FAILED: badmodel-1 (server reported error)" in r.stderr
    assert "FAILED: model-ok" not in r.stderr
    assert "Warmup complete: 1/2 models pulled successfully." in r.stdout
