#!/bin/bash
# Tests for scripts/tetragon-observe.sh: a real git repository with a bare
# origin, a fake `kubectl` (two agents), fake `gh`, `task` and pr-merge.
# shellcheck source=tests/bash/lib.sh
. "$(dirname "$0")/lib.sh"
SCRIPT="$REPO_ROOT/scripts/tetragon-observe.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/fake"

# Fake kubectl: `get pods` lists two agents; `exec <pod> ... set-mode` records
# the mode (fails for a pod with a `stuck-<pod>` file); `exec <pod> ... list`
# prints every policy of fake/policies in its mode (fake/initial-mode first).
cat > "$tmp/bin/kubectl" <<'FAKE'
#!/bin/bash
d=${FAKE_DIR:?}
echo "$*" >> "$d/kubectl.log"
args=()
for a in "$@"; do case "$a" in --request-timeout=*) ;; *) args+=("$a") ;; esac; done
set -- "${args[@]}"
[ "$1" = -n ] && shift 2
case "$1" in
  get) printf 'tetragon-a homelab-cp-1\ntetragon-b homelab-w-1\n'; exit 0 ;;
  exec) pod=$2; shift 5 ;;
  *) echo "fake kubectl: unsupported: $*" >&2; exit 2 ;;
esac
case "$3" in
  set-mode)
    [ -f "$d/stuck-$pod" ] && { echo "rpc error: unavailable" >&2; exit 1; }
    echo TP_MODE_MONITOR > "$d/mode-$pod-$6"; exit 0 ;;
  list)
    out=""
    while read -r name; do
      [ -n "$name" ] || continue
      m=$(cat "$d/mode-$pod-$name" 2>/dev/null || cat "$d/initial-mode")
      out="$out{\"name\":\"$name\",\"state\":\"TP_STATE_ENABLED\",\"mode\":\"$m\"},"
    done < "$d/policies"
    printf '{"policies":[%s{"name":"privileges-raise","mode":"TP_MODE_MONITOR_ONLY"}]}\n' "$out"; exit 0 ;;
esac
echo "fake kubectl: unsupported tetra call: $*" >&2; exit 2
FAKE
cat > "$tmp/bin/gh" <<'FAKE'
#!/bin/bash
echo "$*" >> "$FAKE_DIR/gh.log"
echo "https://github.com/ned-si/homelab/pull/4242"
FAKE
cat > "$tmp/bin/task" <<'FAKE'
#!/bin/bash
echo "$* in $PWD" >> "$FAKE_DIR/task.log"
FAKE
cat > "$tmp/bin/pr-merge" <<'FAKE'
#!/bin/bash
echo "$* in $PWD" >> "$FAKE_DIR/pr-merge.log"
FAKE
chmod +x "$tmp/bin/"*
export FAKE_DIR="$tmp/fake" KUBECTL="$tmp/bin/kubectl" GH="$tmp/bin/gh" TASK="$tmp/bin/task" \
  PR_MERGE="$tmp/bin/pr-merge" TETRAGON_OBSERVE_REPO="$tmp/repo"
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com

