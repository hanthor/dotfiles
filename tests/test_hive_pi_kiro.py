"""Unit tests for talos-k8s/hive/ops/scripts/hive-pi-kiro.sh.

The script has two halves. The host half picks a running hive pod per
namespace, pipes the vendored patch into `kubectl exec`, and turns the
reported lines into an exit code. The in-pod half (the INPOD heredoc) pins a
git checkout and registers it in every agent's pi settings.

`kubectl` is replaced by a stub on PATH. By default it only records the call
and answers from files; in "local" mode it runs the INPOD script on this
machine instead, with /data paths rewritten into tmp_path and stand-ins for
git, getent, su-exec, chown and pi, so the pin and registration logic is
exercised without a cluster, a network or a real pi.
"""
import hashlib
import json
import os
import subprocess
import sys

import pytest

from conftest import REPO, write_stub

PI_KIRO = REPO / "talos-k8s/hive/ops/scripts/hive-pi-kiro.sh"
REAL_PATCH = REPO / "talos-k8s/hive/ops/scripts/pi-kiro-api-pi087.patch"
DEFAULT_SHA = "1c0611592852279f1bcd8c491a9ea410ecee0cb3"
DEFAULT_REPO = "https://github.com/hanthor/pi-kiro-api.git"

KUBECTL_PY = r'''
import json, os, re, subprocess, sys
bindir = os.environ["STUB_DIR"]
args = sys.argv[1:]

def rd(name, default=None):
    p = os.path.join(bindir, name)
    return open(p).read() if os.path.exists(p) else default

if args[:2] == ["get", "--raw"]:
    ns = re.search(r"namespaces/([^/]+)/", args[2]).group(1)
    sys.stdout.write(rd("pod." + ns, '{"items":[]}'))
    sys.exit(0)

if args[0] == "exec":
    ns = args[args.index("-n") + 1]
    stdin = sys.stdin.read()
    open(os.path.join(bindir, "stdin." + ns), "w").write(stdin)
    i = args.index("-c")
    # exec -i -n NS POD -c hive -- sh -c SCRIPT sh ACTION REPO SHA WANT DIR
    tail = args[i + 3:]  # sh -c SCRIPT sh ACTION ...
    with open(os.path.join(bindir, "exec.calls"), "a") as f:
        f.write(json.dumps({"ns": ns, "pod": args[args.index(ns) + 1],
                            "argv": tail[4:]}) + "\n")
    if os.path.exists(os.path.join(bindir, "local")):
        script = tail[2].replace("/data/home/agents", os.environ["STUB_HOME_ROOT"])
        argv = tail[4:-1] + [os.environ["STUB_PKG_DIR"]]
        r = subprocess.run(["sh", "-c", script, "sh", *argv], input=stdin,
                           text=True, capture_output=True)
        sys.stdout.write(r.stdout + r.stderr)
        sys.exit(r.returncode)
    sys.stdout.write(rd("out." + ns, ""))
    sys.exit(int(rd("rc." + ns, "0")))
sys.exit(0)
'''

PASSWD = ("root:x:0:0::/root:/bin/sh\n"
          "hive-alpha:x:1001:1001::/home/hive-alpha:/bin/sh\n"
          "hive-beta:x:1002:1002::/home/hive-beta:/bin/sh\n"
          "hive-gamma:x:1003:1003::/home/hive-gamma:/bin/sh\n"
          "nobody:x:65534:65534::/:/bin/sh\n")


@pytest.fixture
def env(stub_env, tmp_path):
    bindir, e = stub_env
    (bindir / "kubectl.py").write_text(KUBECTL_PY)
    write_stub(bindir, "kubectl", f'exec "{sys.executable}" "{bindir}/kubectl.py" "$@"\n')
    e.update(STUB_DIR=str(bindir),
             STUB_HOME_ROOT=str(tmp_path / "agents"),
             STUB_PKG_DIR=str(tmp_path / "pi-packages" / "pi-kiro-api"),
             HIVE_PI_KIRO_NAMESPACES="hive",
             HIVE_PI_KIRO_PATCH="")
    for k in ("KUBERNETES_SERVICE_HOST", "KUBECONFIG", "HIVE_PI_KIRO_REPO",
              "HIVE_PI_KIRO_SHA"):
        e.pop(k, None)
    (tmp_path / "agents").mkdir()
    return bindir, e, tmp_path


