"""home-k3s/bihar/stalwart-token-policy: the policy record and the script that applies it.

A stub `stalwart-cli` keeps the registry in a JSON file.
"""
import json
import subprocess
import sys

import pytest
from conftest import REPO, write_stub

KIT = REPO / "home-k3s/bihar/stalwart-token-policy"
SCRIPT = KIT / "apply.py"
DOC = REPO / "docs/src/servers/stalwart-token-policy.md"

# The values of docs/src/servers/stalwart-token-policy.md (Lifetimes, Rate limits, Client values).
WANTED = {
    "OidcProvider": {
        "accessTokenExpiry": 900000,
        "refreshTokenExpiry": 1209600000,
        "idTokenExpiry": 300000,
        "userCodeExpiry": 600000,
        "authCodeExpiry": 600000,
        "clientMetadataDocuments": "disabled",
    },
    "Http": {
        "rateLimitAnonymous": {"count": 60, "period": 60000},
        "rateLimitAuthenticated": {"count": 300, "period": 60000},
    },
    "OAuthClient": {
        "frappe-life": {
            "description": "Frappe life hub (bihar)",
            "grantTypes": {"authorizationCode": True, "refreshToken": True},
            "scopes": {},
            "postLogoutRedirectUris": {},
            "redirectHost": "life.home.reilly.asia",
        },
        "spindle": {
            "description": "Matrix (reilly.asia)",
            "grantTypes": {"authorizationCode": True, "refreshToken": True},
            "scopes": {},
            "postLogoutRedirectUris": {},
            "redirectHost": "auth.reilly.asia",
        },
    },
}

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
    changes = json.loads(opt("--json"))
    # The registry writes a set as a map of its members, never as a list.
    for name in ("grantTypes", "scopes", "postLogoutRedirectUris", "redirectUris"):
        if name in changes and not (isinstance(changes[name], dict)
                                    and all(v is True for v in changes[name].values())):
            sys.exit("invalid " + name + ": a set is a map {member: true}")
    target.update(changes)
    if os.environ.get("IGNORE_UPDATES"):
        sys.exit(0)
elif [verb, kind] == ["create", "Action/ReloadSettings"]:
    json.loads(opt("--json"))
    if os.environ.get("FAIL_RELOAD"):
        sys.exit("reload failed")
    sys.exit(0)
else:
    sys.exit("unexpected: " + " ".join(args))
