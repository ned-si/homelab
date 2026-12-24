# Tasks: chaos-experiments

One PR per task, in order, each `Spec: chaos-experiments#<n>`, merged
with `scripts/pr-merge.sh`; CI is the gate. Tasks marked **live** change
the cluster through Argo CD and merge only on weekdays 09:00-16:59
Zurich with the operator reachable. Tasks 1 to 3 inject nothing: the
runner stays in dry run (`DRY_RUN: "1"`), and task 3 schedules those dry
runs and writes the docs. Task 4 injects faults into household apps:
it runs only once the operator has answered "yes" to the household
question ([requirements, Decided defaults](requirements.md#decided-defaults)),
and its first run is started by hand, Tuesday to Thursday, 10:00-16:00
Zurich. On a "no", task 4 becomes an issue labelled `blocked` (deferred
work is an issue, never an unticked task) and task 5 closes the spec
with the runner in scheduled dry run. Nothing here needs a maintenance
silence ([design, No silence](design.md#no-silence)). "No new alerts"
means `ALERTS{alertstate="firing"}` holds the same alerts 15 minutes
after the sync as before the merge. Model and effort per
[agent-models.md](../../steering/agent-models.md): every task touches
`platform/`, `infrastructure/` or `clusters/`, so every task is
claude-opus-5.5.

- [ ] 1. The runner in dry run, its rights and its admission policy
      (**live**, new namespace, admission policy). Areas: `platform/`,
      `infrastructure/`, `clusters/`, `ci/`, `policies/`, `tests/`,
      `docs/`. Model: claude-opus-5.5 high.
      Files: the `chaos` Namespace in
      `infrastructure/namespaces/namespaces.yaml`;
      `clusters/homelab/platform/chaos.yaml` and its kustomization line;
      the two admission kinds in the `clusterResourceWhitelist` of
      `clusters/homelab/bootstrap/project-platform.yaml`;
      `platform/chaos/` (`kustomization.yaml`, `runner.py` with `run`,
      `cleanup`, the guards, the abort and restore, the report lines and
      the store, `experiments.yaml`, `cronjob.yaml` with `chaos-runner`
      and `chaos-cleanup` both `suspend: true` and `DRY_RUN: "1"`, the
      `app.kubernetes.io/component` jobTemplate labels and env
      `JOB_NAME`, `rbac.yaml`, `admission.yaml`)
      ([design, Runner](design.md#runner),
      [Catalogue](design.md#catalogue), [Guards](design.md#guards),
      [Abort and restore](design.md#abort-and-restore),
      [RBAC](design.md#rbac),
      [Admission policy](design.md#admission-policy)); both CronJobs in
      `ci/non-backup-cronjobs.txt`;
      `policies/kyverno/tests/chaos-runner-scope/` (the policy and its
      binding from `platform/chaos/admission.yaml`; `user-info.yaml`,
      `kind: UserInfo` with the username
      `system:serviceaccount:chaos:chaos-runner`, named by the
      `userinfo` field of `kyverno-test.yaml`; one case with another
      user that must `skip`; the `specs` and empty-selector cases);
      `infrastructure/network-policies/86-chaos.yaml`, its kustomization
      line, the `chaos` switch in `90-enforcement.yaml` at `true`, the
      counterparts in `88-monitoring.yaml`, `80-backup-verify.yaml` and
      `platform/backup-verify/pushgateway.yaml`, the table and count in
      `docs/networking.md` ([design, Network](design.md#network));
      `tests/test_chaos_runner.py` (every case the requirements name,
      against a fake API and a fake Prometheus); `task render`.
      Before writing `experiments.yaml`, read each kill target's last
      start-to-Ready time and its `terminationGracePeriodSeconds`
      (read-only `kubectl get pod -o json`) and list them with the
      resulting `recover_within` and `max_failed_probes` in the PR body;
      set `probe_covers` per experiment from its probe's URL in
      `platform/blackbox-exporter/probes/probes.yaml` and list the
      probe-blind ones. Run `python3 -c 'import zoneinfo;
      print(zoneinfo.ZoneInfo("Europe/Zurich"))'` in the pinned
      `python` image: `zoneinfo` if it prints `Europe/Zurich`, else the
      hand-coded EU rule, and the PR says which. Confirm whether
      `kyverno test` evaluates the policy with its binding on the
      `DELETE` cases and say so in the PR.
      Check: Application `chaos` Synced and Healthy; the three PSA labels
      `restricted`; the `chaos` policy report has no `fail`;
      `deploy/platform/chaos/` gives the ValidatingAdmissionPolicy and
      its binding no `metadata.namespace`;
      `kubectl get validatingadmissionpolicybinding chaos-runner-scope`
      exists with `[Deny]`;
      `kubectl auth can-i --list --as=system:serviceaccount:chaos:chaos-runner`
      in each target namespace, `kube-system`, `argo` and `chaos` matches
      Requirement 1.3; `kubectl -n immich delete pod <immich-server pod>
      --dry-run=server --as=system:serviceaccount:chaos:chaos-runner` and
      the same for a `coredns` pod are denied by `chaos-runner-scope`, and
      for a `cilium-envoy` pod admitted; `kubectl -n chaos create job
      --from=cronjob/chaos-runner chaos-dryrun-<yyyymmdd>` completes, its
      log has one `would inject` or `skip` line per weekly experiment,
      `chaos-runs` holds them and still holds them after a second sync
      of `chaos` (`RespectIgnoreDifferences`), and
      `kubectl get cnp -A | grep chaos-` is empty; `kubectl -n chaos get cnp enforce-default-deny -o
      jsonpath='{.spec.enableDefaultDeny}'` shows both `true`; no
      Hubble drop for `chaos` to Prometheus, the Pushgateway or the API
      server during the Job; no new alerts.
      [1, 2, 3, 4.1-4.5, 5.1, 6.1-6.4]
- [ ] 2. The report: metrics, alerts and the dashboard row (**live**).
      Areas: `platform/`, `tests/`, `docs/`. Model: claude-opus-5.5 high.
      Files: the Pushgateway push and the `chaos-runner-active` group
      delete in `runner.py`, `platform/chaos/rules.yaml` and its
      kustomization line, `tests/prometheus/chaos_test.yaml` (with the
      series-gap cases and "fail on pod A, pass on pod B: the alert
      clears"), the `tests/alertmanager/routes.txt` lines, the
      "Chaos experiments" row of `homelab-overview.json` and its
      `tests/test_dashboards.py` case,
      `docs/runbooks/alerts/ChaosExperimentFailed.md` and
      `ChaosRunsStale.md` with their index rows, the review rows and the
      INFO entry in `docs/sre.md`, the dashboard row in
      `docs/observability.md` ([design, Report](design.md#report)),
      `task render`.
      Check: after a hand-started dry run, `chaos_run_last_timestamp_seconds`
      and `chaos_budget_spent_30d_ratio` are in Prometheus; the three
      rules are loaded, `ChaosRunsStale` and `ChaosExperimentFailed`
      inactive; the promtool cases pass; the Overview row renders the dry
      run; no new alerts. [4.4, 5.2-5.6]
- [ ] 3. Scheduled dry runs and the docs (**live**, no fault injected).
      Areas: `platform/`, `ci/`, `docs/`. Model: claude-opus-5.5 high.
      Files: `suspend: false` for both CronJobs in
      `platform/chaos/cronjob.yaml`, `DRY_RUN` still `"1"`, both moved
      from `ci/non-backup-cronjobs.txt` to `ci/active-cronjobs.txt`; the
      section "Chaos experiments" in `docs/sre.md`;
      `docs/runbooks/chaos-experiments.md` and its index row
      ([design, Docs](design.md#docs)); `task render`.
      After the sync: one run by hand, as the runbook says
      (`kubectl -n chaos create job --from=cronjob/chaos-runner
      chaos-manual-<yyyymmdd>`).
      Check: the hand-started run and the next scheduled `chaos-cleanup`
      complete; the next Tuesday's scheduled `chaos-runner` completes
      with one `skip` line per experiment (reason `dry-run` or a guard)
      and `chaos_run_last_timestamp_seconds` advances; `ChaosRunsStale`
      inactive; `kubectl get cnp -A | grep chaos-` empty; links resolve
      in `ci`; no new alerts. [3, 4.4, 6, 7.1, 7.2]
- [ ] 4. Live experiments (**live**, faults in household apps; only on
      the operator's "yes"). Areas: `platform/`. Model: claude-opus-5.5
      high.
      Files: `DRY_RUN: "0"` for `chaos-runner` in
      `platform/chaos/cronjob.yaml`, `task render`.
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
      way before task 5. [2.4-2.8, 3, 4, 5.1]
- [ ] 5. Decisions, radar and close. Areas: `docs/`, `techradar/`,
      `.kiro/steering/`, `.kiro/specs/`. Model: claude-opus-5.5 medium
      (docs and closing a spec).
      Files: "Chaos without a chaos framework" in `docs/decisions.md`,
      `chaos` in the platform layer of `docs/architecture.md` and
      `.kiro/steering/structure.md`, the radar entry moved to `trial` with
      its new link and its rendered page ([design, Docs](design.md#docs)).
      Open the issue "Chaos: a worker reboot experiment" (`type/spec`,
      `area/observability`, `blocked`, on #776 and #1488) and put it on
      the board in Backlog. On a "no", task 4 is already that `blocked`
      issue: link it in the PR. Then close this spec per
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

## To settle at implementation

Open points from the spec review (2026-12-23, iteration 3: one major,
two minor findings, no blocker; the third, a red `promtool` from a
`main` change, went with the rebase). Task 1 settles both.

- `kyverno test` cannot evaluate `chaos-runner-scope` (major; task 1,
  Requirements 1.4, 1.5, 2.5, design Overview and tests paragraph).
  Reproduced with the Kyverno CLI 1.20.0: on a CiliumNetworkPolicy it
  exits 1 (`failed to map gvk to gvr`), which would turn `render` red for
  every PR, and on the pod rules `oldObject` is null, so both cases
  report `error`. `kyverno apply --crd-paths --userinfo` works.
  - No `kyverno test` directory for this policy. Fixtures under
    `policies/kyverno/tests/chaos-runner-scope/`: `cnp-crd.yaml` (a
    minimal CRD, group `cilium.io`, kind `CiliumNetworkPolicy`, `v2`,
    namespaced, `openAPIV3Schema: {type: object,
    x-kubernetes-preserve-unknown-fields: true}`), `user-info.yaml`,
    `cnp-denied.yaml` (the five denied cases of 1.5) and
    `cnp-admitted.yaml` (the two deny-only policies).
  - A step in `scripts/ci/kyverno.sh`: `kyverno apply
    platform/chaos/admission.yaml --crd-paths <dir>/cnp-crd.yaml
    --userinfo <dir>/user-info.yaml --resource <file>`;
    `cnp-admitted.yaml` prints `pass: 2, fail: 0`, `cnp-denied.yaml`
    `pass: 0, fail: 5`, the denied file without `--userinfo` `pass: 0,
    fail: 0`; any other summary fails the step. Task 1's areas add
    `scripts/ci/` (still Opus).
  - Live check (task 1, 1.5): `kubectl -n mealie create
    --dry-run=server --as=system:serviceaccount:chaos:chaos-runner -f
    <dir>/cnp-denied.yaml` is denied by `chaos-runner-scope` for each
    case, and `cnp-admitted.yaml` is admitted. `create`, not `apply`:
    `apply` sends a GET first.
  - Pod rules: the impersonated server-side dry runs are their check;
    "`kyverno test` cases" leave 1.4 and the "task 1 also confirms"
    sentence, with the reason (the CLI has no `oldObject` for a
    `DELETE`). 2.5 reads "the policy as rendered by the test is admitted
    by the `kyverno apply` step".
- The CLI version (minor; task 1, design Overview). CI runs the CLI at
  the `KYVERNO_VERSION` pin, v1.19.1 (`.github/workflows/ci.yaml`); the
  cluster runs 1.20.0. The Overview says so, and task 1 confirms the
  `kyverno apply` summaries on v1.19.1.
