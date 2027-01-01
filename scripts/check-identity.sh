#!/usr/bin/env bash
# check-identity: synthetic check of the Stalwart identity provider.
#
# Fetches the public OpenID discovery document and probes /healthz/live and
# /healthz/ready. It probes the tailnet-only Life Hub too, and warns before the
# TLS certificates of the issuer and the Life Hub expire. On failure it exits 1
# and sends a short alert: at the first failed run, then at most every 6 hours
# while the failure lasts. On success it sends nothing and exits 0.
#
# Environment:
#   IDENTITY_ISSUER      issuer to check (default https://id.reilly.asia)
#   IDENTITY_HEALTH_URL  base URL of the health probes (default: the issuer;
#                        set it empty to skip them)
#   LIFE_HUB_URL         base URL of the Life Hub, probed at /api/method/ping
#                        (default https://life.home.reilly.asia; empty skips it)
#   IDENTITY_CERT_WARN_DAYS  alert when a TLS certificate expires within this
#                        many days (default 14; 0 or empty skips the check;
#                        anything but a number is a failure)
#   NTFY_TOPIC, NTFY_SERVER  ntfy alert path. Without a topic, both are read
#                        from NOTIFY_ENV (default ~/.config/notify-failure.env)
#   DISCORD_WEBHOOK_URL  optional Discord webhook, used as well as ntfy
#   XDG_STATE_HOME  holds check-identity/alerted, the time of the last alert
#                        (default ~/.local/state)
#
# Requires curl and jq, and openssl and timeout for the certificate check; when
# they are missing, that is a failure. Guide: docs/src/servers/identity-monitoring.md
set -uo pipefail

