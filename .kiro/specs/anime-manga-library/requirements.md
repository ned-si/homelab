---
kind: change
status: active
created: 2026-12-08
issue: 2312
---

# Requirements: anime-manga-library

## Introduction

The theater stack has no anime setup. Sonarr has 125 series, all of type
`standard`, one root folder (`/data/media/tv-shows`) and two quality
profiles (`HD-Original`, `HD-Kids-FR`); Prowlarr has no anime indexer; Plex
has no anime library. The books stack (LazyLibrarian, Calibre-Web
Automated) holds 173 ebooks, all EPUB, and no comics.

Operator request, 2026-12-08:

- Anime series in Plex. Audio: the original (Japanese) and French.
  Subtitles: English and French. Releases with both Japanese and French
  audio are preferred; when none exists, a sensible fallback.
- Six requested series. The exact titles, and which sequels belong to
  each, are being confirmed with the operator; this spec designs the setup
  for the candidate titles, and no series is added before the confirmed
  list arrives. Titles stay in local files, never in git.
- The same titles as manga ebooks, in French and in English, in
  Calibre-Web. No audiobooks.

Every technical default (the profile and its scores, the indexers, the
library layout, the manga tool, the batch size) is decided in the design
with its reason. Owner decisions are listed in [Decisions](#decisions).

## Glossary

- **Anime series**: a Sonarr series of type `anime` under the root folder
  `/data/media/anime`, with the quality profile `Anime`.
- **MULTi release**: a release with Japanese and French audio. Sonarr
  recognises it through the custom format `Language: Original + French`
  (title tag `MULTi`, languages Original and French).
- **Fallback release**: a release with Japanese audio only and embedded
  subtitles: French (`VOSTFR`) or English (fansub or streaming groups).
- **Batch**: the series or seasons added and searched together, at most 250
  episodes and 300 GB estimated.
- **Batch gate**: the read-only script `scripts/anime-batch-gate.sh`, which
  says whether the next batch may start.
- **Manga pack**: one torrent with volumes of one series in one language.
- **Ingest job**: the new CronJob `manga-ingest` in `theater`, which
  copies finished manga volumes into Calibre-Web's ingest folder.
- **French account**: the Plex account with a label filter and a
  French interface, which gets the French-metadata libraries of #2316.

## Requirement 1: Anime quality profile as code

**User story:** As the operator, I want anime releases picked for
Japanese and French audio first, so that the household can watch in either
language without me choosing releases by hand.

1. THE Recyclarr config (`apps/theater/recyclarr.yaml`) SHALL define the
   Sonarr profile `Anime` from the TRaSH profile `[Anime] Remux-1080p`
   with the TRaSH score set `french-anime-multi`, the TRaSH French anime
   custom formats, one quality group from SDTV to 1080p without Remux and
   2160p, a minimum custom format score of 100 and upgrades until a score
   of 2000.
2. A MULTi release SHALL outrank every release without French audio,
   whatever its resolution or release group: `Language: Original + French`
   scores 2000, above the highest release group tier (1650), and all
   allowed qualities are one group, so the score decides.
3. A release without Japanese audio (an English or French dub only) SHALL
   be rejected (`Language: Not Original` and `Dubs Only` at
   -10000).
4. A fallback release SHALL qualify when it scores at least 100 (a TRaSH
   release group tier or French anime group). Below that it is left to
   Interactive Search (Requirement 6.6).
5. Sonarr's quality sizes SHALL admit anime Blu-ray encodes: `Bluray-1080p`
   and `Bluray-720p` at a minimum of 5 MB per minute (the TRaSH anime
   value); every other size stays the TRaSH `series` value.
6. THE scores of `HD-Original` and `HD-Kids-FR` SHALL not change; custom
   formats new to Sonarr score 0 in them.

## Requirement 2: Anime indexers

**User story:** As the operator, I want anime found on the trackers that
carry it, without breaking any tracker's rules.

1. Prowlarr SHALL have the public indexer `Nyaa.si`: app profile
   `Standard`, no `books` tag, filter "No remakes", at most 1000 queries
   and 500 grabs a day. `scripts/check-indexers.sh` SHALL expect it.
2. THE Sonarr copies of `Nyaa.si`, `World-torrent` and `C411` SHALL have
   Multi Languages set to Original and French, so a `MULTi` release counts
   as Japanese and French audio.
3. C411 SHALL stay on `Manual only`; no private or semi-private indexer is
   added. `scripts/check-indexers.sh` SHALL exit 0.

## Requirement 3: Library layout and naming

1. An anime series SHALL be added with series type `anime`, root folder
   `/data/media/anime`, profile `Anime`, season folders, every season but
   specials monitored, and no search on add.
2. Episode files SHALL be named with Sonarr's existing anime format:
   season and episode, then the absolute number on three digits
   (`... - S01E01 - 001 - ...`).
3. THE Plex Watchlist import list SHALL keep adding to
   `/data/media/tv-shows`, chosen by path, when a second root folder
   exists.

## Requirement 4: Plex

1. Plex SHALL have the library `Anime` (type show, agent Plex Series,
   TheTVDB episode ordering, language en-US) on `/media/anime`.
2. `Anime` SHALL be shared with every account that has `TV Shows` today;
   no share loses a library and no label filter changes. An anime title is
   visible to the French account only when it carries that account's
   filter label.
3. Once #2316 is merged, Plex SHALL have `Anime (FR)` (language fr-FR,
   otherwise as `Anime`) shared with the French account only, and the
   label mirror of #2316 SHALL include the pair `Anime` -> `Anime (FR)`.
