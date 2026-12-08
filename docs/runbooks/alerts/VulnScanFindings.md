# VulnScanFindings

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/vuln-scan-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/vuln-scan-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

The newest `vuln-scan` run on `main` whose `Classify` step passed found, in
a dependency of the repository's own code, a fixable vulnerability that no
Renovate pull request covers, or a known exploited one in a component that
is not exposed. Its step `Untracked findings` ran, which it does only on
such a finding; the run itself stays green. Nothing is exploitable from the
internet today; the finding still has to be fixed within 60 days.

## Confirm

```sh
gh run list --repo ned-si/homelab --workflow vuln-scan.yaml --branch main -L 1
gh run view <run-id> --repo ned-si/homelab
```

Expected: the run's summary (or the artifact `vuln-scan`:
`gh run download <run-id> --repo ned-si/homelab -n vuln-scan`) lists each
finding under "Untracked findings" with its package, version, advisory,
fixed version and `<file>:<line>`.

## Fix

Within 60 days of the advisory ([dependencies.md](../../dependencies.md#finding-vulnerable-dependencies)),
in a pull request:

1. Bump the package past the fixed version in the file and line the summary
   names (a hash-pinned requirements file: regenerate it with its hashes).
2. Remove the dependency if nothing needs it.
3. Not affected (the vulnerable code is never called): a waiver under
   `waivers:` in `ci/vuln-scan.yaml` with exactly `id` (the advisory),
   `component`, `reason` and `expires` (an ISO date).

## Resolved when

The next classified run skips `Untracked findings`; the alert clears an
hour later.

## Links

- [observability.md: Vulnerability priority](../../observability.md#vulnerability-priority)
