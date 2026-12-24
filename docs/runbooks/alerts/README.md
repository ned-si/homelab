# Alert runbooks

One page per alert a person acts on ([sre.md](../../sre.md#paging)): the
pages (`action: human`) and the alerts that notify nobody and wait on the
Homelab / Alerts dashboard (`action: review`, listed under
[Not urgent](#not-urgent-the-alerts-dashboard)). Each rule links its page in
the `runbook_url` annotation, and CI fails such a rule without one, a missing
page, a page that is not listed here, or a page for an alert of neither class
(rule `alert-runbooks` in
[`scripts/ci/repo_policy.py`](../../../scripts/ci/repo_policy.py)).

A new alert of either class needs, in the same pull request: the rule with
`runbook_url: https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/<AlertName>.md`,
the page (same sections as the others) and a line below.

## Before you start

Every page assumes this shell on the Mac, from the repository root, with
`kubectl` on the cluster's admin context (or the tailnet one,
[remote-access.md](../../remote-access.md)):

```sh
cd ~/repos/homelab
kubectl get nodes
export TALOSCONFIG="$PWD/talos/clusterconfig/talosconfig"   # task talos:genconfig
kubectl -n monitoring port-forward svc/kube-prometheus-stack-prometheus 9090:9090 > /dev/null 2>&1 &
PF=$!
q() { curl -s -m 15 http://localhost:9090/api/v1/query --data-urlencode "query=$1" | jq -c '.data.result[] | [.metric, .value[1]]'; }
q 'ALERTS{alertstate="firing", action="human"}'
```

Expected: four nodes, then one line per firing paging alert, with its labels. `q '<PromQL>'`
is the query helper the pages use. When done: `kill "$PF"`.

Then the snapshot, with the alert's name:

```sh
scripts/triage.sh <AlertName>
```

It prints the state (`scripts/status.sh`), Warning events of the last 30
minutes, firing alerts, what merged to `main` in the last 6 hours (most
breakage follows a merge) and the alert's Confirm section below. Exit 1
means something is red. With an Argo CD application name instead, it prints
that application's failing conditions and resources.

- Alertmanager (silences, what is inhibited):
  `kubectl -n monitoring port-forward svc/kube-prometheus-stack-alertmanager 9093:9093`,
  then `http://localhost:9093`.
- Grafana: `https://grafana.lilalala.com`. Dashboards named on the pages:
  Homelab (`/d/homelab-overview`), Homelab / Alerts
  (`/d/homelab-alerts`), Homelab / Automation
  (`/d/homelab-automation`), Homelab / Data protection
  (`/d/homelab-data-protection`), Homelab / Storage (`/d/homelab-storage`),
  Homelab / Nodes (`/d/homelab-nodes`), Homelab / LAN (`/d/homelab-lan`),
  Homelab / Security (`/d/homelab-security`).
- Planned work while an alert fires: silence it with
  `scripts/maintenance-silence.sh` ([observability.md](../../observability.md#silencing)).
- `talosctl` needs the LAN; `kubectl` also works over the tailnet
  ([remote-access.md](../../remote-access.md)).
- A one-screen view without Grafana: `scripts/status.sh` (the first part of
  `scripts/triage.sh`).

## Automation gave up

- [ArgoCDAppStillDegraded](ArgoCDAppStillDegraded.md): an app Degraded for 30 minutes, not reverted
- [ArgoCDAppStillProgressing](ArgoCDAppStillProgressing.md): an app Progressing for an hour
- [ArgoCDSyncStuck](ArgoCDSyncStuck.md): a failed sync, still OutOfSync after 30 minutes
- [PodStuckNotRunningLongTerm](PodStuckNotRunningLongTerm.md): a container unable to start for 6 hours
- [PodSecurityEnforceDenied](PodSecurityEnforceDenied.md): Pod Security admission rejected more than 5 Pods in 30 minutes
- [KyvernoDenied](KyvernoDenied.md): one Kyverno policy in Deny rejected more than 5 requests in 30 minutes
- [QBittorrentStallUnrecovered](QBittorrentStallUnrecovered.md): qBittorrent's downloads stalled at every watchdog check for an hour, restarts included
- [NodeAutorecoverGaveUp](NodeAutorecoverGaveUp.md): a node is down and node-autorecover will not power-cycle it again (budget spent, not back after a cycle, power-on not confirmed)
- [ISCSIAutorecoverGaveUp](ISCSIAutorecoverGaveUp.md): a pod has a dead iSCSI mount and iscsi-autorecover will not recreate it (budget spent, no controller)
- [ISCSIMountsDeadUnrecovered](ISCSIMountsDeadUnrecovered.md): dead iSCSI mounts for 90 minutes that iscsi-autorecover did not clear
- [TalosConfigDrift](TalosConfigDrift.md): a node runs a machine config main does not render
- [NASiSCSITargetOpen](NASiSCSITargetOpen.md): a NAS iSCSI target open to more than the four nodes for an hour
- [TalosUpgradeStuck](TalosUpgradeStuck.md): a tuppr Talos upgrade broken partway (a node stuck mid-upgrade, a failed Job, a node back on the old version, a run hung)
- [TalosUpgradeNodeFailed](TalosUpgradeNodeFailed.md): tuppr marked a node failed and stopped the run
- [TalosUpgradeFailed](TalosUpgradeFailed.md): the TalosUpgrade is in phase Failed
- [KubernetesUpgradeStuck](KubernetesUpgradeStuck.md): a tuppr Kubernetes upgrade hung or its Job failed
- [KubernetesUpgradeFailed](KubernetesUpgradeFailed.md): the KubernetesUpgrade is in phase Failed
- [TupprOperatorAbsent](TupprOperatorAbsent.md): no tuppr metrics for 30 minutes

## Backups

- [BackupLockBroken](BackupLockBroken.md): old backup versions can be deleted
- [BackupNotFresh](BackupNotFresh.md): a restic CronJob without a successful run in 26 hours
- [BackupVerifyFailed](BackupVerifyFailed.md): a restore test failed
- [CNPGBackupFailed](CNPGBackupFailed.md): the newest Postgres base backup failed
- [CNPGBaseBackupTooOld](CNPGBaseBackupTooOld.md): no Postgres base backup in 26 hours
- [CNPGWALArchivingFailing](CNPGWALArchivingFailing.md): WAL archiving fails
- [CNPGWALArchiveLag](CNPGWALArchiveLag.md): WAL segments pile up
- [CNPGMetricsAbsent](CNPGMetricsAbsent.md): no Postgres instance is scraped

## The physical world

- [GatewayDown](GatewayDown.md): half or more of the public hostnames down for 5 minutes
- [HomelabNodeDown](HomelabNodeDown.md): a node NotReady for 15 minutes
- [HomelabNASDown](HomelabNASDown.md): the NAS unreachable for 10 minutes
- [NodeFilesystemReadOnly](NodeFilesystemReadOnly.md): a node filesystem remounted read-only
- [NodeEmmcEndOfLife](NodeEmmcEndOfLife.md): an eMMC at end of life
- [NASPoolUnhealthy](NASPoolUnhealthy.md): a ZFS pool not healthy
- [NASPoolDeviceNotOnline](NASPoolDeviceNotOnline.md): a pool device not ONLINE
- [NASPoolDeviceErrors](NASPoolDeviceErrors.md): read, write or checksum errors on a pool device
- [NASDiskHot](NASDiskHot.md): a disk above 65 °C
- [LANDeviceUnreachable](LANDeviceUnreachable.md): the router or the BMC does not answer

## Capacity

- [PersistentVolumeNearlyFull](PersistentVolumeNearlyFull.md): a PVC over 85% full
- [PersistentVolumeCriticallyFull](PersistentVolumeCriticallyFull.md): a PVC over 95% full
- [PrometheusTsdbVolumeNearlyFull](PrometheusTsdbVolumeNearlyFull.md): the Prometheus volume nearly full
- [NodeFilesystemNearlyFull](NodeFilesystemNearlyFull.md): a node filesystem over 85% full
- [NodeFilesystemCriticallyFull](NodeFilesystemCriticallyFull.md): a node filesystem over 92% full
- [NASPoolCriticallyFull](NASPoolCriticallyFull.md): a NAS pool over 90% used

## Expired credentials and accounts

- [CertificateExpiringSoon](CertificateExpiringSoon.md): a certificate expires in under 21 days and its renewal is overdue
- [CertificateExpiringVerySoon](CertificateExpiringVerySoon.md): a certificate expires in under 7 days
- [CertificateNotReady](CertificateNotReady.md): a certificate not Ready for an hour
- [NASExporterFailing](NASExporterFailing.md): the TrueNAS API refuses the exporter

## A user-facing burn that outlasted remediation

- [SLOErrorBudgetBurnFastPersistent](SLOErrorBudgetBurnFastPersistent.md): an app failing for 30 minutes
- [SLOErrorBudgetBurnSlowPersistent](SLOErrorBudgetBurnSlowPersistent.md): an app burning its budget for a day
- [SLOLatencyBudgetBurnSlowPersistent](SLOLatencyBudgetBurnSlowPersistent.md): an app up but slow for a day
- [PaperlessIngestFailing](PaperlessIngestFailing.md): no Paperless upload findable by the canary in 13 hours

## Monitoring went blind

- [SLOProbesAbsent](SLOProbesAbsent.md): no public probe results at all
- [SLOTargetProbeAbsent](SLOTargetProbeAbsent.md): no probe results for one app
- [KubeStateMetricsAbsent](KubeStateMetricsAbsent.md): kube-state-metrics not scraped
- [NodeExporterAbsent](NodeExporterAbsent.md): node-exporter not scraped
- [CertManagerMetricsAbsent](CertManagerMetricsAbsent.md): cert-manager not scraped
- [ArgoCDMetricsAbsent](ArgoCDMetricsAbsent.md): Argo CD not scraped
- [NASExporterAbsent](NASExporterAbsent.md): truenas-exporter not scraped
- [AlertmanagerNotificationsFailing](AlertmanagerNotificationsFailing.md): Alertmanager cannot deliver
- [AlertmanagerHasNoReceiverConfigured](AlertmanagerHasNoReceiverConfigured.md): Alertmanager sent nothing in 6 hours

## Security findings

- [VulnScanKnownExploited](VulnScanKnownExploited.md): a known exploited dependency of our own code in an exposed component, or malicious code anywhere
- [OwnImageKnownExploited](OwnImageKnownExploited.md): a known exploited, fixable CVE in one of our own images running in an exposed workload

## Not urgent: the Alerts dashboard

These need a person within days, not now, and send no notification of any
kind. The Homelab / Alerts dashboard (`/d/homelab-alerts`) lists them with
a link to their page.

### A check or a metric went stale

- [BackupVerifyStale](BackupVerifyStale.md): no passing weekly restore test in 8 days
- [BackupVerifyDataStale](BackupVerifyDataStale.md): no monthly pack read in 36 days
- [PaperlessRestoreStale](PaperlessRestoreStale.md): no passing Paperless restore test in 35 days
- [BackupVerifyMissing](BackupVerifyMissing.md): no restore test result on record
- [CNPGRestoreTestMissing](CNPGRestoreTestMissing.md): a CNPG cluster 8 days old with no restore test on record
- [BackupLockCheckStale](BackupLockCheckStale.md): no passing lock test in 8 days
- [CNPGBackupMetricsMissing](CNPGBackupMetricsMissing.md): a Postgres instance without the backup sidecar
- [TalosDriftCheckStale](TalosDriftCheckStale.md): no Talos drift check in 2 days
- [QBittorrentCleanupStale](QBittorrentCleanupStale.md): no complete stale-download cleanup run for over an hour
- [QBittorrentWatchdogStale](QBittorrentWatchdogStale.md): no qbittorrent-watchdog check for over an hour
- [NodeAutorecoverStale](NodeAutorecoverStale.md): no node-autorecover run for over an hour (or its off switch is on)
- [NodeAutorecoverBMCDown](NodeAutorecoverBMCDown.md): node-autorecover could not use the BMC for an hour
- [NodeAutorecoverBlind](NodeAutorecoverBlind.md): node-autorecover could not check a Ready node for 30 minutes
- [ISCSIAutorecoverStale](ISCSIAutorecoverStale.md): no iscsi-autorecover run for over 30 minutes (or its off switch is on)
- [VulnEnrichmentStale](VulnEnrichmentStale.md): no KEV/EPSS enrichment in 3 days
- [VulnScanNotRun](VulnScanNotRun.md): no completed vulnerability scan on main in 36 hours
- [VulnScanFailed](VulnScanFailed.md): the latest vulnerability scan on main failed before it classified
- [KyvernoReportsStale](KyvernoReportsStale.md): no Kyverno background scan for 3 hours
- [LANInventoryFailing](LANInventoryFailing.md): no ARP scan for 30 minutes
- [LANInventoryAbsent](LANInventoryAbsent.md): lan-inventory not scraped
- [HubbleCertRenewalStale](HubbleCertRenewalStale.md): the Hubble certificates not renewed for 130 days
- [HomelabDashboardSnapshotStale](HomelabDashboardSnapshotStale.md): the public dashboard has accepted no snapshot for 48 hours
- [NASSnapshotJanitorStale](NASSnapshotJanitorStale.md): no nas-snapshot-janitor run in 2 days

### Drift that automation does not clear

- [ArgoCDAppStillOutOfSync](ArgoCDAppStillOutOfSync.md): an Application OutOfSync for 3 hours, usually objects to prune

### Slow capacity or wear

- [PersistentVolumeFillingUp](PersistentVolumeFillingUp.md): a PVC full within 24 hours
- [NodeFilesystemInodesNearlyFull](NodeFilesystemInodesNearlyFull.md): a node filesystem under 10% free inodes
- [PrometheusRetentionCutBySize](PrometheusRetentionCutBySize.md): Prometheus keeps under 29 days, retentionSize deletes blocks
- [NodeEmmcWearHigh](NodeEmmcWearHigh.md): an eMMC past 80% of its rated wear
- [NASPoolNearlyFull](NASPoolNearlyFull.md): a NAS pool over 80% used
- [NASPoolFillingUp](NASPoolFillingUp.md): a NAS pool full within 30 days
- [NASPoolForecast85](NASPoolForecast85.md): a NAS pool at 85% within 90 days at the 30-day trend
- [NASScrubOverdue](NASScrubOverdue.md): no finished scrub in 40 days
- [NASSnapshotsPastExpiry](NASSnapshotsPastExpiry.md): NAS snapshots older than 14 days left on the pool

### Hardware the cluster rides out

- [NASRebooted](NASRebooted.md): the NAS rebooted in the last 24 hours

### Observability only

- [HubbleRelayPeersNotReady](HubbleRelayPeersNotReady.md): the Hubble relay misses some nodes
- [HubbleRelayAbsent](HubbleRelayAbsent.md): the Hubble relay not scraped
- [LogPipelineDiscarding](LogPipelineDiscarding.md): Vector discards log events
- [TetragonAgentMissing](TetragonAgentMissing.md): a node without a Tetragon agent for 30 minutes
- [CanaryDetectionBlind](CanaryDetectionBlind.md): a canary token not proved by a drill in 100 days
- [OutsideProbeBlind](OutsideProbeBlind.md): no fresh outside round or no read of it for an hour; the platform figure stops learning

### Quality, not an outage

- [GitHubWorkflowFailed](GitHubWorkflowFailed.md): the latest run on main of a publish, scan or apply workflow failed
- [PaperlessIngestSlow](PaperlessIngestSlow.md): two canary uploads in a row over 5 minutes to findable
- [ArrIndexersFailing](ArrIndexersFailing.md): Prowlarr indexers failing for 6 hours
- [QBittorrentQueueStuck](QBittorrentQueueStuck.md): qBittorrent has downloaded nothing for 12 hours with downloads queued
- [QBittorrentImportReview](QBittorrentImportReview.md): a complete download left for a person for over a day
- [LANNewDeviceSeen](LANNewDeviceSeen.md): new hardware on the LAN
- [VulnScanFindings](VulnScanFindings.md): a vulnerability in our own dependencies to fix within 60 days (fixable without a Renovate update, or known exploited in a component that is not exposed)

### Used by appointment

- [JamulusDown](JamulusDown.md): the Jamulus server has not answered a protocol ping for 15 minutes

### Home energy

- [EnergyReaderDown](EnergyReaderDown.md): an energy reader has been offline in Home Assistant for 1 hour
- [EnergyReadingsMissing](EnergyReadingsMissing.md): an energy reader is online but its readings stopped
- [SolarBridgeNotConnected](SolarBridgeNotConnected.md): the solar bridge has not stayed connected to the inverter for an hour of daylight
- [CarKeyOffline](CarKeyOffline.md): the car key board has been offline in Home Assistant for 1 hour

## Chart rules that page

These come from the kube-prometheus-stack and tuppr charts, carry no
`action` label and page by name ([sre.md](../../sre.md#paging)). The
kube-prometheus-stack rules carry the chart's `runbook_url` (linked below);
the tuppr rules carry none, so their notification has no link. CI fails an
alert on an `ntfy` line of `tests/alertmanager/routes.txt` that has neither a
page nor a row here. The steps for this cluster are:

| Alert | Upstream | Where |
| --- | --- | --- |
| `etcdInsufficientMembers`, `etcdNoLeader` | [etcdInsufficientMembers](https://runbooks.prometheus-operator.dev/runbooks/etcd/etcdinsufficientmembers), [etcdNoLeader](https://runbooks.prometheus-operator.dev/runbooks/etcd/etcdnoleader) | [talos-cheatsheet.md](../../talos-cheatsheet.md#4-troubleshooting) (`etcd members`, `etcd status`), then [HomelabNodeDown](HomelabNodeDown.md) for the missing member |
| `KubeJobFailed` of a `*-backup-*` Job | [KubeJobFailed](https://runbooks.prometheus-operator.dev/runbooks/kubernetes/kubejobfailed) | [backups.md](../../backups.md#schedule): the Job's log (`kubectl -n <namespace> logs job/<job_name>`), then a manual run (`kubectl -n <namespace> create job --from=cronjob/<cronjob> <cronjob>-manual`) |
| Any `critical` rule labelled `category: security` (none today) | the rule's own | [threat-model.md](../../threat-model.md) |

## Security (runtime detections)

- [RuntimeEscapeToHost](RuntimeEscapeToHost.md): a user namespace or capabilities gained (T1611)
- [RuntimePrivilegeEscalation](RuntimePrivilegeEscalation.md): a process set its uid or gid to root (T1068)
- [RuntimeKernelModuleLoad](RuntimeKernelModuleLoad.md): a kernel module loaded from a file (T1547.006)
- [RuntimeKernelModuleLoadFromMemory](RuntimeKernelModuleLoadFromMemory.md): a kernel module loaded from memory, `init_module` (T1547.006); review, no notification, during its observe period
- [RuntimeUnexpectedBPF](RuntimeUnexpectedBPF.md): an unexpected process loading BPF (T1014)
- [RuntimeBlocked](RuntimeBlocked.md): an enforcing Tetragon policy blocked a process in a pod, or would have in monitor mode (T1611, T1547.006)

## Security (canary tokens)

- [CanaryTokenTouched](CanaryTokenTouched.md): a decoy credential read, changed or used; pages through quiet hours (T1552)
