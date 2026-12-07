# VulnScanNotRun

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/vuln-scan-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/vuln-scan-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

No completed `vuln-scan` run on `main` started in the last 36 hours, or
Prometheus has no `github_workflow_last_complete_run_timestamp_seconds` for
it. The workflow runs four times a day, so either GitHub stopped scheduling
it (GitHub disables schedules of inactive repositories) or github-exporter
stopped publishing. The class alerts cannot see new findings meanwhile.

## Confirm

```sh
gh workflow view vuln-scan.yaml --repo ned-si/homelab
gh run list --repo ned-si/homelab --workflow vuln-scan.yaml --branch main -L 3
kubectl -n monitoring get pods -l app.kubernetes.io/name=github-exporter
q 'time() - github_workflow_last_complete_run_timestamp_seconds{workflow="vuln-scan"}'
```

Expected while it fires: the workflow disabled or no recent run, or a
github-exporter pod not Running, or an age over 129600 seconds (or
nothing).

## Fix

1. Workflow disabled: `gh workflow enable vuln-scan.yaml --repo ned-si/homelab`.
2. Run one now: `gh workflow run vuln-scan.yaml --repo ned-si/homelab`.
3. github-exporter down or erroring: `kubectl -n monitoring logs deploy/github-exporter | tail -20`;
   a GitHub rate limit (HTTP 403) clears by itself within the hour.

## Resolved when

`gh run list` shows a completed run on `main` and the age query is under
129600 seconds; the alert clears within 30 minutes.

## Links

- [observability.md](../../observability.md): the github-exporter row
- [dependencies.md: Finding vulnerable dependencies](../../dependencies.md#finding-vulnerable-dependencies)
