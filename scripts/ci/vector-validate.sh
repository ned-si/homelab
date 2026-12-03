#!/bin/bash
# vector-validate.sh [--canary-audit] [repo-root] -- compile a Vector config
# the way its DaemonSet loads it.
#
# Default mode, the agent (platform/vector). The Vector chart is an upstream
# Helm chart (not rendered into deploy/) and passes customConfig through Helm
# `tpl`, so the config is checked here:
#   1. `helm template` the chart of clusters/homelab/platform/vector.yaml at
#      its targetRevision (fetched by chart_fetch.py into $CHART_CACHE), with
#      the Application's release name, namespace and valueFiles;
#   2. take `vector.yaml` from the rendered ConfigMap;
#   3. `vector validate --no-environment` with the image the DaemonSet runs:
#      image.repository:image.tag@image.sha from the values, digest-pinned and
#      tracked by Renovate, so a chart or image bump is validated with its own
#      binary.
# --canary-audit, the canary audit tailer (platform/canary-tokens/audit):
#   its vector.yaml is a plain file (rendered into a ConfigMap by kustomize),
#   checked with `vector validate --no-environment` and `vector test` (the
#   unit tests in the file), in the image its DaemonSet runs, which must be
#   the agent's image (same tag and digest, one Renovate group).
# Errors exit 1; warnings are printed only.
#
# VECTOR_BIN=<path> runs a local vector binary instead of the image (no Docker
# daemon); its version must equal the image tag's.
# Requires helm, python3, yq v4, and docker unless VECTOR_BIN is set.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
mode=agent
if [ "${1:-}" = --canary-audit ]; then
  mode=canary-audit
  shift
fi
root=${1:-.}
cd "$root"
app=clusters/homelab/platform/vector.yaml
canary_config=platform/canary-tokens/audit/vector.yaml
canary_ds=platform/canary-tokens/audit/daemonset.yaml

die() { echo "vector-validate: $*" >&2; exit 1; }

[ -f "$app" ] || die "$app not found"
sel='.spec.sources[] | select(.chart == "vector")'
chart_repo=$(yq "$sel | .repoURL" "$app")
chart_version=$(yq "$sel | .targetRevision" "$app")
release=$(yq "$sel | .helm.releaseName // \"vector\"" "$app")
namespace=$(yq '.spec.destination.namespace' "$app")
value_files=$(yq "$sel | .helm.valueFiles[]" "$app")

[[ "$chart_repo" =~ ^https://[A-Za-z0-9./_-]+$ ]] || die "chart repoURL not understood: $chart_repo"
[[ "$chart_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "chart targetRevision not a version: $chart_version"
[[ "$release" =~ ^[a-z0-9-]+$ ]] || die "releaseName not understood: $release"
[[ "$namespace" =~ ^[a-z0-9-]+$ ]] || die "destination namespace not understood: $namespace"
[ -n "$value_files" ] || die "$app lists no valueFiles"

values_args=()
values=""
for vf in $value_files; do
  f=${vf#\$values/}
  [ -f "$f" ] || die "value file $vf not found"
  values_args+=(-f "$f")
  values=$f
done

# The image the chart deploys: the last value file that sets it.
image_repo="" image_tag="" image_sha=""
for vf in $value_files; do
  f=${vf#\$values/}
  r=$(yq '.image.repository // ""' "$f"); [ -z "$r" ] || image_repo=$r
  t=$(yq '.image.tag // ""' "$f"); [ -z "$t" ] || image_tag=$t
  s=$(yq '.image.sha // ""' "$f"); [ -z "$s" ] || image_sha=$s
done
[[ "$image_repo" =~ ^[a-z0-9./_-]+$ ]] || die "image.repository not set or not understood in $values"
[[ "$image_tag" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9._-]+)?$ ]] || die "image.tag not a version in $values: $image_tag"
[[ "$image_sha" =~ ^sha256:[0-9a-f]{64}$ ]] || die "image.sha not a sha256 digest in $values"
version=${image_tag%%-*}

work=$(mktemp -d "${TMPDIR:-/tmp}/vector-validate.XXXXXX")
trap 'rm -rf "$work"' EXIT
chmod 0755 "$work"

# run_vector <args...>: vector $version, the local VECTOR_BIN or the image,
# with $work mounted at /cfg.
run_vector() {
  if [ -n "${VECTOR_BIN:-}" ]; then
    local got
    got=$("$VECTOR_BIN" --version | awk '{print $2}')
    [ "$got" = "$version" ] || die "VECTOR_BIN is vector $got, the image is $version"
    VECTOR_SELF_NODE_NAME=ci "$VECTOR_BIN" "${@//\/cfg\//$work/}"
  else
    local ref="$image_repo:$image_tag@$image_sha" pulled=0 wait
    for wait in 5 15 45 0; do
      if docker pull -q "$ref" > /dev/null; then pulled=1; break; fi
      sleep "$wait"
    done
    [ "$pulled" = 1 ] || die "docker pull $ref failed"
    docker run --rm --network none -e VECTOR_SELF_NODE_NAME=ci -v "$work:/cfg:ro" "$ref" "$@"
  fi
}

if [ "$mode" = canary-audit ]; then
  [ -f "$canary_config" ] || die "$canary_config not found"
  [ -f "$canary_ds" ] || die "$canary_ds not found"
  want="$image_repo:$image_tag@$image_sha"
  got=$(yq 'select(.kind == "DaemonSet") | .spec.template.spec.containers[0].image' "$canary_ds")
  [ "$got" = "$want" ] || die "$canary_ds runs $got, not the agent's image $want"
  echo "vector-validate: canary-audit, image $image_tag"
  cp "$canary_config" "$work/vector.yaml"
  chmod 0644 "$work/vector.yaml"
  run_vector validate --no-environment /cfg/vector.yaml || die "vector $version rejects the canary-audit config"
  run_vector test /cfg/vector.yaml || die "the canary-audit unit tests fail on vector $version"
  echo "vector-validate: canary-audit config valid and tested for vector $version"
  exit 0
fi

echo "vector-validate: chart vector $chart_version, image $image_tag"
# The archive from $CHART_CACHE (restored in CI) or fetched with retries.
archive=$(CHART_CACHE=${CHART_CACHE:-$work/charts} python3 "$here/chart_fetch.py" "$chart_repo" vector "$chart_version") \
  || die "chart fetch failed"
helm template "$release" "$archive" \
  --namespace "$namespace" "${values_args[@]}" > "$work/render.yaml" \
  || die "helm template failed"

cm='[select(.kind == "ConfigMap" and .data["vector.yaml"] != null)]'
n=$(yq ea "$cm | length" "$work/render.yaml")
[ "$n" = 1 ] || die "expected one ConfigMap with data.vector.yaml in the render, found $n"
yq ea "$cm | .[0].data[\"vector.yaml\"]" "$work/render.yaml" > "$work/vector.yaml"
chmod 0644 "$work/vector.yaml"

run_vector validate --no-environment /cfg/vector.yaml || die "vector $version rejects the config"
echo "vector-validate: config valid for vector $version"
