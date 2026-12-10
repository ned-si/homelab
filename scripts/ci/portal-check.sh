#!/bin/bash
# portal-check.sh [--all] -- the `portal` job: the Go module in portal/
# (docs/portal.md#build-release-and-verify), a copy of dashboard-check.sh.
#
# go mod verify and tidy, golangci-lint (portal/.golangci.yaml), go vet,
# govulncheck (a tool directive in go.mod), go test -race with coverage and
# the golden files, go build, and the builder image's Go version against
# go.mod.
#
# Without --all it exits 0 when PORTAL_BASE..HEAD (default HEAD^1, main for
# a pull request's merge commit) touches none of portal/, the realm's
# access.conf and groups.conf (the catalogue and stats tests read them), this
# script and the publishing workflow. Needs go and golangci-lint on PATH.
set -euo pipefail
root=$(git rev-parse --show-toplevel)
cd "$root"

if [ "${1:-}" != "--all" ]; then
  changed=$(git diff --name-only "${PORTAL_BASE:-HEAD^1}" HEAD)
  if ! grep -qE '^(portal/|platform/keycloak/realm/access\.conf$|platform/keycloak/realm/groups\.conf$|scripts/ci/portal-check\.sh$|\.github/workflows/portal-publish\.yaml$)' <<<"$changed"; then
    echo "portal: nothing the portal reads changed; skipped"
    exit 0
  fi
fi

for t in go golangci-lint; do
  command -v "$t" >/dev/null || { echo "portal-check: $t is not on PATH" >&2; exit 1; }
done

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd portal

rc=0
step() { # name command... -- runs every step, fails the job at the end
  echo "== $1"
  shift
  "$@" || { echo "portal: FAIL $*" >&2; rc=1; }
}

step "go mod verify" go mod verify
step "go mod tidy" go mod tidy -diff
step "golangci-lint" golangci-lint run ./...
step "go vet" go vet ./...
step "govulncheck" go tool govulncheck ./...
step "go test" go test -race -count=1 -coverpkg=./... -coverprofile="$work/cover.out" ./...
step "coverage" "$root/scripts/ci/coverage-report.sh" go portal "$work/cover.out"
step "go build" go build -o "$work/portal" ./cmd/portal

echo "== builder image vs go.mod"
# go mod tidy drops a toolchain line equal to the go line.
want=$(sed -nE 's/^toolchain go([0-9.]+)$/\1/p' go.mod)
[ -n "$want" ] || want=$(sed -nE 's/^go ([0-9.]+)$/\1/p' go.mod)
have=$(sed -nE 's/^FROM .*golang:([0-9.]+)-.* AS build$/\1/p' Dockerfile)
if [ -z "$want" ] || [ "$want" != "$have" ]; then
  echo "portal: FAIL the builder image runs Go ${have:-?}, go.mod wants ${want:-?}" >&2
  rc=1
fi

[ "$rc" -eq 0 ] && echo "portal: all checks passed"
exit "$rc"
