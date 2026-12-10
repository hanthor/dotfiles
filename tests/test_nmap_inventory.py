import json
import os
import shutil
import subprocess

import pytest

from conftest import REPO, write_stub

SCAN_XML = """<?xml version="1.0"?>
<nmaprun>
  <host><status state="up"/>
    <address addr="192.168.0.20" addrtype="ipv4"/>
    <address addr="AA:BB:CC:00:00:02" addrtype="mac" vendor="Acme Networks"/>
    <hostnames><hostname name="printer.lan"/></hostnames>
  </host>
  <host><status state="down"/>
    <address addr="192.168.0.5" addrtype="ipv4"/>
  </host>
  <host><status state="up"/>
    <address addr="192.168.0.3" addrtype="ipv4"/>
  </host>
  <host><status state="up"/>
    <address addr="192.168.0.100" addrtype="ipv4"/>
    <address addr="AA:BB:CC:00:00:01" addrtype="mac"/>
    <hostnames><hostname name="nas"/></hostnames>
  </host>
</nmaprun>
"""

TAILSCALE = {
    "Self": {"DNSName": "laptop.tail1234.ts.net.", "Online": True,
             "TailscaleIPs": ["192.168.0.100"]},
    "Peer": {
        "k1": {"DNSName": "", "HostName": "phone", "Online": False,
               "TailscaleIPs": ["192.168.0.20"]},
    },
}


@pytest.fixture
def env(stub_env, tmp_path):
    bindir, env = stub_env
    # nmap stub: log argv, print the canned scan.
    (tmp_path / "scan.xml").write_text(SCAN_XML)
    env.update(STUB_LOG=str(tmp_path / "nmap.log"), STUB_SCAN=str(tmp_path / "scan.xml"))
    write_stub(bindir, "nmap", 'echo "$*" >> "$STUB_LOG"\ncat "$STUB_SCAN"\n')
    # sudo -n true must fail so the script stays unprivileged.
    write_stub(bindir, "sudo", "exit 1\n")
    return bindir, env


def run(env, *args):
    return subprocess.run([shutil.which("bash"), str(REPO / "scripts" / "nmap-inventory.sh"), *args],
                          env=env, capture_output=True, text=True, timeout=30)


def rows(stdout):
    return [line for line in stdout.splitlines()[2:]]


def test_missing_nmap_exits_1_with_hint(tmp_path):
    # A PATH holding no tools at all, so `command -v nmap` fails.
    bindir = tmp_path / "empty"
    bindir.mkdir()
    r = run({"PATH": str(bindir), "HOME": str(tmp_path)})
    assert r.returncode == 1
    assert "nmap not installed" in r.stderr


def test_default_subnet_and_header(env):
    bindir, e = env
    write_stub(bindir, "tailscale", "exit 1\n")
    r = run(e)
    assert r.returncode == 0, r.stderr
    log = open(e["STUB_LOG"]).read()
    assert log.strip() == "-sn -oX - 192.168.0.0/24"
    lines = r.stdout.splitlines()
    assert lines[0].split() == ["IP", "MAC", "Hostname", "Vendor", "Tailscale"]
    assert set(lines[1]) == {"-"}


def test_subnet_argument_is_passed_to_nmap(env):
    bindir, e = env
    write_stub(bindir, "tailscale", "exit 1\n")
    r = run(e, "10.0.0.0/24")
    assert r.returncode == 0, r.stderr
    assert open(e["STUB_LOG"]).read().strip() == "-sn -oX - 10.0.0.0/24"


@pytest.mark.skipif(os.geteuid() == 0, reason="root runs privileged; note only prints for non-root")
def test_unprivileged_note_when_sudo_unavailable(env):
    bindir, e = env
    write_stub(bindir, "tailscale", "exit 1\n")
    r = run(e)
    assert "running unprivileged" in r.stderr


def test_only_up_hosts_sorted_numerically_with_placeholders(env):
    bindir, e = env
    write_stub(bindir, "tailscale", "exit 1\n")
    r = run(e)
    out = rows(r.stdout)
    # 192.168.0.5 is down; .3, .20, .100 must sort numerically, not as strings.
    assert [line.split()[0] for line in out] == ["192.168.0.3", "192.168.0.20", "192.168.0.100"]
    # Host with no MAC/hostname/vendor gets "-" for hostname and vendor.
    assert out[0].split() == ["192.168.0.3", "-", "-"]
    assert "printer.lan" in out[1] and "Acme Networks" in out[1] and "AA:BB:CC:00:00:02" in out[1]


def test_tailscale_names_and_state_are_joined_by_ip(env, tmp_path):
    bindir, e = env
    (tmp_path / "ts.json").write_text(json.dumps(TAILSCALE))
    e["STUB_TS"] = str(tmp_path / "ts.json")
    write_stub(bindir, "tailscale", 'cat "$STUB_TS"\n')
    r = run(e)
    out = rows(r.stdout)
    # Self uses the DNS name's first label; a peer with no DNSName falls back to HostName.
    assert out[2].rstrip().endswith("laptop (online)")
    assert out[1].rstrip().endswith("phone (offline)")
    assert not out[0].rstrip().endswith(")")


def test_tailscale_failure_leaves_column_empty(env):
    bindir, e = env
    write_stub(bindir, "tailscale", "exit 1\n")
    r = run(e)
    assert r.returncode == 0
    assert all("(" not in line for line in rows(r.stdout))


def test_missing_tailscale_binary_is_tolerated(env, tmp_path):
    bindir, e = env
    # Only the tools the script needs, so no real tailscale can be found.
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("bash", "python3", "cat"):
        os.symlink(shutil.which(name), tools / name)
    e["PATH"] = f"{bindir}:{tools}"
    r = run(e)
    assert r.returncode == 0, r.stderr
    assert len(rows(r.stdout)) == 3
