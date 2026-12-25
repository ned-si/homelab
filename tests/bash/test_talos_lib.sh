#!/bin/bash
# scripts/lib/talos.sh: the bundle to secrets patch, the Kubernetes range
# table, the Tailscale substitution, the node and patch lists, talos_decrypt;
# and scripts/talos-genconfig.sh when sops fails. Runs on the runner's yq (no
# talosctl). Every key and token here is fake and built at runtime.
set -euo pipefail
# shellcheck source=tests/bash/lib.sh
. "$(dirname "$0")/lib.sh"
# shellcheck source=scripts/lib/talos.sh
. "$REPO_ROOT/scripts/lib/talos.sh"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# The library is written for mikefarah yq v4; the Python yq wrapper or v3
# reads the expressions differently.
yqv=$(yq --version 2>&1 || true)
expect_contains "yq is mikefarah's" "mikefarah" "$yqv"
expect_contains "yq is v4" "version v4." "$yqv"

# run <command>... -> "rc|stdout and stderr"
run() {
  local rc=0 out
  out=$("$@" 2>&1) || rc=$?
  printf '%s|%s' "$rc" "$out"
}

# --- The bundle -------------------------------------------------------------
fv() { printf 'fake%s0000000000000000' "$(printf '%s' "$1" | tr -d .)"; }
tok() { printf 'tok%03d.%016d' "$1" "$1"; }
make_bundle() {
  {
    printf 'cluster:\n  id: %s\n  secret: %s\n' "$(fv cluster.id)" "$(fv cluster.secret)"
    printf 'secrets:\n  bootstraptoken: %s\n  secretboxencryptionsecret: %s\n' "$(tok 1)" "$(fv secrets.secretboxencryptionsecret)"
    printf 'trustdinfo:\n  token: %s\n' "$(tok 2)"
    printf 'certs:\n'
    printf '  etcd:\n    crt: %s\n    key: %s\n' "$(fv certs.etcd.crt)" "$(fv certs.etcd.key)"
    printf '  k8s:\n    crt: %s\n    key: %s\n' "$(fv certs.k8s.crt)" "$(fv certs.k8s.key)"
    printf '  k8saggregator:\n    crt: %s\n    key: %s\n' "$(fv certs.k8saggregator.crt)" "$(fv certs.k8saggregator.key)"
    printf '  k8sserviceaccount:\n    key: %s\n' "$(fv certs.k8sserviceaccount.key)"
    printf '  os:\n    crt: %s\n    key: %s\n' "$(fv certs.os.crt)" "$(fv certs.os.key)"
  } > "$1"
}

make_bundle "$tmp/bundle.yaml"
out=$(run talos_secrets_patches "$tmp/bundle.yaml" "$tmp/cp.yaml" "$tmp/w.yaml")
expect_eq "bundle: accepted" "0" "${out%%|*}"
expect_eq "bundle: nothing on stderr" "" "${out#*|}"
v1() { yq "select(document_index == 0) | $1" "$2"; }
expect_eq "cp: machine.token" "$(tok 2)" "$(v1 .machine.token "$tmp/cp.yaml")"
expect_eq "cp: cluster.token" "$(tok 1)" "$(v1 .cluster.token "$tmp/cp.yaml")"
for m in certs.os.crt=.machine.ca.crt certs.os.key=.machine.ca.key cluster.id=.cluster.id \
  cluster.secret=.cluster.secret certs.k8s.crt=.cluster.ca.crt certs.k8s.key=.cluster.ca.key \
  certs.k8saggregator.crt=.cluster.aggregatorCA.crt certs.k8saggregator.key=.cluster.aggregatorCA.key \
  certs.k8sserviceaccount.key=.cluster.serviceAccount.key certs.etcd.crt=.cluster.etcd.ca.crt \
  certs.etcd.key=.cluster.etcd.ca.key; do
  expect_eq "cp: ${m#*=} from ${m%%=*}" "$(fv "${m%%=*}")" "$(v1 "${m#*=}" "$tmp/cp.yaml")"
done
enc='select(.kind == "KubeEtcdEncryptionConfig") | .config.resources[0]'
expect_eq "cp: one secretbox key" "1" "$(yq "$enc | .providers[0].secretbox.keys | length" "$tmp/cp.yaml")"
expect_eq "cp: the secretbox key is key1" "key1" "$(yq "$enc | .providers[0].secretbox.keys[0].name" "$tmp/cp.yaml")"
expect_eq "cp: the secretbox secret" "$(fv secrets.secretboxencryptionsecret)" \
  "$(yq "$enc | .providers[0].secretbox.keys[0].secret" "$tmp/cp.yaml")"
expect_eq "cp: it encrypts secrets" "secrets" "$(yq "$enc | .resources[0]" "$tmp/cp.yaml")"
expect_eq "worker: one document" "0" "$(grep -c '^---' "$tmp/w.yaml" || true)"
expect_eq "worker: machine.token" "$(tok 2)" "$(yq .machine.token "$tmp/w.yaml")"
expect_eq "worker: cluster.ca.crt" "$(fv certs.k8s.crt)" "$(yq .cluster.ca.crt "$tmp/w.yaml")"
expect_eq "worker: no machine CA key" "null" "$(yq .machine.ca.key "$tmp/w.yaml")"
expect_eq "worker: no cluster CA key" "null" "$(yq .cluster.ca.key "$tmp/w.yaml")"
expect_eq "worker: no etcd CA" "null" "$(yq .cluster.etcd "$tmp/w.yaml")"

# bundle_case <name> <yq edit> <expected stderr> [rc]: the value must not
# leak into the message.
bundle_case() {
  local o
  make_bundle "$tmp/b.yaml"
  yq -i "$2" "$tmp/b.yaml"
  o=$(run talos_secrets_patches "$tmp/b.yaml" "$tmp/cp2.yaml" "$tmp/w2.yaml")
  expect_eq "$1: exit" "${4:-1}" "${o%%|*}"
  expect_contains "$1: names the field" "$3" "$o"
  case $o in *SECRETVALUE*) bad "$1: the value is in the message" ;; *) ok "$1: the value is not in the message" ;; esac
}
bundle_case "a value with a space" '.cluster.secret = "SECRETVALUE with a space 0000"' \
  "bundle field cluster.secret does not match"
