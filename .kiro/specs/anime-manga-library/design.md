# Design: anime-manga-library

## Overview

Anime goes into the existing Sonarr as a second kind of series: type
`anime`, its own root folder `/data/media/anime` and its own quality
profile `Anime`, defined in the Recyclarr config like the two profiles
there today. The profile is the TRaSH anime profile scored with the TRaSH
French anime score set, so a release with Japanese and French audio
(`MULTi`) wins over any single-audio release, and a Japanese release with
English or French subtitles from a known group is the fallback. One public
anime indexer, `Nyaa.si`, is added to Prowlarr; Sonarr is told that
`MULTi` means Original and French on the indexers that carry French
releases. Plex gets an `Anime` library with TheTVDB episode ordering, so
its seasons match Sonarr's file names, shared like `TV Shows`, and later a
French-metadata twin like the ones of #2316. Bazarr keeps its `en-fr`
profile, which anime series get by the existing rule. Series are added in
batches of at most 250 episodes or 300 GB, each started only when a
read-only gate script says the queue and the disk allow it.

Manga needs no new application. A manga pack (one series, one language) is
found with Prowlarr Interactive Search and added to qBittorrent with a tag
`manga-en` or `manga-fr`. A small CronJob, `manga-ingest`, copies each
finished CBZ volume into Calibre-Web Automated's ingest folder with its
series, volume and language written in the CBZ's ComicBookInfo comment,
which Calibre reads on import. Calibre-Web keeps CBZ as CBZ and reads it in
the browser; the nightly backup leaves CBZ files out, like the video
library.

Nine tasks, one pull request each except the live ones
([tasks.md](tasks.md)).

## State on 2026-12-08 (read-only checks)

- Share `/data` (NAS pool `homelab`): 27.0 TB, 12.6 TB used (47 %),
  14.4 TB free. The 85 % line is at 23.0 TB: 10.4 TB of headroom, less
  about 150 GB still downloading. `media/tv-shows` 5.8 TB, `media/movies`
  4.5 TB, `torrents` 1.9 TB, `books` 33 GB.
- Sonarr 4.0.20.3014: 125 series, all `standard`; one root folder,
  `/data/media/tv-shows` (id 2); profiles `HD-Original` (7) and
  `HD-Kids-FR` (8). Naming: the anime episode format is already
  `{Series TitleYear} - S{season:00}E{episode:00} - {absolute:000} -
  {Episode CleanTitle} [...]`, the series folder
  `{Series TitleYear} {tvdb-{TvdbId}}`. Download client
  `qBittorrent - tv-shows`, category `tv-shows`. Every Sonarr indexer has
  Multi Languages empty and anime category 5070. The French anime custom
  formats (`FR Anime Tier 01` to `03`, `FR Anime FanSub`, `VOSTFR`,
  `MULTi`, `Language: Original + French`) already exist in Sonarr, synced
  with `HD-Kids-FR`'s groups.
- Sonarr quality sizes (TRaSH `series`): `Bluray-1080p` minimum 50.4 MB a
  minute, `Bluray-720p` 17.1, WEB 1080p 15. A 24-minute anime Blu-ray
  encode under 1.2 GB is rejected today. TRaSH's `anime` sizes are 5 for
  every quality.
- Sonarr's language logic (source, `AggregateLanguages.cs`): a release
  with no parsed language takes the series' original language; a `MULTi`
  release takes the indexer's Multi Languages. `VOSTFR` is not parsed as
  French (`LanguageParser.cs` matches `\bFR\b`), so it counts as Japanese.
