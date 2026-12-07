---
kind: change
status: done
created: 2026-12-07
closed: 2026-12-07
issue: 2263
---

# Requirements: qbittorrent-config-and-cleanup

## Introduction

qBittorrent's settings live only in its own `qBittorrent.conf` on the
`qbittorrent-config` volume. The limits set by hand on 2026-12-06 after the
LAN outage (#2247) and the queue jam are in no file in git: download
40 MiB/s, upload 10 MiB/s, 200 connections, 30 active torrents of which 10
downloads, slow torrents not counted. `docs/theater.md` documents them as
app settings.

On 2026-12-06 ten book torrents grabbed by LazyLibrarian, with no seeds
and, for six of them, no metadata after up to four days, held all ten
download slots. 93 Sonarr episodes (36 torrents) waited behind them in
`queuedDL`, and nothing had completed for 20 hours. 43 dead torrents were
removed by hand on 2026-12-06 and 2026-12-07; the TV and film ones were
blocklisted in Sonarr and Radarr, which searched again. Nothing in the
cluster noticed the jam: exportarr sees only each *arr app's view, and
Sonarr reported the items `queued` with status `ok`.

Operator requests, 2026-12-07:

- "Can't we have the conf as code?": the qBittorrent settings that matter
  are in git and re-applied, following the Bazarr and LazyLibrarian
  pattern in `apps/theater/` unless there is a better reason.
- "Can we do that automatically? Have something that kicks and bans DLs
  as soon as they're stale, so that others can take their places": stalled
  or metadata-less downloads are removed after a threshold and marked
  failed or blocklisted in the app that grabbed them, so it searches
  another release, without touching private-tracker seeding or completed
  seeds. Maintained tools are evaluated against a small script.
- A deterministic "queue stuck" signal, as an INFO event or a review
  alert, never a page.

Every technical default (how the settings are applied, which tool removes
stale downloads, the thresholds, the alert class) is decided in the design
with its reason. No owner decision is open ([Decisions](#decisions)).

## Glossary

- **Managed preference**: a qBittorrent WebUI API preference
  (`/api/v2/app/preferences`) whose value is in git; listed in
  [design, Managed preferences](design.md#managed-preferences).
- **Config job**: the existing CronJob `qbittorrent-private-seed`
  (`apps/theater/qbittorrent-private.yaml`), every 10 minutes.
- **Cleanup job**: the new CronJob `qbittorrent-cleanup`, every 10 minutes.
- **Owner**: the app that grabbed a torrent and tracks it: Sonarr for
  category `tv-shows`, Radarr for `movies`, LazyLibrarian for `ebooks` and
  `audiobooks`, Lidarr for `music` once it has a download client.
- **Auto-managed**: not force-started (`force_start` false). The cleanup
  never filters on `auto_tmm` (automatic torrent management).
- **Stale download**: an auto-managed, incomplete torrent of an owner's
  category that qBittorrent reports in `metaDL` for 1 hour of active time,
  or in `stalledDL` with 6 hours of active time and no data for 6 hours
  (wall clock, queued time included)
  ([design, Stale](design.md#what-stale-means)). Active time is
  qBittorrent's `time_active`: it does not grow while a torrent is queued.
- **Strike**: one cleanup run that finds a torrent stale. A `metaDL`
  torrent is removed on its 3rd consecutive strike, a `stalledDL` torrent
  on its 6th, so a download seen started without data is removed only
  after at least 50 minutes of consecutive sightings.
- **Protected torrent**: a torrent the cleanup never strikes or removes
  ([Requirement 3](#requirement-3-protected-torrents)).
- **Stuck queue**: qBittorrent's total download rate at 0 B/s while at
  least one auto-managed download waits in the queue.

## Requirement 1: qBittorrent settings as code

**User story:** As the operator, I want qBittorrent's limits and queue
settings in git and re-applied, so that a restart, a lost config volume or
a UI change cannot silently undo them.

1. THE managed preferences SHALL be one JSON document in a ConfigMap in
   `apps/theater/`, with the values the WebUI API returns (bytes per second
   for `dl_limit` and `up_limit`). The values on merge SHALL be the live
   values of 2026-12-07: `queueing_enabled` true, `max_active_downloads`
   10, `max_active_uploads` 10, `max_active_torrents` 30,
   `dont_count_slow_torrents` true, the slow thresholds 2 KiB/s and 60 s,
   `dl_limit` 41943040, `up_limit` 10485760, `max_connec` 200, no ratio,
   seeding-time or inactive-seeding-time limit, listen port 50000 without
   UPnP, automatic torrent management on for new torrents, and the three
   WebUI keys the config job already sets. The default save path is not
   managed ([design](design.md#managed-preferences)).
2. EVERY 10 minutes, THE config job SHALL compare each managed preference
   with the live value, set the ones that differ in one `setPreferences`
   call, log each change as `set <key> <old> -> <new>`, read the preferences
   back and fail the run, after its other work, when any managed key still
   differs.
3. THE config job SHALL keep force-starting private torrents and keeping
   the `private` category on every run, also when the preferences step
   fails.
4. WHEN qBittorrent restarts, THE managed preferences SHALL be in effect
   when it is Ready again (from its own `qBittorrent.conf`). After a lost
   config volume they SHALL be re-applied within 10 minutes once the WebUI
   login is restored (`docs/runbooks/arr-qbittorrent.md`).
5. Preferences outside the managed list SHALL stay app settings, changed
   in the UI as today; `docs/theater.md` SHALL name which are managed.
6. THE change SHALL NOT restart qBittorrent: its Deployment does not
   change.

## Requirement 2: Stale downloads are removed and searched again

**User story:** As the operator, I want a dead download removed and
replaced automatically, so that it cannot hold a slot for days and the app
that wanted it tries another release.

1. EVERY 10 minutes, THE cleanup job SHALL list qBittorrent's torrents and
   give a strike to each stale download that is not protected, and remove
   a torrent on its 3rd consecutive strike in `metaDL` or its 6th in
   `stalledDL`. A torrent that is not stale, or is protected, SHALL lose
   the cleanup's strike tags in the same run, except when its owner is
   unreadable or in a run without strikes (2.7).
2. A torrent SHALL be removed only when its owner confirms it: its hash in
   Sonarr's, Radarr's or Lidarr's queue, or the `DownloadID` of a
   LazyLibrarian `wanted` row with status `Snatched` (`cmd=getHistory`). A
   torrent in an owner's category that its owner does not track SHALL NOT
   be removed.
3. FOR Sonarr, Radarr and Lidarr, THE removal SHALL go through the owner's
   queue API with `removeFromClient`, `blocklist` and redownload on, so the
   release is blocklisted and the app searches for another with its own
   failed-download handling. WHEN the torrent is still in qBittorrent after
   that call, THE cleanup job SHALL delete it there with its files.
4. FOR LazyLibrarian, THE cleanup job SHALL delete the torrent with its
   files in qBittorrent. LazyLibrarian's postprocessor then finds no files
   for the download, marks its `wanted` rows `Failed` (their URL is not
   taken again) and sets the book back to `Wanted`, and its next scheduled
   search looks for another release.
5. Before removing anything for an owner, THE cleanup job SHALL check the
   owner settings that make the removal lead to a new search: Sonarr's,
   Radarr's and Lidarr's `autoRedownloadFailed` and
   `autoRedownloadFailedFromInteractiveSearch`, LazyLibrarian's
   `blacklist_failed`. WHEN one is off, THE job SHALL remove nothing for
   that owner and fail the run, naming the setting.
6. A run SHALL remove at most 10 torrents, the oldest additions first; the
   rest keep their last strike tag and go in the next runs.
7. WHEN qBittorrent reports `connection_status` `disconnected`, or a total
   download and upload rate both at 0 B/s (no transfer: the internet is
   down while qBittorrent still reports `firewalled`), THE run SHALL give
   no strike, change no tag and remove nothing.
8. Lidarr has no download client today (live 2026-12-07). Its removal path
   SHALL be the Sonarr and Radarr one with API v1, enabled by adding its
   owner line, its API key and its network rule with #2264; until then
   category `music` has no owner and is protected.
9. THE cleanup job SHALL support a dry run (`DRY_RUN=1`) that sends only
   reads and logs each strike and removal it would make.

## Requirement 3: Protected torrents

**User story:** As the operator, I want the cleanup to leave alone
everything a person added, every private-tracker torrent and every
completed torrent, so that it never breaks a seeding obligation or another
run's work.

The cleanup job SHALL NOT strike, tag or remove a torrent that matches
one of the rules below. Removing the cleanup's own strike tags is allowed
on any torrent (2.1).

1. is complete (`progress` 1) or in any state other than `metaDL` and
   `stalledDL` (seeding, queued, stopped, checking, moving, errored,
   forced);
2. is flagged private by qBittorrent, or is in category `private`, or was
   grabbed by its owner from a private indexer (C411, IPTorrents: the
   queue record's `indexer`);
3. has no category, or a category without an owner (`movies-editions`,
   `music` today, any other);
4. carries any tag other than the cleanup's own strike tags (manual adds
   are tagged, for example `ed-<n>` and the books runs' tags);
5. is force-started.

A torrent in `metaDL` has no private flag yet (qBittorrent reports
`null`): it has downloaded nothing, so removing it cannot break a seeding
rule. Rule 2's indexer check still applies, and an *arr grab in `metaDL`
whose queue record names no indexer is protected. LazyLibrarian reads only
public indexers (tag `books`, checked by `scripts/check-indexers.sh`).

## Requirement 4: Signals

**User story:** As the operator, I want to see on the dashboards what the
cleanup removed, and to be told within days, without a page, when the
queue stays stuck anyway or when the cleanup stops running.

1. EVERY cleanup run that read qBittorrent SHALL push to the Pushgateway
   in `backup-verify` qBittorrent's total download rate, the number of
   queued and of started auto-managed downloads, what it removed per
   owner and the stale torrents it protected per reason. A complete run,
   one that exits 0 (a `disconnected` or no-transfer run included), also
   pushes its end time; a run that fails keeps the previous one.
2. WHEN the total download rate has been 0 B/s at every push for 12 hours
   while at least one auto-managed download is queued, and the pushes are
   current, THE review alert `QBittorrentQueueStuck` SHALL fire.
3. WHEN no complete cleanup run has been pushed for an hour, THE review
   alert `QBittorrentCleanupStale` SHALL fire.
4. Both alerts SHALL carry `action: review` and `namespace: theater`,
   route to no receiver and have a runbook. No alert of this spec pages.
5. THE latest run that removed downloads SHALL appear on the Homelab /
   Automation timeline (`automation:event:timestamp_seconds`, 7 days) with
   the number removed and no title, until the next such run replaces it,
   as tuppr's last upgrade does.

## Requirement 5: Documentation and privacy

1. `docs/theater.md` SHALL describe the managed preferences, the cleanup
   (what is stale, what is protected, how to check a run, the dry run) and
   their "Why it is like this" entries; `docs/books.md` the LazyLibrarian
   side; `docs/sre.md` the two review alerts.
2. No title, hash, tracker URL or passkey SHALL appear in a commit, pull
   request, issue, doc or metric label. Job logs may name hashes and
   categories, not titles.
3. The download tooling SHALL NOT be named on the public dashboard, the
   website or the tech radar: the metric and event labels contain
   `qbittorrent` and `theater`, which the public dashboard's hidden pattern
   matches.
4. THE `media-home` area spec SHALL describe the config job, the cleanup
   and the alerts once the last task lands.

## Non-functional requirements

- Deterministic: thresholds, strikes and protections are plain rules with
  unit tests; no AI.
- No new image and no long-running workload: both jobs run the pinned
  `python` Alpine image the config job uses today (arm64), standard
  library only.
- Hardening as the config job today: non-root, read-only root filesystem,
  no capabilities, no service account token, memory limit 128 Mi.
- Least privilege on the network: the cleanup job reaches qBittorrent,
  Sonarr, Radarr, LazyLibrarian and the Pushgateway on their API ports and
  nothing else, under the enforced `theater` default-deny.
- Load: one `torrents/info` and one queue read per owner every 10 minutes;
  a run ends within 5 minutes (`activeDeadlineSeconds` 300).
- Change windows: live merges on weekdays 08:00-21:00Z through
  `scripts/pr-merge.sh`; the qBittorrent restart of the proof on a weekday
  in the daytime.

## Acceptance criteria

1. `tests/test_qbittorrent_private_seed.py` passes with cases for: no
   drift (no `setPreferences` call), drift on two keys (one call with those
   two, the log line per key), a key the fake WebUI ignores (run fails with
   the key named, private torrents still force-started), and every managed
   key present with the same JSON type in the recorded 5.3.1 key list.
   [1.1-1.3]
2. Live after task 1: the config job logs `preferences ok` with the
   managed count; after `max_connec` is set to 201 through the API, the next
   run logs `set max_connec 201 -> 200` and the API reads 200; after a
   qBittorrent pod restart, the read-only check in `docs/theater.md`
   prints `true 30 10 10 true 41943040 10485760 200` before the next config
   run. [1.2, 1.4]
3. `tests/test_qbittorrent_cleanup.py` passes with table cases for every
   rule of Requirements 2 and 3: `metaDL` at 59 and 61 minutes of active
   time; `stalledDL` at 6 hours of active time with data 5 hours ago and 7
   hours ago; a torrent resumed from the queue with an old
   `last_activity` (struck 5 times, removed on the 6th sighting); `metaDL`
   strikes 0 -> 1 -> 2 -> removed, and cleared when no longer stale; a
   struck torrent that gets a person's tag or completes (its strike tags
   removed in the same run); each protection of Requirement 3; the
   10-removal cap by `added_on`; `disconnected`; no transfer (download
   and upload rates 0: no strike, no tag change); an untracked hash; a pack
   with several queue records (one bulk call with every id); uppercase
   queue `downloadId`; one hash on two LazyLibrarian `wanted` rows, eBook
   and AudioBook (one removal, both rows owned); a torrent still present
   after the owner's call (deleted directly); `autoRedownloadFailed` off,
   `autoRedownloadFailedFromInteractiveSearch` off and `blacklist_failed`
   0, one case each (no removal, run fails naming the setting); an owner
   answering 500 (others proceed, run fails); an invalid rules file (exit
   2, no write); dry run (no `POST` or `DELETE` reaches the fake
   qBittorrent and *arr servers, and the fake LazyLibrarian receives only
   `readCFG` and `getHistory`). [2, 3]
4. Before task 2 merges, a dry run against the live apps (read-only,
   through port-forwards) lists what it would strike; no torrent in it is
   protected under Requirement 3, and none belongs to the French
   audiobooks run (category `private`, or no category with the
   `books-manual` save path and its tags).
   The list with titles stays local; the pull request gives counts.
   [2.9, 3]
5. Live after task 2: a magnet with no seeders grabbed on purpose through
   Sonarr's or Radarr's release API for a monitored missing item is removed
   within 100 minutes of reaching `metaDL`; the owner's blocklist holds the
   release, its history shows the failure, and its command history shows
   the search that followed. For each LazyLibrarian download the cleanup
   removed, the hash's rows are `Failed` in `getHistory` and the book's
   `Status` or `AudioStatus` is `Wanted` (`getAuthor&id=<AuthorID>`). The
   cleanup logs list no protected hash. [2.1-2.5, 3]
6. `tests/prometheus/arr_test.yaml` passes with cases: `QBittorrentQueueStuck`
   fires after 12 hours of 0 B/s with a queued download, not at 11h50, not
   when one push in the window shows a rate above 0, not with no queued
   download, not while pushes are stale; `QBittorrentCleanupStale` fires
   one hour and 30 minutes after the last complete run, and when the series
   never existed, also when failed runs pushed after the last complete one.
   `tests/alertmanager/routes.txt`
   routes both to `null`. `tests/test_qbittorrent_cleanup.py` checks that
   an errored run's push uses `POST` and carries no
   `qbittorrent_cleanup_last_success_timestamp_seconds`. [4.1-4.4]
7. Live after task 3: Prometheus returns the cleanup's series with
   `job="qbittorrent-cleanup"` and a last-run age under 20 minutes; both
   alerts are loaded and inactive; the first run that removes a download
   after the deploy shows on the Automation timeline within 2 minutes
   (natural or a second deliberate dead grab within 24 hours). [4.1, 4.5]
8. CI `ci` is green on each pull request: render, kubeconform, Kyverno,
   repo policy (`ci/active-cronjobs.txt`, spec lifecycle), the Python
   tests, promtool and the Alertmanager routes. [all]

## Out of scope

- Removing slow downloads (some data, but slowly), errored or
  missing-files torrents, and orphaned files: only zero-progress downloads
  block the queue.
- Seeding management: ratio or time limits, removing completed seeds,
  private-tracker obligations (stay manual, `docs/theater.md`).
- Giving Lidarr a download client, syncing Prowlarr to it, and the
  cleanup's Lidarr owner line, Secret key and `arr-apps` ingress on 8686:
  #2264.
- Prowlarr's "reject blocklisted torrent hashes while grabbing" option and
  any other *arr setting beyond reading the two checked in Requirement 2.5.
- LazyLibrarian's own `TASK_AGE` and `STALL_AGE` aborts, which stay as
  they are ([design, The cleanup tool](design.md#the-cleanup-tool-a-small-script)).
- The incident's network causes (cp-2's NIC, Ethernet flow control) and
  LazyLibrarian's snatch volume: their own issues.
- The torrents added by hand before this change (no category, tags) stay
  for a person to review.

## Decisions

No owner decision is open. The technical defaults are decided in the
design, each with its reason: the preferences are applied through the
WebUI API by the existing 10-minute config job; the cleanup is a small
standard-library script, not Decluttarr, Cleanuparr or qbit_manage; a
download is stale after 1 hour of active time without metadata, removed
on its 3rd strike, or 6 hours of active time without data, removed on its
6th strike; no strikes while qBittorrent moves no data at all; at most 10
removals per run; the stuck-queue signal is a review alert after 12 hours.
The operator can overrule any of them in the spec review.
