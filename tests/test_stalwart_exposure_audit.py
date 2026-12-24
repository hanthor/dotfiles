import json
import shutil
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "scripts" / "stalwart-exposure-audit.sh"

ZONES = """public (default, active)
  target: default
  interfaces: {uplinks}
  services: ssh
  ports: {ports}
  forward: yes
  forward-ports: {forwards}
  rich rules: {rich}

internal (active)
  target: default
  interfaces: {pods}
  services: ssh
  ports: {internal}
  forward: yes
"""


def service(**spec):
    return {"kind": "Service", "metadata": {"name": "stalwart"},
            "spec": {"type": "ClusterIP", "ports": [{"port": 8080}, {"port": 8081}], **spec}}


def pod(ports=None, **spec):
    return {"kind": "Pod", "metadata": {"name": "stalwart-0"},
            "spec": {"containers": [{"name": "s", "ports": ports or [{"containerPort": 8080}]}], **spec}}


@pytest.fixture
def audit(stub_env, tmp_path):
    """Run the audit against stubbed host and cluster state; safe by default."""
    bindir, env = stub_env

    def run(*args, items=None, listen="", serve=None, services_ports="22/tcp", **zone):
        fields = {"ports": "", "forwards": "", "rich": "", "internal": "",
                  "uplinks": "tailscale0 wlp3s0", "pods": "cni0", **zone}
        (tmp_path / "zones").write_text(ZONES.format(**fields))
        (tmp_path / "items").write_text(json.dumps({"items": [service(), pod()] if items is None else items}))
        (tmp_path / "ss").write_text(listen)
        (tmp_path / "serve").write_text(json.dumps(serve or {}))
        log = tmp_path / "calls"
        write_stub(bindir, "kubectl", f'echo "kubectl $*" >>"{log}"; cat "{tmp_path}/items"\n')
        write_stub(bindir, "ss", f'cat "{tmp_path}/ss"\n')
        write_stub(bindir, "tailscale", f'echo "tailscale $*" >>"{log}"; cat "{tmp_path}/serve"\n')
        write_stub(bindir, "firewall-cmd", f'''echo "firewall-cmd $*" >>"{log}"
case "$*" in
  --state) echo running ;;
  *--list-all-zones) cat "{tmp_path}/zones" ;;
  *--info-service=*) printf 'x\\n  ports: {services_ports}\\n' ;;
  *) echo "unexpected: $*" >&2; exit 99 ;;
esac
''')
        return invoke(env, *args)
    run.bindir, run.env, run.log = bindir, env, tmp_path / "calls"
    return run


def invoke(env, *args):
    return subprocess.run([shutil.which("bash"), str(SCRIPT), *args],
                          env=env, capture_output=True, text=True, timeout=30)


def test_help_needs_no_tools(tmp_path):
    r = invoke({"PATH": str(tmp_path)}, "--help")
    assert r.returncode == 0, r.stderr
    assert "Usage:" in r.stdout and "read-only" in r.stdout


@pytest.mark.parametrize("args", [["--bogus"], ["--only"], ["--only", "all"], ["--context"]])
def test_bad_arguments_exit_2(audit, args):
    assert audit(*args).returncode == 2


def test_safe_state_passes_and_only_reads(audit):
    r = audit()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FAIL" not in r.stdout
    for call in audit.log.read_text().splitlines():
        assert (" get " in call or call == "tailscale serve status --json"
                or call.startswith("firewall-cmd --state")
                or "--list-all-zones" in call or "--info-service=" in call), call


def test_no_cluster_access_cannot_check(audit):
    audit()
    write_stub(audit.bindir, "kubectl", "echo 'connection refused' >&2; exit 1\n")
    r = invoke(audit.env, "--only", "cluster")
    assert r.returncode == 3
    assert "cannot check" in r.stderr and "connection refused" in r.stderr


def test_missing_stalwart_is_not_a_pass(audit):
    r = audit(items=[])
    assert r.returncode == 3
    assert "cannot check" in r.stderr


def test_unreadable_firewall_cannot_check(audit):
    audit()
    write_stub(audit.bindir, "firewall-cmd", "echo 'not authorized' >&2; exit 1\n")
    r = invoke(audit.env, "--only", "host")
    assert r.returncode == 3
    assert "cannot check" in r.stderr


def test_exposure_wins_over_cannot_check(audit):
    audit(items=[service(type="NodePort"), pod()])
    write_stub(audit.bindir, "firewall-cmd", "exit 1\n")
    assert invoke(audit.env).returncode == 1


@pytest.mark.parametrize("item", [
    service(type="NodePort", ports=[{"port": 8081, "nodePort": 30081}]),
    service(type="LoadBalancer"),
    service(externalIPs=["192.168.0.9"]),
    pod(hostNetwork=True),
    pod(ports=[{"containerPort": 8080, "hostPort": 8080}]),
    {"kind": "Ingress", "metadata": {"name": "i"}, "spec": {}},
])
def test_cluster_exposure_fails(audit, item):
    r = audit("--only", "cluster", items=[service(), pod(), item])
    assert r.returncode == 1, r.stdout + r.stderr
    assert "FAIL" in r.stdout


OPEN = "LISTEN 0 128 {} 0.0.0.0:*\n"


@pytest.mark.parametrize("zone", [
    {"ports": "8080/tcp"},
    {"ports": "443/tcp 1025-65535/udp 1025-65535/tcp"},
    {"services_ports": "8081/tcp"},
])
@pytest.mark.parametrize("addr", ["0.0.0.0:8080", "*:8081", "[::]:8080", "192.168.0.7:8081"])
def test_open_port_with_listener(audit, zone, addr):
    port = addr.rsplit(":", 1)[1]
    r = audit("--only", "host", listen=OPEN.format(addr), **zone)
    covered = port in str(zone) or "1025" in str(zone)
    assert r.returncode == (1 if covered else 0), r.stdout + r.stderr


def test_open_port_without_reachable_listener_passes_with_note(audit):
    listen = OPEN.format("127.0.0.1:8080") + OPEN.format("[::1]:8081") + OPEN.format("100.103.44.48:8080")
    r = audit("--only", "host", ports="1025-65535/tcp", listen=listen)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "NOTE" in r.stdout


@pytest.mark.parametrize("zone", [
    {"forwards": "port=80:proto=tcp:toport=8081:toaddr=10.42.1.7"},
    {"forwards": "\n\tport=80:proto=tcp:toport=8081:toaddr=10.42.1.7"},
    {"rich": '\n\trule family="ipv4" port port="8080" protocol="tcp" accept'},
])
def test_forward_or_rich_rule_to_stalwart_fails(audit, zone):
    r = audit("--only", "host", **zone)
    assert r.returncode == 1, r.stdout + r.stderr


def test_pod_zone_rules_are_not_outside_exposure(audit):
    r = audit("--only", "host", internal="8080/tcp", listen=OPEN.format("0.0.0.0:8080"))
    assert r.returncode == 0, r.stdout + r.stderr


def test_funnel_fails(audit):
    r = audit("--only", "host", serve={"AllowFunnel": {"bihar.example.ts.net:8445": True}})
    assert r.returncode == 1
    assert "Funnel" in r.stdout


def test_pod_bridge_in_uplink_zone_fails(audit):
    r = audit("--only", "host", uplinks="cni0 wlp3s0", pods="")
    assert r.returncode == 1
    assert "cni0" in r.stdout


def test_no_uplink_zone_cannot_check(audit):
    assert audit("--only", "host", uplinks="tailscale0").returncode == 3