- Prowlarr 3.1.0.5799: BT.etree, Internet Archive, Knaben, LimeTorrents,
  The Pirate Bay, World-torrent (public, `Standard`, tag `books`); C411
  (private, `Manual only`); EBookBay, IPTorrents, Torrent9, TorrentDownload
  disabled. Public anime definitions available: `nyaasi`,
  `animetosho-xyz`, `tokyotosho`, `anidex`, `nekobt`, `shanaproject`,
  `SubsPlease`, `anisource`. No public French anime tracker is defined;
  the French ones (`yggreborn-api`, `draupnirr`, `tr4ker` and others) are
  private or semi-private. The `nyaasi` definition waits 2 seconds between
  requests and maps Literature to Books (7000). Prowlarr's Sonarr sync
  keeps the indexer fields it does not manage (`Sonarr.cs`, "Retain user
  fields not-affiliated with Prowlarr"), Multi Languages included.
- Plex 1.43.7: `Movies` (1), `TV Shows` (2, en-US, ordering
  `tmdbAiring`), `Music` (3), `Home Videos` (4), and the French-metadata
  `Films (FR)` (5) and `Séries (FR)` (6) of the #2316 run. Four shares,
  none with all libraries; every share has `TV Shows`; one has the label
  filter on films, series and music (the French account). The Plex Series agent offers
  the orderings `tmdbAiring` and `aired` (TheTVDB).
- qBittorrent 5.3.1: categories `audiobooks`, `ebooks`, `movies`,
  `movies-editions`, `music`, `private`, `tv-shows`; about 1,530 torrents.
- Bazarr 1.6.2: the providers `animetosho` and `animetosho_xyz` need an
  AniDB episode id, which Bazarr's AniDB refiner fetches only with an AniDB
  HTTP API client (`anidb.api_client`, 200 requests a day). None of the
  enabled providers covers anime.
- LazyLibrarian (`6329e8c3-ls418`): comics need a ComicVine API key; the
  comic tab is off.
- Calibre-Web Automated v4.0.8: 173 books, all EPUB (132 English, 35
  French). `auto_convert` on, target EPUB, `auto_convert_ignored_formats`
  empty (a comma-separated list in `cwa.db`); CBZ is a supported ingest
  format. Calibre reads comic metadata from the ComicBookInfo JSON in a
  CBZ's ZIP comment (series, volume, title, language, credits); it does not
  read `ComicInfo.xml`.
- Tetragon pages on a setuid or setgid to 0, and the run conventions forbid
  any user switch in `kubectl exec` (2026-12-02/03). Writing on the share,
  which squashes root, therefore needs a process that already runs as uid
  1000.

## Decisions

### One Sonarr, anime as a series type

A second Sonarr instance for anime is the other common setup. It would
need its own database, volume, Prowlarr application and network rules, and
Bazarr connects to one Sonarr only, so anime would lose subtitles. One
Sonarr with series type `anime` gets absolute-number search and naming,
and its own profile and root folder separate it from the rest. The
quality-size conflict between anime and live action is one table in
Sonarr 4; the two minimums that matter are lowered (below).

### The `Anime` profile

| Choice | Value | Reason |
| --- | --- | --- |
| Base | TRaSH `[Anime] Remux-1080p` (`20e0fc959f1f1704bed501f23bdae76f`) | Brings the anime release group tiers, `Anime Raws`, `Anime LQ Groups`, `Dubs Only`, the version and streaming formats |
| Score set | `french-anime-multi` | TRaSH's French anime scoring: `VOSTFR` 0 instead of the anime -10000, the French anime and French scene tiers (1100 to 1650), `Language: Not Original` -10000 |
| `Language: Original + French` | 2000 (TRaSH 500) | A MULTi release must beat any single-audio release; the highest tier is 1650 |
| Qualities | one group `Anime`: `Bluray-1080p`, `WEBDL-1080p`, `WEBRip-1080p`, `HDTV-1080p`, `Bluray-720p`, `WEBDL-720p`, `WEBRip-720p`, `HDTV-720p`, `Bluray-576p`, `Bluray-480p`, `WEBDL-480p`, `WEBRip-480p`, `DVD`, `SDTV` | Sonarr ranks quality before score; in one group the score decides, so a MULTi DVD rip beats a Japanese-only Blu-ray. Older series exist only on DVD. No Remux and no 2160p, as in the other profiles |
| Resolution | `1080p` +200, `720p` +100 (TRaSH custom formats) | Among releases with the same audio, resolution still counts, by more than one tier step (50) |
| Minimum score | 100 (TRaSH) | An unknown group scores 0. Nyaa carries many hardsubbed releases in other languages from unknown groups, which Sonarr would count as Japanese |
| Upgrades | until score 2000, quality `Anime` | A fallback file is replaced once a MULTi release appears, then upgrades stop. Each upgrade leaves the old torrent seeding, so it costs its size again on disk |

The alternatives: TRaSH `[French MULTi.VO]` as published has the right
language rules but no anime tiers and ranks 1080p above any MULTi; TRaSH
anime as published rejects `VOSTFR` and ignores French audio. Choosing MULTi
over resolution is the operator's "preferred", applied literally; the
review can turn it the other way by splitting the quality group.

Recyclarr, added to the `sonarr` block of `apps/theater/recyclarr.yaml`:

```yaml
quality_definition:
  type: series
  # Anime Blu-ray encodes are smaller than live-action ones: TRaSH anime sizes.
  qualities:
    - name: Bluray-1080p
      min: 5
    - name: Bluray-720p
      min: 5
quality_profiles:
  # (HD-Original and HD-Kids-FR unchanged)
  - trash_id: 20e0fc959f1f1704bed501f23bdae76f  # [Anime] Remux-1080p
    name: Anime
    score_set: french-anime-multi
    min_format_score: 100
    upgrade:
      allowed: true
      until_quality: Anime
      until_score: 2000
    qualities:
      - name: Anime
        qualities: [Bluray-1080p, WEBDL-1080p, WEBRip-1080p, HDTV-1080p,
                    Bluray-720p, WEBDL-720p, WEBRip-720p, HDTV-720p, Bluray-576p,
                    Bluray-480p, WEBDL-480p, WEBRip-480p, DVD, SDTV]
    reset_unmatched_scores:
      enabled: true
custom_formats:
  # (the three existing blocks unchanged)
  - trash_ids:  # scores from the score set
      - ae575f95ab639ba5d15f663bf019e3e8  # Language: Not Original
      - 07a32f77690263bb9fda1842db7e273f  # VOSTFR
      - 7ba05c6e0e14e793538174c679126996  # MULTi
      - db13a377f7afb29975ea39470434d2ef  # FR Anime Tier 01
      - 4e6134a384dbc0ef166234cc0e45d26d  # FR Anime Tier 02
      - db34d4357937fbfe89b63ba095f22155  # FR Anime Tier 03
      - 44b6c964dad997577d793fd004a39224  # FR Anime FanSub
      - 2f3422339d185eb227a324644a2fbfca  # FR Scene Groups
      - d844321db5e126d2e7e46152f0706532  # FR HD Bluray Tier 01
      - ddb8eaa9c85a549c50034d280539d54d  # FR WEB Tier 01
      - a4c51febd4d8b2a0db10a3c974f21d92  # FR WEB Tier 02
      - dbfc0a4b5cb4cbd693311c4482ae9683  # FR WEB Tier 03
    assign_scores_to:
      - name: Anime
  - trash_ids:
      - 10e77b96ae4770a7de645a91a53ce29a  # Language: Original + French
    assign_scores_to:
      - name: Anime
        score: 2000
  - trash_ids:
      - 290078c8b266272a5cc8e251b5e2eb0b  # 1080p
    assign_scores_to:
      - name: Anime
        score: 200
  - trash_ids:
      - c99279ee27a154c2f20d1d505cc99e25  # 720p
    assign_scores_to:
      - name: Anime
        score: 100
```

The x264, x265 and surround blocks stay assigned to the two existing
profiles only: anime is mostly 10-bit HEVC and stereo, and TRaSH's anime
scoring does not penalise either. Custom formats new to Sonarr (the anime
tiers, the resolutions) score 0 in `HD-Original` and `HD-Kids-FR` through
`reset_unmatched_scores`.

The lowered Blu-ray minimums also apply to `HD-Kids-FR`, the only other
profile with Blu-ray qualities: it may now take smaller Blu-ray encodes,
which for its animated titles are normal, and its x265 block stays.
`HD-Original` is WEB only.

### Indexers

`Nyaa.si` is the one indexer added. French fansub groups (the TRaSH
French anime tiers) and English groups both publish there, so it carries
MULTi, VOSTFR and English-subtitled releases. Anime Tosho mostly mirrors
Nyaa, AniDex and Tokyo Toshokan, and adding it would double every query
for few extra releases; Tokyo Toshokan, AniDex, nekoBT, Shana Project and
SubsPlease carry fewer French releases than Nyaa. A public French anime
tracker is not in Prowlarr's definitions; World-torrent (public, already
there) has French MULTi anime, and C411 stays Interactive Search only, as
the policy requires for a private tracker without a freeleech filter.

