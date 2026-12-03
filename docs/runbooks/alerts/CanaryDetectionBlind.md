# CanaryDetectionBlind

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/canary-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/canary-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

A canary token cannot be trusted to page: nothing has proved it recently,
or its detection source is gone. The `reason` label says which, and a
missing metric fires it rather than hiding it.

| `reason` | Fires when |
| --- | --- |
| `audit` | the audit tailer `logging/canary-audit` is not up on all three control planes (no target at all counts), or, with `node`, reads no audit events on that node, for 15 minutes: a Kubernetes touch of a decoy would not page |
| `drill-stale` | the canary named in `canary` has no drill marker (`monitoring/canary-drill-<canary>`) younger than 100 days, or none at all, for 15 minutes |

A Tetragon agent that is down is `TetragonAgentMissing`, not this alert.

## Confirm

```sh
q 'CanaryDetectionBlind'
```

`audit`:

```sh
kubectl --request-timeout=10s -n logging get ds canary-audit
kubectl --request-timeout=10s -n logging get pods -l app.kubernetes.io/name=canary-audit -o wide
kubectl --request-timeout=10s -n logging logs -l app.kubernetes.io/name=canary-audit --since=1h --prefix | grep -v '"canary"' | tail -20
q 'up{job="canary-audit"}'
q 'sum by (node) (rate(vector_component_received_events_total{job="canary-audit", component_id="audit"}[10m]))'
```

Expected while it fires: fewer than 3 pods Ready, a target at 0, or a node
with a rate of 0; the log names the cause (`Permission denied` on
`/var/log/audit/kube`, a config error).

`drill-stale`:

```sh
kubectl -n monitoring get configmap -o custom-columns=NAME:.metadata.name,CREATED:.metadata.creationTimestamp | grep canary-drill-
```

Expected: the canary's marker older than 100 days, or missing.

## Fix

- `audit`: a pod not Ready or crash-looping: its log says why; a config
  error is fixed in `platform/canary-tokens/audit/vector.yaml` with a PR
  (`scripts/ci/vector-validate.sh --canary-audit` checks it). `Permission
  denied` on the audit directory: Talos changed its owner, mode or SELinux
  label (`talosctl -n <node-ip> ls -l /var/log/audit/kube`); the pod's
  `runAsUser` follows the owner. Up but a rate of 0: delete that pod; the
  DaemonSet recreates it and it reads from the end of the files. Then check
  the drill still passes ([canary-tokens.md](../canary-tokens.md)).
- `drill-stale`: run the drill, on a weekday between 08:00 and 21:00 UTC:
  `scripts/canary-drill.sh <canary>`. Exit 0 recreates the marker and
  resolves the alert within minutes. Any other exit code: the canary is
  broken; follow the message (the exit codes are in the script's header)
  and fix it with a PR before the next drill.
