#!/usr/bin/env bash
# talos-genconfig.sh -- write the Talos machine configs (one per node, plus
# talosconfig) from talos/base/, patched by talosctl (docs/talos.md). Output
# is git-ignored.
#
# Each node's config is talos/base/<role>.yaml with these patches, in order:
# the secrets (from the bundle), the versions (talosVersion,
# kubernetesVersion, schematicID), talos/nodes/<hostname>.yaml, the
# `patches` and, on control planes, `controlPlane.patches` of
# talos/talconfig.yaml, then talos/patches/talosctl/*.yaml and, on control
# planes, talos/patches/talosctl/controlplane/*.yaml. The order fixes the
# bytes of the render.
#
# Environment:
#   TALOS_DIR           the tree to render (default talos/)
#   TALOS_SECRET_FILE   secrets bundle (default $TALOS_DIR/talsecret.sops.yaml);
#                       sealed when it has a `sops:` line, plaintext otherwise
#   TALOS_OUT_DIR       output directory (default $TALOS_DIR/clusterconfig)
#   WORKLOAD_ISOLATION  true|false, overrides SecurityProfileConfig
#                       workloadIsolation (default: the value in the patch file)
#
# Needs talosctl and yq on PATH, and sops with a sealed bundle. Bash 3.2 and
# GNU, BSD or busybox tools.
set -euo pipefail
umask 077
export LC_ALL=C

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TALOS_PROG=talos-genconfig
# shellcheck source=scripts/lib/talos.sh disable=SC1091
. "$ROOT/scripts/lib/talos.sh"

die() { talos_err "$*"; exit 1; }

TALOS_DIR="${TALOS_DIR:-$ROOT/talos}"
secret="${TALOS_SECRET_FILE:-$TALOS_DIR/talsecret.sops.yaml}"
out="${TALOS_OUT_DIR:-$TALOS_DIR/clusterconfig}"
config="$TALOS_DIR/talconfig.yaml"

# 1. Tools and inputs.
for t in talosctl yq; do
  command -v "$t" >/dev/null 2>&1 || die "$t not found on PATH"
done
[ -f "$secret" ] || die "no secrets file $secret (create it once: see docs/talos.md)"
sealed=false
if grep -q '^sops:' "$secret"; then
  sealed=true
  command -v sops >/dev/null 2>&1 || die "sops not found on PATH"
fi
case "${WORKLOAD_ISOLATION:-}" in
  "" | true | false) ;;
  *) die "WORKLOAD_ISOLATION must be true or false, got '${WORKLOAD_ISOLATION}'" ;;
esac

# 2. talconfig.yaml and the base, validated.
[ -f "$config" ] || die "no $config"
talos_version=$(talos_get "$config" .talosVersion) || exit 1
k8s_version=$(talos_get "$config" .kubernetesVersion) || exit 1
talos_check_versions "$talos_version" "$k8s_version" || exit 1
schematic_id=$(talos_get "$config" .schematicID) || exit 1
[[ $schematic_id =~ ^[0-9a-f]{64}$ ]] || die "$config: schematicID must match ^[0-9a-f]{64}\$"
nodes=$(talos_nodes "$config") || exit 1
all_patches=$(talos_patch_list "$config" .patches "$TALOS_DIR") || exit 1
cp_patches=$(talos_patch_list "$config" .controlPlane.patches "$TALOS_DIR") || exit 1
for r in controlplane worker; do
  [ -r "$TALOS_DIR/base/$r.yaml" ] || die "no $TALOS_DIR/base/$r.yaml"
