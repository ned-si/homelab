# Books

Namespace `books`, manifests in `apps/books/`, Argo CD Application `books`.
Acquisition (LazyLibrarian) runs in `theater`, see [Acquisition](#acquisition).

| App | URL | Purpose |
|---|---|---|
| Audiobookshelf | https://audiobooks.lilalala.com | Audiobooks and podcasts, and the ebooks to browse and read (read-only); Android and iOS apps |
| Calibre-Web Automated | https://read.lilalala.com | The ebook library: read in the browser, OPDS, Kobo and KOReader sync |

## Storage

The library is on the TrueNAS share `192.168.1.228:/mnt/homelab/k8s/nfs`,
next to `media/` and `torrents/`, as an inline NFS volume in each Deployment
(like the theater apps). Pods mount subdirectories of `books/`:

| Directory | Used by |
|---|---|
| `books/audiobooks` | Audiobookshelf library "Audiobooks" (`/audiobooks`) |
| `books/podcasts` | Audiobookshelf library "Podcasts" (`/podcasts`) |
| `books/ebooks` | The Calibre library of Calibre-Web Automated (`/calibre-library`, `metadata.db` included); Audiobookshelf library "Ebooks" (`/ebooks`, read-only) |
| `books/ingest` | Calibre-Web Automated drop folder (`/cwa-book-ingest`): files put here are imported into the library, then deleted |

Every directory belongs to uid 1000, gid 0, like `media/`. The NAS squashes
root, so create a missing one as uid 1000, for example from the Sonarr pod,
which mounts the share at `/data`:

```sh
kubectl -n theater exec deploy/sonarr -- su -s /bin/sh hotio -c 'mkdir -p /data/books/<dir>'
```

App state is on iSCSI: PVC `audiobookshelf-config` holds `config/` (SQLite
database) and `metadata/` (covers, cache, the app's own backups);
`calibre-web-config` holds Calibre-Web's `app.db` (users, settings, shelves),
`cwa.db` (the Automated settings) and `processed_books/` (copies of earlier
imports; new imports are no longer copied there).

The init container `default-role` sets two values in `cwa.db` on every
start, so the settings page cannot turn them back:

| Setting | Value | Effect |
|---|---|---|
| `auto_convert_ignored_formats` | `cbz` | CBZ stays CBZ; other formats are still converted to EPUB |
| `auto_backup_imports` | `0` | No copy of each import in `/config/processed_books` |

Check (expected `cbz|0`):

```sh
kubectl -n books exec deploy/calibre-web -c calibre-web -- \
  sqlite3 /config/cwa.db "SELECT auto_convert_ignored_formats, auto_backup_imports FROM cwa_settings"
```

On the first start `cwa.db` does not exist yet and the values are set on
the next start. If an upgrade renames the table or a column, the update
fails, the init container fails and the pod does not start.

Calibre-Web Automated runs with `NETWORK_SHARE_MODE=true`: the library's
SQLite database is on NFS, so WAL mode is off and the ingest folder is polled.

## Login

Keycloak client `audiobookshelf` (realm `homelab`, confidential), redirect URIs
in `platform/keycloak/realm/clients.conf`. Audiobookshelf keeps its OIDC
settings in its database, so they are set once in Settings, Authentication:

- Issuer URL `https://auth.lilalala.com/realms/homelab`, then Auto-populate.
- Client ID `audiobookshelf`; client secret from Keycloak (Clients,
  audiobookshelf, Credentials).
- Allowed mobile redirect URIs: `audiobookshelf://oauth`.
- Auto register on. New users get the `user` type with upstream's
  defaults: every library, downloads on, no upload, edit or delete, no
  explicit content. Nothing to set per user.

The local `root` account stays as the break-glass login. Its password is in
the operator's password manager.

Mobile apps: the official app (Android; iOS is a full TestFlight beta),
server address `https://audiobooks.lilalala.com`, then "Login with
Keycloak". Third-party apps need their own redirect URI in "Allowed mobile
redirect URIs" for OpenID; only the official one is there.

OPDS and KOReader sync in Calibre-Web Automated use HTTP Basic against the
account's local password, which an OAuth account does not have
([CWA #1269](https://github.com/crocodilestick/Calibre-Web-Automated/issues/1269)),
and Kobo sync is off: SSO users read in the browser or download.

Calibre-Web Automated: Keycloak client `calibre-web` (confidential, redirect
URI `https://read.lilalala.com/login/generic/authorized`). The redirect host
`https://read.lilalala.com` is in its database, set by the init container
`default-role` on every start. The old name `ebooks.lilalala.com` answers a
302 to `read.lilalala.com` until 2027-03-31; Keycloak keeps its redirect URI
until then. Its other OAuth settings are also in its database: Admin, Edit Basic Configuration, Feature
Configuration, Login type "Use OAuth", provider "Generic", metadata URL
`https://auth.lilalala.com/realms/homelab/.well-known/openid-configuration`,
client ID `calibre-web`, client secret from Keycloak, scopes
`openid profile email`. The first OAuth login creates the account with the
default role, which the init container `default-role` sets in `app.db` on
every start: "Allow eBook Viewer" and "Allow Downloads" (role 258), no
admin, upload, edit or delete. It also gives that role to any account with
no rights at all (role 0). Who may log in is decided by the Keycloak groups
alone. Visibility for new users is the default (every sidebar item, no tag
or column restriction). The local `admin` account stays as the break-glass
login; its password is in the operator's password manager. A new image
starts with `admin` / `admin123`: change it before anything else.

### Usage exporter accounts

`usage-exporter` (`platform/usage-exporter/`) reads the library counts for
the household portal with one local account in each app, made by the
operator:

1. Audiobookshelf, Settings, Users: a user `usage-exporter`, type "user",
   access to every library (a book library added later is then counted;
   the exporter keeps only `mediaType` `book` libraries with audio
   tracks, so the Ebooks library is left out), every permission off
   (download, update, delete, upload). Settings, API Keys: a key for that
   user, no expiry (the 180-day rotation of
   [secrets.md](secrets.md#rotation-periods) applies).
2. Calibre-Web, Admin, Add new user: `usage-exporter`, a generated
   password, the Viewer role only (role 256; `default-role` rewrites only
   role 0, so it stays), no download, upload or edit right.
3. `sops edit platform/secrets/usage-exporter.sops.yaml`: the two
   `PENDING-operator` values (`AUDIOBOOKSHELF_API_KEY`,
   `CALIBRE_WEB_PASSWORD`), on a branch. An agent opens the pull request,
   and the `restartedAt` bump of the deployment in a second one once
   `secrets-platform` has synced.
4. `secrets.local.env`: `USAGE_PLEX_TOKEN` (the `plex-token` value),
   `USAGE_AUDIOBOOKSHELF_API_KEY` and `USAGE_CALIBRE_WEB_PASSWORD`, so a
   later full re-seal finds `usage-exporter` complete.

Until then the exporter leaves both sources out
(`usage_source_configured` 0) and the dashboard's Books tiles read "No
data".

## Library metadata

Calibre's `metadata.db` is the source, and Calibre-Web reads it. A
downloaded file carries only the metadata written into it: the OPF of an
EPUB, `ComicInfo.xml` in a CBZ.

Series:

- One series name per universe. A universe found under several series
  names gets one series, named after its main series, and every book of it
  joins: prequels, sequels, side novels, short stories, translations,
  omnibus editions. A universe with one series name keeps it.
- Index: publication order of the original first edition, novels 1, 2,
  3, ... A translation takes the index of its original. A short story takes
  the index of the universe's last novel published in or before its year,
  plus 0.5. An omnibus takes its own publication slot.
- Manga: the series is the text before `, Vol.` or `, Tome`, the index the
  volume number.

Languages: every book has its language set (`eng`, `fra`, `spa`) and the
matching tag `EN`, `FR` or `ES` next to its other tags, like the recipe
tags in Mealie. Calibre-Web filters on them under Categories and
Languages.

The CronJob `calibre-language-tags` (`apps/books/language-tags.yaml`,
namespace `books`, at :27 and :57) keeps the tags in line with the
languages, in one transaction on `metadata.db`. It adds `EN`, `FR` or `ES`
to every book whose language is `eng`, `fra` or `spa` and that lacks the
tag, and removes an `EN`, `FR` or `ES` tag that matches none of the book's
languages, so a French CBZ that Calibre-Web Automated imported as `eng`
loses its `EN` once its language is set to `fra`. A book with no language
keeps its tags; one in another language has none. Check:

```sh
kubectl -n books logs job/$(kubectl -n books get jobs -o name \
  | grep calibre-language-tags | sort | tail -1 | cut -d/ -f2)
```

Expected: `tagged <n>, untagged <m>`, with the count per tag when a
number is not 0, as in `tagged 3 (FR 3), untagged 1 (EN 1)`, then the
genre and series lines below. A failed run is a `KubeJobFailed`, reviewed, never paged.

Genres: every book has one genre tag, `Fiction`, `Non-fiction`,
`Guides & how-to`, `Manga` or `BD & comics`, and kids' books also `Kids`.
Calibre-Web's public magic shelves filter on them, per genre and per
language tag, and show one entry per series and language (below). The file does not tell the genre (a CBZ is a manga or a BD,
and Calibre-Web Automated drops `ComicInfo.xml` on import), so the same
job, in a second transaction, uses the series: a book with no genre tag
whose series' other tagged books all carry the same genre tags, `Kids`
included or all without it, gets those tags. That covers a new volume of
a series already in the library. Any other book without a genre (no
series, the first of its series, or a series whose books disagree) keeps
its tags and its id goes to the log, for a tag by hand (Edit metadata,
Tags). The line: `genre-tagged <n> (<tag> <count>, ...), no genre <m>
(<ids>)`, as in `genre-tagged 2 (Manga 2, Kids 2), no genre 1 (812)`.

Series: in a third transaction, the same job puts the tag `Début de série`
on the volume with the lowest series number of each series and language
tag, ties going to the lowest book id. A book carrying two language tags
counts in both groups, and the books of a series without a language tag
form a group of their own. The job owns the tag: when a lower volume
arrives it moves the tag there, and it removes the tag from every other
book, a standalone or a hand edit included. The tag is visible on the book
page and under Categories, because Calibre-Web cannot hide a tag: a denied
tag hides every book that carries it. Each public magic shelf has the rule
`<genre> AND [<language>] AND (Series is empty OR Tag = Début de série)`,
kept in `app.db` and edited in the UI as an admin (Magic shelves, Edit).
The line: `series entries <k>: tagged <a>, untagged <r>`, as in
`series entries 65: tagged 1, untagged 1`.

By hand, as an admin in Calibre-Web: the book, Edit metadata, then
Language, Series and its number; Save. The job moves the language tag
within half an hour, after `calibredb set_metadata` as well. Then
write it into the EPUB, `<id>` being the Calibre book id:

```sh
kubectl -n books exec deploy/calibre-web -c calibre-web -- s6-setuidgid abc env HOME=/tmp \
  calibredb embed_metadata --only-formats EPUB <id> --with-library /calibre-library
```

`embed_metadata` does not write CBZ files. A CBZ carries its series,
author, language and tags in `ComicInfo.xml` (`Series`, `Number`,
`Writer`, `LanguageISO`, `Genre`); the volumes in the library have one,
`manga-ingest` does not write it yet (#2795).

## Acquisition

LazyLibrarian (`apps/theater/lazylibrarian.yaml`, namespace `theater`) at
https://theater.lilalala.com/arr/lazylibrarian. Readarr is retired upstream,
so it is the book counterpart of Sonarr and Radarr. It sits in `theater`
with qBittorrent and mounts the share root, like the *arr apps.

| Kind | qBittorrent category | Finished files go to |
|---|---|---|
| Ebooks | `ebooks` | `books/ingest`, imported by Calibre-Web Automated |
| Audiobooks | `audiobooks` | `books/audiobooks`, the Audiobookshelf library |
| Manga (by hand, [below](#manga)) | `manga` | `books/ingest`, copied by `manga-ingest` |

An init container writes the paths, the qBittorrent connection, the login and
the API key into `config.ini` on every start, from the ConfigMap
`lazylibrarian-config` and the Secret `lazylibrarian`
(`apps/secrets/lazylibrarian.sops.yaml`). The rest (wanted authors, metadata
sources) is set in the UI.

Languages: English, French and Spanish (`imp_preflang`). Each book has its
own language (`BookLang`, the language of its Hardcover edition), but
LazyLibrarian checks releases only against the global list. The
preprocessor `lang-guard.py` (same ConfigMap) closes that gap: it fails a
download whose release name, or EPUB `dc:language`, shows another language
than the book's, and LazyLibrarian searches again. Its verdict is in the
LazyLibrarian log (`lang-guard:`).

Dead downloads (no metadata for 1 hour or no data for 6 hours of active time)
are removed by the CronJob `qbittorrent-cleanup`
([theater.md](theater.md#stale-downloads)) when LazyLibrarian's download
history (`getHistory`) has them `Snatched`. It deletes the torrent with its
files in qBittorrent. LazyLibrarian's postprocessor, every 10 minutes, then
finds no files for the download, marks its rows `Failed` and sets the book
or audiobook back to `Wanted`; the next book search (every 12 hours) runs
again. `blacklist_failed` 1 does not keep that search off the same release
behind Prowlarr. LazyLibrarian matches a failed release by URL, and Prowlarr's
download URL changes on every search. Its fallback match is provider and
title, and LazyLibrarian overwrites the stored title with the torrent name
from qBittorrent. A dead release can therefore loop, as LimeTorrents' did
until it lost the `books` tag ([theater.md](theater.md#indexers)). A
blacklist by infohash is tracked in #2651.
LazyLibrarian's own aborts stay as they are: a download above 0 % that is idle
for 2 hours (`task_age`) is failed by LazyLibrarian first.

Finished downloads that do not match (wrong format, no match, a rejected name)
need nothing from the cleanup: the postprocessor marks their rows `Failed`
and sets the book back to `Wanted` (same blacklist caveat). The cleanup's import
pass ([theater.md](theater.md#blocked-imports)) only counts a complete
`ebooks` or `audiobooks` torrent whose `getHistory` row is still `Snatched`
an hour after completion, as `ll-unprocessed`: the postprocessor is not
running. It sends LazyLibrarian nothing but `getHistory`; after 24 hours
[QBittorrentImportReview](runbooks/alerts/QBittorrentImportReview.md) lists
it.

Indexers come from Prowlarr's application `LazyLibrarian`, which syncs only
indexers tagged `books`. Only public indexers carry that tag
([theater.md](theater.md#indexers)). Check:

```sh
scripts/check-indexers.sh
```

Login: Keycloak through the theater SSO proxy ([theater.md](theater.md#login))
only. LazyLibrarian's own login is off (empty `WebServer.http_pass`); its port
is reachable only from the proxy and Prowlarr, and `/api` still needs the API
key. Break-glass: `kubectl -n theater port-forward deploy/lazylibrarian 5299`
over the tailnet. Its config is backed up nightly by
`theater-config-backup-lazylibrarian` (05:30) to `theater/configs`.

### Manga

Manga volumes are CBZ (or EPUB) books in Calibre-Web, one book per volume
and language. LazyLibrarian does not fetch them: a whole pack per series and
language is found with Prowlarr Interactive Search and added to qBittorrent
by hand. The pack is the one the tested rule `pick_pack` in
`scripts/media_pick.py` returns: a volume range or volume and the language in
the title, then the widest range, the most seeders, the smallest size:

```sh
python3 scripts/media_pick.py pack <prowlarr-search.json> <en|fr> '<series>'
```

It prints the `guid` of the pack to add, or `none`. The torrent gets:

| Field | Value |
|---|---|
| Category | `manga` (saved under `torrents/manga`), `private` for C411 |
| Tag | `manga-en` or `manga-fr`, exactly one |
| Tag, optional | `manga-author:<name>`, the author when the files carry none |

A tagged torrent is never removed by the stale-download cleanup (`tagged`).

The CronJob `manga-ingest` (`apps/theater/manga-ingest.yaml`, namespace
`theater`, at :07 and :37) takes the finished torrents with a language tag
and without `manga-ingested`, oldest first, and handles at most 20 files a
run. For each `.cbz` and `.epub` file it:

1. reads the series, the volume and the author from `ComicInfo.xml`, else
   from the file name (`v01`, `Vol. 1`, `Volume 1`, `T01`, `Tome 01`, the
   series being the text before it);
2. skips the file, with its reason, when there is no volume (`no-volume`,
   which also covers chapter packs), no series (`no-series`), another
   language than the tag in `ComicInfo.xml`, the EPUB's `dc:language` or a
   language word of the release name (`language`; a raw Japanese pack is
   always skipped), or no readable archive (`bad-archive`);
3. copies it to `books/.manga-ingest/tmp/`, writes the metadata into the
   copy (a CBZ gets a ComicBookInfo ZIP comment, an EPUB `calibre:series`,
   `calibre:series_index` and `dc:language` in its OPF), then renames it
   into `books/ingest` as `<series>, Vol. <n> - <author>.cbz`
   (`Tome <n>` for French). Calibre-Web Automated imports it and keeps the
   CBZ as it is.

The seeding file is only read. The state per torrent,
`books/.manga-ingest/state/<hash>.json`, records each file `done` or
`skipped:<reason>`, so a volume is copied once; when every file is in it,
the torrent gets the tag `manga-ingested`. A write error stops the run
(`KubeJobFailed`, reviewed, never paged) and the next run retries the file.
The log names hashes, file indexes and reasons, never titles. Check:

```sh
kubectl -n theater logs job/$(kubectl -n theater get jobs -o name \
  | grep manga-ingest | sort | tail -1 | cut -d/ -f2) | tail -1
```

Expected: `torrents <n>, copied <n>, skipped <n> (<reason> <n>, ...), pending <n>`.
A volume still `pending` is copied on the next runs.

## Comic reader

Calibre-Web reads CBZ in the browser with its kthoom reader. Two of its
files are replaced by patched copies from `apps/books/reader/`, mounted
with `subPath` from the ConfigMap `calibre-web-reader`:

| File under `/app/calibre-web-automated/` | Change |
|---|---|
| `cps/templates/readcbr.html` | The viewport allows pinch-zoom (upstream sets `user-scalable=no`) |
| `cps/static/js/kthoom.js` | Only the current page holds a decoded canvas (long strip: the current page and 2 on each side); the other canvases are empty and keep their page's size; sidebar thumbnails load lazily |

Upstream decodes every page into a full-size canvas: a 47-page album at
2400 px needs about 760 MB of canvas, more than a phone tab can hold. The
reader still downloads the whole CBZ before it shows page 1.

`cwa-init` logs `Read-only file system` for the two files on every start
(its `chown -R` of `/app/calibre-web-automated`) and carries on.

`tests/test_calibre_reader.py` holds the CWA tag the copies are based on
and the sha256 of the two upstream files at that tag. When the image is at
another tag, the test fetches the files at that tag from GitHub and fails
if either changed. To re-base:

1. Diff each upstream file between the base tag and the new one:

   ```sh
   f=cps/static/js/kthoom.js   # then cps/templates/readcbr.html
   u=https://raw.githubusercontent.com/crocodilestick/Calibre-Web-Automated
   diff -u <(curl -sS "$u/<base-tag>/$f") <(curl -sS "$u/<new-tag>/$f")
   ```

2. Apply the upstream change to the copy in `apps/books/reader/`.
3. Set `BASE` and `UPSTREAM` in the test to the new tag and to
   `curl -sS "$u/<new-tag>/$f" | shasum -a 256`.
4. On a phone: open a comic, pinch-zoom, turn pages, rotate, switch to
   the long strip and scroll through it.

## Kindle

A Kindle over USB reads AZW3, MOBI and PDF, not EPUB or CBZ. Calibre-Web
converts a book on demand: the book's page, Edit metadata, "Convert from"
the EPUB or CBZ "to" AZW3, Convert book. The job shows under Tasks; when it
is finished, the book's Download menu offers the AZW3, which goes into the
Kindle's `documents` folder. Converting needs the edit right, which only the
local `admin` account has (SSO accounts read and download).

The init container `default-role` sets the converter settings
(`config_calibre` in `app.db`) to `--output-profile generic_eink_hd` on
every start. Check (expected `--output-profile generic_eink_hd`):

```sh
kubectl -n books exec deploy/calibre-web -c calibre-web -- \
  sqlite3 /config/app.db "SELECT config_calibre FROM settings"
```

A manga volume (171 pages, 22 MB CBZ) converts in about 30 s and gives a
60 MB AZW3: one page per image at the source size, landscape spreads split
in two.

## Web-sized pages

The comic reader in the browser downloads the whole CBZ and draws every
page at its own size, so print-size pages are slow and crash phones. A CBZ
in the library therefore has pages of at most 2400 px on the long side and
1.5 MB. A page over either limit is re-encoded as JPEG, quality 80, long
side 2400 px at most, named `.jpg`; other pages, `ComicInfo.xml` and the
ZIP comment stay as they are. 2400 px keeps desktop reading sharp and is
about the height of a Kindle Scribe (2480 px).

- `manga-ingest` writes its copy with web-sized pages; the seeding file is
  the original.
- Any other CBZ in the library (a BD converted by hand, a pack hardlinked
  into `books/ingest`) is web-sized by the job below, run after the import
  with the new book ids in `BOOK_IDS`.

The job is the suspended CronJob `calibre-web-pages`
(`apps/books/web-pages.yaml`), run by hand. It uses the Calibre-Web
Automated image (Pillow, `calibredb`), as uid 1000. For each CBZ in
`metadata.db`, by book id, it:

1. skips the book when its pages are within the limits (`web-sized`), when
   its original is already in `books/originals` (`converted`), when the file
   is missing (`missing`) or not a ZIP (`bad-archive`);
2. takes an online copy of `metadata.db` to
   `books/.web-pages/backups/metadata-<utc>.db`, once per run and after an
   `integrity_check`; the last 7 are kept;
3. writes the web-sized copy to `books/.web-pages/tmp/` and checks its CRCs
   and page count; a page Pillow cannot read skips the book (`bad-page`);
4. moves the original to `books/originals/<author>/<title> (<id>)/`, the
   same path as in the library, then replaces the book's CBZ with
   `calibredb add_format` (it replaces an existing format by default), so
   `metadata.db` has the new size. Calibre names the file itself, with the
   title and author in ASCII: a name with accents comes back renamed
   (`renamed by calibredb` in the log), and the original is kept under the
   new name.

When `calibredb` fails, the original goes back to the file `metadata.db`
names (the new name when calibre renamed it) and the run stops
(`KubeJobFailed`, reviewed, never paged). When `calibredb` moved the book
folder, which `add_format` is not expected to do, the run stops with the
original left in `books/originals` for a person to place. After `calibredb`
exits 0, a failed read of `metadata.db` (a lock, or a journal a writer left
that a read-only reader cannot roll back) is retried for 15 s; when it
still fails, the run stops with the library as `calibredb` left it and the
original in `books/originals`. A run cut short between the move and the
write leaves the original in `books/originals` and the library file
missing or broken; the next run puts the original back first. The log
names book ids, never titles. Settings (environment of the CronJob):

| Variable | Default | Meaning |
|---|---|---|
| `LIMIT` | `10` | Books converted per run; `0` for all |
| `BOOK_IDS` | empty | Only these Calibre book ids (space or comma separated) |
| `DRY_RUN` | `0` | `1` lists what it would convert and writes nothing |
| `TIME_BUDGET` | `21600` | Seconds; no new book is started after it |

Bulk replacement is a risky change: Monday to Friday, during the day. A dry
run, one batch of 10 (the default `LIMIT`), a check of those books in the
reader, then the rest:

```sh
env='.spec.template.spec.containers[0].env[]'
kubectl -n books create job calibre-web-pages-dry --from=cronjob/calibre-web-pages --dry-run=client -o yaml \
  | yq "($env | select(.name == \"DRY_RUN\")).value = \"1\" | ($env | select(.name == \"LIMIT\")).value = \"0\"" \
  | kubectl create -f -
kubectl -n books create job calibre-web-pages-batch1 --from=cronjob/calibre-web-pages
kubectl -n books create job calibre-web-pages-rest --from=cronjob/calibre-web-pages --dry-run=client -o yaml \
  | yq "($env | select(.name == \"LIMIT\")).value = \"0\"" \
  | kubectl create -f -
kubectl -n books logs job/calibre-web-pages-rest | tail -1
```

Expected last line: `books <n>, converted <n> (<MB> MB -> <MB> MB), skipped
<n> (<reason> <n>, ...), pending 0, originals <n> (<GiB> GiB)`; a dry run
says `would convert <n> (<MB> MB)`. `pending` above 0 means `LIMIT` or the
time budget ended the run: run it again. Delete each Job when done
(`kubectl -n books delete job <name>`).

The originals are not backed up, like the CBZ in the library. A book goes
back to its original with `calibredb add_format` of that file, from a pod
with the job's image and mounts.

## Backups

CronJob `books-config-backup-audiobookshelf` (05:10) copies
`audiobookshelf-config` to the restic repository `books/configs`, without
`metadata/cache` and `metadata/logs`; `books-configs-prune` keeps it to the
retention in [backups.md](backups.md). The live SQLite file may be torn in
that copy. Restore from `metadata/backups/*.audiobookshelf`, the consistent
nightly backup the app writes itself (Settings, Backups, Restore).

CronJob `books-config-backup-calibre-web` (05:20) backs up the ebook library
(`books/ebooks`, tag `calibre-library`) without `*.cbz` files, and
`calibre-web-config` (tag `calibre-web`) without `log`, `.cache` and
`processed_books`, to the same repository. `metadata.db` and `app.db` are
live SQLite files and may be torn in a copy; the book files are not. A torn
`metadata.db` is rebuilt from the book folders (Calibre, Library
maintenance, Restore database).

A restored library has the CBZ records in `metadata.db` but not their
files. Re-importing on top would add new records next to them, so restore
in this order:

1. Restore `books/ebooks` and `calibre-web-config` from `books/configs`.
2. In Calibre-Web, books table view: filter on format CBZ, select all,
   delete.
3. Delete `books/.manga-ingest/state/` and remove the tag `manga-ingested`
   from the manga torrents, which still seed; `manga-ingest` copies the
   volumes again.

The audiobook and podcast files are not backed up, like the media library.

## Why it is like this

- Manga through a small CronJob, not a comic manager: LazyLibrarian
  comics, Kapowarr and Mylar3 need a ComicVine account and track single
  issues, which fits volume packs and French editions badly, and each new
  app brings its own database. The series are finished, so there is
  nothing to monitor: one pack per series and language is the unit. The job
  copies rather than hardlinks because it writes the metadata into the file
  and the seeding file must stay as it is.
- CBZ is not converted on import: Calibre-Web reads it in the browser, and
  converting every volume costs CPU and space for files nobody asked for.
  A Kindle copy is converted on demand ([Kindle](#kindle)).
  Import copies are off because manga would fill the 10 Gi config volume
  and send every volume to S3 a second time. CBZ is left out of the backup
  because it is re-downloadable; the alternative, backing it up, adds tens
  of GB of images to `books/configs`.
- Kindle files from Calibre-Web's own converter with the profile
  `generic_eink_hd`: the default profile resizes every comic page to
  584x754, which stretches a manga page about 17 % sideways and drops
  pixels; `generic_eink_hd` keeps each page as it is. The converter
  settings apply to every input format, so comic-only options
  (`--keep-aspect-ratio`, `--right2left`) cannot go there: EPUB
  conversions fail on them. A spread is therefore split left half first,
  the wrong order for a right-to-left manga. Kindle Comic Converter (KCC)
  makes better comic files (full screen, manga order), but its AZW3 and
  MOBI output needs Amazon's Kindle Previewer (Windows and macOS) or the
  discontinued x86 KindleGen, so it cannot run in the arm64 cluster.
- Web-sized copies in the library rather than a second, phone-only format:
  the browser reader opens the library's CBZ and nothing else, and one file
  per book keeps Kindle conversion and downloads the same. The originals
  stay on the NAS, outside the library, so print quality is not lost; the
  alternative, dropping them, saves about 55 GB and leaves a re-download
  as the only way back.

- Comics on phones through a patched Calibre-Web reader rather than an
  OPDS comic app or a second reader: Calibre-Web's OPDS takes a local
  password per person, which bypasses Keycloak, and Komga was dropped
  ([decisions](decisions.md)). The cost is two upstream files to re-base
  when CWA changes them ([Comic reader](#comic-reader)).
- One `books` namespace for the book apps: they share the library and its
  NFS volume. The alternative, adding them to `theater`, would mix two
  unrelated stacks in one Application.
- The NFS volume mounts the share root and pods narrow it with `subPath`,
  because the export is known to work at that path (the theater apps use it).
  Inline rather than a PV, like the theater apps; the NFS hardening
  (#721) moves both to the `infrastructure/nfs-storage/` PVCs.
