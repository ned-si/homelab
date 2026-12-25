#!/bin/bash
# talos-validate.sh -- the `talos` CI check. Offline: no cluster, no Image
# Factory request, no real secrets.
#
#   1. throwaway secrets (talosctl gen secrets), then scripts/talos-genconfig.sh
#      with isolation off and on
#   2. schematicID is the hash of .schematic in talconfig.yaml, and a
#      one-character change of the schematic breaks the binding
#   3. talosctl validate --mode metal on every generated machine config
#   4. invariants the configs must keep:
#        - one config per node: 3 control planes, 1 worker
#        - the installer image carries schematicID and talosVersion
#        - the kubelet image, and the four component images on the control
#          planes, carry kubernetesVersion
#        - secretbox key key1 alone on the control planes, none on the worker
#        - HostnameConfig and the LinkConfig address of each node
#        - VIP 192.168.1.11 on the control planes only
#        - kube-proxy disabled, no Flannel, SecurityProfileConfig present
#        - Talos API access from system-upgrade (tuppr) on the control planes
#        - the tailscale extension service as talos-<node> with tag:talos,
#          that name in certSANs, the tailnet hosts, kubelet and etcd on the LAN
#        - none of the documents of Talos's own layout, no ${
#        - talosconfig: context homelab, the control planes as endpoints, no
#          default nodes
#        - talos/nodes/ holds one file per node; no key, token or image line
#          in talos/base/ or talos/nodes/
#        - WORKLOAD_ISOLATION=true switches workload isolation on
#   5. versions: TALOS_K8S_RANGES ends at talosVersion's minor; a Kubernetes
#      minor above the range and a Talos minor without one are refused; a
#      patch bump of either changes only image lines
#   6. tuppr's target versions equal talosVersion and kubernetesVersion
#   7. talos/clusterconfig/ and plaintext talsecret files are git-ignored
#
# Needs talosctl and yq on PATH. Generated files stay in a temp dir that is
# deleted on exit; they are never printed (they hold the throwaway keys).
# Errors name the file and a count, never a line of a config.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
# shellcheck source=scripts/lib/talos.sh disable=SC1091
. scripts/lib/talos.sh

VIP=192.168.1.11
config=talos/talconfig.yaml

fail=0
bad() { echo "::error::talos-validate: $*" >&2; fail=1; }
ok() { echo "ok  $*"; }

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# Print the YAML document of kind $1 in file $2.
doc_of() {
  awk -v kind="$1" '
    /^---[[:space:]]*$/ { if (hit) printf "%s", buf; buf = ""; hit = 0; next }
    { buf = buf $0 "\n" }
    $0 == "kind: " kind { hit = 1 }
    END { if (hit) printf "%s", buf }
  ' "$2"
}

# render <out dir> [<talos dir>] [VAR=value]...: the generator with the
# throwaway bundle, its stdout dropped.
render() {
  local out=$1 dir=${2:-$ROOT/talos}
  shift 2 || shift
  env TALOS_DIR="$dir" TALOS_SECRET_FILE="$tmp/talsecret.yaml" TALOS_OUT_DIR="$out" "$@" \
    scripts/talos-genconfig.sh >/dev/null
}

# copy_tree <dir>: the generator's inputs, to edit without touching talos/.
copy_tree() {
  mkdir -p "$1"
  cp -R talos/talconfig.yaml talos/base talos/nodes talos/patches "$1/"
}

# set_key <file> <key> <value>: one top-level scalar line, the rest as is.
set_key() {
  sed "s|^$2: .*|$2: $3|" "$1" > "$1.new" && mv "$1.new" "$1"
}

talosctl gen secrets -o "$tmp/talsecret.yaml" >/dev/null

TALOS_SECRET_FILE="$tmp/talsecret.yaml" TALOS_OUT_DIR="$tmp/default" \
  scripts/talos-genconfig.sh
render "$tmp/isolated" "" WORKLOAD_ISOLATION=true
if render "$tmp/bad" "" WORKLOAD_ISOLATION=yes 2>/dev/null; then
  bad "WORKLOAD_ISOLATION=yes was accepted"
