# Tasks: pod-aws-web-identity

One PR per task, in order, each `Spec: pod-aws-web-identity#<n>`, merged
with `scripts/pr-merge.sh`; CI is the gate. Every task touches
`bootstrap/`, `talos/`, `platform/`, `apps/`, `.github/` or the live
cluster, so every one is written by claude-opus-5.5 high
([agent-models.md](../../steering/agent-models.md)). Defaults and the
reasons behind them are in [requirements.md](requirements.md#decided-defaults)
and [design.md](design.md). Requirement numbers are in brackets.

Live tasks and their windows:

- Tasks 3 and 4 (node work), 10 to 13 (database restarts) and 16 (the
  restore rehearsal in `restore-test`): Monday to Friday 09:00-16:59
  Zurich.
  - Node work: an etcd snapshot first (`task talos:etcd-snapshot`), then
    `scripts/maintenance-silence.sh node/<node> 30m "<reason, PR #>"`
    per node.
  - Database restarts: `scripts/maintenance-silence.sh <namespace> 30m
    "<reason, PR #>"` per namespace.
  - The 24 h backup rule applies: no change here is one-way.
- Tasks 6, 8 and 9 (backup jobs): Monday to Thursday, so the next run is
  read on a weekday morning.
- Task 7 (the exporter): a weekday, read within 10 minutes of the sync.
- Tasks 1, 2, 5, 14 and 15 change AWS. They merge on a weekday with
  the operator reachable.

"No new alerts" means `ALERTS{alertstate="firing"}` holds the same alerts
15 minutes after the sync or apply as before the merge. Agents have no
AWS credentials. The operator's hand steps are marked **operator**.

- [ ] 1. `feat(aws): workload role boundary and apply-role rights`
      (**live**, AWS IAM). Areas: `bootstrap/`. Model: claude-opus-5.5
      high. Files: `bootstrap/github-oidc/main.tf`, with:
      - the `homelab-workload-boundary` policy;
      - the apply role's bounded `homelab-workload-*` role statements,
        the instance profile with `iam:PassRole` on
        `role/homelab-workload-verify` (no `iam:PassedToService`
        condition), `iam:UpdateAccessKey` on the backup users, and the
        `bootstrap/cluster-oidc` bucket, objects, provider and state;
      - the plan role's matching reads and the new module in
        `planned_modules`

      ([design, Boundary and the apply role](design.md#boundary-and-the-apply-role)).
      **Operator**, right after the merge: `scripts/tofu.sh
      bootstrap/github-oidc apply`. Until then, `tofu` runs on `main`
      fail on the plan-only module's pending changes.
      Check: the PR's `tofu` plan comment shows one policy created and
      two role policies updated in `bootstrap/github-oidc`, nothing
      else; after the hand apply, the next `tofu` run on `main` is
      green. [3.3, 3.4]
- [ ] 2. `feat(aws): public discovery bucket for the cluster issuer`
      (**live**, AWS). Areas: `bootstrap/`, `.github/`, `scripts/`,
      `scripts/ci/`, `tests/`. Model: claude-opus-5.5 high. Files:
      - `bootstrap/cluster-oidc/` (`main.tf`, `providers.tf`,
        `variables.tf`, `outputs.tf`, `openid-configuration.json`,
        `jwks.json`) ([design, Discovery bucket](design.md#discovery-bucket));
      - `scripts/cluster-oidc-render.sh` and its bash test;
      - `tests/test_cluster_oidc.py`: the issuer, the document's shape,
        a policy that opens only the two keys, the provider's client ID;
      - `.github/workflows/tofu.yaml`: the paths, the plan loop and an
        apply step like `bootstrap/outside-probe`'s;
      - the `jwks.json` line in `.gitattributes`.

      Check: the `tofu` plan creates only the module's resources; after
      the apply, V1 and V2 of
      [design, Verification](design.md#verification). If the apply
      fails on account-level Block Public Access, stop and hand the
      operator the setting the design names. [1.1, 1.2, 1.3, 1.4]
- [ ] 3. `feat(talos): accept the public service-account issuer`
      (**live**, node work, phase A). Areas: `talos/`, `tests/`. Model:
      claude-opus-5.5 high. Files:
      - `talos/patches/controlplane-sa-issuer.yaml` with the phase A
        list;
      - its line under `controlPlane.patches` in `talos/talconfig.yaml`,
        or the file in `talos/patches/talosctl/controlplane/` if
        talhelper rejects the list form
        ([design, Talos: two phases](design.md#talos-two-phases));
      - the patch case in `tests/test_cluster_oidc.py` (its second
        issuer equals the document's).

      After the merge, per control plane in the order `homelab-cp-1`
      (192.168.1.247), `homelab-cp-2` (.238), `homelab-cp-3` (.239):
      cordon, `task talos:apply -- <node>`, uncordon, then V3 and V5 on
      that node. Check: the apply prints "Applied configuration without
      a reboot"; CI's `talos` job is green; V3 on all three nodes before
      task 4 opens; no new alerts. Rollback: revert, re-apply per node.
      [2.1, 2.3, 2.5, 2.6]
- [ ] 4. `feat(talos): sign service-account tokens with the public issuer`
      (**live**, node work, phase B). Areas: `talos/`, `tests/`. Model:
      claude-opus-5.5 high. Files: the same patch with the phase B list
      and `service-account-jwks-uri`, and its test case. Apply as in
      task 3. Check: V4 and V5 on each node; V2 and V8 after the last
      (V8 creates one 10-minute token, printed nowhere); no new alerts. Rollback: swap the list back and re-apply per node, only
      while no consumer is migrated
      ([design, Rollback](design.md#rollback-of-each-live-step)).
      [1.3, 2.2, 2.3, 2.4, 2.5, 2.6]
- [ ] 5. `feat(aws): workload roles and their sealed ARNs` (**live**, AWS).
      Areas: `bootstrap/`, `platform/`, `*/secrets/`, `scripts/`,
      `tests/`, `ci/`. Model: claude-opus-5.5 high.
      Files:
      - `bootstrap/aws-backup/main.tf`: the four kinds of role of the
        [role table](design.md#workload-roles), with trust, boundary
        and today's policy documents, and the instance profile
        `homelab-workload-verify`;
      - `scripts/seal-role-arns.sh` and
        `tests/bash/test_seal_role_arns.sh`
        ([design, Role ARNs](design.md#role-arns-and-the-account-id));
      - `AWS_ROLE_ARN` in `platform/secrets/s3-backup.sops.yaml`,
        `signoz-backup-s3.sops.yaml`, `cnpg-backup-s3.sops.yaml`,
        `aws-exporter.sops.yaml`, and its placeholder in their
        `.example` files;
      - `scripts/seal-secrets-from-env.sh`: `--force` skips the four
        files when they exist, and the new
        `tests/bash/test_seal_secrets_from_env.sh` with the case
        "`--force` skips the four files when they exist and prints
        `seal-role-arns.sh`";
      - `tests/test_cluster_oidc.py`: trust conditions, one
        web-identity statement per role and never `StringEquals` and
        `StringLike` on `:sub` together, one policy document per role
        and user, the boundary on every role and its action list, the
        cnpg `sub` list against the Clusters in `apps/` and
        `platform/`, no account ID in the tree;
      - the four rows' dates in `ci/secret-rotation.tsv`.

      **Operator**, on the task's branch: `aws login`, then
      `scripts/seal-role-arns.sh` (it reads the account ID from
      `aws sts get-caller-identity`); the agent checks the four files'
      diffs touch only `AWS_ROLE_ARN` and commits them.

      Check: the `tofu` plan only creates; after the apply, the
      workflow is green, and the key names of each changed Secret
      (`kubectl get secret <name> -o go-template='{{range $k, $v :=
      .data}}{{$k}} {{end}}'`, admin kubeconfig; names only) include
      `AWS_ROLE_ARN`;
      `tests/test_canary_tokens.py` passes. [3.1, 3.2, 3.3, 3.5, 8.1,
      8.2]
- [ ] 6. `feat(backup-verify): restore tests on the verify role` (**live**).
      Areas: `platform/`, `infrastructure/`, `scripts/`, `tests/`.
      Model: claude-opus-5.5 high. Files:
      - ServiceAccount `s3-verify` in `platform/backup-verify/rbac.yaml`;
      - `restore-files.yaml`, `restore-paperless.yaml` and
        `lock-test.yaml` on `s3-verify`, with the projected token and
        explicit env;
      - `object-store.yaml` with `inheritFromIAMRole` and the sidecar
        env;
      - the `projectedVolumeTemplate` in the `bv-<cluster>` template of
        `platform/backup-verify/scripts/verify-postgres.sh`;
      - `scripts/verify-barman-restore.sh` on the verify role: ObjectStore
        `cnpg-restore` with `inheritFromIAMRole` and the sidecar env,
        the `projectedVolumeTemplate` on `restore-<cluster>`, the
        scratch Secret with only `AWS_ROLE_ARN` from
        `backup-verify/s3-backup`, no `bootstrap/aws-backup` output read;
        and `tests/bash/test_verify_barman_restore.sh` for the
        manifests it writes;
      - the deploy cases in `tests/test_cluster_oidc.py`;
      - `task render`

      ([design, Pods](design.md#pods)). After the sync, the task's
      cluster writes, with the admin kubeconfig: one manual Job from
      each changed CronJob (`kubectl -n backup-verify create job
      --from=cronjob/<cronjob> <cronjob>-wi`), and one
      `task backup:verify-barman -- seerr seerr-postgresql`. Check: V6
      for each Job; every `backup_verify_last_success_timestamp_seconds`
      it pushed advances; `verify-barman` ends with PASS and deletes
      `cnpg-restore-test`; `BackupLockBroken` stays inactive; no new
      alerts. [4.1, 4.2, 4.3, 4.4, 4.5, 5.1, 7.4]
- [ ] 7. `feat(aws-exporter): web identity and the published-key check`
      (**live**). Areas: `platform/`, `tests/`, `docs/`. Model:
      claude-opus-5.5 high. Files:
      - `platform/aws-exporter/exporter.py`: `AssumeRoleWithWebIdentity`,
        the credential cache, `x-amz-security-token`, the static path
        kept, `aws_web_identity_key_published`;
      - `deployment.yaml` and `values.yaml`, both on the metrics role;
      - `tests/test_aws_exporter.py`;
      - `platform/kube-prometheus-stack/routes/web-identity-alerts.yaml`
        and its kustomization line;
      - `tests/prometheus/web_identity_test.yaml`;
      - `docs/runbooks/alerts/WebIdentityKeyUnpublished.md`;
      - `task render`

      ([design, Key publication check](design.md#key-publication-check)).
      Check: within 10 minutes of the sync, `aws_exporter_source_up` is
      1 for every source, `aws_canary_configured` is 1 and V7 holds; the
      promtool test fires at 0 for 30 minutes and at 12 hours absent,
      and not at 1; no new alerts. [4.1, 4.2, 4.3, 5.1, 6.1, 6.2]
- [ ] 8. `feat(mealie): restic backups on the mealie role` (**live**).
      Areas: `apps/`, `tests/`. Model: claude-opus-5.5 high. Files:
      `apps/mealie/backup.yaml` (ServiceAccount `s3-backup`, explicit
      env instead of `envFrom`, the projected token), the deploy cases
      in `tests/test_cluster_oidc.py`, `task render`. Check, the next
      morning: V6 for each mealie restic Job;
      `slo:backup_fresh{namespace="mealie",kind="restic"}` is 1; no new
      alerts. [4.1, 4.2, 4.3, 4.4, 5.1]
- [ ] 9. `feat(backups): restic on the workload roles everywhere`
      (**live**). Areas: `apps/`, `platform/`, `tests/`. Model:
      claude-opus-5.5 high. Files: the same change in the restic
      CronJobs of books, evcc, home, immich
      (`apps/immich/resources/backup-files.yaml`, the S3 jobs only),
      monitoring (`platform/kube-prometheus-stack/routes/grafana-backup.yaml`),
      paperless, signoz (`platform/signoz/resources/backup.yaml`),
      syncthing and theater (`backup.yaml`, `backup-bazarr.yaml`,
      `backup-lazylibrarian.yaml`); one `s3-backup` ServiceAccount per
      namespace; the deploy cases; `task render`. Check, the next
      morning: `slo:backup_fresh{kind="restic"}` is 1 for every target;
      V6 for one Job per namespace; no new alerts. [4.1, 4.2, 4.3, 4.4,
      5.1]
- [ ] 10. `feat(seerr): WAL archiving on the cnpg role` (**live**, database
      restart). Areas: `apps/`, `tests/`. Model: claude-opus-5.5 high.
      Files: `apps/seerr/cnpg-backup.yaml` (`inheritFromIAMRole`, the
      sidecar env), the `seerr-postgresql` Cluster's
      `projectedVolumeTemplate`, the deploy cases, `task render`. Check:
      within 10 minutes of the restart, `ContinuousArchiving=True` on
      `seerr-postgresql` (admin kubeconfig: the read-only one cannot
      read `clusters.postgresql.cnpg.io`) and a WAL archived in the
      sidecar's log; the next base backup makes
      `slo:backup_fresh{namespace="seerr",kind="cnpg"}` 1; no new
      alerts. [4.1, 4.4, 5.1]
- [ ] 11. `feat(keycloak): WAL archiving on the cnpg role` (**live**,
      database restart). Areas: `platform/`, `tests/`. Model:
      claude-opus-5.5 high. Files: the same change in
      `platform/keycloak/` for `keycloak-db`; the deploy cases;
      `task render`. The restart takes SSO away for about a minute; the
      silence covers `keycloak`. Check as in task 10 for `keycloak-db`;
      `CNPGWALArchivingFailing` inactive; no new alerts. [4.1, 4.4, 5.1]
- [ ] 12. `feat(immich): WAL archiving on the cnpg role` (**live**,
      database restart). Areas: `apps/`, `tests/`. Model:
      claude-opus-5.5 high. Files: the same change for `immich-db` in
      `apps/immich/resources/`; the deploy cases; `task render`. `immich-db` is
      restarted with the same image; nothing else changes on it. Check
      as in task 10 for `immich-db`; `CNPGWALArchivingFailing`
      inactive; no new alerts. [4.1, 4.4, 5.1]
- [ ] 13. `feat(cnpg): WAL archiving on the cnpg role everywhere else`
      (**live**, database restarts). Areas: `apps/`, `tests/`. Model:
      claude-opus-5.5 high. Files: the same change in the ObjectStores
      and Clusters of home, mealie and theater (six clusters); the
      deploy cases; `task render`. The sync restarts the six instances
      together, about a minute each; the silence covers the three
      namespaces. A revert by auto-rollback is the accepted outcome
      ([design, Migration order](design.md#migration-order)). Check:
      `ContinuousArchiving=True` on all nine clusters within 15
      minutes (admin kubeconfig); `CNPGWALArchivingFailing` inactive;
      the next base backups make `slo:backup_fresh{kind="cnpg"}` 1
      everywhere; no new alerts. [4.1, 4.4, 5.1]
- [ ] 14. `chore(aws): retire the static backup and metrics keys`
      (**live**, AWS and Secrets). Areas: `bootstrap/`, `*/secrets/`,
      `ci/`. Model: claude-opus-5.5 high. Opens when every consumer
      passes [the 7-day gate](design.md#the-7-day-gate), including one
      `task backup:verify-barman` PASS since task 6, with the queries
      and their results in the PR body. Files:
      - the key fields removed from the four sealed files by
        `scripts/seal-role-arns.sh --drop-keys`, and from their
        `.example`s;
      - `status = "Inactive"` on every consumer's `aws_iam_access_key`;
      - the dates in `ci/secret-rotation.tsv`

      ([design, Retire and delete](design.md#retire-and-delete)).
      Check: the `tofu` plan only updates; the next day, every
      `slo:backup_fresh` is 1, `aws_exporter_source_up` is 1, and no
      log shows `InvalidClientTokenId`; no new alerts. [5.2, 5.3, 7.4]
- [ ] 15. `chore(aws): delete the static backup and metrics users`
      (**live**, AWS, one-way). Areas: `bootstrap/`, `platform/`,
      `scripts/`, `tests/`, `ci/`. Model: claude-opus-5.5 high. Opens
      7 days after task 14 with no failure. Files:
      - the users, access keys, user policies and their outputs in
        `bootstrap/aws-backup/`, and the `next_steps` text;
      - the static path of `platform/aws-exporter/exporter.py` and its
        tests;
      - the key placeholders of the four files in
        `scripts/seal-secrets-from-env.sh`;
      - `scripts/restic-rekey.sh` deleted, and the three key rows of
        `scripts/secrets-inventory.sh` removed;
      - the classes in `ci/secret-rotation.tsv`: `s3-backup` and
        `signoz-backup-s3` `credential`, `aws-exporter` and
        `cnpg-backup-s3` `static`;
      - the test that only the canary has an `aws_iam_access_key`, and
        that no script reads a key output of `bootstrap/aws-backup`.

      **Operator**, after the merge: `scripts/tofu.sh
      bootstrap/aws-backup apply`. Check: after the hand apply, the
      next `tofu` run on `main` shows no change;
      `tests/test_canary_tokens.py` and `secret_rotation.py coverage`
      pass; no new alerts. [3.5, 5.3, 5.4, 7.4]
- [ ] 16. `docs: workload roles instead of AWS keys` (**live** rehearsal).
      Areas: `docs/`, `.kiro/specs/`. Model: claude-opus-5.5 high (it
      runs the restore rehearsal). Files: the docs of
      [design, Docs](design.md#docs) and
      `docs/runbooks/cluster-oidc.md`. The restore by hand of
      [backups.md](../../../docs/backups.md#how-to-restore) is
      rehearsed once in `restore-test` with the verify role, one small
      tag. Then close this spec per
      [README](../README.md#closing-a-change-spec):
      - the identities and the issuer into the `backups-dr`, `security`
        and `platform-talos` area specs, each criterion naming its
        check;
      - the decisions with their rejected options into
        `docs/decisions.md` ("Pods reach AWS with their ServiceAccount
        tokens") and `docs/backups.md` "Why it is like this";
      - every `.kiro/specs/pod-aws-web-identity` link repointed, the
        directory deleted, the closed line in the index;
      - `Closes #714`.

      Check: repo policy `spec-lifecycle` and the link checks pass in
      `ci`; the rehearsal restores the tag's files with no key typed;
      `docs/runbooks/cluster-oidc.md` alone lets a newcomer republish
      the JWKS. [7.1, 7.2, 7.3, 9.1, 9.2]

The last task closes the spec and #714.

## To settle at implementation

Open point from the spec review (2026-12-23, iteration 3: one major, no
blocker). It is a disaster-recovery path: task 5 settles the trust list
before any role is used, and task 15 does not start until the Postgres
rehearsal below has passed.

- The Postgres restore by hand needs a trusted ServiceAccount (major;
  tasks 5, 6, 15, 16, Requirement 7.1). The recovery in
  `docs/backups.md` ("Restore a Postgres cluster from S3") creates
  Cluster `immich-db-restored` in `restore-test`, and CloudNativePG runs
  its instance under a ServiceAccount named after the Cluster. The
  verify role trusts only `restore-test:s3-restore` there, so the plugin
  sidecar gets `AccessDenied`, and once task 15 deletes the verifier key
  no point-in-time recovery by hand is left.
  - Role table: the verify role's `StringLike` list is
    `backup-verify:s3-verify`, `backup-verify:bv-*`,
    `restore-test:s3-restore` (file restores), `restore-test:restore-*`
    (Postgres restores by hand, Cluster `restore-<source>`) and
    `cnpg-restore-test:restore-*`. None matches `default`, so
    Requirement 4.3 holds.
  - Restores and recovery: the runbook's Postgres recovery names its
    Cluster `restore-<source>` (`restore-immich-db`), sets
    `projectedVolumeTemplate` at `sts.amazonaws.com/token`, and uses
    ObjectStore `cnpg-restore` with `inheritFromIAMRole: true` and
    `AWS_WEB_IDENTITY_TOKEN_FILE`, `AWS_ROLE_ARN` and
    `AWS_DEFAULT_REGION` in `instanceSidecarConfiguration.env`, the
    wiring of `verify-barman-restore.sh`.
  - Rehearsal: the Postgres recovery runs once with the smallest
    cluster (`restore-prowlarr-postgresql` from `prowlarr-postgresql`):
    the Cluster is `Ready` with no key typed, and the namespace is
    deleted afterwards. Task 15's gate names it; 7.1's check reads "both
    rewritten runbook steps, each rehearsed once".
