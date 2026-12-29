#!/usr/bin/env bash
# Audit whether Stalwart's listeners (8080 http, 8081 http-proxy) and the
# `tailscale serve` ports in front of them (8445, 8446) are exposed outside the
# tailnet on bihar. Read-only: it only lists state.
# Background: docs/src/servers/stalwart-client-ip.md
set -uo pipefail

usage() {
  echo 'Usage: stalwart-exposure-audit.sh [--only host|cluster] [--context NAME]

Checks that Stalwart ports 8080 and 8081, and the tailscale serve ports 8445 and
8446 that lead to them, are not reachable from outside the tailnet. It is
read-only and changes nothing.

  --only host     only firewalld, listening sockets and Tailscale Funnel.
                  Run on bihar, as root.
  --only cluster  only the Services, Pods and Ingresses in namespaces identity
                  and home-proxy, whose Caddy forwards to Stalwart. Run
                  anywhere with a kubeconfig for the cluster.
  --context NAME  kubectl context (default: the current context)

Without --only it runs both. Exit status: 0 no exposure found, 1 exposure
found, 2 usage error, 3 cannot check (never a pass).

A listener on a tailnet address is an exposure if a zone of the LAN allows its
port: a LAN machine can reach that address through a static route to bihar.

Local container and VM bridges (Docker, Podman, libvirt, LXC, Incus) are not
the LAN. A NOTE names a zone that holds only such networks; its rules are not
checked. Any other unknown interface or source counts as the LAN.

A port that a zone allows is reported even if a reject rule closes it again.
The audit does not check which pods can connect. It does not read firewalld
policies, raw nftables rules, or custom routes such as Gateway API, so also probe
the LAN, tailnet and Service addresses from a LAN machine that is off the tailnet.'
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

# The listeners, and the tailscale serve ports: 8445 to 8080, 8446 to 8081.
stalwart_ports='8080 8081 8445 8446'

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
  need kubectl 'the cluster' && need jq 'the cluster' || return 0
  check_namespace identity stalwart
  check_namespace home-proxy
}

