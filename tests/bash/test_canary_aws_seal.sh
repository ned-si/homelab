#!/bin/bash
# test_canary_aws_seal.sh -- scripts/canary-aws-seal.sh against a stubbed
# scripts/tofu.sh and sops, in a copy of the repo layout.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=tests/bash/lib.sh
. "$HERE/lib.sh"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
repo=$tmp/repo
mkdir -p "$tmp/bin" "$repo/scripts/lib" "$repo/platform/secrets" "$repo/bootstrap/aws-backup"
cp "$REPO_ROOT/scripts/canary-aws-seal.sh" "$repo/scripts/"
cp "$REPO_ROOT/scripts/lib/sops-age.sh" "$repo/scripts/lib/"
SCRIPT=$repo/scripts/canary-aws-seal.sh
TARGET=platform/secrets/s3-backup-admin.sops.yaml
# Built at run time, so no scanner sees a key-shaped literal here.
KEY_ID="AKIA$(printf '%016d' 1)"
KEY_SECRET="$(printf '%036d' 0)/+ab"
export KEY_ID KEY_SECRET

# tofu.sh: `output -json canary_access_key` prints the pair; FAKE_TOFU picks
# the scenario. Calls go to $STATE/tofu.log.
cat > "$repo/scripts/tofu.sh" <<'EOF'
#!/bin/bash
echo "$*" >> "$STATE/tofu.log"
case "$*" in
  *" init "*) exit "${FAKE_INIT_RC:-0}" ;;
  *" output -json canary_access_key")
    case "${FAKE_TOFU:-ok}" in
      ok) printf '{"id":"%s","secret":"%s"}\n' "$KEY_ID" "$KEY_SECRET" ;;
      fail) echo "tofu.sh: no valid AWS session for profile homelab" >&2; exit 1 ;;
      junk) echo '{"id":"not-a-key","secret":"x"}' ;;
    esac
    exit 0 ;;
esac
echo "fake tofu.sh: unsupported: $*" >&2
exit 2
EOF
# sops: encrypt keeps its stdin in $STATE/sops.stdin (the test's view of the
# pipe) and writes a fake envelope; decrypt fails on FAKE_DECRYPT=fail.
cat > "$tmp/bin/sops" <<'EOF'
#!/bin/bash
echo "$*" >> "$STATE/sops.log"
case " $* " in
  *" --encrypt "*)
    cat > "$STATE/sops.stdin"
    [ "${FAKE_ENCRYPT:-ok}" = fail ] && { echo "sops: no matching creation rules" >&2; exit 1; }
    printf 'stringData:\n  AWS_ACCESS_KEY_ID: ENC[AES256_GCM,data:x]\nsops:\n  age: []\n' ;;
  *" --decrypt "*) [ "${FAKE_DECRYPT:-ok}" = fail ] && exit 1; exit 0 ;;
  *) exit 2 ;;
esac
EOF
chmod +x "$repo/scripts/tofu.sh" "$tmp/bin/sops"
export STATE=$tmp/state

# run <args...>: "rc=<n>", then stdout; stderr in $STATE/stderr. FAKE_* from
# the caller. Each run starts without the sealed file unless KEEP is set.
run() {
  rm -rf "$STATE"
  mkdir -p "$STATE"
  [ -n "${KEEP:-}" ] || rm -f "$repo/$TARGET"
  : > "$STATE/tofu.log"; : > "$STATE/sops.log"; : > "$STATE/sops.stdin"
  local rc=0 out
  out=$(PATH="$tmp/bin:$PATH" SOPS_AGE_KEY=fake TOFU_SECRETS_FILE=/nonexistent "$SCRIPT" "$@" 2> "$STATE/stderr") || rc=$?
  printf 'rc=%s\n%s' "$rc" "$out"
}

# no_value <name> <stdout>: neither key part on stdout, stderr or in a call.
no_value() {
  case "$2$(cat "$STATE/stderr" "$STATE/tofu.log" "$STATE/sops.log")" in
    *"$KEY_ID"* | *"$KEY_SECRET"*) bad "$1: a decoy value is printed or in argv" ;;
    *) ok "$1: no decoy value printed or in argv" ;;
  esac
}

