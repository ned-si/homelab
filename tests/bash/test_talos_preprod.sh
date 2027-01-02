#!/bin/bash
# scripts/ci/talos-preprod.sh with fake docker, talosctl and kubectl: the input
# checks of `versions`, the workload list of `boot` and the version check.
set -euo pipefail
# shellcheck source=tests/bash/lib.sh
. "$(dirname "$0")/lib.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
bin=$tmp/bin
mkdir -p "$bin"
export FAKE_DIR=$tmp
# Every fake logs its argv to <name>.log.
# docker: `manifest inspect` fails $FAKE_MANIFEST_FAILS times (all: always).
cat > "$bin/docker" <<'EOF'
#!/bin/bash
echo "$*" >> "$FAKE_DIR/docker.log"
if [ "$1 $2" = "manifest inspect" ]; then
  n=$(( $(cat "$FAKE_DIR/manifest.n" 2>/dev/null || echo 0) + 1 ))
  echo "$n" > "$FAKE_DIR/manifest.n"
  case "${FAKE_MANIFEST_FAILS:-0}" in
    all) echo "no such manifest" >&2; exit 1 ;;
    *) [ "$n" -gt "${FAKE_MANIFEST_FAILS:-0}" ] || { echo "no such manifest" >&2; exit 1; } ;;
  esac
  echo '{}'
fi
EOF
# talosctl: `-n <ip> version` in v1.15.0's format, the server Tag from
# $FAKE_TALOS_<last octet>.
cat > "$bin/talosctl" <<'EOF'
#!/bin/bash
echo "$*" >> "$FAKE_DIR/talosctl.log"
if [ "$1" = -n ] && [ "$3" = version ]; then
  var=FAKE_TALOS_${2##*.}
  printf 'Client:\n\tTag:         v1.15.0\n\tSHA:         b56a020b\n\tBuilt:       \n\tGo version:  go1.27.5\n\tOS/Arch:     linux/arm64\n'
  printf 'Server:\n\tNODE:        %s\n\tTag:         %s\n\tSHA:         b56a020b\n\tBuilt:       \n\tGo version:  go1.27.5\n\tOS/Arch:     linux/arm64\n\tEnabled:     RBAC\n' "$2" "${!var}"
fi
EOF
# kubectl: the nodes from $FAKE_NODES, the API server at $FAKE_API.
cat > "$bin/kubectl" <<'EOF'
#!/bin/bash
echo "$*" >> "$FAKE_DIR/kubectl.log"
case "$1 $2" in
  "get nodes") printf '%b' "$FAKE_NODES" ;;
  "version -o") printf '{"clientVersion":{"gitVersion":"v1.36.3"},"serverVersion":{"gitVersion":"%s"}}\n' "$FAKE_API" ;;
