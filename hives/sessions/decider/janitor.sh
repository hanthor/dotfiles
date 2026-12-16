#!/bin/bash
# hive-decider janitor: runs on the host after every decider run (ExecStartPost) and
# keeps the decider's home volume from growing without bound. Only touches
# re-creatable things: clones in decider/work, scratch files, build/module caches and
# old Claude session transcripts. Never touches log.md, runs.log, memory or config.
set -uo pipefail
V=$(podman volume inspect hive-decider-home -f '{{.Mountpoint}}') || exit 0
before=$(podman unshare du -sm "$V" | cut -f1)
podman unshare bash -s "$V" <<'IN'
V=$1; D=$V/decider
# Clones / worktrees not touched for 3 days.
find "$D/work" -mindepth 1 -maxdepth 1 -mtime +3 -exec rm -rf {} + 2>/dev/null
# Scratch files the decider leaves in its state dir (keep its logs, items, run outputs).
find "$D" -mindepth 1 -maxdepth 1 -mtime +7 \
  ! -name log.md ! -name runs.log ! -name errors.log ! -name 'run-*.out' ! -name 'items-*.json' \
  ! -name work ! -name revisit-once -exec rm -rf {} + 2>/dev/null
# Error log: keep the last 2000 lines.
[ -f "$D/errors.log" ] && tail -n 2000 "$D/errors.log" > "$D/errors.log.tmp" && mv "$D/errors.log.tmp" "$D/errors.log"
# Caches: drop files not used for 7 days; wipe entirely if still over 3 GB.
find "$V/.cache" -type f -atime +7 -delete 2>/dev/null; find "$V/.cache" -mindepth 1 -type d -empty -delete 2>/dev/null
[ "$(du -sm "$V/.cache" 2>/dev/null | cut -f1)" -gt 3072 ] 2>/dev/null && rm -rf "$V/.cache"/*
# Go module cache (read-only files) over 1.5 GB: clear it; it re-downloads on demand.
if [ -d "$V/go" ] && [ "$(du -sm "$V/go" | cut -f1)" -gt 1536 ]; then chmod -R u+w "$V/go"; rm -rf "$V/go"; fi
# Claude Code session transcripts older than 21 days (memory/ is kept).
find "$V/.claude/projects" -name '*.jsonl' -mtime +21 -delete 2>/dev/null
find "$V/.claude" -maxdepth 2 \( -path '*/shell-snapshots/*' -o -path '*/todos/*' \) -mtime +7 -delete 2>/dev/null
IN
after=$(podman unshare du -sm "$V" | cut -f1)
echo "janitor: decider volume ${before}M -> ${after}M"
# Exited containers / dangling images left by the decider (quadlet uses --rm, belt and braces).
podman container prune -f --filter label=PODMAN_SYSTEMD_UNIT=hive-decider.service >/dev/null 2>&1
exit 0