# no_leftover <name>: no temp file beside the target.
no_leftover() {
  expect_eq "$1: no temp file left" "" "$(find "$repo/platform/secrets" -name '.s3-backup-admin.*')"
}

echo "canary-aws-seal"
out=$(run --bogus)
expect_contains "usage: unknown flag" "rc=64" "$out"
out=$(run --rotate extra)
expect_contains "usage: extra argument" "rc=64" "$out"

out=$(run)
expect_eq "seal: rc 0, only the path on stdout" "rc=0
$TARGET" "$out"
expect_contains "seal: init first in a fresh worktree" "bootstrap/aws-backup init -input=false" "$(cat "$STATE/tofu.log")"
expect_contains "seal: the canary output" "bootstrap/aws-backup output -json canary_access_key" "$(cat "$STATE/tofu.log")"
sops_log=$(cat "$STATE/sops.log")
expect_contains "seal: the repo's creation rule" "--encrypt --filename-override $TARGET --input-type yaml --output-type yaml /dev/stdin" "$sops_log"
expect_contains "seal: decrypt check" "--decrypt" "$sops_log"
piped=$(cat "$STATE/sops.stdin")
expect_contains "seal: Secret name" "  name: s3-backup-admin" "$piped"
expect_contains "seal: namespace" "  namespace: backup-verify" "$piped"
expect_contains "seal: key id" "  AWS_ACCESS_KEY_ID: \"$KEY_ID\"" "$piped"
expect_contains "seal: secret" "  AWS_SECRET_ACCESS_KEY: \"$KEY_SECRET\"" "$piped"
expect_contains "seal: region" '  AWS_DEFAULT_REGION: "eu-central-1"' "$piped"
expect_contains "seal: the file is the sops output" "ENC[AES256_GCM" "$(cat "$repo/$TARGET")"
case "$(cat "$repo/$TARGET")" in *"$KEY_SECRET"*) bad "seal: plaintext in the file" ;; *) ok "seal: no plaintext in the file" ;; esac
no_value "seal" "$out"
no_leftover "seal"

mkdir -p "$repo/bootstrap/aws-backup/.terraform"
out=$(run)
case "$(cat "$STATE/tofu.log")" in *" init "*) bad "initialised: init again" ;; *) ok "initialised: no init" ;; esac
rmdir "$repo/bootstrap/aws-backup/.terraform"

echo "old" > "$repo/$TARGET"
out=$(KEEP=1 run)
expect_contains "exists: 1" "rc=1" "$out"
expect_contains "exists: says --rotate" "pass --rotate" "$(cat "$STATE/stderr")"
expect_eq "exists: kept" "old" "$(cat "$repo/$TARGET")"
expect_eq "exists: no tofu call" "" "$(cat "$STATE/tofu.log")"
out=$(KEEP=1 run --rotate)
expect_contains "rotate: 0" "rc=0" "$out"
expect_contains "rotate: replaced" "ENC[AES256_GCM" "$(cat "$repo/$TARGET")"

for case_ in "FAKE_TOFU=fail" "FAKE_TOFU=junk" "FAKE_ENCRYPT=fail" "FAKE_DECRYPT=fail" "FAKE_INIT_RC=1"; do
  out=$(export "${case_?}"; run)
  expect_contains "$case_: 1" "rc=1" "$out"
  expect_eq "$case_: no sealed file" "" "$(ls "$repo/$TARGET" 2> /dev/null)"
  no_value "$case_" "$out"
  no_leftover "$case_"
done
echo "old" > "$repo/$TARGET"
out=$(FAKE_DECRYPT=fail KEEP=1 run --rotate)
expect_contains "rotate, decrypt fails: 1" "rc=1" "$out"
expect_eq "rotate, decrypt fails: old file kept" "old" "$(cat "$repo/$TARGET")"
no_leftover "rotate, decrypt fails"

finish
