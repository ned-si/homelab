#!/bin/bash
# test_canary_drill.sh -- scripts/canary-drill.sh against stubbed kubectl,
# curl and date, with a fixture decoys.yaml in a copy of the repo layout.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=tests/bash/lib.sh
. "$HERE/lib.sh"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
repo=$tmp/repo
mkdir -p "$tmp/bin" "$repo/scripts" "$repo/platform/canary-tokens/drill"
cp "$REPO_ROOT/scripts/canary-drill.sh" "$repo/scripts/"
SCRIPT=$repo/scripts/canary-drill.sh
TOKEN=tok-DECOY-VALUE-1234
TOKEN_B64=$(printf '%s' "$TOKEN" | base64)

cat > "$repo/platform/canary-tokens/decoys.yaml" <<'EOF'
canaries:
  - id: kube-token
    kinds: [read, use]
    serviceaccounts: [{namespace: kube-system, name: decoy-sa}]
    secrets: [{namespace: kube-system, name: decoy-sa-token, watched: true}]
  - id: pod-token
    kinds: [read, use]
    serviceaccounts: [{namespace: mealie, name: decoy-pod}, {namespace: books, name: decoy-pod}]
    secrets: [{namespace: mealie, name: decoy-pod-token, watched: false}]
    plants:
      - {namespace: mealie, kind: Deployment, workload: mealie, container: mealie}
      - {namespace: books, kind: StatefulSet, workload: calibre-web, container: calibre-web}
  - id: aws-key
    kinds: [read, use]
    wait_minutes: 1
    iam_user: decoy-user
    secrets: [{namespace: backup-verify, name: decoy-key, watched: true}]
    drill_job: platform/canary-tokens/drill/aws-key-job.yaml
allowlist: []
allowed_refs: []
EOF
cat > "$repo/platform/canary-tokens/drill/aws-key-job.yaml" <<'EOF'
apiVersion: batch/v1
kind: Job
metadata:
  name: canary-drill-aws-key
  namespace: backup-verify
EOF

# kubectl: Prometheus answers through `get --raw`, decoded from the query;
# FAKE_* pick the scenario. Every call goes to $STATE/kubectl.log.
cat > "$tmp/bin/kubectl" <<'EOF'
#!/bin/bash
echo "$*" >> "$STATE/kubectl.log"
args=" $* "
result() { printf '{"status":"success","data":{"resultType":"vector","result":[%s]}}\n' "$1"; }
sample() { printf '{"metric":{%s},"value":[1,"%s"]}' "$1" "$2"; }
case "$args" in
  *" config view "*)
    case "$args" in
      *"cluster.server"*) echo "https://api.test:6443" ;;
      *"certificate-authority-data"*) printf 'CA' | base64 ;;
    esac
    exit 0 ;;
  *" get --raw "*)
    q=$(python3 -c 'import sys, urllib.parse; print(urllib.parse.unquote(sys.argv[1].split("query=", 1)[1]))' "${*: -1}")
    case "$q" in
      canary:drill_active*)
        if [ "${FAKE_MARKER:-}" = never ]; then result ""; else result "$(sample '"canary":"x"' 60)"; fi ;;
      *alertmanager_notifications_total*)
        [ "${FAKE_NO_RECEIVER:-}" = 1 ] && { result ""; exit 0; }
        n=$(cat "$STATE/sent.n" 2>/dev/null || echo 0); echo $((n + 1)) > "$STATE/sent.n"
        if [ "$n" -gt 0 ] && [ "${FAKE_SENT_STUCK:-}" != 1 ]; then v=11; else v=10; fi
        result "$(sample '' "$v")" ;;
      *alertmanager_notifications_failed_total*)
        n=$(cat "$STATE/failed.n" 2>/dev/null || echo 0); echo $((n + 1)) > "$STATE/failed.n"
        if [ "$n" -gt 0 ] && [ "${FAKE_FAILED_RISE:-}" = 1 ]; then v=1; else v=0; fi
        result "$(sample '' "$v")" ;;
      *GatewayDown*)
        if [ "${FAKE_GATEWAY:-}" = 1 ]; then result "$(sample '"alertname":"GatewayDown"' 1)"; else result ""; fi ;;
      *'drill="false"'*)
        if [ "${FAKE_REAL:-}" = 1 ]; then result "$(sample '"kind":"read"' 1)"; else result ""; fi ;;
      *'drill="true"'*)
        s=""
        for kind in ${FAKE_KINDS:-read use}; do
          s="$s${s:+,}$(sample "\"kind\":\"$kind\",\"user\":\"talos:admin\",\"verb\":\"get\"" 1)"
        done
        result "$s" ;;
      *) echo "fake kubectl: unexpected query $q" >&2; exit 2 ;;
    esac
    exit 0 ;;
  *" -o jsonpath={.data.token} "*) echo "$TOKEN_B64"; exit 0 ;;
  *" get secret "*" -o name "*) echo "secret/decoy-key"; exit 0 ;;
  *" exec "*" cat "*) printf '%s' "$TOKEN"; exit 0 ;;
  *" get job "*) if [ "${FAKE_JOB_FAIL:-}" = 1 ]; then echo "/1"; else echo "1/"; fi; exit 0 ;;
  *" logs "*) printf 'arn:aws:iam::123456789012:user/decoy-user\nAccessDenied when calling ListBuckets\n'; exit 0 ;;
  *" delete "*|*" create "*) exit 0 ;;
