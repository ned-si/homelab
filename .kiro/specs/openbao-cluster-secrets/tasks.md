# Tasks: openbao-cluster-secrets

One PR per task, in order, each `Spec: openbao-cluster-secrets#<n>`,
merged with `scripts/pr-merge.sh`; CI is the gate. Task 1 starts only
when #714's IAM OIDC provider for the cluster exists in the AWS account;
until then this spec changes nothing live. Tasks marked **live** change
AWS or the cluster and merge only on weekdays 09:00-16:59 Zurich. None is
expected to fail a probe, so none needs `scripts/maintenance-silence.sh`;
the one expected alert is `ArgoCDAppDegraded` (`action: auto`, no page)
for `mealie`, maybe `keycloak`, while task 9's outage check holds
OpenBao sealed. Task 9 is the only one users can notice (Mealie logins
fail for a few minutes, and its check restarts Mealie once more). No task writes to AWS
or the cluster outside the `tofu` workflow and Argo CD, except the
operator steps of tasks 1, 5 and 6 (the hand apply of
`bootstrap/github-oidc`, the recovery key, the restore rehearsal) and the
checks of tasks 4, 8 and 9 (pod deletes, `force-sync` annotations, a
scratch `ExternalSecret`, `bao operator seal`, a Mealie restart), each
undone within the same check. The 24 h backup freshness rule applies; no
task is a one-way change of existing data. "No new alerts" means
`ALERTS{alertstate="firing"}` holds the same alerts 15 minutes after the
sync as before the merge. Defaults:
[requirements.md](requirements.md#decided-defaults). Model and effort per
[agent-models.md](../../steering/agent-models.md): tasks 1-10 touch an
Opus area (`bootstrap/`, `platform/`, `infrastructure/`, `components/`,
`.github/`, `scripts/ci/`, `*/secrets/`) or are live, so they run on Opus
high; tasks 11 and 12 are docs and the close, Opus medium.

- [ ] 1. The `tofu` roles may manage the new key and roles (**live**,
      AWS, hand apply). Areas: `bootstrap/`. Model: claude-opus-5.5 high.
      Files: `bootstrap/github-oidc/main.tf`
      ([design, Tofu roles](design.md#tofu-roles)): `bootstrap/openbao-kms`
      in `planned_modules`; the plan role's KMS reads on keys tagged
      `Purpose=openbao-unseal`, `kms:ListAliases`, and
      `role/ned-si-homelab-openbao-*` in its IAM reads; the apply role's
      create and update (no delete) on that key and alias, `iam:CreateRole`
      and `iam:PutRolePolicy` on `role/ned-si-homelab-openbao-*` only with
      the boundary `ned-si-homelab-openbao-boundary`, the role reads and
      `iam:TagRole`/`iam:UpdateAssumeRolePolicy`, `kms:ListAliases` on
      `*`, the `StateReadWrite` and `StateLock` statements of
      `bootstrap/openbao-kms`; no OIDC provider read (the trust policies
      name it by ARN string); the boundary policy itself.
      Operator step after merge: `scripts/tofu.sh bootstrap/github-oidc
      apply` by hand from the merged main within the window, as the
      module header says (an agent never uses an AWS profile on the Mac).
      The main `tofu` run is red until then (`tofu.yaml` fails a main run
      while a plan-only module has pending changes).
      Check: the PR's `tofu` plan of `bootstrap/github-oidc` changes only
      the two role policies and adds the boundary; the hand apply prints
      `0 destroyed`; a rerun of the main `tofu` run after the apply is
      green. [2.1, 2.2, 8.1]
- [ ] 2. KMS key and unseal role (**live**, AWS). Areas: `bootstrap/`,
      `.github/`, `docs/`. Model: claude-opus-5.5 high.
      Files: `bootstrap/openbao-kms/{main,variables,outputs,providers}.tf`
      ([design, KMS key](design.md#kms-key)), the module in the `paths`
      filters, plan loop and an apply step of
      `.github/workflows/tofu.yaml`, its row in `docs/bootstrap.md`.
      Check: the PR's `tofu` plan adds the key (`enable_key_rotation =
      false`, 30-day window, tag `Purpose=openbao-unseal`), the alias, the
      role and its policy and nothing else; the key policy has the one
      statement of [design, KMS key](design.md#kms-key) and no other
      principal; the role's policy names only the three actions on the
      key's ARN, its trust only the `sub` and `aud`, and it carries the
      boundary; after merge the apply is green. No AWS CLI from the
      operator's Mac: task 4's unseal is the live proof. [2.1, 2.2]
- [ ] 3. ESO (**live**, new app). Areas: `platform/`, `clusters/`,
      `infrastructure/`, `ci/`, `tests/`, `docs/`. Model: claude-opus-5.5
      high.
      Files: `platform/external-secrets/` (chart 3.0.0 values with
      `processClusterExternalSecret`, `processClusterPushSecret`,
      `processClusterStore` and `processClusterGenerator` at `false`,
      images by digest), `clusters/homelab/platform/external-secrets.yaml`
      and its kustomization line, `https://charts.external-secrets.io` in
      the `sourceRepos` of `clusters/homelab/bootstrap/project-platform.yaml`,
      the Namespace in `infrastructure/namespaces/namespaces.yaml` (three
      labels `restricted`), `infrastructure/network-policies/` file and
      the `90-enforcement.yaml` switch at `true`, `ci/helm-releases.yaml`,
      the CRD schemas under `ci/schemas/`, `tests/test_external_secrets.py`
      (image digests, the four values `false`, no ClusterRole rule with
      `patch` on `namespaces`), `ExternalSecretNotSynced` in
      `platform/kube-prometheus-stack/routes/openbao-alerts.yaml` with
      `tests/prometheus/openbao_test.yaml`, its
      `tests/alertmanager/routes.txt` line,
      `docs/runbooks/alerts/ExternalSecretNotSynced.md` and its index row,
      `docs/networking.md` enforcement table, `task render`
      ([design, ESO](design.md#eso), [Network](design.md#network),
      [Monitoring](design.md#monitoring)).
      Check: Application Synced and Healthy, no `InvalidSpecError`;
      controller, webhook and cert-controller Running, 0 restarts; the
      policy report of `external-secrets` has no `fail`; the
      `ExternalSecret` and `SecretStore` CRDs serve `v1` only; the
      promtool cases pass; no new alerts. [4.1, 4.4]
- [ ] 4. OpenBao server, unsealed by KMS (**live**, new app). Areas:
      `platform/`, `platform/secrets/`, `clusters/`, `infrastructure/`,
      `components/`, `ci/`, `tests/`, `.github/` (Renovate), `docs/`.
      Model: claude-opus-5.5 high.
      Files: `platform/openbao/` (chart 0.30.9 values and the server
      configuration of [design, Server](design.md#server), the
      `initialize` stanzas of [design, Access](design.md#access), the CA
      `Issuer`, `Certificate` `openbao-tls`, `ServiceMonitor`),
      `components/openbao-ca/` (`kustomization.yaml` of `kind: Component`,
      `ca.crt`, the `configMapGenerator` `openbao-ca` with
      `disableNameSuffixHash: true`),
      `platform/secrets/openbao-ca.sops.yaml` with its template,
      generator line and `static` row in `ci/secret-rotation.tsv`,
      `clusters/homelab/platform/openbao.yaml`,
      `https://openbao.github.io/openbao-helm` in the `sourceRepos` of
      `clusters/homelab/bootstrap/project-platform.yaml`, the Namespace,
      the network policy file and its switch at `true`, `openbao/openbao`
      in `stateful-on-control-planes.yaml` and its Kyverno test,
      `ci/helm-releases.yaml`, the custom manager for the plugin `image =`
      line in `.github/renovate.json5` with its case in
      `tests/test_renovate_config.py`, `OpenBaoSealed` in
      `openbao-alerts.yaml` with its promtool cases, routes line,
      `docs/runbooks/alerts/OpenBaoSealed.md` and index row,
      `tests/test_openbao.py` (pins, no AWS key, audit stanza, no
      `token_reviewer_jwt` in the `initialize` stanzas,
      `tls_auto_reload`, `plugin_auto_download = true`, `RollingUpdate`,
      no PodDisruptionBudget, no injector Deployment and no
      MutatingWebhookConfiguration, no `service_registration`, no
      `openbao.openbao.svc` outside `platform/openbao/` and
      `platform/external-secrets/`), `task render`. Before writing the
      plugin stanza, confirm against the pinned OpenBao that a
      `plugin "kms"` with `env` reaches the seal; if it does not, set the
      three AWS variables on the container instead and say so in the PR.
      Check: Application Synced and Healthy, no `InvalidSpecError`; PVC
      `data-openbao-0` Bound, 1Gi, `iscsi-retain`; the pod on a control
      plane; `kubectl -n openbao get pdb` returns no resources; `bao
      status` shows Initialized true, Sealed false, Seal Type awskms;
      `kubectl -n openbao delete pod openbao-0` and it is unsealed again
      within 2 minutes; `bao status` through the port-forward with
      `BAO_CACERT=components/openbao-ca/ca.crt` succeeds and
      `components/openbao-ca/ca.crt` equals the sealed `tls.crt`;
      `OpenBaoSealed` inactive; the promtool cases pass; the server log
      reports self-initialisation finished with its root token revoked;
      no new alerts. [1.1-1.5, 2.3-2.6, 3.1, 7.2, 9.1]
- [ ] 5. Configuration as code, admin sign-in, recovery key (**live**).
      Areas: `platform/`, `bootstrap/secrets/`, `ci/`, `tests/`. Model:
      claude-opus-5.5 high.
      Files: `platform/openbao/config/apply.sh`, `policies/*.hcl`,
      `roles.conf` (roles `openbao-config`, `admin`), the PostSync Job
      `openbao-config` and its ServiceAccounts `openbao-config` and
      `openbao-admin` ([design, Access](design.md#access)), the test of
      the role rules in `tests/test_openbao.py` (one ServiceAccount, one
      namespace, audience `openbao`, paths per consumer),
      `bootstrap/secrets/openbao-recovery.sops.yaml` with its template
      and `static` row, `task render`.
      Operator step after the sync: sign in as `admin` with the commands
      of [design, Access](design.md#access), rotate the recovery key
      (one share, threshold 1), seal it with `task secrets:seal`, never
      print it.
      Check: Job Complete with only `ok` lines; `bao policy list` and
      `bao list auth/kubernetes/role` equal the files; no token in
      `bao list auth/token/accessors` carries the `root` policy; a SigNoz
      query on `k8s.namespace.name = openbao` shows `request` and
      `response` audit entries of the `openbao-config` Job; after
      `kubectl -n openbao delete pod openbao-0` and the unseal, the
      `openbao-config` Job runs again with only `ok` lines (a login after
      the pod's token changed); `secrets-check.sh` and
      `secret_rotation.py coverage` pass; no new alerts. [3.1-3.5, 9.2]
- [ ] 6. Backup and restore rehearsal (**live**). Areas: `platform/`,
      `platform/secrets/`, `bootstrap/`, `ci/`, `tests/`. Model:
      claude-opus-5.5 high.
      Files: `platform/openbao/backup.yaml` (CronJob `openbao-backup` at
      03:10, its ServiceAccount), the role `backup` in `roles.conf` with
      its policy, the backup IAM role in `bootstrap/aws-backup/main.tf`
      ([design, Backup and restore](design.md#backup-and-restore): its
      own `aws_iam_role` outside `local.restic_writers` while that map
      makes users, an entry in the map once #714 has made it roles) and
      `openbao/raft` in `local.restic_repos`, the `openbao` copy in
      `platform/secrets/s3-backup.sops.yaml` (`RESTIC_PASSWORD` only),
      `ci/active-cronjobs.txt`, `backup-slo-targets.yaml`, the render
      test, `task render`; `platform/openbao/restore-test/` (listed by no
      kustomization, labels `app.kubernetes.io/name: openbao-restore-test`
      and no `component: server`).
      Operator step: the restore rehearsal of the design, then delete
      both objects.
      Check: the `tofu` plan of `bootstrap/aws-backup` adds the role and
      its policy only, and the apply is green with the rights of task 1;
      the first run Complete and its log names the restic snapshot;
      `slo:backup_fresh{cronjob="openbao-backup"}` is 1;
      `scripts/check-restic-repos.sh` passes; Service `openbao` lists
      only `openbao-0` as endpoint during the rehearsal; the PR body
      holds the rehearsal's commands and outputs, no value printed; no
      new alerts. [8]
- [ ] 7. Keycloak sets the Mealie client secret from git, same value
      (**live**). Areas: `platform/`, `platform/secrets/`, `ci/`,
      `tests/`. Model: claude-opus-5.5 high.
      Files: `secret_clients=mealie` in
      `platform/keycloak/realm/platform.conf` and its loop in `apply.sh`
      (the read-back of the `proxy_clients` loop),
      `MEALIE_CLIENT_SECRET` from Secret `keycloak-mealie-client`
      (`optional: true`) in `realm-settings.yaml`,
      `platform/secrets/keycloak-mealie-client.sops.yaml` holding the
      value of `apps/secrets/mealie-oidc.sops.yaml` (copied inside
      `sops`, never printed) with its template, generator line and
      `credential` row ([design, Proof of
      concept](design.md#proof-of-concept), step 1).
      Check: the Job's log has `ok   client mealie secret
      (MEALIE_CLIENT_SECRET)=matches`; a Keycloak login to
      `https://cook.lilalala.com` works; no new alerts. [5.3, 5.5]
- [ ] 8. OpenBao issues the Mealie client secret, unused (**live**).
      Areas: `platform/`, `apps/`, `components/`, `tests/`. Model:
      claude-opus-5.5 high.
      Files: `platform/keycloak/openbao/` (`Password`, `SecretStore`
      `openbao-issuer`, `PushSecret` `mealie-client-secret`, `SecretStore`
      `openbao`, ServiceAccounts, `ExternalSecret`
      `keycloak-mealie-client-openbao`) and `../../components/openbao-ca`
      in the `components:` of `platform/keycloak/kustomization.yaml`; in
      `apps/mealie/` the `SecretStore`, ServiceAccount, `ExternalSecret`
      `mealie-oidc-openbao` and the same component; the roles and
      policies `keycloak-issuer`, `keycloak-reader`, `mealie-reader` in
      `platform/openbao/config/` (metadata `create, read`, checked
      against ESO's Vault provider at the pinned tag), the test of
      `deletionPolicy: Retain`, `creationPolicy: Owner` and
      `updatePolicy: IfNotExists`, `task render`
      ([design, Issuing](design.md#issuing), step 2).
      Check: the `PushSecret` and both `ExternalSecrets` `Ready`; `bao kv
      metadata get kv/keycloak/clients/mealie` shows `current_version`
      1, still 1 after annotating the `PushSecret` with `force-sync`
      (annotation removed afterwards); both Secrets have their one key
      (names only); a scratch `ExternalSecret` in `mealie` for
      `keycloak/clients/other` is `SecretSyncedError` with a condition
      message containing `permission denied`, then deleted; a SigNoz
      query on `k8s.namespace.name = openbao` returns the audit entry of
      the `mealie-reader` read with a hashed value; Argo CD holds the
      sync until the `ExternalSecrets` are `Ready` (its built-in health
      checks, confirmed in the pinned Argo CD); the `SecretStore`
      `openbao` in `mealie` is `Ready=True` with `caProvider` set; no new
      alerts. [1.4, 4.2, 4.3, 5.1, 5.2, 9.2]
- [ ] 9. The switch (**live**, visible: a few minutes of failed Mealie
      logins; weekday, operator reachable). Areas: `apps/`, `platform/`.
      Model: claude-opus-5.5 high.
      Files: `apps/mealie/deployment.yaml` (`OIDC_CLIENT_SECRET` from
      `mealie-oidc-openbao`), `platform/keycloak/realm-settings.yaml`
      (`MEALIE_CLIENT_SECRET` from `keycloak-mealie-client-openbao`),
      `task render` (step 3). The PR body shows the revert's rendered
      diff: both references back on the SOPS Secrets.
      Check: the Job's log has `matches` for `mealie`; Mealie restarted
      once; a Keycloak login to `https://cook.lilalala.com` works. Then,
      not before the merge is 1 h old (auto-rollback's `MAX_AGE`, so a
      Degraded `mealie` or `keycloak` cannot revert the switch; rejected:
      disabling `auto-rollback.yaml` for the window, one more step to
      forget to undo), the outage check of Requirement 7.1: signed in
      as `admin`, `bao operator seal`, `bao status` shows `Sealed true`; annotate
      `ExternalSecret` `mealie-oidc-openbao` with `force-sync`, it goes
      `SecretSyncedError` and Secret `mealie-oidc-openbao` is still there
      (key names only); `kubectl -n mealie rollout restart deploy/mealie`
      comes back `Running` and a login works; `kubectl -n openbao delete
      pod openbao-0` and it is unsealed within 2 minutes; the annotation
      removed and the `ExternalSecret` `Ready` again; `ArgoCDAppDegraded`
      (`action: auto`) for `mealie`, maybe `keycloak`, is expected while
      sealed and clears after the unseal; no new alerts 15 minutes after
      the `ExternalSecret` is `Ready` again. [5.3, 5.4, 5.5, 7.1]
- [ ] 10. SOPS copies removed, issued secrets tracked (7 days after task
      9 with no `ExternalSecretNotSynced` and no failed
      `keycloak-realm-settings` run). Areas: `apps/secrets/`,
      `platform/secrets/`, `scripts/ci/`, `ci/`, `tests/`, `docs/`.
      Model: claude-opus-5.5 high.
      Files: delete `apps/secrets/mealie-oidc.sops.yaml` and
      `platform/secrets/keycloak-mealie-client.sops.yaml` with their
      templates, generator lines and rows; `openbao:` rows in
      `scripts/ci/secret_rotation.py` (`coverage` and `age`) with
      `tests/test_secret_rotation.py`; the row
      `openbao:keycloak/clients/mealie credential <date of task 9>`; the
      layout and rotation tables of `docs/secrets.md`
      ([design, Rotation tracking](design.md#rotation-tracking)).
      Check: `secrets-check.sh` passes with two files fewer;
      `secret_rotation.py coverage` and `age` pass; the new tests fail
      without the row and with a row no `PushSecret` names; no new
      alerts. [5.6, 6.1, 6.2]
- [ ] 11. Docs and radar. Areas: `docs/`, `techradar/`, `apps/website/`
      (rendered radar). Model: claude-opus-5.5 medium.
      Files: `docs/secrets.md` (section "Issued secrets (OpenBao)", the
      failure modes, "Why it is like this" rewritten),
      `docs/runbooks/openbao.md` and its index row,
      `docs/runbooks/cold-start.md` Step 6 (with "`mealie` and
      `keycloak` show Degraded in Argo CD until the unseal
      (`ArgoCDAppDegraded`, `action: auto`); the apps keep running"),
      `docs/architecture.md`,
      `docs/threat-model.md`, `docs/backups.md`, `docs/sre.md`, the
      `techradar/entries.yaml` ring `trial` and its rendered page
      ([design, Docs](design.md#docs)).
      Check: links resolve (repo-policy); the runbook alone lets the
      operator sign in, rotate the PoC secret, restore, and rebuild from
      empty; the radar page lists OpenBao under trial; no new alerts.
      [6.3, 7.3, 7.4, 10.1-10.3]
- [ ] 12. Decide the rollout and close. Areas: `docs/`, `.kiro/specs/`.
      Model: claude-opus-5.5 medium.
      Files: the decision in `docs/decisions.md` (roll out or not, from
      the PoC's weeks: alerts, failed Jobs, effort per secret), one issue
      per app to move if it rolls out (labels `area/secrets`,
      `type/task`, on the board), then this spec closed per
      [README](../README.md#closing-a-change-spec): the requirements that
      hold folded into the `access-identity` area spec (Requirement 5,
      secrets) with their checks, the design decisions in
      `docs/secrets.md` and `docs/decisions.md`, every
      `.kiro/specs/openbao-cluster-secrets` link repointed, the
      directory deleted, the closed line in the index, `Closes #713`.
      Check: repo-policy `spec-lifecycle` green; the PR lists the issues
      opened or the reason not to roll out. [10.4; all]

The last task closes the spec and #713.

## To settle at implementation

Open points from the spec review (2026-12-23, iteration 3: one major,
three minor findings, no blocker).

- A sealed OpenBao also pages `ArgoCDAppStillDegraded` (major; settled
  in task 3, before task 8 creates the first `ExternalSecret`; then
  tasks 4, 9 and 11). While OpenBao is sealed, the stores, the
  `ExternalSecret`s and the `PushSecret` turn `Ready=False`, Argo CD
  marks `mealie` and `keycloak` Degraded, and after 30 minutes
  `ArgoCDAppStillDegraded` (`action: human`) pages for each, beside
  `OpenBaoSealed`. The failure-mode row ("None") and the `cold-start.md`
  paragraph are wrong as written. Pick one and record the other as the
  rejected option:
  - (a) Document the page: the failure-mode row, task 11's
    `cold-start.md` paragraph and `docs/runbooks/alerts/OpenBaoSealed.md`
    say the two app pages follow and the fix is the unseal; the
    `ArgoCDAppStillDegraded` runbook points to OpenBaoSealed; task 9 and
    Requirement 7.1 keep the seal under 25 minutes, and the preamble's
    "the one expected alert" changes to match.
  - (b) Remove the cause: custom Argo CD health checks in
    `bootstrap/argocd-values.yaml` for `ExternalSecret`, `PushSecret`
    and `SecretStore`, after the `batch_CronJob` precedent (never
    synced: `Progressing`, then `Degraded`; `Ready=True`: `Healthy`;
    `Ready=False` after a first sync: `Healthy` with the message, since
    `ExternalSecretNotSynced` reports staleness), with an Argo CD health
    test; task 9's 1 h wait becomes optional.
  (a) is smaller; (b) matches Requirement 7 and "page only when a person
  has to act".
- Task 5's rerun of `openbao-config` has no trigger (minor; task 5). A
  PostSync hook runs only on a sync, and a pod delete starts none. Task
  5 starts a sync of Application `openbao` (Argo CD UI, by the operator
  or by the agent when its brief allows Argo CD writes), and its PostSync
  Job completes with only `ok` lines. The preamble's out-of-Argo writes
  read "the checks of tasks 4, 5, 8 and 9".
- The 1 h wait protects only the switch commit (minor; task 9,
  Requirement 7.1). Auto-rollback reverts the newest commit of a Degraded
  app under an hour old, which can be an unrelated merge. Precondition
  at the start of the seal: `git log --since=1.hour origin/main --
  apps/mealie platform/keycloak` is empty and no open PR touching those
  paths has auto-merge on; otherwise wait until it merges and is 1 h
  old.
