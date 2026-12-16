"""Unit tests for scripts/omp-test.sh.

The script smoke-tests each omp provider with a one-word prompt and then shows
the remaining quota through ccleft. `omp`, `timeout` and `ccleft` are PATH
stubs; every call is logged to $STUB_LOG. The `timeout` stub drops the 90 s
limit and runs the rest of the command, so a hung provider cannot stall a test.
"""
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "scripts/omp-test.sh"

MODELS = [
    "anthropic/claude-haiku-5-5",
    "openai-codex/gpt-5.6-luna",
    "google-antigravity/claude-sonnet-5-5",
    "meta/muse-spark-1.3",
    "kiro/claude-sonnet-4.5",
]

TIMEOUT_STUB = r'''
echo "timeout $1" >> "$STUB_LOG"
shift
exec "$@"
'''

# omp: prints $STUB_REPLY unless the model is listed in $STUB_BAD, in which
# case it prints $STUB_BAD_REPLY.
OMP_STUB = r'''
echo "omp $*" >> "$STUB_LOG"
model=""
while [ $# -gt 0 ]; do
  [ "$1" = "--model" ] && model="$2"
  shift
done
for m in ${STUB_BAD:-}; do
  if [ "$m" = "$model" ]; then printf '%b' "$STUB_BAD_REPLY"; exit 1; fi
done
printf '%b' "${STUB_REPLY:-ok}"
'''

CCLEFT_STUB = r'''
echo "ccleft $*" >> "$STUB_LOG"
echo "quota-report"
exit "${STUB_CCLEFT_RC:-0}"
'''


@pytest.fixture
def omp_test(stub_env, tmp_path):
    bindir, env = stub_env
    log = tmp_path / "calls.log"
    log.touch()
    env["STUB_LOG"] = str(log)
    # Keep any real ccleft out of reach: only the stub dir and the system dirs.
    env["PATH"] = f"{bindir}:/usr/bin:/bin"
    write_stub(bindir, "timeout", TIMEOUT_STUB)
    write_stub(bindir, "omp", OMP_STUB)

    def run(ccleft=True, **extra):
        if ccleft:
            write_stub(bindir, "ccleft", CCLEFT_STUB)
        return subprocess.run(["bash", str(SCRIPT)], env={**env, **extra},
                              capture_output=True, text=True, timeout=30)

    return run, log, bindir, env


def test_every_provider_passing_exits_0_and_lists_each_model(omp_test):
    run, log, _, _ = omp_test
    r = run()
    assert r.returncode == 0, r.stderr
    for m in MODELS:
        assert f"  ✓ {m}\n" in r.stdout
    assert "✗" not in r.stdout


def test_each_model_is_called_once_with_an_exact_id_and_a_90s_limit(omp_test):
    run, log, _, _ = omp_test
    run()
    calls = log.read_text().splitlines()
    omp_calls = [c for c in calls if c.startswith("omp ")]
    assert omp_calls == [
        f"omp -p --no-session --model {m} reply with just: ok" for m in MODELS
    ]
    assert calls.count("timeout 90") == len(MODELS)


def test_reply_check_is_case_insensitive_and_matches_any_line_start(omp_test):
    run, _, _, _ = omp_test
    r = run(STUB_REPLY="thinking...\nOK, done\n")
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("✓") == len(MODELS)


def test_a_reply_that_does_not_start_a_line_with_ok_fails(omp_test):
    run, _, _, _ = omp_test
    r = run(STUB_REPLY="not ok at all")
    assert r.returncode == 1
    assert r.stdout.count("✗") == len(MODELS)


def test_failing_model_shows_its_last_output_line_and_exits_1(omp_test):
    run, log, _, _ = omp_test
    r = run(STUB_BAD="openai-codex/gpt-5.6-luna",
            STUB_BAD_REPLY="warming up\n404 model not found\n")
    assert r.returncode == 1
    assert "  ✗ openai-codex/gpt-5.6-luna: 404 model not found\n" in r.stdout
    # The other providers are still probed and still reported as passing.
    for m in MODELS:
        if m != "openai-codex/gpt-5.6-luna":
            assert f"  ✓ {m}\n" in r.stdout
    assert log.read_text().count("omp ") == len(MODELS)


def test_failure_detail_is_cut_to_160_characters(omp_test):
    run, _, _, _ = omp_test
    r = run(STUB_BAD="kiro/claude-sonnet-4.5", STUB_BAD_REPLY="x" * 300)
    line = next(l for l in r.stdout.splitlines() if "kiro/claude-sonnet-4.5" in l)
    assert line == f"  ✗ kiro/claude-sonnet-4.5: {'x' * 160}"


def test_stderr_of_omp_is_captured_into_the_verdict(omp_test):
    run, _, bindir, _ = omp_test
    write_stub(bindir, "omp", 'echo "boom on stderr" >&2; exit 3')
    r = run()
    assert r.returncode == 1
    assert "✗ anthropic/claude-haiku-5-5: boom on stderr" in r.stdout


def test_ccleft_on_path_is_probed_after_the_models(omp_test):
    run, log, _, _ = omp_test
    r = run()
    assert "quota-report" in r.stdout
    calls = log.read_text().splitlines()
    assert calls[-1] == "ccleft probe"
    assert not any(c.startswith("omp ") for c in calls[calls.index("ccleft probe"):])


def test_ccleft_in_home_go_bin_is_the_fallback(omp_test):
    run, log, bindir, env = omp_test
    gobin = bindir.parent / "home" / "go" / "bin"
    gobin.mkdir(parents=True)
    write_stub(gobin, "ccleft", CCLEFT_STUB)
    r = run(ccleft=False)
    assert r.returncode == 0, r.stderr
    assert "quota-report" in r.stdout
    assert log.read_text().splitlines()[-1] == "ccleft probe"


def test_missing_ccleft_prints_install_hint_without_failing(omp_test):
    run, log, _, _ = omp_test
    r = run(ccleft=False)
    assert r.returncode == 0, r.stderr
    assert "ccleft not installed" in r.stdout
    assert "just apply-tags omp" in r.stdout
    assert "ccleft probe" not in log.read_text()


def test_probe_result_does_not_change_the_exit_status(omp_test):
    run, _, _, _ = omp_test
    ok = run(STUB_CCLEFT_RC="7")
    assert ok.returncode == 0
    bad = run(STUB_CCLEFT_RC="0", STUB_REPLY="nope")
    assert bad.returncode == 1
