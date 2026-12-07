# OutsideProbeBlind

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/slo.yaml`](../../../platform/kube-prometheus-stack/routes/slo.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

The platform figure ([docs/sre.md](../../sre.md#service-level)) has stopped
learning. For an hour, one of these was true:

| Series | Cause |
| --- | --- |
| no `outside_probe_source_up` | `outside-probe-exporter` is down or not scraped |
| `outside_probe_source_up` 0 | the exporter cannot read the healthchecks.io check: the key is `PENDING`, revoked or wrong, or healthchecks.io is unreachable from the cluster |
| no `outside_probe_last_round_timestamp_seconds` | the reads work but the check `homelab-outside` was never pinged: the function's ping URL is wrong or missing |
| `time() - outside_probe_last_round_timestamp_seconds` over `slo:platform_freshness_bound:seconds` (720) | the rounds stopped: the schedule or the function in AWS, or every ping failing |

Nothing a user sees is broken. The platform figure holds the state of the
last round, and after an hour without a successful read it disappears from
Grafana and the public dashboard ("No data"). The outage the outside probe
would have measured is still paged by `GatewayDown` while the cluster can
see it, and by the heartbeat while it cannot.

## Confirm

```sh
q 'outside_probe_source_up'
q 'outside_probe_source_configured'
q 'time() - outside_probe_last_read_timestamp_seconds'
q 'time() - outside_probe_last_round_timestamp_seconds'
kubectl -n monitoring logs deploy/outside-probe-exporter --since=1h
```

Expected while it fires: one of the four causes above. The exporter logs
one `error` line per failed read with the step (`checks` or `flips`), the
exception class and the HTTP status; it never logs the key or a URL.

The check itself: healthchecks.io, project of the heartbeat, check
`homelab-outside`. Its status, "Last Ping" and the ping log show whether
rounds arrive; each ping's body reads `up 0/12 lag 3s` (state, failed
names over names, lag behind the slot).

## Fix

- Exporter absent: `kubectl -n monitoring get pods -l
  app.kubernetes.io/name=outside-probe-exporter`, then its events and log.
  Argo CD Application `outside-probe`.
- Source down, `outside_probe_source_configured` 0: the Secret
  `monitoring/outside-probe` holds `PENDING`. Put
  `HEALTHCHECKS_READONLY_KEY` in `secrets.local.env` and seal it
  ([docs/secrets.md](../../secrets.md)).
- Source down with a key: the log's HTTP status says which. `401` or
  `403`: the read-only key was revoked; create a new one in the project's
  Settings, API Access, and seal it. `429`, `5xx` or a timeout:
  healthchecks.io; it resolves at the next good read (5 minutes).
- No round ever recorded: the ping URL in the Actions secret
  `OUTSIDE_PROBE_PING_URL` does not match the check. Set it again from
  the check's page (`gh secret set OUTSIDE_PROBE_PING_URL --repo
  ned-si/homelab`, value on stdin) and re-run the `tofu` workflow on
  `main`.
- Rounds stopped: with the homelab account's credentials, read the
  function's log, `/aws/lambda/homelab-outside-probe` in CloudWatch Logs
  (eu-central-1). `ping failed, round not recorded` lines: healthchecks.io
  refused or was unreachable from AWS. No line at all: the schedule
  `homelab-outside-probe` is disabled or gone, or the function fails
  before logging (its `Errors` metric); the last `tofu` run on `main`
  says whether the module drifted.

The check must keep no integration (no ntfy): Alertmanager is the only
paging path ([docs/decisions.md](../../decisions.md)). Look at the check's
Notifications tab while you are there; the read-only key cannot see it.

Once rounds arrive and reads succeed, the alert resolves at the next
evaluation.
