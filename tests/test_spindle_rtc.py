"""The Spindle VPS kit must agree with itself on the MatrixRTC host and ports.

Clients get the auth URL from Spindle, the SFU URL from lk-jwt-service, both
through one Caddy site, then send media to ports that LiveKit binds, Compose
publishes and the operator opens in the OCI security list.
"""
import re
import tomllib
from urllib.parse import urlsplit

import yaml
from conftest import REPO

KIT = REPO / "docs/src/servers/spindle-vps"
CALL_HOST = "call.reilly.asia"
TCP_PORT = 30001
UDP_RANGE = (32700, 32767)


def read(name):
    return (KIT / name).read_text()


def services():
    return yaml.safe_load(read("compose.yaml"))["services"]


def livekit():
    return yaml.safe_load(read("livekit.yaml"))


def call_site():
    """Body of the Caddy site; its closing brace is the first unindented one."""
    site = re.search(rf"^{re.escape(CALL_HOST)} \{{\n(.*?)^\}}", read("Caddyfile"), re.MULTILINE | re.DOTALL)
    assert site, f"Caddyfile has no {CALL_HOST} site"
    return site[1]


def test_spindle_advertises_the_call_host():
    foci = tomllib.loads(read("spindle.base.toml"))["rtc"]["foci"]
    assert foci == [{"type": "livekit", "livekit_service_url": f"https://{CALL_HOST}"}]


def test_auth_service_sends_clients_to_the_call_host():
    url = urlsplit(services()["matrixrtc-auth"]["environment"]["LIVEKIT_URL"])
    assert (url.scheme, url.netloc) == ("wss", CALL_HOST)


def test_caddy_routes_the_call_host_to_auth_and_sfu():
    site = call_site()
    paths = re.search(r"^\s*@matrixrtc_auth path (.+)$", site, re.MULTILINE)
    assert paths and {"/sfu/get", "/get_token"} <= set(paths[1].split())
    routes = re.findall(r"handle( @\w+)? \{\s*reverse_proxy (\S+)\s*\}", site)
    assert routes == [
        (" @matrixrtc_auth", "matrixrtc-auth:8080"),
        ("", f"livekit:{livekit()['port']}"),
    ]
    assert {"matrixrtc-auth", "livekit"} <= services().keys()


def test_livekit_binds_the_media_ports():
    rtc = livekit()["rtc"]
    assert rtc["tcp_port"] == TCP_PORT
    assert (rtc["port_range_start"], rtc["port_range_end"]) == UDP_RANGE


def test_compose_publishes_exactly_the_media_ports():
    udp = "{}-{}".format(*UDP_RANGE)
    assert set(services()["livekit"]["ports"]) == {
        f"{TCP_PORT}:{TCP_PORT}/tcp",
        f"{udp}:{udp}/udp",
    }


def test_lockdown_lists_the_media_ports():
    listed = re.search(r"LiveKit ports: TCP (\d+); UDP (\d+)-(\d+)", read("lockdown.sh"))
    assert listed, "lockdown.sh does not list the LiveKit ports"
    assert tuple(map(int, listed.groups())) == (TCP_PORT, *UDP_RANGE)


def test_readme_lists_the_media_ports():
    listed = re.search(
        r"OCI security list allow TCP \*\*([\d, ]+)\*\* and UDP \*\*(\d+)[–-](\d+)\*\*", read("README.md")
    )
    assert listed, "README.md does not list the OCI ingress ports"
    assert {int(p) for p in listed[1].split(",")} == {80, 443, TCP_PORT}
    assert (int(listed[2]), int(listed[3])) == UDP_RANGE
