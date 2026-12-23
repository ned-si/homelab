# SRE policy

What the homelab promises its users, how much unreliability it may spend, and
what happens when it spends too much. The numbers and triggers on this page
are fixed and read from Prometheus; nobody, human or agent, decides them case
by case. How they are measured and alerted on is in
[observability.md](observability.md#slos).

## Service level

The self-SLA is the SLO: one number, 99.5% availability over a rolling 30
days, per user-facing app and for the platform as a whole. There is no
penalty and no separate, looser contractual figure; a second number would
only be a second thing to watch.

| App (`app` label) | Service | Tier |
| --- | --- | --- |
| `platform` | The homelab reachable from the internet (the outside probe) | 0 |
| `auth` | Keycloak | 1 |
| `media` | Immich | 1 |
| `archive` | Paperless-ngx | 1 |
| `syncthing` | Syncthing UI | 1 |
| `cook` | Mealie | 2 |
| `cinema` | Jellyfin | 2 |
| `theater` | Plex and the *arr apps | 2 |
| `watch` | Plex (`watch.lilalala.com/identity`) | 2 |
| `homelab` | The public dashboard, `homelab.nedsi.io` | 2 |
| `techradar` | The tech radar, `techradar.nedsi.io` | 2 |
| `charts` | The drum charts, `charts.nedsi.io` | 2 |
| `wishlist` | Seerr, the request app | 2 |

Argo CD and Grafana are tools for the operator and carry no SLO. The
household portal (`lilalala.com`) carries none either: it is a page of
links, and every app stays reachable at its own name without it. The
Observability figure of the homelab dashboard (`app="observability"`, the
mean of the Grafana, Prometheus and Alertmanager probes) is
display-only: it has the same recording rules but no target and no alert.

Jamulus carries no SLO: availability is measured by `blackbox-public`,
which has no UDP prober, and the public path exists only while the operator
keeps the router rule, so a public figure would measure his switch.
Sessions are by appointment; `JamulusDown` (review) is the signal.

- Availability of an app: the share of public blackbox probes (job
  `blackbox-public`, every 30 seconds) that succeed. The probes run inside
  the cluster against the public names through NAT loopback.
- Unmeasured time counts as down. A probe scrape that returned nothing
  (`up` 0) is a failed probe, and so is every probe missing between two
  consecutive public probe scrapes more than 2 minutes apart (Prometheus
  dead, stuck or not scraping): the gap less one probe interval. The probes,
  Prometheus and the NAS that holds its data share the house's failure
  domains, so an outage of the LAN, the NAS, the cluster or the power stops
  the measurement instead of failing it. This applies from the deploy of
  the rules, whose recorded series start empty then: earlier gaps, the
  2026-12-06 outage included, do not count, by decision. A gap counts
  against every app, also one whose probes started after it, while the gap
  is in the window.
- The cost: each Prometheus reschedule over 2 minutes (a node reboot, an
  upgrade) charges every app 2 to 5 minutes, 1% to 2% of its monthly budget,
  and planned work that stops Prometheus spends every app's budget even
  when the apps ran. A Prometheus restart loop (a 3-minute gap every 4
  minutes) keeps every app's error at 0.75 and pages
  `SLOErrorBudgetBurnFastPersistent` once per app after 30 minutes.
- Availability of the platform: the share of time the homelab answered
  from the internet. An AWS Lambda function probes the public names of the
  apps above, except `theater` and `wishlist`, every 5 minutes from outside
  the house; a round is down when half or more of the names fail, the
  threshold of `GatewayDown`. The platform figure counts from its first
  round and holds the last round's state while the outside probe is silent
  ([observability.md](observability.md#outside-probe)). It sees what the
  per-app figures cannot: an outage of the WAN link, the router's port
  forwards or the public DNS alone.
- Error budget: 0.5% of 30 days, about 3.6 hours a month per app and for
  the platform.
- Everything counts: planned work, power cuts, upstream bugs. No exclusions,
  so the budget never needs an argument about what counted.

## Latency

An internal objective, not part of the self-SLA or the error-budget policy:
99% of each app's public probes succeed within its threshold over 30 days, a
budget of 1% (about 7 hours a month). A failed probe counts as slow.

| App | Threshold | p95 at the choice |
| --- | --- | --- |
| `auth` | 0.25 s | 0.073 s |
| `media` | 0.25 s | 0.065 s |
| `archive` | 0.25 s | 0.098 s |
| `syncthing` | 0.25 s | 0.066 s |
| `cook` | 0.25 s | 0.106 s |
| `cinema` | 0.25 s | 0.074 s |
| `theater` | 0.25 s | 0.069 s |
| `watch` | 0.25 s | 0.071 s (30 probes, 2026-11-23) |

A threshold is the smallest of 0.25, 0.5, 1, 2 and 5 s that is at least twice
the app's p95 probe duration, from `scripts/slo-latency-thresholds.sh`
([observability.md](observability.md#slos)), and is committed as a static
value. It changes only in a pull request that carries the script's output.
The p95 above covers the 3.2 days of probe data Prometheus held on
2026-10-16; rerun the script once 14 days exist. The state is
`slo:latency_budget_remaining:ratio_rate30d{app="<app>"}`. A slow burn that
lasts a day pages (`SLOLatencyBudgetBurnSlowPersistent`); an availability
burn of the same app silences the latency alerts, so one outage notifies once.

## RPO

| Data | RPO (promised) | What runs today |
| --- | --- | --- |
| Postgres (all CloudNativePG clusters) | 24 h | continuous WAL archiving, a segment at least every 5 minutes, plus a daily base backup |
| Files (Immich originals, Paperless, Syncthing, app configs) | 24 h | nightly restic to S3; Immich also to the NAS |
| Cluster state | last merged commit | git; etcd snapshots before risky changes |
| Media library | none | not backed up; re-acquirable by design |

The measure of the 24 h promise is the backup-freshness SLO: every restic
backup CronJob and every CloudNativePG cluster has a successful backup younger
than 26 hours 99% of the time over 30 days
(`slo:backup_freshness:ratio_rate30d{kind, namespace, target}`,
[backups.md: Freshness](backups.md#freshness)). A restic target stale for 15
minutes pages `BackupNotFresh`.

Details, schedules and rehearsed restores: [backups.md](backups.md#rpo-and-rto).

## RTO per tier

| Tier | What | RTO, service fault | RTO, restore from backup |
| --- | --- | --- | --- |
| 0 | Nodes and etcd, Cilium and the Gateway, NAS storage, Argo CD, cert-manager | 4 h ([runbooks/cold-start.md](runbooks/cold-start.md)) | 24 h: rebuild from git ([bootstrap.md](bootstrap.md)), not rehearsed end to end |
| 1 | `auth`, `media`, `archive`, `syncthing` | 4 h | 24 h, data back to the RPO |
| 2 | `cook`, `cinema`, `theater`, `watch`, `homelab`, `wishlist` | 72 h | 72 h |

A service fault is anything fixed without restoring data: a revert, a pod or
node restart, a configuration fix. Tier 1 waits for tier 0; tier 2 waits for
both. A dead Turing Pi 2 board is outside these RTOs: every tier is down for
the lead time of a new board, with no data lost
([cold-start.md](runbooks/cold-start.md#the-board-is-dead)). The full Immich library restore (about 256 GiB) is not rehearsed; at the
rate of the sampled restore it fits in the tier 1 RTO.

## Error-budget policy

The state of each budget is
`slo:error_budget_remaining:ratio_rate30d{app="<app>"}`: 1 is the whole
budget left, 0 is spent, negative is the SLO missed. Read it:

```sh
kubectl -n monitoring port-forward svc/kube-prometheus-stack-prometheus 9090:9090 > /dev/null 2>&1 &
PF=$!
sleep 3
curl -s -m 10 http://localhost:9090/api/v1/query \
  --data-urlencode 'query=slo:error_budget_remaining:ratio_rate30d' |
  jq -r '.data.result[] | "\(.metric.app) \(.value[1])"'
kill "$PF"
```

Expected: one line per app in the table above, plus `observability` and
`platform`, for example `cook 0.97`. No `platform` line: the outside probe
has not been read for an hour (`OutsideProbeBlind`).

| State | Condition | What changes |
| --- | --- | --- |
| Healthy | remaining ≥ 0.25 | nothing |
| At risk | 0 < remaining < 0.25 | the next agent pass starts with that app's open reliability items; other work continues |
| Exhausted | remaining ≤ 0 | reliability-only for that app (below) |

While a budget is exhausted:

- The agent pass works only on reliability for that app: the cause of the
  burn, the postmortem's action items, probes, resources, alerts, runbooks.
  New features, new hostnames and configuration changes for that app wait.
- Renovate automerge continues, for that app too. Updates are small, gated by
  CI and reverted automatically when they break a deploy
  ([decisions.md](decisions.md#automatic-rollback)); freezing them would hold
  back security fixes and make the next update bigger. There is no human gate
  ([decisions.md](decisions.md#no-human-gates)).
- Security fixes are never held.
- Other apps are not affected. A cluster-wide outage exhausts every budget,
  and then the whole agent pass is reliability work, as intended.
- The platform's budget exhausted: the agent pass works on tier 0
  reliability (the WAN path, the Gateway, the nodes, the NAS). The platform
  has no burn alert: `GatewayDown` pages while the cluster can see the
  outage, the heartbeat while it cannot.

The state ends on its own when the value is above 0 again. Nobody declares
it over.

If an app is exhausted on the 1st of two consecutive months, its SLO is
reviewed in one pull request that changes this page and
`platform/kube-prometheus-stack/routes/slo.yaml` together: either the app gets
a design change that removes the cause, or its target is lowered on purpose.

## Paging

A notification (ntfy) means a person has to act now: a page is urgent and
actionable. What a person must fix but not today waits on the Homelab /
Alerts dashboard (`/d/homelab-alerts`) without any notification, digest
included. What automation handles (a pod restart, an auto-rollback, a Talos
upgrade, a node power-cycled by node-autorecover, a pod recreated by iscsi-autorecover, a corrected drift, a Renovate automerge, a burn that ends by itself)
notifies nobody: it is visible on the Alerts dashboard and on the Homelab /
Automation dashboard. One root cause sends one notification.

Every alert of a homelab PrometheusRule carries one of three labels, and CI
fails a rule without it (`scripts/ci/alertmanager-test.sh`):

| Class | Label | Who acts, when | Goes to |
| --- | --- | --- | --- |
| PAGE | `action: human` | a person, now | ntfy |
| ALERT | `action: review` | a person, within days | the Alerts dashboard only |
| INFO | `action: auto` | automation | the Alerts and Automation dashboards only |

The kube-prometheus-stack chart rules have no label: they are INFO unless
named in the PAGE table. The tuppr chart's rules are off; ours carry the label. An alert that needs no person and that no
automation handles is deleted, not kept as INFO.

PAGE, grouped by alert name (the persistent burns by app); repeated every
4 h while critical, every 24 h otherwise:

| Why a person, now | Alerts |
| --- | --- |
| Automation gave up or failed | `ArgoCDAppStillDegraded` (Degraded for 30 min: auto-rollback refused, skipped by the outage guard, or its revert failed), `ArgoCDAppStillProgressing` (an app of any project, SigNoz on trial excepted, Progressing for 1 h: an image that cannot be pulled, a pod never Ready; it also holds tuppr's health gate), `ArgoCDSyncStuck` (OutOfSync 30 min after a failed sync), `TalosUpgradeFailed`, `TalosUpgradeNodeFailed`, `TalosUpgradeStuck` (a node cordoned or NotReady off the target version for 30 min, a failed upgrade Job, a node rebooted on the old version, a node upgrade unfinished after 45 min; never a run waiting on its health checks), `KubernetesUpgradeFailed`, `KubernetesUpgradeStuck`, `TupprOperatorAbsent` (30 min), `TalosConfigDrift` (nothing applies Talos config), `PodStuckNotRunningLongTerm` (6 h), `PodSecurityEnforceDenied` (Pod Security admission keeps rejecting a controller's or an operator's Pods), `KyvernoDenied` (a Kyverno policy in Deny keeps rejecting them; no namespace label, so a namespace silence does not mute it), `NASiSCSITargetOpen` (an iSCSI target open to the LAN for 1 h: `nas-iscsi-guard` failed), `QBittorrentStallUnrecovered` (qBittorrent's downloads stalled at every `qbittorrent-watchdog` check for 1 h: its restarts did not bring them back or failed), `NodeAutorecoverGaveUp` (a node down that `node-autorecover` will not power-cycle again: 2 cycles in 24 h, not Ready 10 min after one, or a power-on the BMC did not confirm; [node-autorecover.md](runbooks/node-autorecover.md)), `ISCSIAutorecoverGaveUp` (a pod on a dead iSCSI mount that `iscsi-autorecover` will not recreate: 2 recreates in 24 h, or no controller), `ISCSIMountsDeadUnrecovered` (dead iSCSI mounts for 90 min; [iscsi-autorecover.md](runbooks/iscsi-autorecover.md)) |
| Backups | `BackupLockBroken` (old versions deletable), `BackupNotFresh` (a restic CronJob without a success in 26 h), `BackupVerifyFailed`, `CNPGBackupFailed`, `CNPGBaseBackupTooOld`, `CNPGWALArchivingFailing`, `CNPGWALArchiveLag`, `CNPGMetricsAbsent`, `KubeJobFailed` of a `*-backup-*` Job |
| The physical world | `HomelabNodeDown` (NotReady 15 min; held while a fresh `node-autorecover` run handles the node), `HomelabNASDown` (unreachable 10 min: press the NAS power button), `etcdInsufficientMembers`, `etcdNoLeader`, `NodeFilesystemReadOnly`, `NodeEmmcEndOfLife`, `NASPoolUnhealthy`, `NASPoolDeviceNotOnline`, `NASPoolDeviceErrors`, `NASDiskHot`, `LANDeviceUnreachable` |
| Capacity about to run out (nothing grows a volume) | `PersistentVolumeNearlyFull`, `PersistentVolumeCriticallyFull`, `PrometheusTsdbVolumeNearlyFull`, `NodeFilesystemNearlyFull`, `NodeFilesystemCriticallyFull`, `NASPoolCriticallyFull` |
| Expired credentials and accounts | `CertificateExpiringSoon` (a renewal failed), `CertificateExpiringVerySoon`, `CertificateNotReady`, `NASExporterFailing` (an API key revoked) |
| A user-facing burn that outlasted remediation | `SLOErrorBudgetBurnFastPersistent` (still failing after 30 min), `SLOErrorBudgetBurnSlowPersistent` (a slow burn for a day), `SLOLatencyBudgetBurnSlowPersistent` (up but slow for a day), `PaperlessIngestFailing` (no upload findable for 13 h) |
| Monitoring went blind | `SLOProbesAbsent`, `SLOTargetProbeAbsent`, `KubeStateMetricsAbsent`, `NodeExporterAbsent`, `CertManagerMetricsAbsent`, `ArgoCDMetricsAbsent`, `NASExporterAbsent`, `AlertmanagerNotificationsFailing`, `AlertmanagerHasNoReceiverConfigured` |
| Security | any `critical` alert labelled `category: security`: the runtime detections `RuntimeEscapeToHost` (T1611), `RuntimePrivilegeEscalation` (T1068), `RuntimeKernelModuleLoad` (T1547.006), `RuntimeUnexpectedBPF` (T1014), each outside its allowlist in `platform/kube-prometheus-stack/routes/tetragon-alerts.yaml`; `RuntimeBlocked` (T1611, T1547.006), any event of an enforcing policy in `platform/tetragon/enforce/`, which inhibits the technique alert of the same event; `CanaryTokenTouched` (T1552), a decoy credential read, changed or used, `DRILL` in the title during a drill, through quiet hours; `VulnScanKnownExploited` (warning: quiet hours, repeated daily), a dependency of our own code known exploited (CISA KEV) in an exposed component, or malicious anywhere ([dependencies.md](dependencies.md#finding-vulnerable-dependencies)); `OwnImageKnownExploited` (warning: quiet hours, repeated daily), a fixable known exploited (CISA KEV) CVE in one of our own `ghcr.io/ned-si/` images running in an exposed namespace ([observability.md](observability.md#vulnerability-priority)) |
| Heartbeat | `Watchdog`, to healthchecks.io every 5 minutes; healthchecks.io notifies ntfy when it stops |

ALERT (`action: review`): a person must act, but days of delay cost nothing
a user sees. Alertmanager routes them to the `null` receiver; the Alerts
dashboard lists them with their runbook:

| Why it can wait | Alerts |
| --- | --- |
| A check or a metric went stale (the thing it checks still works) | `BackupVerifyStale` (8 d), `BackupVerifyDataStale` (36 d), `PaperlessRestoreStale` (35 d), `BackupVerifyMissing`, `CNPGRestoreTestMissing` (8 d), `BackupLockCheckStale`, `CNPGBackupMetricsMissing`, `TalosDriftCheckStale`, `VulnEnrichmentStale`, `KyvernoReportsStale`, `LANInventoryFailing`, `LANInventoryAbsent`, `HubbleCertRenewalStale` (130 d), `HomelabDashboardSnapshotStale` (48 h), `NASSnapshotJanitorStale` (2 d), `QBittorrentCleanupStale` (1 h 30), `QBittorrentWatchdogStale` (1 h), `NodeAutorecoverStale` (1 h, or its off switch on), `NodeAutorecoverBMCDown` (1 h: no node is power-cycled until it can use the BMC), `NodeAutorecoverBlind` (30 min: a Ready node its runs cannot reach, or a control plane whose etcd they cannot read, blocks every cycle), `VulnScanNotRun` (no vulnerability scan on `main` in 36 h), `VulnScanFailed` (the latest scan failed before it classified; the class alerts keep the last classified run) |
| Drift self-heal does not clear (the apps run as before) | `ArgoCDAppStillOutOfSync` (OutOfSync for 3 h: usually objects a `prune: false` Application keeps after a chart upgrade) |
| Slow capacity or wear | `PersistentVolumeFillingUp`, `NodeFilesystemInodesNearlyFull`, `PrometheusRetentionCutBySize`, `NodeEmmcWearHigh`, `NASPoolNearlyFull`, `NASPoolFillingUp`, `NASPoolForecast85`, `NASScrubOverdue`, `NASSnapshotsPastExpiry` |
| Observability only, no user impact | `HubbleRelayPeersNotReady`, `HubbleRelayAbsent`, `LogPipelineDiscarding`, `TetragonAgentMissing`, `CanaryDetectionBlind` (a canary not drilled in 100 days), `OutsideProbeBlind` (no fresh outside round or no read of it for an hour) |
| Quality, not an outage | `PaperlessIngestSlow`, `ArrIndexersFailing`, `QBittorrentQueueStuck` (nothing downloaded for 12 h with downloads queued: the stale-download cleanup did not clear it), `QBittorrentImportReview` (a complete download left for a person for 24 h: the import pass would neither import nor reject it), `VulnScanFindings` (a vulnerability in our own dependencies, fixable without a Renovate update or known exploited where not exposed: fixed within 60 days) |
| A workflow on `main` failed (the previous image, policy or infrastructure stays) | `GitHubWorkflowFailed` |
| A NAS reboot the cluster rode out (the fix is hands-on) | `NASRebooted` |
| A new device on the LAN (urgent only if it is not a household device, which the alert cannot tell) | `LANNewDeviceSeen` |
| Used by appointment; checked before a session | `JamulusDown` |
| A home energy reader or its readings (no user impact; the house runs the same) | `EnergyReaderDown`, `EnergyReadingsMissing`, `SolarBridgeNotConnected` |

When a review alert's problem gets worse, the matching page takes over: a
volume filling up becomes `PersistentVolumeNearlyFull`, a worn eMMC
`NodeEmmcEndOfLife`, a failing restore test `BackupVerifyFailed`.

INFO (`action: auto`): `SLOErrorBudgetBurnFast` and `SLOErrorBudgetBurnSlow`
(most burns end with a restart or a revert), `HomelabNodeNotReady` (a node
rebooting for an upgrade), `HomelabNodeDiskPressure` (the kubelet evicting
pods) and `HomelabNASUnreachable` (a switch flap), which also feed the outage
guard; `ArgoCDAppDegraded`, `ArgoCDSyncFailed` and
`ArgoCDAppOutOfSync` (auto-rollback and self-heal); `ServiceHasNoReadyBackend`,
`StatefulSetHasNoReadyReplica`, `PodStuckNotRunning`, `PodPendingTooLong`,
`PodNotReady`; `VulnScanTrackedByRenovate` (a vulnerability in our own
dependencies that a Renovate pull request fixes); and the chart's pod,
workload and node alerts. The Homelab /
Automation dashboard marks them as annotations, and the Alerts dashboard
lists them with the recent INFO events.

GitHub Actions workflows post nothing to ntfy
([decisions.md](decisions.md#one-paging-path-alertmanager)). A failed run on
`main` of a publish workflow, `dast`, `fuzz`, `image-provenance`,
`secret-age`, `tailscale-policy` or `tofu` (a plan that deletes, replaces
or forgets, or pending changes in a plan-only module) is the ALERT `GitHubWorkflowFailed`, read from the
github-exporter. `auto-rollback` only reads the guard topic.

### Quiet hours

From 23:00 to 08:00 Europe/Zurich, every day, Alertmanager sends nothing to
ntfy (time interval `quiet-hours`, `mute_time_intervals` on every ntfy
route). Nothing is dropped: a group still firing at 08:00 notifies at its
next flush, within 5 minutes, once per group. A group that fired and
resolved overnight sends nothing; it stays in Alertmanager and Grafana.

What quiet hours do not cover:

- `GatewayDown` (half or more of the public hostnames down): receiver
  `ntfy-urgent`, the same topic, never muted.
- `CanaryTokenTouched` (a decoy credential touched): receiver `ntfy-urgent`,
  never muted, and no `scripts/maintenance-silence.sh` target matches it. A
  Kubernetes or Tetragon touch fires for 5 to 10 minutes only, so a muted
  night touch would never notify, and an intruder's hours matter.
- healthchecks.io posts to ntfy directly when the heartbeat stops, so a dead
  cluster or a dead house internet still notifies at night.
- `HomelabNodeNotReady`, `HomelabNodeDiskPressure` and `HomelabNASUnreachable`
  also go, unmuted, to a second topic (`ntfy-guard-url`, the topic plus
  `-guard`) that nobody subscribes to. The auto-rollback outage guard reads it, so it keeps
  holding reverts back during a night-time outage.

Inhibition hides the causes behind the alert that notified:

| While this fires | These are inhibited |
| --- | --- |
| `SLOErrorBudgetBurnFast` | the pod, workload and Argo CD alerts (pages included: the persistent burn covers the app) and `ServiceHasNoReadyBackend` of the app's namespace |
| `ServiceHasNoReadyBackend`, `StatefulSetHasNoReadyReplica` | the INFO pod, workload and Argo CD alerts of that namespace |
| `HomelabNodeNotReady` | the node and pod alerts with the same `node` label |
| `HomelabNASUnreachable` | every storage consumer: SLO burns, pods, workloads, Argo CD, CNPG, backups, the NAS exporter |
| any `critical` | the `warning` of the same alert and namespace |
| the critical alert of a certificate, PVC, node filesystem, NAS pool or eMMC | its milder alerts |

The routes, inhibit rules and timings are in
`platform/kube-prometheus-stack/values.yaml`. CI replays scenarios against a
real Alertmanager and counts notifications (`scripts/ci/alertmanager-test.sh`,
`tests/alertmanager/`): the Keycloak outage of 2026-10-15 sends none within
the remediation window and one past it; an auto-rollback that works sends
none, one that fails sends one; a node reboot and a NAS flap reach only the
guard topic, a node or the NAS down for good sends one; the Watchdog reaches
the heartbeat. It also checks that every ntfy route mutes `quiet-hours`, and
that a node down during quiet hours notifies once after they end.
Adding a PAGE or an ALERT is a change to this page, to
`tests/alertmanager/routes.txt` and to [runbooks/alerts/](runbooks/alerts/README.md)
in the same pull request.

Every `action: human` and `action: review` rule links its runbook in the
`runbook_url` annotation: what it means, how to confirm, what to do, how to
tell it is resolved. The CI rule `alert-runbooks` (`scripts/ci/repo_policy.py`)
fails such a rule without one, a missing page, a page with no rule, or a chart
rule that pages by name without a row in the index. The CI rule `alert-tests`
fails an alert without a promtool test (`tests/prometheus/`).

## Fix forward

A pull request that repairs a merged change that broke production, instead
of reverting it, gets the label `fix-forward`, set by whoever opens it. A
revert needs no label: the title `Revert ...` or the label `auto-rollback`
already marks it. The homelab dashboard counts both as failed changes in
its change failure rate
([homelab-dashboard.md](homelab-dashboard.md#dora-figures)).

## Postmortems

A postmortem is written, from [postmortems/template.md](postmortems/template.md),
within 7 days of the end of any of these:

- one event spends 25% or more of any app's monthly budget (about 54 minutes
  of failed probes);
- a budget reaches the exhausted state;
- data is lost, or a restore from backup is needed outside a rehearsal;
- a credential is exposed;
- an automated action (automatic rollback, Renovate, a hook) made things worse.

Postmortems are blameless: they describe what the system allowed, not who did
what. Each action item is a pull request or a [roadmap.md](roadmap.md) entry.
The list is in [postmortems/README.md](postmortems/README.md).

## Toil register

Manual, repetitive work that should not exist. Each entry stays until it is
automated away or accepted with a reason.

| Toil | When | Why it is manual | Way out |
| --- | --- | --- | --- |
| Press the NAS power button | after every power loss | the NAS does not power on by itself, and changing its firmware setting needs a display, so a GPU swap | the `HomelabNASDown` alert says when; a UPS, or a relay on the ATX power header |
| Copy `talosconfig`, the admin kubeconfig and the age key into the password manager | after each is created or rotated | the password manager is the off-machine copy and has no API in use here | accepted; the alternative is another secret store with its own bootstrap problem ([secrets.md](secrets.md#why-it-is-like-this)) |
| Upgrade the Immich database image | on a VectorChord release Immich supports, or a PostgreSQL major | a VectorChord update needs `ALTER EXTENSION vchord UPDATE` and a reindex, a major an in-place upgrade; both are one-way, so Renovate excludes `cloudnative-vectorchord` | [runbooks/immich-upgrade.md](runbooks/immich-upgrade.md#updating-the-database-image) |

## Who writes what

AI drafts text: postmortems, pull request descriptions, summaries. The
numbers, thresholds and triggers on this page, and the state of each budget,
come from this file and from Prometheus queries, never from a model's
judgement. A test, alert or policy uses AI only where no deterministic check
exists.

## Why it is like this

- One availability SLO at 99.5%: about 3.6 hours a month absorbs a power cut
  or an upgrade gone wrong without paging over every blip. Rejected: 99.9%,
  which one cold start would spend in a day on hardware with no UPS.
- Budget exhaustion changes the work, not the deploys: with one operator and
  automerge, a deploy freeze only lets updates pile up. Rejected: the classic
  release freeze.
- Latency as a second, internal objective: "up but unusable" counts, but the
  self-SLA and the budget policy stay one number. Its thresholds are static
  and twice the measured p95, so a regression cannot move its own bar and
  normal jitter does not spend the budget. Rejected: a p95 alert (no budget,
  no burn rate) and a dynamic baseline (drifts with the regression it should
  catch).
- One runbook page per alert, `docs/runbooks/alerts/<AlertName>.md`, linked
  as `https://github.com/ned-si/homelab/blob/main/...` in `runbook_url` and
  on the last line of the ntfy message (ntfy templates only the title,
  message and priority, not the click URL). Rejected: one file with an anchor
  per alert (anchors depend on GitHub's slugging, and a long page is hard to
  read on a phone). The chart rules that page get a row in the index instead
  of copied rules, which would fork the chart.
- Backup freshness from a static list of targets
  (`routes/backup-slo-targets.yaml`, kept equal to `ci/active-cronjobs.txt`
  by repo-policy): a deleted or never-successful CronJob counts as stale.
  Rejected: a regex over the live CronJobs, where a deleted one vanishes.
  The objective is 99% (about 7 hours of staleness a month); 99.9% would be
  spent by one late night of the NAS. Only restic targets page
  (`BackupNotFresh`): `CNPGBaseBackupTooOld` already pages for the databases.
- No Renovate hold on an app out of budget: a pause while the budget is
  spent and the app still burns was designed and not built (#744). It would
  reverse the rule above and add a required CI job, a scheduled workflow and
  a parser of ntfy messages.
- Unmeasured time counts as down: the measurer shares every failure domain
  with what it measures, and the long gaps here (the NAS hang of
  2026-11-15, the NAS migration of 2026-11-17, the LAN outage of
  2026-12-06) took the apps down with them. Dividing by the samples that
  exist, as the rules first did, made those outages weigh nothing.
  The cost is the short gaps of Prometheus restarts, counted although the
  apps may have run. Rejected: excluding gaps (the old behaviour); counting
  a gap only when the outside probe confirms it (a remote-write receiver
  and an out-of-order window of days, for a gain only when Prometheus
  alone fails); interpolating short gaps.
- The platform figure from AWS, in the account that holds the backups,
  behind a permissions boundary: it measures from outside the house at no
  cost, and the cloud stays on one provider. Silence of the outside probe
  holds the last state: inside the house silence is evidence of an outage,
  outside it is AWS's or healthchecks.io's problem; a short grace that
  counted silence as down was rejected, as a three-hour AWS or
  healthchecks.io incident would spend most of a month's platform budget
  on someone else's outage. Half of the names, the
  threshold of `GatewayDown`: one app's outage is that app's budget, the
  platform's needs most of the house. Rejected: GitHub Actions schedules
  (most scheduled runs of this repository are dropped), a Cloudflare Worker
  (Cloudflare is DNS only) and third-party uptime services (a new account
  that could notify).
- Triggers as thresholds, not judgement: they are checkable by a script and
  by an agent, and they cannot be argued with during an incident.
- Page when a person has to act, not when something broke: sending every
  `warning` and `critical` sent eight notifications for the one Keycloak
  outage of 2026-10-15, and most failures here are fixed by a restart, a
  revert or a retry before anyone could look. A failure pages once automation
  had its chance (the persistent and "still" alerts), or when no automation
  exists for it (hardware, capacity, credentials, backups). Rejected: paging
  on every SLO burn, which woke the operator for outages auto-rollback had
  already ended; and per-alert tuning of `for:` durations, which still sends
  one notification per cause.
- A page is urgent and actionable, the test of Google's SRE books: something
  a person must fix that cannot wait for the next time they look. Actionable
  but not urgent is an alert on the Alerts dashboard, with no notification,
  digest or ticket: the operator looks there when he has time. Rejected: a
  digest notification, which still interrupts once a day for nothing that
  needs a person that day.
