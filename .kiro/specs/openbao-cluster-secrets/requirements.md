---
kind: change
status: active
created: 2026-12-23
issue: 713
---
# Requirements: openbao-cluster-secrets

## Introduction

Every secret in the cluster is a SOPS file in git today: 52 sealed files
referenced by the KSOPS generators (`scripts/secrets-check.sh`,
2026-12-23), each with a rotation row in `ci/secret-rotation.tsv`.
Many of them hold values nobody outside the cluster needs to know: random
client secrets, cookie secrets, API keys that one pod hands to another. A
person generates each one, pastes it into a git-ignored plaintext file, seals it
and rotates it by hand. Only the PostgreSQL passwords are already issued
by the cluster itself (CloudNativePG).

Issue #713 asks for OpenBao as the issuer of the secrets whose authority
is the cluster, consumed through the External Secrets Operator (ESO):
Raft storage on an iSCSI volume, Raft snapshots to S3, the audit log to
Vector and SigNoz, auto-unseal with an AWS KMS customer-managed key, and
SOPS kept for OpenBao's own bootstrap and break-glass material. It starts
with a proof of concept on Mealie.

This revises a decision. `docs/secrets.md` ("Why it is like this")
rejected "External Secrets plus a vault (another always-on service and its
own bootstrap secret; a sealed vault after every power cut blocks the
cluster)". The answers here: OpenBao unseals itself through AWS KMS
after a power cut, ESO keeps the last synced Kubernetes Secrets, so a
sealed or absent OpenBao blocks no running or restarting app (Requirement
7); OpenBao reaches KMS with its pod's web identity from #714, so its
bootstrap secret is no stored key at all (Requirement 2). The docs task
rewrites the decision.

Ordering: OpenBao's KMS access depends on #714 (the cluster's
service-account issuer trusted by AWS IAM). No task of this spec changes
the cluster or AWS before #714's IAM OIDC provider exists.

