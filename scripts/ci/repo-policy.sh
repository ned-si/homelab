#!/bin/bash
# repo-policy.sh [render-dir]
#
# The `repo-policy` CI check: every repository invariant in one place.
#   1. scripts/ci/check-pins.sh       every workflow/action `uses:` is pinned
#   2. scripts/ci/repo_policy.py      invariants over the checkout and the render
#                                     (renders first with render_apps.py unless a
#                                     render directory is given)
#   3. when present (they arrive with the restructured layout):
#      scripts/secrets-check.sh (strict), scripts/leak-check.sh,
#      scripts/placeholder-check.sh, scripts/check-restic-repos.sh,
#      scripts/pentest-scope-check.sh,
#      scripts/render-deploy.sh --check, kube-linter on deploy/
#   4. scripts/ci/secret_rotation.py coverage: every sealed file has a row in
#      ci/secret-rotation.tsv
# Every step runs; the script fails if any step failed.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT" || exit 1
render=${1:-}
rc=0
summary=()

step() { # name cmd...
  local name=$1
  shift
  echo "::group::$name"
  if "$@"; then
    summary+=("| $name | pass |")
  else
    summary+=("| $name | FAIL |")
    rc=1
  fi
  echo "::endgroup::"
}

step check-pins bash scripts/ci/check-pins.sh .

if [ -z "$render" ]; then
  # shellcheck source=scripts/lib/helm_pin.sh
  . scripts/lib/helm_pin.sh
  helm_pin "$ROOT" || exit 1
  # shellcheck source=scripts/lib/kubectl_pin.sh
  . scripts/lib/kubectl_pin.sh
  kubectl_pin "$ROOT" || exit 1
  render="${RUNNER_TEMP:-${TMPDIR:-/tmp}}/render-policy"
  step render python3 scripts/ci/render_apps.py --out "$render"
fi
# IMAGE_POLICY_BASE (the PR base SHA in CI) turns on the image-variant rule.
# A shallow checkout lacks it, so fetch that one commit (public repository).
base_args=()
if [ -n "${IMAGE_POLICY_BASE:-}" ]; then
  git cat-file -e "${IMAGE_POLICY_BASE}^{commit}" 2>/dev/null \
    || git fetch -q --depth=1 origin "$IMAGE_POLICY_BASE" || true
  base_args=(--base "$IMAGE_POLICY_BASE" --pr-title "${PR_TITLE:-}" --pr-branch "${PR_BRANCH:-}")
fi
if [ -f "$render/index.json" ]; then
  step repo_policy.py python3 scripts/ci/repo_policy.py --render "$render" --repo-root . ${base_args[@]+"${base_args[@]}"}
else
  summary+=("| repo_policy.py | FAIL (no render index) |")
  rc=1
fi

[ -x scripts/secrets-check.sh ] && step secrets-check env SECRETS_CHECK_STRICT=1 scripts/secrets-check.sh
step secret-rotation python3 scripts/ci/secret_rotation.py coverage
[ -x scripts/leak-check.sh ] && step leak-check scripts/leak-check.sh
[ -x scripts/placeholder-check.sh ] && step placeholder-check scripts/placeholder-check.sh
[ -x scripts/check-restic-repos.sh ] && step check-restic-repos scripts/check-restic-repos.sh
[ -x scripts/pentest-scope-check.sh ] && step pentest-scope-check scripts/pentest-scope-check.sh
[ -x scripts/render-deploy.sh ] && step render-deploy-check scripts/render-deploy.sh --check
if [ -d deploy ]; then
  if [ -f .kube-linter.yaml ]; then
    step kube-linter kube-linter lint deploy --config .kube-linter.yaml
  else
    step kube-linter kube-linter lint deploy
  fi
fi

if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  {
    echo "### repo-policy"
    echo "| step | result |"
    echo "|---|---|"
    printf '%s\n' "${summary[@]}"
  } >> "$GITHUB_STEP_SUMMARY"
fi
printf '%s\n' "${summary[@]}"
exit "$rc"
