# LogPipelineDiscarding

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/vector.yaml`](../../../platform/kube-prometheus-stack/routes/vector.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

For an hour the Vector agents have been discarding log events inside Vector:
a transform dropping them, or a full sink buffer once a sink exists.

## Confirm

```sh
q 'sum by (component_id, node) (increase(vector_component_discarded_events_total[15m])) > 0'
kubectl -n logging get pods -o wide
```

Expected while it fires: one or more `component_id` rows naming the component.

## Fix

1. A transform discarding: `kubectl -n logging logs ds/vector --tail=50` names
   the component and the error; fix the VRL in `platform/vector/values.yaml`
   in a pull request.

## Resolved when

`q 'sum(increase(vector_component_discarded_events_total[15m]))'` returns 0
for 15 minutes; the alert clears.

## Links

- [observability.md: Logs](../../observability.md#logs)
