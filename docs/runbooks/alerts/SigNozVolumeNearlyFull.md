# SigNozVolumeNearlyFull

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/signoz-trial.yaml`](../../../platform/kube-prometheus-stack/routes/signoz-trial.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

A SigNoz volume, almost always ClickHouse's
`data-volumeclaim-template-chi-signoz-clickhouse-cluster-0-0-0`, has been over
85% full for 30 minutes. It holds logs only, disposable and not backed up. When
it is full, ingestion stops and [LogPipelineDiscarding](LogPipelineDiscarding.md)
follows; no user-facing app is affected, so it does not page
(`PersistentVolumeNearlyFull` skips namespace `signoz`).

## Confirm

```sh
q 'kubelet_volume_stats_available_bytes{namespace="signoz"} / kubelet_volume_stats_capacity_bytes{namespace="signoz"}'
kubectl -n signoz exec chi-signoz-clickhouse-cluster-0-0-0 -c clickhouse -- clickhouse-client -q "SELECT database, name, formatReadableSize(total_bytes) FROM system.tables ORDER BY total_bytes DESC LIMIT 10"
kubectl -n signoz exec chi-signoz-clickhouse-cluster-0-0-0 -c clickhouse -- clickhouse-client -q "SELECT partition, formatReadableSize(sum(bytes_on_disk)) FROM system.parts WHERE table='logs_v2' AND active GROUP BY partition ORDER BY partition"
```

Expected: `signoz_logs.logs_v2` the largest table, one partition per day.

## Fix

1. Log partitions older than the 15-day retention still there: ClickHouse
   drops them in its next TTL merge; wait a day.
2. `system.*_log_<N>` tables: leftovers of a TTL change, drop them
   ([observability.md: ClickHouse system logs](../../observability.md#clickhouse-system-logs)).
3. A source suddenly louder (one partition several times the others): find it
   by `resources_string['k8s.namespace.name']` and filter it in
   `platform/vector/values.yaml`.
4. Steady growth at retention: grow the PVC (`iscsi` allows expansion) or
   shorten the logs retention in the SigNoz UI.

## Resolved when

The volume is below 85% used; the alert clears.

## Links

- [observability.md: SigNoz](../../observability.md#signoz)
- [PersistentVolumeNearlyFull](PersistentVolumeNearlyFull.md)
