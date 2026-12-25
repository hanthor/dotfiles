#!/usr/bin/env bash
# dns-watchdog: Punjab resolves every public name through one upstream — the
# k3s cluster's CoreDNS — with no fallback. On 2026-12-09 that path failed
# intermittently all day (166 EAI_AGAIN errors in the agent session logs),
# stalling every Claude Code session on the box; memory pressure had also
# SIGKILLed systemd-resolved itself that morning. The resolver now has
# fallback DNS and OOM protection (see units/resilience.sh), and this script is
# the last line of defence: run every 2 minutes by dns-watchdog.timer, it
# resolves the probe hosts the same way applications do (getent -> NSS ->
# systemd-resolved). If any probe fails to resolve twice in a row, it
# restarts systemd-resolved so the fallback DNS can take over, logs the
# restart to the journal (tag dns-watchdog), and posts a short ntfy alert
# when --notify-env points at a readable notify-failure.env (NTFY_SERVER /
# NTFY_TOPIC; the topic is never logged).
#
# Usage: dns-watchdog.sh [--state-file PATH] [--max-failures N]
#                        [--notify-env PATH] HOST...
# Runs as root (system unit); the consecutive-failure counter lives in /run.
set -uo pipefail

STATE_FILE="/run/dns-watchdog/failures"
MAX_FAILURES=2
NOTIFY_ENV=""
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
        --notify-env)
            NOTIFY_ENV="$2"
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

# notify_restart: best-effort ntfy post on resolver restart. Parses (never
# sources) the env file; a missing/unreadable file or failed post is only a
# journal line — DNS recovery must not depend on the notifier.
notify_restart() {
    [[ -n $NOTIFY_ENV && -r $NOTIFY_ENV ]] || return 0
    local server topic host
    server="$(sed -n 's/^NTFY_SERVER=//p' "$NOTIFY_ENV" | head -n1)"
    topic="$(sed -n 's/^NTFY_TOPIC=//p' "$NOTIFY_ENV" | head -n1)"
    [[ -n $topic ]] || return 0
    server="${server:-https://ntfy.sh}"
    host="$(hostname 2>/dev/null || uname -n)"
    curl -fsS --max-time 15 \
        -H "Title: ${host}: DNS watchdog restarted systemd-resolved" \
        -H "Tags: warning" \
        -d "${host}: DNS probes failed $count consecutive checks; systemd-resolved restarted. journalctl -t dns-watchdog" \
        "${server%/}/${topic}" >/dev/null 2>&1 \
        || log "posting restart alert to ntfy failed"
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
    notify_restart
    rm -f "$STATE_FILE"
else
    echo "$count" >"$STATE_FILE"
    log "DNS probe failure $count/$MAX_FAILURES"
fi
exit 0
