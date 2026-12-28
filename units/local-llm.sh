#!/usr/bin/env bash
# local-llm unit: point omp, pi and opencode at the Qwen server on karnataka.
# Merges one provider into each tool's own config and leaves the rest alone.
set -uo pipefail
# shellcheck source=units/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

src="$DOTFILES_DIR/units/local-llm"

if [ "$IS_TERMUX" = 1 ]; then
  note "SKIPPED: local-llm does not configure Termux"
  exit 0
fi
if [ "${UNITS_CHECK:-0}" = 1 ]; then
  note "SKIPPED: local-llm has no check mode"
  exit 0
fi

# merge FRAGMENT DEST FORMAT: deep-merge FRAGMENT into DEST (lists replace).
merge() {
  mkdir -p "$(dirname "$2")" || return 1
  if [ ! -s "$2" ]; then
    (umask 077; if [ "$3" = json ]; then echo '{}'; else echo '{}' | yq -P; fi > "$2") || return 1
  fi
  SRC="$1" yq -i -o="$3" '. *= load(strenv(SRC))' "$2"
}

# enabledModels is an allow-list; add to it only where one exists.
omp_allow() {
  local cfg="$HOME/.omp/agent/config.yml"
  [ -f "$cfg" ] || return 0
  yq -i 'with(select(has("enabledModels")); .enabledModels = (.enabledModels + ["karnataka/*"] | unique))' "$cfg"
}

step "omp provider" merge "$src/omp.yml" "$HOME/.omp/agent/models.yml" yaml
step "omp allow-list" omp_allow
step "pi provider" merge "$src/pi.json" "$HOME/.pi/agent/models.json" json
step "opencode provider" merge "$src/opencode.json" "$HOME/.config/opencode/opencode.json" json
finish