else
  ok "WORKLOAD_ISOLATION rejects values other than true|false"
fi

talos_version=$(talos_get "$config" .talosVersion)
k8s_version=$(talos_get "$config" .kubernetesVersion)
schematic_id=$(talos_get "$config" .schematicID)
nodes=$(talos_nodes "$config")
installer=$(talos_installer_image "$schematic_id" "$talos_version")

# The nodes run schematicID's image and the generator never hashes, so the
# recorded ID must be the Factory's ID of .schematic (docs/talos.md, "Image").
schematic_hash() {
  yq -I4 '.schematic | ... comments="" | ... anchor=""' "$1" | sha256sum | cut -d' ' -f1
}
if [ "$(schematic_hash "$config")" = "$schematic_id" ]; then
  ok "schematicID is the hash of .schematic"
else
  bad "$config: schematicID is not the hash of .schematic (see docs/talos.md, \"Image\")"
fi
sed 's/^    name: turingrk1$/    name: turingrk2/' "$config" > "$tmp/schematic-changed.yaml"
if cmp -s "$config" "$tmp/schematic-changed.yaml"; then
  bad "schematic binding negative: no .schematic.overlay.name turingrk1 line to change"
elif [ "$(schematic_hash "$tmp/schematic-changed.yaml")" = "$schematic_id" ]; then
  bad "schematic binding negative: a changed schematic still matches schematicID"
else
  ok "schematic binding negative: a one-character change breaks it"
fi

# kind_count <kind> <file>
kind_count() { grep -c "^kind: $1\$" "$2" || true; }

