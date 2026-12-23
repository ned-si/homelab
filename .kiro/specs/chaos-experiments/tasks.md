# Tasks: chaos-experiments

One PR per task, in order, each `Spec: chaos-experiments#<n>`, merged
with `scripts/pr-merge.sh`; CI is the gate. Tasks marked **live** change
the cluster through Argo CD and merge only on weekdays 09:00-16:59
Zurich with the operator reachable. Task 3 injects faults into
household apps: its first run is started by hand, Tuesday to Thursday,
10:00-16:00 Zurich, and only once the operator has answered the
household question ([requirements, Decided defaults](requirements.md#decided-defaults));
a "no" leaves `DRY_RUN` at `1`, task 3 is dropped and task 4 closes the
spec with the runner in dry run. Nothing here needs a maintenance silence
([design, No silence](design.md#no-silence)). "No new alerts" means
`ALERTS{alertstate="firing"}` holds the same alerts 15 minutes after the
sync as before the merge. Model and effort per
[agent-models.md](../../steering/agent-models.md): every task touches
`platform/` or `infrastructure/`, so every task is claude-opus-5.5.

- [ ] 1. The runner in dry run, its rights and its admission policy
      (**live**, new namespace, admission policy). Areas: `platform/`,
      `infrastructure/`, `clusters/`, `ci/`, `policies/`, `tests/`,
      `docs/`. Model: claude-opus-5.5 high.
      Files: the `chaos` Namespace in
      `infrastructure/namespaces/namespaces.yaml`;
      `clusters/homelab/platform/chaos.yaml` and its kustomization line;
      `platform/chaos/` (`kustomization.yaml`, `runner.py` with `run`,
      `cleanup`, the guards, the abort and restore, the report lines and
      the store, `experiments.yaml`, `cronjob.yaml` with `chaos-runner`
      and `chaos-cleanup` both `suspend: true` and `DRY_RUN: "1"`,
      `rbac.yaml`) ([design, Runner](design.md#runner),
      [Catalogue](design.md#catalogue), [Guards](design.md#guards),
      [Abort and restore](design.md#abort-and-restore),
      [RBAC](design.md#rbac)); both CronJobs in
      `ci/non-backup-cronjobs.txt`;
      `infrastructure/kyverno-policies/chaos-runner-scope.yaml`, its
      kustomization line and `policies/kyverno/tests/chaos-runner-scope/`
      ([design, Admission policy](design.md#admission-policy));
      `infrastructure/network-policies/86-chaos.yaml`, its kustomization
      line, the `chaos` switch in `90-enforcement.yaml` at `true`, the
      counterparts in `88-monitoring.yaml`, `80-backup-verify.yaml` and
      `platform/backup-verify/pushgateway.yaml`, the table and count in
      `docs/networking.md` ([design, Network](design.md#network));
      `tests/test_chaos_runner.py` (every case the requirements name,
      against a fake API and a fake Prometheus); `task render`.
      Before writing `experiments.yaml`, read each kill target's last
      start-to-Ready time (read-only `kubectl get pod -o json`) and list
      it with the resulting `recover_within` and `max_failed_probes` in
      the PR body. Confirm whether `kyverno test` evaluates the `DELETE`
      cases and say so in the PR.
      Check: Application `chaos` Synced and Healthy; the three PSA labels
      `restricted`; the `chaos` policy report has no `fail`;
      `kubectl auth can-i --list --as=system:serviceaccount:chaos:chaos-runner`
      in each target namespace, `kube-system`, `argo` and `chaos` matches
      Requirement 1.3; `kubectl -n immich delete pod <immich-server pod>
      --dry-run=server --as=system:serviceaccount:chaos:chaos-runner` and
      the same for a `coredns` pod are denied by `chaos-runner-scope`, and
      for a `cilium-envoy` pod admitted; `kubectl -n chaos create job
      --from=cronjob/chaos-runner chaos-dryrun-<yyyymmdd>` completes, its
      log has one `would inject` or `skip` line per weekly experiment,
      `chaos-runs` holds them, and `kubectl get cnp -A | grep chaos-` is
      empty; `kubectl -n chaos get cnp enforce-default-deny -o
      jsonpath='{.spec.enableDefaultDeny}'` shows both `true`; no
      Hubble drop for `chaos` to Prometheus, the Pushgateway or the API
      server during the Job; no new alerts.
      [1, 2, 3, 4.1-4.5, 5.1, 6.1-6.4]
- [ ] 2. The report: metrics, alerts and the dashboard row (**live**).
      Areas: `platform/`, `tests/`, `docs/`. Model: claude-opus-5.5 high.
      Files: the Pushgateway push in `runner.py`, `platform/chaos/rules.yaml`
      and its kustomization line, `tests/prometheus/chaos_test.yaml`, the
      `tests/alertmanager/routes.txt` lines, the "Chaos experiments" row
      of `homelab-overview.json` and its `tests/test_dashboards.py` case,
      `docs/runbooks/alerts/ChaosExperimentFailed.md` and
      `ChaosRunsStale.md` with their index rows, the review rows and the
      INFO entry in `docs/sre.md`, the dashboard row in
      `docs/observability.md` ([design, Report](design.md#report)),
      `task render`.
      Check: after a hand-started dry run, `chaos_run_last_timestamp_seconds`
      and `chaos_budget_spent_30d_ratio` are in Prometheus; the three
      rules are loaded, `ChaosRunsStale` and `ChaosExperimentFailed`
      inactive; the promtool cases pass; the Overview row renders the dry
      run; no new alerts. [5.2-5.6]
- [ ] 3. Live experiments (**live**, faults in household apps; after the
      operator's answer). Areas: `platform/`, `ci/`, `docs/`. Model:
      claude-opus-5.5 high.
      Files: `DRY_RUN: "0"` and `suspend: false` for both CronJobs in
      `platform/chaos/cronjob.yaml`, both moved from
      `ci/non-backup-cronjobs.txt` to `ci/active-cronjobs.txt`, the
      section "Chaos experiments" in `docs/sre.md`,
      `docs/runbooks/chaos-experiments.md` and its index row
      ([design, Docs](design.md#docs)), `task render`.
      After the sync, in the window, the operator reachable: one run by
      hand (`kubectl -n chaos create job --from=cronjob/chaos-runner
      chaos-manual-<yyyymmdd>`), with Grafana's Overview and Automation
      dashboards open.
      Check: every line of that run is `pass`, `fail`, `skip` or `abort`
      with its reason; for each injected experiment
      `ChaosExperimentActive` appeared on the Automation dashboard and
      cleared; `kubectl get cnp -A | grep chaos-` is empty after the run;
      no page fired that the run did not abort on; the PR (or its
      follow-up comment) carries the run's lines. If every experiment was
      skipped (budgets under 0.5 or a page firing), the check is the
      guard lines and the next Tuesday's scheduled run is read the same
      way before task 4. [3, 4, 6, 7.1, 7.2]
- [ ] 4. Decisions, radar and close. Areas: `docs/`, `techradar/`,
      `.kiro/steering/`, `.kiro/specs/`. Model: claude-opus-5.5 medium
      (docs and closing a spec).
      Files: "Chaos without a chaos framework" in `docs/decisions.md`,
      `chaos` in the platform layer of `docs/architecture.md` and
      `.kiro/steering/structure.md`, the radar entry moved to `trial` with
      its new link and its rendered page ([design, Docs](design.md#docs)).
      Open the issue "Chaos: a worker reboot experiment" (`type/spec`,
      `area/observability`, `blocked`, on #776 and #1488) and put it on
      the board in Backlog. Then close this spec per
      [README](../README.md#closing-a-change-spec): a requirement
      "Chaos experiments" in the `observability-alerting` area spec, each
      criterion naming its check; the decisions in `docs/decisions.md`
      and `docs/sre.md`; every `.kiro/specs/chaos-experiments` link
      repointed; the directory deleted; the closed line in the index;
      `Closes #733`.
      Check: links resolve in `ci` (repo-policy `spec-lifecycle` green);
      `curl -s https://techradar.nedsi.io/ | grep -c 'Chaos experiments'`
      is at least 1 after the site's publish; the new issue's number is in
      the PR body. [7.3, 7.4; all]

The last task closes the spec and #733.
