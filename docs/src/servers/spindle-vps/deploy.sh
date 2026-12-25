#!/usr/bin/env bash
# Deploy the standalone Matrix stack (Spindle + MAS + Postgres + LiveKit + lk-jwt-service + Caddy).
# Run on himachal-1: it holds the 2026-10-25 backup and the key that decrypts cluster-state.
#
#   ./deploy.sh <vps-tailnet-ip-or-host> [ssh-user]  full deploy (idempotent)
#   ./deploy.sh --render-only <dir>               write the rendered configs to <dir> and stop
#   ./deploy.sh --render-only <dir> --builtin-oidc
#                                                 the same without MAS and Postgres: Spindle signs
#                                                 users in itself. A prototype; it cannot deploy.
#
# Secrets are read from the age-encrypted cluster-state into a private temp directory, then copied
# into /srv/spindle (0700); they are never printed or committed. No ESS chart or workload runs here.
set -euo pipefail

KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BK="${BACKUP_DIR:-$HOME/backups/tunaos-aws-2026-10-25}"
STATE="$BK/cluster-state.himachal.tar.gz.age"
DATA_TAR="$BK/s3/postgres/shutdown-export-2026-10-25/ess_ess-spindle-data.tar.gz"
MAS_DUMP="$BK/s3/postgres/2026-10-25/mas.dump"
export PATH="/home/linuxbrew/.linuxbrew/bin:$PATH"

builtin_oidc=""
args=()
for arg in "$@"; do
  if [ "$arg" = "--builtin-oidc" ]; then builtin_oidc=1; else args+=("$arg"); fi
done
set -- "${args[@]}"

render_only=""
if [ "${1:-}" = "--render-only" ]; then render_only="${2:?usage: --render-only <dir>}"; fi
vps="${1:-}"; user="${2:-ubuntu}"
[ -n "$render_only" ] || [ -n "$vps" ] || { sed -n '2,13p' "$0"; exit 2; }

if [ -n "$builtin_oidc" ]; then
  [ -n "$render_only" ] || { echo "--builtin-oidc only works with --render-only <dir>" >&2; exit 2; }
  [ ! -e "$render_only/mas" ] || { echo "$render_only holds a MAS render; use another directory" >&2; exit 1; }
fi

needed=("$STATE")
[ -n "$builtin_oidc" ] || needed+=("$DATA_TAR" "$MAS_DUMP")
for f in "${needed[@]}"; do [ -f "$f" ] || { echo "missing $f" >&2; exit 1; }; done
for t in age yq jq tar; do command -v "$t" >/dev/null || { echo "need $t" >&2; exit 1; }; done

umask 077
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
out="${render_only:-$work/out}"
mkdir -p "$out"

# ── render ────────────────────────────────────────────────────────────────
age -d -i "$HOME/.ssh/id_ed25519" "$STATE" |
  tar xz -C "$work" ./resources/secrets.yaml ./resources/configmaps.yaml
secret() { # secret <namespace> <name> <key>
  yq -o=json '.' "$work/resources/secrets.yaml" |
    jq -er --arg ns "$1" --arg n "$2" --arg k "$3" '.items[]|select(.metadata.namespace==$ns and .metadata.name==$n)|.data[$k]' |
    base64 -d
}
configmap() { # configmap <namespace> <name> <key>
  yq -o=json '.' "$work/resources/configmaps.yaml" |
    jq -er --arg ns "$1" --arg n "$2" --arg k "$3" '.items[]|select(.metadata.namespace==$ns and .metadata.name==$n)|.data[$k]'
}

secret ess ess-generated ELEMENT_CALL_LIVEKIT_SECRET > "$out/livekit.secret"
[ -s "$out/livekit.secret" ] || { echo "empty secret livekit.secret" >&2; exit 1; }
jq -n --rawfile secret "$out/livekit.secret" '{"keys":{"matrix-rtc": $secret}}' > "$work/livekit-keys.yaml"
yq eval-all 'select(fileIndex == 0) * select(fileIndex == 1)' "$KIT/livekit.yaml" "$work/livekit-keys.yaml" > "$out/livekit.yaml"
yq '.' "$out/livekit.yaml" > /dev/null

