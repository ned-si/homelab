#!/bin/bash
# esphome-check.sh [--all] -- the `esphome` job: `esphome config` for both
# energy boards with generated secrets and the inverter stub
# (.kiro/specs/ha-solar-energy/design.md#ci). Needs no age key.
#
# Without --all it writes checked=false to $GITHUB_OUTPUT and exits 0 when
# ESPHOME_BASE..HEAD (default HEAD^1, main for a pull request's merge commit)
# touches none of esphome/, scripts/esphome.sh and this script. Otherwise
# checked=true.
set -euo pipefail
root=$(git rev-parse --show-toplevel)
cd "$root"
output() { if [ -n "${GITHUB_OUTPUT:-}" ]; then echo "checked=$1" >>"$GITHUB_OUTPUT"; fi; }
if [ "${1:-}" != "--all" ]; then
  changed=$(git diff --name-only "${ESPHOME_BASE:-HEAD^1}" HEAD)
  if ! grep -qE '^(esphome/|scripts/esphome\.sh$|scripts/ci/esphome-check\.sh$)' <<<"$changed"; then
    echo "esphome: nothing under esphome/ changed; skipped"
    output false
    exit 0
  fi
fi
output true
ESPHOME_STUB=1 scripts/esphome.sh config solar-bridge
ESPHOME_STUB=1 scripts/esphome.sh config grid-reader
