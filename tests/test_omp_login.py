"""Unit tests for scripts/omp-login.sh.

The script logs omp into each OAuth provider whose token is missing, then
reports whether the API-key items resolve in Bitwarden. It finds bw-unlock.sh
next to itself, so each test copies the script beside a stub bw-unlock.sh.
`omp` and `bw` are PATH stubs; every call is logged to $STUB_LOG.
"""
import shutil
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "scripts/omp-login.sh"

# omp: `token <p>` succeeds unless <p> is in $STUB_MISSING; `login <p>` fails if
# <p> is in $STUB_LOGIN_FAIL.
OMP_STUB = r'''
echo "omp $*" >> "$STUB_LOG"
case "$1" in
  token) for p in ${STUB_MISSING:-}; do [ "$p" = "$2" ] && exit 1; done; exit 0 ;;
  login) for p in ${STUB_LOGIN_FAIL:-}; do [ "$p" = "$2" ] && exit 1; done; exit 0 ;;
esac
'''

# bw: `get item <name>` succeeds unless <name> is in $STUB_NO_ITEM; the session
# it was given is recorded.
BW_STUB = r'''
echo "bw $* BW_SESSION=${BW_SESSION:-}" >> "$STUB_LOG"
for i in ${STUB_NO_ITEM:-}; do [ "$i" = "$3" ] && exit 1; done
exit 0
'''


@pytest.fixture
def login(stub_env, tmp_path):
    bindir, env = stub_env
    log = tmp_path / "calls.log"
    log.touch()
    env["STUB_LOG"] = str(log)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copy(SCRIPT, scripts / "omp-login.sh")
    write_stub(scripts, "bw-unlock.sh", 'echo "sess-123"')

    def run(omp=True, bw=True, **extra):
        if omp:
            write_stub(bindir, "omp", OMP_STUB)
        if bw:
            write_stub(bindir, "bw", BW_STUB)
        return subprocess.run(["bash", str(scripts / "omp-login.sh")],
                              env={**env, **extra}, capture_output=True,
                              text=True, timeout=30)

    return run, log, scripts


def test_exits_2_when_omp_is_not_installed(login, tmp_path):
    run, log, _ = login
    # PATH holds only the stub dir plus system dirs; make sure no real omp leaks in.
    r = run(omp=False, PATH=f"{tmp_path / 'bin'}:/usr/bin:/bin")
    assert r.returncode == 2
    assert "omp not installed" in r.stderr
    assert log.read_text() == ""


def test_logged_in_providers_are_reported_and_not_re_logged(login):
    run, log, _ = login
    r = run()
    assert r.returncode == 0, r.stderr
    for p in ("anthropic", "openai-codex", "google-antigravity"):
        assert f"✓ {p} (logged in)" in r.stdout
    assert "omp login" not in log.read_text()


def test_only_missing_providers_trigger_a_login(login):
    run, log, _ = login
    r = run(STUB_MISSING="openai-codex")
    assert r.returncode == 0, r.stderr
    assert "→ openai-codex: logging in" in r.stdout
    calls = log.read_text()
    assert "omp login openai-codex" in calls
    assert "omp login anthropic" not in calls
    assert "omp login google-antigravity" not in calls


def test_failed_login_is_reported_and_the_run_continues(login):
    run, log, _ = login
    r = run(STUB_MISSING="anthropic", STUB_LOGIN_FAIL="anthropic")
    assert r.returncode == 0
    assert "✗ anthropic login failed" in r.stdout
    assert "✓ google-antigravity (logged in)" in r.stdout
    assert "bw get item deepseek-api-key" in log.read_text()


def test_api_key_items_are_looked_up_with_the_unlocked_session(login):
    run, log, _ = login
    r = run()
    for item in ("deepseek-api-key", "tavily-api-key", "meta-api-key"):
        assert f"✓ {item} (in Bitwarden; exported by shell-ai unit)" in r.stdout
        assert f"bw get item {item} BW_SESSION=sess-123" in log.read_text()


def test_missing_bitwarden_item_is_a_warning_not_an_error(login):
    run, _, _ = login
    r = run(STUB_NO_ITEM="tavily-api-key")
    assert r.returncode == 0
    assert "⚠ tavily-api-key not found in Bitwarden" in r.stdout
    assert "✓ deepseek-api-key" in r.stdout
    assert "✓ meta-api-key" in r.stdout


def test_locked_bitwarden_skips_api_key_providers(login):
    run, log, scripts = login
    write_stub(scripts, "bw-unlock.sh", "exit 1")
    r = run()
    assert r.returncode == 0
    assert "Bitwarden locked" in r.stdout
    assert "bw get item" not in log.read_text()
