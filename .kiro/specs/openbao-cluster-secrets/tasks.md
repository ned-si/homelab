# Tasks: openbao-cluster-secrets

One PR per task, in order, each `Spec: openbao-cluster-secrets#<n>`,
merged with `scripts/pr-merge.sh`; CI is the gate. Task 1 starts only
when #714's IAM OIDC provider for the cluster exists in the AWS account;
until then this spec changes nothing live. Tasks marked **live** change
AWS or the cluster and merge only on weekdays 09:00-16:59 Zurich. None is
expected to fail a probe, so none needs `scripts/maintenance-silence.sh`;
task 8 is the only one users can notice (Mealie logins fail for a few
minutes). No task writes to the cluster outside Argo CD, except the
operator steps named in tasks 4 and 5 (the recovery key, the restore
rehearsal). The 24 h backup freshness rule applies; no task is a one-way
change of existing data. "No new alerts" means
`ALERTS{alertstate="firing"}` holds the same alerts 15 minutes after the
sync as before the merge. Defaults:
[requirements.md](requirements.md#decided-defaults). Model and effort per
[agent-models.md](../../steering/agent-models.md): tasks 1-9 touch an
Opus area (`bootstrap/`, `platform/`, `infrastructure/`, `.github/`,
`scripts/ci/`, `*/secrets/`) or are live, so they run on Opus high;
tasks 10 and 11 are docs and the close, Opus medium.

- [ ] 1. KMS key and unseal role (**live**, AWS). Areas: `bootstrap/`,
      `.github/`, `docs/`. Model: claude-opus-5.5 high.
      Files: `bootstrap/openbao-kms/{main,variables,outputs,providers}.tf`
      ([design, KMS key](design.md#kms-key)), the module in the `paths`
      filters, plan loop and an apply step of
      `.github/workflows/tofu.yaml`, its row in `docs/bootstrap.md`.
      Check: the PR's `tofu` plan adds the key (`enable_key_rotation =
      false`, 30-day window), the alias, the role and its policy and
      nothing else; the role's policy names only the three actions on
      the key's ARN and its trust only the `sub` and `aud` of
      [design, KMS key](design.md#kms-key); after merge the apply is
      green. No AWS CLI from the operator's Mac: task 3's unseal is the
      live proof. [2.1, 2.2]
- [ ] 2. ESO (**live**, new app). Areas: `platform/`, `clusters/`,
      `infrastructure/`, `ci/`, `tests/`, `docs/`. Model: claude-opus-5.5
      high.
      Files: `platform/external-secrets/` (chart 3.0.0 values, images by
      digest), `clusters/homelab/platform/external-secrets.yaml` and its
      kustomization line, the Namespace in
      `infrastructure/namespaces/namespaces.yaml` (three labels
      `restricted`), `infrastructure/network-policies/` file and the
      `90-enforcement.yaml` switch at `true`, `ci/helm-releases.yaml`,
      the CRD schemas under `ci/schemas/`, `ExternalSecretNotSynced` in
      `platform/kube-prometheus-stack/routes/openbao-alerts.yaml` with
      `tests/prometheus/openbao_test.yaml`, its
      `tests/alertmanager/routes.txt` line,
      `docs/runbooks/alerts/ExternalSecretNotSynced.md` and its index row,
      `docs/networking.md` enforcement table, `task render`
      ([design, ESO](design.md#eso), [Network](design.md#network),
      [Monitoring](design.md#monitoring)).
      Check: Application Synced and Healthy; controller, webhook and
      cert-controller Running, 0 restarts; the policy report of
      `external-secrets` has no `fail`; the `ExternalSecret` and
      `SecretStore` CRDs serve `v1` only; the
      promtool cases pass; no new alerts. [1.5, 4.1, 4.4]
- [ ] 3. OpenBao server, unsealed by KMS (**live**, new app). Areas:
      `platform/`, `platform/secrets/`, `clusters/`, `infrastructure/`,
      `ci/`, `tests/`, `.github/` (Renovate), `docs/`. Model:
      claude-opus-5.5 high.
      Files: `platform/openbao/` (chart 0.30.9 values with the server
      configuration of [design, Server](design.md#server), the
      `initialize` stanzas of [design, Access](design.md#access), the CA
      `Issuer`, `Certificate` `openbao-tls`, `ca.crt`, `ServiceMonitor`),
      `platform/secrets/openbao-ca.sops.yaml` with its template,
      generator line and `static` row in `ci/secret-rotation.tsv`,
      `clusters/homelab/platform/openbao.yaml`, the Namespace, the network
      policy file and its switch at `true`, `openbao/openbao` in
      `stateful-on-control-planes.yaml` and its Kyverno test,
      `ci/helm-releases.yaml`, the custom manager for the plugin `image =`
      line in `.github/renovate.json5` with its case in
      `tests/test_renovate_config.py`, `OpenBaoSealed` in `openbao-alerts.yaml` with its
      promtool cases, routes line, `docs/runbooks/alerts/OpenBaoSealed.md`
      and index row, `tests/test_openbao.py` (pins, no AWS key, audit
      stanza, `tls_auto_reload`, `RollingUpdate`, no `openbao.openbao.svc`
      outside `platform/openbao/` and `platform/external-secrets/`),
      `task render`. Before writing the plugin stanza, confirm against
      the pinned OpenBao that a `plugin "kms"` with `env` reaches the
      seal; if it does not, set the three AWS variables on the container
      instead and say so in the PR.
      Check: Application Synced and Healthy; PVC `data-openbao-0` Bound,
      1Gi, `iscsi-retain`; the pod on a control plane; `bao status`
      shows Initialized true, Sealed false, Seal Type awskms;
      `kubectl -n openbao delete pod openbao-0` and it is unsealed again
      within 2 minutes; with `openbao` scaled to 0, deleting the Mealie
      pod brings it back `Running`, then scale back to 1; a SigNoz query
      on `k8s.namespace.name = openbao` shows audit entries; the CA copy
      equals the sealed `tls.crt`; `OpenBaoSealed` inactive; the promtool
      cases pass; the server log reports self-initialisation finished
      with its root token revoked; no new alerts. [1.1-1.5, 2.3-2.6,
      3.1, 7.1, 7.2, 9]
- [ ] 4. Configuration as code, admin sign-in, recovery key (**live**).
      Areas: `platform/`, `bootstrap/secrets/`, `ci/`, `tests/`. Model:
      claude-opus-5.5 high.
      Files: `platform/openbao/config/apply.sh`, `policies/*.hcl`,
      `roles.conf` (roles `openbao-config`, `admin`, `backup`), the
      PostSync Job `openbao-config` and its ServiceAccounts
      `openbao-config` and `openbao-admin`
      ([design, Access](design.md#access)), the test of the role rules
      in `tests/test_openbao.py` (one ServiceAccount, one namespace,
      audience `openbao`, paths per consumer),
      `bootstrap/secrets/openbao-recovery.sops.yaml` with its template
      and `static` row, `task render`.
      Operator step after the sync: sign in as `admin` with the commands
      of [design, Access](design.md#access), rotate the recovery key
      (one share, threshold 1), seal it with `task secrets:seal`, never
      print it.
      Check: Job Complete with only `ok` lines; `bao policy list` and
      `bao list auth/kubernetes/role` equal the files; no token in
      `bao list auth/token/accessors` carries the `root` policy;
      `secrets-check.sh` and `secret_rotation.py coverage` pass; no new
      alerts. [3.1-3.5]
- [ ] 5. Backup and restore rehearsal (**live**). Areas: `platform/`,
      `platform/secrets/`, `bootstrap/`, `ci/`, `tests/`. Model:
      claude-opus-5.5 high.
      Files: `platform/openbao/backup.yaml` (CronJob `openbao-backup` at
      03:10, its ServiceAccount, the role `backup` in `roles.conf`),
      the `openbao` writer role with web-identity trust in
      `bootstrap/aws-backup/main.tf` and `openbao/raft` in
      `local.restic_repos`, the `openbao` copy in
      `platform/secrets/s3-backup.sops.yaml` (`RESTIC_PASSWORD` only),
      `ci/active-cronjobs.txt`, `backup-slo-targets.yaml`, the render
      test, `task render` ([design, Backup and
      restore](design.md#backup-and-restore)).
      `platform/openbao/restore-test/` (listed by no kustomization).
      Operator step: the restore rehearsal of the design, then delete
      both objects.
      Check: the `tofu` plan adds the role only; the first run Complete
      and its log names the restic snapshot;
      `slo:backup_fresh{cronjob="openbao-backup"}` is 1;
      `scripts/check-restic-repos.sh` passes; the PR body holds the
      rehearsal's commands and outputs, no value printed; no new alerts.
      [8]
- [ ] 6. Keycloak sets the Mealie client secret from git, same value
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
- [ ] 7. OpenBao issues the Mealie client secret, unused (**live**).
      Areas: `platform/`, `apps/`, `tests/`. Model: claude-opus-5.5 high.
      Files: `platform/keycloak/openbao/` (`Password`, `SecretStore`
      `openbao-issuer`, `PushSecret` `mealie-client-secret`, `SecretStore`
      `openbao`, ServiceAccounts, ConfigMap `openbao-ca`,
      `ExternalSecret` `keycloak-mealie-client-openbao`), in
      `apps/mealie/` the `SecretStore`, ServiceAccount, ConfigMap and
      `ExternalSecret` `mealie-oidc-openbao`, the roles and policies
      `keycloak-issuer`, `keycloak-reader`, `mealie-reader` in
      `platform/openbao/config/` (metadata capabilities read from ESO's
      Vault provider at the pinned tag), the test of
      `deletionPolicy: Retain`, `creationPolicy: Owner` and
      `updatePolicy: IfNotExists`, `task render`
      ([design, Issuing](design.md#issuing), step 2).
      Check: the `PushSecret` and both `ExternalSecrets` `Ready`; `bao kv
      metadata get kv/keycloak/clients/mealie` shows `current_version`
      1, still 1 after annotating the `PushSecret` with `force-sync`;
      both Secrets have their one key (names only); a scratch
      `ExternalSecret` in `mealie` for `keycloak/clients/other` is
      `SecretSyncedError`, then deleted; Argo CD holds the sync until
      the `ExternalSecrets` are `Ready` (its built-in health checks,
      confirmed in the pinned Argo CD); no new alerts. [4.2, 4.3, 5.1,
      5.2]
- [ ] 8. The switch (**live**, visible: a few minutes of failed Mealie
      logins; weekday, operator reachable). Areas: `apps/`, `platform/`.
      Model: claude-opus-5.5 high.
      Files: `apps/mealie/deployment.yaml` (`OIDC_CLIENT_SECRET` from
      `mealie-oidc-openbao`), `platform/keycloak/realm-settings.yaml`
      (`MEALIE_CLIENT_SECRET` from `keycloak-mealie-client-openbao`),
      `task render` (step 3). The PR body shows the revert's rendered
      diff: both references back on the SOPS Secrets.
      Check: the Job's log has `matches` for `mealie`; Mealie restarted
      once; a Keycloak login to `https://cook.lilalala.com` works; no new
      alerts. [5.3, 5.4, 5.5]
- [ ] 9. SOPS copies removed, issued secrets tracked (7 days after task
      8 with no `ExternalSecretNotSynced` and no failed
      `keycloak-realm-settings` run). Areas: `apps/secrets/`,
      `platform/secrets/`, `scripts/ci/`, `ci/`, `tests/`, `docs/`.
      Model: claude-opus-5.5 high.
      Files: delete `apps/secrets/mealie-oidc.sops.yaml` and
      `platform/secrets/keycloak-mealie-client.sops.yaml` with their
      templates, generator lines and rows; `openbao:` rows in
      `scripts/ci/secret_rotation.py` (`coverage` and `age`) with
      `tests/test_secret_rotation.py`; the row
      `openbao:keycloak/clients/mealie credential <date of task 8>`; the
      layout and rotation tables of `docs/secrets.md`
      ([design, Rotation tracking](design.md#rotation-tracking)).
      Check: `secrets-check.sh` passes with two files fewer;
      `secret_rotation.py coverage` and `age` pass; the new tests fail
      without the row and with a row no `PushSecret` names; no new
      alerts. [5.6, 6.1, 6.2]
- [ ] 10. Docs and radar. Areas: `docs/`, `techradar/`, `apps/website/`
      (rendered radar). Model: claude-opus-5.5 medium.
      Files: `docs/secrets.md` (section "Issued secrets (OpenBao)", the
      failure modes, "Why it is like this" rewritten),
      `docs/runbooks/openbao.md` and its index row,
      `docs/runbooks/cold-start.md` Step 6, `docs/architecture.md`,
      `docs/threat-model.md`, `docs/backups.md`, `docs/sre.md`, the
      `techradar/entries.yaml` ring `trial` and its rendered page
      ([design, Docs](design.md#docs)).
      Check: links resolve (repo-policy); the runbook alone lets the
      operator sign in, rotate the PoC secret, restore, and rebuild from
      empty; the radar page lists OpenBao under trial; no new alerts.
      [6.3, 7.3, 7.4, 10.1-10.3]
- [ ] 11. Decide the rollout and close. Areas: `docs/`, `.kiro/specs/`.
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