bundle_case "a short value" '.certs.os.crt = "SECRETVALUE"' "bundle field certs.os.crt does not match"
bundle_case "an uppercase token" '.trustdinfo.token = "SECRETVALUE.0000000000000000"' \
  "bundle field trustdinfo.token does not match"
bundle_case "a missing field" 'del(.certs.etcd.key)' "bundle field certs.etcd.key is missing or null"
bundle_case "a null field" '.secrets.secretboxencryptionsecret = null' \
  "bundle field secrets.secretboxencryptionsecret is missing or null"
bundle_case "an extra field" '.certs.extra.key = "SECRETVALUE0000000000"' "ignoring bundle field certs.extra.key" 0

# --- The range table --------------------------------------------------------
out=$(run talos_check_versions v1.14.9 v1.33.0)
expect_eq "1.14 with 1.33: accepted" "0" "${out%%|*}"
out=$(run talos_check_versions v1.14.9 v1.37.4)
expect_eq "1.14 with 1.37: accepted" "0" "${out%%|*}"
for k in v1.32.9 v1.38.0; do
  out=$(run talos_check_versions v1.14.9 "$k")
  expect_eq "1.14 with $k: refused" "1" "${out%%|*}"
  expect_contains "1.14 with $k: names the range" "is outside 1.33-1.37 for Talos 1.14" "$out"
  expect_contains "1.14 with $k: names the matrix" \
    "https://docs.siderolabs.com/talos/v1.14/getting-started/support-matrix" "$out"
done
out=$(run talos_check_versions v1.15.0 v1.38.0)
expect_eq "1.15 with 1.38: accepted" "0" "${out%%|*}"
out=$(run talos_check_versions v1.15.0 v1.39.0)
expect_eq "1.15 with v1.39.0: refused" "1" "${out%%|*}"
expect_contains "1.15 with v1.39.0: names the range" "is outside 1.33-1.38 for Talos 1.15" "$out"
out=$(run talos_check_versions v1.99.0 v1.37.4)
expect_eq "Talos 1.99: refused" "1" "${out%%|*}"
expect_contains "Talos 1.99: no range" "no Kubernetes range for Talos 1.99: add it to TALOS_K8S_RANGES" "$out"
for bad_v in "v1.14 v1.37.4" "1.14.9 v1.37.4" "v1.14.9 v1.37.4-rc.0"; do
  # shellcheck disable=SC2086 # two arguments
  out=$(run talos_check_versions $bad_v)
  expect_eq "version format '$bad_v': refused" "1" "${out%%|*}"
  expect_contains "version format '$bad_v': says so" "must match" "$out"
