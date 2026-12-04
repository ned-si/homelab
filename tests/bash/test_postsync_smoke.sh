#!/bin/bash
# test_postsync_smoke.sh -- the PostSync smoke-test hooks in deploy/
# (components/postsync-smoke): one in every app with an HTTPRoute on an HTTPS
# listener of the shared Gateway, each URL aimed at a Service of that app,
# and the hook script's pass/fail logic against a fake curl.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=tests/bash/lib.sh
. "$HERE/lib.sh"
cd "$REPO_ROOT"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# Services that come from a Helm chart, not from deploy/.
CHART_SERVICES="immich/immich-server"
# Routed but without a hook: the operator tools (Argo CD, Grafana, Headlamp,
# Hubble, SigNoz), not user-facing apps (docs/sre.md).
EXEMPT="deploy/infrastructure/gateway deploy/platform/headlamp/resources deploy/platform/hubble-access deploy/platform/kube-prometheus-stack/routes deploy/platform/signoz/resources"

# The cilium smoke requests public hostnames through the shared Gateway's
# Service (curl --connect-to), not an app Service: checked on its own below.
GATEWAY_HOOK="deploy/infrastructure/cilium-smoke"

echo "rendered hooks"
https=" $(yq '.spec.listeners[] | select(.protocol == "HTTPS") | .name' deploy/infrastructure/gateway/gateway-shared.yaml | tr '\n' ' ') "
routed=""
for f in $(find deploy -name 'httproute-*.yaml' -type f | sort); do
  # No sectionName attaches to every listener, the HTTPS ones included.
  for s in $(yq '.spec.parentRefs[] | select(.name == "shared") | .sectionName // "https"' "$f"); do
    case "$https" in *" $s "*) routed="$routed ${f%/*}" && break ;; esac
  done
done
routed=" $(tr ' ' '\n' <<<"$routed" | sort -u | tr '\n' ' ') "
EXPECTED=""
for d in $routed; do
  case " $EXEMPT " in *" $d "*) ;; *) EXPECTED="$EXPECTED $d" ;; esac
done
for d in $EXEMPT; do
  case "$routed" in
    *" $d "*) ok "$d: exempt" ;;
    *) bad "$d: exempt, but has no HTTPRoute on an HTTPS listener (drop it from EXEMPT)" ;;
  esac
done
for d in $EXPECTED; do
  if [ -f "$d/job-postsync-smoke.yaml" ]; then ok "$d: hook"; else bad "$d: HTTPRoute on an HTTPS listener but no hook (include components/postsync-smoke, or add it to EXEMPT)"; fi
done
for d in $(find deploy -name job-postsync-smoke.yaml -type f | sed 's|/job-postsync-smoke.yaml$||' | sort); do
  case " $EXPECTED $GATEWAY_HOOK " in
    *" $d "*) ;;
    *) bad "$d: hook, but no HTTPRoute on an HTTPS listener, or exempt" ;;
  esac
done

f="$GATEWAY_HOOK/job-postsync-smoke.yaml"
expect_eq "gateway hook: PostSync" PostSync "$(yq '.metadata.annotations["argocd.argoproj.io/hook"]' "$f")"
expect_eq "gateway hook: --connect-to the shared Gateway" \
  "--connect-to ::cilium-gateway-shared.gateway.svc.cluster.local:" \
  "$(yq '.spec.template.spec.containers[0].env[] | select(.name == "SMOKE_CURL_OPTS") | .value' "$f")"
