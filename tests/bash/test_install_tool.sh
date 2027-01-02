#!/bin/bash
# scripts/ci/install-tool.sh with a stubbed curl: the TOOL_CACHE path, and the
# linux/arm64 downloads with a stubbed `uname -m`.
set -euo pipefail
# shellcheck source=tests/bash/lib.sh
. "$(dirname "$0")/lib.sh"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
bin=$tmp/bin
mkdir -p "$bin"
export STUB_LOG=$tmp/curl.log STUB_BODY=$tmp/body

# curl: logs the URL, writes $STUB_BODY to -o.
cat > "$bin/curl" <<'EOF'
#!/bin/bash
out=""
while [ "$#" -gt 0 ]; do
  case "$1" in -o) out=$2; shift ;; http*) echo "$1" >> "$STUB_LOG" ;; esac
  shift
done
cp "$STUB_BODY" "$out"
EOF
chmod +x "$bin/curl"
# uname: `-m` answers $STUB_ARCH (default x86_64, whatever the host is).
cat > "$bin/uname" <<'EOF'
#!/bin/sh
if [ "$1" = -m ]; then echo "${STUB_ARCH:-x86_64}"; else exec /usr/bin/uname "$@"; fi
EOF
chmod +x "$bin/uname"
export PATH="$bin:$PATH"

printf '#!/bin/sh\necho kubectl\n' > "$STUB_BODY"
sha=$(sha256sum "$STUB_BODY" | cut -d' ' -f1)
export KUBECTL_VERSION=v1.0.0 KUBECTL_SHA256=$sha RUNNER_TEMP=$tmp/runner
unset GITHUB_PATH
cache=$tmp/cache

run() { # [tool] -> "rc|output"
  local rc=0 out
  : > "$STUB_LOG"
  out=$(TOOL_CACHE=${TOOL_CACHE_DIR:-} bash "$REPO_ROOT/scripts/ci/install-tool.sh" "${1:-kubectl}" 2>&1) || rc=$?
  printf '%s|%s' "$rc" "$out"
}

out=$(run)
expect_eq "no cache: installs" "0" "${out%%|*}"
expect_eq "no cache: one download" "1" "$(wc -l < "$STUB_LOG" | tr -d ' ')"
expect_eq "the binary is installed" "kubectl" "$("$tmp/runner/bin/kubectl")"

export TOOL_CACHE_DIR=$cache
mkdir -p "$cache"
echo stale > "$cache/0000"
out=$(run)
expect_eq "cold cache: installs" "0" "${out%%|*}"
expect_contains "cold cache: downloads" "downloaded https://dl.k8s.io/release/v1.0.0/bin/linux/amd64/kubectl" "$out"
expect_eq "the download is kept under its sha256" "$sha" "$(sha256sum "$cache/$sha" | cut -d' ' -f1)"
expect_eq "files of other pins are removed" "$sha" "$(ls "$cache")"

out=$(run)
expect_eq "warm cache: installs" "0" "${out%%|*}"
expect_eq "warm cache: no download" "0" "$(wc -l < "$STUB_LOG" | tr -d ' ')"
expect_contains "warm cache: says so" "cached https://dl.k8s.io/" "$out"

echo tampered >> "$cache/$sha"
out=$(run)
expect_eq "tampered cache: installs" "0" "${out%%|*}"
expect_contains "tampered cache: reported" "fails its sha256; downloading it again" "$out"
expect_eq "tampered cache: downloads again" "1" "$(wc -l < "$STUB_LOG" | tr -d ' ')"
expect_eq "tampered cache: repaired" "$sha" "$(sha256sum "$cache/$sha" | cut -d' ' -f1)"

rm -f "$cache/$sha"
echo other > "$STUB_BODY"
out=$(run)
expect_eq "a download that fails its sha256 fails" "1" "${out%%|*}"
expect_contains "the mismatch is reported" "sha256 mismatch" "$out"
expect_eq "a bad download is not cached" "" "$(ls "$cache")"

