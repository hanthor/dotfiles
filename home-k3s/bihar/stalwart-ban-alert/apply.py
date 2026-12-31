#!/usr/bin/env python3
"""Create or update the auto-ban alert: the WebHook in webhook.json.

Guide: docs/src/servers/stalwart-client-ip.md, decision 3

  apply.py --dry-run   print the object, without the topic; no server, CLI or credential
  apply.py             create it, or change what differs, then read it back
  apply.py --test      post sample events to the ntfy topic; no server or CLI

The ntfy topic comes from NTFY_TOPIC only, and is never printed. stalwart-cli signs
in from its own STALWART_* variables. Set STALWART_USER (it asks for the password at
each command) or STALWART_TOKEN (an API key).

Settings are reloaded after a change. Until a reload succeeds, a local marker file
makes each later run on the same machine try it again.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_URL = "https://bihar.manatee-basking.ts.net:8445"
PLACEHOLDER = "<topic>"
# One internal and one public address of each kind that the priority rule must tell apart.
SAMPLES = (("10.42.0.1", 5), ("100.103.44.48", 5), ("203.0.113.9", 2), ("100.20.0.1", 2))


def wanted():
    return json.loads((HERE / "webhook.json").read_text())


def topic():
    value = os.environ.get("NTFY_TOPIC", "")
    # ntfy's own rule for topic names. The message must not quote the value.
    if not re.fullmatch(r"[-_A-Za-z0-9]{1,64}", value):
        sys.exit("NTFY_TOPIC is unset or is not an ntfy topic name (1 to 64 letters, "
                 "digits, - or _; not a URL). Nothing was done.")
    return value


def reload_marker():
    state = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
    return Path(state) / "stalwart-ban-alert.reload-pending"


def cli(secret, *args, hint=""):
    # Output is captured because an error can quote the object. The password prompt
    # still shows: stalwart-cli reads and writes it on the terminal device.
    result = subprocess.run(["stalwart-cli", *args], check=False, capture_output=True, text=True)
    errors = result.stderr.replace(secret, PLACEHOLDER)
    sys.stderr.write(errors)
    if result.returncode:
        message = f"stalwart-cli {' '.join(args[:2])} failed; nothing after it was done. {hint}"
        sys.exit(message.rstrip())
    return result.stdout


def send(secret, args, values):
    """Run create or update with the values in a file, so that the topic is not in argv."""
    with tempfile.NamedTemporaryFile("w", suffix=".json") as file:  # mode 0600
        json.dump(values, file)
        file.flush()
        cli(secret, *args, "--file", file.name)


def find(secret, url, fields):
    """The WebHook for this topic, or None. Other webhooks are not touched."""
    rows = cli(secret, "query", "WebHook", "--json", "--fields",
               ",".join(["id", "enable", *fields]))
    mine = [row for row in map(json.loads, rows.splitlines()) if row["url"] == url]
    if len(mine) > 1:
        sys.exit(f"{len(mine)} webhooks post to this topic: ids "
                 f"{', '.join(row['id'] for row in mine)}. Delete all but one first.")
    return mine[0] if mine else None


def apply(secret):
    if not (os.environ.get("STALWART_USER") or os.environ.get("STALWART_TOKEN")):
        sys.exit("Set STALWART_USER or STALWART_TOKEN first. Without one, stalwart-cli "
                 "opens a browser sign-in and saves a full-access session here.")
    os.environ.setdefault("STALWART_URL", DEFAULT_URL)

    want = wanted()
    want["url"] = want["url"].replace(PLACEHOLDER, secret)
    current = find(secret, want["url"], want)
    changes = {} if current is None else {k: v for k, v in want.items() if current.get(k) != v}
    pending = reload_marker()
    if current is None or changes:
        # Before the write: a write can reach the server and still report a failure.
        pending.parent.mkdir(parents=True, exist_ok=True)
        pending.touch()

    if current is None:
        send(secret, ["create", "WebHook"], want)
        print("WebHook: created")
    else:
        if changes:
            send(secret, ["update", "WebHook", current["id"]], changes)
        print(f"WebHook: {'set ' + ', '.join(changes) if changes else 'no change'}")

    if pending.exists():
        cli(secret, "create", "Action/ReloadSettings", "--json", "{}",
            hint="The WebHook may be saved but not loaded. Run this again on this "
                 "machine: it still reloads.")
        pending.unlink()
        print("Settings: reloaded")
        current = find(secret, want["url"], want)
    else:
        print("Settings: not reloaded, nothing changed. If a run on another machine "
              f"failed to reload, run: stalwart-cli --url {os.environ['STALWART_URL']} "
              "create Action/ReloadSettings --json '{}'")

    if current is None or any(current.get(k) != v for k, v in want.items()):
        sys.exit("The WebHook read back from the server does not match webhook.json.")
    if not current["enable"]:
        sys.exit("The WebHook matches, but it is disabled: no alert is sent. Enable it.")
    print("The server has the WebHook. Now run --test.")


def test(secret):
    hook = wanted()
    url = hook["url"].replace(PLACEHOLDER, secret)
    for address, priority in SAMPLES:
        body = {"events": [{"type": "security.scan-ban", "data": {"remoteIp": address}}]}
        request = urllib.request.Request(
            url, data=json.dumps(body).encode(),
            headers=hook["httpHeaders"] | {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=15):
                pass
        except OSError as error:
            # Only the status or the error class: the text can hold the URL.
            reason = getattr(error, "code", type(error).__name__)
            sys.exit(f"The test post for {address} failed: {reason}")
        print(f"{address}: priority {priority} expected")
    print(f"Sent {len(SAMPLES)} messages titled '{hook['httpHeaders']['X-Title']}', in the "
          "order above. In the ntfy app, the first two must be urgent (5) and the last "
          "two low (2). The messages show no address. This does not test Stalwart.")


def main():
    parser = argparse.ArgumentParser(description="Create or update the auto-ban alert.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true",
                      help="print the object, without the topic, and stop")
    mode.add_argument("--test", action="store_true",
                      help="post sample events to the topic and stop")
    args = parser.parse_args()

    if args.dry_run:
        print(json.dumps(wanted(), indent=2))
        return 0
    (test if args.test else apply)(topic())
    return 0


if __name__ == "__main__":
    sys.exit(main())
