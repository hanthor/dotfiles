"""Unit tests for talos-k8s/hive/ops/scripts/hive-nudge.sh.

The script is run for real. hive-lib.sh is replaced (via HIVE_LIB) by a stub
that defines only the five helpers hive-nudge calls, and `kubectl` and `sleep`
are stubs on PATH, so no cluster is needed. The stub kubectl returns a canned
"governor config + seconds-since-last-kick" payload; the in-pod shell that
produces that payload on a real hive is therefore not exercised here.
"""
import json
import subprocess

import pytest

from conftest import REPO, write_stub

NUDGE = REPO / "talos-k8s/hive/ops/scripts/hive-nudge.sh"

# 4-space `modes:`, 8-space mode names, 12-space agent cadences, as in hive.yaml.
GOVERNOR = """\
governor:
    modes:
        idle:
            quality: 30m
            scanner: 5m
            ops: paused
        surge:
            quality: 2h
            scanner: 1m
            threshold: 10m
other:
    key: value
"""

LIB_STUB = r"""
hive_kube_env() { :; }
hive_pod() { [ "${STUB_NOPOD:-}" = 1 ] && return 0; echo "pod-$1"; }
hive_sid() { [ "${STUB_NOSID:-}" = 1 ] && return 0; echo sid; }
hive_status() { [ "${STUB_STATUS_FAIL:-}" = 1 ] && return 1; cat "$STUB_STATUS"; }
hive_call() { echo "$*" >> "$STUB_CALLS"; cat "$STUB_KICK_RESP"; }
"""


def agent(name, **kw):
    return {"name": name, **kw}


@pytest.fixture
def nudge(stub_env, tmp_path):
    bindir, env = stub_env
    (tmp_path / "lib.sh").write_text(LIB_STUB)
    calls = tmp_path / "calls.log"
    status = tmp_path / "status.json"
    kick = tmp_path / "kick.json"
    kubectl_out = tmp_path / "kubectl.out"
    kick.write_text('{"ok":true,"status":"queued"}')
    write_stub(bindir, "kubectl", f'cat "{kubectl_out}"\n')
    write_stub(bindir, "sleep", "exit 0\n")
    env.update(HIVE_LIB=str(tmp_path / "lib.sh"), HIVE_NUDGE_NAMESPACES="hive",
               STUB_STATUS=str(status), STUB_CALLS=str(calls),
               STUB_KICK_RESP=str(kick))

    def run(idle, agents=None, action="check", governor=GOVERNOR, budget=None,
            kick_resp=None, **extra):
        """idle: {agent: seconds since last kick}; agents: /api/status agents."""
        if agents is None:
            agents = [agent(a) for a in idle]
        status.write_text(json.dumps({"agents": agents, "budget": budget or {}}))
        if kick_resp is not None:
            kick.write_text(kick_resp)
        kubectl_out.write_text(
            "=====CAD\n" + governor + "=====KICKS\n"
            + "".join(f"{a} {s}\n" for a, s in idle.items()))
        e = {**env, **{k: str(v) for k, v in extra.items()}}
        args = [action] if action else []
        r = subprocess.run(["bash", str(NUDGE), *args], env=e,
                           capture_output=True, text=True, timeout=60)
        r.calls = calls.read_text().splitlines() if calls.exists() else []
        return r

    return run


def test_unknown_action_prints_usage(nudge):
    r = nudge({}, action="bogus")
    assert r.returncode == 2
    assert "usage:" in r.stderr


def test_default_action_is_check_and_kicks_nothing(nudge):
    r = nudge({"quality": 20000}, action=None)
    assert r.returncode == 0
    assert "would nudge" in r.stdout
    assert r.calls == []


def test_check_reports_agent_past_longest_cadence_times_grace(nudge):
    # longest quality cadence is 2h (surge) -> threshold 2 x 7200s = 240m
    r = nudge({"quality": 14401})
    assert "quality" in r.stdout
    assert "idle 240m > 240m" in r.stdout  # floor-division display of 14401s
    assert "(longest cadence 120m x2)" in r.stdout
    assert "nudge: 1 agent(s) would be nudged" in r.stdout
    assert r.calls == []


def test_agent_within_threshold_is_not_reported(nudge):
    r = nudge({"quality": 14400})  # equal to the threshold is not overdue
    assert "quality" not in r.stdout
    assert "nudge: nothing overdue" in r.stdout


def test_grace_factor_scales_threshold(nudge):
    assert "would nudge" not in nudge({"quality": 20000}, HIVE_NUDGE_GRACE=3).stdout
    assert "would nudge" in nudge({"quality": 20000}, HIVE_NUDGE_GRACE=1).stdout


def test_floor_applies_to_short_cadences(nudge):
    # scanner's longest cadence is 5m -> 2 x 300s = 600s, raised to the 1800s floor
    assert "scanner" not in nudge({"scanner": 1700}).stdout
    r = nudge({"scanner": 1900})
    assert "scanner" in r.stdout
    assert "idle 31m > 30m" in r.stdout


def test_floor_is_configurable(nudge):
    r = nudge({"scanner": 1000}, HIVE_NUDGE_FLOOR_S=900)
    assert "would nudge" in r.stdout


