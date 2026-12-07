# Tasks: qbittorrent-config-and-cleanup

One pull request per task, in this order, each `Spec:
qbittorrent-config-and-cleanup#<n>`, from an up-to-date worktree,
merged with `scripts/pr-merge.sh` after green CI on a
weekday between 08:00 and 21:00Z. Task 2 needs task 1 merged (the managed
queue settings), task 3 needs task 2 (it extends the cleanup script).
Titles, hashes and tracker URLs stay in local evidence files; pull
requests give counts. Requirement numbers in brackets.

- [x] 1. qBittorrent preferences as code (#2269), branch
      `feat/qbittorrent-preferences`, title
      `feat(theater): qBittorrent preferences as code`:
      `preferences.json` in ConfigMap `qbittorrent-private` and the
      preferences step of `private-seed.py`
      ([design, 1](design.md#1-preferences-as-code-task-1)); the cases in
      `tests/test_qbittorrent_private_seed.py` and the 5.3.1 key fixture,
      recorded from the live API (names and types only);
      `docs/theater.md`; `task render`. Check: acceptance criterion 1 in
      CI; after the merge, criterion 2: the next run logs `preferences ok`
      with 0 changed; `max_connec` set to 201 through the API is logged
      `set max_connec 201 -> 200` by the next run; on a weekday in the
      daytime, `kubectl -n theater rollout restart deploy/qbittorrent`,
      then the read-only check of `docs/theater.md` prints
      `true 30 10 10 true 41943040 10485760 200` before the next config
      run. [1, 5.1]
- [x] 2. Stale-download cleanup (#2276), branch `feat/qbittorrent-cleanup`, title
      `feat(theater): remove stale downloads and search again`:
      `apps/theater/qbittorrent-cleanup.yaml` and its kustomization line,
      the network policy changes, `ci/active-cronjobs.txt`, the
      `KubeJobFailed` `null` line for `qbittorrent-cleanup` in
      `tests/alertmanager/routes.txt`,
      `tests/test_qbittorrent_cleanup.py`, `docs/theater.md` and
      `docs/books.md` ([design, 2](design.md#2-the-cleanup-task-2));
      `task render`. Before the merge, the read-only dry run of
      acceptance criterion 4 through port-forwards, its counts in the pull
      request. Check: criterion 3 in CI; after the merge, criterion 5: one
      magnet with no seeders grabbed on purpose through Sonarr's or
      Radarr's release API for a monitored missing item, removed within
      100 minutes of reaching `metaDL`, blocklisted, searched again
      without the same hash; every LazyLibrarian download removed has
      its rows `Failed` in `getHistory` and its book `Wanted`; no
      protected hash in the cleanup's logs. [2, 3, 5.1, 5.2]
- [x] 3. Stuck-queue signal (#2286), branch `feat/qbittorrent-queue-signal`,
      title `feat(observability): alert on a stuck qBittorrent queue`:
      the push and the event in `cleanup.py`, `QBittorrentQueueStuck` and
      `QBittorrentCleanupStale` in `arr-alerts.yaml`, the Pushgateway
      network rules, `tests/prometheus/arr_test.yaml`,
      `tests/alertmanager/routes.txt`, the metrics case in
      `tests/test_qbittorrent_cleanup.py`, the two runbooks and their
      README lines, `docs/sre.md`, `docs/theater.md`
      ([design, 3](design.md#3-signals-task-3)); `task render`. The
      `media-home` area spec updated (the cleanup, the config job's
      preferences, the alerts, a history line with tasks 1 and 2).
      Check: criterion 6 in CI; after the merge,
      criterion 7: the series with `job="qbittorrent-cleanup"` in
      Prometheus with a last-run age under 20 minutes, both alerts loaded
      and inactive, the first run with removals on the Automation
      timeline within 2 minutes (a second deliberate dead grab if none
      comes within 24 hours). [4, 5.1, 5.3, 5.4]

The last task ticked sets `status: done` and `closed:`, adds task 3's pull
request to the `media-home` history line, moves the index row to done and
closes #2263 with its board item set to Done.