for url in $(yq '.spec.template.spec.containers[0].args[]' "$f"); do
  if [[ "$url" =~ ^https://[a-z0-9-]+\.lilalala\.com/ ]]; then ok "gateway hook: $url"; else bad "gateway hook: $url is not a public HTTPS hostname"; fi
done

for d in $EXPECTED; do
  f="$d/job-postsync-smoke.yaml"
  [ -f "$f" ] || continue
  ns=$(yq '.metadata.namespace' "$f")
  expect_eq "$d: PostSync hook" PostSync "$(yq '.metadata.annotations["argocd.argoproj.io/hook"]' "$f")"
  n=$(yq '.spec.template.spec.containers[0].args | length' "$f")
  if [ "$n" -gt 0 ]; then ok "$d: $n URL(s)"; else bad "$d: no URL"; fi
  for url in $(yq '.spec.template.spec.containers[0].args[]' "$f"); do
    host=${url#http://}
    host=${host%%/*}
    port=${host#*:}
    [ "$port" = "$host" ] && port=80
    host=${host%%:*}
    if [ -f "$d/service-$host.yaml" ]; then
      ports=" $(yq '.spec.ports[].port' "$d/service-$host.yaml" | tr '\n' ' ') "
      case "$ports" in
        *" $port "*) ok "$d: $url -> Service $ns/$host" ;;
        *) bad "$d: $url: Service $host has no port $port (ports:$ports)" ;;
      esac
    elif [[ " $CHART_SERVICES " == *" $ns/$host "* ]]; then
      ok "$d: $url -> chart Service $ns/$host"
    else
      bad "$d: $url: no Service $host in $d"
    fi
  done
done

echo "hook script"
script=$(yq '.spec.template.spec.containers[0].command[2]' components/postsync-smoke/job.yaml)
mkdir -p "$tmp/bin"
# Fake curl: answers with $tmp/codes/<host> (one code per line, consumed in
# order; the last one repeats), default 200. Code 000 = connection failure.
cat > "$tmp/bin/curl" <<'EOF'
#!/bin/bash
url=${*: -1}
host=${url#http://}
host=${host%%/*}
f="$CODES/$host"
printf '%s\n' "$@" >> "$CODES/args-$host"
code=200
if [ -f "$f" ]; then
  code=$(head -n 1 "$f")
  [ "$(wc -l < "$f")" -gt 1 ] && sed -i.bak 1d "$f"
fi
printf '%s' "$code"
[ "$code" = 000 ] && exit 7
exit 0
EOF
printf '#!/bin/sh\nexit 0\n' > "$tmp/bin/sleep"
chmod +x "$tmp/bin/curl" "$tmp/bin/sleep"
export CODES="$tmp/codes"

run() { # run <urls...>: the hook script; prints output and rc
  local rc=0 out
  out=$(PATH="$tmp/bin:$PATH" sh -c "$script" postsync-smoke "$@" 2>&1) || rc=$?
  printf '%s\nrc=%s\n' "$out" "$rc"
}
reset() { rm -rf "$CODES"; mkdir -p "$CODES"; }

reset
o=$(run http://a:1/ping http://b:2/health)
expect_contains "all 200: passes" "rc=0" "$o"
expect_contains "all 200: reports each URL" "ok   200 http://b:2/health" "$o"

reset
printf '302\n' > "$CODES/a:1"
o=$(run http://a:1/)
expect_contains "a redirect passes" "rc=0" "$o"

reset
printf '503\n' > "$CODES/b:2"
o=$(run http://a:1/ping http://b:2/health)
expect_contains "a 503 fails the hook" "rc=1" "$o"
expect_contains "the failing URL is named" "FAIL 503 http://b:2/health" "$o"
expect_contains "the other URL still passes" "ok   200 http://a:1/ping" "$o"

reset
printf '000\n' > "$CODES/a:1"
o=$(run http://a:1/ping)
expect_contains "no connection fails the hook" "FAIL 000 http://a:1/ping" "$o"

reset
printf '503\n000\n200\n' > "$CODES/a:1"
o=$(run http://a:1/ping)
expect_contains "a URL that recovers within the retries passes" "rc=0" "$o"

reset
printf '503\n503\n503\n503\n503\n503\n200\n' > "$CODES/a:1"
o=$(run http://a:1/ping)
expect_contains "six failed tries fail the hook" "rc=1" "$o"

f=deploy/apps/theater/job-postsync-smoke.yaml
expect_eq "theater hook: Plex through the Gateway with a large cookie" \
  "https://theater.lilalala.com/identity" \
  "$(yq '.spec.template.spec.containers[0].env[] | select(.name == "SMOKE_COOKIE_URLS") | .value' "$f")"

reset
export SMOKE_COOKIE_URLS="http://c:3/identity" SMOKE_COOKIE_CURL_OPTS="--connect-to ::gw:"
o=$(run http://a:1/ping)
expect_contains "cookie URL: passes on 200" "ok   200 http://c:3/identity (8 KB cookie)" "$o"
cookie=$(grep '^Cookie: ' "$CODES/args-c:3" | head -n 1)
if [ "${#cookie}" -ge 8192 ]; then ok "cookie URL: Cookie header of ${#cookie} bytes"; else bad "cookie URL: Cookie header of ${#cookie} bytes"; fi
expect_contains "cookie URL: its curl options" "--connect-to" "$(cat "$CODES/args-c:3")"
reset
printf '400\n' > "$CODES/c:3"
o=$(run http://a:1/ping)
expect_contains "cookie URL: a 400 fails the hook" "rc=1" "$o"
expect_contains "cookie URL: named in the failure" "FAIL 400 http://c:3/identity (8 KB cookie)" "$o"
unset SMOKE_COOKIE_URLS SMOKE_COOKIE_CURL_OPTS

finish
