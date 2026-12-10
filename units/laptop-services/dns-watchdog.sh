#!/usr/bin/env bash
# dns-watchdog: Punjab resolves every public name through one upstream — the
# k3s cluster's CoreDNS — with no fallback. On 2026-12-09 that path failed
# intermittently all day (166 EAI_AGAIN errors in the agent session logs),
# stalling every Claude Code session on the box; memory pressure had also
# SIGKILLed systemd-resolved itself that morning. The resolver now has
# fallback DNS and OOM protection (see the systemd role), and this script is
# the last line of defence: run every 2 minutes by dns-watchdog.timer, it
# resolves the probe hosts the same way applications do (getent -> NSS ->
# systemd-resolved). If any probe fails to resolve twice in a row, it
# restarts systemd-resolved so the fallback DNS can take over, and logs the
# restart to the journal (tag dns-watchdog).
#
# Usage: dns-watchdog.sh [--state-file PATH] [--max-failures N] HOST...
# Runs as root (system unit); the consecutive-failure counter lives in /run.
set -uo pipefail

STATE_FILE="/run/dns-watchdog/failures"
MAX_FAILURES=2
PROBES=()

while [[ $# -gt 0 ]]; do
    case "$1" in
        --state-file)
            STATE_FILE="$2"
            shift 2
            ;;
        --max-failures)
            MAX_FAILURES="$2"
            shift 2
            ;;
        --)
            shift
            PROBES+=("$@")
            break
            ;;
        -*)
            echo "dns-watchdog: unknown option: $1" >&2
            exit 2
            ;;
        *)
            PROBES+=("$1")
            shift
            ;;
    esac
done

if [[ ${#PROBES[@]} -eq 0 ]]; then
    echo "dns-watchdog: no probe hosts given" >&2
    exit 2
fi

log() {
    logger -t dns-watchdog "$1"
}

failed=0
for host in "${PROBES[@]}"; do
    if ! getent hosts "$host" >/dev/null 2>&1; then
        log "probe failed: cannot resolve $host"
        failed=1
    fi
done

mkdir -p "$(dirname "$STATE_FILE")"

if [[ $failed -eq 0 ]]; then
    # Healthy again: a single good run clears the streak.
    rm -f "$STATE_FILE"
    exit 0
fi

count=0
if [[ -f $STATE_FILE ]]; then
    count="$(cat "$STATE_FILE" 2>/dev/null || echo 0)"
    [[ $count =~ ^[0-9]+$ ]] || count=0
fi
count=$((count + 1))

if [[ $count -ge $MAX_FAILURES ]]; then
    log "DNS still failing after $count consecutive checks; restarting systemd-resolved"
    systemctl restart systemd-resolved
    rm -f "$STATE_FILE"
else
    echo "$count" >"$STATE_FILE"
    log "DNS probe failure $count/$MAX_FAILURES"
fi
exit 0