def pod(bindir, ns, name="hive-0"):
    (bindir / f"pod.{ns}").write_text(json.dumps({"items": [
        {"metadata": {"name": name}, "status": {"phase": "Running"}}]}))


def run(env_triple, *args, **extra):
    _, e, tmp = env_triple
    return subprocess.run(["bash", str(PI_KIRO), *args], capture_output=True,
                          text=True, timeout=60, env={**e, **extra}, cwd=tmp)


def exec_calls(bindir):
    p = bindir / "exec.calls"
    return [json.loads(ln) for ln in p.read_text().splitlines()] if p.exists() else []


# ── host half: argument handling ──────────────────────────────────────────

def test_unknown_action_is_usage_error(env):
    r = run(env, "bogus")
    assert r.returncode == 2
    assert "usage:" in r.stderr


def test_missing_patch_file_aborts_before_any_exec(env, tmp_path):
    bindir, _, _ = env
    pod(bindir, "hive")
    r = run(env, "check", HIVE_PI_KIRO_PATCH=str(tmp_path / "nope.patch"))
    assert r.returncode == 1
    assert "ERROR: patch" in r.stderr and "missing" in r.stderr
    assert exec_calls(bindir) == []


def test_empty_patch_file_counts_as_missing(env, tmp_path):
    bindir, _, _ = env
    empty = tmp_path / "empty.patch"
    empty.write_text("")
    r = run(env, "check", HIVE_PI_KIRO_PATCH=str(empty))
    assert r.returncode == 1
    assert "ERROR: patch" in r.stderr


def test_vendored_patch_exists_and_is_non_empty():
    # The default PATCH_FILE is this file next to the script; the script
    # refuses to run without it.
    assert REAL_PATCH.stat().st_size > 0


# ── host half: what is sent to the pod ────────────────────────────────────

def test_default_action_is_check_with_default_pin(env):
    bindir, _, _ = env
    pod(bindir, "hive")
    (bindir / "out.hive").write_text("PIN  ok x\n")
    r = run(env)
    assert r.returncode == 0, r.stdout + r.stderr
    (call,) = exec_calls(bindir)
    assert call["pod"] == "hive-0"
    act, repo, sha, want = call["argv"][:4]
    assert (act, repo, sha) == ("check", DEFAULT_REPO, DEFAULT_SHA)
    assert want == f"{DEFAULT_SHA}+none"


def test_pin_repo_and_sha_are_overridable(env):
    bindir, _, _ = env
    pod(bindir, "hive")
    run(env, "reconcile", HIVE_PI_KIRO_REPO="https://example.test/p.git",
        HIVE_PI_KIRO_SHA="abc123")
    (call,) = exec_calls(bindir)
    assert call["argv"][:4] == ["reconcile", "https://example.test/p.git",
                                "abc123", "abc123+none"]


def test_patch_hash_is_part_of_the_wanted_pin_and_patch_is_piped(env, tmp_path):
    bindir, _, _ = env
    pod(bindir, "hive")
    patch = tmp_path / "p.patch"
    patch.write_text("--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n")
    digest = hashlib.sha256(patch.read_bytes()).hexdigest()[:16]
    run(env, "check", HIVE_PI_KIRO_PATCH=str(patch))
    (call,) = exec_calls(bindir)
    assert call["argv"][3] == f"{DEFAULT_SHA}+{digest}"
    assert (bindir / "stdin.hive").read_text() == patch.read_text()


def test_blank_patch_setting_pipes_nothing(env):
    bindir, _, _ = env
    pod(bindir, "hive")
    run(env, "check")
    assert (bindir / "stdin.hive").read_text() == ""


def test_unset_patch_setting_falls_back_to_vendored_patch(env):
    bindir, e, _ = env
    pod(bindir, "hive")
    del e["HIVE_PI_KIRO_PATCH"]
    r = run(env, "check")
    assert r.returncode in (0, 1), r.stderr
    assert (bindir / "stdin.hive").read_text() == REAL_PATCH.read_text()
    (call,) = exec_calls(bindir)
    assert call["argv"][3].startswith(f"{DEFAULT_SHA}+")
    assert not call["argv"][3].endswith("+none")


# ── host half: per-namespace reporting and exit code ──────────────────────

def test_output_is_prefixed_with_namespace(env):
    bindir, _, _ = env
    pod(bindir, "hive")
    (bindir / "out.hive").write_text("PIN  ok w\nAGENT alpha ok\n")
    r = run(env, "check")
    assert r.returncode == 0
    lines = r.stdout.splitlines()
    assert lines == [f"{'hive':<13} PIN  ok w", f"{'hive':<13} AGENT alpha ok"]


