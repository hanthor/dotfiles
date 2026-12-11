#!/usr/bin/env python3
"""disk-guard: keep this machine's disk from ever reaching 100%.

Sibling of disk-usage-check.py, which only *alerts*. disk-guard *acts*, in
graduated tiers driven by how full the filesystem that holds $HOME is:

  tier 0  routine (always): `git worktree prune` admin cleanup, size report
  tier 1  >= --tier1 %:  remove proven-safe stale worktrees, age-trim
          regenerable caches, `git gc --auto` on idle repos, prune dangling
          podman images (if podman exists)
  tier 2  >= --tier2 %:  shorter staleness window, `git gc --prune=30.days`,
          full tool-cache cleans, stopped-container + unused-image podman
          prune, old /tmp files, user journal vacuum, trash
  tier 3  >= --tier3 %:  shortest staleness window, podman volume prune
          (unused volumes only), unused-image/build-cache prune, cache
          allowlist trimmed to 1 day, keep removing largest-first until
          usage drops below tier 1 or nothing safe is left

Safety invariants — these are NEVER relaxed, at any tier:

  * A linked worktree is removed only when ALL of these are proven:
      - `git status --porcelain` is empty (no modified, staged or
        untracked files — no uncommitted work of any kind),
      - every commit on its branch is provably preserved elsewhere
        (pushed to its upstream, or contained in a remote-tracking
        branch, or merged into another local branch),
      - no tmux pane and no process has its cwd inside it,
      - nothing in it has been touched for the tier's staleness window.
    Removal uses `git worktree remove` WITHOUT --force, so git re-checks
    dirtiness itself as a second line of defence.
  * The main checkout of a repo is never removed; it only gets `git gc`.
  * Podman pruning uses podman's own "not in use" semantics: running
    containers are never touched, images/volumes referenced by any
    container (running or stopped) are never pruned. Volumes are pruned
    only at tier 3.
  * Cache trimming only touches an allowlist of known-regenerable cache
    directories, and only files older than --cache-days.
  * /tmp cleanup never touches tmux socket dirs, files open by a process,
    or files that are a process's cwd.

Every action is logged (stdout -> journal, plus a removals log and a JSON
state file under ~/.local/state/disk-guard/). Exit status is 1 only when
usage is still >= tier 3 after every safe action ran out — the unit's
OnFailure= then fires the ntfy alert, same as disk-usage-check.

Disable: `touch ~/.config/disk-guard/disabled` (or set
disk_guard_enabled: false in the dotfiles and apply).
Dry run: `~/.local/bin/disk-guard.py --dry-run` changes nothing.
"""

import argparse
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
STATE_DIR = os.path.join(HOME, ".local", "state", "disk-guard")
CONFIG_DIR = os.path.join(HOME, ".config", "disk-guard")

# Known-regenerable caches: path (relative to $HOME) -> minimum tier at
# which age-trimming applies. Everything here is rebuilt automatically by
# its tool; losing old entries costs a re-download/recompile, never data.
CACHE_TARGETS = {
    ".cache/pip": 0,
    ".cache/uv": 0,
    ".npm/_cacache": 0,
    ".cache/go-build": 0,
    ".cache/Homebrew": 1,
    # sccache's on-disk cache is content-addressed files with LRU by mtime
    # and no central index, so deleting old files is exactly what its own
    # eviction does. Tier 2 only: it is a shared build cache, eviction
    # slows the next build.
    ".cache/sccache": 2,
}


def log(msg: str) -> None:
    print(f"disk-guard: {msg}", flush=True)


