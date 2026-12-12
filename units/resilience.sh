#!/usr/bin/env bash
# resilience unit: failure alerts, disk check/guard, DNS resilience, swapfile.
#
# These arrived as Ansible systemd-role features (#409 notify-failure,
# #472 disk-guard, #473 dns-resilience/swapfile) while Ansible was being
# replaced with native units; their scripts/templates were preserved in
# units/laptop-services/ and units/system-services/ but nothing deployed
# them. This unit is that wiring. See docs/src/roles/systemd.md.
#
#   notify-failure@  every systemd host: ~/.local/bin/notify-failure +
#                    notify-failure@.service; topic env written only from
#                    Bitwarden (item ntfy-topic) on a secret-enabled apply,
#                    never clobbered when the secret is unavailable.
#   disk-usage-check disk_check_enabled (default true): 6-hourly user timer.
#   disk-guard       disk_guard_enabled (default false; Punjab opts in):
#                    10-minute user timer, tiers 80/88/94%.
#   dns-resilience   dns_resilience_enabled (default false; Punjab opts in):
#                    FallbackDNS + OOMScoreAdjust drop-ins and a root
#                    dns-watchdog timer (2 min) restarting systemd-resolved
#                    after repeated probe failures.
#   swapfile         swapfile_enabled (default false; Punjab: 8 GiB):
#                    grow-only /swapfile sizing, never shrinks.
#
# Opting disk-guard/disk-check back out disables and removes their user
# units. Opting dns/swap back out leaves the installed drop-ins/swapfile
# alone (removing fallback DNS or swap from under a running box is worse
# than leaving them; remove by hand if really wanted).
set -uo pipefail
# shellcheck source=units/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

if [ "$MACHINE" != matrix ] && [ "$MACHINE" != telengana ] && [ "$IS_TERMUX" != 1 ]; then
  hostvars="$DOTFILES_DIR/host_vars/$MACHINE.yml"
  if [ -e "$hostvars" ] || [ -L "$hostvars" ]; then
    if [ ! -f "$hostvars" ] || [ ! -r "$hostvars" ] || ! cat "$hostvars" >/dev/null 2>&1; then
      step "inspect host variables" false; finish
    fi
  elif [ ! -d "$DOTFILES_DIR/host_vars" ] || [ ! -x "$DOTFILES_DIR/host_vars" ]; then
    step "inspect host variables directory" false; finish
  fi
fi
if [ "$MACHINE" = matrix ] || [ "$MACHINE" = telengana ] || [ "$IS_TERMUX" = 1 ] || [ "$(host_var skip_systemd false)" = true ]; then
  note "SKIPPED: resilience services excluded on this host"
  finish
fi

export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
if [ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ] && [ -S "$XDG_RUNTIME_DIR/bus" ]; then
  export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
fi
unitdir="$HOME/.config/systemd/user"
scripts="$DOTFILES_DIR/units/laptop-services"
templates="$DOTFILES_DIR/units/system-services"
check=0; [ "${UNITS_CHECK:-0}" = 1 ] && check=1
user_changed=0
system_changed=0
resolved_changed=0

tmp=$(mktemp -d) || { step "create temporary directory" false; finish; }
trap 'rm -rf "$tmp"' EXIT

root() {
  if [ "$(id -u)" = 0 ]; then "$@"; else sudo -n "$@"; fi
}
have_root() {
  [ "$(id -u)" = 0 ] || { command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; }
}

