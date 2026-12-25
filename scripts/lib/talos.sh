# shellcheck shell=bash
# ---------------------------------------------------------------------------
# Shared functions of the Talos machine-config generator (docs/talos.md):
# reads of talos/talconfig.yaml and talos/base/, the Kubernetes range check,
# the secrets and versions patches, and the Image Factory references.
#
# Sourced, never run: no shebang and not executable; the `shell=bash`
# directive must stay the first line. Bash 3.2 compatible. Needs yq
# (mikefarah v4). Errors go to stderr prefixed "$TALOS_PROG:"; they name the
# file or the field, never a value.
# ---------------------------------------------------------------------------

# Kubernetes minors each Talos minor supports (the support matrix). A new
# Talos minor's entry lands in the PR that bumps talosVersion (docs/talos.md).
TALOS_K8S_RANGES="1.14:1.33-1.37 1.15:1.33-1.38"

TALOS_PROG=${TALOS_PROG:-talos}

talos_err() { echo "$TALOS_PROG: $*" >&2; }

# talos_get <file> <yq expression>: the scalar, or fail naming the key.
talos_get() {
  local v
  v=$(yq -e "$2" "$1" 2>/dev/null) || { talos_err "$1: $2 is missing or null"; return 1; }
  printf '%s\n' "$v"
}

# talos_check_format <name> <value>: vX.Y.Z, no pre-release.
talos_check_format() {
  local re='^v[0-9]+\.[0-9]+\.[0-9]+$'
  [[ $2 =~ $re ]] && return 0
  talos_err "$1 must match ^v[0-9]+\\.[0-9]+\\.[0-9]+\$"
  return 1
}

