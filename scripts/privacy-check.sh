#!/usr/bin/env bash
# Keep secrets and personal data out of this public repo.
#
#   scripts/privacy-check.sh            staged changes (the pre-commit hook: .githooks/pre-commit)
#   scripts/privacy-check.sh RANGE      commits in RANGE, e.g. origin/master..HEAD (CI)
#   scripts/privacy-check.sh --all      every tracked file
#
# 1. gitleaks with .gitleaks.toml (default rules + this fleet's credential shapes).
# 2. Added lines are matched against a PRIVATE denylist of personal terms (emails, employers, account
#    identifiers, tenancy names...): one case-insensitive extended regex per line, '#' comments allowed.
#    It is never stored in the repo. Source, first found: $PRIVACY_DENYLIST (CI secret, the file's text),
#    ~/.config/dotfiles/privacy-denylist, or the Bitwarden note "dotfiles privacy denylist" (cached to that
#    file when BW_SESSION is set). Matches are reported by file and line only, never the matched text.
#
# A false positive in a commit you mean: fix the text; for gitleaks, `gitleaks:allow` on the line.
set -uo pipefail
cd "$(git rev-parse --show-toplevel)" || exit 2

mode=staged range=""
case "${1:-}" in
  "") ;;
  --all) mode=all ;;
  -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
  *) mode=range range=$1 ;;
esac

fail=0

# ── 1. secrets ───────────────────────────────────────────────────────────────
if command -v gitleaks >/dev/null; then
  common=(--config .gitleaks.toml --no-banner --redact --log-level warn)
  case $mode in
    staged) gitleaks git --staged "${common[@]}" . || fail=1 ;;
    range)  gitleaks git --log-opts="$range" "${common[@]}" . || fail=1 ;;
    all)    gitleaks dir "${common[@]}" . || fail=1 ;;
  esac
else
  echo "privacy-check: gitleaks is not installed (brew install gitleaks); secret scan skipped" >&2
  [ -n "${CI:-}" ] && fail=1
fi

# ── 2. personal data ─────────────────────────────────────────────────────────
denylist_file="${XDG_CONFIG_HOME:-$HOME/.config}/dotfiles/privacy-denylist"
patterns=$(mktemp); trap 'rm -f "$patterns"' EXIT
if [ -n "${PRIVACY_DENYLIST:-}" ]; then
  printf '%s\n' "$PRIVACY_DENYLIST" > "$patterns"
elif [ -s "$denylist_file" ]; then
  cat "$denylist_file" > "$patterns"
elif [ -n "${BW_SESSION:-}" ] && command -v bw >/dev/null &&
     note=$(bw get notes "dotfiles privacy denylist" 2>/dev/null) && [ -n "$note" ]; then
  mkdir -p "$(dirname "$denylist_file")"
  (umask 077; printf '%s\n' "$note" > "$denylist_file")
  printf '%s\n' "$note" > "$patterns"
fi
sed -i -e 's/[[:space:]]*#.*$//' -e '/^[[:space:]]*$/d' "$patterns"

if [ ! -s "$patterns" ]; then
  echo "privacy-check: no private denylist (Bitwarden note 'dotfiles privacy denylist'); personal-data scan skipped" >&2
  [ -n "${CI:-}" ] && [ "${PRIVACY_DENYLIST_OPTIONAL:-}" != 1 ] && fail=1
else
  case $mode in
    staged) diff_cmd=(git diff --cached -U0 --no-color --diff-filter=ACMR) ;;
    range)  diff_cmd=(git diff -U0 --no-color --diff-filter=ACMR "${range%%..*}" "${range##*..}") ;;
    all)    diff_cmd=() ;;
  esac
  hits=$(
    if [ ${#diff_cmd[@]} -gt 0 ]; then
      "${diff_cmd[@]}" | awk '
        /^\+\+\+ b\//   { file = substr($0, 7); next }
        /^@@/           { split($3, a, ","); line = substr(a[1], 2) + 0; next }
        /^\+/           { print file ":" line ":" substr($0, 2); line++ }'
    else
      git grep -n -I -e '' -- . ':!*.lock' 2>/dev/null
    fi | grep -i -E -f "$patterns" | cut -d: -f1,2 | sort -u
  )
  if [ -n "$hits" ]; then
    echo "privacy-check: personal data from the private denylist in (file:line, text withheld):" >&2
    printf '%s\n' "$hits" | sed 's/^/  /' >&2
    fail=1
  fi
fi

[ $fail = 0 ] || echo "privacy-check: FAILED. This repo is public: move it to Bitwarden or a private path." >&2
exit $fail
