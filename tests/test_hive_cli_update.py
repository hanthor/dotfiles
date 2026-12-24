"""Unit tests for talos-k8s/hive/ops/scripts/hive-cli-update.sh.

The script drives `kubectl get pods` / `kubectl exec`; a stub kubectl on PATH
stands in for the cluster. The stub logs every call to $KLOG and answers exec
by what the command string asks for: an updater (`update`), the pre-update
probe (`command -v`), or the post-update version read.
"""
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "talos-k8s/hive/ops/scripts/hive-cli-update.sh"

KUBECTL = r'''
printf '%s\n' "$*" >> "$KLOG"
if [ "$1" = get ]; then
  ns=$4
  case " ${PODS_NS:-hive} " in *" $ns "*) printf 'pod-%s' "$ns" ;; esac
  exit 0
fi
cmd=${@: -1}
case "$cmd" in
  *update*)
    printf 'downloading\nupdate boom\n'
    exit "${UPDATE_RC:-0}" ;;
  *"command -v"*) printf '%s' "${BEFORE-pi 1.0.0}" ;;
  *) printf '%s' "${AFTER-pi 1.0.0}" ;;
esac
'''


@pytest.fixture
def run(stub_env, tmp_path):
    bindir, env = stub_env
    write_stub(bindir, "kubectl", KUBECTL)
    log = tmp_path / "kubectl.log"
    log.touch()
    env.update(KLOG=str(log), HIVE_CLI_UPDATE_NAMESPACES="hive")
    for k in ("KUBERNETES_SERVICE_HOST", "HIVE_CLI_UPDATE_TARGETS"):
        env.pop(k, None)

    def go(*args, **extra):
        e = {**env, **extra}
        r = subprocess.run(["bash", str(SCRIPT), *args], capture_output=True,
                           text=True, timeout=30, env=e)
        return r, log.read_text().splitlines()
    return go


def execs(calls):
    return [c for c in calls if c.startswith("exec")]


def test_invalid_action_prints_usage_and_exits_2(run):
    r, calls = run("bogus")
    assert r.returncode == 2
    assert "usage:" in r.stderr and "update|report" in r.stderr
    assert calls == []


def test_no_argument_defaults_to_report_and_changes_nothing(run):
    r, calls = run()
    assert r.returncode == 0
    assert r.stdout.split() == ["hive", "pi", "pi", "1.0.0"]
    assert not any("update --self" in c for c in calls)


def test_report_reads_version_only(run):
    r, calls = run("report", BEFORE="pi 0.85.1")
    assert r.returncode == 0
    assert "pi 0.85.1" in r.stdout
    assert len(execs(calls)) == 1


def test_namespace_without_pod_is_skipped(run):
    r, calls = run("report", PODS_NS="other")
    assert r.returncode == 0
    assert "hive" in r.stdout and "no hive pod — skipped" in r.stdout
    assert execs(calls) == []


def test_cli_not_installed_is_skipped_in_update(run):
    r, calls = run("update", BEFORE="")
    assert r.returncode == 0
    assert "not installed — skipped" in r.stdout
    assert not any("update --self" in c for c in calls)


def test_update_reports_version_change(run):
    # The stub returns one fixed AFTER; BEFORE differs so the arrow form prints.
    r, calls = run("update", BEFORE="pi 0.84.1", AFTER="pi 0.85.1")
    assert r.returncode == 0
    assert "pi 0.84.1 -> pi 0.85.1" in r.stdout
    assert any("HOME=/data/home timeout 240 pi update --self" in c for c in calls)


def test_update_with_same_version_is_already_current(run):
    r, _ = run("update", BEFORE="pi 0.85.1", AFTER="pi 0.85.1")
    assert r.returncode == 0
    assert "already current (pi 0.85.1)" in r.stdout


def test_update_failure_reports_last_line_and_exits_1(run):
    r, _ = run("update", UPDATE_RC="3")
    assert r.returncode == 1
    assert "UPDATE FAILED: update boom" in r.stdout
    assert "downloading" not in r.stdout


def test_failure_on_one_target_does_not_stop_the_next_but_keeps_rc(run):
    r, calls = run("update", HIVE_CLI_UPDATE_TARGETS="pi codex", UPDATE_RC="1")
    assert r.returncode == 1
    assert r.stdout.count("UPDATE FAILED") == 2
    assert any("codex update" in c for c in calls)


def test_codex_uses_its_own_updater(run):
    r, calls = run("update", HIVE_CLI_UPDATE_TARGETS="codex",
                   BEFORE="codex 1", AFTER="codex 2")
    assert r.returncode == 0
    assert "codex 1 -> codex 2" in r.stdout
    assert any("HOME=/data/home timeout 240 codex update" in c for c in calls)
    assert not any("pi update" in c for c in calls)


def test_cli_without_updater_is_skipped_but_still_reported(run):
    r, calls = run("update", HIVE_CLI_UPDATE_TARGETS="claude", BEFORE="claude 9")
    assert r.returncode == 0
    assert "no known updater — skipped" in r.stdout
    assert len(execs(calls)) == 1  # the version probe only

    r, _ = run("report", HIVE_CLI_UPDATE_TARGETS="claude", BEFORE="claude 9")
    assert "claude 9" in r.stdout and "skipped" not in r.stdout


@pytest.mark.xfail(strict=True, reason="`${HIVE_CLI_UPDATE_TARGETS:-pi}` treats an empty value as "
                   "unset, so the documented disable switch still updates pi")
def test_empty_targets_disables_the_job(run):
    r, calls = run("update", HIVE_CLI_UPDATE_TARGETS="")
    assert r.returncode == 0
    assert r.stdout == ""
    assert execs(calls) == []


def test_walks_every_namespace_and_skips_the_missing_pod(run):
    r, calls = run("report", HIVE_CLI_UPDATE_NAMESPACES="hive hive-reef hive-hanthor",
                   PODS_NS="hive hive-hanthor")
    assert r.returncode == 0
    lines = {ln.split()[0]: ln for ln in r.stdout.splitlines()}
    assert "no hive pod" in lines["hive-reef"]
    assert "pi 1.0.0" in lines["hive"] and "pi 1.0.0" in lines["hive-hanthor"]
    assert [c.split()[2] for c in execs(calls)] == ["hive", "hive-hanthor"]
