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
| `aws` | `aws-key`: `aws-cost-exporter` has its canary loop off (`aws_canary_configured` 0), no poll in which every region answered for 30 minutes, or no metrics at all (exporter down or not scraped), for 15 minutes |

A Tetragon agent that is down is `TetragonAgentMissing`, not this alert.

## Confirm

```sh
kubectl -n monitoring get configmap -o custom-columns=NAME:.metadata.name,CREATED:.metadata.creationTimestamp | grep canary-drill-
q 'CanaryDetectionBlind'
```

Expected while `drill-stale` fires: the canary's marker older than 100 days,
or missing.

For `aws`:

```sh
q 'aws_canary_configured'
q 'time() - aws_canary_last_success_timestamp_seconds'
q 'increase(aws_canary_poll_errors_total[1h])'
kubectl -n monitoring logs deploy/aws-cost-exporter --since=1h | grep -iE 'canary|LookupEvents|ListRegions'
```

Expected while it fires: `0`, over `1800`, or no answer at all; the error
counter names the region and the code (`AccessDeniedException`,
`ThrottlingException`, `timeout`, `network`).

## Fix

- `drill-stale`: run the drill, on a weekday between 08:00 and 21:00 UTC:
  `scripts/canary-drill.sh <canary>`. Exit 0 recreates the marker and
  resolves the alert within minutes. Any other exit code: the canary is
  broken; follow the message (the exit codes are in the script's header)
  and fix it with a PR before the next drill.
- `aws`, by cause:
  - no metrics: the exporter pod is down; `kubectl -n monitoring get pods
    -l app.kubernetes.io/name=aws-cost-exporter`, then its log.
  - configured `0`: the log says `canary loop off`. No AWS credentials
    (`platform/secrets/aws-exporter.sops.yaml` holds a `PENDING` value) or
    `CANARY_USER` missing in `platform/aws-exporter/deployment.yaml`.
  - `AccessDeniedException` in every region: the metrics user lost
    `cloudtrail:LookupEvents`; check `bootstrap/aws-backup/main.tf` and the
    last `tofu` apply.
  - errors in one region: AWS or the network; it resolves once a poll
    reads every region. A region that stays failing for hours: open an
    issue.
  Once the cause is fixed, the next poll (5 minutes) sets the timestamp
  and the alert resolves.
