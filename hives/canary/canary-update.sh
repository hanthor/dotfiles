#!/bin/bash
# Swap school's canary build for a newer one (same pin, same backups).
#   sudo /var/srv/hives-host/canary/canary-update.sh <new-bin-name> <new-dash-name>
# Both files must already be in $C/. Stops the running watch, repoints school's two
# mounts, updates canary-env.sh (so the rollback still finds them), recreates school
# and starts a fresh 30-minute watch.
set -uo pipefail
. "$(dirname "$(readlink -f "$0")")/canary-env.sh"
NEW_BIN=${1:?bin}; NEW_DASH=${2:?dash}
for f in $NEW_BIN $NEW_DASH; do [ -s $C/$f ] || { log "missing staged $C/$f"; exit 1; }; done
[ -f $H/pin/$SVC ] || { log "school is not pinned to the canary; use canary-deploy.sh"; exit 1; }
exec 9>/run/hive-upgrade.lock; flock -n 9 || { log "hive-upgrade is running; refusing"; exit 1; }
systemctl stop hive-canary-watch.service 2>/dev/null || true
install -m 755 $C/$NEW_BIN $BIN/$NEW_BIN; install -m 644 $C/$NEW_DASH $BIN/$NEW_DASH
chcon -t container_file_t $BIN/$NEW_BIN $BIN/$NEW_DASH 2>/dev/null
cp -p $COMPOSE $STATE/compose.pre-update-$(date -u +%H%M%S).yaml
sed -i -e "s#bin/$FORK_BIN#bin/$NEW_BIN#" -e "s#bin/$FORK_DASH#bin/$NEW_DASH#" $COMPOSE
chcon -t container_file_t $COMPOSE 2>/dev/null
$H/hives config -q >/dev/null 2>&1 || { log "updated compose does not validate"; exit 1; }
sed -i -e "s#^FORK_BIN=.*#FORK_BIN=$NEW_BIN#" -e "s#^FORK_DASH=.*#FORK_DASH=$NEW_DASH#" $C/canary-env.sh
sed -i "s#grep -q cc7fc79#grep -q ${NEW_BIN:21:7}#" $C/canary-watch.sh
date -u +%FT%TZ > $STATE/deployed-at
log "recreating school on $NEW_BIN (was $FORK_BIN)"
$H/hives up -d $SVC >/dev/null 2>&1 || { flock -u 9; $C/canary-rollback.sh "compose up failed on update"; exit 1; }
flock -u 9
notify "hive-canary: school updated to $NEW_BIN; 30 min health watch restarted"
systemd-run --unit=hive-canary-watch --collect --property=SELinuxContext=system_u:system_r:unconfined_t:s0 /usr/bin/bash $C/canary-watch.sh
