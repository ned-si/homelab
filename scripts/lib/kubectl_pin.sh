# shellcheck shell=bash
#
# kubectl_pin <repo root> -- put CI's kubectl first on PATH on an Apple silicon Mac.
#
# kubectl is the kustomize renderer, and `scripts/render-deploy.sh --check`
# byte-compares deploy/ against it, so the local renders run the kubectl of
# KUBECTL_VERSION in .github/workflows/ci.yaml, not Homebrew's (its newer
# kustomize fails the check, #2775). The darwin-arm64 binary is downloaded
# once, checked against KUBECTL_DARWIN_SHA256 and kept under
# ~/Library/Caches/homelab-render/. Elsewhere it does nothing: CI installs the
# pin (scripts/ci/install-tool.sh). Returns 1 when the download or its
# checksum fails.

kubectl_pin() {
  local root=${1:?usage: kubectl_pin <repo root>} v sum dir tmp
  [ "$(uname -sm)" = "Darwin arm64" ] || return 0
  v=$(sed -n 's/^  KUBECTL_VERSION: *//p' "$root/.github/workflows/ci.yaml")
  sum=$(sed -n 's/^  KUBECTL_DARWIN_SHA256: *//p' "$root/.github/workflows/ci.yaml")
  [ -n "$v" ] && [ -n "$sum" ] || { echo "kubectl_pin: KUBECTL_VERSION or KUBECTL_DARWIN_SHA256 not found in ci.yaml" >&2; return 1; }
  dir="$HOME/Library/Caches/homelab-render/kubectl-$v"
  if [ ! -x "$dir/kubectl" ]; then
    tmp=$(mktemp -d)
    if ! curl -fsSL --retry 3 -m 300 -o "$tmp/kubectl" "https://dl.k8s.io/release/$v/bin/darwin/arm64/kubectl" \
      || ! echo "$sum  $tmp/kubectl" | shasum -a 256 -c --quiet -; then
      rm -rf "$tmp"; echo "kubectl_pin: download or sha256 check of kubectl $v failed" >&2; return 1
    fi
    mkdir -p "$dir"
    install -m 0755 "$tmp/kubectl" "$dir/kubectl"
    rm -rf "$tmp"
  fi
  PATH="$dir:$PATH"
  export PATH
}
