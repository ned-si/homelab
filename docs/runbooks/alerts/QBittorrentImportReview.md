# QBittorrentImportReview

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/arr-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/arr-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

The import pass of the CronJob `theater/qbittorrent-cleanup` has left a
complete download for a person for over 24 hours, then 30 minutes of
`for`: Sonarr or Radarr did not import it and the pass would neither import
nor reject it, or LazyLibrarian never processed it. The episode, film or
book is missing from the library meanwhile, and the app searches nothing
else for it while the download is queued. The decision table is in
[theater.md: Blocked imports](../../theater.md#blocked-imports).

## Confirm

```sh
q 'qbittorrent_import_left_age_seconds{job="qbittorrent-cleanup"}'
q 'qbittorrent_import_blocked{job="qbittorrent-cleanup", decision="leave"} > 0'
kubectl -n theater logs -l app.kubernetes.io/name=qbittorrent-cleanup --tail=40 \
  | grep -E '^(would )?leave |keep-seeding|empty scan'
```

Expected while it fires: an age over 86400, one series per owner and
reason left, and one line per download:
`[would ]leave <downloadId> <owner> <category>: <reason>`, with a
`WARNING keep-seeding <downloadId> <owner>: would reject (<reason>)` line
before each keep-seeding one.

Find the queue item of a download id (Sonarr; for Radarr use `radarr`,
port `7878` and `.movieId`). The output can hold release names: it stays in
your terminal.

```sh
D=<downloadId>
kubectl -n theater exec deploy/sonarr -c sonarr -- sh -c '
  K=$(sed -n "s:.*<ApiKey>\(.*\)</ApiKey>.*:\1:p" /config/config.xml)
  curl -s -m 30 -H "X-Api-Key: $K" "http://127.0.0.1:8989/arr/sonarr/api/v3/queue?pageSize=1000"' \
  | jq -r --arg d "$D" '.records[] | select(.downloadId == $d)
      | [.id, .seriesId, .episodeId, .trackedDownloadState, ([.statusMessages[].messages[]] | join("; "))] | @tsv'
```

Expected: one line per queue record, with the app's messages.

## Fix

Work in the app's queue (`https://theater.lilalala.com/arr/sonarr`,
`/arr/radarr`, Activity, Queue). Interactive Import there maps files by
hand; Remove with "Remove from client" and "Blocklist" replaces the release
and the app searches again. By reason:

1. `environment`: the share is at fault, not the release. Check `/data`
   (`kubectl -n theater exec deploy/radarr -c radarr -- df -k /data`, under
   85 %) and the path in the app's message; once fixed, the app imports on
   its next check.
2. `edition-pin`: the film's pin profile decides the edition. Check the
   file's runtime against the pinned cut
   ([Editions](../../theater.md#editions)); import it by hand when it is
   that cut, else remove with blocklist.
3. `ambiguous`: two files for one episode or film. Interactive Import,
   pick the right file for each item, skip the other.
4. `anime-mismatch`: the release numbers its episodes differently from
   Sonarr. Interactive Import, map each file to its episode; a release
   that holds other episodes: remove with blocklist.
5. `kids-fr-language`: the release name does not show French. Check the
   audio tracks of the file (its path is in the torrent's folder under
   `/data/torrents/`):

   ```sh
   kubectl -n theater exec deploy/radarr -c radarr -- /app/bin/ffprobe -v error \
     -select_streams a -show_entries stream_tags=language -of csv=p=0 "<path>"
   ```

   Expected: one language code per audio track. `fre` or `fra` present:
   import by hand; absent: remove with blocklist.
6. `keep-seeding`: a private or force-started torrent the pass would have
   rejected (the logged reason). Once the tracker's seeding rule is met,
   remove it in the queue with "Remove from client" and "Blocklist"; never
   before.
7. `unknown`: read the app's message. An `empty scan` warning right after
   a restart of the app clears on its own within a few runs. Otherwise
   import by hand or remove with blocklist.
8. `ll-unprocessed`: LazyLibrarian's postprocessor has not run for an hour.
   Check its log
   (`kubectl -n theater logs deploy/lazylibrarian -c lazylibrarian --tail=50`)
   and run it once:

   ```sh
   kubectl -n theater exec deploy/lazylibrarian -c lazylibrarian -- sh -c '
     K=$(sed -n "s/^api_key *= *//p" /config/config.ini)
     curl -s -m 180 -o /dev/null -w "%{http_code}\n" "http://127.0.0.1:5299/arr/lazylibrarian/api?apikey=$K&cmd=forceProcess"'
   ```

   Expected: `200`. The rows turn `Processed` or `Failed` within minutes.

To keep a download out of the pass instead, give its torrent any tag in
qBittorrent; it is no longer counted.

## Resolved when

The download is imported, removed or tagged, and the next run pushes a
smaller age; the alert clears at that push.

## Links

- [theater.md: Blocked imports](../../theater.md#blocked-imports)
- [books.md: Acquisition](../../books.md#acquisition)
- [QBittorrentCleanupStale](QBittorrentCleanupStale.md)
- [`apps/theater/qbittorrent-cleanup.yaml`](../../../apps/theater/qbittorrent-cleanup.yaml)