# check_namespace NAMESPACE [SERVICE]: does anything there publish a workload?
check_namespace() {
  local ns=$1 service=${2:-} json found line
  if ! json=$("${kubectl[@]}" --request-timeout=15s -n "$ns" get services,pods,ingresses -o json 2>&1); then
    cannot "namespace $ns (no access with this kubeconfig?): $json"
    return 0
  fi
  # kubectl lists a missing namespace as empty. That means the wrong cluster or
  # a moved workload, not a safe one.
  if ! jq -e --arg service "$service" 'any(.items[]; .kind == "Pod") and
      ($service == "" or any(.items[]; .kind == "Service" and .metadata.name == $service))' <<<"$json" >/dev/null 2>&1; then
    cannot "namespace $ns: no Pod${service:+ or no Service $service} found (wrong context?)"
    return 0
  fi
  if ! found=$(jq -r --arg ns "$ns" '.items[] | "\(.kind) \($ns)/\(.metadata.name)" as $n |
      if .kind == "Service" then
        (select(.spec.type == "NodePort" or .spec.type == "LoadBalancer")
          | "\($n) is type \(.spec.type), node ports \([.spec.ports[]?.nodePort // empty])"),
        (select((.spec.externalIPs // []) != []) | "\($n) has externalIPs \(.spec.externalIPs)")
      elif .kind == "Pod" then
        (select(.spec.hostNetwork == true) | "\($n) uses hostNetwork"),
        ((.spec.containers[], .spec.initContainers[]?).ports[]?
          | select(.hostPort) | "\($n) has hostPort \(.hostPort)")
      else "\($n) publishes a route" end' <<<"$json"); then
    cannot "namespace $ns: unexpected kubectl output"
    return 0
  fi
  if [ -z "$found" ]; then
    echo "ok    cluster: no NodePort, LoadBalancer, externalIPs, hostPort, hostNetwork or Ingress in $ns"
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

# covers PORT "443 1025-65535 ...": is PORT in the list?
covers() {
  local range
  for range in $2; do
    if [ "$1" -ge "${range%-*}" ] && [ "$1" -le "${range#*-}" ]; then return 0; fi
  done
  return 1
}

# Is this address or CIDR completely inside the tailnet?
in_tailnet() {
  [[ $1 =~ ^100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9.]+(/(1[0-9]|2[0-9]|3[0-2]))?$ ||
     $1 =~ ^fd7a:115c:a1e0:[0-9a-f:]*(/(4[89]|[5-9][0-9]|1[01][0-9]|12[0-8]))?$ ]]
}

# Is it completely inside the k3s pod (10.42) or Service (10.43) range?
in_cluster() { [[ $1 =~ ^10\.4[23]\.[0-9.]+(/(1[6-9]|2[0-9]|3[0-2]))?$ ]]; }

# Does this source contain, or is it in, the k3s pod range 10.42.0.0/16?
holds_pods() {
  local shift=0
  [[ $1 =~ ^10\.([0-9]+)\.[0-9.]+(/([0-9]+))?$ ]] || return 1
  if [ "${BASH_REMATCH[3]:-32}" -lt 16 ]; then shift=$((16 - BASH_REMATCH[3])); fi
  [ $((BASH_REMATCH[1] >> shift)) -eq $((42 >> shift)) ]
}

# The next functions read one zone for check_zone. They add the TCP ports that
# the zone opens to its variable "ports", and use its "where" in messages.
add_port() {
  if [[ $1 =~ ^[0-9]+(-[0-9]+)?$ ]]; then ports+=" $1"; else cannot "$where: port '$1' in: $2"; fi
}

# add_ports "8080/tcp 53/udp"
add_ports() {
  local entry
  for entry in $1; do [ "${entry#*/}" != tcp ] || add_port "${entry%/*}" "$1"; done
}

# A client selects its own source port, so an open source port opens every port.
add_source_ports() { [[ " $1 " != *'/tcp '* ]] || ports+=' 1-65535'; }

add_protocols() { [[ ! " $1 " =~ \ (tcp|6)\  ]] || ports+=' 1-65535'; }

add_service() {
  local info key value include
  [[ $services_seen != *" $1 "* ]] || return 0
  services_seen+=" $1 "
  info=$(firewall-cmd "${scope_args[@]}" --info-service="$1" 2>&1) || { cannot "service $1 in $where: $info"; return 0; }
  while IFS=: read -r key value; do
    case "$key" in
      '  ports') add_ports "$value" ;;
      '  protocols') add_protocols "$value" ;;
      '  source-ports') add_source_ports "$value" ;;
      '  includes') for include in $value; do add_service "$include"; done ;;
    esac
  done <<<"$info"
}

# check_forward PORT PROTOCOL TO_PORT TO_ADDRESS
check_forward() {
  local target=${3:-$1} address=$4 text="port $1 to ${4:-this host} port ${3:-$1}" port ports_there=$stalwart_ports own
  [ "$2" = tcp ] || return 0
  if [ -z "$address" ]; then add_port "$target" "forward of $text"; return 0; fi
  [[ $target =~ ^[0-9]+(-[0-9]+)?$ ]] || { cannot "$where: forward of $text"; return 0; }
  if in_cluster "$address"; then ports_there+=' 443'; fi # 443 is home-proxy
  for port in $ports_there; do
    covers "$port" "$target" || continue
    if ! in_cluster "$address" && [[ $address != 127.* ]]; then
      need ip "$where: forward of $text" || return 0
      own=$(ip -o addr show to "$address" 2>&1) || { cannot "$where: forward of $text: $own"; return 0; }
      if [ -z "$own" ]; then echo "NOTE  $where forwards $text, which is another host"; return 0; fi
    fi
    fail "$where forwards $text, which can reach Stalwart"
    return 0
  done
}

