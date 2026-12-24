# Design: media-home (as-is)

## Overview

```mermaid
flowchart LR
  PW[Plex watchlist] -->|import lists| SR[Sonarr / Radarr]
  RC[recyclarr, daily] -->|TRaSH profiles + overrides| SR
  PR[Prowlarr: indexer policy] --> SR
  PR -->|books tag only| LL[LazyLibrarian]
  SR --> QB[qBittorrent] --> NFS[(NAS media share)]
  LL --> QB
  QS[qbittorrent-private-seed, 10 min: private seeds, preferences] --> QB
  QC[qbittorrent-cleanup, 10 min: stale downloads, blocked imports] --> QB & SR & LL
  QW[qbittorrent-watchdog, 5 min: restarts a stalled session] --> QB
  QC -->|queue figures| PG[(Pushgateway)]
  SM[arr-search-missing, nightly: bounded missing searches] --> SR
  SM -->|run event| PG
  BZ[Bazarr: EN+FR, ES for orig-es, forced FR for kids-fr] --> NFS
  NFS --> PX[Plex] & JF[Jellyfin]
  NFS --> ABS[Audiobookshelf] & CWA[Calibre-Web Automated]
  HA[Home Assistant] --> HPG[(home-assistant-postgresql)]
  HA <--> MQ[Mosquitto] <--> Z2M[Zigbee2MQTT, 0 replicas]
```

Media files live on the NAS share `192.168.1.228:/mnt/homelab/k8s/nfs`, mounted
inline; app state is on iSCSI volumes; the *arr apps use CNPG databases.

## Components

