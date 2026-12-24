"""Tests for the empty-result guards in talos-k8s/hive/ops/scripts/hive-repo-sync.sh.

`kubectl` is a stub on PATH, so no cluster is contacted. It serves one hive pod,
its secrets, its config (or an unreadable one), the App's repo list, and a
classifier CLI that never names a fleet.
"""
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "talos-k8s/hive/ops/scripts/hive-repo-sync.sh"

KUBECTL = r"""
echo "$*" >> "{calls}"
case "$*" in
  "get pods "*) echo hive-0 ;;
  "get secret "*) printf token | base64 ;;
  *"/api/config") printf '%s' '{config}' ;;
  *"/installation/repositories"*) printf 'known\nbrand-new\n' ;;
  *"hive-supervisor"*) echo "no idea" ;;
  *) echo '{{}}' ;;
esac
"""


@pytest.fixture
def sync(stub_env, tmp_path):
    bindir, env = stub_env
    calls = tmp_path / "calls.log"

    def run(action, config):
        write_stub(bindir, "kubectl", KUBECTL.format(calls=calls, config=config))
        result = subprocess.run(["bash", str(SCRIPT), action], env=env,
                                capture_output=True, text=True, timeout=60)
        return result, calls.read_text()

    return run


@pytest.mark.parametrize("action", ["plan", "apply"])
def test_no_readable_hive_config_is_an_error(sync, action):
    result, calls = sync(action, "not json")
    assert "ERROR: no reachable hives" in result.stderr
    assert "unbound variable" not in result.stderr
    assert result.returncode == 1
    assert "/installation/repositories" not in calls


@pytest.mark.parametrize("action", ["plan", "apply"])
def test_nothing_routable_exits_cleanly(sync, action):
    result, calls = sync(action, '{"repos":["known"]}')
    assert "unbound variable" not in result.stderr
    assert "? brand-new" in result.stdout
    assert result.stdout.endswith("nothing routable\n")
    assert result.returncode == 0
    assert "/api/config/governor/repos" not in calls
