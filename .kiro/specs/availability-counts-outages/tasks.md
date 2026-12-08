# Tasks: availability-counts-outages

Task 1 is the operator's. Tasks 2 to 6 are one pull request each, in this
order: the AWS grants (applied by hand), the outside probe and its cadence
gate, the rules and the exporter, the public dashboard, its deploy. Pull
request bodies carry `Spec: availability-counts-outages#<n>`. Nothing here
backfills, recomputes or annotates the 2026-12-06 outage (operator,
2026-12-07).

- [x] 1. The outside check and its keys (**operator**, then the agent, no
      pull request): the check `homelab-outside` with period 30 days,
      grace 30 days and no integration, never pinged; a read-only API key;
      `OUTSIDE_PROBE_PING_URL` and `HEALTHCHECKS_READONLY_KEY` in
      `secrets.local.env` ([design, 4](design.md#4-the-healthchecksio-check-operator-task-1)).
      The agent sets the Actions secret from the file without printing it
      and records the fixtures with fake keys: the check list of
      `homelab-outside` and the flips of the heartbeat check. Check:
      `gh secret list --repo ned-si/homelab` lists `OUTSIDE_PROBE_PING_URL`;
      the check list call with the key returns one check with status `new`.
      [2.3, 2.7, 4.2] (fixtures in #2359)
- [x] 2. AWS grants for the outside probe, branch
      `feat/outside-probe-grants`, title
      `feat(bootstrap): let tofu deploy the outside probe`:
      `bootstrap/github-oidc` gains the permissions boundary, the plan and
      apply grants and the state keys of `bootstrap/outside-probe`
      ([design, 6](design.md#6-aws-permissions)); `docs/bootstrap.md`.
      After the merge the **operator** applies it by hand
      (`scripts/tofu.sh bootstrap/github-oidc apply`). Check: the pull
      request's tofu plan shows only additions to `github-oidc`; the next
      `tofu` run on main is green. [4.3] (#2270)
- [x] 3. The outside probe (#2281, #2282), branch `feat/outside-probe`, title
      `feat(observability): probe the public names from AWS`.
  - [x] 3.1 `bootstrap/outside-probe/` with `lambda/outside_probe.py`
        and `lambda/targets.json`, `tests/test_outside_probe_lambda.py`
        ([design, 3](design.md#3-the-outside-probe)). [2.1, 2.2, 4.1, 4.2] (#2281)
  - [x] 3.2 The `tofu` workflow plans and applies the module
        ([design, 5](design.md#5-the-tofu-workflow)); repo-policy
        `outside-probe` with its tests ([design, 10](design.md#10-repo-policy));
        `docs/bootstrap.md`, `docs/decisions.md` (AWS only),
        `docs/secrets.md` (the Actions secret). [2.1, 4.1, 6.1] (#2281)
  - [x] 3.3 Cadence gate, read-only, after 24 hours of rounds: at least
        274 of 288 rounds recorded (`n_pings`), the 95th-percentile lag `L`
        from a 2-hour sample of `last_ping`, and the operator reads
        `up 0/12` in the check's ping log. Recorded in the pull request.
        Fewer rounds: stop and report to the operator. `L` over 60 s: task
        4 uses `660 + L` for the freshness bound
        ([design, Cadence](design.md#cadence-and-the-freshness-bound)).
        Acceptance criterion 7. [2.1] (2026-12-08: 296 rounds in 24 h 40 min, `L` 180 s, bound 840 s; #2359)
- [x] 4. Count unmeasured time and add the platform figure (#2359), branch
      `fix/availability-counts-outages`, title
      `fix(observability): count unmeasured time as downtime`. Rebase on
      main before opening and before merging: #2190 and the
      `feat/o11y-bench` branch edit `88-monitoring.yaml`,
      `docs/observability.md`, `secret-generator.yaml` and
      `seal-secrets-from-env.sh`; leave their hunks alone and keep both
      sides in a conflict. Check: acceptance criteria 1-4, 6, 10 and 12.
  - [x] 4.1 Recording rules: the gap, seen and scrape-failure rules, the
        new form of every `slo:probe_error:ratio_rate<W>` rule (apps and
        observability), the group `homelab.slo.platform` with the freshness
        bound of task 3.3 ([design, 1](design.md#1-recording-rules)).
        [1.1-1.5, 2.4, 2.6] (#2359)
  - [x] 4.2 The promtool regression test in `tests/prometheus/slo_test.yaml`
        proving that a window without probe data counts as downtime
        (availability 0.5 and budget -99 where the old rules give 1), and
        the other cases of acceptance criteria 2 and 3. [1.1-1.5, 2.4-2.6] (#2359)
  - [x] 4.3 `OutsideProbeBlind` with its promtool cases, its line in
        `tests/alertmanager/routes.txt`, its runbook and index row
        ([design, 2](design.md#2-outsideprobeblind)). [2.5] (#2359)
  - [x] 4.4 The exporter: `platform/outside-probe/`, its Application, the
        `https-out` network policy entry, the sealed Secret with its
        `.example`, generator entry, seal mapping and rotation rows,
        `tests/test_outside_probe_exporter.py`, `task render`
        ([design, 7 and 8](design.md#7-the-exporter)). [2.3, 2.5, 4.2] (#2359)
  - [x] 4.5 The platform figure on the Grafana SLO dashboard: panels 43-45
        in Homelab / Overview's Service levels row, the panels below moved
        down, panel 12's description ([design, 11](design.md#11-grafana)).
        [3.1] (#2359)
  - [x] 4.6 Docs of task 4 in [design, 14](design.md#14-documentation).
        [6.1] (#2359)
  - [x] 4.7 Live checks after the merge, read-only: acceptance criterion
        10, with `prometheus_rule_group_last_duration_seconds` of
        `homelab.slo.sli-long` and `homelab.slo.observability-long` before
        and after, recorded in the pull request. A group more than
        doubled: its 30d rule moves to its own 5m group in a follow-up
        pull request before task 5. (2026-12-08 on #2359: sli-long 0.321 -> 0.444 s, observability-long 0.065 -> 0.125 s, neither doubled)
- [x] 5. The platform figure on the public dashboard, branch
      `feat/dashboard-platform-card`, title
      `feat(dashboard): show the platform availability`: the shared
      availability expression for the daily bars with its text test,
      `platform.go`, snapshot version 14, the Platform card first, the
      strings in both catalogues (French in the operator's style), goldens,
      `docs/homelab-dashboard.md` and the homelab-dashboard design line
      ([design, 12](design.md#12-collector-snapshot-version-14-and-the-page)).
      Rebase on main; #2217 also changes `dashboard/`, keep both sides.
      Check: acceptance criteria 8 and 9. [1.6, 3.2, 3.3, 4.4, 5.1, 5.2] (#2375)
- [x] 6. Deploy the dashboard (**live** and visible): the digest of the
      image built from task 5's merge in both Deployments of
      `apps/homelab-dashboard/` and the PostSync smoke's `platform` check,
      `task render`; branch `chore/dashboard-platform-deploy`. If
      Renovate's digest pull request merges first, the smoke change alone,
      ticked with both numbers ([design, 13](design.md#13-deploy-and-smoke-task-6)).
      Check: acceptance criterion 11. [3.2, 4.4] (#PRNUM)

The last task ticked sets `status: done`, `closed:`, moves the index row
to done and closes #2251.
