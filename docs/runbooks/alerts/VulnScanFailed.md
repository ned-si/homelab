# VulnScanFailed

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/vuln-scan-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/vuln-scan-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

A step of the newest completed `vuln-scan` run on `main`, other than the two
class steps, concluded neither `success` nor `skipped`: the run failed,
timed out (30 minutes) or was cancelled before it could classify. The class
alerts keep the findings of the last run that classified, so nothing known
is lost; new findings are not seen until a run passes.

## Confirm

```sh
gh run list --repo ned-si/homelab --workflow vuln-scan.yaml --branch main -L 1
gh run view <run-id> --repo ned-si/homelab --log-failed | tail -40
```

Expected: the failed step (`Scan`, `Classify`, setup, or `(run)` for a run
that never started) and its last lines.

## Fix

1. OSV, KEV or GitHub API errors (HTTP 5xx, timeouts, rate limit): an
   outage. Wait for the next run (01:23, 07:23, 13:23, 19:23 UTC).
2. An inventory error (`vuln-scan: <file>:<line>: <reason>`): a manifest the
   scanner cannot read safely, such as a `-r` line or a `>=` provider
   constraint without a lock file. Fix that file in a pull request, or
   `scripts/ci/vuln_scan.py` when the format is valid.
3. A canary failure (an expected advisory missing from
   `tests/fixtures/vuln-scan/canary/`): a scanner went blind (a changed OSV
   response, a broken `govulncheck`). Fix the scanner; until then a run
   without findings proves nothing.
4. Run it again once fixed: `gh workflow run vuln-scan.yaml --repo ned-si/homelab`.

## Resolved when

The next run on `main` has every other step `success` or `skipped`; the
alert clears within 30 minutes (github-exporter reads every 15 minutes).

## Links

- [dependencies.md: Finding vulnerable dependencies](../../dependencies.md#finding-vulnerable-dependencies)
