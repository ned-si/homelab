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
| `ned-si-homelab-backups-verifier` | `platform/secrets/s3-backup.sops.yaml` | `s3-backup` in backup-verify | restic in `restore-files.yaml`, `restore-paperless.yaml`, the `report` container of `lock-test.yaml`; aws-cli 2.44.7 in `lock-test.yaml`; the plugin sidecar of the `bv-<cluster>` restore Clusters (ObjectStore `verify-source`); by hand, the restores and the annual read of [backups.md](../../../docs/backups.md#how-to-restore) |
| `homelab-metrics-reader` | `platform/secrets/aws-exporter.sops.yaml` | `aws-exporter` in monitoring | YACE v0.69.0 (chart 0.52.0, ServiceAccount `yace`), `aws-cost-exporter` (ServiceAccount `aws-cost-exporter`; it signs SigV4 itself) |
| `ned-si-homelab-backups-admin` (canary) | `platform/secrets/s3-backup-admin.sops.yaml` | `s3-backup-admin` in backup-verify | none: a decoy, unchanged |

Four sealed files hold consumer keys: `s3-backup`, `signoz-backup-s3`,
`cnpg-backup-s3` and `aws-exporter`. `s3-backup` has eleven copies:
the nine writer namespaces other than signoz, and backup-verify.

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
policy for that flag or for `--service-account-jwks-uri`, so
`cluster.apiServer.extraArgs` overwrites them, and an extra argument
takes a list. Sources: `control_plane_final.go` and the
`meta.Args` decoder test at `release-1.14`, read 2026-12-23.
`--api-audiences` is left alone, and stays the old issuer.

A new patch `talos/patches/controlplane-sa-issuer.yaml` is listed under
`controlPlane.patches` in `talos/talconfig.yaml`.

Phase A (task 3), accept the new issuer:

```yaml
cluster:
  apiServer:
    extraArgs:
      service-account-issuer:
        - https://192.168.1.11:6443
        - https://ned-si-homelab-cluster-oidc.s3.eu-central-1.amazonaws.com
```

Phase B (task 4), sign with it:

```yaml
cluster:
  apiServer:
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

Apply: one control plane at a time, cp-1, cp-2, then cp-3, with
`task talos:apply -- <node>`. Each one is cordoned and later uncordoned,
as [talos.md](../../../docs/talos.md#commands) asks. A `.cluster`
change applies without a reboot; Talos re-creates the static pod. The
next node starts after `kubectl get --raw /readyz` returns `ok` and V3
or V4 holds on the node just applied.

If talhelper 3.1.17's vendored machinery rejects the list form, the same
document goes to `talos/patches/talosctl/controlplane/` and is applied by
`scripts/talos-genconfig.sh`, like `talos-api-access.yaml`. The task's
`task talos:genconfig` and `scripts/ci/talos-validate.sh` decide.

Rejected:

- `KubeServiceAccountConfig`: it carries the signing private key, and
  conflicts with `.cluster.serviceAccount` in v1alpha1 (its
  `V1Alpha1ConflictValidate`). The key would leave the sealed cluster
  secrets for a patch.
- A `KubeAPIServerConfig` document: talhelper already renders
  `cluster.apiServer` (the cert SANs). One section is simpler than
  proving that two documents merge.
- Changing the cluster endpoint: the endpoint is the API VIP that every
  node and kubeconfig uses.
- One phase: a token signed by an applied node would be refused by the
  unapplied ones.

## Workload roles

In `bootstrap/aws-backup`, beside the policies they reuse. The provider
ARN is built from the account ID and the issuer host, like
`ci_apply_role_arn`, so the module reads no other state. Each trust
statement is `sts:AssumeRoleWithWebIdentity` for
`Federated = <provider ARN>`, with
`StringEquals <host>:aud = sts.amazonaws.com`. It adds `StringEquals`
(or `StringLike` where marked) on `<host>:sub`:

| Role | Replaces | `sub` (`system:serviceaccount:` omitted) | Policy document |
| --- | --- | --- | --- |
| `homelab-workload-restic-<ns>`, the ten writers | `ned-si-homelab-backups-restic-<ns>` | `<ns>:s3-backup` | `restic[<ns>]` |
| `homelab-workload-cnpg` | `ned-si-homelab-backups-cnpg` | `home:home-assistant-postgresql`, `immich:immich-db`, `keycloak:keycloak-db`, `mealie:mealie-postgresql`, `seerr:seerr-postgresql`, `theater:lidarr-postgresql`, `theater:prowlarr-postgresql`, `theater:radarr-postgresql`, `theater:sonarr-postgresql` (CloudNativePG names each instance's ServiceAccount after its cluster) | `cnpg` |
| `homelab-workload-verify` | `ned-si-homelab-backups-verifier` | `backup-verify:s3-verify`; `StringLike` `backup-verify:bv-*` (the restore Clusters) and `restore-test:*` (restores by hand). A second statement trusts `ec2.amazonaws.com`, for the instance profile `homelab-workload-verify` | `verify` |
| `homelab-workload-metrics` | `homelab-metrics-reader` | `monitoring:aws-cost-exporter`, `monitoring:yace` | `metrics` |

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

- `aws_iam_policy` `homelab-workload-boundary` allows:
  - the backup bucket's object actions, including `s3:GetObjectVersion`;
  - `s3:DeleteObjectVersion` on `_lock-test/*` only, so that the bucket
    policy stays what the lock test tests;
  - `s3:ListBucket`, `s3:GetBucketLocation`,
    `s3:ListBucketMultipartUploads` and `s3:GetBucketPolicy` on the
    bucket;
  - `cloudwatch:GetMetricData`, `cloudwatch:GetMetricStatistics`,
    `cloudwatch:ListMetrics`, `tag:GetResources`,
    `ce:GetCostAndUsage`, `ce:GetCostForecast`,
    `cloudtrail:LookupEvents` and `account:ListRegions`.

  It allows nothing in IAM, STS or KMS.
- The apply role gains:
  - `iam:CreateRole`, `iam:PutRolePolicy`, `iam:PutRolePermissionsBoundary`
    on `role/homelab-workload-*`, only with
    `iam:PermissionsBoundary = homelab-workload-boundary` (the
    `ProbeRolesBounded` pattern);
  - the role reads and `iam:UpdateAssumeRolePolicy` and `iam:TagRole`;
  - `iam:CreateInstanceProfile`, `iam:AddRoleToInstanceProfile`,
    `iam:GetInstanceProfile` and `iam:TagInstanceProfile` on
    `instance-profile/homelab-workload-verify`, with `iam:PassRole` of
    that role to `ec2.amazonaws.com` only;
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
sealed Secret: `s3-backup` (its eleven copies and signoz's),
`cnpg-backup-s3` and `aws-exporter`. The operator adds `AWS_ACCOUNT_ID`
to `secrets.local.env` once; `scripts/seal-secrets-from-env.sh` composes
`arn:aws:iam::<id>:role/homelab-workload-<consumer>` and re-seals the
files (task 5). The ARNs only name the roles. A role trusts only its
token, so the value grants nothing.

Rejected: plain ARNs in manifests (the account ID in a public tree); a
ConfigMap generated in the cluster (no source in git).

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
| 6 | verifier | Read-only. Proves restic, aws-cli and the plugin, through a restore Cluster, before any writer moves |
| 7 | metrics reader | No backup at stake; proves YACE and the exporter's own STS call; adds the key check |
| 8 | restic `mealie` | One small namespace, one nightly run, before the others |
| 9 | restic: the other nine | Same change, proven by task 8 |
| 10 | cnpg `seerr` | One cluster, the least critical, restarted first |
| 11 | cnpg: home, immich, keycloak, mealie, theater | Eight clusters, one ObjectStore per namespace |

Each PR body has `## Rollback`: the `git revert` of that PR. The key is
still in the Secret, so the revert restores the old path.

## The 7-day gate

A consumer is retired only after 7 days on its role. These queries,
with their results, go in the retire PR:

- restic: `min_over_time(slo:backup_fresh{kind="restic",namespace=~"<ns>"}[7d])`
  is 1 for every target. `sum(increase(kube_job_failed{namespace=~"<ns>"}[7d]))`
  counts no backup job.
- CloudNativePG: `kubectl get clusters.postgresql.cnpg.io -A -o
  jsonpath='{range .items[*]}{.metadata.namespace}/{.metadata.name} {.status.conditions[?(@.type=="ContinuousArchiving")].status}{"\n"}{end}'`
  prints `True` for all nine.
  `min_over_time(slo:backup_fresh{kind="cnpg"}[7d])` is 1, and
  `CNPGWALArchivingFailing` did not fire in the 7 days.
- verifier: `backup_verify_last_success_timestamp_seconds` advanced for
  every check in the 7 days, and `BackupLockBroken` did not fire.
- metrics reader: `min_over_time(aws_exporter_source_up[7d])` is 1 for
  every source, and `CanaryDetectionBlind` did not fire.

## Retire and delete

- Retire (task 12, once all four consumers pass the gate):
  - the key fields leave the sealed Secrets:
    - `ACCESS_KEY_ID`, `ACCESS_SECRET_KEY`, `AWS_ACCESS_KEY_ID` and
      `AWS_SECRET_ACCESS_KEY` from every `s3-backup`, which keeps
      `RESTIC_PASSWORD`, `AWS_DEFAULT_REGION` and `AWS_ROLE_ARN`;
    - the keys from `cnpg-backup-s3` and `aws-exporter`, which keep
      `AWS_ROLE_ARN`;
  - every consumer's `aws_iam_access_key` gets `status = "Inactive"`.

  The workflow applies an update, not a destroy. A key that is still
  used somewhere shows up as an `InvalidClientTokenId` failure and
  pages through the existing backup alerts; reactivating is a one-line
  revert.
- Delete (task 13, 7 days after task 12): the PR removes the users,
  keys, user policies, the outputs, the `next_steps` text, the seal
  script's key variables, and the classes in `ci/secret-rotation.tsv`.
  Every sealed file keeps its row (`secret_rotation.py coverage`).
  `aws-exporter` and `cnpg-backup-s3` then hold only an ARN, and
  `s3-backup` and `signoz-backup-s3` only `RESTIC_PASSWORD` and an ARN,
  so all four become `static`. The `tofu` workflow refuses the destroy, so the
  operator applies it by hand with `scripts/tofu.sh bootstrap/aws-backup
  apply` after the merge. The canary user and key stay.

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
  `restore-test` (as today), a ServiceAccount there and the projected
  volume. It also creates a Secret with `RESTIC_PASSWORD` and
  `AWS_ROLE_ARN`, typed at the prompt like today's key. The verify role
  trusts `restore-test:*`. Only an admin can create pods in that
  namespace, so the wildcard trusts no one else.
- Annual full read: launch the EC2 instance with the instance profile
  `homelab-workload-verify`. The SDK reads instance metadata, and no key
  is typed.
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

The docs move with the last change (task 14):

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
| V3 | `kubectl -n kube-system get pod kube-apiserver-<node> -o jsonpath='{.spec.containers[0].command}'` | phase A: `--service-account-issuer=https://192.168.1.11:6443` then the new issuer; `--api-audiences=https://192.168.1.11:6443` |
| V4 | V3 after phase B, and `kubectl get --raw /.well-known/openid-configuration \| jq -S .` against `jq -S . bootstrap/cluster-oidc/openid-configuration.json` | new issuer first, `--service-account-jwks-uri` set; the documents are equal |
| V5 | After each node: `kubectl get --raw /readyz`; `sum(increase(authentication_attempts{result="failure"}[15m]))`; `ALERTS{alertstate="firing"}` | `ok`; 0, or what it was before; the same alerts as before the apply |
| V6 | After a consumer's first run on its role: the job's log and the Hubble flows of its pod | restic `snapshot ... saved` or the check's success line; barman `WAL archived`; no `AccessDenied`, no `DROPPED` |
| V7 | `aws_web_identity_key_published` | 1 |

## Rollback of each live step

| Step | Rollback |
| --- | --- |
| Task 2, the bucket and provider | Nothing trusts them yet; revert the PR, and the operator deletes the bucket and provider by hand (the workflow does not destroy) |
| Task 3, phase A | Revert the patch, `task talos:apply -- <node>` per node; no token carries the new issuer yet |
| Task 4, phase B | Swap the list back to old-then-new and re-apply per node. Tokens signed with the new issuer stay valid, since it is still accepted. Migrated consumers then fail at STS until their own revert, so phase B is rolled back only before task 6, or together with the consumer reverts |
| Task 5, the roles and ARNs | Revert; nothing uses them |
| Tasks 6-11, a consumer | `git revert` of its PR; its key is still in the Secret and active |
| Task 12, retire | Revert: the keys are active and in the Secrets again |
| Task 13, delete | None: a new key would be a new `aws_iam_access_key` and a re-seal. That is why it waits 7 days after task 12 |
