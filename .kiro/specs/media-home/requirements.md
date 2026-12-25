---
kind: area
status: living
created: 2026-10-16
---
# Requirements: media-home (as-is)

## Introduction

The household's films, series, music, books and home automation. Namespace
`theater` holds the media stack (Plex, Jellyfin, the *arr apps, Prowlarr,
qBittorrent, Bazarr, Recyclarr, LazyLibrarian); `books` holds Audiobookshelf
and Calibre-Web Automated; `home` holds Home Assistant, Mosquitto and
Zigbee2MQTT; `paperless` holds Paperless-ngx, a private document space per person;
`jamulus` holds the Jamulus server for playing music together live
(Requirement 10); `seerr` holds Seerr, where people with a Plex share ask
for films and series (Requirement 11).
The household reaches these apps from the portal at `lilalala.com`
(namespace `portal`, [first-party-sites](../first-party-sites/requirements.md#requirement-5-the-household-portal)
Requirement 5, [docs/portal.md](../../../docs/portal.md)),
which shows each person the tiles of their groups; every app keeps its own
name.
This spec records what they do today. Detail:
[docs/theater.md](../../../docs/theater.md),
[docs/books.md](../../../docs/books.md),
[docs/home-automation.md](../../../docs/home-automation.md),
[docs/paperless.md](../../../docs/paperless.md),
[docs/jamulus.md](../../../docs/jamulus.md),
[docs/seerr.md](../../../docs/seerr.md).

Non-goals:
- Backing up the media library or the audiobook files (re-acquirable).
- Subtitle providers that need an account or a paid API key.
- Device-specific Home Assistant setup in git (location, integrations and
  devices stay in its UI; the repo is public).

## Requirements

### Requirement 1: Releases picked by policy, not by hand

**User story:** As the operator, I want Sonarr and Radarr to grab the right
release on their own, in the audio the viewer needs.

#### Acceptance criteria

1. DAILY at 06:00, THE CronJob `recyclarr-sync` SHALL sync two TRaSH profiles
   per app, `HD-Original` and `HD-Kids-FR`; a wrong `trash_id` fails the job.
   (`apps/theater/recyclarr.yaml`)
2. THE profiles SHALL score `x264` +50, `x265 (HD)` -10000 and 5.1/6.1/7.1
   Surround +100 on top of TRaSH. (read-only score check in
   [theater.md](../../../docs/theater.md#deviations-from-trash))
3. WHEN a title uses `HD-Kids-FR`, Sonarr and Radarr SHALL tag it `kids-fr`
   and Bazarr SHALL also fetch forced French subtitles for it (Requirement 6).
   (PostSync Job `bazarr-settings`)
4. WHEN a title is added to the Plex watchlist, Sonarr or Radarr SHALL add it
   with `HD-Original` and search for it, within 6 hours. (PostSync Job
   `arr-import-lists`)

### Requirement 2: Private trackers stay healthy

**User story:** As the operator, I want private trackers used only in ways
that keep the account in good standing.

#### Acceptance criteria

1. A private or semi-private indexer SHALL be automatic only with
   freeleech-only on; without that option it SHALL be manual only; it SHALL
   never carry the `books` tag; indexers listed as must-stay-disabled SHALL be
   disabled. (`scripts/check-indexers.sh`: one `ok` per indexer, exit 0)
2. EVERY 10 minutes, THE CronJob `qbittorrent-private-seed` SHALL force-start
   every private torrent, so it seeds past the 10-active queue until removed.
   (`apps/theater/qbittorrent-private.yaml`)
3. IF Prowlarr indexers fail for 6 hours, THEN THE system SHALL page with
   `ArrIndexersFailing`. (`tests/prometheus/arr_test.yaml`)

### Requirement 3: Admin UIs behind SSO, clients still work

**User story:** As the operator, I want the admin UIs behind Keycloak while
TV and mobile clients keep working.

#### Acceptance criteria

1. THE oauth2-proxy `theater-sso` SHALL guard every `/arr/*` path of
   `theater.lilalala.com` for groups `admins` and `TheaterAdmins`.
   (`apps/theater/sso.yaml`, `platform/keycloak/realm/platform.conf`)
2. THE `/arr/<app>/api/...` paths and the Sonarr and Radarr feeds SHALL skip
   the SSO login and still require the app's API key. (`--skip-auth-route`)
3. Plex and Jellyfin SHALL stay off SSO so their TV apps can sign in.
4. WHEN `theater` syncs, ITS smoke hook SHALL get an answer from Sonarr,
   Radarr, Lidarr, Prowlarr, qBittorrent, Plex and Jellyfin.
   (`components/postsync-smoke`)

### Requirement 4: Books from acquisition to reader

**User story:** As a household member, I want ebooks and audiobooks in their
apps without manual file moves.

#### Acceptance criteria

1. WHEN LazyLibrarian finishes an ebook, THE file SHALL land in
   `books/ingest` and Calibre-Web Automated SHALL import it; audiobooks land
   in the Audiobookshelf library. ([books.md](../../../docs/books.md#acquisition))
2. LazyLibrarian SHALL get only indexers tagged `books`, which only public
   indexers carry. (`scripts/check-indexers.sh`)
3. Audiobookshelf and Calibre-Web SHALL log in through Keycloak clients
   `audiobookshelf` and `calibre-web`, with a local break-glass admin.

### Requirement 5: Home automation baseline

**User story:** As a household member, I want Home Assistant with one login
and its history kept.

#### Acceptance criteria

1. THE Home Assistant recorder SHALL use CNPG cluster
   `home-assistant-postgresql`, with WAL archiving, a daily base backup and a
   nightly `pg_dump` in `home/configs`. (`apps/home/database.yaml`,
   `cnpg-backup.yaml`, `backup.yaml`)
2. Home Assistant SHALL log in through Keycloak (`hass-oidc-auth`, public
   client `home-assistant`, PKCE); group `HomeAssistantAdmins` gets admin;
   the local `owner` stays as break-glass.
3. Mosquitto SHALL refuse anonymous clients; users come from the SOPS Secret
   `mosquitto-users`. (`apps/home/config/mosquitto/mosquitto.conf`)
4. Zigbee2MQTT SHALL stay at 0 replicas until its coordinator is online.
   (`apps/home/zigbee2mqtt.yaml`)
5. Prometheus SHALL scrape Home Assistant's `/api/prometheus` every 60 s for
   the "Home" dashboard. (ServiceMonitor `home/home-assistant`)
6. THE Energy dashboard SHALL come from git
   (`apps/home/config/energy-store.json`, written over `.storage/energy` on
   every start). It SHALL read the solar bridge (`esphome/`) over its
   native API, through the `home-assistant` egress rule to `192.168.1.21`
   on TCP 6053, and the grid reader, a ready-made P1 reader, through its
   core integration's local API on TCP 80 or 443 at its reserved address.
   It SHALL hold one solar source and one grid source per tariff, with no
   costs, and every statistic ID in it SHALL be an entity of the solar
   bridge's firmware or of the grid reader's mapping.
   (`tests/test_home_energy.py`;
   [home-automation.md](../../../docs/home-automation.md#energy))
7. THE solar bridge (`esphome/solar-bridge.yaml`) SHALL only read the
   inverter, over classic Bluetooth: no `button`, `switch`, `number` or
   `select`; no outbound client or local UI (`mqtt`, `http_request`,
   `web_server`, `captive_portal`, a fallback access point, `sntp`,
   `dashboard_import`, mDNS); the fixed address
   `192.168.1.21` with gateway `0.0.0.0` and no DNS server; its API key
   and OTA password from `!secret`; its clock from Home Assistant (time
   platform `homeassistant`, no SNTP). (`tests/test_esphome.py`) IT SHALL
   reboot itself after 90 minutes of daylight without inverter data, at
   most twice a local day, never at night, without a clock or while the
   auth latch holds, and the latch SHALL survive its software resets.
   (`esphome/lib/recovery.h`, `tests/test_esphome_recovery.py`,
   `guard recovery`)
8. `scripts/esphome.sh` SHALL validate, build, flash and stream the logs
   of the solar bridge from `esphome/`, with ESPHome locked by hashes
   (`esphome/requirements.txt`, updated by Renovate), decrypting the build
   secrets only into a private temporary directory it always removes, and
   SHALL refuse a placeholder or malformed secret, naming the key and
   never the value. EVERY change under `esphome/` SHALL pass
   `esphome config` in `ci` without the age key, on generated secrets and
   the committed inverter stub. THE solar bridge SHALL be built only from
   its inverter component at the pinned SHA with the sealed patch
   applied, and `guard latch` SHALL refuse a patched source or a firmware
   image without the auth-failure latch, before any upload.
   (`scripts/ci/esphome-check.sh`, `tests/test_esphome.py`)
9. Git SHALL name no device: the inverter package (`inverter.yaml`), with
   its community component pinned by full commit SHA, and the patch to
   that component (`inverter.patch`) SHALL exist only inside
   `esphome/secrets/esphome.sops.yaml`, and no YAML file under `esphome/`
   outside `secrets/` SHALL have an `external_components` key. Docs say
   "the solar inverter", "the utility smart meter", "the solar bridge",
   "the grid reader". (`tests/test_esphome.py`)
10. THE only `toCIDR` rules of the `home-assistant` egress SHALL be TCP
    6053 to the boards' addresses in their firmware, TCP 443 to the Hue
    bridge's `/32` and at most one other, the grid reader's `/32` on TCP
    80 and 443; its HTTPS rule to the internet SHALL except the private
    ranges, so no LAN host is reached without its own rule (#2007).
    (`tests/test_home_energy.py`) Home Assistant SHALL keep
    no host network, USB or Bluetooth. (Pod Security `restricted` on
    namespace `home`; Kyverno `disallow-host-namespaces`,
    `disallow-host-path` and `disallow-privileged-containers`, with no
    exception for it)
11. THE recorder SHALL exclude the grid reader's per-phase entities and
    its two totals, so its 5-second poll adds under 60,000 state rows a
    day, and SHALL exclude no entity of the energy store.
    (`tests/test_home_energy.py`)
12. `EnergyReaderDown` (a reader offline for 1 hour),
    `EnergyReadingsMissing` (no grid power for 1 hour, or no solar power
    above 0 W for 2 days, while the reader is online) and
    `SolarBridgeNotConnected` (more than 20 changes an hour of the solar
    bridge's Bluetooth connection for 1 hour, the sun up the whole time,
    silent at night) SHALL carry
    `action: review` and route to `null`, and stay silent before a reader
    is added and while Home Assistant is down. THE only house values in a
    recording rule SHALL be solar production: the group
    `homelab.home-energy.recording` SHALL hold exactly
    `home:solar_power_watts:max`, `home:solar_energy_today_kwh:max` and
    `home:solar_energy_month_kwh:max`, each selecting only `sensor.solaire_*`
    entities, never a grid entity.
    (`tests/prometheus/home_energy_test.yaml`,
    `tests/alertmanager/routes.txt`,
    `tests/test_home_energy.py::test_no_recording_rule_reads_the_grid`)
13. Today's and the month's solar rules SHALL read the utility meters
    `sensor.solaire_production_journaliere` (daily cycle) and
    `sensor.solaire_production_mensuelle` (monthly cycle), both on
    `sensor.solaire_production_totale` and reset in Home Assistant's time
    zone, Zurich; the recorder SHALL keep both. THE template sensor
    `sensor.temperature_interieure` SHALL carry the heating's house
    reading as a `measurement`, so it has long-term statistics.
    (`tests/test_home_energy.py::test_solar_meters`,
    `tests/prometheus/home_energy_test.yaml`; review of
    `apps/home/config/configuration.yaml`)
14. THE role `ha_statistics_reader` of `home-assistant-postgresql` SHALL
    log in with no superuser, createdb, createrole, replication or
    bypassrls attribute, a connection limit, and its password from the
    sealed `ha-statistics-reader`; it SHALL have `SELECT` on `statistics`,
    `statistics_short_term`, `statistics_meta` and `homelab.tariffs` only,
    never on `states`. (`tests/test_ha_statistics_reader.py`; through
    Grafana's `ha-statistics`, a query on `states` fails with
    `permission denied`)
15. THE PostSync Job `statistics-reader-setup` (wave 5, before the smoke)
    SHALL grant those reads and reload `homelab.tariffs` from the sealed
    `energy-tariffs` on every `home` sync; a file that does not load SHALL
    keep the previous periods, log `FAIL: tariffs.csv not loaded` and not
    fail the sync. (`tests/test_ha_statistics_reader.py`; the log of
    `job/statistics-reader-setup` ends `ok: grants and <n> tariff periods`)
16. THE ingress of `home-postgres` SHALL admit 5432 from Grafana and from
    `statistics-reader-setup` besides Home Assistant, its backup Job, the
    operator and backup-verify. (`infrastructure/network-policies/70-home.yaml`,
    `task render:check`)
17. THE reader's password and the tariff periods SHALL be sealed:
    `apps/secrets/ha-statistics-reader.sops.yaml`,
    `apps/secrets/energy-tariffs.sops.yaml` and
    `platform/secrets/grafana-datasource-ha-statistics.sops.yaml` (one
    password value in the reader and the datasource), each with a row in
    `ci/secret-rotation.tsv`; `docs/secrets.md` SHALL name the reader as
    the exception to "PostgreSQL passwords never exist in git" and give
    its rotation. No file in git SHALL hold the utility's name or a tariff
    price. (`scripts/secrets-check.sh`,
    `scripts/ci/secret_rotation.py coverage`; review)

### Requirement 6: Subtitles for the whole library

**User story:** As a viewer, I want English and French subtitles on every
film and episode, and Spanish ones when Spanish is the original language.

#### Acceptance criteria

1. Bazarr SHALL want English and French subtitles for every series and movie
   (profile `en-fr`, the default).
2. WHEN a title's original language in Sonarr or Radarr is Spanish, Sonarr
   and Radarr SHALL tag it `orig-es` and Bazarr SHALL also want Spanish
   (profile `en-fr-es`).
3. WHEN a title is tagged `kids-fr`, Bazarr SHALL also want forced French
   (profile `kids-fr`, or `kids-fr-es` when it is also `orig-es`).
4. WHEN `theater` syncs and every night, THE profile of every existing series
   and movie SHALL be set from these rules, not only for new titles.
5. An embedded or external text subtitle (SRT, ASS) SHALL count as present;
   an image subtitle (PGS, VobSub) SHALL NOT, so Bazarr fetches a text one
   that Plex does not burn in.
6. Bazarr SHALL use only providers that need no account, and IF a provider
   rate-limits, THEN Bazarr SHALL pause it (built-in throttling).
7. EVERY night at 22:30 UTC, THE CronJob `bazarr-nightly` SHALL start Bazarr's
   wanted search for series and movies; Bazarr's own interval search SHALL be
   off.
8. THE Homelab / Usage dashboard SHALL show subtitle coverage per language
   for movies and episodes. Class INFO (`action: auto`): the nightly search is
   the remediation; nothing pages.

### Requirement 7: Documents in one place, never locked in

**User story:** As a member of the household, a relative or a friend, I
want my finished documents in Paperless, filed and findable, private to me
unless I share them, and restorable without Paperless.
([docs/paperless.md](../../../docs/paperless.md))

#### Acceptance criteria

1. Documents SHALL arrive through the web app at `archive.lilalala.com`
   (Keycloak login) or the one-off import (`scripts/paperless-import.py`);
   the mail import SHALL be off (`PAPERLESS_EMAIL_TASK_CRON=disable`).
2. Paperless SHALL OCR with `fra+eng+spa+deu` in `Europe/Zurich`, and the
   document types, tags, custom fields, saved views and workflows SHALL come
   from `apps/paperless/config/paperless.json`, applied idempotently by
   `paperless-apply`. (`tests/test_paperless_apply.py`, with the corpus in
   `tests/paperless/corpus/`)
3. EVERY account (Keycloak groups `household`, `relatives`, `friends`)
   SHALL be in the group `members` and SHALL see only what it owns, what
   was shared with it and the shared taxonomy; the group `readers` SHALL
   view every document of an `editors` member without the tag `private`,
   and nothing of other owners unless they shared it.
   (`apply.py`, nightly `paperless-apply-nightly`,
   `scripts/paperless-isolation-check.py`)
4. EVERY night, `paperless-backup` SHALL snapshot a consistent SQLite copy,
   the media, the data directory and a `document_exporter` export of the
   same copy; EVERY month, `backup-verify-paperless` SHALL import the export
   into a throwaway Paperless with equal counts, and `PaperlessRestoreStale`
   SHALL page after 35 days without a pass. (`tests/prometheus/backup_verify_test.yaml`)
5. EVERY 6 hours, `paperless-canary` SHALL find a freshly uploaded page by
   full-text search; `PaperlessIngestFailing` (13 hours without success) and
   `PaperlessIngestSlow` (over 5 minutes twice in a row) SHALL page.
   (`tests/prometheus/paperless_test.yaml`, `tests/test_paperless_canary.py`)
6. WHEN a file is uploaded through the web app, THE document SHALL be
   findable by a full-text search within 5 minutes; the canary of 7.5
   measures it on a generated one-page upload that OCR has to read.
7. Login SHALL be Keycloak only, for `admins`, `household`, `relatives`
   and `friends` (`platform/keycloak/realm/access.conf`). EVERY account
   SHALL be in `members` from its first login
   (`PAPERLESS_SOCIAL_ACCOUNT_DEFAULT_GROUPS=members`) and after every run
   of `apply.py`, except `nedsi-admin`, `automation` and `canary`, which
   SHALL be out of it. THE member list in SOPS (`paperless-config`) SHALL
   name only `editors` and `readers`. (`tests/test_paperless_apply.py`)
8. `members` SHALL hold only permissions of `MEMBERS_ALLOWED` in `apply.py`:
   upload; view, change and delete documents and notes it has rights on;
   its own correspondents; view the shared taxonomy; its own UI settings;
   list accounts and groups to share with. No file-task permission and no
   share link. A wider `members` in `paperless.json` SHALL fail the run
   before its first change. (`tests/test_paperless_apply.py`;
   `scripts/paperless-isolation-check.py`)
9. Sharing SHALL be the owner's choice, through the permissions dialog.
   THE nightly run SHALL give `readers` view on a document owned by a
   member of `editors` if and only if it has no `private` tag, and on every
   correspondent such a member owns; it SHALL NOT add or remove a grant on
   other owners' objects. THE workflow `private` SHALL remove the
   `readers` grants from any document tagged `private`, and the workflow
   `share` SHALL stay disabled, because a workflow cannot filter on the
   owner. (`tests/test_paperless_apply.py`)
10. Correspondents SHALL be per owner and never in git; document types,
    tags, custom fields and saved views SHALL be shared, without an owner,
    readable by every member and changeable by none. (`paperless.json`;
    `apply.py` writes `owner: null`)
11. THE nightly run SHALL count the documents and correspondents without
    an owner, log the two counts only, change none of them, and exit
    non-zero after every other pass when either count is above 0.
    (`tests/test_paperless_apply.py`)
12. `scripts/paperless-import.py` SHALL upload as the account of the
    token, tag each file `import:<source>` with a tag that exists in
    Paperless (created from `paperless.json`; stop before the first upload
    otherwise), skip
    content already in Paperless by checksum, never retry an upload, and
    print counts only (in = created + duplicates + failed); file names stay
    in the local report. (`tests/test_paperless_import.py`)
13. THE export SHALL run inside `paperless-backup`, after a consistent
    copy of the database through SQLite's backup API, so restic never
    snapshots an unfinished export; a failed step SHALL fail the Job before
    restic starts. A `restic restore` of the tag `paperless-export` SHALL
    give the originals, the archived PDFs and `manifest.json` without
    Paperless and without the export passphrase, which encrypts only the
    social account tokens. (`apps/paperless/backup.yaml`;
    `backup-verify-paperless` opens a restored PDF)
14. EVERY night, `paperless-apply-nightly` SHALL recompute `Retain until`
    on every document, whatever its owner, from its current document type
    and creation date: none for a type kept forever or no type, and a date
    set by hand overwritten. (`tests/test_paperless_apply.py`
    `test_retain_until_follows_type_and_creation_date`)

### Requirement 8: Downloads keep moving

**User story:** As the operator, I want qBittorrent's limits in git and dead
downloads replaced on their own, so that the queue never waits for days.
([docs/theater.md](../../../docs/theater.md#stale-downloads))

#### Acceptance criteria

1. EVERY 10 minutes, THE CronJob `qbittorrent-private-seed` SHALL set the
   qBittorrent preferences of `preferences.json` that differ and fail
   naming a key that does not take. (`tests/test_qbittorrent_private_seed.py`)
2. EVERY 10 minutes, THE CronJob `qbittorrent-cleanup` SHALL remove a
   download of Sonarr, Radarr or LazyLibrarian without metadata for 1 hour
   of active time (3rd strike) or without data for 6 hours (6th strike),
   through its owner, so the release is blocklisted and searched again;
   private, forced, tagged, uncategorised and complete torrents SHALL never
   be touched. (`apps/theater/qbittorrent-cleanup.yaml`,
   `tests/test_qbittorrent_cleanup.py`)
3. WHEN qBittorrent has downloaded nothing for 12 hours with downloads
   queued, `QBittorrentQueueStuck` SHALL fire; WHEN no cleanup run has
   completed for an hour, `QBittorrentCleanupStale` SHALL fire after 30
   minutes; both for review, no page. A run that removed downloads SHALL
   show on the Homelab / Automation timeline.
   (`tests/prometheus/arr_test.yaml`, `tests/alertmanager/routes.txt`)
4. THE managed preferences (`preferences.json` in ConfigMap
   `qbittorrent-private`, in the WebUI API's units) SHALL be: queueing on,
   at most 30 active torrents of which 10 downloads and 10 uploads; slow
   torrents (under 2 KiB/s for 60 s) not counted; download 10485760 B/s
   (10 MiB/s), upload 5242880 B/s (5 MiB/s), 350 connections, 50 per
   torrent; no ratio,
   seeding-time or inactive-seeding-time limit; listen port 50000 without
   UPnP; automatic torrent management for new torrents; the WebUI auth
   bypass for `10.244.0.0/16` and no reverse-proxy mode. THE default save
   path and every other preference SHALL stay app settings.
   (`apps/theater/qbittorrent-private.yaml`; the read-only check in
   [theater.md](../../../docs/theater.md#indexers))
5. Before removing anything for an owner, THE cleanup SHALL check that the
   owner searches again (`autoRedownloadFailed` and
   `autoRedownloadFailedFromInteractiveSearch` in Sonarr and Radarr,
   `blacklist_failed` in LazyLibrarian), and otherwise remove nothing for
   it and fail naming the setting. A run SHALL remove at most 10, the
   oldest additions first. WHEN qBittorrent is `disconnected` or moves no
   data at all, THE run SHALL give no strike and change no tag. With
   `DRY_RUN=1` it SHALL send only reads. (`tests/test_qbittorrent_cleanup.py`)
6. THE cleanup SHALL also never strike a torrent of a category without an
   owner (`movies-editions`, and `music` until Lidarr has a download
   client, #2264), grabbed from an indexer of `private_indexers` in
   `rules.json`, or not tracked by its owner; on a protected torrent it
   SHALL change nothing but its own strike tags.
   (`tests/test_qbittorrent_cleanup.py`)

### Requirement 9: Blocked imports handled

**User story:** As the operator, I want a download that Sonarr or Radarr
could not import imported when that is safe, otherwise replaced or handed
to me, so that no item waits in a queue for a person to notice it.
Built by the change spec
[import-blocked-downloads](https://github.com/ned-si/homelab/tree/e413ffa8a54e30e17bbeb8e56380ad9e0cee21cf/.kiro/specs/import-blocked-downloads/).

#### Acceptance criteria

1. EVERY 10 minutes, after its stale pass, THE CronJob `qbittorrent-cleanup`
   SHALL take one decision per complete `tv-shows` or `movies` torrent
   without a tag other than its strike tags, whose queue records are
   `completed` and `importPending`, `importBlocked` or `importFailed` 60
   minutes after `completion_on`: the first rule of the table in
   [theater.md](../../../docs/theater.md#blocked-imports) that applies.
   (`tests/test_qbittorrent_imports.py`)
2. THE pass SHALL scan a download only by the queue's `downloadId`, exactly
   as returned, never with a series or film id, and SHALL import only files
   without rejections, inside the torrent's `content_path`, with a video
   extension, mapped by ids to the grab's items that have no file
   (re-read before the command), with French audio on an `HD-Kids-FR`
   target; one `ManualImport` command with `importMode` `copy`, counted
   only for the items that have a file afterwards.
   (`tests/test_qbittorrent_imports.py`)
3. A reject SHALL remove the download through its owner's queue API with
   the blocklist and, unless every grabbed item has a file, a new search;
   a clear SHALL remove it from the queue only, the torrent still in
   qBittorrent afterwards; a keep-seeding torrent (private, forced,
   category `private`, a private indexer) SHALL never be rejected. THE pass
   SHALL never call `episodefile`, `moviefile`, renames, series or film
   edits or deletes, quality profiles or root folders.
   (`tests/test_qbittorrent_imports.py`)
4. THE pass SHALL act only with `imports.actions` true in `rules.json`, only
   for an owner whose completed-download handling, redownload settings,
   hardlinks and kids and edition-pin profiles are in place, at most 3
   imports and 5 removals per run; with `DRY_RUN=1` it SHALL only read.
   (`tests/test_qbittorrent_imports.py`, `tests/test_qbittorrent_cleanup.py`)
5. FOR LazyLibrarian, a complete `ebooks` or `audiobooks` torrent still
   `Snatched` an hour after completion SHALL be counted as left
   (`ll-unprocessed`) and nothing sent but `getHistory`.
   (`tests/test_qbittorrent_imports.py`)
6. EVERY run SHALL push `qbittorrent_import_blocked`,
   `qbittorrent_import_handled`, `qbittorrent_import_left_age_seconds` and
   `qbittorrent_import_actions_enabled`; a run that acted SHALL show on the
   Homelab / Automation timeline without titles; WHEN a download has been
   left for a person for 24 hours, `QBittorrentImportReview` SHALL fire for
   review, no page. (`tests/prometheus/arr_test.yaml`,
   `tests/alertmanager/routes.txt`)

### Requirement 10: Jamulus for playing together live

**User story:** As a household member or a friend, I want to play music
live with others from different places through one server, open to the
internet only when the operator chooses.
([docs/jamulus.md](../../../docs/jamulus.md))

#### Acceptance criteria

1. THE image `ghcr.io/ned-si/homelab-jamulus` SHALL be built by
   `jamulus-publish` on `main`, for arm64 and amd64, from the upstream
   release's `jamulus-headless` package, installed from its signed apt
   repository and verified against the committed key
   `jamulus/jamulus-release-key.asc`; it SHALL be signed keyless with SLSA
   provenance before `:main` is tagged, and the CI gate
   (`ci/image-signers.yaml`) and Kyverno `verify-own-images` SHALL bind it
   to that workflow's identity. (`.github/workflows/jamulus-publish.yaml`)
2. EVERY pull request touching `jamulus/`, `scripts/ci/jamulus-*.sh` or
   `platform/jamulus-probe/` SHALL build the image in `ci` and run it as
   the cluster does (read-only, UID 65532, no capabilities) until
   `jamulus-ping` and the probe's `--once` get an answer.
   (`scripts/ci/jamulus-check.sh`, `scripts/ci/jamulus-smoke.sh`)
3. Renovate SHALL offer stable upstream releases only (`rX_Y_Z`) and
   deploy each new `:main` digest at once. (`.github/renovate.json5`)
4. THE server SHALL run with exactly `--server --nogui --port 41124
   --numchannels 8 --fastupdate --discononquit`: one UDP port, at most 8
   channels, no directory, recording, JSON-RPC, status page or log file;
   one replica, strategy `Recreate`, under Pod Security `restricted`, with
   no ServiceAccount token and a read-only root with a 16 MiB `/tmp`.
   (`tests/test_jamulus.py`)
5. THE readiness and liveness probes SHALL exec `jamulus-ping`, and the
   PostSync Job `jamulus-smoke` SHALL fail the sync when the Service does
   not answer. (`apps/jamulus/`)
6. THE Service `jamulus/jamulus` SHALL be a LoadBalancer on
   `192.168.1.202`, UDP 41124 only, `externalTrafficPolicy: Cluster`, with
   no node ports. (`tests/test_jamulus.py`) Its hostname annotation names
   `jam.lilalala.com` for external-dns's `service` source, limited to
   LoadBalancer Services (`infrastructure/external-dns/values.yaml`);
   external-dns ignores the annotation's `alpha` prefix, so the name
   resolves only through the `*.lilalala.com` wildcard, and external-dns
   SHALL publish it to the WAN address once #1742 lands.
7. THE namespace SHALL be enforced both ways: only UDP 41124 SHALL reach
   the server, from players (`world`, `host`, `remote-node`), the smoke Job
   and the probe, and the server SHALL get no egress beyond cluster DNS.
   (`infrastructure/network-policies/58-jamulus.yaml`, `90-enforcement.yaml`)
8. THE LAN SHALL reach the server always, and the internet only while the
   operator keeps the router's UDP 41124 forward to `192.168.1.202`
   ([runbooks/jamulus.md](../../../docs/runbooks/jamulus.md)).
9. THE probe `jamulus-probe` in `monitoring` SHALL ping
   `192.168.1.202:41124` on every scrape and export `jamulus_up`,
   `jamulus_ping_seconds` and `jamulus_clients`; `JamulusDown` SHALL fire
   after 15 minutes without an answer or without the series, with
   `action: review`, routed to `null`. Jamulus SHALL carry no SLO
   ([sre.md](../../../docs/sre.md)). (`tests/prometheus/jamulus_test.yaml`,
   `tests/test_jamulus_probe.py`, `tests/alertmanager/routes.txt`)

### Requirement 11: Plex for friends and their requests

**User story:** As the operator, I want friends and relatives on Plex with
the libraries I choose, asking for films and series that download on their
own within limits, without opening the download stack to them.
([docs/seerr.md](../../../docs/seerr.md),
[add-a-person](../../../docs/runbooks/add-a-person.md#9-plex))

#### Acceptance criteria

1. `scripts/plex-invite.py` SHALL read the operator's git-ignored list
   (`plex-invites.local.tsv`) and SHALL send a plex.tv invitation only with
   `--apply`; an invitation SHALL share exactly the listed libraries,
   `Movies` and `TV Shows` when none is listed, with downloads (sync),
   camera upload and channels off. THE script SHALL send only GET and POST,
   and SHALL skip an invitee plex.tv already knows for the server or with a
   pending invitation, so no existing share (the managed child account's
   label filter included) changes. Nobody is invited by default.
   (`tests/test_plex_invite.py`)
2. Plex SHALL allow at most 2 simultaneous remote streams per user, set by
   the `arr-import-lists` Job. (its log: `plex: WanPerUserStreamCount=2`)
3. Seerr SHALL be public at `https://wishlist.lilalala.com` with its own
   "Sign in with Plex" only: no Keycloak gate or client, local, Jellyfin
   and Emby sign-ins off, and only plex.tv accounts the server is shared
   with admitted. (`GET /api/v1/settings/public`: `localLogin: false`,
   `mediaServerLogin: true`, `newPlexLogin: true`, `mediaServerType: 1`,
   `initialized: true`; `tests/test_seerr.py`)
4. No HTTPRoute SHALL render for Seerr without the settings Job, which
   makes the owner Seerr's user 1 from the owner's Plex token on a new
   database. (`tests/test_seerr.py`)
5. THE PostSync Job `seerr-settings` SHALL write on every sync the Plex
   server, exactly the libraries `Movies`, `TV Shows` and `Anime`, one
   default non-4K film and series manager on `HD-Original` with no
   external URL, default permissions 160 (Request and Auto-approve),
   quotas of 3 films and 3 seasons per 7 days, locale `en`, regions `CH`,
   the network options and every notification agent off, and a second run
   SHALL print only `ok` lines. (`kubectl -n seerr logs
   job/seerr-settings`; `tests/test_seerr_settings.py`)
6. Requests SHALL use the indexers as they are. (`scripts/check-indexers.sh`)
7. Seerr's data SHALL be the CloudNativePG cluster `seerr-postgresql`, with
   WAL and a daily base backup to S3, the PreSync backup guard and the
   weekly restore test; the config volume holds nothing the Job cannot
   rebuild. (`platform/backup-verify/scripts/postgres-targets.txt`)
8. `wishlist` SHALL carry the 99.5% SLO, tier 2, from the public probe of
   `/api/v1/status`; the namespace SHALL be enforced by its network policy
   and run under Pod Security `restricted`. (`tests/prometheus/slo_test.yaml`,
   `infrastructure/network-policies/57-seerr.yaml`, `90-enforcement.yaml`)
9. THE public dashboard and the tech radar SHALL NOT name Seerr or
   `wishlist`. (`dashboard/internal/snapshot/shown.go` `hidden`,
   `techradar/internal/radar/model.go` `denied`, their Go tests)
