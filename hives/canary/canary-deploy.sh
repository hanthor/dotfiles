#!/bin/bash
# Deploy the stacked-PR canary binary to school only (hivecommons/hive#22637).
#   sudo /var/srv/hives-host/canary/canary-deploy.sh
# Preconditions: this host holds the lease and runs the hives, the fork binary and
# dashboard are staged in $C/, and nothing else holds the hive-upgrade lock.
set -uo pipefail
. "$(dirname "$(readlink -f "$0")")/canary-env.sh"
[ -e $H/maintenance ] && { log "maintenance file present; refusing"; exit 1; }
podman inspect -f '{{.State.Running}}' $CTR 2>/dev/null | grep -q true || { log "$CTR not running here; refusing"; exit 1; }
exec 9>/run/hive-upgrade.lock; flock -n 9 || { log "hive-upgrade is running; refusing"; exit 1; }
grep -q "bin/$STOCK_BIN" <(sed -n '/^  school:$/,/^  reef:$/p' $COMPOSE) || { log "school is not on $STOCK_BIN; refusing"; exit 1; }
for f in $FORK_BIN $FORK_DASH; do [ -s $C/$f ] || { log "missing staged $C/$f"; exit 1; }; done

mkdir -p $STATE $H/pin; chmod 700 $STATE
cp -p $COMPOSE $STATE/compose.pre-canary.yaml
cp -p $H/hive-upgrade $STATE/hive-upgrade.pre-canary
log "copying school's dir to $STATE/school-data (full copy)"
rsync -a --delete $HIVES/school/ $STATE/school-data/ || { log "school copy failed; refusing"; exit 1; }
before=$(agents); echo "$before" > $STATE/agents-before
podman logs --since 60m $CTR 2>&1 | grep -c '"level":"ERROR"' > $STATE/errors-before-60m || true
log "school agents before: $before; errors in the last 60m: $(cat $STATE/errors-before-60m)"

install -m 755 $C/$FORK_BIN $BIN/$FORK_BIN; install -m 644 $C/$FORK_DASH $BIN/$FORK_DASH
chcon -t container_file_t $BIN/$FORK_BIN $BIN/$FORK_DASH 2>/dev/null
# Pin first, then the hive-upgrade that honours it: from here the nightly upgrade
# leaves school alone (one writer for school's image and binary: this canary).
echo "stacked-PR canary of tuna-os/hive canary/v6.108.0-stacked-prs (hivecommons/hive#22637), $(date -u +%F); release with canary-rollback.sh" > $H/pin/$SVC
install -m 755 $C/hive-upgrade $H/hive-upgrade
sed -i '/^  school:$/,/^  [a-z][a-z0-9_-]*:$/{s#bin/'$STOCK_BIN'#bin/'$FORK_BIN'#;s#bin/'$STOCK_DASH'#bin/'$FORK_DASH'#}' $COMPOSE
chcon -t container_file_t $COMPOSE 2>/dev/null
$H/hives config -q >/dev/null 2>&1 || { log "canary compose does not validate"; cp -p $STATE/compose.pre-canary.yaml $COMPOSE; rm -f $H/pin/$SVC; exit 1; }
date -u +%FT%TZ > $STATE/deployed-at
log "recreating school on $FORK_BIN"
$H/hives up -d $SVC >/dev/null 2>&1 || { flock -u 9; $C/canary-rollback.sh "compose up failed"; exit 1; }
flock -u 9
notify "hive-canary: school now on the stacked-PR canary ($FORK_BIN); 30 min health watch started"
systemd-run --unit=hive-canary-watch --collect --property=SELinuxContext=system_u:system_r:unconfined_t:s0 /usr/bin/bash $C/canary-watch.sh
log "deployed; watch: journalctl -t hive-canary -f"
