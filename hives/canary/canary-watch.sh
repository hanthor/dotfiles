#!/bin/bash
# 30-minute health watch after the canary deploy; rolls back on any failed check.
set -uo pipefail
. "$(dirname "$(readlink -f "$0")")/canary-env.sh"
WATCH_MIN=${WATCH_MIN:-30}
start=$(cat $STATE/deployed-at); before=$(cat $STATE/agents-before 2>/dev/null || echo 1)
errs_before=$(cat $STATE/errors-before-60m 2>/dev/null || echo 0)
deadline=$(( $(date +%s) + WATCH_MIN*60 )); passes=0
fail() { log "health check failed: $1"; CANARY_FROM_WATCH=1 exec $C/canary-rollback.sh "health watch: $1"; }
[[ $FORK_BIN =~ -stacked-([0-9a-f]{7}) ]] && sha=${BASH_REMATCH[1]} || fail "cannot read the build sha from FORK_BIN=$FORK_BIN"
sleep 120
while [ "$(date +%s)" -lt "$deadline" ]; do
  podman inspect -f '{{.State.Running}} {{.RestartCount}}' $CTR 2>/dev/null | grep -q '^true 0$' || fail "$CTR not up cleanly"
  podman exec $CTR hive --version 2>/dev/null | grep -q "$sha" || fail "school is not running the canary binary"
  code=$(curl -s -o /dev/null -m 20 -w '%{http_code}' http://100.66.158.127:3102/api/health); [ "$code" = 200 ] || fail "/api/health returned $code"
  n=$(agents); [ "${n:-0}" -ge "$before" ] && [ "${n:-0}" -gt 0 ] || fail "school reports $n agents (was $before)"
  podman exec $CTR sh -c 'test -r /run/kiro/api-key && test -x /usr/local/sbin/pi && /usr/local/sbin/pi --version >/dev/null 2>&1' || fail "pi/Kiro wiring lost"
  L=$(podman logs --since "$start" $CTR 2>&1)
  e=$(grep -c '"level":"ERROR"' <<<"$L"); p=$(grep -c -E '"level":"(PANIC|FATAL)"|panic:' <<<"$L")
  [ "$p" -eq 0 ] || fail "$p panic/fatal lines"
  [ "$e" -le $(( errs_before * 3 + 20 )) ] || fail "$e ERROR lines since deploy (was $errs_before in the 60 min before)"
  passes=$((passes+1)); sleep 60
done
L=$(podman logs --since "$start" $CTR 2>&1)
ev=$(grep -c 'governor eval complete' <<<"$L"); ta=$(grep -c -E '\[contribute-ws\] (task assigned|ready for work|fix-pr task dispatched)' <<<"$L")
[ "$ev" -ge 1 ] || fail "no governor eval completed in ${WATCH_MIN} min"
[ "$ta" -ge 1 ] || fail "no relay task activity in ${WATCH_MIN} min"
[ "$passes" -ge 5 ] || fail "only $passes health passes"
log "canary healthy: $passes passes, $ev governor evals, $ta relay task events, $e ERROR lines; keeping it (pin stays)"
notify "hive-canary: school canary healthy after ${WATCH_MIN} min ($ev evals, $ta relay events); kept"
