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
`MULTi` means Original and French on the two French trackers only
(World-torrent, C411). Plex gets an `Anime` library with TheTVDB episode
ordering, so its seasons match Sonarr's file names, shared like
`TV Shows`, and a French-metadata twin on #2316's pattern once a title
carries the French account's filter label. Bazarr keeps its `en-fr`
profile, which anime series get by the existing rule. Series are added in
batches of at most 250 episodes or 300 GB and searched season by season,
each season started only when a read-only gate script says the queue, the
indexers and the disk allow it.

Manga needs no new application. A manga pack (one series, one language) is
found with Prowlarr Interactive Search and added to qBittorrent with a tag
`manga-en` or `manga-fr`. A small CronJob, `manga-ingest`, copies each
finished CBZ or EPUB volume into Calibre-Web Automated's ingest folder with
its series, volume and language written into the file (the CBZ's
ComicBookInfo comment, the EPUB's OPF), which Calibre reads on import.
Calibre-Web keeps CBZ as CBZ and reads it in the browser, and keeps no
second copy of imports on its config volume; the nightly backup leaves the
manga files out, like the video library.

Nine tasks, one pull request each except the live ones
([tasks.md](tasks.md)).

## State on 2026-12-08 (read-only checks)

- Share `/data` (NAS pool `homelab`, `df -k`, decimal TB throughout):
  27.68 TB, 13.03 TB used, 14.64 TB free. The 85 % line is at 23.53 TB:
  10.50 TB of headroom, less what is still downloading. `media/tv-shows`
  5.8 TB, `media/movies` 4.5 TB, `torrents` 1.9 TB, `books` 33 GB.
- Sonarr 4.0.20.3014: 125 series, all `standard`; one root folder,
  `/data/media/tv-shows` (id 2); profiles `HD-Original` (7) and
  `HD-Kids-FR` (8). Naming: the anime episode format is already
  `{Series TitleYear} - S{season:00}E{episode:00} - {absolute:000} -
  {Episode CleanTitle} [...]`, the series folder
  `{Series TitleYear} {tvdb-{TvdbId}}`. Download client
  `qBittorrent - tv-shows`, category `tv-shows`. Sonarr's indexers are
  Prowlarr's copies, named `<Name> (Prowlarr)` with the Prowlarr id in
  `baseUrl` (`/<id>/`); every one has Multi Languages empty and
  `animeStandardFormatSearch` true (set by Prowlarr's sync); all but
  Internet Archive, The Pirate Bay and Torrent9 (anime categories `[]`)
  have anime category 5070. The French anime custom
  formats (`FR Anime Tier 01` to `03`, `FR Anime FanSub`, `VOSTFR`,
  `MULTi`, `Language: Original + French`) already exist in Sonarr, synced
  with `HD-Kids-FR`'s groups.
- Sonarr quality sizes (TRaSH `series`): `Bluray-1080p` minimum 50.4 MB a
  minute, `Bluray-720p` 17.1, `HDTV-1080p` 15, `HDTV-720p` 10, WEB 1080p
  15. A 24-minute anime Blu-ray encode under 1.2 GB is rejected today.
  Sonarr's `QualityParser` gives a release with a resolution and no
  source (`[Group] Title - 01 (1080p)`, the usual anime fansub name)
  `HDTV-1080p` or `HDTV-720p`, so a 300 MB HEVC episode (12.5 MB a
  minute) is rejected too. TRaSH's `anime` sizes are 5 for every quality.
  Sonarr's `LanguageParser` reads bracketed tags such as `[ENG][SPA]` in a
  title as audio languages.
- Sonarr's language logic (source, `AggregateLanguages.cs`): a release
  with no parsed language takes the series' original language; a `MULTi`
  release takes the indexer's Multi Languages. The multi pattern
  (`Parser.MultiRegex`, `[-_. \[](multi|multilang|multilanguage)[-_. \]]`)
  also matches the English tags `[Multi-Sub]`, `(Multi-Subs)` and
  `[Multi Audio]`, common on Nyaa. `VOSTFR` is not parsed as French
  (`LanguageParser.cs` matches `\bFR\b`), so it counts as Japanese.
- Prowlarr 3.1.0.5799: BT.etree, Internet Archive, Knaben, LimeTorrents,
  The Pirate Bay, World-torrent (public, `Standard`, tag `books`); C411
  (private, `Manual only`); EBookBay, IPTorrents, Torrent9, TorrentDownload
  disabled. Public anime definitions available: `nyaasi`,
  `animetosho-xyz`, `tokyotosho`, `anidex`, `nekobt`, `shanaproject`,
  `SubsPlease`, `anisource`. No public French anime tracker is defined;
  the French ones (`yggreborn-api`, `draupnirr`, `tr4ker` and others) are
  private or semi-private. The `nyaasi` definition waits 2 seconds between
  requests, sends the configured category `c` on every request (Prowlarr
  filters the results by the request's categories afterwards), and maps
  Anime to TV/Anime (5070) and Movies/Other, Live Action to TV (5000) and
  Literature to Books (7000). Prowlarr's Sonarr sync
  keeps the indexer fields it does not manage (`Sonarr.cs`, "Retain user
  fields not-affiliated with Prowlarr"), Multi Languages included.
- Plex 1.43.7: `Movies` (1), `TV Shows` (2, en-US, ordering
  `tmdbAiring`), `Music` (3), `Home Videos` (4), and the French-metadata
  `Films (FR)` (5) and `Séries (FR)` (6) of #2316 (closed). Four shares,
  none with all libraries; every share has `TV Shows`; one has the label
  filter on films, series and music (the French account). The Plex Series
  agent offers the orderings `tmdbAiring` and `aired` (TheTVDB). The
  label mirror of #2316 is CronJob `plex-label-sync`
  (`apps/theater/plex-label-sync.yaml`, hourly at :17), with its pairs in
  `rules.json`; a pair whose source library has no labelled item fails the
  run.
- qBittorrent 5.3.1: categories `audiobooks`, `ebooks`, `movies`,
  `movies-editions`, `music`, `private`, `tv-shows`; about 1,530 torrents;
  `max_active_downloads` 10, the rest queued.
- Bazarr 1.6.2: the providers `animetosho` and `animetosho_xyz` need an
  AniDB episode id, which Bazarr's AniDB refiner fetches only with an AniDB
  HTTP API client (`anidb.api_client`, 200 requests a day). None of the
  enabled providers covers anime.
- LazyLibrarian (`6329e8c3-ls418`): comics need a ComicVine API key; the
  comic tab is off.
- Calibre-Web Automated v4.0.8: 173 books, all EPUB (132 English, 35
  French). `auto_convert` on, target EPUB, `auto_convert_ignored_formats`
  empty (a comma-separated list in `cwa.db`); CBZ is a supported ingest
  format, imported with a plain `calibredb add` when it is an ignored
  format. `auto_backup_imports` is 1: `ingest_processor.py` copies every
  imported file to `/config/processed_books/imported`, which holds 1.1 GB
  on the 10 Gi `calibre-web-config` volume (8.8 GB free).
  `auto_ingest_automerge` is `new_record`. Calibre 9.1 reads comic metadata
  only from the ComicBookInfo JSON in a CBZ's ZIP comment, not
  `ComicInfo.xml`: `parse_comic_comment` takes the top-level key starting
  with `ComicBookInfo`, authors from `credits[]` with role Writer, Artist,
  Cartoonist or Creator (reversing `Last, First`), the series index from
  `volume`, else `issue`. For an EPUB it reads `calibre:series`,
  `calibre:series_index` and `dc:language` from the OPF.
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
Sonarr 4; the four minimums that reject anime encodes (two Blu-ray, two
HDTV for source-less releases) are lowered (below).

### The `Anime` profile

| Choice | Value | Reason |
| --- | --- | --- |
| Base | TRaSH `[Anime] Remux-1080p` (`20e0fc959f1f1704bed501f23bdae76f`) | Brings the anime release group tiers, `Anime Raws`, `Anime LQ Groups`, `Dubs Only`, the version and streaming formats |
| Score set | `french-anime-multi` | TRaSH's French anime scoring: `VOSTFR` 0 instead of the anime -10000, the French anime and French scene tiers (1100 to 1650), `Language: Not Original` -10000 |
| `Language: Original + French` | 2000 (TRaSH 500) | A MULTi release must beat any single-audio release; the highest tier is 1650 |
| Qualities | one group `Anime`: `Bluray-1080p`, `WEBDL-1080p`, `WEBRip-1080p`, `HDTV-1080p`, `Bluray-720p`, `WEBDL-720p`, `WEBRip-720p`, `HDTV-720p`, `Bluray-576p`, `Bluray-480p`, `WEBDL-480p`, `WEBRip-480p`, `DVD`, `SDTV` | Sonarr ranks quality before score; in one group the score decides, so a MULTi DVD rip beats a Japanese-only Blu-ray. Older series exist only on DVD. No Remux and no 2160p, as in the other profiles |
| Resolution | `1080p` +20, `720p` +10 (TRaSH custom formats) | Breaks ties within a tier among releases with the same audio, and stays below the minimum score on its own |
| Minimum score | 100 (TRaSH) | An unknown group scores 0. Nyaa carries many hardsubbed releases in other languages from unknown groups, which Sonarr would count as Japanese. The largest scores an unknown group can collect without a tier are a streaming tag (75, the default `streaming-services-general` group, which the score set leaves at its default), the resolution (20) and a version tag (`v4`, 4): 99, still below 100 |
| Upgrades | until score 2000, quality `Anime`, minimum upgrade step 100 (TRaSH 1) | A fallback file is replaced once a MULTi release appears, then upgrades stop. A version, streaming or resolution difference alone (at most 75 + 4 + 10 = 89 points) no longer triggers an upgrade; a better group tier (100 or more) still does. Each upgrade leaves the old torrent seeding, so it costs its size again on disk |

The alternatives: TRaSH `[French MULTi.VO]` as published has the right
language rules but no anime tiers and ranks 1080p above any MULTi; TRaSH
anime as published rejects `VOSTFR` and ignores French audio. Choosing MULTi
over resolution is the operator's "preferred", applied literally; the
review can turn it the other way by splitting the quality group.

A known limitation stays: `Language: Not Original` (-10000) also hits an
English release that lists its subtitle languages in brackets
(`[Multiple Subtitle][ENG][SPA][ITA]`, the style of several English
groups), because Sonarr reads those tags as audio languages. The score
stays, since it is what rejects French and English dubs; those releases
are reachable only through the Interactive Search rule of
[Size, disk and batches](#size-disk-and-batches).

Recyclarr, added to the `sonarr` block of `apps/theater/recyclarr.yaml`:

```yaml
quality_definition:
  type: series
  # Anime encodes are smaller than live-action ones: TRaSH anime sizes.
  # HDTV covers fansub releases with a resolution and no source.
  qualities:
    - name: Bluray-1080p
      min: 5
    - name: Bluray-720p
      min: 5
    - name: HDTV-1080p
      min: 5
    - name: HDTV-720p
      min: 5
quality_profiles:
  # (HD-Original and HD-Kids-FR unchanged)
  - trash_id: 20e0fc959f1f1704bed501f23bdae76f  # [Anime] Remux-1080p
    name: Anime
    score_set: french-anime-multi
    min_format_score: 100
    min_upgrade_format_score: 100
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
        score: 20
  - trash_ids:
      - c99279ee27a154c2f20d1d505cc99e25  # 720p
    assign_scores_to:
      - name: Anime
        score: 10
```

The x264 and surround blocks stay assigned to the two existing profiles
only: anime is mostly stereo. The `x265 (HD)` block also covers `Anime`
at -1900 (operator, 2026-12-09): HEVC is a fallback, because it streamed
badly to the household's players, though TRaSH's anime scoring leaves it at
0 and many anime releases are HEVC. A MULTi HEVC release still reaches the
minimum (2000 - 1900), the best one (1849) stays an upgrade step below a
tierless H.264 MULTi release, and a Japanese-only HEVC release stays below
the minimum. Custom formats new to Sonarr (the anime
tiers, the resolutions) score 0 in `HD-Original` and `HD-Kids-FR` through
`reset_unmatched_scores`.

The lowered Blu-ray minimums also apply to `HD-Kids-FR`, the only other
profile with Blu-ray qualities: it may now take smaller Blu-ray encodes,
which for its animated titles are normal, and its x265 block stays.
`HD-Original` is WEB only. Neither profile allows `HDTV-1080p` or
`HDTV-720p` (TRaSH JSON), so the HDTV minimums change nothing for them.

`min_upgrade_format_score` is in Recyclarr 9's quality profile schema;
whether Recyclarr applies it, `qualities` and `until_quality` on a
guide-backed profile on Sonarr 4 is confirmed by the read-back of AC 2,
and a mismatch fails task 1's check.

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
| `cat-id` | `0_0`, all | The definition sends this category on every request and Prowlarr filters the results by the request's categories; a narrower value would hide Literature from manga searches |
| `sonarr_compatibility`, `strip_s01` | off | Sonarr searches anime by absolute number; added season numbers would mislead it |
| Query and grab limits | 3000 and 500 a day | A guard on top of the definition's 2-second delay. Sonarr's anime season search sends one season query per scene title, then two queries per episode and scene title (absolute number and `SxxEyy`, because `animeStandardFormatSearch` is on): a 250-episode run with 2 scene titles is about 1000 queries. RSS is about 192 a day (Sonarr and Radarr) |

Prowlarr syncs `Nyaa.si` to Sonarr and Radarr (full sync, no app tags).
From the definition's capabilities, its Sonarr copy gets categories
`[5000]` and anime categories `[5070]`, so Sonarr's searches for standard
series reach Nyaa too, and Radarr gets it through Movies/Other. That
costs RSS and search queries, counted by the gate's `nyaa-limit` rule
from Prowlarr's statistics; it finds anime films in Radarr, and nothing in
Radarr changes.

Indexers live in Prowlarr's database, not in git (as today): the indexer
is added through Prowlarr's API, and `scripts/check-indexers.sh` gets
`nyaa.si` in `EXPECTED`.

### Multi Languages on the Sonarr indexers

A French release tagged `MULTi` carries the original audio and French.
Sonarr counts it as such only when the indexer's Multi Languages say so;
today they are empty, so a plain `MULTi` release counts as Japanese only
and `Language: Original + French` never matches. They are set to
Original (-2) and French (2) on the Sonarr copies of the two French
trackers, `World-torrent (Prowlarr)` and `C411 (Prowlarr)`, through
Sonarr's API, which is TRaSH's intent for the setting. Prowlarr keeps the
field on its syncs. An indexer deleted and re-added in Prowlarr comes back
without it; `docs/theater.md` gets the read-only check, and the batch gate
waits on it (below).

`Nyaa.si (Prowlarr)` keeps Multi Languages empty. Sonarr's multi pattern
matches English tags such as `[Multi-Sub]` and `[Multi Audio]`, and the
`Language: Original + French` regex (`\b(MULTi)(\b|\d)`) matches them as
well: with the setting on Nyaa, a Japanese-only release would count as
Original and French, score 2000 and stop upgrades on a file with no French
audio. Without it, a French `MULTi` release on Nyaa counts as Japanese and
ranks by its French tier (1100 to 1650); it is replaced when a recognised
`MULTi` release appears on World-torrent (automatic) or is taken from C411
by Interactive Search. A Nyaa title carrying `VF` or `FRENCH` parses as
French only and is rejected by `Language: Not Original`.

The setting also reaches `HD-Kids-FR` and `HD-Original` on the two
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
The selection is a function tested in CI (`tests/test_arr_import_lists.py`,
loading the script from the rendered ConfigMap as `test_recyclarr.py`
does): two root folders in either order, and none with the path. The
script runs as a PostSync hook, so live it runs only on a sync of
`theater`; task 2's own merge triggers one, before the second root folder
exists.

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

Setting the label on a title the owner named (task 6), through Plex's
API, one title at a time:

1. Read the label from the French account's share on plex.tv
   (`filterTelevision`, `label=<label>`). It must equal `label` in
   `plex-label-sync`'s `rules.json`; when it does not, stop and report.
2. Read the item's current labels:
   `GET /library/metadata/<ratingKey>` -> `Label[].tag`.
3. Write the full set, because the indexed write replaces the list:
   `PUT /library/sections/<Anime key>/all?type=2&id=<ratingKey>&label[0].tag.tag=<label>[&label[1].tag.tag=<existing>...]&label.locked=1`.
   Expect `HTTP 200`, then read the item again and compare.
4. One line in the media-changes log per write, with the ratingKey, the
   labels before and after, and the result.

`Anime (FR)` follows #2316's pattern: same folder, fr-FR, TheTVDB
ordering, shared with the French account only, and the pair
`Anime` -> `Anime (FR)` added to `rules.json` of `plex-label-sync`. That
CronJob fails a pair whose source library has no labelled item, so the
pair and the library come only after at least one `Anime` title carries
the label (task 8); if the owner names none, there is no `Anime (FR)`, and
the French account sees no anime. Its effect on the usage exporter's
counts is whatever #2316 does for its libraries.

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
is #2320, blocked. Until then Bazarr's nightly wanted search runs over the
existing providers only, the report lists the English gaps per title, and
the Usage dashboard's subtitle coverage shows them.

### Size, disk and batches

The candidate titles, with all their sequels, are about 2,100 episodes;
without sequels about 850 (counts per title in the local evidence). At
0.5 GB an SD episode and 1.2 to 1.5 GB an HD one, that is 0.6 to 1.9 TB.
Each fallback file later replaced keeps its old torrent seeding. With the
100-point upgrade step, a file is replaced only by a better group tier or
by a MULTi release, and finished series get few new releases, so most
files are replaced once at most: about 3.9 TB if every file were, more in
theory for a file that climbs several tiers. The share has 10.50 TB of
headroom under 85 %: disk does not limit the plan, the queue does.

qBittorrent runs 10 downloads at a time and queues the rest, and a season
search grabs one torrent per episode within minutes. The unit is
therefore the season: the gate runs before every season search, with that
season's numbers, and the next season starts only on `go`. That keeps
`queuedDL` at 20 or less plus one season, so a household grab waits
behind at most one season. A batch, one series or a run of seasons of
one, stays capped at 250 episodes and 300 GB estimated. Per season:

1. Run the gate with the season's episode count, `1` season, the series'
   `titles` and the season's estimate.
2. On `go`, send `SeasonSearch` for the season and wait for the command
   to complete. A season of more than 50 episodes is searched instead with
   `EpisodeSearch` in runs of 50 episode ids, each gated like a season.
3. On `wait`, run the gate again every 30 minutes; after 24 hours of
   `wait`, stop the batch and report the rules that held it.

Shortest series first, so the first batch proves the profile and the
library quickly.

`scripts/anime-batch-gate.sh <episodes> <seasons> <titles> <estimate-GB>`
is the gate. `titles` is the number of scene titles Sonarr searches with:
1 + the length of `alternateTitles` in Sonarr's `GET /series/<id>`. It
reads, through `kubectl exec` with the API keys read inside the pods (as
`check-indexers.sh`): `df -k /data` from the Sonarr pod; qBittorrent's
`torrents/info` (`amount_left` of every incomplete torrent, the `queuedDL`
count); Sonarr's queue with series, `indexer` and `health` (Sonarr 4 has
no `indexerstatus` endpoint; its back-off shows as the health checks
`IndexerStatusCheck` and `IndexerLongTermStatusCheck`, whose message ends
with the indexer names); Prowlarr's `indexer`, `indexerstatus` and `indexerstats` for the last 24
hours. Sonarr indexers are matched to Prowlarr's by the Prowlarr id in
`baseUrl` (`/<id>/`), not by name, since Sonarr's copies are named
`<Name> (Prowlarr)`. A Python module, `scripts/anime_batch_gate.py`, takes
those JSON files and returns the verdict, so the rules are unit-tested:

| Rule | Wait when |
| --- | --- |
| `disk` | used + `amount_left` of all incomplete torrents + estimate reaches 85 % of the share's size |
| `anime-queue` | more than 25 Sonarr queue records of anime series |
| `queued` | more than 20 qBittorrent torrents in `queuedDL` |
| `indexers` | a Sonarr indexer with RSS or automatic search on is named by Sonarr's back-off health checks (all of them when a check names none) or has `disabledTill` in the future in Prowlarr's status |
| `nyaa` | `Nyaa.si` missing in Prowlarr, or disabled there |
| `nyaa-limit` | Nyaa queries in the last 24 hours + `seasons` x `titles` + `episodes` x 2 x `titles` > 3000 |
| `multi-languages` | the Sonarr copy of World-torrent or C411 without Multi Languages `[-2, 2]`, or the Sonarr copy of `Nyaa.si` with any |

Output `go` and exit 0, or `wait: <rule>, <rule>` and exit 1; exit 2 when
an API cannot be read or an argument is out of range. Read-only: only
`GET` requests.

An episode that still has no file 48 hours after its season search, with
nothing in the queue for it, gets one Interactive Search
(`GET /release?episodeId=<id>`). The choice is a rule, not a judgement:

1. Eligible: `seeders` at least 1; Sonarr's `rejections` name nothing but
   the custom format score; and no custom format scored -10000
   except `Language: Not Original` when the title matches the subtitle
   list pattern `(?i)multi(ple)?[ ._-]?sub(s|titles?)?\b` or
   `(?i)\bsubs?\b.*(\[[a-z]{2,3}(-[a-z]{2})?\]){2,}`, and none of the dub
   tokens `(?i)\b(dub|dubbed|vf|vff|french|truefrench)\b`.
2. Subtitles shown: French when `VOSTFR` or a French anime tier format
   (`FR Anime Tier 01` to `03`, `FR Anime FanSub`) matched; English when
   an Anime BD or Web tier format matched, or the title matches the
   subtitle list pattern or `(?i)\b(eng|english)\b`. A release with
   neither is not eligible.
3. Pick the eligible release with the most seeders; on a tie, the one
   whose size is closest to the season's estimate per episode.
4. None eligible: the episode is reported as not available.

The grab goes through Sonarr's release API for that episode
(`POST /release` with its `guid` and `indexerId`), so Sonarr imports it.
The rule is `pick_release` in `scripts/media_pick.py`, tested in
`tests/test_media_pick.py` on fixture release lists; the agent saves the
release list, runs `python3 scripts/media_pick.py release <file>
<estimate-MB>` and grabs the `guid` it prints (or reports `none`).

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

The pack is chosen by a rule, per title and language, from the Prowlarr
search results (`type=search`, categories Books):

1. Eligible: `seeders` at least 1; the title contains the series title
   (case and punctuation ignored); a volume range (`v01-72`, `Vol. 1-27`,
   `T01-T27`, `Tomes 1 à 27`, case-insensitive) or a single volume; and
   language evidence: a word of the language in the ingest job's `TAGS`
   (below) with no word of another language, or, for English only, a
   Nyaa result whose category is `Literature  English-translated` (Nyaa
   `3_1`). Task 7 first checks that Prowlarr returns that category name;
   when it does not, English packs need the language word.
2. Pick the eligible pack with the widest volume range, then the most
   seeders, then the smallest size.
3. None eligible: the title and language are reported as not available.

The rule is `pick_pack` in `scripts/media_pick.py`
(`python3 scripts/media_pick.py pack <file> <en|fr> <series>`), with
tests; the agent runs it on the saved search results and adds what it
prints. Its `TAGS` are the ingest job's, asserted equal by a test.

### The ingest job

CronJob `manga-ingest` in `theater`, at minutes 7 and 37 (clear of
`plex-label-sync` at :17 and the qBittorrent jobs at `*/10` and
`5-59/10`), `concurrencyPolicy:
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
     `dc:language` or the release name's language words (`language`), not
     a readable ZIP or no image in it (`bad-archive`). The language words
     are `TAGS`, copied from `lang-guard.py` in
     `apps/theater/lazylibrarian.yaml` (a test asserts the copy matches)
     with `ja`: `jpn`, `japanese`, `raw` added, so a raw Japanese pack is
     `skipped:language` under either tag. A name with no language word
     passes.
   - CBZ: copy to `/data/books/.manga-ingest/tmp/`, every entry with its
     compression except an older `ComicInfo.xml`, then a new
     `ComicInfo.xml` at the root (`Title`, `Series`, `Number`, `Writer` as
     Calibre names it, `Genre` `EN` or `FR`, `LanguageISO`; Grimmory reads
     a CBZ's metadata only from it, #2795) and the ZIP comment (below),
     `fsync`, then `os.replace` into `/data/books/ingest/` as
     `<title> - <author>.cbz` (`<title>.cbz` without an author), `<title>`
     being `<series>, Vol. <n>` (`<series>, Tome <n>` for `fr`).
   - EPUB: copy to `/data/books/.manga-ingest/tmp/`, rewriting the OPF
     named by `META-INF/container.xml` (`rootfile` `full-path`): remove
     any `calibre:series` and `calibre:series_index` meta and
     `dc:language`, then add `<meta name="calibre:series"
     content="<series>"/>`, `<meta name="calibre:series_index"
     content="<n>"/>` and `<dc:language>en|fr</dc:language>` to
     `<metadata>`. The OPF is parsed with `xml.etree` after registering
     every namespace prefix it declares (`iterparse` `start-ns`), so the
     prefixes survive the rewrite. The new ZIP has `mimetype` first and
     stored, every other entry copied with its compression; then `fsync`
     and `os.replace` into the ingest folder under the same naming.
   - The seeding file is only read, never opened for writing. The rename
     is atomic on the one NFS mount, so Calibre-Web never sees a partial
     file. The file name also carries title and author for Calibre's
     file-name fallback.
   - Writes the file's state, then the next file.
5. Tags the torrent `manga-ingested` once every file is `done` or
   `skipped`.
6. Prints one line: `torrents <n>, copied <n>, skipped <n> (<reason> <n>,
   ...), pending <n>`. Log lines name hashes, file indexes and reasons,
   never titles.

The ZIP comment of a CBZ is exactly this JSON (UTF-8, under the ZIP
comment's 65,535 bytes), with `credits` empty when there is no author and
`title` as above:

```json
{"appID": "manga-ingest", "lastModified": "<UTC ISO 8601>",
 "ComicBookInfo/1.0": {"series": "<series>", "volume": <n>,
  "title": "<series>, Vol. <n>", "language": "en",
  "credits": [{"person": "<writer as given>", "role": "Writer", "primary": true}]}}
```

Calibre's `parse_comic_comment` reads the top-level key starting with
`ComicBookInfo`, the series index from `volume`, and the author from the
`Writer` credit (a `Last, First` writer comes out as `First Last`). The
unit test reads the comment back and applies those rules.

Calibre-Web Automated imports from `books/ingest` and empties it. The copy
costs the volume's size twice (the seeding torrent and the library); for
about 265 volumes per language at 60 to 150 MB, 65 to 160 GB in all.

### Calibre-Web keeps CBZ, no import copies, the backup leaves CBZ out

With `auto_convert` on and no ignored format, Calibre-Web Automated would
convert every CBZ to EPUB: minutes of CPU per volume on the RK3588 within
its 2 GiB limit, and no gain, since Calibre-Web reads CBZ in the browser.
With `auto_backup_imports` on, it would also copy every imported volume
to `/config/processed_books/imported` on the 10 Gi config volume: 65 to
160 GB of manga would fill it (8.8 GB free) and stop Calibre-Web, and the
nightly `/config` backup would send every volume to S3.

The existing init container `default-role` of
`apps/books/calibre-web.yaml`, which already sets `app.db` values on every
start, also runs, when `/config/cwa.db` exists:

```sql
UPDATE cwa_settings SET auto_convert_ignored_formats='cbz', auto_backup_imports=0;
```

Both UI settings are then overwritten on each start, as the default role
is. The change restarts Calibre-Web once. EPUB imports from LazyLibrarian
lose their local copy in `processed_books`; they stay covered by the
nightly `/library` backup. The 1.1 GB already there stays until removed by
hand.

`books-config-backup-calibre-web` backs up the whole library to S3 every
night. Manga would add 30 to 80 GB of re-downloadable images there, so
`restic backup /library` gets `--exclude '*.cbz'`, and `restic backup
/config` gets `--exclude /config/processed_books`. Manga EPUB volumes stay
in the backup: Calibre's library paths do not tell them from other books,
and they are few.

Restore (runbook in `docs/books.md`): `metadata.db` comes back with the
manga rows but without their CBZ files, and re-ingesting with
`auto_ingest_automerge` `new_record` would add new records next to them.
So, in order: in Calibre-Web, books table view, filter format CBZ, select
all, delete; then delete `books/.manga-ingest/state/` and remove the
`manga-ingested` tag from the manga torrents, so the job copies the
volumes again while the torrents still seed.

## Components and changes

| Task | Files | Live (after the merge, through the APIs) |
| --- | --- | --- |
| 1 | `apps/theater/recyclarr.yaml`, `tests/test_recyclarr.py`, `docs/theater.md` (profiles, deviations, why) | the next `recyclarr-sync` run, read back |
| 2 | `scripts/check-indexers.sh` (`EXPECTED` += `nyaa.si`), `apps/theater/arr-import-lists.yaml` (root folder by path), `tests/test_arr_import_lists.py`, `docs/theater.md` (Anime: indexer, Multi Languages, layout, Plex) | NAS directory; Prowlarr `POST /api/v1/indexer`; Sonarr `PUT /api/v3/indexer/<id>` (Multi Languages on World-torrent and C411) and `POST /api/v3/rootfolder`; Plex library, prefs and shares |
| 3 | `scripts/anime-batch-gate.sh`, `scripts/anime_batch_gate.py`, `scripts/media_pick.py`, `tests/test_anime_batch_gate.py`, `tests/test_media_pick.py`, `tests/fixtures/anime-batch-gate/`, `docs/theater.md` (batches, the Interactive Search rule) | none |
| 4 | `apps/books/calibre-web.yaml` (init container: `cwa.db` settings), `apps/books/backup.yaml` (`*.cbz` and `processed_books` excluded), `docs/books.md` (restore order), `docs/backups.md` | Calibre-Web restarts on the sync |
| 5 | `apps/theater/manga-ingest.yaml`, `apps/theater/kustomization.yaml`, `infrastructure/network-policies/10-theater.yaml` (job egress, qBittorrent ingress), `ci/active-cronjobs.txt`, `tests/alertmanager/routes.txt` (`KubeJobFailed` `null`), `tests/test_manga_ingest.py`, `docs/books.md`; `task render`. From `origin/main`, which has #2321's edits to the same three files | the first run creates `books/.manga-ingest/` |
| 6 | none | series added and searched batch by batch |
| 7 | none | manga packs grabbed and ingested |
| 8 | `rules.json` in `apps/theater/plex-label-sync.yaml` (pair `Anime` -> `Anime (FR)`), `tests/test_plex_label_sync.py`, `docs/theater.md`; `task render` | Plex `Anime (FR)` and its share, only once an `Anime` title is labelled |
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
| Batch gate | an API unreadable, an argument out of range | yes | exit 2, no verdict; the season waits | stderr |
| Batch gate | `wait` for 24 hours | yes | the batch stops; the report names the rules | local report |
| Pick rule (`media_pick.py`) | no eligible release or pack | yes | prints `none`; reported as not available | local report |
| Plex label write | HTTP error, or the read-back differs | yes | write the before set back, stop | media-changes log |
| Plex label lookup | the share's label differs from `rules.json` | no, misconfiguration | stop before any write | local report |
| Series add | Sonarr validation error (already added, TVDB id unknown) | yes | that series skipped; the batch continues | media-changes log |
| Season search | command fails or a Nyaa limit is hit | yes | Prowlarr skips Nyaa until the limit resets; the next season waits (`nyaa-limit`, `indexers`) | Sonarr command history |
| Ingest: qBittorrent login or list | unreachable, HTTP error | yes | exit 1; nothing written; `KubeJobFailed` review | `ERROR qbittorrent ...` |
| Ingest: state or temp directory | missing | yes | created | none |
| Ingest: ingest folder | missing | no | exit 1 before any copy | `ERROR ingest folder` |
| Ingest: a file | metadata or language check fails, bad archive, EPUB without a readable OPF | yes | recorded `skipped:<reason>`, next file | one line, hash and index |
| Ingest: copy, comment, OPF rewrite or rename | `OSError` (NFS, disk full) | yes | temp file removed, state unchanged, exit 1; the next run retries the file | `ERROR write <hash> <index>` |
| Ingest: tag torrent | HTTP error | yes | state files say done; the next run tags it | `WARNING tag <hash>` |
| Calibre-Web init | `cwa.db` missing (first start) | yes | the settings are skipped; the next start sets them | init log |
| Calibre-Web init | `UPDATE` fails (table or column renamed by an upgrade) | no | the init container fails, the pod does not start, the sync degrades (auto-rollback) | init log |

No step of this spec pages: the Jobs fail into `KubeJobFailed`, routed to
`null` for review, like `qbittorrent-cleanup`.

## Input validation

| Input | Rule | On failure |
| --- | --- | --- |
| Gate arguments | all required: `<episodes>` integer 1-250, `<seasons>` integer 1-50, `<titles>` integer 1-20, `<estimate-GB>` number 1-300 | exit 2, usage |
| Saved release or search list (`media_pick.py`) | JSON list from Sonarr `GET /release` or Prowlarr `GET /search`; entries without `guid`, `seeders` or `size` dropped | exit 2 when not a list |
| Plex label | non-empty, at most 100 characters, equal to `rules.json` `label` | stop |
| Language tag | exactly one of `manga-en`, `manga-fr` | torrent skipped, logged |
| `manga-author:` tag | optional; 1-100 characters after the colon, no `/` | ignored |
| Volume number | 1-999 from `ComicInfo.xml` or the file-name patterns | `skipped:no-volume` |
| Series | non-empty after stripping brackets and parentheses, at most 150 characters | `skipped:no-series` |
| `ComicInfo.xml` | parsed with `xml.etree` without entity expansion; read only when under 1 MB | ignored, file-name rules apply |
| CBZ | opens as ZIP, at least one `.jpg`, `.jpeg`, `.png` or `.webp` entry | `skipped:bad-archive` |
| EPUB `dc:language` | empty or the tag's language (`en`, `eng`, `fr`, `fre`, `fra`, with region) | `skipped:language` |
| EPUB OPF | `META-INF/container.xml` names it, under 1 MB, no `<!DOCTYPE` | `skipped:bad-archive` |
| Output name | the title and author with `/`, `\`, `:` and control characters replaced, at most 200 bytes; ` (2)` appended when the name exists | n/a |

## Invariants and their owners

| Invariant | Owner | Why there |
| --- | --- | --- |
| MULTi beats single audio; no release without Japanese audio | Recyclarr config (git), re-applied nightly | Sonarr's UI changes are overwritten by the next sync |
| `MULTi` means Original and French, on the French trackers only | Sonarr indexer field, kept by Prowlarr; the gate checks it | Prowlarr has no such setting to sync |
| Only public indexers are automatic | Prowlarr; `scripts/check-indexers.sh` | Existing policy |
| Disk under 85 %, queue not swamped | the batch gate, before every season | The only point where a search is started |
| Releases and packs chosen by rule | `scripts/media_pick.py` | Deterministic and tested; the agent only runs it |
| A seeding file is never modified | the ingest job (copies every volume, writes only the copy) | It is the only writer of manga files |
| A volume is imported once | the ingest job's state file | Calibre-Web's duplicate detection would keep a second copy as a new record |
| CBZ stays CBZ; no import copies on `/config` | the Calibre-Web init container | `cwa.db` has no file in git |
| No title in git or logs | the spec's rules, the job's log format | Public repository and log store |

## Testing

- Unit, in CI: `tests/test_recyclarr.py` (the profile's invariants of
  acceptance criterion 1, from the rendered ConfigMap);
  `tests/test_anime_batch_gate.py` (each rule on fixture JSON, exit codes);
  `tests/test_media_pick.py` (the Interactive Search and pack rules on
  fixture lists); `tests/test_arr_import_lists.py` (root folder by path);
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
  Blu-ray and HDTV minimums return to TRaSH `series` on the next sync.
- Task 2: revert the PR; delete `Nyaa.si` in Prowlarr (it leaves Sonarr and
  Radarr on the next sync), empty Multi Languages on World-torrent and
  C411, remove the root folder when no series uses it, remove `Anime`
  from each share (before snapshot), delete the library. The NAS directory
  can stay empty.
- Task 3: revert; the gate is read-only.
- Task 4: revert; `auto_convert_ignored_formats` stays `cbz` and
  `auto_backup_imports` 0 until set back in the CWA settings page; the
  backup takes CBZ and `processed_books` again.
- Task 5: revert; the CronJob goes, the state directory stays. Volumes
  already in Calibre-Web stay.
- Task 6: per series, `DELETE /series/<id>?deleteFiles=false` keeps the
  files; removing files is a separate decision under the media rules.
- Task 8: revert the pair, then remove the share and `Anime (FR)`.

## Evidence

Read-only checks of 2026-12-08, the per-title episode and size estimate,
and the before and after snapshots of every live step go in the run's
local task directory; titles appear only there.

## Review responses

The spec review of PR #2323 (21 findings), each addressed:

| # | Finding | Response |
| --- | --- | --- |
| 1 | Resolution bonuses reach the minimum score | `1080p` 20, `720p` 10; the 99-point ceiling stated; AC 1 and AC 2 test it |
| 2 | Multi Languages on Nyaa marks English releases as French | Multi Languages on World-torrent and C411 only, Nyaa empty; the effect on Nyaa's French releases written down; 2.2, gate rule, AC 3, AC 5, Rollback |
| 3 | CWA copies every import to the 10 Gi config volume | `auto_backup_imports=0` with `auto_convert_ignored_formats='cbz'` in the init container; `--exclude /config/processed_books`; AC 9 |
| 4 | Nyaa query budget undercounted | Limit 3000 a day; gate takes seasons and titles; formula in `nyaa-limit`; new `indexers` rule; validation table |
| 5 | Source-less releases parse as HDTV and are rejected | `HDTV-1080p` and `HDTV-720p` at 5; 1.5, AC 1 |
| 6 | `Not Original` rejects English subtitle-list titles | Score kept; the Interactive Search rule admits them by pattern; limitation stated; AC 2 |
| 7 | AI judgement in Interactive Search and pack choice | Option (a): `pick_release` and `pick_pack` in `scripts/media_pick.py`, tested |
| 8 | EPUB volumes miss series and volume | EPUB copied with its OPF rewritten; 7.4, AC 8 |
| 9 | ComicBookInfo envelope unspecified | Exact JSON written; AC 8 reads it back with Calibre's rules |
| 10 | Queue fills ahead of household grabs | The season is the unit, gated each time; seasons over 50 episodes in runs of 50 |
| 11 | Label write unspecified | Four-step procedure with read-back and logging; label checked against `rules.json` |
| 12 | #2312 body lists the titles | Body edited; task 9 checks it |
| 13 | Restore duplicates books | Restore order: delete CBZ books first, then the state and tags |
| 14 | Nyaa details wrong | `cat-id` `0_0`, category behaviour, `[5000]` on the Sonarr copy, Radarr, RSS 192 |
| 15 | Indexer names and 5070 claim | `<Name> (Prowlarr)`, match by Prowlarr id; state corrected |
| 16 | Worst-case disk ignores repeated upgrades | `min_upgrade_format_score` 100; worst case rewritten |
| 17 | Mixed disk units | Decimal TB from `df -k` |
| 18 | 5.3 contradicts Bazarr's nightly search | Reworded |
| 19 | Clash with #2321 | Minutes 7 and 37; #2321 is merged, task 5 starts from `origin/main` |
| 20 | Next `arr-import-lists` run may be late | Unit test in CI, plus the PostSync run of task 2's own sync |
| 21 | Language words undefined | `TAGS` copied with a test, `ja` added, unknown language passes |

Further changes found while fixing: #2316 is done, so `Anime (FR)` no
longer waits for it, but `plex-label-sync` fails a pair whose source has
no labelled item; the pair and the library therefore come only after a
title is labelled (task 8, 4.3). The gate's `titles` range is 1-20
instead of the suggested 1-10, so a series with many scene titles is not
locked out; 20 titles on a 50-episode season is 2020 queries, inside the
limit. A failing `cwa.db` update now fails the init container, so a
Calibre-Web upgrade that renames the settings cannot silently turn the
import copies back on.
