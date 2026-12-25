# Design: pod-aws-web-identity

## Overview

The kube-apiserver already signs a ServiceAccount token for every pod
that asks for one. This change makes AWS trust those tokens. The
apiservers sign with a public issuer, an S3 URL whose bucket serves the
two discovery documents. An IAM OIDC provider registers that issuer, and
one IAM role per consumer trusts that consumer's ServiceAccounts. Each
pod that calls AWS mounts a projected token for audience
`sts.amazonaws.com` and names its role in `AWS_ROLE_ARN`. The AWS SDK in
the pod calls `AssumeRoleWithWebIdentity` and refreshes the credentials
before they expire. After each consumer has run 7 days on its role, its
access key is deactivated, then deleted.

Technology, locked by this design:

- OpenTofu with the AWS provider 6.75.0, as pinned in
  `bootstrap/aws-backup/providers.tf`. A new root module
  `bootstrap/cluster-oidc`, applied by the `tofu` workflow.
- A Talos v1alpha1 control-plane patch.
- Kubernetes `projected` volumes; CloudNativePG's
  `projectedVolumeTemplate`; the Barman Cloud plugin's
  `inheritFromIAMRole`.
- The credential chains of restic 0.20.0 (minio-go), boto3 (the plugin's
  barman-cloud), aws-cli 2.44.7 and aws-sdk-go-v2 (YACE v0.69.0).
- Python standard library for `aws-cost-exporter`; pytest and promtool
  for the checks.

## Consumers

Read 2026-12-23 in `bootstrap/aws-backup/main.tf`, the sealed files
(names and keys only, `yq` over the unencrypted metadata) and the
manifests.

