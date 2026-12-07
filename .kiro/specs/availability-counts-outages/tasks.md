# Tasks: availability-counts-outages

Task 1 is the operator's, then one pull request for the change (task 2),
then the deploy of the dashboard image (task 3). Task 3 is separate because
`dashboard-publish` builds the image only after task 2 merges and
repo-policy `smoke-after-image` keeps the smoke change with the digest
bump. Pull request bodies carry `Spec: availability-counts-outages#<n>`.
Nothing here backfills, recomputes or annotates the 2026-12-06 outage
(operator, 2026-12-07).

- [ ] 1. The outside check and its keys (**operator**, then the agent, no
      pull request): the check `homelab-outside` with period 30 days,
      grace 30 days and no integration, never pinged; a read-only API key;
      `OUTSIDE_PROBE_PING_URL` and `HEALTHCHECKS_READONLY_KEY` in
      `secrets.local.env` ([design, 4](design.md#4-the-healthchecksio-check-operator-task-1)).
      The agent sets the Actions secret from the file without printing it
      and records the two API responses as fixtures with fake keys. Check:
      `gh secret list --repo ned-si/homelab` lists `OUTSIDE_PROBE_PING_URL`;
      the check list call with the key returns one check with status `new`.
      [2.3, 2.7, 4.2]
- [ ] 2. Count unmeasured time and add the platform figure, one pull
      request, branch `fix/availability-counts-outages`, title
      `fix(observability): count unmeasured time as downtime`. Every item
      below is ticked with its number. Check: acceptance criteria 1-8 and 10.
  - [ ] 2.1 Recording rules: the gap, seen and scrape-failure rules, the
        new form of every `slo:probe_error:ratio_rate<W>` rule (apps and
        observability), the group `homelab.slo.platform`
        ([design, 1](design.md#1-recording-rules)). [1.1-1.5, 2.4, 2.6]
  - [ ] 2.2 The promtool regression test in `tests/prometheus/slo_test.yaml`
        proving that a window without probe data counts as downtime
        (availability 0.5 and budget -99 where the old rules give 1), and
        the other cases of acceptance criteria 2 and 3. [1.1-1.5, 2.4-2.6]
  - [ ] 2.3 `OutsideProbeBlind` with its promtool cases, its line in
        `tests/alertmanager/routes.txt`, its runbook and index row.
        [2.5]
  - [ ] 2.4 The outside probe: `.github/workflows/outside-probe.yaml`
        ([design, 3](design.md#3-the-outside-probe)); repo-policy
        `outside-probe` with its tests. [2.1, 2.2, 4.1]
  - [ ] 2.5 The exporter: `platform/outside-probe/`, its Application, the
        `https-out` network policy entry, the sealed Secret with its
        `.example`, generator entry, seal mapping and rotation rows,
        `tests/test_outside_probe_exporter.py`, `task render`
        ([design, 5 and 6](design.md#5-the-exporter)). [2.3, 2.5, 4.2]
  - [ ] 2.6 github-exporter skips `outside-probe`, with its test
        ([design, 7](design.md#7-github-exporter)).
  - [ ] 2.7 The platform figure on the Grafana SLO dashboard: panels 43-45
        in Homelab / Overview's Service levels row, the panels below moved
        down, panel 12's description ([design, 9](design.md#9-grafana)).
        [3.1]
  - [ ] 2.8 The platform figure on the public dashboard: the shared
        availability expression for the daily bars, `platform.go`,
        snapshot version 14, the Platform card first, the strings in both
        catalogues with the operator's French, goldens
        ([design, 10](design.md#10-collector-snapshot-version-14-and-the-page)).
        [1.6, 3.2, 3.3, 4.3, 5.1, 5.2]
  - [ ] 2.9 Docs: `docs/sre.md`, `docs/observability.md`,
        `docs/homelab-dashboard.md`, `docs/secrets.md`,
        `docs/decisions.md`, the observability-alerting living spec and the
        version 14 line in the homelab-dashboard design
        ([design, 12](design.md#12-documentation)). [6.1]
  - [ ] 2.10 Live checks after the merge, read-only: acceptance criterion
        8, recorded in the pull request.
- [ ] 3. Deploy the dashboard (**live** and visible): the digest of the
      image built from task 2's merge in both Deployments of
      `apps/homelab-dashboard/` and the PostSync smoke's `platform` check,
      `task render`; branch `chore/dashboard-platform-deploy`. If
      Renovate's digest pull request merges first, the smoke change alone,
      ticked with both numbers ([design, 11](design.md#11-deploy-and-smoke-task-3)).
      Check: acceptance criterion 9. [3.2, 4.3]

The last task ticked sets `status: done`, `closed:`, moves the index row
to done and closes #2251.
