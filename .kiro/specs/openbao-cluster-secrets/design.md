# Design: openbao-cluster-secrets

## Overview

OpenBao runs as a one-replica StatefulSet in a new platform namespace
`openbao`, with Raft storage on an `iscsi-retain` volume. It unseals
itself through an AWS KMS key, reached with its pod's web identity from
#714. Self-initialisation on the first start creates only what the
PostSync Job `openbao-config` needs; that Job then applies the KV mount,
the policies and the Kubernetes auth roles from git on every sync. ESO, in
a new platform namespace `external-secrets`, writes generated values into
OpenBao (`PushSecret`) and copies them into ordinary Kubernetes Secrets
(`ExternalSecret`), through one `SecretStore` per consumer namespace.
Apps keep reading Kubernetes Secrets and never call OpenBao.

The proof of concept moves one value: the client secret of the Keycloak
client `mealie`. OpenBao becomes its source; Mealie and the
`keycloak-realm-settings` Job both read it from Secrets that ESO writes.
SOPS keeps what only a person can provide (values defined by an outside
system), OpenBao's recovery key, and everything OpenBao itself needs to
start, which is nothing but the KMS key's ARN.

Technology locked by this design: OpenBao 2.7 from the
`openbao/openbao-helm` chart; the `openbao-plugin-kms-aws` plugin; ESO
3.0 from its chart with the Vault provider; cert-manager for the listener
certificate; OpenTofu for the KMS key and the IAM roles; restic for the
backups; Cilium network policies; Prometheus rules with promtool tests;
pytest for the manifest and config invariants; the existing
`secret_rotation.py` for rotation rows.

Versions read on 2026-12-23:

| Part | Version | Pin |
| --- | --- | --- |
| OpenBao | 2.7.4 (2026-12-17) | `ghcr.io/openbao/openbao:2.7.4@sha256:6e7c059d654591ae0bc342e9d86d7f8e8c63ecc3353d1b7ea9087da302969908` (index lists `linux/arm64`) |
| Chart | `openbao` 0.30.9 (appVersion v2.7.4) | `https://openbao.github.io/openbao-helm` |
| KMS plugin | `kms-aws` v0.1.1 | `ghcr.io/openbao/openbao-plugin-kms-aws:v0.1.1@sha256:24a0a1294385a34224848d0d6ff2c9287f9c9b0ded1de953cc539dc76ced160c` (index lists `linux/arm64`) |
| ESO | v3.0.0 (2026-12-18), chart 3.0.0 | `ghcr.io/external-secrets/external-secrets:v3.0.0@sha256:2400b8eb28f4e58ddfba772facbe46bb8cffd0dae3c8d66a75bfe8744d1c2069` (index lists `linux/arm64`) |

Each task re-reads the tag's digest when it writes the pin.

## KMS key

`bootstrap/openbao-kms/` is a new OpenTofu module with the state backend
and provider layout of `bootstrap/aws-backup/`:

- `aws_kms_key.openbao_unseal`: symmetric, `ENCRYPT_DECRYPT`,
  eu-central-1, `deletion_window_in_days = 30`,
  `enable_key_rotation = false`, `lifecycle { prevent_destroy = true }`,
  the tag `Purpose = openbao-unseal`, and an alias
  `alias/ned-si-homelab-openbao-unseal`. The key policy is exactly one
  statement, AWS's default: `Sid = "EnableIAMPolicies"`, principal
  `arn:aws:iam::<account>:root`, `Action = "kms:*"`, `Resource = "*"`.
  It names no other principal and delegates every decision to IAM, so the
  role's IAM policy is what allows the unseal.
