#!/bin/bash
# talos-preprod.sh <stage> -- pre-production checks on a throwaway Talos
# cluster in Docker: the `preprod` job of .github/workflows/ci.yaml
# (docs/testing.md).
#
#   versions  the stage's Kubernetes version (PREPROD_KUBERNETES, else
#             kubernetesVersion of talos/talconfig.yaml) checked for vX.Y.Z,
#             PREPROD_TALOS_IMAGE set, and ghcr.io/siderolabs/kubelet at that
#             version published; writes kubernetes=<v> to $GITHUB_OUTPUT
#   create    `talosctl cluster create docker` (1 control plane, 1 worker) at
#             PREPROD_TALOS_IMAGE and KUBERNETES, no Flannel, no kube-proxy;
#             meanwhile the CRDs (crds), then Cilium with the repo's chart
#             version and values; then every node Ready and `check`
#   check     every kubelet and the API server on KUBERNETES, every node's
#             Talos on TALOSCTL_VERSION
#   crds      every pinned source in ci/schemas/SOURCES.txt (sha256-checked,
#             cached in $CACHE_DIR/crd-sources), then the CRDs vendored in
#             deploy/
#   dry-run   create every namespace deploy/ uses, then server-side apply
#             every file in deploy/ with --dry-run=server as argocd-controller
#   boot      apply the workloads of ci/kind-workloads.txt as written (images
#             at their digests, pulled by the nodes); every Deployment must
#             roll out, every Service get a ready endpoint, every Valkey
#             answer PING through its Service
#   logs      cluster state for a failed run; never fails
#   destroy   remove the cluster; never fails
#
# Env: PREPROD_KUBERNETES, PREPROD_TALOS_IMAGE, TALOSCTL_VERSION, KUBERNETES
# (create, check), WORK (default $RUNNER_TEMP/talos-preprod), CACHE_DIR
# (default $RUNNER_TEMP/talos-preprod-cache), ROLLOUT_TIMEOUT (default 300s:
# the nodes pull every image cold). Needs docker, talosctl, kubectl, helm, yq
# and jq. No secrets: the cluster's keys are generated here and die with the
# runner.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
WORK=${WORK:-${RUNNER_TEMP:-/tmp}/talos-preprod}
CACHE_DIR=${CACHE_DIR:-${RUNNER_TEMP:-/tmp}/talos-preprod-cache}
ROLLOUT_TIMEOUT=${ROLLOUT_TIMEOUT:-300s}
WORKLOADS=${WORKLOADS:-ci/kind-workloads.txt}
TALCONFIG=${TALCONFIG:-talos/talconfig.yaml}
RETRY_DELAY=${RETRY_DELAY:-10}
NAME=preprod

# The docker provisioner's defaults on its 10.5.0.0/24 subnet.
CP=10.5.0.2
WORKER=10.5.0.3

# Every repository path this script reads; tests/test_ci_scope.py checks that
# each one runs the preprod job.
# shellcheck disable=SC2034
READS=(deploy/ ci/kind-workloads.txt ci/schemas/SOURCES.txt ci/helm-releases.yaml ci/talos-preprod/ ci/talos-rehearsal/no-flannel.yaml talos/talconfig.yaml talos/patches/kube-proxy.yaml talos/patches/security-profile.yaml infrastructure/cilium/values.yaml)
export TALOSCONFIG="$WORK/talosconfig"
export KUBECONFIG="$WORK/kubeconfig"
work=$(mktemp -d)
create_pid=""

cleanup() {
  if [ -n "$create_pid" ]; then kill "$create_pid" 2>/dev/null || true; fi
  rm -rf "$work"
}
trap cleanup EXIT

log() { echo "[$(date -u +%H:%M:%S)] $*"; }
die() { echo "::error::talos-preprod: $*" >&2; exit 1; }
need() { [ -n "${!1:-}" ] || die "$1 is not set"; }
sha256() { if command -v sha256sum >/dev/null; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }

