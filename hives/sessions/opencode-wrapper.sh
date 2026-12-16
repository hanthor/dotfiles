#!/bin/sh
# The contributor relay runs `opencode --auto --model M run PROMPT`; opencode
# 2.x only takes those flags after `run`. Move `run` to the front.
found= n=$#
while [ "$n" -gt 0 ]; do
  a=$1; shift; n=$((n - 1))
  if [ -z "$found" ] && [ "$a" = run ]; then found=1; else set -- "$@" "$a"; fi
done
[ -z "$found" ] || set -- run "$@"
exec /opt/opencode "$@"
