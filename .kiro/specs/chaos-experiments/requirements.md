---
kind: change
status: active
created: 2026-12-23
issue: 733
---
# Requirements: chaos-experiments

## Introduction

The homelab promises 99.5% availability over 30 days per user-facing app
([sre.md](../../../docs/sre.md#service-level)) and spends its error budget
on whatever happens to break. Nothing breaks it on purpose. The recovery
paths that exist were each proven once, when they were built or when an
incident needed them: the controllers that recreate a killed pod, CNPG
bringing a primary back, the Gateway's Envoy restarting, an app riding out
a lost dependency. Issue #733 asks for chaos experiments tied to the SLOs:
a pod killed per app, a node reboot, NAS or iSCSI loss, a DNS failure, a
CNPG primary failure, the Gateway down; office hours first, an abort on
SLO burn, never `immich-data` or the NAS itself, a report per run, then a
monthly game day. It came from observability-alerting task 19, moved to
the backlog on 2026-10-26.

The issue named Chaos Mesh or LitmusChaos through Argo CD. This spec
replaces them with a small runner in the repository
([design, Overview](design.md#overview)): both frameworks run a
privileged node daemon with the container runtime socket, which the
Kyverno baseline in Deny and Tetragon are built to refuse.

What is injected today, and what is not:

- Injected: a pod killed per app, a CNPG primary pod killed, DNS denied
  for one workload, the egress to one dependency cut, and the Gateway's
  Envoy restarted on the node that holds the Gateway address.
- Not injected, by the issue's rule and by design: the NAS and iSCSI. A
  pod network policy cannot simulate their loss, because the kubelet's and
  iscsid's mounts run in the host network namespace
  ([nfs-hardening.md](../../../docs/runbooks/nfs-hardening.md#what-network-policy-does-not-cover)).
  The NAS maintenance window (`scripts/nas-maintenance.sh`) and the two
  automations that ride out a NAS reboot (`node-autorecover`,
  `iscsi-autorecover`) are its drill.
- Not injected now: a node reboot. On 2026-12-23 the control plane
  `homelab-cp-3` is degrading: 23 kube-apiserver restarts in 7 days against
  0 on the other control planes (#776), and its etcd WAL fsync latency is
  the subject of #1488. A worker reboot experiment waits for those to
  close (Requirement 7.4).

This spec complements the disaster-recovery strategy
([disaster-recovery-strategy](../disaster-recovery-strategy/), #918),
which lists chaos as a non-goal and owns the scenario table and the
drills of large losses (a node, the NAS, the house). Chaos experiments
here are small, frequent and inside the house.

Non-goals are under [Out of scope](#out-of-scope).

## Glossary

- **Runner**: `platform/chaos/runner.py`, Python standard library only,
  run by the CronJob `chaos-runner` in namespace `chaos` under the
  ServiceAccount `chaos-runner`.
- **Experiment**: one fault from the catalogue
  (`platform/chaos/experiments.yaml`) on one target, with its hypothesis.
  Kinds: `pod-kill`, `cnpg-primary-kill`, `dns-deny`, `egress-deny`,
  `envoy-restart`.
- **Target**: the workload an experiment acts on (`<namespace>/<name>`).
- **Affected apps**: the `app` labels of `slo:app:info` whose probes the
  experiment can fail; every guard on budgets reads all of them.
- **Hypothesis**: what the experiment expects, as two numbers: the target
  is Ready and every affected app's probe succeeds within
  `recover_within` seconds of the injection's end, and the affected apps'
  public probes fail at most `max_failed_probes` rounds in the
  measurement window.
- **Probe-blind**: an experiment whose affected apps' public probes do
  not exercise the injected fault (catalogue field `probe_covers:
  false`); its verdict is the target's recovery only.
- **Measurement window**: from the injection to 60 seconds after
  recovery, or to the deadline.
- **Deadline**: twice `recover_within`, counted from the injection's end;
  past it the runner restores and aborts.
- **Failed probes**: per affected app, the `blackbox-public` probes of the
  measurement window with `probe_success` 0
  (`count_over_time(probe_success{job="blackbox-public", app="<app>"}[w]) - sum_over_time(probe_success{job="blackbox-public", app="<app>"}[w])`).
- **Budget spent**: failed probes times 30 seconds (the probe interval)
  over 12,960 seconds (0.5% of 30 days), per affected app.
- **Budget remaining**: `slo:error_budget_remaining:ratio_rate30d{app}`
  ([sre.md](../../../docs/sre.md#error-budget-policy)).
- **Page**: a firing alert labelled `action: human`, read from
  Prometheus's `ALERTS`, except `Watchdog`.
- **Weekly run**: the CronJob's run on a Tuesday that is not a game day.
- **Game day**: the run on the first Tuesday of a month, after three clean
  weekly runs: every experiment of the catalogue, `envoy-restart`
  included.
- **Clean run**: a run with at least one experiment that ran, no `fail`
  and no `abort`.
- **Store**: the ConfigMap `chaos/chaos-runs`, one JSON line per
  experiment, the last 1,000 lines.
- **Office hours**: Monday to Friday, 10:00 to 16:00 Europe/Zurich.

## Requirement 1: A runner, no chaos framework

**User story:** As the operator, I want faults injected with the fewest
rights that can inject them, so that the chaos tooling is not the
cluster's widest door.

#### Acceptance criteria

1. THE runner SHALL be a tracked Python script on a pinned
   `python` image, run as a Job of the CronJob `chaos-runner` in the
   namespace `chaos`, with no node daemon, no host namespace, no host path
   and no container runtime socket (`tests/test_chaos_runner.py`
   manifest case; repo-policy `render`).
2. THE runner's pod SHALL pass Pod Security `restricted` and every Kyverno
   baseline policy without a PolicyException (the `chaos` policy report
   has no `fail`, live read; the namespace's three PSA labels are
   `restricted`).
3. THE ServiceAccount `chaos-runner` SHALL hold only: in each target
   namespace, `get`, `list` and `delete` on pods, `get` and `list` on
   Deployments, StatefulSets and CNPG Clusters, `list` on Jobs,
   `create` and `list` on
   CiliumNetworkPolicies and `get` and `delete` on the two names
   `chaos-dns-deny` and `chaos-egress-deny`; in `kube-system`, `get`,
   `list` and `delete` on pods and `get` on the one Lease
   `cilium-l2announce-gateway.cilium-gateway-shared`; in `argo`, `get` and `list` on
   Applications; in `chaos`, `get` and `update` on the ConfigMap
   `chaos-runs` and `list` on Jobs (`kubectl auth can-i --list
   --as=system:serviceaccount:chaos:chaos-runner -n <ns>`, live, for
   each namespace; `tests/test_chaos_runner.py` RBAC case).
4. WHEN the ServiceAccount `chaos-runner` deletes a pod in `kube-system`
   that is not labelled `k8s-app=cilium-envoy`, or a pod with a volume of
   claim `immich-data`, THE ValidatingAdmissionPolicy `chaos-runner-scope`
   and its binding (`validationActions: [Deny]`, `failurePolicy: Fail`)
   SHALL deny it (`kubectl delete --dry-run=server
   --as=system:serviceaccount:chaos:chaos-runner` of the `immich-server`
   pod and of a `coredns` pod is denied, live; `kyverno test` cases).
5. WHEN the ServiceAccount `chaos-runner` creates or updates a
   CiliumNetworkPolicy THE ValidatingAdmissionPolicy `chaos-runner-scope`
   SHALL deny it
   unless its name is `chaos-dns-deny` or `chaos-egress-deny`, it carries
   the label `homelab.lilalala.com/chaos-experiment` and the annotation
   `homelab.lilalala.com/chaos-expires-at`, it has no `ingress`,
   `egress` or `ingressDeny` rules and no `specs` list, it has
   `egressDeny` rules, both `enableDefaultDeny` directions are `false`,
   and its `endpointSelector.matchLabels` is not empty (`kyverno test`
   cases as the runner's user: an allow rule, an allow rule in `specs`,
   an empty `endpointSelector`, a default-deny and a wrong name are
   denied; the two deny-only policies pass; the same request from
   another user is skipped).
6. THE namespace `chaos` SHALL be enforced by its network policy from its
   first sync: no ingress; egress only to cluster DNS, the API server,
   Prometheus on 9090 and the Pushgateway on 9091 (`kubectl -n chaos get
   cnp enforce-default-deny -o jsonpath='{.spec.enableDefaultDeny}'`
   shows both `true`, live).
7. THE runner SHALL have an off switch in git: with `DRY_RUN` `1` it
   evaluates every guard and logs what it would inject, and injects
   nothing (`tests/test_chaos_runner.py` dry-run case; the task 1 run's
   log).

## Requirement 2: The experiments and their hypotheses

**User story:** As the operator, I want each experiment to say what it
expects before it runs, so that a run proves or disproves something.

#### Acceptance criteria

1. THE catalogue SHALL list for each experiment its id, kind, target,
   affected apps, `recover_within`, `max_failed_probes`, `probe_covers`
   and whether it runs weekly or only on game days
   (`tests/test_chaos_runner.py` catalogue case: every field present,
   every affected app exists in `slo:app:info` of
   `platform/kube-prometheus-stack/routes/slo.yaml`, and the list of
   probe-blind experiments equals the one the test pins).
2. THE catalogue SHALL give every app of `slo:app:info` except `media`
   at least one `pod-kill` among its affected apps, and SHALL hold a
   `cnpg-primary-kill` for each CNPG cluster whose app has an SLO, a
   `dns-deny` per `pod-kill` target plus `immich/immich-server`, the
   `egress-deny` experiments of the design and one `envoy-restart`
   ([design, Catalogue](design.md#catalogue); catalogue case).
3. THE catalogue SHALL hold no experiment on the NAS, on iSCSI or on a
   node, and no kill of a pod with a volume of claim `immich-data`; a
   deny on such a pod leaves its volume mounted (catalogue case;
   Requirement 1.4 at admission).
4. WHEN a `pod-kill` or `cnpg-primary-kill` runs THE runner SHALL delete
   the one target pod with the default grace period and inject nothing
   else (`tests/test_chaos_runner.py` pod-kill case).
5. WHEN a `dns-deny` or `egress-deny` runs THE runner SHALL create one
   CiliumNetworkPolicy in the target namespace with only an `egressDeny`
   rule for the target's pods, hold it for 60 seconds, then delete it
   (`tests/test_chaos_runner.py` deny cases; the policy as rendered by the
   test passes `kyverno test`).
6. WHEN an `envoy-restart` runs THE runner SHALL delete the
   `cilium-envoy` pod on the node that holds the lease
   `kube-system/cilium-l2announce-gateway.cilium-gateway-shared`, and
   only on a game day (`tests/test_chaos_runner.py` envoy case).
7. THE hypothesis values SHALL follow one rule: for a kill,
   `recover_within` is twice the sum of the target's last measured
   start-to-Ready time and its `terminationGracePeriodSeconds`, rounded
   up to 30 seconds and at most 300 seconds; for a deny or
   `envoy-restart` it is 60 seconds; and `max_failed_probes` is
   (injection seconds + `recover_within`) / 30 + 1, with 0 injection
   seconds for a kill and 60 for a deny (the task 1 PR lists each
   measurement; catalogue case checks the formula and the bounds).
8. WHEN every affected app's probe succeeds and the target is Ready
   within `recover_within`, and no affected app exceeds
   `max_failed_probes`, THE runner SHALL record `pass`, else `fail`;
   for a probe-blind experiment the verdict is the target Ready within
   `recover_within` only, and the line carries the reason `probe-blind`
   (`tests/test_chaos_runner.py` verdict cases).

## Requirement 3: Guards before each experiment

**User story:** As the household, I want experiments only when someone
is around to fix what they break, and never on an app that has already
had a bad month.

#### Acceptance criteria

1. WHILE outside office hours, or WHEN the experiment's injection, its
   deadline and a two-minute settle would end after 16:00 Europe/Zurich,
   THE runner SHALL skip it (`tests/test_chaos_runner.py` window cases, including both
   daylight-saving switches).
2. THE runner SHALL run one experiment at a time: it SHALL skip the run
   while a Job of the namespace `chaos` labelled
   `app.kubernetes.io/component: runner`, other than its own (env
   `JOB_NAME`), is active, and SHALL wait until every affected app of
   the previous experiment has had `probe_success` 1 for two minutes
   before the next (`tests/test_chaos_runner.py` concurrency cases,
   including "an active `chaos-cleanup` Job does not skip the run").
3. IF the budget remaining of any affected app is under 0.5, THEN THE
   runner SHALL skip the experiment with the reason `budget`
   (`tests/test_chaos_runner.py` budget case).
4. IF the experiments of the last 30 days in the store have spent 10% or
   more of an affected app's budget, THEN THE runner SHALL skip the
   experiment with the reason `chaos-cap` (`tests/test_chaos_runner.py`
   cap case).
5. IF a page is firing, or `SLOErrorBudgetBurnFast`,
   `HomelabNodeNotReady` or `HomelabNASUnreachable` is firing for any
   app or node, THEN THE runner SHALL skip the experiment
   (`tests/test_chaos_runner.py` alert cases).
6. IF an Argo CD Application with the target namespace as destination is
   not Synced and Healthy, or finished a sync less than one hour ago,
   THEN THE runner SHALL skip the experiment, so an auto-rollback cannot
   revert a merge because of it
   ([decisions.md](../../../docs/decisions.md#automatic-rollback);
   `tests/test_chaos_runner.py` Argo cases).
7. IF an experiment affects `theater`, `watch` or `cinema` and
   `max_over_time(plex_streams[10m])` or
   `max_over_time(jellyfin_streams[10m])` is above 0 or absent, THEN THE
   runner SHALL skip it with the reason `streaming`
   (`tests/test_chaos_runner.py` stream cases).
8. IF a Job whose name contains `backup` or `prune` is active in the
   target namespace, THEN THE runner SHALL skip the experiment
   (`tests/test_chaos_runner.py` backup cases).
9. IF Prometheus does not answer or answers without a value the guard
   needs, THEN THE runner SHALL skip the experiment: a guard it cannot
   read is a guard that fails (`tests/test_chaos_runner.py` fail-closed
   case).

## Requirement 4: Abort and restore

**User story:** As the operator, I want a fault to end as soon as it
does more harm than expected, and never to outlive its run.

#### Acceptance criteria

1. WHILE an experiment runs THE runner SHALL read, every 15 seconds,
   `SLOErrorBudgetBurnFast` for the affected apps, every page, and the
   `.status.operationState.startedAt` of the Argo CD Applications of
   the target namespace, and WHEN one of those alerts fires that was not
   firing at the start, a sync of one of those Applications starts after
   the injection (reason `argo-sync`), or the deadline passes, THE
   runner SHALL restore, record `abort` with the reason, and run no
   further experiment that run (`tests/test_chaos_runner.py` abort
   cases).
2. Restore SHALL delete the experiment's CiliumNetworkPolicy; a pod kill
   has nothing to restore, its controller recreates the pod
   (`tests/test_chaos_runner.py` restore case).
3. WHEN the runner receives SIGTERM (the Job's `activeDeadlineSeconds`,
   a node drain) THE runner SHALL restore before it exits
   (`tests/test_chaos_runner.py` signal case).
4. THE CronJob `chaos-cleanup` SHALL run every 5 minutes from 10:02 to
   17:57 on weekdays (Europe/Zurich, `2-57/5 10-17 * * 1-5`) and delete
   every CiliumNetworkPolicy labelled
   `homelab.lilalala.com/chaos-experiment` whose
   `homelab.lilalala.com/chaos-expires-at` has passed; the runner SHALL
   set that annotation to the experiment's deadline. WHEN no runner Job
   other than its own is active and no unexpired chaos policy exists,
   cleanup SHALL delete the Pushgateway group `chaos-runner-active`
   (`tests/test_chaos_runner.py` cleanup cases, including a runner that
   died during a kill; live: no `chaos-*` CiliumNetworkPolicy outside a
   run, `kubectl get cnp -A | grep chaos-`).
5. THE runner SHALL create no Alertmanager silence: every alert an
   injection is expected to raise is INFO, the pages it could raise have
   a `for` longer than its deadline, and a page that fires anyway is a
   finding a person must see ([design, No silence](design.md#no-silence);
   `tests/test_chaos_runner.py`: the runner has no Alertmanager address
   and its network policy no egress to Alertmanager).

## Requirement 5: A report per run

**User story:** As the operator, I want each run to leave a record I can
read later, so that the experiments' history shows what the cluster
survives.

#### Acceptance criteria

1. THE runner SHALL write one JSON line per experiment, with `run`,
   `mode`, `experiment`, `kind`, `target`, `apps`, `result` (`pass`,
   `fail`, `skip`, `abort`), `reason`, `injected_at`, `restored_at`,
   `recovered_at`, `recovery_seconds`, `failed_probes` and `budget_spent`
   per app, to its log and to the store
   (`tests/test_chaos_runner.py` report case; live: `kubectl -n chaos get
   cm chaos-runs` holds the run's lines).
2. THE runner SHALL push the metrics of
   [design, Report](design.md#report) to the Pushgateway, job
   `chaos-runner` (`chaos_run_last_timestamp_seconds` present in
   Prometheus after a run, live).
3. THE Homelab dashboard (`homelab-overview`) SHALL have a "Chaos experiments" row
   under its service levels: the last result, recovery time and failed
   probes per experiment, and the budget chaos spent per app over 30
   days (`tests/test_dashboards.py`; the panels show the first run, live).
4. WHEN an experiment's latest result is `fail` or `abort`
   THE alert `ChaosExperimentFailed` (`action: review`) SHALL fire, with
   a runbook, SHALL not clear when the Pushgateway is rescheduled, and
   SHALL clear once a later run passes, even after a reschedule
   (promtool cases: one with a series gap; a fail on pod A then a pass
   on pod B clears the alert).
5. WHEN no run has been recorded for 15 days THE alert `ChaosRunsStale`
   (`action: review`) SHALL fire, with a runbook, and SHALL not fire
   because the Pushgateway was rescheduled (promtool cases, one with a
   series gap).
6. WHILE a fault is injected THE alert `ChaosExperimentActive`
   (`action: auto`) SHALL fire, so the Homelab / Automation dashboard
   marks the injection next to the burn it causes (promtool cases).

## Requirement 6: Schedules

**User story:** As the operator, I want chaos on a fixed rhythm, small
every week and complete once a month, without remembering to start it.

#### Acceptance criteria

1. THE CronJob `chaos-runner` SHALL run on Tuesdays at 10:30
   Europe/Zurich (`timeZone: Europe/Zurich`), `concurrencyPolicy:
   Forbid` (`tests/test_chaos_runner.py` manifest case).
2. A weekly run SHALL run every weekly `pod-kill`, and one
   `cnpg-primary-kill`, one `dns-deny` and one `egress-deny` chosen by
   the ISO week number modulo the length of each list
   (`tests/test_chaos_runner.py` rotation case).
3. WHEN the run starts on the first Tuesday of a month and the last three
   weekly runs in the store are clean THE runner SHALL run a game day:
   every experiment of the catalogue in catalogue order; else it SHALL
   run a weekly run (`tests/test_chaos_runner.py` mode cases).
4. A run started by hand (`kubectl -n chaos create job
   --from=cronjob/chaos-runner chaos-manual-<yyyymmdd>`) SHALL apply the
   same mode choice and every guard (`tests/test_chaos_runner.py` mode
   cases; the runbook's command, run once in task 3 in dry run).

## Requirement 7: Documented

**User story:** As a reader of the public repository, I want to know what
is broken on purpose, when, and how to stop it.

#### Acceptance criteria

1. `docs/sre.md` SHALL have a section "Chaos experiments": the guards,
   the budget rule and cap, the schedules, and the rule that chaos spends
   budget like any other failure (links resolve in repo-policy).
2. `docs/runbooks/chaos-experiments.md` SHALL say how to read a report,
   start a run by hand, stop the runner (`DRY_RUN`, `suspend`), remove a
   leftover policy, and run and announce a game day (repo-policy
   `spec-lifecycle` and link checks).
3. `docs/decisions.md` SHALL record "Chaos without a chaos framework"
   with its reason and the rejected options (link check).
4. WHEN the spec closes THE closing PR SHALL open an issue for a worker
   reboot experiment, labelled `blocked` on #776 and #1488 (the issue
   number in the closing PR).

## Decided defaults

| Topic | Default | Reason |
| --- | --- | --- |
| Tooling | A Python runner in the repo, no Chaos Mesh or LitmusChaos | Both need a privileged node daemon with the runtime socket ([design, Overview](design.md#overview)) |
| Namespace | `chaos`, platform layer, its own Application | Least privilege: no Talos API access, unlike `system-upgrade` |
| Faults | `pod-kill`, `cnpg-primary-kill`, `dns-deny`, `egress-deny`, `envoy-restart` | What a pod-level runner can inject and undo; each has a recovery path to prove |
| Not injected | NAS, iSCSI, `immich-data`, node reboot | The issue's rule; pod policy cannot reach host mounts; cp-3 is degrading (#776, #1488) |
| `media` (Immich) | No `pod-kill`: its server mounts `immich-data` | The volume is never touched beyond reading; `dns-deny` and `egress-deny` still cover Immich |
| Admission | A native ValidatingAdmissionPolicy `chaos-runner-scope` in `platform/chaos/`, `failurePolicy: Fail`, binding `[Deny]` | Evaluated in the API server, `kube-system` included; Kyverno's webhooks skip `kube-system`, ValidatingPolicies here ship in Audit unless listed, and `forceFailurePolicyIgnore` fails open ([design, Admission policy](design.md#admission-policy)) |
| Hypotheses | Kills: `recover_within` = 2 x (the measured start-to-Ready + `terminationGracePeriodSeconds`), rounded up to 30 s, at most 300 s; denies and `envoy-restart`: 60 s; probe-blind experiments judged on the target's recovery only | Evidence, not a guess; a kill's deadline (at most 600 s) stays under the 30-minute `for` of the pages one app can raise, and `envoy-restart`'s (120 s) under `GatewayDown`'s 5 minutes |
| Window | Weekdays 10:00-16:00 Europe/Zurich, the run on Tuesdays at 10:30 | The operator is around; nightly backups run between 00:00 and 06:00 UTC; the monthly prunes on the 1st at midday are skipped by the backup guard |
| Budget guard | Skip when an affected app's budget remaining is under 0.5 | Chaos spends spare budget only |
| Chaos cap | At most 10% of an app's budget in 30 days | One app's experiments cannot drive it to "at risk" alone |
| Abort | `SLOErrorBudgetBurnFast` or any page firing, a sync of the target's Application, or the deadline; the rest of that run is dropped | The burn alert is the SLO's own signal; a sync during a fault could be reverted by auto-rollback; the deadline is the hypothesis' |
| Silence | None | Expected alerts are INFO; a page during chaos is a finding ([design, No silence](design.md#no-silence)) |
| Report | JSON lines in the log and the ConfigMap `chaos-runs`; metrics to the Pushgateway | Months of history without a database; Prometheus keeps 30 days |
| Game day | First Tuesday of the month, after three clean weekly runs | The issue's "then a monthly game day"; the gate is in code |
| Household impact (Q) | **Proposed, awaiting the operator:** yes, an app may be down for up to a few minutes on weekdays from 10:00 to 16:00 Zurich, one app at a time, never Plex or Jellyfin during an active stream (`plex_streams` and `jellyfin_streams` 0), and the monthly game day announced to the household that morning | The household question of #733; the spec holds either way: a "no" keeps `DRY_RUN` at `1` (weekly dry runs, docs written in task 3) and task 4 becomes an issue labelled `blocked` |

## Out of scope

- The NAS, iSCSI and `immich-data`: never injected. The NAS maintenance
  window is their drill.
- A node reboot: a new issue when the spec closes (Requirement 7.4).
- Chaos Mesh, LitmusChaos and any operator with a node daemon.
- Large losses (a node, the NAS, the house, the AWS account): the
  disaster-recovery strategy (#918).
- Latency injection and CPU or memory stress: they need `NET_ADMIN` or a
  privileged sidecar in the target pod.
- The platform figure (`app="platform"`, the outside probe): no
  experiment is aimed at the WAN path.
- Apps without an SLO (Audiobookshelf, Calibre-Web, Home Assistant,
  Jamulus): chaos here is tied to SLOs.