done
out=$(run talos_k8s_range v1.15.0 "1.14:1.33-1.37 1.15:1.33-1.38")
expect_eq "two entries: the second" "0|1.33 1.38" "$out"
out=$(run talos_k8s_range v1.14.0 "1.14:1.9-1.10")
expect_eq "minors compare as integers" "0|1.9 1.10" "$out"
for t in "" "1.14:1.33" "1.14" "1.14:1.37-1.33" "1.14:1.33-1.37 1.14:1.33-1.36" "1.14:1.33-1.37,1.15:1.33-1.38"; do
  out=$(run talos_k8s_range v1.14.9 "$t")
  expect_eq "malformed table '$t': refused" "1" "${out%%|*}"
  expect_contains "malformed table '$t': names it" "TALOS_K8S_RANGES" "$out"
done
out=$(run talos_check_range_table v1.15.0 "$TALOS_K8S_RANGES")
expect_eq "range table: top is talosVersion's minor" "0" "${out%%|*}"
out=$(run talos_check_range_table v1.15.0 "$TALOS_K8S_RANGES 1.16:1.33-1.39")
expect_eq "range table: an entry above talosVersion is refused" "1" "${out%%|*}"
expect_contains "range table: says why" "the highest Talos minor in TALOS_K8S_RANGES is 1.16" "$out"
out=$(run talos_check_range_table v1.14.9 "1.13:1.30-1.34")
expect_eq "range table: no entry for talosVersion is refused" "1" "${out%%|*}"

# --- Tailscale substitution -------------------------------------------------
# shellcheck disable=SC2016 # the literal placeholder
printf '  - TS_AUTHKEY=${TS_OAUTH_SECRET}?ephemeral=false&preauthorized=true\nx ${TS_OAUTH_SECRET} ${TS_OAUTH_SECRET}\n' > "$tmp/node.yaml"
talos_subst_tskey "$tmp/node.yaml" "$tmp/node.out" 'k&e/y?\1'
expect_eq "substitution: & / ? and \\ stay as they are" \
  '  - TS_AUTHKEY=k&e/y?\1?ephemeral=false&preauthorized=true' "$(sed -n 1p "$tmp/node.out")"
expect_eq "substitution: every occurrence" 'x k&e/y?\1 k&e/y?\1' "$(sed -n 2p "$tmp/node.out")"