json.dump(state, open(path, "w"))
'''


@pytest.fixture
def server(tmp_path, stub_env):
    bindir, env = stub_env
    registry, log = tmp_path / "registry.json", tmp_path / "cli.log"
    registry.write_text(json.dumps({
        "OidcProvider": {
            "accessTokenExpiry": 3600000, "refreshTokenExpiry": 2592000000,
            "idTokenExpiry": 900000, "userCodeExpiry": 1800000, "authCodeExpiry": 600000,
            "clientMetadataDocuments": "disabled", "signatureAlgorithm": "es256",
        },
        "Http": {
            "rateLimitAnonymous": {"count": 100, "period": 60000},
            "rateLimitAuthenticated": {"count": 1000, "period": 60000},
        },
        "OAuthClient": {
            "a": {"clientId": "frappe-life", "description": "Frappe life hub (bihar)",
                  "grantTypes": {"authorizationCode": True, "refreshToken": True,
                                 "deviceCode": True},
                  "scopes": {}, "postLogoutRedirectUris": {}, "logo": "",
                  "redirectUris": {"https://life.home.reilly.asia/callback": True}},
            "c": {"clientId": "someone-else", "description": "Not ours",
                  "grantTypes": {"deviceCode": True}, "scopes": {"full": True}},
        },
    }))
    (tmp_path / "stub.py").write_text(STUB)
    write_stub(bindir, "stalwart-cli", f'exec "{sys.executable}" "{tmp_path}/stub.py" "$@"\n')

    class Fake:
        def state(self):
            return json.loads(registry.read_text())

        def calls(self):
            return log.read_text().splitlines() if log.exists() else []

        def run(self, *args):
            return subprocess.run([sys.executable, str(SCRIPT), *args], env=env,
                                  check=False, capture_output=True, text=True)

    env.update(REGISTRY=str(registry), CLI_LOG=str(log), PYTHONDONTWRITEBYTECODE="1",
               STALWART_USER="admin@example.test")
    env.pop("STALWART_TOKEN", None)
    fake = Fake()
    fake.env = env
    return fake


def test_dry_run_prints_the_doc_values_and_needs_no_cli(server, tmp_path):
    env = {"PATH": str(tmp_path / "empty"), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, str(SCRIPT), "--dry-run"], env=env,
                       check=False, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == WANTED
    assert server.calls() == []


def test_the_doc_states_the_same_values():
    doc = DOC.read_text()
    for field, value in WANTED["OidcProvider"].items():
        if isinstance(value, int):
            assert f"`{field}`" in doc and f"(`{value}`)" in doc
    assert '"clientMetadataDocuments": "disabled"' in doc
    assert '"rateLimitAnonymous": {"count": 60, "period": 60000}' in doc
    assert '"rateLimitAuthenticated": {"count": 300, "period": 60000}' in doc
    for spec in WANTED["OAuthClient"].values():
        assert f"`{spec['description']}`" in doc and f"`{spec['redirectHost']}`" in doc
    assert "stalwart-token-policy/apply.py" in doc
    assert "decided, not applied" in doc


def test_apply_updates_only_the_differences_then_reloads_and_verifies(server):
    r = server.run()
    assert r.returncode == 0, r.stdout + r.stderr
    # The rollback record comes first and shows the old values.
    assert "3600000" in r.stdout and '"deviceCode"' in r.stdout
    state = server.state()
    for kind in ("OidcProvider", "Http"):
        for field, value in WANTED[kind].items():
            assert state[kind][field] == value
    assert state["OidcProvider"]["signatureAlgorithm"] == "es256"
    client = state["OAuthClient"]["a"]
    assert client["grantTypes"] == {"authorizationCode": True, "refreshToken": True}
    assert client["redirectUris"] == {"https://life.home.reilly.asia/callback": True}
    assert state["OAuthClient"]["c"]["grantTypes"] == {"deviceCode": True}
    assert "spindle: not registered" in r.stdout
    assert "OidcProvider: set accessTokenExpiry, refreshTokenExpiry, idTokenExpiry, userCodeExpiry" \
        in r.stdout
    assert "clientMetadataDocuments" not in r.stdout.split("OidcProvider: set")[1].split("\n")[0]
    assert "OAuthClient frappe-life: set grantTypes" in r.stdout
    calls = server.calls()
    assert [c for c in calls if c.startswith("update")] == [
        "update OidcProvider --json", "update Http --json", "update OAuthClient a"]
    last_update = max(i for i, c in enumerate(calls) if c.startswith("update"))
    reload_at = calls.index("create Action/ReloadSettings --json")
    assert reload_at > last_update
    assert any(c.startswith("get") for c in calls[reload_at:])  # read again after the reload


def test_a_second_run_changes_nothing_but_still_reloads(server):
    assert server.run().returncode == 0
    state, before = server.state(), len(server.calls())
    r = server.run()
    assert r.returncode == 0, r.stdout + r.stderr
    new = server.calls()[before:]
    assert not [c for c in new if c.startswith("update")]
    assert "create Action/ReloadSettings --json" in new
    assert server.state() == state


def test_a_failed_reload_is_retried_by_the_next_run(server):
    server.env["FAIL_RELOAD"] = "1"
    r = server.run()
    assert r.returncode == 1
    assert "stalwart-cli create Action/ReloadSettings failed" in r.stderr
    assert server.state()["Http"] == WANTED["Http"]  # stored, but not loaded
    del server.env["FAIL_RELOAD"]
    before = len(server.calls())
    r = server.run()
    assert r.returncode == 0, r.stdout + r.stderr
    new = server.calls()[before:]
    assert not [c for c in new if c.startswith("update")]
    assert "create Action/ReloadSettings --json" in new


def test_a_set_is_written_as_a_map_and_an_emptied_set_is_sent(server, tmp_path):
    registry = tmp_path / "registry.json"
    state = server.state()
    state["OAuthClient"]["a"]["scopes"] = {"full": True}
    state["OAuthClient"]["a"]["postLogoutRedirectUris"] = {"https://life.home.reilly.asia/": True}
    registry.write_text(json.dumps(state))
    r = server.run()
    assert r.returncode == 0, r.stdout + r.stderr
    client = server.state()["OAuthClient"]["a"]
    assert client["scopes"] == {} and client["postLogoutRedirectUris"] == {}
    assert "set grantTypes, scopes, postLogoutRedirectUris" in r.stdout


def test_sets_that_match_in_any_order_are_left_alone(server, tmp_path):
    registry = tmp_path / "registry.json"
    state = server.state()
    state["OAuthClient"]["a"]["grantTypes"] = {"refreshToken": True, "authorizationCode": True}
    registry.write_text(json.dumps(state))
    assert server.run().returncode == 0
    assert "OAuthClient frappe-life: no change" in server.run().stdout


def test_a_value_the_server_does_not_keep_is_reported(server):
    server.env["IGNORE_UPDATES"] = "1"
    r = server.run()
    assert r.returncode == 3
    assert "OidcProvider.accessTokenExpiry" in r.stderr
    assert "OAuthClient frappe-life.grantTypes" in r.stderr


def test_a_foreign_redirect_host_is_reported_not_changed(server, tmp_path):
    registry = tmp_path / "registry.json"
    state = server.state()
    state["OAuthClient"]["a"]["redirectUris"] = {"https://evil.example/cb": True}
    registry.write_text(json.dumps(state))
    r = server.run()
    assert r.returncode == 3
    assert "redirectUris (only host life.home.reilly.asia)" in r.stderr
    assert server.state()["OAuthClient"]["a"]["redirectUris"] == {"https://evil.example/cb": True}


def test_an_empty_redirect_set_is_reported(server, tmp_path):
    registry = tmp_path / "registry.json"
    state = server.state()
    state["OAuthClient"]["a"]["redirectUris"] = {}
    registry.write_text(json.dumps(state))
    r = server.run()
    assert r.returncode == 3
    assert "redirectUris (only host life.home.reilly.asia)" in r.stderr


@pytest.mark.parametrize("logo,reported", [
    ("https://example.test/logo.png", True),
    ("data:image/png;base64,AAAA", False),
    ("", False),
])
def test_a_logo_that_is_not_a_data_image_is_reported(server, tmp_path, logo, reported):
    registry = tmp_path / "registry.json"
    state = server.state()
    state["OAuthClient"]["a"]["logo"] = logo
    registry.write_text(json.dumps(state))
    r = server.run()
    assert r.returncode == (3 if reported else 0), r.stdout + r.stderr
    assert ("OAuthClient frappe-life.logo" in r.stderr) is reported
    assert server.state()["OAuthClient"]["a"]["logo"] == logo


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
