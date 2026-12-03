#!/bin/bash
# canary-drill.sh <canary> [--marker-only] [--dry-run]
#
# Prove that a canary token pages (spec canary-tokens, Requirement 4): make
# the canary's real touches under its drill marker, so CanaryTokenTouched
# fires with drill="true", and check that Alertmanager sent it to
# ntfy-urgent. The canaries, their decoys and plants come from
# platform/canary-tokens/decoys.yaml; this script names no decoy itself.
#
#   1. The canary is in decoys.yaml (else 64); a weekday, 08:00-21:00Z
#      (else 2).
#   2. Recreate the marker, ConfigMap monitoring/canary-drill-<canary>, and
#      wait up to 3 minutes for canary:drill_active of the canary (else 3,
#      nothing touched). --marker-only stops here: for 90 minutes from now,
#      a touch of the canary pages as DRILL.
#   3. Record the ntfy-urgent notification counters (no per-receiver series:
#      6, nothing touched).
#   4. Touch, by what the canary has in decoys.yaml:
#      plants      `cat` the token in every planted container (reads), then
#                  use the first plant's token;
#      drill_job   a named read of the watched Secret (`-o name`), then the
#                  Job, which uses the key from inside the cluster;
#      otherwise   read the token of the watched Secret, then use it.
#      A use is a SelfSubjectReview, which must name the decoy, and a list
#      of Secrets, which must be refused (403): the decoy grants nothing.
#      Values stay in shell variables, never printed; curl reads the
#      Authorization header from stdin.
#   5. Wait for CanaryTokenTouched{drill="true"} of the canary with every
#      kind in `kinds` (else 4); a drill="false" one fails at once (5).
#   6. ntfy-urgent sent a notification and none failed, with no GatewayDown
#      during the run (else 6).
#
# --dry-run prints the steps and changes nothing. Needs kubectl on the admin
# kubeconfig (it writes in monitoring and reads decoy Secrets), yq, jq and
# curl. Prometheus is queried through the API server's service proxy.
# Environment: SILENCE_AUTHOR (the marker's `by`, default $USER),
# CANARY_DRILL_POLL (seconds between polls, default 15; the tests set 0).
# Runbook: docs/runbooks/alerts/CanaryTokenTouched.md.
#
# Exit: 0 pass; 1 a touch failed; 2 outside the window; 3 marker not active;
# 4 alert not seen in time; 5 a drill="false" alert of the canary fired;
# 6 notification not sent, failed or not attributable to ntfy-urgent;
# 64 usage.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
DECOYS=$ROOT/platform/canary-tokens/decoys.yaml
POLL=${CANARY_DRILL_POLL:-15}
PROM=/api/v1/namespaces/monitoring/services/kube-prometheus-stack-prometheus:9090/proxy
TOKEN_PATH=/var/run/secrets/kubernetes.io/serviceaccount/token
DETAIL_LABELS='user verb ref namespace workload binary node region event_name source_ip'

usage() {
  sed -n '2p' "$0" | sed 's/^# //' >&2
  exit 64
}

canary="" marker_only=0 dry_run=0
for a in "$@"; do
  case "$a" in
    --marker-only) marker_only=1 ;;
    --dry-run) dry_run=1 ;;
    -*) usage ;;
    *) [ -z "$canary" ] || usage; canary=$a ;;
  esac
done
[[ "$canary" =~ ^[a-z][a-z0-9-]+$ ]] || usage
for t in kubectl yq jq curl; do
  command -v "$t" >/dev/null 2>&1 || { echo "canary-drill: $t not found" >&2; exit 64; }
done

spec=$(C=$canary yq -o=json -I=0 '.canaries[] | select(.id == strenv(C))' "$DECOYS")
if [ -z "$spec" ]; then
  echo "canary-drill: unknown canary $canary (not in ${DECOYS#"$ROOT"/})" >&2
  exit 64
fi

