"""Unit tests for scripts/omp-test.sh.

The script smoke-tests each omp provider with a one-word prompt, prints a
pass/fail line per model, then runs `ccleft probe` for remaining quota. `omp`
and `ccleft` are PATH stubs; every omp call is logged to $STUB_LOG. The
script falls back to $HOME/go/bin/ccleft, and HOME is a tmp dir in stub_env.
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

# omp: logs argv, then answers "ok" unless the --model value is listed in
# $STUB_BAD, in which case it prints an error line and exits 1.
OMP_STUB = r'''
echo "omp $*" >> "$STUB_LOG"
while [ $# -gt 0 ]; do
  if [ "$1" = "--model" ]; then model="$2"; fi
  shift
done
for b in ${STUB_BAD:-}; do
  if [ "$b" = "$model" ]; then
    echo "starting"
    echo "404 model not found: $model"
    exit 1
  fi
done
echo "${STUB_REPLY:-ok}"
'''


@pytest.fixture
def run_script(stub_env, tmp_path):
    bindir, env = stub_env
    log = tmp_path / "calls.log"
    log.touch()
    env["STUB_LOG"] = str(log)

    def run(**extra):
        write_stub(bindir, "omp", OMP_STUB)
        return subprocess.run(["bash", str(SCRIPT)], env={**env, **extra},
                              capture_output=True, text=True, timeout=60)

    return run, log, bindir, env


def test_all_models_pass_and_ccleft_missing_hint(run_script):
    run, log, _, _ = run_script
    r = run()
    assert r.returncode == 0, r.stderr
    for m in MODELS:
        assert f"  ✓ {m}\n" in r.stdout
    assert "✗" not in r.stdout
    assert "ccleft not installed" in r.stdout
    assert "run: just apply-tags omp" in r.stdout


def test_each_model_is_probed_once_in_order_with_exact_flags(run_script):
    run, log, _, _ = run_script
    run()
    calls = log.read_text().splitlines()
    assert calls == [
        f"omp -p --no-session --model {m} reply with just: ok" for m in MODELS
    ]


def test_failing_model_reports_last_line_and_sets_exit_1(run_script):
    run, _, _, _ = run_script
    r = run(STUB_BAD="meta/muse-spark-1.3")
    assert r.returncode == 1
    assert ("  ✗ meta/muse-spark-1.3: 404 model not found: "
            "meta/muse-spark-1.3\n") in r.stdout
    # The other models still ran and passed.
    assert "  ✓ anthropic/claude-haiku-5-5\n" in r.stdout
    assert "  ✓ kiro/claude-sonnet-4.5\n" in r.stdout


def test_failure_detail_is_truncated_to_160_chars(run_script):
    run, _, bindir, env = run_script
    write_stub(bindir, "omp", 'echo "' + "x" * 300 + '"')
    r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 1
    first = next(l for l in r.stdout.splitlines() if l.startswith("  ✗"))
    assert first == f"  ✗ {MODELS[0]}: " + "x" * 160


def test_reply_match_is_case_insensitive_and_line_anchored(run_script):
    run, _, bindir, env = run_script
    # "OK" at the start of a line passes.
    write_stub(bindir, "omp", 'printf "noise\\nOK, done\\n"')
    r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0
    # "ok" only mid-line does not.
    write_stub(bindir, "omp", 'echo "not ok"')
    r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 1
    assert f"  ✗ {MODELS[0]}: not ok" in r.stdout


def test_ccleft_on_path_is_probed(run_script):
    run, log, bindir, _ = run_script
    write_stub(bindir, "ccleft", 'echo "ccleft $*"')
    r = run()
    assert r.returncode == 0
    assert r.stdout.rstrip().endswith("ccleft probe")
    assert "not installed" not in r.stdout


def test_ccleft_falls_back_to_home_go_bin(run_script, tmp_path):
    run, _, _, env = run_script
    gobin = tmp_path / "home" / "go" / "bin"
    gobin.mkdir(parents=True)
    write_stub(gobin, "ccleft", 'echo "fallback ccleft $*"')
    r = run()
    assert r.returncode == 0
    assert r.stdout.rstrip().endswith("fallback ccleft probe")


def test_probe_exit_status_does_not_mask_a_model_failure(run_script):
    run, _, bindir, _ = run_script
    write_stub(bindir, "ccleft", "exit 0")
    r = run(STUB_BAD="kiro/claude-sonnet-4.5")
    assert r.returncode == 1