4. A new anime episode SHALL appear in Plex within a minute of its import,
   through Sonarr's existing `Plex` connection.

## Requirement 5: Subtitles

1. Anime series SHALL get the Bazarr language profile `en-fr` (English
   and French, full), through the existing rule in `bazarr.yaml`.
2. Embedded text subtitles SHALL count as present (existing setting).
3. Bazarr's AnimeTosho provider SHALL be enabled only once the owner has
   given an AniDB API client (#2320); until then, missing anime subtitles
   are reported, not searched for elsewhere.

## Requirement 6: Disk and batches

1. Before each batch, THE batch gate SHALL check that the share stays
   under 85 % used, counting what is still downloading and the batch's
   estimate.
2. A batch SHALL hold at most 250 episodes and 300 GB estimated. THE next
   batch SHALL start only when the gate says `go`: at most 25 Sonarr queue
   records for anime series, at most 20 qBittorrent downloads queued
   (`queuedDL`), `Nyaa.si` neither disabled nor at its limit in Prowlarr,
   the Multi Languages of 2.2 in place, and the disk check above.
3. A batch SHALL be searched season by season (Sonarr `SeasonSearch`),
   never with the search on add.
4. qBittorrent's managed preferences (40 MiB/s down, 10 MiB/s up, 200
   connections, the queue) and the stale-download cleanup SHALL not
   change.
5. No series SHALL be added before the orchestrator has passed on the
   owner's confirmed list.
6. An episode with no release that qualifies automatically after its
   season search SHALL get one Interactive Search; a release is taken there
   only when it has Japanese audio and English or French subtitles and is
   not from a group TRaSH rejects. Otherwise it is reported as not
   available.

## Requirement 7: Manga ebooks

1. Manga volumes SHALL be in Calibre-Web as CBZ (or EPUB when the release
   is EPUB), one book per volume and language, with series, volume number,
   language and, when known, the author.
2. No new application SHALL be added: acquisition is Prowlarr Interactive
   Search into qBittorrent, and the ingest job moves finished volumes into
   Calibre-Web's ingest folder.
3. A manga pack SHALL carry the qBittorrent tag `manga-en` or `manga-fr`,
   and the category `manga` (public trackers) or `private` (C411).
4. THE ingest job SHALL copy each CBZ volume of a finished tagged torrent
   into `books/ingest` with the metadata of 7.1 in the CBZ's ComicBookInfo
   comment, and hardlink each EPUB volume, never changing the seeding
   file, never exposing a partial file to Calibre-Web, and never
   ingesting a file twice.