fail() { # code message
  echo "canary-drill: $canary FAIL: $2" >&2
  exit "$1"
}

read -r dow hour <<<"$(date -u '+%u %H')"
if [ "$dow" -gt 5 ] || [ "$((10#$hour))" -lt 8 ] || [ "$((10#$hour))" -ge 21 ]; then
  fail 2 "drills run Monday to Friday, 08:00-21:00Z only"
fi

j() { jq -r "$@" <<<"$spec"; }
kinds=$(j '.kinds | join(" ")')
wait_minutes=$(j '.wait_minutes // 10')
marker=canary-drill-$canary
watched=$(j '[.secrets[]? | select(.watched)][0] // empty | "\(.namespace) \(.name)"')
if [ "$(j '.plants // [] | length')" -gt 0 ]; then
  mode=plants
elif [ -n "$(j '.drill_job // empty')" ]; then
  mode=job
else
  mode=token
fi

if [ "$dry_run" = 1 ]; then
  echo "dry-run: canary $canary ($mode), kinds: $kinds"
  echo "  1. recreate ConfigMap monitoring/$marker, wait 3 min for canary:drill_active{canary=\"$canary\"}"
  [ "$marker_only" = 1 ] && exit 0
  echo "  2. record alertmanager_notifications_total and _failed_total for receiver_name=\"ntfy-urgent\""
  case "$mode" in
    plants)
      j '.plants[] | "  3. read: kubectl -n \(.namespace) exec \(.kind | ascii_downcase)/\(.workload) -c \(.container) -- cat '"$TOKEN_PATH"'"'
      echo "  3. use: the first plant's token: SelfSubjectReview, list Secrets (want 403)" ;;
    job)
      echo "  3. read: kubectl -n ${watched% *} get secret ${watched#* } -o name"
      echo "  3. use: kubectl create -f $(j .drill_job), wait for it to complete, delete it" ;;
    token)
      echo "  3. read: kubectl -n ${watched% *} get secret ${watched#* } (the token)"
      echo "  3. use: SelfSubjectReview, list Secrets (want 403)" ;;
  esac
  echo "  4. wait $wait_minutes min for CanaryTokenTouched{canary=\"$canary\", drill=\"true\"}, kinds: $kinds"
  echo "  5. check ntfy-urgent sent a notification and none failed"
  exit 0
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

k() { kubectl --request-timeout=20s "$@"; }

prom() { # PromQL -> the query answer (JSON)
  local q
  q=$(jq -rn --arg q "$1" '$q | @uri')
  k get --raw "$PROM/api/v1/query?query=$q"
}

value() { # PromQL -> the first sample value, or nothing
  prom "$1" | jq -r '.data.result[0].value[1] // empty'
}

count() { # PromQL -> the number of series
  prom "$1" | jq -r '.data.result | length'
}

# 2. The marker.
k -n monitoring delete configmap "$marker" --ignore-not-found >/dev/null
k -n monitoring create configmap "$marker" --from-literal=started="$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --from-literal=by="${SILENCE_AUTHOR:-${USER:-unknown}}" >/dev/null
ACTIVE="canary:drill_active{canary=\"$canary\"}"
i=0
until [ -n "$(value "$ACTIVE")" ]; do
  i=$((i + 1))
  [ "$i" -lt 12 ] || fail 3 "marker $marker not active in Prometheus after 3 minutes; nothing touched"
  sleep "$POLL"
done
if [ "$marker_only" = 1 ]; then
  echo "canary-drill: $canary marker active; touches page as DRILL for 90 minutes"
  exit 0
fi

# 3. The counters.
SENT='sum(alertmanager_notifications_total{receiver_name="ntfy-urgent"})'
FAILED='sum(alertmanager_notifications_failed_total{receiver_name="ntfy-urgent"})'
sent0=$(value "$SENT")
failed0=$(value "$FAILED")
if [ -z "$sent0" ] || [ -z "$failed0" ]; then
  fail 6 "no alertmanager_notifications_total series for receiver_name=\"ntfy-urgent\": cannot attribute the notification; nothing touched"