esac
EOF
chmod +x "$bin/docker" "$bin/talosctl" "$bin/kubectl"
export PATH="$bin:$PATH" RETRY_DELAY=0 RUNNER_TEMP=$tmp/runner WORK=$tmp/work
PREPROD_TALOS_IMAGE="ghcr.io/siderolabs/talos:v1.15.0@sha256:$(printf '%064d' 0)"
export PREPROD_TALOS_IMAGE TALOSCTL_VERSION=v1.15.0
unset GITHUB_OUTPUT PREPROD_KUBERNETES TALCONFIG WORKLOADS KUBERNETES
mkdir -p "$RUNNER_TEMP"
run() { # stage [VAR=value...] -> "rc|output"; fresh logs and output file
  local stage=$1 rc=0 out
  shift
  rm -f "$tmp"/*.log "$tmp/manifest.n"
  : > "$tmp/output"
  out=$(env GITHUB_OUTPUT="$tmp/output" "$@" bash "$REPO_ROOT/scripts/ci/talos-preprod.sh" "$stage" 2>&1) || rc=$?
  printf '%s|%s' "$rc" "$out"
}
calls() { cat "$tmp/$1.log" 2>/dev/null || true; }
talconfig=$(yq '.kubernetesVersion' "$REPO_ROOT/talos/talconfig.yaml")

# versions: the input wins over talconfig.
out=$(run versions PREPROD_KUBERNETES=v1.38.0)
expect_eq "input v1.38.0: passes" "0" "${out%%|*}"
expect_eq "input v1.38.0: written to GITHUB_OUTPUT" "kubernetes=v1.38.0" "$(cat "$tmp/output")"
expect_eq "input v1.38.0: checks its kubelet image" "manifest inspect ghcr.io/siderolabs/kubelet:v1.38.0" "$(calls docker)"
expect_contains "input v1.38.0: prints both versions" "stage: kubernetes v1.38.0 (from the preprod_kubernetes input), talos $PREPROD_TALOS_IMAGE" "$out"
out=$(run versions PREPROD_KUBERNETES=)
expect_eq "empty input: passes" "0" "${out%%|*}"
expect_eq "empty input: talconfig's version" "kubernetes=$talconfig" "$(cat "$tmp/output")"
expect_contains "empty input: names the file" "(from talos/talconfig.yaml)" "$out"
# Acceptance 4: a malformed input fails, naming it, before docker or talosctl runs.
for bad in 1.38 v1.38 v1.38.0-rc.1 'v1.38.0;x' 'v1.38.0 '; do
  out=$(run versions "PREPROD_KUBERNETES=$bad")
  expect_eq "input '$bad': fails" "1" "${out%%|*}"
  expect_contains "input '$bad': names the input" "::error::talos-preprod: preprod_kubernetes '$bad' is not vX.Y.Z" "$out"
  expect_eq "input '$bad': no docker call" "" "$(calls docker)"
  expect_eq "input '$bad': no talosctl call" "" "$(calls talosctl)"
  expect_eq "input '$bad': no output" "" "$(cat "$tmp/output")"
done
# talconfig's value, valid and malformed.
printf 'clusterName: x\nkubernetesVersion: v1.37.9\n' > "$tmp/ok.yaml"
out=$(run versions "TALCONFIG=$tmp/ok.yaml")
expect_eq "talconfig v1.37.9: passes" "kubernetes=v1.37.9" "$(cat "$tmp/output")"
printf 'clusterName: x\nkubernetesVersion: 1.37.9\n' > "$tmp/bad.yaml"
out=$(run versions "TALCONFIG=$tmp/bad.yaml")
expect_eq "talconfig 1.37.9: fails" "1" "${out%%|*}"
expect_contains "talconfig 1.37.9: names the file and value" "$tmp/bad.yaml: kubernetesVersion '1.37.9' is not vX.Y.Z" "$out"
expect_eq "talconfig 1.37.9: no docker call" "" "$(calls docker)"
printf 'clusterName: x\n' > "$tmp/none.yaml"
out=$(run versions "TALCONFIG=$tmp/none.yaml")
expect_eq "no kubernetesVersion: fails" "1" "${out%%|*}"
expect_contains "no kubernetesVersion: names the file" "$tmp/none.yaml: no kubernetesVersion" "$out"
out=$(run versions PREPROD_TALOS_IMAGE=)
expect_eq "no PREPROD_TALOS_IMAGE: fails" "1" "${out%%|*}"
expect_contains "no PREPROD_TALOS_IMAGE: says so" "PREPROD_TALOS_IMAGE is not set" "$out"
expect_eq "no PREPROD_TALOS_IMAGE: no docker call" "" "$(calls docker)"
# The kubelet image: 3 attempts.
out=$(run versions FAKE_MANIFEST_FAILS=1)
expect_eq "kubelet image once missing: passes" "0" "${out%%|*}"
expect_eq "kubelet image once missing: two attempts" "2" "$(calls docker | wc -l | tr -d ' ')"
out=$(run versions FAKE_MANIFEST_FAILS=all)
expect_eq "kubelet image missing: fails" "1" "${out%%|*}"
expect_eq "kubelet image missing: three attempts" "3" "$(calls docker | wc -l | tr -d ' ')"
expect_contains "kubelet image missing: names the image" \
  "ghcr.io/siderolabs/kubelet:$talconfig does not exist (not published yet, or ghcr.io unreachable)" "$out"
expect_eq "kubelet image missing: no output" "" "$(cat "$tmp/output")"

# boot: comments, blank lines, a directory and a file pass the list check; a
# missing path or one outside deploy/ fails, naming the line, before any apply.
for c in "deploy/apps/portal/missing.yaml|does not exist" "README.md|is not under deploy/" \
    "deploy/../README.md|is not under deploy/" "deploy/|is not under deploy/"; do
  p=${c%|*} why=${c#*|}
  printf '# a comment\n\n  # indented\ndeploy/platform/o11y-compare/loadgen\ndeploy/apps/portal/service-portal.yaml\n%s\n' "$p" > "$tmp/list"
  out=$(run boot "WORKLOADS=$tmp/list")
  expect_eq "list line '$p': fails" "1" "${out%%|*}"
  expect_contains "list line '$p': names the line" "talos-preprod: $tmp/list:6: $p $why" "$out"
  expect_eq "list line '$p': nothing applied" "" "$(calls kubectl)"
done
expect_eq "the repository's list is valid" "" \
  "$(cd "$REPO_ROOT" && grep -vE '^[[:space:]]*(#|$)' ci/kind-workloads.txt | while IFS= read -r p; do [ -e "$p" ] || echo "$p"; done)"

# check: the versions the cluster runs.
ok_nodes='preprod-controlplane-1 v1.37.4\npreprod-worker-1 v1.37.4\n'
check() { run check KUBERNETES=v1.37.4 "FAKE_NODES=${1:-$ok_nodes}" "FAKE_API=${2:-v1.37.4}" \
  "FAKE_TALOS_2=${3:-v1.15.0}" "FAKE_TALOS_3=${4:-v1.15.0}"; }
out=$(check)
expect_eq "all versions right: passes" "0" "${out%%|*}"
expect_contains "all versions right: prints them" \
  "versions: talos v1.15.0 on 2 nodes, kubelet v1.37.4 on 2 nodes, apiserver v1.37.4" "$out"
expect_contains "asks each node" "-n 10.5.0.3 version" "$(calls talosctl)"
out=$(check 'preprod-controlplane-1 v1.37.4\npreprod-worker-1 v1.37.3\n')
expect_eq "a kubelet on another patch: fails" "1" "${out%%|*}"
expect_contains "a kubelet on another patch: seen and expected" \
  "::error::talos-preprod: the kubelet of preprod-worker-1 is v1.37.3, expected v1.37.4" "$out"
out=$(check "" v1.38.0)
expect_eq "the API server on another version: fails" "1" "${out%%|*}"
expect_contains "the API server on another version: seen and expected" \
  "::error::talos-preprod: the API server is v1.38.0, expected v1.37.4" "$out"
out=$(check "" "" "" v1.14.5)
expect_eq "a node's Talos on another tag: fails" "1" "${out%%|*}"
expect_contains "a node's Talos on another tag: seen and expected" \
  "::error::talos-preprod: Talos on 10.5.0.3 is v1.14.5, expected v1.15.0" "$out"
out=$(check 'preprod-controlplane-1 v1.37.4\n')
expect_eq "one node: fails" "1" "${out%%|*}"
expect_contains "one node: says so" "::error::talos-preprod: the node count is 1, expected 2" "$out"
finish
