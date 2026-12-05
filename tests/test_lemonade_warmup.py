"""Unit tests for talos-k8s/ai/lemonade-warmup.sh.

The script pulls every model in lemonade-models.txt through the Lemonade
server's POST /api/pull. It reads the model list from its own directory, so each
test copies the script next to a model list of its own. `curl` is replaced by a
stub on PATH: it logs each call to $STUB_LOG and answers per URL and model, so
nothing touches the network.
"""
import shutil
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "talos-k8s/ai/lemonade-warmup.sh"

# Fake curl. /api/version fails with $STUB_VERSION_RC. /api/pull fails (exit 22)
# for models in $STUB_FAIL, returns a 200 body carrying an "error" key for models
# in $STUB_ERROR, and otherwise streams two progress lines.
CURL_STUB = r'''
url=""; data=""
while [ $# -gt 0 ]; do
  case "$1" in
    -d) data="$2"; shift ;;
    http*) url="$1" ;;
  esac
  shift
done
echo "$url $data" >> "$STUB_LOG"
case "$url" in
  */api/version) exit "${STUB_VERSION_RC:-0}" ;;
  */api/pull)
    model=$(printf '%s' "$data" | sed 's/.*"model": "\([^"]*\)".*/\1/')
    for m in ${STUB_FAIL:-}; do
      [ "$m" = "$model" ] && { echo "curl: (22) HTTP 500 for $model"; exit 22; }
    done
    for m in ${STUB_ERROR:-}; do
      [ "$m" = "$model" ] && { echo '{"error": "model not found"}'; exit 0; }
    done
    echo '{"status": "downloading"}'
    echo '{"status": "success"}'
    ;;
  *) exit 99 ;;
esac
'''


@pytest.fixture
def warmup(stub_env, tmp_path):
    bindir, env = stub_env
    write_stub(bindir, "curl", CURL_STUB)
    log = tmp_path / "curl.log"
    log.touch()
    env["STUB_LOG"] = str(log)
    work = tmp_path / "work"
    work.mkdir()
    shutil.copy(SCRIPT, work / "lemonade-warmup.sh")

    def run(models, *args, **extra):
        if models is not None:
            (work / "lemonade-models.txt").write_text(models)
        return subprocess.run(["bash", str(work / "lemonade-warmup.sh"), *args],
                              env={**env, **extra}, capture_output=True,
                              text=True, timeout=30)

    return run, log


def pulled(log):
    """Model ids POSTed to /api/pull, in order."""
    out = []
    for line in log.read_text().splitlines():
        if "/api/pull" in line:
            out.append(line.split('"model": "')[1].rstrip('"}'))
    return out


def test_pulls_every_model_and_reports_success(warmup):
    run, log = warmup
    r = run("model-a\nmodel-b\n")
    assert r.returncode == 0, r.stderr
    assert pulled(log) == ["model-a", "model-b"]
    assert "Warmup complete: 2/2 models pulled successfully." in r.stdout


def test_skips_comments_blank_lines_and_trailing_comments(warmup):
    run, log = warmup
    r = run("# header\n\n   \nmodel-a  # inline note\n  model-b  \n# model-c\n")
    assert r.returncode == 0, r.stderr
    assert pulled(log) == ["model-a", "model-b"]
    assert "2/2" in r.stdout


def test_default_base_url_is_the_tailscale_ingress(warmup):
    run, log = warmup
    run("model-a\n")
    urls = {line.split()[0] for line in log.read_text().splitlines()}
    assert urls == {"https://lemonade.manatee-basking.ts.net/api/version",
                    "https://lemonade.manatee-basking.ts.net/api/pull"}


def test_base_url_argument_overrides_default(warmup):
    run, log = warmup
    r = run("model-a\n", "http://10.0.0.5:8000")
    assert r.returncode == 0, r.stderr
    urls = {line.split()[0] for line in log.read_text().splitlines()}
    assert urls == {"http://10.0.0.5:8000/api/version", "http://10.0.0.5:8000/api/pull"}


def test_missing_models_file_fails_before_any_request(warmup):
    run, log = warmup
    r = run(None)
    assert r.returncode == 1
    assert "lemonade-models.txt not found" in r.stderr
    assert log.read_text() == ""


def test_unreachable_server_fails_before_any_pull(warmup):
    run, log = warmup
    r = run("model-a\n", STUB_VERSION_RC="7")
    assert r.returncode == 1
    assert "unreachable at https://lemonade.manatee-basking.ts.net/api/version" in r.stderr
    assert pulled(log) == []


def test_request_failure_is_counted_and_later_models_still_pull(warmup):
    run, log = warmup
    r = run("model-a\nmodel-b\nmodel-c\n", STUB_FAIL="model-b")
    assert r.returncode == 1
    assert pulled(log) == ["model-a", "model-b", "model-c"]
    assert "FAILED: model-b (request error)" in r.stderr
    assert "curl: (22) HTTP 500 for model-b" in r.stderr
    assert "Warmup complete: 2/3 models pulled successfully." in r.stdout
    assert "1 model(s) failed" in r.stderr


def test_error_in_a_200_body_is_counted_as_failure(warmup):
    run, log = warmup
    r = run("model-a\nmodel-b\n", STUB_ERROR="model-a")
    assert r.returncode == 1
    assert pulled(log) == ["model-a", "model-b"]
    assert "FAILED: model-a (server reported error)" in r.stderr
    assert "Warmup complete: 1/2 models pulled successfully." in r.stdout


def test_empty_model_list_succeeds_with_zero_pulls(warmup):
    run, log = warmup
    r = run("# nothing to pull\n")
    assert r.returncode == 0, r.stderr
    assert pulled(log) == []
    assert "Warmup complete: 0/0 models pulled successfully." in r.stdout


def test_shipped_model_list_has_ids_the_script_can_parse():
    """Every non-comment line in the real list is a single token."""
    lines = (REPO / "talos-k8s/ai/lemonade-models.txt").read_text().splitlines()
    ids = [l.split("#")[0].strip() for l in lines]
    ids = [i for i in ids if i]
    assert ids
    assert all(" " not in i and '"' not in i for i in ids)