def test_namespace_without_running_pod_is_skipped_but_fails_the_run(env):
    bindir, _, _ = env
    pod(bindir, "hive-reef")
    (bindir / "out.hive-reef").write_text("PIN  ok w\n")
    r = run(env, "check", HIVE_PI_KIRO_NAMESPACES="hive hive-reef")
    assert r.returncode == 1
    assert f"{'hive':<13} no running hive pod — skipped" in r.stdout
    assert f"{'hive-reef':<13} PIN  ok w" in r.stdout
    assert [c["ns"] for c in exec_calls(bindir)] == ["hive-reef"]


def test_every_namespace_is_visited(env):
    bindir, _, _ = env
    for ns in ("a", "b", "c"):
        pod(bindir, ns)
        (bindir / f"out.{ns}").write_text("PIN  ok w\n")
    r = run(env, "reconcile", HIVE_PI_KIRO_NAMESPACES="a b c")
    assert r.returncode == 0
    assert [c["ns"] for c in exec_calls(bindir)] == ["a", "b", "c"]


@pytest.mark.parametrize("line", [
    "PIN  none (want abc+none)",
    "PIN  clone failed",
    "AGENT alpha missing",
    "AGENT alpha no-home",
    "AGENT alpha register-failed",
])
def test_problem_lines_make_the_run_fail(env, line):
    bindir, _, _ = env
    pod(bindir, "hive")
    (bindir / "out.hive").write_text("PIN  ok w\n" + line + "\n")
    r = run(env, "check")
    assert r.returncode == 1
    assert line in r.stdout


@pytest.mark.parametrize("line", ["PIN  ok w", "PIN  none -> w", "AGENT alpha registered"])
def test_clean_lines_keep_the_run_green(env, line):
    bindir, _, _ = env
    pod(bindir, "hive")
    (bindir / "out.hive").write_text(line + "\n")
    assert run(env, "reconcile").returncode == 0


def test_one_bad_namespace_fails_the_run_but_others_still_report(env):
    bindir, _, _ = env
    for ns in ("a", "b"):
        pod(bindir, ns)
    (bindir / "out.a").write_text("AGENT alpha missing\n")
    (bindir / "out.b").write_text("PIN  ok w\n")
    r = run(env, "check", HIVE_PI_KIRO_NAMESPACES="a b")
    assert r.returncode == 1
    assert f"{'b':<13} PIN  ok w" in r.stdout


def test_failing_exec_fails_the_run_even_with_clean_output(env):
    bindir, _, _ = env
    pod(bindir, "hive")
    (bindir / "out.hive").write_text("PIN  ok w\n")
    (bindir / "rc.hive").write_text("1")
    assert run(env, "check").returncode == 1


# ── in-pod half, run locally ──────────────────────────────────────────────

GIT_STUB = r'''
echo "$*" >> "$STUB_DIR/git.log"
while [ "$1" = -c ] || [ "$1" = -C ]; do shift 2; done
sub=$1; shift
case "$sub" in
  clone)
    [ -e "$STUB_DIR/git.clone_fail" ] && exit 1
    d=$(for a in "$@"; do last=$a; done; echo "$last"); mkdir -p "$d/.git" ;;
  cat-file) [ -e "$STUB_DIR/git.has_commit" ] ;;
  fetch)    [ ! -e "$STUB_DIR/git.fetch_fail" ] ;;
  checkout) [ ! -e "$STUB_DIR/git.checkout_fail" ] ;;
  apply)    [ ! -e "$STUB_DIR/git.apply_fail" ] ;;
  *) exit 0 ;;
esac
'''

PI_STUB = r'''
echo "$HOME $*" >> "$STUB_DIR/pi.log"
case "$HOME" in */"$(cat "$STUB_DIR/pi.fail" 2>/dev/null || echo __none__)") exit 1 ;; esac
mkdir -p "$HOME/.pi/agent"
printf '{"packages":["%s"]}\n' "$2" > "$HOME/.pi/agent/settings.json"
'''


