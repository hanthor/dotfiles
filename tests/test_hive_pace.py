"""Unit tests for the pacing fits in talos-k8s/hive/ops/scripts/hive-pace.sh.

hive-pace.sh runs its action on source (it reads kube state), so the two pure
decision functions -- compute() (per-provider burn-rate verdicts) and
kiro_budget() (Kiro credit budget verdict) -- are extracted by name with sed,
like hive-rotate.sh in test_hive_ops_lib.py, and run against a synthetic
pace-history.jsonl. No cluster, no network.
"""
import json
import subprocess

import pytest

from conftest import REPO

PACE = REPO / "talos-k8s/hive/ops/scripts/hive-pace.sh"
NOW = 1_800_000_000
H = 3600


def run_fn(name, history_rows, tmp_path, env=None, raw=None):
    """Source function `name` out of hive-pace.sh and run it on the history."""
    hist = tmp_path / "pace-history.jsonl"
    if raw is not None:
        hist.write_text(raw)
    elif history_rows is not None:
        hist.write_text("".join(json.dumps(r) + "\n" for r in history_rows))
    variables = {
        "HISTORY": str(hist), "NOW": NOW, "MIN_SAMPLES": 3, "MIN_SPAN_S": H,
        "DEADBAND": 0.25, "KIRO_LAST_ACT": str(tmp_path / "no-last-act"),
    }
    prelude = "; ".join(f'{k}="{v}"' for k, v in variables.items())
    script = (f'{prelude}; source <(sed -n "/^{name}() {{/,/^}}/p" "{PACE}"); {name}')
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                       timeout=30, env=env)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def series(provider, slot, pcts, step_s, reset, last_ts=NOW, **extra):
    """Rows ending at last_ts, one every step_s seconds, one per pct."""
    n = len(pcts)
    return [dict(ts=last_ts - (n - 1 - i) * step_s, provider=provider, slot=slot,
                 pct=p, reset=reset, **extra) for i, p in enumerate(pcts)]


# -- compute(): the per-(provider, slot) fit and verdict --------------------

def test_compute_without_history_file_is_empty(tmp_path):
    assert run_fn("compute", None, tmp_path) == {}


def test_compute_skips_blank_and_malformed_lines(tmp_path):
    rows = series("openai", "weekly", [10, 12, 14], H, NOW + 10 * H)
    raw = "\n  \nnot json\n" + "".join(json.dumps(r) + "\n" for r in rows)
    v = run_fn("compute", None, tmp_path, raw=raw)
    assert v["openai"]["slots"]["weekly"]["samples"] == 3


def test_compute_hot_when_burning_faster_than_allowed(tmp_path):
    # 40 -> 60 over 2h = 10 %/h; 40 pts left over 4h = 10 %/h allowed... push it
    # higher: 50 -> 70 over 2h = 10 %/h against 30 left / 10h = 3 %/h allowed.
    rows = series("anthropic", "weekly", [50, 60, 70], H, NOW + 10 * H)
    p = run_fn("compute", rows, tmp_path)["anthropic"]
    s = p["slots"]["weekly"]
    assert s["observed_rate"] == 10.0
    assert s["allowed_rate"] == 3.0
    assert s["hours_left"] == 10.0
    assert s["ratio"] == 3.33
    assert s["exhausts_in_h"] == 3.0
    assert p["verdict"] == "hot"
    assert p["pressure"] == 3.33
    assert p["binding_slot"] == "weekly"


def test_compute_cold_when_underburning(tmp_path):
    # 10 -> 12 over 2h = 1 %/h against 88 left / 10h = 8.8 %/h allowed.
    rows = series("google", "weekly", [10, 11, 12], H, NOW + 10 * H)
    p = run_fn("compute", rows, tmp_path)["google"]
    assert p["slots"]["weekly"]["ratio"] == 0.11
    assert p["verdict"] == "cold"


def test_compute_on_pace_inside_deadband(tmp_path):
    # 40 -> 50 over 2h = 5 %/h against 50 left / 10h = 5 %/h allowed.
    rows = series("openai", "weekly", [40, 45, 50], H, NOW + 10 * H)
    assert run_fn("compute", rows, tmp_path)["openai"]["verdict"] == "on-pace"


def test_compute_deadband_edge_is_on_pace(tmp_path):
    # Exactly 1.25 x allowed is still on-pace: hot needs strictly more.
    # allowed = 50/10 = 5 %/h, observed 6.25 %/h.
    rows = series("openai", "weekly", [37.5, 43.75, 50], H, NOW + 10 * H)
    p = run_fn("compute", rows, tmp_path)["openai"]
    assert p["pressure"] == 1.25
    assert p["verdict"] == "on-pace"