| Setting | Value | Reason |
| --- | --- | --- |
| App profile | `Standard` | Public: RSS and automatic search |
| Tags | none | Not `books`: LazyLibrarian would search it for every wanted ebook; manga goes through Interactive Search |
| `filter-id` | 1, No remakes | Remakes are re-uploads and re-encodes of other groups' releases |
| `cat-id` | 0, all | Prowlarr passes the category of each request; Sonarr asks for anime (5070) |
| `sonarr_compatibility`, `strip_s01` | off | Sonarr searches anime by absolute number; added season numbers would mislead it |
| Query and grab limits | 1000 and 500 a day | A guard on top of the definition's 2-second delay. A 250-episode batch is about 250 episode queries per indexer, RSS about 96 a day |

Prowlarr syncs `Nyaa.si` to Sonarr and Radarr (full sync, no app tags).
Radarr gets it as well; that costs one RSS query every 15 minutes and finds
anime films, and nothing in Radarr changes.

Indexers live in Prowlarr's database, not in git (as today): the indexer
is added through Prowlarr's API, and `scripts/check-indexers.sh` gets
`nyaa.si` in `EXPECTED`.

### Multi Languages on the Sonarr indexers

A French release tagged `MULTi` carries the original audio and French.
Sonarr counts it as such only when the indexer's Multi Languages say so;
today they are empty, so a plain `MULTi` release counts as Japanese only
and `Language: Original + French` never matches. They are set to
Original (-2) and French (2) on the Sonarr copies of `Nyaa.si`,
`World-torrent` and `C411`, through Sonarr's API. Prowlarr keeps the field
on its syncs. An indexer deleted and re-added in Prowlarr comes back
without it; `docs/theater.md` gets the read-only check, and the batch gate
fails on it (below).

