# Design: qbittorrent-config-and-cleanup

## Overview

Three changes, one pull request each. First, the qBittorrent preferences
that matter go into a JSON document in git, and the existing 10-minute
CronJob `qbittorrent-private-seed`, which already sets three WebUI
preferences through the API, sets and verifies all of them. Second, a new
10-minute CronJob `qbittorrent-cleanup` runs a standard-library Python
script: it finds downloads that have been started for a while without
metadata or without data, asks the app that grabbed each one whether it
tracks it, and after enough consecutive sightings (3 without metadata, 6
without data) removes it through that app (Sonarr, Radarr, Lidarr later)
or through qBittorrent (LazyLibrarian),
so the release is blocklisted and the app searches again. Private,
forced, tagged, uncategorised and complete torrents are never touched.
Third, the cleanup pushes queue figures to the Pushgateway, two review
alerts read them (`QBittorrentQueueStuck`, `QBittorrentCleanupStale`), and
a run that removed something becomes an event on the Automation timeline.

## State on 2026-12-07 (read-only checks)

- qBittorrent v5.3.1 (`apps/theater/qbittorrent.yaml`). Live preferences:
  queueing on, 30 active torrents, 10 downloads, 10 uploads, slow torrents
  not counted (2 KiB/s, 60 s), `dl_limit` 41943040, `up_limit` 10485760,
  `max_connec` 200, no ratio, seeding-time or inactive-seeding limit,
  port 50000, UPnP off, automatic torrent management on for new torrents,
  default save path `/data/torrents` with
  `save_path_changed_tmm_enabled` true and relative category save paths.
  `connection_status` is `firewalled` in normal operation (14 MB/s down,
  340 KB/s up from the forced private seeds at the check). Categories: `tv-shows`, `movies`, `music`, `ebooks`,
  `audiobooks`, `movies-editions`, `private`. About 1,530 torrents; 10 in
  `metaDL` or `stalledDL`: 5 LazyLibrarian ebooks, 1 LazyLibrarian
  audiobook, 1 Sonarr magnet, and 3 without a category and tagged (manual
  book adds of the books runs).
- Sonarr and Radarr: download clients `qBittorrent - tv-shows` and
  `qBittorrent - movies`, categories `tv-shows` and `movies`, priority Last;
  `autoRedownloadFailed` and `autoRedownloadFailedFromInteractiveSearch`
  on. Queue records carry `id`, `downloadId` (upper-case hash), `indexer`.
