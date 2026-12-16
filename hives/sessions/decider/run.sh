#!/bin/bash
# hive-decider: sweep every hive's "your turn" items and let Claude Opus decide them.
# Item kinds (field .kind, matching the hive's your-turn reason codes):
#   parked                      stage/*-needs-decision, needs-human, ready-for-human, 090 merge
#   level_gate_hold             hive-authored PR held by the ACMM level gate (label hold /
#                               ready-for-review applied by the hive bot at PR open)
#   agent_filed_unacknowledged  issue labelled agent/<role> without approved-direction
#   followup                    the decider's own open PRs (label hive-decider) and draft
#                               security advisories; first in every run, capped
#   held                        any other open item labelled hold (the owner never places
#                               holds; agents do, so every hold is the decider's to rule on)
set -uo pipefail
STATE=/home/dev/decider; mkdir -p "$STATE"
MAX_ITEMS=${DECIDER_MAX_ITEMS:-60}
MODEL=${DECIDER_MODEL:-claude-opus-5-5}
OWNERS=${DECIDER_OWNERS:-"org:tuna-os user:hanthor"}
LABELS=("stage/045-needs-decision" "stage/085-needs-decision" "needs-human" "ready-for-human" "stage/090-ready-for-human-merge")
HIVE_BOTS=("hanthor-hive-agent" "tuna-reef-hive")
AGENT_LABELS="agent/scanner,agent/guide,agent/sec-check,agent/quality,agent/architect,agent/redteam,agent/strategist,agent/ci-maintainer,agent/telemetry,agent/operations,agent/supervisor,agent/reviewer,agent/outreach,agent/dedupe,agent/adjudicator,agent/brainstorm"
MARK='<!-- hive-decider -->'
ts=$(date -u +%Y%m%dT%H%M%SZ); items="$STATE/items-$ts.json"; : > "$items.raw"
JQ_ITEM='.items[]|{url:.html_url,repo:(.repository_url|split("/")|.[-2:]|join("/")),n:.number,pr:(.pull_request!=null),title,labels:[.labels[].name],author:.user.login,updated:.updated_at,kind:$kind}'

search() { # <kind> <query>   (retries GitHub's secondary rate limit with backoff)
  local f out err try
  f=$(printf '%s' "$JQ_ITEM" | sed "s/\$kind/\"$1\"/")
  for try in 1 2 3 4; do
    if out=$(gh api -X GET search/issues --paginate -f per_page=100 -f q="$2" -q "$f" 2>"$STATE/search.err"); then
      printf '%s\n' "$out" >> "$items.raw"; sleep 3; return 0
    fi
    err=$(cat "$STATE/search.err"); echo "[$ts] search try $try failed ($1): ${err:0:160}" >> "$STATE/errors.log"
    case "$err" in *"rate limit"*|*"HTTP 403"*|*"HTTP 429"*) sleep $((60 * try)) ;; *) sleep 5 ;; esac
  done
  echo "[$ts] WARNING: search gave up ($1): $2" | tee -a "$STATE/runs.log"
}

for owner in $OWNERS; do
  for l in "${LABELS[@]}"; do search parked "$owner is:open archived:false label:\"$l\""; done
  for b in "${HIVE_BOTS[@]}"; do
    search level_gate_hold "$owner is:pr is:open archived:false author:app/$b label:hold,ready-for-review"
  done
  search agent_filed_unacknowledged "$owner is:issue is:open archived:false label:$AGENT_LABELS -label:approved-direction"
  search held "$owner is:open archived:false label:hold,on-hold,hold/review"
  search followup "$owner is:pr is:open archived:false label:hive-decider"
done
# Draft security advisories the decider opened and has not finished (org-level list;
# GitHub has no user-level equivalent, so hanthor/* drafts are not swept here).
for org in ${DECIDER_ADVISORY_ORGS:-tuna-os}; do
  gh api --paginate "orgs/$org/security-advisories?state=draft&per_page=100" \
    -q '.[]|{url:.html_url,repo:(.html_url|split("/")|.[3:5]|join("/")),n:.ghsa_id,pr:false,title:.summary,labels:["draft-advisory","severity:\(.severity)"],author:"",updated:.updated_at,kind:"followup"}' \
    >> "$items.raw" 2>>"$STATE/errors.log" || echo "[$ts] WARNING: draft advisory list failed ($org)" | tee -a "$STATE/runs.log"
done