5. THE ingest job SHALL skip, and log, a file whose language (release
   name, ComicInfo or EPUB `dc:language`) differs from the tag, a file
   without a volume number, and a file that is not a valid archive.
6. Calibre-Web Automated SHALL keep CBZ files as they are (no conversion
   to EPUB).
7. THE nightly backup of the Calibre library SHALL leave out `*.cbz`
   files: manga is re-downloadable media, like the video library.

## Requirement 8: Documentation, privacy and change windows

1. `docs/theater.md` SHALL describe the `Anime` profile, the anime
   indexer, the layout, the Plex libraries, the batches and the gate, each
   with a read-only check and a "Why it is like this" entry;
   `docs/books.md` the manga path, the ingest job and the CBZ backup rule.
2. No title SHALL appear in a commit, pull request, issue, doc, metric or
   job log; logs name hashes and counts.
3. THE download tooling SHALL stay off the public dashboard, the website
   and the tech radar.
4. Merges SHALL go through `scripts/pr-merge.sh` after green CI, on
   weekdays 08:00-21:00Z; the Calibre-Web restart on a weekday in the
   daytime.
5. THE `media-home` area spec SHALL describe anime and manga once the
   last task lands.

## Non-functional requirements

- Deterministic: scores, sizes, the gate and the ingest rules are plain
  values and rules with tests; no AI picks a release.
- No new image: the ingest job runs the pinned `python` Alpine image of
  `arr-import-lists` and `qbittorrent-cleanup` (arm64), standard library
  only.
- Hardening as `qbittorrent-cleanup`: non-root (uid 1000), read-only root
  filesystem, no capabilities, no service account token, memory limit
  128 Mi; egress only to the qBittorrent API and the NFS share.
- No user switch in `kubectl exec` (run conventions): files on the share
  are written by the apps, the ingest job, or once as root on the NAS.
- Polite load: Prowlarr's 2-second delay between Nyaa requests plus the
  daily limits of 2.1; the ingest job handles at most 20 files a run.

## Acceptance criteria

1. `tests/test_recyclarr.py` passes with checks that the `Anime` profile
   uses the score set `french-anime-multi`, has no Remux or 2160p quality,
   stops upgrades at the score of `Language: Original + French`, and that
   this score is above 1650; and that the quality size overrides touch only
   `Bluray-1080p` and `Bluray-720p`. [1.1, 1.2, 1.5]
2. After task 1, the Sonarr API shows the profile `Anime` with those
   values, `HD-Original` and `HD-Kids-FR` with the same non-zero scores as
   before (evidence file), and `Bluray-1080p` at a minimum of 5. An
   Interactive Search on one episode of a candidate series ranks a MULTi
   release first, a known-group fallback release qualifying, and rejects a
   French-dub-only release. [1]
3. After task 2, `scripts/check-indexers.sh` exits 0 with a line `ok
   Nyaa.si public ... profile=Standard (auto)` without `books`; Sonarr's
   `GET /indexer` shows Multi Languages `[-2, 2]` for `Nyaa.si`,
   `World-torrent` and `C411`; `GET /rootfolder` lists
   `/data/media/anime`; the next `arr-import-lists` run logs
   `/data/media/tv-shows`. [2, 3.3]
4. After task 2, Plex lists `Anime` with agent `tv.plex.agents.series`,
   `showOrdering` `aired`, language `en-US`, location `/media/anime`; every
   share that had `TV Shows` lists `Anime` as shared, with its other
   sections and filters unchanged (before and after in the evidence file).
   [4.1, 4.2]
5. `tests/test_anime_batch_gate.py` passes with cases for: all clear
   (`go`); disk at 85 % with the batch estimate (`wait: disk`); 26 anime
   queue records; 21 `queuedDL`; Nyaa disabled; Nyaa queries of the last
   24 hours plus the batch above 1000; `World-torrent` without Multi
   Languages; arguments out of range (exit 2); an API that fails (exit 2).
   [6.1, 6.2]
