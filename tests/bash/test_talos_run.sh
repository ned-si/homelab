#!/bin/bash
# scripts/talos-run.sh against a fake talosctl that records its argv. The
# expected commands are the ones the node tasks ran before (docs/talos.md
# "Commands"); the copy of talos/ pins the versions and schematic they name.
set -euo pipefail
# shellcheck source=tests/bash/lib.sh
. "$(dirname "$0")/lib.sh"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
run_sh="$REPO_ROOT/scripts/talos-run.sh"

schematic=21cb209fd2bf7aa421d4f2ae391ca60c97b25694cda234c067f992a2709f0646
url="https://factory.talos.dev/image/$schematic/v1.14.9/metal-arm64.raw.xz"
tc=--talosconfig=./clusterconfig/talosconfig

# make_tree <dir> [noclusterconfig]
make_tree() {
  mkdir -p "$1/base"
  /bin/cp -f "$REPO_ROOT/talos/talconfig.yaml" "$1/talconfig.yaml"
  /bin/cp -f "$REPO_ROOT"/talos/base/*.yaml "$1/base/"
  yq -i ".talosVersion = \"v1.14.9\" | .kubernetesVersion = \"v1.37.4\" | .schematicID = \"$schematic\"" \
    "$1/talconfig.yaml"
  [ "${2:-}" = noclusterconfig ] && return 0
  mkdir -p "$1/clusterconfig"
  : > "$1/clusterconfig/talosconfig"
  for h in homelab-cp-1 homelab-cp-2 homelab-cp-3 homelab-w-1; do
    : > "$1/clusterconfig/homelab-$h.yaml"
  done
}
make_tree "$tmp/talos"
make_tree "$tmp/bare" noclusterconfig

# The fake logs one line per call; FAKE_FAIL_NODE=<ip> makes that call exit 7.
mkdir -p "$tmp/bin"
cat > "$tmp/bin/talosctl" <<'FAKE'
#!/bin/bash
echo "talosctl $*" >> "$FAKE_LOG"
case " $* " in *" --nodes=${FAKE_FAIL_NODE:-none} "*) exit 7 ;; esac
exit 0
FAKE
chmod +x "$tmp/bin/talosctl"
export PATH="$tmp/bin:$PATH" FAKE_LOG="$tmp/calls.log"

# run <dir> <args>... -> rc, stdout, stderr and the calls in files.
run() {
  local dir=$1
  shift
  : > "$FAKE_LOG"
  rc=0
  TALOS_DIR="$dir" "$run_sh" "$@" > "$tmp/out" 2> "$tmp/err" || rc=$?
  calls=$(cat "$FAKE_LOG")
  out=$(cat "$tmp/out")
  err=$(cat "$tmp/err")
}

apply_cp1="talosctl apply-config $tc --nodes=192.168.1.247 --file=./clusterconfig/homelab-homelab-cp-1.yaml"
apply_cp2="talosctl apply-config $tc --nodes=192.168.1.238 --file=./clusterconfig/homelab-homelab-cp-2.yaml"
apply_cp3="talosctl apply-config $tc --nodes=192.168.1.239 --file=./clusterconfig/homelab-homelab-cp-3.yaml"
apply_w1="talosctl apply-config $tc --nodes=192.168.1.240 --file=./clusterconfig/homelab-homelab-w-1.yaml"
upgrade_of() {
  echo "talosctl upgrade $tc --nodes=$1 --image=factory.talos.dev/metal-installer/$schematic:v1.14.9 --drain=false"
}
k8s_cp1="talosctl upgrade-k8s $tc --to=v1.37.4 --nodes=192.168.1.247"
nl='
'

# --- apply ------------------------------------------------------------------
run "$tmp/talos" apply
all_apply="$apply_cp1$nl$apply_cp2$nl$apply_cp3$nl$apply_w1"
expect_eq "apply all: exit 0" "0" "$rc"
expect_eq "apply all: every node in file order" "$all_apply" "$calls"
expect_eq "apply all: each command printed" "$all_apply" "$out"

run "$tmp/talos" apply homelab-w-1
expect_eq "apply by hostname: exit 0" "0" "$rc"
expect_eq "apply by hostname: one call" "$apply_w1" "$calls"

run "$tmp/talos" apply 192.168.1.247
expect_eq "apply by address: exit 0" "0" "$rc"
expect_eq "apply by address: one call" "$apply_cp1" "$calls"

# --- upgrade ----------------------------------------------------------------
run "$tmp/talos" upgrade homelab-w-1
expect_eq "upgrade one: exit 0" "0" "$rc"
expect_eq "upgrade one: recorded command" "$(upgrade_of 192.168.1.240)" "$calls"

run "$tmp/talos" upgrade
expect_eq "upgrade all: exit 0" "0" "$rc"
expect_eq "upgrade all: every node in file order" \
  "$(upgrade_of 192.168.1.247)$nl$(upgrade_of 192.168.1.238)$nl$(upgrade_of 192.168.1.239)$nl$(upgrade_of 192.168.1.240)" \
  "$calls"

# --- upgrade-k8s ------------------------------------------------------------
run "$tmp/talos" upgrade-k8s
expect_eq "upgrade-k8s default: exit 0" "0" "$rc"
expect_eq "upgrade-k8s default: the first control plane only" "$k8s_cp1" "$calls"

run "$tmp/talos" upgrade-k8s homelab-cp-3
expect_eq "upgrade-k8s explicit: exit 0" "0" "$rc"
expect_eq "upgrade-k8s explicit: that node" "talosctl upgrade-k8s $tc --to=v1.37.4 --nodes=192.168.1.239" "$calls"

run "$tmp/talos" upgrade-k8s homelab-w-1
expect_eq "upgrade-k8s worker: exit 1" "1" "$rc"
expect_eq "upgrade-k8s worker: no call" "" "$calls"
expect_contains "upgrade-k8s worker: message" "node with hostname homelab-w-1 is not a controlplane node" "$err"

# --- refusals ---------------------------------------------------------------
run "$tmp/talos" apply homelab-x-9
expect_eq "unknown node: exit 1" "1" "$rc"
expect_eq "unknown node: no call" "" "$calls"
expect_contains "unknown node: message" "unknown node 'homelab-x-9'" "$err"

run "$tmp/bare" apply homelab-w-1
expect_eq "no talosconfig: exit 1" "1" "$rc"
expect_eq "no talosconfig: no call" "" "$calls"
expect_contains "no talosconfig: points at genconfig" "task talos:genconfig" "$err"

/bin/cp -Rf "$tmp/talos" "$tmp/nofile"
rm -f "$tmp/nofile/clusterconfig/homelab-homelab-w-1.yaml"
run "$tmp/nofile" apply
expect_eq "missing node file: exit 1" "1" "$rc"
expect_eq "missing node file: no call, not even the nodes before it" "" "$calls"
expect_contains "missing node file: names it" "homelab-homelab-w-1.yaml: run task talos:genconfig" "$err"

run "$tmp/talos" reboot
expect_eq "unknown action: exit 1" "1" "$rc"
expect_eq "unknown action: no call" "" "$calls"

# --- the first failure stops the run ----------------------------------------
FAKE_FAIL_NODE=192.168.1.238 run "$tmp/talos" apply
expect_eq "failure: talosctl's exit code" "7" "$rc"
expect_eq "failure: the third node is not called" "$apply_cp1$nl$apply_cp2" "$calls"
expect_contains "failure: names the node" "homelab-cp-2" "$err"

# --- image-url --------------------------------------------------------------
run "$tmp/talos" image-url
expect_eq "image-url: exit 0" "0" "$rc"
expect_eq "image-url: the URL only" "$url" "$out"
expect_eq "image-url: one line" "1" "$(wc -l < "$tmp/out" | tr -d ' ')"
expect_eq "image-url: nothing on stderr" "" "$err"
expect_eq "image-url: no call" "" "$calls"

run "$tmp/talos" image-url homelab-w-1
expect_eq "image-url with a node: exit 1" "1" "$rc"
expect_eq "image-url with a node: nothing on stdout" "" "$out"
expect_contains "image-url with a node: message" "image-url takes no node" "$err"

run "$tmp/bare" image-url
expect_eq "image-url without clusterconfig/: exit 0" "0" "$rc"
expect_eq "image-url without clusterconfig/: the URL" "$url" "$out"
expect_eq "image-url without clusterconfig/: nothing on stderr" "" "$err"

finish
