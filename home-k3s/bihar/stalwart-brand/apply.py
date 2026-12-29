#!/usr/bin/env python3
"""Apply brand.json to Stalwart's registry with stalwart-cli.

Guide: docs/src/servers/stalwart-brand.md

  apply.py --dry-run   print the wanted values; no server, CLI or credential
  apply.py             change what differs, then check what the server shows

stalwart-cli does the sign-in, from its own STALWART_* variables. Set STALWART_USER
(it asks for the password at each command) or STALWART_TOKEN (an API key). With
neither, this script stops: the CLI would open the browser and save a full-access
session on this computer.
Exit: 0 done, 1 error, 3 stored, but the server does not show it all.
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_URL = "https://bihar.manatee-basking.ts.net:8445"
IMAGES = {"logo": "image/svg+xml", "icon": "image/png"}


def wanted():
    spec = json.loads((HERE / "brand.json").read_text())
    accent = spec["accents"][spec["accent"]]
    return {
        "Branding": spec["branding"] | {"accentColor": accent["light"],
                                        "accentColorDark": accent["dark"]},
        "Http": spec["http"],
        "OAuthClient": spec["oauthClients"],
    }


def cli(*args):
    # stderr stays on the terminal: the CLI writes its sign-in prompts there.
    result = subprocess.run(["stalwart-cli", *args], check=False, stdout=subprocess.PIPE, text=True)
    if result.returncode:
        sys.exit(f"stalwart-cli {' '.join(args[:2])} failed; nothing after it was done")
    return result.stdout


def update(label, target, current, values):
    """Send only the fields that differ. Return whether there were any."""
    changes = {k: v for k, v in values.items() if current.get(k) != v}
    if changes:
        cli("update", *target, "--json", json.dumps(changes))
    print(f"{label}: {'set ' + ', '.join(changes) if changes else 'no change'}")
    return bool(changes)


def not_shown(url, branding):
    """The wanted fields that the public pages do not get."""
    with urllib.request.urlopen(f"{url}/branding?domain=id.reilly.asia", timeout=15) as reply:
        public = json.load(reply)
    shown = public | (public.get("style") or {})
    return [k for k, v in branding.items()
            if (not shown.get(k) if k in IMAGES else shown.get(k) != v)]


def main():
    parser = argparse.ArgumentParser(description="Apply brand.json to Stalwart.")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the wanted values and stop")
    args = parser.parse_args()

    want = wanted()
    if args.dry_run:
        print(json.dumps(want, indent=2))
        return 0

    if not (os.environ.get("STALWART_USER") or os.environ.get("STALWART_TOKEN")):
        sys.exit("Set STALWART_USER or STALWART_TOKEN first. Without one, stalwart-cli "
                 "opens a browser sign-in and saves a full-access session here.")

    url = os.environ.setdefault("STALWART_URL", DEFAULT_URL).rstrip("/")
    branding = want["Branding"]
    for field, media_type in IMAGES.items():
        data = base64.b64encode((HERE / branding[field]).read_bytes()).decode()
        branding[field] = f"data:{media_type};base64,{data}"

    changed = False
    for kind in ("Branding", "Http"):
        current = json.loads(cli("get", kind, "--json", "--fields", ",".join(want[kind])))
        changed |= update(kind, [kind], current, want[kind])

    rows = cli("query", "OAuthClient", "--json", "--fields", "id,clientId,description")
    clients = {row["clientId"]: row for row in map(json.loads, rows.splitlines())}
    for client_id, name in want["OAuthClient"].items():
        if client_id not in clients:
            print(f"OAuthClient {client_id}: not registered, skipped")
            continue
        row = clients[client_id]
        changed |= update(f"OAuthClient {client_id}", ["OAuthClient", row["id"]],
                          row, {"description": name})

    if changed:
        cli("create", "Action/ReloadSettings", "--json", "{}")

    missing = not_shown(url, branding)
    if missing:
        print(f"Stored, but the public pages do not show: {', '.join(missing)}. Stalwart "
              "ignores the name, images and colours without an Enterprise licence.",
              file=sys.stderr)
        return 3
    print("The public pages show the brand.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
