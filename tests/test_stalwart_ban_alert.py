"""home-k3s/bihar/stalwart-ban-alert: the auto-ban WebHook and the script that applies it.

A stub `stalwart-cli` keeps the registry in a JSON file. Nothing reaches the network.
"""
import importlib.util
import json
import re
import subprocess
import sys
import urllib.error

import pytest
from conftest import REPO, write_stub

KIT = REPO / "home-k3s/bihar/stalwart-ban-alert"
SCRIPT = KIT / "apply.py"
RECORD = REPO / "docs/src/servers/stalwart-client-ip.md"
TOPIC = "test-topic-Sekr1t"

STUB = r'''
import json, os, stat, sys
path = os.environ["REGISTRY"]
state = json.load(open(path))
args = sys.argv[1:]
opt = lambda name: args[args.index(name) + 1]
entry = {"argv": args}
if "--file" in args:
    entry["file"] = opt("--file")
    entry["mode"] = stat.S_IMODE(os.stat(opt("--file")).st_mode)
    body = json.load(open(opt("--file")))
with open(os.environ["CLI_LOG"], "a") as log:
    log.write(json.dumps(entry) + "\n")
verb, kind = args[0], args[1]
fail = os.environ.get("FAIL_VERB")
once = os.environ.get("FAIL_ONCE")
if once and once == kind and not os.path.exists(path + ".failed"):
    open(path + ".failed", "w").close()
    sys.exit("refused once")
if verb == fail:
    # A server error can quote the value that it refused.
    print("refused: " + json.dumps(body if "--file" in args else state), file=sys.stderr)
    sys.exit(1)
if verb == "query":
    fields = opt("--fields").split(",")
    for ident, row in state.items():
        print(json.dumps({f: ident if f == "id" else row.get(f) for f in fields}))
elif [verb, kind] == ["create", "WebHook"]:
    if not os.environ.get("DROP_WRITES"):
        state["new%d" % len(state)] = {"enable": True, **body}
elif [verb, kind] == ["update", "WebHook"]:
    state[args[2]].update(body)
elif [verb, kind] != ["create", "Action/ReloadSettings"]:
    sys.exit("unexpected: " + " ".join(args))
json.dump(state, open(path, "w"))
'''

OTHER = {"url": "https://example.test/other", "enable": True, "events": {"auth.success": True},
         "eventsPolicy": "include", "httpHeaders": {"X-Title": "other"}}


def record_object():
    text = RECORD.read_text().split("## Decision 3")[1]
    return json.loads(text.split("```json\n")[1].split("```")[0])


@pytest.fixture
def server(tmp_path, stub_env):
    bindir, env = stub_env
    registry, log = tmp_path / "registry.json", tmp_path / "cli.log"
    registry.write_text(json.dumps({"other": OTHER}))
    (tmp_path / "stub.py").write_text(STUB)
    write_stub(bindir, "stalwart-cli", f'exec "{sys.executable}" "{tmp_path}/stub.py" "$@"\n')
    env.update(REGISTRY=str(registry), CLI_LOG=str(log), PYTHONDONTWRITEBYTECODE="1",
               STALWART_USER="admin@example.test", NTFY_TOPIC=TOPIC,
               XDG_STATE_HOME=str(tmp_path / "state"))
    env.pop("STALWART_TOKEN", None)

    class Fake:
        def state(self):
            return json.loads(registry.read_text())

        def set(self, state):
            registry.write_text(json.dumps(state))

        def calls(self):
            return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []

        def writes(self, since=0):
            return [c["argv"][:2] for c in self.calls()[since:] if c["argv"][0] != "query"]

        def run(self, *args):
            return subprocess.run([sys.executable, str(SCRIPT), *args], env=env,
                                  check=False, capture_output=True, text=True)

    fake = Fake()
    fake.env = env
    return fake


def ours(state):
    return [row for row in state.values() if row["url"] == f"https://ntfy.sh/{TOPIC}"]


def assert_topic_hidden(result, server):
    assert TOPIC not in result.stdout + result.stderr
    assert all(TOPIC not in " ".join(c["argv"]) for c in server.calls())


