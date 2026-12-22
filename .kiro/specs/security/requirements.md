---
kind: area
status: living
created: 2026-12-08
---
# Requirements: security

## Introduction

What keeps a workload from doing harm, and what notices when one tries:
admission policy (Kyverno and Pod Security), workload hardening, runtime
detection (Tetragon), network policies, canaries, pentests, vulnerability
scanning and the supply chain. Every control comes from a published
framework or an upstream library where one exists, and names its check. The
requirements of the parts still on a change spec arrive when it closes.
Detail: [docs/architecture.md](../../../docs/architecture.md#admission-policy-kyverno)
(admission policy sections), [docs/threat-model.md](../../../docs/threat-model.md),
[docs/networking.md](../../../docs/networking.md#network-policy),
[docs/observability.md](../../../docs/observability.md#runtime-tetragon)
(also Vulnerability priority),
[docs/runbooks/canary-tokens.md](../../../docs/runbooks/canary-tokens.md),
[docs/pentest/README.md](../../../docs/pentest/README.md),
[docs/assurance-case.md](../../../docs/assurance-case.md).

Non-goals:
- Identity, sessions, OTP and secrets: [access-identity](../access-identity/requirements.md).
- The security headers of the public edge and the weekly DAST:
  access-identity Requirement 6.
- A policy or runtime UI (Policy Reporter UI, Tetragon UI): Grafana is the view.

## Glossary

- **Vendored policy**: an upstream policy file copied unchanged into this
  repository at a pinned upstream commit, listed with its sha256 in a
  `SOURCE` file.
- **Expected finding**: a policy result that is correct and accepted, such as
  the privileged democratic-csi node pods, declared as a Kyverno
  `PolicyException`.
- **Critical detection**: a Tetragon event mapped to MITRE ATT&CK T1611
  (Escape to Host), T1068 (Exploitation for Privilege Escalation),
  T1547.006 (Kernel Modules and Extensions) or T1014 (Rootkit, an
  unexpected BPF program load).
- **Enforcing policy**: a homelab-written TracingPolicy in
  `platform/tetragon/enforce/` whose selector carries `Sigkill` or
  `Override`, on one hook that a vendored policy also observes.
- **Policy mode**: Tetragon's per-policy switch, `spec.options`
  `policy-mode`: `enforce` runs the action, `monitor` skips it and still
  emits the event. `tetra tracingpolicy set-mode` sets it at runtime, and
  that wins over the spec until the agent restarts.
- **Block**: an event of an enforcing policy; in `enforce` mode the process
  was killed (`Sigkill`) or the call failed (`Override`).
- **Baseline exceptions**: the pods every enforcing policy leaves alone:
  pods labelled `cnpg.io/cluster`, the CloudNativePG operator, the Barman
  Cloud plugin, democratic-csi, and the namespaces `kube-system` and
  `tetragon`.
- **Host process**: a process outside any pod (runc, the kubelet's
  `mount`/`mount.nfs`, udevadm, the kernel).
- **Gate**: the zero-hit condition an enforcing policy meets before it
  moves from `monitor` to `enforce`
  ([runbooks/tetragon-enforcement.md](../../../docs/runbooks/tetragon-enforcement.md#the-gate-before-a-flip)).
- **Allow-list**: a CiliumNetworkPolicy with rules in both directions and
  `enableDefaultDeny: {ingress: false, egress: false}`: it allows and denies
  nothing until the namespace's switch turns default-deny on.
- **Would-be drop**: a flow to or from a pod selected by an allow-list that no
  rule of the allow-list covers.
- **Restricted set**: the six vendored Kyverno policies under
  `pod-security-vpol/restricted`: `disallow-capabilities-strict`,
  `disallow-privilege-escalation`, `require-run-as-nonroot`,
  `restrict-seccomp-strict` and `restrict-volume-types` in Audit, and
  `require-run-as-non-root-user` in Deny; with the baseline policies they
  check what Pod Security `restricted` checks.
- **Flip**: the pull request that sets one namespace's
  `pod-security.kubernetes.io/enforce` label to `restricted`.
- **Non-root profile** and **root profile**: the two container security
  contexts of [architecture.md](../../../docs/architecture.md#workload-hardening);
  the root profile is for an image that cannot start non-root.
- **Gap**: a `pod-hardening` check that a container does not meet, listed in
  `ci/pod-hardening-gaps.txt` with its reason.
- **Operator-built Pod**: a Pod an operator creates from a custom resource or
  from code, not from a pod template in git (CloudNativePG instances and
  Jobs, the Barman Cloud sidecar, Prometheus and Alertmanager, tuppr's Jobs).
- **Canary**: a decoy credential that nothing legitimate reads or uses, and
  its detection; **plant**: a decoy token mounted in an app container;
  **touch**: a read or a use of a decoy.
- **Drill marker**: the ConfigMap `monitoring/canary-drill-<canary>`; a
  touch within 90 minutes of its creation is labelled `drill="true"`.
- **Pass**: one category of pentest with its own runbook, mapped to one
  trust boundary; **run**: one or more passes in a window, with one full
  and one redacted report.
- **Component** (vulnerability scan): the top-level directory that declares
  a dependency, or `tools` for the CI tool pins.
- **Reachable** (vulnerability scan): a Go finding at symbol level, or any
  Python, Actions or provider finding (no finer data exists); Go package-
  and module-level findings and every `tools` finding are not.
- **Malicious**: an OSV `MAL-` ID, or CWE-506 in the OSV record or the KEV
  entry.

## Requirements

### Requirement 1: Admission policy from upstream, the same in CI and the cluster

**User story:** As the operator, I want the cluster to refuse what CI
refuses and report the rest, so that a workload breaking the Pod Security
Standards is known before it runs.

#### Acceptance criteria

1. THE cluster SHALL run Kyverno as the infrastructure Application
   `kyverno` (namespace `kyverno`, Pod Security `restricted`), with the
   admission, reports and cleanup controllers (the cleanup controller runs
   the `DeletingPolicy` `delete-shutdown-pods`) and the background
   controller off. (`infrastructure/kyverno/values.yaml`)
2. THE in-cluster policies SHALL be the files CI runs over `deploy/`:
   `policies/kyverno/upstream/` (the `kyverno/policies` sets
   `pod-security-vpol/baseline`, `pod-security-vpol/restricted` and a listed
   subset of `best-practices-vpol`, vendored unchanged at one commit) and the
   homelab policies in `policies/kyverno/`. (`scripts/vendor-upstream.sh
   --check` in `scripts/ci/kyverno.sh`)
3. THE policies in `BLOCKING` of `scripts/ci/kyverno.sh` SHALL fail CI over
   `deploy/` and the rendered Helm apps, and SHALL run with
   `validationActions: [Deny]` in the cluster; every other policy SHALL run
   in Audit. (`scripts/ci/kyverno.sh`; the patches of
   `infrastructure/kyverno-policies/kustomization.yaml`)
4. WHEN Kyverno is down, slow or not yet started, THE creation of pods SHALL
   NOT wait on it or fail: every webhook fails open with a 3 s timeout and
   skips `kube-system`, `argo`, `cilium`, `kyverno` and `tailscale`.
   (`infrastructure/kyverno/values.yaml`; the check in
   [architecture.md](../../../docs/architecture.md#admission-policy-kyverno))
5. EVERY expected finding SHALL be a `PolicyException` in
   `policies/kyverno/exceptions/` with a `homelab/reason` annotation, also
   passed to the CI run, so that a failing result is an unexpected one.
   (`scripts/ci/kyverno.sh`)
6. EVERY ValidatingPolicy SHALL show `status.conditionStatus.ready: true`:
   the reports controller SHALL be granted read on every resource a policy
   matches that the chart does not grant (`pods/ephemeralcontainers` for the
   Pod Security policies and `disallow-latest-tag`, the resources of
   `check-deprecated-apis`), or the policy reports nothing.
   (`reportsController.rbac.clusterRole.extraResources` in
   `infrastructure/kyverno/values.yaml`; `kubectl get validatingpolicies`)

### Requirement 2: The posture on the Security dashboard

**User story:** As the operator, I want the policy results in Grafana, so
that I see the posture without reading custom resources.

#### Acceptance criteria

1. THE reports controller SHALL write `wgpolicyk8s.io/v1alpha2`
   `PolicyReport`s for every namespace from an hourly background scan, and
   kube-state-metrics SHALL expose their summaries as
   `kyverno_policyreport_summary`. (`customResourceState` in
   `platform/kube-prometheus-stack/values.yaml`,
   `tests/test_ksm_policyreport.py`)
2. THE Homelab / Security dashboard SHALL show failing results by policy and
   by namespace and the background scans.
   (`dashboards/homelab-security.json`, row "Admission policy";
   `tests/test_dashboards.py`)
3. Audit results SHALL NOT notify; WHEN the newest report is older than
   3 hours, `KyvernoReportsStale` SHALL fire (`action: review`).
   (`routes/kyverno-alerts.yaml`, `tests/prometheus/kyverno_test.yaml`)

### Requirement 3: Controls mapped to frameworks

**User story:** As a reader of the public repo, I want each control traced
to a published framework, so that the posture is checkable rather than
asserted.

#### Acceptance criteria

1. EACH Kyverno policy SHALL map to a CIS Kubernetes Benchmark section 5
   control, a NIST SP 800-190 countermeasure or a section of the NSA/CISA
   Kubernetes Hardening Guide, and to a NIST CSF 2.0 subcategory.
   (`policies/kyverno/upstream/controls.yaml`)
2. EACH Tetragon policy SHALL map to a MITRE ATT&CK technique and to NIST
   CSF 2.0 DE.CM-09. (`platform/tetragon/policies/controls.yaml`)
3. IF a policy has no mapping, a mapping names a missing policy, or an ID is
   malformed, THEN CI SHALL fail. (`tests/test_security_controls.py`)
4. `docs/threat-model.md` SHALL list the controls per trust boundary and link
   the mapping files.
   ([threat-model.md](../../../docs/threat-model.md#controls-mapped-to-frameworks))

### Requirement 4: Runtime detection pages only on critical detections

**User story:** As the operator, I want process and kernel events from every
node, and my phone to ring only when a container tries to take the node.

#### Acceptance criteria

1. THE cluster SHALL run Tetragon on every node (namespace `tetragon`, Pod
   Security `privileged` with its reason) with the upstream library policies
   of `platform/tetragon/policies/`, vendored unchanged at the chart's
   commit. (`scripts/vendor-upstream.sh --check`)
2. IF a vendored TracingPolicy has an enforcement action (`Sigkill`,
   `Override`, `Signal`, `NotifyEnforcer`), THEN CI SHALL fail.
   (`tests/test_security_controls.py`)
3. Tetragon SHALL export every policy event and every process exec in a pod
   as JSON on stdout, which the log pipeline collects, except the fixed noise
   of `exportDenyList` (the metrics still count it), with the export file
   on tmpfs, 10 MiB and two rotated copies, and metrics labelled
   `namespace`, `workload` and `binary` only. (`platform/tetragon/values.yaml`)
4. WHEN a critical detection occurs outside the allowlists, THE system SHALL
   fire `RuntimeEscapeToHost`, `RuntimePrivilegeEscalation`,
   `RuntimeKernelModuleLoad` or `RuntimeUnexpectedBPF` with
   `severity: critical`, `category: security`, `action: human` and a
   `mitre_technique` label. The allowlists of known-good actors SHALL live
   in the alert rules, each with a promtool case that must not fire.
   (`routes/tetragon-alerts.yaml`, `tests/prometheus/tetragon_test.yaml`)
5. Other detections (a shell or a package manager in a container, execution
   from `/tmp`, deleted binaries, shared-library loading) SHALL show on the
   Security dashboard only.
6. WHEN the Tetragon agent is missing on a node for 30 minutes,
   `TetragonAgentMissing` SHALL fire (`action: review`).
   (`tests/prometheus/tetragon_test.yaml`)

### Requirement 5: Network flows visible, allow-lists from what they show

**User story:** As the operator, I want to see live flows and what each
allow-list would drop, so that a namespace is switched to default-deny on
data.

#### Acceptance criteria

1. THE Cilium release SHALL run Hubble relay and UI, and the UI SHALL be
   reachable only at `https://hubble.lilalala.com`, behind the oauth2-proxy
   `hubble-sso` (Keycloak client `hubble`, group `admins`).
   (`infrastructure/cilium/values.yaml`, `platform/hubble-access/`;
   `platform/keycloak/realm/access.conf`)
2. CiliumNetworkPolicies with default-deny ingress SHALL let only the
   Gateway reach `hubble-sso`, only `hubble-sso` reach `hubble-ui`, and only
   `hubble-ui` and Prometheus reach `hubble-relay`.
   (`platform/hubble-access/network-policy.yaml`)
3. THE Hubble certificates SHALL be issued by the chart's certgen on every
   `cilium` sync and every four months; `HubbleRelayPeersNotReady`,
   `HubbleRelayAbsent` and `HubbleCertRenewalStale` SHALL fire when the
   relay loses peers, is absent or the renewal stops.
   (`routes/hubble-alerts.yaml`, `tests/prometheus/hubble_test.yaml`,
   `tests/prometheus/hubble_renewal_test.yaml`)
4. EACH app namespace SHALL have its allow-lists in
   `infrastructure/network-policies/`, synced by the infrastructure
   Application `network-policies`; the allow-lists SHALL deny nothing, and
   default-deny SHALL come from the namespace's switch in
   `90-enforcement.yaml` and the app-owned policies the networking doc
   lists. ([networking.md](../../../docs/networking.md#network-policy))
5. THE system SHALL record would-be drops per namespace and direction from
   Cilium's policy verdicts (`match="all"`) as `netpol:would_drop:*` and
   `netpol:ready_to_enforce`, show them on the Homelab / Network dashboard and
   not notify. (`routes/netpol.yaml`, `tests/prometheus/netpol_test.yaml`)
6. `scripts/netpol-observe.sh <namespace>` SHALL print, read-only, the
   observed flows grouped by direction, peer, port and match type, live
   through the relay or from 7 days of metrics.
   (`tests/bash/test_netpol_observe.sh`)

### Requirement 6: Pod Security enforced per namespace, from git

**User story:** As the operator, I want each namespace to enforce the
strictest Pod Security level its workloads allow, written in git, with a
way back that needs no CI, so that a rebuild enforces the same and a wrong
level never keeps an app down.

#### Acceptance criteria

1. EVERY Namespace in `infrastructure/namespaces/namespaces.yaml` SHALL set
   the `enforce`, `warn` and `audit` labels, `warn` and `audit` at the
   enforce level or stricter. Which namespaces enforce `restricted` is
   access-identity Requirement 6.3. (repo-policy `pod-security-labels`,
   `tests/test_repo_policy.py`) The file's header SHALL give the reason of
   every namespace below `restricted`. (review)
2. `scripts/psa-readiness.sh <namespace>` SHALL print `READY` and exit 0
   only WHEN a server dry-run of the `enforce=restricted` label warns about
   no Pod, the namespace's PolicyReports hold no `fail` of the Pod Security
   policies or `require-run-as-non-root-user` on a Pod or a controller (a
   ReplicaSet at 0 replicas ignored) and are fresh, and a server dry-run
   create of a Pod from every controller's template (CronJobs and
   controllers at 0 included) returns no PodSecurity warning; otherwise it
   SHALL print each failing item and exit 1. IT SHALL only read.
   (`tests/bash/test_psa_readiness.sh`)
3. WHEN a change puts an object that fails the restricted set into a
   namespace whose `enforce` label is `restricted`, `scripts/ci/kyverno.sh`
   SHALL fail CI, reading those namespaces from `namespaces.yaml` at run
   time and keeping, for this check, the Helm-rendered objects of the
   webhook-excluded namespaces that enforce `restricted` (today `argo` and
   `kyverno`). (`tests/bash/test_kyverno_restricted.sh`)
4. WHEN Pod Security admission rejects more than 5 Pods in enforce mode
   within 30 minutes, cluster-wide, `PodSecurityEnforceDenied` SHALL fire
   (`severity: critical`, `action: human`), and its runbook SHALL lead to
   the break-glass. (`routes/kyverno-alerts.yaml`,
   `tests/prometheus/kyverno_test.yaml`: a retrying controller fires, one
   rejected dry run does not)
5. THE break-glass SHALL undo a flip with the admin kubeconfig alone, before
   the revert lands: `skip-reconcile` on the `namespaces` Application, the
   namespace relabelled `baseline`, the revert, the annotation removed; the
   same runbook SHALL hold the flip procedure and the Kyverno break-glass.
   ([runbooks/pod-security.md](../../../docs/runbooks/pod-security.md))
6. THE Renovate updates of tuppr, CloudNativePG and the Barman Cloud plugin,
   whose Pods CI cannot check, SHALL automerge only Monday to Friday, 09:00
   to 16:59 Europe/Zurich, labelled `automerge-weekdays`.
   (`.github/renovate.json5`, rule "Operators that build Pods merge on
   weekdays")

### Requirement 7: Workload hardening is checked in CI

**User story:** As the operator, I want every app container to run with the
least privilege its image allows, with probes, and CI to fail a change that
undoes it, so that the hardening cannot slide back.

#### Acceptance criteria

1. THE repo-policy rule `pod-hardening` SHALL check every container of every
   rendered pod template (Helm charts included) and fail on one that misses
   a check and has no line in `ci/pod-hardening-gaps.txt`. In
   `APP_NAMESPACES` of `scripts/ci/repo_policy.py`: `probes` (readiness and
   liveness on a long-running container), `seccomp` (`RuntimeDefault` or
   `Localhost`), `privilege-escalation` (`false`), `capabilities` (drop
   `ALL`; add only `NET_BIND_SERVICE`, or, with a `non-root` gap, a subset
   of `CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `KILL`, `SETGID`, `SETUID`) and
   `non-root` (`runAsNonRoot: true`). In every namespace the Kyverno
   webhooks do not exclude: `token` (a Pod of the `default` ServiceAccount
   sets `automountServiceAccountToken: false` and no binding grants that
   account anything; in `APP_NAMESPACES`, the same for an own ServiceAccount
   no binding names). (`tests/test_repo_policy.py`)
2. THE rule SHALL fail on a line of `ci/pod-hardening-gaps.txt` that is no
   longer a gap, names no rendered container, is malformed or is a
   duplicate. EACH line SHALL be `<namespace>/<kind>/<name>/<container>
   <check> <reason>` (`*` as container for `token`), with a reason that
   stays and, when it can be fixed later, its issue.
   (`tests/test_repo_policy.py`)
3. WHEN an Application under `clusters/homelab/apps/` has a destination
   namespace missing from `APP_NAMESPACES`, THE rule SHALL fail, so that a
   new app is checked from its first pull request.
   (`tests/test_repo_policy.py`)
4. AN app container SHALL run the non-root profile WHEN its image has its
   own non-root user or upstream documents a uid, and sets no `UMASK` and
   has no read-write NFS mount; otherwise the root profile, with a
   `non-root` gap line naming the reason. NO container SHALL set
   `runAsUser: 0`. (rule `pod-hardening`; `require-run-as-non-root-user`
   in Deny; the profiles in
   [architecture.md](../../../docs/architecture.md#workload-hardening))
5. A liveness probe SHALL check only the process itself (its port or its own
   health endpoint, never a database) and restart the container only after
   at least 2 minutes of failures; a container that can take over a minute
   to start, or runs migrations at start, SHALL also have a startup probe.
   (review against [architecture.md](../../../docs/architecture.md#workload-hardening))
6. `fsGroup` SHALL be set only where files on a mounted claim do not belong
   to the container's uid and gid, and never on `immich-data`, the
   Syncthing volume or an NFS mount. (review against
   [architecture.md](../../../docs/architecture.md#workload-hardening))

### Requirement 8: Requests, limits and probes reach Deny

**User story:** As the operator, I want a Pod without requests, or a
Deployment without probes, refused once nothing legitimate is, and a page
when a policy in Deny keeps refusing, so that a rejected database Pod is
fixed in minutes.

#### Acceptance criteria

1. EVERY CloudNativePG `Cluster` SHALL set `spec.resources` (CPU and memory
   requests, a memory limit), and every Barman Cloud `ObjectStore` the
   resources of its `plugin-barman-cloud` sidecar, at sync wave `-1` so
   that it syncs before its `Cluster`. (`apps/*/database.yaml`,
   `apps/*/cnpg-backup.yaml`, `platform/keycloak/`,
   `platform/backup-verify/object-store.yaml`; the PolicyReports of the
   instance Pods)
2. THE infrastructure charts (cert-manager, external-dns, democratic-csi),
   the SigNoz ClickHouse operator, Tetragon, node-exporter, Prometheus,
   Alertmanager and the config reloader SHALL set requests and a memory
   limit on every container through their chart values, sized as in
   [architecture.md](../../../docs/architecture.md#workload-hardening); a
   field a chart cannot set SHALL be a `PolicyException` in
   `policies/kyverno/exceptions/`, one file per Application, with its
   reason. (`require-requests-limits`, reported by `scripts/ci/kyverno.sh`
   and blocking once #1406 moves it to Deny; the live PolicyReports for the
   Pods the Prometheus operator builds)
3. A Kyverno policy SHALL move from Audit to Deny only WHEN
   `scripts/kyverno-deny-readiness.sh <policy>` prints `READY` (no `fail`
   of the policy outside the webhook-excluded namespaces, reports under
   2 hours old, `KyvernoReportsStale` silent), in one pull request that adds
   it to the `[Deny]` patch of `infrastructure/kyverno-policies/kustomization.yaml`
   and to `BLOCKING`. Today `require-probes` is in Deny and
   `require-requests-limits` in Audit (#1406).
   (`tests/bash/test_kyverno_deny_readiness.sh`)
4. WHEN one Kyverno validating webhook rejects more than 5 requests within
   30 minutes, `KyvernoDenied` SHALL fire (`severity: critical`,
   `action: human`, the policy in `name`), and its runbook SHALL lead to the
   Kyverno break-glass. (`routes/kyverno-alerts.yaml`,
   `tests/prometheus/kyverno_test.yaml`)

### Requirement 9: Supply-chain practice is scored and visible

**User story:** As a reader of the public repository, I want its
supply-chain practice scored by a third party, with the low scores
explained, so that the posture is checkable rather than asserted.

#### Acceptance criteria

1. THE `scorecard` workflow SHALL run OpenSSF Scorecard on every push to
   `main` and weekly and publish the result, keeping the publishing
   restrictions (`permissions: {}` at the workflow level, `id-token: write`
   on the job), and SHALL pass the read-only token `SCORECARD_TOKEN` as
   `repo_token` so that Branch-Protection is scored; the token SHALL be an
   `api-token` row in `ci/secret-rotation.tsv`.
   (`.github/workflows/scorecard.yaml`, `scripts/ci/secret_rotation.py`)
2. THE parsers of `scripts/ci/repo_policy.py` that gate merges (image
   references, the Kubernetes version, HCL) SHALL have Atheris fuzz
   targets; the `fuzz` workflow SHALL run each for 60 s on a pull request
   that touches them and 10 minutes nightly, fail and print the input on a
   crash, a hang or a broken property, and install Atheris pinned by hash,
   building no image. A fixed crash's input SHALL join the corpus, which the
   unit tests replay. (`tests/fuzz/`, `.github/workflows/fuzz.yaml`,
   `ci/requirements-fuzz.txt`, `tests/test_fuzz_corpus.py`)
3. THE dashboard's snapshot validator SHALL have a Go fuzz test.
   (`FuzzValidate` in `dashboard/internal/snapshot/snapshot_test.go`)
4. THE README SHALL show the Scorecard badge and the OpenSSF Best Practices
   badge of project 15546, at the silver level.
   ([README.md](../../../README.md))
5. EVERY image built here SHALL be signed keyless with cosign by its own
   workflow and carry an SLSA provenance attestation; the repository SHALL
   publish no GitHub release.
   ([architecture.md](../../../docs/architecture.md#first-party-code))
6. THE checks that stay low on purpose (Code-Review, Contributors,
   Signed-Releases) SHALL be written down with the reason and, for the
   first two, the compensating controls.
   ([decisions.md](../../../docs/decisions.md#no-human-gates),
   [assurance-case.md](../../../docs/assurance-case.md#why-it-is-like-this))

### Requirement 10: Canary tokens catch a stolen credential

**User story:** As the operator, I want decoy credentials where an intruder
looks first, powerless and out of git, so that the first read or use of one
means someone is inside or has stolen something.

#### Acceptance criteria

1. THE cluster SHALL run exactly the canaries of
   `platform/canary-tokens/decoys.yaml`: `pod-token`, the ServiceAccount
   `ops-admin` and its token Secret `ops-admin-token` in `immich`, `mealie`,
   `paperless`, `books`, `home`, `theater` and `seerr`, mounted read-only
   with mode 0644 at `/var/run/secrets/kubernetes.io/serviceaccount` in the
   nine app containers of its `plants`; and `aws-key`, the IAM user
   `ned-si-homelab-backups-admin` with one access key, held in the Secret
   `backup-verify/s3-backup-admin`. (`components/canary-plant/`,
   `bootstrap/aws-backup/`; `tests/test_canary_tokens.py`: schema, plants)
2. WHEN a process in a pod labelled `homelab.lilalala.com/canary: plant`
   reads a file under the ServiceAccount token path, THE TracingPolicy
   `homelab-canary-files` SHALL record it; the policy SHALL select only those
   pods and have no action. `CanaryTokenTouched` SHALL notify within 5
   minutes of the read: no `for`, a 60 s scrape, `group_wait: 30s` on
   `ntfy-urgent`. (`platform/tetragon/canary/canary-files.yaml`,
   its `controls.yaml` entry; `tests/test_security_controls.py`;
   `tests/prometheus/canary_test.yaml`: fires on the first sample)
3. WHEN CloudTrail event history in any enabled AWS region holds an event by
   the decoy IAM user, `aws-cost-exporter` SHALL publish it as
   `aws_canary_key_events`, polling every 300 s. THE detection SHALL use no
   LLM, no third-party canary service and no AWS resource beyond the decoy
   user, its key and the metrics user's `cloudtrail:LookupEvents` and
   `account:ListRegions`. `CanaryTokenTouched` SHALL notify within 30
   minutes of the use: the 300 s poll plus CloudTrail's delivery delay of
   about 15 minutes. (`platform/aws-exporter/`,
   `tests/test_aws_exporter.py`, `tests/prometheus/canary_test.yaml`;
   CloudTrail delivery: review) The page is observability-alerting
   Requirement 7.
4. `scripts/canary-drill.sh <canary>` SHALL refuse to run outside Monday to
   Friday 08:00-21:00Z, recreate the drill marker
   `monitoring/canary-drill-<canary>` and wait for it before any touch, make
   the canary's real touches, and exit 0 only WHEN `CanaryTokenTouched`
   fired with `drill="true"` for every kind of the canary, no
   `drill="false"` alert of that canary fired, and `ntfy-urgent` sent a
   notification and failed none. IT SHALL never print a decoy value;
   `--marker-only` and `--dry-run` SHALL touch nothing.
   (`tests/bash/test_canary_drill.sh`)
5. NO decoy value SHALL reach git: the token Secrets SHALL be committed
   without data, and the AWS key SHALL reach git only as SOPS ciphertext
   written by `scripts/canary-aws-seal.sh`, which writes no plaintext file
   and prints only the path. The `.example` SHALL hold placeholders,
   `ci/secret-rotation.tsv` SHALL list the sealed file as `static`, and no
   gitleaks allowlist, `.gitleaksignore` fingerprint or Trivy ignore SHALL
   name a decoy. (`tests/bash/test_canary_aws_seal.sh`; review)
6. OUR own tools SHALL never touch a decoy: IF a file under `deploy/` or
   `scripts/` names one outside `allowed_refs` of `decoys.yaml`, THEN CI
   SHALL fail; `scripts/maintenance-silence.sh` SHALL never silence
   `CanaryTokenTouched`; the internal pentest run SHALL start under a
   `pod-token` drill marker; and `CanaryTokenTouched` SHALL route to
   `ntfy-urgent` only, so that a route to alert-triage cannot take it. A
   false positive SHALL be fixed by a pull request to `decoys.yaml`, never by
   a lasting silence. (`tests/test_canary_tokens.py`,
   `tests/bash/test_maintenance_silence.sh`,
   [pentest/runbooks/internal.md](../../../docs/pentest/runbooks/internal.md),
   `tests/alertmanager/routes.txt`)
7. A decoy SHALL grant nothing: IF a RoleBinding or ClusterRoleBinding under
   `deploy/` names a decoy ServiceAccount, a pod runs as one, or one does not
   set `automountServiceAccountToken: false`, THEN CI SHALL fail; IF
   `bootstrap/aws-backup` gives the decoy IAM user a policy, a group, a
   login, another credential or a second key, THEN CI SHALL fail. THE drills
   SHALL show the decoy refused (`GET secrets` 403, `s3 ls` `AccessDenied`).
   (`tests/test_canary_tokens.py`: RBAC, tofu guard)
8. `CanaryDetectionBlind` (observability-alerting Requirement 7.4) SHALL
   have one `drill-stale` `absent` term per canary of `decoys.yaml` and,
   while a canary has an IAM user, `absent(aws_canary_configured)` in its
   `aws` reason, so that a missing source fires it; Tetragon's own blindness
   stays `TetragonAgentMissing` (4.6). (`tests/test_canary_tokens.py`)

### Requirement 11: A pentest inside written rules

**User story:** As the operator, I want penetration tests of my own
infrastructure scoped, guarded and reported in git, so that a pass touches
only what I authorised and every weakness becomes tracked work.

#### Acceptance criteria

1. `docs/pentest/README.md` SHALL hold the rules of engagement in the
   sections Authorisation (own infrastructure only, #718), Runner (an agent
   follows the runbooks), Passes, Scope, Guardrails (with the banned
   operator credentials and the setup credentials), Window (Monday to Friday,
   09:00–16:59 Europe/Zurich), Schedule, Report flow and Tooling. THE
   Tooling table SHALL list each tool with its purpose, where it runs (the
   Mac, in-cluster on arm64, or a GitHub runner) and whether it is already
   in the repository or new. (repo-policy `pentest-roe` for the sections
   and the tool names; review for the columns)
2. `docs/pentest/scope.yaml` SHALL list the in-scope targets (every
   published hostname and no other, the router forwards and their mode, the
   LAN hosts and devices, the Talos and Kubernetes APIs, the NAS, the BMC,
   Keycloak, the tailnet) and an out-of-scope list naming `immich-data`,
   phishing and social engineering. IT SHALL NOT hold the WAN address, which
   a pass reads from `--default-targets` of
   `infrastructure/external-dns/values.yaml`.
   (`scripts/pentest-scope-check.sh` in CI, repo-policy
   `wan-ip-single-source`)
3. EACH pass SHALL map to a trust boundary of
   [threat-model.md](../../../docs/threat-model.md#trust-boundaries) and have
   a runbook that names it: external, internal from the LAN and from a pod,
   stolen session. (repo-policy `pentest-runbooks`)
4. `pentest-external.yaml` SHALL have only a `workflow_dispatch` trigger,
   fail outside the window at its start, keep raw tool output under
   `$RUNNER_TEMP` and upload no plaintext artifact, findings leaving as
   SARIF to code scanning; `pentest-schedule.yaml` SHALL have no scanning
   step, so that no workflow sends attack traffic on a timer. (repo-policy
   `pentest-runbooks`)
5. EVERY pass SHALL read the scope file first, rate-limit active traffic,
   run nothing destructive, never touch `immich-data`, never write to the
   backup bucket, keep to the window, check only versions on the
   qBittorrent and Syncthing ports, test Keycloak logins on the run's test
   user only, silence a disruptive pass with
   `scripts/maintenance-silence.sh`, and use no operator credential in a
   test, a setup or a teardown. (repo-policy `pentest-roe`; recorded in the
   run report)
6. Setup and teardown SHALL use dedicated credentials defined in git, none
   cluster-admin: the ServiceAccount `pentest-setup` in the permanent
   namespace `pentest`, with a Role there on pods and ServiceAccounts and a
   pod-only Role in `theater`, no cluster-scoped right, no namespace, Job,
   CronJob, PolicyException or RBAC write and no `pods/exec`; the Keycloak
   client `pentest-setup`, which manages only the test user
   `pentest-family` (in `household` only, disabled between runs); a
   Tailscale OAuth client scoped to `tag:pentest`; and a GitHub App for the
   advisory and the finding issues. Teardown SHALL run before every setup and
   after the run. (`platform/pentest/`, `infrastructure/namespaces/`;
   README "Setup credentials"; review)
7. EACH run SHALL leave a full report as a draft repository security
   advisory, never published, and a redacted report
   `docs/pentest/<date>-<pass>.md` from `docs/pentest/template.md` with the
   sections Scope, Tools, Findings, Not reached, Alerts and Teardown, the
   advisory link, a severity per finding and an issue for every withheld
   row; no secret, payload or personal data. EVERY finding SHALL be an
   `area/security` issue on the board, written through the GitHub App.
   (repo-policy `pentest-reports`, gitleaks)
8. THE schedule SHALL be one run per quarter, `pentest-schedule.yaml`
   reopening the standing run issue with `GITHUB_TOKEN`, and an out-of-cycle
   run after a merge to `main` that touches a big-change path
   (`PENTEST_BIG_CHANGE_PATHS` in `scripts/ci/repo_policy.py`, the same list
   in the README and the workflow). (repo-policy `pentest-roe`) Today the
   programme is paused, the workflow disabled and the run issue #1242
   closed; the first full run is #2373.
   ([pentest/README.md](../../../docs/pentest/README.md#status))

### Requirement 12: Own code is scanned for vulnerabilities without a push

**User story:** As the operator, I want our code and pinned dependencies
checked against the advisory databases every day, and only what needs me
now to page, so that a new advisory in something we use is found within a
day.

#### Acceptance criteria

1. THE workflow `vuln-scan` SHALL run on `main` at 01:23, 07:23, 13:23 and
   19:23 UTC, on `workflow_dispatch` and on pull requests that change its
   files, within a 30-minute job timeout, with `permissions: {}` at the top,
   read permissions on the job and no secret.
   (`.github/workflows/vuln-scan.yaml`, `scripts/ci/check-pins.sh`)
2. EACH scan SHALL cover every tracked Go module with its own pinned
   `govulncheck` (its `tool` directive), and against OSV every tracked
   `requirements*.txt`, every remote `uses:` of `.github/`, every provider of
   every tracked `.terraform.lock.hcl` (the exact `required_providers` pins
   where a directory has no lock file) and every `<NAME>_VERSION` of the
   top-level `env` of `.github/workflows/ci.yaml`, mapped by `tools` in
   `ci/vuln-scan.yaml`. Test fixtures SHALL NOT be scanned as components. A
   dependency the scan cannot read SHALL fail `Scan`, naming the file and
   line. (`scripts/ci/vuln_scan.py`, `tests/test_vuln_scan.py`)
3. EACH finding SHALL get one class, the first that applies: `waived` (an
   unexpired waiver names its advisory and component); `listed` when not
   reachable (Go below symbol level, every CI tool pin) and neither in CISA
   KEV nor malicious; `page` (KEV in an exposed component, or malicious
   anywhere); `review` (KEV in a component that is not exposed, or fixable
   and not tracked by Renovate); `info` (fixable and tracked); otherwise
   `listed`. KEV SHALL be the catalog fetched in the same run (at least
   1,000 entries); EPSS SHALL change no class; a component SHALL be exposed
   unless `not_exposed` lists it with a reason. (`classify()`,
   `tests/test_vuln_scan.py`)
4. A finding SHALL be tracked by Renovate only WHEN an update by
   `renovate[bot]` names its package with a target at or above the fixed
   version: an open pull request under 7 days old without `no-automerge`
   (its title or a row of its package table), or a Dependency Dashboard
   line under `Awaiting Schedule`, `Rate-Limited` or `Pending Status
   Checks`. (`tests/test_vuln_scan.py`)
5. A waiver SHALL name an advisory, a component, a reason of at most 200
   characters and an expiry at most 183 days ahead; an expired waiver SHALL
   stop applying and be listed in the run summary. (`load_config()`,
   `tests/test_vuln_scan.py`)
6. EACH alerting class SHALL be a step of the job that runs, and succeeds,
   only WHEN its class has findings (`Known exploited or malicious`,
   `Untracked findings`, `Tracked by Renovate`); the first two SHALL be
   skipped on pull requests. A finding SHALL NOT fail the run: the run fails
   only when the scan does. (`tests/test_vuln_scan.py`: step names equal in
   the workflow and the alert rules)
7. `github-exporter` SHALL publish the step conclusions of the newest
   completed run on `main` (`run="latest"`) and of the newest whose
   `Classify` succeeded (`run="classified"`), the start of the newest
   completed run, and the counts of the classified run's `vuln-scan counts`
   notice, ignoring `skipped` and pull request runs and reading at most 2
   runs' jobs per cycle. (`platform/github-exporter/exporter.py`,
   `tests/test_github_exporter.py`)
8. THE alerts SHALL be `VulnScanKnownExploited` (page step, `action:
   human`), `VulnScanFindings` (review step, `action: review`),
   `VulnScanTrackedByRenovate` (info step, `action: auto`), `VulnScanFailed`
   (any other step of the latest run not `success` or `skipped`, review) and
   `VulnScanNotRun` (no completed run on `main` started in 36 hours,
   review), all `severity: warning` except the INFO one, with no run ID in
   their labels, so that a finding still present notifies once; the page
   follows quiet hours. (`routes/vuln-scan-alerts.yaml`,
   `tests/prometheus/vuln_scan_test.yaml`, `tests/alertmanager/routes.txt`)
9. EVERY scan SHALL scan the canary of `tests/fixtures/vuln-scan/canary/`
   (`.fixture` files: a Python requirement, a Go module calling a vulnerable
   symbol, a compromised action) and fail `Scan` WHEN an advisory of its
   `expected.yaml` is missing, `Classify` WHEN the compromised action is not
   KEV and malicious; canary findings SHALL reach no class.
   (`tests/test_vuln_scan.py`)
10. THE run summary SHALL lead with the applicable count (not waived, and
    malicious, or exposed and either KEV or fixable and reachable), then all
    findings, published as `vuln:applicable:count{scan="own-code"}`; the
    Overview's "CI on main" SHALL leave `vuln-scan` out.
    ([observability.md](../../../docs/observability.md#applicable-findings);
    `tests/test_vuln_scan.py`)
11. WHEN a running first-party image (`ghcr.io`, `ned-si/...`) in an exposed
    workload has a fixable KEV CVE, `OwnImageKnownExploited` SHALL page
    (`action: human`, after 1 hour). A workload SHALL be exposed WHEN an
    HTTPRoute backend Service, a LoadBalancer Service on a router forward
    (`FORWARDED_PORTS`, equal to `forwarded_ports` of
    `docs/pentest/scope.yaml`) or an oauth2-proxy upstream behind one of them
    selects its pods. (`platform/vuln-enrich/`, `tests/test_vuln_enrich.py`,
    `tests/prometheus/vuln_enrich_test.yaml`)

### Requirement 13: Tetragon blocks the high-confidence techniques in pods

**User story:** As the operator, I want Tetragon to block the techniques
that never happen legitimately here, with a page on each block and a
rollback in seconds, so that an attack is stopped without killing a
workload that behaves normally.

#### Acceptance criteria

1. THE cluster SHALL enforce exactly two hooks, each in its own enforcing
   policy with `policy-mode: enforce`: `homelab-block-userns` kills
   (`Sigkill`) a pod process that calls `create_user_ns` without
   `CAP_SYS_ADMIN` (T1611), and `homelab-block-module-load` refuses
   (`Override`, `argError: -1`) `security_kernel_read_file` with
   `READING_MODULE` in a pod, which covers module loads from a file
   (`finit_module`), not `init_module` (#2024) (T1547.006).
   (`platform/tetragon/enforce/`; `tests/test_security_controls.py`;
   `scripts/tetragon-observe.sh --status`: both `enforce` and `enabled` on
   every node)
2. EVERY other hook of the vendored policies SHALL only record
   (`security_capset`, the uid/gid-to-0 hooks,
   `security_kernel_module_request`, every `bpf-library-policy` hook,
   `loader`), each with its reason in
   [threat-model.md](../../../docs/threat-model.md#why-it-is-like-this).
   (4.2; review)
3. IF the kernel or the agent can no longer run `Override` on
   `security_kernel_read_file` (through `fmod_ret` on this kernel), THEN
   `homelab-block-module-load` SHALL go back to `monitor` with a `deferred`
   issue and SHALL NOT fall back to `Sigkill`. (review)
4. EVERY enforcing policy SHALL apply to pods only, through a
   `podSelector` and no `hostSelector`, and SHALL carry the baseline
   exceptions. EACH exception SHALL be written once in
   `platform/tetragon/enforce/exceptions.yaml` with its reason and its
   `metric` matchers (the same pods in the labels of
   `tetragon_policy_events_total`), and the `podSelector` SHALL exclude
   exactly those exceptions. An exception SHALL name a workload by pod
   label; the only namespace exceptions SHALL be `kube-system` and
   `tetragon`. (`tests/test_security_controls.py`: `check_entry`, the
   hard-coded `BASELINE`)
5. Adding an exception SHALL be one pull request that changes
   `exceptions.yaml`, the policy and the tests together, never a change in
   the cluster. (review)
6. WHEN an enforcing policy emits an event, `RuntimeBlocked` SHALL fire
   with the policy, hook, namespace, workload, binary and node,
   `severity: critical`, `category: security`, `action: human` (the
   policy's `page`, which accepts `human` only) and the policy's
   `mitre_technique`, following the quiet hours of the other security
   pages; IT SHALL inhibit `RuntimeEscapeToHost` and
   `RuntimeKernelModuleLoad` for the same hook, namespace, workload,
   binary and node, so that one block sends one notification. A later
   `review`-class block SHALL get its own alert name,
   `RuntimeBlockedReview`. (`routes/tetragon-alerts.yaml`, the inhibit
   rule in `platform/kube-prometheus-stack/values.yaml`;
   `tests/prometheus/tetragon_test.yaml`: each policy fires, a
   vendored-policy event alone does not; `tests/alertmanager/runtime-blocked.json`,
   `tests/alertmanager/routes.txt`; `scripts/ci/alertmanager-test.sh`: one
   `action` per alert name)
7. THE runbook [RuntimeBlocked](../../../docs/runbooks/alerts/RuntimeBlocked.md)
   SHALL say how to read the mode on the node and what to do, and the
   runbooks of `RuntimeEscapeToHost` and `RuntimeKernelModuleLoad` SHALL
   say how to tell whether their event was blocked. (review)
8. A new enforcing policy, or one put back in `monitor`, SHALL sync in
   `monitor` mode first and move to `enforce` only after its gate (no
   event of the policy since it synced, none of the observed hook from
   pods outside its exceptions over 30 days and since 00:00Z), in its own
   pull request that records the gate values, merged on a weekday with
   merge, sync and the 30-minute watch ending by 21:00Z; the next flip
   SHALL wait for a passed watch, and a gate SHALL NOT be waived.
   ([runbooks/tetragon-enforcement.md](../../../docs/runbooks/tetragon-enforcement.md); review)
9. `scripts/tetragon-observe.sh [<policy>]` SHALL set every enforcing
   policy (or the one named) to `monitor` on every agent within a minute
   with `tetra tracingpolicy set-mode --domain k8s`, print each node's
   modes, exit non-zero while a node still reports `enforce`, then open
   the pull request that sets `monitor` in git and merge it with
   `scripts/pr-merge.sh`, and open none when git already says `monitor`.
   IT SHALL run at any time of day; `--status` SHALL only read and
   `--dry-run` SHALL print the commands and the diff.
   (`tests/bash/test_tetragon_observe.sh`)
10. IF a TracingPolicy outside `platform/tetragon/enforce/` has an
    enforcement action, or an enforcing policy has no entry in
    `exceptions.yaml`, misses a baseline exception, has an exception
    without a reason or `metric` matchers, a `page` other than `human`, a
    `podSelector` that differs from its exceptions, a `hostSelector`, no
    explicit `policy-mode`, an action other than its entry's, no
    `RuntimeBlocked` rule selecting it or no promtool case expecting
    `RuntimeBlocked` with its name, THEN the `tests` job of `ci` SHALL
    fail, and each failure message SHALL have a unit test.
    (`tests/test_security_controls.py`)
11. EACH enforcing policy SHALL map to its MITRE ATT&CK technique and to
    DE.CM-09 in `platform/tetragon/policies/controls.yaml` (3.2).
    (`tests/test_security_controls.py`)
12. THE public pages SHALL never say "observe mode" and SHALL say "blocks"
    only for what a policy in `enforce` mode blocks; the dashboard's
    Security card SHALL count a block once, `runtime_detections` leaving
    `RuntimeBlocked` out (inhibition does not change `ALERTS`), and show
    the blocks on their own tile, `runtime_blocked`.
    (`TestSignalQueries`, `TestRollingWindows`; the Tetragon reason in
    `techradar/entries.yaml`: review)
13. `docs/observability.md` (Runtime), `docs/threat-model.md` and the
    header comments of `platform/tetragon/` and
    `clusters/homelab/platform/tetragon.yaml` SHALL say which policies
    enforce, in the pull request that changes it. (review)