Non-goals: moving any app other than Mealie, the database secrets engine
for the CNPG users, other Keycloak clients, a UI, and high availability
([Out of scope](#out-of-scope)).

## Glossary

- **OpenBao**: the secrets server, a fork of HashiCorp Vault under the
  MPL-2.0 licence, image `ghcr.io/openbao/openbao`, StatefulSet `openbao`
  in namespace `openbao`.
- **ESO**: the External Secrets Operator, namespace `external-secrets`.
  It reads OpenBao and writes Kubernetes Secrets (`ExternalSecret`), and
  writes generated values into OpenBao (`PushSecret`).
- **Issued secret**: a value generated inside the cluster (an ESO
  `Password` generator) and stored first in OpenBao, never typed, pasted
  or sealed by a person.
- **KV**: OpenBao's key-value secrets engine, version 2, mounted at `kv/`.
- **Unseal key (KMS key)**: the AWS KMS customer-managed key that wraps
  OpenBao's root key; OpenBao calls KMS at every start.
- **Recovery key**: with auto-unseal, the key share that authorises
  root-token generation and recovery operations. It cannot unseal.
- **Web identity**: a projected service-account token with audience
  `sts.amazonaws.com` that AWS STS exchanges for a role's credentials
  (#714).
- **Self-initialisation**: OpenBao's `initialize` configuration stanzas,
  run once on first start with a transient root token that is revoked
  afterwards.
- **PoC secret**: the client secret of the Keycloak client `mealie`, today
  in `apps/secrets/mealie-oidc.sops.yaml` (`OIDC_CLIENT_SECRET`).

## Requirement 1: OpenBao runs as a platform service

**User story:** As the operator, I want one OpenBao server that keeps its
data off the eMMC and survives a pod or node restart, so that the cluster
has a place to issue secrets.

#### Acceptance criteria

1. THE platform SHALL run OpenBao 2.7 from the `openbao/openbao-helm`
   chart, one replica, with the image `ghcr.io/openbao/openbao` pinned by
   index digest and listing `linux/arm64`, updated by Renovate (render
   test in `tests/`, Renovate config check in CI).
2. OpenBao SHALL store its data in integrated Raft storage on a PVC of
   StorageClass `iscsi-retain`, placed on a control plane by
   `stateful-on-control-planes` (live read of the PVC and the pod's node).
3. THE `openbao` namespace SHALL enforce Pod Security `restricted`
   (repo-policy `pod-security-labels`; the namespace's policy report has
   no `fail`).
4. THE listener SHALL serve TLS only, with a certificate that
   cert-manager issues from the CA sealed in
   `platform/secrets/openbao-ca.sops.yaml`; ESO SHALL verify it against
   that CA's public copy `components/openbao-ca/ca.crt`, delivered to
   each consumer namespace as ConfigMap `openbao-ca` by the Kustomize
   Component `components/openbao-ca/` (live, server task: `bao status`
   through the port-forward with
   `BAO_CACERT=components/openbao-ca/ca.crt` succeeds and the copy equals
   the sealed `tls.crt`; issuing task: the `SecretStore` `openbao` in
   `mealie` is `Ready=True` with `caProvider` set).
5. THE `openbao` namespace SHALL be enforced by its Cilium network policy
   from its first sync: ingress on 8200 only from ESO's controller, the
   namespace's own Jobs, Prometheus and the node; egress only to cluster
   DNS, the Kubernetes API and `world` on 443 (render test; live
   `enableDefaultDeny` ingress and egress `true`).

## Requirement 2: Auto-unseal by AWS KMS, no stored AWS key

**User story:** As the operator, I want OpenBao to unseal itself after a
restart or a power cut, without any static AWS key, so that a reboot never
waits for me.

#### Acceptance criteria

1. THE unseal key SHALL be an AWS KMS customer-managed symmetric key in
   eu-central-1, created by OpenTofu in `bootstrap/openbao-kms/` and
   applied by the `tofu` workflow, with `prevent_destroy` and a 30-day
   deletion window (`tofu plan` in CI; the workflow refuses a plan that
   deletes or replaces a resource). The workflow's apply role SHALL get
   create and update rights, no delete, on that key and on the roles
   `ned-si-homelab-openbao-*` only, and SHALL create those roles only
   under the permissions boundary `ned-si-homelab-openbao-boundary`
   (`tofu plan` of `bootstrap/github-oidc`, applied by hand).
2. OpenBao SHALL reach KMS through the IAM role
   `ned-si-homelab-openbao-unseal`, assumed with the web identity of the
   ServiceAccount `openbao/openbao`; its trust policy SHALL require
   `sub` `system:serviceaccount:openbao:openbao` and `aud`
   `sts.amazonaws.com`, and its policy SHALL allow only `kms:Encrypt`,
   `kms:Decrypt` and `kms:DescribeKey` on that key (tofu plan output
   reviewed in the PR; proven by the unseal of Requirement 2.4).
3. No AWS access key SHALL exist for OpenBao in git, in a Secret or in
   the pod's environment (render test: no `AWS_ACCESS_KEY_ID` or
   `AWS_SECRET_ACCESS_KEY` under `platform/openbao/`).
4. WHEN the OpenBao pod restarts THEN it SHALL be unsealed within 2
   minutes with no human action (live: `bao status` shows
   `Sealed false`, `Seal Type awskms` after `kubectl delete pod openbao-0`).
5. THE KMS seal SHALL come from the `openbao-plugin-kms-aws` plugin image
   pinned by digest in the server configuration, downloaded on start
   (`plugin_auto_download = true`) and cached on the data volume, updated
   by Renovate (render test: `plugin_auto_download = true` and the
   `plugin "kms" "awskms"` image pinned by digest; Renovate config
   check).
6. WHILE OpenBao stays sealed for 30 minutes, or its metrics are absent
   for 30 minutes, `OpenBaoSealed` (`action: human`) SHALL fire (promtool
   test, Alertmanager route test, runbook).

## Requirement 3: Bootstrapped without a root token

**User story:** As the operator, I want OpenBao configured from git, with
no root token left anywhere, so that a rebuild gives the same OpenBao and
a leaked terminal history gives nothing.

#### Acceptance criteria

1. WHEN OpenBao starts on an empty volume THEN self-initialisation SHALL
   enable the Kubernetes auth method and the one role and policy the
   configuration Job needs, and revoke its transient root token (live:
   `bao token lookup` of any listed accessor shows no root policy; render
   test of the `initialize` stanzas).
2. AFTER every sync of `openbao`, the PostSync Job `openbao-config` SHALL
   apply the KV mount, every policy and every Kubernetes auth role from
   files under `platform/openbao/config/`, read each back, and fail the
   sync on a difference (the Job's `ok`/`FAIL` lines; a failed Job is a
   failed sync for auto-rollback).
3. Every Kubernetes auth role SHALL bind exactly one ServiceAccount in one
   namespace, require the audience `openbao`, and carry one policy whose
   paths name that consumer's keys only (test over
   `platform/openbao/config/`).
4. THE operator SHALL sign in to OpenBao as role `admin` with a
   short-lived token of the ServiceAccount `openbao/openbao-admin`
   (`kubectl create token`), so OpenBao admin access is cluster-admin
   access and no other credential (runbook step, run once in the task).
5. THE recovery key SHALL be generated once, through the authenticated
   recovery-key rotation, as one share with threshold 1, and kept only in
   the SOPS file `bootstrap/secrets/openbao-recovery.sops.yaml`, which no
   Application reads (`secret_rotation.py coverage`: one `static` row;
   no `secret-generator.yaml` lists the file).

## Requirement 4: ESO delivers issued secrets as Kubernetes Secrets

**User story:** As an app, I want my secrets as ordinary Kubernetes
Secrets, so that nothing in my manifests depends on OpenBao being up.

#### Acceptance criteria

1. THE platform SHALL run ESO 3.0 from its chart, pinned, image by
   digest with `linux/arm64`, in namespace `external-secrets` under Pod
   Security `restricted` and an enforced network policy (render test;
   live policy report).
2. Each consumer namespace SHALL have one `SecretStore` `openbao` (ESO's
   Vault provider, `https://openbao.openbao.svc:8200`, KV version 2)
   signing in as that namespace's ServiceAccount `openbao-reader` with
   the role `<namespace>-reader`, so a namespace reads only what its role
   allows (live: an `ExternalSecret` in `mealie` asking for a Keycloak key
   other than Mealie's is `SecretSyncedError` with a condition message
   containing `permission denied`, the HTTP 403 of the policy, not the
   404 of a missing key).
3. Every `ExternalSecret` SHALL set `target.deletionPolicy: Retain` and
   `creationPolicy: Owner`, so a missing remote key or an OpenBao outage
   never deletes a synced Secret (test over the rendered manifests).
4. WHEN an `ExternalSecret` or a `PushSecret` is not `Ready` for 1 hour
   THEN `ExternalSecretNotSynced` (`action: review`) SHALL fire (promtool
   test, runbook).

## Requirement 5: The Mealie client secret is issued by OpenBao

**User story:** As the operator, I want Mealie's Keycloak client secret
generated in the cluster and delivered to both Mealie and Keycloak, so
that no person ever sees or pastes it.

#### Acceptance criteria

1. A `Password` generator and a `PushSecret` with `updatePolicy:
   IfNotExists` in namespace `keycloak` SHALL write the PoC secret once to
   `kv/keycloak/clients/mealie`, through a `SecretStore` whose role can
   create and read under `kv/data/keycloak/clients/` and can neither
   update nor delete (test over `platform/openbao/config/`; live: the KV
   key's `current_version` stays 1 across PushSecret refreshes).
2. `ExternalSecrets` SHALL write that value to `mealie/mealie-oidc-openbao`
   (`OIDC_CLIENT_SECRET`) and to `keycloak/keycloak-mealie-client-openbao`
   (`MEALIE_CLIENT_SECRET`) (live read of both Secrets' keys, never their
   values).
3. THE `keycloak-realm-settings` Job SHALL set the secret of the client
   `mealie` from `MEALIE_CLIENT_SECRET` and read it back (the Job's log
   line `ok   client mealie secret (MEALIE_CLIENT_SECRET)=matches`).
4. AFTER the switch, a Keycloak login to `https://cook.lilalala.com`
   SHALL work, and the client `mealie` SHALL hold the issued value, so
   the SOPS value no longer authenticates (live: a login; the Job's
   read-back `matches` against the Secret ESO wrote).
5. WHEN the switch is reverted THEN Mealie and Keycloak SHALL both use the
   SOPS value again with no manual step, until the SOPS copies are deleted
   (design: the SOPS value stays in both namespaces for 7 days; checked by
   reading the revert's rendered diff in the switch PR).
6. AFTER 7 days of the switch with no `ExternalSecretNotSynced` and no
   failed `keycloak-realm-settings` run, the SOPS copies
   (`apps/secrets/mealie-oidc.sops.yaml` and
   `platform/secrets/keycloak-mealie-client.sops.yaml`) SHALL be deleted
   with their templates, generator lines and rotation rows
   (`secrets-check.sh`, `secret_rotation.py coverage`).

## Requirement 6: Issued secrets are rotated and tracked

**User story:** As the operator, I want every issued secret to keep a
rotation date like the sealed ones, so that moving a secret out of SOPS
does not drop it from the age check.

#### Acceptance criteria

1. `ci/secret-rotation.tsv` SHALL have a row `openbao:<kv path>` for every
   remote key a `PushSecret` writes, with its class and date, and
   `secret_rotation.py coverage` SHALL fail on a missing row or on a row
   no `PushSecret` names (`tests/test_secret_rotation.py`).
2. `secret_rotation.py age` SHALL apply the class periods to `openbao:`
   rows like any other (the same test).
3. `docs/runbooks/openbao.md` SHALL give the rotation of an issued secret:
   delete the KV key, let the `PushSecret` issue a new one, refresh the
   `ExternalSecrets`, sync `keycloak`, restart the consumer, set the row's
   date (runbook review in the docs task).

## Requirement 7: Cold start and outages never block the apps

**User story:** As the household, I want every app to start after a power
cut even when the internet is down, so that OpenBao is never the reason an
app is unavailable.

#### Acceptance criteria

1. WHILE OpenBao is sealed or down, every Secret written by ESO SHALL stay
   in place, and a restarted consumer pod SHALL start from it (live, in
   the switch task, not before its merge is 1 h old so auto-rollback's
   `MAX_AGE` skips any revert: as `admin`, `bao operator seal` and
   `bao status` shows `Sealed true`; a `force-sync` of `ExternalSecret`
   `mealie-oidc-openbao` turns it `SecretSyncedError` while Secret
   `mealie-oidc-openbao` stays, key names only;
   `kubectl -n mealie rollout restart deploy/mealie` comes back `Running`
   and a login works; `kubectl -n openbao delete pod openbao-0` unseals
   it within 2 minutes; `ArgoCDAppDegraded` (`action: auto`) for
   `mealie`, maybe `keycloak`, is expected while sealed and clears after
   the unseal; no new alerts 15 minutes after the `ExternalSecret` is
   `Ready` again).
2. No app manifest SHALL reference OpenBao directly: apps read Kubernetes
   Secrets only (render test: no `openbao.openbao.svc` outside
   `platform/openbao/` and `platform/external-secrets/`).
3. `docs/runbooks/cold-start.md` SHALL say what happens when OpenBao
   cannot reach KMS (WAN or AWS down): it stays sealed and retries, ESO
   keeps the last Secrets, apps run; it unseals by itself when KMS
   answers (docs task).
4. `docs/runbooks/openbao.md` SHALL describe the loss of the KMS key or
   the AWS account: OpenBao's data and its snapshots are unreadable;
   rebuild on an empty volume, every `PushSecret` issues new values, the
   consumers follow (runbook review in the docs task).

## Requirement 8: Backups and restore

**User story:** As the operator, I want OpenBao's data backed up daily and
the restore proven once, so that a lost volume costs no re-issue.

#### Acceptance criteria

1. THE CronJob `openbao-backup` SHALL take a Raft snapshot daily and back
   it up with restic to `s3://ned-si-homelab-backups/openbao/raft`, with
   the credentials of an IAM role assumed by web identity of
   `openbao/openbao-backup`, limited to the prefix `openbao/`, and no
   AWS access key (render
   test; tofu plan; `scripts/check-restic-repos.sh`).
2. `openbao/openbao-backup` SHALL be in `ci/active-cronjobs.txt` and a
   `slo:backup_target:info` record, so `BackupNotFresh` covers it
   (repo-policy `backup-slo-targets`; promtool).
3. THE restore SHALL be rehearsed once into a scratch OpenBao in the
   `openbao` namespace, from the latest S3 snapshot, ending with the
   restored KV mount and policies readable on the scratch instance (the
   restore task's PR body records the commands and their output, values
   never printed).

## Requirement 9: Audit log in SigNoz

**User story:** As the operator, I want every OpenBao request recorded
where I already search logs, so that a read of a secret is traceable.

#### Acceptance criteria

1. THE server configuration SHALL declare one `file` audit device with
   `file_path = "stdout"`; API creation of audit devices SHALL stay off
   (`unsafe_allow_api_audit_creation` unset) (render test).
2. THE audit lines SHALL reach SigNoz through the existing Vector
   DaemonSet, with secret values HMAC-hashed as OpenBao does by default
   (live: a SigNoz query on `k8s.namespace.name = openbao` returns the
   audit entry of the PoC read with a hashed value).

## Requirement 10: Documented and decided

**User story:** As someone rebuilding the homelab, I want the secrets doc
to say where each kind of secret comes from and why.

#### Acceptance criteria

1. `docs/secrets.md` SHALL describe both stores (SOPS for bootstrap,
   break-glass and externally defined values; OpenBao for issued values)
   and replace the rejection of a vault in "Why it is like this" with the
   new decision and its rejected options (docs task).
2. `docs/runbooks/openbao.md` SHALL cover sign-in, a sealed server, the
   recovery key, rotation, restore, a full rebuild and upgrades;
   `docs/runbooks/alerts/OpenBaoSealed.md` and
   `ExternalSecretNotSynced.md` SHALL exist (repo-policy
   `alert-runbooks`).
3. `docs/architecture.md`, `docs/threat-model.md`, `docs/backups.md`,
   `docs/sre.md` and the tech radar SHALL name OpenBao and ESO (docs
   task).
4. THE last task SHALL decide from the PoC whether the other issued
   secrets move, and open one issue per app if they do (the closing PR
   lists the issues or the reason not to).

## Decided defaults

| Topic | Default | Reason |
| --- | --- | --- |
| Server | OpenBao 2.7 (2.7.4 on 2026-12-17), chart `openbao/openbao-helm` 0.30.9 | The open-source fork under MPL-2.0 the issue names; the chart is upstream's |
| Image | `ghcr.io/openbao/openbao`, by index digest | Has the shell the chart's start command needs ([design, Server](design.md#server)) |
| Replicas | One | Every other stateful service runs one; ESO keeps Secrets through an outage |
| Storage | Integrated Raft on an `iscsi-retain` PVC, 1 GiB | The issue: off the eMMC; Retain like every data volume |
| Unseal | AWS KMS key from `bootstrap/openbao-kms/`, plugin `openbao-plugin-kms-aws` | Built-in `awskms` was removed in OpenBao 2.7 |
| AWS credentials | Web identity from #714 | No stored key to rotate or leak |
| KMS key cost | Accept about USD 1 per month plus requests (cents) (**proposed, awaiting the operator**) | As written in #713 |
| KMS key rotation | Automatic rotation off | Each yearly key version adds USD 1 per month for two years; the key only wraps OpenBao's root key ([design, KMS key](design.md#kms-key)) |
| Bootstrap | Self-initialisation, then the `openbao-config` Job | No root token survives; a rebuild is the same commands |
| Break-glass | One recovery key in `bootstrap/secrets/openbao-recovery.sops.yaml` | SOPS keeps the bootstrap and break-glass material (#713) |
| Operator access | Role `admin` through `kubectl create token` | Cluster-admin already implies it; no extra credential |
| Delivery | ESO 3.0, one `SecretStore` `openbao` per consumer namespace (Vault provider) | ESO's OpenBao provider is alpha without PushSecret; one fixed role per store rules out a shared `ClusterSecretStore` ([design, ESO](design.md#eso)) |
| Issuing | ESO `Password` generator, `PushSecret` `IfNotExists` | Declarative, no custom code ([design, Issuing](design.md#issuing)) |
| PoC | The Keycloak client secret of Mealie | The only Mealie secret the cluster can choose ([design, Proof of concept](design.md#proof-of-concept)) |
| Audit | `file` device to stdout, Vector to SigNoz | The issue; no new log path |
| Backup | Daily Raft snapshot, restic to `openbao/raft` | Same tool, retention and freshness SLO as the other backups |
| SLO | None | Not user-facing; apps do not depend on it at runtime |
| Live window | Weekdays 09:00-16:59 Zurich | Run conventions |

## Out of scope

- Moving any other secret: decided by the last task, one issue per app.
- CNPG users as OpenBao database static roles: CNPG already issues those
  passwords; a later issue if the PoC is kept.
- Other Keycloak client secrets and the oauth2-proxy cookie secrets: the
  rollout issues.
- API keys an app mints itself (Mealie's `mealie-households` token,
  Paperless, the *arr keys): OpenBao cannot choose them; #715 covers
  keys created by IaC.
- High availability (three Raft voters): one replica like every other
  stateful service.
- A public or tailnet UI for OpenBao: the CLI through `kubectl
  port-forward` is enough for one operator.
- The pod-token canary on the OpenBao pod: OpenBao needs its real token
  at the default path for the Kubernetes auth method.
- Encrypting pod traffic between nodes: OpenBao's listener is TLS, the
  rest is #710.