def test_object_file_matches_the_decision_record():
    assert json.loads((KIT / "webhook.json").read_text()) == record_object()


def test_dry_run_needs_no_server_cli_credential_or_topic(tmp_path):
    env = {"PATH": str(tmp_path / "empty"), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, str(SCRIPT), "--dry-run"], env=env,
                       check=False, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == record_object()


def test_dry_run_keeps_the_placeholder_when_the_topic_is_set(server):
    r = server.run("--dry-run")
    assert json.loads(r.stdout)["url"] == "https://ntfy.sh/<topic>"
    assert_topic_hidden(r, server)
    assert server.calls() == []


def test_create_then_no_change(server):
    r = server.run()
    assert r.returncode == 0, r.stdout + r.stderr
    [hook] = ours(server.state())
    assert hook == {"enable": True, **record_object(), "url": f"https://ntfy.sh/{TOPIC}"}
    assert server.state()["other"] == OTHER
    assert server.writes() == [["create", "WebHook"], ["create", "Action/ReloadSettings"]]
    assert server.calls()[-1]["argv"][0] == "query", "the object is read back"
    assert_topic_hidden(r, server)

    before, state = len(server.calls()), server.state()
    r = server.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert server.writes(before) == [] and server.state() == state
    assert_topic_hidden(r, server)


def test_the_object_file_is_private_and_removed(server):
    assert server.run().returncode == 0
    [call] = [c for c in server.calls() if "file" in c]
    assert call["mode"] == 0o600
    assert not (REPO / call["file"]).exists()


def test_only_the_differing_field_is_updated(server):
    hook = {"enable": True, **record_object(), "url": f"https://ntfy.sh/{TOPIC}",
            "events": {"security.scan-ban": True}}
    server.set({"other": OTHER, "mine": hook})
    r = server.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert server.writes() == [["update", "WebHook"], ["create", "Action/ReloadSettings"]]
    [update] = [c for c in server.calls() if c["argv"][0] == "update"]
    assert update["argv"][2] == "mine"
    assert "set events" in r.stdout
    assert server.state()["mine"]["events"] == record_object()["events"]
    assert server.state()["other"] == OTHER
    assert_topic_hidden(r, server)


@pytest.mark.parametrize("value", [None, "", "a/b", "has space", "x" * 65, "<topic>",
                                   "https://ntfy.sh/abc"])
def test_missing_or_malformed_topic_stops_before_the_cli(server, value):
    if value is None:
        del server.env["NTFY_TOPIC"]
    else:
        server.env["NTFY_TOPIC"] = value
    for args in ((), ("--test",)):
        r = server.run(*args)
        assert r.returncode == 1
        assert "NTFY_TOPIC" in r.stderr
        if value and value != "<topic>":
            assert value not in r.stdout + r.stderr
    assert server.calls() == []


def test_missing_credential_never_reaches_the_cli(server):
    del server.env["STALWART_USER"]
    r = server.run()
    assert r.returncode == 1
    assert "STALWART_USER" in r.stderr and "STALWART_TOKEN" in r.stderr
    assert server.calls() == []


@pytest.mark.parametrize("verb", ["query", "create"])
def test_cli_errors_are_shown_without_the_topic(server, verb):
    server.set({"other": OTHER, "old": {**OTHER, "url": f"https://ntfy.sh/{TOPIC}-old"}})
    server.env["FAIL_VERB"] = verb
    r = server.run()
    assert r.returncode == 1
    assert "refused" in r.stderr
    assert_topic_hidden(r, server)


def test_read_back_mismatch_fails(server):
    server.env["DROP_WRITES"] = "1"
    r = server.run()
    assert r.returncode == 1
    assert "read back" in r.stderr.lower()
    assert_topic_hidden(r, server)


def test_two_webhooks_for_the_topic_are_left_alone(server):
    hook = {**OTHER, "url": f"https://ntfy.sh/{TOPIC}"}
    server.set({"a": hook, "b": hook})
    r = server.run()
    assert r.returncode == 1
    assert server.writes() == []
    assert_topic_hidden(r, server)


