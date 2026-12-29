"""home-k3s/bihar/stalwart-brand: the brand record and the script that applies it.

A stub `stalwart-cli` keeps the registry in a JSON file, and a local HTTP server
stands in for the public /branding endpoint.
"""
import http.server
import json
import struct
import subprocess
import sys
import threading

import pytest
from conftest import REPO, write_stub

KIT = REPO / "home-k3s/bihar/stalwart-brand"
SCRIPT = KIT / "apply.py"

# Page backgrounds and minimum contrast from Stalwart v1.3.1 brand/color.rs. The
# server refuses an accent below this.
LIGHT_BACKGROUND, DARK_BACKGROUND, MIN_CONTRAST = "#f5f2ec", "#121213", 3.0

STUB = r'''
import json, os, sys
path = os.environ["REGISTRY"]
state = json.load(open(path))
args = sys.argv[1:]
with open(os.environ["CLI_LOG"], "a") as log:
    log.write(" ".join(args[:3]) + "\n")
opt = lambda name: args[args.index(name) + 1]
verb, kind = args[0], args[1]
if verb == "get":
    print(json.dumps({f: state[kind].get(f) for f in opt("--fields").split(",")}))
elif verb == "query":
    for ident, row in state[kind].items():
        print(json.dumps({"id": ident, **row}))
elif verb == "update":
    target = state[kind]
    if not args[2].startswith("--"):
        target = target[args[2]]
    target.update(json.loads(opt("--json")))
elif [verb, kind] == ["create", "Action/ReloadSettings"]:
    json.loads(opt("--json"))
else:
    sys.exit("unexpected: " + " ".join(args))
json.dump(state, open(path, "w"))
'''


def spec():
    return json.loads((KIT / "brand.json").read_text())


@pytest.fixture
def server(tmp_path, stub_env):
    """A fake Stalwart. Set .licensed to False for the Community edition."""
    bindir, env = stub_env
    registry, log = tmp_path / "registry.json", tmp_path / "cli.log"
    registry.write_text(json.dumps({
        "Branding": {}, "Http": {"redirectRoot": None},
        "OAuthClient": {
            "b": {"clientId": "frappe-life", "description": "old name"},
            "c": {"clientId": "someone-else", "description": "Not ours"},
        },
    }))
    (tmp_path / "stub.py").write_text(STUB)
    write_stub(bindir, "stalwart-cli", f'exec "{sys.executable}" "{tmp_path}/stub.py" "$@"\n')

    class Fake:
        licensed = True

        def state(self):
            return json.loads(registry.read_text())

        def calls(self):
            return log.read_text().splitlines() if log.exists() else []

        def run(self, *args):
            return subprocess.run([sys.executable, str(SCRIPT), *args], env=env,
                                  check=False, capture_output=True, text=True)

    fake = Fake()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            brand = fake.state()["Branding"]
            body = {"footerText": brand.get("footerText"), "links": []}
            if fake.licensed:
                body |= {"displayName": brand.get("displayName"),
                         "logo": "/branding/image/g/logo/0", "icon": "/branding/image/g/icon/0",
                         "style": {"accentColor": brand.get("accentColor"),
                                   "accentColorDark": brand.get("accentColorDark")}}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args):
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    env.update(REGISTRY=str(registry), CLI_LOG=str(log), PYTHONDONTWRITEBYTECODE="1",
               STALWART_URL=f"http://127.0.0.1:{httpd.server_port}",
               STALWART_USER="admin@example.test")
    env.pop("STALWART_TOKEN", None)
    fake.env = env
    yield fake
    httpd.shutdown()


def contrast(a, b):
    def luminance(color):
        c = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_record_has_the_agreed_values():
    s = spec()
    assert s["branding"]["displayName"] == "reilly.asia"
    assert s["http"]["redirectRoot"] == "/account"
    assert set(s["accents"]) == {"fern", "ocean", "clay", "ochre"}
    assert s["accent"] in s["accents"]
    assert s["oauthClients"]["frappe-life"].startswith("Frappe life hub")


@pytest.mark.parametrize("name", ["fern", "ocean", "clay", "ochre"])
def test_accents_pass_the_server_contrast_check(name):
    accent = spec()["accents"][name]
    assert contrast(accent["light"], LIGHT_BACKGROUND) >= MIN_CONTRAST
    assert contrast(accent["dark"], DARK_BACKGROUND) >= MIN_CONTRAST


def test_images_are_within_the_server_limits():
    icon = (KIT / spec()["branding"]["icon"]).read_bytes()
    assert icon.startswith(b"\x89PNG\r\n\x1a\n") and len(icon) <= 64 * 1024
    width, height = struct.unpack(">II", icon[16:24])
    assert width == height >= 128
    logo = (KIT / spec()["branding"]["logo"]).read_text()
    assert len(logo) <= 256 * 1024
    assert not any(bad in logo for bad in ("<script", "href", "url(", "<text"))


def test_dry_run_prints_the_record_and_needs_no_cli(server, tmp_path):
    env = {"PATH": str(tmp_path / "empty"), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, str(SCRIPT), "--dry-run"], env=env,
                       check=False, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    s, out = spec(), json.loads(r.stdout)
    accent = s["accents"][s["accent"]]
    assert out == {
        "Branding": s["branding"] | {"accentColor": accent["light"],
                                     "accentColorDark": accent["dark"]},
        "Http": s["http"],
        "OAuthClient": s["oauthClients"],
    }
    assert server.calls() == []


def test_apply_sets_everything_then_changes_nothing(server):
    r = server.run()
    assert r.returncode == 0, r.stdout + r.stderr
    state = server.state()
    assert state["Branding"]["displayName"] == "reilly.asia"
    assert state["Branding"]["accentColor"] == "#35664f"
    assert state["Branding"]["logo"].startswith("data:image/svg+xml;base64,")
    assert state["Branding"]["icon"].startswith("data:image/png;base64,")
    assert state["Http"]["redirectRoot"] == "/account"
    assert state["OAuthClient"]["b"]["description"] == spec()["oauthClients"]["frappe-life"]
    assert state["OAuthClient"]["c"]["description"] == "Not ours"
    assert "spindle: not registered" in r.stdout
    assert any(c.startswith("create Action/ReloadSettings") for c in server.calls())

    before = len(server.calls())
    r = server.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [c for c in server.calls()[before:] if c.split()[0] in ("update", "create")]
    assert server.state() == state


def test_unlicensed_server_is_reported_not_called_a_success(server):
    server.licensed = False
    r = server.run()
    assert r.returncode == 3
    assert "Enterprise" in r.stderr
    for field in ("displayName", "accentColor", "logo", "icon"):
        assert field in r.stderr
    assert "footerText" not in r.stderr


def test_cli_failure_stops_the_run(server, tmp_path):
    (tmp_path / "stub.py").write_text("import sys; sys.exit('401 unauthorized')")
    r = server.run()
    assert r.returncode == 1
    assert "401 unauthorized" in r.stderr


def test_no_credential_never_reaches_the_cli_browser_sign_in(server):
    # Without one, stalwart-cli signs in through OAuth and saves a full-access grant.
    del server.env["STALWART_USER"]
    r = server.run()
    assert r.returncode == 1
    assert "STALWART_USER" in r.stderr and "STALWART_TOKEN" in r.stderr
    assert server.calls() == []


def test_an_api_key_is_enough(server):
    del server.env["STALWART_USER"]
    server.env["STALWART_TOKEN"] = "temporary-key"
    r = server.run()
    assert r.returncode == 0, r.stdout + r.stderr