# host_var_list KEY: values from a flat `key: a b c` line or a YAML block list
#   key:
#     - a
#     - b
# printed space-separated; empty when unset.
host_var_list() {
  local flat
  flat="$(host_var "$1")"
  if [ -n "$flat" ]; then printf '%s' "$flat"; return 0; fi
  awk -v k="$1" '
    $0 ~ "^" k ":[[:space:]]*$" { inlist=1; next }
    inlist && /^[[:space:]]*-[[:space:]]*/ {
      sub(/^[[:space:]]*-[[:space:]]*/, ""); gsub(/["\047]/, ""); printf "%s ", $0; next
    }
    inlist && /^[^[:space:]#]/ { exit }
  ' "$DOTFILES_DIR/host_vars/$MACHINE.yml" 2>/dev/null
}

valid_number() { [[ "$1" =~ ^[0-9]+$ ]]; }
valid_tokens() { # each token safe to embed in a unit file / config line
  local t
  for t in $1; do [[ "$t" =~ ^[A-Za-z0-9_~./:+@-]+$ ]] || return 1; done
  [ -n "$1" ]
}

check_file() { # src dest mode -> CHECK_CHANGED; notes would-install/update
  local src="$1" dest="$2" mode="$3" rc actual parent
  CHECK_CHANGED=0
  if [ ! -f "$src" ] || [ ! -r "$src" ]; then
    echo "Cannot inspect source: $src" >&2; return 1
  fi
  if [ ! -e "$dest" ] && [ ! -L "$dest" ]; then
    parent=$(dirname "$dest")
    while [ ! -e "$parent" ] && [ "$parent" != / ]; do parent=$(dirname "$parent"); done
    if [ ! -d "$parent" ] || [ ! -x "$parent" ]; then
      echo "Cannot inspect destination: $dest" >&2; return 1
    fi
    CHECK_CHANGED=1
    note "would install $dest"
    return 0
  fi
  if [ ! -f "$dest" ] || [ ! -r "$dest" ]; then
    echo "Cannot inspect destination: $dest" >&2; return 1
  fi
  if cmp -s "$src" "$dest"; then :; else
    rc=$?
    if [ "$rc" != 1 ]; then echo "Cannot compare $dest" >&2; return 1; fi
    CHECK_CHANGED=1
    note "would update $dest"
  fi
  actual=$(stat -Lc '%a' "$dest") || return 1
  [ "$actual" = "$mode" ] || note "would set mode $mode on $dest"
}

# install_managed src dest mode scope(user|system)
install_managed() {
  local src="$1" dest="$2" mode="$3" scope="$4"
  if [ "$check" = 1 ]; then
    check_file "$src" "$dest" "$mode" || return 1
    if [ "$CHECK_CHANGED" = 1 ]; then
      if [ "$scope" = user ]; then user_changed=1; else system_changed=1; fi
    fi
    return 0
  fi
  if [ ! -f "$dest" ] || ! cmp -s "$src" "$dest"; then
    if [ "$scope" = user ]; then user_changed=1; else system_changed=1; fi
  fi
  if [ "$scope" = user ]; then
    install_if_changed "$src" "$dest" "0$mode"
  else
    root install -D -m "0$mode" "$src" "$dest"
  fi
}

check_enabled() { # scope unit
  local scope="$1" unit="$2" state enabled_state rc
  local -a args=()
  [ "$scope" != user ] || args+=(--user)
  if state=$(systemctl "${args[@]}" is-enabled "$unit" 2>/dev/null); then rc=0; else rc=$?; fi
  case "$state:$rc" in
    enabled:0) ;;
    disabled:1|masked:1|masked-runtime:1|not-found:1|not-found:4|static:0|indirect:0|indirect:1|linked:0|linked-runtime:0|enabled-runtime:0|generated:0|transient:0|alias:0)
      note "would enable $unit" ;;
    *) echo "Cannot inspect enabled state of $unit" >&2; return 1 ;;
  esac
  enabled_state=$state
  if state=$(systemctl "${args[@]}" is-active "$unit" 2>/dev/null); then rc=0; else rc=$?; fi
  case "$state:$rc" in
    active:0|reloading:0|refreshing:0) ;;
    inactive:4)
      [ "$enabled_state" = not-found ] || { echo "Cannot inspect active state of $unit" >&2; return 1; }
      note "would start $unit" ;;
    inactive:3|failed:3|activating:3|deactivating:3|unknown:3|unknown:4)
      note "would start $unit" ;;
    *) echo "Cannot inspect active state of $unit" >&2; return 1 ;;
  esac
}

# remove_user_unit NAME: opt-out path for the user timers/services.
remove_user_unit() {
  local dest="$unitdir/$1"
  if [ "$check" = 1 ]; then
    if [ -e "$dest" ] || [ -L "$dest" ]; then
      user_changed=1
      note "would disable and remove $dest"
    fi
    return 0
  fi
  if [ -e "$dest" ] || [ -L "$dest" ]; then
    systemctl --user disable --now "$1" >/dev/null 2>&1 || true
    rm -f "$dest" || return 1
    user_changed=1
  fi
}