cps=0
workers=0
for f in "$tmp"/default/*.yaml "$tmp"/isolated/*.yaml; do
  name=${f#"$tmp"/}
  if talosctl validate --mode metal --config "$f" > "$tmp/validate.log" 2>&1; then
    ok "talosctl validate --mode metal $name"
  else
    bad "talosctl validate --mode metal $name: $(talos_redact < "$tmp/validate.log" | tail -n 5)"
  fi
  host=${f##*/}
  host=${host%.yaml}
  host=${host#homelab-}
  ip=$(printf '%s\n' "$nodes" | awk -v h="$host" '$1 == h { print $2 }')
  [ -n "$ip" ] || { bad "$name: no node $host in $config"; continue; }

  grep -qE "^ +image: $installer\$" "$f" || bad "$name: install image is not $installer"
  [ "$(yq 'select(document_index == 0) | .machine.kubelet.image' "$f")" = "ghcr.io/siderolabs/kubelet:$k8s_version" ] \
    || bad "$name: kubelet image is not ghcr.io/siderolabs/kubelet:$k8s_version"
  [ "$(yq ea 'select(.kind == "HostnameConfig") | .hostname' "$f")" = "$host" ] \
    || bad "$name: HostnameConfig hostname is not $host"
  grep -qx "$ip/24" <<< "$(yq ea 'select(.kind == "LinkConfig") | .addresses[].address' "$f")" \
    || bad "$name: no LinkConfig address $ip/24"
  # Documents of the layout `talosctl gen config` writes: the base must not
  # drift towards it (docs/talos.md, "Why it is like this").
  for k in KubeletConfig UnattendedInstallConfig VolumeConfig KubeClusterConfig DiscoveryIdentityConfig; do
    n=$(kind_count "$k" "$f")
    [ "$n" -eq 0 ] || bad "$name: $n $k document(s)"
  done
  # shellcheck disable=SC2016 # a literal ${
  n=$(grep -c '\${' "$f" || true)
  [ "$n" -eq 0 ] || bad "$name: $n line(s) with \${"
  # Talos 1.14 deploys Flannel only when a KubeFlannelCNIConfig document exists.
  if grep -q -e '^kind: KubeFlannelCNIConfig$' -e 'name: flannel$' "$f"; then
    bad "$name: Flannel is configured; Cilium is the CNI"
  fi
  doc_of SysctlConfig "$f" | grep -qE '^ +kernel\.panic_on_oops: "1"$' || bad "$name: kernel.panic_on_oops is not 1"
  case "$f" in
    "$tmp"/isolated/*) want=true ;;
    *) want=false ;;
  esac
  doc_of SecurityProfileConfig "$f" | grep -q "^workloadIsolation: $want\$" \
    || bad "$name: SecurityProfileConfig workloadIsolation is not $want"

  # The Secrets in etcd are encrypted under key1: another name or a second
  # key makes them unreadable or ambiguous.
  enc=$(kind_count KubeEtcdEncryptionConfig "$f")
  if grep -qE '^ +type: controlplane$' "$f"; then
    if [ "$enc" -ne 1 ]; then
      bad "$name: $enc KubeEtcdEncryptionConfig document(s), expected 1"
    else
      providers=$(yq ea 'select(.kind == "KubeEtcdEncryptionConfig") | [.config.resources[].providers[] | keys | .[]] | join(" ")' "$f")
      keys=$(yq ea 'select(.kind == "KubeEtcdEncryptionConfig") | [.config.resources[].providers[].secretbox.keys[].name] | join(" ")' "$f")
      [ "$providers" = secretbox ] && [ "$keys" = key1 ] \
        || bad "$name: KubeEtcdEncryptionConfig is not one secretbox provider with the one key key1"
    fi
    for c in KubeAPIServerConfig:kube-apiserver KubeControllerManagerConfig:kube-controller-manager \
      KubeSchedulerConfig:kube-scheduler KubeProxyConfig:kube-proxy; do
      [ "$(yq ea "select(.kind == \"${c%%:*}\") | .image" "$f")" = "registry.k8s.io/${c##*:}:$k8s_version" ] \
        || bad "$name: ${c%%:*} image is not registry.k8s.io/${c##*:}:$k8s_version"
    done
  elif [ "$enc" -ne 0 ]; then
    bad "$name: $enc KubeEtcdEncryptionConfig document(s) on a worker"
  fi

  [ "${f#"$tmp"/default/}" != "$f" ] || continue
  # Tailnet: talos-<node> with tag:talos, that name in apid's certificate,
  # every tailnet name in /etc/hosts, the kubelet on the LAN.
  short=${host#homelab-}
  ts_name="talos-$short.tail32a1fc.ts.net"
  ts=$(doc_of ExtensionServiceConfig "$f")
  printf '%s\n' "$ts" | grep -q '^name: tailscale$' || bad "$name: no ExtensionServiceConfig tailscale"
  printf '%s\n' "$ts" | grep -qE "^ +- TS_HOSTNAME=talos-$short\$" || bad "$name: TS_HOSTNAME is not talos-$short"
  printf '%s\n' "$ts" | grep -qE '^ +- TS_EXTRA_ARGS=--advertise-tags=tag:talos$' || bad "$name: not advertised as tag:talos"
  printf '%s\n' "$ts" | grep -qE '^ +- TS_AUTHKEY=placeholder\?ephemeral=false&preauthorized=true$' \
    || bad "$name: TS_AUTHKEY is not the substituted, non-ephemeral, pre-authorized key"
  grep -qE "^ +- $ts_name\$" "$f" || bad "$name: $ts_name not in certSANs"
  [ "$(grep -c '^kind: StaticHostConfig$' "$f")" -eq 4 ] || bad "$name: expected 4 StaticHostConfig documents"
  grep -qE '^ +- 192\.168\.1\.0/24$' "$f" || bad "$name: kubelet nodeIP.validSubnets is not the LAN"
  if grep -qE '^ +type: controlplane$' "$f"; then
    cps=$((cps + 1))
    doc_of Layer2VIPConfig "$f" | grep -q "^name: $VIP\$" || bad "$name: no Layer2VIPConfig for $VIP"
    doc_of KubeProxyConfig "$f" | grep -q '^enabled: false$' || bad "$name: kube-proxy is not disabled"
    for k in KubeControllerManagerConfig KubeSchedulerConfig; do
      doc_of "$k" "$f" | grep -qE '^ +bind-address: 0\.0\.0\.0$' || bad "$name: $k does not bind metrics on 0.0.0.0"
    done
    grep -qE '^ +listen-metrics-urls: http://0\.0\.0\.0:2381$' "$f" || bad "$name: etcd metrics not on 0.0.0.0:2381"
    grep -qE '^ +advertisedSubnets:$' "$f" || bad "$name: etcd advertisedSubnets not set"
    # tuppr (platform/tuppr) upgrades the nodes from this namespace.
    doc_of KubeTalosAPIAccessConfig "$f" | grep -qE '^ +- system-upgrade$' \
      || bad "$name: KubeTalosAPIAccessConfig does not allow system-upgrade"
    # iscsi-autorecover (platform/iscsi-autorecover) lists mounts with os:reader.
    doc_of KubeTalosAPIAccessConfig "$f" | grep -qE '^ +- os:reader$' \
      || bad "$name: KubeTalosAPIAccessConfig does not allow os:reader"
  elif grep -qE '^ +type: worker$' "$f"; then
    workers=$((workers + 1))
    if grep -q '^kind: Layer2VIPConfig$' "$f"; then bad "$name: worker carries the API VIP"; fi
  else
    bad "$name: neither controlplane nor worker"
  fi
done
[ "$cps" -eq 3 ] && [ "$workers" -eq 1 ] || bad "expected 3 control planes and 1 worker, got $cps and $workers"
ok "invariants checked ($cps control planes, $workers worker)"

# No default nodes: a command without -n must not reach every node.
tc="$tmp/default/talosconfig"
want_endpoints=$(printf '%s\n' "$nodes" | awk '$3 == "true" { printf "%s%s", sep, $2; sep = " " }')
[ "$(yq '.context' "$tc")" = homelab ] || bad "talosconfig: context is not homelab"
[ "$(yq '.contexts.homelab.endpoints | join(" ")' "$tc")" = "$want_endpoints" ] \
  || bad "talosconfig: endpoints are not the control planes in file order"
[ "$(yq '.contexts.homelab.nodes | tag' "$tc")" = '!!null' ] || bad "talosconfig: .contexts.homelab.nodes is not null"
ok "talosconfig: context homelab, endpoints $want_endpoints, no default nodes"

want_files=$(printf '%s\n' "$nodes" | awk '{ print $1 ".yaml" }' | LC_ALL=C sort)
[ "$(for f in talos/nodes/*; do echo "${f##*/}"; done | LC_ALL=C sort)" = "$want_files" ] \
  || bad "talos/nodes/ does not hold exactly one file per node of $config"
