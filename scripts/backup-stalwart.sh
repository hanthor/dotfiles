#!/usr/bin/env bash
# Back up Stalwart (identity provider, id.reilly.asia), or check that a recent
# backup exists. Runbook: docs/src/servers/stalwart-backup.md
#
#   backup-stalwart.sh          export, encrypt, upload, prune
#   backup-stalwart.sh --check  fail and alert if the newest backup is missing or stale
#
# Stalwart's --export needs the RocksDB lock, so the server is scaled to zero
# while a one-off pod with the same image and volumes runs the export. It is
# scaled back up on every exit path short of SIGKILL.
#
# Environment (the URLs are secrets; both are kept out of argv and output):
#   STALWART_BACKUP_AGE_RECIPIENT  age public key (backup only)
#   STALWART_BACKUP_UPLOAD_URL     write-only URL prefix; the file name is appended (backup only)
#   DISCORD_WEBHOOK_URL            where failures are posted
#   STALWART_BACKUP_DIR            local copies [~/.local/share/stalwart-backups]
#   STALWART_BACKUP_KEEP           local copies to keep [7]
#   STALWART_BACKUP_MAX_AGE_HOURS  --check threshold [26]
#   STALWART_BACKUP_API_WAIT_SECONDS  how long to wait for the cluster API [900]
#   STALWART_NAMESPACE             [identity]
set -euo pipefail
umask 077

dir=${STALWART_BACKUP_DIR:-$HOME/.local/share/stalwart-backups}
keep=${STALWART_BACKUP_KEEP:-7}
max_age=${STALWART_BACKUP_MAX_AGE_HOURS:-26}
api_wait=${STALWART_BACKUP_API_WAIT_SECONDS:-900}
ns=${STALWART_NAMESPACE:-identity}
deploy=stalwart
pod=stalwart-backup

log() { echo "backup-stalwart: $*" >&2; }

notify() {
  if [ -z "${DISCORD_WEBHOOK_URL:-}" ]; then
    log "DISCORD_WEBHOOK_URL is not set; no alert sent"
    return 0
  fi
  local payload
  payload=$(jq -cn --arg c "$1" '{content: $c, allowed_mentions: {parse: []}}')
  printf 'url = "%s"\n' "$DISCORD_WEBHOOK_URL" |
    curl -fsS -m 30 --retry 3 -o /dev/null -K - \
      -H 'Content-Type: application/json' --data "$payload" ||
    log "could not post the alert to Discord"
}

# Only fully uploaded backups end in .tar.age, so an upload that keeps failing goes stale too.
check() {
  local newest age problem=""
  newest=$(find "$dir" -maxdepth 1 -name 'stalwart-*.tar.age' -size +0c -printf '%T@ %f\n' 2>/dev/null |
    sort -rn | head -n1) || true
  if [ -z "$newest" ]; then
    problem="no Stalwart backup found in $dir"
  else
    age=$((($(date +%s) - $(printf '%.0f' "${newest%% *}")) / 60))
    [ "$age" -lt $((max_age * 60)) ] ||
      problem="the newest Stalwart backup, ${newest#* }, is $((age / 60)) h old (limit $max_age h)"
  fi
  if [ -n "$problem" ]; then
    log "$problem"
    notify "🔴 $(uname -n): $problem"
    return 1
  fi
  log "ok: ${newest#* }"
}

k() { kubectl -n "$ns" "$@"; }

# Run in the background and wait: bash delays traps until a foreground child
# ends, which would hold up the scale-up when the job is terminated.
child=""
bg() {
  timeout "$1" kubectl -n "$ns" "${@:2}" &
  child=$!
  local rc=0
  wait "$child" || rc=$?
  child=""
  return "$rc"
}

replicas="" down="" tmp="" partial="" pod_created=""
scale_up() {
  local _
  for _ in 1 2 3 4 5; do
    if timeout 60 kubectl -n "$ns" scale "deployment/$deploy" --replicas="$replicas" >&2; then
      down=""
      return 0
    fi
    sleep 5
  done
  return 1
}

step="starting"
finish() {
  local rc=$? note="" locked=""
  trap - EXIT
  trap '' INT TERM
  set +e
  [ -z "$child" ] || kill "$child" 2>/dev/null
  # Killing kubectl does not stop an export in the pod, and the server cannot open
  # the store while that holds its lock. So the pod goes first, but with a short
  # limit: whoever terminated this job may not wait long before SIGKILL.
  if [ -n "$down" ]; then
    if [ -n "$pod_created" ]; then
      if delete_pod 30; then pod_created=""; else locked=1; fi
    fi
    scale_up ||
      note=" **Stalwart is still scaled to zero: sign-in is down.** Run: kubectl -n $ns scale deployment/$deploy --replicas=$replicas"
  fi
  [ -z "$tmp" ] || rm -rf "$tmp"
  [ -z "$partial" ] || rm -f "$partial"
  if [ -n "$pod_created" ]; then
    if delete_pod 120; then
      locked=""
    else
      log "could not delete pod $pod, which holds an unencrypted export"
    fi
  fi
  [ -z "$locked" ] ||
    note=" **Pod $pod may still hold the store lock, which keeps Stalwart from starting.** Run: kubectl -n $ns delete pod $pod --grace-period=1$note"
  if [ "$rc" -ne 0 ]; then
    log "failed while $step.$note"
    notify "🔴 $(uname -n): Stalwart backup failed while $step.$note"
  fi
  exit "$rc"
}

delete_pod() {
  timeout "$1" kubectl -n "$ns" delete pod "$pod" --ignore-not-found --grace-period=1 >&2
}