# attribute NAME RULE: print the value of NAME="value".
attribute() {
  local pattern=" $1=\"([^\"]*)\""
  [[ ! $2 =~ $pattern ]] || printf '%s' "${BASH_REMATCH[1]}"
}

check_rich_rule() {
  local rule=$1 word element='' action='' address
  local source='source address="([^"]*)"'
  local -a words
  # Without its attributes, a rule is only its keywords.
  read -ra words <<<"$(sed -E 's/ [a-z-]+=("[^"]*"|[^ "]*)/ /g' <<<"$rule")"
  [ "${words[0]:-}" = rule ] || { cannot "$where: rich rule: $rule"; return 0; }
  for word in "${words[@]:1}"; do
    case "$word" in
      source|destination|NOT|log|nflog|audit|limit) ;;
      accept|reject|drop|mark) action=$word ;;
      *) element+=$word ;;
    esac
  done
  case "$action" in reject|drop|mark) return 0 ;; esac
  # "source NOT address" does not match, so it counts as open to everyone. So
  # does a MAC address or an ipset, which can hold more than tailnet addresses.
  # A tailnet destination limits nobody: the LAN can route to that address.
  if [[ $rule != *' invert='* && $rule =~ $source ]]; then
    address=${BASH_REMATCH[1]}
    if in_tailnet "$address" || in_cluster "$address"; then return 0; fi
    if is_local_source "$address"; then
      echo "NOTE  $where has a rule for local containers or VMs only: $rule"
      return 0
    fi
  fi
  case "$element" in
    forward-port)
      check_forward "$(attribute port "$rule")" "$(attribute protocol "$rule")" \
        "$(attribute to-port "$rule")" "$(attribute to-addr "$rule")"
      return 0 ;;
    icmp-block|icmp-type|masquerade|tcp-mss-clamp) return 0 ;;
    ''|service|port|source-port|protocol) [ "$action" = accept ] || return 0 ;;
    *) cannot "$where: rich rule: $rule"; return 0 ;;
  esac
  case "$element" in
    '') ports+=' 1-65535' ;;
    service) add_service "$(attribute name "$rule")" ;;
    port) add_ports "$(attribute port "$rule")/$(attribute protocol "$rule")" ;;
    source-port) add_source_ports "$(attribute port "$rule")/$(attribute protocol "$rule")" ;;
    protocol) add_protocols "$(attribute value "$rule")" ;;
  esac
}

# Where does PORT listen? Prints "tailnet" if only on tailnet addresses, "open"
# if on any other address, and nothing if a LAN machine cannot reach it: on
# loopback, or on a socket that is bound to the interface tailscale0.
listening() {
  awk -v port="$1" '
    { n = split($4, part, ":"); addr = substr($4, 1, length($4) - length(part[n]) - 1) }
    part[n] != port || addr ~ /^(127\.|\[::1\]|\[::ffff:127\.)|%tailscale0$/ { next }
    addr ~ /^(100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.|\[fd7a:115c:a1e0:)/ { tailnet = 1; next }
    { open = 1 }
    END { if (open) print "open"; else if (tailnet) print "tailnet" }' <<<"$sockets"
}

# Check one zone in one firewalld configuration (runtime or permanent).
check_zone() {
  local scope=$1 zone=$2 where="$1 zone $2" z key value ports='' services_seen='' item port
  local forward='^port=([^:]*):proto=([^:]*):toport=([^:]*):toaddr=(.*)$'
  while IFS=$'\t' read -r z key value; do
    [ "$z" = "$zone" ] || continue
    case "$key" in
      target)
        if [ "$value" = ACCEPT ]; then
          ports+=' 1-65535'
          # firewalld applies this target to forwarded packets also.
          ! is_uplink_zone "$zone" || fail "$where has target ACCEPT, so it also forwards the LAN to the pods"
        fi ;;
      ports) add_ports "$value" ;;
      protocols) add_protocols "$value" ;;
      source-ports) add_source_ports "$value" ;;
      sources)
        for item in $value; do
          if is_uplink_zone "$zone" && holds_pods "$item"; then
            fail "$where: the pod range (source $item) shares a zone with an uplink"
          fi
        done ;;
      services) for item in $value; do add_service "$item"; done ;;
      forward-ports)
        for item in $value; do
          if [[ $item =~ $forward ]]; then
            check_forward "${BASH_REMATCH[@]:1:4}"
          else
            cannot "$where: forward-ports: $item"
          fi
        done ;;
      'rich rules') check_rich_rule "$value" ;;
    esac
  done <<<"$zones"
  for port in $stalwart_ports; do
    covers "$port" "$ports" || continue
    case "$(listening "$port")" in
      open) fail "$where allows $port/tcp and a process listens there (see: ss -ltnp sport = :$port)" ;;
      tailnet) fail "$where allows $port/tcp and a process listens there on a tailnet address, which a LAN machine can reach through a static route" ;;
      *) echo "NOTE  $where allows $port/tcp, but nothing listens there that a LAN machine can reach" ;;
    esac
  done
}