# Retry "$@" every 5 s for up to $1 seconds.
retry() {
  local limit=$1 start
  shift
  start=$(date +%s)
  until "$@"; do
    [ $(($(date +%s) - start)) -lt "$limit" ] || return 1
    sleep 5
  done
}

# "$@" up to 3 times, $RETRY_DELAY s apart.
thrice() {
  local i
  for i in 1 2 3; do
    "$@" && return 0
    [ "$i" = 3 ] || sleep "$RETRY_DELAY"
  done
  return 1
}

is_version() { [[ "$1" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; }

versions() {
  local k from
  if [ -n "${PREPROD_KUBERNETES:-}" ]; then
    k=$PREPROD_KUBERNETES from="the preprod_kubernetes input"
    is_version "$k" || die "preprod_kubernetes '$k' is not vX.Y.Z"
  else
    k=$(yq -e '.kubernetesVersion' "$TALCONFIG" 2>/dev/null) || die "$TALCONFIG: no kubernetesVersion"
    from=$TALCONFIG
    is_version "$k" || die "$TALCONFIG: kubernetesVersion '$k' is not vX.Y.Z"
  fi
  need PREPROD_TALOS_IMAGE
  thrice docker manifest inspect "ghcr.io/siderolabs/kubelet:$k" > /dev/null ||
    die "ghcr.io/siderolabs/kubelet:$k does not exist (not published yet, or ghcr.io unreachable)"
  if [ -n "${GITHUB_OUTPUT:-}" ]; then echo "kubernetes=$k" >> "$GITHUB_OUTPUT"; fi
  echo "stage: kubernetes $k (from $from), talos $PREPROD_TALOS_IMAGE"
}

create() {
  need KUBERNETES; need PREPROD_TALOS_IMAGE
  mkdir -p "$WORK"
  log "pulling $PREPROD_TALOS_IMAGE"
  thrice docker pull -q "$PREPROD_TALOS_IMAGE" > /dev/null || die "cannot pull $PREPROD_TALOS_IMAGE"
  log "creating the cluster: $PREPROD_TALOS_IMAGE, Kubernetes $KUBERNETES"
  # In the background: the command waits for every node to be Ready, which
  # needs the CNI installed below.
  talosctl cluster create docker --name "$NAME" --state "$WORK/state" \
    --image "$PREPROD_TALOS_IMAGE" --kubernetes-version "${KUBERNETES#v}" \
    --workers 1 --cpus-controlplanes 2.0 --cpus-workers 2.0 \
    --memory-controlplanes 3GiB --memory-workers 3GiB \
    --talosconfig-destination "$TALOSCONFIG" \
    --config-patch @talos/patches/security-profile.yaml \
    --config-patch @ci/talos-rehearsal/no-flannel.yaml \
    --config-patch @ci/talos-preprod/registry-mirrors.yaml \
    --config-patch-controlplanes @talos/patches/kube-proxy.yaml > "$WORK/create.log" 2>&1 &
  create_pid=$!
  retry 300 test -s "$TALOSCONFIG" || { cat "$WORK/create.log"; die "create: no talosconfig after 5 min"; }
  talosctl config endpoint "$CP"
  talosctl config node "$CP"
  log "waiting for the Kubernetes API"
  retry 300 talosctl kubeconfig --force "$KUBECONFIG" > /dev/null 2>&1 || { cat "$WORK/create.log"; die "create: no kubeconfig after 5 min"; }
  retry 300 kubectl get --raw /readyz > /dev/null 2>&1 || { cat "$WORK/create.log"; die "create: Kubernetes API not ready after 5 min"; }
  crds
  # The chart version and values file the bootstrap installs
  # (ci/helm-releases.yaml), after the CRDs: the Gateway API ones must exist
  # when the agent and operator start, as on the nodes.
  log "installing Cilium"
  local repo version values
  repo=$(yq '.releases[] | select(.name == "cilium") | .repo' ci/helm-releases.yaml)
  version=$(yq '.releases[] | select(.name == "cilium") | .version' ci/helm-releases.yaml)
  values=$(yq '.releases[] | select(.name == "cilium") | .values' ci/helm-releases.yaml)
  helm install cilium cilium --repo "$repo" --version "$version" \
    --namespace kube-system -f "$values" --wait --timeout 10m || die "create: Cilium $version not ready in 10 min"
  log "waiting for talosctl cluster create (every node Ready)"
  if ! wait "$create_pid"; then
    create_pid=""
    cat "$WORK/create.log"
    die "create: talosctl cluster create failed"
  fi
  create_pid=""
  kubectl wait --for=condition=Ready node --all --timeout=300s || die "create: a node is not Ready after 300 s"
  check
  kubectl get nodes -o wide
}

# The versions the cluster runs: Talos derives the component images itself,
# so only the running cluster shows what it derived.
check() {
  need KUBERNETES; need TALOSCTL_VERSION
  local bad=0 n=0 name v api node t
  mismatch() { echo "::error::talos-preprod: $1 is $2, expected $3" >&2; bad=1; }
  while read -r name v; do
    [ -n "$name" ] || continue
    n=$((n + 1))
    [ "$v" = "$KUBERNETES" ] || mismatch "the kubelet of $name" "$v" "$KUBERNETES"
  done < <(kubectl get nodes -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.status.nodeInfo.kubeletVersion}{"\n"}{end}')
  [ "$n" = 2 ] || mismatch "the node count" "$n" 2
  api=$(kubectl version -o json 2>/dev/null | jq -r '.serverVersion.gitVersion // ""')
  [ "$api" = "$KUBERNETES" ] || mismatch "the API server" "${api:-unknown}" "$KUBERNETES"
  for node in "$CP" "$WORKER"; do
    # The Tag line of the Server block of `talosctl version`; awk reads to
    # the end, so talosctl never meets a closed pipe (141 under pipefail).
    t=$(talosctl -n "$node" version 2>/dev/null | awk '/^Server:/ { s = 1 } s && $1 == "Tag:" && t == "" { t = $2 } END { print t }')
    [ "$t" = "$TALOSCTL_VERSION" ] || mismatch "Talos on $node" "${t:-unknown}" "$TALOSCTL_VERSION"
  done
  [ "$bad" = 0 ] || exit 1
  echo "versions: talos $TALOSCTL_VERSION on 2 nodes, kubelet $KUBERNETES on $n nodes, apiserver $api"
}

crds() {
  local sum url f n=0
  mkdir -p "$CACHE_DIR/crd-sources"
  : > "$work/crds.yaml"
  while read -r sum url; do
    case "$sum" in '#'* | '') continue ;; esac
    # The converter script and the Kubernetes OpenAPI document are not CRDs.
    case "$url" in *.py | *.json) continue ;; esac
    f="$CACHE_DIR/crd-sources/$sum"
    if [ ! -f "$f" ]; then
      curl -fsSL --retry 3 --retry-delay 5 -m 120 -o "$f.part" "$url"
      mv "$f.part" "$f"
    fi
    [ "$(sha256 "$f")" = "$sum" ] || { rm -f "$f"; die "sha256 mismatch for $url"; }
    yq 'select(.kind == "CustomResourceDefinition")' "$f" >> "$work/crds.yaml"
    echo "---" >> "$work/crds.yaml"
    n=$((n + 1))
  done < ci/schemas/SOURCES.txt
  # Later sources win (SOURCES.txt order): Cilium 1.17 after 1.16.
  kubectl apply --server-side --force-conflicts -f "$work/crds.yaml" > "$work/crds.log"
  find deploy -name 'customresourcedefinition-*.yaml' -type f | sort > "$work/vendored"
  while IFS= read -r f; do
    kubectl apply --server-side --force-conflicts -f "$f" >> "$work/crds.log"
  done < "$work/vendored"
  kubectl wait --for=condition=Established crd --all --timeout=120s > /dev/null || die "create: a CRD is not Established after 120 s"
  echo "crds: $(kubectl get crd --no-headers | wc -l | tr -d ' ') established, from $n pinned sources and $(wc -l < "$work/vendored" | tr -d ' ') vendored files"
}

