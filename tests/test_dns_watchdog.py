"""roles/systemd/files/dns-watchdog.sh: the DNS probe / restart logic.

The watchdog runs every 2 minutes on punjab. It resolves the probe hosts
the way applications do (getent -> NSS -> systemd-resolved); if any probe
fails to resolve twice in a row it restarts systemd-resolved so the
fallback DNS can take over. The tests stub getent, systemctl and logger and
assert the state-file bookkeeping and the restart decision for each
sequence of good and bad runs.
"""
import os
import subprocess
from pathlib import Path

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "roles" / "systemd" / "files" / "dns-watchdog.sh"


@pytest.fixture
def watchdog(stub_env, tmp_path):
    """(run, paths): run() invokes the script with stubbed commands.

    getent fails for hosts listed in GETENT_FAIL (space-separated);
    systemctl and logger append their arguments to log files.
    """
    bindir, env = stub_env
    state_file = tmp_path / "failures"
    systemctl_log = tmp_path / "systemctl.log"
    logger_log = tmp_path / "logger.log"

    write_stub(bindir, "getent", """
        for host in $GETENT_FAIL; do
            if [ "$2" = "$host" ]; then exit 1; fi
        done
        exit 0
    """)
    write_stub(bindir, "systemctl",
               f'echo "$@" >> "{systemctl_log}"\n')
    write_stub(bindir, "logger",
               f'echo "$@" >> "{logger_log}"\n')

    def run(*hosts, fail="", extra=()):
        run_env = {**env, "GETENT_FAIL": fail}
        result = subprocess.run(
            ["bash", str(SCRIPT), "--state-file", str(state_file),
             *extra, *hosts],
            env=run_env, capture_output=True, text=True)
        return result, {
            "state": state_file.read_text().strip()
                     if state_file.exists() else None,
            "systemctl": systemctl_log.read_text()
                         if systemctl_log.exists() else "",
            "logger": logger_log.read_text()
                      if logger_log.exists() else "",
        }

    return run


def test_all_probes_resolve_clears_state(watchdog):
    result, out = watchdog("api.anthropic.com", "github.com")
    assert result.returncode == 0
    assert out["state"] is None
    assert out["systemctl"] == ""


def test_single_failure_counts_but_does_not_restart(watchdog):
    result, out = watchdog("api.anthropic.com", "github.com",
                           fail="api.anthropic.com")
    assert result.returncode == 0
    assert out["state"] == "1"
    assert out["systemctl"] == ""
    assert "cannot resolve api.anthropic.com" in out["logger"]


def test_two_consecutive_failures_restart_resolved(watchdog):
    watchdog("api.anthropic.com", "github.com", fail="github.com")
    result, out = watchdog("api.anthropic.com", "github.com",
                           fail="github.com")
    assert result.returncode == 0
    assert out["state"] is None
    assert "restart systemd-resolved" in out["systemctl"]
    assert "restarting systemd-resolved" in out["logger"]


def test_failure_then_success_clears_state_without_restart(watchdog):
    watchdog("api.anthropic.com", "github.com", fail="github.com")
    result, out = watchdog("api.anthropic.com", "github.com")
    assert result.returncode == 0
    assert out["state"] is None
    assert out["systemctl"] == ""


def test_no_probe_hosts_is_an_error(watchdog):
    result, _ = watchdog()
    assert result.returncode == 2