# Is this a bridge that Docker, Podman, libvirt, LXC or Incus makes for containers
# or VMs on this host? Zones can name "virbr+". Docker's own names are "br-" and
# 12 hex digits; another "br-lan" can hold the LAN's network card.
is_local_bridge() {
  [[ $1 =~ ^(docker0|docker_gwbridge|br-[0-9a-f]{12}|(virbr|podman|cni-podman|lxcbr|lxdbr|incusbr)[0-9]*[+]?|waydroid0)$ ]]
}

# Is this the subnet of such a bridge? Podman gives firewalld the subnet, not the bridge.
is_local_source() { [[ $'\n'$local_networks$'\n' == *$'\n'$1$'\n'* ]]; }

# Print the subnets that the kernel routes directly to a local bridge and to no
# uplink. A failure here only makes a source count as the LAN.
find_local_networks() {
  local network interface bridges='' others=$'\n'
  while read -r network interface; do
    if is_local_bridge "$interface"; then bridges+="$network "; else others+="$network"$'\n'; fi
  done < <({ ip -4 route show; ip -6 route show; } 2>/dev/null | awk '$2 == "dev" { print $1, $3 }')
  for network in $bridges; do
    [[ $others == *$'\n'$network$'\n'* ]] || echo "$network"
  done
}

# Is this interface something other than loopback, the pod network, Tailscale or a
# local bridge? An unknown interface is an uplink.
is_uplink() {
  case "$1" in lo|cni0|flannel*|tailscale0) return 1 ;; esac
  ! is_local_bridge "$1"
}

is_uplink_source() { ! in_tailnet "$1" && ! in_cluster "$1" && ! is_local_source "$1"; }

is_uplink_zone() { [[ $'\n'$uplinks$'\n' == *$'\n'$1$'\n'* ]]; }

# zone_of INTERFACE: print the zone that names it. Zones can name "wlp+".
zone_of() {
  local zone key value item
  while IFS=$'\t' read -r zone key value; do
    [ "$key" = interfaces ] || continue
    for item in $value; do
      if [ "$item" = "$1" ] || [[ $item == *+ && $1 == "${item%+}"* ]]; then echo "$zone"; return 0; fi
    done
  done <<<"$zones"
}

# zones_with INTERFACE_TEST SOURCE_TEST: the zones with a member that passes its test.
zones_with() {
  local zone key value item
  while IFS=$'\t' read -r zone key value; do
    case "$key" in
      interfaces) for item in $value; do ! "$1" "$item" || echo "$zone"; done ;;
      sources) for item in $value; do ! "$2" "$item" || echo "$zone"; done ;;
    esac
  done <<<"$zones" | sort -u
}

# Zones that can receive traffic from the LAN.
uplink_zones() { zones_with is_uplink is_uplink_source; }

