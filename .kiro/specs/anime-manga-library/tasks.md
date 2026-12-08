# Tasks: anime-manga-library

One pull request per task except the live tasks 6 and 7, in this order,
each `Spec: anime-manga-library#<n>`, from a worktree off `origin/main`,
merged with `scripts/pr-merge.sh` after green CI on a weekday between
08:00 and 21:00Z. Live steps go through the app APIs (the media rules),
one line each in the run's media-changes log, with before and after
snapshots in its local evidence. Titles stay local: pull requests, commits
and docs give counts. Requirement numbers in brackets, acceptance criteria
as AC.

- [ ] 1. Sonarr `Anime` profile, branch `feat/sonarr-anime-profile`, title
      `feat(theater): Sonarr anime profile as code`: the `sonarr` block of
      `apps/theater/recyclarr.yaml` (profile, custom formats, the two
      Blu-ray size minimums, [design](design.md#the-anime-profile)), the
      cases in `tests/test_recyclarr.py`, `docs/theater.md` (profiles
      table, deviations, why); `task render`. Before the merge: the
      current scores of `HD-Original` and `HD-Kids-FR` saved from the
      API. Check: AC 1 in CI; after the 06:00 sync (or a manual
      `recyclarr-sync` Job when the brief allows cluster writes), AC 2
      without the Interactive Search part, which follows task 2. [1]
- [ ] 2. Anime indexer, folder and Plex library, branch
      `feat/anime-library`, title `feat(theater): anime indexer, folder
      and Plex library`: `nyaa.si` in `EXPECTED` of
      `scripts/check-indexers.sh`, the root folders chosen by path in
      `apps/theater/arr-import-lists.yaml`, the Anime section of
      `docs/theater.md` (indexer, Multi Languages, layout, Plex, why);
      `task render`. After the merge, in this order: the NAS directory
      `media/anime` (owner and mode of `media/tv-shows`, needs the brief's
      leave for this one NAS write); Prowlarr `Nyaa.si` (test, then add);
      Sonarr Multi Languages on `Nyaa.si`, `World-torrent`, `C411`; the
      Sonarr root folder; Plex `Anime`, its prefs and the shares. Check:
      AC 3, AC 4, then the Interactive Search of AC 2 on one candidate
      episode (no grab). [2, 3, 4.1, 4.2, 4.4]
- [ ] 3. Batch gate, branch `feat/anime-batch-gate`, title
      `feat(theater): gate script for anime batches`:
      `scripts/anime-batch-gate.sh`, `scripts/anime_batch_gate.py`,
      `tests/test_anime_batch_gate.py` and its fixtures, the batches part
      of `docs/theater.md`. Check: AC 5 in CI; a live run prints `go` or
      named `wait` rules, exit 0 or 1. [6.1, 6.2]
- [ ] 4. Calibre-Web keeps CBZ, backup skips it, branch
      `feat/calibre-web-cbz`, title `feat(books): keep CBZ in Calibre-Web,
      skip it in backups`: the `default-role` init container of
      `apps/books/calibre-web.yaml`, `--exclude '*.cbz'` in
      `apps/books/backup.yaml`, `docs/books.md`, `docs/backups.md`;
      `task render`. Merged on a weekday in the daytime (Calibre-Web
      restarts). Check: AC 9. [7.6, 7.7]
- [ ] 5. Manga ingest job, branch `feat/manga-ingest`, title
      `feat(books): ingest manga volumes into Calibre-Web`:
      `apps/theater/manga-ingest.yaml` and its kustomization line, the
      network policy rules, `ci/active-cronjobs.txt`, the `KubeJobFailed`
      `null` line in `tests/alertmanager/routes.txt`,
      `tests/test_manga_ingest.py`, the manga part of `docs/books.md`
      ([design](design.md#the-ingest-job)); `task render`. Needs task 4
      merged. Check: AC 8 in CI; after the merge, the first run logs its
      summary line with 0 torrents and exits 0. [7.2-7.5]
- [ ] 6. Anime series in batches (live): pause and ask the orchestrator
      (`send_message`, severity warning) for the confirmed list, the
      sequels and the titles to give the filter label; then per batch: the gate
      (task 3), the adds ([design](design.md#layout-and-naming)), the
      season searches, the 48-hour Interactive Search pass, the filter
      label on the titles the owner named. Needs tasks 1 to 3. Check: AC 6 and AC 7 per
      batch, the report's anime lines (AC 12). [3.1, 5, 6]
- [ ] 7. First manga volumes (live): per confirmed title and language,
      one pack found with Interactive Search, added with its tags, ingested
      by the job. Needs tasks 4 and 5 and the confirmed list. Check:
      AC 10, the report's manga lines (AC 12). [7.1, 7.3]
- [ ] 8. `Anime (FR)`, after #2316 is merged, branch
      `feat/anime-fr-library`, title `feat(theater): French-metadata anime
      library`: the pair in #2316's label mirror config, `docs/theater.md`;
      the library and its share through the APIs. Check: the mirror's
      next run labels in `Anime (FR)` every labelled title of `Anime`; the
      French account's share lists `Anime (FR)`. [4.3]
- [ ] 9. Close, branch `docs/anime-manga-close`, title
      `docs(spec): close anime-manga-library`: the `media-home` area spec
      (anime and manga in requirements and design, a history line with
      every task's pull request), this spec's header `status: done` and
      `closed:`, the index row moved to done. Then #2312 is closed and its
      board item set to Done. [8.5]
