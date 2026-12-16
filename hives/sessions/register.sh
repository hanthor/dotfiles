#!/usr/bin/env bash
# (Re)issue this GitHub account's contributor token on every hub and write
# contributor.env into the hive-claude-home volume. Tokens are never printed.
# Reissuing invalidates the previous token: stop any other relay that uses it.
# Hubs store only a token hash, so a lost contributor.env means running this again.
set -euo pipefail
IMG=$(sed -n 's/^Image=//p' "$(dirname "$0")/hive-claude-contributor.container")
HUBS=(
  school.tunaos.org
  reef.tunaos.org
  hosted-projectbluefin-common-nmq5.hive.hivecommons.dev
  hosted-kubestellar-hive-ojv6.hive.hivecommons.dev
)
umask 077
resp=$(mktemp); trap 'rm -f "$resp"' EXIT
user=$(gh api user --jq .login)
T="" I="" H=""
for hub in "${HUBS[@]}"; do
  code=$(printf 'header = "Authorization: Bearer %s"\n' "$(gh auth token)" |
    curl -s -K - --max-time 25 -o "$resp" -w '%{http_code}' -X POST "https://$hub/api/contribute/reissue-token") || true
  tok=$(jq -r '.registration_token // empty' "$resp" 2>/dev/null || true)
  cid=$(jq -r '.contributor_id // empty' "$resp" 2>/dev/null || true)
  if [[ $code == 200 && -n $tok && -n $cid ]]; then
    echo "OK   $hub -> $cid"
    T+=${T:+,}$tok I+=${I:+,}$cid H+=${H:+,}wss://$hub/contribute
  else
    echo "FAIL $hub HTTP $code: $(jq -r '.error // .message // empty' "$resp" 2>/dev/null | head -c 160)"
  fi
done
[[ -n $H ]] || { echo "no hub accepted the reissue; nothing written" >&2; exit 1; }
# The image's /home/dev is owned by root, so a new volume is not writable by the
# container's uid 1000: populate it first, then hand it over.
podman run --rm -v hive-claude-home:/home/dev --entrypoint true "$IMG"
podman unshare chown -R 1000:1000 "$(podman volume inspect hive-claude-home -f '{{.Mountpoint}}')"
printf 'HIVE_REGISTRATION_TOKEN=%s\nHIVE_HUB=%s\nCONTRIBUTOR_ID=%s\nCONTRIBUTOR_USERNAME=%s\nAGENT_BACKEND=claude\n' "$T" "$H" "$I" "$user" |
  podman run --rm -i --user 1000:1000 -e HOME=/home/dev -v hive-claude-home:/home/dev --entrypoint sh "$IMG" \
    -c 'umask 077; mkdir -p /home/dev/.config/hive; cat > /home/dev/.config/hive/contributor.env'
echo "wrote contributor.env"
