#!/bin/bash
# evcc-config.sh <check|edit|settings <minCurrent>>
# evcc's config as code (docs/runbooks/car-charging.md). evcc.yaml is the key
# `evcc.yaml` of apps/secrets/evcc-config.sops.yaml.
#
#   check     decrypt evcc.yaml into a private temporary directory and run
#             `evcc checkconfig` in the image pinned in apps/evcc/deployment.yaml
#             (Docker on the Mac, no network). It only parses the file.
#   edit      task secrets:edit on the sealed file; when it changed, set its key
#             `revision` and the Deployment's annotation config-revision to the
#             UTC time (evcc reads the file only at start: the new annotation
#             rolls the pod, which waits for the new Secret), then check
#   settings  set the loadpoint's minimum current to <minCurrent> A and the
#             maximum to 15 A, through a port-forward to svc/evcc, and read
#             both back. evcc 0.320 keeps them in evcc.db, not in evcc.yaml.
#
# Exit codes: 0 ok, 1 failure, 2 usage or missing tool.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"
sealed=apps/secrets/evcc-config.sops.yaml
deployment=apps/evcc/deployment.yaml
# The wall charger's pilot current: the car never draws more
# (docs/runbooks/car-charging.md#settings-in-evccdb).
max_current=15
usage() {
  echo "usage: scripts/evcc-config.sh <check|edit|settings <minCurrent>>" >&2
  exit 2
}
fail() { echo "evcc-config: $*" >&2; exit 1; }
need() { command -v "$1" >/dev/null || { echo "evcc-config: $1 not found" >&2; exit 2; }; }
check() {
  need sops
  need docker
  local image work
  # The first match is evcc's; wait-config uses the same image (tests/test_evcc.py).
  image=$(sed -n 's/^ *image: \(evcc\/evcc:[^ ]*\)$/\1/p' "$deployment" | head -n 1)
  [ -n "$image" ] || fail "no evcc image in $deployment"
  docker info >/dev/null 2>&1 || fail "the Docker daemon is not running (open -a Docker)"
  # shellcheck disable=SC1091
  . ./scripts/lib/sops-age.sh && sops_age_env
  work=$(mktemp -d)
  # shellcheck disable=SC2064 # expand now: $work is local
  trap "rm -f '$work/evcc.yaml'; rmdir '$work'" EXIT
  chmod 700 "$work"
  (umask 077 && sops -d --extract '["stringData"]["evcc.yaml"]' "$sealed" >"$work/evcc.yaml") \
    || fail "cannot decrypt $sealed"
  if docker run --rm --network none -v "$work:/etc/evcc:ro" "$image" \
    evcc checkconfig --config /etc/evcc/evcc.yaml; then
    echo "evcc-config: checkconfig ok ($image)"
  else
    fail "checkconfig failed"
  fi
}
bump() {
  local rev
  rev=$(date -u +%Y%m%d-%H%M%S)
  # shellcheck disable=SC1091
  . ./scripts/lib/sops-age.sh && sops_age_env
  sops set "$sealed" '["stringData"]["revision"]' "\"$rev\"" || fail "cannot set the revision in $sealed"
  sed "s/^\( *homelab\.lilalala\.com\/config-revision: \)\"[0-9-]*\"$/\1\"$rev\"/" "$deployment" >"$deployment.tmp"
  grep -q "config-revision: \"$rev\"\$" "$deployment.tmp" \
    || { rm -f "$deployment.tmp"; fail "no annotation homelab.lilalala.com/config-revision in $deployment"; }
  mv "$deployment.tmp" "$deployment"
  echo "evcc-config: revision $rev; run task render before the PR"
}
settings() {
  local min=$1 port=17070 pf url state got_min got_max i
  [[ $min =~ ^[0-9]+$ ]] && [ "$min" -ge 1 ] && [ "$min" -le "$max_current" ] \
    || fail "minCurrent must be an integer from 1 to $max_current"
  need kubectl
  need curl
  need jq
  kubectl --request-timeout=10s -n evcc port-forward svc/evcc "$port:7070" >/dev/null 2>&1 &
  pf=$!
  # shellcheck disable=SC2064 # expand now: $pf is local
  trap "kill $pf 2>/dev/null || true" EXIT
  url=http://127.0.0.1:$port/api
  for i in $(seq 1 30); do
    curl -fs -m 2 -o /dev/null "$url/state" && break
    kill -0 "$pf" 2>/dev/null || fail "port-forward to svc/evcc failed (is evcc scaled up?)"
    [ "$i" -lt 30 ] || fail "evcc did not answer through the port-forward within 30 s"
    sleep 1
  done
  curl -fsS -m 10 -o /dev/null -X POST "$url/loadpoints/1/mincurrent/$min" || fail "POST mincurrent failed"
  curl -fsS -m 10 -o /dev/null -X POST "$url/loadpoints/1/maxcurrent/$max_current" || fail "POST maxcurrent failed"
  state=$(curl -fsS -m 10 "$url/state") || fail "GET /api/state failed"
  got_min=$(jq -r '(.result // .) | .loadpoints[0].minCurrent' <<<"$state")
  got_max=$(jq -r '(.result // .) | .loadpoints[0].maxCurrent' <<<"$state")
  [ "$got_min" = "$min" ] && [ "$got_max" = "$max_current" ] \
    || fail "read back minCurrent=$got_min maxCurrent=$got_max, want $min and $max_current"
  echo "evcc-config: minCurrent=$got_min maxCurrent=$got_max"
}
[ $# -ge 1 ] || usage
case $1 in
  check) [ $# -eq 1 ] || usage; check ;;
  edit)
    [ $# -eq 1 ] || usage
    need task
    need sops
    before=$(cksum <"$sealed")
    task secrets:edit -- "$sealed"
    [ "$(cksum <"$sealed")" = "$before" ] || bump
    check
    ;;
  settings) [ $# -eq 2 ] || usage; settings "$2" ;;
  *) usage ;;
esac
