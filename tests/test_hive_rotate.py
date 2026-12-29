"""Unit tests for the provider-admission decisions in hive-rotate.sh.

hive-rotate.sh talks to the hive API and runs its whole pass on source, so the
tests lift single functions out of it (the same approach test_hive_ops_lib.py
uses) and run them in bash with the globals they read (PCT, NOTE, PIN, ...)
declared by the test. Nothing here touches kubectl, the network or the cluster.

Covered: provider_threshold / provider_exhausted / provider_recovered /
provider_ok (the gate that decides whether an agent may be moved onto a pool),
backend_model_mismatch, cadence_s, pinned / held, parse_probe_meta and the
weekday + window logic of in_peak_window.
"""
import re
import subprocess

import pytest

from conftest import REPO, write_stub

OPS = REPO / "talos-k8s/hive/ops/scripts"
LIB = OPS / "hive-lib.sh"
ROTATE = OPS / "hive-rotate.sh"


def _extract(name):
    """Source text of `name() { ... }` from hive-rotate.sh.

    A function ends at its closing `}` line, or on the line that closes a
    one-line / hanging-brace definition (`...'; }`).
    """
    lines = ROTATE.read_text().splitlines()
    for i, line in enumerate(lines):
        if line.startswith(f"{name}() {{"):
            break
    else:  # pragma: no cover - a rename in the script should fail loudly
        raise AssertionError(f"{name}() not found in {ROTATE}")
    body = []
    for line in lines[i:]:
        body.append(line)
        if line == "}" or re.search(r"'; }\s*$", line) or (
                len(body) == 1 and line.rstrip().endswith("}")):
            break
    return "\n".join(body)


def run(funcs, snippet, env=None, stdin=None, prelude=""):
    """Run `snippet` in bash with `funcs` extracted from hive-rotate.sh."""
    defs = "\n".join(_extract(f) for f in funcs)
    script = f'. "{LIB}"\n{prelude}\n{defs}\n{snippet}'
    return subprocess.run(["bash", "-c", script], input=stdin, env=env,
                          capture_output=True, text=True, timeout=30)


def rc(funcs, snippet, **kw):
    return run(funcs, snippet, **kw).returncode


# ── extraction sanity ────────────────────────────────────────────────────