esac
echo "fake kubectl: unsupported: $*" >&2
exit 2
EOF
# curl: the API server as the decoy. argv to curl.log, stdin to curl.stdin.
cat > "$tmp/bin/curl" <<'EOF'
#!/bin/bash
echo "$*" >> "$STATE/curl.log"
cat >> "$STATE/curl.stdin"
case " $* " in
  *selfsubjectreviews*) printf '{"status":{"userInfo":{"username":"%s"}}}\n' "${FAKE_SSR_USER:-}" ;;
  */secrets*) printf '%s' "${FAKE_LIST_CODE:-403}" ;;
  *) exit 7 ;;
esac
EOF
cat > "$tmp/bin/date" <<'EOF'
#!/bin/bash
case "$*" in *"%u %H"*) echo "${FAKE_NOW:-3 12}"; exit 0 ;; esac
exec /bin/date "$@"
EOF
chmod +x "$tmp/bin/kubectl" "$tmp/bin/curl" "$tmp/bin/date"
export TOKEN TOKEN_B64
export STATE=$tmp/state

# run <args...>: "rc=<n>" and the output, stdout and stderr together, with
# a fresh state. FAKE_* and FAKE_SSR_USER come from the caller.
run() {
  rm -rf "$STATE"
  mkdir -p "$STATE"
  : > "$STATE/kubectl.log"; : > "$STATE/curl.log"; : > "$STATE/curl.stdin"
  local rc=0 out
  out=$(PATH="$tmp/bin:$PATH" CANARY_DRILL_POLL=0 SILENCE_AUTHOR=tester "$SCRIPT" "$@" 2>&1) || rc=$?
  printf 'rc=%s\n%s' "$rc" "$out"
}

# no_value <name> <output>: neither the token nor its base64 anywhere visible.
no_value() {
  case "$2$(cat "$STATE/curl.log" "$STATE/kubectl.log")" in
    *"$TOKEN"* | *"$TOKEN_B64"*) bad "$1: a decoy value is printed or in argv" ;;
    *) ok "$1: no decoy value printed or in argv" ;;
  esac
}

echo "canary-drill"
for bad_args in "" "--bogus kube-token" "kube-token pod-token" "Kube_Token"; do
  # shellcheck disable=SC2086 # split into arguments on purpose
  out=$(run $bad_args)
  expect_contains "usage: '$bad_args'" "rc=64" "$out"
done
out=$(run no-such-canary --dry-run)
expect_contains "unknown canary: 64" "rc=64" "$out"
expect_contains "unknown canary: says so" "unknown canary no-such-canary" "$out"
out=$(PATH="$tmp/bin:$PATH" "$REPO_ROOT/scripts/canary-drill.sh" no-such-canary --dry-run 2>&1 || echo "rc=$?")
expect_contains "the repo's decoys.yaml: unknown canary 64" "rc=64" "$out"

for now in "6 12" "7 10" "3 07" "3 21"; do
  out=$(FAKE_NOW=$now run kube-token)
  expect_contains "window: '$now' refused" "rc=2" "$out"
  expect_eq "window: '$now': no kubectl call" "" "$(cat "$STATE/kubectl.log")"
done

out=$(run kube-token --dry-run)
expect_contains "dry-run: ok" "rc=0" "$out"
expect_contains "dry-run: the marker" "recreate ConfigMap monitoring/canary-drill-kube-token" "$out"
expect_contains "dry-run: the read" "get secret decoy-sa-token (the token)" "$out"
expect_eq "dry-run: no kubectl call" "" "$(cat "$STATE/kubectl.log")"
out=$(run pod-token --dry-run)
expect_contains "dry-run pod-token: every plant" "exec statefulset/calibre-web -c calibre-web -- cat" "$out"

out=$(FAKE_SSR_USER=system:serviceaccount:kube-system:decoy-sa run kube-token)
expect_contains "kube-token: pass" "rc=0" "$out"
expect_contains "kube-token: PASS" "canary-drill: kube-token PASS" "$out"
expect_contains "kube-token: kinds" "kinds: read use" "$out"
expect_contains "kube-token: detail labels" "read: user=talos:admin verb=get" "$out"
expect_contains "kube-token: powerless" "list Secrets in kube-system refused (403)" "$out"
expect_contains "kube-token: notification" "ntfy-urgent: sent +1, failed +0" "$out"
log=$(cat "$STATE/kubectl.log")
expect_contains "kube-token: marker recreated" "-n monitoring delete configmap canary-drill-kube-token --ignore-not-found" "$log"
expect_contains "kube-token: marker by" "create configmap canary-drill-kube-token --from-literal=started=" "$log"
expect_contains "kube-token: marker author" "--from-literal=by=tester" "$log"
expect_contains "kube-token: token read" "-n kube-system get secret decoy-sa-token -o jsonpath={.data.token}" "$log"
expect_contains "kube-token: token in the header, from stdin" "Authorization: Bearer $TOKEN" "$(cat "$STATE/curl.stdin")"
expect_contains "kube-token: curl reads the header from stdin" "-H @-" "$(cat "$STATE/curl.log")"
no_value "kube-token" "$out"