# render_template SRC DEST KEY=VALUE...: substitute {{ key }} / {{ key | ... }}
# placeholders from the preserved .j2 templates without requiring Jinja.
render_template() {
  local src="$1" dest="$2"; shift 2
  python3 - "$src" "$dest" "$@" <<'PY'
import re, sys
src, dest, pairs = sys.argv[1], sys.argv[2], sys.argv[3:]
values = dict(p.split("=", 1) for p in pairs)
text = open(src, encoding="utf-8").read()
def sub(m):
    expr = m.group(1).strip()
    key = expr.split("|")[0].strip()
    if key not in values:
        raise SystemExit(f"unsupported template expression: {expr}")
    return values[key]
text = re.sub(r"\{\{(.*?)\}\}", sub, text)
if "{{" in text or "{%" in text:
    raise SystemExit("unrendered template markup remains")
open(dest, "w", encoding="utf-8").write(text)
PY
}

deploy() { # description command...
  local description="$1"; shift
  if "$@"; then note "ok    $description"; else step "$description" false; return 1; fi
}

# ---------------------------------------------------------------- notify ---
notify_env="$HOME/.config/notify-failure.env"
deploy_notify() {
  render_template "$templates/notify-failure@.service.j2" "$tmp/notify-failure@.service" || return 1
  install_managed "$scripts/notify-failure.sh" "$HOME/.local/bin/notify-failure" 755 user || return 1
  install_managed "$tmp/notify-failure@.service" "$unitdir/notify-failure@.service" 644 user || return 1
}
deploy "deploy notify-failure notifier" deploy_notify

# Topic env: written only from Bitwarden on a secret-enabled apply. When the
# vault is locked / --no-secrets / item absent, an existing env file (e.g.
# Punjab's hand-installed one) is left exactly as it is. The topic value is
# never printed.
notify_env_step() {
  local server topic session
  server="$(host_var ntfy_server https://ntfy.sh)"
  if [ "$check" = 1 ]; then
    if [ -f "$notify_env" ]; then
      local mode
      mode=$(stat -Lc '%a' "$notify_env") || return 1
      if [ "$mode" = 600 ]; then
        note "ok    $notify_env present (mode 600; contents not compared)"
      else
        note "would set mode 600 on $notify_env (on a secret-enabled apply)"
      fi
    elif [ "${UNITS_NO_SECRETS:-0}" = 1 ]; then
      note "SKIPPED: secrets disabled; $notify_env absent and left untouched"
    else
      note "would write $notify_env from Bitwarden item ntfy-topic (secret-enabled apply only)"
    fi
    return 0
  fi
  session="$(bw_session)"
  if [ -z "$session" ]; then
    note "SKIPPED: vault locked or --no-secrets; $notify_env left untouched"
    return 0
  fi
  topic="$(BW_SESSION="$session" bw get password ntfy-topic 2>/dev/null)" || topic=""
  topic="$(printf '%s' "$topic" | tr -d '[:space:]')"
  if [ -z "$topic" ]; then
    note "warn  Bitwarden item ntfy-topic missing/empty; $notify_env left untouched"
    return 0
  fi
  printf 'NTFY_SERVER=%s\nNTFY_TOPIC=%s\n' "$server" "$topic" | write_atomic "$notify_env"
}
step "notify-failure topic env" notify_env_step

# ---------------------------------------------------------- disk check -----
disk_check_enabled="$(host_var disk_check_enabled true)"
disk_check_ready=0
if [ "$disk_check_enabled" = true ]; then
  threshold="$(host_var disk_check_threshold 90)"
  check_paths="$(host_var_list disk_check_paths)"; [ -n "$check_paths" ] || check_paths="/ /var /home"
  if valid_number "$threshold" && valid_tokens "$check_paths"; then
    deploy_disk_check() {
      render_template "$templates/disk-usage-check.service.j2" "$tmp/disk-usage-check.service" \
        "disk_check_threshold=$threshold" "disk_check_paths=$check_paths" || return 1
      render_template "$templates/disk-usage-check.timer.j2" "$tmp/disk-usage-check.timer" || return 1
      install_managed "$scripts/disk-usage-check.py" "$HOME/.local/bin/disk-usage-check.py" 755 user || return 1
      install_managed "$tmp/disk-usage-check.service" "$unitdir/disk-usage-check.service" 644 user || return 1
      install_managed "$tmp/disk-usage-check.timer" "$unitdir/disk-usage-check.timer" 644 user || return 1
    }
    deploy "deploy disk-usage-check" deploy_disk_check && disk_check_ready=1
  else
    step "invalid disk_check_threshold/disk_check_paths" false
  fi