fi
GATEWAY='ALERTS{alertname="GatewayDown"}'
gateway=$(count "$GATEWAY")

# 4. The touches.
server=$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')
ca=$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.certificate-authority}')
if [ -z "$ca" ]; then
  ca=$work/ca.crt
  kubectl config view --minify --raw -o jsonpath='{.clusters[0].cluster.certificate-authority-data}' |
    base64 --decode > "$ca"
fi

use_token() { # token username namespace: authenticate as the decoy, be refused
  local out user code
  out=$(printf 'Authorization: Bearer %s\n' "$1" |
    curl -sS -m 15 --cacert "$ca" -H @- -H 'Content-Type: application/json' -X POST \
      --data '{"apiVersion":"authentication.k8s.io/v1","kind":"SelfSubjectReview"}' \
      "$server/apis/authentication.k8s.io/v1/selfsubjectreviews") || fail 1 "SelfSubjectReview request failed"
  user=$(jq -r '.status.userInfo.username // empty' <<<"$out" 2>/dev/null || true)
  [ "$user" = "$2" ] || fail 1 "request did not authenticate as the decoy (got ${user:-no user})"
  code=$(printf 'Authorization: Bearer %s\n' "$1" |
    curl -sS -m 15 --cacert "$ca" -H @- -o /dev/null -w '%{http_code}' \
      "$server/api/v1/namespaces/$3/secrets") || fail 1 "list Secrets request failed"
  [ "$code" = 403 ] || fail 1 "list Secrets in $3 as the decoy answered $code, want 403: the decoy grants access"
  echo "  use: $user, SelfSubjectReview ok, list Secrets in $3 refused (403)"
}

t_touch=$(date +%s)
token=""
case "$mode" in
  plants)
    first=""
    while read -r ns kind workload container; do
      if [ -z "$first" ]; then
        token=$(k -n "$ns" exec "$kind/$workload" -c "$container" -- cat "$TOKEN_PATH") ||
          fail 1 "cat of the token in $ns/$workload/$container failed"
        first=$ns
      else
        k -n "$ns" exec "$kind/$workload" -c "$container" -- cat "$TOKEN_PATH" >/dev/null ||
          fail 1 "cat of the token in $ns/$workload/$container failed"
      fi
      echo "  read: $ns/$workload/$container"
    done < <(j '.plants[] | "\(.namespace) \(.kind | ascii_downcase) \(.workload) \(.container)"')
    # shellcheck disable=SC2016 # a jq variable
    sa=$(j --arg ns "$first" '.serviceaccounts[] | select(.namespace == $ns) | .name')
    [ -n "$sa" ] || fail 1 "no decoy ServiceAccount in $first in decoys.yaml"
    use_token "$token" "system:serviceaccount:$first:$sa" "$first" ;;
  job)
    [ -n "$watched" ] || fail 1 "no watched Secret in decoys.yaml"
    k -n "${watched% *}" get secret "${watched#* }" -o name >/dev/null || fail 1 "get secret ${watched#* } failed"
    echo "  read: ${watched% *}/${watched#* } (name only)"
    job_file=$ROOT/$(j .drill_job)
    job=$(yq '.metadata.name' "$job_file")
    jns=$(yq '.metadata.namespace' "$job_file")
    k -n "$jns" delete job "$job" --ignore-not-found --wait=true >/dev/null
    k create -f "$job_file" >/dev/null || fail 1 "the drill Job was not created"
    i=0 state=""
    while :; do
      state=$(k -n "$jns" get job "$job" -o jsonpath='{.status.succeeded}/{.status.failed}')
      case "$state" in 1/*|*/1) break ;; esac
      i=$((i + 1))
      [ "$i" -lt 20 ] || break
      sleep "$POLL"
    done
    log=$(k -n "$jns" logs "job/$job" 2>/dev/null || true)
    k -n "$jns" delete job "$job" --ignore-not-found >/dev/null || true
    arn=$(grep -oE 'arn:aws:iam::[0-9]+:user/[A-Za-z0-9+=,.@_-]+' <<<"$log" | head -1 |
      sed -E 's/::[0-9]+:/::<account>:/' || true)
    [ "${state%%/*}" = 1 ] || fail 1 "the drill Job did not complete (want the decoy's ARN and AccessDenied for s3 ls)"
    echo "  use: $arn, s3 ls AccessDenied" ;;
  token)
    [ -n "$watched" ] || fail 1 "no watched Secret in decoys.yaml"
    token=$(k -n "${watched% *}" get secret "${watched#* }" -o jsonpath='{.data.token}' | base64 --decode) ||
      fail 1 "reading the token of ${watched#* } failed"
    [ -n "$token" ] || fail 1 "the token Secret ${watched#* } has no token"
    echo "  read: ${watched% *}/${watched#* }"
    sa=$(j '.serviceaccounts[0] | "\(.namespace):\(.name)"')
    use_token "$token" "system:serviceaccount:$sa" "${sa%%:*}" ;;