The setting also reaches `HD-Kids-FR` and `HD-Original` on those two
French indexers. `HD-Original` does not score French audio. `HD-Kids-FR`
(TRaSH `MULTi.VF`, `Language: Not French` -10000) today rejects a plain
`MULTi` release as having no French audio; with the setting it accepts it,
as TRaSH's French guide intends.

### Layout and naming

Root folder `/data/media/anime`, which Plex sees as `/media/anime`. The
directory is created once on the NAS, as root, with the owner and mode of
`media/tv-shows` (`1000:0`, checked first with `stat`), because no pod may
switch to uid 1000 in an exec and Sonarr only registers a folder that
exists. Series folders and files are Sonarr's: the existing anime episode
format already gives season, episode and the absolute number on three
digits, and stays as it is.

Series are added through Sonarr's API with `seriesType` `anime`, the
`Anime` profile, `seasonFolder` true, `monitor` `all` with season 0 set
unmonitored afterwards, and `searchForMissingEpisodes` false: searching is
the batch step.

`arr-import-lists.py` picks the Plex Watchlist root folder as
`call(...)[0]`. With a second root folder the order decides, so it is
changed to the folder whose path is `/data/media/tv-shows` for Sonarr (and
`/data/media/movies` for Radarr), failing with a named error when absent.

### Plex libraries and shares

`Anime` is a separate library rather than anime inside `TV Shows`, for two
reasons: anime needs TheTVDB ordering (`aired`) to match Sonarr's season
and episode numbers in the file names, while `TV Shows` uses TMDB
ordering, whose seasons differ for long anime; and the household gets one
place to browse anime. Agent Plex Series, scanner Plex TV Series, language
en-US like `TV Shows`.

Plex library settings are app state, set through Plex's API like the
French libraries of #2316 (`POST /library/sections`, then
`PUT /library/sections/<key>/prefs?showOrdering=aired`), with a read-only
check in `docs/theater.md`. Sharing is on plex.tv
(`/api/servers/<machine id>/shared_servers`): for each share that has
`TV Shows`, read its shared section ids (the plex.tv `id`, not the local
`key`), add `Anime`'s and write the list back, then read it back. The
read and the write are back to back, because the #2316 run also edits
shares; the before and after snapshots go in the evidence file, without
account names. Label filters are per account and
type and already cover every show library, so the French account sees an
anime title only once it carries the filter label; no title gets it until the
owner names them.

Once #2316 is merged, `Anime (FR)` follows its pattern: same folder,
fr-FR, TheTVDB ordering, shared with the French account only, and the pair
`Anime` -> `Anime (FR)` added to that issue's label mirror. Its effect on
the usage exporter's counts is whatever #2316 does for its libraries.

Sonarr's existing `Plex` connection asks Plex to scan the imported folder
(mapping `/data/media/` to `/media/`), which covers `Anime` and its twin.

### Subtitles

The `en-fr` Bazarr profile (English and French, full) is what the
operator asked for, and `settings.py` already gives it to every series
whose quality profile is not `HD-Kids-FR` and whose original language is
not Spanish, anime included. No Bazarr change.