issuer=${IDENTITY_ISSUER:-https://id.reilly.asia}
issuer=${issuer%/}
health=${IDENTITY_HEALTH_URL-$issuer}
life_hub=${LIFE_HUB_URL-https://life.home.reilly.asia}
life_hub=${life_hub%/}
cert_warn_days=${IDENTITY_CERT_WARN_DAYS-14}
cert_secs=0
notify_env=${NOTIFY_ENV:-${HOME:-}/.config/notify-failure.env}
state=${XDG_STATE_HOME:-${HOME:-}/.local/state}/check-identity/alerted
repeat_after=21600
failures=()

# shown URL: the URL without its user:password@, for messages. A failure goes
# to the alert (ntfy.sh by default) and to the journal.
shown() {
  local rest authority
  [[ "$1" == *://* ]] || { printf '%s' "$1"; return; }
  rest=${1#*://}
  authority=${rest%%[/?#]*}
  printf '%s://%s%s' "${1%%://*}" "${authority##*@}" "${rest#"$authority"}"
}

# The retries absorb a short network fault, so that it does not cause an alert.
fetch() {
  curl -sS --connect-timeout 5 --max-time 15 --retry 2 --retry-connrefused "$@"
}

check_discovery() {
  local url="$issuer/.well-known/openid-configuration" document
  if ! document=$(fetch -f "$url"); then
    failures+=("discovery document unreachable: $(shown "$url")")
    return
  fi
  # Every endpoint must be below the issuer: a wrong proxy header makes
  # Stalwart advertise its internal URL, and sign-in then fails.
  if ! jq -e --arg issuer "$issuer" '
      type == "object" and .issuer == $issuer and
      ([.authorization_endpoint, .token_endpoint, .userinfo_endpoint, .jwks_uri]
        | all(type == "string" and startswith($issuer + "/")))
    ' <<<"$document" >/dev/null 2>&1; then
    failures+=("discovery document invalid (JSON, issuer or endpoints): $(shown "$url")")
  fi
}

check_health() {
  local url="${health%/}/healthz/$1" status
  status=$(fetch -o /dev/null -w '%{http_code}' "$url")
  [ "$status" = 200 ] || failures+=("HTTP ${status:-000} from $(shown "$url")")
}

check_life_hub() {
  local url="$life_hub/api/method/ping" document
  if ! document=$(fetch -f "$url"); then
    failures+=("life hub unreachable: $(shown "$url")")
    return
  fi
  jq -e '.message == "pong"' <<<"$document" >/dev/null 2>&1 ||
    failures+=("life hub answered, but not pong: $(shown "$url")")
}

# check_cert_setup: reads IDENTITY_CERT_WARN_DAYS into cert_secs (0 skips the
# certificate check). A value that is not a number, or a missing tool, is a
# failure: a check that is silently off would hide an expiring certificate.
check_cert_setup() {
  local tool
  [ -n "$cert_warn_days" ] || return 0
  if [[ ! "$cert_warn_days" =~ ^[0-9]{1,4}$ ]]; then
    failures+=("IDENTITY_CERT_WARN_DAYS must be a number of days (0 skips the check), not: $cert_warn_days")
    return
  fi
  cert_warn_days=$((10#$cert_warn_days)) # a leading zero is not octal
  [ "$cert_warn_days" -gt 0 ] || return 0
  for tool in openssl timeout; do
    if ! command -v "$tool" >/dev/null 2>&1; then
      failures+=("$tool not found: cannot check the TLS certificates")
      return
    fi
  done
  cert_secs=$((cert_warn_days * 86400))
}

# check_cert URL: warns when the TLS certificate of an https URL expires within
# IDENTITY_CERT_WARN_DAYS. A host that gives no certificate is skipped: the
# other checks already report that it is unreachable. A certificate that
# openssl cannot read is a failure. The URL may have a user@, a port (an empty
# one is 443), a path, a query and a bracketed IPv6 host. An IP address gets no
# SNI: it is not a valid server name.
check_cert() {
  local hostport host port rest cert sni=()
  [ "$cert_secs" -gt 0 ] || return 0
  [[ "$1" == https://* ]] || return 0
  hostport=${1#https://}
  hostport=${hostport%%[/?#]*}
  hostport=${hostport##*@}
  if [[ "$hostport" == \[*\]* ]]; then
    host=${hostport%%]*}
    host=${host#[}
    rest=${hostport#*]}
    port=${rest#:}
    [ "$port" != "$rest" ] || port=443
    [ -n "$port" ] || port=443
    hostport="[$host]:$port"
  else
    host=${hostport%%:*}
    port=443
    [[ "$hostport" != *:* ]] || port=${hostport##*:}
    [ -n "$port" ] || port=443
    [[ "$host" =~ ^[0-9]+(\.[0-9]+){3}$ ]] || sni=(-servername "$host")
    hostport="$host:$port"
  fi
  cert=$(timeout 15 openssl s_client -connect "$hostport" "${sni[@]}" \
    </dev/null 2>/dev/null | sed -n '/-----BEGIN CERTIFICATE-----/,/-----END CERTIFICATE-----/p')
  [ -n "$cert" ] || return 0
  if ! openssl x509 -noout <<<"$cert" >/dev/null 2>&1; then
    failures+=("could not read the certificate of $hostport")
  elif ! openssl x509 -noout -checkend 0 <<<"$cert" >/dev/null 2>&1; then
    failures+=("certificate of $hostport has expired")
  elif ! openssl x509 -noout -checkend "$cert_secs" <<<"$cert" >/dev/null 2>&1; then
    failures+=("certificate of $hostport expires within $cert_warn_days days")
  fi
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
[ -z "$life_hub" ] || check_life_hub
check_cert_setup
check_cert "$issuer"
[ -z "$life_hub" ] || check_cert "$life_hub"

if [ ${#failures[@]} -eq 0 ]; then
  rm -f "$state"
  echo "check-identity: $(shown "$issuer") OK"
  exit 0
fi

message=$(printf '%s\n' "${failures[@]}")
printf 'check-identity: %s\n' "${failures[@]}" >&2
if ! alerted_recently &&
  notify "$(hostname 2>/dev/null || uname -n): identity check failed" "$message"; then
  mkdir -p "${state%/*}" && date +%s >"$state"
fi
exit 1
