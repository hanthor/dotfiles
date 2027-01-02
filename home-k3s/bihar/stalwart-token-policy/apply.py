#!/usr/bin/env python3
"""Apply policy.json to Stalwart's registry with stalwart-cli.

Guide: docs/src/servers/stalwart-token-policy.md ("Apply")

  apply.py --dry-run   print the wanted values; no server, CLI or credential
  apply.py             print the current values (the rollback record), change what
                       differs, reload the settings (on every run), then read them
                       again and check

stalwart-cli does the sign-in, from its own STALWART_* variables. Set STALWART_USER
(it asks for the password at each command) or STALWART_TOKEN (an API key). With
neither, this script stops: the CLI would open the browser and save a full-access
session on this computer.

Not done here: Frappe's Session Expiry, ending Frappe sessions, and the checks.
Exit: 0 done, 1 error, 3 stored or found, but not as wanted (see the messages).
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
DEFAULT_URL = "https://bihar.manatee-basking.ts.net:8445"
CLIENT_FIELDS = ("description", "grantTypes", "scopes", "postLogoutRedirectUris")
CLIENT_READ = ("id", "clientId", "description", "logo", "scopes", "grantTypes",
               "redirectUris", "postLogoutRedirectUris")


def wanted():
    return json.loads((HERE / "policy.json").read_text())


def cli(*args):
    # stderr stays on the terminal: the CLI writes its sign-in prompts there.
    result = subprocess.run(["stalwart-cli", *args], check=False, stdout=subprocess.PIPE, text=True)
    if result.returncode:
        sys.exit(f"stalwart-cli {' '.join(args[:2])} failed; nothing after it was done")
    return result.stdout


def read_singleton(kind, fields):
    return json.loads(cli("get", kind, "--json", "--fields", ",".join(fields)))


def read_clients():
    rows = cli("query", "OAuthClient", "--json", "--fields", ",".join(CLIENT_READ))
    return {row["clientId"]: row for row in map(json.loads, rows.splitlines()) if row}


def same(a, b):
    """Equal, where a set comes as a map of its members ({name: true}) or as a list."""
    def norm(v):
        if isinstance(v, dict) and v and all(x is True for x in v.values()):
            v = list(v)
        if v is None or (isinstance(v, (list, dict)) and not v):
            return []
        return sorted(v) if isinstance(v, list) else v
    return norm(a) == norm(b)


def update(label, target, current, values):
    """Send only the fields that differ."""
    changes = {k: v for k, v in values.items() if not same(current.get(k), v)}
    if changes:
        cli("update", *target, "--json", json.dumps(changes))
    print(f"{label}: {'set ' + ', '.join(changes) if changes else 'no change'}")


def problems(want):
    """What the server shows now that differs from the policy."""
    found = []
    for kind in ("OidcProvider", "Http"):
        current = read_singleton(kind, want[kind])
        found += [f"{kind}.{k}" for k, v in want[kind].items() if not same(current.get(k), v)]
    clients = read_clients()
    for client_id, spec in want["OAuthClient"].items():
        row = clients.get(client_id)
        if row is None:
            continue
        found += [f"OAuthClient {client_id}.{k}" for k in CLIENT_FIELDS
                  if not same(row.get(k), spec[k])]
        # Not fixed by this script: the full URI is the client's own, so change it by hand.
        uris = row.get("redirectUris") or []
        uris = list(uris) if not isinstance(uris, str) else [uris]
        if not uris or any(urlsplit(u).hostname != spec["redirectHost"] for u in uris):
            found.append(f"OAuthClient {client_id}.redirectUris (only host {spec['redirectHost']})")
        if row.get("logo") and not str(row["logo"]).startswith("data:image/"):
            found.append(f"OAuthClient {client_id}.logo (empty or a data:image/ URI)")
    return found


def main():
    parser = argparse.ArgumentParser(description="Apply policy.json to Stalwart.")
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
    os.environ.setdefault("STALWART_URL", DEFAULT_URL)

    # Step 1 of the guide: the values to put back on a rollback. Keep this output.
    current = {kind: read_singleton(kind, want[kind]) for kind in ("OidcProvider", "Http")}
    clients = read_clients()
    print("Current values, for the rollback:")
    print(json.dumps({**current, "OAuthClient": clients}, indent=2))

    for kind in ("OidcProvider", "Http"):
        update(kind, [kind], current[kind], want[kind])
    for client_id, spec in want["OAuthClient"].items():
        row = clients.get(client_id)
        if row is None:
            print(f"OAuthClient {client_id}: not registered, skipped")
            continue
        update(f"OAuthClient {client_id}", ["OAuthClient", row["id"]], row,
               {k: spec[k] for k in CLIENT_FIELDS})

    # Every run reloads: a run that stored the values but failed to reload leaves nothing
    # to differ on the next one, and the server would keep the old limits.
    cli("create", "Action/ReloadSettings", "--json", "{}")

    found = problems(want)
    if found:
        print("The server does not show the policy for: " + "; ".join(found), file=sys.stderr)
        return 3
    print("The server shows the policy. The policy is still not fully applied: set Frappe's "
          "Session Expiry, end the Frappe sessions and do the checks (see the guide).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
