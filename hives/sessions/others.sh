#!/usr/bin/env bash
# Install and start the agy, muse, kiro and opencode contributors. Idempotent.
# Hub tokens are per account, not per backend, so these reuse the registration
# in hive-claude-home. Rerun this after register.sh reissues the tokens.
# Logins come from this host: muse (`muse login`), agy (`agy` sign-in) and the
# hive's personal Kiro key.
set -euo pipefail
cd "$(dirname "$0")"
[[ $(hostname -s) == karnataka ]] || { echo "these run on karnataka only" >&2; exit 1; }
cfg=$HOME/.config
IMG=$(sed -n 's/^Image=//p' hive-claude-contributor.container)
umask 077

kiro=$cfg/hive-claude/kiro-api-key.env
if [[ ! -s $kiro ]]; then
  key=$(sudo -n cat /var/srv/hives/kiro-login/api-key)
  printf 'KIRO_API_KEY=%s\n' "$key" > "$kiro"
fi

# put VOLUME PATH: write stdin to /home/dev/PATH, readable by the container user.
put() {
  podman run --rm -i --user 1000:1000 -v "$1:/home/dev" --entrypoint sh "$IMG" \
    -c 'umask 077; mkdir -p "$(dirname "/home/dev/$1")"; cat > "/home/dev/$1"' sh "$2"
}

src=$(podman volume inspect hive-claude-home -f '{{.Mountpoint}}')/.config/hive/contributor.env
for name in agy muse kiro opencode; do
  vol=hive-$name-home
  backend=$name; [[ $name == kiro ]] && backend=pi
  # muse was on all four hubs; the others only on the tuna-os hives.
  hubs='tunaos\.org'; [[ $name == muse ]] && hubs='.'
  podman run --rm -v "$vol:/home/dev" --entrypoint true "$IMG"
  podman unshare chown -R 1000:1000 "$(podman volume inspect "$vol" -f '{{.Mountpoint}}')"
  # HIVE_HUB, tokens and ids are parallel comma lists: filter them together.
  podman unshare cat "$src" | python3 -I -c '
import re, sys
env = dict(l.split("=", 1) for l in sys.stdin.read().split())
keys = ("HIVE_HUB", "HIVE_REGISTRATION_TOKEN", "CONTRIBUTOR_ID")
rows = [r for r in zip(*(env[k].split(",") for k in keys)) if re.search(sys.argv[1], r[0])]
for i, k in enumerate(keys):
    env[k] = ",".join(r[i] for r in rows)
env["AGENT_BACKEND"] = sys.argv[2]
print("\n".join(f"{k}={v}" for k, v in env.items()))
' "$hubs" "$backend" | put "$vol" .config/hive/contributor.env
  case $name in
    muse) put "$vol" .config/muse/auth.json < "$cfg/muse/auth.json" ;;
    agy) put "$vol" .gemini/antigravity-cli/antigravity-oauth-token < "$HOME/.gemini/antigravity-cli/antigravity-oauth-token" ;;
  esac
  install -D -m 644 "hive-$name-contributor.container" "$cfg/containers/systemd/hive-$name-contributor.container"
done
install -D -m 755 opencode-wrapper.sh "$cfg/hive-contributors/opencode-wrapper.sh"
systemctl --user daemon-reload
systemctl --user restart hive-{muse,kiro,opencode}-contributor.service
echo "agy is installed but not started: systemctl --user start hive-agy-contributor"
