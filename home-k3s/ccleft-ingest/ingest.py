#!/usr/bin/env python3
"""Push ccleft /readings snapshots into Life Hub 'Agent Usage Reading'.

Usage:
  ingest.py --readings readings.json [--host karnataka] [--dry-run]
  ingest.py --url http://127.0.0.1:9464/readings --host karnataka
  ingest.py --seed            # seed manual/self-report rows (idempotent)
  cat readings.json | ingest.py -

Identity: ccleft reading.agents[] (ccleft#155) wins; else provider fallback
map below. Account emails are never stored — only ccleft's account hash.
Frozen = state in (limited, exhausted), not stale, and the window is
binding (a model-scoped cap is not an account cap). rate_limited /
auth_required / unknown are never frozen.
Dedupe: dedupe_key = agent|provider|window_id|fetched_at_utc; existing
keys (most recent 500 rows) are skipped, and duplicates inside one batch
collapse. Timestamps are normalized to UTC before storage: ccleft emits
RFC3339 with the probing host's offset, and the hub stores naive UTC.
Exit status is non-zero if any row failed to create, so a timer/systemd
unit reports failure instead of silently dropping readings.

Hub access goes through the Life Hub MCP helper named by $LIFE_HUB_HELPER
(default: Muse's custom.life-hub client). On a fleet host that helper
does not exist yet — provisioning hub credentials there (Frappe API key
per agent user) is an operator step; this script fails loudly rather
than pretending to ingest. Never put hub credentials in this repo.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone

HELPER = os.environ.get(
    "LIFE_HUB_HELPER",
    os.path.expanduser("~/workspace/custom-connectors/custom.life-hub/bin/client.py"),
)
PROVIDER_AGENT = {"kiro": "kiro", "agy": "agy", "gemini": "agy", "muse": "muse"}
FROZEN_STATES = {"limited", "exhausted"}


def parse_ts(value):
    """RFC3339 (any offset, fractional secs ok) -> 'YYYY-MM-DD HH:MM:SS' UTC."""
    if not value:
        return ""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def hub(tool, args):
    if not os.path.isfile(HELPER):
        return {"isError": True,
                "err": f"Life Hub helper not found: {HELPER} "
                       "(set LIFE_HUB_HELPER; hub credentials are provisioned "
                       "out of band, never in git)"}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(args, f)
        path = f.name
    try:
        r = subprocess.run(["python3", HELPER, "call-tool", "--name", tool,
                            "--arguments-file", path],
                           capture_output=True, text=True, timeout=120)
    finally:
        os.unlink(path)
    try:
        return json.loads(r.stdout)
    except Exception:
        return {"isError": True, "raw": r.stdout[:500], "err": r.stderr[:500]}


def existing_keys():
    d = hub("list_documents", {"doctype": "Agent Usage Reading",
            "fields": ["dedupe_key"], "limit": 500,
            "order_by": "creation desc"})
    if d.get("isError"):
        raise RuntimeError(f"hub list_documents failed: {json.dumps(d)[:300]}")
    docs = d.get("structuredContent", {}).get("documents", [])
    return {x["dedupe_key"] for x in docs if x.get("dedupe_key")}


def rows_from_readings(readings, host):
    if isinstance(readings, dict):
        readings = readings.get("readings", [readings])
    if not isinstance(readings, list) or not readings:
        raise ValueError("no readings in input (empty or malformed document)")
    rows = []
    for rd in readings:
        if not isinstance(rd, dict) or not rd.get("provider"):
            raise ValueError(f"malformed reading: {json.dumps(rd)[:200]}")
        agents = rd.get("agents") or [
            PROVIDER_AGENT.get(rd["provider"], rd["provider"])]
        fetched = parse_ts(rd.get("fetched_at"))
        if not fetched:
            raise ValueError(f"reading without fetched_at: {rd['provider']}")
        windows = rd.get("windows") or [{}]
        for agent in agents:
            for w in windows:
                binding = 1 if w.get("binding") else 0
                # No-window readings (e.g. rate_limited) still record the
                # state; they are never frozen (state is not limited).
                frozen = 1 if (rd.get("state") in FROZEN_STATES
                               and not rd.get("stale")
                               and (binding or not w)) else 0
                key = f"{agent}|{rd['provider']}|{w.get('id', '')}|{fetched}"
                rows.append({
                    "agent": agent, "provider": rd["provider"],
                    "account_hash": rd.get("account") or "",
                    "state": rd.get("state", "unknown"),
                    "frozen": frozen,
                    "window_id": w.get("id", ""), "binding": binding,
                    "used_pct": w.get("used_pct"),
                    "remaining_pct": w.get("remaining_pct"),
                    "resets_at": parse_ts(w.get("resets_at")) or None,
                    "fetched_at": fetched,
                    "stale": 1 if rd.get("stale") else 0,
                    "source": "ccleft", "source_host": host,
                    "cause": rd.get("cause", ""), "dedupe_key": key,
                })
    return rows


SEED = [
    # James reported trogdor3000 exhausted 2026-12-18; no probe until task 58 login.
    dict(agent="duet-trogdor", provider="claude", state="limited", frozen=1,
         window_id="seven_day", binding=1, used_pct=100, remaining_pct=0,
         fetched_at="2026-12-18 11:47:00", source="manual",
         note="Manually frozen: James reported trogdor3000 exhausted 2026-12-18. "
              "No probe until full-login home (GP Task 58). resets_at unknown."),
    # Verified probe 2026-12-18: karnataka full-login home.
    dict(agent="duet-jreilly", provider="claude", state="ok", frozen=0,
         window_id="seven_day", binding=1, used_pct=10, remaining_pct=90,
         resets_at="2026-12-23 23:00:00", fetched_at="2026-12-18 09:11:00",
         source="manual", source_host="karnataka",
         note="Verified oauth/usage probe 2026-12-18 (10% weekly)."),
    dict(agent="kiro", provider="kiro", state="unknown", frozen=0,
         fetched_at="2026-12-18 11:47:00", source="self-report",
         note="Probe pending ccleft deploy on karnataka (key exists in hive-lite env)."),
    dict(agent="agy", provider="agy", state="unknown", frozen=0,
         fetched_at="2026-12-18 11:47:00", source="self-report",
         note="Gemini Ultra via agy; probe pending ccleft deploy (agy logged in karnataka)."),
    dict(agent="muse", provider="muse", state="unknown", frozen=0,
         fetched_at="2026-12-18 11:47:00", source="self-report",
         note="Muse app x2: no usage source yet (ccleft#141); self-report frozen manually."),
]


def push(rows, dry):
    """Returns (created_names, skipped_dupes, errors)."""
    seen = set() if dry else existing_keys()
    made, skipped, errors = [], 0, 0
    for row in rows:
        row.setdefault("dedupe_key",
                       f"{row['agent']}|{row['provider']}|"
                       f"{row.get('window_id', '')}|{row['fetched_at']}|"
                       f"{row['source']}")
        if row["dedupe_key"] in seen:
            skipped += 1
            continue
        seen.add(row["dedupe_key"])  # collapse duplicates within the batch
        if dry:
            made.append("(dry) " + row["dedupe_key"])
            continue
        d = hub("create_document",
                {"doctype": "Agent Usage Reading", "data": row})
        if d.get("isError"):
            errors += 1
            print("ERROR", row["dedupe_key"], json.dumps(d)[:300],
                  file=sys.stderr)
        else:
            made.append(d.get("structuredContent", {}).get("name"))
    print(json.dumps({"created": made, "skipped_dupes": skipped,
                      "errors": errors}))
    return made, skipped, errors


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--readings")
    ap.add_argument("readings_pos", nargs="?", help="readings file, or - for stdin")
    ap.add_argument("--url", help="ccleft /readings URL (loopback/tailnet only; "
                                  "the API has no auth)")
    ap.add_argument("--host", default="")
    ap.add_argument("--seed", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.seed:
            rows = [dict(r) for r in SEED]
        else:
            if a.url:
                with urllib.request.urlopen(a.url, timeout=30) as resp:
                    raw = resp.read().decode()
            elif (a.readings or a.readings_pos) and (a.readings or a.readings_pos) != "-":
                raw = open(a.readings or a.readings_pos).read()
            else:
                raw = sys.stdin.read()
            rows = rows_from_readings(json.loads(raw), a.host)
        _, _, errors = push(rows, a.dry_run)
    except Exception as e:  # timer must see failure, not a silent no-op
        print(f"ingest failed: {e}", file=sys.stderr)
        return 1
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
