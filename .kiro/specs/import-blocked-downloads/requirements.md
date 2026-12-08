---
kind: change
status: active
created: 2026-12-08
issue: 2337
---

# Requirements: import-blocked-downloads

## Introduction

Sonarr and Radarr import a finished download on their own when its files
match what they grabbed. When they cannot, the queue item stays at
`importBlocked` or `importPending` with a warning, and nothing happens
until a person opens the queue: the episode or film is not in the library,
and the app does not grab another release for it while the download is
still queued. The stale-download cleanup (`qbittorrent-cleanup`, spec
[qbittorrent-config-and-cleanup](../qbittorrent-config-and-cleanup/))
handles downloads that never finish; it never touches complete torrents.

Operator request, 2026-12-08: "we should also have an automated way to deal
with downloads that are not importable automatically: check if we can still
import them safely, if so how, or not and we need to remove and blocklist.
Goal is to have as little downtime on qBittorrent as possible, so that we go
through the queues faster."

Live on 2026-12-08 (read-only): Sonarr had 224 queue records from 160
downloads, of which 4 records from 2 downloads were complete and blocked:
one release whose only file is an executable, and one multi-episode release
whose episodes all have files already (one imported from it, two from other
releases). Radarr had 22 records, none blocked. LazyLibrarian had no
complete download left `Snatched`. qBittorrent: 1,747 torrents, 12 started
downloads, 168 queued.

A finding that shapes the scope: a complete torrent never holds a download
slot. Seeds count against `max_active_uploads` (10), downloads against
`max_active_downloads` (10), and both fit in `max_active_torrents` (30);
force-started seeds sit outside the queue. A blocked import costs the
household the item and the re-search, not qBittorrent throughput, so this
change shortens the time from "downloaded" to "in the library or searched
again". Download speed and slot tuning stay out of scope.

## Glossary

- **Blocked download**: one download hash with Sonarr or Radarr queue
  records whose `status` is `completed` and whose `trackedDownloadState` is
  `importPending`, `importBlocked` or `importFailed`, whose torrent is
  complete in qBittorrent.
- **Grace**: 60 minutes since qBittorrent's `completion_on`. The *arr apps
  retry their own import every minute; an item still blocked after an hour
  is not going to import by itself.
- **Grabbed items**: the episode ids (Sonarr) or the movie id (Radarr) of
  every queue record of the hash, from the grab.
- **Targets**: the grabbed items that have no file.
- **Scan**: the owner's manual-import scan of the download,
  `GET /manualimport?downloadId=<hash>&filterExistingFiles=true`, which
  returns each file with the episodes or film it maps to and its rejections.
- **Decision**: `import`, `reject` (remove from the queue, blocklist, search
  again), `reject-no-search` (remove, blocklist, no search), `clear` (remove
  from the queue only, keep seeding) or `leave` (no change, counted for a
  person).
- **Keep-seeding torrent**: private (qBittorrent flag), force-started, in
  category `private`, or grabbed from an indexer in `private_indexers`.
- **Actions switch**: `imports.actions` in `rules.json`; `false` means the
  import pass only reads, logs and counts its decisions.

## Requirement 1: Find blocked downloads

**User story:** As the operator, I want every download the apps could not
import found within the hour, so that none waits in a queue for a person to
notice it.

1. EVERY 10 minutes, THE CronJob `qbittorrent-cleanup` SHALL run an import
   pass after its stale pass, in every run that read qBittorrent.
2. THE import pass SHALL consider a blocked download only when its torrent
   is complete, in category `tv-shows` (Sonarr) or `movies` (Radarr), past
   the grace, and carries no tag other than the cleanup's strike tags.
3. Queue records in any other state (`downloading`, `importing`,
   `failedPending`, `failed`, `imported`, `ignored`) and records without a
   series and episode id or a movie id SHALL be left alone and not counted.
4. FOR LazyLibrarian, THE import pass SHALL count every complete torrent in
   `ebooks` or `audiobooks` past the grace whose `getHistory` rows include
   one `Snatched`, as `leave` with reason `ll-unprocessed`. It SHALL send
   LazyLibrarian nothing else: its postprocessor already fails and
   blacklists downloads it cannot match.
5. Anime series (Sonarr series type `anime`) SHALL go through the same
   rules, with the one difference of Requirement 2.7.

## Requirement 2: One decision per blocked download

**User story:** As the operator, I want each blocked download imported when
that is unambiguous and safe, and otherwise replaced or handed to me, so
that the queue does not keep dead items.