else
  deploy "disable disk-usage-check (opted out)" remove_user_unit disk-usage-check.timer
  deploy "remove disk-usage-check service (opted out)" remove_user_unit disk-usage-check.service
fi

# ----------------------------------------------------------- disk guard ----
disk_guard_enabled="$(host_var disk_guard_enabled false)"
disk_guard_ready=0
if [ "$disk_guard_enabled" = true ]; then
  roots="$(host_var_list disk_guard_roots)"; [ -n "$roots" ] || roots="~/dev ~/tuna-wt"
  tier1="$(host_var disk_guard_tier1_percent 80)"
  tier2="$(host_var disk_guard_tier2_percent 88)"
  tier3="$(host_var disk_guard_tier3_percent 94)"
  stale="$(host_var disk_guard_stale_days 14)"
  stale_high="$(host_var disk_guard_stale_days_high 7)"
  stale_emerg="$(host_var disk_guard_stale_days_emergency 3)"
  cache_days="$(host_var disk_guard_cache_days 30)"
  if valid_tokens "$roots" && valid_number "$tier1" && valid_number "$tier2" && valid_number "$tier3" \
     && valid_number "$stale" && valid_number "$stale_high" && valid_number "$stale_emerg" \
     && valid_number "$cache_days"; then
    deploy_disk_guard() {
      render_template "$templates/disk-guard.service.j2" "$tmp/disk-guard.service" \
        "disk_guard_roots=$roots" "disk_guard_tier1_percent=$tier1" \
        "disk_guard_tier2_percent=$tier2" "disk_guard_tier3_percent=$tier3" \
        "disk_guard_stale_days=$stale" "disk_guard_stale_days_high=$stale_high" \
        "disk_guard_stale_days_emergency=$stale_emerg" \
        "disk_guard_cache_days=$cache_days" || return 1
      render_template "$templates/disk-guard.timer.j2" "$tmp/disk-guard.timer" || return 1
      install_managed "$scripts/disk-guard.py" "$HOME/.local/bin/disk-guard.py" 755 user || return 1
      install_managed "$tmp/disk-guard.service" "$unitdir/disk-guard.service" 644 user || return 1
      install_managed "$tmp/disk-guard.timer" "$unitdir/disk-guard.timer" 644 user || return 1
    }
    deploy "deploy disk-guard" deploy_disk_guard && disk_guard_ready=1
  else
    step "invalid disk_guard_* host variables" false
  fi
else
  deploy "disable disk-guard (opted out)" remove_user_unit disk-guard.timer
  deploy "remove disk-guard service (opted out)" remove_user_unit disk-guard.service
fi

