#!/usr/bin/env bash
# talos-run.sh -- the talosctl commands behind `task talos:apply`, `upgrade`
# and `upgrade-k8s`, and the disk image URL behind `task talos:image-url`
# (docs/talos.md).
#
#   talos-run.sh <apply|upgrade|upgrade-k8s|image-url> [<node>]
#
# <node> is a hostname or ipAddress from talconfig.yaml; empty means every
# node in file order (upgrade-k8s: the first control plane). Each command is
# printed, then run; the first failure stops the run with talosctl's exit
# code, so the nodes after it are not touched. image-url prints only the URL:
# `URL=$(task talos:image-url)` must hold nothing else.
#
# Environment:
#   TALOS_DIR  the tree to read (default talos/); commands run from it
#
# Needs yq, and talosctl except for image-url. Bash 3.2 compatible.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TALOS_PROG=talos-run
# shellcheck source=scripts/lib/talos.sh disable=SC1091
. "$ROOT/scripts/lib/talos.sh"

die() { talos_err "$*"; exit 1; }

usage="usage: talos-run.sh <apply|upgrade|upgrade-k8s|image-url> [<node>]"
[ "$#" -ge 1 ] && [ "$#" -le 2 ] || die "$usage"
action=$1
node=${2:-}
case $action in
  apply | upgrade | upgrade-k8s) ;;
  image-url) [ -z "$node" ] || die "image-url takes no node" ;;
  *) die "$usage" ;;
esac

TALOS_DIR="${TALOS_DIR:-$ROOT/talos}"
cd "$TALOS_DIR" || die "cannot enter $TALOS_DIR"
config=talconfig.yaml
[ -f "$config" ] || die "no $TALOS_DIR/$config"

command -v yq >/dev/null 2>&1 || die "yq not found on PATH"
talos_version=$(talos_get "$config" .talosVersion) || exit 1
talos_check_format talosVersion "$talos_version" || exit 1
schematic_id=$(talos_get "$config" .schematicID) || exit 1
[[ $schematic_id =~ ^[0-9a-f]{64}$ ]] || die "$config: schematicID must match ^[0-9a-f]{64}\$"

if [ "$action" = image-url ]; then
  talos_image_url "$schematic_id" "$talos_version"
  exit 0
fi

command -v talosctl >/dev/null 2>&1 || die "talosctl not found on PATH"
nodes=$(talos_nodes "$config") || exit 1
cluster_name=$(talos_base_value base/controlplane.yaml .cluster.clusterName) || exit 1
[[ $cluster_name =~ ^[a-z0-9-]+$ ]] || die "base/controlplane.yaml: cluster.clusterName must match ^[a-z0-9-]+\$"
if [ "$action" = upgrade-k8s ]; then
  k8s_version=$(talos_get "$config" .kubernetesVersion) || exit 1
  talos_check_format kubernetesVersion "$k8s_version" || exit 1
fi

# The selected nodes, as "<hostname> <ipAddress>" lines.
targets=""
while read -r host ip cp; do
  if [ -n "$node" ]; then
    [ "$node" = "$host" ] || [ "$node" = "$ip" ] || continue
  elif [ "$action" = upgrade-k8s ] && [ "$cp" != true ]; then
    continue
  fi
  if [ "$action" = upgrade-k8s ] && [ "$cp" != true ]; then
    die "node with hostname $host is not a controlplane node"
  fi
  targets="$targets$host $ip
"
  # upgrade-k8s goes through one control plane for the whole cluster.
  if [ "$action" = upgrade-k8s ]; then break; fi
done <<EOF
$nodes
EOF
[ -n "$targets" ] || die "unknown node '$node': not a hostname or ipAddress in $TALOS_DIR/$config"

talosconfig=./clusterconfig/talosconfig
[ -f "$talosconfig" ] || die "no $TALOS_DIR/clusterconfig/talosconfig: run task talos:genconfig"
while read -r host _; do
  [ -n "$host" ] || continue
  [ -f "./clusterconfig/$cluster_name-$host.yaml" ] \
    || die "no $TALOS_DIR/clusterconfig/$cluster_name-$host.yaml: run task talos:genconfig"
done <<EOF
$targets
EOF

while read -r host ip; do
  [ -n "$host" ] || continue
  case $action in
    apply)
      cmd=(talosctl apply-config "--talosconfig=$talosconfig" "--nodes=$ip"
        "--file=./clusterconfig/$cluster_name-$host.yaml") ;;
    upgrade)
      # No drain, as tuppr: docs/talos.md "Commands".
      cmd=(talosctl upgrade "--talosconfig=$talosconfig" "--nodes=$ip"
        "--image=$(talos_installer_image "$schematic_id" "$talos_version")" --drain=false) ;;
    upgrade-k8s)
      cmd=(talosctl upgrade-k8s "--talosconfig=$talosconfig" "--to=$k8s_version" "--nodes=$ip") ;;
  esac
  printf '%s\n' "${cmd[*]}"
  rc=0
  "${cmd[@]}" < /dev/null || rc=$?
  if [ "$rc" -ne 0 ]; then
    talos_err "talosctl $action failed on $host (exit $rc); the nodes after it were not run"
    exit "$rc"
  fi
done <<EOF
$targets
EOF
