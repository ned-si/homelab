# shellcheck shell=bash
#
# helm_pin <repo root> -- put CI's Helm first on PATH on an Apple silicon Mac.
#
# The renders compare against CI, so they run the Helm of HELM_VERSION in
# .github/workflows/ci.yaml, not Homebrew's (Helm 4 rejects external schema
# $refs, #2253). The darwin-arm64 archive is downloaded once, checked against
# HELM_DARWIN_SHA256 and unpacked under ~/Library/Caches/homelab-render/.
# Elsewhere it does nothing: CI installs the pin (scripts/ci/install-tool.sh).
# Returns 1 when the download or its checksum fails.

helm_pin() {
  local root=${1:?usage: helm_pin <repo root>} v sum dir tmp
  [ "$(uname -sm)" = "Darwin arm64" ] || return 0
  v=$(sed -n 's/^  HELM_VERSION: *//p' "$root/.github/workflows/ci.yaml")
  sum=$(sed -n 's/^  HELM_DARWIN_SHA256: *//p' "$root/.github/workflows/ci.yaml")
  [ -n "$v" ] && [ -n "$sum" ] || { echo "helm_pin: HELM_VERSION or HELM_DARWIN_SHA256 not found in ci.yaml" >&2; return 1; }
  dir="$HOME/Library/Caches/homelab-render/helm-$v"
  if [ ! -x "$dir/helm" ]; then
    tmp=$(mktemp -d)
    if ! curl -fsSL --retry 3 -m 300 -o "$tmp/helm.tgz" "https://get.helm.sh/helm-$v-darwin-arm64.tar.gz" \
      || ! echo "$sum  $tmp/helm.tgz" | shasum -a 256 -c --quiet -; then
      rm -rf "$tmp"; echo "helm_pin: download or sha256 check of Helm $v failed" >&2; return 1
    fi
    tar -xzf "$tmp/helm.tgz" -C "$tmp" darwin-arm64/helm
    mkdir -p "$dir"
    install -m 0755 "$tmp/darwin-arm64/helm" "$dir/helm"
    rm -rf "$tmp"
  fi
  PATH="$dir:$PATH"
  export PATH
}