6. After each batch is added: the gate's `go` output and the batch's
   episode count and estimate are in the local report; the share stays under
   85 %; `scripts/check-indexers.sh` exits 0; the `qbittorrent-cleanup` and
   `qbittorrent-private-seed` runs exit 0. [6]
7. A new episode of an anime series is in Plex `Anime` within a minute of
   its import, with a file name that carries the absolute number. [3.2, 4.4]
8. `tests/test_manga_ingest.py` passes with cases for: a CBZ with
   ComicInfo (series, volume, writer); a CBZ without it (file name `v01`,
   `Tome 01`, `T01`); an EPUB (hardlinked, `dc:language` checked); a
   language mismatch (skipped); no volume number (skipped); a bad archive
   (skipped); a second run (nothing copied again); an incomplete torrent
   (untouched); the 20-file cap; a write error (run fails, no partial
   file in the ingest folder); qBittorrent unreachable (exit 1). The
   ZIP comment it writes parses as ComicBookInfo 1.0 JSON with the keys
   Calibre reads (`series`, `volume`, `title`, `language`, `credits`).
   [7.4, 7.5]
9. After task 4, `auto_convert_ignored_formats` is `cbz` in `cwa.db`
   after the Calibre-Web restart, and the next `books-config-backup-calibre-web`
   run exits 0 with `--exclude '*.cbz'`. [7.6, 7.7]
10. After task 7, Calibre-Web shows at least the first volume of each
    confirmed title in French and in English where a release exists, as
    CBZ or EPUB, with series, volume and language set; the books
    `ingest` folder is empty again. [7.1]
11. CI `ci` is green on every pull request: render, kubeconform, Kyverno,
    repo policy (`ci/active-cronjobs.txt`, spec lifecycle), the Python
    tests, promtool and the Alertmanager routes. [all]
12. The local report lists, per confirmed title, the episodes and volumes
    in, coming, and not available, with the subtitle languages present.
    [5.3, 6.6]

## Out of scope

- Jellyfin libraries for anime: the request is Plex only.
- Seerr's anime settings and an anime Plex Watchlist list: household
  requests keep landing in `TV Shows` with `HD-Original`; a later issue if
  wanted.
- Anime films in Radarr: `Nyaa.si` syncs to Radarr too (Prowlarr full
  sync), but no Radarr profile or folder changes.
- A second Sonarr for anime: Bazarr connects to one Sonarr only.
- Comic and manga managers (LazyLibrarian comics, Kapowarr, Mylar3,
  Suwayomi) and a separate reader (Komga): see the design.
- Ongoing manga (new volumes later): the candidate titles are finished
  series.
- Fixing the French metadata of the existing libraries: #2316.
- Private or semi-private trackers beyond C411, and AniDB for anything
  but #2320.

## Decisions

Technical defaults, decided in the design with their reasons (the
operator can overrule any of them in the spec review): one Sonarr; profile
`Anime` from TRaSH `[Anime] Remux-1080p` with the French anime score set;
MULTi first at any resolution (`Language: Original + French` 2000, one
quality group); upgrades stop once a MULTi file is in (2000); Blu-ray size
minimums lowered to 5 MB/min; one new indexer, `Nyaa.si`, without the
`books` tag; Multi Languages Original + French on the French and anime
indexers; Plex `Anime` with TheTVDB ordering and en-US, plus `Anime (FR)`
after #2316; Bazarr profile `en-fr` unchanged; batches of 250 episodes or
300 GB behind a scripted gate; manga as CBZ through a small ingest
CronJob, no new application; CBZ left out of the backup.

Open with the owner, through the orchestrator:

- The confirmed series list and sequels (before tasks 6 and 7).
- Which anime titles the French account sees (its filter label); default:
  none until the owner names them (asked with the series list).
- An AniDB API client for anime subtitles from AnimeTosho (#2320,
  blocked); without it, English subtitles are missing on most MULTi
  releases.
