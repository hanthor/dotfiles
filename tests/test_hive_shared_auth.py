"""Unit tests for talos-k8s/hive/ops/scripts/hive-shared-auth.sh.

The script verifies by write-through that every spoke namespace sees the same
credential directories as the primary, then checks the Claude token and
`.claude.json` theme per spoke and (on `reconcile`) repairs them.

Nothing touches a cluster. HIVE_LIB points at a stub library (no kube env, pods
come from marker files), and a `kubectl` stub on PATH runs the exec'd `sh -c`
locally with the virtual agent home rewritten to a per-namespace directory
under tmp_path. A namespace whose `.claude`/`.gemini`/`.codex` are symlinks to
one shared directory is a correctly shared spoke; plain directories are a
private copy. `chgrp` is stubbed because the `node` group does not exist here.
"""
import json
import shutil
import stat
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "talos-k8s/hive/ops/scripts/hive-shared-auth.sh"
VHOME = "/agent-home"
DIRS = (".claude", ".gemini", ".codex")
NAMESPACES = ("hive", "hive-reef", "hive-hanthor")

pytestmark = pytest.mark.skipif(shutil.which("jq") is None, reason="jq required")


class Fleet:
    def __init__(self, tmp_path, env):
        self.root = tmp_path / "ns"
        self.shared = tmp_path / "shared"
        self.pods = tmp_path / "pods"
        self.execfail = tmp_path / "execfail"
        for d in (self.root, self.pods, self.execfail):
            d.mkdir()
        for d in DIRS:
            (self.shared / d).mkdir(parents=True)
        self.env = env

    def home(self, ns):
        return self.root / ns

    def add(self, ns, shared=True, token="tok", theme="dark"):
        """A running spoke. `token`/`theme` None omit the file / value."""
        home = self.home(ns)
        home.mkdir(parents=True)
        (self.pods / ns).touch()
        for d in DIRS:
            if shared:
                (home / d).symlink_to(self.shared / d)
            else:
                (home / d).mkdir()
        if token is not None:
            (home / ".claude/.credentials.json").write_text(
                json.dumps({"claudeAiOauth": {"accessToken": token}}))
        if theme is not False:
            (home / ".claude.json").write_text(
                json.dumps({"theme": theme, "hasCompletedOnboarding": True}))
        return home

    def run(self, *args, **extra):
        e = {**self.env, **extra}
        return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True,
                              text=True, timeout=60, env=e)


@pytest.fixture
def fleet(stub_env, tmp_path):
    bindir, e = stub_env
    lib = tmp_path / "lib.sh"
    lib.write_text(f"""
hive_kube_env() {{ :; }}
hive_pod() {{ [ -e "{tmp_path}/pods/$1" ] && echo "pod-$1"; return 0; }}
""")
    f = Fleet(tmp_path, e)
    e.update(HIVE_LIB=str(lib), HIVE_AGENT_HOME=VHOME,
             HIVE_SHARED_AUTH_NAMESPACES=" ".join(NAMESPACES))
    write_stub(bindir, "chgrp", "exit 0\n")
    # kubectl exec -n NS POD -- sh -c SCRIPT [sh ARG...]: run locally, with the
    # virtual home mapped onto this namespace's directory.
    write_stub(bindir, "kubectl", f"""
ns="$3"
[ -e "{f.execfail}/$ns" ] && exit 1
shift 7
script="$1"; shift
root="{f.root}/$ns"
script="${{script//{VHOME}/$root}}"
args=()
for a in "$@"; do args+=("${{a//{VHOME}/$root}}"); done
exec sh -c "$script" "${{args[@]}}"
""")
    return f


def three_spokes(fleet, **kw):
    for ns in NAMESPACES:
        fleet.add(ns, **kw)


# ── argument handling and primary ─────────────────────────────────────────

def test_unknown_action_is_usage_error(fleet):
    r = fleet.run("bogus")
    assert r.returncode == 2
    assert "usage:" in r.stderr


def test_missing_primary_pod_aborts(fleet):
    fleet.add("hive-reef")
    r = fleet.run("check")
    assert r.returncode == 1
    assert "no hive pod in primary namespace hive" in r.stderr


# ── write-through check ───────────────────────────────────────────────────

