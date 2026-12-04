"""Unit tests for talos-k8s/ai/migrate-pv-path.sh.

The script scales the lemonade deployment down, moves the model/cache dirs from
/var/tmp to /var/lib through a `kubectl debug node/` pod, then recreates the
PVs. `kubectl` is a PATH stub that logs every call to $STUB_LOG. For `kubectl
debug` it runs the `sh -c` payload locally with the `/host` prefix rewritten to
a temp dir, so the real move logic runs against a fake node filesystem.
"""
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "talos-k8s/ai/migrate-pv-path.sh"

# kubectl: `debug` runs the payload (last arg) against $FAKE_HOST unless
# $STUB_DEBUG_FAIL is set; `get pods` lists $STUB_PODS; `wait` always fails (the
# script tolerates that); everything else succeeds.
KUBECTL_STUB = r'''
echo "kubectl $*" >> "$STUB_LOG"
case "$1" in
  debug)
    [ -n "${STUB_DEBUG_FAIL:-}" ] && { echo "debug pod failed"; exit 1; }
    eval "last=\${$#}"
    exec sh -c "${last//\/host/$FAKE_HOST}" ;;
  wait) exit 1 ;;
  -n)
    if [ "$3" = get ]; then printf '%s\n' ${STUB_PODS:-}; fi
    exit 0 ;;
esac
exit 0
'''


@pytest.fixture
def migrate(stub_env, tmp_path):
    bindir, env = stub_env
    write_stub(bindir, "kubectl", KUBECTL_STUB)
    log = tmp_path / "calls.log"
    log.touch()
    host = tmp_path / "host"
    (host / "var/tmp").mkdir(parents=True)
    (host / "var/lib").mkdir(parents=True)
    # `kubectl debug --attach` leaves its pod behind, so the cleanup pipeline
    # always finds one; with none, grep fails and pipefail aborts the script.
    env.update(
        STUB_LOG=str(log),
        FAKE_HOST=str(host),
        STUB_PODS="pod/node-debugger-karnataka-abc",
    )
    env.pop("NODE", None)

    def run(**extra):
        env.update(extra)
        res = subprocess.run(
            ["bash", str(SCRIPT)], env=env, capture_output=True, text=True
        )
        return res, log.read_text().splitlines(), host

    return run


def seed(host, src, name, content):
    d = host / "var/tmp" / name if src else host / "var/lib" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "blob").write_text(content)
    return d


def test_moves_both_dirs_then_recreates_pvs_in_order(migrate, tmp_path):
    host = tmp_path / "host"
    seed(host, True, "lemonade-models", "models")
    seed(host, True, "lemonade-cache", "cache")
    res, calls, _ = migrate()
    assert res.returncode == 0, res.stderr
    assert (host / "var/lib/lemonade-models/blob").read_text() == "models"
    assert (host / "var/lib/lemonade-cache/blob").read_text() == "cache"
    assert not (host / "var/tmp/lemonade-models").exists()
    assert not (host / "var/tmp/lemonade-cache").exists()
    assert "MOVE-OK" in res.stdout
    # Order matters: stop the pod, move data, only then touch the PVs.
    idx = {
        key: next(i for i, c in enumerate(calls) if c.startswith(key))
        for key in (
            "kubectl scale deployment/lemonade --replicas=0",
            "kubectl debug",
            "kubectl delete pvc",
            "kubectl delete pv ",
            "kubectl apply",
            "kubectl scale deployment/lemonade --replicas=1",
        )
    }
    assert list(idx.values()) == sorted(idx.values())
    assert "kubectl delete pvc lemonade-models lemonade-cache --ignore-not-found" in calls
    assert (
        "kubectl delete pv lemonade-models-pv lemonade-cache-pv --ignore-not-found"
        in calls
    )
    apply_call = next(c for c in calls if c.startswith("kubectl apply"))
    assert apply_call.endswith("talos-k8s/ai/lemonade.yaml")


def test_missing_source_is_skipped_not_fatal(migrate, tmp_path):
    host = tmp_path / "host"
    seed(host, True, "lemonade-models", "models")  # lemonade-cache is absent
    res, calls, _ = migrate()
    assert res.returncode == 0, res.stderr
    assert "var/tmp/lemonade-cache does not exist" in res.stdout
    assert "skip:" in res.stdout
    assert (host / "var/lib/lemonade-models/blob").read_text() == "models"
    assert not (host / "var/lib/lemonade-cache").exists()
    assert "kubectl scale deployment/lemonade --replicas=1" in calls


def test_existing_destination_aborts_without_touching_pvs(migrate, tmp_path):
    host = tmp_path / "host"
    seed(host, True, "lemonade-models", "old-models")
    seed(host, False, "lemonade-models", "already-here")
    res, calls, _ = migrate()
    assert res.returncode == 1
    assert "already exists, refusing to overwrite" in res.stdout
    assert "Move did not complete" in res.stderr
    # Neither side is overwritten or moved.
    assert (host / "var/lib/lemonade-models/blob").read_text() == "already-here"
    assert (host / "var/tmp/lemonade-models/blob").read_text() == "old-models"
    # Deployment stays scaled to 0 and the PVs are left alone.
    assert "kubectl scale deployment/lemonade --replicas=0" in calls
    assert "kubectl scale deployment/lemonade --replicas=1" not in calls
    assert not any(c.startswith(("kubectl delete pvc", "kubectl delete pv ")) for c in calls)
    assert not any(c.startswith("kubectl apply") for c in calls)


def test_failed_debug_pod_is_reported_and_stops(migrate, tmp_path):
    seed(tmp_path / "host", True, "lemonade-models", "models")
    res, calls, host = migrate(STUB_DEBUG_FAIL="1")
    assert res.returncode == 1
    assert "debug pod failed" in res.stdout
    assert "Move did not complete" in res.stderr
    assert (host / "var/tmp/lemonade-models/blob").exists()
    assert not any(c.startswith("kubectl apply") for c in calls)


def test_node_override_and_debug_pod_cleanup(migrate, tmp_path):
    seed(tmp_path / "host", True, "lemonade-models", "models")
    res, calls, _ = migrate(
        NODE="othernode",
        STUB_PODS="pod/node-debugger-othernode-abc pod/node-debugger-karnataka-xyz pod/coredns-1",
    )
    assert res.returncode == 0, res.stderr
    debug = next(c for c in calls if c.startswith("kubectl debug"))
    assert debug.startswith(
        "kubectl debug node/othernode -n kube-system --profile=sysadmin --image=busybox:1.37"
    )
    # Only the debugger pod for the selected node is deleted.
    deletes = [c for c in calls if c.startswith("kubectl -n kube-system delete")]
    assert deletes == [
        "kubectl -n kube-system delete --wait=false pod/node-debugger-othernode-abc"
    ]


def test_default_node_is_karnataka(migrate, tmp_path):
    seed(tmp_path / "host", True, "lemonade-models", "models")
    res, calls, _ = migrate()
    assert res.returncode == 0, res.stderr
    assert any(c.startswith("kubectl debug node/karnataka ") for c in calls)