@pytest.fixture
def local(env):
    """env with the in-pod half running locally against stand-in tools."""
    bindir, e, tmp = env
    (bindir / "local").write_text("")
    pod(bindir, "hive")
    (bindir / "passwd").write_text(PASSWD)
    write_stub(bindir, "git", GIT_STUB)
    write_stub(bindir, "getent", 'cat "$STUB_DIR/passwd"\n')
    write_stub(bindir, "su-exec", 'shift; exec "$@"\n')
    write_stub(bindir, "chown", "exit 0\n")
    write_stub(bindir, "pi", PI_STUB)
    pkg = tmp / "pi-packages" / "pi-kiro-api"
    return bindir, e, tmp, pkg


def make_home(tmp, agent, registered=False):
    h = tmp / "agents" / agent
    h.mkdir(parents=True)
    if registered:
        s = h / ".pi" / "agent" / "settings.json"
        s.parent.mkdir(parents=True)
        s.write_text('{"packages":["/data/pi-packages/pi-kiro-api"]}')
    return h


def settings(tmp, agent):
    return tmp / "agents" / agent / ".pi" / "agent" / "settings.json"


def git_log(bindir):
    p = bindir / "git.log"
    return p.read_text().splitlines() if p.exists() else []


def lines(r):
    return [ln.split(None, 1)[1] for ln in r.stdout.splitlines()]


def test_check_reports_unpinned_checkout_and_changes_nothing(local):
    bindir, e, tmp, pkg = local
    make_home(tmp, "alpha")
    r = run(local[:3], "check")
    assert r.returncode == 1
    assert lines(r) == [f"PIN  none (want {DEFAULT_SHA}+none)",
                        "AGENT alpha missing",
                        "AGENT beta no-home",
                        "AGENT gamma no-home"]
    assert git_log(bindir) == []
    assert not pkg.exists()
    assert not settings(tmp, "alpha").exists()


def test_check_is_clean_when_pin_matches_and_agents_registered(local):
    bindir, _, tmp, pkg = local
    pkg.mkdir(parents=True)
    (pkg / ".hive-pin").write_text(f"{DEFAULT_SHA}+none\n")
    for a in ("alpha", "beta", "gamma"):
        make_home(tmp, a, registered=True)
    r = run(local[:3], "check")
    assert r.returncode == 0, r.stdout
    assert lines(r) == [f"PIN  ok {DEFAULT_SHA}+none",
                        "AGENT alpha ok", "AGENT beta ok", "AGENT gamma ok"]
    assert git_log(bindir) == []


def test_check_flags_stale_pin_with_the_old_value(local):
    _, _, tmp, pkg = local
    pkg.mkdir(parents=True)
    (pkg / ".hive-pin").write_text("oldsha+none\n")
    r = run(local[:3], "check")
    assert lines(r)[0] == f"PIN  oldsha+none (want {DEFAULT_SHA}+none)"


def test_only_hive_prefixed_users_are_agents(local):
    _, _, tmp, _ = local
    for a in ("alpha", "beta", "gamma"):
        make_home(tmp, a, registered=True)
    r = run(local[:3], "check")
    assert "root" not in r.stdout and "nobody" not in r.stdout
    assert r.stdout.count("AGENT") == 3


def test_reconcile_fresh_install_clones_pins_and_registers(local, tmp_path):
    bindir, e, tmp, pkg = local
    patch = tmp_path / "p.patch"
    patch.write_text("--- a\n+++ b\n")
    digest = hashlib.sha256(patch.read_bytes()).hexdigest()[:16]
    want = f"{DEFAULT_SHA}+{digest}"
    for a in ("alpha", "beta", "gamma"):
        make_home(tmp, a)
    r = run(local[:3], "reconcile", HIVE_PI_KIRO_PATCH=str(patch))
    assert r.returncode == 0, r.stdout
    assert lines(r) == [f"PIN  none -> {want}", "AGENT alpha registered",
                        "AGENT beta registered", "AGENT gamma registered"]
    assert (pkg / ".hive-pin").read_text().strip() == want
    log = git_log(bindir)
    assert log[0] == f"clone -q {DEFAULT_REPO} {pkg}"
    assert any(ln.endswith(f"checkout -q -f {DEFAULT_SHA}") for ln in log)
    assert any(" apply " in f" {ln} " for ln in log)
    for a in ("alpha", "beta", "gamma"):
        assert str(pkg) in settings(tmp, a).read_text()


def test_reconcile_without_patch_skips_git_apply(local):
    bindir, _, tmp, pkg = local
    r = run(local[:3], "reconcile")
    assert r.returncode == 1  # every agent home is absent
    assert not any(" apply " in f" {ln} " for ln in git_log(bindir))
    assert (pkg / ".hive-pin").read_text().strip() == f"{DEFAULT_SHA}+none"