French subtitles come with most fallback and MULTi releases: VOSTFR
releases embed them, MULTi releases usually carry French full and forced
tracks. English subtitles come with English-group releases; most French
MULTi releases have none. No enabled Bazarr provider covers anime, and the
two AnimeTosho providers, which serve the subtitles extracted from Nyaa
releases, need an AniDB API client that only the owner can register: that
is #2320, blocked. Until then the report lists the English gaps per title,
and the Usage dashboard's subtitle coverage shows them.

### Size, disk and batches

The candidate titles, with all their sequels, are about 2,100 episodes;
without sequels about 850 (counts per title in the local evidence). At
0.5 GB an SD episode and 1.2 to 1.5 GB an HD one, that is 0.6 to 1.9 TB.
Each fallback file later upgraded to MULTi keeps its old torrent seeding,
so the worst case is twice that, 3.9 TB. The share has 10.4 TB of
headroom under 85 %: disk does not limit the plan, the queue does.

qBittorrent runs 10 downloads at a time and queues the rest, and Sonarr's
grabs for one long series are hundreds of torrents. A batch is therefore
one series, or a run of seasons of one, of at most 250 episodes and
300 GB estimated, searched season by season (`SeasonSearch` commands, one
season at a time, the next after the previous command completes). Shortest
series first, so the first batch proves the profile and the library
quickly.

`scripts/anime-batch-gate.sh <episodes> <estimate-GB>` decides when the
next batch starts. It reads, through `kubectl exec` with the API keys read
inside the pods (as `check-indexers.sh`): `df -k /data` from the Sonarr
pod; qBittorrent's `torrents/info` (`amount_left` of every incomplete
torrent, the `queuedDL` count); Sonarr's queue with series; Sonarr's
indexers; Prowlarr's `indexerstatus` and `indexerstats` for the last 24
hours. A Python module, `scripts/anime_batch_gate.py`, takes those JSON
files and returns the verdict, so the rules are unit-tested:

| Rule | Wait when |
| --- | --- |
| `disk` | used + `amount_left` of all incomplete torrents + estimate > 85 % of the share |
| `anime-queue` | more than 25 Sonarr queue records of anime series |
| `queued` | more than 20 qBittorrent torrents in `queuedDL` |
| `nyaa` | `Nyaa.si` disabled in Prowlarr (`disabledTill` in the future) or missing |
| `nyaa-limit` | Nyaa queries in the last 24 hours + episodes > 1000 |
| `multi-languages` | a Sonarr copy of `Nyaa.si`, `World-torrent` or `C411` without Multi Languages `[-2, 2]` |

Output `go` and exit 0, or `wait: <rule>, <rule>` and exit 1; exit 2 when
an API cannot be read. Read-only: only `GET` requests.

An episode that still has no file 48 hours after its season search, with
nothing in the queue for it, gets one Interactive Search. A release is
taken there only when its name or page shows Japanese audio and English or
French subtitles and it does not score -10000; otherwise the episode is
reported as not available. The grab goes through Sonarr's release API for
that episode, so Sonarr imports it.

### Manga: the tool

| Option | arm64, maintained | French | Fit here |
| --- | --- | --- | --- |
| LazyLibrarian comics (already running) | yes | ComicVine data only | Needs a ComicVine account; tracks single issues by title and number, so volume packs do not match; files go to a comics folder Calibre-Web does not read |
| Kapowarr | yes (`mrcas/kapowarr`), active | no | ComicVine account; downloads from GetComics, where manga and French editions are rare; a new app with its own database |
| Mylar3 | yes (linuxserver), active | weak | ComicVine account; a new app; Prowlarr can feed it, but packs and French editions fit badly |
| Suwayomi-Server | yes, active | through scanlation sites | Downloads chapters, not volumes; the licensed titles requested are mostly gone from the legal sources; a new app with a browser UI |
| Komga (reader) | yes, active | n/a | A second library app; the operator asked for Calibre-Web |
| A small ingest CronJob | the pinned `python` Alpine image | any release | No new app or account; packs are the natural unit for finished series |

Every candidate title is a finished series, so there is nothing to monitor
for new volumes: the work is finding one pack per title and language and
importing it. The CronJob is the smallest addition that does that while
respecting the share's root squash and the no-user-switch rule.

Acquisition stays a media request: Prowlarr Interactive Search (`Nyaa.si`
Literature and the other public indexers for English digital volumes;
`Nyaa.si`, World-torrent and, interactively, C411 for French), a whole
pack per title and language when one exists, added through qBittorrent's
API with the tag `manga-en` or `manga-fr`, category `manga` (saved under
`torrents/manga`) or `private` for C411. A tagged torrent is protected from
the stale-download cleanup (`tagged`), and `manga` has no owner there.

