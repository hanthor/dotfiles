"""ccleft -> Life Hub ingest: frozen semantics, UTC normalization, dedupe.

Pure-function tests only: no hub, no network. The hub write path is
exercised with --dry-run against the checked-in fixture.
"""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
INGEST = REPO / "home-k3s" / "ccleft-ingest" / "ingest.py"
FIXTURE = REPO / "home-k3s" / "ccleft-ingest" / "fixture-readings.json"

spec = importlib.util.spec_from_file_location("ccleft_ingest", INGEST)
ingest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ingest)


def reading(**kw):
    base = {"provider": "claude", "account": "0123456789abcdef",
            "agents": ["duet-jreilly"], "state": "ok",
            "fetched_at": "2026-12-18T16:00:00Z", "stale": False,
            "windows": [{"id": "seven_day", "binding": True,
                         "used_pct": 12, "remaining_pct": 88,
                         "resets_at": "2026-12-23T23:00:00Z"}]}
    base.update(kw)
    return base


def test_fixture_dry_run():
    r = subprocess.run([sys.executable, str(INGEST), "--readings",
                        str(FIXTURE), "--host", "karnataka", "--dry-run"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["errors"] == 0 and len(out["created"]) == 2


def test_limited_binding_window_is_frozen():
    rows = ingest.rows_from_readings([reading(state="limited")], "karnataka")
    assert rows[0]["frozen"] == 1 and rows[0]["binding"] == 1


def test_nonbinding_window_is_not_frozen():
    # A model-scoped cap (binding=False) is not an account cap.
    rd = reading(state="limited", windows=[
        {"id": "seven_day", "binding": True, "used_pct": 100,
         "remaining_pct": 0},
        {"id": "seven_day_opus", "binding": False, "used_pct": 100,
         "remaining_pct": 0}])
    rows = ingest.rows_from_readings([rd], "karnataka")
    assert [r["frozen"] for r in rows] == [1, 0]


def test_stale_and_rate_limited_are_never_frozen():
    stale = ingest.rows_from_readings(
        [reading(state="limited", stale=True)], "karnataka")
    assert stale[0]["frozen"] == 0 and stale[0]["stale"] == 1
    rl = ingest.rows_from_readings(
        [{"provider": "kiro", "state": "rate_limited", "cause": "http_429",
          "fetched_at": "2026-12-18T16:00:00Z", "stale": True,
          "windows": []}], "karnataka")
    assert rl[0]["frozen"] == 0 and rl[0]["agent"] == "kiro"  # fallback map


def test_timestamps_normalized_to_utc():
    # karnataka is UTC+05:30; a local-offset fetched_at must not be stored
    # as naive local time (that would skew every burn-rate computation).
    rd = reading(fetched_at="2026-12-18T21:30:00.123+05:30")
    rows = ingest.rows_from_readings([rd], "karnataka")
    assert rows[0]["fetched_at"] == "2026-12-18 16:00:00"
    assert rows[0]["dedupe_key"].endswith("2026-12-18 16:00:00")


def test_batch_duplicates_collapse():
    rows = ingest.rows_from_readings([reading(), reading()], "karnataka")
    made, skipped, errors = ingest.push(rows, dry=True)
    assert len(made) == 1 and skipped == 1 and errors == 0


def test_empty_or_malformed_input_fails_loudly():
    for bad in ([], {"readings": []}, [{"state": "ok"}],
                [reading(fetched_at="")]):
        try:
            ingest.rows_from_readings(bad, "karnataka")
        except ValueError:
            continue
        raise AssertionError(f"accepted malformed input: {bad!r}")


def test_seed_dry_run_is_idempotent_shaped():
    r = subprocess.run([sys.executable, str(INGEST), "--seed", "--dry-run"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert len(out["created"]) == 5 and out["errors"] == 0