unset TOOL_CACHE_DIR
printf '#!/bin/sh\necho yq\n' > "$STUB_BODY"
export YQ_VERSION=v4.55.1 YQ_SHA256
YQ_SHA256=$(sha256sum "$STUB_BODY" | cut -d' ' -f1)
out=$(run yq)
expect_eq "yq: installs" "0" "${out%%|*}"
expect_contains "yq: downloads the release binary" \
  "downloaded https://github.com/mikefarah/yq/releases/download/v4.55.1/yq_linux_amd64" "$out"
expect_contains "yq: says so" "installed yq" "$out"
expect_eq "yq: the binary is installed" "yq" "$("$tmp/runner/bin/yq")"
YQ_SHA256=$(printf '%064d' 0)
out=$(run yq)
expect_eq "yq: a wrong sha256 fails" "1" "${out%%|*}"
expect_contains "yq: the mismatch is reported" "sha256 mismatch" "$out"

# Each arch downloads its own asset with its own checksum key; amd64 keeps the
# URLs and <TOOL>_SHA256 keys the talos-upgrade job installs with.
printf '#!/bin/sh\necho tool\n' > "$tmp/tool"
sha=$(sha256sum "$tmp/tool" | cut -d' ' -f1)
# helm extracts linux-<arch>/helm from its archive.
for a in amd64 arm64; do
  mkdir -p "$tmp/helm/linux-$a" && cp "$tmp/tool" "$tmp/helm/linux-$a/helm"
  tar -czf "$tmp/helm-$a.tgz" -C "$tmp/helm" "linux-$a"
done
export TALOSCTL_VERSION=v1.15.0 KUBECTL_VERSION=v1.36.3 HELM_VERSION=v3.22.0 YQ_VERSION=v4.55.1
pins() { # amd64|arm64: that arch's checksum variables only
  unset TALOSCTL_SHA256 KUBECTL_SHA256 HELM_SHA256 YQ_SHA256
  unset TALOSCTL_ARM64_SHA256 KUBECTL_ARM64_SHA256 HELM_ARM64_SHA256 YQ_ARM64_SHA256
  local h
  h=$(sha256sum "$tmp/helm-$1.tgz" | cut -d' ' -f1)
  if [ "$1" = arm64 ]; then
    export TALOSCTL_ARM64_SHA256=$sha KUBECTL_ARM64_SHA256=$sha YQ_ARM64_SHA256=$sha HELM_ARM64_SHA256=$h
  else
    export TALOSCTL_SHA256=$sha KUBECTL_SHA256=$sha YQ_SHA256=$sha HELM_SHA256=$h
  fi
}
for case in "x86_64 amd64" "aarch64 arm64"; do
  uname_m=${case% *} a=${case#* }
  export STUB_ARCH=$uname_m
  pins "$a"
  for tool in talosctl kubectl helm yq; do
    if [ "$tool" = helm ]; then cp "$tmp/helm-$a.tgz" "$STUB_BODY"; else cp "$tmp/tool" "$STUB_BODY"; fi
    case "$tool" in
      talosctl) url="https://github.com/siderolabs/talos/releases/download/v1.15.0/talosctl-linux-$a" ;;
      kubectl) url="https://dl.k8s.io/release/v1.36.3/bin/linux/$a/kubectl" ;;
      helm) url="https://get.helm.sh/helm-v3.22.0-linux-$a.tar.gz" ;;
      yq) url="https://github.com/mikefarah/yq/releases/download/v4.55.1/yq_linux_$a" ;;
    esac
    out=$(run "$tool")
    expect_eq "$uname_m $tool: installs" "0" "${out%%|*}"
    expect_eq "$uname_m $tool: downloads the $a asset" "$url" "$(cat "$STUB_LOG")"
    expect_eq "$uname_m $tool: the binary is installed" "tool" "$("$tmp/runner/bin/$tool")"
  done
done
# On arm64 a tool without an arm64 pin fails before any download.
export STUB_ARCH=aarch64
export KIND_VERSION=v0.33.0 KIND_SHA256=$sha
out=$(run kind)
expect_eq "aarch64 kind: a tool without an arm64 pin fails" "1" "${out%%|*}"
expect_contains "aarch64 kind: names the variable" "kind has no linux/arm64 pin (KIND_ARM64_SHA256)" "$out"
expect_eq "aarch64 kind: nothing downloaded" "0" "$(wc -l < "$STUB_LOG" | tr -d ' ')"
finish