render_mas() {
  local k f
  mkdir -p "$out/mas/secrets"
  for k in MAS_SYNAPSE_SHARED_SECRET MAS_ENCRYPTION_SECRET MAS_RSA_PRIVATE_KEY MAS_ECDSA_PRIME256V1_PRIVATE_KEY; do
    secret ess ess-generated "$k" > "$out/mas/secrets/$k"
  done
  secret ess ess-matrix-authentication-service POSTGRES_PASSWORD > "$out/mas/secrets/POSTGRES_PASSWORD"
  for f in "$out"/mas/secrets/*; do [ -s "$f" ] || { echo "empty secret $(basename "$f")" >&2; exit 1; }; done

  # Spindle: production runtime base + delegated-auth block preserved from the old deployment.
  {
    cat "$KIT/spindle.base.toml"
    printf '\n[auth.delegated]\n'
    printf 'issuer = %s\n' "$(jq -Rn --arg v 'https://auth.reilly.asia/' '$v')"
    printf 'introspection_endpoint = %s\n' "$(jq -Rn --arg v 'http://mas:8080/oauth2/introspect' '$v')"
    printf 'homeserver_secret = %s\n' "$(jq -Rs '.' < "$out/mas/secrets/MAS_SYNAPSE_SHARED_SECRET")"
  } > "$out/spindle.toml"

  # MAS: the previous deployment's overrides, repointed at this Compose network and secret paths.
  configmap ess ess-matrix-authentication-service mas-config-underrides.yaml > "$work/underrides.yaml"
  configmap ess ess-matrix-authentication-service mas-config-overrides.yaml |
    sed -e 's#/secrets/ess-matrix-authentication-service/#/config/secrets/#g' \
        -e 's#/secrets/ess-generated/#/config/secrets/#g' \
        -e 's#host: "postgres.postgres.svc.cluster.local"#host: "postgres"#' \
        -e 's#ssl_mode: prefer#ssl_mode: disable#' \
        -e 's#endpoint: "http://ess-synapse.ess.svc.cluster.local.:8008"#endpoint: "http://spindle:8008"#' \
    > "$work/overrides.yaml"
  yq eval-all 'select(fileIndex == 0) * select(fileIndex == 1)' "$work/underrides.yaml" "$work/overrides.yaml" > "$out/mas/config.yaml"
  grep -q '/secrets/ess-' "$out/mas/config.yaml" && { echo "unrewritten secret path left in MAS config" >&2; exit 1; }
  grep -q 'svc.cluster.local' "$out/mas/config.yaml" && { echo "unrewritten cluster hostname left in MAS config" >&2; exit 1; }
  yq '.' "$out/mas/config.yaml" > /dev/null

  cp "$KIT/compose.yaml" "$out/"
  # Caddy mounts the directory caddy-etc/ at /etc/caddy (#513).
  mkdir -p "$out/caddy-etc" && cp "$KIT/Caddyfile" "$out/caddy-etc/Caddyfile"
}

# The same kit files with MAS taken out. Spindle keeps MAS's issuer URL, because clients remember it.
render_builtin_oidc() {
  { echo '# Rendered by deploy.sh --builtin-oidc from spindle.base.toml.'
    sed -n -e 's#^builtin_oidc = false$#builtin_oidc = true\noidc_issuer = "https://auth.reilly.asia/"#' \
        -e '/^\[server\]$/,$p' "$KIT/spindle.base.toml"
  } > "$out/spindle.toml"
  grep -qx 'builtin_oidc = true' "$out/spindle.toml" || { echo "no builtin_oidc line in spindle.base.toml" >&2; exit 1; }

  yq 'del(.services.mas, .services.postgres, .secrets.pg_superuser) |
      .services.caddy.depends_on -= ["mas"] |
      . head_comment = "Rendered by deploy.sh --builtin-oidc from compose.yaml."' \
    "$KIT/compose.yaml" > "$out/compose.yaml"
  mkdir -p "$out/caddy-etc"
  sed -e '/^\t# Login, logout and refresh belong to MAS/,/^\t}$/d' -e 's#mas:8080#spindle:8008#' \
    "$KIT/Caddyfile" > "$out/caddy-etc/Caddyfile"
  if grep -niwE 'mas|postgres' "$out/compose.yaml" "$out/caddy-etc/Caddyfile"; then
    echo "MAS or Postgres left in the built-in OIDC render" >&2; exit 1
  fi
}

if [ -n "$builtin_oidc" ]; then render_builtin_oidc; else render_mas; fi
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

# The containers run as their own uids (Spindle 1000, MAS and Caddy others), so the files they read
# are 0644; the secrets stay private because /srv/spindle itself is 0700 for the ssh user.
rsh 'chmod 700 /srv/spindle'
rsync -a -e "ssh ${ssh_opts[*]}" --chmod=D755,F644 "$out/" "$user@$vps:/srv/spindle/"
# /srv/spindle/Caddyfile is a link to the mounted file, so an edit there reaches Caddy. A regular file
# left by an older kit (it may hold live routes) is kept as Caddyfile.bak-<time>.
rsh 'cd /srv/spindle && { [ -L Caddyfile ] || [ ! -e Caddyfile ] || mv Caddyfile "Caddyfile.bak-$(date -u +%Y%m%dT%H%M%S)"; } && ln -sfn caddy-etc/Caddyfile Caddyfile'
rsh '{ test -s /srv/spindle/pg_superuser.secret || (umask 077; openssl rand -hex 24 > /srv/spindle/pg_superuser.secret); }'

# ── data ──────────────────────────────────────────────────────────────────
if ! rsh 'test -f /srv/spindle/data/.restored'; then
  echo "streaming the Spindle store (~4 GB)..."
  rsh 'sudo tar xzf - -C /srv/spindle/data --exclude=./store.pre723 --no-same-owner && sudo chown -R 1000:1000 /srv/spindle/data && sudo touch /srv/spindle/data/.restored' < "$DATA_TAR"
fi
rsync -a -e "ssh ${ssh_opts[*]}" "$MAS_DUMP" "$user@$vps:/srv/spindle/import/mas.dump"

# ── database ──────────────────────────────────────────────────────────────
rsh 'cd /srv/spindle && docker compose up -d postgres'
rsh 'cd /srv/spindle && for i in $(seq 1 60); do docker compose exec -T postgres pg_isready -U postgres && break; sleep 2; done'
# Role and database are created only when missing; the password never appears on a command line
# that is logged (it is passed as a psql variable read from the mounted secret on the VPS).
psql_script=$(cat <<'SQL'
SELECT format('CREATE ROLE mas_user LOGIN PASSWORD %L', :'pw') WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mas_user') \gexec
SELECT 'CREATE DATABASE mas OWNER mas_user' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'mas') \gexec
SQL
)
printf '%s\n' "$psql_script" | rsh 'cd /srv/spindle && docker compose exec -T postgres psql -U postgres -v ON_ERROR_STOP=1 -v pw="$(cat mas/secrets/POSTGRES_PASSWORD)"'
rsh 'cd /srv/spindle && { test -f import/.mas-restored || { docker compose exec -T postgres pg_restore -U postgres -d mas --no-owner --role=mas_user /import/mas.dump && touch import/.mas-restored; }; }'

# ── run ───────────────────────────────────────────────────────────────────
rsh 'cd /srv/spindle && docker compose pull && docker compose run --rm mas database migrate --config /config/config.yaml && docker compose up -d && docker compose restart caddy spindle'
rsh 'cd /srv/spindle && docker compose exec -T caddy cat /etc/caddy/Caddyfile | cmp - caddy-etc/Caddyfile' ||
  { echo "Caddy does not see /srv/spindle/caddy-etc/Caddyfile; check the caddy service and its mount" >&2; exit 1; }
echo "up. Point matrix.reilly.asia, auth.reilly.asia, and call.reilly.asia to 92.5.82.232; keep the reilly.asia Worker domain unchanged, then:"
echo "  curl https://matrix.reilly.asia/_matrix/client/versions"
echo "  curl https://auth.reilly.asia/.well-known/openid-configuration"
echo "  curl -i https://call.reilly.asia/sfu/get  # GET should return 405"