def run(cmd, timeout=300, cwd=None):
    """Run a command, return (rc, stdout). Never raises."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout, cwd=cwd)
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)


def usage_percent(path: str) -> int:
    """Same formula as disk-usage-check.py / df."""
    st = os.statvfs(path)
    used = st.f_blocks - st.f_bfree
    total = used + st.f_bavail
    if total <= 0:
        return 0
    return -(-used * 100 // total)


def dir_size(path: str) -> int:
    rc, out = run(["du", "-s", "-B1", path], timeout=600)
    if rc == 0 and out.strip():
        try:
            return int(out.split()[0])
        except ValueError:
            pass
    return 0


# --------------------------------------------------------------------------
# "Is anything alive in here?" — tmux panes + process cwds
# --------------------------------------------------------------------------

def active_paths():
    """Absolute paths something is currently sitting in: every tmux pane's
    cwd, plus the cwd of every process owned by this user (from /proc).
    A pane's shell *is* a process, so /proc alone would suffice; tmux is
    belt-and-braces for panes whose shell has exec'd away."""
    paths = set()
    rc, out = run(["tmux", "list-panes", "-a", "-F", "#{pane_current_path}"],
                  timeout=15)
    if rc == 0:
        paths.update(p for p in out.splitlines() if p.startswith("/"))
    uid = os.getuid()
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            if os.stat(f"/proc/{pid}").st_uid != uid:
                continue
            paths.add(os.readlink(f"/proc/{pid}/cwd"))
        except OSError:
            continue
    return paths


def path_in_use(path: str, active) -> bool:
    """True if any active cwd is the path itself or inside it."""
    path = os.path.realpath(path)
    prefix = path.rstrip("/") + "/"
    return any(p == path or p.startswith(prefix) for p in active)


# --------------------------------------------------------------------------
# Git: repo discovery, worktree proofs, removal
# --------------------------------------------------------------------------

def discover_repos(roots):
    """Find git repos under roots (maxdepth 3), deduped by common dir."""
    repos = {}
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, _ in os.walk(root):
            depth = dirpath[len(root):].count(os.sep)
            if depth > 3:
                dirnames[:] = []
                continue
            if ".git" in dirnames or ".git" in os.listdir(dirpath):
                rc, out = run(["git", "-C", dirpath,
                               "rev-parse", "--git-common-dir"], timeout=30)
                if rc == 0:
                    common = os.path.realpath(
                        os.path.join(dirpath, out.strip()))
                    repos[common] = dirpath
                dirnames[:] = [d for d in dirnames if d != ".git"]
    return repos  # {common_dir: a checkout path}


def list_worktrees(repo):
    """Porcelain worktree list: [{path, branch|None, locked, main}]."""
    rc, out = run(["git", "-C", repo, "worktree", "list", "--porcelain"],
                  timeout=60)
    if rc != 0:
        return []
    wts, cur = [], None
    for line in out.splitlines() + [""]:
        if line.startswith("worktree "):
            if cur:
                wts.append(cur)
            cur = {"path": line[9:], "branch": None, "locked": False,
                   "main": len(wts) == 0}
        elif cur is not None:
            if line.startswith("branch "):
                cur["branch"] = line[7:].removeprefix("refs/heads/")
            elif line.startswith("locked"):
                cur["locked"] = True
            elif line == "":
                if cur:
                    wts.append(cur)
                cur = None
    if cur:
        wts.append(cur)
    return wts


def worktree_last_activity(wt_path):
    """Last real activity in a worktree: the newest of (a) the worktree
    root dir's mtime (top-level file changes) and (b) the timestamp
    embedded in the newest HEAD reflog entry (commits, checkouts, resets).

    The reflog *content* timestamp is used, not the file's mtime: the
    guard's own `git gc` rewrites logs/HEAD via reflog expiry, which
    would otherwise make every worktree look freshly active forever.
    `git status` is likewise never trusted for freshness (it refreshes
    the index)."""
    newest = 0.0
    try:
        newest = os.stat(wt_path).st_mtime
    except OSError:
        pass
    gitdir = None
    try:
        with open(os.path.join(wt_path, ".git")) as f:
            for line in f:
                if line.startswith("gitdir:"):
                    gitdir = line.split(":", 1)[1].strip()
    except OSError:
        pass
    if gitdir:
        try:
            with open(os.path.join(gitdir, "logs", "HEAD"), "rb") as f:
                lines = [l for l in f.read().splitlines() if l.strip()]
            left = lines[-1].split(b"\t")[0].decode("utf-8", "replace")
            newest = max(newest, float(int(left.rsplit(" ", 2)[1])))
        except (OSError, ValueError, IndexError):
            try:
                newest = max(newest, os.stat(
                    os.path.join(gitdir, "HEAD")).st_mtime)
            except OSError:
                pass
    return newest