done
cluster_name=$(talos_base_value "$TALOS_DIR/base/controlplane.yaml" .cluster.clusterName) || exit 1
[[ $cluster_name =~ ^[a-z0-9-]+$ ]] || die "base/controlplane.yaml: cluster.clusterName must match ^[a-z0-9-]+\$"
endpoint=$(talos_base_value "$TALOS_DIR/base/controlplane.yaml" .cluster.controlPlane.endpoint) || exit 1
[[ $endpoint =~ ^https://[0-9.]+:[0-9]+$ ]] \
  || die "base/controlplane.yaml: cluster.controlPlane.endpoint must match ^https://[0-9.]+:[0-9]+\$"
while read -r host _ _; do
  [ -f "$TALOS_DIR/nodes/$host.yaml" ] || die "no node patch $TALOS_DIR/nodes/$host.yaml"
done <<EOF
$nodes
EOF

# 3.
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/out"

# 4. The bundle and the Tailscale key. A plaintext bundle (CI, the drift
# check) gets a placeholder key: platform/talos-drift/check.sh copies the
# node's live key in.
if [ "$sealed" = true ]; then
  talos_decrypt "$secret" "$work/bundle.yaml" || die "cannot decrypt $secret"
  bundle="$work/bundle.yaml"
  ts_key=$(sops -d --extract '["TS_OAUTH_SECRET"]' "$TALOS_DIR/talenv.sops.yaml") \
    || die "cannot decrypt $TALOS_DIR/talenv.sops.yaml"
  [[ $ts_key =~ ^[A-Za-z0-9_-]+$ ]] || die "TS_OAUTH_SECRET in $TALOS_DIR/talenv.sops.yaml must match ^[A-Za-z0-9_-]+\$"
else
  bundle="$secret"
  ts_key=placeholder
fi

# 5.
talos_secrets_patches "$bundle" "$work/secrets-controlplane.yaml" "$work/secrets-worker.yaml" || exit 1
talos_versions_patches "$talos_version" "$k8s_version" "$schematic_id" \
  "$work/versions-controlplane.yaml" "$work/versions-worker.yaml" || exit 1

# 6. The patches applied after the talconfig.yaml lists.
late=()
for p in "$TALOS_DIR"/patches/talosctl/*.yaml; do
  [ -f "$p" ] || continue
  if [ -n "${WORKLOAD_ISOLATION:-}" ] && grep -q '^kind: SecurityProfileConfig$' "$p"; then
    sed "s/^workloadIsolation: .*/workloadIsolation: ${WORKLOAD_ISOLATION}/" "$p" > "$work/$(basename "$p")"
    p="$work/$(basename "$p")"
  fi
  late+=(--patch "@$p")
done
late_cp=()
for p in "$TALOS_DIR"/patches/talosctl/controlplane/*.yaml; do
  [ -f "$p" ] && late_cp+=(--patch "@$p")
done

# talosctl <what> <host> <args>...: stderr only on failure, redacted, since
# a decode error can quote a value.
run_talosctl() {
  local what=$1 host=$2
  shift 2
  if ! talosctl "$@" < /dev/null > "$work/talosctl.out" 2> "$work/talosctl.err"; then
    talos_err "talosctl $what failed for $host"
    talos_redact < "$work/talosctl.err" >&2
    exit 1
  fi
}

# 7.
n=0
cps=()
while read -r host ip cp; do
  if [ "$cp" = true ]; then role=controlplane; cps+=("$ip"); else role=worker; fi
  talos_subst_tskey "$TALOS_DIR/nodes/$host.yaml" "$work/node.yaml" "$ts_key" \
    || die "cannot substitute TS_OAUTH_SECRET in $TALOS_DIR/nodes/$host.yaml"
  # shellcheck disable=SC2016 # a literal ${
  if grep -q '\${' "$work/node.yaml"; then die "$TALOS_DIR/nodes/$host.yaml: \${ left after the substitution"; fi
  args=(--patch "@$work/secrets-$role.yaml" --patch "@$work/versions-$role.yaml" --patch "@$work/node.yaml")
  while IFS= read -r p; do
    [ -n "$p" ] && args+=(--patch "@$TALOS_DIR/$p")
  done <<EOF
$all_patches
EOF
  if [ "$role" = controlplane ]; then
    while IFS= read -r p; do
      [ -n "$p" ] && args+=(--patch "@$TALOS_DIR/$p")
    done <<EOF
$cp_patches
EOF
  fi
  args+=(${late[@]+"${late[@]}"})
  if [ "$role" = controlplane ]; then args+=(${late_cp[@]+"${late_cp[@]}"}); fi
  run_talosctl "machineconfig patch" "$host" machineconfig patch "$TALOS_DIR/base/$role.yaml" "${args[@]}" \
    -o "$work/out/$cluster_name-$host.yaml"
  n=$((n + 1))
done <<EOF
$nodes
EOF

# 8. No `config node`: a default node list would turn a command without -n
# into one for every node.
run_talosctl "gen config" talosconfig gen config "$cluster_name" "$endpoint" --with-secrets "$bundle" \
  --output-types talosconfig -o "$work/out/talosconfig"
run_talosctl "config endpoint" talosconfig --talosconfig "$work/out/talosconfig" config endpoint "${cps[@]}"

# 9. The output directory changes only once every file has rendered.
mkdir -p "$out" 2>/dev/null || die "cannot create $out"
for f in "$work"/out/*; do
  mv -f "$f" "$out/" || die "cannot write $out"
done

# 10.
echo "talos-genconfig: $n machine config(s) in $out"
