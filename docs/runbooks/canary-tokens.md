# Canary tokens

Decoy credentials that nothing legitimate reads or uses: a touch pages
`CanaryTokenTouched` through `ntfy-urgent`, day and night
([alerts/CanaryTokenTouched.md](alerts/CanaryTokenTouched.md)). This
runbook drills a canary, responds to a touch, rotates or adds a decoy, and
lists what never to touch. Requirements:
[security](../../.kiro/specs/security/requirements.md), Requirement 10.

## Preconditions

- Monday to Friday, 08:00-21:00Z: `scripts/canary-drill.sh` refuses to run
  outside it (exit 2), so a drill never pages at night.
- The admin kubeconfig: the drill writes its marker in `monitoring` and
  execs into the planted pods. The read-only agent identity cannot.
- `kubectl`, `yq`, `jq` and `curl` on the Mac. Shell:
  [Before you start](alerts/README.md#before-you-start).

## The decoys

The list CI and the drill read is
[`platform/canary-tokens/decoys.yaml`](../../platform/canary-tokens/decoys.yaml).

| Canary | Decoy | Planted in | Touch seen by |
| --- | --- | --- | --- |
| `pod-token` | ServiceAccount `ops-admin` and its token Secret `ops-admin-token`, one per namespace, bound to nothing ([`components/canary-plant`](../../components/canary-plant/)) | the token path `/var/run/secrets/kubernetes.io/serviceaccount` of `immich-server`, `mealie`, `paperless`, `calibre-web`, `audiobookshelf`, `home-assistant`, `jellyfin`, `plex` and `seerr` | Tetragon, policy `homelab-canary-files`: a read of a file under the token path in a pod labelled `homelab.lilalala.com/canary: plant` (`kind="read"`) |
| `aws-key` | the access key of the IAM user `ned-si-homelab-backups-admin`, which has no policy ([`bootstrap/aws-backup`](../../bootstrap/aws-backup/main.tf)) | the Secret `backup-verify/s3-backup-admin`, beside the verifier's real `s3-backup` | `aws-cost-exporter`: CloudTrail event history, every enabled region, every 5 minutes; any event by the user (`kind="use"`, with `region`, `event_name`, `source_ip`) |

The token controller writes each token into its Secret in the cluster, so
git holds the Secret with no data. The AWS key exists in the tofu state and
in [`platform/secrets/s3-backup-admin.sops.yaml`](../../platform/secrets/s3-backup-admin.sops.yaml.example)
as SOPS ciphertext, sealed by `scripts/canary-aws-seal.sh`
([secrets.md](../secrets.md)). Names and places are public; values are not.

## Drill `pod-token`

1. Run the drill:

   ```sh
   export KUBECONFIG=<the admin kubeconfig>
   scripts/canary-drill.sh pod-token
   ```

   It recreates the marker ConfigMap `monitoring/canary-drill-pod-token`,
   waits until Prometheus sees it, runs `cat` on the token in every planted
   container, then uses the first plant's token for a SelfSubjectReview and
   a list of Secrets.

   Expected (about 2 to 6 minutes):

   ```text
     read: mealie/mealie/mealie
     ... one line per plant
     use: system:serviceaccount:mealie:ops-admin, SelfSubjectReview ok, list Secrets in mealie refused (403)
   canary-drill: pod-token PASS
     kinds: read
     read: namespace=mealie workload=mealie binary=/bin/cat node=<node>
     ... one series per plant
     firing <n> s after the first touch
     ntfy-urgent: sent +1, failed +0
   ```

   The binary is the image's `cat` (`/bin/cat`, `/usr/bin/cat` or busybox).

2. On the phone: `DRILL CRITICAL: CanaryTokenTouched [pod-token]`, priority
   5, the description starting with `DRILL (scripts/canary-drill.sh)`.

3. The alert resolves by itself 5 to 10 minutes after the reads; ntfy shows
   `DRILL Resolved: ...`.

If it differs:

| Exit | Meaning | Do |
| --- | --- | --- |
| 1 | a `cat` or a request failed, the token did not authenticate as the decoy, or it was allowed to list Secrets | a pod not Ready: wait and run again. A 200 on the list: someone bound the decoy; find and delete the binding (`kubectl get rolebindings,clusterrolebindings -A -o wide \| grep ops-admin`) |
| 3 | the marker did not reach Prometheus in 3 minutes | kube-state-metrics down: `kubectl -n monitoring get pods -l app.kubernetes.io/name=kube-state-metrics` |
| 4 | no `drill="true"` alert in 10 minutes | the policy is not loaded or a plant lost its label: Check, below |
| 5 | a `drill="false"` alert of `pod-token` fired | a touch outside the marker window: treat it as real ([alerts/CanaryTokenTouched.md](alerts/CanaryTokenTouched.md)) |
| 6 | no notification counted for `ntfy-urgent`, a failed one, or `GatewayDown` fired during the run | Alertmanager's log: `kubectl -n monitoring logs alertmanager-kube-prometheus-stack-alertmanager-0 -c alertmanager --since=30m` |

Check, read-only:

```sh
kubectl get tracingpolicy homelab-canary-files
for p in $(kubectl -n tetragon get pods -l app.kubernetes.io/name=tetragon -o name); do
  kubectl -n tetragon exec "$p" -c tetragon -- tetra tracingpolicy list | grep homelab-canary-files
done
kubectl get pods -A -l homelab.lilalala.com/canary=plant
```

Expected: the policy exists, each of the four agents lists it `enabled`,
and nine planted pods `Running`.

A drill older than 100 days, or none, raises `CanaryDetectionBlind`
(`reason="drill-stale"`): run the drill.

## Drill `aws-key`

1. Check the poll first, read-only (`q` from
   [Before you start](alerts/README.md#before-you-start)):

   ```sh
   q 'aws_canary_configured'
   q 'time() - aws_canary_last_success_timestamp_seconds'
   q 'aws_canary_regions_polled'
   q 'aws_canary_key_events'
   ```

   Expected: `1`, under `600` seconds, at least `17` regions, and no
   `aws_canary_key_events` series (no use in the last hour).

2. Run the drill:

   ```sh
   export KUBECONFIG=<the admin kubeconfig>
   scripts/canary-drill.sh aws-key
   ```

   It recreates the marker ConfigMap `monitoring/canary-drill-aws-key`,
   reads the decoy Secret by name (`-o name`, no value), then creates the
   Job [`canary-drill-aws-key`](../../platform/canary-tokens/drill/aws-key-job.yaml)
   in `backup-verify`. The Job runs `aws sts get-caller-identity` and
   `aws s3 ls` with the decoy key and passes only when the first prints
   the decoy's ARN and the second is denied. CloudTrail event history
   lags up to about 15 minutes, so the drill waits up to 40 minutes.

   Expected (about 10 to 30 minutes):

   ```text
     read: backup-verify/s3-backup-admin (name only)
     use: arn:aws:iam::<account>:user/ned-si-homelab-backups-admin, s3 ls AccessDenied
   canary-drill: aws-key PASS
     kinds: use
     use: region=eu-central-1 event_name=GetCallerIdentity source_ip=<the home WAN IP>
     use: region=eu-central-1 event_name=ListBuckets source_ip=<the home WAN IP>
     firing <n> s after the first touch
     ntfy-urgent: sent +1, failed +0
   ```

3. On the phone: `DRILL CRITICAL: CanaryTokenTouched [aws-key]`, priority 5.

4. The exporter's window is 60 minutes, so the alert resolves about an
   hour after the Job; ntfy shows `DRILL Resolved: ...`. The marker window
   is 90 minutes, so the resolve stays a drill.

If it differs:

| Exit | Meaning | Do |
| --- | --- | --- |
| 1 | the Job did not complete: no ARN, or `s3 ls` was allowed | `kubectl -n backup-verify logs job/canary-drill-aws-key` within 10 minutes. `s3 ls: allowed`: someone gave the decoy user a permission; remove it (`aws iam list-attached-user-policies`, `list-user-policies`, `list-groups-for-user` for the user) and run `tofu plan`. `get-caller-identity failed`: the sealed key is not the state's, reseal (Rotate, below) |
| 4 | no `drill="true"` alert in 40 minutes | the poll is blind: step 1, then `kubectl -n monitoring logs deploy/aws-cost-exporter --since=1h \| grep -i canary` |
| 5, 6 | as for `pod-token` | as for `pod-token` |

A failed drill Job does not page, and the automation dashboard leaves
`canary-drill-*` Jobs out of the restore tests.

## On a touch

Follow [alerts/CanaryTokenTouched.md](alerts/CanaryTokenTouched.md):
confirm it is not a drill, keep the evidence, stop the workload, rotate the
namespace's real Secrets. A `DRILL` page while nobody runs a drill is real.

## Rotate a decoy

`pod-token`, after a real touch or when its token may have been copied:
delete the token Secret under a marker, so the deletion and the rollout
page as `DRILL` if anything reads the token.

```sh
scripts/canary-drill.sh pod-token --marker-only
kubectl -n <namespace> delete secret ops-admin-token
```

Expected: Argo CD recreates the Secret within its sync interval and the
token controller writes a new token. The planted pods see the new token
when the kubelet refreshes the volume (about a minute). Then run the drill.

`aws-key`, after a real use or a scanner finding the key in plaintext
(a leak): the operator replaces the key by hand, reseals it and merges the
new file under a marker.

```sh
aws login --profile homelab --region eu-central-1
scripts/tofu.sh bootstrap/aws-backup apply -replace=aws_iam_access_key.canary
scripts/canary-aws-seal.sh --rotate
scripts/canary-drill.sh aws-key --marker-only    # before scripts/pr-merge.sh
```

Expected: `tofu` replaces one resource; the seal prints only the path.
Commit the file, set its date in `ci/secret-rotation.tsv`, merge, then run
the drill. The old key stops working at the apply.

## Add a plant

1. In the app's `kustomization.yaml`: the component
   `../../components/canary-plant` and a patch on the workload that adds the
   pod label `homelab.lilalala.com/canary: plant`, the volume
   `canary-token` (`secret`, `secretName: ops-admin-token`,
   `defaultMode: 420`, which is 0644) and its `readOnly` mount at
   `/var/run/secrets/kubernetes.io/serviceaccount` in the app container.
   Copy the patch of [apps/mealie](../../apps/mealie/kustomization.yaml).
   The pod must set `automountServiceAccountToken: false` and must not use
   the Kubernetes API.
2. In `decoys.yaml`: the namespace's ServiceAccount and Secret if new, the
   plant, and the rendered files in `allowed_refs`.
3. `task render`, then `python3 -m pytest tests/test_canary_tokens.py`.
4. Merge under a marker (`scripts/canary-drill.sh pod-token --marker-only`
   before `scripts/pr-merge.sh`), wait 30 minutes after the rollout with no
   `homelab-canary-files` event, then run the drill.

Why 0644: some apps run as uid 1000 without `fsGroup`; a stricter mode
denies their `open`, which never reaches the hook Tetragon watches, so the
read would not page.

## Never touch

Each of these pages the operator. No `get`, `describe`, `edit`, `delete`,
`exec ... cat` or use, not even to check them; `scripts/canary-drill.sh`
is the only tool that touches them.

- The Secret `ops-admin-token` and the ServiceAccount `ops-admin` in
  `immich`, `mealie`, `paperless`, `books`, `home`, `theater` and `seerr`.
- Any file under `/var/run/secrets/kubernetes.io/serviceaccount/` (or
  `/run/secrets/...`) inside a pod labelled
  `homelab.lilalala.com/canary: plant`: no `kubectl exec` that reads, lists
  with content, copies (`kubectl cp`) or archives it.
- The Secret `s3-backup-admin` in `backup-verify`, and the access key of
  the IAM user `ned-si-homelab-backups-admin`: no `envFrom` or
  `secretKeyRef` to it, no `aws` call with it, no `tofu output
  canary_access_key` except in `scripts/canary-aws-seal.sh`.
- The internal pentest ([pentest/runbooks/internal.md](../pentest/runbooks/internal.md))
  runs a pod in `theater`, a planted namespace: it starts under
  `scripts/canary-drill.sh pod-token --marker-only`, renewed every 60
  minutes.

Listing Secrets (`kubectl get secrets -A`, Headlamp, `scripts/status.sh`)
does not page: nothing watches API reads. Reading a decoy's value does not
page either, but it copies a credential out of the cluster: don't.