| Path | Role |
| --- | --- |
| `apps/theater/{sonarr,radarr,lidarr,prowlarr}.yaml` | *arr apps with exportarr sidecars, waiting for their database |
| `apps/theater/recyclarr.yaml` | TRaSH profiles and the score overrides |
| `apps/theater/bazarr.yaml` | Bazarr, its PostSync `bazarr-settings` and the CronJob `bazarr-nightly` |
| `apps/theater/arr-import-lists.yaml` | PostSync `arr-import-lists` (Plex Watchlist) |
| `apps/theater/qbittorrent.yaml`, `qbittorrent-private.yaml` | qBittorrent on `192.168.1.200`, the private-seed CronJob, which also applies the managed preferences (`preferences.json`) |
| `apps/theater/qbittorrent-cleanup.yaml` | CronJob `qbittorrent-cleanup`: strikes and removes stale downloads through the app that grabbed them; its import pass (`imports.py`) imports, rejects, clears or leaves complete downloads Sonarr and Radarr did not import; pushes the queue and import figures |
| `apps/theater/qbittorrent-watchdog.yaml` | CronJob `qbittorrent-watchdog`: restarts qBittorrent when downloads with seeds in their swarm should move and under 2 MiB/s arrives in both intervals of three samples over 4 minutes while the container uses half a core or more (cgroup `cpu.stat`), after logging its per-thread CPU; at most twice an hour; never an idle, seeding-only or fresh session ([theater.md](../../../docs/theater.md#download-stalls)) |
| `apps/theater/arr-search-missing.yaml` | CronJob `arr-search-missing`: each night a bounded search for missing episodes and films, never-searched and oldest-searched first; skips on a long queue, the disk rule or indexer back-off; pushes its run event |
| `apps/theater/sso.yaml`, `httproute.yaml` | `theater-sso` and the path routing on `theater.lilalala.com` |
| `apps/theater/{plex,jellyfin}.yaml` | Players, off SSO |
| `apps/theater/lazylibrarian.yaml`, `apps/books/` | Book acquisition and the two book apps |
| `apps/home/` | Home Assistant, its config, HTTP and energy stores, Mosquitto, Zigbee2MQTT, database, backups, ServiceMonitor |
| `esphome/`, `scripts/esphome.sh`, `scripts/ci/esphome-check.sh` | The solar bridge's firmware, its build and flash from the Mac, the `esphome` CI job ([home-automation.md](../../../docs/home-automation.md#firmware)) |
| `jamulus/`, `.github/workflows/jamulus-publish.yaml`, `apps/jamulus/` | The Jamulus image from the upstream .deb, its signed publish, the server on `192.168.1.202` UDP 41124 ([jamulus.md](../../../docs/jamulus.md)) |
| `platform/jamulus-probe/` | Protocol ping exporter for `JamulusDown` |
| `apps/seerr/` | Seerr, its database `seerr-postgresql` with backups, the HTTPRoute on `wishlist.lilalala.com`, the PostSync `seerr-settings` ([seerr.md](../../../docs/seerr.md)) |
| `scripts/plex-invite.py` | Plex invitations from the operator's local list, GET and POST only ([add-a-person](../../../docs/runbooks/add-a-person.md#9-plex)) |
| `apps/paperless/` | Paperless-ngx on SQLite, Valkey, the taxonomy as code (`config/`, PostSync `paperless-apply`, nightly `paperless-apply-nightly`), `paperless-backup` with the export, `paperless-canary` |
| `scripts/paperless-import.py` | One-off import of existing files from the Mac, as the editor |
| `platform/backup-verify/restore-paperless.yaml` | Monthly restore of the export into a throwaway Paperless |
| `scripts/check-indexers.sh` | Read-only indexer policy check against Prowlarr |
| `platform/kube-prometheus-stack/routes/arr-alerts.yaml` | `ArrIndexersFailing`, `QBittorrentQueueStuck`, `QBittorrentCleanupStale`, `QBittorrentImportReview`, `QBittorrentStallUnrecovered`, `QBittorrentWatchdogStale` |
| `platform/kube-prometheus-stack/routes/paperless-alerts.yaml` | `PaperlessIngestFailing`, `PaperlessIngestSlow` |
| `platform/kube-prometheus-stack/routes/home-energy.yaml` | `EnergyReaderDown`, `EnergyReadingsMissing`, `SolarBridgeNotConnected`, the solar recording rules |
| `platform/kube-prometheus-stack/routes/jamulus-alerts.yaml` | `JamulusDown` |

Runbooks: [arr-qbittorrent](../../../docs/runbooks/arr-qbittorrent.md),
[subtitles](../../../docs/runbooks/subtitles.md),
[QBittorrentImportReview](../../../docs/runbooks/alerts/QBittorrentImportReview.md). Paperless:
[paperless.md](../../../docs/paperless.md).

## Decisions

| Decision | Where |
| --- | --- |
| One oauth2-proxy routing by path; app form logins kept as break-glass | [theater.md](../../../docs/theater.md#why-it-is-like-this) |
| TRaSH profiles by `trash_id`, deviations as score overrides, two profiles only | [theater.md](../../../docs/theater.md#why-it-is-like-this) |
| Private trackers automatic for freeleech only; private torrents force-started | [theater.md](../../../docs/theater.md#why-it-is-like-this) |
| qBittorrent preferences through the WebUI API; stale downloads removed by a script, not Decluttarr or Cleanuparr; the stuck-queue signal a review alert | [theater.md](../../../docs/theater.md#why-it-is-like-this) |
| Blocked imports in the cleanup's second pass, not a sibling job; imports by ids onto items without a file only; archives rejected, not extracted; ambiguous, anime, kids-language, edition-pin and keep-seeding cases left for a person; the actions switch in `rules.json` | [theater.md](../../../docs/theater.md#why-it-is-like-this) |
| Bazarr settings through the API, SQLite not CNPG | [theater.md](../../../docs/theater.md#why-it-is-like-this) |
| One `books` namespace; the library as an inline NFS volume narrowed by `subPath` | [books.md](../../../docs/books.md#why-it-is-like-this) |
| Zigbee coordinator on a Pi over TCP, recorder on CNPG, no `hostNetwork`, hass-oidc-auth | [home-automation.md](../../../docs/home-automation.md#why-it-is-like-this) |
| The inverter through an ESPHome board, the meter through a ready-made P1 reader, firmware built on the Mac, the vendor part encrypted, the Energy dashboard from git, review-only energy alerts | [home-automation.md](../../../docs/home-automation.md#why-it-is-like-this) |
| Jamulus: a central server over SonoBus, our image from the upstream .deb, port 41124, unlisted with the internet behind the router rule, the DNS name from external-dns's `service` source, our own UDP probe, no SLO | [jamulus.md](../../../docs/jamulus.md#why-it-is-like-this) |
| Seerr: Plex sign-in only without a Keycloak gate (an accepted risk), auto-approval within a quota, English by default, no notifications, hidden from the public pages | [seerr.md](../../../docs/seerr.md#why-it-is-like-this), [decisions.md](../../../docs/decisions.md#seerr-one-plex-login-an-accepted-risk) |
| Plex invitations only from the operator's list, never changing an existing share; no downloads for invitees | [add-a-person](../../../docs/runbooks/add-a-person.md#9-plex), [decisions.md](../../../docs/decisions.md#no-plex-downloads-for-invitees) |
| The media library is not backed up | [backups.md](../../../docs/backups.md#why-it-is-like-this) |
| Paperless: the web app as the only way in, git owns the taxonomy, a private space per person (`members`) with the editor's documents shared with `readers` unless `private`, a nightly plain-file export, SQLite kept | [paperless.md](../../../docs/paperless.md#why-it-is-like-this), [decisions.md](../../../docs/decisions.md#paperless-a-private-space-for-everyone) |

## Subtitles (Requirement 6)

One script, `settings.py` in the ConfigMap `bazarr-config`, runs as the
PostSync Job `bazarr-settings` (`MODE=sync`) and the CronJob `bazarr-nightly`
(`MODE=nightly`, 22:30 UTC).

| Step | sync | nightly |
| --- | --- | --- |
| Auto tagging rules in Sonarr and Radarr: `kids-fr` (quality profile `HD-Kids-FR`), `orig-es` (original language Spanish), `kids-fr-es` (both) | yes | |
| Bazarr settings: languages, profiles, providers, embedded subtitles, interval search off | yes | |
| Profile of every series and movie, computed from Sonarr and Radarr | yes | yes |
| Start the wanted searches (series, movies) | | yes |

| Profile | ID | Languages | Tag |
| --- | --- | --- | --- |
| `en-fr` | 1 | en, fr | none (default) |
| `kids-fr-es` | 2 | en, fr, fr forced, es | `kids-fr-es` |
| `kids-fr` | 3 | en, fr, fr forced | `kids-fr` |
| `en-fr-es` | 4 | en, fr, es | `orig-es` |

- Bazarr gives a tagged title the first profile, by ID, whose tag it carries,
  at every hourly sync. `kids-fr-es` has the lowest tagged ID because its
  titles also carry `kids-fr` and `orig-es`.
- The *arr apps apply auto tags at their next refresh of a title, not when a
  rule is saved. The script computes each profile from the quality profile
  and the original language itself, so existing titles are right at once and
  the tags only serve Bazarr between runs.
- Embedded subtitles count (`use_embedded_subs`); PGS and VobSub are ignored
  (`ignore_pgs_subs`, `ignore_vobsub_subs`), so a bitmap-only language gets a
  text download.
- Providers without an account: Gestdown (Addic7ed's catalogue), TVSubtitles,
  YIFY Subtitles, Subtitulamos.tv (en, es; series), Subtis (es; films),
  Sous-Titres.eu and Subsynchro (fr). Podnapisi is no longer in Bazarr 1.6;
  Addic7ed itself needs an account and a captcha solver; Subscene closed;
  OpenSubtitles.com needs an account (none exists). Bazarr pauses a provider that
  answers "too many requests" (1 h by default) and adaptive searching retries a
  title without results after 3 weeks, then weekly.
- Coverage metrics: the Deployment `subtitle-exporter` (theater, stdlib
  Python) reads Bazarr's API every 15 minutes with the key in Secret `bazarr`
  and serves `subtitles_required` and `subtitles_missing` per kind, language
  and forced flag; the Usage dashboard shows `1 - missing / required`.

## Error handling

| Failure | What happens |
| --- | --- |
| *arr cannot reach qBittorrent | [arr-qbittorrent runbook](../../../docs/runbooks/arr-qbittorrent.md) |
| An indexer breaks the policy | `scripts/check-indexers.sh` prints `FAIL`; fix it in Prowlarr |
| Indexers fail for 6 h (login, cookie, locked account) | `ArrIndexersFailing` pages |
| A managed qBittorrent preference does not take | `qbittorrent-private-seed` fails naming the key; `KubeJobFailed` (INFO) |
| Dead downloads hold the queue | `qbittorrent-cleanup` removes them, the owner searches again; still nothing downloaded for 12 h: `QBittorrentQueueStuck` (review) |
| A missing episode or film was not found when searched | `arr-search-missing` searches it again on a later night; a failed run is `KubeJobFailed` (INFO) and the next night runs |
| `qbittorrent-cleanup` keeps failing | `QBittorrentCleanupStale` (review) after 1 h 30 |
| A complete download the apps cannot import | the import pass imports it by ids, or rejects and searches again, or clears it; one it leaves for a person for 24 h: `QBittorrentImportReview` (review) |
| qBittorrent stops transferring with its WebUI up | `qbittorrent-watchdog` restarts it (Automation timeline event); stalled at every check for 1 h: `QBittorrentStallUnrecovered` (page); the watchdog not running: `QBittorrentWatchdogStale` (review) |
| Keycloak down | theater apps: port-forward and the local form login; Home Assistant: `?skip_oidc_redirect=true` |
| A PostSync settings Job fails | the `theater` sync fails; auto-rollback applies ([gitops-delivery](../gitops-delivery/design.md)) |
| `bazarr-nightly` fails | `KubeJobFailed` (INFO); the next night retries; coverage stays flat on the Usage dashboard |
| A provider rate-limits or goes down | Bazarr throttles it and searches the others |
| `paperless-apply` refuses a configuration (`400`) | the `paperless` sync fails; auto-rollback reverts the merge |
| The Paperless backup or export fails | the Job fails before restic starts; `KubeJobFailed` pages |
| Uploads stop being findable | `PaperlessIngestFailing` or `PaperlessIngestSlow` pages |
| An energy reader goes offline or its readings stop | `EnergyReaderDown` or `EnergyReadingsMissing` (review); the solar bridge cannot reach the inverter in daylight: `SolarBridgeNotConnected` (review); runbooks [esphome-devices](../../../docs/runbooks/esphome-devices.md), [grid-reader](../../../docs/runbooks/grid-reader.md) |
| Jamulus stops answering its ping | `JamulusDown` (review) after 15 minutes; [jamulus.md](../../../docs/jamulus.md#error-handling) |
