# Tasks: anime-manga-library

One pull request per task except the live tasks 6 and 7, in this order,
each `Spec: anime-manga-library#<n>`, from a worktree off `origin/main`,
merged with `scripts/pr-merge.sh` after green CI on a weekday between
08:00 and 21:00Z. Live steps go through the app APIs (the media rules),
one line each in the run's media-changes log, with before and after
snapshots in its local evidence. Titles stay local: pull requests, commits
and docs give counts. Requirement numbers in brackets, acceptance criteria
as AC.

- [x] 1. Sonarr `Anime` profile (#2333), branch `feat/sonarr-anime-profile`,
      title `feat(theater): Sonarr anime profile as code`: the `sonarr` block of
      `apps/theater/recyclarr.yaml` (profile, custom formats, the four
      Blu-ray and HDTV size minimums, [design](design.md#the-anime-profile)), the
      cases in `tests/test_recyclarr.py`, `docs/theater.md` (profiles
      table, deviations, why); `task render`. Before the merge: the
      current scores of `HD-Original` and `HD-Kids-FR` saved from the
      API. Check: AC 1 in CI; after the 06:00 sync (or a manual
      `recyclarr-sync` Job when the brief allows cluster writes), AC 2
      without the Interactive Search part, which follows task 2. [1]
- [x] 2. Anime indexer, folder and Plex library (#2335), branch
      `feat/anime-library`, title `feat(theater): anime indexer, folder
      and Plex library`: `nyaa.si` in `EXPECTED` of
      `scripts/check-indexers.sh`, the root folders chosen by path in
      `apps/theater/arr-import-lists.yaml` with
      `tests/test_arr_import_lists.py`, the Anime section of
      `docs/theater.md` (indexer, Multi Languages, layout, Plex, why);
      `task render`. After the merge, in this order: the NAS directory
      `media/anime` (owner and mode of `media/tv-shows`, needs the brief's
      leave for this one NAS write); Prowlarr `Nyaa.si` (test, then add,
      `cat-id` `0_0`, limits 3000 and 500); Sonarr Multi Languages on
      `World-torrent (Prowlarr)` and `C411 (Prowlarr)` only; the
      Sonarr root folder; Plex `Anime`, its prefs and the shares. Check:
      AC 3, AC 4, then the Interactive Search of AC 2 on one candidate
      episode (no grab). [2, 3, 4.1, 4.2, 4.4]
- [x] 3. Batch gate (#2369), branch `feat/anime-batch-gate`, title
      `feat(theater): gate script for anime batches`:
      `scripts/anime-batch-gate.sh`, `scripts/anime_batch_gate.py`,
      `scripts/media_pick.py`, `tests/test_anime_batch_gate.py`,
      `tests/test_media_pick.py` and their fixtures, the batches part of
      `docs/theater.md` (the per-season loop, the Interactive Search
      rule). Check: AC 5 and the `pick_release` cases of AC 2 in CI; a
      live run prints `go` or named `wait` rules, exit 0 or 1.
      [6.1, 6.2, 6.6]
- [x] 4. Calibre-Web keeps CBZ, backup skips it (#2371), branch
      `feat/calibre-web-cbz`, title `feat(books): keep CBZ in Calibre-Web,
      skip it in backups`: the `cwa.db` update in the `default-role` init
      container of `apps/books/calibre-web.yaml`
      (`auto_convert_ignored_formats`, `auto_backup_imports`),
      `--exclude '*.cbz'` and `--exclude /config/processed_books` in
      `apps/books/backup.yaml`, `docs/books.md` (the restore order),
      `docs/backups.md`;
      `task render`. Merged on a weekday in the daytime (Calibre-Web
      restarts). Check: AC 9. [7.6, 7.7]
- [x] 5. Manga ingest job (#2377), branch `feat/manga-ingest`, title
      `feat(books): ingest manga volumes into Calibre-Web`:
      `apps/theater/manga-ingest.yaml` and its kustomization line, the
      network policy rules, `ci/active-cronjobs.txt`, the `KubeJobFailed`
      `null` line in `tests/alertmanager/routes.txt`,
      `tests/test_manga_ingest.py`, the manga part of `docs/books.md`
      ([design](design.md#the-ingest-job)), schedule `7,37 * * * *`;
      `task render`. From `origin/main`, which has #2321's edits to
      `10-theater.yaml`, `kustomization.yaml` and `ci/active-cronjobs.txt`.
      Needs task 4 merged. Check: AC 8 in CI; after the merge, the first run logs its
      summary line with 0 torrents and exits 0. [7.2-7.5]
- [ ] 6. Anime series in batches (live): pause and ask the orchestrator
      (`send_message`, severity warning) for the confirmed list, the
      sequels and the titles to give the filter label; then per batch: the
      adds ([design](design.md#layout-and-naming)), and per season the
      gate (task 3) then its search
      ([design](design.md#size-disk-and-batches)); the 48-hour
      Interactive Search pass with `pick_release`; the filter label on the
      titles the owner named
      ([design](design.md#plex-libraries-and-shares)). Needs tasks 1 to 3. Check: AC 6 and AC 7 per
      batch, the report's anime lines (AC 12). [3.1, 5, 6]
- [ ] 7. First manga volumes (live): per confirmed title and language,
      one pack chosen by `pick_pack` from a Prowlarr search (first check
      whether Prowlarr returns Nyaa's `Literature  English-translated`
      category name), added with its tags, ingested by the job. Needs
      tasks 3 to 5 and the confirmed list. Check:
      AC 10, the report's manga lines (AC 12). [7.1, 7.3]
- [ ] 8. `Anime (FR)`, only once task 6 has labelled at least one `Anime`
      title (none labelled: skip the task and say so in the close), branch
      `feat/anime-fr-library`, title `feat(theater): French-metadata anime
      library`: the library and its share through the APIs first, then the
      pair `Anime` -> `Anime (FR)` in `rules.json` of
      `apps/theater/plex-label-sync.yaml` with its test case,
      `docs/theater.md`; `task render`. Check: the mirror's next run exits
      0 and labels in `Anime (FR)` every labelled title of `Anime`; the
      French account's share lists `Anime (FR)`. [4.3]
- [ ] 9. Close, branch `docs/anime-manga-close`, title
      `docs(spec): close anime-manga-library`: the `media-home` area spec
      (anime and manga in requirements and design, a history line with
      every task's pull request), this spec's header `status: done` and
      `closed:`, the index row moved to done. Then check that #2312's body
      names no title, close it and set its board item to Done. [8.2, 8.5]