@pytest.mark.parametrize("name", [
    "provider_threshold", "provider_exhausted", "provider_recovered",
    "provider_ok", "backend_model_mismatch", "cadence_s", "pinned", "held",
    "parse_probe_meta", "in_peak_window", "provider_login_blocked",
])
def test_function_is_extracted_whole(name):
    # `bash -n` fails on a truncated or over-long extraction, so a refactor
    # that breaks the helper below shows up here rather than as a confusing
    # failure in every test that uses it.
    r = subprocess.run(["bash", "-n"], input=_extract(name),
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ── provider_threshold ───────────────────────────────────────────────────

@pytest.mark.parametrize("provider,want", [
    ("openai", "85"), ("anthropic", "90"), ("google", "90"), ("kiro", "95"),
    ("meta", "85"), ("deepseek", "85"), ("", "85"),
])
def test_provider_threshold_defaults(provider, want):
    r = run(["provider_threshold"], f"provider_threshold '{provider}'")
    assert r.stdout.strip() == want


@pytest.mark.parametrize("provider,var", [
    ("openai", "HIVE_ROTATE_OPENAI_THRESHOLD"),
    ("anthropic", "HIVE_ROTATE_CLAUDE_THRESHOLD"),
    ("google", "HIVE_ROTATE_AGY_THRESHOLD"),
    ("kiro", "HIVE_ROTATE_KIRO_THRESHOLD"),
    ("meta", "HIVE_ROTATE_THRESHOLD"),
])
def test_provider_threshold_env_override(provider, var):
    r = run(["provider_threshold"], f"{var}=42 provider_threshold {provider}")
    assert r.stdout.strip() == "42"


# ── provider_exhausted / provider_recovered ──────────────────────────────

EXHAUSTED = ["provider_threshold", "provider_exhausted", "provider_recovered"]


@pytest.mark.parametrize("pct,want_exhausted", [
    ("-1", False),   # unknown is not evidence of anything
    ("0", False),
    ("84", False),
    ("85", True),    # the threshold itself counts as full
    ("100", True),
])
def test_provider_exhausted_openai(pct, want_exhausted):
    r = rc(EXHAUSTED, "provider_exhausted openai",
           prelude=f"declare -A PCT=([openai]={pct})")
    assert (r == 0) is want_exhausted


def test_provider_exhausted_without_a_reading_is_false():
    # PCT has no entry at all (provider never probed): defaults to unknown.
    assert rc(EXHAUSTED, "provider_exhausted kiro", prelude="declare -A PCT") == 1


def test_provider_exhausted_uses_the_per_provider_threshold():
    # 92% is full for openai (85) and anthropic (90) but not for kiro (95).
    prelude = "declare -A PCT=([openai]=92 [anthropic]=92 [kiro]=92)"
    assert rc(EXHAUSTED, "provider_exhausted openai", prelude=prelude) == 0
    assert rc(EXHAUSTED, "provider_exhausted anthropic", prelude=prelude) == 0
    assert rc(EXHAUSTED, "provider_exhausted kiro", prelude=prelude) == 1


@pytest.mark.parametrize("pct,want", [
    ("-1", False),   # a failed probe is unknown, not proof of recovery
    ("0", True),
    ("84", True),
    ("85", False),
    ("100", False),
])
def test_provider_recovered_openai(pct, want):
    r = rc(EXHAUSTED, "provider_recovered openai",
           prelude=f"declare -A PCT=([openai]={pct})")
    assert (r == 0) is want


def test_provider_recovered_without_a_reading_is_false():
    assert rc(EXHAUSTED, "provider_recovered kiro", prelude="declare -A PCT") == 1


# ── provider_ok ──────────────────────────────────────────────────────────

OK = EXHAUSTED + ["provider_login_blocked", "provider_ok", "cadence_s",
                  "provider_of"]

# One agent per cadence, all seen through a stubbed agent_field: `cli` and
# `govModel` decide provider_of, `cadence` feeds cadence_s.
OK_PRELUDE = r"""
declare -A PCT NOTE LOGIN_BLOCKED AF
HIGH_VOLUME_CADENCE_S=1800
KIRO_MIN_CADENCE_S=900
AGY_MAX_HIGH_VOLUME=5
AGY_HV_PLACED=0
agent_field() { printf '%s' "${AF["$1|$2"]:-}"; }
"""


def ok(snippet, setup=""):
    return rc(OK, snippet, prelude=OK_PRELUDE + setup)


def test_provider_ok_healthy_pool_without_an_agent():
    assert ok("provider_ok anthropic", "PCT[anthropic]=10") == 0


def test_provider_ok_refuses_an_exhausted_pool():
    assert ok("provider_ok anthropic", "PCT[anthropic]=95") == 1


def test_provider_ok_refuses_a_login_blocked_pool():
    setup = "PCT[anthropic]=10; LOGIN_BLOCKED[anthropic]=1"
    assert ok("provider_ok anthropic", setup) == 1
    # ...but only that provider.
    assert ok("provider_ok openai", setup + "; PCT[openai]=10") == 0


@pytest.mark.parametrize("note,want", [
    ("no-agent (nothing running there to probe through)", 0),
    ("no-usage-api", 0),
    ("unparsed", 1),          # measurement failed while an agent is present
    ("rate-limited", 1),
    ("key-rejected", 1),
    ("", 1),                  # no note at all: stay off
])
def test_provider_ok_unmeasured_pool_depends_on_the_note(note, want):
    setup = f"PCT[google]=-1; NOTE[google]='{note}'"
    assert ok("provider_ok google", setup) == want


def test_provider_ok_openai_guards_high_volume_agents():
    setup = """
PCT[openai]=10
AF["fast|cadence"]=5m
AF["slow|cadence"]=2h
"""
    # A 5m driver may not draw on codex's shared, low limit...
    assert ok("provider_ok openai fast", setup) == 1
    # ...unless its current provider is exhausted (allow_subscription=1)...
    assert ok("provider_ok openai fast 1", setup) == 0
    # ...and a slow agent is never gated.
    assert ok("provider_ok openai slow", setup) == 0


def test_provider_ok_high_volume_boundary_is_inclusive():
    setup = """
PCT[openai]=10
AF["edge|cadence"]=30m
AF["over|cadence"]=31m
"""
    assert ok("provider_ok openai edge", setup) == 1
    assert ok("provider_ok openai over", setup) == 0


def test_provider_ok_kiro_min_cadence():
    setup = """
PCT[kiro]=10
PCT[anthropic]=10
AF["fast|cadence"]=5m
AF["fast|cli"]=claude
AF["fast|govModel"]=claude-sonnet-5-5
AF["ok|cadence"]=15m
AF["ok|cli"]=claude
AF["ok|govModel"]=claude-sonnet-5-5
"""
    # Under the 15m floor and its current pool (anthropic) is healthy: refused.
    assert ok("provider_ok kiro fast", setup) == 1
    # At the floor it is allowed (the check is strictly less-than).
    assert ok("provider_ok kiro ok", setup) == 0
    # allow_subscription does NOT waive the Kiro floor.
    assert ok("provider_ok kiro fast 1", setup) == 1


def test_provider_ok_kiro_floor_is_waived_when_current_pool_is_exhausted():
    setup = """
PCT[kiro]=10
PCT[anthropic]=99
AF["fast|cadence"]=5m
AF["fast|cli"]=claude
AF["fast|govModel"]=claude-sonnet-5-5
"""
    assert ok("provider_ok kiro fast", setup) == 0


def test_provider_ok_google_high_volume_cap():
    setup = """
PCT[google]=10
AF["fast|cadence"]=5m
AF["slow|cadence"]=2h
"""
    assert ok("provider_ok google fast", setup + "\nAGY_HV_PLACED=4") == 0
    assert ok("provider_ok google fast", setup + "\nAGY_HV_PLACED=5") == 1
    # The cap only concerns high-volume agents.
    assert ok("provider_ok google slow", setup + "\nAGY_HV_PLACED=9") == 0


def test_provider_ok_agent_without_a_cadence_is_treated_as_slow():
    # A missing cadence defaults to 999999 (${c:-999999}), so no volume guard fires.
    assert ok("provider_ok openai ghost", "PCT[openai]=10") == 0


# ── cadence_s ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("cadence,want", [
    ("5m", "300"), ("30m", "1800"), ("2h", "7200"), ("45s", "45"),
    ("weekly", "999999"), ("10d", "999999"),
    # No cadence at all prints nothing (awk sees no input line); provider_ok
    # supplies the 999999 default through ${c:-999999}.
    ("", ""),
])
def test_cadence_s(cadence, want):
    prelude = f"agent_field() {{ printf '%s' '{cadence}'; }}"
    r = run(["cadence_s"], "cadence_s anyone", prelude=prelude)
    assert r.stdout.strip() == want