# Edited by hand: no key, token or image may land there.
for f in talos/base/*.yaml talos/nodes/*.yaml; do
  for p in 'BEGIN' '[A-Za-z0-9+/=]{40,}' '[a-z0-9]{6}\.[a-z0-9]{16}' 'image:'; do
    n=$(grep -cE "$p" "$f" || true)
    [ "$n" -eq 0 ] || bad "$f: $n line(s) match $p"
  done
done
ok "talos/nodes/ has one file per node; talos/base/ and talos/nodes/ hold no key, token or image line"

# The range table ends at talosVersion's minor, so a Talos minor bump stays
# red until its PR adds the entry (docs/talos.md, "Layout").
tmaj=$(talos_minor "$talos_version")
tmin=${tmaj#*.}
tmaj=${tmaj%.*}
next_talos="$tmaj.$((tmin + 1))"
range=$(talos_k8s_range "$talos_version")
kmin=${range% *}
kmax=${range#* }
if talos_check_range_table "$talos_version" "$TALOS_K8S_RANGES"; then
  ok "range table: highest Talos minor is $tmaj.$tmin"
else
  bad "range table: highest Talos minor is not $tmaj.$tmin"
fi
if talos_check_range_table "$talos_version" "$TALOS_K8S_RANGES $next_talos:$kmin-$kmax" 2>/dev/null; then
  bad "range table negative: an entry for Talos $next_talos was accepted"
else
  ok "range table negative: an entry for Talos $next_talos is refused"
fi

# refuse <what> <key> <value> <expected message>: the generator fails on a
# copy with that version and says why.
refuse() {
  local d="$tmp/refuse-$2"
  copy_tree "$d"
  set_key "$d/talconfig.yaml" "$2" "$3"
  if render "$d/out" "$d" 2> "$d/err"; then
    bad "refusal $1: $2 $3 was accepted"
  elif grep -qF "$4" "$d/err"; then
    ok "refusal $1: $2 $3 fails with \"$4\""
  else
    bad "refusal $1: $2 $3 failed without \"$4\""
  fi
}
kmaxmaj=${kmax%.*}
kmaxmin=${kmax#*.}
refuse "Kubernetes above the range" kubernetesVersion "v$kmaxmaj.$((kmaxmin + 1)).0" "is outside $kmin-$kmax"
refuse "Talos minor without a range" talosVersion "v$next_talos.0" "no Kubernetes range for Talos $next_talos"

# bump <what> <key> <new version> <line pattern> <pairs on a control plane>
#   <pairs on a worker>: a patch bump changes only those image lines, each
#   new one ending with the new version.
bump() {
  local d="$tmp/bump-$2" f b n_old n_new n_bad n_ver want
  copy_tree "$d"
  set_key "$d/talconfig.yaml" "$2" "$3"
  if ! render "$d/out" "$d"; then
    bad "bump $1: $2 $3 did not render"
    return
  fi
  for f in "$tmp"/default/*.yaml; do
    b="$d/out/${f##*/}"
    diff "$f" "$b" | grep '^[<>]' > "$d/lines" || true
    n_old=$(grep -c '^<' "$d/lines" || true)
    n_new=$(grep -c '^>' "$d/lines" || true)
    n_bad=$(grep -cvE "$4" "$d/lines" || true)
    n_ver=$( { grep '^>' "$d/lines" || true; } | grep -cv ":${3//./\\.}\$" || true)
    if grep -qE '^ +type: controlplane$' "$f"; then want=$5; else want=$6; fi
    if [ "$n_old" -eq "$want" ] && [ "$n_new" -eq "$want" ] && [ "$n_bad" -eq 0 ] && [ "$n_ver" -eq 0 ]; then
      ok "bump $1 ($3): ${f##*/} changes $want image line pair(s)"
    else
      bad "bump $1 ($3): ${f##*/} has $n_old old and $n_new new line(s), expected $want each; $n_bad outside the image lines, $n_ver new line(s) without $3"
    fi
  done
}
tpatch=${talos_version##*.}
kpatch=${k8s_version##*.}
bump Talos talosVersion "${talos_version%.*}.$((tpatch + 1))" \
  "^[<>] *image: factory\\.talos\\.dev/metal-installer/$schematic_id:" 1 1
bump Kubernetes kubernetesVersion "${k8s_version%.*}.$((kpatch + 1))" \
  '^[<>] *image: (ghcr\.io/siderolabs/kubelet|registry\.k8s\.io/kube-(apiserver|controller-manager|scheduler|proxy)):' 5 1

# tuppr rolls out the versions in its upgrade resources: they must be the ones
# in talconfig.yaml, which the machine configs are generated with.
tuppr_talos=$(sed -n 's/^    version:[[:space:]]*//p' platform/tuppr/upgrades/talos-upgrade.yaml)
tuppr_k8s=$(sed -n 's/^    version:[[:space:]]*//p' platform/tuppr/upgrades/kubernetes-upgrade.yaml)
[ "$tuppr_talos" = "$talos_version" ] \
  || bad "platform/tuppr/upgrades/talos-upgrade.yaml version '$tuppr_talos' is not talosVersion '$talos_version'"
[ "$tuppr_k8s" = "$k8s_version" ] \
  || bad "platform/tuppr/upgrades/kubernetes-upgrade.yaml version '$tuppr_k8s' is not kubernetesVersion '$k8s_version'"
ok "tuppr versions equal talconfig.yaml ($talos_version, $k8s_version)"

# Generated configs and plaintext secrets must never be committable.
for p in talos/clusterconfig/homelab-homelab-cp-1.yaml talos/clusterconfig/talosconfig \
  talos/talsecret.yaml talos/talosconfig; do
  git check-ignore -q "$p" || bad "$p is not git-ignored"
done
git check-ignore -q talos/talsecret.sops.yaml && bad "talos/talsecret.sops.yaml must stay committable"
ok "git-ignore rules"

exit "$fail"
