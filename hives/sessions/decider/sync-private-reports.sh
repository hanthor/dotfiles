#!/bin/bash
# Copy the hives' private security reports (sec-check agent, owner ruling: details
# stay private) into a local 0700 directory that the hive-decider container mounts
# READ-ONLY at /private-reports/<spoke>/. Runs on the hive host itself (karnataka)
# as ExecStartPre, outside the container: the decider reads untrusted public issue
# text, so it never gets sudo or host credentials, only these files.
# If the hives are not running here (failover to bihar), the previous copy is kept.
set -uo pipefail
DEST=${HOME}/.local/share/hive-decider/private-reports
umask 077; mkdir -p "$DEST"
tmp=$(mktemp -d "$DEST/.sync.XXXXXX"); trap 'rm -rf "$tmp"' EXIT
dirs=$(for s in school reef hanthor; do d=$s/data/home/agents/sec-check/private-reports; sudo -n test -d /var/srv/hives/$d && echo $d; done)
if [ -n "$dirs" ] && sudo -n tar -C /var/srv/hives --ignore-failed-read -cz $dirs | tar -C "$tmp" -xz --no-same-owner --no-same-permissions; then
  for s in school reef hanthor; do
    src="$tmp/$s/data/home/agents/sec-check/private-reports"
    rm -rf "$DEST/$s.new"; mkdir -p "$DEST/$s.new"
    [ -d "$src" ] && cp -r "$src/." "$DEST/$s.new/"
    rm -rf "$DEST/$s"; mv "$DEST/$s.new" "$DEST/$s"
  done
  chmod 700 "$(dirname "$DEST")"; chmod -R go+rX,go-w "$DEST"
  echo "private reports synced: $(find "$DEST" -type f | wc -l) files"
else
  echo "private report sync failed (hives not on this host?); keeping the previous copy" >&2
fi
exit 0