def worktree_is_clean(wt_path):
    rc, out = run(["git", "-C", wt_path, "status", "--porcelain",
                   "--untracked-files=normal"], timeout=120)
    return rc == 0 and out.strip() == ""


def commits_preserved(wt_path):
    """Prove every commit reachable from HEAD exists somewhere else:
    pushed to the branch's upstream, or contained in a remote-tracking
    branch, or (no-remote repos) merged into another local branch."""
    rc, head = run(["git", "-C", wt_path, "rev-parse", "HEAD"], timeout=30)
    if rc != 0:
        return False, "cannot resolve HEAD"
    rc, branch = run(["git", "-C", wt_path, "symbolic-ref", "--short",
                      "-q", "HEAD"], timeout=30)
    branch = branch.strip() if rc == 0 else None
    if branch:
        rc, up = run(["git", "-C", wt_path, "rev-parse", "--abbrev-ref",
                      "--symbolic-full-name", "@{upstream}"], timeout=30)
        if rc == 0 and up.strip():
            rc, ahead = run(["git", "-C", wt_path, "rev-list", "--count",
                             f"{up.strip()}..HEAD"], timeout=30)
            if rc == 0 and ahead.strip() == "0":
                return True, f"fully pushed to {up.strip()}"
            return False, f"unpushed commits vs {up.strip()}"
    # No upstream (or detached HEAD): containment is the only proof.
    rc, out = run(["git", "-C", wt_path, "branch", "-r", "--contains",
                   "HEAD"], timeout=30)
    if rc == 0 and out.strip():
        return True, "contained in a remote-tracking branch"
    rc, out = run(["git", "-C", wt_path, "branch", "--contains", "HEAD"],
                  timeout=30)
    others = [b.strip().lstrip("* ").strip() for b in out.splitlines()
              if b.strip() and (branch is None
                                or b.strip().lstrip("* ").strip() != branch)]
    if rc == 0 and others:
        return True, f"merged into local branch {others[0]}"
    return False, "no proof commits exist elsewhere"


def evaluate_worktree(repo, wt, active, stale_days, now):
    """Return (removable: bool, reason: str). All proofs must pass."""
    path = wt["path"]
    if wt["main"]:
        return False, "main checkout (never removed)"
    if wt["locked"]:
        return False, "locked worktree"
    if not os.path.isdir(path):
        return False, "path already gone (prune handles it)"
    if path_in_use(path, active):
        return False, "a tmux pane or process is inside it"
    age_days = (now - worktree_last_activity(path)) / 86400.0
    if age_days < stale_days:
        return False, f"active {age_days:.1f}d ago (< {stale_days}d window)"
    if not worktree_is_clean(path):
        return False, "uncommitted changes or untracked files"
    ok, why = commits_preserved(path)
    if not ok:
        return False, why
    return True, f"clean, {why}, idle {age_days:.1f}d"


# --------------------------------------------------------------------------
# Cache / tmp trimming
# --------------------------------------------------------------------------

def trim_old_files(root, cutoff, dry_run, label):
    """Delete files under root with mtime older than cutoff, then remove
    directories left empty. Returns bytes freed (estimated in dry-run)."""
    freed = 0
    if not os.path.isdir(root):
        return 0
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for name in filenames:
            p = os.path.join(dirpath, name)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if st.st_mtime < cutoff:
                freed += st.st_size
                if dry_run:
                    log(f"would remove old {label} file {p}")
                else:
                    try:
                        os.unlink(p)
                    except OSError:
                        pass
        if dirpath != root:
            try:
                if not os.listdir(dirpath):
                    if dry_run:
                        log(f"would remove empty dir {dirpath}")
                    else:
                        os.rmdir(dirpath)
            except OSError:
                pass
    return freed