esac
token=""

# 5. The alert.
# shellcheck disable=SC2086 # one kind per word
want=$(printf '%s\n' $kinds | sort -u | tr '\n' ' ')
tries=$((wait_minutes * 60 / 15))
# The queries are variables: bash 3.2 mangles braces in a quoted string
# nested in "$(...)".
REAL="ALERTS{alertname=\"CanaryTokenTouched\", canary=\"$canary\", drill=\"false\"}"
DRILL="ALERTS{alertname=\"CanaryTokenTouched\", canary=\"$canary\", drill=\"true\", alertstate=\"firing\"}"
i=0 t_fire=""
while :; do
  [ "$(count "$REAL")" = 0 ] ||
    fail 5 "a drill=\"false\" CanaryTokenTouched of $canary fired: a touch outside the marker window"
  gateway=$((gateway + $(count "$GATEWAY")))
  firing=$(prom "$DRILL")
  got=$(jq -r '[.data.result[].metric.kind] | unique | .[]' <<<"$firing" | tr '\n' ' ')
  # shellcheck disable=SC2086 # one kind per word
  missing=$(comm -23 <(printf '%s\n' $want) <(printf '%s\n' $got) | tr '\n' ' ')
  if [ -z "${missing// /}" ]; then
    t_fire=$(date +%s)
    break
  fi
  i=$((i + 1))
  [ "$i" -lt "$tries" ] || fail 4 "CanaryTokenTouched{drill=\"true\"} without kind ${missing% } after $wait_minutes minutes"
  sleep "$POLL"
done

# 6. The notification.
i=0
while :; do
  gateway=$((gateway + $(count "$GATEWAY")))
  sent=$(value "$SENT")
  failed=$(value "$FAILED")
  [ "${failed%.*}" = "${failed0%.*}" ] || fail 6 "ntfy-urgent notifications failed: $failed0 -> $failed"
  [ "${sent%.*}" -gt "${sent0%.*}" ] && break
  i=$((i + 1))
  [ "$i" -lt 12 ] || fail 6 "ntfy-urgent sent no notification within 3 minutes of the alert"
  sleep "$POLL"
done
[ "$gateway" = 0 ] || fail 6 "GatewayDown fired during the run: the notification is not attributable"

echo "canary-drill: $canary PASS"
echo "  kinds: ${want% }"
jq -r --arg labels "$DETAIL_LABELS" '
  ($labels | split(" ")) as $l
  | .data.result[].metric
  | . as $m
  | "  \($m.kind): " + ([$l[] | select($m[.] != null) | "\(.)=\($m[.])"] | join(" "))' <<<"$firing" | sort -u
echo "  firing $((t_fire - t_touch)) s after the first touch"
echo "  ntfy-urgent: sent +$((${sent%.*} - ${sent0%.*})), failed +0"