def test_fully_shared_fleet_is_consistent(fleet):
    three_spokes(fleet)
    r = fleet.run("check")
    assert r.returncode == 0, r.stdout
    assert "shared-auth: all spokes consistent" in r.stdout
    for ns in ("hive-reef", "hive-hanthor"):
        for d in DIRS:
            assert f"{d:<10} {ns:<14} SHARED ok" in r.stdout
    assert r.stdout.count("claude token present") == 3


def test_probe_marker_is_removed_from_primary(fleet):
    three_spokes(fleet)
    fleet.run("check")
    for d in DIRS:
        assert not list((fleet.shared / d).glob(".shared-auth-probe.*"))


def test_private_copy_is_reported_not_shared(fleet):
    fleet.add("hive")
    fleet.add("hive-reef", shared=False)
    fleet.add("hive-hanthor")
    r = fleet.run("check")
    assert r.returncode == 1
    for d in DIRS:
        assert f"{d:<10} {'hive-reef':<14} NOT SHARED" in r.stdout
        assert f"{d:<10} {'hive-hanthor':<14} SHARED ok" in r.stdout
    assert "shared-auth: PROBLEMS ABOVE" in r.stdout


def test_one_private_directory_is_named(fleet):
    fleet.add("hive")
    spoke = fleet.add("hive-reef")
    (spoke / ".codex").unlink()
    (spoke / ".codex").mkdir()
    fleet.add("hive-hanthor")
    r = fleet.run("check")
    assert r.returncode == 1
    assert f"{'.codex':<10} {'hive-reef':<14} NOT SHARED" in r.stdout
    assert f"{'.claude':<10} {'hive-reef':<14} SHARED ok" in r.stdout


def test_unwritable_primary_dir_is_reported(fleet):
    three_spokes(fleet)
    (fleet.home("hive") / ".gemini").unlink()  # primary can no longer write there
    r = fleet.run("check")
    assert r.returncode == 1
    assert "PRIMARY NOT WRITABLE" in r.stdout
    assert ".gemini" in r.stdout.split("PRIMARY NOT WRITABLE")[0]


def test_spoke_without_pod_is_skipped(fleet):
    fleet.add("hive")
    fleet.add("hive-hanthor")
    r = fleet.run("check")
    assert r.returncode == 0, r.stdout
    assert f"{'*':<10} {'hive-reef':<14} no hive pod — skipped" in r.stdout


def test_exec_failure_is_not_judged_as_private_copy(fleet):
    three_spokes(fleet)
    (fleet.execfail / "hive-reef").touch()
    r = fleet.run("check")
    assert "NOT SHARED" not in r.stdout
    for d in DIRS:
        assert f"{d:<10} {'hive-reef':<14} could not read (exec failed) — not judged" in r.stdout
    # The credential read failed too, which is still a problem.
    assert f"{'creds':<10} {'hive-reef':<14} claude credential unreadable" in r.stdout
    assert r.returncode == 1


def test_namespaces_and_dirs_are_configurable(fleet):
    for ns in ("hive", "other"):
        fleet.add(ns)
    r = fleet.run("check", HIVE_SHARED_AUTH_NAMESPACES="hive other",
                  HIVE_SHARED_AUTH_DIRS=".claude")
    assert r.returncode == 0, r.stdout
    assert f"{'.claude':<10} {'other':<14} SHARED ok" in r.stdout
    assert ".gemini" not in r.stdout


# ── credential health ─────────────────────────────────────────────────────

def test_empty_token_is_flagged(fleet):
    three_spokes(fleet)
    (fleet.home("hive-reef") / ".claude/.credentials.json").write_text(
        json.dumps({"claudeAiOauth": {"accessToken": ""}}))
    r = fleet.run("check")
    assert r.returncode == 1
    assert f"{'creds':<10} {'hive-reef':<14} CLAUDE TOKEN EMPTY" in r.stdout


def test_missing_credentials_file_is_unreadable(fleet):
    three_spokes(fleet)
    (fleet.home("hive-hanthor") / ".claude/.credentials.json").unlink()
    r = fleet.run("check")
    assert r.returncode == 1
    assert f"{'creds':<10} {'hive-hanthor':<14} claude credential unreadable" in r.stdout


# ── theme ─────────────────────────────────────────────────────────────────

def test_check_reports_null_theme_and_changes_nothing(fleet):
    three_spokes(fleet)
    f = fleet.home("hive-reef") / ".claude.json"
    f.write_text(json.dumps({"theme": None, "hasCompletedOnboarding": True}))
    r = fleet.run("check")
    assert r.returncode == 1
    assert f"{'theme':<10} {'hive-reef':<14} THEME UNSET" in r.stdout
    assert json.loads(f.read_text())["theme"] is None