def test_disabled_webhook_is_not_a_success(server):
    server.set({"mine": {**record_object(), "url": f"https://ntfy.sh/{TOPIC}", "enable": False}})
    r = server.run()
    assert r.returncode == 1
    assert "disabled" in r.stderr
    assert_topic_hidden(r, server)


def test_a_failed_reload_is_retried_on_the_next_run(server):
    server.env["FAIL_ONCE"] = "Action/ReloadSettings"
    r = server.run()
    assert r.returncode == 1
    assert "again" in r.stderr
    assert_topic_hidden(r, server)

    before = len(server.calls())
    r = server.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert server.writes(before) == [["create", "Action/ReloadSettings"]]

    before = len(server.calls())
    r = server.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert server.writes(before) == []


def test_a_run_without_a_change_says_that_it_did_not_reload(server):
    assert server.run().returncode == 0
    r = server.run()
    assert "not reloaded" in r.stdout
    assert "create Action/ReloadSettings" in r.stdout
    assert "--url https://bihar.manatee-basking.ts.net:8445" in r.stdout
    assert_topic_hidden(r, server)


# Each of these values, left on the server, would stop or hold back the alert.
@pytest.mark.parametrize("field,value", [
    ("level", "error"),
    ("lossy", True),
    ("throttle", 3600000),
    ("discardAfter", 0),
    ("timeout", 0),
    ("httpAuth", {"@type": "Bearer", "bearerToken": {"@type": "Value", "secret": "*"}}),
])
def test_a_setting_that_stops_delivery_is_put_back(server, field, value):
    good = record_object()
    server.set({"mine": {"enable": True, **good, "url": f"https://ntfy.sh/{TOPIC}",
                         field: value}})
    r = server.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"set {field}" in r.stdout
    assert server.state()["mine"][field] == good[field]
    assert server.writes() == [["update", "WebHook"], ["create", "Action/ReloadSettings"]]


def test_the_guide_gives_its_manual_commands_a_server_url(module):
    block = RECORD.read_text().split("### Apply it")[1].split("```bash\n")[1].split("```")[0]
    assert f"export STALWART_URL={module.DEFAULT_URL}\n" in block


@pytest.fixture
def module(monkeypatch):
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    spec = importlib.util.spec_from_file_location("stalwart_ban_alert", SCRIPT)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    monkeypatch.setenv("NTFY_TOPIC", TOPIC)
    monkeypatch.setattr(sys, "argv", ["apply.py", "--test"])
    return loaded


class Reply:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_test_posts_one_event_per_address(module, monkeypatch, capsys):
    sent = []
    monkeypatch.setattr(module.urllib.request, "urlopen",
                        lambda request, timeout: sent.append(request) or Reply())
    assert module.main() == 0

    wanted = record_object()["httpHeaders"]
    pattern = re.search(r'regexMatch "([^"]+)"', wanted["X-Priority"])[1]
    addresses = []
    for request in sent:
        assert request.full_url == f"https://ntfy.sh/{TOPIC}"
        headers = {k.lower(): v for k, v in request.header_items()}
        assert {k.lower(): v for k, v in wanted.items()}.items() <= headers.items()
        [event] = json.loads(request.data)["events"]
        assert event["type"] in record_object()["events"]
        addresses.append(event["data"]["remoteIp"])
    assert addresses == ["10.42.0.1", "100.103.44.48", "203.0.113.9", "100.20.0.1"]

    out = capsys.readouterr().out
    for address in addresses:
        assert f"{address}: priority {5 if re.search(pattern, address) else 2} expected" in out
    assert TOPIC not in out


@pytest.mark.parametrize("error", [
    urllib.error.HTTPError(f"https://ntfy.sh/{TOPIC}", 429, "Too Many Requests", {}, None),
    urllib.error.URLError(f"cannot reach https://ntfy.sh/{TOPIC}"),
])
def test_failed_post_does_not_print_the_topic(module, monkeypatch, capsys, error):
    def fail(request, timeout):
        raise error

    monkeypatch.setattr(module.urllib.request, "urlopen", fail)
    with pytest.raises(SystemExit) as stop:
        module.main()
    assert "failed" in str(stop.value)
    assert TOPIC not in str(stop.value) + "".join(capsys.readouterr())
