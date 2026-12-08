# Design: import-blocked-downloads

## Overview

The CronJob `qbittorrent-cleanup` gains a second pass. After the stale
pass, it reads the Sonarr and Radarr queues it already reads, picks the
downloads that are complete in qBittorrent but still `importPending`,
`importBlocked` or `importFailed` an hour after completion, and takes one
decision per download: import the files through the app's manual import
when the match is unambiguous by ids, remove and blocklist the release and
search again, remove it from the queue while it keeps seeding, or leave it
and count it for a person. A keep-seeding torrent is never rejected; it is
left for a person instead. LazyLibrarian is only observed: its
postprocessor already fails and blacklists what it cannot match. The pass
ships with its actions off (it logs and counts what it would do), runs
against live data, and a second pull request turns the actions on. A
review alert names the items left for a person after 24 hours; handled
items appear on the Automation timeline.

## State on 2026-12-08 (read-only checks)

- Sonarr 4.0.20, Radarr 7.0.3, qBittorrent 5.3.1. Both *arr apps:
  `enableCompletedDownloadHandling`, `autoRedownloadFailed` and
  `autoRedownloadFailedFromInteractiveSearch` on, `copyUsingHardlinks` on,
  recycle bin empty, `importExtraFiles` off. Download clients `qBittorrent
  - tv-shows` and `qBittorrent - movies`, `removeCompletedDownloads` and
  `removeFailedDownloads` on, no post-import category. qBittorrent has no
  ratio or seeding-time limit, so the apps never see a torrent as
  removable and imported torrents keep seeding.
- Profiles: Sonarr `HD-Original`, `HD-Kids-FR` (the anime-and-manga work
  adds `Anime`); Radarr `HD-Original`, `HD-Kids-FR`, `HD-Original
  Extended`, `HD-Original Theatrical`.
- Sonarr queue: 224 records, 160 downloads. Blocked, both past the grace,
  both public:
  - one `importPending` download whose only file is an `.exe`, message
    `Caution: Found executable file with extension: '.exe'`; its scan maps
    the file to the grabbed episode with only the rejection `Unable to
    determine if file is a sample`;
  - one `importBlocked` multi-episode download (3 records): every grabbed
    episode has a file, one imported from this hash (history
    `downloadFolderImported`); its files carry `Episode file already
    imported`, `Episode <n> was not found in the grabbed release` and
    `Not a Custom Format upgrade`.
- Radarr queue: 22 records, none blocked. LazyLibrarian: 9 `Snatched`
  rows, none of them complete in qBittorrent.
- The scan with `seriesId`
  (`GET /manualimport?downloadId=<hash>&seriesId=<id>`) returned 17 and 18
  files from the series' library folder, with no rejections, instead of
  the download's 1 and 3 files. Only `downloadId` scans the download.
- qBittorrent: 1,747 torrents; 12 started downloads, 168 queued
  (158 `tv-shows`); 1,516 complete, of which 165 force-started.

## Decisions

### Extend the cleanup, not a sibling job

