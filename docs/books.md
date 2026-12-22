# Books

Namespace `books`, manifests in `apps/books/`, Argo CD Application `books`.
Acquisition (LazyLibrarian) runs in `theater`, see [Acquisition](#acquisition).

| App | URL | Purpose |
|---|---|---|
| Audiobookshelf | https://audiobooks.lilalala.com | Audiobooks and podcasts, and the ebooks to browse and read (read-only); Android and iOS apps |
| Calibre-Web Automated | https://read.lilalala.com | The ebook library: read in the browser, OPDS, Kobo and KOReader sync |
| Grimmory (on trial, #2765) | https://library.lilalala.com | The ebooks by author and series, read in the browser; read-only ([below](#grimmory)) |
| Komga (on trial, #2798) | https://comics.lilalala.com | Manga and comics reader over the CBZ and CBR books; read-only ([below](#komga)) |

## Storage

The library is on the TrueNAS share `192.168.1.228:/mnt/homelab/k8s/nfs`,
next to `media/` and `torrents/`, as an inline NFS volume in each Deployment
(like the theater apps). Pods mount subdirectories of `books/`:

| Directory | Used by |
|---|---|
| `books/audiobooks` | Audiobookshelf library "Audiobooks" (`/audiobooks`) |
| `books/podcasts` | Audiobookshelf library "Podcasts" (`/podcasts`) |
| `books/ebooks` | The Calibre library of Calibre-Web Automated (`/calibre-library`, `metadata.db` included); Audiobookshelf library "Ebooks" (`/ebooks`, read-only); Grimmory and Komga (`/books/ebooks`, read-only) |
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

## Grimmory

Grimmory (`apps/books/grimmory.yaml`) is on trial (#2765) as a second
browser over the ebook files: authors, series, a reader in the browser.
Calibre-Web Automated and Audiobookshelf stay as they are; audiobooks are
only in Audiobookshelf.

Read-only by construction:

- The NFS volume and its one mount, `books/ebooks`, are `readOnly`: the
  kernel refuses every write, metadata included.
- `DISK_TYPE=NETWORK` turns off delete, move and rename in the UI.
- The BookDrop folder is an `emptyDir` that nothing writes to.

One pod, Deployment `grimmory`: Grimmory and MariaDB 11.8 as a native
sidecar, listening on `127.0.0.1` only. PVC `grimmory` (iSCSI) holds
`mariadb/`, `data/` (covers, thumbnails) and `secrets/`. On the first start
the init container `prepare` writes three random passwords there, never in
git or in a log: `secrets/root/ROOT_PASSWORD` (MariaDB `root`, mounted only
into the `mariadb` sidecar), `secrets/db/DATABASE_PASSWORD` (MariaDB user
`grimmory`) and `secrets/admin/ADMIN_PASSWORD` (Grimmory's local `admin`).

Until it has an account, Grimmory lets anyone create the first admin
(`POST /api/v1/setup`). The container's `postStart` hook creates `admin`
with the generated password before the pod turns Ready, so the Gateway never
routes to an open setup. Check (expected `{"data":true,...}`):

```sh
curl -s https://library.lilalala.com/api/v1/setup/status
```

### Login

Grimmory signs in through Keycloak only: https://library.lilalala.com goes
straight to the Keycloak sign-in page. Keycloak client `grimmory` (realm
`homelab`, confidential, PKCE S256, the `groups` scope), created by
`keycloak-realm-settings` from `platform.conf` `proxy_clients`. Only groups
`admins` and `household` get in (`access.conf`); Keycloak refuses anyone
else. Its secret is the one Keycloak generated: no SOPS file holds a
`GRIMMORY_CLIENT_SECRET`, so the Job leaves it as is.

Grimmory keeps its OIDC settings in its database, set as `admin` in
Settings, Authentication:

| Setting | Value |
|---|---|
| OIDC | on, OIDC-only mode on (no local login form on `/`) |
| Provider | name `Keycloak`, issuer URI `https://auth.lilalala.com/realms/homelab`, client ID `grimmory`, scopes `openid profile email groups` |
| Claims | username `preferred_username`, name `name`, e-mail `email`, groups `groups` |
| Client secret | from Keycloak (Clients, grimmory, Credentials) |
| Session | 168 hours |
| Auto-provisioning | on, no linking to local accounts; new accounts get read and download on the Ebooks library |
| Group sync | on every login |

Group mapping (Settings, Authentication, group mappings):

| Keycloak group | Grimmory role | Libraries |
|---|---|---|
| `admins` | admin | Ebooks |
| `household` | read and download; no upload, metadata edit, delete, e-mail, Kobo or KOReader sync | Ebooks |

`GET /api/v1/settings` returns the client secret in clear to any Grimmory
admin: never save or paste that response. To rotate it: Keycloak, realm
`homelab`, Clients, grimmory, Credentials, Regenerate; then Grimmory,
Settings, Authentication, client secret, Save. Check: a private window on
https://library.lilalala.com reaches the Dashboard after the Keycloak
sign-in.

Break-glass: https://library.lilalala.com/login?local=true shows the local
login form despite the OIDC-only mode. Account `admin`, password in the
file `/run/secrets/grimmory-admin/ADMIN_PASSWORD` in the `grimmory`
container; read it over the tailnet and keep it in the password manager:

```sh
kubectl -n books exec deploy/grimmory -c grimmory -- cat /run/secrets/grimmory-admin/ADMIN_PASSWORD
```

### Libraries

| Library | Folder | Holds |
|---|---|---|
| Ebooks | `/books/ebooks` (the Calibre library) | ebooks and manga, with authors, series, languages and tags from the metadata in the files ([Library metadata](#library-metadata)) |

The Audiobooks library was removed: it made one Grimmory book per file of
a multi-file audiobook and listed narrators as authors. Audiobooks stay in
Audiobookshelf, and the `books/audiobooks` mount is gone, so the library
cannot come back by mistake.

The library does not watch its folder: a book added later appears after a
rescan (the library's menu in the sidebar, Re-scan Library, as an admin).

Author pictures and bios come from Audnexus: Authors, select all,
Auto-match. Grimmory keeps them in its database and under `/app/data` on
PVC `grimmory`, never in the book files. Nothing matches new authors on a
schedule: run Auto-match again after an import. Auto-match takes the first
result with the exact name, so check the bios: a namesake gets Unmatch; an
empty page (no picture, no bio) gets a match by hand from the author's
metadata search, where the real page often has a differently spaced name.

### Trial data

Nothing in the PVC is backed up: users, shelves, reading progress and the
scan come back from a rescan of the library. Dropping the trial means
removing `grimmory.yaml` and its lines, then deleting PVC `books/grimmory`
by hand (`Prune=false` keeps it). Keeping it means a database backup first.

## Library metadata

Calibre's `metadata.db` is the source. Calibre-Web reads it; Grimmory reads
the metadata inside the files: the OPF of an EPUB, `ComicInfo.xml` in a
CBZ. A change in Calibre reaches Grimmory only once it is written into the
file.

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
tags in Mealie. Both apps filter on them: Calibre-Web under Categories and
Languages, Grimmory under Categories and Language. New imports get no tag
yet (#2794).

By hand, as an admin in Calibre-Web: the book, Edit metadata, then Tags
(add `EN`, `FR` or `ES`), Language, Series and its number; Save. Then write
it into the EPUB, `<id>` being the Calibre book id:

```sh
kubectl -n books exec deploy/calibre-web -c calibre-web -- s6-setuidgid abc env HOME=/tmp \
  calibredb embed_metadata --only-formats EPUB <id> --with-library /calibre-library
```

`embed_metadata` leaves an older `<opf:meta name="calibre:series">` in
place next to the `<meta>` it writes, and Grimmory reads the older one: a
series that stays wrong in Grimmory after a refresh is that line in the
EPUB's OPF.

`embed_metadata` does not write CBZ files. Grimmory reads a CBZ's series,
author, language and tags only from `ComicInfo.xml` (`Series`, `Number`,
`Writer`, `LanguageISO`, `Genre`); the volumes in the library have one,
and `manga-ingest` writes it into each new volume ([Manga](#manga)).

Grimmory, as `admin`, after a metadata change:

1. Ebooks library menu, Re-scan Library: picks up new, removed and changed
   files. A file that moved to a new folder can be missed on the first
   pass; compare the book count with Calibre's and rescan once more if it
   is short.
2. Settings, Tasks, Refresh Metadata, mode "Replace All Metadata
   (Overwrite Existing)", Run: re-reads the metadata of every file
   (API: `POST /api/v1/tasks/start`, `REFRESH_LIBRARY_METADATA` with
   `updateMetadataFromFiles` and `REPLACE_ALL`).

The task runs in one database transaction: a single value too long for
its column fails it and nothing is saved (the task shows FAILED, the log
names the column). EPUBs converted from MOBI carry a 36-character
`mobi-asin` identifier and Grimmory's ASIN column holds 10, so the ASIN
field is locked on those books (book, Edit metadata, lock icon; or
`PUT /api/v1/books/metadata/toggle-field-locks`). A newly converted book
needs the same lock before the next refresh.

## Komga

Komga (`apps/books/komga.yaml`) is on trial (#2798) as a manga and comics
reader over the Calibre library, to compare its reader with Calibre-Web's.
Calibre-Web Automated stays the library and the source of the metadata.

Read-only by construction:

- The NFS volume and the mount are `readOnly`: the kernel refuses every
  write to `books/ebooks`, metadata included. Komga never writes metadata
  into book files; its edits stay in its own database.
- The library is created with the two options that rewrite files off:
  `convertToCbz` (CBR to CBZ) and `repairExtensions` (renames).
  Deleting a book or a duplicate page from the UI fails on the read-only
  mount.

Deployment `komga`, PVC `komga` (iSCSI): `config/` (the SQLite databases,
thumbnails and search index) and `secrets/admin/ADMIN_PASSWORD`, the local
admin's password, which the init container `prepare` writes once, never in
git or in a log.

Until it has a user, Komga lets anyone claim it as admin
(`POST /api/v1/claim`). The container's `postStart` hook claims it as
`admin@komga.invalid` with that password before the pod turns Ready, so the
Gateway never routes to an unclaimed server. Check (expected
`{"isClaimed":true}`):

```sh
curl -s https://comics.lilalala.com/api/v1/claim
```

### Login

Keycloak client `komga` (realm `homelab`, confidential, the `groups`
scope), created by `keycloak-realm-settings` from `platform.conf`
`proxy_clients`, without PKCE (`no_pkce_clients`): Komga's Spring Security
sends PKCE for public clients only. Its secret is `client-secret` in
`platform/secrets/komga-sso.sops.yaml`, in Secret `books/komga-oidc` for
Komga and `keycloak/keycloak-komga-client` for the Job. Only groups `admins`
and `household` get in (`access.conf`); Keycloak refuses anyone else.

The login page has a Keycloak button and Komga's own form. Komga matches the
Keycloak account's verified e-mail to a Komga user and creates one on the
first login (`KOMGA_OAUTH2ACCOUNTCREATION`), with read and download on every
library. Keycloak groups do not map to Komga roles: to make an account admin,
sign in as `admin@komga.invalid` (Server, Users). That local form is the
break-glass login; read the password over the tailnet and keep it in the
password manager:

```sh
kubectl -n books exec deploy/komga -- cat /run/secrets/komga-admin/ADMIN_PASSWORD
```

The actuator endpoints that would show the client secret, memory or request
headers to a Komga admin (`env`, `configprops`, `heapdump`, `httpexchanges`)
and `shutdown` are not exposed.

### Library and series

One library, "Comics", over `/books/ebooks`: CBZ and CBR only, so the
EPUB and PDF ebooks stay out (both are a switch in the library's settings).
It is rescanned every 6 hours.

Komga makes one series per folder and does not merge folders. The Calibre
layout, `<Author>/<Title> (<id>)/<file>.cbz`, gives one series per volume:
`ComicInfo.xml` names each one after its series (`Series`, `Number`,
`LanguageISO`), but a series of 25 volumes stays 25 series of one book.
Komga groups volumes into a series only when they share a folder,
`<Series>/<volume>.cbz` (one folder per series and language). Calibre
cannot keep its library that way, so that layout would be a second tree
outside it.

### Trial data

Nothing in the PVC is backed up: users, reading progress and the scan come
back from a rescan and a first login. Dropping the trial means removing
`komga.yaml` and its lines, then deleting PVC `books/komga` by hand
(`Prune=false` keeps it). Keeping it means a backup first.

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
   copy, then renames it into `books/ingest` as
   `<series>, Vol. <n> - <author>.cbz` (`Tome <n>` for French).
   Calibre-Web Automated imports it and keeps the CBZ as it is.

The metadata in the copy:

| Format | Written | Read by |
|---|---|---|
| CBZ | ComicBookInfo ZIP comment: series, volume, title, language, author | Calibre |
| CBZ | `ComicInfo.xml` at the root, replacing any older one: `Title`, `Series`, `Number`, `Writer` (`First Last`), `Genre` (the tag `EN` or `FR`), `LanguageISO` | Grimmory, Komga |
| EPUB | `calibre:series`, `calibre:series_index` and `dc:language` in the OPF | Calibre, Grimmory |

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
- CBZ is not converted: Calibre-Web reads it in the browser, and a
  conversion costs minutes of CPU per volume within the 2 GiB limit.
  Import copies are off because manga would fill the 10 Gi config volume
  and send every volume to S3 a second time. CBZ is left out of the backup
  because it is re-downloadable; the alternative, backing it up, adds tens
  of GB of images to `books/configs`.

- One `books` namespace for the book apps: they share the library and its
  NFS volume. The alternative, adding them to `theater`, would mix two
  unrelated stacks in one Application.
- The NFS volume mounts the share root and pods narrow it with `subPath`,
  because the export is known to work at that path (the theater apps use it).
  Inline rather than a PV, like the theater apps; the NFS hardening
  (#721) moves both to the `infrastructure/nfs-storage/` PVCs.
