#!/usr/bin/env bash
# Deploy the standalone Matrix stack (Spindle + LiveKit + lk-jwt-service + Caddy).
# Run on himachal-1: it holds the 2026-10-25 backup and the key that decrypts cluster-state.
#
#   ./deploy.sh <vps-tailnet-ip-or-host> [ssh-user]  full deploy (idempotent)
#   ./deploy.sh --render-only <dir>               write the rendered configs to <dir> and stop
#   ./deploy.sh --render-only <dir> --stalwart    the same, plus Stalwart sign-in in spindle.toml (#501)
#
# A full deploy needs a host whose store is already in place (data/.restored); see README.md.
# Secrets are read from the age-encrypted cluster-state into a private temp directory, then copied
# into /srv/spindle (0700); they are never printed or committed. The Stalwart client secret comes
# from Bitwarden. No ESS chart or workload runs here.
set -euo pipefail

KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BK="${BACKUP_DIR:-$HOME/backups/tunaos-aws-2026-10-25}"
STATE="$BK/cluster-state.himachal.tar.gz.age"
STALWART_ITEM="spindle-stalwart-oidc" # Bitwarden login; password = secret of the OAuth client `spindle`
export PATH="/home/linuxbrew/.linuxbrew/bin:$PATH"

render_only=""
if [ "${1:-}" = "--render-only" ]; then render_only="${2:?usage: --render-only <dir>}"; fi
stalwart=""
if [ -n "$render_only" ] && [ $# -eq 3 ] && [ "$3" = "--stalwart" ]; then
  stalwart=1
elif [[ " $* " == *" --stalwart "* ]] || { [ -n "$render_only" ] && [ $# -gt 2 ]; }; then
  echo "usage: --render-only <dir> [--stalwart]; --stalwart cannot deploy" >&2; exit 2
fi
vps="${1:-}"; user="${2:-ubuntu}"
[ -n "$render_only" ] || [ -n "$vps" ] || { sed -n '2,12p' "$0"; exit 2; }

[ -f "$STATE" ] || { echo "missing $STATE" >&2; exit 1; }
for t in age yq jq tar; do command -v "$t" >/dev/null || { echo "need $t" >&2; exit 1; }; done

umask 077
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
out="${render_only:-$work/out}"
mkdir -p "$out"

# ── render ────────────────────────────────────────────────────────────────
age -d -i "$HOME/.ssh/id_ed25519" "$STATE" |
  tar xz -C "$work" ./resources/secrets.yaml
secret() { # secret <namespace> <name> <key>
  yq -o=json '.' "$work/resources/secrets.yaml" |
    jq -er --arg ns "$1" --arg n "$2" --arg k "$3" '.items[]|select(.metadata.namespace==$ns and .metadata.name==$n)|.data[$k]' |
    base64 -d
}

secret ess ess-generated ELEMENT_CALL_LIVEKIT_SECRET > "$out/livekit.secret"
[ -s "$out/livekit.secret" ] || { echo "empty secret livekit.secret" >&2; exit 1; }
jq -n --rawfile secret "$out/livekit.secret" '{"keys":{"matrix-rtc": $secret}}' > "$work/livekit-keys.yaml"
yq eval-all 'select(fileIndex == 0) * select(fileIndex == 1)' "$KIT/livekit.yaml" "$work/livekit-keys.yaml" > "$out/livekit.yaml"
yq '.' "$out/livekit.yaml" > /dev/null

cp "$KIT/compose.yaml" "$out/"
cp "$KIT/spindle.base.toml" "$out/spindle.toml"
# Caddy mounts the directory caddy-etc/ at /etc/caddy (#513).
mkdir -p "$out/caddy-etc" && cp "$KIT/Caddyfile" "$out/caddy-etc/Caddyfile"
if [ -n "$stalwart" ]; then
  # Spindle stays the issuer and signs users in through Stalwart; its own password login stays on.
  BW_SESSION="$("$KIT/../../../../scripts/bw-unlock.sh")" bw get password "$STALWART_ITEM" \
    > "$out/stalwart-client.secret" || true
  grep -q . "$out/stalwart-client.secret" ||
    { rm -f "$out/spindle.toml"; echo "no password in Bitwarden item $STALWART_ITEM (new item? run bw sync)" >&2; exit 1; }
  { printf '\n'; cat "$KIT/spindle.stalwart.toml"; } >> "$out/spindle.toml"
fi
python3 - "$out/spindle.toml" <<'PY'
import sys, tomllib
tomllib.load(open(sys.argv[1], "rb"))
PY

if [ -n "$render_only" ]; then
  echo "rendered into $render_only (secrets inside; remove it when done)"
  trap - EXIT; rm -rf "$work"; exit 0
fi

# ── ship ──────────────────────────────────────────────────────────────────
ssh_opts=(-o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30)
rsh() { ssh "${ssh_opts[@]}" "$user@$vps" "$@"; }
rsh 'docker --version >/dev/null && test -d /srv/spindle' || { echo "VPS not bootstrapped (cloud-init.yaml)" >&2; exit 1; }
[ "$(rsh uname -m)" = aarch64 ] || echo "warning: VPS is not aarch64; the compose image is the arm64 build" >&2

# A host without this marker has no store yet. The 2026-10-25 snapshot predates built-in OIDC, so
# its accounts need `spindle import-mas` first; this script does not restore it.
rsh 'test -f /srv/spindle/data/.restored' ||
  { echo "no /srv/spindle/data/.restored on the VPS; nothing was changed. See the recovery note in README.md." >&2; exit 1; }

# The containers run as their own uids (Spindle 1000, Caddy and LiveKit others), so the files they read
# are 0644; the secrets stay private because /srv/spindle itself is 0700 for the ssh user.
rsh 'chmod 700 /srv/spindle'
# The live files may hold settings the kit lacks; keep a copy of each before the rsync replaces it.
rsh 'cd /srv/spindle && ts=$(date -u +%Y%m%dT%H%M%SZ) && for f in compose.yaml caddy-etc/Caddyfile spindle.toml; do if [ -f "$f" ]; then cp -p "$f" "$f.bak-$ts" || exit 1; fi; done'
rsync -a -e "ssh ${ssh_opts[*]}" --chmod=D755,F644 "$out/" "$user@$vps:/srv/spindle/"
# /srv/spindle/Caddyfile is a link to the mounted file, so an edit there reaches Caddy. A regular file
# left by an older kit (it may hold live routes) is kept as Caddyfile.bak-<time>.
rsh 'cd /srv/spindle && { [ -L Caddyfile ] || [ ! -e Caddyfile ] || mv Caddyfile "Caddyfile.bak-$(date -u +%Y%m%dT%H%M%S)"; } && ln -sfn caddy-etc/Caddyfile Caddyfile'

# ── run ───────────────────────────────────────────────────────────────────
rsh 'cd /srv/spindle && docker compose pull && docker compose up -d && docker compose restart caddy spindle'
rsh 'cd /srv/spindle && docker compose exec -T caddy cat /etc/caddy/Caddyfile | cmp - caddy-etc/Caddyfile' ||
  { echo "Caddy does not see /srv/spindle/caddy-etc/Caddyfile; check the caddy service and its mount" >&2; exit 1; }
echo "up. Point matrix.reilly.asia, auth.reilly.asia, and call.reilly.asia to 92.5.82.232; keep the reilly.asia Worker domain unchanged, then:"
echo "  curl https://matrix.reilly.asia/_matrix/client/versions"
echo "  curl https://auth.reilly.asia/.well-known/openid-configuration"
echo "  curl -i https://call.reilly.asia/sfu/get  # GET should return 405"