# The pod bridge must not share a zone with an uplink. An interface that no zone
# names is in the default zone.
check_pod_bridge() {
  local zone note=''
  zone=$(zone_of cni0)
  if [ -z "$zone" ]; then zone=$default; note=' (no zone names cni0, so it is in the default zone)'; fi
  ! is_uplink_zone "$zone" || fail "$1 zone $zone: the pod bridge cni0 shares a zone with an uplink$note"
}

check_host() {
  local sockets zones default interfaces interface uplinks outside scope zone funnel local_networks
  local -a scope_args
  if need tailscale 'Tailscale Funnel' && need jq 'Tailscale Funnel'; then
    if funnel=$(tailscale serve status --json 2>&1) &&
       funnel=$(jq -r '[.. | objects | .AllowFunnel? // empty | to_entries[] | select(.value) | .key] | unique | join(" ")' <<<"$funnel" 2>&1); then
      if [ -n "$funnel" ]; then fail "Tailscale Funnel is public on: $funnel"; else echo 'ok    host: no Tailscale Funnel'; fi
    else
      cannot "Tailscale Funnel: $funnel"
    fi
  fi

  need firewall-cmd firewalld && need ss 'listening sockets' && need ip 'network interfaces' || return 0
  sockets=$(ss -Hltn 2>&1) || { cannot "listening sockets: $sockets"; return 0; }
  zones=$(firewall-cmd --state 2>&1) || { cannot "firewalld (run as root on bihar): $zones"; return 0; }
  zones=$(firewall-cmd --list-all-zones 2>&1) || { cannot "firewalld (run as root on bihar): $zones"; return 0; }
  zones=$(flatten_zones <<<"$zones")
  default=$(firewall-cmd --get-default-zone 2>&1) || { cannot "the default firewalld zone: $default"; return 0; }
  interfaces=$(ip -o addr show scope global 2>&1) || { cannot "network interfaces: $interfaces"; return 0; }
  local_networks=$(find_local_networks)
  uplinks=$(uplink_zones)
  # An uplink that no zone names is in the default zone. Only the runtime zones
  # show this: NetworkManager's uplinks are normally not in the permanent ones.
  while read -r _ interface _; do
    if [ -n "$interface" ] && is_uplink "$interface" && [ -z "$(zone_of "$interface")" ]; then uplinks+=$'\n'$default; fi
  done <<<"$interfaces"
  uplinks=$(sed '/^$/d' <<<"$uplinks" | sort -u)
  [ -n "$uplinks" ] || { cannot 'firewalld: no uplink interface found'; return 0; }
  for scope in runtime permanent; do
    scope_args=()
    if [ "$scope" = permanent ]; then
      scope_args=(--permanent)
      zones=$(firewall-cmd --permanent --list-all-zones 2>&1) || { cannot "permanent firewalld: $zones"; return 0; }
      zones=$(flatten_zones <<<"$zones")
      # NetworkManager assigns uplinks at runtime, so keep the runtime zones too.
      uplinks=$(printf '%s\n' "$uplinks" "$(uplink_zones)" | sed '/^$/d' | sort -u)
    fi
    outside=$(printf '%s\n' "$uplinks" "$default" | sort -u)
    check_pod_bridge "$scope"
    for zone in $outside; do check_zone "$scope" "$zone"; done
    for zone in $(zones_with is_local_bridge is_local_source); do
      [[ $'\n'$outside$'\n' == *$'\n'$zone$'\n'* ]] ||
        echo "NOTE  $scope zone $zone holds local containers or VMs and no uplink, so its rules are not checked: they do not open a port to the LAN, but may let those containers or VMs reach Stalwart"
    done
  done
  echo "ok    host: read firewalld zones: ${outside//$'\n'/ }"
}

[ "$only" = host ] || check_cluster
[ "$only" = cluster ] || check_host

if [ "$failed" = 1 ]; then echo 'Result: exposure found'; exit 1; fi
if [ "$unchecked" = 1 ]; then echo 'Result: incomplete, some checks could not run' >&2; exit 3; fi
echo 'Result: no exposure found'