# ── backend_model_mismatch ───────────────────────────────────────────────

@pytest.mark.parametrize("backend,model,mismatch", [
    # single-provider CLIs are judged on the model name
    ("claude", "claude-sonnet-5-5", False),
    ("claude", "opus", False),
    ("claude", "gemini-3.8-flash-low", True),   # the half-placed pair
    ("agy", "gemini-3.8-flash-high", False),
    ("agy", "claude-sonnet-5-5", True),
    ("codex", "gpt-5.6-luna", False),
    ("codex", "gpt-5-codex", False),
    ("codex", "claude-sonnet-5-5", True),
    ("pi", "kiro-api-key/claude-sonnet-5", False),
    ("pi", "gemini-3.8-flash-low", True),
    # shells over a configurable provider are never judged
    ("goose", "anything", False),
    ("litellm", "gpt-5.6-sol", False),
    ("muse", "muse-spark-1.3-contributor", False),
    # an unset side is not evidence of a mismatch
    ("", "claude-sonnet-5-5", False),
    ("claude", "", False),
    ("", "", False),
])
def test_backend_model_mismatch(backend, model, mismatch):
    r = rc(["backend_model_mismatch"], f"backend_model_mismatch '{backend}' '{model}'")
    assert (r == 0) is mismatch


# ── pinned / held ────────────────────────────────────────────────────────

@pytest.mark.parametrize("fn,var", [("pinned", "PIN"), ("held", "HOLD")])
@pytest.mark.parametrize("value,agent,want", [
    (",,", "operations", False),                  # nothing configured
    (",operations,", "operations", True),
    (",operations,quality,", "quality", True),    # last element
    (",operations,quality,", "operations", True), # first element
    (",operations,quality,", "architect", False),
    (",operations-extra,", "operations", False),  # no substring matches
    (",xoperations,", "operations", False),
])
def test_pinned_and_held_match_whole_names(fn, var, value, agent, want):
    assert (rc([fn], f"{fn} {agent}", prelude=f'{var}="{value}"') == 0) is want


