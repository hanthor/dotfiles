#!/bin/bash
# Roll school back from the stacked-PR canary to stock v6.108.0.
#   sudo /var/srv/hives-host/canary/canary-rollback.sh [--restore-data] [reason]
# Restores the pre-canary compose host layer, removes the school pin (so the nightly
# hive-upgrade owns school again), recreates school, and with --restore-data also
# restores school's config/data dir from the pre-canary copy (not normally needed:
# the canary adds no schema or state migrations).
set -uo pipefail
. "$(dirname "$(readlink -f "$0")")/canary-env.sh"
RESTORE=0; [ "${1:-}" = --restore-data ] && { RESTORE=1; shift; }
REASON=${*:-manual}
exec 9>/run/hive-upgrade.lock; flock -w 600 9 || { log "rollback: could not take the hive-upgrade lock"; exit 1; }
log "ROLLBACK school canary: $REASON"; notify "hive-canary: rolling school back to stock 6.108.0 ($REASON)"
[ -z "${CANARY_FROM_WATCH:-}" ] && systemctl stop hive-canary-watch.service 2>/dev/null || true
[ -f $STATE/compose.pre-canary.yaml ] || { log "no pre-canary compose backup at $STATE"; exit 1; }
if grep -q "$FORK_BIN" $COMPOSE; then
  # Only school's two mount names change; keep anything else that happened since.
  sed -i -e "s#bin/$FORK_BIN#bin/$STOCK_BIN#" -e "s#bin/$FORK_DASH#bin/$STOCK_DASH#" $COMPOSE
fi
chcon -t container_file_t $COMPOSE 2>/dev/null
rm -f $H/pin/$SVC
if [ "$RESTORE" = 1 ]; then
  podman stop $CTR >/dev/null 2>&1
  rsync -a --delete $STATE/school-data/ $HIVES/school/ && log "school dir restored from $STATE/school-data"
fi
$H/hives up -d $SVC >/dev/null 2>&1 || { log "compose up failed; restoring the whole pre-canary compose"; cp -p $STATE/compose.pre-canary.yaml $COMPOSE; $H/hives up -d >/dev/null 2>&1; }
sleep 60
v=$(podman exec $CTR hive --version 2>/dev/null | head -1)
log "school now: $v; containers: $(podman ps --format '{{.Names}}={{.Status}}' | grep hives- | tr '\n' ' ')"
notify "hive-canary: school rolled back ($v)"