- `aws_iam_role.openbao_unseal` (`ned-si-homelab-openbao-unseal`): trust
  on the cluster's IAM OIDC provider from #714, named by its ARN string
  `arn:aws:iam::${account_id}:oidc-provider/<issuer>` built in a local
  from `data.aws_caller_identity` and a variable `cluster_oidc_issuer`
  (the issuer's host and path, as #714 names it). No data source reads
  the provider and nothing re-creates it, so neither `tofu` role needs
  provider reads. `StringEquals` on `<issuer>:sub` =
  `system:serviceaccount:openbao:openbao` and `<issuer>:aud` =
  `sts.amazonaws.com`; inline policy `kms:Encrypt`, `kms:Decrypt`,
  `kms:DescribeKey` on the key's ARN only; permissions boundary
  `ned-si-homelab-openbao-boundary` ([Tofu roles](#tofu-roles)).
- Outputs: the key ARN and the role ARN. Neither is secret; the server
  values carry them in plain text.

The `tofu` workflow plans and applies it like `bootstrap/aws-backup` and
`bootstrap/outside-probe`: a new entry in the `paths` filters, the plan
loop and an apply step. The workflow already refuses to apply a plan that
deletes, replaces or forgets a resource, so with `prevent_destroy` a
deletion needs two deliberate hand steps. The workflow's roles cannot
touch KMS or create these roles today; [Tofu roles](#tofu-roles) comes
first.

Rotation off: the key never leaves KMS and only wraps OpenBao's root key;
OpenBao can rotate its own keyring (`bao operator rotate`) for free. Each
automatic yearly rotation would add USD 1 per month for the first two
versions. Rejected: automatic rotation (cost, no exposure it fixes);
the `static` seal with a key in SOPS (the key would sit in git and in a
Secret, the stored bootstrap secret #713 removes); `transit` auto-unseal
on a second OpenBao (a second always-on service); Shamir keys typed after
each start (the sealed-after-power-cut objection of `docs/secrets.md`).

Ordering: the module needs #714's `aws_iam_openid_connect_provider`. Its
task starts when that provider exists in the account; otherwise the plan
passes but the apply fails, as IAM rejects a trust policy whose federated
principal does not exist.

## Tofu roles

`bootstrap/github-oidc/main.tf` defines the plan and apply roles of the
`tofu` workflow. Its apply role writes only `bootstrap/aws-backup` and
`bootstrap/outside-probe`, with no KMS action and `iam:CreateRole` only
for the probe's roles; the module is applied by hand, so the apply role
cannot widen its own rights. The change, in its own PR before the KMS
module:

- `bootstrap/openbao-kms` joins `local.planned_modules`, so the plan
  role reads its state.
- Plan role: `kms:DescribeKey`, `kms:GetKeyPolicy`,
  `kms:GetKeyRotationStatus` and `kms:ListResourceTags` on `key/*` with
  `aws:ResourceTag/Purpose = openbao-unseal`; `kms:ListAliases` on `*`
  (no resource-level permission); `role/ned-si-homelab-openbao-*` and
  the boundary policy in the `IamRead` statement.
- Apply role, create and update with no delete: `kms:CreateKey` and
  `kms:TagResource` on `*` with `aws:RequestTag/Purpose =
  openbao-unseal`; `kms:PutKeyPolicy`, `kms:EnableKeyRotation`,
  `kms:DisableKeyRotation`, `kms:TagResource`, `kms:DescribeKey`,
  `kms:GetKeyPolicy`, `kms:GetKeyRotationStatus` and
  `kms:ListResourceTags` on `key/*` with the resource tag;
  `kms:ListAliases` on `*` (the alias refresh needs it; both roles get
  it); `kms:CreateAlias` on the alias ARN and
  the tagged key; `iam:CreateRole`, `iam:PutRolePolicy` and
  `iam:PutRolePermissionsBoundary` on `role/ned-si-homelab-openbao-*`
  only with `iam:PermissionsBoundary` equal to the boundary (the
  `ProbeRolesBounded` pattern); `iam:GetRole`, `iam:GetRolePolicy`,
  `iam:ListRolePolicies`, `iam:ListAttachedRolePolicies`, `iam:TagRole`
  and `iam:UpdateAssumeRolePolicy` on the same roles; a
  `StateReadWrite` statement (`s3:GetObject`, `s3:PutObject`) on
  `bootstrap/openbao-kms/terraform.tfstate` and a `StateLock` statement
  (`s3:GetObject`, `s3:PutObject`, `s3:DeleteObject`) on its `.tflock`,
  as for `aws-backup`. No IAM OIDC provider read: the trust policies
  name #714's provider by its ARN string ([KMS key](#kms-key)).
- `aws_iam_policy.openbao_boundary` (`ned-si-homelab-openbao-boundary`),
  the ceiling of every `ned-si-homelab-openbao-*` role:
  `kms:Encrypt`, `kms:Decrypt` and `kms:DescribeKey` on keys tagged
  `Purpose = openbao-unseal`, and the restic statements of the writers
  limited to `openbao/*` of the backup bucket. Whatever the apply role
  writes into those roles' policies, they reach nothing else.

The operator applies it by hand (`scripts/tofu.sh bootstrap/github-oidc
apply`, the module header's commands); an agent never uses an AWS
profile on the Mac. Rejected: giving the apply role `kms:*` and
`iam:*Role*` on `*` (it could create a role that reads the backups); a
second apply role for the new module (two roles to keep in step for one
key).

## Server

Chart `openbao` 0.30.9 under `platform/openbao/` with the Application
`clusters/homelab/platform/openbao.yaml`, the Namespace in
`infrastructure/namespaces/namespaces.yaml` (three PSA labels
`restricted`), the chart in `ci/helm-releases.yaml`, and
`https://openbao.github.io/openbao-helm` in the `sourceRepos` of
`clusters/homelab/bootstrap/project-platform.yaml` (Argo CD refuses a
chart repository the AppProject does not list; the chart's cluster-scoped
kinds, a ClusterRoleBinding for `system:auth-delegator`, are already
allowed). Values:

- `server.standalone.enabled: false`, `server.ha.enabled: true`,
  `server.ha.replicas: 1`, `server.ha.raft.enabled: true`: one Raft voter.
  The HA form is the chart's only Raft form; one replica keeps the
  one-replica rule.
- `server.ha.disruptionBudget.enabled: false`: with one replica the
  chart renders a PodDisruptionBudget with `maxUnavailable: 0`
  (`_helpers.tpl`, `openbao.pdb.maxUnavailable`), which blocks tuppr's
  drain of the node, as `autoscaling` rejects PDBs on one-replica
  workloads.
- `global.tlsDisable: false`, so the chart's `BAO_ADDR` and probes use
  `https`; `server.extraEnvironmentVars.BAO_CACERT:
  /openbao/tls/ca.crt`, so `bao` commands in the pod verify the
  certificate.
- `server.volumes` with the Secret `openbao-tls` and
  `server.volumeMounts` at `/openbao/tls`, read-only.
- `injector.enabled: false`: no agent injector Deployment and no
  MutatingWebhookConfiguration; apps read Kubernetes Secrets.
- `server.service.active.enabled: false`,
  `server.service.standby.enabled: false` and
  `server.serviceAccount.serviceDiscovery.enabled: false`: the HCL drops
  the chart's `service_registration "kubernetes"`. That stanza labels
  pods active or standby and needs the right to patch pods; with one
  voter the `openbao` Service selects the pod without that label.
- `server.image`: `ghcr.io/openbao/openbao` with the tag and digest above,
  and a `renovate:` comment. The chart's default registry is
  `quay.io`; GHCR carries the same images and the plugin, so one
  registry serves both. The distroless variant
  (`openbao-distroless`) is rejected: the chart starts the server with
  `/bin/sh -ec` to template its config.
- `server.dataStorage`: 1Gi, `storageClass: iscsi-retain`, mounted at
  `/openbao/data`. KV data for a household is kilobytes.
- `server.statefulSet.securityContext`: pod `runAsNonRoot`, uid 100, gid
  1000, `fsGroup` 1000, seccomp `RuntimeDefault` (the chart defaults,
  written out); container `allowPrivilegeEscalation: false`,
  `capabilities.drop: [ALL]`, `readOnlyRootFilesystem: true` with an
  `emptyDir` at `/tmp` for the templated config. OpenBao removed `mlock`
  in 2.0, so no `IPC_LOCK` is needed, and `restricted` holds.
- The ServiceAccount `openbao` with its token mounted (the Kubernetes
  auth method reviews tokens with it) and the chart's
  `system:auth-delegator` binding; a projected token
  `aws-token` (audience `sts.amazonaws.com`, 3600 s) at
  `/var/run/secrets/aws/token`.
- `openbao/openbao` added to `infrastructure/kyverno-policies/stateful-on-control-planes.yaml`
  and its Kyverno test, like the other stateful pods.
- Resources: requests 50m CPU and 128Mi, limit 256Mi memory.
- No UI, no Ingress, no HTTPRoute. The operator uses `kubectl
  port-forward` (see [Access](#access)).

Server configuration (HCL in the values):

```hcl
ui = false
plugin_directory         = "/openbao/data/plugins"
plugin_auto_download     = true
plugin_download_behavior = "fail"

listener "tcp" {
  address       = "[::]:8200"
  tls_cert_file = "/openbao/tls/tls.crt"
  tls_key_file  = "/openbao/tls/tls.key"
  tls_auto_reload = true
  telemetry {
    unauthenticated_metrics_access = true
  }
}

storage "raft" {
  path = "/openbao/data/raft"
}

plugin "kms" "awskms" {
  image = "ghcr.io/openbao/openbao-plugin-kms-aws:v0.1.1@sha256:<digest>"
  env = [
    "AWS_REGION=eu-central-1",
    "AWS_ROLE_ARN=<role ARN>",
    "AWS_WEB_IDENTITY_TOKEN_FILE=/var/run/secrets/aws/token",
  ]
}

seal "awskms" {
  kms_key_id = "alias/ned-si-homelab-openbao-unseal"
}

audit "file" "stdout" {
  options {
    file_path = "stdout"
  }
}

telemetry {
  disable_hostname          = true
  prometheus_retention_time = "24h"
}
```

The KMS plugin: since OpenBao 2.7 `awskms` is no longer built in
(CHANGELOG 2.7.0, GH-3337); KMS plugins can only be declared in the
server configuration because they must work while sealed.
`plugin_auto_download` defaults to `false`, in which case only `bao
plugin init` downloads a plugin, so it is set to `true`: on start and on
SIGHUP OpenBao checks for a locally cached binary, verifies it, and
downloads the image named in the `plugin` stanza only if needed
(`docs/configuration/plugins.mdx`). `plugin_download_behavior = "fail"`
is the default, written out: a failed download stops the start, which
`OpenBaoSealed` reports, instead of a server that runs without its seal.
The cache is in `plugin_directory` on the data volume, so a start without
internet needs no download; it still needs KMS. The plugin gets its AWS settings through
the stanza's `env`, so the task does not depend on whether plugin
processes inherit the server's environment. A Renovate custom regex
manager tracks the `image = "..."` line (`.github/renovate.json5`, checked by
`tests/test_renovate_config.py`). Rejected: an init container
copying the binary (the plugin image is `FROM scratch`, no `cp`); a
custom server image with the plugin baked in (a build to maintain for one
file).

TLS: a CA made once by the operator (`openssl`, ECDSA P-256, 10 years),
sealed in `platform/secrets/openbao-ca.sops.yaml` (Secret
`openbao/openbao-ca`, type `kubernetes.io/tls`, rotation class `static`),
with its public certificate also in git as `components/openbao-ca/ca.crt`. A
cert-manager `Issuer` `openbao-ca` of kind CA signs `Certificate`
`openbao-tls` for `openbao.openbao.svc`,
`openbao.openbao.svc.cluster.local`,
`openbao-0.openbao-internal.openbao.svc` and `127.0.0.1`, 90 days,
renewed 30 days before. The listener sets `tls_auto_reload = true`
(OpenBao 2.7, GH-3530), so a renewed Secret is served without a restart;
the existing `CertificateExpiringSoon` alert covers a renewal that fails.
The CA is bootstrap material, so SOPS keeps it: a rebuild gets the same
CA, and the copies consumers trust stay valid. Rejected: plain HTTP on
the pod network (secrets in clear between nodes until #710); a CA that
cert-manager generates in the cluster (a rebuild makes a new one and
every consumer's copy breaks); trust-manager to distribute it (one more
controller for one bundle); a public ACME certificate (the name is
internal); a restart on renewal (a reloader for one pod).

Updates: `server.updateStrategyType: RollingUpdate`. The chart's default
`OnDelete` suits a multi-voter cluster upgraded by hand; with one replica
it would leave every Renovate update unapplied until someone deletes the
pod.

## Access

| Who | Auth | Role | Policy paths |
| --- | --- | --- | --- |
| `openbao/openbao-config` (the Job) | Kubernetes, audience `openbao` | `openbao-config` | `sys/mounts/kv`, `sys/policies/acl/*`, `auth/kubernetes/role/*`, `sys/audit` read |
| `openbao/openbao-admin` (the operator) | Kubernetes, token from `kubectl create token`, 15 min | `admin` | everything (`*`, sudo) |
| `openbao/openbao-backup` | Kubernetes | `backup` | `sys/storage/raft/snapshot` read |
| `keycloak/openbao-issuer` | Kubernetes (ESO, `SecretStore` `openbao-issuer`) | `keycloak-issuer` | `kv/data/keycloak/clients/*` create, read; `kv/metadata/keycloak/clients/*` create, read |
| `keycloak/openbao-reader` | Kubernetes (ESO, `SecretStore` `openbao`) | `keycloak-reader` | `kv/data/keycloak/clients/*` read |
| `mealie/openbao-reader` | Kubernetes (ESO, `SecretStore` `openbao`) | `mealie-reader` | `kv/data/keycloak/clients/mealie` read |

Self-initialisation (`initialize` stanzas in the server configuration)
runs once on an empty volume: it enables `auth/kubernetes`, writes
`auth/kubernetes/config` with `kubernetes_host =
"https://kubernetes.default.svc"` only, writes the policy
`openbao-config` and the role `openbao-config`. `token_reviewer_jwt` and
`kubernetes_ca_cert` stay unset and `disable_local_ca_jwt` stays
`false`, so OpenBao re-reads the mounted
`/var/run/secrets/kubernetes.io/serviceaccount/{token,ca.crt}` for every
review. A reviewer token written into the config would be bound to pod
`openbao-0` and stop working at its first delete, and every login with
it. The transient root token is revoked when it finishes,
on failure too (OpenBao 2.6, GH-3346). The `openbao-config` policy can
write policies, so it is as strong as root; only cluster-admin can mint a
token for its ServiceAccount, which the threat model states.

The `openbao-config` Job (PostSync, `BeforeHookCreation`, the OpenBao
image, `automountServiceAccountToken: false` with a projected token of
audience `openbao`) runs `platform/openbao/config/apply.sh` with
`policies/*.hcl` and `roles.conf` from a `configMapGenerator`. It enables
`kv` (v2) if absent, writes each policy and role, reads each back,
prints `ok`/`FAIL` lines like `platform/keycloak/realm/apply.sh`, deletes
no role or policy it does not list except those listed under
`removed_roles`/`removed_policies`, and exits non-zero on any `FAIL`.
Rejected: everything in self-initialisation (it runs once; a new role
would need a wiped volume); the OpenTofu Vault provider in the `tofu`
workflow (GitHub would need a path into the cluster); a hand-run script
(drift, no record).

The operator signs in through the tailnet's API access:

```sh
kubectl -n openbao port-forward svc/openbao 8200:8200 &
export BAO_ADDR=https://127.0.0.1:8200 BAO_CACERT=components/openbao-ca/ca.crt
bao write auth/kubernetes/login role=admin jwt="$(kubectl -n openbao create token openbao-admin --audience openbao --duration 15m)"
```

Recovery key: self-initialisation generates none. After the first start
the operator, signed in as `admin`, runs the authenticated recovery-key
rotation (`sys/rotate/recovery`, one share, threshold 1) and seals the
share into `bootstrap/secrets/openbao-recovery.sops.yaml` (a `Secret`
shape with `stringData`, so the generic SOPS rule encrypts it; no
generator lists it, like `esphome/secrets/`). Its only use is `bao
operator generate-root` when Kubernetes auth is broken. Rejected: several
shares (one operator holds them all); keeping the share in the cluster
(anyone who can read Secrets in `openbao` would hold the break-glass).

## ESO

Chart `external-secrets` 3.0.0 under `platform/external-secrets/`, the
Application `clusters/homelab/platform/external-secrets.yaml`, the
Namespace with `restricted`, `ci/helm-releases.yaml`,
`https://charts.external-secrets.io` in the platform AppProject's
`sourceRepos` (its CRDs, ClusterRoles, ClusterRoleBindings and
ValidatingWebhookConfigurations are already allowed), images by digest
(controller, webhook, cert-controller share one image). CRDs installed by
the chart (`installCRDs: true`) with `ServerSideApply=true`, and the CRD
schemas vendored under `ci/schemas/` for kubeconform. Values keep the
chart's restricted security contexts and set requests and memory limits.
The controllers of the cluster-wide kinds are off, since nothing here
uses them: `processClusterExternalSecret: false`,
`processClusterPushSecret: false`, `processClusterStore: false` and
`processClusterGenerator: false` (chart 3.0.0 `values.yaml`; the render
test asserts all four). With `processClusterExternalSecret: false` the
chart also drops the controller's `patch` on namespaces
(`templates/rbac.yaml`). The CRDs of those kinds stay, as the chart
installs them by default.

ESO's controller can create tokens for any ServiceAccount and write any
Secret: it is a cluster-admin-grade component, like Argo CD. The threat
model records it. Rejected: the `scopedRBAC` mode (one namespace only;
the PoC spans `keycloak` and `mealie`).

One namespaced `SecretStore` `openbao` per consumer namespace, next to
the consumer's manifests, signing in as that namespace's ServiceAccount
`openbao-reader`:

```yaml
spec:
  provider:
    vault:
      server: https://openbao.openbao.svc:8200
      path: kv
      version: v2
      caProvider: {type: ConfigMap, name: openbao-ca, key: ca.crt}
      auth:
        kubernetes:
          mountPath: kubernetes
          role: <namespace>-reader
          serviceAccountRef:
            name: openbao-reader
            audiences: [openbao]
```

The CA reaches each consumer namespace as a ConfigMap `openbao-ca`, since
a `SecretStore` can only read a CA from its own namespace. The Kustomize
Component `components/openbao-ca/` (`kind: Component`, `ca.crt`, a
`configMapGenerator` `openbao-ca` with `disableNameSuffixHash: true`)
holds the public copy, and each consumer kustomization lists it under
`components:`, like `components/presync-backup`. A generator in a
consumer cannot name `../../platform/openbao/ca.crt`: neither
`scripts/ci/render_apps.py` nor Argo CD relaxes kustomize's load
restrictor. The hash suffix is off because kustomize does not rewrite
`caProvider.name` in a `SecretStore`. The server task checks once, live,
that the copy equals `tls.crt` of the sealed Secret.

The Vault provider is used, as ESO's OpenBao page says; ESO's own
`openbao` provider is alpha and has no PushSecret (ESO's stability
table at v3.0.0). Rejected: one `ClusterSecretStore` with referent
authentication. ESO's Vault Kubernetes auth takes one fixed `role` per
store, so per-namespace paths would need policies templated on the
caller's namespace, and an issued value read by two namespaces, the
PoC's shape, cannot sit under both namespaces' paths. A shared reader
identity is rejected too: any namespace could read any key.

## Issuing

In namespace `keycloak` (Keycloak owns its client secrets), under
`platform/keycloak/openbao/`:

- `Password` `keycloak-client-secret`: length 48, `symbols: 0`,
  `noUpper: false` (the alphabet the templates of the other client
  secrets use: letters and digits).
- `SecretStore` `openbao-issuer`: the Vault provider as above, role
  `keycloak-issuer`, ServiceAccount `openbao-issuer`.
- `PushSecret` `mealie-client-secret`: `selector.generatorRef` to the
  generator, `updatePolicy: IfNotExists`, `deletionPolicy: None`,
  `refreshInterval: 1h`, remote key `keycloak/clients/mealie`, property
  `secret`.

`IfNotExists` makes the generator run once: later refreshes see the key
and write nothing. The issuer role has no `update` on `kv/data/` and no
`delete` anywhere, so neither a bug nor a changed manifest can overwrite
or erase the value. The metadata path gets `create, read`, no `update`:
ESO 3.0.0 writes the `managed-by` custom metadata just before the data,
on a push only (`providers/v1/vault/client_push.go`), and `IfNotExists`
pushes only to a missing key, so the write is always a create. Without
`update` the role cannot set `delete_version_after` or `max_versions` on
the existing key either. The task confirms this against the pinned tag.
Rejected: OpenBao password policies with a Job that calls
`sys/policies/password/<name>/generate` and writes KV (custom code and a
token for it); an `ExternalSecret` with the generator directly (the value
would live only in one Kubernetes Secret, regenerated on refresh, and the
two consumers would differ); the `VaultDynamicSecret` generator on the
password endpoint (new value on every refresh).

## Proof of concept

Why the Keycloak client secret of Mealie: Mealie has three secrets. The
database password is CNPG's. The `mealie-households` API token is minted
by Mealie and cannot be chosen (#715 covers keys from IaC). The client
secret can be any random string, because `apply.sh` sets client secrets
on Keycloak (as it does for the oauth2-proxy clients). It also has two
consumers in two namespaces, which is the shape most issued secrets will
have.

Today Keycloak generated the secret and the operator copied it into
`apps/secrets/mealie-oidc.sops.yaml`; the `keycloak-realm-settings` Job
does not touch it. The PoC runs in three steps so that every step can be
reverted with `git revert` alone:

1. Keycloak takes the Mealie secret from git, same value. `platform.conf`
   gets `secret_clients=mealie` (app clients whose secret the Job sets
   from `<CLIENT_ID>_CLIENT_SECRET`, with the read-back of the
   `proxy_clients` loop); `realm-settings.yaml` gets
   `MEALIE_CLIENT_SECRET` from Secret `keycloak-mealie-client`
   (`optional: true`); a new sealed file
   `platform/secrets/keycloak-mealie-client.sops.yaml` holds the current
   value (copied inside `sops`, never printed), with its template,
   generator line and rotation row. Visible effect: none; the Job logs
   `matches`.
2. OpenBao issues the new value. The generator, the issuer store and the
   `PushSecret` above, plus two `ExternalSecrets`:
   `keycloak/keycloak-mealie-client-openbao` (`MEALIE_CLIENT_SECRET`) and
   `mealie/mealie-oidc-openbao` (`OIDC_CLIENT_SECRET`), both
   `refreshInterval: 1h`, `Retain`, `Owner`, with the `SecretStore`
   `openbao`, the ServiceAccount `openbao-reader` and the component
   `components/openbao-ca` in both namespaces. Nothing reads them yet. Visible
   effect: none.
3. The switch, one PR: `apps/mealie/deployment.yaml` reads
   `OIDC_CLIENT_SECRET` from `mealie-oidc-openbao`, and
   `realm-settings.yaml` reads `MEALIE_CLIENT_SECRET` from
   `keycloak-mealie-client-openbao`. Mealie restarts with the new value;
   the Job sets it on the client. Between the two, Mealie logins fail for
   at most the few minutes until both syncs finish; signed-in sessions
   continue. A revert points both back at the SOPS Secrets, which still
   hold the old value, and the Job sets it back.

After 7 days with no `ExternalSecretNotSynced` and no failed Job, a
fourth PR deletes the two SOPS copies, their templates, generator lines
and rotation rows, and adds the `openbao:` rotation row
([Rotation tracking](#rotation-tracking)). From then on a revert of step 3
needs the runbook's "Back to SOPS" section (seal a new value, set it
through the Job).

Argo CD's built-in health checks for `ExternalSecret` and `PushSecret`
hold a sync at `Progressing` until they are `Ready`, so the PostSync
`keycloak-realm-settings` Job runs after the Secret exists; the task
confirms the checks are in the pinned Argo CD.

The outage check of step 3 seals OpenBao, which turns `mealie` (maybe
`keycloak`) Degraded in Argo CD; it runs only once the switch's merge is
1 h old, so auto-rollback's `MAX_AGE` rail skips the revert. Rejected:
disabling `auto-rollback.yaml` for the window (it works, but it is one
more step to forget to undo).

Rejected: reusing the Secret name `mealie-oidc` (Argo CD would prune the
KSOPS copy while ESO takes it over, and ESO 3.0 refuses to adopt a
Secret it does not own); seeding OpenBao with today's value (moves storage
without issuing anything).

## Rotation tracking

`ci/secret-rotation.tsv` gets rows `openbao:<remote key>` (first one
`openbao:keycloak/clients/mealie credential <date of step 3>`).
`scripts/ci/secret_rotation.py coverage` gains: every `remoteKey` of a
`PushSecret` under `platform/` or `apps/` has one row, and an `openbao:`
row is stale when no `PushSecret` names it; `age` applies the class
periods unchanged. Rotation in `docs/runbooks/openbao.md`: `bao kv
metadata delete kv/keycloak/clients/mealie`, annotate the `PushSecret`
with `force-sync=<date>`, then both `ExternalSecrets`, sync `keycloak` in
Argo CD (the Job sets the client), restart Mealie, set the row's date.
Rejected: automatic rotation by `updatePolicy: Replace` with a long
`refreshInterval` (Keycloak changes only when its Job runs, so the two
sides would drift until the next sync).

## Network

`infrastructure/network-policies/` gets one file per namespace, both
enforced from their first sync (`90-enforcement.yaml` switch `true`),
counted in `docs/networking.md`:

| Namespace | Ingress | Egress |
| --- | --- | --- |
| `openbao` | 8200 from `external-secrets` controller pods, from the namespace's Jobs, from Prometheus in `monitoring`, from `host` (kubelet probes, `kubectl port-forward`); 8201 (Raft, request forwarding) from nothing, as one voter dials no peer | DNS; `kube-apiserver` (TokenReview); `world` on 443 (KMS, STS, GHCR for the plugin) |
| `external-secrets` | the webhook port from `kube-apiserver` and `host`; metrics from Prometheus | DNS; `kube-apiserver`; `openbao` on 8200 |

`world` on 443 rather than `toFQDNs`: FQDN rules route all the pod's DNS
through Cilium's DNS proxy, the reason the other policies give
(`10-theater.yaml`, `56-homelab-dashboard.yaml`). The restore rehearsal
pod in `openbao` uses the same rules.

## Monitoring

- `ServiceMonitor` on `/v1/sys/metrics?format=prometheus` over TLS with
  the CA; ESO's chart `ServiceMonitor` on.
- `platform/kube-prometheus-stack/routes/openbao-alerts.yaml`:
  - `OpenBaoSealed`, `action: human`, `for: 30m`: the unsealed gauge is
    0 (`vault_core_unsealed` in the telemetry of 2.7; the task reads the
    name from the live endpoint) or `up{job="openbao"}` is 0 or absent.
    It pages because a sealed OpenBao with KMS reachable needs a person;
    30 minutes lets a WAN blip and a restart pass.
  - `ExternalSecretNotSynced`, `action: review`, `for: 1h`:
    `externalsecret_status_condition{condition="Ready",status="False"} == 1`
    or the same for `pushsecret_status_condition`. Review, because the
    consumers keep their last Secret.
- promtool cases in `tests/prometheus/openbao_test.yaml` (fires at 31
  minutes sealed, not at 29; fires on absent metrics; the ESO alert at 61
  minutes, not 59), lines in `tests/alertmanager/routes.txt`, runbooks
  `docs/runbooks/alerts/OpenBaoSealed.md` and
  `ExternalSecretNotSynced.md` with their index rows.
- No SLO: not user-facing, and apps do not call it at runtime; like
  Argo CD.

## Backup and restore

CronJob `openbao/openbao-backup` at 03:10 (before Mealie's 03:20):

1. Init container (OpenBao image): signs in as role `backup` with a
   projected token of audience `openbao`, runs `bao operator raft
   snapshot save /snap/openbao.snap` into a memory-backed `emptyDir`
   (`sizeLimit` 64Mi).
2. Container (the restic image the other backups pin): `restic backup
   /snap` to `s3:https://s3.eu-central-1.amazonaws.com/ned-si-homelab-backups/openbao/raft`,
   then `restic forget` with the retention of the other daily backups;
   `RESTIC_PASSWORD` from the `s3-backup` Secret copy for `openbao`
   (`platform/secrets/s3-backup.sops.yaml`, the same password as every
   namespace); AWS credentials from a projected token of audience
   `sts.amazonaws.com` and `AWS_ROLE_ARN`.

The IAM role lives in `bootstrap/aws-backup/`, with the web-identity
trust on `system:serviceaccount:openbao:openbao-backup` and `aud`
`sts.amazonaws.com`, naming #714's provider by its ARN string as in
[KMS key](#kms-key), with no data source. Today `local.restic_writers` makes an
`aws_iam_user`, a user policy and an `aws_iam_access_key` per entry, so
while it does, the task adds a separate `aws_iam_role.restic_openbao`
(`ned-si-homelab-openbao-backup`) outside the map, with the writers'
prefix-scoped policy document for `openbao/` and the boundary
`ned-si-homelab-openbao-boundary`. If #714 has turned the map into roles
by then, the task adds `openbao = "openbao"` to the map instead. Either
way no access key exists. The apply role creates it with the
`ned-si-homelab-openbao-*` rights of [Tofu roles](#tofu-roles).
`openbao/raft`
joins `local.restic_repos` (`scripts/check-restic-repos.sh`);
`openbao/openbao-backup` joins `ci/active-cronjobs.txt` and
`backup-slo-targets.yaml`, so `BackupNotFresh` and the data-protection
dashboard cover it with no new alert.

The snapshot is encrypted by OpenBao's keyring, which the KMS key wraps:
it protects against a lost volume, not a lost KMS key. Against a lost key,
every value in OpenBao is issued, so a rebuild on an empty volume issues
new ones ([Failure modes](#failure-modes)).

Rejected: the chart's `snapshotAgent` CronJob (static AWS keys in a
Secret, its own retention and no restic repository, so
`check-restic-repos.sh` and `BackupNotFresh` would not see it); a
snapshot onto a PVC (the same NAS and volume class as the data it
protects).

Restore rehearsal (once, in the backup task), from manifests in
`platform/openbao/restore-test/` that no kustomization lists, applied and
deleted by the operator:

1. StatefulSet `openbao-restore-test`: the server's values with
   `emptyDir` storage and the pod label `app.kubernetes.io/name:
   openbao-restore-test` with no `component: server`, so neither Service
   `openbao` nor the Kyverno match `openbao/openbao` selects it; the
   ServiceAccount `openbao` (the only identity the
   KMS role trusts), and a self-initialisation that creates one role
   `restore`, bound to `openbao/openbao-backup`, allowed `update` on
   `sys/storage/raft/snapshot-force`.
2. Job `openbao-restore-test` as `openbao-backup`: restic restores the
   latest snapshot into an `emptyDir`, then `bao operator raft snapshot
   restore -force` sends it to the test instance.
3. The operator signs in to the test instance as `admin` (the restored
   data carries that role): `bao secrets list` shows `kv/`, and `bao
   policy list` equals `platform/openbao/config/policies/`.
4. Both are deleted.

The rehearsal also proves that a second server unseals with the same KMS
key. A weekly restore in `backup-verify` is a follow-up issue if the PoC
is kept.

## Audit

The declarative `audit "file" "stdout"` stanza (OpenBao 2.4) is applied
on every start and SIGHUP and cannot be removed through the API;
`unsafe_allow_api_audit_creation` stays at its default `false`. Values
in audit entries are HMAC-SHA256 hashes. Vector already collects every
pod's stdout into SigNoz (`platform/vector/values.yaml`); the audit and
server lines share the stream, and SigNoz tells them apart by the JSON
`type` field (`request`/`response`). OpenBao blocks requests when no
audit device can write; stdout cannot fill. Rejected: a file on a
volume plus a sidecar (one more container for the same lines); the
`socket` device to Vector (a new Vector source for one producer).

## Failure modes

| Event | What happens | Action |
| --- | --- | --- |
| OpenBao pod restart | Unseals through KMS within a minute or two | None |
| WAN or AWS down at start | Sealed, retries; ESO keeps every Secret; apps start from them. `mealie` and `keycloak` show Degraded in Argo CD until the unseal (`ArgoCDAppDegraded`, `action: auto`); the apps keep running. A merge to either app under 1 h old can be auto-reverted | None; `OpenBaoSealed` after 30 min if it persists |
| Power cut | Cold start like above; nothing waits for OpenBao | None |
| Volume lost | Restore the latest snapshot ([runbook](#docs)) | Restore |
| KMS key or AWS account lost | Data and snapshots unreadable | Rebuild on an empty volume; the `PushSecrets` issue new values; sync `keycloak`, restart consumers |
| Kubernetes auth broken | ESO cannot read; Secrets stay | `generate-root` with the recovery key, fix, revoke the root token |
| ESO down | Secrets stay; nothing new syncs | `ExternalSecretNotSynced` review |

## Docs

- `docs/secrets.md`: a section "Issued secrets (OpenBao)" (what goes
  where, how to add one, rotation), the layout table, the failure modes,
  and "Why it is like this" rewritten: SOPS for values a person or an
  outside system defines and for bootstrap and break-glass; OpenBao for
  values the cluster defines; the old rejection replaced by its answers
  (KMS auto-unseal, Secrets kept through outages, web identity), with the
  rejected options of this design.
- `docs/runbooks/openbao.md`: sign-in, a sealed server, the recovery key
  and `generate-root`, rotation, "Back to SOPS", restore, rebuild from
  empty, upgrades (chart, image, plugin), replacing the CA.
- `docs/runbooks/cold-start.md`: one paragraph in Step 6 (OpenBao sealed
  while the WAN is down: wait; the apps are not affected; `mealie` and
  `keycloak` show Degraded in Argo CD until the unseal
  (`ArgoCDAppDegraded`, `action: auto`); the apps keep running).
- `docs/architecture.md` (platform layer), `docs/threat-model.md` (the
  OpenBao and ESO boundaries: `openbao-config` and `admin` as root
  equivalents, ESO as cluster-admin grade, the KMS role's reach),
  `docs/backups.md` (the `openbao/raft` repository), `docs/sre.md` (RPO
  24 h, no SLO), `docs/bootstrap.md` (the new module), the tech radar
  entry "OpenBao with External Secrets" from `assess` to `trial`.

## Verification

| Step | Check | Rollback |
| --- | --- | --- |
| Tofu roles | `tofu plan` of `bootstrap/github-oidc` changes only the two role policies and adds the boundary; the hand apply destroys nothing | Revert and apply by hand again |
| KMS module | `tofu plan` adds the key, alias, role, policy only; the key policy has one statement; apply green; the key is proven by the server's unseal in task 4 | None needed before use; after use the key stays (`prevent_destroy`) |
| ESO | Application Synced and Healthy; three pods Running on restricted; CRDs present; policy report clean | Revert; the CRDs stay (no prune on CRDs) |
| Server | `bao status`: Initialized true, Sealed false, Seal Type awskms; no PDB; pod delete unseals again; `OpenBaoSealed` inactive | Revert; the PVC stays (`Retain`); a re-merge starts from it |
| Config Job | Job Complete with only `ok` lines; `bao policy list` and `bao list auth/kubernetes/role` equal the files; the Job's audit entries in SigNoz; the Job runs `ok` again after a pod delete | Revert the files; the Job re-applies the previous set |
| Backup | First run Complete, its log names the restic snapshot; `slo:backup_fresh` for `openbao-backup` is 1; the restore rehearsal | Revert; the S3 repository stays |
| PoC 1 | Job log `matches` for `mealie`; Mealie login works | Revert |
| PoC 2 | PushSecret and both ExternalSecrets `Ready`; KV `current_version` 1, unchanged after a forced refresh; the `mealie` reader gets `permission denied` on `kv/keycloak/clients/other`; the read's audit entry in SigNoz | Revert; the KV key stays |
| PoC 3 | Job log `matches`; Mealie login works; at least 1 h after the merge (auto-rollback's `MAX_AGE`), with OpenBao sealed, the Secret stays and a restarted Mealie logs in; `ArgoCDAppDegraded` for `mealie` (maybe `keycloak`) is expected while sealed and clears after the unseal; the pod delete unseals it; no new alerts 15 minutes after the `ExternalSecret` is `Ready` again | Revert (both sides back on the SOPS value) |
| SOPS removal | `secrets-check.sh` and `secret_rotation.py coverage` pass; the `openbao:` row exists | Revert restores the files; the value in them is dead, so follow "Back to SOPS" |

"No new alerts" means `ALERTS{alertstate="firing"}` holds the same
alerts 15 minutes after the sync as before the merge.
