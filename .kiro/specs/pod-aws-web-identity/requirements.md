---
kind: change
status: active
created: 2026-12-23
issue: 714
---
# Requirements: pod-aws-web-identity

## Introduction

Every workload that talks to AWS holds a static IAM access key, sealed in
git and copied into a Kubernetes Secret: restic, the Barman Cloud plugin,
the restore tests and the AWS exporters. A key works from anywhere until
someone deletes it, and it is rotated by hand every 180 days
([secrets.md](../../../docs/secrets.md#rotation-periods)). Issue #714 asks
for the AWS-native alternative: each pod presents a short-lived
ServiceAccount token and calls `AssumeRoleWithWebIdentity`, with the
cluster's service-account issuer published as an IAM OIDC provider in
OpenTofu. #713 (OpenBao) later uses the same provider for its KMS role.

Facts, read on 2026-12-23 in the tree at `47bbd0de` and, read-only, on the
cluster:

- All three kube-apiservers (Kubernetes v1.37.4, Talos v1.14.8 on the
  nodes, `talosVersion: v1.14.9` in `talos/talconfig.yaml`) run with
  `--service-account-issuer=https://192.168.1.11:6443` and
  `--api-audiences=https://192.168.1.11:6443`.
  `/.well-known/openid-configuration` returns that issuer, `jwks_uri`
  `https://192.168.1.238:6443/openid/v1/jwks` and RS256; the JWKS holds one
  RSA key. AWS cannot reach any of these addresses.
- `bootstrap/aws-backup/main.tf` creates five kinds of IAM user, each with
  one access key. They and the sealed Secrets that hold the keys are in the
  [consumer table](design.md#consumers). The `aws-key` canary
  (`ned-si-homelab-backups-admin`) is a decoy with no policy and stays a
  static key ([canary-tokens.md](../../../docs/runbooks/canary-tokens.md)).
- `bootstrap/github-oidc/main.tf` already registers GitHub's issuer with
  `aws_iam_openid_connect_provider` and bounds the outside probe's roles
  with a permissions boundary that the apply role cannot change. This
  spec reuses both patterns.
- The repository keeps the AWS account ID out of git: the `tofu` workflow
  masks it in every plan it posts (`scripts/ci/tofu-run.sh`), and no
  ARN in the tree carries it.

The operator asked for no keys in the cluster except the canary. This
spec has no open operator questions. It needs three operator actions
that agents cannot do, because agents have no AWS credentials: the
hand apply of `bootstrap/github-oidc`, running `scripts/seal-role-arns.sh`
in their AWS session (it reads the account ID), and the hand apply that
deletes the IAM users.

Non-goals are under [Out of scope](#out-of-scope).

## Glossary

- **Issuer**: the `iss` claim the kube-apiserver writes into the
  ServiceAccount tokens it signs. The first `--service-account-issuer`
  flag signs; every one listed is accepted.
- **New issuer**: `https://ned-si-homelab-cluster-oidc.s3.eu-central-1.amazonaws.com`.
- **Old issuer**: `https://192.168.1.11:6443`, today's.
- **Discovery bucket**: the S3 bucket `ned-si-homelab-cluster-oidc`. It
  holds the two discovery objects, `.well-known/openid-configuration`
  and `openid/v1/jwks`. Nothing else in it is readable.
- **Provider**: the IAM OIDC provider for the new issuer, client ID
  `sts.amazonaws.com`.
- **Consumer**: one of today's IAM users that a workload holds a key for
  (restic writer per namespace, cnpg, verifier, metrics reader); the
  canary is not a consumer.
- **Workload role**: the IAM role that replaces a consumer, named
  `homelab-workload-<consumer>`.
- **Projected token**: a ServiceAccount token the kubelet writes into a
  `projected` volume with audience `sts.amazonaws.com` and
  `expirationSeconds: 3600`, refreshed before it expires.
- **Phase A, phase B**: the two Talos applies. In phase A every
  kube-apiserver accepts the new issuer. In phase B every one signs
  with it.
- **Retire**: deactivate a consumer's access key and remove it from its
  Secret; **delete** removes the IAM user and key.

## Requirement 1: Public discovery, nothing else public

**User story:** As the operator, I want AWS to verify the cluster's tokens
without reaching into the house, so that the trust does not depend on the
LAN, the Gateway or the cluster being up.

#### Acceptance criteria

1. THE discovery bucket SHALL serve `.well-known/openid-configuration` and
   `openid/v1/jwks` to anonymous HTTPS `GET`, and refuse every other key,
   listing and plain HTTP. (live read: `curl` of both keys returns 200;
   of the bucket root and of `http://`, 403; design
   [Verification](design.md#verification) V1)
2. THE content of both objects SHALL come from files in
   `bootstrap/cluster-oidc/`, applied by the `tofu` workflow, so a change
   is a reviewed pull request and drift is corrected daily. (test
   `tests/test_cluster_oidc.py`; the `tofu` plan of `main` shows no
   change)
3. THE discovery document SHALL name the new issuer and the `jwks_uri`
   `<new issuer>/openid/v1/jwks`. Its JWKS SHALL hold exactly the
   keys of the cluster's `/openid/v1/jwks`. (test
   `tests/test_cluster_oidc.py` for the issuer, the Talos patch and the
   document; `scripts/cluster-oidc-render.sh --check` against the
   cluster, V2)
4. THE provider SHALL trust only client ID `sts.amazonaws.com`. (the
   `tofu` plan; `tests/test_cluster_oidc.py`)

## Requirement 2: The issuer moves without rejecting a token

**User story:** As the operator, I want the issuer change to break no pod
that talks to the Kubernetes API, so that it is a routine node apply.

#### Acceptance criteria

1. WHEN phase A is applied on a control plane THEN its kube-apiserver
   SHALL run with `--service-account-issuer` old then new, and keep
   signing with the old issuer. (live read: the static pod's arguments
   on each node, V3)
2. WHEN phase B is applied THEN the kube-apiserver SHALL run with new
   then old, and with `--service-account-jwks-uri=<new issuer>/openid/v1/jwks`.
   Its `/.well-known/openid-configuration` SHALL equal the published
   document. (live read, V4)
3. Phase B SHALL start only after phase A runs on all three control
   planes, so that no kube-apiserver rejects a token another one signed.
   (task order; V3 on all three before task 4 merges)
4. THE old issuer SHALL stay accepted with no end date, and
   `--api-audiences` SHALL stay `https://192.168.1.11:6443`. A projected
   token for `sts.amazonaws.com` SHALL therefore be refused by the
   Kubernetes API. (live read of the arguments, V4; a 10-minute
   `sts.amazonaws.com` token is not authenticated by a TokenReview, V8)
5. Neither phase SHALL reboot a node: the apply re-creates the
   kube-apiserver static pod only. (the `talosctl apply-config` output
   says "Applied configuration without a reboot"; node uptime in
   `node_boot_time_seconds` unchanged)
6. WHILE either phase rolls out THE workloads SHALL keep their API
   access. (`sum(increase(authentication_attempts{result="failure"}[15m]))`
   stays 0 after each node, as before the apply; no new firing alert 15
   minutes after each node, V5)

## Requirement 3: One role per consumer, bounded

**User story:** As the operator, I want each workload to get exactly the
permissions its key has today, and nothing a forged token could widen.

#### Acceptance criteria

1. THE provider SHALL be the only federated principal of every workload
   role; each role SHALL have one web-identity statement that requires
   `<provider>:aud = sts.amazonaws.com` and a `<provider>:sub` from the
   [role table](design.md#workload-roles), all under one operator.
   (test `tests/test_cluster_oidc.py` over `bootstrap/aws-backup/main.tf`,
   which fails on `StringEquals` and `StringLike` on `:sub` in one
   statement; the `tofu` plan)
2. Each workload role SHALL carry the same policy document as the user it
   replaces, moved and not rewritten. (test: the role and the user point
   at the same `aws_iam_policy_document` until the user is deleted)
3. Every workload role SHALL have the permissions boundary
   `homelab-workload-boundary`, defined in `bootstrap/github-oidc` (applied
   by hand), and the `tofu` apply role SHALL be able to create or change
   a `homelab-workload-*` role only with that boundary. (the apply role's
   policy; a role without the boundary is refused at apply)
4. THE boundary SHALL allow no more than the union of today's consumer
   policies, action by action as listed in
   [design, Boundary](design.md#boundary-and-the-apply-role): the backup
   bucket's object, multipart and listing actions, CloudWatch, Cost
   Explorer and CloudTrail reads. It SHALL allow no IAM, STS or KMS
   action. (test `tests/test_cluster_oidc.py`: every action of the four
   role policies is in the boundary, and the boundary has no other)
5. THE canary user SHALL keep its key, no policy and no role. (test
   `tests/test_canary_tokens.py`)

## Requirement 4: A token only where AWS is called

**User story:** As the operator, I want the token to exist only in the
containers that call AWS, so that the pod hardening rules still hold.

#### Acceptance criteria

1. EVERY pod that calls AWS SHALL get its token from a `projected`
   volume with one `serviceAccountToken` source (audience
   `sts.amazonaws.com`, `expirationSeconds: 3600`), with
   `AWS_ROLE_ARN` and `AWS_WEB_IDENTITY_TOKEN_FILE` set. No
   pod-identity webhook is installed. (test `tests/test_cluster_oidc.py`
   over `deploy/` and the CNPG Clusters)
2. THE pod SHALL keep `automountServiceAccountToken: false` where it has
   it today; CloudNativePG instance pods keep their own API token.
   (repo policy `pod-hardening`)
3. Each pod SHALL run as a ServiceAccount of its own (`s3-backup`,
   `s3-verify`, the exporters' and the CloudNativePG accounts). No
   workload role SHALL trust a `default` account. (test; the role table)
4. THE token path SHALL be `/var/run/secrets/sts.amazonaws.com/serviceaccount/token`
   (`/projected/sts.amazonaws.com/token` in CloudNativePG pods), outside
   the canary's watched path `/var/run/secrets/kubernetes.io/serviceaccount/`.
   No planted pod SHALL get a projected token. (test; `kubectl get pods -A
   -l homelab.lilalala.com/canary=plant` shows none of the consumers)
5. Kyverno and the network policies SHALL admit the change without a new
   PolicyException or rule: `projected` is an allowed volume type, and
   every consumer already reaches AWS through `world` on 443.
   (`scripts/ci/kyverno.sh` in `ci`; no `DROPPED` Hubble flow from a
   consumer after its migration)

## Requirement 5: Each consumer migrates with no gap in its backups

**User story:** As the operator, I want each consumer moved on its own and
proven before its key goes, so that a mistake costs one revert and never a
backup.

#### Acceptance criteria

1. Each consumer SHALL move in its own pull request, in the order of
   [tasks.md](tasks.md). Its key SHALL stay in its Secret, unused, so
   that a revert of that PR is the whole rollback. (the PR's
   `## Rollback`)
2. A consumer's key SHALL be retired only after 7 days with the role:
   every one of its targets fresh, its jobs without failure, and WAL
   archiving without failure on every CloudNativePG cluster. (the
   [7-day gate](design.md#the-7-day-gate) queries in the retire PR)
3. Retiring SHALL first deactivate the key and remove it from its sealed
   Secret, applied by the `tofu` workflow. Deleting the IAM user SHALL
   wait 7 more days and is applied by hand. (the `tofu` plan of the retire
   PR shows updates only; the delete is `scripts/tofu.sh
   bootstrap/aws-backup apply` by the operator)
4. WHEN every consumer is deleted THEN `bootstrap/aws-backup` SHALL create
   no `aws_iam_access_key` except the canary's, and no sealed Secret
   SHALL hold an AWS key except `platform/secrets/s3-backup-admin.sops.yaml`.
   (test `tests/test_cluster_oidc.py`; `ci/secret-rotation.tsv` rows)

## Requirement 6: A stale published key is caught before backups fail

**User story:** As the operator, I want to know when the cluster signs
with a key AWS does not know, so that I republish it before a backup
misses its window.

#### Acceptance criteria

1. `aws-cost-exporter` SHALL publish `aws_web_identity_key_published`.
   The value is 1 when its own projected token's `iss` equals the
   published issuer and its `kid` is in the published JWKS, and 0
   otherwise. It is checked every 6 hours and at start. (unit tests in
   `tests/test_aws_exporter.py`)
2. WHEN `aws_web_identity_key_published` is 0 for 30 minutes, or absent
   for 12 hours, THEN `WebIdentityKeyUnpublished` (`action: human`)
   SHALL fire, with a runbook that republishes the JWKS. (promtool test
   `tests/prometheus/web_identity_test.yaml`; the alert runbook)

## Requirement 7: Restores and recovery need no static key

**User story:** As the operator, I want to restore and rebuild without
the verifier key, so that removing it removes no way back.

#### Acceptance criteria

1. A restore by hand in the cluster (files or Postgres,
   [backups.md](../../../docs/backups.md#how-to-restore)) SHALL run in the
   namespace `restore-test` and get the verifier role through a projected
   token. (the rewritten runbook steps, rehearsed once in the docs task)
2. THE annual full read SHALL run on an EC2 instance with the instance
   profile `homelab-workload-verify`, without a key. (the runbook; the
   `tofu` plan shows the profile)
3. A rebuilt cluster SHALL reach AWS again:
   - with the same Talos secrets, it needs nothing;
   - with new secrets, it needs `scripts/cluster-oidc-render.sh`, one pull
     request and the workflow apply.

   (`docs/runbooks/cluster-oidc.md`)
4. `task backup:verify-barman` SHALL restore a Postgres cluster into
   `cnpg-restore-test` through the verify role, and no script SHALL
   read a key output of `bootstrap/aws-backup` once the users are
   deleted. (one `task backup:verify-barman` run with PASS before the
   retire task; `scripts/verify-barman-restore.sh` and its bash test)

## Requirement 8: The account ID stays out of git

**User story:** As the operator of a public repository, I want role ARNs
kept out of the tree like the account ID is today.

#### Acceptance criteria

1. `AWS_ROLE_ARN` SHALL live only in the sealed Secrets the consumers
   already read (`s3-backup`, `signoz-backup-s3`, `cnpg-backup-s3`,
   `aws-exporter`), never in a manifest. (test
   `tests/test_cluster_oidc.py`: no `arn:aws:iam::<12 digits>` in the
   tree other than AWS's documentation example `123456789012`)
2. `scripts/seal-role-arns.sh` SHALL set one `AWS_ROLE_ARN` per
   document from the account ID of the operator's AWS session or a
   hidden prompt, and SHALL refuse to write when any other key or value
   of a document would change; `scripts/seal-secrets-from-env.sh
   --force` SHALL skip these four files when they exist. (new bash
   tests `tests/bash/test_seal_role_arns.sh` and
   `tests/bash/test_seal_secrets_from_env.sh`: `--force` skips the four
   files when they exist and prints `seal-role-arns.sh`)

## Requirement 9: Documented

**User story:** As a newcomer, I want the docs to describe the identities
as they are.

#### Acceptance criteria

1. `docs/backups.md` (Credentials, How to restore, the annual read),
   `docs/secrets.md`, `docs/bootstrap.md` (modules, drift detection),
   `docs/talos.md`, `docs/observability.md` (aws-exporter),
   `docs/threat-model.md` and `docs/decisions.md` SHALL describe workload
   roles, not keys, once the last consumer is deleted. (repo policy link
   checks; the reviewer's read)
2. `docs/runbooks/cluster-oidc.md` SHALL cover republishing the JWKS, a
   rebuild with new Talos secrets and rolling back each phase. (the
   runbook)

## Out of scope

- OpenBao's KMS role: #713 adds its role and widens the boundary.
- Narrowing the `cnpg` role to one prefix per cluster: today's policy
  moves unchanged (Requirement 3.2). A narrower one is a new issue.
- Removing the old issuer from the accepted list.
- The `bootstrap/outside-probe` Lambda roles and the GitHub roles, which
  hold no static key.
- Static credentials of other providers (Cloudflare, TrueNAS,
  healthchecks.io): #715.
- `RESTIC_PASSWORD`, which encrypts the repositories and is not an AWS
  credential.

## Decided defaults

| Topic | Default | Reason |
| --- | --- | --- |
| Discovery host | S3 bucket `ned-si-homelab-cluster-oidc` in `eu-central-1`, objects managed by `bootstrap/cluster-oidc` | AWS fetches it without the house being up; two small objects cost nothing measurable ([design, Discovery](design.md#discovery-bucket)) |
| Issuer move | Two Talos phases, old issuer accepted for good | No kube-apiserver ever rejects a token another one signed ([design, Talos](design.md#talos-two-phases)) |
| Talos form | `KubeAPIServerConfig` `extraArgs` list in a control-plane patch | Talos merges `service-account-issuer` by overwrite; the base's `KubeAPIServerConfig` document rules out `cluster.apiServer`; `KubeServiceAccountConfig` would move the signing key out of the sealed cluster secrets |
| Pod wiring | Projected volume and two env variables per pod, no webhook | A few manifest lines; no new admission component |
| Roles | One per consumer, today's policy, under `homelab-workload-boundary` | The same reach as today, and a forged token cannot exceed the boundary |
| Role ARNs | Sealed in the consumers' existing Secrets by `scripts/seal-role-arns.sh` | The account ID stays out of the public tree; the per-namespace keys and restic passwords in `s3-backup` stay untouched |
| Order | backup-verify, the exporters, restic (mealie, then nine), CloudNativePG (seerr, keycloak, immich, then home, mealie and theater) | Read-only consumers prove each client first; one small consumer before each batch; the SSO and photo databases restart alone |
| Key retirement | 7 days green, deactivate, 7 days, delete by hand | Each step is reversible until the last; the workflow never destroys |
| Key check | In `aws-cost-exporter`, every 6 h | It already runs on that interval and holds a projected token; no new workload |
| Live windows | Talos, CloudNativePG and the restore rehearsal Monday to Friday 09:00-16:59 Zurich; restic and verify tasks Monday to Thursday; the exporter on a weekday | Node work, database restarts and restores with the operator around; a restic change is proven by the next nightly run on a weekday morning |
| Operator questions | None | Every choice is technical and decided here; the operator actions are in [tasks.md](tasks.md) |