- Lidarr: no download client, Prowlarr's sync to it disabled, queue empty.
- LazyLibrarian (ls417, #2249): `qbittorrent_label` `ebooks,audiobooks`;
  `getHistory` returns the `wanted` rows (`Status` not `Skipped` or
  `Ignored`), each with `DownloadID` (the hash), `Status`, `BookID`,
  `AuxInfo`; 10 rows `Snatched`, and two hashes on two rows each (eBook
  and AudioBook). `getSnatched` is not a list of downloads: it selects
  books whose own status is `Snatched` and returns all their `wanted`
  rows, so it misses a download whose book was set back to `Wanted` (one
  live). `blacklist_failed` 1, `del_failed` 1, `task_age` 2,
  `STALL_AGE` default 72, postprocessor every 10 minutes, book search
  every 720 minutes.
- Prowlarr's "reject blocklisted torrent hashes while grabbing" is off for
  Sonarr, Radarr and Lidarr.
- The Pushgateway (`backup-verify`, scraped every minute with
  `honorLabels`) already takes pushes from `talos-drift` and
  `paperless-canary` (`push_time_seconds` current for both). Allow rules
  add up across the Kubernetes NetworkPolicy and the Cilium policy:
  `paperless-canary` is admitted by the NetworkPolicy alone.

## Decisions

### Preferences through the WebUI API, in the existing CronJob

Three ways to keep the settings in git:

1. An init container that writes `qBittorrent.conf` before qBittorrent
   starts, like LazyLibrarian's `apply.py`. The file's keys are Qt
   `QSettings` names (`Session\GlobalDLSpeedLimit` in KiB/s and the like)
   that changed between 4.x and 5.x, a change applies only on a restart
   (weekday daytime only), and qBittorrent rewrites the file on exit, so a
   UI change stays until the next restart.
2. The Bazarr pattern: a PostSync Job plus a scheduled Job calling the
   API. A PostSync hook that fails fails the `theater` sync, and a failed
   sync triggers the automatic rollback of the whole app
   (`docs/decisions.md`, Automatic rollback).
3. The WebUI API from the CronJob that already logs in every 10 minutes
   and already sets three WebUI preferences.

Chosen: 3. The API names are documented, the ones `app/preferences`
returns and `docs/theater.md` checks; a UI change is undone within 10
minutes; nothing restarts; one writer for qBittorrent's preferences
instead of two. A PostSync Job would apply a change at most 10 minutes
sooner, which is not worth a sync that can fail. The CronJob keeps its
name (`qbittorrent-private-seed`): a rename touches the network policy,
`ci/active-cronjobs.txt`, the Alertmanager route tests and the docs for no
behaviour change; its header comment says it applies the managed
preferences too.

### Managed preferences

`preferences.json`, a new key of ConfigMap `qbittorrent-private`. Values
in the units the API returns.

| Key | Value | Why it is managed |
| --- | --- | --- |
| `queueing_enabled` | `true` | the queue keeps public seeds capped (`docs/theater.md`) |
| `max_active_downloads` | `10` | download concurrency |
| `max_active_uploads` | `10` | most public seeds stay queued |
| `max_active_torrents` | `30` | above downloads plus uploads, so slow torrents cannot take every slot (2026-12-06) |
| `dont_count_slow_torrents` | `true` | dead downloads leave the per-type limits |
| `slow_torrent_dl_rate_threshold` | `2` | KiB/s, the documented "slow" |
| `slow_torrent_ul_rate_threshold` | `2` | KiB/s |
| `slow_torrent_inactive_timer` | `60` | seconds |
| `dl_limit` | `41943040` | 40 MiB/s, #2247 |
| `up_limit` | `10485760` | 10 MiB/s, #2247 |
| `max_connec` | `200` | #2247 |
| `max_ratio_enabled` | `false` | a ratio limit stops or removes seeds before a private tracker's rule is met |
| `max_seeding_time_enabled` | `false` | same |
| `max_inactive_seeding_time_enabled` | `false` | same |
| `listen_port` | `50000` | the `qbittorrent-seed` Service and the router's forward |
| `upnp` | `false` | the router forward is static |
| `auto_tmm_enabled` | `true` | new torrents use category save paths, which the *arr imports rely on |
| `bypass_auth_subnet_whitelist_enabled` | `true` | SSO only (moved from the script) |
| `bypass_auth_subnet_whitelist` | `10.244.0.0/16` | same |
| `web_ui_reverse_proxy_enabled` | `false` | same |

Not managed: qBittorrent defaults nobody relies on (per-torrent
connection and upload slots, DHT, PEX, encryption, the alternative speed
limits and their scheduler, which are off). They stay UI settings, and
`docs/theater.md` says so.

`save_path` is not managed either. `save_path_changed_tmm_enabled` is true
and the category save paths are relative to it, so a change of
`save_path` moves every torrent under automatic management. If the job
reset a UI change, it would move them all on the NFS share a second time.
A wrong default save path is fixed by hand, once.

### The cleanup tool: a small script

Evaluated on 2026-12-07:

| Option | What it covers | Settings | arm64 | Maintenance |
| --- | --- | --- | --- | --- |
| *arr failed-download handling (Sonarr 4.0.20, Radarr) | acts when the client reports an error; after a blocklist it searches again (`autoRedownloadFailed`). It only warns on `metaDL` and `stalledDL` | in the app | n/a | upstream |
| LazyLibrarian's aborts | `TASK_AGE` 2 h without progress above 0 %; `STALL_AGE` 72 h at 0 %, counted from the snatch, queued time included; then `Failed`, blacklist, task deleted | `config.ini` | yes | upstream |
| Decluttarr (`ghcr.io/manimatter/decluttarr`, tag v2.2.0, last commit 2026-12-06, GPL-3.0, one main maintainer) | Sonarr, Radarr, Lidarr, Readarr, Whisparr with qBittorrent: stalled and metadata-missing removal with strikes, blocklist, search, private-tracker handling, protected tag | YAML | amd64, arm64 | active |
| Cleanuparr (`ghcr.io/cleanuparr/cleanuparr`, v2.11.3 of 2026-11-29, GPL-3.0, one maintainer with 604 of 606 commits) | all four apps including LazyLibrarian: strikes, stalled, metadata, slow, private ignore, seeding cleanup, malware blocker, searches | its web UI, stored in its database | amd64, arm64 | active, several releases a month |
| qbit_manage (`ghcr.io/stuffanthings/qbit_manage`, v5.0.0 of 2026-11-29, MIT) | qBittorrent only: tags, share limits, unregistered and orphaned torrents | YAML | amd64, arm64, armv7 | active |
| A script in the config job's image | the rules of this spec, four owners | git | the pinned `python` image | ours |

Chosen: the script. The reasons, in order:

1. LazyLibrarian owned every dead torrent of 2026-12-06. Decluttarr does
   not support it, so a script would be needed anyway, and two cleaners
   with two rule sets would act on one queue.
2. Cleanuparr supports all four but keeps its settings in its own
   database behind a web UI: the operator's first request is the opposite.
   It would also add a stateful service with a volume, a backup, a route
   behind Keycloak and a network policy, for a fraction of its features.
3. qbit_manage acts on qBittorrent alone; it cannot blocklist a release or
   start a search in the app that grabbed it.
4. The protections are specific to this repo (category `private` and the
   private-seed job, tags as the mark of a manual add, the
   `books-manual` save path without a category, `movies-editions`). They
   are a few explicit lines in a script, tested in CI, where a tool's
   generic settings would need a review at every upgrade.

The *arr failed-download handling and LazyLibrarian's blacklist stay: they
are the "search another release" step. LazyLibrarian's own aborts stay as
they are: for a download above 0 % its 2-hour `TASK_AGE` acts before the
cleanup's 6 hours, and either way the outcome is the same (`Failed`,
blacklisted, deleted). Its 72-hour `STALL_AGE` counts from the snatch
including queued time, which is why the cleanup does not rely on it.

### What stale means

