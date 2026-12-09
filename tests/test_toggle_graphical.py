"""Unit tests for server-images/rootfs/usr/local/bin/toggle-graphical.

systemctl and sleep are stubs on PATH: the stub systemctl answers
`get-default` from $FAKE_DEFAULT and logs every call to $CALLS.
"""
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "server-images/rootfs/usr/local/bin/toggle-graphical"


@pytest.fixture
def run(stub_env, tmp_path):
    bindir, env = stub_env
    calls = tmp_path / "calls"
    calls.touch()
    write_stub(bindir, "systemctl", f"""\
if [ "$1" = get-default ]; then echo "$FAKE_DEFAULT"; exit 0; fi
echo "systemctl $*" >> "{calls}"
""")
    write_stub(bindir, "sleep", f'echo "sleep $*" >> "{calls}"\n')

    def go(default, *args):
        r = subprocess.run(["bash", str(SCRIPT), *args], capture_output=True,
                           text=True, timeout=30,
                           env=dict(env, FAKE_DEFAULT=default))
        r.calls = calls.read_text().splitlines()
        return r
    return go


def test_graphical_switches_to_multi_user_without_reboot(run):
    r = run("graphical.target")
    assert r.returncode == 0
    assert r.calls == ["systemctl set-default multi-user.target",
                       "systemctl unmask gdm.service"]
    assert "Set default to multi-user.target" in r.stdout
    assert "systemctl start multi-user.target" in r.stdout


def test_multi_user_switches_to_graphical_without_reboot(run):
    r = run("multi-user.target")
    assert r.returncode == 0
    assert r.calls == ["systemctl set-default graphical.target",
                       "systemctl unmask gdm.service"]
    assert "systemctl isolate graphical.target" in r.stdout


@pytest.mark.parametrize("default,new", [
    ("graphical.target", "multi-user.target"),
    ("multi-user.target", "graphical.target"),
])
def test_reboot_flag_waits_then_reboots(run, default, new):
    r = run(default, "--reboot")
    assert r.returncode == 0
    assert r.calls == [f"systemctl set-default {new}",
                       "systemctl unmask gdm.service",
                       "sleep 10",
                       "systemctl reboot"]
    assert "Rebooting in 10 seconds" in r.stdout


def test_unrecognised_argument_does_not_reboot(run):
    r = run("graphical.target", "--now")
    assert "systemctl reboot" not in r.calls
    assert "sleep 10" not in r.calls


def test_unknown_default_target_fails_without_changes(run):
    r = run("rescue.target")
    assert r.returncode == 1
    assert "Unknown target: rescue.target" in r.stderr
    assert r.calls == []