The import pass SHALL take the first decision that applies, in this order
([design, Decisions](design.md#the-decision-table)):

1. A status message or a scanned file name shows an executable or another
   dangerous file: `reject` (`dangerous`).
2. A status message or a scan rejection of type `temporary` shows a
   problem of the environment (path not found or not accessible, free
   space, permissions, a lock, unpacking): `leave` (`environment`).
3. No targets (every grabbed item has a file): `clear` when the owner's
   history has an import from this hash (`already-imported`), otherwise
   `reject-no-search` (`not-upgrade`).
4. A Radarr target in an edition-pin profile: `leave` (`edition-pin`).
5. At least one scanned file is importable (Requirement 3): `import` of
   those files (`importable`). Two importable files on one episode, or more
   than one on a film: `leave` (`ambiguous`).
6. A file would be importable but the target's profile is a kids profile
   (`HD-Kids-FR`) and the file's languages lack French: `leave`
   (`kids-fr-language`).
7. No scanned file maps to a target:
   - the scan returns no video file, only samples, or an archive message:
     `reject` (`no-media`);
   - every file maps to grabbed items that already have files: `reject`
     (`incomplete`);
   - a file maps to items outside the grab, or to none: `reject`
     (`mismatch`) for a standard series or a film, `leave`
     (`anime-mismatch`) for an anime series.
8. Anything else (an unknown rejection, a target the scan maps no file to
   while other files are rejected): `leave` (`unknown`).

## Requirement 3: Safe imports only

**User story:** As the operator, I want an automatic import to land on the
right episode or film and never to replace or remove a library file.

1. THE scan SHALL be called with `downloadId` only, never with `seriesId`
   or `movieId`: with a series id, Sonarr 4.0.20 scans the series' library
   folder (live 2026-12-08).
2. A scanned file SHALL be importable only when all hold: its `rejections`
   list is empty; its path is inside the torrent's `content_path`; its
   extension is in the video list; its series id (Sonarr) or movie id
   (Radarr) equals the grab's; its episode ids are a non-empty subset of the
   targets; and, for a kids-profile target, its languages include French.
3. AN import SHALL target only items without a file, so it never upgrades
   (an upgrade deletes the old file for good, the recycle bin is empty).
   THE import pass SHALL re-read the targets' `hasFile` right before the
   import and skip a target that has gained a file.
4. AN import SHALL use `ManualImport` with `importMode` `copy` and the ids,
   quality, languages and release group the scan returned, so the file is
   hardlinked and the torrent keeps seeding.
5. THE import pass SHALL never call an endpoint that deletes or moves a
   library file (`episodefile`, `moviefile`, series or movie deletes with
   files, renames) and never change a quality profile, a series type or a
   root folder.
6. Before any import for an owner, THE pass SHALL check that the owner
   hardlinks (`copyUsingHardlinks`) and runs completed-download handling;
   when one is off, it SHALL do no import for that owner and fail the run,
   naming the setting.

## Requirement 4: Removals keep seeding and the library intact

**User story:** As the operator, I want a rejected or cleared download gone
from the queue without breaking a private tracker's seeding or deleting a
library file.

1. `reject` and `reject-no-search` SHALL go through the owner's queue API
   with `blocklist=true`; `reject` with a new search, `reject-no-search`
   without. `clear` SHALL use `blocklist=false` and no search.
2. FOR a keep-seeding torrent, and for every `clear`, THE call SHALL use
   `removeFromClient=false`, and the pass SHALL check right after that the
   torrent is still in qBittorrent; a torrent gone is an ERROR and fails the
   run.
3. FOR any other torrent, `reject` and `reject-no-search` SHALL use
   `removeFromClient=true`. WHEN the torrent is still in qBittorrent after
   the call, THE pass SHALL delete it with its files only when its
   `content_path` is under `/data/torrents/`.
4. Before any removal with a search for an owner, THE pass SHALL check the
   owner's `autoRedownloadFailed` and
   `autoRedownloadFailedFromInteractiveSearch`, as the stale pass does.
5. A run SHALL make at most 3 imports and 5 removals, the oldest
   completions first; the rest wait for the next run.

## Requirement 5: Dry run first

**User story:** As the operator, I want to see what the pass would do on
live data before it does anything.

1. WITH `imports.actions` false, THE import pass SHALL send the owners only
   `GET` requests, log each decision with `would`, and push its counts. The
   stale pass SHALL keep acting as today.
2. `DRY_RUN=1` SHALL keep making the whole run read-only, the import pass
   included.
3. THE first deployment SHALL ship with `imports.actions` false; a second
   pull request SHALL turn it on after a live dry run.

## Requirement 6: Signals

**User story:** As the operator, I want the handled items on the
Automation timeline and a review item for those left to me.

1. EVERY run SHALL push to the Pushgateway group `qbittorrent-cleanup` the
   blocked downloads per owner, reason and decision, the actions done per
   owner, the age of the oldest `leave` item, and the actions switch.
2. WHEN the oldest `leave` item has been complete for more than 24 hours
   and the pushes are current, THE review alert `QBittorrentImportReview`
   SHALL fire (`action: review`, `namespace: theater`, no receiver, a
   runbook).
3. A run that imported, rejected or cleared something SHALL appear on the
   Homelab / Automation timeline with the count and no title.
4. Logs SHALL name hashes, categories, owners, states and reasons, never
   titles or file names.

## Requirement 7: Documentation and privacy

1. `docs/theater.md` SHALL describe the import pass (what is considered,
   the decision table, the safety rules, how to read a run, how to keep an
   item for a person: tag the torrent), with its "Why it is like this"
   entry; `docs/books.md` the LazyLibrarian side; `docs/sre.md` the alert.
2. No title, file name, hash or tracker URL SHALL appear in a commit, pull
   request, issue, doc, test fixture or metric label.
3. THE `media-home` area spec SHALL describe the import pass once the last
   task lands.

## Non-functional requirements

- Deterministic: plain rules with unit tests; no AI.
- No new image, CronJob, Secret or network rule: the pass runs in the
  cleanup's CronJob, which already reaches qBittorrent, Sonarr, Radarr,
  LazyLibrarian and the Pushgateway.
- A run still ends within `activeDeadlineSeconds` (300): the import pass
  starts no new download after 200 seconds of run time.
- An import-pass failure never stops the stale pass, which runs first.
- Merges on weekdays 08:00-21:00Z through `scripts/pr-merge.sh`.

## Acceptance criteria

1. `tests/test_qbittorrent_imports.py` passes with table cases for every
   rule of Requirement 2 in order (each reason once, and a case where two
   rules apply and the first wins), and for Requirement 3: a scan file with
   one rejection; a path outside the torrent; a non-video extension; a
   different series id; episodes outside the targets; a target that gained
   a file before the import (no import); a kids-profile target with and
   without French; an anime series with a mismatch (`leave`) and a standard
   one (`reject`); two files on one episode; two importable files for a
   film. [2, 3.2, 3.3]
2. THE same tests, with fake qBittorrent, Sonarr and Radarr servers that
   record every request, show: the scan URL carries `downloadId` and
   `filterExistingFiles` and no `seriesId` or `movieId`; an import is one
   `POST /command` named `ManualImport` with `importMode` `copy` and the
   scan's ids; `clear` and keep-seeding removals send
   `removeFromClient=false`; a public `reject` sends
   `removeFromClient=true&blocklist=true&skipRedownload=false`, and
   `reject-no-search` `skipRedownload=true`; no request touches
   `episodefile`, `moviefile`, `qualityprofile` or `series` writes; with
   `imports.actions` false or `DRY_RUN=1`, no `POST`, `PUT` or `DELETE`
   reaches Sonarr or Radarr; `copyUsingHardlinks` off and each redownload
   setting off (no action for that owner, run fails naming it); a
   keep-seeding torrent gone after the call (ERROR, run fails); the 3 and 5
   caps by `completion_on`; an owner answering 500 (others proceed, run
   fails, the stale pass unaffected). [3, 4, 5]
3. `tests/prometheus/arr_test.yaml` passes: `QBittorrentImportReview`
   fires when the oldest `leave` age passes 24 hours for 30 minutes, not
   at 23 hours, not while pushes are stale; `tests/alertmanager/routes.txt`
   routes it to `null`. [6.2]
4. Live after the first pull request (actions off): within the first hour,
   the cleanup's logs show one `would` line per blocked download and the
   summary counts per state and decision; each decision checked by hand
   against Requirement 2 (titles in local notes only); no `POST`, `PUT` or
   `DELETE` to Sonarr or Radarr from the job; counts in the second pull
   request. [5]
5. Live after the second pull request: at least one blocked download
   handled end to end: imported (the episode or film has a file whose path
   is in the library and the torrent still seeds), or rejected (the
   owner's blocklist holds the release, its history shows the failure, its
   command history shows the search). The executable release live on
   2026-12-08 qualifies. A `clear` leaves its torrent in qBittorrent. The
   Automation timeline shows the run. When no blocked download is left
   within 72 hours of the merge, a deliberate one: a release for an
   episode that already has a better file, grabbed through Sonarr's
   release API, is removed and blocklisted without a search
   (`not-upgrade`). [2, 3, 4, 6.3]
6. CI `ci` is green on each pull request. [all]

## Out of scope

- qBittorrent speed, connection and slot settings (`dl_limit` and the
  queue limits); the 40 MiB/s question is its own issue.
- Seeding management: removing imported or failed torrents that only seed
  (17 complete book torrents with only `Failed` rows on 2026-12-08), ratio
  or time limits, the *arr "remove completed" behaviour.
- Extracting archives: rejected and searched again
  ([design](design.md#archives-are-rejected-not-extracted)).
- Downloads added by hand (no grab history, no category, or tagged) and
  the `movies-editions`, `music` and `private` categories.
- Lidarr: no download client yet (#2264).
- Quality profiles, the anime profile and root folder (the anime-and-manga
  work owns them), and the edition pins.

## Decisions

No owner decision is open. The defaults, each with its reason in the
design: extend `qbittorrent-cleanup` rather than add a job; the decision
order of Requirement 2; imports only onto items without a file, from a
`downloadId`-only scan with no rejections; archives rejected, not
extracted; anime numbering mismatches and kids-profile language gaps left
for a person; a 60-minute grace; caps of 3 imports and 5 removals per run;
a review alert after 24 hours. The operator can overrule any of them in
the spec review.
