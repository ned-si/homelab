#!/bin/bash
#
# Seal the aws-key canary's decoy key (spec canary-tokens): read it from the
# bootstrap/aws-backup state and write the Secret backup-verify/s3-backup-admin
# as SOPS ciphertext to platform/secrets/s3-backup-admin.sops.yaml. The key
# goes from `tofu output` through pipes into sops: no plaintext file, nothing
# on stdout but the path, no value on stderr.
#
# Usage (the operator, with the AWS login only he holds):
#   aws login --profile homelab --region eu-central-1
#   scripts/canary-aws-seal.sh [--rotate]
#
# --rotate replaces an existing sealed file, after a new key
# (docs/runbooks/canary-tokens.md, Rotate a decoy).
#
# Environment: TOFU_SECRETS_FILE and TOFU_AWS_PROFILE as in scripts/tofu.sh;
# in a worktree without secrets.local.env, the main checkout's is used.
#
# Exit codes: 0 sealed, 1 failure (no file left behind, an existing one kept),
# 64 usage.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly ROOT
readonly MODULE=bootstrap/aws-backup
readonly TARGET=platform/secrets/s3-backup-admin.sops.yaml
readonly REGION=eu-central-1

err() {
  echo "canary-aws-seal: $*" >&2
}

usage() {
  echo "usage: scripts/canary-aws-seal.sh [--rotate]" >&2
  exit 64
}

# Reads {"id", "secret"} on stdin, writes the Secret manifest on stdout.
# Values are JSON-quoted, which YAML reads as double-quoted scalars.
# shellcheck disable=SC2016 # Python source, not shell
readonly BUILD='
import json, re, sys
try:
    key = json.load(sys.stdin)
except ValueError:
    sys.exit("canary-aws-seal: tofu output is not JSON")
if not isinstance(key, dict) or not re.fullmatch(r"AKIA[A-Z0-9]{16}", str(key.get("id", ""))) \
        or not re.fullmatch(r"[A-Za-z0-9/+]{40}", str(key.get("secret", ""))):
    sys.exit("canary-aws-seal: canary_access_key is not an IAM access key pair")
print("apiVersion: v1\nkind: Secret\nmetadata:\n  name: s3-backup-admin\n  namespace: backup-verify\n"
      "type: Opaque\nstringData:")
print("  AWS_ACCESS_KEY_ID: " + json.dumps(key["id"]))
print("  AWS_SECRET_ACCESS_KEY: " + json.dumps(key["secret"]))
print("  AWS_DEFAULT_REGION: " + json.dumps(sys.argv[1]))
'

main() {
  local rotate=0 tmp
  case "$#:${1:-}" in
    0:) ;;
    1:--rotate) rotate=1 ;;
    *) usage ;;
  esac
  cd "${ROOT}"
  if [[ -e "${TARGET}" && "${rotate}" -eq 0 ]]; then
    err "${TARGET} exists; pass --rotate to replace it"
    exit 1
  fi
  if [[ -z "${TOFU_SECRETS_FILE:-}" && ! -e secrets.local.env ]]; then
    local common
    common="$(git rev-parse --path-format=absolute --git-common-dir 2> /dev/null || true)"
    [[ -n "${common}" ]] && export TOFU_SECRETS_FILE="${common%/.git}/secrets.local.env"
  fi
  # shellcheck source=scripts/lib/sops-age.sh
  . scripts/lib/sops-age.sh
  sops_age_env || exit 1

  if [[ ! -d "${MODULE}/.terraform" ]]; then
    scripts/tofu.sh "${MODULE}" init -input=false > /dev/null || {
      err "tofu init failed"
      exit 1
    }
  fi

  tmp="$(mktemp "$(dirname "${TARGET}")/.s3-backup-admin.XXXXXX")"
  trap 'rm -f "${tmp}"' EXIT
  if ! scripts/tofu.sh "${MODULE}" output -json canary_access_key \
    | python3 -c "${BUILD}" "${REGION}" \
    | sops --encrypt --filename-override "${TARGET}" --input-type yaml --output-type yaml /dev/stdin > "${tmp}"; then
    err "sealing failed; nothing written"
    exit 1
  fi
  # Prove the file decrypts with the local identity, as task secrets:seal does.
  if ! sops --decrypt --input-type yaml --output-type yaml "${tmp}" > /dev/null; then
    err "sealed but not readable: the age identity does not match .sops.yaml; nothing written"
    exit 1
  fi
  mv -f "${tmp}" "${TARGET}"
  trap - EXIT
  echo "${TARGET}"
}

main "$@"