### The ingest job

CronJob `manga-ingest` in `theater`, at minutes 17 and 47, `concurrencyPolicy:
Forbid`, `activeDeadlineSeconds` 1500, uid and gid 1000, the share mounted
at `/data` inline like LazyLibrarian. ConfigMap `manga-ingest`:
`ingest.py`, standard library only. Each run:

1. Logs in to qBittorrent with the credentials `qbittorrent-cleanup` uses
   (Secret `lazylibrarian`, `QBITTORRENT_USER`, `QBITTORRENT_PASS`) and
   creates the category `manga` (save path `manga`) when it is missing.
2. Lists the torrents tagged `manga-en` and those tagged `manga-fr`. It
   takes those with `progress` 1 and without the tag `manga-ingested`,
   oldest `completion_on` first. A torrent with both language tags is
   skipped and logged.
3. Walks the torrent's `content_path` for `.cbz` and `.epub` files, in
   natural order. Other files are ignored.
4. Reads its state, `/data/books/.manga-ingest/state/<hash>.json`
   (`{"<relative path>": "done" | "skipped:<reason>"}`), and handles each
   pending file until 20 files have been handled in this run:
   - Metadata: from `ComicInfo.xml` in the CBZ when present (`Series`,
     `Volume` or `Number`, `Writer`, `LanguageISO`); otherwise the volume
     from the file name (`v01`, `Vol. 1`, `Volume 1`, `T01`, `Tome 01`,
     case-insensitive) and the series from the text before it, without
     bracketed or parenthesised parts. The author is `Writer`, else the
     torrent tag `manga-author:<name>` when the agent set one, else none.
   - Checks, each a skip with its reason: no volume number (`no-volume`,
     which also covers chapter-only packs), no series (`no-series`), a
     language other than the tag's in `LanguageISO`, the EPUB's
     `dc:language` or the release name's language words (`language`, with
     the word lists of `lang-guard.py`), not a readable ZIP or no image in
     it (`bad-archive`).
   - CBZ: copy to `/data/books/.manga-ingest/tmp/`, write the ZIP comment
     as ComicBookInfo 1.0 JSON (`series`, `volume`, `title` as
     `<series>, Vol. <n>` or `<series>, Tome <n>`, `language` `en` or `fr`,
     `credits` with the writer), `fsync`, then `os.replace` into
     `/data/books/ingest/` as `<title> - <author>.cbz` (`<title>.cbz`
     without an author). The seeding file is never opened for writing;
     the rename is atomic on the one NFS mount, so Calibre-Web never sees
     a partial file. The file name also carries title and author for
     Calibre's file-name fallback.
   - EPUB: hardlinked into `/data/books/ingest/` under the same naming
     (copied when the link fails), unchanged.
   - Writes the file's state, then the next file.
5. Tags the torrent `manga-ingested` once every file is `done` or
   `skipped`.
6. Prints one line: `torrents <n>, copied <n>, linked <n>, skipped <n>
   (<reason> <n>, ...), pending <n>`. Log lines name hashes, file indexes
   and reasons, never titles.

Calibre-Web Automated imports from `books/ingest` and empties it. The copy
costs the volume's size twice (the seeding torrent and the library); for
about 265 volumes per language at 60 to 150 MB, 65 to 160 GB in all.

### Calibre-Web keeps CBZ, the backup leaves it out

With `auto_convert` on and no ignored format, Calibre-Web Automated would
convert every CBZ to EPUB: minutes of CPU per volume on the RK3588 within
its 2 GiB limit, and no gain, since Calibre-Web reads CBZ in the browser.
`auto_convert_ignored_formats` is set to `cbz` by the existing init
container `default-role` of `apps/books/calibre-web.yaml`, which already
sets `app.db` values on every start; the same UI setting is then
overwritten on each start, as the default role is. The change restarts
Calibre-Web once.

`books-config-backup-calibre-web` backs up the whole library to S3 every
night. Manga would add 30 to 80 GB of re-downloadable images there, so
`restic backup /library` gets `--exclude '*.cbz'`. A restore then has the
manga rows in `metadata.db` without their files; the runbook line in
`docs/books.md` says to delete the ingest state of those torrents
(`books/.manga-ingest/state/`) and remove their `manga-ingested` tag, so
the job copies them again while the torrents still seed.

## Components and changes