policy_file() { # <name> <mode>
  printf 'apiVersion: cilium.io/v1alpha1\nkind: TracingPolicy\nmetadata:\n  name: %s\nspec:\n  options:\n    - name: policy-mode\n      value: %s\n' "$1" "$2"
}
# A fresh origin whose main has the given exceptions.yaml (or none) and the
# two policies in <mode>; the agents start in <agent mode>.
setup() { # <exceptions: two|empty|missing> <mode> <agent mode>
  rm -rf "$tmp/origin.git" "$tmp/repo" "$tmp/fake"
  mkdir -p "$tmp/fake"
  : > "$tmp/fake/kubectl.log"
  echo "$3" > "$tmp/fake/initial-mode"
  git init -q --bare -b main "$tmp/origin.git"
  git init -q -b main "$tmp/repo"
  git -C "$tmp/repo" config commit.gpgsign false
  mkdir -p "$tmp/repo/platform/tetragon/enforce"
  policy_file homelab-block-a "$2" > "$tmp/repo/platform/tetragon/enforce/block-a.yaml"
  policy_file homelab-block-b "$2" > "$tmp/repo/platform/tetragon/enforce/block-b.yaml"
  case "$1" in
    two)
      printf 'policies:\n  homelab-block-a:\n    file: block-a.yaml\n  homelab-block-b:\n    file: block-b.yaml\n' \
        > "$tmp/repo/platform/tetragon/enforce/exceptions.yaml"
      printf 'homelab-block-a\nhomelab-block-b\n' > "$tmp/fake/policies" ;;
    empty)
      echo 'policies: {}' > "$tmp/repo/platform/tetragon/enforce/exceptions.yaml"
      : > "$tmp/fake/policies" ;;
    missing) : > "$tmp/fake/policies" ;;
  esac
  git -C "$tmp/repo" add -A
  git -C "$tmp/repo" commit -q -m init
  git -C "$tmp/repo" remote add origin "$tmp/origin.git"
  git -C "$tmp/repo" push -q origin main
}
count() { if [ -f "$2" ]; then grep -c -- "$1" "$2" || true; else echo 0; fi; }
branches() { git -C "$tmp/repo" branch --list 'fix/tetragon-observe-*' | wc -l | tr -d ' '; }

# --status: every node and policy, nothing changed.
setup two enforce TP_MODE_ENFORCE
out=$(bash "$SCRIPT" --status); rc=$?
expect_eq "--status exits 0" 0 "$rc"
expect_contains "--status: cp-1 enforces a" "$(printf 'homelab-cp-1\thomelab-block-a\tenforce\tenabled')" "$out"
expect_contains "--status: w-1 enforces b" "$(printf 'homelab-w-1\thomelab-block-b\tenforce\tenabled')" "$out"
expect_eq "--status: header and four lines" 5 "$(printf '%s\n' "$out" | wc -l | tr -d ' ')"
expect_eq "--status: no set-mode" 0 "$(count set-mode "$tmp/fake/kubectl.log")"

# --dry-run: the commands and the diff, nothing run, nothing left behind.
out=$(bash "$SCRIPT" --dry-run); rc=$?
expect_eq "--dry-run exits 0" 0 "$rc"
expect_contains "--dry-run prints the runtime command" \
  "would run on homelab-w-1: kubectl -n tetragon exec tetragon-b -c tetragon -- tetra tracingpolicy set-mode --domain k8s homelab-block-b monitor" "$out"
expect_contains "--dry-run prints the git diff" "+      value: monitor" "$out"
expect_eq "--dry-run: no set-mode" 0 "$(count set-mode "$tmp/fake/kubectl.log")"
expect_eq "--dry-run: no pull request" 0 "$(count 'pr create' "$tmp/fake/gh.log")"
expect_eq "--dry-run: no branch left" 0 "$(branches)"

# One policy: only it, on every agent, then the PR merged.
out=$(bash "$SCRIPT" homelab-block-a 2>&1); rc=$?
expect_eq "one policy exits 0" 0 "$rc"
expect_eq "one policy: set-mode on both agents" 2 "$(count 'set-mode --domain k8s homelab-block-a monitor' "$tmp/fake/kubectl.log")"
expect_eq "one policy: the other untouched" 0 "$(count 'set-mode --domain k8s homelab-block-b' "$tmp/fake/kubectl.log")"
expect_contains "one policy: modes printed" "$(printf 'homelab-cp-1\thomelab-block-a\tmonitor\tenabled')" "$out"
expect_contains "one policy: PR opened" "pr create --repo ned-si/homelab --base main --head fix/tetragon-observe-" "$(cat "$tmp/fake/gh.log")"
expect_contains "one policy: pr-merge with the PR number, in the worktree" "4242 in /" "$(cat "$tmp/fake/pr-merge.log")"
expect_eq "one policy: pr-merge run in the worktree" "/wt" "$(sed -E 's|.*(/wt)$|\1|' "$tmp/fake/pr-merge.log")"
expect_contains "one policy: rendered" "render" "$(cat "$tmp/fake/task.log")"
pushed=$(git -C "$tmp/origin.git" for-each-ref --format='%(refname:short)' 'refs/heads/fix/tetragon-observe-*')
expect_contains "one policy: branch pushed" "fix/tetragon-observe-" "$pushed"
changed=$(git -C "$tmp/origin.git" diff --name-only main "$pushed")
expect_eq "one policy: only its file changed" "platform/tetragon/enforce/block-a.yaml" "$changed"
expect_eq "one policy: commit message" "fix(security): Tetragon enforcement back to monitor mode" \
  "$(git -C "$tmp/origin.git" log -1 --format=%s "$pushed")"
