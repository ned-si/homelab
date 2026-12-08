# Tasks: import-blocked-downloads

One pull request per code task, in this order, each `Spec:
import-blocked-downloads#<n>`, from a worktree off `origin/main`, merged
with `scripts/pr-merge.sh` after green CI on a weekday between 08:00 and
21:00Z, every commit signed. Task 2 needs task 1 live; task 3 needs task
2's check. Titles, file names and hashes stay in local evidence files;
pull requests give counts. Requirement numbers in brackets.

- [x] 1. The import pass with actions off (#2352), branch
      `feat/import-blocked-handling`, title
      `feat(theater): classify blocked imports, actions off`:
      `imports.py` and the `imports` block (`"actions": false`) in
      `apps/theater/qbittorrent-cleanup.yaml`, the `cleanup.py` changes,
      `QBittorrentImportReview` in `arr-alerts.yaml`,
      `tests/test_qbittorrent_imports.py` and its fixtures, the `imports`
      rules cases in `tests/test_qbittorrent_cleanup.py`,
      `tests/prometheus/arr_test.yaml`, `tests/alertmanager/routes.txt`,
      the runbook and its README line, the `QBittorrentCleanupStale`
      description and its runbook (import-pass errors and the
      `ERROR <owner>: ... <downloadId>` line), `docs/sre.md`, `docs/theater.md`
      ("Blocked imports" and its "Why it is like this" entry),
      `docs/books.md` ([design, 1](design.md#1-the-import-pass-actions-off-task-1));
      `task render`. Check: acceptance criteria 1-3 and 6 in CI; after the
      merge, the series `qbittorrent_import_actions_enabled` is 0 and the
      alert is loaded. [1-3, 4.1-4.6, 5, 6, 7.1, 7.2]
- [ ] 2. Live dry run, no pull request: the CronJob's runs over at least
      an hour after task 1 is live. Record per run the `would` lines and
      the summary; check each decision against the decision table by hand
      (titles in `.agents/` notes only); confirm the job sent no `POST`,
      `PUT` or `DELETE` to Sonarr or Radarr (their logs and history show
      no import, removal or blocklist from it). Expected on 2026-12-08:
      Sonarr `reject` (`dangerous`) 1, `clear` (`already-imported`) 1. A
      wrong decision: a fix pull request on task 1's code, then this task
      again. Ticked with the date and task 3's pull request, whose body
      gives the counts per state and decision. [5, acceptance criterion 4]
- [ ] 3. Actions on, branch `feat/import-blocked-enable`, title
      `feat(theater): handle blocked imports automatically`:
      `"actions": true` in `rules.json`, `docs/theater.md`, the
      `media-home` area spec (design table, requirement, history line with
      tasks 1 and 3), this spec `done` ([design, 2](design.md#2-actions-on-task-3));
      `task render`. Check: after the merge, acceptance criterion 5: the
      next runs act on the blocked downloads (the executable release:
      rejected, blocklisted, searched again; the multi-episode one:
      cleared, still seeding), the Automation timeline shows the run,
      `qbittorrent_import_actions_enabled` is 1. No blocked download is
      made on purpose; when none is left at the merge, the check is the
      first one that appears. [2-4, 6.3, 7.3]

The last task ticked sets `status: done` and `closed:`, moves the index
row to done and closes #2337 with its board item set to Done.
