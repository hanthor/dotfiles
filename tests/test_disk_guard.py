"""units/laptop-services/disk-guard.py: the worktree safety proofs.

The guard deletes directories, so its tests build real git repos in a tmp
dir and assert the decision for each state a worktree can be in. The rule
under test: a linked worktree is removable ONLY when it is clean, every
commit is provably preserved elsewhere, nothing live is inside it, and it
has been idle past the staleness window.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import time

import pytest

from conftest import REPO

SCRIPT = REPO / "units" / "laptop-services" / "disk-guard.py"
pytestmark = pytest.mark.skipif(not shutil.which("git"),
                                reason="git not available")

GIT_ENV = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1",
           # Pin the initial branch: runners whose git defaults to `master`
           # would otherwise clone/init onto `master` and the fixture's
           # `git push -u origin main` would match no refspec.
           "GIT_CONFIG_COUNT": "1",
           "GIT_CONFIG_KEY_0": "init.defaultBranch",
           "GIT_CONFIG_VALUE_0": "main",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.t"}


def load():
    spec = importlib.util.spec_from_file_location("disk_guard", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, check=True,
                   capture_output=True, text=True)


def backdate(wt, days=30):
    """Make a worktree look idle: root-dir mtime and the timestamps inside
    its HEAD reflog (what disk-guard reads) `days` into the past."""
    old = time.time() - days * 86400
    os.utime(wt, (old, old))
    gitfile = open(os.path.join(wt, ".git")).read()
    gitdir = gitfile.split(":", 1)[1].strip()
    logs = os.path.join(gitdir, "logs", "HEAD")
    text = open(logs).read()
    text = re.sub(r"\d{10} [+-]\d{4}", f"{int(old)} +0000", text)
    open(logs, "w").write(text)
    os.utime(logs, (old, old))


@pytest.fixture
def fleet(tmp_path):
    """origin.git + main clone with one worktree per state.

    Returns (mod, main_repo_path, {state: worktree_path}).
    """
    mod = load()
    origin = tmp_path / "origin.git"
    git("init", "--bare", "-q", str(origin), cwd=tmp_path)
    main = tmp_path / "proj"
    git("clone", "-q", str(origin), str(main), cwd=tmp_path)
    (main / "README.md").write_text("base\n")
    git("add", ".", cwd=main)
    git("commit", "-qm", "base", cwd=main)
    git("push", "-q", "-u", "origin", "main", cwd=main)

    wts = {}
    # clean, fully pushed, will be backdated -> the only removable one
    stale = tmp_path / "wt-stale"
    git("worktree", "add", "-q", "-b", "old", str(stale), cwd=main)
    git("push", "-q", "-u", "origin", "old", cwd=stale)
    backdate(str(stale))
    wts["stale"] = str(stale)
    # clean and pushed but fresh
    fresh = tmp_path / "wt-fresh"
    git("worktree", "add", "-q", "-b", "fresh", str(fresh), cwd=main)
    git("push", "-q", "-u", "origin", "fresh", cwd=fresh)
    wts["fresh"] = str(fresh)
    # stale but dirty
    dirty = tmp_path / "wt-dirty"
    git("worktree", "add", "-q", "-b", "dirty", str(dirty), cwd=main)
    git("push", "-q", "-u", "origin", "dirty", cwd=dirty)
    (dirty / "README.md").write_text("base\nuncommitted\n")
    backdate(str(dirty))
    wts["dirty"] = str(dirty)
    # stale and clean but with a commit that exists nowhere else
    unpushed = tmp_path / "wt-unpushed"
    git("worktree", "add", "-q", "-b", "local", str(unpushed), cwd=main)
    (unpushed / "new.txt").write_text("work\n")
    git("add", ".", cwd=unpushed)
    git("commit", "-qm", "local work", cwd=unpushed)
    backdate(str(unpushed))
    wts["unpushed"] = str(unpushed)
    return mod, str(main), wts


def evaluate(mod, main, path, active=(), stale_days=14):
    wt = next(w for w in mod.list_worktrees(main) if w["path"] == path)
    return mod.evaluate_worktree(main, wt, set(active), stale_days,
                                 time.time())


def test_clean_pushed_stale_worktree_is_removable(fleet):
    mod, main, wts = fleet
    ok, why = evaluate(mod, main, wts["stale"])
    assert ok, why


def test_dirty_worktree_is_kept(fleet):
    mod, main, wts = fleet
    ok, why = evaluate(mod, main, wts["dirty"])
    assert not ok and "uncommitted" in why


def test_unpushed_worktree_is_kept(fleet):
    mod, main, wts = fleet
    ok, why = evaluate(mod, main, wts["unpushed"])
    assert not ok and "proof" in why


def test_fresh_worktree_is_kept(fleet):
    mod, main, wts = fleet
    ok, why = evaluate(mod, main, wts["fresh"])
    assert not ok and "window" in why


def test_worktree_with_live_path_inside_is_kept(fleet):
    mod, main, wts = fleet
    inside = os.path.join(wts["stale"], "some", "subdir")
    ok, why = evaluate(mod, main, wts["stale"], active={inside})
    assert not ok and "inside" in why


def test_main_checkout_is_never_removable(fleet):
    mod, main, _ = fleet
    wt = mod.list_worktrees(main)[0]
    assert wt["main"]
    ok, why = mod.evaluate_worktree(main, wt, set(), 0, time.time())
    assert not ok and "main checkout" in why


def test_path_in_use():
    mod = load()
    active = {"/home/u/dev/proj", "/home/u/dev/wt/sub"}
    assert mod.path_in_use("/home/u/dev/wt", active)
    assert mod.path_in_use("/home/u/dev/proj", active)
    assert not mod.path_in_use("/home/u/dev/other", active)
    # a sibling sharing a name prefix is not "inside"
    assert not mod.path_in_use("/home/u/dev/wt2", active)


def test_podman_prune_tier3_reclaims_unused_regardless_of_age(monkeypatch):
    mod = load()
    commands = []
    monkeypatch.setattr(mod.shutil, "which", lambda _: "/usr/bin/podman")
    monkeypatch.setattr(mod, "run",
                        lambda cmd, timeout=300, cwd=None: (commands.append(cmd), (0, ""))[1])
    mod.podman_prune(3, dry_run=False)
    assert ["podman", "image", "prune", "-a", "-f"] in commands
    assert ["podman", "builder", "prune", "-f"] in commands
    assert ["podman", "volume", "prune", "-f"] in commands
    # Volumes/build-cache only at tier 3, never earlier.
    commands.clear()
    mod.podman_prune(2, dry_run=False)
    assert not any("volume" in c or "builder" in c for c in commands)
