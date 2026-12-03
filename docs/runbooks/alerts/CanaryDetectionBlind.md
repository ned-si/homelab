# CanaryDetectionBlind

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/canary-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/canary-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

A canary token cannot be trusted to page: nothing has proved it recently,
or its detection source is gone. The `reason` label says which, and a
missing metric fires it rather than hiding it.

| `reason` | Fires when |
| --- | --- |
| `drill-stale` | the canary named in `canary` has no drill marker (`monitoring/canary-drill-<canary>`) younger than 100 days, or none at all, for 15 minutes |

A Tetragon agent that is down is `TetragonAgentMissing`, not this alert.

## Confirm

```sh
kubectl -n monitoring get configmap -o custom-columns=NAME:.metadata.name,CREATED:.metadata.creationTimestamp | grep canary-drill-
q 'CanaryDetectionBlind'
```

Expected while `drill-stale` fires: the canary's marker older than 100 days,
or missing.

## Fix

- `drill-stale`: run the drill, on a weekday between 08:00 and 21:00 UTC:
  `scripts/canary-drill.sh <canary>`. Exit 0 recreates the marker and
  resolves the alert within minutes. Any other exit code: the canary is
  broken; follow the message (the exit codes are in the script's header)
  and fix it with a PR before the next drill.