def test_reconcile_sets_theme_and_keeps_other_keys(fleet):
    three_spokes(fleet)
    f = fleet.home("hive-reef") / ".claude.json"
    f.write_text(json.dumps({"theme": None, "hasCompletedOnboarding": False,
                             "userID": "abc"}))
    r = fleet.run("reconcile")
    assert r.returncode == 0, r.stdout
    assert f"{'theme':<10} {'hive-reef':<14} theme was unset -> set to dark" in r.stdout
    data = json.loads(f.read_text())
    assert data == {"theme": "dark", "hasCompletedOnboarding": True, "userID": "abc"}


def test_reconcile_creates_missing_claude_json(fleet):
    three_spokes(fleet)
    f = fleet.home("hive-hanthor") / ".claude.json"
    f.unlink()
    r = fleet.run("reconcile")
    assert r.returncode == 0, r.stdout
    assert json.loads(f.read_text()) == {"theme": "dark", "hasCompletedOnboarding": True}
    assert stat.S_IMODE(f.stat().st_mode) == 0o664


def test_set_theme_is_left_alone_by_reconcile(fleet):
    three_spokes(fleet)
    f = fleet.home("hive-reef") / ".claude.json"
    f.write_text(json.dumps({"theme": "light", "hasCompletedOnboarding": True}))
    r = fleet.run("reconcile")
    assert "theme was unset" not in r.stdout
    assert json.loads(f.read_text())["theme"] == "light"


# ── agy statusLine ────────────────────────────────────────────────────────

def agy_settings(fleet, ns, body):
    d = fleet.home(ns) / ".gemini/antigravity-cli"
    d.mkdir(parents=True, exist_ok=True)
    f = d / "settings.json"
    f.write_text(json.dumps(body))
    return f


def test_check_reports_broken_statusline(fleet):
    three_spokes(fleet)
    f = agy_settings(fleet, "hive-reef", {"statusLine": {"type": "command", "command": "/status"}})
    r = fleet.run("check")
    assert r.returncode == 0  # reported, but not a failure until reconcile can fix it
    assert f"{'agy':<10} {'hive-reef':<14} agy statusLine is \"/status\" (broken)" in r.stdout
    assert "statusLine" in json.loads(f.read_text())


def test_reconcile_removes_the_broken_statusline_only(fleet):
    three_spokes(fleet)
    f = agy_settings(fleet, "hive-reef",
                     {"model": "m", "statusLine": {"type": "command", "command": "/status"}})
    r = fleet.run("reconcile")
    assert r.returncode == 0, r.stdout
    # .gemini is shared, so the first spoke visited (the primary) repairs it for all.
    assert f"{'agy':<10} {'hive':<14} broken agy statusLine (/status) removed" in r.stdout
    assert r.stdout.count("broken agy statusLine") == 1
    assert json.loads(f.read_text()) == {"model": "m"}


def test_reconcile_keeps_a_custom_statusline(fleet):
    three_spokes(fleet)
    f = agy_settings(fleet, "hive-reef",
                     {"statusLine": {"type": "command", "command": "my-status"}})
    r = fleet.run("reconcile")
    assert "statusLine" not in r.stdout and "agy" not in r.stdout
    assert json.loads(f.read_text())["statusLine"]["command"] == "my-status"


# ── reconcile permissions ─────────────────────────────────────────────────

def test_reconcile_makes_shared_dirs_group_writable(fleet):
    three_spokes(fleet)
    cred = fleet.shared / ".claude/.credentials.json"
    cred.chmod(0o600)
    fleet.shared.joinpath(".gemini").chmod(0o755)
    r = fleet.run("reconcile")
    assert r.returncode == 0, r.stdout
    assert stat.S_IMODE(cred.stat().st_mode) & 0o060 == 0o060
    assert stat.S_IMODE((fleet.shared / ".gemini").stat().st_mode) & 0o070 == 0o070


def test_check_does_not_touch_permissions(fleet):
    three_spokes(fleet)
    cred = fleet.shared / ".claude/.credentials.json"
    cred.chmod(0o600)
    fleet.run("check")
    assert stat.S_IMODE(cred.stat().st_mode) == 0o600
