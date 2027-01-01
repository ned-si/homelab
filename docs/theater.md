# Theater (media stack)

Namespace `theater`: Plex and Jellyfin serve the library; Sonarr (series),
Radarr (movies) and Lidarr (music) pick releases; Prowlarr manages indexers;
qBittorrent downloads; Bazarr fetches subtitles. Manifests are in
`apps/theater/`.

## Login

The admin UIs are on https://theater.lilalala.com behind a Keycloak login:

| Path | App |
|---|---|
| `/arr/sonarr`, `/arr/radarr`, `/arr/lidarr`, `/arr/prowlarr` | the *arr apps |
| `/arr/bazarr` | Bazarr |
| `/arr/lazylibrarian` | LazyLibrarian |
| `/arr/qbittorrent/` | qBittorrent WebUI (trailing slash required) |

One oauth2-proxy, `theater-sso` (`apps/theater/sso.yaml`), takes every
`/arr/*` path and `/oauth2` from the HTTPRoute `theater` and routes on by
path. Access needs membership of the Keycloak group `admins` or
`TheaterAdmins` (`allowedGroups`); add users to `TheaterAdmins` in the
Keycloak admin console (Groups) to give them the theater UIs only. Members
of both groups need OTP. The client `theater-sso` and the groups are realm code (`platform/keycloak/realm/platform.conf`,
`proxy_clients`, and `clients.conf`); the PostSync Job
`keycloak-realm-settings` creates them and sets the client secret. The
session lasts a year, refreshed from the Keycloak session
([architecture.md](architecture.md#sessions)).

Sonarr, Radarr, Lidarr and Prowlarr run with `AUTH__METHOD=External`,
Bazarr and LazyLibrarian with no authentication, and qBittorrent skips its
WebUI login for the pod network (set every 10 minutes by
`qbittorrent-private-seed`): the proxy is their only login. Their ports
admit only `theater-sso` and the in-cluster API clients
(`infrastructure/network-policies/10-theater.yaml`), and their APIs still
require the API key, so the `/api` routes the proxy lets through stay
protected (none for qBittorrent). When Keycloak is down, forward
the app's port (no login, except qBittorrent: its local admin), for example

```sh
kubectl -n theater port-forward svc/sonarr 8989:8989
```

then open http://localhost:8989/arr/sonarr. Plex (`/`) and Jellyfin
(cinema.lilalala.com) are not behind the proxy: their TV apps cannot complete
an OIDC login. API calls between the apps (Prowlarr, Bazarr, Recyclarr,
LazyLibrarian, exportarr, the import lists, the *arr apps to qBittorrent) use
the in-cluster Services and never pass it.

`/arr/<app>/api/...` of the *arr apps, Bazarr and LazyLibrarian, and the
Sonarr and Radarr calendar feeds (`/arr/<app>/feed/...`) skip the Keycloak
login (`--skip-auth-route`), so mobile clients such as nzb360 or LunaSea work
with the app's API key, which each app still requires. qBittorrent's API is
not skipped: it takes a session login, not a key.

## Quality profiles

Recyclarr (`apps/theater/recyclarr.yaml`, CronJob `recyclarr-sync`, daily 06:00)
syncs TRaSH Guides profiles, custom formats and scores into Sonarr and Radarr.
Each app has two profiles, TRaSH guide profiles used as published and renamed;
Sonarr has a third for anime:

| Profile | Sonarr (TRaSH) | Radarr (TRaSH) | Use |
|---|---|---|---|
| `HD-Original` | WEB-1080p | HD Bluray + WEB | Default: original audio |
| `HD-Kids-FR` | [French MULTi.VF] HD Bluray + WEB (1080p) | [French MULTi.VF] HD Bluray + WEB | Animation and children's titles: French audio required, MULTi preferred |
| `Anime` | [Anime] Remux-1080p, score set `french-anime-multi` | - | Anime series: Japanese audio required, Japanese + French (MULTi) preferred |

`HD-Original` and `HD-Kids-FR` are 1080p without remux, upgrade within 1080p,
and penalise x265 (HD) and AV1 (TRaSH "Golden Rule HD" and "Unwanted Formats"
groups). TRaSH defaults are synced, plus the deviations below. VFF/VFQ ranking
inside French releases stays at the TRaSH default. The Sonarr English profile
is WEB only; TRaSH has no English Bluray + WEB 1080p profile for Sonarr.

`Anime` takes the TRaSH anime release group tiers, `Anime Raws`,
`Anime LQ Groups` and `Dubs Only` from its guide profile, and the French anime
scoring from the score set: `VOSTFR` 0 instead of -10000, the French anime and
French scene tiers (1100 to 1650), `Language: Not Original` -10000. A release
qualifies at a score of 100, which only a group tier or a MULTi tag reaches:

| Release | Score | Result |
|---|---|---|
| Japanese and French audio (`MULTi` on World-torrent or C411) | 2000 and up | Wins at any resolution; upgrades stop |
| Japanese audio from a TRaSH or French anime group, English or French subtitles | 100 to 1650 | Fallback, replaced once a MULTi release appears |
| `MULTi` in HEVC | 100 to 1849 | Fallback, replaced by any H.264 MULTi release (or a Japanese-only one 100 higher) |
| Japanese audio from an unknown group, or Japanese audio in HEVC | below 100 | Not grabbed; Interactive Search only |
| English or French dub only | -10000 | Rejected |

No Remux and no 2160p, as in the other profiles.

### Deviations from TRaSH

Deliberate operator preferences, set in the `custom_formats` blocks of
`apps/theater/recyclarr.yaml`. They use TRaSH custom formats by `trash_id` and
override only the score, in both profiles of both apps:

| Custom format | TRaSH default in these profiles | Score here |
|---|---|---|
| `x264` | 0 | +50 |
| `x265 (HD)` | -10000 | -10000 (pinned) |
| `5.1 Surround`, `6.1 Surround`, `7.1 Surround` | 0 | +100 |

The bonuses are preferences, not blocks: a release without them still
qualifies, and they stay below a release group tier step plus the streaming
service bonus. They also act as upgrades: a 5.1 release of the same tier
replaces a stereo file, from public indexers only (see Indexers).

In Radarr, `HD-Original` and its two edition pins also score
`Language: Not Original` at -10000, the format's TRaSH score. The TRaSH
`HD Bluray + WEB` profile leaves it out (Sonarr's `WEB-1080p` has it), so a
foreign-language Bluray replaced an original-language WEB-DL as a quality
upgrade (#2574). The format reads the release name at grab time: a name with
no language tag counts as the original language. Once imported, the file's
audio languages decide, so a file without the original language scores -10000
and the next original-language release of the same quality replaces it.

The same three profiles score `No-RlsGroup` at -50, where TRaSH has -10000.
Dubbed releases named `<Title> (<Year>) [Bluray 1080p][Esp]` on one public
indexer carry no language tag Radarr reads and no release group, so they
scored 0. Bluray-1080p ranks above WEB 1080p and Radarr compares scores only
within one quality, so they replaced original-language WEB-DLs (#2588). At -50
such a release falls below the minimum of 0. A release without a group still
qualifies with an `x264` (+50) or surround (+100) tag. Over the 30 days to
2026-12-22, -50 would have blocked 18 of the 211 `HD-Original` grabs (10 of
them `[Esp]`), -10000 would have blocked 103. A dubbed release whose name
carries a codec or audio tag still gets through; after import it scores
-10000 and is replaced as above.

In Sonarr, `Anime` scores `x265 (HD)` at -1900: HEVC is a fallback (it
streamed badly to the household's players), though much anime is released in
HEVC. A MULTi HEVC release still reaches the minimum of 100, and the best one
(top tier, 1080p, streaming and version bonuses: 1849) stays an upgrade step
below a tierless H.264 MULTi release (2000), so H.264 replaces it. It keeps
neither bonus (anime is mostly stereo) and deviates from TRaSH
in its own settings:

| Setting | TRaSH | Here |
|---|---|---|
| `x265 (HD)` | 0 | -1900 |
| `Language: Original + French` | 500 | 2000, above the highest tier (1650) |
| Qualities | Groups by source and resolution, Remux in `Bluray 1080p` | One group `Anime`, SDTV to 1080p, no Remux, no 2160p |
| Upgrades | Until `Bluray 1080p`, score 10000, step 1 | Until `Anime`, score 2000, step 100 |
| `1080p`, `720p` | Not in the profile | +20, +10 |
| Sonarr quality sizes `Bluray-1080p`, `Bluray-720p`, `HDTV-1080p`, `HDTV-720p` | `series` minimums 50.4, 17.1, 15, 10 MB a minute | 5, the TRaSH `anime` value |

The size minimums are one table for all Sonarr profiles. `HD-Kids-FR` may now
take smaller Blu-ray encodes; neither other profile allows HDTV.

Check `Anime` after a sync (read-only):

```sh
kubectl -n theater exec deploy/sonarr -c sonarr -- sh -c '
  K=$(grep -o "<ApiKey>[^<]*" /config/config.xml | cut -d">" -f2)
  curl -s -H "X-Api-Key: $K" http://127.0.0.1:8989/arr/sonarr/api/v3/qualityprofile' \
  | jq -r '.[] | select(.name == "Anime")
      | "min \(.minFormatScore) step \(.minUpgradeFormatScore) until \(.cutoffFormatScore)",
        ([.items[] | select(.allowed) | .name] | join(",")),
        (.formatItems[] | select(.score != 0 and (.name | test("^Language|^1080p$|^720p$")))
          | "\(.name) \(.score)")'
```

Expected: `min 100 step 100 until 2000`, `Anime`, then
`Language: Not Original -10000`, `Language: Original + French 2000`,
`1080p 20` and `720p 10` (in Sonarr's order).

Check the scores after a sync (read-only; prints one line per profile and
custom format):

```sh
kubectl -n theater exec deploy/radarr -c radarr -- sh -c '
  K=$(grep -o "<ApiKey>[^<]*" /config/config.xml | cut -d">" -f2)
  curl -s -H "X-Api-Key: $K" http://127.0.0.1:7878/arr/radarr/api/v3/qualityprofile' \
  | jq -r '.[] | .name as $p | .formatItems[]
      | select(.name | test("x26[45]|Surround")) | "\($p) \(.name) \(.score)"'
```

Expected: `HD-Original` and `HD-Kids-FR` show the scores in the table. For
Sonarr use `deploy/sonarr`, container `sonarr`, port `8989`, path
`/arr/sonarr`.

Assign `HD-Kids-FR` per series or movie (Edit, Quality Profile). Nothing
reassigns titles automatically.

Profiles are matched by name: recyclarr's state directory is an `emptyDir`, so
every run adopts the profile whose name matches the config. To rename one,
rename it in Sonarr or Radarr first, then in the config.

Preview a config change against the live apps, without writing anything (from
a branch checkout; needs `yq`):

```sh
F=apps/theater/recyclarr.yaml
yq 'select(.kind == "ConfigMap") | .metadata.name = "recyclarr-config-preview"' "$F" \
  | kubectl -n theater apply -f -
kubectl -n theater create job recyclarr-preview --from=cronjob/recyclarr-sync \
  --dry-run=client -o yaml \
  | yq '.spec.template.spec.containers[0].args = ["recyclarr", "sync", "--preview"]
        | .spec.template.spec.volumes[0].configMap.name = "recyclarr-config-preview"' \
  | kubectl -n theater apply -f -
kubectl -n theater wait --for=condition=complete --timeout=10m job/recyclarr-preview
kubectl -n theater logs job/recyclarr-preview
kubectl -n theater delete job/recyclarr-preview configmap/recyclarr-config-preview
```

Expected: one `Completed` line per app and no `[ERR]`. A wrong `trash_id` fails
the job.

### Editions

Radarr keeps one file per film. The file name carries the edition through
`{edition-{Edition Tags}}` in the movie naming format, taken from the release
name. The TRaSH custom formats `Special Edition` (Extended, Director's Cut,
Uncut, ...) and `Theatrical Cut` are synced with score 0 in both Radarr
profiles: they show in search results (Interactive Search, Formats column)
but never make one edition win over the other.

A second edition of a film is added outside Radarr, in a sibling folder named
`<Title> (<Year>) {tmdb-N} {edition-Extended}` (or `{edition-Theatrical}`).
Plex groups both folders under one film with an edition picker. Radarr never
sees, upgrades or deletes that folder.

A film with a second edition gets an edition pin in Radarr, so an upgrade can
never swap the edition Radarr tracks for the other one. Two variants of
`HD-Original` (same TRaSH profile, qualities and scores) do this:

| Profile | `Special Edition` | `Theatrical Cut` | Minimum score | Use when Radarr's file is |
|---|---|---|---|---|
| `HD-Original Extended` | +1000 | -10000 | 2500 | the extended or another longer cut |
| `HD-Original Theatrical` | -10000 | +1000 | 2500 | the theatrical cut |

Without the +1000, the best release scores under 2000 (top release group tier
1800, x264 +50, surround +100, streaming and repack bonuses). The minimum of
2500 therefore admits only a release named with the pinned edition and from a
TRaSH release group tier. Untagged releases are never grabbed for a pinned
film, because an untagged name can be either edition. Pinned films upgrade
rarely; that is the trade-off.

Assign the pin per film (Edit, Quality Profile) when its second edition is
added. Check the profile of every pinned film (read-only):

```sh
kubectl -n theater exec deploy/radarr -c radarr -- sh -c '
  K=$(grep -o "<ApiKey>[^<]*" /config/config.xml | cut -d">" -f2)
  B=http://127.0.0.1:7878/arr/radarr/api/v3
  curl -s -H "X-Api-Key: $K" $B/qualityprofile; echo
  curl -s -H "X-Api-Key: $K" $B/movie' \
  | jq -rs '(.[0] | map({key: (.id | tostring), value: .name}) | from_entries) as $p
      | .[1][] | select($p[.qualityProfileId | tostring] | test("Extended|Theatrical"))
      | "\(.title) (\(.year)) \($p[.qualityProfileId | tostring])"'
```

Expected: one line per pinned film, with the pin that matches its file.

## Subtitles

Bazarr (`apps/theater/bazarr.yaml`, https://theater.lilalala.com/arr/bazarr,
user `admin`, password in `apps/secrets/bazarr.sops.yaml`) downloads subtitles
for every series and movie in Sonarr and Radarr and saves them as external
files next to the video: `<video>.en.srt`, `<video>.fr.srt`,
`<video>.fr.forced.srt`, `<video>.es.srt`. English and French on every title,
Spanish when it is the original language.

| Language profile | Languages | Applies to |
|---|---|---|
| `en-fr` | English, French | Default, every title |
| `en-fr-es` | English, French, Spanish | Titles tagged `orig-es` |
| `kids-fr` | English, French full and forced | Titles tagged `kids-fr` |
| `kids-fr-es` | English, French full and forced, Spanish | Titles tagged `kids-fr-es` |

Sonarr and Radarr tag titles with auto tagging rules: `kids-fr` while the
quality profile is `HD-Kids-FR`, `orig-es` while the original language is
Spanish, `kids-fr-es` for both. Bazarr gives a tagged title the first profile,
by ID, whose tag it carries at its hourly sync; `kids-fr-es` (ID 2) comes
before `kids-fr` (3) and `en-fr-es` (4).

Embedded and external text subtitles (SRT, ASS) count as present; image ones
(PGS, VobSub) do not, so Bazarr fetches a text subtitle that Plex shows
without burning it in. Providers, none of which needs an account: Gestdown
(Addic7ed's catalogue), TVSubtitles, YIFY Subtitles, Subtitulamos.tv, Subtis,
Sous-Titres.eu, Subsynchro. Bazarr pauses a provider that rate-limits it, and
retries a title with no result after 3 weeks, then weekly.

`settings.py` (ConfigMap `bazarr-config`) applies all of this through the
Bazarr, Sonarr and Radarr APIs; UI changes to these settings are overwritten:

- the PostSync Job `bazarr-settings`, on every Argo CD sync of `theater`: the
  auto tagging rules, the Bazarr settings, the profile of every title;
- the CronJob `bazarr-nightly`, at 22:30 UTC: the profile of every title, then
  Bazarr's wanted searches for series and movies. Bazarr's own interval search
  is off.

Check the last runs (read-only):

```sh
kubectl -n theater logs job/bazarr-settings
kubectl -n theater logs -l app.kubernetes.io/name=bazarr-nightly --tail=5
```

Expected: `bazarr-settings` prints one `auto tags` line each for sonarr and
radarr, `bazarr: settings applied`, then a `profiles set` line for series and
for movies; `bazarr-nightly` the two `profiles set` lines and
`bazarr: wanted searches started (series, movies)`. See also
[subtitles](runbooks/subtitles.md).

Coverage per language (movies and episodes) is on the Homelab / Usage
dashboard, row "Subtitles (Bazarr)", from the Deployment `subtitle-exporter`
([observability](observability.md)). It does not page: the nightly search is
the remediation.

## Plex watchlist

Sonarr and Radarr each have the import list `Plex Watchlist`: a series or
movie added to the Plex watchlist is added with the profile `HD-Original`,
monitored and searched for. The lists refresh every 6 hours. Change a title's
profile afterwards to `HD-Kids-FR` if needed.

The PostSync Job `arr-import-lists` (`apps/theater/arr-import-lists.yaml`)
writes both lists through the APIs on every Argo CD sync of `theater`; UI
changes to them are overwritten then. They read the watchlist with the Plex
account token in `apps/secrets/plex-token.sops.yaml` (key `PLEX_TOKEN`), the
server's `PlexOnlineToken`; reseal it if the server is claimed again. Check the
last run (read-only):

```sh
kubectl -n theater logs job/arr-import-lists
```

Expected: one `import list 'Plex Watchlist'` line each for sonarr and radarr,
one `connection 'Plex'` line each, one `plex:` line for the library scan
(next section), `plex: WanPerUserStreamCount=2` ([remote
streams](#plex-remote-streams)) and one line each for `LanNetworksBandwidth`
and `customConnections` ([Plex on the LAN](#plex-on-the-lan)).

## Plex library updates

Plex's own change detection does not see new files: the *arr pods write them
over NFS, and inotify only reports changes made on the same mount. Two things
cover it, both set by the same `arr-import-lists` Job:

- Sonarr and Radarr have the connection `Plex`: after each import, upgrade,
  rename or delete, Plex scans that one folder (path mapping `/data/media/` to
  `/media/`). New episodes and films show up within a minute.
- Plex scans every library each hour (`ScheduledLibraryUpdatesEnabled`), for
  files added by hand.

Metadata (posters, descriptions) is matched during the scan and refreshed by
Plex's nightly task "Refresh metadata periodically" (02:00 to 05:00, on by
default). A title matched wrongly still needs Fix Match in Plex.

## French libraries

Plex fetches titles and summaries in one language per library, whatever the
language of the user's interface
([Plex forum](https://forums.plex.tv/t/different-language-for-my-users/892800)).
For an account that wants French metadata, `Films (FR)` and `Séries (FR)` are
second libraries on the same folders as Movies and TV Shows (`/media/movies`,
`/media/tv-shows`), with the same agents and settings and the language French.
They hold no extra media, only their own Plex database rows and metadata.
Fix Match in a French library applies to that library only.

Only the account that wants French metadata has them in its share, in place
of Movies and TV Shows; its filter `label=lila` applies to them as to every
library it sees. No other share lists them. A share set to "All libraries"
would get them, and every new library, automatically, so no share uses it:
every library added later is added to each share that should have it, by hand
(Settings, Manage Library Access).

Labels are per library. Label a title in Movies or TV Shows, never in a French
library: the Deployment `plex-label-sync` (`apps/theater/plex-label-sync.yaml`)
copies the label onto the item with the same GUID (Plex, TMDB, TVDB or IMDb)
in the French library, or the same file for a film no agent matched and for
each edition of a film (editions share their GUIDs, so an edition labelled
alone stays alone), and removes it there when it is gone from the source. A
source library with no labelled item at all fails the sync instead of
removing the label everywhere.

An upgrade by Radarr or Sonarr can give a title a new Plex item without its
labels: Plex empties the old item from the trash after the scan
(`autoEmptyTrash`), and a file name with another edition (`{edition-IMAX}`)
is another item anyway. So the sync remembers every labelled item of a
source library (GUIDs, folders, date added) in the ConfigMap
`plex-label-sync-state`. When a remembered item is gone, the label goes to
the one unlabelled item added after it with a GUID in common and, for a
film, a file in the same folder (a second edition lives in a sibling folder
and keeps its own label); the copy to the French library follows in the same
sync. A remembered item still there without the label was unlabelled on
purpose and is forgotten; one gone for 7 days with no replacement is
forgotten too. Two possible replacements restore nothing and log a
`WARNING ... several items could replace it`: label the right one by hand.

It syncs at start, 10 s after Plex's notification stream
(`/:/eventsource/notifications`, timeline events, no Plex Pass needed) last
reported a change in a source library, and every 5 minutes for anything the
stream missed: a label reaches the French library 10 to 20 seconds after the
stream reports the edit, and within 5 minutes in any case. Plex webhooks would need Plex Pass and do not report metadata
edits. One long-running pod replaces the hourly CronJob, so a shorter delay
adds no pod churn. Three failed syncs in a row exit the process, and the pod
restarts. Read the result, or sync now:

```sh
kubectl -n theater logs deploy/plex-label-sync --since=1h
kubectl -n theater rollout restart deploy/plex-label-sync
```

`WARNING ... no match ... yet` names a labelled title the French library has
not scanned or matched yet; the next sync after its scan copies the label.

`usage-exporter` counts the French libraries as mirrors: same folders as a
library with a lower key, so they are left out of the full counts. Their
labelled items are the filtered share's counts, which the household portal
shows to the Keycloak subgroup `household/kids` as "available to you", next
to the full counts ([observability.md](observability.md)). The French
libraries must hold one label only: with two, or none, the exporter
publishes no filtered count and the portal shows the full counts alone.

Watched state and resume points need no copy. Plex stores them per account
and per Plex GUID (table `metadata_item_settings`), not per library item, so
a title watched or started in Movies shows the same in Films (FR), and the
other way round. Items no agent matched (`local://` GUIDs) are the exception:
their state stays with the item it was set on.

## 4K films

A small, fixed set of films in 4K HDR, for the household's two adults only.
No Radarr tracks them: they are downloaded, checked and placed by hand, and
nothing upgrades, renames or deletes them.

| Part | Value |
|---|---|
| Folder | `/data/media/films-4k` (Plex: `/media/films-4k`), owner uid 1000, outside every Radarr root folder |
| Plex library | `Films 4K`: agent Plex Movie (`tv.plex.agents.movie`), scanner Plex Movie, its own folder only |
| Shares | the server owner, and the share of the other adult account; no other share lists it |
| qBittorrent category | `films-4k`, saved to `/data/torrents/films-4k`; protected from the [stale-download cleanup](#stale-downloads) and the [import pass](#blocked-imports) |

A release qualifies when its main video stream is HEVC, 3840 wide, PQ
(`smpte2084`, HDR10), and either has no Dolby Vision or Dolby Vision profile
7 or 8 with an HDR10 base layer (compatibility id 6 or 1). Profile 5 has no
HDR10 base layer and shows wrong colours on players without Dolby Vision:
never placed. Check the finished download (Radarr's pod has `ffprobe`):

```sh
kubectl -n theater exec deploy/radarr -c radarr -- /app/bin/ffprobe -v error -select_streams v:0 \
  -show_entries stream=codec_name,width,color_transfer:stream_side_data=dv_profile,dv_bl_signal_compatibility_id \
  -of compact=p=0 "/data/torrents/films-4k/<release>/<file>.mkv"
```

Expected: `codec_name=hevc|width=3840|color_transfer=smpte2084`, followed,
for Dolby Vision, by `dv_profile=7` with `dv_bl_signal_compatibility_id=6`
or `dv_profile=8` with `dv_bl_signal_compatibility_id=1`. Anything else:
delete the torrent with its files and pick another release.

Place it by hardlink, as uid 1000 (the NFS export squashes root), in a
folder named like Radarr's, so Plex matches by TMDB id; a longer cut adds
` {edition-<Name>}` to the folder and the file:

```sh
kubectl -n theater exec deploy/radarr -c radarr -- s6-setuidgid hotio sh -c \
  'mkdir -p "$1" && ln "$2" "$1/$(basename "$1").mkv" && ls -l "$1"' _ \
  "/data/media/films-4k/<Title> (<Year>) {tmdb-<N>}" \
  "/data/torrents/films-4k/<release>/<file>.mkv"
```

Expected: one file, link count 2. The torrent keeps seeding at no extra
space. Plex picks the folder up within the hour
([Plex library updates](#plex-library-updates)); scan it now with
`GET /library/sections/<key>/refresh`. To remove a film, delete its folder
under `/data/media/films-4k` and its torrent with its files.

Check the shares with the command in [Plex `Anime` library](#plex-anime-library).
Expected: exactly one line lists `Films 4K`, the other adult's share.

## Requests and Plex for friends

Friends and relatives get a Plex share of `Movies` and `TV Shows` from
`scripts/plex-invite.py`
([add-a-person, Plex](runbooks/add-a-person.md#9-plex)), and ask for
titles in Seerr at `https://wishlist.lilalala.com`
([seerr.md](seerr.md)). An approved request reaches Radarr or Sonarr as a
new title on `HD-Original` and is searched at once, like a watchlist
addition; each user has 3 films and 3 seasons per 7 days. A friend's own
Plex watchlist starts nothing. Remote streams are capped per user (next
section).

## Plex remote streams

Plex transcodes in software here (the RK3588 has no hardware transcoding
Plex can use), so each user may play at most 2 streams at a time from outside
the home network (Plex preference `WanPerUserStreamCount`). The `arr-import-lists` Job reads the preference
and sets it to 2 when it differs; it fails with `plex: no preference
WanPerUserStreamCount` if Plex renames it. Streams on the LAN are not
capped.

## Plex on the LAN

Devices at home reach Plex directly on `http://192.168.1.203:32400`, the
LoadBalancer Service `theater/plex-lan` (`apps/theater/plex.yaml`), with no
router forward. Remote users keep `https://theater.lilalala.com` through the
Gateway. The Cilium policy `plex-lan`
(`infrastructure/network-policies/10-theater.yaml`) admits `192.168.1.0/24`
on 32400, and `world` on 32400 for the case below.

The node answering ARP for `.203` (the L2 lease holder) is often not the
Plex node. That node then SNATs the client to its CiliumInternalIP and sends
it through the tunnel as `world`; a CIDR rule does not match it there. Only
the LAN reaches `world` on this port, as the router forwards nothing to
`.203` or the node ports. Plex sees that node address, so the four
CiliumInternalIPs are LAN networks too. They change on a node reset:

```sh
kubectl get ciliumnodes -o custom-columns='NODE:.metadata.name,IP:.spec.addresses[?(@.type=="CiliumInternalIP")].ip'
```

The `arr-import-lists` Job reads and sets two Plex preferences, as it does
for the stream cap:

| Preference (Plex UI, Network) | Value | Before (rollback) |
| --- | --- | --- |
| `LanNetworksBandwidth` (LAN Networks) | `192.168.1.0/24,10.244.3.150/32,10.244.2.169/32,10.244.0.228/32,10.244.1.48/32` | empty |
| `customConnections` (Custom server access URLs) | `http://192.168.1.203:32400,https://theater.lilalala.com` | `https://theater.lilalala.com` |

Plex publishes both URLs to plex.tv, and Plex classes a client on the LAN
address as LAN (Dashboard: local). Requests through the Gateway come from Envoy's
addresses (identity `ingress`), outside these networks, so remote users
stay WAN and keep the cap. The LAN URL is plain HTTP: the Plex token crosses the
home network unencrypted ([threat model](threat-model.md#the-lan)).

Plex's request log tags every client `(WAN)`, LAN ones included. The
classification that counts is the `Streaming Resource: ... changed location
to LAN` line and the Dashboard.

### TV setup at home

plex.tv offers the LAN address to apps as an HTTPS name,
`https://192-168-1-203.<server-id>.plex.direct:32400`. That name does not
resolve at home: the Sunrise Connect Box drops every DNS answer that carries
a private address (DNS rebind protection), whichever resolver is asked, and
it has no setting to turn this off. An app that only tries secure
connections then falls back to `https://theater.lilalala.com` through the
Gateway, and the Samsung app freezes in Direct Play on that path after a
seek, skip or pause. On the plain HTTP LAN URL it does not.

On the Samsung TV, in the Plex app settings:

| Setting | Value |
| --- | --- |
| Allow Insecure Connections | Always |
| Prefer Insecure Connections (when present) | On same network as server |
| Direct Play | on |

Then quit the app fully and start it again. "On same network as server" for
Allow Insecure Connections is not enough: the Samsung app often does not
detect the server as local and never tries plain HTTP. The Google TV
Streamer plays fine through either path and needs no change.

Check while the TV plays: app.plex.tv, Dashboard, the session shows Local
with address `192.168.1.203`.

If the TV turns remote again after a node reset, the CiliumInternalIPs above
have changed: update them in `apps/theater/arr-import-lists.yaml` from the
`kubectl get ciliumnodes` output.

Check from a computer at home:

```sh
curl -s -m 5 -o /dev/null -w '%{http_code}\n' http://192.168.1.203:32400/identity
```

Expected: `200`.

Rollback: revert the pull requests, then set both preferences back through
Plex's API (the reverted Job no longer touches them), from the Plex pod
with its `PlexOnlineToken`:
`PUT /:/prefs?LanNetworksBandwidth=&customConnections=https%3A%2F%2Ftheater.lilalala.com`.

## Indexers

Prowlarr syncs its indexers to Sonarr, Radarr and Lidarr (full sync; Lidarr
gets only those with music categories, #2264). The set is
`EXPECTED` in `scripts/check-indexers.sh`:

| Indexer | Privacy | State |
|---|---|---|
| BT.etree, Internet Archive, Knaben, The Pirate Bay, World-torrent | public | enabled, profile `Standard`, tag `books` |
| LimeTorrents | public | enabled, profile `Standard`, no tag (see below) |
| EBookBay, Torrent9 | public | disabled (see below) |
| Nyaa.si | public | enabled, profile `Standard`, no tag ([Anime](#anime)) |
| C411 | private | enabled, profile `Manual only` |
| IPTorrents | private | enabled, profile `Manual only`, freeleech-only on |

An indexer whose definition Prowlarr no longer ships (System -> Status:
"Indexers have no definition") cannot be used or edited: remove it in
Prowlarr and from `EXPECTED`. A replacement definition is a new indexer, added
with new credentials.

Policy: a private or semi-private tracker is used automatically only for
freeleech releases, because other automatic grabs break its ratio rules.

- A private or semi-private indexer whose definition has a freeleech-only
  option (IPTorrents `freeLeechOnly`) has it on and uses the profile
  `Standard`: RSS and automatic search see freeleech releases only.
- One without that option (C411) uses the app profile `Manual only` (RSS off,
  automatic search off, interactive search on). Sonarr and Radarr receive it
  with RSS and automatic search off, so it is only used from Interactive
  Search.
- Public indexers use the profile `Standard` (everything on). They also carry
  the tag `books`, which is what Prowlarr's `LazyLibrarian` application syncs;
  a non-public indexer must never get it. Nyaa.si has no `books` tag:
  LazyLibrarian would search it for every wanted ebook, and manga from it
  goes through Interactive Search.
- LimeTorrents has no `books` tag either (since 2026-12-17). Its book
  releases often had no peers, and LazyLibrarian kept snatching the same dead
  ones, because `blacklist_failed` misses releases behind Prowlarr
  ([books.md](books.md#acquisition), #2651). Sonarr and Radarr still
  use it. Put the tag back once LazyLibrarian blacklists by infohash.
- IPTorrents is enabled again (account restored 2027-01-01) with
  `freeLeechOnly` on and the profile `Manual only`: while the ratio is under
  1.0, an automatic grab would add seeding debt, so it is used from
  Interactive Search only. Its seeding rules are not published without a
  login: seed every torrent to ratio 1.0 and at least 14 days. Manual grabs
  use the category `private`.
- EBookBay is disabled: `ebb.la` serves the certificate of its sister site
  (CN `audiobookbay.lu`), so every request fails the name check. The
  definition pins that certificate's SHA-1 for Jackett, but Prowlarr does not
  read the pin, and certificate validation stays on. It keeps the profile
  `Standard` and the tag `books`. Enable it again once this shows an `ebb.la`
  name, and remove it from `MUST_BE_DISABLED`:

  ```sh
  echo | openssl s_client -connect ebb.la:443 -servername ebb.la 2>/dev/null \
    | openssl x509 -noout -ext subjectAltName
  ```

  Expected today: `DNS:audiobookbay.lu, DNS:www.audiobookbay.lu`.
- Torrent9 is disabled: from 2026-11-09 its site answered 502 Bad Gateway to
  every query, so Prowlarr held it failing and `ArrIndexersFailing` fired.
  It keeps the profile `Standard` and the tag `books`. To try it again:
  Prowlarr, Indexers, Torrent9, Test; if it passes, enable it and remove it
  from `MUST_BE_DISABLED`.
- TorrentDownload was removed on 2026-12-23 (#2244): from 2026-12-02 its
  search path answered a Cloudflare challenge (403 "Just a moment"), so every
  search failed. Prowlarr would need FlareSolverr for it, a component the
  cluster does not run for one public indexer.
- Prowlarr runs its HTTP client on HTTP/1.1 only
  (`DOTNET_SYSTEM_NET_HTTP_SOCKETSHTTPHANDLER_HTTP2SUPPORT=false` in
  `apps/theater/prowlarr.yaml`). Since 2026-12-15 the Cloudflare edge of
  `c411.org` announces an HTTP/2 header table size of 0, and .NET's HTTP/2
  client gets `GOAWAY COMPRESSION_ERROR` from it, so every C411 request
  failed (#2811). Remove the variable when the edge announces 4096 again
  (`nghttp` is in Homebrew's `nghttp2`):

  ```sh
  nghttp -nv https://c411.org/ | grep -m1 SETTINGS_HEADER_TABLE_SIZE
  ```

  Expected today: `[SETTINGS_HEADER_TABLE_SIZE(0x01):0]`.

Prowlarr keeps this in its database, not in git. Check it after adding an
indexer (read-only):

```sh
scripts/check-indexers.sh
```

Expected: one `ok` line per indexer, exit 0. A `FAIL` line names an enabled
private or semi-private indexer that is automatic without freeleech-only on,
carries the `books` tag, or is enabled while listed as one that must stay
disabled (EBookBay, Torrent9); or an indexer missing from Prowlarr or from
`EXPECTED`. Fix it in Prowlarr (Indexers, edit): turn the
freeleech-only option on, or set Sync Profile `Manual only` if the definition
has none. `WARN` (freeleech-only on, manual profile) does not fail.

qBittorrent has no global ratio or seeding-time limit and the categories
inherit that, so torrents seed until removed. Queueing is on: at most 30
active torrents, of which 10 downloads and 10 uploads, and slow torrents
(under 2 KiB/s for 60 s) are not counted in these limits. Beyond that, seeds
are queued and stop uploading. Global caps: download 10 MiB/s, upload
5 MiB/s, the values of 2026-12-10, under which qBittorrent did not stall
(#2522), and 350 connections, 50 per torrent, on test so inbound peers fit
(#2461), with Ethernet flow control off on
every node ([networking.md](networking.md#flow-control)); the reasons are
under "Why it is like this". These settings are code: `preferences.json` in
ConfigMap `qbittorrent-private` (`apps/theater/qbittorrent-private.yaml`), in
the units of the WebUI API (`app/preferences`, bytes per second for the speed
caps). It holds the queue and slow-torrent settings, the speed and connection
caps, the ratio and seeding-time limits (all off), listen port 50000 without
UPnP, automatic torrent management for new torrents, and the WebUI auth bypass.
Every 10 minutes the CronJob `qbittorrent-private-seed` sets each managed
preference that differs, logs it as `set <key> <old> -> <new>`, reads them back
and fails when one did not stick, so a UI change to one is undone within 10
minutes. Change them by pull request. Every other preference (the default save
path, DHT, PEX, encryption, the alternative speed limits) stays an app setting,
changed in the UI. Check them (read-only):

```sh
kubectl -n theater exec deploy/qbittorrent -- curl -s -m 10 \
  http://localhost:8080/api/v2/app/preferences | jq -r '[.queueing_enabled,
  .max_active_torrents, .max_active_downloads, .max_active_uploads,
  .dont_count_slow_torrents, .dl_limit, .up_limit, .max_connec,
  .max_connec_per_torrent] | @tsv'
```

Expected: `true 30 10 10 true 10485760 5242880 350 50`.

Private-tracker torrents are exempt. Add a manual grab from a private tracker
with the category `private` (saved under `torrents/private`). Every 10 minutes
the CronJob `qbittorrent-private-seed` (`apps/theater/qbittorrent-private.yaml`)
force-starts every torrent in `private` and every torrent qBittorrent flags as
private, including the *arr freeleech grabs. A forced torrent ignores the queue
and seeds until it is removed, so remove it only once the tracker's seeding
rule is met. Check the last run (read-only):

```sh
kubectl -n theater logs -l app.kubernetes.io/name=qbittorrent-private-seed --tail=1
```

Expected: `category private ok; <n> private torrent(s), <m> newly force-started`,
after a line `preferences ok (<n> managed, <m> changed)` (`--tail=2`). A failed
run names the preferences it could not set: `preferences not applied: <keys>`.

## Anime

Anime series are in the same Sonarr as series type `anime`, with the profile
`Anime` ([Quality profiles](#quality-profiles)) and their own root folder,
`/data/media/anime`. Plex shows them in the library `Anime`.

### Anime indexer

`Nyaa.si` is the anime indexer, public, set in Prowlarr:

| Setting | Value |
|---|---|
| App profile | `Standard` |
| Tags | none |
| Filter (`filter-id`) | 1, No remakes |
| Category (`cat-id`) | `0_0`, all |
| `sonarr_compatibility`, `strip_s01` | off |
| Query limit, grab limit | 3000 and 500 a day |

The definition waits 2 seconds between requests and sends the configured
category on every request; Prowlarr then filters the results by the
request's categories, so `0_0` keeps Literature reachable for manga searches.
Prowlarr syncs it to Sonarr, Radarr and Lidarr like the other indexers, as
`Nyaa.si (Prowlarr)`; Sonarr's copy has categories 5000 and anime categories
5070. `scripts/check-indexers.sh` expects it: `ok   Nyaa.si ... public ...
profile=Standard (auto)`, without `books`.

### Multi Languages

French trackers tag a release with the original audio and French `MULTi`.
Sonarr counts it as both only when the indexer's Multi Languages say so. They
are Original and French on `World-torrent (Prowlarr)` and `C411 (Prowlarr)`,
and empty on every other indexer. `Nyaa.si (Prowlarr)` stays empty: English
groups there tag `[Multi-Sub]` or `[Multi Audio]`, which Sonarr's multi
pattern matches, so a Japanese-only release would count as Japanese and French.

The field is Sonarr's (Settings, Indexers, edit, Multi Languages), set through
its API. Prowlarr keeps it on its syncs, but an indexer deleted and re-added in
Prowlarr comes back without it: set it again. Check (read-only):

```sh
kubectl -n theater exec deploy/sonarr -c sonarr -- sh -c '
  K=$(grep -o "<ApiKey>[^<]*" /config/config.xml | cut -d">" -f2)
  curl -s -H "X-Api-Key: $K" http://127.0.0.1:8989/arr/sonarr/api/v3/indexer' \
  | jq -r '.[] | "\(.name) \([.fields[] | select(.name == "multiLanguages") | .value][0] | tojson)"'
```

Expected: `C411 (Prowlarr) [-2,2]` and `World-torrent (Prowlarr) [-2,2]`
(-2 is Original, 2 French), every other line `[]`.

### Layout and naming

The root folder `/data/media/anime` (Plex: `/media/anime`) sits next to
`tv-shows` on the share, with the owner and mode of `media/tv-shows`
(`1000:0`). It is created once on the NAS as root: Sonarr registers only a
folder that exists, and no pod may switch to uid 1000 in an exec. Series
folders and file names are Sonarr's. Its anime episode format (Settings, Media
Management) gives the season, the episode and the absolute number on three
digits: `<Series> (<Year>) - S01E01 - 001 - <Episode> [...]`.

An anime series is added with series type `anime`, the profile `Anime`, the
root folder `/data/media/anime`, season folders on, every season monitored
except specials, and no search on add.

The `arr-import-lists` Job picks the Plex Watchlist's root folder by path,
`/data/media/tv-shows` for Sonarr and `/data/media/movies` for Radarr, so a
watchlisted series never lands in the anime folder. The `seerr-settings` Job
picks Seerr's directories the same way, so household requests do not either.
Both fail naming the path when that folder is missing. After a sync of `theater` (read-only):

```sh
kubectl -n theater logs job/arr-import-lists | grep 'import list'
```

Expected: `sonarr: import list 'Plex Watchlist' -> HD-Original, /data/media/tv-shows`
and `radarr: import list 'Plex Watchlist' -> HD-Original, /data/media/movies`.

Sonarr's root folders (read-only):

```sh
kubectl -n theater exec deploy/sonarr -c sonarr -- sh -c '
  K=$(grep -o "<ApiKey>[^<]*" /config/config.xml | cut -d">" -f2)
  curl -s -H "X-Api-Key: $K" http://127.0.0.1:8989/arr/sonarr/api/v3/rootfolder' \
  | jq -r '.[] | "\(.path) \(.accessible)"'
```

Expected: `/data/media/tv-shows true` and `/data/media/anime true`.

### Plex `Anime` library

`Anime` is a show library on `/media/anime`: agent Plex Series
(`tv.plex.agents.series`), scanner Plex TV Series, language en-US, episode
ordering TheTVDB (`showOrdering` `aired`). `TV Shows` keeps TMDB ordering
(`tmdbAiring`). The library and its ordering are Plex app state, set through
Plex's API (`POST /library/sections`, then
`PUT /library/sections/<key>/prefs?showOrdering=aired`). Sonarr's `Plex`
connection scans each imported folder ([Plex library updates](#plex-library-updates)).

Check (read-only):

```sh
kubectl -n theater exec deploy/plex -- sh -c '
  T=$(sed -n "s:.*PlexOnlineToken=\"\([^\"]*\)\".*:\1:p" "/config/Library/Application Support/Plex Media Server/Preferences.xml")
  curl -s -H "Accept: application/json" -H "X-Plex-Token: $T" http://127.0.0.1:32400/library/sections' \
  | jq -r '.MediaContainer.Directory[] | select(.title == "Anime")
      | "\(.key) \(.agent) \(.language) \([.Location[].path] | join(","))"'
```

Expected: `<key> tv.plex.agents.series en-US /media/anime`. Then, with that
key, `.../library/sections/<key>/prefs` and
`jq -r '.MediaContainer.Setting[] | select(.id == "showOrdering") | .value'`
prints `aired`.

`Anime` is in every share that has `TV Shows`, added on plex.tv like any new
library (no share uses "All libraries", see [French libraries](#french-libraries)).
The account with French metadata has `Séries (FR)` in place of `TV Shows`, so
it does not get `Anime`. Label filters apply to every show library a share
sees. Check the shares (read-only; prints share ids and shared libraries, no
account names):

```sh
kubectl -n theater exec deploy/plex -- sh -c '
  T=$(sed -n "s:.*PlexOnlineToken=\"\([^\"]*\)\".*:\1:p" "/config/Library/Application Support/Plex Media Server/Preferences.xml")
  M=$(curl -s -m 10 http://127.0.0.1:32400/identity | sed -n "s:.*machineIdentifier=\"\([^\"]*\)\".*:\1:p")
  curl -s -m 20 -H "X-Plex-Token: $T" "https://plex.tv/api/servers/$M/shared_servers"' \
  | python3 -c '
import sys, xml.etree.ElementTree as ET
for s in ET.parse(sys.stdin).getroot().iter("SharedServer"):
    print(s.get("id"), ",".join(x.get("title") for x in s.iter("Section") if x.get("shared") == "1"))'
```

Expected: every line that lists `TV Shows` also lists `Anime`.

### Anime batches

Anime series are added in batches of at most 250 episodes and 300 GB
estimated (one series, or a run of seasons of one), shortest series first, and
never searched on add. The unit of search is the season:

1. Run the gate with the season's numbers:
   `scripts/anime-batch-gate.sh <episodes> 1 <titles> <estimate-GB>`.
   `<titles>` is the number of scene titles Sonarr searches with: 1 + the
   length of `alternateTitles` in `GET /api/v3/series/<id>`.
2. On `go` (exit 0), send `SeasonSearch` for the season and wait for the
   command to complete. A season of more than 50 episodes is searched with
   `EpisodeSearch` in runs of 50 episode ids, each run gated like a season.
3. On `wait: <rule>, ...` (exit 1), run the gate again every 30 minutes; after
   24 hours of `wait`, stop the batch and report the rules that held it.
   Exit 2 is an argument out of range or an API it could not read: no verdict,
   the season waits.

The gate (`scripts/anime-batch-gate.sh`, rules in `scripts/anime_batch_gate.py`)
is read-only: GET requests through `kubectl exec`, the API keys read inside
the pods. It reads `df -kP /data` in the Sonarr pod, qBittorrent's torrents,
Sonarr's queue, indexers and health, and Prowlarr's indexers, their status and
the last 24 hours of statistics. Sonarr copies are matched to Prowlarr
indexers by the Prowlarr id in their `baseUrl` (`/<id>/`), not by name.

| Rule | Wait when |
|---|---|
| `disk` | used + what incomplete torrents still need + the estimate reaches 85 % of the share |
| `anime-queue` | more than 25 Sonarr queue records of anime series |
| `queued` | more than 20 qBittorrent torrents in `queuedDL` |
| `indexers` | a Sonarr indexer with RSS or automatic search on is backed off: named by Sonarr's `IndexerStatusCheck` or `IndexerLongTermStatusCheck`, or `disabledTill` in the future in Prowlarr |
| `nyaa` | `Nyaa.si` missing or disabled in Prowlarr |
| `nyaa-limit` | Nyaa queries and RSS queries of the last 24 hours + seasons x titles + episodes x 2 x titles > 3000 |
| `multi-languages` | the Sonarr copy of World-torrent or C411 without Multi Languages `[-2, 2]`, or the copy of `Nyaa.si` with any ([Multi Languages](#multi-languages)) |

Sonarr 4 has no indexer status endpoint, so its own back-off comes from the
two health checks; a check whose message names no known indexer counts for
every indexer, so the gate waits rather than passes.

An episode that still has no file 48 hours after its season search, with
nothing in the queue for it, gets one Interactive Search, and the release is
chosen by `pick_release` in `scripts/media_pick.py`:

1. Eligible: at least 1 seeder; Sonarr's `rejections` are only the custom
   format score (`Custom Formats ... below Series profile minimum ...`); no
   format the `Anime` profile scores -10000 (`Anime Raws`, `Anime LQ Groups`,
   `AV1`, `Dubs Only`, `Language: Not Original`), except
   `Language: Not Original` on a title that lists its subtitle languages
   (`[Multi-Sub]`, `[Multiple Subtitle]`, `Subs [ENG][SPA]`) and has no dub
   word (`dub`, `dubbed`, `vf`, `vff`, `french`, `truefrench`).
2. It shows French subtitles (`VOSTFR` or a French anime tier format) or
   English ones (an `Anime BD Tier` or `Anime Web Tier` format, a subtitle
   list, or `eng`/`english` in the title).
3. Most seeders wins; on a tie, the size closest to the season's estimate per
   episode.

Save the release list, run the rule, grab the `guid` it prints through
Sonarr's release API (`POST /api/v3/release` with `guid` and `indexerId`), or
report the episode as not available when it prints `none`:

```sh
kubectl -n theater exec deploy/sonarr -c sonarr -- sh -c '
  K=$(grep -o "<ApiKey>[^<]*" /config/config.xml | cut -d">" -f2)
  curl -s -m 120 -H "X-Api-Key: $K" "http://127.0.0.1:8989/arr/sonarr/api/v3/release?episodeId=<id>"' \
  > /tmp/releases.json
python3 scripts/media_pick.py release /tmp/releases.json <estimate-MB-per-episode>
```

Expected: one `guid`, or `none`. The same script picks manga packs from a
Prowlarr search (`media_pick.py pack <file> <en|fr> <series>`).

## Stale downloads

The CronJob `qbittorrent-cleanup` (`apps/theater/qbittorrent-cleanup.yaml`,
every 10 minutes at minute 5, 15, ...) removes downloads that hold a queue slot
without moving, and the app that grabbed them searches another release. The
thresholds and the owners are `rules.json` in the same ConfigMap.

A download is stale when it is in an owner's category, not force-started, not
complete, and either:

- `metaDL` (no metadata) for 1 hour of active time, or
- `stalledDL` for 6 hours of active time with no data for 6 hours.

Active time (`time_active`) does not grow while a torrent is queued, so the
queue itself never makes a download stale. Each run that finds a download
stale adds a strike, the qBittorrent tag `cleanup-strike-<n>`. The 3rd strike
in `metaDL` or the 6th in `stalledDL` removes it, at most 10 per run, the
oldest additions first. A run that finds it no longer stale, or protected,
removes its strike tags, so strikes are consecutive. A Job started by hand
(`kubectl create job --from=cronjob/qbittorrent-cleanup`) adds a strike early.

| Category | Owner | Removal |
|---|---|---|
| `tv-shows` | Sonarr | queue API: remove from the client, blocklist, search again |
| `movies` | Radarr | same |
| `music` | Lidarr | same |
| `ebooks`, `audiobooks` | LazyLibrarian | deleted in qBittorrent with its files; LazyLibrarian marks it failed ([books.md](books.md#acquisition)) |

A download is removed only when its owner tracks it: its hash in the Sonarr,
Radarr or Lidarr queue, or a LazyLibrarian `getHistory` row `Snatched` with that
`DownloadID`. Before removing anything for an owner, the run checks the
settings that make the owner search again: `autoRedownloadFailed` and
`autoRedownloadFailedFromInteractiveSearch` in Sonarr, Radarr and Lidarr
(Settings, Download Clients), `blacklist_failed` in LazyLibrarian. One off: nothing is
removed for that owner and the run fails naming it.

Never struck or removed (the first match is the reason counted):

| Reason | Rule |
|---|---|
| `protected-category` | a category in `protected_categories`: `films-4k` ([4K films](#4k-films)), even without metadata |
| `forced` | force-started, which includes every private torrent (the CronJob `qbittorrent-private-seed`) |
| `private` | flagged private by qBittorrent, or category `private` |
| `uncategorised` | no category (the books runs' manual adds) |
| `no-owner` | a category without an owner: `movies-editions` |
| `tagged` | any tag other than `cleanup-strike-<n>` |
| `private-indexer` | grabbed by Sonarr or Radarr from C411 or IPTorrents |
| `private-unknown` | no metadata yet and the Sonarr or Radarr queue names no indexer |
| `untracked` | its owner does not track it |
| `invalid` | qBittorrent returned a field of the wrong type (logged as a `WARNING`) |

To keep a download from being removed, give it any tag. Seeding, queued,
stopped, checking and errored torrents are never candidates.

A run that sees no transfer at all (download and upload both 0 B/s, as during
a WAN outage, when qBittorrent still reports `firewalled`) or a
`disconnected` qBittorrent gives no strike and changes no tag. An owner whose
API fails keeps its torrents' strike tags as they are, and the run fails.

Check the last run (read-only):

```sh
kubectl -n theater logs -l app.kubernetes.io/name=qbittorrent-cleanup --tail=20
```

Expected: one line per strike (`strike <hash> <category> <state> <n>/<limit>`),
removal (`removed <hash> <category> <state> via <owner>`) and error, then
`stale <n>, struck <n>, removed <n> (lazylibrarian <n>, radarr <n>, sonarr <n>), protected <n> (<reason> <n>, ...)`.
The log names hashes and categories, never titles.

Dry run, read-only, from the Mac over the tailnet: forward the four Services,
then run the script from the ConfigMap with `127.0.0.1` URLs and `DRY_RUN=1`.
It sends only `GET` requests (and the qBittorrent login) and logs each strike
and removal it would make with `would`. The API keys are read inside the pods
and never printed.

```sh
cd "$(mktemp -d)"
for s in qbittorrent:8080 sonarr:8989 radarr:7878 lazylibrarian:5299; do
  kubectl -n theater port-forward "svc/${s%%:*}" "${s##*:}" > /dev/null 2>&1 &
done
yq '.data["cleanup.py"] | select(. != null)' ~/repos/homelab/apps/theater/qbittorrent-cleanup.yaml > cleanup.py
yq '.data["rules.json"] | select(. != null)' ~/repos/homelab/apps/theater/qbittorrent-cleanup.yaml \
  | sed -E 's#http://[a-z]+\.theater\.svc\.cluster\.local:#http://127.0.0.1:#' > rules.json
key() { kubectl -n theater exec "deploy/$1" -c "$1" -- \
  sed -n 's:.*<ApiKey>\(.*\)</ApiKey>.*:\1:p' /config/config.xml; }
export SONARR_API_KEY=$(key sonarr) RADARR_API_KEY=$(key radarr)
export LAZYLIBRARIAN_API_KEY=$(kubectl -n theater exec deploy/lazylibrarian -c lazylibrarian -- \
  sed -n 's/^api_key *= *//p' /config/config.ini)
export QBITTORRENT_USER=$(kubectl -n theater get secret lazylibrarian -o jsonpath='{.data.QBITTORRENT_USER}' | base64 -d)
export QBITTORRENT_PASS=$(kubectl -n theater get secret lazylibrarian -o jsonpath='{.data.QBITTORRENT_PASS}' | base64 -d)
QBITTORRENT_URL=http://127.0.0.1:8080 RULES=rules.json DRY_RUN=1 python3 cleanup.py
kill $(jobs -p)
```

Expected: the `would strike` and `would remove` lines, then
`dry run: stale <n>, struck <n>, removed <n> (...)`, exit 0. A dry run pushes
nothing.

Every run that read qBittorrent pushes its figures to the Pushgateway in
`backup-verify` (group `qbittorrent-cleanup`): the total download rate
(`qbittorrent_download_speed_bytes`), the downloads that are not
force-started, queued and started (`qbittorrent_downloads{state}`), the
removals per owner (`qbittorrent_cleanup_removed{owner}`) and the stale
downloads protected per reason (`qbittorrent_cleanup_protected{reason}`). A
run that exits 0 also pushes its end time
(`qbittorrent_cleanup_last_success_timestamp_seconds`); a failed run keeps the
previous one. A run that removed downloads is an event on the Homelab /
Automation timeline, `<n> stale downloads removed`, until the next such run
replaces it. Two review alerts, no notification
([sre.md](sre.md#paging)):

| Alert | When |
|---|---|
| [`QBittorrentQueueStuck`](runbooks/alerts/QBittorrentQueueStuck.md) | 0 B/s at every push for 12 hours with a download queued |
| [`QBittorrentCleanupStale`](runbooks/alerts/QBittorrentCleanupStale.md) | no run exited 0 for 1 hour, then 30 minutes |

Check the figures (read-only, `q` from
[Before you start](runbooks/alerts/README.md#before-you-start)):

```sh
q '{job="qbittorrent-cleanup"}'
```

Expected: the series above and `push_time_seconds` under 600 seconds old.

## Download stalls

Under heavy load (about 2,000 torrents, 40 MB/s) qBittorrent can stop
transferring while its WebUI still answers. The container then uses about
a whole core (0.84-1.21 cores in every stall of 2026-12-11, 0.17 at most
while downloads were slow in the week before), the node's traffic falls
from ~40k to ~1.5k packets/s, writes to the share stop (no dirty pages, no
I/O pressure) and torrents with 40-130 seeds in their swarm have none
connected. Under a 20 MiB/s cap the same state left 2-6 MiB/s
arriving. The node, its NIC and the NAS stay healthy, and a restart clears
it. The liveness probe restarts qBittorrent only once the WebUI stops
answering, which can take long or never happen. The cause is most likely a
busy loop in the libtorrent 2.1 builds with Boost 1.92
([qBittorrent #25365](https://github.com/qbittorrent/qBittorrent/issues/25365));
a thread sample of the state (2026-12-11, 19:50Z) spread the core over
about ten threads, none above 21 %.

The CronJob `qbittorrent-watchdog` (`apps/theater/qbittorrent-watchdog.yaml`,
every 5 minutes) restarts qBittorrent when its downloads stall. It reads
`transfer/info` and `torrents/info?filter=downloading` on the pod's address,
not the Service, because a stalled pod can fail its readiness probe and
leave the Service (pod addresses need no WebUI login). It judges each sample:

| Verdict | When |
|---|---|
| `offline` | `connection_status` is `disconnected` |
| `idle` | fewer than 3 downloads that should move: `downloading`, `stalledDL` or `forcedDL`, 10 or more seeds in the swarm (`num_complete`), data within 2 hours (`last_activity`) |
| `measuring` | 3 or more of those, first sample: no bytes to compare yet |
| `flowing` | 2 MiB/s or more arrived since the previous sample (`dl_info_data`) |
| `slow` | under 2 MiB/s arrived while the container used under 0.5 cores |
| `stalled` | under 2 MiB/s arrived while the container used 0.5 cores or more (or its CPU could not be read), or the API times out (30 s) |

Connected seeds (`num_seeds`) are logged but do not decide: in the stall of
16:28Z on 2026-12-11, 10 of 11 downloads still listed a seed while under
1 MiB/s arrived. Seeding, queued, stopped and metadata-less torrents are
never downloads that should move, so an idle or seeding-only session is
never restarted. The container's CPU comes from its cgroup (`usage_usec` in
`/sys/fs/cgroup/cpu.stat`, read with `cat` through the exec API) at the
first sample and after each sample under 2 MiB/s, so it covers the same
interval as the bytes. A failed read logs `WARNING cpu read: ...` and the
bytes alone decide. A run takes up to 3 samples 2 minutes apart and stops at
the first that is neither measuring nor stalled. When both intervals are
stalled, the run logs the busiest threads of the qBittorrent container
(two reads of `/proc/*/task/*/stat` 3 seconds apart, through the exec API:
`threads over 3 s (<n>): <tid> <name> <state> <cpu>%, ...`), then patches
the Deployment's `kubectl.kubernetes.io/restartedAt` annotation and
`homelab.lilalala.com/watchdog-restarts`, the times of its restarts in the
last hour. The Role allows that patch on `qbittorrent` only, listing pods
and exec into the namespace's pods (a Role cannot name a pod before it
exists); Argo CD applies server-side and does not own those fields, so the
app stays Synced. A failed thread sample does not stop the restart.

At most 2 restarts an hour: a third stall within the hour is not restarted
(`no restart: 2 in the last hour already`), the verdict stays stalled and
`QBittorrentStallUnrecovered` pages, so a stall that keeps coming back is
not restarted in a loop. Restarts are about 20 minutes apart (the
grace and the samples), so a budget of 3 an hour would never stop one.
Restarts by hand do not count. A run does nothing while the qBittorrent
container has been up for under 15 minutes, while it is not the only one
running, or while nothing listens on the pod's address (Kubernetes is
restarting it). A stall is restarted within about 10 minutes of the bytes
stopping, 25 if it starts during the 15 minutes after a restart.

Each run pushes to the Pushgateway in `backup-verify` (group
`qbittorrent-watchdog`): its end time
(`qbittorrent_watchdog_last_run_timestamp_seconds`), its verdict
(`qbittorrent_watchdog_stalled`, 1 or 0; a run in grace or without a
verdict keeps the previous one) and the last restart
(`qbittorrent_watchdog_restart_timestamp_seconds`). A restart is an event on
the Homelab / Automation timeline, `qBittorrent restarted: downloads
stalled`, and notifies nobody ([sre.md](sre.md#paging)):

| Alert | When |
|---|---|
| [`QBittorrentStallUnrecovered`](runbooks/alerts/QBittorrentStallUnrecovered.md) (page) | every verdict for 1 hour is a stall, the grace after a restart included: three restarts did not help, or the restart fails |
| [`QBittorrentWatchdogStale`](runbooks/alerts/QBittorrentWatchdogStale.md) (review) | no run pushed for 30 minutes, then 30 minutes |

Check it (read-only, `q` from
[Before you start](runbooks/alerts/README.md#before-you-start)):

```sh
q '{job="qbittorrent-watchdog"}'
kubectl -n theater logs -l app.kubernetes.io/name=qbittorrent-watchdog --tail=10
```

Expected: `qbittorrent_watchdog_stalled 0`, a last run under 600 seconds
old, and `sample 2/3: flowing, <n> of <m> downloads with a seed, <x> MiB/s`
(or `idle`, or `slow, ..., <x> MiB/s, <c> cores`). To stop it, set `suspend: true` on the CronJob and drop its line
from `ci/active-cronjobs.txt`; removing `qbittorrent-watchdog.yaml` from
`apps/theater/kustomization.yaml` removes it with its Role.

## Blocked imports

Sonarr and Radarr import a finished download when its files match the grab.
When they cannot, the queue item stays `importBlocked` or `importPending`,
the episode or film stays missing, and the app searches nothing else while
the item is queued. The same CronJob `qbittorrent-cleanup` runs an import
pass after the stale pass (`imports.py` in the ConfigMap, settings under
`imports` in `rules.json`), also in runs that give no strike.

The pass acts: `imports.actions` is `true`. With it `false` the pass only
reads, logs each decision with `would` and pushes its counts.
`DRY_RUN=1` keeps the whole run read-only whatever the switch.

A download counts when:

- its torrent is complete, in `tv-shows` (Sonarr) or `movies` (Radarr), and
  has no tag other than `cleanup-strike-<n>` (a category in
  `protected_categories` cannot have an owner: the rules fail to load);
- its queue records are `completed` and `importPending`, `importBlocked` or
  `importFailed`, with a series and episode id or a film id;
- qBittorrent's `completion_on` is over 60 minutes old (`grace_minutes`). The
  apps retry their import every minute; `-1` (incomplete) or a time in the
  future is never past the grace.

For each one the pass scans the download
(`GET /manualimport?downloadId=<downloadId>&filterExistingFiles=true`, the
queue's upper-case id, never a series or film id: with a series id Sonarr
scans the library folder instead), reads the grabbed episodes or film, and
takes the first decision that applies. Targets are the grabbed items
without a file; messages are cut before `grabbed release:` and the first
`/data/`, so a release name or a path never matches.

| # | When | Reason | Decision |
|---|---|---|---|
| 1 | a message `Caution: Found executable` / `potentially dangerous file`, or a file with an extension in `dangerous_extensions` | `dangerous` | reject |
| 2 | a message about the share (path not found or not accessible, free space, permission, a lock, unpacking), or a `temporary` rejection | `environment` | leave |
| 3 | no targets, and the app's history shows `downloadFolderImported` for the download | `already-imported` | clear |
| 3 | no targets, nothing imported from it | `not-upgrade` | reject, no search |
| 4 | a Radarr film in `HD-Original Extended` or `HD-Original Theatrical` | `edition-pin` | leave |
| 5 | an episode with two importable files, or two for a film | `ambiguous` | leave |
| 5 | otherwise at least one importable file | `importable` | import |
| 6 | a file importable but for French audio on an `HD-Kids-FR` target | `kids-fr-language` | leave |
| 7 | a message `Found archive file` or `No files found`, or a scan with no video file or only samples | `no-media` | reject |
| 7 | no file maps to a target, every file to grabbed items that have files | `incomplete` | reject |
| 7 | no file maps to a target, one maps outside the grab or to nothing | `mismatch` (anime: `anime-mismatch`) | reject (anime: leave) |
| 8 | anything else, an empty scan included | `unknown` | leave |
| - | a reject on a keep-seeding torrent | `keep-seeding` | leave |
| - | LazyLibrarian: a complete `ebooks` or `audiobooks` torrent still `Snatched` ([books.md](books.md#acquisition)) | `ll-unprocessed` | leave |

A file is importable when the scan gives it no rejection, its path is inside
the torrent's `content_path`, its extension is in `video_extensions`, its
series or film is the grab's, its episodes are targets, and on an
`HD-Kids-FR` target its languages include French. Archives are rejected,
never extracted.

The decisions act through the app that grabbed the download:

| Decision | Request | Keep-seeding torrent |
|---|---|---|
| import | one `ManualImport` command, `importMode` `copy` (a hardlink), the scan's ids, quality, languages and release group | same |
| reject | queue API: remove from the client, blocklist, search again | left for a person |
| reject, no search | same without the search | left for a person |
| clear | queue API: remove from the queue only, no blocklist, no search; the torrent keeps seeding | same |
| leave | nothing; counted for a person | |

A keep-seeding torrent is private, force-started, in category `private`, or
grabbed from C411 or IPTorrents. A blocklisted torrent left in the client
comes back as a `failed` queue item, so the pass never rejects one: a person
removes and blocklists it once the tracker's seeding rule is met.

Safety rules, each tested in CI:

- An import lands only on items without a file, re-read right before the
  command: an import onto an item with a file is an upgrade, which deletes
  the old file for good (the recycle bin is empty). It counts only for the
  items that have a file after the command.
- The pass never calls `episodefile`, `moviefile`, rename, series or film
  edits or deletes, quality profiles or root folders. Profiles, the anime
  root folder and the edition pins are only read.
- After a clear the torrent must still be in qBittorrent; after a reject the
  pass deletes what the app left only under `save_root` (`/data/torrents/`).
- Before acting for an owner it checks `enableCompletedDownloadHandling`,
  `autoRedownloadFailed` and `autoRedownloadFailedFromInteractiveSearch`
  (any off: no action), `copyUsingHardlinks` and the `HD-Kids-FR` and pin
  profiles (any off or missing: no import). Each fails the run naming it.
- At most 3 imports and 5 removals per run (`max_imports`, `max_removals`),
  the oldest completions first, and no further download after 200 seconds;
  the rest come next run.

To keep a download out of the pass, give its torrent any tag.

Read a run (read-only):

```sh
kubectl -n theater logs -l app.kubernetes.io/name=qbittorrent-cleanup --tail=40 | grep -E 'import|leave|clear|reject|keep-seeding|empty scan'
```

Expected: one line per blocked download,
`<decision> <downloadId> <owner> <category>: <reason>` (`would <decision>`
with the actions off or `DRY_RUN=1`), a
`WARNING keep-seeding <downloadId> <owner>: would reject (<reason>)` before a
keep-seeding one, and the summary
`imports: blocked <n> (<decision> <n>, ...), imported <n>, rejected <n>, cleared <n>`
(`imports (actions off): ...` with the actions off or `DRY_RUN=1`).
The log names download ids, owners and reasons, never titles or file names.

Each run adds to the push of group `qbittorrent-cleanup`:
`qbittorrent_import_blocked{owner,reason,decision}`,
`qbittorrent_import_handled{owner,action}` (`imported` counts episodes or
films, `rejected` and `cleared` downloads), `qbittorrent_import_actions_enabled`
and `qbittorrent_import_left_age_seconds`, the age of the oldest download
left for a person (not pushed when an owner was unreadable). A run that
acted is an event on the Homelab / Automation timeline,
`<n> blocked imports handled`. After 24 hours left,
[`QBittorrentImportReview`](runbooks/alerts/QBittorrentImportReview.md), a
review alert, lists it.

## Missing searches

Sonarr and Radarr grab what their RSS sync sees (every 15 and 30 minutes),
which is new releases only. Their scheduled tasks hold no search for missing
items, and Wanted -> Missing -> Search All sends every missing item at once,
unbounded. A missing episode or film that was not found when it was added or
last searched stays missing until someone searches it again.

The CronJob `arr-search-missing` (`apps/theater/arr-search-missing.yaml`,
every night at 01:15 UTC) searches them again, a bounded number per night,
through each app's command API. The bounds are `rules.json` in the same
ConfigMap.

| App | Per night | Command |
|---|---|---|
| Radarr | 20 films (`max_items`) | `MoviesSearch`, one film each |
| Sonarr | 100 episodes (`max_items`) | `SeasonSearch` or `EpisodeSearch`, one season each |

Order: never searched first, then the oldest `lastSearchTime`; an item
searched in the last 24 hours (`min_hours_since_search`), in the app's queue,
unmonitored, not aired or (Radarr) not available yet is left out. Sonarr takes
seasons in the order of their first such episode. A season with no file yet
whose missing episodes are all due gets one `SeasonSearch`, so packs are
found; any other season, and an anime season of more than 50 episodes, gets
`EpisodeSearch` on its due episodes, at most 50 per command, the same unit as
[Anime batches](#anime-batches). A season search counts its missing episodes
against the 100; one larger than what is left waits for the next night,
unless it is the night's first. Each command is sent after the previous one
ended, at most 10 minutes each and 50 minutes in all.

At 100 episodes, of which at most 50 per command, a night costs Nyaa at most
about 2 queries per anime episode per title, well inside its 3000 a day
([Anime indexer](#anime-indexer)). C411 is never searched: Sonarr and Radarr
have its automatic search off ([Indexers](#indexers)).

The night is skipped when:

| Rule | Skip when |
|---|---|
| queue | more than 20 qBittorrent torrents in `queuedDL` (`max_queued`) |
| disk | used + what incomplete torrents still need + the night's estimate (20 x 10 GB + 100 x 1.5 GB, `estimate_gb`) reaches 85 % of `/data`, as Radarr's `diskspace` reports it |

An app is skipped when its queue (`queue/status`) holds more than
`max_queue` records (Radarr 20, Sonarr 200; one record per episode), or when
every indexer with automatic search is backed off. Back-off is read from the
app's `IndexerStatusCheck` and `IndexerLongTermStatusCheck` health checks,
as in the anime gate. An indexer already backed off when the run starts is
left to the app, which does not search it. One that backs off during the run,
such as Nyaa at its daily limit, stops that app's searches for the night.

Check the last run (read-only):

```sh
kubectl -n theater logs -l app.kubernetes.io/name=arr-search-missing --tail=30
```

Expected: one line per search (`search <app> <command> <target>: <n> item(s)`),
then per app
`<app>: missing <n>, queue <n>, searched <n> in <n> planned command(s)`, or a
`skipped: <rule>` or `<app>: skipped, ...` line. The log names ids, never
titles.

Each run is an event on the Homelab / Automation timeline,
`missing search: <n> episodes, <n> films` or
`missing search skipped: <rule>` (Pushgateway group
`arr-search-missing-event`). A failed run is `KubeJobFailed` (INFO); the Job
does not retry (a retry would get a fresh budget and exceed the night's
bound), and the next night runs as usual.

Dry run, read-only, from the Mac over the tailnet, as for
[Stale downloads](#stale-downloads): it sends only `GET` requests and the
qBittorrent login, logs each search it would send with `would`, and pushes
nothing.

```sh
cd "$(mktemp -d)"
for s in qbittorrent:8080 sonarr:8989 radarr:7878; do
  kubectl -n theater port-forward "svc/${s%%:*}" "${s##*:}" > /dev/null 2>&1 &
done
yq '.data["search.py"] | select(. != null)' ~/repos/homelab/apps/theater/arr-search-missing.yaml > search.py
yq '.data["rules.json"] | select(. != null)' ~/repos/homelab/apps/theater/arr-search-missing.yaml \
  | sed -E 's#http://[a-z]+\.theater\.svc\.cluster\.local:#http://127.0.0.1:#' > rules.json
key() { kubectl -n theater exec "deploy/$1" -c "$1" -- \
  sed -n 's:.*<ApiKey>\(.*\)</ApiKey>.*:\1:p' /config/config.xml; }
export SONARR_API_KEY=$(key sonarr) RADARR_API_KEY=$(key radarr)
export QBITTORRENT_USER=$(kubectl -n theater get secret lazylibrarian -o jsonpath='{.data.QBITTORRENT_USER}' | base64 -d)
export QBITTORRENT_PASS=$(kubectl -n theater get secret lazylibrarian -o jsonpath='{.data.QBITTORRENT_PASS}' | base64 -d)
QBITTORRENT_URL=http://127.0.0.1:8080 RULES=rules.json DRY_RUN=1 python3 search.py
kill $(jobs -p)
```

Expected: the `would search` lines and the `dry run: <app>: ...` summaries,
or the skip lines, exit 0.

## Why it is like this

- One oauth2-proxy routing by path, not one per app or Gateway external
  auth: the apps share one host and URL bases, the Gateway API version here
  has no external-auth filter, and an Envoy filter injected into Cilium's
  Gateway would break on Cilium upgrades. The apps keep Forms login rather
  than `External` auth so their local admin stays usable as break-glass.
- Private torrents are force-started by a CronJob because qBittorrent has no
  per-category queue limit. The alternative, removing the global queue, would
  keep every public seed active.
- Slow torrents do not count, and the total cap (30) is above the download
  cap (10): on 2026-12-06 ten dead book torrents with no seeds held all ten
  slots for days and every other download waited. Uncounting slow torrents
  alone is not enough, because libtorrent still counts them against the total
  cap. Uploads stay at 10, so most public seeds remain queued.
- Global speed and connection caps: on 2026-12-06 the unblocked queue pulled
  about 100 MB/s, and minutes later every node and the NAS dropped off the
  LAN (#2247). The caps keep qBittorrent's load on its node's NIC well below
  that. On 2026-12-10 the LAN went down again after 5 hours at about
  40 MB/s and 33k packets/s on the node, inside the 40 MiB/s cap. The caps
  went down to 10 MiB/s down, 5 MiB/s up and 150 connections (30 per torrent).
  With flow control off on the nodes (#2247), the caps were raised in
  15-minute steps on 2026-12-11: 40, 60 and 80 MiB/s with 200 connections,
  then 80 MiB/s with 350. Through 80 MiB/s with 200 connections, no node
  logged a transmit timeout or a link drop, and the NAS, router and Gateway
  kept answering. Download averaged 32-34 MiB/s at every cap, with peaks
  near 50 MiB/s: the swarms limited it, not the caps or the LAN. 350
  connections did not raise it. The caps were set one step below the
  highest safe one, 60 MiB/s with 200 connections. Later that day
  homelab-w-1 dropped off the LAN again (no ping, no Talos API) after 36
  minutes at 35-46 MiB/s and 35-46k packets/s on the node: the 15-minute
  steps were too short to show it. The download cap went down to 20 MiB/s
  (#2514), about half the packet rate of every drop so far, for weeks nobody
  watches. Under these higher caps qBittorrent stalled (below) minutes after
  every restart, also with the public seeds stopped. Back at the 2026-12-10
  values (10 MiB/s down, 5 MiB/s up, 150 connections, 30 per torrent) it ran
  30 minutes at the cap at 0.2-0.5 cores without a stall (#2522), so those
  are the caps again. Which of the four values matters is not known.
  On 2026-12-23 the connection caps went to 350 (50 per torrent) for a
  1-2 day test, so inbound peers fit; the speed caps stayed (#2461).
- Download stalls are restarted by a watchdog; no setting is proven to fix
  them. In the stalls of 2026-12-11 the share had nothing to write and no
  task waited on I/O, so the disk I/O mode is not the cause. The same caps
  held at full speed between them, and the 2026-12-10 caps stopped them
  recurring (above). The watchdog judges by
  the bytes that arrive, not by qBittorrent's reported rate, which lagged
  the stall by about 6 minutes. Connected seeds were dropped from the rule
  on 2026-12-11: a stall kept 10 of 11 downloads listing a seed. The
  container's CPU joined the bytes the same day (#2520), so a session that
  is slow but healthy is not restarted: every stall that day ran at
  0.84-1.21 cores, slow downloads in the 4 days before at 0.17 at most, and
  any threshold from 0.2 to 0.9 cores gave the same verdicts on that day's
  checks; 0.5 sits between the two. The cost is that a stall that leaves
  the CPU idle is neither restarted nor paged. The busiest thread was
  rejected as the measure (the core was spread over about ten threads), and
  so was Prometheus as the CPU source (a new network path, and recovery
  would depend on monitoring). A tighter liveness probe would restart only
  stalls that also hang the WebUI.
- qBittorrent's preferences are applied through the WebUI API by the existing
  10-minute CronJob, not written into `qBittorrent.conf` by an init container
  or set by a PostSync Job. The config file's keys changed names and units
  between 4.x and 5.x, a change there needs a restart, and qBittorrent rewrites
  the file on exit; a PostSync Job that fails fails the `theater` sync and
  triggers the automatic rollback. The API names are the ones the check above
  reads. The default save path is not managed: categories save relative to it,
  so resetting it would move every torrent on the share again.
- Stale downloads are removed by a small script in git, not Decluttarr,
  Cleanuparr or qbit_manage. On 2026-12-06 LazyLibrarian owned every dead
  download, and Decluttarr does not support it; Cleanuparr does, but keeps its
  settings in its own database behind a web UI, a stateful service for a few of
  its features; qbit_manage cannot blocklist a release in the app that grabbed
  it. The protections (category `private`, tags as the mark of a manual add,
  `movies-editions`, `films-4k`) are specific to this setup and tested in CI. The
  thresholds count active time, so a long queue never makes a download stale,
  and the strikes give a download started again after days in the queue at
  least 50 minutes to move. Sonarr's and Radarr's own failed-download handling
  stays: it is the "search again" step, but it only warns on `metaDL` and
  `stalledDL`. LazyLibrarian's own aborts stay too: `TASK_AGE` (2 hours
  without progress above 0 %) acts before the cleanup's 6 hours with the same
  outcome, but `STALL_AGE` (72 hours at 0 %) counts from the snatch, queued
  time included, which is why the cleanup does not rely on it.
- What stale means: 1 hour without metadata, because a magnet with any
  reachable peer gets its metadata in minutes and the hour leaves room for DHT
  bootstrap after a restart (Decluttarr's default acts after 30 minutes); 6
  hours without data, long enough to ride out a tracker or seeder that is
  briefly away and short enough to replace a dead release the same day. Slow
  torrents no longer take a download slot, so a longer wait costs little.
  Strikes are qBittorrent tags, so they survive job runs and restarts without
  a volume and show in the UI. At most 10 removals a run, the size of the
  2026-12-06 jam, bounds a wrong rule. No strikes while qBittorrent moves no
  data at all: during a WAN outage it keeps reporting `firewalled`, and every
  started download would look stalled; the forced private seeds keep the
  upload above 0 whenever the WAN is up.
- The stuck-queue signal comes from the cleanup's pushes, not a qBittorrent
  exporter: the cleanup already reads the transfer state and every torrent,
  and an exporter would be one more image and Deployment for one alert. It is
  a review alert after 12 hours, twice the stalled threshold: by then the
  cleanup has had a full round, so the cause is one it does not handle, and
  nothing a user sees breaks within days. Not INFO, which is for what
  automation handles.
- Blocked imports are a second pass of the cleanup, not a sibling job: the
  cleanup already logs in to qBittorrent, reads every queue, holds the keys
  and has the network rules; a second job would read the same queues and
  write the same items. It imports only by ids from the app's own scan of
  the download, onto items without a file, so a wrong name can never replace
  a library file. Ambiguous and anime mappings, kids-profile language gaps,
  edition pins and private seeds are left for a person rather than guessed:
  the review alert after a day costs less than a wrong import. Archives are
  rejected, not extracted: extracting needs a non-free tool in the job and a
  full second copy on the share, and archived video from public trackers is
  often fake. The 60-minute grace is 60 of the apps' own retries. The caps
  (3 imports, 5 removals per run) bound a wrong rule, not normal work: on
  2026-12-08 two downloads were blocked. The switch is a key in `rules.json`,
  not an environment variable, so turning it on is a reviewed pull request
  next to the caps it unlocks; it shipped off and was turned on after a dry
  run on live data. Items left for a person raise a review alert after a
  day, not INFO, which is for what automation handles, and not a page:
  nothing a user sees breaks. LazyLibrarian is only observed: its
  postprocessor already fails what it cannot match.
- A complete torrent never holds a download slot: libtorrent counts seeds
  against the upload cap (10) and downloads against the download cap (10),
  both inside the total cap (30), and force-started seeds are outside the
  queue. A blocked import costs the missing item and its re-search, not
  qBittorrent throughput, so the pass leaves seeding alone.

- TRaSH profiles by `trash_id`, not hand-built: the guides maintain the release
  group tiers and scores, and recyclarr re-applies them nightly. The alternative,
  custom profiles in the UI, drifts and is not in git.
- The x264 and multichannel-audio preferences are score overrides on TRaSH
  custom formats, not custom formats of our own: TRaSH keeps maintaining the
  matching rules, and the deviation is a few lines in git.
- Two profiles for films and live-action series: one per audio need.
  Per-title choice stays manual because "animated" is not the same as "for
  children" and a bulk rule would get it wrong.
- Anime is a series type in the same Sonarr with its own profile, not a
  second Sonarr: Bazarr connects to one Sonarr only, and a second instance
  needs its own database, volume and Prowlarr application.
- `Anime` is TRaSH's anime profile with TRaSH's French anime scores: it brings
  the anime group tiers and rejects dubs. TRaSH `[French MULTi.VO]` has the
  language rules but no anime tiers and ranks 1080p above MULTi; TRaSH anime
  as published rejects `VOSTFR` and ignores French audio.
- MULTi over resolution (one quality group, `Language: Original + French`
  2000): Sonarr ranks quality before score, so only one group lets a MULTi DVD
  rip beat a Japanese-only Blu-ray; older series exist only on DVD. Splitting
  the group turns it the other way.
- Upgrade step 100: a version, streaming or resolution difference alone (at
  most 89 points) does not replace a file, a better group tier does. Every
  upgrade leaves the old torrent seeding and costs its size again.
- Lower Blu-ray and HDTV size minimums: a 24-minute anime encode is often under
  1.2 GB, and Sonarr reads a fansub name with a resolution and no source as
  HDTV, so the `series` minimums reject most anime releases.
- Nyaa.si is the one anime indexer: French fansub groups and English groups
  both publish there. Anime Tosho mostly mirrors Nyaa, AniDex and Tokyo
  Toshokan and would double every query; Tokyo Toshokan, AniDex, nekoBT, Shana
  Project and SubsPlease carry fewer French releases. Prowlarr defines no
  public French anime tracker; World-torrent, already there, has French MULTi
  anime, and C411 stays Interactive Search only. The 3000-query limit covers a
  250-episode season run (about 1000 queries) on top of RSS.
- Multi Languages on the two French trackers only: on Nyaa, English
  `[Multi-Sub]` tags would make a Japanese-only release score 2000 as MULTi
  and stop upgrades on a file with no French audio. A French `MULTi` release
  on Nyaa ranks by its French group tier instead and is replaced when a
  recognised MULTi release appears.
- A separate root folder and Plex library for anime, not anime inside
  `TV Shows`: long anime need TheTVDB ordering to match the season and
  episode numbers Sonarr writes, while `TV Shows` uses TMDB ordering, whose
  seasons differ; and the household gets one place to browse anime. The
  Watchlist picks its folder by path because with two root folders their
  order would decide.
- Anime is searched season by season behind a gate, not with the search on
  add: qBittorrent runs 10 downloads and queues the rest, and a season search
  grabs one torrent per episode within minutes, so a whole series at once
  would put every household grab behind it. The disk is not the limit (the
  candidate series are under 2 TB, the share has over 10 TB below 85 %); the
  queue and Nyaa's daily query limit are.
- Releases from Interactive Search and manga packs are chosen by tested rules
  (`scripts/media_pick.py`), not by judgement, so the choice is the same on
  every run and reviewable.
- Bazarr's subtitle language follows the quality profile through a tag, so
  choosing `HD-Kids-FR` for a title is the only per-title decision. Its
  settings are applied through the API rather than kept in a file because
  Bazarr stores profiles in its database. SQLite, not CloudNativePG: the
  database holds nothing that is not rebuilt from git and from Sonarr and
  Radarr, apart from the download history.
- The 4K films have no Radarr of their own: Radarr tracks one file per film,
  so a 4K copy next to the 1080p one needs a second instance, with its
  database, profiles and Seerr wiring, for a set that does not change. Their
  qBittorrent category is listed in `protected_categories` rather than left
  without an owner, so giving it an owner later fails the rules instead of
  letting the cleanup remove a download placed by hand.
- Private trackers are automatic for freeleech only: a freeleech download does
  not count against the ratio, any other automatic grab can. Without a
  freeleech filter the tracker stays manual. Public indexers carry the rest of
  the automatic search.
- Missing items are searched again by a CronJob of our own, not by Search All
  on a schedule or an extra app: Search All sends every missing item at once
  (over 10,000 episodes), which hits the indexers' limits and fills the queue
  in one go, and a third-party searcher would be one more app with the API
  keys. The CronJob reuses the queue and back-off rules of the anime gate and
  the cleanup's credentials and image. It keeps no state: the apps'
  `lastSearchTime` gives the order, so a failed night repeats nothing.
  The Job never retries: each pod has its own budget, so a retry would
  search the next batch and exceed the per-night bound.
