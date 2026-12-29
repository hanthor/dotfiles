#!/usr/bin/env bash
# check-identity: synthetic check of the Stalwart identity provider.
#
# Fetches the public OpenID discovery document and probes /healthz/live and
# /healthz/ready. On failure it exits 1 and sends a short alert: at the first
# failed run, then at most every 6 hours while the failure lasts. On success
# it sends nothing and exits 0.
#
# Environment:
#   IDENTITY_ISSUER      issuer to check (default https://id.reilly.asia)
#   IDENTITY_HEALTH_URL  base URL of the health probes (default: the issuer;
#                        set it empty to skip them)
#   NTFY_TOPIC, NTFY_SERVER  ntfy alert path. Without a topic, both are read
#                        from NOTIFY_ENV (default ~/.config/notify-failure.env)
#   DISCORD_WEBHOOK_URL  optional Discord webhook, used as well as ntfy
#   XDG_STATE_HOME  holds check-identity/alerted, the time of the last alert
#                        (default ~/.local/state)
#
# Requires curl and jq. Guide: docs/src/servers/identity-monitoring.md
set -uo pipefail

issuer=${IDENTITY_ISSUER:-https://id.reilly.asia}
issuer=${issuer%/}
health=${IDENTITY_HEALTH_URL-$issuer}
notify_env=${NOTIFY_ENV:-${HOME:-}/.config/notify-failure.env}
state=${XDG_STATE_HOME:-${HOME:-}/.local/state}/check-identity/alerted
repeat_after=21600
failures=()

# The retries absorb a short network fault, so that it does not cause an alert.
fetch() {
  curl -sS --connect-timeout 5 --max-time 15 --retry 2 --retry-connrefused "$@"
}

check_discovery() {
  local url="$issuer/.well-known/openid-configuration" document
  if ! document=$(fetch -f "$url"); then
    failures+=("discovery document unreachable: $url")
    return
  fi
  # Every endpoint must be below the issuer: a wrong proxy header makes
  # Stalwart advertise its internal URL, and sign-in then fails.
  if ! jq -e --arg issuer "$issuer" '
      type == "object" and .issuer == $issuer and
      ([.authorization_endpoint, .token_endpoint, .userinfo_endpoint, .jwks_uri]
        | all(type == "string" and startswith($issuer + "/")))
    ' <<<"$document" >/dev/null 2>&1; then
    failures+=("discovery document invalid (JSON, issuer or endpoints): $url")
  fi
}

check_health() {
  local url="${health%/}/healthz/$1" status
  status=$(fetch -o /dev/null -w '%{http_code}' "$url")
  [ "$status" = 200 ] || failures+=("HTTP ${status:-000} from $url")
}

# post URL [CURL_ARG...]: the URL is a secret, so it goes to curl on stdin and
# not in the arguments, which every local user can read.
post() {
  local url=$1
  shift
  curl -fsS --max-time 15 -o /dev/null "$@" -K - <<<"url = \"$url\""
}

env_value() {
  sed -n "s/^$1=//p" "$notify_env" 2>/dev/null | head -n1
}

# Returns 0 when at least one alert path accepted the alert.
notify() {
  local title=$1 message=$2 topic=${NTFY_TOPIC:-} server=${NTFY_SERVER:-} sent=1
  if [ -z "$topic" ]; then
    topic=$(env_value NTFY_TOPIC)
    server=${server:-$(env_value NTFY_SERVER)}
  fi
  server=${server:-https://ntfy.sh}
  if [ -z "$topic" ] && [ -z "${DISCORD_WEBHOOK_URL:-}" ]; then
    echo "check-identity: no alert path (NTFY_TOPIC or DISCORD_WEBHOOK_URL)" >&2
    return 1
  fi
  if [ -n "$topic" ]; then
    if post "${server%/}/$topic" -H "Title: $title" -H "Tags: warning" -d "$message"; then
      sent=0
    else
      echo "check-identity: could not send the ntfy alert" >&2
    fi
  fi
  if [ -n "${DISCORD_WEBHOOK_URL:-}" ]; then
    if post "$DISCORD_WEBHOOK_URL" -H "Content-Type: application/json" \
      -d "$(jq -nc --arg text "$title"$'\n'"$message" \
        '{content: $text, allowed_mentions: {parse: []}}')"; then
      sent=0
    else
      echo "check-identity: could not send the Discord alert" >&2
    fi
  fi
  return "$sent"
}

alerted_recently() {
  local last now
  last=$(cat "$state" 2>/dev/null) || return 1
  [[ "$last" =~ ^[0-9]+$ ]] || return 1
  now=$(date +%s)
  # A time in the future (the clock moved back) does not suppress the alert.
  ((now >= last && now - last < repeat_after))
}

check_discovery
if [ -n "$health" ]; then
  check_health live
  check_health ready
fi

if [ ${#failures[@]} -eq 0 ]; then
  rm -f "$state"
  echo "check-identity: $issuer OK"
  exit 0
fi

message=$(printf '%s\n' "${failures[@]}")
printf 'check-identity: %s\n' "${failures[@]}" >&2
if ! alerted_recently &&
  notify "$(hostname 2>/dev/null || uname -n): identity check failed" "$message"; then
  mkdir -p "${state%/*}" && date +%s >"$state"
fi
exit 1
