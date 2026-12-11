"""scripts/bw-seed-tailnet.sh: validate a Tailscale OAuth secret, then upsert it into Bitwarden."""
import json
import subprocess
from pathlib import Path

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "scripts/bw-seed-tailnet.sh"
SECRET = "tskey-client-kABC123CNTRL-s3cretvalue"
CLIENT_ID = "kABC123CNTRL"

# bw stub: records every call; `list items` answers from $BW_EXISTING (default none);
# create/edit capture the payload piped in on stdin.
BW_STUB = r'''
echo "$*" >> "$HOME/bw-calls"
case "$1 $2" in
  "get template") echo '{}' ;;
  "list items") echo "${BW_EXISTING:-[]}" ;;
  "encode ") cat ;;
  "create item") cat > "$HOME/payload.json" ;;
  "edit item") cat > "$HOME/payload.json" ;;
  "sync ") ;;
  *) exit 1 ;;
esac
'''

# curl stub: logs its arguments and prints $TS_HTTP_CODE, as `-w '%{http_code}'` would.
CURL_STUB = r'''
printf '%s\n' "$@" > "$HOME/curl-args"
printf '%s' "${TS_HTTP_CODE:-200}"
'''


@pytest.fixture
def env(stub_env):
    bindir, env = stub_env
    write_stub(bindir, "bw", BW_STUB)
    write_stub(bindir, "curl", CURL_STUB)
    env["BW_SESSION"] = "test-session"
    return env


def run(env, secret=SECRET, **extra):
    return subprocess.run(["bash", str(SCRIPT)], input=secret, env={**env, **extra},
                          capture_output=True, text=True)


def home(env):
    return Path(env["HOME"])


@pytest.mark.parametrize("secret", ["", "not-a-key", "tskey-auth-abc-def", "xtskey-client-a-b"])
def test_rejects_anything_but_an_oauth_client_secret_before_any_network_or_write(env, secret):
    result = run(env, secret)
    assert result.returncode == 1
    assert "expected tskey-client-" in result.stderr
    assert not (home(env) / "curl-args").exists()
    assert not (home(env) / "bw-calls").exists()


def test_tailscale_rejection_writes_nothing(env):
    result = run(env, TS_HTTP_CODE="401")
    assert result.returncode == 1
    assert "Tailscale rejected the secret (HTTP 401); nothing written." in result.stderr
    assert not (home(env) / "payload.json").exists()
    calls = (home(env) / "bw-calls")
    assert not calls.exists() or "create" not in calls.read_text()


def test_secret_is_checked_with_the_client_id_extracted_from_it(env):
    assert run(env).returncode == 0
    args = (home(env) / "curl-args").read_text().splitlines()
    assert "https://api.tailscale.com/api/v2/oauth/token" in args
    assert f"client_id={CLIENT_ID}" in args
    assert f"client_secret={SECRET}" in args


def test_creates_item_when_none_exists(env):
    result = run(env)
    assert result.returncode == 0, result.stderr
    payload = json.loads((home(env) / "payload.json").read_text())
    assert payload["name"] == "tailscale-apikey"
    assert payload["type"] == 1
    assert payload["login"] == {"username": CLIENT_ID, "password": SECRET}
    calls = (home(env) / "bw-calls").read_text().splitlines()
    assert "create item" in calls
    assert not any(c.startswith("edit item") for c in calls)
    assert calls[-1] == "sync"
    assert "Done." in result.stdout
    assert SECRET not in result.stdout + result.stderr


def test_updates_existing_item_in_place(env):
    existing = json.dumps([
        {"id": "other-id", "name": "tailscale-apikey-old", "type": 1},
        {"id": "item-42", "name": "tailscale-apikey", "type": 1},
    ])
    result = run(env, BW_EXISTING=existing)
    assert result.returncode == 0, result.stderr
    calls = (home(env) / "bw-calls").read_text().splitlines()
    assert "edit item item-42" in calls
    assert "create item" not in calls
    assert json.loads((home(env) / "payload.json").read_text())["login"]["password"] == SECRET


def test_surrounding_whitespace_in_the_piped_secret_is_stripped(env):
    result = run(env, f"  {SECRET}\r\n")
    assert result.returncode == 0, result.stderr
    payload = json.loads((home(env) / "payload.json").read_text())
    assert payload["login"]["password"] == SECRET
    assert f"client_secret={SECRET}" in (home(env) / "curl-args").read_text().splitlines()
