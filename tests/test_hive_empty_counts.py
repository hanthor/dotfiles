"""An empty collection must count as 0 in the hive ops scripts (issue #451).

`grep -c` prints 0 *and* exits 1 when nothing matches, so `|| echo 0` made the
count "0\\n0" and hive-inventory.sh's empty guard never tripped. `kubectl` and
`curl` are stubs on PATH and all state lives in tmp_path, so no cluster is touched.
"""
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPTS = REPO / "talos-k8s/hive/ops/scripts"
GOOD_CACHE = "# generated earlier\nanthropic\tclaude\told-model\tOld Model\n"


@pytest.fixture
def env(stub_env, tmp_path):
    bindir, e = stub_env
    for key in [k for k in e if k.startswith("HIVE_")]:
        del e[key]
    e.pop("KUBERNETES_SERVICE_HOST", None)
    e["HIVE_ROTATE_STATE"] = str(tmp_path / "state")
    (tmp_path / "state").mkdir()
    # Names a pod for hive-inventory.sh; every other read comes back empty.
    write_stub(bindir, "kubectl", f"""
printf '%s\\n' "$*" >> "{tmp_path}/kubectl.log"
case "$*" in "get pods"*) echo hive-0 ;; esac
""")
    write_stub(bindir, "curl", "exit 7\n")
    return e


def run(env, script, *args):
    return subprocess.run(["bash", str(SCRIPTS / script), *args],
                          capture_output=True, text=True, timeout=60, env=env)


def test_empty_inventory_keeps_previous_cache(env, tmp_path):
    cache = tmp_path / "state/inventory.tsv"
    cache.write_text(GOOD_CACHE)

    r = run(env, "hive-inventory.sh")

    assert r.returncode == 1, r.stdout + r.stderr
    assert "keeping previous cache" in r.stderr
    assert "integer" not in r.stderr
    assert cache.read_text() == GOOD_CACHE
    assert not (tmp_path / "state/inventory.tsv.tmp").exists()
    assert "configmap" not in (tmp_path / "kubectl.log").read_text()


def test_pace_status_reports_empty_fleet_on_one_line(env, tmp_path):
    r = run(env, "hive-pace.sh", "status")

    assert "controls 0 agents across: hive hive-reef" in r.stdout.splitlines(), \
        r.stdout + r.stderr
    published = (tmp_path / "kubectl.log").read_text()
    assert "--from-literal=controls=0 agents in: hive hive-reef" in published
