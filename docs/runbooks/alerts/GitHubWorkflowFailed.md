# GitHubWorkflowFailed

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/github-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/github-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

The latest run on `main` of a watched workflow failed: `dashboard-publish`,
`dast`, `fuzz`, `image-provenance`, `jamulus-publish`, `portal-publish`,
`secret-age`, `site-publish`, `tailscale-policy` or `tofu`. The
github-exporter reads the result (panel "Latest run on main" on
Homelab / CI-CD). Nothing user-facing breaks: a failed publish leaves the
previous image running, a failed tailnet policy apply keeps the previous
policy, and the tofu guards never apply a plan that deletes, replaces or
forgets.

## Confirm

```sh
gh run list --repo ned-si/homelab --workflow <workflow>.yaml --branch main --limit 3
gh run view <run-id> --repo ned-si/homelab --log-failed | tail -40
```

## Fix

1. A transient failure (a registry or download reset): `gh run rerun <run-id> --failed`.
2. `secret-age`: rotate the secret the log names ([secrets.md](../../secrets.md)).
3. `tofu`: a guarded plan or a plan-only module with changes; apply by hand
   with `scripts/tofu.sh` ([bootstrap.md](../../bootstrap.md)).
4. `fuzz`: the run summary has the failing input; fix the parser in a PR.
5. Anything else: fix in a PR; the next run on main clears the alert.

## Resolved when

The next run of that workflow on `main` succeeds.

## Links

- [sre.md: Paging](../../sre.md#paging)