# Order: parked decisions first, then held hive PRs, then agent issues; oldest first within a kind.
jq -s --argjson cap "${DECIDER_MAX_FOLLOWUPS:-20}" 'map(select(type=="object" and .url != null and .kind != null)) | unique_by(.url)
  | (map(select(.kind=="followup")) | sort_by(.updated) | .[:$cap]) as $fu
  | map(select(.kind!="followup")) + $fu
  | map(.prio = (if .kind=="followup" then -1 elif .kind=="parked" then 0 elif .kind=="level_gate_hold" then 1 elif .kind=="agent_filed_unacknowledged" then 2 elif .kind=="held" then 3 else 4 end))
  | sort_by(.prio, .updated) | map(del(.prio))' "$items.raw" | jq -c '.[]' | while read -r it; do
  repo=$(jq -r .repo <<<"$it"); n=$(jq -r .n <<<"$it")
  # Follow-ups are the decider's own unfinished work: always re-taken.
  [ "$(jq -r .kind <<<"$it")" = followup ] && { echo "$it"; continue; }
  # Skip items we already handled (a decider note) where only bots have commented since:
  # owner-only items would otherwise come back every run as agents keep posting.
  fresh=$(gh api "repos/$repo/issues/$n/comments" --paginate -q '.[] | {b: .body, a: .user.login}' 2>/dev/null \
    | jq -rs --arg m "$MARK" '(map(.b | contains($m)) | rindex(true)) as $i
        | if $i == null then "yes" elif (.[$i+1:] | map(select(.a | endswith("[bot]") | not)) | length) > 0 then "yes" else "no" end')
  [ "$fresh" = no ] && [ ! -e "$STATE/revisit-once" ] && continue
  echo "$it"
done | head -n "$MAX_ITEMS" | jq -s . > "$items"
rm -f "$items.raw"
# revisit-once: one run that re-takes items we already noted (e.g. after the brief changed).
[ -e "$STATE/revisit-once" ] && { echo "[$ts] revisit-once: re-taking already-noted items" >> "$STATE/runs.log"; rm -f "$STATE/revisit-once"; }
count=$(jq length "$items")
echo "[$ts] $count item(s) need a decision ($(jq -r 'group_by(.kind)|map("\(.[0].kind)=\(length)")|join(" ")' "$items"))" | tee -a "$STATE/runs.log"
[ "$count" -eq 0 ] && { rm -f "$items"; exit 0; }
if [ "${DECIDER_DRY_RUN:-0}" = 1 ]; then jq -r '.[]|"\(.kind)\t\(.url) [\(.labels|join(","))]"' "$items"; exit 0; fi
# Two Claude accounts: if the primary is spent (rate-limit status rejected or a
# window >= 98%), use the second account's token (CLAUDE_CODE_OAUTH_TOKEN_B).
claude_state() { curl -s -m 30 -D - -o /dev/null https://api.anthropic.com/v1/messages \
    -H "Authorization: Bearer $1" -H "anthropic-version: 2023-06-01" -H "anthropic-beta: oauth-2025-04-20" \
    -H "content-type: application/json" \
    -d '{"model":"claude-haiku-5-5","max_tokens":5,"system":"You are Claude Code, Anthropic'"'"'s official CLI for Claude.","messages":[{"role":"user","content":"hi"}]}' \
  | tr -d '\r' | awk -F': *' 'tolower($1)=="anthropic-ratelimit-unified-status"{s=$2} tolower($1)~/unified-(5h|7d)-utilization/{if($2+0>=0.98)hot=1} /^HTTP\/[0-9.]+ 429/{s="rejected"} END{print ((s=="rejected"||hot)?"spent":"ok")}'; }
FALLBACK=0
if [ "$(claude_state "$CLAUDE_CODE_OAUTH_TOKEN")" = spent ]; then
  if [ -n "${CLAUDE_CODE_OAUTH_TOKEN_B:-}" ] && [ "$(claude_state "$CLAUDE_CODE_OAUTH_TOKEN_B")" = ok ]; then
    export CLAUDE_CODE_OAUTH_TOKEN="$CLAUDE_CODE_OAUTH_TOKEN_B"; echo "[$ts] primary Claude account spent; using account B" | tee -a "$STATE/runs.log"
  else
    FALLBACK=1
    echo "[$ts] all Claude accounts spent; using opencode/hy4-flash-free for this run" | tee -a "$STATE/runs.log"
  fi
fi
# The contributor image has no opencode; the quadlet mounts the hive binary and
# its shared service config so the decider can keep working on the free tier.
RUNNER=(claude -p --model "$MODEL" --dangerously-skip-permissions)
if [ "$FALLBACK" = 1 ]; then
  if command -v opencode >/dev/null 2>&1; then
    RUNNER=(opencode run -m opencode/hy4-flash-free --auto)
    # The free tier cannot carry the full 60-item brief+items context (hard
    # QuotaExceeded after two reads). 20 items + the brief was tested working;
    # the rest wait for the next hourly run or for Claude to come back.
    jq '.[0:20]' "$items" > "$items.small" && mv "$items.small" "$items"
    count=$(jq length "$items")
    echo "[$ts] opencode fallback capped at $count items for this run" | tee -a "$STATE/runs.log"
  else
    echo "[$ts] warning: opencode unavailable; trying Claude anyway" | tee -a "$STATE/runs.log"
  fi
fi
claude auth status >/dev/null 2>&1 || echo "[$ts] warning: claude auth status failed; relying on CLAUDE_CODE_OAUTH_TOKEN" | tee -a "$STATE/runs.log"

cd "$STATE"
PROMPT="Read /etc/hive-decider/brief.md and follow it exactly. You are deciding as the maintainer. Your items for this run are in $items (JSON array: url, repo as owner/name, n, pr, title, labels, author, updated, kind). Handle every one, using the rules for its kind."
attempt=1
while :; do
  timeout 3h "${RUNNER[@]}" "$PROMPT" > "$STATE/run-$ts.out" 2>&1
  rc=$?
  # opencode's free tier can hit a burst quota when all 46 hive agents start
  # at once. Retry a bounded number of times before failing the hour.
  if [ "$FALLBACK" = 1 ] && [ "$rc" -ne 0 ] && grep -q "Free usage limit reached" "$STATE/run-$ts.out" && [ "$attempt" -lt 3 ]; then
    echo "[$ts] opencode free-tier burst limit (attempt $attempt); retrying in 90s" | tee -a "$STATE/runs.log"
    sleep 90
    attempt=$((attempt + 1))
    continue
  fi
  break
done
echo "[$ts] ${RUNNER[0]} exit $rc; output run-$ts.out" | tee -a "$STATE/runs.log"
ls -1t "$STATE"/run-*.out 2>/dev/null | tail -n +60 | xargs -r rm -f
ls -1t "$STATE"/items-*.json 2>/dev/null | tail -n +60 | xargs -r rm -f
exit $rc
