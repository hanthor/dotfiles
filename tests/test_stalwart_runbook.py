"""Paste the Stalwart runbook's commands into an interactive bash with fake kubectl,
flux and ssh. An interactive shell goes on after a failed command, so the runbook itself
must keep a failed lookup, stop or fetch from reaching the data directories (#507)."""

import os
import re
import subprocess
import textwrap

import pytest
from conftest import REPO

RUNBOOK = REPO / "docs/src/servers/stalwart-upgrade.md"

FAKE = r"""#!/bin/bash
# Newlines go, so that one call is one line of the log.
call="${0##*/} ${*//$'\n'/ }"
echo "$call" >> "$CALLS"
if [[ -n $FAIL && $call =~ $FAIL ]]; then exit 1; fi
case "$call" in
  *"get deploy stalwart"*fluxcd*) echo identity ;;
  *"get deploy stalwart"*) echo old-image ;;
  *"get pvc stalwart-"*) [[ $call =~ stalwart-(data|config) ]]; echo "pv-${BASH_REMATCH[1]}" ;;
  *"get pv pv-"*) [[ $call =~ pv-(data|config) ]]; echo "/srv/${BASH_REMATCH[1]}" ;;
  *"get pod"*nodeName*) echo "$NODE" ;;
  *"get pod"*"-o name"*) echo "$LEFTOVER" ;;
esac
"""


def blocks(section):
    """The bash blocks under one `## N.` heading, in order."""
    text = RUNBOOK.read_text().split(f"\n## {section}. ")[1].split("\n## ")[0]
    found = re.findall(r"^( *)```bash\n(.*?)^\1```$", text, re.DOTALL | re.MULTILINE)
    return [textwrap.dedent(body) for _, body in found]


@pytest.fixture
def paste(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in ("kubectl", "flux", "ssh"):
        (bindir / name).write_text(FAKE)
        (bindir / name).chmod(0o755)
    calls = tmp_path / "calls"

    def run(*commands, fail="", node="bihar", leftover=""):
        calls.write_text("")
        result = subprocess.run(
            ["bash", "--norc", "--noprofile", "-i"],
            input="\n".join(commands) + "\n",
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
            env={
                "PATH": f"{bindir}:{os.environ['PATH']}",
                "HOME": str(tmp_path),
                "CALLS": str(calls),
                "FAIL": fail,
                "NODE": node,
                "LEFTOVER": leftover,
            },
        )
        return calls.read_text(), result.stdout

    return run


def test_backup_runs_after_flux_is_suspended_and_the_pod_is_gone(paste):
    calls, out = paste(*blocks(2))
    order = ["suspend kustomization identity", "--replicas=0", "wait --for=delete", "-czf"]
    positions = [calls.index(step) for step in order]
    assert positions == sorted(positions)
    assert "srv/data srv/config" in calls
    assert "BACKUP OK" in out


@pytest.mark.parametrize(
    "fault",
    [
        {"fail": "get deploy stalwart"},
        {"fail": "get pvc stalwart-data"},
        {"fail": "get pvc stalwart-config"},
        {"fail": "get pv pv-config"},
        {"node": "karnataka"},
        {"node": ""},
    ],
    ids=str,
)
def test_failed_lookup_stops_nothing_and_copies_nothing(paste, fault):
    calls, out = paste(*blocks(2), **fault)
    assert "--replicas=0" not in calls
    assert "ssh" not in calls
    assert "BACKUP OK" not in out


STOP_FAULTS = [
    {"fail": "suspend kustomization"},
    {"fail": "--replicas=0"},
    {"fail": "wait --for=delete"},
    {"fail": "get pod.*-o name"},
    {"leftover": "pod/stalwart-0"},
]


@pytest.mark.parametrize("fault", STOP_FAULTS, ids=str)
def test_failed_stop_copies_nothing(paste, fault):
    calls, out = paste(*blocks(2), **fault)
    assert "tar " not in calls
    assert "BACKUP OK" not in out


def test_failed_copy_is_not_reported_as_a_backup(paste):
    calls, out = paste(*blocks(2), fail="^ssh")
    assert "-czf" in calls
    assert "BACKUP OK" not in out


@pytest.mark.parametrize("fault", STOP_FAULTS, ids=str)
def test_failed_stop_restores_nothing(paste, fault):
    calls, out = paste(blocks(2)[0], "dir=/var/backups/stalwart/x", *blocks(4), **fault)
    assert "mv " not in calls
    assert "RESTORE OK" not in out


def test_restore_needs_the_backup_directory(paste):
    calls, _ = paste(blocks(2)[0], *blocks(4))
    assert "mv " not in calls


def test_restore_moves_the_data_only_after_the_stop(paste):
    calls, out = paste(blocks(2)[0], "dir=/var/backups/stalwart/x", *blocks(4))
    assert calls.index("wait --for=delete") < calls.index("mv /srv/data")
    assert "RESTORE OK" in out


def test_cancel_resumes_flux_and_starts_stalwart(paste):
    cancel = re.search(r"To\s+cancel[^.]*?`(\w+)`", RUNBOOK.read_text())
    assert cancel, "the runbook names the command that cancels"
    calls, _ = paste(*blocks(2), cancel[1])
    after = calls.split("-czf")[1]
    assert "resume kustomization identity" in after
    assert "--replicas=1" in after


@pytest.mark.parametrize("fail", ["reconcile source", "resume kustomization"])
def test_failed_flux_fetch_or_apply_starts_nothing(paste, fail):
    """In a rollback the old revision in Flux is the new version of Stalwart."""
    calls, _ = paste(blocks(2)[0], *blocks(3), fail=fail)
    assert "--replicas=1" not in calls
    if fail == "reconcile source":
        assert "resume" not in calls