# -------------------------------------------------------- DNS resilience ---
dns_enabled="$(host_var dns_resilience_enabled false)"
dns_ready=0
if [ "$dns_enabled" = true ]; then
  fallback="$(host_var_list dns_fallback_servers)"; [ -n "$fallback" ] || fallback="1.1.1.1 8.8.8.8 9.9.9.9"
  probes="$(host_var_list dns_watchdog_probes)"; [ -n "$probes" ] || probes="api.anthropic.com github.com"
  max_failures="$(host_var dns_watchdog_max_failures 2)"
  if ! valid_tokens "$fallback" || ! valid_tokens "$probes" || ! valid_number "$max_failures"; then
    step "invalid dns_* host variables" false
  elif [ "$check" != 1 ] && ! have_root; then
    step "dns resilience (noninteractive root access required)" false
  else
    deploy_dns() {
      printf '[Resolve]\nFallbackDNS=%s\n' "$fallback" > "$tmp/90-fallback-dns.conf" || return 1
      printf '[Service]\nOOMScoreAdjust=-900\n' > "$tmp/oom-protect.conf" || return 1
      render_template "$templates/dns-watchdog.service.j2" "$tmp/dns-watchdog.service" \
        "dns_watchdog_max_failures=$max_failures" "dns_watchdog_probes=$probes" \
        "notify_env=$notify_env" || return 1
      render_template "$templates/dns-watchdog.timer.j2" "$tmp/dns-watchdog.timer" || return 1
      local before=$system_changed
      install_managed "$tmp/90-fallback-dns.conf" /etc/systemd/resolved.conf.d/90-fallback-dns.conf 644 system || return 1
      [ "$system_changed" = "$before" ] || resolved_changed=1
      before=$system_changed
      install_managed "$tmp/oom-protect.conf" /etc/systemd/system/systemd-resolved.service.d/oom-protect.conf 644 system || return 1
      [ "$system_changed" = "$before" ] || resolved_changed=1
      install_managed "$scripts/dns-watchdog.sh" /usr/local/bin/dns-watchdog 755 system || return 1
      install_managed "$tmp/dns-watchdog.service" /etc/systemd/system/dns-watchdog.service 644 system || return 1
      install_managed "$tmp/dns-watchdog.timer" /etc/systemd/system/dns-watchdog.timer 644 system || return 1
      # Supersede Punjab's hand-installed script once the codified one is in
      # place under the same unit names; the timer/service above take over.
      if [ -e /usr/local/sbin/dns-watchdog.sh ]; then
        if [ "$check" = 1 ]; then
          note "would remove stale hand-installed /usr/local/sbin/dns-watchdog.sh"
        else
          root rm -f /usr/local/sbin/dns-watchdog.sh || return 1
        fi
      fi
    }
    deploy "deploy DNS resilience" deploy_dns && dns_ready=1
  fi
fi

# -------------------------------------------------------------- swapfile ---
swap_enabled="$(host_var swapfile_enabled false)"
if [ "$swap_enabled" = true ]; then
  size_gb="$(host_var swapfile_size_gb 8)"
  swap_step() {
    local desired_mb=$((size_gb * 1024)) current_bytes=0 current_mb=0 active=0
    local swap_output used_bytes avail_kb
    if [ -L /swapfile ] || { [ -e /swapfile ] && [ ! -f /swapfile ]; }; then
      echo "/swapfile exists but is not a regular file" >&2; return 1
    fi
    if [ -e /swapfile ]; then
      current_bytes=$(stat -c '%s' /swapfile) || return 1
      current_mb=$((current_bytes / 1048576))
    fi
    swap_output=$(swapon --show=NAME --noheadings 2>/dev/null) || swap_output=""
    if printf '%s\n' "$swap_output" | grep -Fxq /swapfile; then active=1; fi
    # /proc/swaps is authoritative even when swapon --show is empty/partial
    # (e.g. unprivileged); without this, re-running with swap already active
    # fell through to swapon and failed "Device or resource busy".
    if awk '$1 == "/swapfile" {found=1} END {exit !found}' /proc/swaps 2>/dev/null; then active=1; fi

    if [ "$check" = 1 ]; then
      if [ "$current_mb" -eq 0 ]; then
        note "would create ${size_gb} GiB /swapfile, format, enable, add fstab entry"
      elif [ "$current_mb" -lt "$desired_mb" ]; then
        note "would grow /swapfile ${current_mb} MiB -> ${desired_mb} MiB (swapoff, extend, mkswap, swapon; skipped if swap in use exceeds half of MemAvailable)"
      else
        note "ok    /swapfile ${current_mb} MiB >= ${desired_mb} MiB desired (grow-only, never shrinks)"
        [ "$active" = 1 ] || note "would enable existing /swapfile"
      fi
      if grep -Fxq '/swapfile none swap sw 0 0' /etc/fstab 2>/dev/null; then
        note "ok    /swapfile fstab entry"
      else
        note "would add /swapfile fstab entry"
      fi
      return 0
    fi

    if [ "$current_mb" -eq 0 ]; then
      # Create exclusively so a concurrent creator is never overwritten.
      root python3 -c 'import os,sys; fd=os.open(sys.argv[1], os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600); os.close(fd)' /swapfile || return 1
      root dd if=/dev/zero of=/swapfile bs=1M count="$desired_mb" conv=notrunc status=none || return 1
      root chown root:root /swapfile || return 1
      root chmod 0600 /swapfile || return 1
      root mkswap /swapfile >/dev/null || return 1
      root swapon /swapfile || return 1
    elif [ "$current_mb" -lt "$desired_mb" ]; then
      # Grow-only resize: drain, extend, reformat, re-enable. Refuse to
      # swapoff when the pages in use would not comfortably fit in RAM.
      if [ "$active" = 1 ]; then
        used_bytes=$(root swapon --show=USED --bytes --noheadings /swapfile 2>/dev/null | tr -d '[:space:]')
        avail_kb=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
        if valid_number "${used_bytes:-x}" && valid_number "${avail_kb:-x}" \
           && [ "$used_bytes" -gt $((avail_kb * 512)) ]; then
          note "PARTIAL: /swapfile is ${current_mb} MiB, want ${desired_mb} MiB, but swap in use exceeds half of MemAvailable; not draining live swap"
          return 0
        fi
        root swapoff /swapfile || return 1
      fi
      if ! root dd if=/dev/zero of=/swapfile bs=1M seek="$current_mb" \
             count=$((desired_mb - current_mb)) conv=notrunc status=none; then
        [ "$active" = 1 ] && root swapon /swapfile 2>/dev/null
        return 1
      fi
      root chown root:root /swapfile || return 1
      root chmod 0600 /swapfile || return 1
      if ! root mkswap /swapfile >/dev/null; then
        [ "$active" = 1 ] && root swapon /swapfile 2>/dev/null
        return 1
      fi
      root swapon /swapfile || return 1
    else
      root chown root:root /swapfile || return 1
      root chmod 0600 /swapfile || return 1
      if [ "$active" != 1 ]; then
        # Never reformat an existing file we did not create/grow.
        [ "$(root blkid -p -s TYPE -o value /swapfile 2>/dev/null)" = swap ] || {
          echo "existing /swapfile has no swap signature; refusing to format" >&2; return 1; }
        # Idempotent: success if it is active afterwards, even if swapon
        # raced/reported busy because it was already enabled.
        root swapon /swapfile 2>/dev/null || \
          awk '$1 == "/swapfile" {found=1} END {exit !found}' /proc/swaps || return 1
      fi
    fi
    if ! root grep -Fxq '/swapfile none swap sw 0 0' /etc/fstab 2>/dev/null; then
      printf '/swapfile none swap sw 0 0\n' | root tee -a /etc/fstab >/dev/null || return 1
    fi
  }
  if ! valid_number "$size_gb" || [ "$size_gb" -lt 1 ] || [ "$size_gb" -gt 64 ]; then
    step "invalid swapfile_size_gb" false
  elif [ "$check" != 1 ] && ! have_root; then
    step "swapfile (noninteractive root access required)" false
  else
    step "swapfile ${size_gb} GiB (grow-only)" swap_step
  fi