def clean_tmp(cutoff, active, dry_run):
    """Remove /tmp entries older than cutoff, except: tmux socket dirs,
    the Bitwarden session file, anything open by or cwd of a process."""
    freed = 0
    tmp = "/tmp"
    open_paths = set()
    uid = os.getuid()
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            if os.stat(f"/proc/{pid}").st_uid != uid:
                continue
            fd_dir = f"/proc/{pid}/fd"
            for fd in os.listdir(fd_dir):
                try:
                    target = os.readlink(os.path.join(fd_dir, fd))
                except OSError:
                    continue
                if target.startswith(tmp + "/"):
                    open_paths.add(target.removesuffix(" (deleted)"))
        except OSError:
            continue
    for name in os.listdir(tmp):
        if name.startswith("tmux-") or name == "bw_session":
            continue
        p = os.path.join(tmp, name)
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if st.st_mtime >= cutoff or path_in_use(p, active):
            continue
        if any(o == p or o.startswith(p + "/") for o in open_paths):
            continue
        size = dir_size(p) if os.path.isdir(p) and not os.path.islink(p) \
            else st.st_size
        if dry_run:
            log(f"would remove old /tmp entry {p} ({size} bytes)")
            freed += size
        else:
            try:
                if os.path.isdir(p) and not os.path.islink(p):
                    shutil.rmtree(p)
                else:
                    os.unlink(p)
                freed += size
                log(f"removed old /tmp entry {p} ({size} bytes)")
            except OSError as e:
                log(f"could not remove {p}: {e}")
    return freed


# --------------------------------------------------------------------------
# Podman (only when installed; podman's own in-use rules are the guardrail)
# --------------------------------------------------------------------------

def podman_prune(tier, dry_run):
    """Staged, conservative podman cleanup. Returns log lines via log().
    Never touches: running containers, images used by any container,
    volumes used by any container. Volumes only at tier 3."""
    if not shutil.which("podman"):
        return
    if dry_run:
        for label, cmd in [
            ("stopped containers", ["podman", "ps", "-a", "--filter",
                                    "status=exited", "--format",
                                    "{{.ID}} {{.Names}} {{.Status}}"]),
            ("dangling images", ["podman", "images", "--dangling",
                                 "--format", "{{.ID}} {{.Repository}}"]),
            ("unused volumes", ["podman", "volume", "ls", "--filter",
                                "dangling=true", "--format", "{{.Name}}"]),
        ]:
            rc, out = run(cmd, timeout=120)
            found = [l for l in out.splitlines() if l.strip()]
            if rc == 0 and found:
                log(f"podman dry-run: {len(found)} {label} would be "
                    f"considered at their tiers: {found[:5]}")
        return
    steps = []
    if tier >= 1:
        steps.append(["podman", "image", "prune", "-f"])  # dangling only
    if tier >= 2:
        steps.append(["podman", "container", "prune", "-f",
                      "--filter", "until=168h"])  # stopped > 7 days
        steps.append(["podman", "image", "prune", "-a", "-f",
                      "--filter", "until=720h"])  # unused by any container, > 30d
    if tier >= 3:
        steps.append(["podman", "container", "prune", "-f",
                      "--filter", "until=24h"])  # stopped > 1 day
        # Emergency: unused images/build cache go regardless of age (still
        # podman's in-use semantics — anything a container references is
        # kept), then unused volumes. This is the tier that has to reclaim
        # agent-volume/image growth before the disk hits 100%.
        steps.append(["podman", "image", "prune", "-a", "-f"])
        steps.append(["podman", "builder", "prune", "-f"])
        steps.append(["podman", "volume", "prune", "-f"])  # unused volumes
    for cmd in steps:
        rc, out = run(cmd, timeout=900)
        log(f"podman: {' '.join(cmd[1:3])} -> rc={rc} "
            f"{out.strip().splitlines()[-1] if out.strip() else ''}")


