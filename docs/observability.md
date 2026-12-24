# Observability

Metrics, dashboards and push alerting run. Prometheus,
Alertmanager and Grafana come from `kube-prometheus-stack` (chart 92.6.0,
Prometheus v3.15.0, Alertmanager v0.34.1) in namespace `monitoring`, at the
chart's defaults apart from Prometheus storage and the Grafana login.

| Part | State |
| --- | --- |
| Prometheus | running, 15 Gi volume, the chart's default rules and scrape targets |
| NAS watch | Prometheus `nas-watch` without a volume, for `HomelabNASDown` only ([NAS watch](#nas-watch)) |
| Grafana | `https://grafana.lilalala.com`, Keycloak login (client `grafana-oauth`, secret from `monitoring/grafana-oidc`; group `admins` is org Admin), break-glass user `admin` from `monitoring/grafana-admin` ([runbook](runbooks/grafana-break-glass.md)), the chart's default dashboards; `grafana.db` on a 1 Gi volume (PVC `kube-prometheus-stack-grafana`, `iscsi-retain`), so service accounts and their tokens survive restarts |
| Alertmanager | `Watchdog` goes to the dead-man's switch every 5 minutes ([Heartbeat](#heartbeat)); alerts labelled `action: human` (a person has to act), a few chart alerts by name and critical security alerts go to the hosted ntfy.sh topic ([Notifications](#notifications), policy in [sre.md](sre.md#paging)); everything else goes to `null` and is visible in Grafana, on the Homelab / Alerts and the Homelab / Automation dashboards |
| Custom alert rules | `backup-verify` (group `backup.verify`, the restore tests, in `platform/backup-verify/alerts.yaml`; [backups.md](backups.md#verification)); `cnpg-backups` (group `cnpg.backups`, CNPG backup and WAL archiving) with PodMonitor `cnpg-instances`, in `platform/barman-cloud-plugin/monitoring.yaml`; `homelab-argocd` ([Argo CD alerts](#argo-cd-alerts)); `vuln-enrich` ([Vulnerability priority](#vulnerability-priority)); `talos-drift` in `system-upgrade` ([Talos drift check](talos.md#drift-check)) |
| Notification credentials | Secret `monitoring/alertmanager-notify` (keys `ntfy-url`, `ntfy-guard-url`, `heartbeat-url`), mounted into Alertmanager; `ntfy-url` is `https://ntfy.sh/<topic>`, `ntfy-guard-url` the same plus `-guard`, `heartbeat-url` is a healthchecks.io ping URL (check period 5 minutes, grace 15 minutes) |
| Hubble | on in the Cilium agents with flow, drop, TCP, ICMP and HTTP metrics, scraped with the Cilium agent, operator and Envoy metrics ([networking.md](networking.md#metrics)); relay and UI in `kube-system` ([networking.md](networking.md#hubble)) |
| metrics-server | Application `metrics-server` in `metrics-server` (`infrastructure/metrics-server/values.yaml`): the `metrics.k8s.io` API for `kubectl top` and Headlamp's CPU and memory views, not used by Prometheus. It verifies the kubelets' serving certificates against the cluster CA (no `--kubelet-insecure-tls`): the kubelets request them by CSR (`talos/patches/kubelet-serving-certs.yaml`) and `kubelet-serving-cert-approver` approves them ([talos.md](talos.md#why-it-is-like-this)) |
| Vector | log agent DaemonSet in `logging`: every pod's logs, parsed; no log store yet ([Logs](#logs)) |
| truenas-exporter | Application `truenas-exporter` in `democratic-csi` ([NAS metrics](#nas-metrics)) |
| blackbox-exporter | Application `blackbox-exporter` in `monitoring`; Probes in `platform/blackbox-exporter/probes/`: every public hostname (job `blackbox-public`, label `app`) and the API VIP, Gateway, NAS iSCSI/NFS, Keycloak, Argo CD, Prometheus and Alertmanager (label `app`), router DNS and CoreDNS (job `blackbox-internal`); a ping to the router, the NAS, the four nodes and the BMC (job `blackbox-lan`, label `device`; module `icmp` through the unprivileged-ICMP sysctl `net.ipv4.ping_group_range`, no NET_RAW). `LANDeviceUnreachable` (warning) fires when the router or the BMC does not answer for 10m (PrometheusRule `homelab-lan`) |
| github-exporter | Application `github-exporter` in `monitoring` (`platform/github-exporter/exporter.py`, stdlib Python): every 15 minutes reads the workflows and their last 30 runs, open and recently closed pull requests and Renovate's Dependency Dashboard from the public GitHub API (about 30 requests per cycle, ETag-cached), plus the jobs of each auto-rollback and tofu run once, at most 5 reads per cycle. With the optional read-only token of Secret `github-exporter-github` (template `platform/secrets/github-exporter-github.sops.yaml.example`) the quota is 5,000 requests an hour and a `304` is free; without it, 60 an hour per IP and a `304` counts. Before each collection it reads `GET /rate_limit`, which is free, and waits for the window to reset when the requests left cannot cover a whole collection, so a restart publishes its series within one window (an hour) anonymously and at once with the token; metrics `github_*`. For `vuln-scan`, the jobs of its completed runs on `main` (`schedule` and `workflow_dispatch`, any conclusion but `skipped`), read once each within a budget of its own (2 per cycle): `github_workflow_run_step{workflow, run, job, step, conclusion}` with the steps of the newest such run (`run="latest"`) and of the newest whose `Classify` step succeeded (`run="classified"`), one `step="(run)"` series with the run's conclusion when it has no steps, and `github_workflow_last_complete_run_timestamp_seconds{workflow}`, the start of the newest such run; a view whose newer run is not read yet keeps its run; `github_vuln_scan_findings{workflow, count}` with the counts (`applicable`, `all` and one per class) of the classified run's `vuln-scan counts` notice, one annotations read per run. For the Automation dashboard also `automation_event_timestamp_seconds` (one series per event of the last 7 days), from GitHub, the Argo CD Applications (ClusterRole `github-exporter`, list only) and the Alertmanager silences; `automation_source_up` per in-cluster source |
| usage-exporter | Application `usage-exporter` in `monitoring` (`platform/usage-exporter/exporter.py`, stdlib Python): every 5 minutes Immich `/api/server/statistics` (totals and per user) and Jellyfin `/Items/Counts` and `/Sessions`; for the household portal's library figures, Plex `/library/sections` (movie and show sections, personal media left out by agent) and `/status/sessions` (its size only), Audiobookshelf `/api/libraries` and their `/stats` (book libraries with audio tracks only, so not the Ebooks library), Calibre-Web `/opds/stats`; credentials in Secret `monitoring/usage-exporter` (keys `IMMICH_API_KEY`, `JELLYFIN_API_KEY`, `PLEX_TOKEN`, `AUDIOBOOKSHELF_API_KEY`, `CALIBRE_WEB_USER`, `CALIBRE_WEB_PASSWORD`, sealed as PENDING until created, see its template); metrics `immich_*`, `jellyfin_*`, `plex_library_items{kind, share, type}`, `plex_streams`, `audiobookshelf_items`, `audiobookshelf_duration_seconds`, `calibre_web_books`, `calibre_web_authors` (counts only, no title, user or library label), `usage_source_*`. Plex `kind` is `films`, `series` or `anime` (the show sections titled in `PLEX_ANIME_LIBRARIES`, default `Anime`). `share="full"` leaves out mirror sections, those on the same folders as a section with a lower key (the [French libraries](theater.md#french-libraries)); `share="filtered"` counts, in the mirrors, the items with the mirrors' label, read from `/library/sections/<key>/label` and never published. Any other number of labels than one publishes no filtered gauge and logs a warning; a kind without a mirror is 0. A source that fails publishes none of its gauges; its log line names the exception class only |
| jamulus-probe | Application `jamulus-probe` in `monitoring` (`platform/jamulus-probe/exporter.py`, stdlib Python): on every scrape (ServiceMonitor, 30 s) a Jamulus protocol ping (`CLM_PING_MS_WITHNUMCLIENTS`, up to 3 tries of 1 s) to each `host:port` in `TARGETS`, today the jamulus LoadBalancer `192.168.1.202:41124`; blackbox-exporter has no UDP prober. Metrics `jamulus_up`, and while it is 1 `jamulus_ping_seconds` and `jamulus_clients`, label `target`. `JamulusDown` (review) after 15 minutes without an answer. `python3 platform/jamulus-probe/exporter.py --once <host:port>` runs the same ping from the Mac |
| exportarr | a sidecar in Sonarr, Radarr, Lidarr and Prowlarr (port `metrics`, 9707), API key read from the app's `config.xml` by an init container; PodMonitor `theater/exportarr` every 5 minutes |
| subtitle-exporter | Deployment `subtitle-exporter` in `theater` (`apps/theater/subtitle-exporter.yaml`, stdlib Python): every 15 minutes Bazarr's profiles, series, movies, wanted episodes and providers, with the API key from Secret `theater/bazarr` (key `API_KEY`); metrics `subtitles_required`, `subtitles_missing` (per `kind`, `language`, `forced`), `subtitles_provider_throttled`, `subtitles_source_up`; PodMonitor `theater/subtitle-exporter` every 5 minutes. Usage dashboard only, nothing pages |
| trivy-operator | Application `trivy-operator` in `trivy-system` (`platform/trivy-operator/values.yaml`): a VulnerabilityReport per running workload, fixable MEDIUM and above, of the linux/arm64 variant the nodes run, rescanned every 24 h; one scan Job at a time (15 minutes for Trivy, the Java DB download included) against the built-in Trivy server (DB in an emptyDir); metrics `trivy_image_vulnerabilities` (counts) and `trivy_vulnerability_id` (one series per finding with its fixed version; findings without a severity are dropped at the scrape). CVEs show in Grafana; only a known exploited one in our own `ghcr.io/ned-si/` images pages ([Vulnerability priority](#vulnerability-priority)). ExposedSecretReports are readable by cluster admins only: the MutatingAdmissionPolicy `exposed-secret-reports-admin-only` (`platform/trivy-operator/resources/`) strips the chart's aggregate-to-view, -edit and -cluster-reader labels from the role that grants them |
| homelab-dashboard | both roles expose `homelab_dashboard_*` on port 9464, PodMonitor `homelab-dashboard/homelab-dashboard`: `build_info`, the collector's `collect_runs_total{block}` (`availability`, `certificates`, `cluster`, `project`, `security`), `collect_errors_total{source}`, `collect_duration_seconds`, `push_total{result}`, `github_ratelimit_remaining`, `github_token_valid`, the web role's `push_rejected_total{reason}`, `snapshot_age_seconds`, `block_age_seconds{block}`, `http_requests_total`, `http_request_duration_seconds` (no path label). `HomelabDashboardSnapshotStale` pages after 48 h without an accepted push ([runbook](runbooks/alerts/HomelabDashboardSnapshotStale.md), [homelab-dashboard.md](homelab-dashboard.md)) |
| vuln-enrich | Application `vuln-enrich` in `monitoring` (`platform/vuln-enrich/`): a daily CronJob (06:20 UTC, `enrich.py`, stdlib Python) that looks up every CVE of `trivy_vulnerability_id` in the [CISA KEV catalog](https://www.cisa.gov/known-exploited-vulnerabilities-catalog) and the [FIRST EPSS](https://www.first.org/epss/) scores, lists the workloads internet traffic reaches ([exposed](#vulnerability-priority); ClusterRole `vuln-enrich`, list HTTPRoutes, Services and Pods), and pushes `vuln_kev`, `vuln_epss_score`, `vuln_epss_percentile`, `vuln_workload_exposed` to the backup-verify Pushgateway; recording rules `vuln:*` ([Vulnerability priority](#vulnerability-priority)) |

Manual checks: the smoke suite
([runbooks/cold-start.md](runbooks/cold-start.md#step-8-smoke-suite)), the
Argo CD application list, and `scripts/status.sh`.

`scripts/status.sh` is a read-only, one-screen view without Grafana: nodes,
etcd and the API VIP, Applications not Synced/Healthy, unhealthy pods and the
most restarted, PVCs, CNPG clusters, NAS ports, Immich asset counts,
certificates, the Gateway, HTTPRoutes and LoadBalancer addresses, backup
CronJob freshness, the WAN address against `--default-targets`, and Secrets by
name and age. It exits 1 when anything is red; `--json` prints the same data
as one document. Tested against a fake kubectl in `tests/bash/test_status.sh`.

## Looking at it

```sh
kubectl -n monitoring port-forward svc/kube-prometheus-stack-prometheus 9090:9090
# http://localhost:9090/alerts : what would fire
kubectl -n monitoring port-forward svc/kube-prometheus-stack-alertmanager 9093:9093
# http://localhost:9093 : what Alertmanager holds (and drops)
```

## Dashboards

JSON in `platform/kube-prometheus-stack/dashboards/`, one ConfigMap each
(label `grafana_dashboard: "1"`, loaded by the Grafana sidecar). Checked by
`tests/test_dashboards.py` (layout, `${datasource}` everywhere, PromQL parses).

| Dashboard (uid) | Shows |
| --- | --- |
| Homelab / Overview (`homelab-overview`) | the start page: links to every dashboard (a text row, plus the `homelab` tag dropdown); now: nodes Ready, alerts firing, Argo CD apps not Synced/Healthy, public probes down, stale backups, NAS pool used, applicable vulnerabilities (all findings, incl. not applicable, second), AWS month-end estimate; 30-day availability and error budget per app with the share of the 30 days that has SLI data, 1h burn rate, probe status; hours since the last Postgres base backup and backup CronJob success; one or two figures per area (node CPU and memory, Gateway 5xx share, drops, NAS full in, LAN devices down, CI on main, open PRs, new LAN MACs, soonest certificate expiry, Immich assets, Jellyfin streams); internal endpoints, pods not Ready, restarts, certificate expiry, running image tags. Small stat panels come first so the page reads top to bottom on a phone |
| Homelab / Security (`homelab-security`) | certificate expiry, TLS version and HTTP status per hostname, Kubernetes API 401/403 rate, public endpoints answering 401/403, Keycloak failed logins and lockouts (`keycloak_user_events_total`, ServiceMonitor `keycloak/keycloak` on the management port), Secret age (names only), images without a pinned tag; the applicable findings (running images and own code) with their fixed version, CVEs in CISA KEV and with EPSS above 0.1, the enrichment's age; all fixable CVEs in running images, incl. not applicable, by severity, namespace and image (trivy-operator) |
| Homelab / Usage (`homelab-usage`) | Immich photos, videos and storage, in total and per user; Sonarr/Radarr/Lidarr series, episodes, movies, music, missing and wanted, library size on disk, download queues, Prowlarr grabs per indexer; Jellyfin items per type, streams now, hours watched per user and day; which sources report. Plex, Audiobookshelf and Calibre-Web are not on it: their counts feed the household portal |
| Homelab / CI-CD (`homelab-cicd`) | latest run on main and success rate per GitHub workflow, run durations, open pull requests by age, Renovate automerge rate and lead time, Dependency Dashboard sections, auto-rollback pull requests, Argo CD applications not Synced/Healthy, time since each application's last successful sync |
| Homelab / Alerts (`homelab-alerts`) | every firing and pending alert in three tables by class (page, review, info; [sre.md](sre.md#paging)) with severity, state, namespace, since when and a link to its runbook; counts per class, firing alerts per class over time with each class as annotations; the recent INFO events: what automation did in the last 24 hours and the INFO alerts of the last 7 days (recording rule `alerts:active_since:timestamp_seconds`, `routes/alert-classes.yaml`) |
| Homelab / Automation (`homelab-automation`) | what ran on its own in the last 7 days, newest first, one row per event with when, kind, app, what and result, and a link to the pull request, run, commit or dashboard: merged pull requests (Renovate, auto-rollback reverts, the rest), auto-rollback and tofu runs, Argo CD syncs with their revision, backup and restore-test Jobs, CNPG base backups, tuppr upgrades, the last stale-download cleanup with removals, the last nightly missing search, maintenance silences (recording rule `automation:event:timestamp_seconds`, `routes/automation.yaml`); counts of merges, automerges, reverts and failures; syncs and alerts per hour with the INFO and PAGE alerts as annotations; INFO alerts firing now |
| Homelab / Nodes (`homelab-nodes`) | per node: Talos, kernel, Kubernetes and containerd versions, Ready, uptime; saturation (CPU, memory, PSI, eMMC busy), latency (eMMC and iSCSI per operation), traffic (NIC, eMMC, iSCSI, eMMC bytes written per day), errors (NIC errors and drops, link flaps, OOM kills); SoC temperature, eMMC wear; etcd leader, database size, WAL fsync and commit p99, failed proposals, peer round trip |
| Homelab / Storage (`homelab-storage`) | NAS pools healthy, exporter up, days since the last scrub and its errors; pool used, "full in N days" at the 7-day trend, free space, used with a 30-day projection, used per dataset; disk temperatures, pool devices ONLINE, device errors, disk models and sizes, the NAS's own alerts; iSCSI PVC usage ([NAS metrics](#nas-metrics)) |
| Homelab / LAN (`homelab-lan`) | ping status and round trip of the static devices; devices on the LAN now, randomised MACs, MACs first seen in the last 7 days, age of the last ARP scan, every MAC and IP that answered, device count over time ([LAN inventory](#lan-inventory)) |
| Homelab / Network (`homelab-network`) | Gateway requests/s, 5xx share, p50/p95/p99 duration and active connections (Envoy), HTTP status and p95 per backend namespace (Hubble); flows by verdict, destination, node and from `world`; drops by reason (Hubble and datapath) and destination, unanswered SYNs and RSTs; CoreDNS responses by code, SERVFAIL/NXDOMAIN share, duration and upstream duration; BPF map pressure, endpoints not ready, unreachable nodes |
| Homelab / Data protection (`homelab-data-protection`) | restore tests failing, stale and passing, rows compared; the last result per check and target (result, days since a pass, age of the tested backup, duration, rows, files); hours since each backup CronJob's last success, each Postgres base backup and each archived WAL; restore results over time ([backups.md](backups.md#reading-the-results)) |
| Homelab / AWS (`homelab-aws`) | cost month to date, month-end estimate, last month, yesterday, cost per day and per service; S3 bucket size per storage class and objects (CloudWatch), the backup bucket per prefix and storage class; exporter health ([AWS metrics](#aws-metrics)) |

eMMC wear comes from a sidecar (`emmc-wear`) in the node-exporter DaemonSet:
it reads `life_time` and `pre_eol_info` of every eMMC from node-exporter's
read-only `/host/sys` every 5 minutes and writes them for the textfile
collector as `node_emmc_life_time_estimate{device,type}` (1 to 11, each step
10% of rated wear) and `node_emmc_pre_eol_info{device}` (1 normal, 2 warning,
3 urgent). `NodeEmmcWearHigh` (warning) fires at step 9 or pre-EOL 2,
`NodeEmmcEndOfLife` (critical) at step 11 or pre-EOL 3. etcd is scraped on the
control-plane IPs (`kubeEtcd.endpoints`), because on Talos it is not a pod.

Not shown, and what each would need:

| Missing | Needs |
| --- | --- |
| cert-manager metrics | its ServiceMonitor carries no `release: kube-prometheus-stack` label, so Prometheus ignores it |

## AWS metrics

Argo CD Application `aws-exporter` (namespace `monitoring`) runs two
exporters with the read-only key of IAM user `homelab-metrics-reader`
(`bootstrap/aws-backup`, Secret `aws-exporter`, keys `access_key` and
`secret_key`):

| Exporter | Reads | Metrics |
| --- | --- | --- |
| YACE (chart `prometheus-yet-another-cloudwatch-exporter`, `platform/aws-exporter/values.yaml`) | CloudWatch `AWS/S3` daily storage metrics of every tagged bucket in `eu-central-1`, once an hour | `aws_s3_bucket_size_bytes_average{dimension_BucketName,dimension_StorageType}`, `aws_s3_number_of_objects_average` |
| `aws-cost-exporter` (`platform/aws-exporter/exporter.py`, Python standard library, JSON logs, port 9173) | `ListObjectsV2` of the backup bucket every 6 h; Cost Explorer `GetCostAndUsage` and `GetCostForecast` once per UTC day | `aws_s3_prefix_bytes` and `aws_s3_prefix_objects{prefix,storage_class}` (current versions, first two path segments), `aws_cost_yesterday_usd`, `aws_cost_month_to_date_usd`, `aws_cost_last_month_usd{service}`, `aws_cost_month_forecast_usd{method}` (`cost_explorer`, or `linear` from the month-to-date daily average while AWS has too little history to forecast), `aws_exporter_source_up{source}` |

Cost Explorer bills $0.01 per request: two a day, plus two per pod restart.
The CloudWatch reads cost a few cents a month. The prefix figures leave out
noncurrent versions (kept 30 days); the CloudWatch bucket size includes them.

## NAS watch

The main Prometheus keeps its TSDB on an iSCSI volume, so it cannot report
the NAS down. A second Prometheus, `monitoring/nas-watch`
(`platform/kube-prometheus-stack/routes/nas-watch.yaml`, pod
`prometheus-nas-watch-0`), has no volume: 6 hours in an emptyDir. It scrapes
only Probe `nas-watch` (job `nas-watch`, blackbox `tcp_connect` to
`192.168.1.228` on 443, 2049 and 3260), evaluates only PrometheusRule
`homelab-nas-watch` and sends to the same Alertmanager, which has no volume
either.

| Alert | Fires when | Severity |
| --- | --- | --- |
| `HomelabNASDown` | a NAS port does not answer for 10m | `critical`, pages |

Both objects carry `homelab.lilalala.com/prometheus: nas-watch`, which the
main Prometheus's `ruleSelector` and `probeSelector` exclude
(`platform/kube-prometheus-stack/values.yaml`), so the alert fires once.
Tests: `tests/prometheus/nas_watch_test.yaml`. What to do:
[runbooks/alerts/HomelabNASDown.md](runbooks/alerts/HomelabNASDown.md).

## NAS metrics

`truenas-exporter` (`platform/truenas-exporter/exporter.py`, Python standard
library, JSON logs) reads the TrueNAS REST API v2.0 on `192.168.1.228` and
serves `truenas_*` metrics on port 9814, scraped every 60 s by ServiceMonitor
`democratic-csi/truenas-exporter`. It runs in `democratic-csi` and reads the
API key from the CSI driver's Secret `iscsi-democratic-csi-driver-config`
(key `driver-config-file.yaml`, field `httpConnection.apiKey`), so the key
exists once. Since TrueNAS 25.04 an API key belongs to a user and carries
that user's rights; it cannot be narrowed further. The exporter only sends
GETs, plus the `disk/temperatures` and `reporting/get_data` queries, which
the API exposes as POST.

The exporter and the iSCSI guard verify the NAS certificate (hostname
`192.168.1.228`, in its SAN) against the NAS's own CA `homelab-nas-ca`:
`platform/truenas-exporter/nas-ca.crt`, mounted from ConfigMap `nas-ca` and
named by `TRUENAS_CA`. It is the same certificate as `extraCaCerts` in
`infrastructure/democratic-csi/values-iscsi.yaml`, which democratic-csi
verifies with; `tests/test_truenas_exporter.py` fails when the two differ.
The CA expires 2027-12-14: replace both copies when it is renewed.

The REST API v2.0 is deprecated since 25.04 and planned for removal in
TrueNAS 27. While democratic-csi, the exporter, the iSCSI guard and
`scripts/nas-check.py` call it, the NAS raises a daily `RESTAPIUsage` alert,
which shows in `truenas_alerts` and does not page. Moving off REST: #1490.

| Metric | From |
| --- | --- |
| `truenas_pool_healthy`, `truenas_pool_status` | `pool`, `boot/get_state` |
| `truenas_pool_device_online`, `truenas_pool_device_errors` (`type` read, write, checksum) | each leaf device of each pool, label `role` data, cache, log, ... |
| `truenas_pool_scrub_end_timestamp_seconds`, `truenas_pool_scrub_errors` | the last scrub |
| `truenas_dataset_used_bytes`, `truenas_dataset_available_bytes` | each pool's root dataset and its direct children |
| `truenas_disk_temperature_celsius`, `truenas_disk_info`, `truenas_disk_size_bytes` | `disk`, `disk/temperatures` |
| `truenas_alerts` (`level`, `klass`) | the NAS's own alert list, not dismissed |
| `truenas_cpu_cores`, `truenas_load1`, `truenas_memory_total_bytes` | `system/info`: `cores`, `loadavg[0]`, `physmem` |
| `truenas_cpu_utilisation_ratio`, `truenas_memory_used_bytes`, `truenas_memory_arc_bytes` | the last point of the `cpu`, `memory` and `arcsize` graphs of `reporting/get_data` (the last 60 s); used is `physmem` minus available minus the ZFS ARC, which is reclaimable cache and has its own gauge. Absent when the call fails; `truenas_up` does not count it |
| `truenas_up` | 1 when every required call of the last scrape succeeded |
| `truenas_iscsi_targets_unrestricted` | `iscsi/target`, `iscsi/initiator`: targets not limited to exactly `ISCSI_AUTH_NETWORKS` (CORE: their initiator group's `auth_network`; SCALE: their own `auth_networks`) |

TrueNAS SCALE 25.10 no longer schedules SMART self-tests, so the exporter
reads no SMART results; a failing disk shows in the NAS's own alerts
(`truenas_alerts`, class `SMART`) on the Storage dashboard.

Recording rules `nas:pool_used:ratio` and `nas:pool_days_until_full` (7-day
linear trend) and the alerts are in PrometheusRule `homelab-nas`
(`platform/kube-prometheus-stack/routes/nas-alerts.yaml`):

| Alert | Fires when | Severity |
| --- | --- | --- |
| `NASPoolUnhealthy` | ZFS reports a pool unhealthy for 5m | `critical` |
| `NASPoolDeviceNotOnline` | a pool device is not ONLINE for 10m | `warning` |
| `NASPoolDeviceErrors` | a pool device has read, write or checksum errors | `warning` |
| `NASDiskHot` | a disk above 65 °C for 30m | `warning` |
| `NASPoolNearlyFull`, `NASPoolCriticallyFull` | a pool over 80% / 90% used | `warning` / `critical` |
| `NASPoolFillingUp` | full within 30 days at the 7-day trend, for 6h | `warning` |
| `NASScrubOverdue` | no finished scrub for 40 days | `warning` |
| `NASRebooted` | the NAS uptime went back to zero in the last 24h | `warning` |
| `NASExporterFailing` | API calls failing for 15m while the NAS ports answer | `warning` |
| `NASExporterAbsent` | no `truenas_up` for 15m | `warning` |
| `NASiSCSITargetOpen` | an iSCSI target open to more than the four nodes for 1h | `warning` |
| `NASSnapshotsPastExpiry` | `nas-snapshot-janitor` left snapshots older than 14 days, for 1d | `warning` |
| `NASSnapshotJanitorStale` | no `nas-snapshot-janitor` run for 2 days, for 1d | `warning` |

On SCALE, CronJob `democratic-csi/nas-iscsi-guard`
(`platform/truenas-exporter/iscsi_guard.py`, every 10 minutes, same key)
sets `auth_networks` on every target that differs from the four nodes;
on CORE it logs `core, nothing to do`. The node list is the ConfigMap
`nas-iscsi-auth-networks`, read by both. Tests: `tests/test_iscsi_guard.py`.

CronJob `democratic-csi/nas-snapshot-janitor`
(`platform/truenas-exporter/snapshot_janitor.py`, daily at 09:00 UTC, same
key) destroys the pre-change snapshots older than 14 days while every
backup is fresh, and pushes its counts to the Pushgateway
([backups.md: Pre-change snapshots](backups.md#pre-change-snapshots)).
Tests: `tests/test_nas_snapshot_janitor.py`.

The NAS's own alerts are shown, not paged: they include conditions already
known, such as the daily `RESTAPIUsage` alert. Tests:
`tests/test_truenas_exporter.py`, `tests/prometheus/nas_test.yaml`.

```sh
kubectl -n democratic-csi port-forward deploy/truenas-exporter 9814:9814 > /dev/null 2>&1 &
PF=$!
sleep 3
curl -s -m 30 http://localhost:9814/metrics | grep -E '^truenas_(up|pool_healthy)'
kill "$PF"
```

Expected: `truenas_up 1` and `truenas_pool_healthy{pool="..."} 1` for
`homelab` and `boot-pool`.

## LAN inventory

`lan-inventory` (`platform/lan-inventory/inventory.py`, Python standard
library, JSON logs) sends an ARP request to every address of the node's /24
every 5 minutes, twice, and records each reply: `lan_device_present{mac, ip,
random_mac}` (1 per MAC and IP that answered the last scan; `random_mac` is
the locally administered bit, set by phones and laptops with a private
address), `lan_inventory_devices`, `lan_inventory_scan_success` and
`lan_inventory_scan_timestamp_seconds`, on port 9815, scraped every 60 s by
ServiceMonitor `monitoring/lan-inventory`. ARP only reaches the LAN from a
node's own interface, so the pod runs with host networking and CAP_NET_RAW,
as root with every other capability dropped (Kubernetes grants added
capabilities to uid 0 only); `monitoring` enforces the privileged Pod
Security level. No MAC address is kept in git: the baseline is the last 30
days of Prometheus data.

PrometheusRule `homelab-lan` (`routes/lan-alerts.yaml`), evaluated every 5
minutes:

| Alert | Fires when | Severity |
| --- | --- | --- |
| `LANNewDeviceSeen` | a fixed (vendor) MAC answers that did not answer in the 30 days before the last hour; quiet during the first day of data; held through missed scans (`keep_firing_for: 1h`), so one push per device; resolves about two hours later | `warning` |
| `LANInventoryFailing` | no completed scan for 30m | `warning` |
| `LANInventoryAbsent` | no `lan_inventory_devices` for 30m | `warning` |

The scan sees what answers ARP on the LAN: Cilium answers for the
LoadBalancer addresses and Talos for the API VIP, with a node's MAC. A
device that changes its private MAC (some phones rotate it per day) shows up
as new each time, which is why randomised MACs raise no alert (the Homelab / LAN dashboard counts them). Tests: `tests/test_lan_inventory.py`,
`tests/prometheus/lan_inventory_test.yaml`.

```sh
kubectl -n monitoring logs deploy/lan-inventory --tail=3
```

Expected: JSON lines with `"msg": "scan"`, `"ok": true` and a `devices`
count.

## Logs

Vector (`platform/vector`, Argo CD app `vector`, namespace `logging`) runs
one pod per node and reads every container log in `/var/log/pods`. Each line
is parsed: JSON first, then logfmt (a line starting with `key=value`); the
fields land under `attributes`, Kubernetes metadata under `kubernetes`. Any
other line stays a plain `message` with `parse_failed=true`. Vector counts
every event and exports metrics only: since 2026-12-23 no store keeps the
logs (SigNoz removed, #2886), and the store comes with the stack choice of
#801 ([decisions.md](decisions.md#no-log-store-until-the-stack-is-chosen)).
Meanwhile, read pod logs with `kubectl -n <namespace> logs <pod>` while the
kubelet keeps the files, and Talos logs with
`talosctl -n <node> logs <service>` and `talosctl -n <node> dmesg`. An event
dropped inside Vector is counted in `vector_component_discarded_events_total`,
which `LogPipelineDiscarding` watches.

Talos auditd records are all counted by record type,
`vector_audit_records_total{node, type}` (`AVC`, `SYSCALL`, `BPF`, ...).
`AuditAVCRateHigh` (`action: auto`, dashboard only) fires when one node logs
more than 10 SELinux AVC records a second for 30 minutes, usually a volume
without the SELinux label
([runbooks/pv-selinux-label.md](runbooks/pv-selinux-label.md)).

It also takes the node's Talos logs, which Talos sends as JSON lines over TCP
to the host-network listeners ([talos.md](talos.md#why-it-is-like-this)):

| Source | Listener | `log_source` |
| --- | --- | --- |
| `talos_services` (machined, kubelet, etcd, containerd, ...) | `127.0.0.1:6050` | `talos-service` |
| `talos_kernel` (kmsg) | `127.0.0.1:6051` | `talos-kernel` |
| `pods` (`/var/log/pods`) | none | `pods` |

Talos fields map to `service` (`talos-service`), `message` (`msg`) and
`attributes.level`. The pod runs in the host network for these listeners;
its API (probes) binds `127.0.0.1:8686`, its metrics port `9598` the node's
addresses.

Vector's own metrics are scraped by the PodMonitor `monitoring/vector` (port
9598): `vector_component_received_events_total`,
`vector_component_errors_total`, `vector_component_discarded_events_total`,
`vector_log_events_total{namespace, source, parse_failed}` and
`vector_audit_records_total{node, type}`.

```sh
kubectl -n logging get ds vector
kubectl get --raw '/api/v1/namespaces/monitoring/services/kube-prometheus-stack-prometheus:9090/proxy/api/v1/query?query=sum%20by%20(parse_failed)%20(rate(vector_log_events_total%5B5m%5D))' |
  jq -r '.data.result[] | "\(.metric.parse_failed) \(.value[1])"'
```

Expected: `DESIRED 4`, `READY 4`, then the rate of parsed (`false`) and
unparsed (`true`) lines per second.

The pod runs as uid 0 with every capability dropped and a read-only root:
the log files are root-owned, and Kubernetes gives a non-root container no
ambient capabilities. Its hostPath mounts and the host network are why
`logging` enforces Pod Security `privileged`.

## Runtime (Tetragon)

Tetragon (`platform/tetragon`, chart `tetragon` 1.8.0, Argo CD app
`tetragon`, namespace `tetragon`, PSA `privileged`) runs one eBPF agent per
node and records process exec and exit, plus the events of the vendored
upstream TracingPolicies in `platform/tetragon/policies/` (list, commit and
what is left out in its `SOURCE`; MITRE ATT&CK mapping in `controls.yaml`).
The vendored policies only record. Enforcing policies go in
`platform/tetragon/enforce/` (CI checks their exceptions, alert and tests),
each with its pod exceptions in `exceptions.yaml`; their rollback to monitor
mode, gate, flip and watch:
[runbooks/tetragon-enforcement.md](runbooks/tetragon-enforcement.md).

| Policy | Records | MITRE ATT&CK |
| --- | --- | --- |
| `privileges-raise` | uid or gid set to 0; capabilities raised with `capset`; an unprivileged user namespace | T1068; T1611 for the last two |
| `monitor-kernel-modules` | kernel module requests and loads | T1547.006 |
| `bpf-library-policy` | BPF program loads, map creation, BPF filesystem access | T1014 |
| `loader` | shared libraries mapped at exec | T1574.006 |

| Enforcing policy | Action | Mode | MITRE ATT&CK |
| --- | --- | --- | --- |
| `homelab-block-userns` | `Sigkill` a pod process creating a user namespace without `CAP_SYS_ADMIN` | `enforce` | T1611 |
| `homelab-block-module-load` | `Override` (`EPERM`) a kernel module load from a file (`finit_module`) in a pod | `enforce` | T1547.006 |

In `enforce` mode a match is blocked and pages `RuntimeBlocked`. In
`monitor` mode a match is a would-be block: it is counted and pages
`RuntimeBlocked`, nothing is killed or refused.

Observe-only homelab policies, in `platform/tetragon/observe/`, record a hook
no vendored policy has, as the observe period of a later block:
`homelab-observe-module-load-data`, a kernel module load from memory
(`init_module`, `security_kernel_load_data` with `LOADING_MODULE`, T1547.006),
host and pods. Its events raise the review alert
[RuntimeKernelModuleLoadFromMemory](runbooks/alerts/RuntimeKernelModuleLoadFromMemory.md),
no page (#2024).

The canary policy, `homelab-canary-files` in `platform/tetragon/canary/`,
only records: a read of the decoy ServiceAccount token in a pod labelled
`homelab.lilalala.com/canary: plant` (MITRE T1552.001). Its events page
`CanaryTokenTouched` day and night; the Runtime* alerts ignore it. Plants,
drill and response: [runbooks/canary-tokens.md](runbooks/canary-tokens.md).

- Events: JSON on the `export-stdout` container's stdout, which Vector
  reads and counts (`vector_log_events_total{namespace="tetragon"}`); no
  store keeps it. Exported: every policy event and every process exec
  in a pod, except what `exportDenyList` in `platform/tetragon/values.yaml`
  keeps to metrics:
  - exec on the host and in `kube-system`/`tetragon`;
  - `privileges-raise` events of host `/usr/bin/runc`: runc becoming root
    on every container start and exec probe, which the Runtime* alerts
    allowlist;
  - runc's own `init` exec in a container (`/proc/self/fd/6`);
  - the exec events the agent makes from `/proc` at start for the
    processes already running (flag `procFS`): their `time` is the
    process start, days old after a restart. The live exec was exported
    when it happened, except for a process started while no agent ran
    (node boot before the sensors load, the rollout gap, an agent crash):
    that process keeps only the metric, with no exec event exported;
  - fixed polling loops, each matched on namespace, container, binary,
    parent and arguments: the democratic-csi node plugin, CNPG's
    `pg_isready`, `jamulus-ping`, Calibre-Web's `sleep 5`, Immich's network
    statistics and the eMMC wear sidecar.

  The metrics count every event before these lists, so the alerts, the
  canary and the dashboards see the dropped ones too. The export file is on
  the `/run` tmpfs, 10 MiB and two rotated copies. It outlives the pod, so
  the sidecar starts at its end (`tail -n 0`): a new pod ships only events
  written after it starts.
- Metrics: the chart's ServiceMonitor, labels `namespace`, `workload` and
  `binary`.

Check:

```sh
kubectl --request-timeout=10s -n tetragon get ds tetragon
kubectl --request-timeout=10s get tracingpolicies
kubectl --request-timeout=10s -n tetragon exec ds/tetragon -c tetragon -- tetra tracingpolicy list
kubectl --request-timeout=10s -n tetragon logs ds/tetragon -c export-stdout --since=10m \
  | jq -cR 'fromjson? | .process_kprobe | select(.policy_name == "privileges-raise" and .process.binary == "/usr/bin/runc" and .process.pod == null)' \
  | wc -l
```

Expected: 4/4 ready, seven policies, each `enabled` in the agent; the two
`homelab-block-*` in their mode above; `0` host runc events in the export.

## SigNoz

SigNoz Community Edition (`platform/signoz`, chart `signoz` 0.146.0, Argo CD
app `signoz`, namespace `signoz`) is the log and trace store, on a 14-day
trial. UI at `https://signoz.lilalala.com`: the oauth2-proxy
`signoz-sso` (Keycloak client `signoz`, group `admins`, a fresh login after
12 hours), then SigNoz's own login (one admin; the password is
`admin-password` in `platform/secrets/signoz-sso.sops.yaml`).

| Component | What | Storage |
| --- | --- | --- |
| `signoz` | UI and query service | metadata (users, dashboards, saved views) in SQLite, PVC `signoz-db-signoz-0`, 1 GiB, `iscsi`, backed up nightly ([backups.md](backups.md#s3-repositories)) |
| `signoz-otel-collector` | OTLP receiver: gRPC 4317, HTTP 4318 | none |
| ClickHouse (`signoz-clickhouse`, Altinity operator) | logs and traces, one replica, memory limit 6 GiB | 50 GiB `iscsi`, disposable: not backed up |
| `signoz-zookeeper` | ClickHouse's coordination, one replica | 2 GiB `iscsi` |

CiliumNetworkPolicies with default-deny ingress
(`platform/signoz/resources/network-policy.yaml`): the Gateway reaches only
`signoz-sso`, `signoz-sso` only the UI, the nodes only the collector's
OTLP/HTTP port (Vector runs on the host network, so it has a node identity,
not a pod one: any host-network process could send logs, none can read
them), and nothing outside the namespace reaches ClickHouse or
ZooKeeper. The chart's ClickHouse password is its fixed default, so that
policy is the control.

Pod Security: `baseline` enforced, `restricted` warned. The chart exposes no
container security context for ClickHouse and its operator.

Login: the organisation `homelab` is registered and self-registration is
closed, so new users join only by invite. The free edition's only SSO method
is Google on an authenticated domain, which sends `hd=<domain>` and rejects a
token from any other domain; a personal `gmail.com` account has no `hd`, so
the login stays the local admin password. With a Google Workspace domain the
redirect URI is `https://signoz.lilalala.com/api/v1/complete/google`. The
password login stays reachable as break-glass at
`https://signoz.lilalala.com/login?password=Y`. Why:
[decisions.md](decisions.md#signoz-login-keycloak-first-google-only-on-a-workspace-domain).

```sh
kubectl -n signoz get pods
kubectl -n signoz get chi
```

Expected: every pod `Running` (the `signoz-telemetrystore-migrator` Job
`Completed`), and `signoz-clickhouse` with status `Completed`.

Retention is set once in the UI (Settings → General): logs 15 days, traces
7 days. SigNoz stores no metrics: Prometheus keeps them.

### ClickHouse system logs

ClickHouse logs about itself into the `system` database (`zookeeper_log`,
`query_log`, `part_log` and others). They only help debug ClickHouse, and at
the chart's 30 days they would fill the volume: `zookeeperLog` keeps 2 days,
the rest 7 (`clickhouse.clickhouseOperator` in `platform/signoz/values.yaml`).

When a table's definition changes (a TTL here, or a ClickHouse upgrade),
ClickHouse renames the old table to `<name>_0`, `_1`, ... and writes to a new
one. Nothing reads the old copies. List them, then drop them (only `system`
tables whose name ends in `_<digits>`):

```sh
kubectl -n signoz exec chi-signoz-clickhouse-cluster-0-0-0 -c clickhouse -- clickhouse-client -q "SELECT name, formatReadableSize(total_bytes) FROM system.tables WHERE database='system' AND match(name, '_log_[0-9]+\$')"
```

```sh
kubectl -n signoz exec chi-signoz-clickhouse-cluster-0-0-0 -c clickhouse -- sh -c 'for t in $(clickhouse-client -q "SELECT name FROM system.tables WHERE database='"'system'"' AND match(name, '"'_log_[0-9]+\$'"')"); do clickhouse-client -q "DROP TABLE system.$t SYNC"; done'
```

Space comes back at once.

ClickHouse's container log goes to SigNoz from Warning up only (`pods_route`
in `platform/vector/values.yaml`): its info lines are written into the same
volume, so a ClickHouse stuck in a retry loop would fill it.

The alert for this volume is `SigNozVolumeNearlyFull` (`action: review`, no
notification): `PersistentVolumeNearlyFull` and `PersistentVolumeCriticallyFull`
skip namespace `signoz`, as its telemetry is disposable and serves no
user-facing app.

### SigNoz trial

Trial: 2026-10-17 to 2026-10-31 (14 days from the first day SigNoz
receives logs from every source). Recording rules in
`platform/kube-prometheus-stack/routes/signoz-trial.yaml`, panel "SigNoz trial
gate" on Homelab / Storage. The trial passes only if all hold over the window:

| Criterion | Series | Threshold |
| --- | --- | --- |
| ClickHouse working-set memory, p95 | `signoz_trial:clickhouse_memory_p95_bytes` | < 6 GiB |
| ClickHouse restarts and OOM kills (upgrades aside) | `signoz_trial:clickhouse_restarts` | 0 |
| ClickHouse volume growth | `signoz_trial:volume_growth_bytes_per_day` | < 2 GiB a day |
| Volume used at the configured retention | `signoz_trial:volume_projection_ratio` | < 70% |
| Unparsed log lines | `signoz_trial:parse_failed_ratio` | < 1% |
| Events Vector discarded | `signoz_trial:discarded_events` | 0 |
| Sources delivering: pods, Talos services, Talos kernel | `signoz_trial:sources_present` | 3 |
| The UI loads from the phone | manual | yes |

`signoz_trial:pass` is 1 when the first seven hold. On 2026-10-31: read it
over the window; if it passed and the phone check did, drop "trial" from this
page; if not, remove SigNoz and point Vector's sink at Loki (the fallback in
"Why it is like this").

Two alerts fire when the log pipeline goes blind (`action: review`,
warning: the Alerts dashboard, no notification, as logs are not a user-facing
service): `LogPipelineDiscarding` (Vector discards events for an hour) and
`SigNozCollectorAbsent` (no collector up for an hour). Nothing in SigNoz
pages; its own alert rules are not used.

## Stack comparison

Namespace `o11y-compare` (Argo CD app `o11y-compare`,
`clusters/homelab/platform/o11y-compare.yaml`) holds the Grafana-stack side of
the experiment that picks one observability stack (#801, spec
[observability-stack-choice](../.kiro/specs/observability-stack-choice/design.md)).
`otel-fanout` receives OTLP/HTTP, sends each signal to its store here and
the spans to Honeycomb. Experiment A also sent every signal to SigNoz;
SigNoz is out of experiment B.

| Component | Source | Holds | Storage |
| --- | --- | --- | --- |
| `otel-fanout` | chart `opentelemetry-collector`, `platform/o11y-compare/values-otel-fanout.yaml` and the generated `values-otel-fanout-honeycomb.yaml` | nothing: in-memory queues, one per exporter (`otlp_http/loki`, `otlp_http/tempo`, `otlp_http/prom`, `otlp_http/honeycomb`) | none |
| `loki` | chart `loki` (grafana-community), monolithic, `values-loki.yaml` | logs, 60 days, no results cache | 5 GiB `iscsi`; WAL in memory |
| `tempo` | chart `tempo` (grafana-community), monolithic, `values-tempo.yaml` | traces, 60 days, no metrics generator | 5 GiB `iscsi`; WAL and live-store blocks in memory |
| `prometheus-o11y-compare` | Prometheus `o11y-compare`, `platform/o11y-compare/resources/prometheus.yaml` | OTLP metrics, 60 days or 4 GB; scrapes nothing, no rules, no Alertmanager | 5 GiB `iscsi` |

The volumes are disposable telemetry, like ClickHouse's: not backed up. The
three stores prefer ClickHouse's node, so query times compare on the same
hardware. Network policies are enforced from the start
(`platform/o11y-compare/resources/network-policy.yaml`, `90-enforcement.yaml`).
Renovate holds every chart and image in the experiment's files
(`no-automerge`, branches `renovate/o11y-compare-*`) while the experiment
runs.

Experiment B is running: `o11y-loadgen` runs one replica and both
`homelab-dashboard` roles export. The stores keep 60 days, so experiment
A's data (from 2026-12-09) stays until 2027-02-07. The web role sets
`DASHBOARD_FAULT=fr-light@2026-12-23T07:00:00Z/2026-12-23T13:00:00Z`: in
that window, synthetic requests for a French page with the `light` theme wait
1.5 s and three in ten of them answer 500. Visitors and the blackbox
probes never send the synthetic header, so they never see it, and no
attribute, metric or log line marks a faulty request
([design, The fault](../.kiro/specs/observability-stack-choice/design.md#the-fault)).

Spans also go to Honeycomb (EU region, free plan, environment
`homelab-o11y`, one dataset per `service.name`), in their own pipeline
`traces/honeycomb`, so Tempo keeps the unfiltered copy. Exporter
`otlp_http/honeycomb` sends to `https://api.eu1.honeycomb.io` with the
ingest key as header `x-honeycomb-team`: env `HONEYCOMB_INGEST_KEY` from
Secret `o11y-compare/honeycomb`, key `ingest-key`
(`platform/secrets/o11y-honeycomb.sops.yaml`). `otel-fanout` reaches it
through `world` on 443 in its network policy. The pipeline's last
processor, `transform/honeycomb`, keeps only the keys of
`dashboard/internal/telemetry/allowed-keys.json` on resource, scope, span
and span event attributes, and clears the span status message. Its
`error_mode` is `propagate`: a failing statement drops that batch for
Honeycomb, never sends it unfiltered. The processor is the generated
`platform/o11y-compare/values-otel-fanout-honeycomb.yaml`, the chart's
second value file; after a change to `allowed-keys.json`, run
`python3 scripts/o11y-dashboards-render.py`. `tests/test_o11y_compare.py`
fails when the pipeline could send a key outside the allow-list, or when
the allow-list holds a key that identifies a visitor (`client.address`,
`user_agent.original`, `url.query`, `enduser.*` and the rest of
`FORBIDDEN`).

To stop sending to Honeycomb, one pull request removes the
`traces/honeycomb` pipeline, the `otlp_http/honeycomb` exporter and the
`extraEnvs` entry from `values-otel-fanout.yaml`, the second value file
from `clusters/homelab/platform/o11y-compare.yaml` and the `world` rule
from the `otel-fanout` policy, then runs `task render`. Tempo's pipeline
does not change. The Secret goes with the rest of the experiment (below).

In Grafana, the data sources `o11y-loki`, `o11y-tempo` (trace to logs by
trace ID) and `o11y-prom` read the stores; Explore and the Logs, Traces and
Metrics Drilldown apps work on them. The main Prometheus scrapes
`otel-fanout` (`otelcol_exporter_sent_*`, `otelcol_exporter_send_failed_*`
per `exporter`) and `prometheus-o11y-compare`.

Nothing here pages: the volume and pod-runtime alerts skip namespace
`o11y-compare`, and no store has an alert rule or a contact point.

`o11y-loadgen` (`platform/o11y-compare/loadgen/loadgen.py`) sends one
request every 5 s to `homelab-dashboard-web:8080` with the header
`X-Homelab-Synthetic: o11y-loadgen`, so its spans carry
`app.synthetic=true`. Path, `theme` cookie and method come from a fixed
seed (`LOADGEN_SEED`), so both experiments replay the same mix. It calls
the Service directly: the public Gateway figures and the blackbox SLO do
not count it; `homelab_dashboard_http_requests_total` does. It never
retries and logs one JSON line a minute (requests, errors by status); a bad
`LOADGEN_*` value logs one `ERROR` line and exits 2.

Both stacks show the same dashboard, `O11y compare / homelab-dashboard`: the
same 11 panels in the same order, each running the same question in its own
query language.

| Stack | Dashboard | File | Loaded by |
| --- | --- | --- | --- |
| Grafana | uid `o11y-compare-a`, default folder | `platform/o11y-compare/grafana/o11y-compare-a.json` | ConfigMap `monitoring/grafana-dashboard-o11y-compare-a` (label `grafana_dashboard: "1"`), the Grafana sidecar |
| SigNoz | name `o11y-compare-a` | `platform/o11y-compare/signoz/o11y-compare-a.json` | `scripts/o11y-signoz-dashboards.py`, once after a change merges |

`platform/o11y-compare/bench/queries.json` is the single source of every panel
and benchmark query: per query id (`M1`-`M3`, `L1`-`L4`, `T1`-`T5`) the Grafana
targets (data sources `o11y-prom`, `o11y-loki`, `o11y-tempo`) and the SigNoz
`/api/v5/query_range` body, with `noCache` on every body and, for logs, the
filter `scope_name = 'homelab-dashboard'` (the OTLP copy; Vector's copy of the
same stdout lines has scope `vector`). `T5` is benchmark-only: `__TRACE_ID__`
stands for the trace ID the benchmark reads first. Edit `queries.json`, then
render both dashboard files:

```sh
python3 scripts/o11y-dashboards-render.py
```

Expected: `wrote <file>` for each file that changed. `--check` exits 1 when a
committed file differs from its render; `tests/test_o11y_compare.py` runs the
same comparison in CI. After the merge, import into SigNoz (it reads the admin
password from `platform/secrets/signoz-sso.sops.yaml` with sops and opens its
own port-forward):

```sh
KUBECONFIG=<kubeconfig> scripts/o11y-signoz-dashboards.py --dry-run
KUBECONFIG=<kubeconfig> scripts/o11y-signoz-dashboards.py
```

Expected: `would create` or `would replace 'O11y compare / homelab-dashboard'`,
then `created` or `replaced` with the dashboard id. On a failed step it prints
`error: <step>: <reason>` and exits 1.

Experiment B compares the Grafana stack with Honeycomb on two objectives of
the web role at 99.5%: requests not answered 5xx, and requests answered
within 100 ms. `platform/o11y-compare/bench/queries-b.json` holds the SLO
panels (`S1`-`S6`), the hunt queries (`H1`-`H3`) and the burn-rate alert
pairs as queries (`A1`-`A8`). The same render script writes Grafana's
`O11y compare / SLO` (uid `o11y-compare-slo`, ConfigMap
`monitoring/grafana-dashboard-o11y-compare-slo`) and
`platform/o11y-compare/honeycomb/o11y-compare-slo.json`. From that file,
`scripts/o11y-honeycomb-board.py` creates or replaces the Honeycomb board
`O11y compare / SLO`, its saved queries and the calculated fields
`sli_available` and `sli_fast`. It uses the configuration key in
`platform/secrets/o11y-honeycomb-config.sops.yaml` and prints the board and
query URLs as JSON; `--dry-run` writes nothing. The benchmark runs B's
Grafana queries only: Honeycomb's query API is not on its free plan. The
measurement: [runbooks/o11y-compare.md](runbooks/o11y-compare.md).

The CronJob `o11y-bench` (`platform/o11y-compare/bench/`) is suspended for
good: `scripts/o11y-compare-measure.py --bench` creates one Job from it per
measurement, which runs every `queries.json` query on both stacks with the
Viewer logins of Secret `o11y-compare/o11y-bench`. The measurement itself
(soak check, disk, query time, works checklist) and switching the
experiment off with `OTEL_SDK_DISABLED`:
[runbooks/o11y-compare.md](runbooks/o11y-compare.md).

```sh
kubectl --request-timeout=10s -n o11y-compare get pods,pvc
```

Expected: `otel-fanout`, `loki-0`, `tempo-0`, `prometheus-o11y-compare-0`
and `o11y-loadgen-<hash>` Running and Ready; three PVCs `Bound`.

To switch it off, one PR removes, then runs `task render`:

- `clusters/homelab/platform/o11y-compare.yaml`, its line in
  `clusters/homelab/platform/kustomization.yaml`, the namespace in
  `infrastructure/namespaces/namespaces.yaml` and its `enforce-default-deny`
  in `90-enforcement.yaml`;
- the benchmark Secret: the `./o11y-bench.sops.yaml` line of
  `platform/secrets/secret-generator.yaml`,
  `platform/secrets/o11y-bench.sops.yaml` and its `.example`, its line in
  `scripts/seal-secrets-from-env.sh` and its row in `ci/secret-rotation.tsv`;
  the Honeycomb files `platform/secrets/o11y-honeycomb*.sops.yaml` and their
  rows in `ci/secret-rotation.tsv`, with the generator line, `.example` and
  seal-script line of `./o11y-honeycomb.sops.yaml` (the configuration and
  MCP files have none of these).
  Left in, `secrets-platform` fails every sync once the namespace is gone
  (`CreateNamespace` creates only its own destination), which pages
  `ArgoCDSyncStuck` and starts an auto-rollback;
- the `OTEL_*` env of both roles, `apps/homelab-dashboard/web.yaml` and
  `collector.yaml` (or set `OTEL_SDK_DISABLED: "true"`), so the SDK stops
  retrying a missing Service;
- the rules that name `o11y-compare`: in
  `infrastructure/network-policies/56-homelab-dashboard.yaml` (egress to
  `otel-fanout`, ingress from `o11y-loadgen`), `88-monitoring.yaml` (ingress
  from `o11y-bench`, egress to the stores) and
  `platform/signoz/resources/network-policy.yaml` (`o11y-bench`,
  `otel-fanout`);
- `deploy/platform/o11y-compare/loadgen` in `ci/kind-workloads.txt` and
  `o11y-compare/o11y-bench` in `ci/non-backup-cronjobs.txt`.

Argo CD deletes the Application but not its objects (no resources
finalizer) and never prunes the namespace. After the merge:

- remove them with `kubectl delete namespace o11y-compare` and
  `kubectl -n monitoring delete configmap grafana-datasources-o11y-compare grafana-dashboard-o11y-compare-a grafana-dashboard-o11y-compare-slo`;
- delete the SigNoz dashboard in its UI;
- delete the service accounts `o11y-bench` with their tokens, in Grafana
  (Administration > Users and access > Service accounts) and in SigNoz
  (Settings > Service accounts). The Grafana token also works at
  `https://grafana.lilalala.com/api` from outside.

## Notifications

The alerts of the paging policy ([sre.md](sre.md#paging)) go as a webhook
POST to the hosted ntfy.sh topic in Secret `monitoring/alertmanager-notify` key `ntfy-url`, mounted at
`/etc/alertmanager/secrets/alertmanager-notify/ntfy-url` (`url_file`). The
topic name is the only credential: anyone who knows it can read and post, so
it is long, random and only in SOPS. Hosted ntfy.sh, not a self-hosted ntfy,
so a notification can still leave when the cluster or the NAS is in trouble.
Nothing goes to this topic from 23:00 to 08:00 Europe/Zurich
([quiet hours](sre.md#quiet-hours)). Key `ntfy-guard-url` (the same topic
plus `-guard`) gets `HomelabNodeNotReady` and `HomelabNASUnreachable` at any
hour, for the auto-rollback outage guard; do not subscribe to it.

ntfy formats the message itself: the receiver sends `X-Template: yes` and Go
templates in `X-Title`, `X-Message` and `X-Priority`
([inline templating](https://docs.ntfy.sh/publish/#message-templating)), all in
`platform/kube-prometheus-stack/values.yaml`.

What to do for each paging alert is in [runbooks/alerts/](runbooks/alerts/README.md),
one page per alert; each `action: human` rule links its page in `runbook_url`.

| Alert | Title | Priority |
| --- | --- | --- |
| `critical` firing | `CRITICAL: <alertname> (<namespace>)` | 5 (urgent) |
| `warning` firing | `Warning: <alertname> (<namespace>)` | 4 (high) |
| resolved | `Resolved: <alertname> (<namespace>)` | 2 (low) |

The body is one `summary` per alert, plus the `description` when the batch has
one alert, then the alert's `runbook_url` on the last line when it has one
(every `action: human` rule does; the tuppr chart rules do not). A batch
carries at most 5 alerts (ntfy caps a message at 4 KiB).

Subscribe: install the ntfy app, add the topic on server `ntfy.sh`. Test from
the Mac, without Alertmanager:

```sh
curl -m 10 -d "test" "https://ntfy.sh/<topic>"
# expected: a JSON line with "event":"message"; the phone shows "test"
```

Test the whole path with a synthetic persistent slow burn of a made-up app
(it resolves after 10 minutes):

```sh
kubectl -n monitoring exec alertmanager-kube-prometheus-stack-alertmanager-0 -c alertmanager -- \
  amtool alert add SLOErrorBudgetBurnSlowPersistent severity=warning action=human app=synthetic namespace=monitoring \
  --annotation=summary="Synthetic test" \
  --annotation=runbook_url=https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/SLOErrorBudgetBurnSlowPersistent.md \
  --start="$(date -u +%Y-%m-%dT%H:%M:%SZ)" --end="$(date -u -v+10M +%Y-%m-%dT%H:%M:%SZ)" \
  --alertmanager.url=http://localhost:9093
# expected after the 1m group_wait: "Warning: SLOErrorBudgetBurnSlowPersistent (monitoring)",
# body "Synthetic test", then the runbook URL
```

Pass `--start` with `--end`: with `--end` alone, amtool 0.34 sent a start
equal to the end time, and the alert did not notify.

Rotating the topic: a new one in `secrets.local.env` (`NTFY_TOPIC`), then
`rm platform/secrets/alertmanager-notify.sops.yaml && scripts/seal-secrets-from-env.sh`,
a pull request, and the new topic in the app.

### Heartbeat

Alertmanager sends the always-firing `Watchdog` alert every 5 minutes (route
`group_interval: 1m`, `repeat_interval: 5m`) as a webhook POST to the URL in
Secret `monitoring/alertmanager-notify` key `heartbeat-url`, mounted at
`/etc/alertmanager/secrets/alertmanager-notify/heartbeat-url` (`url_file`).
The provider alerts when the pings stop, which covers Prometheus, Alertmanager,
the cluster and the house's internet being down. While the key holds its
sentinel, every send fails: Alertmanager logs `Notify attempt failed` for
receiver `heartbeat`, and nothing else is affected.

Turning it on (one signup, then one secret edit):

1. Sign up at <https://healthchecks.io> (free tier), create a check with period
   5 minutes and grace 15 minutes, set its notification to the ntfy
   integration with the same topic as `ntfy-url` (one place for every
   notification), and copy its ping URL
   (`https://hc-ping.com/<uuid>`).
2. Put it in the Secret, then commit and open a pull request:

   ```sh
   task secrets:edit -- platform/secrets/alertmanager-notify.sops.yaml
   # replace the heartbeat-url value, save
   ```

   Or set `HEARTBEAT_URL=<ping URL>` in `secrets.local.env` and run
   `scripts/seal-secrets-from-env.sh --force`.
3. After Argo CD syncs `secrets-platform` (the mounted file follows within a
   minute or two, no restart): the check turns green within 5 minutes, and
   `kubectl -n monitoring logs alertmanager-kube-prometheus-stack-alertmanager-0 -c alertmanager --since=10m | grep -c 'Notify attempt failed'`
   prints `0`.

### Outside probe

The platform measured from the internet ([sre.md](sre.md#service-level)).
Every 5 minutes (`cron(0/5 * * * ? *)`, UTC, no flexible window, no retry)
EventBridge Scheduler invokes the Lambda function `homelab-outside-probe`
in eu-central-1 (OpenTofu module `bootstrap/outside-probe`,
[bootstrap.md](bootstrap.md)). The function GETs the 12 URLs of
`bootstrap/outside-probe/lambda/targets.json` with the checks of the
in-cluster `http_2xx` module: a 2xx status, valid TLS, no redirect, 10
seconds. A round is down when 6 or more fail. It POSTs the body
`<up|down> <failed>/<total> lag <seconds>s` to the ping URL of the
healthchecks.io check `homelab-outside`, `/fail` appended when down.

The check, in the project of the heartbeat: period 30 days, grace 30 days,
no integration. Only a round's own ping changes its state, so a silent
probe holds the last round's state. The check notifies nobody: Alertmanager
is the only paging path ([decisions.md](decisions.md)).

`outside-probe-exporter` (`platform/outside-probe/exporter.py`, Python
standard library, JSON logs, port 9175, namespace `monitoring`) reads the
check and its flips of the last 92 days every 5 minutes with a read-only
API key (Secret `monitoring/outside-probe`, key `api-key`), and turns the
flips into outages: a down flip opens one, an up flip closes it, one still
open ends at the read time. A failed read keeps the last good result.

| Series | Value |
| --- | --- |
| `outside_probe_source_configured` | 1 with a key, 0 while the Secret holds its `PENDING` sentinel |
| `outside_probe_source_up` | 1 when the latest read succeeded |
| `outside_probe_last_read_timestamp_seconds` | the time of the latest successful read |
| `outside_probe_up` | 1 while the check is `up` or in `grace`, 0 while `down`; absent while `new` or `paused` |
| `outside_probe_last_round_timestamp_seconds` | the check's last ping |
| `outside_probe_outage_start_timestamp_seconds{outage}`, `outside_probe_outage_end_timestamp_seconds{outage}` | each outage of the last 32 days, its start clamped to the window; `outage` is the unclamped start |

Reading it: `slo:availability:ratio_rate30d{app="platform"}` is the
figure, and Homelab / Overview shows it with its budget and the age of the
last round (panels 43 to 45). Silence of the outside probe beyond the
freshness bound for an hour raises `OutsideProbeBlind`
([runbook](runbooks/alerts/OutsideProbeBlind.md)); after an hour without a
successful read the platform series are absent and the dashboards show "No
data". A WAN outage longer than an hour therefore shows "No data" until the
cluster reads the check again, and then the whole outage.

The function's log is the CloudWatch Logs group
`/aws/lambda/homelab-outside-probe` (14 days): one line per round with the
state, the counts, the failed public hostnames and the lag.

Turning it on:

1. In the heartbeat's healthchecks.io project, create the check
   `homelab-outside` (slug `homelab-outside`, simple schedule, period and
   grace 30 days, every integration unticked) and a read-only API key
   (Settings, API Access).
2. Put `OUTSIDE_PROBE_PING_URL=<ping URL>` and
   `HEALTHCHECKS_READONLY_KEY=<key>` in `secrets.local.env`. Set the
   Actions secret from it, value on stdin:
   `gh secret set OUTSIDE_PROBE_PING_URL --repo ned-si/homelab`. Seal the
   key: `rm platform/secrets/outside-probe.sops.yaml &&
   scripts/seal-secrets-from-env.sh`, then a pull request.
3. The `tofu` workflow on `main` creates the function and its schedule. The
   check turns `up` within 5 minutes; its ping log reads `up 0/12 lag 3s`.
4. After Argo CD syncs `secrets-platform`, restart the exporter
   (`kubectl -n monitoring rollout restart deploy/outside-probe-exporter`):
   `outside_probe_source_up` is 1 within 5 minutes.

### Routing and inhibition

Which alerts notify, how they are grouped and what they inhibit is the paging
policy in [sre.md](sre.md#paging), implemented in
`platform/kube-prometheus-stack/values.yaml`. Several pod rules join
`kube_pod_info` with `group_left(node)` so that a node going down inhibits
them (`equal: [node]`); the SLO burn alerts carry the app's `namespace`
(recording rule `slo:app:info`) and the Argo CD alerts the Application's
destination namespace, so that an app outage inhibits the cause alerts of
that namespace. Do not remove those labels.

`scripts/ci/alertmanager-test.sh` (CI, alertmanager job) tests the routing: amtool
checks the receiver of every label set in `tests/alertmanager/routes.txt`, and
each scenario in `tests/alertmanager/*.json` (the Keycloak outage, a node
down, the NAS unreachable) is replayed against a real Alertmanager with the
repository's config, counting the notifications it sends.

`Watchdog` always fires, by design: the heartbeat provider alerts when it stops
arriving, which is the only way to learn that the cluster, Alertmanager or the
house's internet is down. Never silence it.

## Vulnerability priority

trivy-operator reports every fixable CVE (thousands); most are never
exploited. The Security dashboard ranks them deterministically, from public
data, no judgement:

| Signal | Source | Meaning |
| --- | --- | --- |
| fixable | trivy-operator `ignoreUnfixed`; every finding has a `fixed_version` | an image tag can remove it |
| KEV | CISA Known Exploited Vulnerabilities, `vuln_kev` | exploited in the wild |
| EPSS | FIRST EPSS, `vuln_epss_score` | probability of exploitation activity in the next 30 days |
| exposed | the workload's pods receive internet traffic, `vuln_workload_exposed` (below) | reachable from the internet through the Gateway or a port forward |

A workload is exposed when one of these Services selects its pods (other
workloads in the same namespace are not):

- the backend Service of an HTTPRoute;
- a LoadBalancer Service on a router forward (`FORWARDED_PORTS`, equal to
  `in_scope.forwarded_ports` of `docs/pentest/scope.yaml`);
- an upstream of an oauth2-proxy that one of those Services fronts
  (`PROXY_UPSTREAMS` in `platform/vuln-enrich/cronjob.yaml`, equal to the
  `uri`s of each alpha config in `deploy/`; a test checks both lists). The
  proxy forwards signed-in users, and the `theater` API routes skip sign-in.

The Gateway's LoadBalancer Service has no selector: it exposes the
`cilium-envoy` DaemonSet in `kube-system`, which terminates every Gateway
request. The workload is the pod's controller as trivy-operator names it: a
Deployment's ReplicaSet without its pod-template hash (so a rollout keeps the
name), a StatefulSet, a DaemonSet, a Job, else the pod. A Service that reaches
a pod some other way (a selectorless Service with hand-written endpoints) does
not count; none exists today.

`vuln:act_now:epss` (PrometheusRule `vuln-enrich`, `platform/vuln-enrich/rules.yaml`)
is one series per finding that is fixable, in an exposed workload, KEV or
EPSS above 0.1, and not waived, with the namespace, workload, image, package, installed and
fixed version, CVE and `kev` as labels and EPSS as the value: the Security
dashboard's "Applicable" table.
`vuln:applicable:count` and `vuln:findings:count` count the applicable and
all findings per scan (`scan="images"` here, `scan="own-code"` in
`homelab-vuln-scan`); the overview's "Applicable vulnerabilities" sums
them.

A KEV row of `vuln:act_now:epss` for one of our own images
(`image_registry="ghcr.io"`, `image_repository=~"ned-si/.+"`: the
dashboard, the portal, the site and Jamulus) pages after an hour:
`OwnImageKnownExploited` (warning, quiet hours, repeated daily). Upstream
images stay on the dashboard; Renovate moves their pins.

The data refreshes once a day. `VulnEnrichmentStale` (warning, `action:
review`: Alerts dashboard, no notification) fires when no push succeeded for 3 days. Run it now:

```sh
kubectl -n monitoring create job --from=cronjob/vuln-enrich vuln-enrich-manual
kubectl -n monitoring logs -f job/vuln-enrich-manual
# expected: {"msg": "pushed", "cves": <n>, "kev": <n>, ...}
kubectl -n monitoring delete job vuln-enrich-manual
```

Tests: `tests/test_vuln_enrich.py`, `tests/prometheus/vuln_enrich_test.yaml`.

Own code (the Go modules, Python requirements, workflow actions, OpenTofu
providers and CI tool pins) is scanned by the `vuln-scan` workflow four
times a day ([dependencies.md](dependencies.md#finding-vulnerable-dependencies)),
with the same rule: KEV plus exposure is what a person acts on now. Each
finding gets one class, first match wins; each class is a step of the run,
which github-exporter publishes and PrometheusRule `homelab-vuln-scan`
(`platform/kube-prometheus-stack/routes/vuln-scan-alerts.yaml`) reads. A
class step runs, and succeeds, only when its class has findings, so the run
fails only when the scan itself does:

| Class | Rule | Alert |
| --- | --- | --- |
| waived | an unexpired waiver in `ci/vuln-scan.yaml` names the advisory and the component | none, run summary |
| page | KEV in an exposed component, or malicious anywhere | `VulnScanKnownExploited`, pages (`warning`) |
| review | KEV in a component that is not exposed, or fixable and not tracked by Renovate | `VulnScanFindings`, Alerts dashboard |
| info | fixable and tracked by Renovate | `VulnScanTrackedByRenovate`, INFO |
| listed | neither fixable nor KEV, or not reachable and neither KEV nor malicious | none, run summary |

After the waiver check, a finding that is not reachable and neither KEV nor
malicious is `listed` without going through the other rows. Reachable: a Go
finding at symbol level (govulncheck sees a call), and every Python,
Actions and provider finding, for which OSV has nothing finer. Go package-
and module-level findings and every CI tool pin are not reachable: OSV
matches a tool on its whole Go module (the `KUBECTL` pin returns kubelet
advisories). Malicious: an OSV `MAL-` ID, or CWE-506 in the OSV record or
the KEV entry. A KEV that Renovate tracks still pages: merge now instead of
waiting.

Every component counts as exposed unless `ci/vuln-scan.yaml` lists it under
`not_exposed` with a reason, so a new component pages by default. Exposed
today: `dashboard` and `portal`. The others run in CI or on the operator's
Mac (`techradar`, `drumcharts`, `ci`, `esphome`, `bootstrap`, `.github`,
`tools`).

Tracked by Renovate: an update by `renovate[bot]` names the package with a
target at or above the fixed version, either an open pull request under 7
days old without the label `no-automerge` (its title or a row of its package
table), or a line of the Dependency Dashboard (issue #4) under `Awaiting
Schedule`, `Rate-Limited` or `Pending Status Checks`. Every other Dashboard
section, `Open` and `Other Branches` included, does not track. A version that
does not parse leaves the finding untracked, the noisier side.

A waiver in `ci/vuln-scan.yaml` `waivers` names an advisory ID or alias, a
component, a reason of at most 200 characters and an expiry at most 183 days
ahead. It can cover a page when the vulnerable path is proven unused. An
expired waiver stops applying and is listed in the run summary, so the
finding comes back by itself.

Every run also scans the canary in `tests/fixtures/vuln-scan/canary/`
(`requests` 2.19.1, `golang.org/x/text` v0.3.7 called at symbol level,
`tj-actions/changed-files` 45.0.7; `.fixture` files that no manifest reader
picks up): `Scan` fails when an advisory of its `expected.yaml` is missing,
`Classify` when the tj-actions one is not KEV and malicious. Canary findings
reach no class.

The class alerts read the newest run whose `Classify` step
passed, so a failed scan does not clear them; `VulnScanFailed` reports the
failed scan and `VulnScanNotRun` a scan missing for 36 hours (both review).
Why: [below](#why-it-is-like-this).
Tests: `tests/test_vuln_scan.py`, `tests/prometheus/vuln_scan_test.yaml`.

### Applicable findings

Both scans see everything; the number shown first is the applicable
findings, the ones that can hurt something that runs. The raw total comes
second, labelled "all findings, incl. not applicable". A finding is
applicable when:

| Scan | Applicable |
| --- | --- |
| running images (trivy-operator) | not waived, fixable, in a workload that is exposed, and in CISA KEV or with an EPSS above 0.1: a series of `vuln:act_now:epss`. A CVE without an EPSS score counts as 0 |
| own code (`vuln-scan`) | not waived, and either malicious, or in a component not under `not_exposed` (it runs in the cluster or ships in an image) and either in CISA KEV or fixable and reachable. Reachable: govulncheck at symbol level for Go; the other ecosystems have no call graph and count as reachable |

Every `page` finding is applicable. A `review` or `info` finding is
applicable only in a component that runs: a fixable advisory in the firmware
build (`esphome`) or a CI tool still raises `VulnScanFindings`, but is not
applicable. The run summary gives both counts and an Applicable column;
`classify` writes them as the outputs `applicable` and `all` and as the
notice `vuln-scan counts` (`applicable=<n> all=<n> page=<n> ...`).

The running-images count (`vuln:applicable:count{scan="images"}`) is the
number of distinct (workload, CVE) pairs among those series. A CVE in two
packages, two containers or two images of one workload counts once; the same
CVE in two workloads counts twice, once for each. The table lists one row per
workload, image and package, so it can have more rows than the count. The
"all findings" number (`vuln:findings:count{scan="images"}`) is per image:
Critical, High and Medium findings summed over distinct images.

An image finding that cannot be exploited here gets a waiver in
`platform/vuln-enrich/waivers.yaml` (PrometheusRule `vuln-waivers`): one
recording rule `vuln:waiver:expires_timestamp_seconds` per CVE and
workload, with `namespace`, `workload`, `image_repository`,
`image_digest`, `vuln_id`, `waived_on` and `reason` as labels and the
expiry (Unix seconds, about 90 days out) as the value. `vuln:act_now:epss`
drops a finding while its waiver's expiry is ahead and all five keys
match. The digest pins the waiver to the image that was assessed: the
Renovate bump that brings the fix, or any other new image, makes the
finding count again until someone re-assesses it. An expired waiver stops
applying on its own; delete it or renew it with a new date and reason.
Today two are waived until 2027-03-08 (assessed 2026-12-08):

- CVE-2026-111497 (Brotli decoder, KEV) in Calibre-Web Automated v4.0.8:
  nothing decodes Brotli in requests or ingested ebooks, the app needs a
  household login and the Kobo proxies are off; only responses from the
  fixed HTTPS peers Calibre-Web calls itself reach the decoder. Upstream
  [CWA #1656](https://github.com/crocodilestick/Calibre-Web-Automated/issues/1656).
- CVE-2026-44492 in Audiobookshelf 2.38.0 (`axios` 0.27.2): axios sends a
  request through the configured HTTP proxy even when `NO_PROXY` lists its
  IPv4 address, and `audiobookshelf` sets no `HTTP_PROXY`, `HTTPS_PROXY` or
  `NO_PROXY` (`apps/books/audiobookshelf.yaml`).

Severity words (Critical, High, Medium) are the advisory's own: trivy-operator's
severity for images. No count is called critical unless every finding in it
has that severity.

## Argo CD alerts

Failed deploys are alerts, not GitHub issues. PrometheusRule `homelab-argocd`
(`platform/kube-prometheus-stack/routes/argocd-alerts.yaml`) reads the
application controller's metrics (ServiceMonitor
`argo/argocd-application-controller`, label `release: kube-prometheus-stack`
in `bootstrap/argocd-values.yaml`):

| Alert | Fires when | Severity |
| --- | --- | --- |
| `ArgoCDAppDegraded` | an Application is `Degraded` for 5m | `critical` |
| `ArgoCDSyncFailed` | a sync ended `Failed` or `Error` in the last 10m | `warning` |
| `ArgoCDAppOutOfSync` | an Application is `OutOfSync` for 30m | `warning` |
| `ArgoCDAppStillOutOfSync` | an Application is `OutOfSync` for 3h (review: objects to prune, [runbook](runbooks/alerts/ArgoCDAppStillOutOfSync.md)) | `warning` |
| `ArgoCDAppStillProgressing` | an Application of any project but `signoz` (on trial) is `Progressing` for 1h (pages) | `warning` |
| `ArgoCDMetricsAbsent` | no `argocd_app_info` for 15m | `warning` |

A CronJob is always Healthy for Argo CD (`resource.customizations.health.batch_CronJob`
in `bootstrap/argocd-values.yaml`): one failed run does not make its app
Degraded, page `ArgoCDAppStillDegraded` or hold tuppr's health gate. A failed
run has its own alert (`KubeJobFailed`, `BackupNotFresh`, a check's alert).

They resolve on their own. An automatic rollback is recorded by its revert
pull request (label `auto-rollback`). The Homelab / Overview dashboard has two
annotations: `Argo CD failure` (red, while one of the first two alerts fires)
and `Argo CD recovery sync` (green, a successful sync of an app that failed in
the previous hour: the auto-rollback revert, or a fix).

Tests: `tests/prometheus/argocd_test.yaml`.

## SLOs

Each user-facing app (auth cinema theater watch media archive cook
syncthing nedsi blog homelab techradar charts wishlist) has one
availability SLO: 99.5% of its public blackbox probes succeed over 30 days,
an error budget of about 3.6 hours a month. grafana, signoz and
`observability` (the Grafana, SigNoz, Prometheus and Alertmanager probes)
get the same rules without a target, for the dashboards. Plain recording
rules in `platform/kube-prometheus-stack/routes/slo.yaml`, no SLO
generator: `slo:probe_error:ratio_rate<window>`,
`slo:availability:ratio_rate30d` and `slo:error_budget_remaining:ratio_rate30d`,
all by `app`.

Unmeasured time counts as down ([sre.md](sre.md#service-level)). Per probe
target, a window's ratio is the successful probes over the probes, where
the probes are the `probe_success` samples, the failed scrapes and the gaps:

| Rule | What it records |
| --- | --- |
| `slo:sli_seen:timestamp_seconds` | every 30 s, the time of the latest `blackbox-public` scrape, `max(timestamp(up))` |
| `slo:sli_gap_seconds` | once per gap, at the first scrape after it: the seconds since the previous scrape less one probe interval (30 s), when two consecutive scrapes are more than 2 minutes apart |
| `slo:probe_scrape_failed{scrape="failed"}` | every 30 s, a 0 per probe target whose scrape returned nothing (`up` 0) |

Each `slo:probe_error:ratio_rate<window>` sums `probe_success` and
`slo:probe_scrape_failed` by target, and adds the window's gap seconds
divided by 30 to every target's probe count. The gap is global: Prometheus
measured nothing, so every target, also one added after the gap, carries
it. Both recorded series started empty when the rules were deployed, so no
earlier gap counts and the 30-day figures did not move on deploy. Repo-policy
`outside-probe` keeps every `blackbox-public` Probe at `interval: 30s`, the
30 the rules divide by. The cost is a second read of `probe_success` per
window.

`slo:sli_coverage:ratio_rate30d` is the share of the 30 days that has probe
results (samples over the 2,880 a day of the 30s probes): until it reaches
100%, the 30-day figures cover a shorter window and one outage weighs more.
It does not count gaps; the overview shows it next to availability and
budget.

The platform figure (`app="platform"`) comes from the [outside
probe](#outside-probe), group `homelab.slo.platform`:

| Rule | What it records |
| --- | --- |
| `slo:platform_freshness_bound:seconds` | 840: the round period (300 s), the 95th percentile of the rounds' lag rounded up to a minute and at least 60 s (180 s, measured 2026-12-08), the exporter's read interval (300 s) and its scrape interval (60 s) |
| `slo:platform_measured_since:timestamp_seconds` | the first round Prometheus saw, kept from its own past values |
| `slo:probe_error:ratio_rate30d{app="platform"}` | the outages' seconds inside the time measured (an open one up to now) over that time, the 30 days or since the first round, whichever is shorter; absent without a successful read in the last hour |

The generic rules then give `slo:availability:ratio_rate30d{app="platform"}`
and `slo:error_budget_remaining:ratio_rate30d{app="platform"}`. The platform
has no `slo:app:info`, so no burn alert.

| Alert | Fires when | Severity |
| --- | --- | --- |
| `SLOErrorBudgetBurnFast` | burn rate above 14.4x over 1h and 5m, or 6x over 6h and 30m | `critical`, Grafana only |
| `SLOErrorBudgetBurnSlow` | burn rate above 3x over 1d and 2h, or 1x over 3d and 6h | `warning`, Grafana only |
| `SLOErrorBudgetBurnFastPersistent` | the 14.4x pair (1h and 5m) for 30m: still failing | `critical`, pages |
| `SLOErrorBudgetBurnSlowPersistent` | `SLOErrorBudgetBurnSlow` firing for 1d | `warning`, pages |
| `SLOProbesAbsent` | no `probe_success` for job `blackbox-public` for 15m | `warning` |
| `SLOTargetProbeAbsent` | no `probe_success` for one SLO target for 15m (quiet while `SLOProbesAbsent` fires) | `warning` |
| `SLOLatencyBudgetBurnSlow` | slow share above 3x the 1% budget over 1d and 2h, or 1x over 3d and 6h; quiet while an availability slow burn of the app is pending or firing and for a day after a fast one | `warning`, Grafana only |
| `SLOLatencyBudgetBurnSlowPersistent` | `SLOLatencyBudgetBurnSlow` firing for 1d | `warning`, pages |
| `OutsideProbeBlind` | for 1h, the exporter absent, its reads failing, no round ever recorded, or the latest round older than the freshness bound | `warning`, review |

Latency is an internal objective next to availability: 99% of probes succeed
within the app's threshold over 30 days ([sre.md](sre.md#latency)).
`slo:probe_fast` is 1 per target when its last probe succeeded within
`slo:latency_threshold_seconds{app}`, else 0 (a failed probe is slow too);
then `slo:probe_slow:ratio_rate<window>`, `slo:latency:ratio_rate30d` and
`slo:latency_budget_remaining:ratio_rate30d`, by `app`. The thresholds are
static in `slo.yaml`, from `scripts/slo-latency-thresholds.sh` (read-only,
through a port-forward):

```sh
scripts/slo-latency-thresholds.sh 14
# expected: one line per SLO app, e.g. "cook p95=0.106 threshold=0.25 slow=0.0002",
# then "data=<days>d", the days of probe data the figures cover
```

Prometheus keeps `retention: 30d` capped by `retentionSize: 34GiB` on a 40Gi
volume. At about 0.81 GiB of blocks a day, 30 days take about 24 GiB.
`retentionSize` counts the WAL and the head chunks too; the last 6 GiB of the
volume are for compactions.

The rules are unit-tested: `scripts/ci/promtool-check.sh` runs `promtool check
rules` on every rendered PrometheusRule and `promtool test rules` on
`tests/prometheus/*_test.yaml` (CI, promtool job).

## Silencing

Silences are imperative, expire on their own, and are the tool for planned
work. Before a planned disruptive change (a database image, a node reboot, a
cutover), silence what it will break, then start:

```sh
scripts/maintenance-silence.sh keycloak 30m "PR 123: keycloak-db image"
# expected: silenced namespace=keycloak alertname!="CanaryTokenTouched" for 30m: <silence id>
scripts/maintenance-silence.sh --expire <silence id>   # when done early
# expected: expired <silence id>
```

| Target | Silences |
| --- | --- |
| `<namespace>` | every alert with that `namespace`: its pods and workloads, its Argo CD Application, the app's SLO burns |
| `node/<node>` | every alert with that `node`: `HomelabNodeNotReady`, `KubeNodeNotReady`, the pod rules of `routes/alerts.yaml` |
| `cluster` | every alert except `Watchdog`, which keeps the heartbeat alive |

No target silences `CanaryTokenTouched`: a touched canary pages through
any maintenance ([runbook](runbooks/alerts/CanaryTokenTouched.md)).

The script runs `amtool silence add` inside
`alertmanager-kube-prometheus-stack-alertmanager-0` (so it needs `pods/exec`
in `monitoring`, the admin kubeconfig, not the agent's read-only one), with a
duration of 1 minute to 12 hours and the reason as the comment. The
Alertmanager UI shows and edits the same silences:

```sh
kubectl -n monitoring port-forward svc/kube-prometheus-stack-alertmanager 9093:9093
# http://localhost:9093 -> Silences
```

- Always set a duration; an indefinite silence is a deleted alert nobody
  remembers deleting.
- Match the narrowest target that works; `cluster` only for work that takes
  everything down (power, the switch, the NAS).
- A Talos or Kubernetes upgrade reboots one node at a time: one
  `node/<node>` silence per node, as each starts.

## When something looks healthy and is not

Two failure modes this cluster has had:

- A container stuck `Waiting` (`CreateContainerError`, `ImagePullBackOff`) does
  not crash-loop, so `KubePodCrashLooping` never sees it. Read `state`, not
  `lastState`, in `kubectl describe pod`. A stale containerd name reservation
  from a dead sandbox is cleared by deleting the pod (new UID, new name).
- A pod `Running 1/1` with nothing listening: the qBittorrent case
  ([runbooks/arr-qbittorrent.md](runbooks/arr-qbittorrent.md)). Only a readiness
  probe, or a check from outside like blackbox-exporter, catches it. The
  syncthing and qBittorrent LoadBalancer ports are not probed from inside: their
  network policies admit `world` only, so a pod's probe would be dropped.

## Why it is like this

- Parity first: the chart was adopted with its running values, and alerting is
  new behaviour that ships in its own changes
  ([decisions.md](decisions.md#adopt-at-parity-change-afterwards)).
- SigNoz, not Loki, as the log store: the goal is wide structured events and,
  later, traces; ClickHouse queries arbitrary fields, Loki indexes only labels.
  The cost is a heavier stack and a double login (SSO for Keycloak is
  Enterprise only), hence the 14-day trial with fixed thresholds. Fallback if
  it fails: Loki single binary on S3, with Vector's `loki` sink; Vector stays.
  Paging stays in Prometheus: one tested paging path.
- Vector as a DaemonSet in its own `privileged` namespace `logging`:
  it reads host paths and listens on the host network, which should not
  share a namespace with Prometheus. Talos sends its logs over TCP to
  `127.0.0.1` on the same node. Rejected: a LoadBalancer address (Talos sends
  before Cilium is up, and the logs would cross the LAN) and UDP (silent
  loss).
- Vector buffers in memory only: a disk buffer would write to the eMMC. Pod
  logs block when full, because the kubelet keeps the files; Talos logs drop
  the newest, counted.
- One parser for every app (JSON, then logfmt, else `parse_failed=true`).
  Rejected: per-app parsers; an app with unstructured logs gets its format
  fixed at the source.
- ClickHouse data is disposable: its volume is on `iscsi` (reclaim
  `Delete`) and not backed up; only SigNoz's metadata (users, dashboards,
  saved views) is. Rejected: ClickHouse `BACKUP ... TO S3`, which backs up
  the disposable part.
- Hosted ntfy.sh plus an external heartbeat: one person, one phone, no account
  and open source. A self-hosted ntfy was rejected for now: it would go down
  with the cluster it reports on. Pushover was the earlier plan; it needs a
  paid app per platform for the same result.
- Only symptoms and a few infrastructure criticals notify
  ([sre.md](sre.md#why-it-is-like-this)): sending every `warning` and
  `critical` sent eight notifications for one Keycloak outage.
- Tetragon's noise is dropped from the export, not from SigNoz's retention:
  runc and the fixed polling loops were 95% of Tetragon's rows and add
  nothing to an investigation, while the metrics still count them. The
  cost: `kubectl logs ... -c export-stdout` no longer shows them either, and
  no runbook starts from them. Dropping them in Vector was rejected: Tetragon
  and Vector would still handle every event, and `vector_log_events_total`
  would count events SigNoz never stores.
- Gaps from the probe scrapes' own timestamps, one global series: a
  promtool test can reproduce a gap with missing input samples, and one
  31-day read every 30 seconds is cheap. The cost is that a target added
  after a gap carries it while it is in the window. Rejected: a gap per
  target, about 1.9 M samples read per evaluation for a rare error. Two
  scrapes 120 seconds apart are not a gap: one missed scrape and its retry
  would be noise.
- Gaps and scrape failures count from the deploy of the rules because both
  are recorded series that started empty then, so no cutoff timestamp has
  to be kept or removed. Rejected: counting `up` 0 directly, which has
  history and would have counted earlier failed scrapes retroactively.
- The platform's freshness bound is derived from the measured cadence (the
  round period, the 95th-percentile lag, the exporter's read and scrape
  intervals), in one rule that the alert and the collector read, because
  EventBridge Scheduler documents no bound in seconds for its invocations.
- `outside-probe-exporter` reads healthchecks.io and Prometheus computes
  the platform figure, so Grafana and the public dashboard show the same
  number. Rejected: the dashboard collector reading healthchecks.io itself
  (Grafana's figure would depend on the public dashboard), and a per-day
  gauge from the exporter (a second implementation of the Zurich days the
  collector already has).
- The platform's measurement starts at the first round Prometheus saw,
  kept from the rule's own past values. Rejected: the check's oldest flip
  (it depends on how healthchecks.io records a new check's first ping) and
  a timestamp written into the rules (the merge time is unknown when the
  pull request is written).
- Credentials as mounted files, not values: nothing about the destination
  devices is in git.
- eMMC wear from sysfs through a node-exporter sidecar: Talos has no metric
  for it, and reading the file through the Talos API needs the `os:admin`
  role, which no pod should hold. The sidecar reuses node-exporter's
  read-only host mount, so it adds no privilege.
- The own-code scan runs on GitHub Actions, which already has Go, each
  module's pinned govulncheck, the checkout and a read token. Rejected: a
  CronJob in the cluster, which needs a new first-party image to build and
  patch, itself more code to scan.
- The scan's edges: the hook repositories of `.pre-commit-config.yaml` are
  not scanned, since Renovate's pre-commit manager bumps them and OSV has no
  ecosystem for hook repositories. Downloaded tools and providers get no
  signature or release-key check: the lock-file hashes and the sha256 of
  `scripts/ci/install-tool.sh` already pin the bytes. `GOTOOLCHAIN=auto` in
  `vuln-scan.yaml`: a module whose `go` line is newer than the runner's Go
  fetches that toolchain, verified against `sum.golang.org`, so drift
  between modules cannot break the scan.
- Four schedules a day and `VulnScanNotRun` after 36 hours, because GitHub
  drops or delays scheduled runs here: 36 hours tolerates one day of dropped
  slots without waking anyone. Every run is a full scan, since a skipped one
  would clear the class alerts. Rejected: a trigger from outside GitHub,
  which needs a token with `actions: write` for a read-only job, and chaining
  to `renovate-next`, which couples the merge train to a scanner.
- Classes reach Prometheus as step conclusions that `github-exporter` reads
  from the public API, without a token. A finding never fails the run, so a
  red run means a broken scan. Rejected: a run that fails on any finding (one
  bit: a KEV, a stuck patch and a blind scanner look the same), an artifact
  or a results branch (downloads need authentication, a branch needs
  `contents: write`), and SARIF to code scanning (reading it back needs a
  `security_events` token).
- A page is KEV in an exposed component, the same rule as for images, or
  malicious code anywhere: a compromised action or tool runs in CI with the
  workflow's tokens without waiting to be reached. EPSS changes no class:
  own-code findings are a handful, and Go advisories have no CVE to score
  until one is assigned. A finding without a fix and without KEV is only
  listed, as `ignoreUnfixed` does for images.
- Findings that are not reachable stay listed unless KEV or malicious:
  otherwise the CI tool pins would raise review alerts for code we never run,
  each needing a waiver renewed every 183 days.
- Renovate tracking stops after 7 days or on `no-automerge`: a green update
  merges within hours, so an older one is failing CI or waiting on a person.
  The three tracking Dashboard sections clear by themselves (a schedule, a
  rate limit, a CI run); `Open` would bypass the age and label rules.
- The scan pages at `warning`, held during quiet hours and repeated daily:
  the fix is a pull request merged in the day, so a night page would enable
  nothing sooner. No `category: security`, which means a runtime detection.