| Task | Files | Live (after the merge, through the APIs) |
| --- | --- | --- |
| 1 | `apps/theater/recyclarr.yaml`, `tests/test_recyclarr.py`, `docs/theater.md` (profiles, deviations, why) | the next `recyclarr-sync` run, read back |
| 2 | `scripts/check-indexers.sh` (`EXPECTED` += `nyaa.si`), `apps/theater/arr-import-lists.yaml` (root folder by path), `docs/theater.md` (Anime: indexer, Multi Languages, layout, Plex) | NAS directory; Prowlarr `POST /api/v1/indexer`; Sonarr `PUT /api/v3/indexer/<id>` (Multi Languages) and `POST /api/v3/rootfolder`; Plex library, prefs and shares |
| 3 | `scripts/anime-batch-gate.sh`, `scripts/anime_batch_gate.py`, `tests/test_anime_batch_gate.py`, `tests/fixtures/anime-batch-gate/`, `docs/theater.md` (batches) | none |
| 4 | `apps/books/calibre-web.yaml` (init container), `apps/books/backup.yaml`, `docs/books.md`, `docs/backups.md` | Calibre-Web restarts on the sync |
| 5 | `apps/theater/manga-ingest.yaml`, `apps/theater/kustomization.yaml`, `infrastructure/network-policies/10-theater.yaml` (job egress, qBittorrent ingress), `ci/active-cronjobs.txt`, `tests/alertmanager/routes.txt` (`KubeJobFailed` `null`), `tests/test_manga_ingest.py`, `docs/books.md`; `task render` | the first run creates `books/.manga-ingest/` |
| 6 | none | series added and searched batch by batch |
| 7 | none | manga packs grabbed and ingested |
| 8 | the label mirror config of #2316, `docs/theater.md` | Plex `Anime (FR)` and its share |
| 9 | `.kiro/specs/media-home/` (requirements, design, history), the spec header and index | none |

Network: the job's Cilium policy admits egress to `qbittorrent:8080` and
DNS only; qBittorrent's ingress list gets `manga-ingest`. The NFS mount is
the kubelet's, outside the pod's policy. Kyverno: non-root, read-only root
filesystem, no capabilities, resource limits, like `qbittorrent-cleanup`.

## Error handling

| Operation | Failure | Recoverable | Caller gets | Logged |
| --- | --- | --- | --- | --- |
| Recyclarr sync (task 1) | wrong `trash_id`, unknown quality name, score set missing | yes, fix by PR | the Job fails; `KubeJobFailed` review | Recyclarr `[ERR]` |
| Prowlarr add (task 2) | `POST /indexer/test` fails (site down) | yes | stop, retry later; nothing added | media-changes log |
| Sonarr Multi Languages | `PUT` validation error | yes | stop; the field is unchanged | media-changes log |
| Sonarr root folder | folder missing or unreadable | yes | stop; check the NAS directory and its owner | media-changes log |
| Plex library create | HTTP error | yes | stop; no share changes | media-changes log |
| Plex share update | HTTP error, or the read-back shows a lost section or filter | yes | restore that share from the before snapshot, stop | evidence file, before and after |
| Import list root (`arr-import-lists`) | no root folder with the expected path | no, misconfiguration | the PostSync Job fails naming the path, the sync fails (auto-rollback) | Job log |
| Batch gate | an API unreadable | yes | exit 2, no verdict; the batch waits | stderr |
| Series add | Sonarr validation error (already added, TVDB id unknown) | yes | that series skipped; the batch continues | media-changes log |
| Season search | command fails or a Nyaa limit is hit | yes | Prowlarr skips Nyaa until the limit resets; the next batch waits (`nyaa-limit`) | Sonarr command history |
| Ingest: qBittorrent login or list | unreachable, HTTP error | yes | exit 1; nothing written; `KubeJobFailed` review | `ERROR qbittorrent ...` |
| Ingest: state or temp directory | missing | yes | created | none |
| Ingest: ingest folder | missing | no | exit 1 before any copy | `ERROR ingest folder` |
| Ingest: a file | metadata or language check fails, bad archive | yes | recorded `skipped:<reason>`, next file | one line, hash and index |
| Ingest: copy, comment or rename | `OSError` (NFS, disk full) | yes | temp file removed, state unchanged, exit 1; the next run retries the file | `ERROR write <hash> <index>` |
| Ingest: tag torrent | HTTP error | yes | state files say done; the next run tags it | `WARNING tag <hash>` |
| Calibre-Web init | `cwa.db` missing (first start) | yes | the setting is skipped; the next start sets it | init log |