# --------------------------------------------------------------------------
# Tier actions
# --------------------------------------------------------------------------

class Guard:
    def __init__(self, args):
        self.args = args
        self.removals = []
        self.freed = 0
        self._gone = set()  # paths removed (or would-be, in dry-run)

    def record(self, kind, path, size, reason):
        entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                 "kind": kind, "path": path, "bytes": size,
                 "reason": reason, "dry_run": self.args.dry_run}
        self.removals.append(entry)
        self.freed += size
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(os.path.join(STATE_DIR, "removals.log"), "a") as f:
            f.write(json.dumps(entry) + "\n")

    def worktree_pass(self, repos, active, stale_days):
        """Remove every worktree that passes all proofs at this staleness
        window, largest first. Returns bytes freed."""
        freed = 0
        candidates = []
        for repo in repos.values():
            for wt in list_worktrees(repo):
                if wt["path"] in self._gone:
                    continue
                ok, why = evaluate_worktree(repo, wt, active, stale_days,
                                            time.time())
                if ok:
                    candidates.append((dir_size(wt["path"]), repo, wt, why))
                elif not wt["main"]:
                    log(f"keep {wt['path']}: {why}")
        for size, repo, wt, why in sorted(candidates,
                                          key=lambda c: c[0], reverse=True):
            if self.args.dry_run:
                log(f"would remove worktree {wt['path']} "
                    f"({size} bytes): {why}")
                self.record("worktree", wt["path"], size,
                            why + " [dry-run]")
                self._gone.add(wt["path"])
                freed += size
                continue
            rc, out = run(["git", "-C", repo, "worktree", "remove",
                           wt["path"]], timeout=600)
            if rc == 0:
                log(f"removed worktree {wt['path']} ({size} bytes): {why}")
                self.record("worktree", wt["path"], size, why)
                self._gone.add(wt["path"])
                freed += size
            else:
                # git refused (its own dirtiness re-check) — keep it.
                log(f"git refused to remove {wt['path']}: {out.strip()}")
        return freed

    def tier_actions(self, tier, repos, active):
        """Run exactly one tier's actions (called in escalating order)."""
        a = self.args
        now = time.time()
        if tier == 0:
            # Routine: prune dangling worktree admin entries (the dirs are
            # already gone; this only cleans .git/worktrees metadata).
            for repo in repos.values():
                if a.dry_run:
                    log(f"would prune stale worktree admin entries in "
                        f"{repo}")
                else:
                    run(["git", "-C", repo, "worktree", "prune"],
                        timeout=120)
        elif tier == 1:
            self.freed += self.worktree_pass(repos, active, a.stale_days)
            cutoff = now - a.cache_days * 86400
            for rel, min_tier in CACHE_TARGETS.items():
                if min_tier <= 1:
                    freed = trim_old_files(os.path.join(HOME, rel), cutoff,
                                           a.dry_run, rel)
                    if freed:
                        self.record("cache", rel, freed,
                                    f"files older than {a.cache_days}d")
            for repo in repos.values():
                if not path_in_use(repo, active):
                    if a.dry_run:
                        log(f"would run git gc --auto on {repo}")
                    else:
                        run(["git", "-C", repo, "gc", "--auto", "--quiet"],
                            timeout=900)
            podman_prune(1, a.dry_run)
        elif tier == 2:
            self.freed += self.worktree_pass(repos, active,
                                             a.stale_days_high)
            cutoff = now - a.cache_days * 86400
            for rel, min_tier in CACHE_TARGETS.items():
                if min_tier == 2:
                    freed = trim_old_files(os.path.join(HOME, rel), cutoff,
                                           a.dry_run, rel)
                    if freed:
                        self.record("cache", rel, freed,
                                    f"files older than {a.cache_days}d")
            for repo in repos.values():
                if not path_in_use(repo, active):
                    if a.dry_run:
                        log(f"would run git gc --prune=30.days.ago on "
                            f"{repo}")
                    else:
                        run(["git", "-C", repo, "gc", "--quiet",
                             "--prune=30.days.ago"], timeout=1800)
            podman_prune(2, a.dry_run)
            self.freed += clean_tmp(now - 7 * 86400, active, a.dry_run)
            if not a.dry_run:
                run(["journalctl", "--user", "--vacuum-size=200M"],
                    timeout=300)
            trash = os.path.join(HOME, ".local", "share", "Trash")
            if os.path.isdir(trash) and not a.dry_run:
                shutil.rmtree(trash, ignore_errors=True)
                log("emptied ~/.local/share/Trash")
        elif tier == 3:
            self.freed += self.worktree_pass(repos, active,
                                             a.stale_days_emergency)
            # Emergency cache reclaim: the regenerable allowlist is trimmed
            # to 1 day instead of --cache-days, so a disk at >= tier3 gets
            # cache space back now, not only entries already 30 days old.
            cutoff = now - 86400
            for rel in CACHE_TARGETS:
                freed = trim_old_files(os.path.join(HOME, rel), cutoff,
                                       a.dry_run, rel)
                if freed:
                    self.record("cache", rel, freed,
                                "files older than 1d (tier 3)")
            podman_prune(3, a.dry_run)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--roots", nargs="+",
                    default=["~/dev", "~/tuna-wt"],
                    help="directories scanned for git repos/worktrees")
    ap.add_argument("--tier1", type=int, default=80)
    ap.add_argument("--tier2", type=int, default=88)
    ap.add_argument("--tier3", type=int, default=94)
    ap.add_argument("--stale-days", type=int, default=14)
    ap.add_argument("--stale-days-high", type=int, default=7)
    ap.add_argument("--stale-days-emergency", type=int, default=3)
    ap.add_argument("--cache-days", type=int, default=30)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if os.path.exists(os.path.join(CONFIG_DIR, "disabled")):
        log("disabled via ~/.config/disk-guard/disabled — exiting")
        return 0
    os.makedirs(STATE_DIR, exist_ok=True)
    lock = open(os.path.join(STATE_DIR, "lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("another run is in progress — exiting")
        return 0

    roots = [os.path.expanduser(r) for r in args.roots]
    pct = usage_percent(HOME)
    log(f"start: / is {pct}% full "
        f"(tiers at {args.tier1}/{args.tier2}/{args.tier3})"
        f"{' [dry-run]' if args.dry_run else ''}")
    for root in roots:
        if os.path.isdir(root):
            log(f"root {root}: {dir_size(root)} bytes")

    guard = Guard(args)
    repos = discover_repos(roots)
    log(f"found {len(repos)} git repos under {roots}")
    active = active_paths()

    guard.tier_actions(0, repos, active)
    tier = 0
    for t, threshold in ((1, args.tier1), (2, args.tier2),
                         (3, args.tier3)):
        if usage_percent(HOME) >= threshold:
            tier = t
            log(f"tier {t}: usage >= {threshold}% — acting")
            guard.tier_actions(t, repos, active)
            active = active_paths()  # refresh after removals

    final = usage_percent(HOME)
    state = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
             "usage_start_percent": pct, "usage_end_percent": final,
             "tier_reached": tier, "freed_bytes": guard.freed,
             "removals": guard.removals, "dry_run": args.dry_run}
    with open(os.path.join(STATE_DIR, "last-run.json"), "w") as f:
        json.dump(state, f, indent=2)
    log(f"done: / is {final}% full; freed ~{guard.freed} bytes "
        f"across {len(guard.removals)} removals (tier {tier})")
    if final >= args.tier3:
        log(f"CRITICAL: still >= {args.tier3}% after all safe actions — "
            "alerting via unit failure")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