fi

# ------------------------------------------------------------- activation --
if [ "$check" = 1 ]; then
  [ "$user_changed" != 1 ] || note "would reload user systemd"
  [ "$system_changed" != 1 ] || note "would reload system systemd"
  [ "$resolved_changed" != 1 ] || note "would restart systemd-resolved (drop-ins changed)"
  [ "$disk_check_ready" != 1 ] || step "inspect disk-usage-check timer" check_enabled user disk-usage-check.timer
  [ "$disk_guard_ready" != 1 ] || step "inspect disk-guard timer" check_enabled user disk-guard.timer
  [ "$dns_ready" != 1 ] || step "inspect dns-watchdog timer" check_enabled system dns-watchdog.timer
  finish
fi
if [ "$user_changed" = 1 ]; then
  if ! systemctl --user daemon-reload; then
    step "reload user systemd" false; finish
  fi
fi
if [ "$system_changed" = 1 ]; then
  if ! root systemctl daemon-reload; then
    step "reload system systemd" false; finish
  fi
fi
# FallbackDNS/OOMScoreAdjust only take effect on resolver (re)start.
if [ "$resolved_changed" = 1 ]; then
  step "restart systemd-resolved (drop-ins changed)" root systemctl restart systemd-resolved
fi
[ "$disk_check_ready" != 1 ] || step "enable and start disk-usage-check timer" systemctl --user enable --now disk-usage-check.timer
[ "$disk_guard_ready" != 1 ] || step "enable and start disk-guard timer" systemctl --user enable --now disk-guard.timer
[ "$dns_ready" != 1 ] || step "enable and start dns-watchdog timer" root systemctl enable --now dns-watchdog.timer
finish