def test_compute_deadband_is_configurable(tmp_path):
    rows = series("openai", "weekly", [37.5, 43.75, 50], H, NOW + 10 * H)
    hist = tmp_path / "h.jsonl"
    hist.write_text("".join(json.dumps(r) + "\n" for r in rows))
    script = (f'HISTORY="{hist}"; NOW={NOW}; MIN_SAMPLES=3; MIN_SPAN_S={H}; DEADBAND=0.1; '
              f'source <(sed -n "/^compute() {{/,/^}}/p" "{PACE}"); compute')
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    assert json.loads(r.stdout)["openai"]["verdict"] == "hot"


def test_compute_learning_below_min_samples(tmp_path):
    rows = series("openai", "weekly", [10, 30], H, NOW + 10 * H)
    p = run_fn("compute", rows, tmp_path)["openai"]
    assert p["verdict"] == "learning"
    assert p["pressure"] is None
    assert "observed_rate" not in p["slots"]["weekly"]


def test_compute_learning_below_min_span(tmp_path):
    # Three points, but only 20 minutes of history: never guess a rate.
    rows = series("openai", "weekly", [10, 11, 12], 600, NOW + 10 * H)
    assert run_fn("compute", rows, tmp_path)["openai"]["verdict"] == "learning"


def test_compute_without_reset_has_no_allowed_rate(tmp_path):
    rows = series("openai", "weekly", [10, 20, 30], H, None)
    s = run_fn("compute", rows, tmp_path)["openai"]["slots"]["weekly"]
    assert s["allowed_rate"] is None and s["hours_left"] is None
    assert s["observed_rate"] == 10.0
    assert "ratio" not in s
    assert run_fn("compute", rows, tmp_path)["openai"]["verdict"] == "learning"


def test_compute_reset_in_the_past_has_no_allowed_rate(tmp_path):
    # hours_left <= 0.05 would divide by ~0: report no allowance instead.
    rows = series("openai", "weekly", [10, 20, 30], H, NOW + 60)
    s = run_fn("compute", rows, tmp_path)["openai"]["slots"]["weekly"]
    assert s["allowed_rate"] is None


def test_compute_drop_of_more_than_five_points_starts_a_new_window(tmp_path):
    # 90 -> 3 is a cap reset. Fitting across it would give a large negative
    # rate; only the 3 post-reset points may count.
    rows = series("anthropic", "weekly", [80, 90, 3, 4, 5], H, NOW + 10 * H)
    s = run_fn("compute", rows, tmp_path)["anthropic"]["slots"]["weekly"]
    assert s["samples"] == 3
    assert s["pct"] == 5
    assert s["observed_rate"] == 1.0


def test_compute_drop_of_exactly_five_points_is_not_a_reset(tmp_path):
    rows = series("anthropic", "weekly", [50, 45, 46], H, NOW + 10 * H)
    assert run_fn("compute", rows, tmp_path)["anthropic"]["slots"]["weekly"]["samples"] == 3


def test_compute_reset_timestamp_moving_forward_starts_a_new_window(tmp_path):
    rows = series("anthropic", "weekly", [50, 51, 52, 53], H, NOW + 10 * H)
    for r in rows[2:]:
        r["reset"] = NOW + 10 * H + 7 * 24 * H
    s = run_fn("compute", rows, tmp_path)["anthropic"]["slots"]["weekly"]
    assert s["samples"] == 2


def test_compute_reset_jitter_under_a_minute_is_not_a_new_window(tmp_path):
    rows = series("anthropic", "weekly", [50, 51, 52], H, NOW + 10 * H)
    rows[2]["reset"] += 30
    assert run_fn("compute", rows, tmp_path)["anthropic"]["slots"]["weekly"]["samples"] == 3


def test_compute_binding_slot_is_the_worst_ratio_not_the_largest_percent(tmp_path):
    # session: 40% with 10h left, burning 12 %/h (allowed 6); weekly: 90% but
    # only 1h from its reset, burning 1 %/h (allowed 10).
    rows = (series("anthropic", "session", [16, 28, 40], H, NOW + 10 * H)
            + series("anthropic", "weekly", [88, 89, 90], H, NOW + 1 * H))
    p = run_fn("compute", rows, tmp_path)["anthropic"]
    assert p["binding_slot"] == "session"
    assert p["slots"]["session"]["ratio"] > p["slots"]["weekly"]["ratio"]
    assert p["pressure"] == p["slots"]["session"]["ratio"]
    assert p["verdict"] == "hot"