No step of this spec pages: the Jobs fail into `KubeJobFailed`, routed to
`null` for review, like `qbittorrent-cleanup`.

## Input validation

| Input | Rule | On failure |
| --- | --- | --- |
| Gate arguments | `<episodes>` integer 1-250, `<estimate-GB>` number 1-300 | exit 2, usage |
| Language tag | exactly one of `manga-en`, `manga-fr` | torrent skipped, logged |
| `manga-author:` tag | optional; 1-100 characters after the colon, no `/` | ignored |
| Volume number | 1-999 from `ComicInfo.xml` or the file-name patterns | `skipped:no-volume` |
| Series | non-empty after stripping brackets and parentheses, at most 150 characters | `skipped:no-series` |
| `ComicInfo.xml` | parsed with `xml.etree` without entity expansion; read only when under 1 MB | ignored, file-name rules apply |
| CBZ | opens as ZIP, at least one `.jpg`, `.jpeg`, `.png` or `.webp` entry | `skipped:bad-archive` |
| EPUB `dc:language` | empty or the tag's language (`en`, `eng`, `fr`, `fre`, `fra`, with region) | `skipped:language` |
| Output name | the title and author with `/`, `\`, `:` and control characters replaced, at most 200 bytes; ` (2)` appended when the name exists | n/a |

## Invariants and their owners

| Invariant | Owner | Why there |
| --- | --- | --- |
| MULTi beats single audio; no release without Japanese audio | Recyclarr config (git), re-applied nightly | Sonarr's UI changes are overwritten by the next sync |
| `MULTi` means Original and French | Sonarr indexer field, kept by Prowlarr; the gate checks it | Prowlarr has no such setting to sync |
| Only public indexers are automatic | Prowlarr; `scripts/check-indexers.sh` | Existing policy |
| Disk under 85 %, queue not swamped | the batch gate | The only point where a batch is started |
| A seeding file is never modified | the ingest job (copies CBZ, links EPUB unchanged) | It is the only writer of manga files |
| A volume is imported once | the ingest job's state file | Calibre-Web's duplicate detection would keep a second copy as a new record |
| CBZ stays CBZ | the Calibre-Web init container | `cwa.db` has no file in git |
| No title in git or logs | the spec's rules, the job's log format | Public repository and log store |

## Testing

- Unit, in CI: `tests/test_recyclarr.py` (the profile's invariants of
  acceptance criterion 1, from the rendered ConfigMap);
  `tests/test_anime_batch_gate.py` (each rule on fixture JSON, exit codes);
  `tests/test_manga_ingest.py` (a fake qBittorrent on a local HTTP server,
  CBZ and EPUB fixtures built in a temp directory, every case of acceptance
  criterion 8).
- Render and policy, in CI: `task render:check`, kubeconform, Kyverno,
  repo policy, the Alertmanager routes.
- Live, read-only after each merge: the Sonarr profile and scores, the
  check-indexers run, the Plex prefs and shares, one Interactive Search
  that shows the ranking (acceptance criterion 2), the ingest job's log.

The Recyclarr preview (`docs/theater.md`) and a manual `recyclarr-sync`
run create Jobs in the cluster; the implementing run uses them only when
its brief allows cluster writes, otherwise it reads back the 06:00 sync.

## Rollback

- Task 1: revert the PR; Recyclarr leaves the `Anime` profile in Sonarr
  but no longer manages it. Delete it in Sonarr when no series uses it. The
  Blu-ray minimums return to TRaSH `series` on the next sync.
- Task 2: revert the PR; delete `Nyaa.si` in Prowlarr (it leaves Sonarr and
  Radarr on the next sync), empty Multi Languages on the two French
  indexers, remove the root folder when no series uses it, remove `Anime`
  from each share (before snapshot), delete the library. The NAS directory
  can stay empty.
- Task 3: revert; the gate is read-only.
- Task 4: revert; `auto_convert_ignored_formats` stays `cbz` until set back
  in the CWA settings page; the backup takes CBZ again.
- Task 5: revert; the CronJob goes, the state directory stays. Volumes
  already in Calibre-Web stay.
- Task 6: per series, `DELETE /series/<id>?deleteFiles=false` keeps the
  files; removing files is a separate decision under the media rules.
- Task 8: remove the pair from the mirror, the share and `Anime (FR)`.

## Evidence

Read-only checks of 2026-12-08, the per-title episode and size estimate,
and the before and after snapshots of every live step go in the run's
local task directory; titles appear only there.
