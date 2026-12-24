#!/usr/bin/env bash
# Audit whether Stalwart's listeners (8080 http, 8081 http-proxy) are exposed
# outside the tailnet on bihar. Read-only: it only lists state.
# Background: docs/src/servers/stalwart-client-ip.md
set -uo pipefail

usage() {
  echo 'Usage: stalwart-exposure-audit.sh [--only host|cluster] [--context NAME]

Checks that Stalwart ports 8080 and 8081 are not reachable from outside the
tailnet. It is read-only and changes nothing.

  --only host     only firewalld, listening sockets and Tailscale Funnel.
                  Run on bihar, as root.
  --only cluster  only the k3s objects in namespace identity. Run anywhere
                  with a kubeconfig for the cluster.
  --context NAME  kubectl context (default: the current context)

Without --only it runs both. Exit status: 0 no exposure found, 1 exposure
found, 2 usage error, 3 cannot check (never a pass).

It does not read firewalld policies or raw nftables rules, so also probe the
LAN address of bihar from a machine that is off the tailnet.'
}

only=''
kubectl=(kubectl)
while [ "$#" -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --only)
      case "${2:-}" in host|cluster) only=$2 ;; *) usage >&2; exit 2 ;; esac
      shift 2 ;;
    --context)
      [ -n "${2:-}" ] || { usage >&2; exit 2; }
      kubectl+=(--context "$2")
      shift 2 ;;
    *) usage >&2; exit 2 ;;
  esac
done

failed=0
unchecked=0
fail() { echo "FAIL  $*"; failed=1; }
cannot() { echo "cannot check $*" >&2; unchecked=1; }
need() {
  command -v "$1" >/dev/null 2>&1 && return 0
  cannot "$2: $1 is not installed"
  return 1
}