def test_compute_providers_are_judged_independently(tmp_path):
    rows = (series("openai", "weekly", [50, 60, 70], H, NOW + 10 * H)
            + series("google", "weekly", [10, 11, 12], H, NOW + 10 * H))
    v = run_fn("compute", rows, tmp_path)
    assert (v["openai"]["verdict"], v["google"]["verdict"]) == ("hot", "cold")


def test_compute_flat_usage_has_no_exhaustion_estimate(tmp_path):
    rows = series("openai", "weekly", [40, 40, 40], H, NOW + 10 * H)
    s = run_fn("compute", rows, tmp_path)["openai"]["slots"]["weekly"]
    assert s["observed_rate"] == 0.0
    assert "exhausts_in_h" not in s


def test_compute_sorts_rows_by_timestamp(tmp_path):
    rows = series("anthropic", "weekly", [50, 60, 70], H, NOW + 10 * H)
    rows.reverse()
    s = run_fn("compute", rows, tmp_path)["anthropic"]["slots"]["weekly"]
    assert s["pct"] == 70 and s["observed_rate"] == 10.0


# -- kiro_budget(): credit budget verdict -----------------------------------

def kiro_rows(useds, step_s=600, reset=NOW + 100 * H, limit=10000, last_ts=NOW, **extra):
    n = len(useds)
    return [dict(ts=last_ts - (n - 1 - i) * step_s, provider="kiro", slot="slot0",
                 used=u, limit=limit, pct=u * 100.0 / limit, reset=reset, **extra)
            for i, u in enumerate(useds)]


def test_kiro_no_data_without_history(tmp_path):
    assert run_fn("kiro_budget", None, tmp_path) == {"verdict": "no-data"}


def test_kiro_ignores_other_providers_and_slots(tmp_path):
    rows = series("openai", "weekly", [10, 20, 30], H, NOW + 10 * H)
    rows += [dict(ts=NOW, provider="kiro", slot="slot1", pct=50, reset=NOW + H)]
    assert run_fn("kiro_budget", rows, tmp_path) == {"verdict": "no-data"}


def test_kiro_over_budget_when_burn_exceeds_allowed(tmp_path):
    # 4 readings 10 min apart, +100 credits each = 600 credits/h.
    # remaining 8000 over 100h x 0.85 safety = 68 credits/h allowed.
    rows = kiro_rows([1700, 1800, 1900, 2000])
    out = run_fn("kiro_budget", rows, tmp_path)
    assert out["used"] == 2000 and out["remaining"] == 8000
    assert out["hours_left"] == 100.0
    assert out["allowed"] == 68.0
    assert out["burn"] == 600.0
    assert out["ratio"] == 8.82
    assert out["verdict"] == "over"


def test_kiro_under_budget_promotes(tmp_path):
    # +1 credit per 10 min = 6/h against 68/h allowed -> ratio 0.09 < cold 0.6.
    rows = kiro_rows([2000, 2001, 2002, 2003])
    out = run_fn("kiro_budget", rows, tmp_path)
    assert out["burn"] == 6.0
    assert out["verdict"] == "under"


def test_kiro_on_budget_between_cold_and_hot(tmp_path):
    # remaining 7970 / 100h * 0.85 = 67.7/h allowed; burn 50/h -> ratio 0.74.
    step = 600
    rows = kiro_rows([2000, 2000 + 50 / 6, 2000 + 100 / 6, 2000 + 150 / 6], step_s=step)
    out = run_fn("kiro_budget", rows, tmp_path)
    assert 0.6 <= out["ratio"] <= 1.0
    assert out["verdict"] == "on-budget"


def test_kiro_settling_when_too_few_samples_after_last_actuation(tmp_path):
    rows = kiro_rows([1700, 1800, 1900, 2000])
    act = tmp_path / "act"
    act.write_text(str(NOW - 120))           # just actuated: window restarts there
    hist = tmp_path / "h.jsonl"
    hist.write_text("".join(json.dumps(r) + "\n" for r in rows))
    script = (f'HISTORY="{hist}"; NOW={NOW}; KIRO_LAST_ACT="{act}"; '
              f'source <(sed -n "/^kiro_budget() {{/,/^}}/p" "{PACE}"); kiro_budget')
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    out = json.loads(r.stdout)
    assert out["verdict"] == "settling"
    assert out["window_start"] == NOW - 120
    assert "burn" not in out


