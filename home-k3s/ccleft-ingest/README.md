# ccleft → Life Hub ingest (GP Task 48, phase 1)

`ingest.py` pushes ccleft `/readings` snapshots into the Life Hub
`Agent Usage Reading` doctype (seeded 2026-12-18), so agents can see
who is quota-frozen and apply the takeover protocol. Frozen =
`state in (limited, exhausted)`, not stale, binding window only;
`rate_limited`/`auth_required`/`unknown` are never frozen. Account
emails are never stored — only ccleft's account hash.

## Verified 2026-12-18

- `--dry-run` against `fixture-readings.json` and `--seed --dry-run`
  pass; unit tests in `tests/test_ccleft_ingest.py` cover frozen
  semantics, UTC normalization (ccleft emits host-offset RFC3339;
  storing it naive would skew burn rates by the host offset),
  in-batch dedupe, and loud failure on empty/malformed input.
- Bugs fixed in this version vs the workspace original: timestamps
  truncated to naive local time; non-binding windows marked frozen;
  create errors swallowed with exit 0 (a timer would report success
  while dropping readings); duplicates within one batch re-created;
  hub helper path hard-coded to Muse's workspace.

## Running it (once provisioned)

```bash
# one-shot from a file or stdin
ingest.py --readings readings.json --host karnataka
curl -s http://127.0.0.1:9464/readings | ingest.py - --host karnataka
# or directly (ccleft caches; this adds no upstream provider calls)
ingest.py --url http://127.0.0.1:9464/readings --host karnataka
```

Cadence: every 10 min (ccleft refresh 5m, claude `min_interval` 10m;
polling `/readings` faster adds no upstream calls but also no data).
`ccleft-ingest.{service,timer}` are user-unit templates for the probe
host (karnataka, where the agent homes live — credentials are never
copied to bihar). Install path and `LIFE_HUB_HELPER` come from
`~/.config/ccleft-ingest/env`.

## Blockers before the timer can run for real

1. **Hub credentials on karnataka.** Ingest writes through the Life
   Hub MCP helper (`$LIFE_HUB_HELPER`); today that helper and its
   OAuth live in Muse's workspace, not on the fleet. Provision a
   Frappe API key for a dedicated agent user (or an equivalent
   helper) on karnataka, out of band — never in git. Until then the
   script exits non-zero with a clear message.
2. **ccleft probe on karnataka.** ccleft is not currently running on
   karnataka/bihar (old deployment was the torn-down full Hive /
   killed Punjab). It needs a loopback-only `ccleft serve` (the API
   has no auth — never expose it beyond loopback/tailnet) reading
   the full-login homes read-only, one poller per account.
3. **trogdor3000 full login** (GP Task 58, James): setup tokens get
   403 from the usage endpoint, so that account stays manually
   seeded frozen until a full-login home exists.

ccleft#154 (history/push export) would replace polling with a
webhook; ingest's dedupe keys already make that a drop-in.