# Same image, user, volumes and tolerations as the live server, but idle, and
# with labels that the Service does not select.
export_pod() {
  jq --arg pod "$pod" '
    .spec.template.spec as $s
    | (first($s.containers[] | select(.name == "stalwart")) // $s.containers[0]) as $c
    | {
        apiVersion: "v1", kind: "Pod",
        metadata: {name: $pod, labels: {app: $pod}},
        spec: (($s | {securityContext, tolerations, nodeSelector, affinity, imagePullSecrets}
                | with_entries(select(.value != null))) + {
          restartPolicy: "Never",
          activeDeadlineSeconds: 7200,
          automountServiceAccountToken: false,
          volumes: ($s.volumes + [{name: "backup", emptyDir: {}}]),
          containers: [($c | {name, image, env, envFrom, resources, securityContext}
                        | with_entries(select(.value != null))) + {
            command: ["sleep", "7200"],
            volumeMounts: ($c.volumeMounts + [{name: "backup", mountPath: "/backup"}])
          }]
        })
      }'
}

backup() {
  trap finish EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM

  step="reading its settings"
  : "${STALWART_BACKUP_AGE_RECIPIENT:?is not set}" "${STALWART_BACKUP_UPLOAD_URL:?is not set}"
  [[ $keep =~ ^[1-9][0-9]*$ ]] || { log "STALWART_BACKUP_KEEP must be 1 or more"; exit 1; }
  local tool
  for tool in kubectl jq age curl flock; do
    command -v "$tool" >/dev/null || { log "$tool is not installed"; exit 1; }
  done
  mkdir -p "$dir"
  exec 9>"$dir/.lock"
  flock -n 9 || { log "another backup is running"; exit 1; }

  # A run that was missed while the host was off starts at boot, possibly before
  # the API server (this host runs it) is ready.
  step="waiting for the cluster API"
  local deadline=$((SECONDS + api_wait))
  until bg 30 get --raw /readyz >/dev/null; do
    [ "$SECONDS" -lt "$deadline" ] || { log "no answer after $api_wait s"; exit 1; }
    sleep 10
  done

  step="reading the Stalwart deployment"
  local spec selector name file sum
  spec=$(k get deployment "$deploy" -o json)
  replicas=$(jq -r '.spec.replicas' <<<"$spec")
  selector=$(jq -r '.spec.selector.matchLabels | to_entries | map("\(.key)=\(.value)") | join(",")' <<<"$spec")
  # Stopped on purpose, or a killed run left it so: either way a person decides.
  [ "$replicas" -gt 0 ] || { log "$deploy has 0 replicas; not touching it"; step+=" (it was already at 0 replicas)"; exit 1; }

  step="stopping Stalwart"
  delete_pod 120
  down=1
  bg 60 scale "deployment/$deploy" --replicas=0 >&2
  bg 330 wait --for=delete pod -l "$selector" --timeout=300s >&2

  step="starting the export pod"
  pod_created=1
  export_pod <<<"$spec" | k create -f - >&2
  bg 330 wait --for=condition=Ready "pod/$pod" --timeout=300s >&2

  step="exporting the store"
  bg 60 exec "$pod" -- cp /etc/stalwart/config.json /backup/config.json >&2
  bg 1800 exec "$pod" -- stalwart --config /etc/stalwart/config.json --export /backup/export >&2

  step="starting Stalwart again"
  scale_up

  # config.json stays outside export/: --import reads every file in its directory.
  step="copying the export"
  tmp=$(mktemp -d)
  bg 600 exec "$pod" -- tar -C /backup -cf /backup/stalwart.tar config.json export >&2
  bg 600 exec "$pod" -- sha256sum /backup/stalwart.tar >"$tmp/sum"
  bg 1800 exec "$pod" -- cat /backup/stalwart.tar >"$tmp/stalwart.tar"
  # kubectl exec can cut a stream short and still exit 0.
  sum=$(sha256sum "$tmp/stalwart.tar")
  [ "${sum%% *}" = "$(cut -d' ' -f1 "$tmp/sum")" ] || { log "checksum mismatch"; exit 1; }

  step="encrypting the archive"
  name="stalwart-$(date -u +%Y%m%dT%H%M%SZ).tar.age"
  file="$dir/$name"
  partial="$file.partial"
  age -r "$STALWART_BACKUP_AGE_RECIPIENT" -o "$partial" "$tmp/stalwart.tar"
  mv "$partial" "$file.not-uploaded"

  step="uploading the archive (kept locally as $name.not-uploaded)"
  printf 'url = "%s"\n' "${STALWART_BACKUP_UPLOAD_URL%/}/$name" |
    curl -fsS --retry 3 --connect-timeout 30 --max-time 3600 -o /dev/null -K - \
      -H 'Content-Type: application/octet-stream' --upload-file "$file.not-uploaded"
  mv "$file.not-uploaded" "$file"

  step="pruning old copies"
  local suffix
  for suffix in tar.age tar.age.not-uploaded; do
    find "$dir" -maxdepth 1 -name "stalwart-*.$suffix" | sort -r | tail -n +$((keep + 1)) |
      while IFS= read -r file; do rm -f -- "$file"; done
  done

  step="waiting for Stalwart to become ready (the backup itself is complete)"
  bg 330 rollout status "deployment/$deploy" --timeout=300s >&2
  log "ok: $name"
}

case "${1:-}" in
  "") backup ;;
  --check) check ;;
  *) echo "usage: ${0##*/} [--check]" >&2; exit 2 ;;
esac