def test_pin_list_is_comma_delimited_exactly():
    # The script builds PIN from HIVE_ROTATE_PIN with whitespace stripped and
    # wraps it in commas; mirror that so a spaced env value still matches.
    prelude = r'''PIN=",$(printf '%s' " a , b " | tr -d '[:space:]'),"'''
    assert rc(["pinned"], "pinned a", prelude=prelude) == 0
    assert rc(["pinned"], "pinned b", prelude=prelude) == 0
    assert rc(["pinned"], "pinned c", prelude=prelude) == 1


# ── parse_probe_meta ─────────────────────────────────────────────────────

def meta(body, model="muse-x"):
    r = run(["parse_probe_meta"], "parse_probe_meta", stdin=body,
            prelude=f"META_MODEL={model}")
    return r.stdout.strip()


def test_parse_probe_meta_model_offered():
    assert meta('{"data":[{"id":"other"},{"id":"muse-x"}]}') == "-1 no-usage-api"


def test_parse_probe_meta_model_not_offered():
    assert meta('{"data":[{"id":"other"}]}') == "100 muse-x not offered to this caller"


@pytest.mark.parametrize("body", [
    "", "not json", '{"error":"unauthorized"}', "<html>502</html>",
])
def test_parse_probe_meta_bad_credential_or_unreachable(body):
    assert meta(body) == "100 unreachable-or-bad-credential"


def test_parse_probe_meta_empty_catalogue_is_not_offered():
    assert meta('{"data":[]}') == "100 muse-x not offered to this caller"


# ── in_peak_window ───────────────────────────────────────────────────────

@pytest.fixture
def fake_date(tmp_path):
    """A `date` that answers the two queries in_peak_window makes."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    write_stub(bindir, "date", r'''case "$*" in
  "-u +%u") echo "$FAKE_DOW" ;;
  "-u +%H:%M") echo "$FAKE_NOW" ;;
  *) exec /usr/bin/env -i /bin/date "$@" ;;
esac
''')
    return bindir


def peak(fake_date, dow, now, windows="01:00-04:00,06:00-10:00"):
    import os
    env = dict(os.environ, PATH=f"{fake_date}:{os.environ['PATH']}",
               FAKE_DOW=str(dow), FAKE_NOW=now)
    return rc(["in_peak_window"], "in_peak_window",
              prelude=f'PEAK_WINDOWS="{windows}"', env=env) == 0


@pytest.mark.parametrize("now,want", [
    ("00:59", False),
    ("01:00", True),    # start is inclusive
    ("03:59", True),
    ("04:00", False),   # end is exclusive
    ("05:30", False),   # the gap between the two windows
    ("06:00", True),
    ("09:59", True),
    ("10:00", False),
    ("23:30", False),
])
def test_in_peak_window_on_a_weekday(fake_date, now, want):
    assert peak(fake_date, 3, now) is want


@pytest.mark.parametrize("dow", [6, 7])
def test_in_peak_window_never_applies_on_the_weekend(fake_date, dow):
    # Peak pricing is weekday-only: even inside a window, Sat/Sun are off-peak.
    assert peak(fake_date, dow, "02:00") is False


@pytest.mark.parametrize("dow", [1, 5])
def test_in_peak_window_covers_monday_and_friday(fake_date, dow):
    assert peak(fake_date, dow, "02:00") is True


def test_in_peak_window_with_no_windows_is_never_peak(fake_date):
    # HIVE_PEAK_WINDOWS="" leaves one empty entry, which matches nothing.
    assert peak(fake_date, 3, "02:00", windows="") is False


def test_in_peak_window_handles_a_midnight_wrap(fake_date):
    wrap = "22:00-02:00"
    assert peak(fake_date, 3, "23:30", windows=wrap) is True
    assert peak(fake_date, 3, "01:30", windows=wrap) is True
    assert peak(fake_date, 3, "12:00", windows=wrap) is False
    assert peak(fake_date, 3, "02:00", windows=wrap) is False
