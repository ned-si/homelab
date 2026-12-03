# CanaryTokenTouched

`critical`, `category: security`, pages day and night: receiver
`ntfy-urgent`, no quiet hours, and no `scripts/maintenance-silence.sh`
target silences it. MITRE T1552 (unsecured credentials). Rule:
[`platform/kube-prometheus-stack/routes/canary-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/canary-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

A decoy credential was read, changed or used. The decoys
([`platform/canary-tokens/decoys.yaml`](../../../platform/canary-tokens/decoys.yaml))
look like real credentials and nothing legitimate touches them, so a touch
means someone is inside the cluster or holds a stolen credential.

The title says which:

- `DRILL CRITICAL: CanaryTokenTouched [<canary>]` (`drill="true"`): the
  touch came within 90 minutes of `scripts/canary-drill.sh <canary>`, which
  creates the marker ConfigMap `monitoring/canary-drill-<canary>`. The
  description starts with `DRILL (scripts/canary-drill.sh)`. A `DRILL` page
  while nobody runs a drill is real: check the marker (Confirm, step 1).
- `CRITICAL: CanaryTokenTouched [<canary>]` (`drill="false"`): real until
  proven otherwise.

Labels:

| Label | Values |
| --- | --- |
| `canary` | `kube-token` (a ServiceAccount token in `kube-system`), `pod-token` (the token file planted in the internet-facing app pods), `aws-key` (an AWS key beside the backup credentials) |
| `kind` | `read`: the decoy was returned or its file read; `write`: the decoy Secret was changed or deleted; `use`: a request authenticated with it |
| `user`, `verb`, `ref` | Kubernetes audit log: who, what, which object |
| `namespace`, `workload`, `binary`, `node` | Tetragon: the process that read the planted token file |
| `region`, `event_name`, `source_ip` | CloudTrail: the AWS call made with the decoy key |

A page repeats every hour while the touch is in its window (5 to 10
minutes for Kubernetes and Tetragon, 60 minutes for AWS), then resolves by
itself. Resolved does not mean handled.

## Confirm

1. A drill or not:

   ```sh
   kubectl -n monitoring get configmap -o name | grep canary-drill-
   kubectl -n monitoring get configmap canary-drill-<canary> -o jsonpath='{.metadata.creationTimestamp} {.data.by}{"\n"}'
   ```

   A drill: created within 90 minutes, `by` someone who is running one.

2. Every touch still in its window, with its labels:

   ```sh
   q 'ALERTS{alertname="CanaryTokenTouched", alertstate="firing"}'
   q 'canary:touches:active'
   ```

3. The event behind it, by source:

   - `user`, `verb`, `ref`: the audit tailer prints each matched audit event
     (metadata only, no values) on stdout, kept in SigNoz:
     `kubectl -n logging logs -l app.kubernetes.io/name=canary-audit --since=2h --prefix`.
     Read `sourceIPs`, `userAgent` and `user.username` of the event.
   - `binary`: Tetragon's export, as in [RuntimeEscapeToHost](RuntimeEscapeToHost.md#confirm),
     with `grep '"policy_name":"homelab-canary-files"'`. Read
     `process.binary`, `process.arguments`, `parent.binary`, `process.pod`.
   - `event_name`: CloudTrail event history, on the operator's Mac after
     `aws login --profile homelab`:
     `aws cloudtrail lookup-events --region <region> --lookup-attributes AttributeKey=Username,AttributeValue=ned-si-homelab-backups-admin`.

Never read a decoy to check it: that is another touch. Use
`scripts/canary-drill.sh` only.

## Fix

A real touch is a security incident: a credential is exposed.

- `pod-token` `read`: code runs in that pod. Keep the evidence (the export
  lines, `kubectl -n <namespace> logs <pod> --since=24h`,
  `kubectl -n <namespace> get pod <pod> -o yaml`), then stop the workload
  (`kubectl -n <namespace> scale <kind>/<workload> --replicas=0`; Argo CD
  self-heal restores it, so pause the app's Application first or follow
  with a PR) and rotate the real Secrets of that namespace.
- `use` or `write` of a Kubernetes decoy: someone holds a token or an
  identity that can write Secrets. The audit event's `sourceIPs` says from
  where; the identity that read the token earlier (another touch, or a bulk
  `get secrets -A`) says how. Revoke that identity, and rotate the decoy by
  deleting its token Secret under a drill marker
  (`scripts/canary-drill.sh <canary> --marker-only` first): Argo CD
  recreates it and the token controller writes a new token
  ([canary-tokens.md](../canary-tokens.md#rotation)).
- `aws-key` `use`: the key left the cluster (a backup, an etcd snapshot,
  the tofu state, the operator's Mac). Assume the Secrets next to it went
  too: rotate the real backup keys, then the decoy key with `tofu apply
  -replace` and a reseal.
- A false positive (a tool of ours touched a decoy): a PR to
  `platform/canary-tokens/decoys.yaml` and the configuration it drives,
  with the reason. Never a silence.

## After

A postmortem ([sre.md](../../sre.md#postmortems)): a credential was
exposed. After a drill, nothing: the drill script's output is the record.
