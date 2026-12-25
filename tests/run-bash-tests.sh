#!/bin/bash
# run-bash-tests.sh -- run every tests/smoke/test_*.sh and tests/bash/test_*.sh,
# one file per CPU (BASH_TESTS_JOBS overrides). Each file's output is printed in
# list order once all have finished; exit 1 if any fails or leaves no exit status.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
jobs=${BASH_TESTS_JOBS:-$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)}

# smoke/ first: test_smoke.sh is the longest file.
tests=()
for t in "$HERE"/smoke/test_*.sh "$HERE"/bash/test_*.sh; do
  [ -f "$t" ] && tests+=("$t")
done
if [ "${#tests[@]}" -eq 0 ]; then
  echo "bash tests: all passed"
  exit 0
fi

logs=$(mktemp -d)
trap 'rm -rf "$logs"' EXIT

# shellcheck disable=SC2016 # expanded by the inner bash
printf '%s\0' "${tests[@]}" | xargs -0 -n 1 -P "$jobs" bash -c \
  'bash "$1" > "$0/$(basename "$1").log" 2>&1; echo $? > "$0/$(basename "$1").rc"' "$logs"

rc=0
for t in "${tests[@]}"; do
  n=$(basename "$t")
  echo "== $n"
  cat "$logs/$n.log" 2>/dev/null
  if [ "$(cat "$logs/$n.rc" 2>/dev/null)" != 0 ]; then
    echo "FAILED: $n"
    rc=1
  fi
done
[ "$rc" -eq 0 ] && echo "bash tests: all passed"
exit "$rc"