# --- Node and patch lists ---------------------------------------------------
cfg=$REPO_ROOT/talos/talconfig.yaml
out=$(run talos_nodes "$cfg")
expect_eq "nodes: accepted" "0" "${out%%|*}"
expect_eq "nodes: four" "4" "$(printf '%s\n' "${out#*|}" | grep -c .)"
expect_eq "nodes: first" "homelab-cp-1 192.168.1.247 true" "$(printf '%s\n' "${out#*|}" | sed -n 1p)"
expect_eq "nodes: last" "homelab-w-1 192.168.1.240 false" "$(printf '%s\n' "${out#*|}" | sed -n 4p)"
node_case() { # <name> <yq edit> <expected message>
  local o
  yq "$2" "$cfg" > "$tmp/t.yaml"
  o=$(run talos_nodes "$tmp/t.yaml")
  expect_eq "nodes, $1: refused" "1" "${o%%|*}"
  expect_contains "nodes, $1: says why" "$3" "$o"
}
node_case "duplicate hostname" '.nodes[1].hostname = "homelab-cp-1"' "hostname homelab-cp-1 is listed twice"
node_case "duplicate address" '.nodes[3].ipAddress = "192.168.1.247"' "ipAddress 192.168.1.247 is listed twice"
node_case "octet above 255" '.nodes[0].ipAddress = "192.168.1.256"' "is not a dotted IPv4 address"
node_case "not an address" '.nodes[0].ipAddress = "cp-1.lan"' "is not a dotted IPv4 address"
node_case "hostname not a label" '.nodes[0].hostname = "Homelab_cp"' "hostname is not a DNS label"
node_case "controlPlane a string" '.nodes[0].controlPlane = "yes"' "controlPlane (true or false)"
node_case "no address" 'del(.nodes[2].ipAddress)' "node 3 needs hostname, ipAddress"
node_case "no control plane" '.nodes[].controlPlane = false' "no node has controlPlane: true"
node_case "empty list" '.nodes = []' "nodes is empty"
node_case "not a list" '.nodes = "x"' "nodes must be a list"

out=$(run talos_patch_list "$cfg" .patches "$REPO_ROOT/talos")
expect_eq "patches: accepted" "0" "${out%%|*}"
expect_eq "patches: first entry" "patches/sysctls.yaml" "$(printf '%s\n' "${out#*|}" | sed -n 1p)"
expect_eq "patches: every entry" "$(yq '.patches | length' "$cfg")" "$(printf '%s\n' "${out#*|}" | grep -c .)"
out=$(run talos_patch_list "$cfg" .controlPlane.patches "$REPO_ROOT/talos")
expect_eq "controlPlane.patches: in order" "patches/kube-proxy.yaml patches/controlplane-metrics.yaml patches/etcd-subnet.yaml patches/talos-api-access.yaml" \
  "$(printf '%s\n' "${out#*|}" | tr '\n' ' ' | sed 's/ $//')"
out=$(run talos_patch_list "$cfg" .worker.patches "$REPO_ROOT/talos")
expect_eq "absent list: nothing" "0|" "$out"
for e in '@./patches/../talsecret.sops.yaml' '@./other/x.yaml' '/etc/passwd' '@./patches/nope.yaml'; do
  yq ".patches[0] = \"$e\"" "$cfg" > "$tmp/t.yaml"
  out=$(run talos_patch_list "$tmp/t.yaml" .patches "$REPO_ROOT/talos")
  expect_eq "patch entry '$e': refused" "1" "${out%%|*}"
  expect_contains "patch entry '$e': named" "'$e'" "$out"
done

# --- talos_decrypt ----------------------------------------------------------
fake=$tmp/fakebin
fpath="$fake:$PATH"
mkdir -p "$fake"
# sops: fails unless SOPS_AGE_KEY_FILE names the identity in $HOME/.config.
cat > "$fake/sops" <<'EOF'
#!/bin/bash
[ -n "${SOPS_AGE_KEY_FILE:-}" ] && [ "$SOPS_AGE_KEY_FILE" = "$HOME/.config/sops/age/keys.txt" ] \
  && grep -q "^AGE-SECRET-""KEY-" "$SOPS_AGE_KEY_FILE" || { echo "fake sops: no identity" >&2; exit 1; }
[ -z "${FAKE_SOPS_FAIL:-}" ] || { echo "fake sops: MAC mismatch" >&2; exit 1; }
echo "decrypted: true"
EOF
cat > "$fake/talosctl" <<'EOF'
#!/bin/bash
exit 0
EOF
chmod +x "$fake/sops" "$fake/talosctl"
mkdir -p "$tmp/home/.config/sops/age"
printf '%s%s\n' "AGE-SECRET-""KEY-" "1FAKEIDENTITY" > "$tmp/home/.config/sops/age/keys.txt"
printf 'cluster:\n  id: ENC[x]\nsops:\n  version: 3.13.3\n' > "$tmp/sealed.yaml"
decrypt() {
  (
    # shellcheck disable=SC2030 # PATH is the subshell's
    export HOME=$tmp/home PATH=$fpath
    unset SOPS_AGE_KEY SOPS_AGE_KEY_FILE XDG_CONFIG_HOME
    talos_decrypt "$tmp/sealed.yaml" "$tmp/plain.yaml"
  )
}
out=$(run decrypt)
expect_eq "decrypt: finds ~/.config/sops/age/keys.txt" "0" "${out%%|*}"
expect_eq "decrypt: writes the plaintext" "decrypted: true" "$(cat "$tmp/plain.yaml")"
rm -f "$tmp/home/.config/sops/age/keys.txt"
out=$(run decrypt)
expect_eq "decrypt: no identity fails" "1" "${out%%|*}"
expect_contains "decrypt: says where it looked" "No age identity found" "$out"

# --- scripts/talos-genconfig.sh with a failing sops --------------------------
printf '%s%s\n' "AGE-SECRET-""KEY-" "1FAKEIDENTITY" > "$tmp/home/.config/sops/age/keys.txt"
mkdir -p "$tmp/talos"
cp -R "$REPO_ROOT/talos/talconfig.yaml" "$REPO_ROOT/talos/base" "$REPO_ROOT/talos/nodes" \
  "$REPO_ROOT/talos/patches" "$tmp/talos/"
cp "$tmp/sealed.yaml" "$tmp/talos/talsecret.sops.yaml"
out=$(run env HOME="$tmp/home" PATH="$fpath" FAKE_SOPS_FAIL=1 TALOS_DIR="$tmp/talos" \
  TALOS_OUT_DIR="$tmp/out" SOPS_AGE_KEY= SOPS_AGE_KEY_FILE= XDG_CONFIG_HOME= \
  /bin/bash "$REPO_ROOT/scripts/talos-genconfig.sh")
expect_eq "render, sops fails: exit 1" "1" "${out%%|*}"
expect_contains "render, sops fails: cannot decrypt" "talos-genconfig: cannot decrypt $tmp/talos/talsecret.sops.yaml" "$out"
expect_eq "render, sops fails: no output directory" "no" "$([ -e "$tmp/out" ] && echo yes || echo no)"

finish
