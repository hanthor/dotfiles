#!/usr/bin/env bash
# Install and start the hive contributor and decider on karnataka. Idempotent.
# Usage: ./install.sh [--register]   (--register: issue new hub tokens first)
set -euo pipefail
cd "$(dirname "$0")"
[[ $(hostname -s) == karnataka ]] || { echo "these run on karnataka only" >&2; exit 1; }
cfg=$HOME/.config
missing=0
for f in oauth-token gh-token; do
  [[ -s $cfg/hive-claude/$f.env ]] || { echo "missing $cfg/hive-claude/$f.env" >&2; missing=1; }
done
if (( missing )); then
  echo "oauth-token.env: CLAUDE_CODE_OAUTH_TOKEN=... (claude setup-token)" >&2
  echo "gh-token.env:    GH_TOKEN=...                (gh auth token)" >&2
  exit 1
fi
install -d -m 700 "$cfg/hive-claude"
# Optional second Claude account (CLAUDE_CODE_OAUTH_TOKEN_B).
[[ -e $cfg/hive-claude/oauth-token-b.env ]] || install -m 600 /dev/null "$cfg/hive-claude/oauth-token-b.env"

install -d "$cfg/containers/systemd" "$cfg/systemd/user" "$cfg/hive-decider/opencode" \
  "$HOME/.local/share/hive-decider/private-reports"
install -m 644 hive-claude-contributor.container decider/hive-decider.container "$cfg/containers/systemd/"
install -m 644 decider/hive-decider.timer "$cfg/systemd/user/"
install -m 644 decider/brief.md "$cfg/hive-decider/"
install -m 755 decider/run.sh "$cfg/hive-decider/"
install -m 700 decider/janitor.sh decider/sync-private-reports.sh "$cfg/hive-decider/"
# opencode fallback server password: local only, never committed.
[[ -e $cfg/hive-decider/opencode/service.json ]] ||
  (umask 022; printf '{\n  "password": "%s"\n}\n' "$(openssl rand -base64 32 | tr -d '/+=')" > "$cfg/hive-decider/opencode/service.json")
# The opencode binary comes from the hive host install; drop the mount if absent.
[[ -x /var/srv/hives-host/bin/opencode-2.3.2-decider ]] ||
  sed -i '\#opencode-2.3.2-decider#d' "$cfg/containers/systemd/hive-decider.container"

# The decider runs as uid 1000 in the container; a copied or restored volume can
# end up owned by the host user, and then every run fails with Permission denied.
if vol=$(podman volume inspect hive-decider-home -f '{{.Mountpoint}}' 2>/dev/null); then
  systemctl --user is-active --quiet hive-decider.service || podman unshare chown -R 1000:1000 "$vol"
fi

[[ ${1:-} == --register ]] && ./register.sh
systemctl --user daemon-reload
systemctl --user restart hive-claude-contributor.service
systemctl --user enable --now hive-decider.timer
systemctl --user start --no-block hive-decider.service
# Reissued tokens have to reach the other contributors too, if installed.
if [[ ${1:-} == --register && -e $cfg/containers/systemd/hive-muse-contributor.container ]]; then ./others.sh; fi
