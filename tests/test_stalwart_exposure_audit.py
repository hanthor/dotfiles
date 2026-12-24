import json
import re
import shutil
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "scripts" / "stalwart-exposure-audit.sh"

ZONES = """public (default, active)
  target: {target}
  interfaces: {uplinks}
  sources: {lan_sources}
  services: ssh
  ports: {ports}
  protocols: {protocols}
  forward: yes
  source-ports: {source_ports}
  forward-ports: {forwards}
  rich rules: {rich}

internal (active)
  target: default
  interfaces: {pods}
  sources: {sources}
  services: ssh
  ports: {internal}
  forward: yes

pods (active)
  target: default
  interfaces: {bridge}
  forward: yes

local (active)
  target: {local_target}
  interfaces: {local}
  sources: {local_sources}
  ports: {local_ports}
  forward: yes
"""


LAN_ROUTES = """default via 192.168.0.1 dev wlp3s0 proto dhcp src 192.168.0.7 metric 600
10.42.1.0/24 dev cni0 proto kernel scope link src 10.42.1.1
192.168.0.0/24 dev wlp3s0 proto kernel scope link src 192.168.0.7 metric 600
fe80::/64 dev wlp3s0 proto kernel metric 1024 pref medium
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

    def run(*args, items=None, proxy=None, listen="", serve=None, services_ports="22/tcp",
            services=None, default="public", own="192.168.0.7",
            links="wlp3s0 cni0 flannel.1 tailscale0", routes="",
            permanent=None, **zone):
        fields = {"ports": "", "forwards": "", "rich": "", "internal": "", "protocols": "",
                  "source_ports": "", "sources": "", "uplinks": "tailscale0 wlp3s0", "pods": "cni0", "bridge": "",
                  "target": "default", "lan_sources": "",
                  "local_target": "ACCEPT", "local": "", "local_sources": "", "local_ports": "", **zone}
        (tmp_path / "zones").write_text(ZONES.format(**fields))
        (tmp_path / "permanent").write_text(ZONES.format(**{**fields, **(permanent or {})}))
        (tmp_path / "items").write_text(json.dumps({"items": [service(), pod()] if items is None else items}))
        (tmp_path / "proxy").write_text(json.dumps({"items": [pod()] if proxy is None else proxy}))
        (tmp_path / "ss").write_text(listen)
        (tmp_path / "serve").write_text(json.dumps(serve or {}))
        log = tmp_path / "calls"
        write_stub(bindir, "kubectl", f'echo "kubectl $*" >>"{log}"; '
                   f'case "$*" in *"-n home-proxy "*) cat "{tmp_path}/proxy" ;; *) cat "{tmp_path}/items" ;; esac\n')
        addresses = "".join(f"2: {link}    inet 192.0.2.1/24 scope global {link}\n" for link in links.split())
        (tmp_path / "addresses").write_text(addresses)
        (tmp_path / "routes").write_text(LAN_ROUTES + routes)
        write_stub(bindir, "ip", f'''case "$*" in
  "-o addr show to {own}") echo "2: wlp3s0 inet {own}/24" ;;
  "-o addr show scope global") cat "{tmp_path}/addresses" ;;
  "-4 route show") grep -v : "{tmp_path}/routes" ;;
  "-6 route show") grep : "{tmp_path}/routes" ;;
esac
''')
        write_stub(bindir, "ss", f'cat "{tmp_path}/ss"\n')
        write_stub(bindir, "tailscale", f'echo "tailscale $*" >>"{log}"; cat "{tmp_path}/serve"\n')
        named = "".join(f"  *--info-service={name}) printf 'x\\n{info}\\n' ;;\n" for name, info in (services or {}).items())
        write_stub(bindir, "firewall-cmd", f'''echo "firewall-cmd $*" >>"{log}"
case "$*" in
  --state) echo running ;;
  --permanent*--list-all-zones) cat "{tmp_path}/permanent" ;;
  *--list-all-zones) cat "{tmp_path}/zones" ;;
  --get-default-zone) echo {default} ;;
{named}  *--info-service=*) printf 'x\\n  ports: {services_ports}\\n' ;;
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
                or call in ("firewall-cmd --state", "firewall-cmd --get-default-zone")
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


@pytest.mark.parametrize("state", [{"proxy": []}, {"items": [service()]}])
def test_namespace_without_pods_is_not_a_pass(audit, state):
    r = audit("--only", "cluster", **state)
    assert r.returncode == 3, r.stdout + r.stderr
    assert "no Pod" in r.stderr


def test_unreadable_home_proxy_cannot_check(audit):
    audit()
    write_stub(audit.bindir, "kubectl", f'''case "$*" in *"-n home-proxy "*) echo forbidden >&2; exit 1 ;; esac
cat "{audit.log.parent}/items"
''')
    r = invoke(audit.env, "--only", "cluster")
    assert r.returncode == 3, r.stdout + r.stderr
    assert "home-proxy" in r.stderr and "forbidden" in r.stderr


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
    pod(initContainers=[{"name": "i", "restartPolicy": "Always", "ports": [{"containerPort": 8080, "hostPort": 8080}]}]),
    {"kind": "Ingress", "metadata": {"name": "i"}, "spec": {}},
])
@pytest.mark.parametrize("namespace", ["identity", "home-proxy"])
def test_cluster_exposure_fails(audit, item, namespace):
    state = {"items": [service(), pod(), item]} if namespace == "identity" else {"proxy": [pod(), item]}
    r = audit("--only", "cluster", **state)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "FAIL" in r.stdout and f" {namespace}/" in r.stdout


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


# 8446 and 8445 are the `tailscale serve` ports in front of 8081 and 8080.
PORTS = ["8080", "8081", "8445", "8446"]
OPENINGS = [{"ports": "{}/tcp"}, {"ports": "1025-65535/tcp"}, {"services_ports": "{}/tcp"},
            {"rich": '\n\trule family="ipv4" port port="{}" protocol="tcp" accept'},
            {"rich": '\n\trule family="ipv4" destination address="100.103.44.48/32" port port="{}" protocol="tcp" accept'},
            {"forwards": "\n\tport=80:proto=tcp:toport={}:toaddr="}]


@pytest.mark.parametrize("port", PORTS)
@pytest.mark.parametrize("opening", OPENINGS)
@pytest.mark.parametrize("addr,static_route", [
    ("0.0.0.0", False), ("[::]", False), ("100.103.44.48", True), ("[fd7a:115c:a1e0::1]", True)])
def test_every_port_that_leads_to_stalwart_is_checked(audit, port, opening, addr, static_route):
    zone = {key: value.format(port) for key, value in opening.items()}
    r = audit("--only", "host", listen=OPEN.format(f"{addr}:{port}"), **zone)
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"allows {port}/tcp" in r.stdout
    # Linux accepts a packet for its tailnet address on the LAN interface too.
    assert ("static route" in r.stdout) == static_route


@pytest.mark.parametrize("port", PORTS)
def test_wildcard_listener_is_reported_before_a_tailnet_one(audit, port):
    listen = OPEN.format(f"100.103.44.48:{port}") + OPEN.format(f"0.0.0.0:{port}")
    r = audit("--only", "host", ports=f"{port}/tcp", listen=listen)
    assert r.returncode == 1 and "static route" not in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize("port", PORTS)
def test_open_port_without_reachable_listener_passes_with_note(audit, port):
    # A socket that is bound to the interface tailscale0 gets nothing from the LAN.
    listen = "".join(OPEN.format(f"{addr}:{port}") for addr in (
        "127.0.0.1", "[::1]", "127.0.0.53%lo", "100.103.44.48%tailscale0", "[fd7a:115c:a1e0::1]%tailscale0"))
    r = audit("--only", "host", ports="1025-65535/tcp", listen=listen)
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"NOTE  runtime zone public allows {port}/tcp" in r.stdout


@pytest.mark.parametrize("port", PORTS)
def test_tailnet_listener_behind_a_closed_zone_passes(audit, port):
    r = audit("--only", "host", listen=OPEN.format(f"100.103.44.48:{port}"))
    assert r.returncode == 0 and "NOTE" not in r.stdout, r.stdout + r.stderr


LISTENING = OPEN.format("0.0.0.0:8080")
RULE = '\n\trule family="ipv4" '
FORWARD = "\n\tport={}:proto={}:toport={}:toaddr={}"


@pytest.mark.parametrize("zone", [
    {"protocols": "tcp"},
    {"protocols": "gre 6"},
    {"source_ports": "53/udp 1234/tcp"},
    {"services": {"ssh": "  protocols: tcp"}},
    {"services": {"ssh": "  source-ports: 1234/tcp"}},
    {"services": {"ssh": "  includes: web", "web": "  ports: 8080/tcp\\n  includes: ssh"}},
    {"rich": RULE + 'port port="8080" protocol="tcp" accept'},
    {"rich": RULE + 'port port="8000-9000" protocol="tcp" accept'},
    {"rich": RULE + 'source address="192.168.0.0/16" accept'},
    {"rich": RULE + 'source mac="00:11:22:33:44:55" accept'},
    {"rich": RULE + 'source ipset="friends" port port="8080" protocol="tcp" accept'},
    {"rich": RULE + 'source NOT address="100.64.0.0/10" port port="8080" protocol="tcp" accept'},
    {"rich": RULE + 'source address="100.0.0.0/8" port port="8080" protocol="tcp" accept'},
    {"rich": RULE + 'source address="100.128.0.1" port port="8080" protocol="tcp" accept'},
    {"rich": "\n\trule accept"},
    {"rich": '\n\trule priority="-5" service name="http-alt" log prefix="drop it" level="info" limit value="1/m" accept limit value="9/s" burst=5',
     "services": {"http-alt": "  ports: 8080/tcp"}},
    {"rich": '\n\trule protocol value="tcp" accept'},
    {"rich": '\n\trule source-port port="1234" protocol="tcp" accept'},
    {"forwards": FORWARD.format(80, "tcp", 8080, "")},
])
def test_other_ways_to_open_a_port(audit, zone):
    r = audit("--only", "host", listen=LISTENING, **zone)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "allows 8080/tcp" in r.stdout
    quiet = audit("--only", "host", **zone)
    assert quiet.returncode == 0 and "NOTE" in quiet.stdout, quiet.stdout + quiet.stderr


@pytest.mark.parametrize("zone", [
    {"protocols": "gre udp"},
    {"source_ports": "1234/udp"},
    {"rich": RULE + 'port port="8080" protocol="tcp" reject'},
    {"rich": RULE + 'port port="8080" protocol="tcp" log prefix="accept " drop'},
    {"rich": RULE + 'port port="8080" protocol="tcp" log prefix="accept "'},
    {"rich": RULE + 'port port="8080" protocol="udp" accept'},
    {"rich": RULE + 'port port="9000-9100" protocol="tcp" accept'},
    {"rich": RULE + 'protocol value="gre" accept'},
    {"rich": RULE + "masquerade"},
    {"rich": RULE + "mark set=0x1"},
    {"rich": RULE + 'source address="100.64.0.0/10" port port="8080" protocol="tcp" accept'},
    {"rich": '\n\trule family="ipv6" source address="fd7a:115c:a1e0::/48" port port="8080" protocol="tcp" accept'},
    {"rich": RULE + 'source address="100.64.0.0/10" destination address="100.103.44.48/32" port port="8080" protocol="tcp" accept'},
    {"rich": RULE + 'source address="10.42.0.0/16" accept'},
    {"rich": RULE + 'source address="100.64.0.0/10" forward-port port="80" protocol="tcp" to-port="8080" to-addr="10.42.1.7"'},
    {"forwards": FORWARD.format(80, "udp", 8080, "10.42.1.7")},
    {"forwards": FORWARD.format(8080, "tcp", 22, "10.42.1.7")},
])
def test_rules_that_do_not_expose_stalwart(audit, zone):
    r = audit("--only", "host", listen=LISTENING, **zone)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FAIL" not in r.stdout and "NOTE" not in r.stdout


@pytest.mark.parametrize("zone", [
    {"forwards": FORWARD.format(80, "tcp", 8081, "10.42.1.7").strip()},
    {"forwards": FORWARD.format(80, "tcp", 8081, "10.42.1.7")},
    {"forwards": FORWARD.format(22, "tcp", 2222, "192.168.1.5") + FORWARD.format("8000-8100", "tcp", "", "10.42.1.7")},
    {"forwards": FORWARD.format(80, "tcp", "8000-8100", "10.43.0.9")},
    {"forwards": FORWARD.format(443, "tcp", "", "10.42.1.8")},
    {"forwards": FORWARD.format(80, "tcp", 8446, "10.42.1.1")},  # the host's own cni0 address
    {"forwards": FORWARD.format(80, "tcp", 8080, "127.0.0.1")},
    {"forwards": FORWARD.format(80, "tcp", 8080, "192.168.0.7")},
    {"forwards": FORWARD.format(80, "tcp", 8446, "100.103.44.48"), "own": "100.103.44.48"},
    {"rich": RULE + 'forward-port port="80" protocol="tcp" to-port="8080" to-addr="10.42.1.7"'},
    {"rich": RULE + 'forward-port port="8000-8100" protocol="tcp" to-addr="10.42.1.7"'},
])
def test_forward_to_stalwart_fails(audit, zone):
    r = audit("--only", "host", **zone)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "can reach Stalwart" in r.stdout


@pytest.mark.parametrize("zone", [
    {"forwards": FORWARD.format(80, "tcp", 8080, "192.168.1.5")},
    {"rich": RULE + 'forward-port port="80" protocol="tcp" to-port="8080" to-addr="192.168.1.5"'},
])
def test_forward_to_another_host_is_a_note(audit, zone):
    r = audit("--only", "host", listen=LISTENING, **zone)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "NOTE" in r.stdout and "another host" in r.stdout


@pytest.mark.parametrize("zone", [
    {"ports": "http-alt/tcp"},
    {"forwards": "port=80"},
    {"forwards": FORWARD.format(80, "tcp", "http-alt", "10.42.1.7")},
    {"rich": RULE + 'port port="http-alt" protocol="tcp" accept'},
    {"rich": RULE + 'gadget name="x" accept'},
    {"rich": "\n\tgarbage accept"},
])
def test_rule_that_cannot_be_read_is_not_a_pass(audit, zone):
    r = audit("--only", "host", listen=LISTENING, **zone)
    assert r.returncode == 3, r.stdout + r.stderr
    assert "cannot check" in r.stderr


def test_default_zone_is_checked(audit):
    # An interface that no zone names is in the default zone.
    r = audit("--only", "host", default="internal", internal="8080/tcp", listen=LISTENING)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "cni0" not in r.stdout


@pytest.mark.parametrize("sources,code", [
    ("10.42.0.0/16 100.64.0.0/10", 0), ("10.42.0.0/16 192.168.0.0/24", 1), ("10.0.0.0/8", 1), ("ipset:x", 1)])
def test_source_zone_is_outside_only_with_outside_sources(audit, sources, code):
    r = audit("--only", "host", pods="", bridge="cni0", sources=sources, internal="8080/tcp", listen=LISTENING)
    assert r.returncode == code, r.stdout + r.stderr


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


@pytest.mark.parametrize("zone,scopes", [
    # cni0 in no zone, and the default zone holds the uplink by name.
    ({"pods": ""}, ["runtime", "permanent"]),
    # cni0 named in the default zone, and the uplink in no zone.
    ({"pods": "", "uplinks": "tailscale0 cni0"}, ["runtime", "permanent"]),
    ({"default": "internal", "uplinks": "tailscale0"}, ["runtime", "permanent"]),
    # Neither is in a zone.
    ({"pods": "", "uplinks": "tailscale0"}, ["runtime", "permanent"]),
    # Only one of the two configurations lost the cni0 rule.
    ({"permanent": {"pods": ""}}, ["permanent"]),
    ({"pods": "", "permanent": {"pods": "cni0"}}, ["runtime"]),
    # Interface names with a wildcard.
    ({"pods": "", "uplinks": "cni+ wlp3s0"}, ["runtime", "permanent"]),
    # A second uplink that no zone names.
    ({"default": "internal", "links": "wlp3s0 enp0s31f6 cni0"}, ["runtime", "permanent"]),
])
def test_pod_bridge_in_the_effective_zone_of_an_uplink_fails(audit, zone, scopes):
    r = audit("--only", "host", **zone)
    assert r.returncode == 1, r.stdout + r.stderr
    shared = re.findall(r"^FAIL  (\w+) zone \w+: the pod bridge cni0 shares", r.stdout, re.M)
    assert shared == scopes


@pytest.mark.parametrize("zone", [
    {"pods": "", "bridge": "cni0"},
    {"pods": "", "default": "internal"},  # the default zone holds only cni0
    {"uplinks": "tailscale0"},  # the uplink is in the default zone, cni0 is not
    {"uplinks": "wlp+", "default": "internal"},
    # NetworkManager names its uplink in the runtime configuration only.
    {"default": "internal", "permanent": {"uplinks": ""}},
])
def test_pod_bridge_in_a_zone_without_uplink_passes(audit, zone):
    r = audit("--only", "host", **zone)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("sources,code", [
    ("10.42.0.0/16", 1), ("10.42.1.0/24", 1), ("10.0.0.0/8", 1), ("10.40.0.0/14", 1),
    ("10.43.0.0/16", 0), ("10.44.0.0/14", 0), ("100.64.0.0/10", 0), ("192.168.0.0/24", 0)])
def test_pod_range_as_a_source_of_the_uplink_zone(audit, sources, code):
    r = audit("--only", "host", lan_sources=sources)
    assert r.returncode == code, r.stdout + r.stderr
    assert ("the pod range" in r.stdout) == bool(code)


def test_uplink_zone_that_accepts_everything_fails_without_a_listener(audit):
    # firewalld applies the target to forwarded packets too, so the LAN reaches the pods.
    r = audit("--only", "host", target="ACCEPT")
    assert r.returncode == 1 and "forwards the LAN to the pods" in r.stdout, r.stdout + r.stderr
    # The same target on a zone without an uplink forwards nothing from the LAN.
    r = audit("--only", "host", target="ACCEPT", uplinks="tailscale0", bridge="wlp3s0")
    assert "forwards the LAN to the pods" not in r.stdout, r.stdout + r.stderr


PODMAN = """10.88.0.0/16 dev podman0 proto kernel scope link src 10.88.0.1
fd00:88::/64 dev podman0 proto kernel metric 256 pref medium
fe80::/64 dev podman0 proto kernel metric 256 pref medium
192.168.50.0/24 via 10.88.0.9 dev podman0
"""
LOCAL_ZONES = [
    *({"local": name} for name in (
        "docker0", "docker_gwbridge", "br-1a2b3c4d5e6f", "virbr0", "virbr+", "podman0", "podman1", "cni-podman0",
        "lxcbr0", "lxdbr0", "incusbr0", "waydroid0", "docker0 virbr0")),
    {"local_sources": "10.88.0.0/16", "routes": PODMAN},
    {"local_sources": "10.88.0.0/16 fd00:88::/64", "routes": PODMAN},
]


@pytest.mark.parametrize("zone", LOCAL_ZONES)
@pytest.mark.parametrize("opening", [{}, {"local_target": "default", "local_ports": "8080/tcp"}])
def test_zone_with_only_local_containers_or_vms_is_a_note(audit, zone, opening):
    r = audit("--only", "host", listen=LISTENING, **zone, **opening)
    assert r.returncode == 0 and "FAIL" not in r.stdout, r.stdout + r.stderr
    for scope in ("runtime", "permanent"):
        assert f"NOTE  {scope} zone local holds local containers or VMs and no uplink" in r.stdout


@pytest.mark.parametrize("zone", LOCAL_ZONES)
def test_local_zone_that_also_holds_an_uplink_fails(audit, zone):
    r = audit("--only", "host", uplinks="tailscale0", **{**zone, "local": f"{zone.get('local', '')} wlp3s0".strip()})
    assert r.returncode == 1, r.stdout + r.stderr
    assert "zone local has target ACCEPT, so it also forwards the LAN to the pods" in r.stdout
    assert "no uplink" not in r.stdout


@pytest.mark.parametrize("zone", [
    # Interfaces that can hold the LAN's network card, or that nobody knows.
    *({"local": name} for name in ("br0", "br-lan", "br-+", "bond0", "eth0", "vir+", "docker0.5", "wg0", "docker0 br0")),
    # Sources that are not exactly the subnet of a local bridge.
    {"local_sources": "10.88.0.0/16"},
    *({"local_sources": source, "routes": PODMAN} for source in (
        "10.0.0.0/8", "192.168.0.0/24", "192.168.50.0/24", "fe80::/64", "10.88.0.0/16 192.168.0.0/24", "default")),
    # The LAN uses the same subnet as the bridge.
    {"local_sources": "10.88.0.0/16", "routes": PODMAN + "10.88.0.0/16 dev enp1s0 proto kernel scope link\n"},
])
def test_unknown_interface_or_source_counts_as_the_lan(audit, zone):
    r = audit("--only", "host", **zone)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "zone local has target ACCEPT" in r.stdout


def test_local_bridge_that_no_zone_names_does_not_make_the_default_zone_an_uplink_zone(audit):
    links = "wlp3s0 docker0 virbr0 cni0 tailscale0"
    r = audit("--only", "host", default="internal", links=links)
    assert r.returncode == 0, r.stdout + r.stderr
    # Without another interface there is no uplink to check.
    r = audit("--only", "host", uplinks="tailscale0", links="docker0 virbr0 cni0 tailscale0")
    assert r.returncode == 3 and "no uplink" in r.stderr, r.stdout + r.stderr


def test_rich_rule_for_local_containers_is_a_note(audit):
    rule = RULE + 'source address="10.88.0.0/16" port port="8080" protocol="tcp" accept'
    r = audit("--only", "host", listen=LISTENING, rich=rule, routes=PODMAN)
    assert r.returncode == 0 and "local containers or VMs only" in r.stdout, r.stdout + r.stderr
    assert audit("--only", "host", listen=LISTENING, rich=rule).returncode == 1


def test_no_uplink_cannot_check(audit):
    r = audit("--only", "host", uplinks="tailscale0", links="tailscale0 cni0")
    assert r.returncode == 3 and "no uplink" in r.stderr, r.stdout + r.stderr


def test_unreadable_interfaces_cannot_check(audit):
    audit()
    write_stub(audit.bindir, "ip", "echo 'no netlink' >&2; exit 1\n")
    r = invoke(audit.env, "--only", "host")
    assert r.returncode == 3 and "no netlink" in r.stderr, r.stdout + r.stderr


@pytest.mark.parametrize("ip,internal", [
    ("10.42.0.1", True), ("100.64.0.1", True), ("100.103.44.48", True), ("100.127.255.254", True),
    ("fd7a:115c:a1e0::1", True), ("100.20.0.1", False), ("100.63.0.1", False), ("100.128.0.1", False),
    ("10.43.0.1", False), ("110.42.0.1", False), ("203.0.113.9", False), ("2001:db8::1", False),
])
def test_alert_priority_pattern_matches_only_internal_addresses(ip, internal):
    record = (REPO / "docs/src/servers/stalwart-client-ip.md").read_text()
    webhook = next(block for block in re.findall(r"```json\n(.*?)```", record, re.S) if "X-Priority" in block)
    priority = json.loads(webhook)["httpHeaders"]["X-Priority"]
    assert bool(re.search(re.search(r'regexMatch "([^"]+)"', priority)[1], ip)) == internal


def test_one_network_policy_lets_only_home_proxy_reach_the_proxy_listener():
    yaml = pytest.importorskip("yaml")
    pages = [(REPO / "docs/src/servers" / name).read_text() for name in ("stalwart-client-ip.md", "stalwart-dcr.md")]
    policies = [yaml.safe_load(block) for page in pages for block in re.findall(r"```yaml\n(.*?)```", page, re.S)
                if "kind: NetworkPolicy" in block]
    # Policies add up, so a second one on either page would open what this one closes.
    assert len(policies) == 1
    spec = policies[0]["spec"]
    assert spec["podSelector"] == {"matchLabels": {"app": "stalwart"}} and spec["policyTypes"] == ["Ingress"]
    [rule] = spec["ingress"]
    assert rule["ports"] == [{"port": 8081}]
    assert rule["from"] == [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "home-proxy"}},
                             "podSelector": {"matchLabels": {"app": "home-proxy"}}}]


def test_administrator_locks_allow_the_tailnet_after_the_rollout():
    # The rollout moves the tailnet path to http-proxy, with the device's own address. A lock
    # without these ranges then locks the administrator out.
    page = (REPO / "docs/src/servers/stalwart-admin-hardening.md").read_text()
    ranges = {"100.64.0.0/10", "fd7a:115c:a1e0::/48"}
    values = [json.loads(value) for value in re.findall(r'allowedIps": (\{[^}]+\})', page)]
    assert len(values) == 2  # the password, and an API key that stays
    for value in values:
        assert ranges | {"10.42.0.0/16", "127.0.0.1", "::1"} == set(value)
    [rule] = re.findall(r'^    "1": \{"if": "(.*)", "then": "403"\}$', page, re.M)
    assert rule.startswith("listener == 'http-proxy' && !(")
    assert set(re.findall(r"is_ip_in_cidr\(remote_ip, '([^']+)'\)", rule)) == ranges
    # The commands must build the rule that the page shows.
    tailnet, paths, build = (re.search(rf'^{name}="(.*)"$', page, re.M)[1] for name in ("TAILNET", "PATHS", "RULE"))
    assert build.replace("$TAILNET", tailnet).replace("$PATHS", paths) == rule


def test_every_web_ui_sign_in_of_the_rollout_has_registered_clients():
    # Stalwart refuses a web UI sign-in on a hostname whose clients are not registered.
    servers = REPO / "docs/src/servers"
    hardening, record = ((servers / f"stalwart-{name}.md").read_text() for name in ("admin-hardening", "client-ip"))
    registered = set(re.search(r"^for base in (.*?); do$", hardening.replace("\\\n", ""), re.M)[1].split())
    assert registered == {"https://bihar.manatee-basking.ts.net:8445", "https://id.home.reilly.asia",
                          "http://localhost:18080"}
    rollout, before = record.split("### Before step 3")[0].split("## Rollout")[1], record.split("### Before step 3")[1]
    before = before.split("### Rollback")[0]
    assert set(re.findall(r"(https?://[^/`\s]+)/(?:admin|account)", rollout + before)) == registered
    # The prerequisite does not depend on the locks, so it comes before their table.
    assert before.index("stalwart-admin-hardening.md#0-prepare-operator") < before.index("| Lock |")
    assert "there is nothing to change" not in " ".join(before.split())


def caddy_global_options():
    record = (REPO / "docs/src/servers/stalwart-client-ip.md").read_text()
    blocks = re.findall(r"^ *```(\w*)\n(.*?)^ *```$", record, re.S | re.M)
    block = next(body for language, body in blocks if not language and "proxy_protocol" in body)
    return record, block.split("# in the *.home.reilly.asia site")[0]


def test_no_tailnet_traffic_reaches_caddy_around_the_proxy_header():
    # home-proxy runs Tailscale in userspace mode, which hands tailnet traffic to loopback. TCPForward
    # covers only TCP 443: HTTP/3 (UDP) and Caddy's admin API (TCP 2019) would arrive as 127.0.0.1.
    record, options = caddy_global_options()
    server = options.split("servers :443 {")[1]
    assert re.search(r"^\s*protocols h1 h2$", server, re.M)
    assert re.search(r"^\s*admin off$", options.split("servers :443 {")[0], re.M)
    step = " ".join(record.split("## Rollout")[1].split("### Before step 3")[0].split())
    assert "alt-svc" in step and ":2019/config/" in step


@pytest.mark.parametrize("name,start,end", [
    ("admin-hardening", "## What the locks leave open", "## Undo and rescue"),
    ("client-ip", "### Who can connect", "## Decision 3"),
])
def test_karnataka_pod_gap_names_both_tailnet_paths(name, start, end):
    page = (REPO / f"docs/src/servers/stalwart-{name}.md").read_text()
    section = page.split(start)[1].split(end)[0]
    bullet = " ".join(next(b for b in re.split(r"\n(?=- |\n)", section) if "home-proxy:443" in b).split())
    assert "8445" in bullet and "id.home.reilly.asia" in bullet
    assert "left open" in bullet and "home-proxy:443" in bullet and "other `*.home.reilly.asia`" in bullet
    # home-proxy is its own tailnet node, so bihar pods enter the tailnet to reach it too.
    assert "from a pod on either node" in bullet and "from a pod on karnataka" in bullet
    assert "karnataka's" in bullet and "bihar's `100.103.44.48`" in bullet and "left open for both" in bullet