# talos_minor <vX.Y.Z> -> X.Y
talos_minor() {
  local v=${1#v}
  printf '%s\n' "${v%.*}"
}

# _talos_cmp_minor <a> <b>: -1, 0 or 1 for X.Y minors, as integers.
_talos_cmp_minor() {
  local am=${1%%.*} an=${1#*.} bm=${2%%.*} bn=${2#*.}
  if [ "$am" -ne "$bm" ]; then
    if [ "$am" -lt "$bm" ]; then echo -1; else echo 1; fi
  elif [ "$an" -ne "$bn" ]; then
    if [ "$an" -lt "$bn" ]; then echo -1; else echo 1; fi
  else
    echo 0
  fi
}

# talos_check_ranges <table>: space-separated <talos>:<min>-<max> entries,
# Talos minors unique, min not above max.
talos_check_ranges() {
  local e seen=" " t re='^[0-9]+\.[0-9]+:[0-9]+\.[0-9]+-[0-9]+\.[0-9]+$'
  [ -n "$1" ] || { talos_err "TALOS_K8S_RANGES is empty"; return 1; }
  for e in $1; do
    if ! [[ $e =~ $re ]]; then
      talos_err "TALOS_K8S_RANGES entry '$e' is not <major>.<minor>:<major>.<minor>-<major>.<minor>"
      return 1
    fi
    t=${e%%:*}
    case $seen in *" $t "*) talos_err "TALOS_K8S_RANGES has Talos $t twice"; return 1 ;; esac
    seen="$seen$t "
    e=${e#*:}
    if [ "$(_talos_cmp_minor "${e%-*}" "${e#*-}")" = 1 ]; then
      talos_err "TALOS_K8S_RANGES entry for Talos $t has its minimum above its maximum"
      return 1
    fi
  done
}

# talos_k8s_range <talosVersion> [<table>] -> "<min> <max>" for its minor.
talos_k8s_range() {
  local table=${2-$TALOS_K8S_RANGES} minor e r
  talos_check_ranges "$table" || return 1
  minor=$(talos_minor "$1")
  for e in $table; do
    if [ "${e%%:*}" = "$minor" ]; then
      r=${e#*:}
      printf '%s %s\n' "${r%-*}" "${r#*-}"
      return 0
    fi
  done
  talos_err "no Kubernetes range for Talos $minor: add it to TALOS_K8S_RANGES in scripts/lib/talos.sh, in the PR that bumps talosVersion, from https://docs.siderolabs.com/talos/v$minor/getting-started/support-matrix"
  return 1
}

# talos_check_versions <talosVersion> <kubernetesVersion> [<table>]
talos_check_versions() {
  local range min max tm km
  talos_check_format talosVersion "$1" || return 1
  talos_check_format kubernetesVersion "$2" || return 1
  range=$(talos_k8s_range "$1" ${3+"$3"}) || return 1
  min=${range% *}
  max=${range#* }
  tm=$(talos_minor "$1")
  km=$(talos_minor "$2")
  if [ "$(_talos_cmp_minor "$km" "$min")" = -1 ] || [ "$(_talos_cmp_minor "$km" "$max")" = 1 ]; then
    talos_err "Kubernetes $km is outside $min-$max for Talos $tm (see https://docs.siderolabs.com/talos/v$tm/getting-started/support-matrix)"
    return 1
  fi
}

# talos_check_range_table <talosVersion> <table>: the table's highest Talos
# minor is talosVersion's. An entry above it would let a Talos minor bump
# pass CI before a person has checked its range.
talos_check_range_table() {
  local top="" e t minor
  talos_check_ranges "$2" || return 1
  minor=$(talos_minor "$1")
  for e in $2; do
    t=${e%%:*}
    if [ -z "$top" ] || [ "$(_talos_cmp_minor "$t" "$top")" = 1 ]; then top=$t; fi
  done
  [ "$top" = "$minor" ] && return 0
  talos_err "the highest Talos minor in TALOS_K8S_RANGES is $top, talosVersion's is $minor: a minor's entry lands in the PR that bumps talosVersion"
  return 1
}

# talos_nodes <talconfig> -> "<hostname> <ipAddress> <true|false>" per node,
# in file order, validated.
talos_nodes() {
  local f=$1 tags lines h ip cp hosts=" " ips=" " cps=0 n=0 o
  local hre='^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$' ipre='^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$'
  tags=$(yq '.nodes | tag' "$f") || return 1
  [ "$tags" = '!!seq' ] || { talos_err "$f: nodes must be a list"; return 1; }
  tags=$(yq '.nodes[] | (.hostname | tag) + " " + (.ipAddress | tag) + " " + (.controlPlane | tag)' "$f") || return 1
  [ -n "$tags" ] || { talos_err "$f: nodes is empty"; return 1; }
  while read -r h ip cp; do
    n=$((n + 1))
    [ "$h $ip $cp" = '!!str !!str !!bool' ] \
      || { talos_err "$f: node $n needs hostname, ipAddress (strings) and controlPlane (true or false)"; return 1; }
  done <<EOF
$tags
EOF
  lines=$(yq '.nodes[] | .hostname + " " + .ipAddress + " " + (.controlPlane | tostring)' "$f") || return 1
  n=0
  while read -r h ip cp; do
    n=$((n + 1))
    [[ $h =~ $hre ]] || { talos_err "$f: node $n hostname is not a DNS label"; return 1; }
    [[ $ip =~ $ipre ]] || { talos_err "$f: $h ipAddress is not a dotted IPv4 address"; return 1; }
    for o in ${ip//./ }; do
      [ "$o" -le 255 ] || { talos_err "$f: $h ipAddress is not a dotted IPv4 address"; return 1; }
    done
    case $hosts in *" $h "*) talos_err "$f: hostname $h is listed twice"; return 1 ;; esac
    case $ips in *" $ip "*) talos_err "$f: ipAddress $ip is listed twice"; return 1 ;; esac
    hosts="$hosts$h "
    ips="$ips$ip "
    if [ "$cp" = true ]; then cps=$((cps + 1)); fi
  done <<EOF
$lines
EOF
  [ "$cps" -gt 0 ] || { talos_err "$f: no node has controlPlane: true"; return 1; }
  printf '%s\n' "$lines"
}

# talos_patch_list <talconfig> <yq path of the list> <talos dir> -> one
# path per entry, relative to the talos dir, validated.
talos_patch_list() {
  local f=$1 key=$2 dir=$3 tag e p re='^"?@\./patches/[a-z0-9/_-]+\.yaml"?$'
  tag=$(yq "$key | tag" "$f") || return 1
  case $tag in
    '!!null') return 0 ;;
    '!!seq') ;;
    *) talos_err "$f: $key must be a list"; return 1 ;;
  esac
  while IFS= read -r e; do
    [ -n "$e" ] || continue
    [[ $e =~ $re ]] \
      || { talos_err "$f: $key entry '$e' is not \"@./patches/<name>.yaml\""; return 1; }
    p=${e#\"}
    p=${p%\"}
    p=${p#@./}
    [ -f "$dir/$p" ] || { talos_err "$f: $key entry '$e' does not exist"; return 1; }
    printf '%s\n' "$p"
  done <<EOF
$(yq "$key | .[]" "$f")
EOF
}

# talos_base_value <base file> <yq path in the v1alpha1 document>
talos_base_value() {
  talos_get "$1" "select(document_index == 0) | $2"
}

talos_installer_image() { # <schematicID> <talosVersion>
  printf 'factory.talos.dev/metal-installer/%s:%s\n' "$1" "$2"
}

talos_image_url() { # <schematicID> <talosVersion>
  printf 'https://factory.talos.dev/image/%s/%s/metal-arm64.raw.xz\n' "$1" "$2"
}

# talos_decrypt <sealed> <out>: the age identity lookup, then sops -d.
# Runs on the left of `||` in its callers, where errexit is off, so each
# step returns explicitly.
talos_decrypt() {
  # SC1091: pre-commit passes only the staged files, so the library may not be an input.
  # shellcheck source=scripts/lib/sops-age.sh disable=SC1091
  . "$(dirname "${BASH_SOURCE[0]}")/sops-age.sh"
  sops_age_env || return 1
  sops -d --input-type yaml --output-type yaml "$1" > "$2" || return 1
}

# _talos_bundle_field <var> <bundle> <field>: the validated value into <var>.
# Values stay in shell variables: they never reach an argument list.
_talos_bundle_field() {
  local v tre='^[a-z0-9]{6}\.[a-z0-9]{16}$' bre='^[A-Za-z0-9+/=_-]+$'
  v=$(yq -e ".$3" "$2" 2>/dev/null) || { talos_err "bundle field $3 is missing or null"; return 1; }
  case $3 in
    trustdinfo.token | secrets.bootstraptoken)
      [[ $v =~ $tre ]] \
        || { talos_err "bundle field $3 does not match ^[a-z0-9]{6}\\.[a-z0-9]{16}\$"; return 1; } ;;
    *)
      # ^[A-Za-z0-9+/=_-]{16,8192}$, with the length outside the regex:
      # macOS and musl allow at most 255 repetitions in a bound.
      [[ $v =~ $bre ]] && [ "${#v}" -ge 16 ] && [ "${#v}" -le 8192 ] \
        || { talos_err "bundle field $3 does not match ^[A-Za-z0-9+/=_-]{16,8192}\$"; return 1; } ;;
  esac
  printf -v "$1" '%s' "$v"
}

TALOS_BUNDLE_FIELDS="trustdinfo.token certs.os.crt certs.os.key cluster.id cluster.secret
secrets.bootstraptoken certs.k8s.crt certs.k8s.key certs.k8saggregator.crt certs.k8saggregator.key
certs.k8sserviceaccount.key certs.etcd.crt certs.etcd.key secrets.secretboxencryptionsecret"

# talos_secrets_patches <bundle> <controlplane out> <worker out>
talos_secrets_patches() {
  local b=$1 f k extra known=" "
  local tt osc osk cid csec bt kc kk ac ak sak ec ek sb
  _talos_bundle_field tt "$b" trustdinfo.token || return 1
  _talos_bundle_field osc "$b" certs.os.crt || return 1
  _talos_bundle_field osk "$b" certs.os.key || return 1
  _talos_bundle_field cid "$b" cluster.id || return 1
  _talos_bundle_field csec "$b" cluster.secret || return 1
  _talos_bundle_field bt "$b" secrets.bootstraptoken || return 1
  _talos_bundle_field kc "$b" certs.k8s.crt || return 1
  _talos_bundle_field kk "$b" certs.k8s.key || return 1
  _talos_bundle_field ac "$b" certs.k8saggregator.crt || return 1
  _talos_bundle_field ak "$b" certs.k8saggregator.key || return 1
  _talos_bundle_field sak "$b" certs.k8sserviceaccount.key || return 1
  _talos_bundle_field ec "$b" certs.etcd.crt || return 1
  _talos_bundle_field ek "$b" certs.etcd.key || return 1
  _talos_bundle_field sb "$b" secrets.secretboxencryptionsecret || return 1

  # A later talosctl may add bundle fields; they are not needed here.
  for k in $TALOS_BUNDLE_FIELDS; do known="$known$k "; done
  extra=$(yq '.. | select(tag != "!!map" and tag != "!!seq") | path | join(".")' "$b") || return 1
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    case $known in *" $f "*) ;; *) talos_err "ignoring bundle field $f" ;; esac
  done <<EOF
$extra
EOF

  printf 'machine:\n  token: "%s"\n  ca:\n    crt: "%s"\ncluster:\n  id: "%s"\n  secret: "%s"\n  token: "%s"\n  ca:\n    crt: "%s"\n' \
    "$tt" "$osc" "$cid" "$csec" "$bt" "$kc" > "$3" || return 1
  {
    printf 'machine:\n  token: "%s"\n  ca:\n    crt: "%s"\n    key: "%s"\n' "$tt" "$osc" "$osk"
    printf 'cluster:\n  id: "%s"\n  secret: "%s"\n  token: "%s"\n  ca:\n    crt: "%s"\n    key: "%s"\n' \
      "$cid" "$csec" "$bt" "$kc" "$kk"
    printf '  aggregatorCA:\n    crt: "%s"\n    key: "%s"\n  serviceAccount:\n    key: "%s"\n' "$ac" "$ak" "$sak"
    printf '  etcd:\n    ca:\n      crt: "%s"\n      key: "%s"\n' "$ec" "$ek"
    # key1: the Secrets in etcd are encrypted under this name, and a rename
    # makes them unreadable.
    printf -- '---\napiVersion: v1alpha1\nkind: KubeEtcdEncryptionConfig\nconfig:\n  resources:\n    - providers:\n        - secretbox:\n            keys:\n              - name: key1\n                secret: "%s"\n      resources:\n        - secrets\n' "$sb"
  } > "$2" || return 1
}

# talos_versions_patches <talosVersion> <kubernetesVersion> <schematicID>
#   <controlplane out> <worker out>
talos_versions_patches() {
  local c
  printf 'machine:\n  kubelet:\n    image: ghcr.io/siderolabs/kubelet:%s\n  install:\n    image: %s\n' \
    "$2" "$(talos_installer_image "$3" "$1")" > "$5" || return 1
  {
    cat "$5"
    for c in KubeAPIServerConfig:kube-apiserver KubeControllerManagerConfig:kube-controller-manager \
      KubeSchedulerConfig:kube-scheduler KubeProxyConfig:kube-proxy; do
      printf -- '---\napiVersion: v1alpha1\nkind: %s\nimage: registry.k8s.io/%s:%s\n' "${c%%:*}" "${c##*:}" "$2"
    done
  } > "$4" || return 1
}

# talos_subst_tskey <in> <out> <key>: ${TS_OAUTH_SECRET} replaced with the
# key by plain text matching, so no character of the key is special.
talos_subst_tskey() {
  # shellcheck disable=SC2016 # the awk program's literal ${TS_OAUTH_SECRET}
  K=$3 awk '
    {
      out = ""; s = $0
      while ((i = index(s, "${TS_OAUTH_SECRET}")) > 0) {
        out = out substr(s, 1, i - 1) ENVIRON["K"]
        s = substr(s, i + 18)
      }
      print out s
    }
  ' "$1" > "$2"
}

# talos_redact: stdin to stdout with anything that may be a value replaced.
talos_redact() {
  sed -E 's|[A-Za-z0-9+/=]{32,}|<redacted>|g; s|[a-z0-9]{6}\.[a-z0-9]{16}|<redacted>|g; s|tskey-[A-Za-z0-9-]+|<redacted>|g'
}