check_cluster() {
  local json found line
  need kubectl 'the cluster' && need jq 'the cluster' || return 0
  if ! json=$("${kubectl[@]}" --request-timeout=15s -n identity get services,pods,ingresses -o json 2>&1); then
    cannot "the cluster (no access with this kubeconfig?): $json"
    return 0
  fi
  # A namespace without the Service means the wrong cluster, not a safe one.
  if ! jq -e 'any(.items[]; .kind == "Service" and .metadata.name == "stalwart")' <<<"$json" >/dev/null 2>&1; then
    cannot 'the cluster: Service identity/stalwart not found (wrong context?)'
    return 0
  fi
  if ! found=$(jq -r '.items[] | "\(.kind) identity/\(.metadata.name)" as $n |
      if .kind == "Service" then
        (select(.spec.type == "NodePort" or .spec.type == "LoadBalancer")
          | "\($n) is type \(.spec.type), node ports \([.spec.ports[]?.nodePort // empty])"),
        (select((.spec.externalIPs // []) != []) | "\($n) has externalIPs \(.spec.externalIPs)")
      elif .kind == "Pod" then
        (select(.spec.hostNetwork == true) | "\($n) uses hostNetwork"),
        (.spec.containers[].ports[]? | select(.hostPort) | "\($n) has hostPort \(.hostPort)")
      else "\($n) publishes a route" end' <<<"$json"); then
    cannot 'the cluster: unexpected kubectl output'
    return 0
  fi
  if [ -z "$found" ]; then
    echo 'ok    cluster: no NodePort, LoadBalancer, externalIPs, hostPort, hostNetwork or Ingress in identity'
    return 0
  fi
  while IFS= read -r line; do fail "$line"; done <<<"$found"
}

# Flatten `firewall-cmd --list-all-zones` to "zone<TAB>key<TAB>value" lines.
flatten_zones() {
  awk '
    /^[^ \t]/ { zone = $1; key = ""; next }
    /^  [a-z][a-z -]*:/ {
      key = $0; sub(/^  /, "", key); sub(/:.*/, "", key)
      value = $0; sub(/^[^:]*:[ \t]*/, "", value)
      if (value != "") print zone "\t" key "\t" value
      next
    }
    NF && key != "" { sub(/^[ \t]+/, ""); print zone "\t" key "\t" $0 }'
}

# covers PORT "443/tcp 1025-65535/tcp ...": is PORT/tcp in the list?
covers() {
  local entry range
  for entry in $2; do
    [ "${entry#*/}" = tcp ] || continue
    range=${entry%/*}
    if [ "$1" -ge "${range%-*}" ] && [ "$1" -le "${range#*-}" ]; then return 0; fi
  done
  return 1
}

# Is PORT listening on an address other than loopback or the tailnet?
listening() {
  awk -v port="$1" '
    { n = split($4, part, ":"); addr = substr($4, 1, length($4) - length(part[n]) - 1) }
    part[n] == port && addr !~ /^(127\.|\[::1\]|\[::ffff:127\.|100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.|\[fd7a:115c:a1e0:)/ { found = 1 }
    END { exit !found }' <<<"$sockets"
}

# Check one zone in one firewalld configuration (runtime or permanent).
check_zone() {
  local scope=$1 zone=$2 where="$1 zone $2" z key value ports='' service info port
  while IFS=$'\t' read -r z key value; do
    [ "$z" = "$zone" ] || continue
    case "$key" in
      target) [ "$value" != ACCEPT ] || ports+=' 1-65535/tcp' ;;
      ports) ports+=" $value" ;;
      interfaces)
        [[ " $value " != *' cni0 '* ]] || fail "$where: the pod bridge cni0 shares a zone with an uplink" ;;
      services)
        for service in $value; do
          if info=$(firewall-cmd "${scope_args[@]}" --info-service="$service" 2>&1); then
            ports+=" $(sed -n 's/^  ports: *//p' <<<"$info")"
          else
            cannot "service $service in $where: $info"
          fi
        done ;;
      forward-ports|'rich rules')
        if [[ $value =~ (^|[^0-9])808[01]([^0-9]|$) ]]; then fail "$where: $key: $value"; fi ;;
    esac
  done <<<"$zones"
  for port in 8080 8081; do
    covers "$port" "$ports" || continue
    if listening "$port"; then
      fail "$where allows $port/tcp and a process listens there (see: ss -ltnp sport = :$port)"
    else
      echo "NOTE  $where allows $port/tcp, but nothing listens there outside the tailnet"
    fi
  done
}

check_host() {
  local sockets zones outside scope zone funnel
  local -a scope_args
  if need tailscale 'Tailscale Funnel' && need jq 'Tailscale Funnel'; then
    if funnel=$(tailscale serve status --json 2>&1) &&
       funnel=$(jq -r '[.. | objects | .AllowFunnel? // empty | to_entries[] | select(.value) | .key] | unique | join(" ")' <<<"$funnel" 2>&1); then
      if [ -n "$funnel" ]; then fail "Tailscale Funnel is public on: $funnel"; else echo 'ok    host: no Tailscale Funnel'; fi
    else
      cannot "Tailscale Funnel: $funnel"
    fi
  fi

  need firewall-cmd firewalld && need ss 'listening sockets' || return 0
  sockets=$(ss -Hltn 2>&1) || { cannot "listening sockets: $sockets"; return 0; }
  zones=$(firewall-cmd --state 2>&1) || { cannot "firewalld (run as root on bihar): $zones"; return 0; }
  zones=$(firewall-cmd --list-all-zones 2>&1) || { cannot "firewalld (run as root on bihar): $zones"; return 0; }
  zones=$(flatten_zones <<<"$zones")
  # Zones that hold a non-tailnet, non-pod interface or a source binding.
  # NetworkManager assigns uplinks at runtime, so only runtime names them.
  outside=$(awk -F'\t' '
    $2 == "interfaces" { n = split($3, i, " "); for (k = 1; k <= n; k++) if (i[k] !~ /^(lo|cni0|flannel.*|tailscale0)$/) print $1 }
    $2 == "sources" { print $1 }' <<<"$zones" | sort -u)
  [ -n "$outside" ] || { cannot 'firewalld: no zone holds an uplink interface'; return 0; }
  for scope in runtime permanent; do
    scope_args=()
    if [ "$scope" = permanent ]; then
      scope_args=(--permanent)
      zones=$(firewall-cmd --permanent --list-all-zones 2>&1) || { cannot "permanent firewalld: $zones"; return 0; }
      zones=$(flatten_zones <<<"$zones")
    fi
    for zone in $outside; do check_zone "$scope" "$zone"; done
  done
  echo "ok    host: read firewalld zones: ${outside//$'\n'/ }"
}

[ "$only" = host ] || check_cluster
[ "$only" = cluster ] || check_host

if [ "$failed" = 1 ]; then echo 'Result: exposure found'; exit 1; fi
if [ "$unchecked" = 1 ]; then echo 'Result: incomplete, some checks could not run' >&2; exit 3; fi
echo 'Result: no exposure found'