def test_kiro_learning_when_history_is_short_and_no_recent_actuation(tmp_path):
    rows = kiro_rows([2000, 2100])           # two samples, 10 min
    assert run_fn("kiro_budget", rows, tmp_path)["verdict"] == "learning"


def test_kiro_stale_reading_is_never_acted_on(tmp_path):
    # Newest reading is 2h old (> 1800 s default): measure before acting.
    rows = kiro_rows([1700, 1800, 1900, 2000], last_ts=NOW - 2 * H)
    out = run_fn("kiro_budget", rows, tmp_path)
    assert out["reading_age_s"] == 2 * H
    assert out["verdict"] == "stale"
    assert "burn" not in out


def test_kiro_no_deadline_without_reset(tmp_path):
    rows = kiro_rows([1700, 1800, 1900, 2000], reset=None)
    out = run_fn("kiro_budget", rows, tmp_path)
    assert out["allowed"] is None
    assert out["verdict"] == "no-deadline"


def test_kiro_month_rollover_discards_the_old_window(tmp_path):
    # used falls from 9000 to 10: only the post-rollover readings are fitted.
    rows = kiro_rows([8800, 9000, 10, 20, 30, 40])
    out = run_fn("kiro_budget", rows, tmp_path)
    assert out["used"] == 40
    assert out["samples"] == 4
    assert out["burn"] == 60.0               # 10 credits / 10 min


def test_kiro_derives_used_from_pct_and_default_limit(tmp_path):
    # Rows without used/limit (record() before the exact sample existed):
    # used = pct x 10000 / 100.
    rows = [dict(ts=NOW - i * 600, provider="kiro", slot="slot0", pct=20 - i,
                 reset=NOW + 100 * H) for i in (3, 2, 1, 0)]
    out = run_fn("kiro_budget", rows, tmp_path)
    assert out["limit"] == 10000.0
    assert out["used"] == 2000.0


def test_kiro_exact_row_wins_when_timestamps_collide(tmp_path):
    rows = [dict(ts=NOW, provider="kiro", slot="slot0", pct=10, reset=NOW + 100 * H),
            dict(ts=NOW, provider="kiro", slot="slot0", pct=10, used=1234.5, limit=5000,
                 reset=NOW + 100 * H)]
    out = run_fn("kiro_budget", rows, tmp_path)
    assert out["used"] == 1234.5 and out["limit"] == 5000


def test_kiro_burn_6h_trend_is_reported(tmp_path):
    rows = kiro_rows([1000, 1600, 2200], step_s=2 * H)   # 300 credits/h over 4h
    out = run_fn("kiro_budget", rows, tmp_path)
    assert out["burn_6h"] == 300.0


@pytest.mark.parametrize("hot,verdict", [("20", "on-budget"), ("0.5", "over")])
def test_kiro_hot_threshold_is_configurable(tmp_path, hot, verdict):
    # burn 50/h vs allowed ~67.7/h -> ratio ~0.74.
    rows = kiro_rows([2000, 2000 + 50 / 6, 2000 + 100 / 6, 2000 + 150 / 6])
    hist = tmp_path / "h.jsonl"
    hist.write_text("".join(json.dumps(r) + "\n" for r in rows))
    script = (f'HISTORY="{hist}"; NOW={NOW}; KIRO_LAST_ACT=/nonexistent; '
              f'HIVE_PACE_KIRO_HOT={hot}; '
              f'source <(sed -n "/^kiro_budget() {{/,/^}}/p" "{PACE}"); kiro_budget')
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    assert json.loads(r.stdout)["verdict"] == verdict


def test_compute_modest_drop_above_five_points_is_a_reset(tmp_path):
    rows = series("anthropic", "weekly", [80, 70, 71, 72], H, NOW + 10 * H)
    s = run_fn("compute", rows, tmp_path)["anthropic"]["slots"]["weekly"]
    assert s["samples"] == 3 and s["observed_rate"] == 1.0


def test_kiro_credit_drop_over_fifty_is_a_rollover_but_fifty_is_not(tmp_path):
    out = run_fn("kiro_budget", kiro_rows([3000, 3100, 2900, 2910, 2920, 2930]), tmp_path)
    assert out["samples"] == 4 and out["used"] == 2930.0
    out = run_fn("kiro_budget", kiro_rows([3000, 3050, 3000, 3010]), tmp_path)
    assert out["samples"] == 4