out=$(run kube-token --marker-only)
expect_contains "marker-only: ok" "rc=0" "$out"
expect_contains "marker-only: says so" "marker active" "$out"
case "$(cat "$STATE/kubectl.log")" in
  *"get secret"*) bad "marker-only: touched a decoy" ;;
  *) ok "marker-only: no touch" ;;
esac

out=$(FAKE_MARKER=never run kube-token)
expect_contains "marker never active: 3" "rc=3" "$out"
case "$(cat "$STATE/kubectl.log")" in *"get secret"*) bad "marker never active: touched" ;; *) ok "marker never active: no touch" ;; esac

out=$(FAKE_NO_RECEIVER=1 run kube-token)
expect_contains "no receiver_name series: 6" "rc=6" "$out"
expect_contains "no receiver_name series: says so" "cannot attribute the notification" "$out"
case "$(cat "$STATE/kubectl.log")" in *"get secret"*) bad "no receiver_name series: touched" ;; *) ok "no receiver_name series: no touch" ;; esac

out=$(FAKE_SSR_USER=system:serviceaccount:kube-system:someone-else run kube-token)
expect_contains "SelfSubjectReview of another user: 1" "rc=1" "$out"
expect_contains "SelfSubjectReview of another user: says so" "did not authenticate as the decoy" "$out"
no_value "wrong user" "$out"

out=$(FAKE_SSR_USER=system:serviceaccount:kube-system:decoy-sa FAKE_LIST_CODE=200 run kube-token)
expect_contains "decoy allowed to list: 1" "rc=1" "$out"
expect_contains "decoy allowed to list: says so" "the decoy grants access" "$out"

out=$(FAKE_SSR_USER=system:serviceaccount:kube-system:decoy-sa FAKE_KINDS=read run kube-token)
expect_contains "use never fires: 4" "rc=4" "$out"
expect_contains "use never fires: names the kind" "without kind use" "$out"

out=$(FAKE_SSR_USER=system:serviceaccount:kube-system:decoy-sa FAKE_REAL=1 run kube-token)
expect_contains "drill=false alert: 5" "rc=5" "$out"

out=$(FAKE_SSR_USER=system:serviceaccount:kube-system:decoy-sa FAKE_SENT_STUCK=1 run kube-token)
expect_contains "nothing sent: 6" "rc=6" "$out"
out=$(FAKE_SSR_USER=system:serviceaccount:kube-system:decoy-sa FAKE_FAILED_RISE=1 run kube-token)
expect_contains "a failed notification: 6" "rc=6" "$out"
out=$(FAKE_SSR_USER=system:serviceaccount:kube-system:decoy-sa FAKE_GATEWAY=1 run kube-token)
expect_contains "GatewayDown during the run: 6" "rc=6" "$out"
expect_contains "GatewayDown during the run: says so" "not attributable" "$out"

out=$(FAKE_SSR_USER=system:serviceaccount:mealie:decoy-pod run pod-token)
expect_contains "pod-token: pass" "rc=0" "$out"
log=$(cat "$STATE/kubectl.log")
expect_contains "pod-token: first plant read" \
  "-n mealie exec deployment/mealie -c mealie -- cat /var/run/secrets/kubernetes.io/serviceaccount/token" "$log"
expect_contains "pod-token: second plant read" \
  "-n books exec statefulset/calibre-web -c calibre-web -- cat /var/run/secrets/kubernetes.io/serviceaccount/token" "$log"
expect_contains "pod-token: use in the first plant's namespace" "/api/v1/namespaces/mealie/secrets" "$(cat "$STATE/curl.log")"
no_value "pod-token" "$out"

out=$(run aws-key)
expect_contains "aws-key: pass" "rc=0" "$out"
expect_contains "aws-key: ARN without the account" "use: arn:aws:iam::<account>:user/decoy-user, s3 ls AccessDenied" "$out"
case "$out" in *123456789012*) bad "aws-key: account ID printed" ;; *) ok "aws-key: account ID hidden" ;; esac
log=$(cat "$STATE/kubectl.log")
expect_contains "aws-key: named read, name only" "-n backup-verify get secret decoy-key -o name" "$log"
expect_contains "aws-key: Job created" "create -f $repo/platform/canary-tokens/drill/aws-key-job.yaml" "$log"
expect_contains "aws-key: Job deleted" "-n backup-verify delete job canary-drill-aws-key --ignore-not-found" "$log"
out=$(FAKE_JOB_FAIL=1 run aws-key)
expect_contains "aws-key: Job failed: 1" "rc=1" "$out"

finish