def test_reconcile_reuses_existing_clone_and_skips_fetch_when_commit_present(local):
    bindir, _, tmp, pkg = local
    (pkg / ".git").mkdir(parents=True)
    (pkg / ".hive-pin").write_text("old+none\n")
    (bindir / "git.has_commit").write_text("")
    r = run(local[:3], "reconcile")
    assert lines(r)[0] == f"PIN  old+none -> {DEFAULT_SHA}+none"
    log = git_log(bindir)
    assert not any(ln.startswith("clone") for ln in log)
    assert not any(" fetch " in f" {ln} " for ln in log)
    assert any(" remote set-url origin " + DEFAULT_REPO in ln for ln in log)


def test_reconcile_fetches_when_commit_is_unknown_locally(local):
    bindir, _, tmp, pkg = local
    (pkg / ".git").mkdir(parents=True)
    run(local[:3], "reconcile")
    assert any(" fetch -q origin" in ln for ln in git_log(bindir))


@pytest.mark.parametrize("flag,message,pre_cloned", [
    ("git.clone_fail", "PIN  clone failed", False),
    ("git.fetch_fail", "PIN  fetch failed", True),
    ("git.checkout_fail", "PIN  checkout failed", True),
])
def test_reconcile_git_failures_stop_before_registering(local, flag, message, pre_cloned):
    bindir, _, tmp, pkg = local
    if pre_cloned:
        (pkg / ".git").mkdir(parents=True)
    (bindir / flag).write_text("")
    make_home(tmp, "alpha")
    r = run(local[:3], "reconcile")
    assert r.returncode == 1
    assert lines(r) == [message]
    assert not (pkg / ".hive-pin").exists()
    assert not settings(tmp, "alpha").exists()


def test_reconcile_patch_failure_leaves_no_pin_file(local, tmp_path):
    bindir, _, tmp, pkg = local
    patch = tmp_path / "p.patch"
    patch.write_text("not a patch\n")
    (bindir / "git.apply_fail").write_text("")
    make_home(tmp, "alpha")
    r = run(local[:3], "reconcile", HIVE_PI_KIRO_PATCH=str(patch))
    assert r.returncode == 1
    assert lines(r) == ["PIN  patch failed"]
    assert not (pkg / ".hive-pin").exists()


def test_reconcile_matching_pin_makes_no_git_calls_but_still_registers(local):
    bindir, _, tmp, pkg = local
    pkg.mkdir(parents=True)
    (pkg / ".hive-pin").write_text(f"{DEFAULT_SHA}+none\n")
    make_home(tmp, "alpha")
    make_home(tmp, "beta", registered=True)
    make_home(tmp, "gamma")
    r = run(local[:3], "reconcile")
    assert r.returncode == 0, r.stdout
    assert lines(r) == [f"PIN  ok {DEFAULT_SHA}+none", "AGENT alpha registered",
                        "AGENT beta ok", "AGENT gamma registered"]
    assert git_log(bindir) == []
    # an already-registered agent is not touched
    pi_calls = (bindir / "pi.log").read_text().splitlines()
    assert len(pi_calls) == 2 and not any("beta" in c for c in pi_calls)


def test_reconcile_reports_register_failure_per_agent(local):
    bindir, _, tmp, pkg = local
    pkg.mkdir(parents=True)
    (pkg / ".hive-pin").write_text(f"{DEFAULT_SHA}+none\n")
    make_home(tmp, "alpha")
    make_home(tmp, "beta")
    make_home(tmp, "gamma", registered=True)
    (bindir / "pi.fail").write_text("beta")
    r = run(local[:3], "reconcile")
    assert r.returncode == 1
    assert lines(r) == [f"PIN  ok {DEFAULT_SHA}+none", "AGENT alpha registered",
                        "AGENT beta register-failed", "AGENT gamma ok"]


def test_reconcile_registers_the_checkout_dir_as_a_local_path(local):
    bindir, _, tmp, pkg = local
    pkg.mkdir(parents=True)
    (pkg / ".hive-pin").write_text(f"{DEFAULT_SHA}+none\n")
    h = make_home(tmp, "alpha")
    run(local[:3], "reconcile")
    assert (bindir / "pi.log").read_text().splitlines() == [f"{h} install {pkg}"]
    assert os.path.isdir(pkg)