The cleanup already logs in to qBittorrent, reads every torrent and each
owner's queue, holds the API keys, checks the redownload settings, has the
network rules to the four apps and the Pushgateway, and pushes the queue
figures. A sibling CronJob would duplicate all of that, read the same
queue twice every 10 minutes and add a second writer on the same queue
items. Chosen: a module `imports.py` in the same ConfigMap, called by
`cleanup.py` after the stale pass (`/scripts` is on Python's path as the
script's directory). The stale pass stays first: it frees download slots,
which is what moves qBittorrent's queue. An import-pass error is collected
like an owner error: the stale pass's work stands, the run exits 1.

### Which states count

A queue record counts when `status` is `completed` and
`trackedDownloadState` is `importPending`, `importBlocked` or
`importFailed`. Sonarr 4 and Radarr report the first two; `importFailed`
is accepted because the apps' state enum has carried it and the rules for
it are the same, so a later version does not slip past. `importing` is in
progress; `failedPending` and `failed` belong to the apps' failed-download
handling; `imported` and `ignored` are done.

Download ids keep their case. qBittorrent reports `hash` in lower case;
the *arr queue reports `downloadId` in upper case, and `manualimport` and
`history` match it case-sensitively: on 2026-12-08 a lower-case id
returned an empty scan and no history records for both blocked downloads,
the upper-case one 1 and 3 files and 1 and 2 records. The pass joins a
torrent to its records with `hash.lower() == downloadId.lower()` and
sends every *arr call the record's `downloadId` exactly as the queue
returned it. `ArrOwner.tracked()` keeps its lower-cased key for the join
and stores the original next to it (`rec["downloadId"] =
r["downloadId"]`).

The grace is 60 minutes from qBittorrent's `completion_on`. A
`completion_on` of 0 or less (qBittorrent reports `-1` for an incomplete
torrent) or in the future (the clock not yet set after a node start) is
not past the grace. The apps check
finished downloads every minute and retry their import each time, so an
hour is 60 attempts; a shorter grace would race an import that is about to
succeed (a slow hardlink on the NFS share, a Plex scan). No strikes: unlike
a stalled download, a blocked import does not recover by waiting, and its
state is in the app, not in qBittorrent.

The pass only acts on downloads the app grabbed and tracks: a record with
a series and episode id, or a movie id. Unknown items (manual adds that no
grab explains) are not listed by the queue's default and stay out, like
the stale pass's `untracked`. A torrent with a tag other than
`cleanup-strike-<n>` is skipped and not counted: tagging is how a person
keeps an item (the stale pass's rule).

### The decision table

One download, one decision, the first rule that applies. Messages are
the records' `statusMessages[].messages`, each cut first (below); files
are the scan's. After the table, a `reject` or `reject-no-search` on a
keep-seeding torrent becomes `leave` with reason `keep-seeding`
([Removals](#removals-seeding-and-library-files)); the reason the table
gave is logged with it (`WARNING keep-seeding <downloadId> <owner>:
would reject (<reason>)`).

| # | Rule | Reason | Decision | Why |
|---|---|---|---|---|
| 1 | a message matches `found (executable\|potentially dangerous) file`, or a file's extension is in `dangerous_extensions` | `dangerous` | `reject` | malware posing as a video; never imported, another release searched |
| 2 | a message matches the environment pattern, or a file has a rejection of type `temporary` | `environment` | `leave` | path not found, not accessible, free space, permission, lock, unpacking: the release is not at fault and a removal would not fix it |
| 3a | no targets, and `GET /history?downloadId=<downloadId>&pageSize=100` has a record with `eventType` `downloadFolderImported` | `already-imported` | `clear` | everything it brought is in the library; only the queue entry is stale |
| 3b | no targets, no import from the hash | `not-upgrade` | `reject-no-search` | the library already has a same or better file; blocklisting stops a re-grab, a search would find nothing wanted |
| 4 | a Radarr target in an `edition_profiles` profile | `edition-pin` | `leave` | the pin decides the edition; a person picks |
| 5 | any episode with two importable files (below), or more than one importable file for a film: the whole download, nothing imported from it; otherwise at least one importable file | `ambiguous` / `importable` | `leave` / `import` | two candidates for one item is a choice for a person, and a partial import would hide it; an import by ids is what the app would have done had the name matched |
| 6 | a file importable but for French, on a `kids_profiles` target | `kids-fr-language` | `leave` | the profile requires French audio; the languages here are parsed from names, so a missing French tag is not proof enough to discard the release |
| 7a | a message matches `archive` or `no files`, or the scan is non-empty and holds no video file or only files rejected as `Sample` | `no-media` | `reject` | nothing to import; see archives below. An empty scan with neither message is rule 8: the app returns `[]` for a download it does not track yet (after a restart, before its next client refresh) |
| 7b | no file maps to a target, every file maps to grabbed items that have files | `incomplete` | `reject` | the release lacks the missing episodes; blocklist it for them and search again |
| 7c | no file maps to a target, a file maps outside the grab or to nothing; standard series or film | `mismatch` | `reject` | the content is not what was grabbed |
| 7d | same, anime series | `anime-mismatch` | `leave` | absolute and season numbering disagree often in anime; the release may be right and the mapping wrong |
| 8 | anything else, an empty scan without a `no files` or `archive` message included | `unknown` | `leave` | an unknown rejection is never guessed at; an empty scan is also logged `WARNING empty scan <downloadId> <owner>` |
| - | after rules 1-7: `reject` or `reject-no-search` on a keep-seeding torrent | `keep-seeding` | `leave` | a blocklisted torrent left in the client comes back as a `failed` queue item; see removals |
| - | LazyLibrarian: complete, a `Snatched` row, past the grace | `ll-unprocessed` | `leave` | its postprocessor runs every 10 minutes; still `Snatched` after an hour means it is not running |

The brief's cases map as: no files eligible, sample only and archives to
7a; episode not matched and unexpected episode to 7c or 7d; already
imported to 3a; upgrade not better to 3b; path not found to 2; wrong
language on a kids profile to 6. A wrong language on another profile is
not an import rejection in Sonarr 4 or Radarr (languages are custom-format
scores): it shows as "Not a Custom Format upgrade" (3b) or imports.

Live messages carry the release name and paths (`Episode <n>x<n> was not
found in the grabbed release: <release name>`), and a name can hold any
word. Before matching, each message is cut at the first `grabbed
release:` and at the first `/data/` (case ignored), and stripped. The
patterns, case ignored, kept in `imports.py` and tested against the
messages recorded on 2026-12-08 and against release names holding
`Locked` and `Archive File`:

```python
DANGEROUS = re.compile(r"^caution: found (executable|potentially dangerous) file", re.I)
ARCHIVE   = re.compile(r"^found archive file", re.I)
NO_FILES  = re.compile(r"^no (video )?files found", re.I)
ENV       = re.compile(r"(does not exist or is not accessible|not enough free space|"
                       r"access to the path|permission|is being used by another process|"
                       r"unpacking)", re.I)  # unanchored, on the cut text only
```

A sample is a rejection whose `reason` is exactly `Sample`; `Unable to
determine if file is a sample` is not one and goes to rule 8.

### What makes a file importable

The scan is `GET /manualimport?downloadId=<downloadId>&filterExistingFiles=true`,
with the queue's `downloadId` (upper case) and no `seriesId` or `movieId`: with a series id, Sonarr 4.0.20 scans the
series' library folder and returns its files without rejections
([State](#state-on-2026-12-08-read-only-checks)); importing one of them
would re-import a library file. With the download id the app maps files
through the grab history, so a release whose name did not match its
series ("matched to series by ID") still maps.

A file is importable when every check holds:

1. `rejections` is empty;
2. `path` is inside the torrent's `content_path` from qBittorrent:
   `p = os.path.normpath(path)`, `c = os.path.normpath(content_path)`,
   and `p == c` (a single-file torrent) or `p.startswith(c + "/")`, so
   `.../Foo2/x.mkv` is not inside `.../Foo`;
3. its extension, lower-cased, is in `video_extensions`;
4. its `series.id` equals the records' `seriesId` (Sonarr), or its
   `movie.id` the records' `movieId` (Radarr);
5. its episode ids are non-empty and a subset of the targets (Sonarr), or
   the movie is the target (Radarr);
6. on a target whose quality profile is in `kids_profiles`, its
   `languages` include `kids_language` (`French`).

Right before the import, the pass re-reads the targets
(`GET /episode?episodeIds=<id>&episodeIds=<id>` or `GET /movie/<id>`) and
drops any that gained a file. Importing only onto items without a file is
what rules out an upgrade: an upgrade deletes the old file for good.

The import is one `POST /command`. Sonarr:

```json
{"name": "ManualImport", "importMode": "copy",
 "files": [{"path": "...", "folderName": "...", "seriesId": 0, "episodeIds": [0],
            "releaseType": "...", "quality": {}, "languages": [], "releaseGroup": "...",
            "indexerFlags": 0, "downloadId": "<downloadId>"}]}
```

Radarr: the same with `movieId` in place of `seriesId`, `episodeIds` and
`releaseType`, which Radarr does not have. Each file entry copies only
the fields the scan returned for it; `downloadId` is the queue's.
`copy` hardlinks (`copyUsingHardlinks` on), so the torrent keeps seeding
from the same blocks.

The apps finish `ManualImport` with `completed` even when a file's import
is rejected or its transfer fails; that failure only reaches their log.
The pass polls `GET /command/<id>` every 2 seconds for at most 30
seconds:

- `completed`: it re-reads the targets (`GET /episode?episodeIds=...` or
  `GET /movie/<id>`) and counts `imported` only the targets that now have
  `hasFile`. A target still without a file is an ERROR `import completed
  without file <downloadId> <owner>`, and the run fails.
- `failed`, `aborted`, `cancelled`, `orphaned` or any other final status:
  ERROR `import <status> <downloadId> <owner>`, nothing counted, the run
  fails.
- `queued` or `started` after 30 seconds: INFO `import queued
  <downloadId>`, nothing counted; the next run sees the outcome in the
  queue (the record gone, or the target with a file and no targets left).

A partial import (some targets imported, others not in the release) leaves
the queue item; the next run finds fewer targets and, the release holding
nothing for them, rejects it as `incomplete` and searches again.

### Removals, seeding and library files

All removals go through the owner's queue API,
`DELETE /queue/bulk?removeFromClient=<a>&blocklist=<b>&skipRedownload=<c>`
with every queue id of the hash, as the stale pass does:

| Decision | Keep-seeding torrent | Other torrent |
|---|---|---|
| `reject` | none: `leave` (`keep-seeding`) | `true`, `true`, `false` |
| `reject-no-search` | none: `leave` (`keep-seeding`) | `true`, `true`, `true` |
| `clear` | `false`, `false`, `true` | `false`, `false`, `true` |

`removeFromClient=false` with `blocklist=false` makes the app ignore the
download: it leaves the queue for good and the torrent seeds on, like every
imported one. With `blocklist=true` it is different: the app marks the
download failed in its history, finds the torrent again on its next client
refresh and lists it as a `failed` queue item. That item may hold the new
search (Sonarr checks releases against its queue; not verified), and this
pass never looks at `failed` records again, so the download would sit
unhandled and uncounted. 151 complete `tv-shows` and `movies` torrents
were private and force-started on 2026-12-08, so the case is real. A
keep-seeding torrent is therefore never rejected by the pass: it is
`leave` (`keep-seeding`), counted, and raises the review alert after 24
hours; a person removes and blocklists it in the app once the tracker's
seeding rule is met (`docs/theater.md`, and the runbook). Only `clear`
acts on a keep-seeding torrent. After each `clear` the pass reads
`torrents/info?hashes=<hash>`; a torrent gone is an ERROR naming the hash
and the owner. The apps' `removeFailedDownloads` acts only on torrents the
client reports as removable, which needs a seeding limit that is not set
here; force-started private torrents are never paused. The check makes
that assumption visible if it ever breaks.

A public `reject` deletes the torrent's data. That never deletes a library
file: imports are hardlinks, so the library's link survives the torrent's.
When the torrent is still in qBittorrent after the app's call, the pass
deletes it with its files only when `os.path.normpath(content_path)`
starts with `save_root` (`/data/torrents/`, trailing slash included, so
`/data/torrents2` does not pass) and is longer than it, and otherwise
logs an ERROR.

The pass sends no request to `episodefile`, `moviefile`, `rename`, series
or movie deletes or edits, `qualityprofile` or `rootfolder`. That, imports
onto empty items only, and the path checks are the whole of "never delete
library files". The anime-and-manga work's profile and root folder are
never written.

### Archives are rejected, not extracted

Extracting a `.rar` release would need an extraction tool in the job (the
Python Alpine image has none; `unrar` is non-free), write a full second
copy of the content on the share (no hardlink possible), and run an
archive from a public tracker, where archived video releases are often
fake or password-protected. Another release is nearly always available
from the next search. Chosen: `no-media`, reject and search again.

### Caps, budget and order

At most 3 imports (`imports.max_imports`) and 5 removals
(`imports.max_removals`) per run, the oldest `completion_on` first; the
rest are logged `deferred <downloadId> <category>: over
imports.max_imports` (or `imports.max_removals`, named in full so they are
not confused with the stale pass's top-level `max_removals`) and come next
run. On 2026-12-08 there were 2 blocked downloads, so the caps bound a bad
rule rather than slow normal work. The pass handles no further blocked
download once 200 s have passed since the process started, so the run
stays inside `activeDeadlineSeconds` (300) with one 30-second poll in
flight.

Owner checks come first, once per owner per run, and gate its actions,
not its reads (Requirement 4.5):

| Check | Gates | Live 2026-12-08 |
|---|---|---|
| `config/downloadclient`: `enableCompletedDownloadHandling`, `autoRedownloadFailed`, `autoRedownloadFailedFromInteractiveSearch` all true | every action for that owner | true, true, true (both) |
| `config/mediamanagement`: `copyUsingHardlinks` true | imports | true (both) |
| every `kids_profiles` name in the owner's `qualityprofile` list; every `edition_profiles` name in Radarr's | imports | present |

A missing profile name would silently turn the kids or pin rule off, so it
stops imports for that owner instead.

### Completed torrents and qBittorrent's slots

Measured, no change. libtorrent counts an auto-managed seed against
`max_active_uploads` (10) and a download against `max_active_downloads`
(10), both inside `max_active_torrents` (30); 10 + 10 fits in 30, so seeds
can never take a download's slot. Force-started torrents (the 165 private
seeds) are outside the queue. On 2026-12-08, 12 downloads were started
(slow ones are not counted) next to 1,516 complete torrents. A blocked
import holds no qBittorrent slot; it holds the *arr item, which the app
will not search again while a download for it is queued. Removing
imported seeds or tuning the limits is outside this spec.

### LazyLibrarian is observed, not driven

LazyLibrarian's postprocessor matches every finished download every 10
minutes. When the files do not match (wrong format, no match, a rejected
name), it marks the rows `Failed`, blacklists the URL (`blacklist_failed`
1) and sets the book back to `Wanted`; 386 rows were `Failed` that way on
2026-12-08. That is the "remove and blocklist" path already. The one case
it cannot cover is its own postprocessor not running: a complete torrent
whose row stays `Snatched`. The pass counts it as `ll-unprocessed`
(`leave`) and sends LazyLibrarian only `getHistory`, which the stale pass
already reads.

### Dry run, then actions

`rules.json` gains an `imports` block with `actions` false. With it false,
the import pass makes only `GET` requests to the owners (queue, scan,
history, episodes, series, movie, profiles, configuration), logs each
decision with `would` and pushes its counts; the stale pass acts as today.
`DRY_RUN=1` still makes everything read-only. A rules key, not an
environment variable: the switch is in git, reviewed in its own pull
request, and the same file holds the caps it unlocks.

### Signals

Added to the cleanup's `POST` to group `qbittorrent-cleanup`:

| Metric | Labels | Value |
|---|---|---|
| `qbittorrent_import_blocked` | `owner`, `reason`, `decision` (every pair of the table per owner, `keep-seeding`/`leave` included, 0 included) | blocked downloads past the grace this run |
| `qbittorrent_import_handled` | `owner`, `action` (`imported`, `rejected`, `cleared`) | actions done this run, 0 with actions off |
| `qbittorrent_import_left_age_seconds` | | now minus `completion_on` of the oldest `leave` item, 0 when none; not sent when an owner was unreadable, so the previous value stays |
| `qbittorrent_import_actions_enabled` | | 1 or 0 |

`QBittorrentImportReview` in `homelab.arr`:

```yaml
- alert: QBittorrentImportReview
  expr: |
    max(qbittorrent_import_left_age_seconds{job="qbittorrent-cleanup"}) > 86400
    and on () time() - max(push_time_seconds{job="qbittorrent-cleanup"}) < 1800
  for: 30m
  labels: {severity: warning, action: review, namespace: theater}
```

24 hours: a `leave` item needs a person, not urgently (nothing a user sees
breaks), and a day lets someone who is already handling it finish. Review,
not INFO: INFO is for what automation handles, and these are what it
declined to handle. The runbook lists the reasons and what a person does
for each; for `keep-seeding`: read the logged would-be reason, and once
the tracker's seeding rule is met remove the item in the app's queue with
"Remove from client" and "Blocklist".

A run with actions on that imported, rejected or cleared something `PUT`s
group `qbittorrent-cleanup-import-event` with
`automation_event_timestamp_seconds{source="qbittorrent-cleanup",
kind="import", app="theater", what="<n> blocked imports handled",
result="ok"|"failed", url="/d/homelab-automation"}`, like the stale pass's
event. Metric names and labels contain `qbittorrent` or `theater`, which
the public dashboard's hidden pattern matches.

## Technology stack

Locked for this spec: Python 3 standard library in the cleanup's pinned
`python` Alpine image; the existing CronJob, ConfigMap and network
policies; Sonarr v3 API and Radarr v3 API endpoints `queue`,
`queue/bulk`, `manualimport` (GET), `command` (`ManualImport`), `history`,
`episode`, `series`, `movie`, `qualityprofile`, `config/downloadclient`,
`config/mediamanagement`; LazyLibrarian `getHistory`; the Pushgateway and
a `PrometheusRule`; pytest with fake HTTP servers and promtool tests.

## Changes by component

### 1. The import pass, actions off (task 1)

`apps/theater/qbittorrent-cleanup.yaml`:

- `rules.json` gains:

  ```json
  "imports": {
    "actions": false,
    "grace_minutes": 60,
    "max_imports": 3,
    "max_removals": 5,
    "video_extensions": [".avi", ".m2ts", ".m4v", ".mkv", ".mov", ".mp4", ".ts", ".webm", ".wmv"],
    "dangerous_extensions": [".apk", ".bat", ".cmd", ".com", ".exe", ".jar", ".js", ".lnk", ".msi", ".ps1", ".scr", ".vbs"],
    "kids_profiles": ["HD-Kids-FR"],
    "kids_language": "French",
    "edition_profiles": ["HD-Original Extended", "HD-Original Theatrical"],
    "save_root": "/data/torrents/"
  }
  ```

- `imports.py`, new key: pure `decide(download, scan, targets,
  imported_before, series_type, profile, rules) -> (decision, reason,
  files)` and `importable(file, download, targets, profile, rules)`;
  `ImportPass(owners, qbt, rules, actions, deadline)` with `run(torrents,
  queues, ll_rows) -> (counts, handled, left_age, errors)`. It gets the
  cleanup's `call`, `qbt_get` and `qbt_post` passed in, so it has no
  import cycle and the tests can drive it alone.
- `cleanup.py`: `load_rules()` accepts and validates `imports`;
  `ArrOwner.tracked()` keeps the completed records it reads and, next to
  its lower-cased key, the original `downloadId`; a new
  `ArrOwner.queue_remove(record, client, blocklist, search)` used by both
  passes (the stale pass's `remove()` calls it with `true, true, true`);
  `main()` reads each *arr queue and LazyLibrarian's history once per run,
  shared by both passes, runs the import pass after the stale pass, also
  in `disconnected` and no-transfer runs (imports are local), adds the
  import counts to the push and its event, and prints the import summary
  before the final line.
- The header comment names the import pass and links `docs/theater.md`.

`platform/kube-prometheus-stack/routes/arr-alerts.yaml`: the alert above
with `runbook_url`, `summary`, `description`; the `QBittorrentCleanupStale`
description also names import-pass errors (a scan, import or removal that
keeps failing for one download). `docs/runbooks/alerts/QBittorrentCleanupStale.md`:
the same cause, found by the `ERROR <owner>: ... <downloadId>` log line,
and the fix (tag the torrent to take it out of the pass, then the
import-pass runbook).
`tests/prometheus/arr_test.yaml`, `tests/alertmanager/routes.txt` (`null
alertname=QBittorrentImportReview severity=warning namespace=theater
job=qbittorrent-cleanup`). `tests/test_qbittorrent_imports.py`
(acceptance criteria 1 and 2) with fixtures
`tests/fixtures/sonarr-4.0.20-queue-blocked.json`,
`sonarr-4.0.20-manualimport.json`, `radarr-7.0.3-manualimport.json`: the
live field names and types, synthetic values, no titles.
`tests/test_qbittorrent_cleanup.py`: the rules cases for `imports`, the
stale pass unchanged with the import pass failing.
`docs/runbooks/alerts/QBittorrentImportReview.md` and its README line;
`docs/sre.md` (Quality, not an outage); `docs/theater.md`: a "Blocked
imports" section after "Stale downloads" (what counts, the decision
table, the safety rules, the log lines, the actions switch, how to keep
an item: tag the torrent) and its "Why it is like this" entry;
`docs/books.md`: one paragraph on `ll-unprocessed`. `task render`.

### 2. Actions on (task 3)

`rules.json`: `"actions": true`. `docs/theater.md`: the switch is on.
`.kiro/specs/media-home/`: the import pass in the design table, a
requirement line, the history line. This spec `done`. `task render`.

## Validation of external input

| Input | Rules | On failure |
|---|---|---|
| `rules.json` `imports` | exactly the keys above; `actions` bool; `grace_minutes` int 10-1440; `max_imports` int 0-10; `max_removals` int 0-20; both extension lists non-empty, each a lower-case string starting with `.`, no overlap; `kids_profiles` and `edition_profiles` lists of non-empty strings; `kids_language` non-empty string; `save_root` starting and ending with `/` | exit 2 before any request (`rules.json: imports.<key>: <reason>`), as today |
| queue record | `id` int, `downloadId` str, `status` str, `trackedDownloadState` str; Sonarr `seriesId` and `episodeId` int; Radarr `movieId` int; `statusMessages` list of objects with a `messages` list of str (missing: empty) | a record without the ids is skipped; a malformed `statusMessages` makes the download `unknown` (`leave`) |
| torrent | the stale pass's checks plus `completion_on` int and `content_path` str; `completion_on <= 0` or in the future is valid but not past the grace | protected `invalid`, as today |
| scan | list; each item an object with `path` str, `rejections` list of objects with `reason` str and `type` str, Sonarr `series.id` int and `episodes[].id` int, Radarr `movie.id` int, `languages` list of objects with `name` str | not a list: owner unreadable for this download (`unknown`, ERROR); a malformed item is not importable |
| `episode`, `movie`, `series` | object(s) with `id` int and `hasFile` bool; `seriesType` str; `qualityProfileId` int | `unknown` (`leave`), ERROR |
| `history` | object with `records` list; `eventType` str | `unknown` (`leave`), ERROR |
| `command` | object with `id` int, then `status` str, one of `queued`, `started`, `completed`, `failed`, `aborted`, `cancelled`, `orphaned` | anything else is a final status other than `completed`: ERROR, not counted |
| `config/mediamanagement` | object with `copyUsingHardlinks` bool | no imports for that owner, ERROR |
| `qualityprofile` | list of objects with `id` int, `name` str | no imports for that owner, ERROR |

Every call keeps the cleanup's 30-second timeout and no retry in a run.

## Error handling

| Operation | Failure | Recoverable | Result | Logged |
|---|---|---|---|---|
| `imports` rules | invalid | no | exit 2, no request | ERROR |
| queue read | HTTP error, timeout, bad JSON | yes | that owner skipped by both passes, others proceed, `left_age` not pushed, exit 1 | ERROR `<owner>: <reason>` |
| owner check | a setting off, a profile name missing | yes | no actions (or no imports) for that owner, decisions still logged, exit 1 | ERROR naming the setting or profile |
| scan, history, episode, series, movie | HTTP error, bad JSON | yes | that download `unknown` (`leave`), exit 1 | ERROR with download id and owner |
| scan | empty list, no `no files` or `archive` message | yes | `unknown` (`leave`); the next run scans again | WARNING `empty scan <downloadId> <owner>` |
| import command | not 2xx; final status other than `completed` | yes | not counted; reconsidered next run | ERROR `import <status> <downloadId> <owner>` |
| import command | `completed`, a target still without a file on re-read | yes | that target not counted; the next run sees it as a target again | ERROR `import completed without file <downloadId> <owner>`, exit 1 |
| import command | `queued` or `started` at 30 s | yes | `import queued`, next run sees the outcome | INFO |
| queue removal | not 2xx | yes | not counted; reconsidered next run | ERROR with download id and owner |
| torrent gone after a `clear` (`removeFromClient=false`) | the app removed it | no (cannot be undone) | exit 1 | ERROR `torrent <hash> removed by <owner>` |
| public torrent left after the app's call | still listed | yes | deleted with files if under `save_root`, else kept | INFO, or ERROR |
| budget | 200 s reached | yes | remaining downloads `deferred` to the next run, exit 0 | INFO |
| push or event | not 2xx | yes | exit 1, previous values stay | WARNING, as today |

Exit 1 marks the Job Failed (`KubeJobFailed` is INFO); a pass that keeps
failing stops `qbittorrent_cleanup_last_success_timestamp_seconds` and
raises `QBittorrentCleanupStale` (review) after 1 h 30. One download whose
scan or import keeps failing does that on its own; the alert's
description and runbook say so (task 1), and tagging the torrent takes it
out of the pass.

## Invariants

| Invariant | Enforced by | Why there |
|---|---|---|
| An import never lands on the wrong item | `importable()`: ids from a `downloadId`-only scan, the grab's series or movie id, episodes inside the targets, path inside the torrent; unit tests per check | the grab and the app's own mapping are the two sources of truth; the script only intersects them |
| An import never replaces a library file | targets are items without a file, re-read right before the import | an upgrade deletes the old file for good |
| No library file is deleted | no request to file, rename, delete or edit endpoints (a fake-server test lists every path); torrent deletes only under `save_root`; imports are hardlinks (`copyUsingHardlinks` checked) | deleting torrent data then leaves the library's link |
| A private torrent keeps seeding | `decide()` turns every reject of a keep-seeding torrent into `leave`; `clear` uses `removeFromClient=false`, checked after the call; the private-seed job force-starts them | three independent layers; a person judges the tracker's rule |
| A rejection leads to a new search | the owner's redownload settings, checked before any action | the app owns its search |
| Kids profiles get French, pins keep their edition | `kids_profiles`, `edition_profiles` rules; missing names stop imports | the profiles are recyclarr's; this pass only reads them |
| Nothing acts before the dry run | `imports.actions` false in the first pull request; tests assert no write with it false | the switch is in git |

## Edge cases

- The app imports the download itself during the grace or between the
  scan and the import: the queue record is gone, or the re-read shows
  `hasFile`; nothing is done.
- A season pack with some episodes not in the release: the present ones
  are imported, the next run rejects the release as `incomplete`, and the
  app searches the missing episodes.
- The same release grabbed again after a `reject`: the blocklist holds
  its title and, when the indexer gives one, its hash; a re-grab through
  another indexer without a hash costs one more round.
- An episode that a person imports by hand meanwhile: the next run sees
  no targets and clears or rejects the queue entry by history.
- A blocked download whose torrent a person deleted: the app drops the
  record itself; it is skipped (not in qBittorrent).
- qBittorrent `completion_on <= 0` (`-1` while incomplete) or in the
  future (clock not yet set after a node start): not past the grace,
  skipped this run.
- Sonarr or Radarr just restarted and does not track the download yet:
  the scan is empty, the download is `unknown` (`leave`) with a WARNING,
  and the next run scans again; nothing is rejected.
- A private release with a dangerous file: `leave` (`keep-seeding`),
  logged `WARNING keep-seeding <downloadId> <owner>: would reject
  (dangerous)`; nothing executes files on the share, and a person removes
  and blocklists it once the tracker's rule allows.
- A torrent tagged by a person to keep it: skipped and not counted, so it
  does not raise the review alert.
- A `leave` item that stays: counted every run; the alert fires after 24
  hours; tagging or a manual fix clears it.
- The multi-episode download of 2026-12-08 (all episodes have files, one
  imported from it): `clear`, it keeps seeding. The executable download:
  `reject`, data deleted (public), another release searched.

## Testing

Unit (no network): `decide()` and `importable()` as table tests from the
recorded field shapes, the message cut and patterns against the recorded
messages (with synthetic names, among them names holding `Locked` and
`Archive File`), the path check against a sibling folder, `completion_on`
`-1`, the keep-seeding conversion, `load_rules()` for each invalid
`imports` field, the metric text.

Integration (fake servers on 127.0.0.1, as the cleanup's tests): the
script from the ConfigMap against fake qBittorrent, Sonarr, Radarr and
LazyLibrarian that record method, path and query; assertions on the scan
URL and the history URL (the upper-case download id; the fake Sonarr
answers `[]` and no records to a lower-case one), the `ManualImport` body
per app (no `releaseType` for Radarr), a command `completed` while the
episode keeps `hasFile` false, each removal's query, no request for a
keep-seeding reject, no write with actions off or `DRY_RUN=1`, the
forbidden paths never called, the caps, owner errors, the torrent check
after a `clear`.

Rules: promtool cases and the Alertmanager route test.

Live: the dry run after task 1 (task 2) and the proof after task 3.

## Rollout and rollback

1. Task 1 merges with actions off. The pass only reads. Rollback: revert.
2. Task 2: the CronJob's own runs are the dry run. Over at least 6 runs
   (an hour), the logs give one `would` line per blocked download; each is
   checked by hand against the decision table, titles in local notes. On
   2026-12-08 the expected lines are one `reject` (`dangerous`) and one
   `clear` (`already-imported`) in Sonarr. A wrong decision is fixed in
   task 1's code by a new pull request before task 3.
3. Task 3 turns actions on. Rollback: a pull request setting `actions`
   false, or a revert. Imports are not undone (they filled empty items; a
   wrong one is removed by a person in the app, which deletes only that
   hardlink). Rejections are not undone; a blocklist entry can be removed
   in the app.

## Seen on the way

- 17 complete book torrents have only `Failed` rows in LazyLibrarian and
  still seed; LazyLibrarian's `del_failed` did not delete them. They hold
  no download slot. A seeding-cleanup issue, not this spec.
- Sonarr's and Radarr's `removeCompletedDownloads` is on but never acts
  without a seeding limit; imported torrents seed until removed by hand.
  Documented behaviour, unchanged.

## Review responses

The spec review of 2026-12-08 (14 findings), all addressed:

| # | Finding | Response |
|---|---|---|
| 1 | download-id case | every *arr call uses the queue's `downloadId` as returned; qBittorrent joined case-insensitively; `tracked()` keeps the original; history read and rule 3a's `eventType` spelled out; fake-server test |
| 2 | empty scan read as no media | 7a needs a message or a non-empty scan; an empty scan is `unknown` with a WARNING |
| 3 | `completed` command is no proof | targets re-read after `completed`; other final statuses are ERRORs; fake-server test |
| 4 | keep-seeding rejects | rejects become `leave` (`keep-seeding`); only `clear` acts on such torrents; table, edge case, metric labels, runbook |
| 5 | patterns match release names | messages cut at `grabbed release:` and `/data/`, anchored patterns, tests with `Locked` and `Archive File` |
| 6 | owner checks disagree | one requirement (4.5) matching the owner-checks table; 3.6 now states the import verification |
| 7 | deliberate `not-upgrade` grab | dropped; the fake-server tests cover `not-upgrade`, the live proof waits for a real blocked download |
| 8 | `completion_on` `-1` | `<= 0` or in the future is not past the grace |
| 9 | `ambiguous` scope | the whole download is left, nothing imported |
| 10 | path containment | `normpath` and `c + "/"`; same for `save_root` |
| 11 | Radarr import body | per-app fields, only what the scan returned |
| 12 | budget wording, cap names | "handles no further blocked download after 200 s from process start"; caps logged as `imports.max_*` |
| 13 | `QBittorrentCleanupStale` | its description and runbook name import-pass errors (task 1) |
| 14 | Req 1.4 wording | "at least one row in status `Snatched`" |