dry_run() {
  local ns f files=() rc=0
  # A namespaced dry-run needs its namespace to exist.
  kubectl apply --server-side -f deploy/infrastructure/namespaces/ > /dev/null
  while IFS= read -r f; do files+=("$f"); done < <(find deploy -name '*.yaml' -type f | sort)
  for ns in $(yq ea -N '.metadata.namespace | select(. != null)' "${files[@]}" | sort -u); do
    kubectl create namespace "$ns" --dry-run=client -o yaml | kubectl apply -f - > /dev/null
  done
  # Argo CD applies server-side (ServerSideApply=true) as argocd-controller.
  kubectl apply --server-side --force-conflicts --field-manager=argocd-controller \
    --dry-run=server -f deploy/ -R > "$work/dry-run.log" 2>&1 || rc=$?
  grep -v -E '(serverside-applied|configured|unchanged|created) \(server dry run\)$' "$work/dry-run.log" || true
  echo "dry-run: $(grep -c '(server dry run)$' "$work/dry-run.log" || true) objects accepted from ${#files[@]} files, rc=$rc"
  return "$rc"
}

# Every non-blank, non-comment line of the list is an existing path under
# deploy/; prints the files it names (a directory means every YAML file in it).
workload_files() {
  local line p n=0
  while IFS= read -r line || [ -n "$line" ]; do
    n=$((n + 1))
    if [[ "$line" =~ ^[[:space:]]*(#|$) ]]; then continue; fi
    p=$line
    case "/$p/" in */../*) die "$WORKLOADS:$n: $p is not under deploy/" ;; esac
    case "$p" in deploy/?*) ;; *) die "$WORKLOADS:$n: $p is not under deploy/" ;; esac
    [ -e "$p" ] || die "$WORKLOADS:$n: $p does not exist"
    if [ -d "$p" ]; then find "$p" -name '*.yaml' -type f | sort; else echo "$p"; fi
  done < "$WORKLOADS"
}

boot() {
  local f ns name img rc=0 i ready psc csc pong try pod overrides phase out
  # Validated in full before anything is applied.
  workload_files > "$work/files"
  # As written: the nodes pull each image at its digest, for their platform.
  while IFS= read -r f; do
    kubectl apply --server-side -f "$f" > /dev/null
  done < "$work/files"
  # One "<kind> <namespace> <name>" line per object (plain `yq`, not
  # `yq ea`: eval-all would join every document into one line).
  # shellcheck disable=SC2046
  yq -N '.kind + " " + (.metadata.namespace // "-") + " " + .metadata.name' $(cat "$work/files") > "$work/objects"
  grep '^Deployment ' "$work/objects" > "$work/deployments" || true
  grep '^Service ' "$work/objects" > "$work/services" || true
  # A boot that checks nothing must not pass.
  [ -s "$work/deployments" ] || { echo "FAIL  no Deployment in $WORKLOADS" >&2; return 1; }
  # Every kubectl in the loops reads /dev/null, not the list being read.
  while read -r _ ns name; do
    if kubectl -n "$ns" rollout status "deployment/$name" --timeout="$ROLLOUT_TIMEOUT" < /dev/null; then
      echo "ok    deployment $ns/$name"
    else
      echo "FAIL  deployment $ns/$name"
      kubectl -n "$ns" describe "deployment/$name" < /dev/null | tail -n 20 || true
      kubectl -n "$ns" get pods -o wide < /dev/null || true
      kubectl -n "$ns" logs "deployment/$name" --all-containers --tail=30 < /dev/null || true
      rc=1
    fi
  done < "$work/deployments"
  while read -r _ ns name; do
    ready=""
    for i in $(seq 1 30); do
      ready=$(kubectl -n "$ns" get endpointslices -l "kubernetes.io/service-name=$name" \
        -o jsonpath='{.items[*].endpoints[?(@.conditions.ready==true)].addresses[0]}' < /dev/null)
      [ -n "$ready" ] && break
      sleep 2
    done
    if [ -n "$ready" ]; then echo "ok    service $ns/$name -> $ready"; else echo "FAIL  service $ns/$name has no ready endpoint"; rc=1; fi
  done < "$work/services"
  # Valkey answers PING through its Service, from a pod in its namespace.
  # The Valkey Deployments have no readiness probe, so "rolled out" can come
  # before the server listens: up to 5 attempts, 3 s apart. Each attempt runs
  # a detached pod and reads its log once it has finished: `run --rm -i` loses
  # the output when the pod exits before kubectl attaches. The pod copies the
  # Deployment's security contexts, so Pod Security restricted admits it.
  while read -r _ ns name; do
    img=$(kubectl -n "$ns" get "deployment/$name" -o jsonpath='{.spec.template.spec.containers[0].image}' < /dev/null)
    case "$img" in */valkey:*) ;; *) continue ;; esac
    psc=$(kubectl -n "$ns" get "deployment/$name" -o jsonpath='{.spec.template.spec.securityContext}' < /dev/null)
    csc=$(kubectl -n "$ns" get "deployment/$name" -o jsonpath='{.spec.template.spec.containers[0].securityContext}' < /dev/null)
    [ -n "$psc" ] || psc='{}'
    [ -n "$csc" ] || csc='{}'
    pong=0
    for try in 1 2 3 4 5; do
      pod="ping-$name-$try"
      overrides=$(jq -cn --arg pod "$pod" --arg img "$img" --arg host "$name" \
        --argjson psc "$psc" --argjson csc "$csc" \
        '{spec: {securityContext: $psc, containers: [{name: $pod, image: $img,
          command: ["valkey-cli", "-h", $host, "-p", "6379", "ping"], securityContext: $csc}]}}')
      kubectl -n "$ns" run "$pod" --image="$img" --restart=Never --quiet \
        --overrides="$overrides" < /dev/null > /dev/null 2>&1 || true
      phase=""
      for i in $(seq 1 30); do
        phase=$(kubectl -n "$ns" get "pod/$pod" -o jsonpath='{.status.phase}' < /dev/null 2>/dev/null || true)
        case "$phase" in Succeeded|Failed) break ;; esac
        sleep 2
      done
      out=$(kubectl -n "$ns" logs "pod/$pod" < /dev/null 2>/dev/null || true)
      kubectl -n "$ns" delete "pod/$pod" --wait=false < /dev/null > /dev/null 2>&1 || true
      if grep -q PONG <<<"$out"; then
        pong=1; break
      fi
      echo "      valkey $ns/$name attempt $try: phase=${phase:-none} ${out:-no output}"
      sleep 3
    done
    if [ "$pong" = 1 ]; then
      echo "ok    valkey $ns/$name answers PING"
    else
      echo "FAIL  valkey $ns/$name does not answer PING"
      rc=1
    fi
  done < "$work/deployments"
  echo "boot: $(wc -l < "$work/deployments" | tr -d ' ') Deployment(s), $(wc -l < "$work/services" | tr -d ' ') Service(s), rc=$rc"
  return "$rc"
}

logs() {
  kubectl get nodes -o wide || true
  kubectl get pods -A -o wide || true
  kubectl get events -A --sort-by=.lastTimestamp 2>/dev/null | tail -n 50 || true
  kubectl -n kube-system exec ds/cilium -- cilium-dbg status --brief || true
  talosctl -n "$CP" version || true
  talosctl -n "$CP" services || true
  talosctl -n "$WORKER" services || true
  if [ -f "$WORK/create.log" ]; then tail -n 50 "$WORK/create.log" || true; fi
}

destroy() {
  talosctl cluster destroy --name "$NAME" --state "$WORK/state" || true
}

stage=${1:-}
case "$stage" in
  versions) versions ;;
  create) create ;;
  check) check ;;
  crds) crds ;;
  dry-run) dry_run ;;
  boot) boot ;;
  logs) logs ;;
  destroy) destroy ;;
  *) echo "usage: $0 versions|create|check|crds|dry-run|boot|logs|destroy" >&2; exit 64 ;;
esac
