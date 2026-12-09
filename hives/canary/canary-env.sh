# shellcheck shell=bash
# Shared settings for the school stacked-PR canary (hivecommons/hive#22637).
H=/var/srv/hives-host; HIVES=/var/srv/hives; BIN=$H/bin; C=$H/canary
HOST=$(hostname -s); COMPOSE=$H/compose.$HOST.yaml
SVC=school; CTR=hives-school-1
FORK_BIN=hive-6.108.0-stacked-da1f0fd38-amd64
FORK_DASH=dashboard-6.108.0-stacked-da1f0fd38.html
STOCK_BIN=hive-6.108.0-amd64
STOCK_DASH=dashboard-6.108.0.html
STATE=$C/state            # backups of compose, hive-upgrade, school data
log() { logger -t hive-canary -- "$*"; echo "hive-canary: $(date -u +%FT%TZ) $*"; }
NTFY_TOPIC=$(sed -nE 's/^NTFY_TOPIC="?([^"]*)"?$/\1/p' $HIVES/.env 2>/dev/null | head -1)
notify() { [ -n "$NTFY_TOPIC" ] && curl -fsS -m 10 -d "$*" "https://ntfy.sh/$NTFY_TOPIC" >/dev/null 2>&1 || true; }
TOKEN=$(sed -nE 's/^HIVE_DASHBOARD_TOKEN="?([^"]*)"?$/\1/p' $HIVES/.env | head -1)
api() { podman exec $CTR curl -sS -m 30 -H "X-Hive-Internal: $TOKEN" "http://127.0.0.1:3002$1"; }
agents() { api /api/status | jq '[.agents[]|select(.enabled!=false)]|length' 2>/dev/null || echo 0; }