A torrent is stale when it is in an owner's category, auto-managed
(`force_start` false; `auto_tmm` is never read), not complete, and
either:

- `state` is `metaDL` and `time_active` is at least 1 hour, or
- `state` is `stalledDL`, `time_active` is at least 6 hours and
  `last_activity` is at least 6 hours ago.

`time_active` is libtorrent's active duration: it grows only while the
torrent is started, so the 1-hour and 6-hour active-time thresholds never
charge a torrent for time spent in `queuedDL`. `last_activity` is the
wall-clock time a piece last moved (`added_on` for a torrent that never
moved one), so the "no data for 6 hours" clock does include queued time.
The 6 strikes of a `stalledDL` torrent cover that case
([Strikes](#strikes)).

1 hour without metadata: a magnet with any reachable peer gets its
metadata in minutes; the dead ones of 2026-12-06 had none after up to four
days. Decluttarr's default (3 strikes of 10 minutes) acts after 30
minutes; 1 hour leaves room for DHT bootstrap after a restart.

6 hours without data: the TV and book torrents removed by hand had had no
seed for one to four days. 6 hours of active time is long enough to ride
out a tracker or seeder that is briefly away, and short enough that a dead
release is replaced the same day. Since 2026-12-06 slow torrents no longer
take a download slot, so a longer wait costs little.

### Strikes

A run that finds a torrent stale adds a strike, stored as a qBittorrent
tag: `cleanup-strike-1`, then `cleanup-strike-2` and so on up to
`cleanup-strike-5`. The sighting that reaches the threshold of the
torrent's current state removes it: `metadata_strikes` (3) in `metaDL`,
`stalled_strikes` (6) in `stalledDL`. A torrent that gets its metadata
and then stalls keeps counting from its current tag.

Strike tags are cleared in the same run, on any torrent, when it is not
stale or is protected (a person tagged it, it completed, it was
force-started). This keeps "consecutive" true: a torrent that was struck,
then protected, then unprotected starts again from 0. Removing the
cleanup's own tags is the only change it makes to a protected torrent.
The tags stay as they are when the torrent's owner cannot be read, and in
a `disconnected` or no-transfer run ([Safety limits](#safety-limits)).
Tags keep the state in qBittorrent across job runs and restarts, visible
in the UI, without a volume.

Strikes cover the case the time rules alone get wrong: a torrent that
downloaded, was queued for days and has just been started again has an old
`last_activity` and a large `time_active`, so it is stale on its first
sighting. Six sightings 10 minutes apart give it at least 50 minutes,
started, to move a piece. A removal therefore comes after the threshold
plus 20 to 30 minutes for a magnet without metadata (about 1h25 after the
start) and plus 50 to 60 minutes for a stalled download (about 6h55).

The CronJob runs with `concurrencyPolicy: Forbid` and `backoffLimit: 0`,
so strikes are at least 10 minutes apart; a manual
`kubectl create job --from=cronjob/qbittorrent-cleanup` adds one strike
early, which the docs say.

### Protected torrents

Checked before staleness, in this order; the first that applies is the
reason logged and counted:

| Reason | Rule |
| --- | --- |
| `forced` | `force_start` true |
| `private` | `private` true, or category `private` |
| `uncategorised` | empty category |
| `no-owner` | a category without an owner line (`movies-editions`, `music` today, any other) |
| `tagged` | any tag that is not a strike tag `cleanup-strike-<n>` |
| `private-indexer` | the owner's queue record names an indexer in `private_indexers` (`C411`, `IPTorrents`; the ` (Prowlarr)` suffix stripped, case ignored) |
| `private-unknown` | `private` is null (no metadata yet), the owner is an *arr app and its queue record names no indexer |
| `untracked` | the owner does not track the hash |
| `invalid` | a field the rules read is missing or of the wrong type |

States other than `metaDL` and `stalledDL` are never candidates: `queuedDL`,
`stoppedDL` (stopped by a person), the `*UP` and seeding states, checking,
moving, `error`, `missingFiles`, `forcedDL`, `forcedMetaDL`. `progress` 1
is never a candidate.

A `metaDL` torrent has not downloaded anything, so removing it cannot leave
a private-tracker seeding debt; the private flag (true) protects every
torrent with metadata, and the indexer check covers the *arr grabs from
C411. LazyLibrarian reads only public indexers (tag `books`, enforced by
`scripts/check-indexers.sh`).

### Removal per owner

The owner map (`rules.json`):

| Category | Owner | Removal |
| --- | --- | --- |
| `tv-shows` | Sonarr, `/arr/sonarr/api/v3` | `DELETE /queue/bulk?removeFromClient=true&blocklist=true&skipRedownload=false` with every queue id of the hash |
| `movies` | Radarr, `/arr/radarr/api/v3` | same |
| `ebooks`, `audiobooks` | LazyLibrarian, `/arr/lazylibrarian/api` | qBittorrent `torrents/delete` with `deleteFiles=true` |

Sonarr and Radarr: ownership is a queue record whose `downloadId` equals
the hash, case ignored; a season pack has several records, all sent in one
bulk call. The queue is read in pages of 1,000 until `totalRecords`. The
*arr blocklists the release, removes the torrent and its data, and
searches the item again: `autoRedownloadFailed` governs grabs from an
automatic search, `autoRedownloadFailedFromInteractiveSearch` grabs from
an interactive search (the release API used by criterion 5 is one). The
script reads `GET /config/downloadclient` first: either setting false
means a removal could lose the item, so that owner gets no removal and
the run fails naming the setting. After the call the script reads `torrents/info?hashes=<hash>`; a
torrent still there is deleted directly with its files (the release is
already blocklisted).

LazyLibrarian: ownership is a `cmd=getHistory` row with `Status`
`Snatched` and `DownloadID` equal to the hash, case ignored (a `Seeding`
row is complete and not a candidate anyway). `getHistory` lists the
`wanted` table itself, whatever the book's status; `getSnatched` filters
on the book's status and would miss a download whose book was set back to
`Wanted` by hand. One hash can sit on two rows (the eBook and the
AudioBook of one release): one removal, both rows owned. The script reads
`cmd=readCFG&name=blacklist_failed&group=General` first; anything but `[1]`
means no removal for LazyLibrarian and a failed run. It deletes the torrent
in qBittorrent. LazyLibrarian's postprocessor, every 10 minutes, finds the
torrent gone and treats the missing progress (`-1`) as a finished
download; matching then finds no files, so the `wanted` rows become
`Failed` (`DLResult` "matching: No matches", their URL is skipped by later
searches) and the book's status or audio status goes back to `Wanted`. The
30-minute abort of a vanished snatch is a later fallback with the same
outcome. The next scheduled search (every 12 hours) looks for another
release. The script does not start that search: right after the deletion
the rows are still `Snatched` and a search could take the same URL again.

Lidarr: the same path as Sonarr with `/arr/lidarr/api/v1`. Its owner
line, the API key in a Secret and its `arr-apps` ingress rule on 8686 come
with #2264, which gives Lidarr a download client; until then `music` has
no owner.

### Safety limits

- At most `max_removals` (10) removals per run, the oldest `added_on`
  first; the others keep their last strike tag and stay candidates, so
  they go in the next runs. 10 is the size of the 2026-12-06 jam.
- No strikes when qBittorrent moves nothing: `connection_status`
  `disconnected`, or `dl_info_speed` and `up_info_speed` both 0
  (`transfer/info`). No strike, no tag change, no removal; metrics are
  pushed and the run exits 0, logging `disconnected: no strikes` or
  `no transfer: no strikes`. A WAN outage would otherwise make every
  started download look stalled, and here qBittorrent reports
  `firewalled` as its normal state and keeps reporting it during an
  outage, so `disconnected` alone never triggers. Whenever the WAN is up,
  the forced private seeds keep the total upload above 0 (340 KB/s at the
  check). A false positive, a moment with no traffic at all, only delays
  strikes by one run.
- An owner that cannot be read (HTTP error, timeout, unparsable answer):
  its torrents' strike tags stay as they are, nothing of it is removed,
  and the run fails at the end.
- `DRY_RUN=1`: only `GET` requests (and the qBittorrent login), and for
  LazyLibrarian, whose API sends writes as `GET` too, only `readCFG` and
  `getHistory`; every strike and removal is logged with `would`.

### The stuck-queue signal

Three ways to measure it: a qBittorrent Prometheus exporter (a new image
and a new long-running Deployment for one alert), the config job, or the
cleanup job. Chosen: the cleanup job, which already reads the transfer
state and every torrent each run, and pushes to the Pushgateway like
`talos-drift`. If it stops, `QBittorrentCleanupStale` says so.

The definition follows the request: "all active downloads at 0 B/s for
more than N hours while items are queued". qBittorrent's global download
rate `dl_info_speed` is 0 exactly when every active download is at 0 B/s.
The alert holds when every push for 12 hours showed 0 B/s and at least one
auto-managed download queued, with the pushes current.

N = 12 hours, twice the stalled threshold: by then the cleanup has had a
full round to remove the dead heads and the queue still moved nothing, so
the cause is something it does not handle (protected dead torrents holding
the 30 slots, the WAN, the disk, a stopped session).

Class: review (`action: review`), "Quality, not an outage" in
`docs/sre.md`. Not INFO: INFO is for what automation handles, and this
alert means the automation did not. Not a page: nothing a user sees breaks
within days. `QBittorrentCleanupStale` is in the "a check or a metric went
stale" row, also review.

The removals themselves are automation: they appear on the Homelab /
Automation timeline as events (`docs/sre.md`, Paging).

## Technology stack

Locked for this spec:

- Python 3 standard library (`urllib`, `json`, `http.cookiejar`) in the
  image the config job runs today, `python:3.15.2-alpine3.24` by digest,
  which Renovate keeps for both CronJobs (same `depName`).
- Kubernetes `CronJob`, `ConfigMap` and Cilium `CiliumNetworkPolicy`
  manifests in `apps/theater/` and `infrastructure/network-policies/`,
  rendered with `task render`.
- The Pushgateway in `backup-verify`, a `PrometheusRule` in
  `platform/kube-prometheus-stack/routes/arr-alerts.yaml`.
- pytest with fake HTTP servers (`http.server`), the script read from the
  ConfigMap with `yq`, as `tests/test_qbittorrent_private_seed.py` does;
  promtool rule tests.

## Changes by component

### 1. Preferences as code (task 1)

`apps/theater/qbittorrent-private.yaml`:

- ConfigMap `qbittorrent-private` gains `preferences.json` (the table
  above, keys sorted). The `WEBUI` dict leaves `private-seed.py`.
- `private-seed.py`, after login: load `/scripts/preferences.json`; read
  `app/preferences`; `diff` = managed keys whose live value differs in
  value or JSON type; when `diff` is not empty, one
  `app/setPreferences json=<diff>` and one log line per key
  (`set <key> <old> -> <new>`); read back; `bad` = managed keys that still
  differ. Then the category and force-start steps run as today. At the
  end: `bad` or a preferences error exits 1 naming the keys
  (`preferences not applied: <keys>`); otherwise it prints
  `preferences ok (<n> managed, <m> changed)` before today's summary line.
- The header comment says the job also applies the managed preferences
  and links `docs/theater.md`.

`tests/test_qbittorrent_private_seed.py`: the fake WebUI keeps a
preference store, answers `setPreferences` by updating it except for keys
listed as ignored, and records calls. New cases as in acceptance
criterion 1. `tests/fixtures/qbittorrent-5.3.1-preferences.json`: the
preference key names of 5.3.1 with the JSON type of each (`bool`, `int`,
`str`), no values, recorded from the live API.

`docs/theater.md`: the qBittorrent paragraph says which preferences are
managed, where, and that a UI change to one is undone within 10 minutes;
the check command stays, its expected output unchanged; a "Why it is like
this" entry for the API over the config file. `task render`.

### 2. The cleanup (task 2)

`apps/theater/qbittorrent-cleanup.yaml`, added to
`apps/theater/kustomization.yaml` after `qbittorrent-private.yaml`:

- ConfigMap `qbittorrent-cleanup`: `cleanup.py` and `rules.json`:

  ```json
  {
    "metadata_hours": 1,
    "stalled_hours": 6,
    "metadata_strikes": 3,
    "stalled_strikes": 6,
    "max_removals": 10,
    "private_indexers": ["C411", "IPTorrents"],
    "owners": {
      "tv-shows": {"app": "sonarr", "kind": "arr", "url": "http://sonarr.theater.svc.cluster.local:8989/arr/sonarr/api/v3", "key_env": "SONARR_API_KEY"},
      "movies": {"app": "radarr", "kind": "arr", "url": "http://radarr.theater.svc.cluster.local:7878/arr/radarr/api/v3", "key_env": "RADARR_API_KEY"},
      "ebooks": {"app": "lazylibrarian", "kind": "lazylibrarian", "url": "http://lazylibrarian.theater.svc.cluster.local:5299/arr/lazylibrarian/api", "key_env": "LAZYLIBRARIAN_API_KEY"},
      "audiobooks": {"app": "lazylibrarian", "kind": "lazylibrarian", "url": "http://lazylibrarian.theater.svc.cluster.local:5299/arr/lazylibrarian/api", "key_env": "LAZYLIBRARIAN_API_KEY"}
    }
  }
  ```

- CronJob `qbittorrent-cleanup`: schedule `5-59/10 * * * *` (between the
  config job's runs, so a newly flagged private torrent is force-started
  before the cleanup reads it), `concurrencyPolicy: Forbid`,
  `backoffLimit: 0`, `activeDeadlineSeconds: 300`, history 1 and 3, pod
  label `app.kubernetes.io/name: qbittorrent-cleanup`, the config job's
  pod and container security context and resources, image the config
  job's. Env: `QBITTORRENT_USER` and `QBITTORRENT_PASS` and
  `LAZYLIBRARIAN_API_KEY` (from Secret `lazylibrarian`, keys
  `QBITTORRENT_USER`, `QBITTORRENT_PASS`, `API_KEY`), `SONARR_API_KEY` and
  `RADARR_API_KEY` (Secret `recyclarr-api-keys`), `DRY_RUN` `"0"`,
  `PYTHONDONTWRITEBYTECODE` `"1"`. Overridable for the local dry run:
  `QBITTORRENT_URL` (default the cluster Service) and `RULES` (default
  `/scripts/rules.json`).
- `cleanup.py` structure: `load_rules()` (validation below), pure
  `classify(torrent, owner_record, rules, now) -> (verdict, reason)` and
  `next_tags(torrent, stale) -> (add, remove, remove_now)`, owner adapters
  `ArrOwner` and `LazyLibrarianOwner` with `check()`, `tracked()` and
  `remove(hashes)`, then `main()`: wait for the WebUI (at most 120 s, so
  the run fits `activeDeadlineSeconds` 300 with its 30-second calls), log
  in, read `transfer/info` and `torrents/info`, classify, read the owners
  that have candidates, set tags, remove, log the summary line
  `stale <n>, struck <n>, removed <n> (<owner> <n>, ...), protected <n> (<reason> <n>, ...)`.

`infrastructure/network-policies/10-theater.yaml`:

- New `qbittorrent-cleanup` policy (endpoint
  `app.kubernetes.io/name: qbittorrent-cleanup`, no ingress): egress to
  cluster DNS, `qbittorrent` 8080, `sonarr` 8989, `radarr` 7878,
  `lazylibrarian` 5299.
- `qbittorrent` ingress: `qbittorrent-cleanup` in the label list with
  `qbittorrent-private-seed`.
- `arr-apps` ingress: `qbittorrent-cleanup` in the list with
  `recyclarr-sync` (8989, 7878; still nothing to Lidarr's 8686).
- `lazylibrarian` ingress: a rule from `qbittorrent-cleanup` on 5299.

`ci/active-cronjobs.txt`: `theater/qbittorrent-cleanup`.
`tests/alertmanager/routes.txt`: `null alertname=KubeJobFailed
severity=warning namespace=theater job_name=qbittorrent-cleanup-29868120`
next to the `qbittorrent-private-seed` line, so a route change that pages on
the cleanup's failed Jobs (today only `-backup-` Job names page) fails CI.
`tests/test_qbittorrent_cleanup.py`: acceptance criterion 3.
`docs/theater.md`: a "Stale downloads" section (the rules, the
protections, the strike tags, how to read the last run, the dry run, how
to keep a download from being removed: give it a tag) and its "Why it is
like this" entry; `docs/books.md`: dead LazyLibrarian downloads are
removed by the cleanup; the postprocessor then finds no files, marks the
download `Failed` and sets the book back to `Wanted`, and the next
12-hour search takes another release ([Removal per
owner](#removal-per-owner)). `task render`.

### 3. Signals (task 3)

`cleanup.py` gains `push(metrics)`: after the removals, in every run that
read qBittorrent, one `POST
http://pushgateway.backup-verify.svc:9091/metrics/job/qbittorrent-cleanup`
(timeout 10 s) in the text format. `POST` replaces only the metric names
it sends, so a failed run, which sends no
`qbittorrent_cleanup_last_success_timestamp_seconds`, keeps the previous
one in the group (a `PUT` would delete it and fire
`QBittorrentCleanupStale` 40 minutes after the last success). A complete
run is one that exits 0, a `disconnected` or no-transfer run included.
The Pushgateway's own `push_time_seconds` for the group is updated by
every push and tells whether the figures are current.

| Metric | Labels | Value |
| --- | --- | --- |
| `qbittorrent_download_speed_bytes` | | `dl_info_speed` |
| `qbittorrent_downloads` | `state` `queued`, `started` | auto-managed incomplete torrents in `queuedDL`; in any other downloading state |
| `qbittorrent_cleanup_removed` | `owner` (each owner app, 0 included) | removals this run |
| `qbittorrent_cleanup_protected` | `reason` (each reason, 0 included) | torrents that meet the stale time rules (`forcedMetaDL` as `metaDL`, `forcedDL` at 0 B/s as `stalledDL`) but are protected |
| `qbittorrent_cleanup_last_success_timestamp_seconds` | | run end time; only in a complete run |

A run with removals (not a dry run) also `PUT`s
`/metrics/job/qbittorrent-cleanup-event` with
`automation_event_timestamp_seconds{source="qbittorrent-cleanup",
kind="cleanup", app="theater", what="<n> stale downloads removed",
result="ok"|"failed", url="/d/homelab-automation"}` set to the run time.
The group stays until the next run with removals replaces it, so the
timeline shows the latest such run, as it does for tuppr's last upgrade;
the existing first rule of `homelab.automation` picks it up and Homelab /
Automation shows the last 7 days.

`platform/kube-prometheus-stack/routes/arr-alerts.yaml`, group
`homelab.arr`:

```yaml
- alert: QBittorrentQueueStuck
  expr: |
    max(qbittorrent_download_speed_bytes{job="qbittorrent-cleanup"}) == 0
    and on () max(qbittorrent_downloads{job="qbittorrent-cleanup", state="queued"}) > 0
    and on () time() - max(push_time_seconds{job="qbittorrent-cleanup"}) < 1800
  for: 12h
  labels: {severity: warning, action: review, namespace: theater}
- alert: QBittorrentCleanupStale
  expr: |
    time() - max(qbittorrent_cleanup_last_success_timestamp_seconds{job="qbittorrent-cleanup"}) > 3600
    or absent(qbittorrent_cleanup_last_success_timestamp_seconds{job="qbittorrent-cleanup"})
  for: 30m
  labels: {severity: warning, action: review, namespace: theater}
```

Each with `runbook_url`, a `summary` and a `description` that names the
cause classes. `namespace: theater` is set on the alert because the
Pushgateway's series carry `backup-verify`; a `theater` maintenance
silence then covers them.

Network: the `qbittorrent-cleanup` egress gains the Pushgateway
(namespace `backup-verify`, `app.kubernetes.io/name: pushgateway`, 9091);
`infrastructure/network-policies/80-backup-verify.yaml` (`pushgateway`
ingress, enforced) and the `pushgateway` NetworkPolicy in
`platform/backup-verify/pushgateway.yaml` both gain `theater` /
`qbittorrent-cleanup`, so each policy lists every pusher.

Tests and docs: `tests/prometheus/arr_test.yaml` (acceptance criterion 6);
two lines in `tests/alertmanager/routes.txt` (`null`); the metrics body in
`tests/test_qbittorrent_cleanup.py`; `docs/runbooks/alerts/QBittorrentQueueStuck.md`
and `QBittorrentCleanupStale.md` with their lines in
`docs/runbooks/alerts/README.md`; the two rows in `docs/sre.md`;
`docs/theater.md` names the alerts; the `media-home` area spec (design
table row and diagram, requirement on the cleanup, history line with the
three PRs); this spec `done`. `task render`.

## Validation of external input

| Input | Rules | On failure |
| --- | --- | --- |
| `preferences.json` | a JSON object, at least one key, values `bool`, `int` or `str` | preferences step skipped, force-start runs, exit 1 (`preferences.json invalid: <reason>`) |
| `rules.json` | exactly the keys above; `metadata_hours` number 0.25-48; `stalled_hours` number 1-168; `metadata_strikes` int 1-10; `stalled_strikes` int 3-36, the strike tags going up to `stalled_strikes` - 1; `max_removals` int 1-50; `private_indexers` non-empty list of non-empty strings; `owners` object, each category a non-empty string, `app` in `sonarr`, `radarr`, `lidarr`, `lazylibrarian`, `kind` `arr` for the first three and `lazylibrarian` for the last, `url` starting `http://` or `https://`, `key_env` naming a set, non-empty variable | exit 2 before any request (`rules.json: <key>: <reason>`) |
| `DRY_RUN` | `"0"` or `"1"` | exit 2 |
| `torrents/info` | a list; per torrent `hash` 40 or 64 hex, `state` str, `progress` number, `category` str, `tags` str, `force_start` bool, `private` bool or null, `time_active`, `last_activity`, `added_on` int | not a list: exit 1; a bad torrent: protected `invalid`, WARNING with its hash |
| `transfer/info` | object with `connection_status` str, `dl_info_speed` int and `up_info_speed` int | exit 1 |
| *arr `config/downloadclient` | object with `autoRedownloadFailed` and `autoRedownloadFailedFromInteractiveSearch` bool | owner unreadable |
| *arr queue page | object with `records` list and `totalRecords` int; a record without `id` int or `downloadId` str is ignored | owner unreadable |
| LazyLibrarian `readCFG` | JSON list | owner unreadable |
| LazyLibrarian `getHistory` | JSON list; rows that are not objects or lack a `DownloadID` or `Status` string ignored | owner unreadable |

Every HTTP call has a 30-second timeout (60 s for `torrents/info`); no
retry inside a run, the next run is 10 minutes later.

## Error handling

| Operation | Failure | Recoverable | Result | Logged |
| --- | --- | --- | --- | --- |
| Config job: reach qBittorrent | no answer for 240 s | no | exit 1, Job Failed, `KubeJobFailed` (INFO) | the error |
| Config job: login | not 204 or `Ok.` | no | exit 1 | `login failed: HTTP <n>` |
| Config job: preferences | invalid file, `setPreferences` not 2xx, read-back differs | yes | category and force-start still run; exit 1 at the end | ERROR with key names |
| Cleanup: rules or env | invalid | no | exit 2, no request sent | ERROR |
| Cleanup: reach qBittorrent (120 s), log in, `transfer/info`, `torrents/info` | as the config job | no | exit 1; no push, so `QBittorrentCleanupStale` 1h30 after the last complete run | ERROR |
| Cleanup: `disconnected`, or download and upload rates both 0 | not an error | yes | no strike, no tag change, no removal, metrics pushed, exit 0 | INFO `disconnected: no strikes` or `no transfer: no strikes` |
| Cleanup: an owner read | HTTP error, timeout, bad JSON | yes | that owner's strike tags unchanged, no removal; others proceed; exit 1 | ERROR `<owner>: <reason>` |
| Cleanup: owner setting off | `autoRedownloadFailed` or `autoRedownloadFailedFromInteractiveSearch` false, `blacklist_failed` not 1 | yes | no removal for that owner; exit 1 | ERROR naming the setting |
| Cleanup: add or remove a strike tag | not 2xx | yes | that torrent's strike not recorded; exit 1 | WARNING with the hash |
| Cleanup: removal | not 2xx | yes | the torrent keeps its last strike, retried next run; exit 1 | ERROR with hash and owner |
| Cleanup: torrent left after the *arr call | still listed | yes | deleted directly; failing that, exit 1 | INFO, or ERROR |
| Cleanup: push (task 3) | not 2xx or timeout | yes | exit 1; the previous `last_success` stays in the group | WARNING |

Logs go to stdout, one line per strike, removal and error, with hashes and
categories, never titles; Vector ships them to SigNoz. Exit 1 marks the Job
Failed: the chart's `KubeJobFailed` is INFO, and the review alert of task 3
covers a cleanup that keeps failing.

## Invariants

| Invariant | Enforced by | Why there |
| --- | --- | --- |
| No private, forced, tagged, uncategorised, seeding or complete torrent is removed | `classify()`, unit tests per rule | one function decides; the config job force-starting private torrents is a second, independent layer |
| A removal always leads to a new search | the owner app's settings (both *arr redownload settings, automatic and interactive grabs; LazyLibrarian's `blacklist_failed`), checked by the cleanup before it removes | the app owns its search; the script refuses rather than lose an item |
| Only a download its owner tracks is removed | the owner's API (queue, `getHistory`) | the owner is the source of who grabbed what |
| Strikes are consecutive | strike tags cleared in the run that finds a torrent not stale or protected | a torrent unprotected later starts from 0 |
| At most 10 removals per run, strikes at least 10 minutes apart, none while nothing transfers | `max_removals`, `Forbid`, `backoffLimit: 0`, the no-transfer rule | bounds the damage of a wrong rule or a WAN outage |
| Managed preferences equal git | the config job's read-back | qBittorrent ignores unknown keys silently; a rename after an upgrade fails the job |
| No alert of this spec pages | `action: review` labels; `scripts/ci/alertmanager-test.sh` and `tests/alertmanager/routes.txt` | CI fails a route change |

## Edge cases

- A torrent queued for days, then started: struck from its first
  sighting, removed only if it stays dead for 50 more minutes (6
  sightings in `stalledDL`).
- A struck torrent that a person tags, force-starts, or that completes:
  its strike tags go in the same run; if the tag is removed later, it
  starts again from 0.
- qBittorrent restarts: `time_active`, `last_activity` and tags persist;
  the cleanup waits for the WebUI like the config job.
- A season pack: one bulk call removes the download; every episode is
  searched again.
- The same dead torrent offered by another indexer: Sonarr matches its
  blocklist by title and info hash when the indexer gives one, and Prowlarr's
  hash rejection is off, so a grab of the same hash through an indexer
  without a hash is possible. Each round costs the thresholds again and
  blocklists one more entry; the live proof checks that the search did not
  take the same hash.
- LazyLibrarian aborts first (a partial download idle for 2 hours): the
  torrent is gone before the cleanup reaches its strike threshold;
  nothing to do.
- A book with a single release: the release is blacklisted, the book stays
  `Wanted`.
- A user stops a download (`stoppedDL`): never touched.
- A WAN outage: qBittorrent keeps reporting `firewalled`, its usual state
  here, but download and upload both fall to 0 B/s, so the no-transfer
  rule stops strikes and tag changes until traffic comes back.
  `disconnected` is handled the same way if it is ever reported.
- No traffic with the WAN up (every started download dead and no seed
  uploading): no strikes for as long as nothing moves;
  `QBittorrentQueueStuck` says so after 12 hours if downloads are queued.
- A torrent added by hand with a category of an owner and no tag: untracked,
  protected; the docs say to tag manual adds.
- Lidarr gets a download client before its owner line exists: `music`
  stays protected (`no-owner`) and visible in the protected count.
- The French audiobooks of the running books job: category `private` or
  no category with tags: protected twice.

## Testing

Unit (pytest, no network): `classify()` and `next_tags()` table tests
(strikes per state, tags cleared on protected torrents, no tag change in
a `disconnected` or no-transfer run), the owner matching (upper- and
lower-case hashes, pack records, `Seeding` rows, one hash on an eBook and
an AudioBook `getHistory` row), `load_rules()` with each invalid field,
the metrics text and the push method (`POST`, no `last_success` in an
errored run).

Integration (pytest, fake servers on 127.0.0.1): the script from the
ConfigMap, pointed at a fake qBittorrent, a fake Sonarr and a fake
LazyLibrarian through `QBITTORRENT_URL` and a test `rules.json`; the fakes
record every method, path and query, so the tests assert which calls were
made: in a dry run none but `GET` and login on qBittorrent and Sonarr,
and only `cmd=readCFG` and `cmd=getHistory` on LazyLibrarian, whose API
sends writes as `GET` too. The config job's test grows the same way.

Rules: promtool cases in `tests/prometheus/arr_test.yaml`, routes in
`tests/alertmanager/routes.txt`.

Live, read-only before task 2's merge: the dry run through port-forwards
(`kubectl -n theater port-forward svc/qbittorrent 8080`, and `sonarr`,
`radarr`, `lazylibrarian`), the API keys read inside the pods into
environment variables without printing them, a local `rules.json` with
`127.0.0.1` URLs, `DRY_RUN=1`. Live after each merge: the acceptance
criteria.

## Rollout and rollback

1. Task 1 changes the ConfigMap and the script only. The live values
   already equal the file, so the first run logs `0 changed`. Rollback:
   revert; qBittorrent keeps the values last set.
2. Task 2 merges after the dry run. The first runs remove the downloads
   that are dead by then (on 2026-12-07: LazyLibrarian ebooks without
   metadata, an audiobook stalled since 2026-12-06, a Sonarr magnet
   without metadata), at most 10 per run. Rollback: revert, or `suspend: true` in a
   pull request. Removals are not undone, but each one was blocklisted and
   searched again, and the data lost is that of dead downloads.
3. Task 3 adds pushes, rules and network rules. Rollback: revert.

Merges on weekdays 08:00-21:00Z with `scripts/pr-merge.sh`. The
qBittorrent restart of task 1's proof on a weekday in the daytime.

## Seen on the way

- Lidarr has no download client and Prowlarr does not sync to it: #2264,
  which also adds the cleanup's Lidarr owner line, its Secret key and the
  `arr-apps` ingress on 8686.
- LazyLibrarian's `STALL_AGE` (72 hours at 0 %) counts from the snatch,
  queued time included; on 2026-12-06 two audiobooks stayed `Snatched` in
  the book table after their download had failed and were set `Wanted` by
  hand. Upstream behaviour, not changed here; the cleanup acts while the
  row is still `Snatched`, which LazyLibrarian handles.
