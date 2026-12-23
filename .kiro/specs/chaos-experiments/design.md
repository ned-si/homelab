# Design: chaos-experiments

## Overview

One Python script, `platform/chaos/runner.py`, run weekly by a CronJob in
a new namespace `chaos`, reads a catalogue of experiments, checks its
guards against Prometheus and the Kubernetes API, injects one fault at a
time through the API (a pod delete, or a deny-only CiliumNetworkPolicy),
watches the affected apps' public probes, restores, and writes one JSON
line per experiment to its log and to a ConfigMap. Its rights are a few
verbs in the target namespaces, narrowed further at admission by a
native ValidatingAdmissionPolicy. Everything it measures comes from the SLO
series that already exist ([sre.md](../../../docs/sre.md#error-budget-policy)).

Technology locked by this design: Python 3 standard library on the pinned
`python` Alpine image already used by `iscsi-autorecover`; the
Kubernetes API through the ServiceAccount token; Prometheus's HTTP API;
the existing Pushgateway in `backup-verify`; CiliumNetworkPolicy
`egressDeny`; a `ValidatingAdmissionPolicy` and its binding
(`admissionregistration.k8s.io/v1`, evaluated in the API server),
tested with the `kyverno test` CLI (Kyverno 1.20.0 live on 2026-12-23);
Kustomize rendered into
`deploy/platform/chaos/`; pytest, promtool and `kyverno test` in CI.

### Why no chaos framework

Rejected:

- **Chaos Mesh** and **LitmusChaos** (the issue's proposal). Both run a
  privileged DaemonSet with the container runtime socket and host
  namespaces to inject faults. The cluster's posture is built to refuse
  exactly that: the Kyverno baseline in Deny (`disallow-container-sock-mounts`,
  host namespaces, privileged), Tetragon's `RuntimeEscapeToHost` page.
  Each would need PolicyExceptions wider than any workload has today,
  and an operator with cluster-wide write rights. What they add over a
  pod delete and a network deny (latency, CPU stress, clock skew, kernel
  faults) is out of scope here.
- **kube-monkey**: pod kills only, on a random schedule, with no budget
  guard and no network faults; the guards and the report would still be
  written here, around it.
- **A shell script from the operator's Mac**: needs the admin kubeconfig
  and the operator at the keyboard every week, and its guards would run
  off the cluster's clock and network.

## Namespace and wiring

- Namespace `chaos` in `infrastructure/namespaces/namespaces.yaml`, the
  three PSA labels `restricted`, `Delete=false,Prune=false`.
- Application `clusters/homelab/platform/chaos.yaml`, project
  `platform`, sync wave `21` (after kube-prometheus-stack's PrometheusRule
  CRD, like `iscsi-autorecover`), `prune: true`, `selfHeal: true`, and
  `ignoreDifferences` on `/data` of the ConfigMap `chaos-runs` (the runs
  write it) with `syncOptions: [ServerSideApply=true,
  RespectIgnoreDifferences=true]`, as in
  `clusters/homelab/platform/iscsi-autorecover.yaml`: without the second
  option a sync rewrites `chaos-runs` and deletes its history. Its line in
  `clusters/homelab/platform/kustomization.yaml`.
- `platform/chaos/`: `kustomization.yaml` (namespace `chaos`,
  `configMapGenerator` `chaos-runner` from `runner.py` and
  `experiments.yaml`), `cronjob.yaml` (both CronJobs, the ServiceAccount,
  the ConfigMap `chaos-runs`), `rbac.yaml`, `admission.yaml`
  ([Admission policy](#admission-policy)), `rules.yaml`.
- `clusters/homelab/bootstrap/project-platform.yaml`:
  `ValidatingAdmissionPolicy` and `ValidatingAdmissionPolicyBinding`
  (`admissionregistration.k8s.io`) in `clusterResourceWhitelist`, with a
  comment naming `chaos-runner-scope`. The project already allows
  `MutatingAdmissionPolicy` and `ValidatingWebhookConfiguration`; today
  only the `infrastructure` project allows the two kinds.
- `ci/non-backup-cronjobs.txt` gets `chaos/chaos-runner` and
  `chaos/chaos-cleanup` while they ship suspended (tasks 1 and 2); task
  3 moves them to `ci/active-cronjobs.txt` with `suspend: false` and
  `DRY_RUN` still `1`, the `cronjob-active` rule's "first run seen to
  work". Only task 4 sets `DRY_RUN` to `0`.

Rejected: the runner in `system-upgrade` beside the autorecovers. That
namespace is the one Talos grants API access to
(`talos/patches/talosctl/controlplane/talos-api-access.yaml`); the runner
needs no Talos access, and a node reboot is out of scope.

## Runner

`platform/chaos/runner.py`, two commands:

- `run`: one run, below.
- `cleanup`: delete every CiliumNetworkPolicy labelled
  `homelab.lilalala.com/chaos-experiment` whose
  `homelab.lilalala.com/chaos-expires-at` (RFC 3339, UTC) has passed, in
  the target namespaces of the catalogue. Then, when no runner Job other
  than its own is active and no unexpired chaos policy is left, delete
  the Pushgateway group (`DELETE /metrics/job/chaos-runner-active`): a
  runner that died during a kill leaves no policy behind, only a stale
  `chaos_experiment_active` 1.

A runner Job is a Job of namespace `chaos` labelled
`app.kubernetes.io/component: runner`, the label of the `chaos-runner`
jobTemplate (`kubectl create job --from=cronjob/chaos-runner` copies
it); `chaos-cleanup`'s jobTemplate carries `component: cleanup`. Each
pod knows its own Job from env `JOB_NAME`, set through the downward API
from `metadata.labels['batch.kubernetes.io/job-name']`.

A run:

1. `cleanup` first, so a leftover of a crashed run never overlaps a new
   fault.
2. Another runner Job active (`status.active` above 0, name not
   `JOB_NAME`): log `skip run: concurrent` and exit 0. An active
   `chaos-cleanup` Job does not count.
3. Choose the mode ([Schedules](#schedules)) and the list of
   experiments.
4. Per experiment, in order: the [guards](#guards); on a failed guard,
   record `skip` with the guard's name and go on. Else inject, watch,
   restore, measure, record, then settle: wait until every affected
   app's `probe_success` has been 1 for 2 minutes (at most 10 minutes;
   past that, record the run as `abort`, reason `no-settle`, and stop).
5. On `abort`, restore and stop: no further experiment that run.
6. Rewrite the store, push the metrics ([Report](#report)), exit 0. Exit
   1 only when the run cannot read the catalogue or write the store.

Kubernetes API calls use `urllib` with the token and CA at
`/var/run/secrets/kubernetes.io/serviceaccount/`, the pattern of
`platform/iscsi-autorecover/autorecover.py`. Prometheus is
`http://kube-prometheus-stack-prometheus.monitoring.svc:9090`, the
Pushgateway `http://pushgateway.backup-verify.svc:9091`. Every call has
a 10-second timeout.

Time: the window is in Europe/Zurich, read with
`zoneinfo.ZoneInfo("Europe/Zurich")`. Task 1 checks that the pinned
image carries the time-zone database: `python3 -c 'import zoneinfo;
print(zoneinfo.ZoneInfo("Europe/Zurich"))'` in that image prints
`Europe/Zurich`. If it raises `ZoneInfoNotFoundError`, the runner
computes the offset itself (UTC+2 from 01:00 UTC on the last Sunday of
March to 01:00 UTC on the last Sunday of October, UTC+1 otherwise, the
EU rule) and the task's PR says why. Either way the tests cover both
switch days.

`DRY_RUN`: `1` evaluates every guard, logs `would inject <experiment>`
and records `skip`, reason `dry-run`; it deletes nothing and creates
nothing. It is the off switch in git, like the autorecovers'.

Job spec (both CronJobs): the jobTemplate label
`app.kubernetes.io/component` (`runner` or `cleanup`), the pod label
`app.kubernetes.io/name: chaos-runner`, env `JOB_NAME` from the
downward API, `restartPolicy: Never`, `backoffLimit: 0`
(the next schedule is the retry), `activeDeadlineSeconds` 21600 for
`chaos-runner` (the window is 6 hours) and 120 for `chaos-cleanup`,
`terminationGracePeriodSeconds: 60` so the SIGTERM handler can restore;
the pod: `automountServiceAccountToken: true`, `enableServiceLinks:
false`, uid and gid 65534, `runAsNonRoot`, `seccompProfile:
RuntimeDefault`, `readOnlyRootFilesystem`, every capability dropped,
`/tmp` a memory `emptyDir` of 16Mi, requests 10m CPU and 32Mi, limit
128Mi. The image: the `python` Alpine image pinned by digest with the
Renovate comment, the same reference as `iscsi-autorecover`'s.

## Catalogue

`platform/chaos/experiments.yaml`, in run order. `recover_within` (s)
and `max_failed_probes` come from the rule of Requirement 2.7; task 1
measures the kills' start-to-Ready times from each target's last restart
(`status.startTime` to the `Ready` condition's `lastTransitionTime`),
reads each target's `terminationGracePeriodSeconds`, and writes both in
its PR. Start-to-Ready alone misses the old pod's termination and, for a
pod with an RWO iSCSI volume whose replacement lands on another control
plane (`stateful-on-control-planes` spreads them), the detach and
attach; the grace period in the formula and the factor 2 cover them, up
to the 300 s bound.

`probe_covers` says whether the affected apps' public probes exercise
the fault. Known `false` on 2026-12-23: the four arr
`cnpg-primary-kill`s (the `theater` probe is
`https://theater.lilalala.com/oauth2/sign_in`, served by `theater-sso`
without the arrs) and `egress-immich-db` (the `media` probe is
`/api/server/ping`). Task 1 sets the field for every experiment from
its probe's URL in `platform/blackbox-exporter/probes/probes.yaml` and
lists the probe-blind ones in its PR; the catalogue test pins that
list. A probe-blind `pass` proves only that the target recovered.

| Id | Kind | Target | Affected apps | Runs |
| --- | --- | --- | --- | --- |
| `kill-keycloak` | `pod-kill` | `keycloak/keycloak` | `auth` | weekly |
| `kill-paperless` | `pod-kill` | `paperless/paperless` | `archive` | weekly |
| `kill-syncthing` | `pod-kill` | `syncthing/syncthing` (StatefulSet) | `syncthing` | weekly |
| `kill-mealie` | `pod-kill` | `mealie/mealie` | `cook` | weekly |
| `kill-jellyfin` | `pod-kill` | `theater/jellyfin` | `cinema` | weekly |
| `kill-theater-sso` | `pod-kill` | `theater/theater-sso` | `theater` | weekly |
| `kill-plex` | `pod-kill` | `theater/plex` | `watch` | weekly |
| `kill-homelab-dashboard` | `pod-kill` | `homelab-dashboard/homelab-dashboard-web` | `homelab` | weekly |
| `kill-website` | `pod-kill` | `website/website` | `nedsi`, `blog`, `techradar`, `charts` | weekly |
| `kill-seerr` | `pod-kill` | `seerr/seerr` | `wishlist` | weekly |
| `cnpg-<cluster>` | `cnpg-primary-kill` | `keycloak/keycloak-db`, `immich/immich-db`, `mealie/mealie-postgresql`, `seerr/seerr-postgresql`, `theater/sonarr-postgresql`, `theater/radarr-postgresql`, `theater/prowlarr-postgresql`, `theater/lidarr-postgresql` | `auth`, `media`, `cook`, `wishlist`, `theater` (the four arr clusters) | weekly, one by rotation |
| `dns-<target>` | `dns-deny` | the ten `pod-kill` targets and `immich/immich-server` | the target's | weekly, one by rotation |
| `egress-mealie-db` | `egress-deny` | `mealie/mealie` to `cnpg.io/cluster=mealie-postgresql`, 5432 | `cook` | weekly, by rotation |
| `egress-seerr-db` | `egress-deny` | `seerr/seerr` to `cnpg.io/cluster=seerr-postgresql`, 5432 | `wishlist` | weekly, by rotation |
| `egress-keycloak-db` | `egress-deny` | `keycloak/keycloak` to `cnpg.io/cluster=keycloak-db`, 5432 | `auth` | weekly, by rotation |
| `egress-paperless-valkey` | `egress-deny` | `paperless/paperless` to `app.kubernetes.io/name=valkey`, 6379 | `archive` | weekly, by rotation |
| `egress-immich-db` | `egress-deny` | `immich/immich-server` to `cnpg.io/cluster=immich-db`, 5432 | `media` | weekly, by rotation |
| `envoy-gateway` | `envoy-restart` | `kube-system/cilium-envoy` on the Gateway lease holder | every app of `slo:app:info` | game day only |

Read 2026-12-23: 14 apps in `slo:app:info` (`archive`, `auth`, `blog`,
`charts`, `cinema`, `cook`, `homelab`, `media`, `nedsi`, `syncthing`,
`techradar`, `theater`, `watch`, `wishlist`); 9 CNPG clusters, each one
instance with a PodDisruptionBudget of 0 allowed disruptions (a delete is
not an eviction, so the PDB does not stop it); `home-assistant-postgresql`
is left out, Home Assistant has no SLO. The lease
`cilium-l2announce-gateway.cilium-gateway-shared` was held by
`homelab-w-1`; `cilium-envoy` is a DaemonSet with one pod per node.

What each kind does:

- `pod-kill`: list the target controller's pods by its selector, delete
  the one Running pod (default grace period). Recovered when a pod with a
  new UID is Ready and every affected app's latest `probe_success` is 1.
- `cnpg-primary-kill`: read the Cluster's `.status.currentPrimary`,
  delete that pod. Recovered when the Cluster's `.status.readyInstances`
  equals `.status.instances` and the primary pod is Ready, and the
  affected apps' probes succeed. CNPG recreates the instance pod on its
  PVC; it does not touch the volume.
- `dns-deny`: create `chaos-dns-deny` in the target namespace:

  ```yaml
  apiVersion: cilium.io/v2
  kind: CiliumNetworkPolicy
  metadata:
    name: chaos-dns-deny
    labels: {homelab.lilalala.com/chaos-experiment: dns-mealie}
    annotations: {homelab.lilalala.com/chaos-expires-at: "2026-12-29T09:42:00Z"}
  spec:
    endpointSelector: {matchLabels: <the target's selector>}
    enableDefaultDeny: {ingress: false, egress: false}
    egressDeny:
      - toEndpoints:
          - matchLabels:
              io.kubernetes.pod.namespace: kube-system
              k8s-app: kube-dns
        toPorts:
          - ports: [{port: "53", protocol: UDP}, {port: "53", protocol: TCP}]
  ```

  A deny overrides every allow, including the DNS rule of the
  namespace's `enforce-default-deny`, and with default-deny off it
  blocks nothing else: the pattern of
  `infrastructure/network-policies/95-nas-egress.yaml`. Held 60 seconds,
  then deleted. Recovered as for a kill, without the new UID.
- `egress-deny`: the same, named `chaos-egress-deny`, with the
  dependency's labels and port in `toEndpoints`. Whether Cilium drops
  connections opened before the deny is not assumed: an app with a
  pooled database connection may not notice the cut, and that is a
  result the report records.
- `envoy-restart`: read the lease holder, delete the `cilium-envoy` pod
  on that node. Recovered when the DaemonSet's pod on the node is Ready
  and every app's probe succeeds. Every app's budget is spent at once,
  which is why it runs only on game days and needs every app above the
  budget guard.

Rejected:

- `immich/immich-server` in `pod-kill`: it mounts `immich-data`
  (read 2026-12-23), and the volume is never touched beyond reading; a
  kill restages the iSCSI mount. Its DNS and database dependency are
  still exercised.
- Faults on the NAS or iSCSI through a CiliumNetworkPolicy: the kubelet's
  and iscsid's traffic is host traffic, which pod policies do not see
  ([nfs-hardening.md](../../../docs/runbooks/nfs-hardening.md#what-network-policy-does-not-cover)).
  `scripts/nas-maintenance.sh` already takes every NAS consumer down and
  back end to end; `node-autorecover` and `iscsi-autorecover` ride out a
  NAS reboot.
- A worker reboot (`talosctl reboot` of `homelab-w-1`): it needs the
  Talos API, every app's budget pays for the Prometheus reschedule
  ([sre.md](../../../docs/sre.md#service-level)), and on 2026-12-23 the
  control plane `homelab-cp-3` had 23 kube-apiserver restarts in 7 days
  (#776; etcd fsync #1488). Its own issue when this spec closes.
- Random targets and times: a fixed order and a fixed weekly slot make
  a failure reproducible and the cost predictable.

## Guards

Before each experiment, every guard of Requirement 3, in this order, the
first failure named in the `skip` line:

| Guard | Read from | Skip reason |
| --- | --- | --- |
| Office hours, and the experiment ends by 16:00 | the runner's clock | `window` |
| Affected apps' budget remaining at least 0.5 | `slo:error_budget_remaining:ratio_rate30d{app=~"<apps>"}` | `budget` |
| Chaos spent under 10% of each affected app's budget in 30 days | the store | `chaos-cap` |
| No page firing | `ALERTS{alertstate="firing", action="human", alertname!="Watchdog"}` | `page` |
| No fast burn, node or NAS outage | `ALERTS{alertstate="firing", alertname=~"SLOErrorBudgetBurnFast\|HomelabNodeNotReady\|HomelabNASUnreachable"}` | `outage` |
| Argo CD Applications of the namespace Synced, Healthy, last sync over an hour old | `applications.argoproj.io` in `argo`, `.spec.destination.namespace`, `.status.sync.status`, `.status.health.status`, `.status.operationState.finishedAt` | `argo` |
| No stream, when `theater`, `watch` or `cinema` is affected | `max_over_time(plex_streams[10m])`, `max_over_time(jellyfin_streams[10m])` (usage-exporter, every 300 s) | `streaming` |
| No backup or prune Job running in the namespace | Jobs of the namespace, active, name containing `backup` or `prune` | `backup` |

An unreadable value fails its guard (`unreadable:<guard>`).

The budget threshold, 0.5, is twice the "at risk" boundary of the
error-budget policy (0.25): chaos spends only budget that is clearly
spare. On 2026-12-23 no app was above it (highest: `blog` 0.14; six apps
at or below 0), and two pages were firing (`ArgoCDAppStillDegraded`,
`TalosConfigDrift`): every experiment would have been skipped that day.
That is the guard working; the first live runs wait for budgets to
recover in the 30-day window. Rejected: 0.25 (an experiment could take
an app into "at risk" and change the next agent pass), no threshold
(chaos on an exhausted budget is the opposite of the policy).

The chaos cap: each experiment spends at most `max_failed_probes` x 30 s.
With the rule of Requirement 2.7, a 120-second kill allows 5 failed
probes, 150 seconds, 1.2% of a month's budget. A weekly run touches most
apps once (about 1% each), a game day up to four times; 10% in 30 days
leaves room for both and stops a run of failures from eating the
budget.

The Argo guard keeps auto-rollback out of it: Argo CD reports a pod
restart as Degraded for about a minute, and auto-rollback reverts only a
commit merged under an hour ago that changed the Application
([decisions.md](../../../docs/decisions.md#automatic-rollback)). With no
sync in the last hour, there is nothing to revert.

Backups run at night: the CNPG ScheduledBackups between 00:00 and 01:20
UTC, the restic CronJobs between 01:30 and 06:00 UTC, the restore tests
on weekends (read 2026-12-23). The monthly restic prunes run on the 1st
between 12:00 and 13:45 UTC, 13:00-15:45 Zurich across the year, since
the CronJobs set no `timeZone` (`syncthing-prune` at 12:00 in
`apps/syncthing/backup.yaml`, then mealie, paperless, evcc, theater,
books, `immich-library-prune` and home): inside the window when the 1st
is a Tuesday. They talk to S3 only, but they hold the repository lock
for a while, so the guard matches `backup|prune` and skips the
namespace's experiments while one runs. It also covers a late or
hand-started backup.

## Abort and restore

While a fault is injected and until recovery or the deadline, every 15
seconds:

- `ALERTS{alertstate="firing", alertname="SLOErrorBudgetBurnFast", app=~"<apps>"}`
  and every page: one that was not firing at the injection aborts.
- The Argo CD Applications of the target namespace: one whose
  `.status.operationState.startedAt` is after the injection aborts with
  reason `argo-sync`. A Renovate automerge that syncs the target during
  the fault would otherwise get the chaos-caused Degraded pinned on its
  revision, and auto-rollback reverts it
  ([decisions.md](../../../docs/decisions.md#automatic-rollback)).
- The deadline: twice `recover_within` after the injection's end.

Abort: restore, record `abort` with the alert name, `argo-sync` or
`deadline`, and stop the run: no further experiment that run
(Requirement 4.1). The next run is the next schedule or a hand start. Restore is idempotent: delete `chaos-dns-deny` or
`chaos-egress-deny` (a 404 is success); kills have nothing to restore.

`SLOErrorBudgetBurnFast` fires when the 1-hour error ratio passes
7.2% (about 4.3 minutes of failed probes in an hour) and the 5-minute
one too, for 2 minutes: a backstop behind the deadline, not the first
signal.

SIGTERM (the Job's deadline, a drain): the handler restores and exits.
A killed node gives no signal; the CronJob `chaos-cleanup` (`2-57/5
10-17 * * 1-5`, `timeZone: Europe/Zurich`, `runner.py cleanup`) deletes
any expired chaos policy within 5 minutes of its deadline, and every run
starts with the same cleanup. The offset of 2 minutes keeps it from
starting at 10:30 together with `chaos-runner`. Rejected: a Kyverno DeletingPolicy on the
annotation (a second implementation of "expired", outside the runner's
tests); no dead-man (a DNS deny left by a crashed run would hold an app
down until the next week).

## No silence

No experiment is wrapped in `scripts/maintenance-silence.sh`. A silence
of the target for the expected alerts was considered and rejected:

- The alerts an injection is expected to raise are INFO and notify
  nobody: `PodNotReady`, `ServiceHasNoReadyBackend`,
  `StatefulSetHasNoReadyReplica`, `ArgoCDAppDegraded`,
  `SLOErrorBudgetBurnFast` ([sre.md](../../../docs/sre.md#paging)).
- The pages one app can raise (`SLOErrorBudgetBurnFastPersistent`,
  `ArgoCDAppStillDegraded`, both 30 minutes) take longer than any
  deadline (at most 600 s); `GatewayDown` (5 minutes) is longer than
  `envoy-restart`'s 120 s.
- A page that fires anyway is the finding: the operator, around by the
  window, has to see it.
- `maintenance-silence.sh <namespace>` silences every alert of the
  namespace, the SLO pages included, and needs `pods/exec` in
  `monitoring`, which the runner must not have.

## RBAC

`platform/chaos/rbac.yaml`:

- ClusterRole `chaos-runner-target`: pods `get`, `list`, `delete`;
  `apps` Deployments and StatefulSets `get`, `list`;
  `postgresql.cnpg.io` clusters `get`, `list`; `cilium.io`
  ciliumnetworkpolicies `create`, `list`, and `get`, `delete` with
  `resourceNames: [chaos-dns-deny, chaos-egress-deny]`; `batch` jobs
  `list`. Bound by a RoleBinding in each target namespace: `keycloak`,
  `paperless`, `syncthing`, `mealie`, `theater`, `homelab-dashboard`,
  `website`, `seerr`, `immich`.
- Role `chaos-runner-envoy` in `kube-system`: pods `get`, `list`,
  `delete`; `coordination.k8s.io` leases `get` with `resourceNames:
  [cilium-l2announce-gateway.cilium-gateway-shared]`. The `delete`
  covers every pod of `kube-system` in RBAC; the admission policy
  narrows it to `cilium-envoy`.
- Role `chaos-runner-argo` in `argo`: `argoproj.io` applications `get`,
  `list`.
- Role `chaos-runner` in `chaos`: configmaps `get`, `update` with
  `resourceNames: [chaos-runs]`; `batch` jobs `list`.

No ClusterRoleBinding: nothing cluster-wide. `create` cannot be limited
by name in RBAC, and `delete` on pods covers every pod of a namespace;
the admission policy below closes both gaps.

## Admission policy

`platform/chaos/admission.yaml`: a native `ValidatingAdmissionPolicy`
`chaos-runner-scope` and its `ValidatingAdmissionPolicyBinding`
(`admissionregistration.k8s.io/v1`). The API server evaluates it in
process, with no webhook, in every namespace, `kube-system` included.
The cluster already runs native ones (`gateway.cilium.io`,
`safe-upgrades.gateway.networking.k8s.io`). Tests in
`policies/kyverno/tests/chaos-runner-scope/`, run by `kyverno test` in
the `render` job. Their `user-info.yaml` (`apiVersion:
cli.kyverno.io/v1alpha1`, `kind: UserInfo`, `userInfo: {username:
system:serviceaccount:chaos:chaos-runner}`), named by the `userinfo`
field of `kyverno-test.yaml`, gives the cases the runner's identity:
without it the `matchCondition` below matches nothing and every case
reports `skip`. One case with another user must `skip`.

```yaml
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicy
metadata: {name: chaos-runner-scope}
spec:
  failurePolicy: Fail
  matchConstraints:
    resourceRules:
      - {apiGroups: [""], apiVersions: [v1], operations: [DELETE], resources: [pods]}
      - {apiGroups: [cilium.io], apiVersions: [v2], operations: [CREATE, UPDATE], resources: [ciliumnetworkpolicies]}
  matchConditions:
    - name: chaos-runner-only
      expression: request.userInfo.username == 'system:serviceaccount:chaos:chaos-runner'
  validations: [] # the three rules below, in CEL
---
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicyBinding
metadata: {name: chaos-runner-scope}
spec:
  policyName: chaos-runner-scope
  validationActions: [Deny]
```

The `matchCondition` limits it to the runner's ServiceAccount, so no
other request is evaluated and nothing else can be blocked by it.

| Request | Admitted only when |
| --- | --- |
| `DELETE` pods in `kube-system` | `oldObject` is labelled `k8s-app: cilium-envoy` |
| `DELETE` pods anywhere | no volume of `oldObject` has `persistentVolumeClaim.claimName == 'immich-data'` |
| `CREATE`, `UPDATE` ciliumnetworkpolicies | name `chaos-dns-deny` or `chaos-egress-deny`; the label and the annotation of Requirement 1.5; no `specs` list; `spec` has `egressDeny` and no `ingress`, `egress` or `ingressDeny`; `spec.enableDefaultDeny.ingress` and `.egress` both `false`; `spec.endpointSelector.matchLabels` non-empty |

A CiliumNetworkPolicy carries its rules in `spec` or in the list
`specs`, so the rule refuses `specs` outright: an allow rule there would
open the hole the policy exists to close. The non-empty selector stops a
runner bug from denying DNS to a whole namespace. The rule's spec part,
in CEL:

```cel
!has(object.specs) &&
has(object.spec) &&
!has(object.spec.ingress) && !has(object.spec.egress) && !has(object.spec.ingressDeny) &&
has(object.spec.egressDeny) &&
has(object.spec.enableDefaultDeny) &&
object.spec.enableDefaultDeny.ingress == false && object.spec.enableDefaultDeny.egress == false &&
has(object.spec.endpointSelector.matchLabels) && size(object.spec.endpointSelector.matchLabels) > 0
```

`failurePolicy: Fail`: a policy the API server cannot evaluate (a CEL
error, a missing field) denies the runner's request, the safe side. The
objects are cluster-scoped: task 1 checks that the render under
`deploy/platform/chaos/` gives them no `metadata.namespace`. The live
check of each rule is a server-side dry run with impersonation, which
runs admission and changes nothing: `kubectl delete pod <immich-server
pod> -n immich --dry-run=server
--as=system:serviceaccount:chaos:chaos-runner` is denied by
`chaos-runner-scope`. Task 1 also confirms that the `kyverno test` CLI
evaluates the policy with its binding on the `DELETE` cases; if it does
not, the dry runs are those rules' only check and the task's PR says
so.

Rejected:

- RBAC alone: a bug in the runner could delete `coredns` or open an
  allow-list hole with an allow policy.
- A Kyverno `ValidatingPolicy` in `infrastructure/kyverno-policies/`:
  Kyverno's webhooks skip `kube-system` (the `namespaceSelector` in
  `infrastructure/kyverno/values.yaml`), so the Envoy-only rule would
  never run; that kustomization patches every ValidatingPolicy to
  `[Audit]` with `failurePolicy: Ignore` unless its name is in the Deny
  list (kept equal to `BLOCKING` in `scripts/ci/kyverno.sh`); and
  `forceFailurePolicyIgnore` makes every Kyverno webhook admit
  everything when Kyverno is down.

## Network

`infrastructure/network-policies/86-chaos.yaml`, the
`86-iscsi-autorecover.yaml` pattern, and a `chaos` switch in
`90-enforcement.yaml` with ingress and egress `true` from the first
sync:

- `chaos-runner` (selector `app.kubernetes.io/name: chaos-runner`, both
  CronJobs' pods): egress to cluster DNS; the entity `kube-apiserver` on
  6443; `monitoring` pods `app.kubernetes.io/name: prometheus` on 9090;
  `backup-verify` pods `app.kubernetes.io/name: pushgateway` on 9091. No
  ingress rule.

The counterparts, since both targets are enforced:

- `88-monitoring.yaml`, policy `prometheus`: ingress from `chaos` pods
  `app.kubernetes.io/name: chaos-runner` on 9090, with a comment naming
  the runner.
- `80-backup-verify.yaml`, policy `pushgateway`: the same source; and
  the Kubernetes NetworkPolicy `pushgateway` in
  `platform/backup-verify/pushgateway.yaml`: a `namespaceSelector`
  `chaos` with a `podSelector` `app.kubernetes.io/name: chaos-runner`.
- `docs/networking.md`: the enforcement table and the policy count.

No egress to Alertmanager: the runner reads alerts from Prometheus and
never silences.

## Report

One JSON line per experiment, in the log (Vector to SigNoz, like every
pod) and in the store:

```json
{"run": "chaos-runner-29967000", "mode": "weekly", "experiment": "kill-mealie", "kind": "pod-kill", "target": "mealie/mealie", "apps": ["cook"], "result": "pass", "reason": "", "injected_at": "2026-12-29T09:31:04Z", "restored_at": "2026-12-29T09:31:04Z", "recovered_at": "2026-12-29T09:31:52Z", "recovery_seconds": 48, "failed_probes": {"cook": 2}, "budget_spent": {"cook": 0.0046}}
```

A skip has `reason` and null times. The store, ConfigMap
`chaos/chaos-runs`, key `runs.jsonl`, keeps the last 1,000 lines (about
400 KB, under the 1 MiB object limit): a weekly run of 13 lines and a
monthly game day of 35 fit more than a year. Rejected: the Pushgateway
alone (last value only) and Prometheus alone (30 days); a TSV in git
like the disaster-recovery record (a weekly automated pull request from
the cluster needs a GitHub credential in the cluster, which the repo
does not give).

Pushgateway, job `chaos-runner`, rewritten from the store at the end of
each run (so a skip never hides the last real result), and a second
group `chaos-runner-active` while a fault is injected:

| Metric | Meaning |
| --- | --- |
| `chaos_run_last_timestamp_seconds{mode}` | end of the last run of the mode |
| `chaos_run_clean{mode}` | 1 when that run was clean |
| `chaos_experiment_last_timestamp_seconds{experiment, kind}` | the last run that was not a skip |
| `chaos_experiment_success{experiment}` | 1 for `pass`, 0 for `fail` or `abort` |
| `chaos_experiment_recovery_seconds{experiment}` | its recovery time |
| `chaos_experiment_failed_probes{experiment, app}` | its failed probes |
| `chaos_budget_spent_30d_ratio{app}` | the budget chaos spent in 30 days, from the store |
| `chaos_experiment_active{experiment}` | 1 while injected (group `chaos-runner-active`) |

`platform/chaos/rules.yaml`:

```yaml
- alert: ChaosExperimentActive
  expr: max by (experiment) (chaos_experiment_active) == 1
  labels: {severity: info, action: auto, namespace: chaos}
  annotations:
    summary: "Chaos experiment {{ $labels.experiment }} is injecting a fault"
- alert: ChaosExperimentFailed
  expr: |
    min by (experiment) (
      last_over_time(chaos_experiment_success[16d])
      and on (experiment, pod)
      (
        last_over_time(chaos_experiment_last_timestamp_seconds[16d])
        == on (experiment) group_left
        max by (experiment) (last_over_time(chaos_experiment_last_timestamp_seconds[16d]))
      )
    ) == 0
  labels: {severity: warning, action: review, namespace: chaos}
  annotations:
    runbook_url: https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/ChaosExperimentFailed.md
    summary: "Chaos experiment {{ $labels.experiment }} disproved its hypothesis or was aborted"
- alert: ChaosRunsStale
  expr: |
    (time() - max(max_over_time(chaos_run_last_timestamp_seconds[16d])) > 15 * 86400)
    or absent_over_time(chaos_run_last_timestamp_seconds[16d])
  for: 1h
  labels: {severity: warning, action: review, namespace: chaos}
  annotations:
    runbook_url: https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/ChaosRunsStale.md
    summary: "No chaos run recorded for 15 days"
```

Review, not a page: a disproved hypothesis is a reliability item for the
next agent pass; what a person must fix now pages on its own
(Requirement 4.1). `ChaosExperimentActive` is INFO, so the Homelab /
Automation dashboard shows the injection as an annotation next to the
burn it explains. A leftover `chaos_experiment_active` 1 from a crashed
run is removed by `chaos-cleanup`, which deletes the group
`chaos-runner-active` ([Runner](#runner)).

The Pushgateway keeps its state in an emptyDir, and a node reboot or a
Talos upgrade reschedules it with no series. The two review alerts
therefore read the range functions over Prometheus, the convention of
`platform/backup-verify/pushgateway.yaml`: 16 days covers the 15-day
stale threshold and a weekly re-push. A reschedule also changes the
`pod` label (the ServiceMonitor has `honorLabels: true` and no
relabeling), so it starts new series next to the old ones. `max` over
both is right for the timestamps of `ChaosRunsStale`; a `min` over both
would keep `ChaosExperimentFailed` firing on the old pod's 0 after a
later pass, so that alert reads only the series whose
`chaos_experiment_last_timestamp_seconds` is the newest per
experiment. `ChaosExperimentActive` reads the
raw series on purpose: a wiped series means no fault is injected.

Tests: `tests/prometheus/chaos_test.yaml` (each alert fires and does
not fire; for `ChaosExperimentFailed` and `ChaosRunsStale`, a series
gap of a Pushgateway restart changes neither alert's state; for
`ChaosExperimentFailed`, a fail on pod A then a pass on pod B clears
the alert), the
`tests/alertmanager/routes.txt`
lines, `docs/runbooks/alerts/ChaosExperimentFailed.md` and
`ChaosRunsStale.md` with their index rows, the `docs/sre.md` rows
("A check or a metric went stale" for `ChaosRunsStale`, "Quality, not an
outage" for `ChaosExperimentFailed`, the INFO list for
`ChaosExperimentActive`).

Homelab / Overview (`homelab-overview.json`): a row "Chaos experiments"
after "Service levels": a table per experiment (last result from
`chaos_experiment_success`, recovery seconds, failed probes, age of the
last run) and a bar gauge of `chaos_budget_spent_30d_ratio` per app,
against the 0.1 cap. Rejected: a dashboard of its own (the summary
belongs next to the budgets it spends).

## Schedules

CronJob `chaos-runner`: `schedule: "30 10 * * 2"`, `timeZone:
Europe/Zurich`, `concurrencyPolicy: Forbid`, `startingDeadlineSeconds:
600`, history 4 successful and 4 failed. The mode:

- Game day: today is the first Tuesday of the month (day 1 to 7) and the
  last three weekly runs in the store are clean. Every experiment of the
  catalogue in catalogue order, `envoy-restart` last.
- Weekly: otherwise. The ten `pod-kill`s, then `cnpg-primary-kill`,
  `dns-deny` and `egress-deny` at index ISO week number modulo the
  length of each list.

A game day of 35 experiments at about 5 minutes each ends around 13:30;
the window guard skips whatever would end after 16:00. The day-of-month
test is in the runner: a cron line with both a day of month and a day of
week matches either.

By hand, with the admin kubeconfig over the tailnet: `kubectl -n chaos
create job --from=cronjob/chaos-runner chaos-manual-<yyyymmdd>`. The
same guards and mode choice apply; there is no flag that skips a guard.

Rejected: a second CronJob for game days (two schedules to keep apart,
and the weekly run would still need to know about the game day);
monthly only (one data point a month is too few to see a regression
before a real failure does).

## Docs

- `docs/sre.md`: a section "Chaos experiments" after "Error-budget
  policy": what runs when, the guards, the 0.5 threshold and the 10%
  cap, "chaos spends budget like any other failure; no exclusion", the
  game day rule; the alert rows above.
- `docs/runbooks/chaos-experiments.md`: read a report (`kubectl -n chaos
  get cm chaos-runs -o jsonpath='{.data.runs\.jsonl}' | tail -n 20`, the
  Overview row, SigNoz `k8s.namespace.name = chaos`); start a run by
  hand; stop it (`DRY_RUN: "1"` in git; `kubectl -n chaos delete job
  <job>` sends SIGTERM and restores; `suspend: true` in git); remove a
  leftover policy (`kubectl -n <ns> delete cnp chaos-dns-deny
  chaos-egress-deny --ignore-not-found`); a game day: the operator
  announces it to the household that morning, watches the Overview row,
  and opens an issue per `fail`.
- `docs/runbooks/alerts/ChaosExperimentFailed.md`: read the line, rerun
  that experiment by hand once, then the issue for the recovery path
  that failed.
- `docs/decisions.md`: "Chaos without a chaos framework", with the
  rejected options of [Why no chaos framework](#why-no-chaos-framework)
  and the rule that the NAS, iSCSI and `immich-data` are never injected.
- `docs/architecture.md` and `.kiro/steering/structure.md`: `chaos` in
  the platform layer's list. `techradar/entries.yaml`: "Chaos
  experiments tied to SLOs" from `assess` to `trial` with `moved: up`,
  its link from `#733` to `docs/runbooks/chaos-experiments.md`.

## Verification

| Step | Check | Rollback |
| --- | --- | --- |
| Task 1, runner in dry run | `chaos` Synced and Healthy; a hand-started Job completes, its log has one `would inject` or `skip` line per weekly experiment and no CiliumNetworkPolicy named `chaos-*` exists; the impersonated dry runs of Requirement 1.4 are denied and one of a `cilium-envoy` pod is admitted; `kubectl auth can-i --list` matches Requirement 1.3; the `chaos` policy report has no `fail` | Revert the PR: Argo prunes the namespace's objects; the namespace stays (`Prune=false`) and is empty |
| Task 2, report | the Pushgateway has `chaos_run_last_timestamp_seconds` after a hand-started dry run; the three rules are loaded; `ChaosRunsStale` and `ChaosExperimentFailed` inactive (no `chaos_experiment_success` series until a live run); the Overview row renders | Revert the PR |
| Task 3, scheduled dry runs and docs | both CronJobs unsuspended with `DRY_RUN` `1`; the first scheduled `chaos-cleanup` and the Tuesday `chaos-runner` complete; `chaos_run_last_timestamp_seconds` advances; `ChaosRunsStale` inactive; links resolve | `suspend: true` in git, or revert the PR |
| Task 4, live (only on a "yes") | the first live run, started by hand on a weekday in the window with the operator reachable: each line's result, no leftover policy (`kubectl get cnp -A \| grep chaos-` empty), `ChaosExperimentActive` seen on the Automation dashboard; then the Tuesday schedule | `DRY_RUN: "1"` in git (one line), or `kubectl -n chaos delete job <job>` for a run in progress (SIGTERM restores) |
| Task 5, close | links resolve; the radar shows the entry in `trial` | Revert the PR |

## Invariants

| Invariant | Owner | Why there |
| --- | --- | --- |
| Never a pod with `immich-data`, never a non-Envoy pod in `kube-system` | `chaos-runner-scope`, catalogue test | Admission holds even if the runner or the catalogue is wrong |
| Only deny-only, expiring chaos policies | `chaos-runner-scope`, `chaos-cleanup` | An allow rule could open an enforced namespace; a leftover deny holds an app down |
| No experiment on a spent budget, outside the window, during a page or a stream | the runner's guards, tests | The SLO and the household come first |
| One fault at a time | `concurrencyPolicy: Forbid`, the runner-Job check (`component: runner`), the settle | Two faults make both results unreadable |
| No sync of the target during a fault | the `argo-sync` abort | Auto-rollback must not revert a merge for a chaos-caused Degraded |
| No silence | the runner has no Alertmanager access | A page during chaos must reach a person |

## Error handling

- Prometheus unreachable: every guard fails, every experiment is a skip
  `unreadable:<guard>`, the run is not clean.
- Kubernetes API error on inject: record `abort`, reason `api:<status>`,
  restore (idempotent), stop.
- Recovery never seen: the deadline aborts; the controller keeps
  recreating the pod on its own, and the report says how long it took.
- Store update conflict (another writer): reread, append, retry three
  times, then log the lines and exit 1; the log in SigNoz keeps them.