def test_agent_paused_in_every_mode_is_never_nudged(nudge):
    r = nudge({"ops": 999999})
    assert "ops" not in r.stdout
    assert "nudge: nothing overdue" in r.stdout


def test_threshold_key_is_not_treated_as_an_agent(nudge):
    r = nudge({"threshold": 999999})
    assert "nothing overdue" in r.stdout


def test_cadence_units_seconds_minutes_hours(nudge):
    gov = ("governor:\n    modes:\n        a:\n"
           "            s: 3600s\n            m: 60m\n            h: 1h\n")
    r = nudge({"s": 7201, "m": 7201, "h": 7201}, governor=gov)
    assert r.stdout.count("would nudge") == 3
    assert r.stdout.count("longest cadence 60m x2") == 3


@pytest.mark.parametrize("flags", [
    {"paused": True},
    {"enabled": False},
    {"onDemand": True},
])
def test_ineligible_agents_are_skipped(nudge, flags):
    r = nudge({"quality": 99999}, agents=[agent("quality", **flags)])
    assert "nudge: nothing overdue" in r.stdout


def test_agent_missing_from_live_status_is_skipped(nudge):
    r = nudge({"quality": 99999}, agents=[agent("other")])
    assert "nudge: nothing overdue" in r.stdout


def test_agent_with_no_idle_reading_is_skipped(nudge):
    r = nudge({}, agents=[agent("quality")])
    assert "nudge: nothing overdue" in r.stdout


def test_budget_exhausted_is_never_nudged(nudge):
    r = nudge({"quality": 99999}, action="nudge",
              budget={"BUDGET_EXHAUSTED": True, "BUDGET_PCT_USED": 190.7,
                      "BUDGET_WEEKLY": 50000000})
    assert "budget exhausted (190% of 50000000)" in r.stdout
    assert "cost control, not a stall" in r.stdout
    assert r.calls == []
    assert "nudge: nothing overdue" in r.stdout


def test_budget_not_exhausted_still_nudges(nudge):
    r = nudge({"quality": 99999}, action="nudge",
              budget={"BUDGET_EXHAUSTED": False})
    assert "kicked (queued)" in r.stdout


def test_nudge_posts_kick_and_reports_status(nudge):
    r = nudge({"quality": 99999}, action="nudge",
              kick_resp='{"ok":true,"status":"in-flight"}')
    assert r.returncode == 0
    assert r.calls == ["hive pod-hive sid POST /api/kick/quality 30"]
    assert "kicked (in-flight)" in r.stdout
    assert "nudge: 1 agent(s) nudged" in r.stdout


def test_kick_timeout_is_configurable(nudge):
    r = nudge({"quality": 99999}, action="nudge", HIVE_NUDGE_KICK_TIMEOUT=7)
    assert r.calls == ["hive pod-hive sid POST /api/kick/quality 7"]


def test_unanswered_kick_counts_as_failed_not_kicked(nudge):
    r = nudge({"quality": 99999}, action="nudge", kick_resp="transport rc=28")
    assert "kick not answered in 30s" in r.stdout
    assert "nudge: 0 kicked, 1 not answered" in r.stdout


def test_rejected_kick_reports_error_text(nudge):
    r = nudge({"quality": 99999}, action="nudge",
              kick_resp='{"ok":false,"error":"agent locked"}')
    assert "KICK FAILED: agent locked" in r.stdout
    # a rejection is not a transport failure, and it is not counted as kicked
    assert "nudge: nothing overdue" in r.stdout


def test_max_per_namespace_caps_kicks(nudge):
    idle = {"a": 99999, "b": 99999, "c": 99999}
    gov = ("governor:\n    modes:\n        x:\n"
           "            a: 1h\n            b: 1h\n            c: 1h\n")
    r = nudge(idle, action="nudge", governor=gov, HIVE_NUDGE_MAX_PER_NS=2)
    assert len(r.calls) == 2
    assert "nudge: 2 agent(s) nudged" in r.stdout


def test_run_budget_spent_skips_remaining_kicks(nudge):
    r = nudge({"quality": 99999}, action="nudge", HIVE_NUDGE_BUDGET_S=0)
    assert "skipped (run budget spent)" in r.stdout
    assert r.calls == []


def test_namespace_without_pod_is_skipped(nudge):
    r = nudge({"quality": 99999}, STUB_NOPOD=1)
    assert "no hive pod — skipped" in r.stdout
    assert "nothing overdue" in r.stdout


def test_missing_dashboard_token_is_reported(nudge):
    r = nudge({"quality": 99999}, STUB_NOSID=1)
    assert "no dashboard token" in r.stdout


def test_unreadable_status_is_skipped(nudge):
    r = nudge({"quality": 99999}, STUB_STATUS_FAIL=1)
    assert "/api/status unreadable — skipped" in r.stdout
    assert "would nudge" not in r.stdout


def test_unreadable_cadences_are_skipped(nudge):
    r = nudge({"quality": 99999}, governor="")
    assert "could not read cadences — skipped" in r.stdout


def test_each_namespace_is_processed(nudge):
    r = nudge({"quality": 99999}, HIVE_NUDGE_NAMESPACES="hive hive-reef")
    assert r.stdout.count("would nudge") == 2
    assert "nudge: 2 agent(s) would be nudged" in r.stdout