expect_eq "one policy: no branch left locally" 0 "$(branches)"

# All policies.
setup two enforce TP_MODE_ENFORCE
out=$(bash "$SCRIPT" 2>&1); rc=$?
expect_eq "all policies exit 0" 0 "$rc"
expect_eq "all policies: four set-mode calls" 4 "$(count 'set-mode --domain k8s' "$tmp/fake/kubectl.log")"
pushed=$(git -C "$tmp/origin.git" for-each-ref --format='%(refname:short)' 'refs/heads/fix/tetragon-observe-*')
expect_eq "all policies: both files changed" 2 "$(git -C "$tmp/origin.git" diff --name-only main "$pushed" | wc -l | tr -d ' ')"

# A node that still enforces: exit 1, git still changed.
setup two enforce TP_MODE_ENFORCE
touch "$tmp/fake/stuck-tetragon-b"
out=$(bash "$SCRIPT" 2>&1); rc=$?
expect_eq "a stuck node exits 1" 1 "$rc"
expect_contains "a stuck node is named" "homelab-w-1: set-mode homelab-block-a failed" "$out"
expect_contains "a stuck node still enforces" "$(printf 'homelab-w-1\thomelab-block-a\tenforce')" "$out"
expect_contains "a stuck node: PR still opened" "pr create" "$(cat "$tmp/fake/gh.log")"

# Git already says monitor: runtime step, no PR.
setup two monitor TP_MODE_ENFORCE
out=$(bash "$SCRIPT" 2>&1); rc=$?
expect_eq "already monitor in git exits 0" 0 "$rc"
expect_contains "already monitor: says so" "git already says monitor for homelab-block-a homelab-block-b, no pull request" "$out"
expect_eq "already monitor: runtime step ran" 4 "$(count 'set-mode' "$tmp/fake/kubectl.log")"
expect_eq "already monitor: no PR" 0 "$(count 'pr create' "$tmp/fake/gh.log")"

# No enforcing policy: empty or missing exceptions.yaml.
for e in empty missing; do
  setup "$e" enforce TP_MODE_ENFORCE
  out=$(bash "$SCRIPT" 2>&1); rc=$?
  expect_eq "$e exceptions.yaml exits 0" 0 "$rc"
  expect_contains "$e exceptions.yaml: nothing to do" "no enforcing policy" "$out"
  expect_eq "$e exceptions.yaml: no set-mode" 0 "$(count set-mode "$tmp/fake/kubectl.log")"
  out=$(bash "$SCRIPT" --status)
  expect_contains "$e exceptions.yaml: --status lists the agents" "$(printf 'homelab-w-1\t-\tno enforcing policy')" "$out"
done

# Signing fails: the runtime step stands, the message says why.
setup two enforce TP_MODE_ENFORCE
git -C "$tmp/repo" config commit.gpgsign true
git -C "$tmp/repo" config gpg.program false
out=$(bash "$SCRIPT" 2>&1); rc=$?
expect_eq "signing failure exits 1" 1 "$rc"
expect_contains "signing failure: message" "signing failed (Bitwarden locked?). The runtime step has taken effect" "$out"
expect_eq "signing failure: runtime step ran" 4 "$(count 'set-mode' "$tmp/fake/kubectl.log")"
expect_eq "signing failure: no branch left" 0 "$(branches)"

# Usage.
setup two enforce TP_MODE_ENFORCE
bash "$SCRIPT" homelab-block-x >/dev/null 2>&1; rc=$?
expect_eq "an unknown policy exits 64" 64 "$rc"
bash "$SCRIPT" --status --dry-run >/dev/null 2>&1; rc=$?
expect_eq "two modes exit 64" 64 "$rc"
finish