| IAM user | Sealed in | Secret, namespaces | Clients |
| --- | --- | --- | --- |
| `ned-si-homelab-backups-restic-<ns>`, one per `local.restic_writers` key: books, evcc, home, immich, mealie, monitoring, paperless, signoz, syncthing, theater | `platform/secrets/s3-backup.sops.yaml`; signoz's in `platform/secrets/signoz-backup-s3.sops.yaml` | `s3-backup` in each of the ten, read with `envFrom` | restic 0.20.0 CronJobs in `apps/*/backup*.yaml`, `platform/kube-prometheus-stack/routes/grafana-backup.yaml`, `platform/signoz/resources/backup.yaml` |
| `ned-si-homelab-backups-cnpg` | `platform/secrets/cnpg-backup-s3.sops.yaml` | `cnpg-backup-s3` in home, immich, keycloak, mealie, seerr, theater | the `plugin-barman-cloud` v0.16.0 sidecar of 9 CloudNativePG clusters, through ObjectStore `cnpg-backup` (one per namespace) |
| `ned-si-homelab-backups-verifier` | `platform/secrets/s3-backup.sops.yaml` | `s3-backup` in backup-verify | restic in `restore-files.yaml` and `restore-paperless.yaml`; aws-cli 2.44.7 in the `test` container of `lock-test.yaml`; the plugin sidecar of the `bv-<cluster>` restore Clusters (ObjectStore `verify-source`); `scripts/verify-barman-restore.sh` (`task backup:verify-barman`), which copies the key into the scratch namespace `cnpg-restore-test`; by hand, the restores and the annual read of [backups.md](../../../docs/backups.md#how-to-restore) |
| `homelab-metrics-reader` | `platform/secrets/aws-exporter.sops.yaml` | `aws-exporter` in monitoring | YACE v0.69.0 (chart 0.52.0, ServiceAccount `yace`), `aws-cost-exporter` (ServiceAccount `aws-cost-exporter`; it signs SigV4 itself) |
| `ned-si-homelab-backups-admin` (canary) | `platform/secrets/s3-backup-admin.sops.yaml` | `s3-backup-admin` in backup-verify | none: a decoy, unchanged |

Four sealed files hold consumer keys: `s3-backup`, `signoz-backup-s3`,
`cnpg-backup-s3` and `aws-exporter`. `s3-backup` has ten copies:
the nine writer namespaces other than signoz, and backup-verify. Each
writer copy holds its own key and its own `RESTIC_PASSWORD`, sealed by
`scripts/restic-rekey.sh` (assessment P6), so
`scripts/seal-secrets-from-env.sh`, which writes one value per
placeholder per file, cannot re-seal it.

Three operator scripts read the verifier or writer keys from the
`bootstrap/aws-backup` outputs: `scripts/verify-barman-restore.sh`
(`verify_access_key_id`, `verify_secret_access_key`),
`scripts/restic-rekey.sh` (`restic_access_keys`) and
`scripts/secrets-inventory.sh` (lists all three).

## Discovery bucket

Decision: a new root module `bootstrap/cluster-oidc` with its own state
key `bootstrap/cluster-oidc/terraform.tfstate`. It holds:

- `aws_s3_bucket` `ned-si-homelab-cluster-oidc` in `eu-central-1`, with
  versioning, SSE-S3 and the tags of the other buckets. Bucket names are
  global; if the name is taken, the task picks
  `ned-si-homelab-cluster-oidc-<n>`, and the issuer follows it.
- A public access block with `block_public_acls`, `ignore_public_acls`
  on, and `block_public_policy`, `restrict_public_buckets` off. Without
  the last two, the policy below could not be public.
- A bucket policy:
  - `s3:GetObject` for `*` on the two object ARNs only;
  - deny everything when `aws:SecureTransport` is false;
  - deny `s3:PutObject`, `s3:DeleteObject` and `s3:PutBucketPolicy` to
    every principal but the `tofu` apply role, like
    `RetentionRulesFromCiOnly` in `bootstrap/aws-backup`.

  Listing stays private, so the bucket root answers 403.
- Two `aws_s3_object`s, `content_type = "application/json"`, content
  from `openid-configuration.json` and `jwks.json` in the module:
  - `.well-known/openid-configuration`: `{"issuer":"<new issuer>","jwks_uri":"<new issuer>/openid/v1/jwks","response_types_supported":["id_token"],"subject_types_supported":["public"],"id_token_signing_alg_values_supported":["RS256"]}`,
    the shape the kube-apiserver serves today;
  - `openid/v1/jwks`: the cluster's `/openid/v1/jwks`, one RSA key today.
- `aws_iam_openid_connect_provider` with `url = <new issuer>` and
  `client_id_list = ["sts.amazonaws.com"]`, and no `thumbprint_list`.
  For an issuer whose certificate chains to a public CA, which S3's
  does, IAM validates with its own CA library.
- Output: the provider ARN (sensitive: it holds the account ID).

Account-level S3 Block Public Access could refuse the public policy.
Agents have no AWS access, so nobody read that setting for this spec.
Task 2's first `tofu` plan and apply show it. If the account blocks
public policies, the operator lifts only `BlockPublicPolicy` and
`RestrictPublicBuckets` at account level, and the bucket-level block
keeps every other bucket private.

`scripts/cluster-oidc-render.sh` writes both files. It reads
`/openid/v1/jwks` from the cluster (any ServiceAccount may, through the
default `system:service-account-issuer-discovery` binding; the agents'
read-only kubeconfig works) and fixes the issuer string. `--check`
compares the files with the cluster and with the public URLs, and exits
non-zero on a difference.

The JWKS is a public key; it is public by design. Committing it puts a
key change through review and the daily drift correction.

Rejected:

- Serving discovery from the cluster's Gateway: AWS would then depend on
  the house's uplink, the Gateway and a public route to the apiserver.
- CloudFront in front of the bucket: a distribution, a certificate and
  an origin access policy for two small files.
- Objects uploaded by a script with no state: no drift detection, no
  review of a key change.
- Putting the bucket in `bootstrap/aws-backup`: that module's state holds
  the backup keys, and a bucket that is public by design is better apart
  from the backup bucket.

## Talos: two phases

Talos 1.14 builds `--service-account-issuer` from the cluster's
`IssuerURL` (the endpoint, `https://192.168.1.11:6443`). It has no merge
policy for that flag or for `--service-account-jwks-uri`, so the
`extraArgs` of the `KubeAPIServerConfig` document overwrite them, and an
extra argument takes a list. Sources: `control_plane_final.go` and the
`meta.Args` decoder test at `release-1.14`, read 2026-12-23.
`--api-audiences` is left alone, and stays the old issuer.

A new patch `talos/patches/controlplane-sa-issuer.yaml` is listed under
`controlPlane.patches` in `talos/talconfig.yaml`.

Phase A (task 3), accept the new issuer:

```yaml
apiVersion: v1alpha1
kind: KubeAPIServerConfig
extraArgs:
  service-account-issuer:
    - https://192.168.1.11:6443
    - https://ned-si-homelab-cluster-oidc.s3.eu-central-1.amazonaws.com
```

Phase B (task 4), sign with it:

```yaml
apiVersion: v1alpha1
kind: KubeAPIServerConfig
extraArgs:
  service-account-issuer:
    - https://ned-si-homelab-cluster-oidc.s3.eu-central-1.amazonaws.com
    - https://192.168.1.11:6443
  service-account-jwks-uri: https://ned-si-homelab-cluster-oidc.s3.eu-central-1.amazonaws.com/openid/v1/jwks
```

Why two phases: kubelets and in-cluster clients reach whichever
kube-apiserver KubePrism or the `kubernetes` Service picks. If one node
signed with the new issuer while another accepted only the old one,
tokens would fail at random during the rollout. Phase A makes all three
accept both issuers before any of them signs with the new one.

The old issuer stays accepted with no end date. kubelets refresh the
standard tokens every hour, but a client may cache one, and removing
the issuer buys nothing. Existing legacy token Secrets, the canary
decoy's included, carry the issuer `kubernetes/serviceaccount` and are
checked by the legacy authenticator, so neither phase affects them.

The signing key does not change: it is `.cluster.serviceAccount` in the
sealed `talos/talsecret.sops.yaml`. So the key ID in the JWKS stays the
same across both phases.

Apply: one control plane at a time, `homelab-cp-1` (192.168.1.247),
`homelab-cp-2` (.238), then `homelab-cp-3` (.239), with
`task talos:apply -- <node>` (a talconfig hostname or IP). Each one is cordoned and later uncordoned,
as [talos.md](../../../docs/talos.md#commands) asks. A
`KubeAPIServerConfig` change applies without a reboot; Talos re-creates
the static pod. The next node starts after `kubectl get --raw /readyz` returns `ok` and V3
or V4 holds on the node just applied.

`scripts/talos-genconfig.sh` applies the document with talosctl, like
`talos-api-access.yaml`; the task's `task talos:genconfig` and
`scripts/ci/talos-validate.sh` check the list form.

Rejected:

- `KubeServiceAccountConfig`: it carries the signing private key, and
  conflicts with `.cluster.serviceAccount` in v1alpha1 (its
  `V1Alpha1ConflictValidate`). The key would leave the sealed cluster
  secrets for a patch.
- `cluster.apiServer.extraArgs` in v1alpha1: the base carries a
  `KubeAPIServerConfig` document, and `talosctl validate --mode metal`
  refuses both ("kube-apiserver config is already set in v1alpha1 config
  (.cluster.apiServer)", rendered with `scripts/talos-genconfig.sh` and
  throwaway secrets on 2026-12-25). The patch merges into that document
  next to its `image` instead.
- Changing the cluster endpoint: the endpoint is the API VIP that every
  node and kubeconfig uses.
- One phase: a token signed by an applied node would be refused by the
  unapplied ones.

## Workload roles

In `bootstrap/aws-backup`, beside the policies they reuse. The provider
ARN is built from the account ID and the issuer host, like
`ci_apply_role_arn`, so the module reads no other state.

Every role has exactly one web-identity statement:
`sts:AssumeRoleWithWebIdentity` for `Federated = <provider ARN>`, with
`StringEquals <host>:aud = sts.amazonaws.com`, and all its `sub` values
in one list under one operator. IAM ANDs the operators of a statement,
so a `sub` split between `StringEquals` and `StringLike` would match
nothing. The roles without a wildcard use `StringEquals`; the verify
role uses `StringLike` for its whole list (a literal is a valid
`StringLike` pattern). `tests/test_cluster_oidc.py` fails on a
statement that has both operators on `:sub`.

| Role | Replaces | `sub` list (`system:serviceaccount:` omitted) | Operator | Policy document |
| --- | --- | --- | --- | --- |
| `homelab-workload-restic-<ns>`, the ten writers | `ned-si-homelab-backups-restic-<ns>` | `<ns>:s3-backup` | `StringEquals` | `restic[<ns>]` |
| `homelab-workload-cnpg` | `ned-si-homelab-backups-cnpg` | `home:home-assistant-postgresql`, `immich:immich-db`, `keycloak:keycloak-db`, `mealie:mealie-postgresql`, `seerr:seerr-postgresql`, `theater:lidarr-postgresql`, `theater:prowlarr-postgresql`, `theater:radarr-postgresql`, `theater:sonarr-postgresql` (CloudNativePG names each instance's ServiceAccount after its cluster) | `StringEquals` | `cnpg` |
| `homelab-workload-verify` | `ned-si-homelab-backups-verifier` | `backup-verify:s3-verify`, `backup-verify:bv-*` (the restore Clusters), `restore-test:s3-restore` (restores by hand), `cnpg-restore-test:restore-*` (`task backup:verify-barman`'s Cluster `restore-<cluster>`) | `StringLike` | `verify` |
| `homelab-workload-metrics` | `homelab-metrics-reader` | `monitoring:aws-cost-exporter`, `monitoring:yace` | `StringEquals` | `metrics` |

The verify role has a second statement, separate from the web-identity
one, that trusts `ec2.amazonaws.com` for the instance profile
`homelab-workload-verify`.

Each role has `max_session_duration = 3600` and the boundary
`homelab-workload-boundary`. The SDKs refresh credentials before they
expire: minio-go's IAM provider, botocore's refreshable credentials,
aws-sdk-go-v2's cache, and the exporter's own cache. So a restic run
longer than an hour keeps working.

A new cluster in a namespace, or a renamed one, adds its `sub` here. Task
5 adds the check that keeps the list complete: `tests/test_cluster_oidc.py`
compares the cnpg `sub` list with the Clusters in `apps/` and `platform/`.

Rejected:

- One role for all restic writers: it would undo the per-namespace
  scoping of assessment finding P6.
- A wildcard `sub` for the CNPG clusters: a new pod in a backed-up
  namespace could then read every database's archive.

## Boundary and the apply role

In `bootstrap/github-oidc`, applied by hand by the operator, like
`probe_boundary`:

- `aws_iam_policy` `homelab-workload-boundary` allows the union of
  today's four consumer policies (`bootstrap/aws-backup/main.tf`), and
  nothing else:
  - on `<bucket>/*`: `s3:GetObject`, `s3:GetObjectVersion`,
    `s3:PutObject`, `s3:DeleteObject`, `s3:AbortMultipartUpload`,
    `s3:ListMultipartUploadParts`;
  - on `<bucket>/_lock-test/*` only: `s3:DeleteObjectVersion`, so that
    the bucket policy stays what the lock test tests;
  - on the bucket: `s3:ListBucket`, `s3:GetBucketLocation`,
    `s3:ListBucketMultipartUploads`, `s3:GetBucketPolicy`;
  - on `*`: `cloudwatch:GetMetricData`, `cloudwatch:GetMetricStatistics`,
    `cloudwatch:ListMetrics`, `tag:GetResources`,
    `ce:GetCostAndUsage`, `ce:GetCostForecast`,
    `cloudtrail:LookupEvents` and `account:ListRegions`.

  It allows nothing in IAM, STS or KMS. `tests/test_cluster_oidc.py`
  checks that every action of the four role policies is in this list.
- The apply role gains:
  - `iam:CreateRole`, `iam:PutRolePolicy`, `iam:PutRolePermissionsBoundary`
    on `role/homelab-workload-*`, only with
    `iam:PermissionsBoundary = homelab-workload-boundary` (the
    `ProbeRolesBounded` pattern);
  - the role reads and `iam:UpdateAssumeRolePolicy` and `iam:TagRole`;
  - `iam:CreateInstanceProfile`, `iam:AddRoleToInstanceProfile`,
    `iam:GetInstanceProfile` and `iam:TagInstanceProfile` on
    `instance-profile/homelab-workload-verify`, and `iam:PassRole` on
    `role/homelab-workload-verify` only, without an
    `iam:PassedToService` condition: `AddRoleToInstanceProfile` checks
    `iam:PassRole` with no receiving service, so the condition could
    refuse the apply, and the role is bounded;
  - for `bootstrap/cluster-oidc`: create and configure that bucket,
    `s3:PutObject` on its two keys, `iam:CreateOpenIDConnectProvider`,
    `iam:GetOpenIDConnectProvider`, `iam:TagOpenIDConnectProvider` and
    `iam:UpdateOpenIDConnectProviderThumbprint` on that provider's ARN,
    and its state and lock objects;
  - `iam:UpdateAccessKey` on the backup users, for retiring the keys.

  It gets no delete action, as today.
- The plan role gains reads of the same resources and the new state key.
- `.github/workflows/tofu.yaml` plans and applies `bootstrap/cluster-oidc`
  like `bootstrap/outside-probe`, with the same destroy guard.

Why the workflow may write the JWKS: whoever controls the published key
can mint tokens for every workload role. The boundary caps what those
tokens reach at the backup bucket and the metrics reads. The apply role
already reaches as much today, through `iam:CreateAccessKey` on the
backup users. The boundary lives in the hand-applied module, so the
apply role cannot widen it.

Rejected:

- `bootstrap/cluster-oidc` plan-only and applied by hand: a key
  republish would wait for the operator, and drift would stay
  uncorrected.
- No boundary: a forged token, or a bad role policy merged through CI,
  could reach anything the policy names.

## Role ARNs and the account ID

The repository never shows the account ID: the workflow masks it. A role
ARN contains it, so `AWS_ROLE_ARN` is a key in each consumer's existing
sealed Secret: `s3-backup` (its ten copies), `signoz-backup-s3`,
`cnpg-backup-s3` and `aws-exporter`. The ARNs only name the roles. A
role trusts only its token, so the value grants nothing.

A new script, `scripts/seal-role-arns.sh` (task 5), writes them, with
its bash test `tests/bash/test_seal_role_arns.sh` (a throwaway age key,
like `test_canary_aws_seal.sh`):

- It takes the account ID from the operator's AWS session
  (`aws sts get-caller-identity --query Account --output text`), or
  from a `read -rs` prompt; never from git or `secrets.local.env`.
- For each of the four files, it runs `sops decrypt` into a
  `mktemp -d` directory (mode 600, removed on exit), and `yq` sets
  `stringData.AWS_ROLE_ARN` per document from its namespace:
  `homelab-workload-restic-<ns>` for the writer namespaces,
  `homelab-workload-verify` for backup-verify, `homelab-workload-cnpg`
  for `cnpg-backup-s3`, `homelab-workload-metrics` for `aws-exporter`.
  Then `sops encrypt --in-place`.
- Before it writes, it compares the key set and a hash of every other
  value of each document with the result, and refuses on any
  difference. It prints no value.
- `--drop-keys` (task 14) deletes `ACCESS_KEY_ID`, `ACCESS_SECRET_KEY`,
  `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` (`access_key`,
  `secret_key` in `aws-exporter`) the same way, under the same check.
  It needs no AWS session.

The four `.example` files get an `AWS_ROLE_ARN` placeholder that only
`seal-role-arns.sh` fills. `scripts/seal-secrets-from-env.sh` keeps
sealing them from scratch, but task 5 makes its `--force` skip the
four files when they exist, with a message naming `seal-role-arns.sh`.
Today only a comment in `restic-rekey.sh` guards `s3-backup` against
that re-seal.

Rejected:

- Plain ARNs in manifests: the account ID in a public tree.
- A ConfigMap generated in the cluster: no source in git.
- `AWS_ACCOUNT_ID` in `secrets.local.env` and
  `seal-secrets-from-env.sh`: that script rebuilds each file from its
  `.example` with one value per placeholder, so it would put one key and
  one `RESTIC_PASSWORD` into every namespace of `s3-backup`, and it
  cannot write a different ARN per document.

## Pods

Common: a `projected` volume `aws-token` with one source:

```yaml
serviceAccountToken:
  audience: sts.amazonaws.com
  expirationSeconds: 3600
  path: token
```

It is mounted read-only at `/var/run/secrets/sts.amazonaws.com/serviceaccount`.
The pod sets
`AWS_WEB_IDENTITY_TOKEN_FILE=/var/run/secrets/sts.amazonaws.com/serviceaccount/token`,
`AWS_ROLE_ARN` from the Secret, and `AWS_ROLE_SESSION_NAME=<pod's
workload name>` so that CloudTrail names the caller. The pod keeps
`automountServiceAccountToken: false`, so it has no API token. The
projected token cannot call the Kubernetes API, since its audience is
not in `--api-audiences`. Kyverno's restricted `restrict-volume-types`
allows `projected`.

The volume is mounted, and the env set, only in the containers that call
AWS: `restic` (not the `dump` init container of the app backups), the
lock test's `test` container, YACE and `aws-cost-exporter`.
CloudNativePG mounts it in `postgres`, and the plugin copies it to its
sidecar.

Per client:

- **restic** (minio-go): the CronJobs drop `envFrom` of `s3-backup` for
  explicit `env`: `RESTIC_PASSWORD`, `AWS_DEFAULT_REGION` and
  `AWS_ROLE_ARN` from `secretKeyRef`. Otherwise the Secret's
  `AWS_ACCESS_KEY_ID` would reach the env, and minio-go's chain takes
  environment keys before web identity. This also lets the key stay in
  the Secret for the rollback. Each namespace gets a ServiceAccount
  `s3-backup` with `automountServiceAccountToken: false`, and no
  binding, as `pod-hardening` allows. The NAS-only jobs (the Immich NAS
  repository) are untouched.
- **aws-cli** (lock test): the same wiring; the pod moves from
  `backup-verify` to `s3-verify`, since the lock test does not call the
  Kubernetes API.
- **Barman Cloud plugin** (boto3): each CloudNativePG `Cluster` gets
  `spec.projectedVolumeTemplate` with the source above at path
  `sts.amazonaws.com/token`. CloudNativePG mounts it at `/projected` in
  the `postgres` container. The plugin copies every mount of that
  container into its sidecar (`injectPluginSidecarPodSpec` at v0.16.0,
  read 2026-12-23). Each ObjectStore replaces `accessKeyId` and
  `secretAccessKey` with `s3Credentials.inheritFromIAMRole: true`. It
  adds to `instanceSidecarConfiguration.env`:
  - `AWS_WEB_IDENTITY_TOKEN_FILE=/projected/sts.amazonaws.com/token`;
  - `AWS_ROLE_ARN` from `cnpg-backup-s3`;
  - `AWS_DEFAULT_REGION`, as today.

  A change to a Cluster's pod template restarts its single instance;
  hence the window and the silence. `verify-postgres.sh` renders the
  same template into each `bv-<cluster>`, and `verify-source` takes the
  same credentials block with the verify role.
  `scripts/verify-barman-restore.sh` does the same in
  `cnpg-restore-test`: ObjectStore `cnpg-restore` with
  `inheritFromIAMRole` and the sidecar env, the
  `projectedVolumeTemplate` on Cluster `restore-<cluster>`, and a
  scratch Secret `cnpg-restore-s3` that holds only `AWS_ROLE_ARN`,
  copied from `backup-verify/s3-backup`. It no longer reads a
  `bootstrap/aws-backup` output.
- **YACE** (aws-sdk-go-v2): chart values `extraVolumes`,
  `extraVolumeMounts` and `extraEnv`, and no `aws.secret`. The task
  confirms these keys in chart 0.52.0 before writing them.
- **aws-cost-exporter** (its own SigV4): when `AWS_ROLE_ARN` and the
  token file are set, it calls `AssumeRoleWithWebIdentity` on
  `https://sts.eu-central-1.amazonaws.com/`. That call is unsigned. It
  caches the credentials until 5 minutes before `Expiration`, and signs
  with `x-amz-security-token`. Otherwise it uses the static keys as
  today, so a revert is the rollback. `aws_exporter_configured` counts
  either form. Tests cover both paths and the refresh.

Network: every consumer already has egress to `world` on 443 (S3,
CloudTrail, Cost Explorer), and STS is the same rule. Each migration
task checks Hubble for `DROPPED` flows from the migrated pods. A drop
would be a policy gap to fix in that task.

Rejected:

- The `amazon-eks-pod-identity-webhook`: one more admission component in
  the path of every pod, its certificates and its upgrades, to write a
  few lines.
- IAM Roles Anywhere: a certificate authority and the credential helper
  binary in every image.
- The `default` ServiceAccount: every pod of the namespace would be
  trusted.

## Migration order

| Task | Consumer | Why there |
| --- | --- | --- |
| 6 | verifier | Read-only. Proves restic, aws-cli and the plugin, through a restore Cluster and `task backup:verify-barman`, before any writer moves |
| 7 | metrics reader | No backup at stake; proves YACE and the exporter's own STS call; adds the key check |
| 8 | restic `mealie` | One small namespace, one nightly run, before the others |
| 9 | restic: the other nine | Same change, proven by task 8 |
| 10 | cnpg `seerr` | One cluster, the least critical, restarted first |
| 11 | cnpg `keycloak` | SSO for every app: restarted alone, about a minute without login |
| 12 | cnpg `immich` | The photo library's database, restarted alone with the same image |
| 13 | cnpg: home, mealie, theater | Six clusters in three namespaces, restarted in one sync; see below |

One restart per PR for keycloak and immich keeps a failed restart to one
app. Auto-rollback reverts a sync degraded for 5 minutes, and its outage
guard skips when 3 or more apps fail within 10 minutes. In task 13 a
revert by auto-rollback is the accepted outcome: it puts the static key
path back, which is the rollback anyway. Each instance restart takes
about a minute.

Each PR body has `## Rollback`: the `git revert` of that PR. The key is
still in the Secret, so the revert restores the old path.

## The 7-day gate

A consumer is retired only after 7 days on its role. These queries,
with their results, go in the retire PR:

- restic: `min_over_time(slo:backup_fresh{kind="restic",namespace=~"<ns>"}[7d])`
  is 1 for every target, and
  `count(max_over_time(kube_job_failed{condition="true",namespace=~"<ns>"}[7d]) == 1)`
  returns no result. (`kube_job_failed` is a 0/1 gauge per Job, so
  `increase` over it counts nothing.)
- CloudNativePG: `min_over_time(slo:backup_fresh{kind="cnpg"}[7d])` is
  1, and
  `max_over_time(ALERTS{alertname="CNPGWALArchivingFailing",alertstate="firing"}[7d])`
  returns nothing. Both run with the agents' Prometheus access; the
  read-only kubeconfig cannot read `clusters.postgresql.cnpg.io`.
- verifier:
  - `backup_verify_last_success_timestamp_seconds` for `restic` and
    `postgres` advanced within the 7 days;
  - for `restic-data` (monthly slice) and `paperless-restore` (day 3 of
    the month), which do not run in most 7-day windows,
    `max_over_time(backup_verify_last_success_timestamp_seconds{check=~"restic-data|paperless-restore"}[<days since task 6>d])`
    is above task 6's merge time, from task 6's manual Jobs;
  - one `task backup:verify-barman` run with PASS since task 6;
  - `max_over_time(ALERTS{alertname="BackupLockBroken",alertstate="firing"}[7d])`
    returns nothing.
- metrics reader: `min_over_time(aws_exporter_source_up[7d])` is 1 for
  every source, and `CanaryDetectionBlind` did not fire.

## Retire and delete

- Retire (task 14, once all four consumers pass the gate):
  - the key fields leave the sealed Secrets, through
    `scripts/seal-role-arns.sh --drop-keys`:
    - `ACCESS_KEY_ID`, `ACCESS_SECRET_KEY`, `AWS_ACCESS_KEY_ID` and
      `AWS_SECRET_ACCESS_KEY` from every `s3-backup` copy in
      `s3-backup.sops.yaml` and from `signoz-backup-s3.sops.yaml`,
      which keep `RESTIC_PASSWORD`, `AWS_DEFAULT_REGION` and
      `AWS_ROLE_ARN`;
    - the keys from `cnpg-backup-s3` and `aws-exporter`, which keep
      `AWS_ROLE_ARN`;
  - every consumer's `aws_iam_access_key` gets `status = "Inactive"`.

  The workflow applies an update, not a destroy. A key that is still
  used somewhere shows up as an `InvalidClientTokenId` failure and
  pages through the existing backup alerts; reactivating is a one-line
  revert.
- Delete (task 15, 7 days after task 14): the PR removes:
  - the users, keys, user policies, the outputs and the `next_steps`
    text in `bootstrap/aws-backup/`;
  - the key placeholders of the four files in
    `scripts/seal-secrets-from-env.sh`;
  - `scripts/restic-rekey.sh`, whose one-off re-key is done (P6 fixed
    2026-11-13) and which cannot run without the writer keys;
  - the three key rows of `scripts/secrets-inventory.sh` (writers, which
    name `restic-rekey.sh`, and the verifier's two);
  - the classes in `ci/secret-rotation.tsv` that described AWS keys.

  Every sealed file keeps its row (`secret_rotation.py coverage`).
  `aws-exporter` and `cnpg-backup-s3` then hold only an ARN and become
  `static`. `s3-backup` and `signoz-backup-s3` keep `RESTIC_PASSWORD`,
  a password, and become `credential` (365 days), as `signoz-backup-s3`
  is today. The `tofu` workflow refuses the destroy, so the operator
  applies it by hand with `scripts/tofu.sh bootstrap/aws-backup apply`
  after the merge. The canary user and key stay.

## Key publication check

`aws-cost-exporter` already wakes every 6 hours. It reads its own
projected token (header `kid`, claim `iss`, no signature check: the
apiserver signed it) and fetches the two public objects without
credentials. It then sets `aws_web_identity_key_published` to 1 or 0.
Rule `WebIdentityKeyUnpublished`, in a new
`platform/kube-prometheus-stack/routes/web-identity-alerts.yaml`, fires
when the metric is 0 for 30 minutes, or absent for 12 hours. Its labels are `severity: warning` and `action: human`, with
runbook `docs/runbooks/alerts/WebIdentityKeyUnpublished.md`. The key
changes only when the cluster secrets are regenerated, so the alert
should never fire in normal operation. When it does, every AWS consumer
fails at its next token refresh.

Rejected:

- A weekly CronJob comparing `/openid/v1/jwks` with the bucket: a new
  workload with an API token, and a week of blindness.
- A GitHub check: the workflows have no cluster credentials, by decision
  ([decisions.md](../../../docs/decisions.md#drift-detection-without-cluster-credentials-in-github)).

## Restores and recovery

- Restore by hand in the cluster: the runbook creates namespace
  `restore-test` (as today), a ServiceAccount `s3-restore` there and
  the projected volume. It also creates a Secret with `RESTIC_PASSWORD`
  and `AWS_ROLE_ARN`, typed at the prompt like today's key. The verify
  role trusts `restore-test:s3-restore` only, so the namespace's
  `default` account gets nothing (Requirement 4.3).
- Postgres restore check: `task backup:verify-barman -- <ns> <cluster>`
  restores into `cnpg-restore-test` through the verify role
  ([Pods](#pods)); the role trusts `cnpg-restore-test:restore-*`.
- Annual full read: launch the EC2 instance with the instance profile
  `homelab-workload-verify`. The SDK reads instance metadata, and no key
  is typed. Rejected: the operator's own `aws login` session on the
  instance (an admin credential on a throwaway host); keeping the
  verifier key for it (the static key this spec removes).
- Rebuild with the same Talos secrets: the signing key and the issuer
  are the same, so AWS works as soon as the pods run.
- Rebuild with new Talos secrets: run `scripts/cluster-oidc-render.sh`,
  open a PR, merge, and the workflow applies. Until then, every consumer
  fails. If the cluster is gone, the operator's own AWS sign-in reads
  the bucket. `docs/runbooks/cluster-oidc.md` holds the steps.

## Canary

The `pod-token` plants are app pods (`immich-server`, `mealie`,
`paperless`, `calibre-web`, `audiobookshelf`, `home-assistant`,
`jellyfin`, `plex`, `seerr`). The consumers are backup jobs, database
instances and exporters, so none is planted. The new token path lies
outside the one Tetragon policy `homelab-canary-files` watches. The
`aws-key` canary is untouched: same user, same key, same CloudTrail
loop, which now runs under the metrics role. `tests/test_canary_tokens.py`
still fails on anything attached to the decoy user.

## Docs

The docs move with the last change (task 16):

- `docs/backups.md`: Credentials table, Before you start, Restore a
  Postgres cluster from S3, the annual read and Setting it up from
  scratch.
- `docs/secrets.md`: the layout, the rotation table and Rotating a
  credential.
- `docs/bootstrap.md`: the module list and Drift detection.
- `docs/talos.md`: Machine config, the two issuer flags.
- `docs/observability.md`: aws-exporter credentials.
- `docs/threat-model.md`: the stolen-Secret row; a token works only
  from the cluster and for an hour.
- The CNPG and lock-test alert runbooks that name the key Secrets.
- `docs/runbooks/cluster-oidc.md`.
- The decision record in `docs/decisions.md`.

## Verification

| ID | Check | Expected |
| --- | --- | --- |
| V1 | `curl -s -m 10 -o /dev/null -w '%{http_code}\n'` on `https://<bucket host>/.well-known/openid-configuration`, `.../openid/v1/jwks`, `https://<bucket host>/` and `http://<bucket host>/.well-known/openid-configuration` | `200`, `200`, `403`, `403` |
| V2 | `scripts/cluster-oidc-render.sh --check` | exit 0: the files equal the cluster's JWKS and the public objects |
| V3 | `kubectl -n kube-system get pod kube-apiserver-homelab-cp-<n> -o jsonpath='{.spec.containers[0].command}'` | phase A: `--service-account-issuer=https://192.168.1.11:6443` then the new issuer; `--api-audiences=https://192.168.1.11:6443` |
| V4 | V3 after phase B, and `kubectl get --raw /.well-known/openid-configuration \| jq -S .` against `jq -S . bootstrap/cluster-oidc/openid-configuration.json` | new issuer first, `--service-account-jwks-uri` set; the documents are equal |
| V5 | After each node: `kubectl get --raw /readyz`; `sum(increase(authentication_attempts{result="failure"}[15m]))`; `ALERTS{alertstate="firing"}` | `ok`; 0, or what it was before; the same alerts as before the apply |
| V6 | After a consumer's first run on its role: the job's log and the Hubble flows of its pod | restic `snapshot ... saved` or the check's success line; barman `WAL archived`; no `AccessDenied`, no `DROPPED` |
| V7 | `aws_web_identity_key_published` | 1 |
| V8 | After phase B on the last node, with the admin kubeconfig: a TokenReview of a 10-minute `sts.amazonaws.com` token (commands below; the token is never printed, it expires in 10 minutes) | `authenticated` is `null` or `false`, and `error` names an invalid audience |

V8 submits the token on stdin, so it is in no argv. A TokenReview tests
the token alone: `kubectl --token` would also send the admin
kubeconfig's client certificate, which the API server accepts first.

```sh
t=$(kubectl -n backup-verify create token default --audience sts.amazonaws.com --duration 10m)
printf '{"apiVersion":"authentication.k8s.io/v1","kind":"TokenReview","spec":{"token":"%s"}}' "$t" \
  | kubectl create --raw /apis/authentication.k8s.io/v1/tokenreviews -f - \
  | jq -c '{authenticated: .status.authenticated, error: .status.error}'
unset t
```

## Rollback of each live step

| Step | Rollback |
| --- | --- |
| Task 2, the bucket and provider | Nothing trusts them yet; revert the PR. The workflow does not destroy, so the operator deletes, in this order, the bucket policy (`aws s3api delete-bucket-policy`, which the policy does not deny), the two objects and their versions, the bucket, then the provider |
| Task 3, phase A | Revert the patch, `task talos:apply -- <node>` per node; no token carries the new issuer yet |
| Task 4, phase B | Swap the list back to old-then-new and re-apply per node. Tokens signed with the new issuer stay valid, since it is still accepted. Migrated consumers then fail at STS until their own revert, so phase B is rolled back only before task 6, or together with the consumer reverts |
| Task 5, the roles and ARNs | Revert; nothing uses them |
| Tasks 6-13, a consumer | `git revert` of its PR; its key is still in the Secret and active |
| Task 14, retire | Revert: the keys are active and in the Secrets again |
| Task 15, delete | None: a new key would be a new `aws_iam_access_key` and a re-seal. That is why it waits 7 days after task 14 |
