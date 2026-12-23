# Design: api-keys-from-iac

## Overview

Two new OpenTofu root modules mint the Cloudflare and Tailscale credentials:
`bootstrap/cloudflare-tokens/` and `bootstrap/tailscale-keys/`. The
operator applies them by hand from the Mac with `scripts/tofu.sh` and a
bootstrap credential made for the run, and `scripts/tofu-seal.sh` pipes
their outputs into the SOPS files the consumers already read. Rotation
becomes `apply -replace` and a re-seal. The tailnet policy workflow moves
to Tailscale federated identities that trust GitHub's OIDC tokens, and the
unused pentest client is revoked, so no Tailscale secret stays in Actions.

On GitHub, three Apps replace four of the five tokens. Each consumer
exchanges its App's private key for an installation token that lives one
hour: Actions with `actions/create-github-app-token`, Argo CD with its
native GitHub App support, and the dashboard collector and github-exporter
through a token sidecar that writes the token where they read it today.
A `repository_dispatch` needs Contents write, which this design keeps out
of the cluster, so Argo CD Notifications posts a failure commit status and
a small workflow relays it to the unchanged `argo-degraded` dispatch.

Technology locked by this design: OpenTofu 1.12 with the providers
`cloudflare/cloudflare` 5.x (5.30.0 on 2026-12-05), `tailscale/tailscale`
0.x (0.30.0 on 2026-11-13) and `hashicorp/time`, each pinned to an exact
version with a committed lock file; the S3 state backend and pbkdf2/AES-GCM
state encryption of the other modules; SOPS with the age key; GitHub Apps
with `actions/create-github-app-token` (v3.5.0 on 2026-12-18), pinned by
SHA; Argo CD 3.6 (`v3.6.7` live) notifications `github` service and GitHub
App repository credentials; Go in the `dashboard/` module for the token
sidecar; pytest for the scripts and the notification templates. Versions
are re-read at implementation time.

## Inventory

Read 2026-12-23 in the tree and, read-only, the cluster.

| Credential | Where it lives | Consumer | Set | Becomes |
| --- | --- | --- | --- | --- |
| Cloudflare token, cert-manager | `infrastructure/secrets/cloudflare-cert-manager.sops.yaml`, `api-token` | ClusterIssuers `letsencrypt`, `letsencrypt-staging` (DNS-01) | 2026-10-05, due 2027-04-03 | `cloudflare_api_token.cert_manager` |
| Cloudflare token, external-dns | `infrastructure/secrets/cloudflare-external-dns.sops.yaml`, `api-token` | external-dns, env `CF_API_TOKEN` | 2026-10-05, due 2027-04-03 | `cloudflare_api_token.external_dns` |
| Tailscale operator OAuth client | `platform/secrets/tailscale-operator.sops.yaml`, `client_id`, `client_secret` | the operator (`tailscale/k8s-operator:v1.106.6`) | 2026-10-16, due 2027-04-14 | `tailscale_oauth_client.operator` |
| The same client's secret, as the nodes' auth key | `talos/talenv.sops.yaml`, `TS_OAUTH_SECRET` | the `siderolabs/tailscale` extension on the four nodes (`TS_AUTHKEY=...?ephemeral=false&preauthorized=true`) | 2026-10-16, due 2027-04-14 | `tailscale_oauth_client.talos_nodes`, its own client |
| Tailscale policy OAuth client | Actions secrets `TS_POLICY_OAUTH_CLIENT_ID`, `TS_POLICY_OAUTH_SECRET` (no rotation record) | `tailscale-policy.yaml` | not recorded | two federated identities, no secret |
| Tailscale pentest OAuth client (`tag:pentest`) | Actions secrets `PENTEST_TS_OAUTH_CLIENT_ID`, `PENTEST_TS_OAUTH_SECRET` (no rotation record) | none: `docs/pentest/runbooks/stolen-session.md` names it, but no workflow reads it | 2026-11-09 | revoked; a federated identity when the pentest workflow is built (new issue) |
| Pentest GitHub App key | Actions secrets `PENTEST_APP_ID`, `PENTEST_APP_PRIVATE_KEY` (no rotation record) | none in the tree: `docs/pentest/README.md` names it for a pentest workflow and the agent | 2026-11-09 | stays, documented ([Pentest App](#pentest-app)) |
| GitHub fine-grained token, automatic rollback | `platform/secrets/argocd-notifications.sops.yaml`, `github-token`, and the Actions secret `AUTO_ROLLBACK_TOKEN` | Argo CD Notifications (webhook `github-dispatch`), `auto-rollback.yaml`, `auto-rollback-lift.yaml` | 2026-10-07, due 2027-04-05 | `ned-si-homelab-status` and `ned-si-homelab-automation` |
| GitHub fine-grained token, public read | `apps/secrets/homelab-dashboard-github.sops.yaml`, `token` | homelab-dashboard collector | 2026-11-20 | `ned-si-homelab-reader` |
| GitHub fine-grained token, public read | `platform/secrets/github-exporter-github.sops.yaml`, `token` | github-exporter | 2026-12-22 | `ned-si-homelab-reader` |
| GitHub token, repository read | Secret `argo/homelab-repo` from `bootstrap/main.tf` (`var.git_token`), in the bootstrap state | Argo CD repo-server | not recorded | `ned-si-homelab-reader` |
| GitHub fine-grained token, Scorecard | Actions secret `SCORECARD_TOKEN` | `scorecard.yaml` | 2026-10-16 | stays ([Scorecard](#scorecard)) |

Neither Cloudflare, Tailscale nor GitHub has a provider in the tree today;
the `bootstrap/` modules use `aws`, `archive`, `kubernetes` and `helm`.
`tofu.yaml` plans `aws-backup`, `outside-probe`, `github-oidc` and
`tofu-state` and applies only the first two; the `ci` job validates the
modules it lists in its loop, so a new module is added there.

## Where the modules run

Decision: both minting modules are applied by hand from the Mac, through
`scripts/tofu.sh`, like `bootstrap/github-oidc` and `bootstrap/tofu-state`.
Neither gets a plan or apply in CI.

Reasons:

- Every output is sealed into a file in git, and the nodes' secret also goes
  into the Talos machine config through `task talos:genconfig` and
  `task talos:apply`. Both happen on the Mac, with the age identity that
  proves each sealed file decrypts. A CI apply would still end in those
  hand steps, plus a bot pull request carrying the ciphertext.
- Cloudflare offers no OIDC trust for its API, so a CI run would need a
  stored token with API Tokens Edit: a credential that can mint every
  other token.
- Tailscale trusts GitHub's OIDC tokens (workload identity federation,
  generally available), but an identity that may create OAuth clients
  (`oauth_keys`) is the strongest Tailscale credential there is. It is not
  worth holding in CI for a module applied twice a year.

The bootstrap credential is made for one run and revoked after it:

| Module | Bootstrap credential | Provider reads it from |
| --- | --- | --- |
| `cloudflare-tokens` | User API token from the "Create Additional Tokens" template: User, API Tokens, Edit; plus Zone, Zone, Read on `lilalala.com` and `nedsi.io` for the zone and permission-group lookups; TTL to the next day | `CLOUDFLARE_API_TOKEN` |
| `tailscale-keys` | OAuth client (Settings, Trust credentials) with `oauth_keys` and `federated_keys`, write, and the tags `tag:k8s-operator` and `tag:talos`, so it may hand them to the clients it creates | `TAILSCALE_OAUTH_CLIENT_ID`, `TAILSCALE_OAUTH_CLIENT_SECRET` |

Tailscale's trust-credential docs do not say whether a credential with
`oauth_keys` and `federated_keys` may create children with scopes it lacks
(`devices:core`, `auth_keys`, `services`, `policy_file`). If the apply is
refused for that, the operator gives the bootstrap client the union of the
child scopes as well and applies again; it is still revoked after the run.

`scripts/tofu.sh` gains one step: for these two modules, when the
provider's variables are unset, it prompts for them with `read -rs` (no
echo) and exports them for the `tofu` process only. It never reads them
from the git-ignored plaintext file, any other file or an argument, so the credential exists
on the Mac only for the run. Revoking the Tailscale bootstrap client does
not revoke the clients it created (Tailscale's trust-credential docs), so
the minted clients outlive it.

Rejected:

- CI apply on `main`, as the issue's wording suggests: the reasons above.
- A long-lived bootstrap credential in the git-ignored plaintext file: the most
  powerful key at rest on the Mac between rotations.
- A plan of the Cloudflare module in CI with a read-only token: another
  hand-made token to store and rotate, for drift that only a console edit
  can cause, and a deleted token already shows as failing renewals and
  external-dns errors.
- A CI plan of `tailscale-keys` with a read-only federated identity:
  `tofu.yaml` plans same-repository pull requests with the plan role and
  `TOFU_STATE_PASSPHRASE`, so any pull request branch could change the
  workflow and decrypt the state, which holds `operator_client_secret` and
  `talos_nodes_client_secret`. Drift comes only from console edits, as for
  Cloudflare.

## Cloudflare tokens

Files under `bootstrap/cloudflare-tokens/`: `providers.tf` (the
`cloudflare` and `time` providers pinned, backend key
`bootstrap/cloudflare-tokens/terraform.tfstate`, the encryption block of
every module), `main.tf`, `variables.tf` (`state_passphrase`), `outputs.tf`,
`seal.tsv`, `.terraform.lock.hcl`.

- Zones by name (`cloudflare_zone` data sources for `lilalala.com` and
  `nedsi.io`) and permission groups by name (`Zone Read`, `DNS Write`, from
  the permission-group list data source), so no ID is copied by hand.
- `cloudflare_api_token.cert_manager` and `.external_dns`, user-owned like
  today's: one policy, effect `allow`, those two permission groups, the two
  zones. Separate tokens, so each can be revoked alone, as today.
- `time_rotating.cert_manager` and `.external_dns`, `rotation_days = 180`;
  each token has `expires_on = timeadd(<its time_rotating>.rfc3339, "5040h")`
  (210 days) and `lifecycle { replace_triggered_by = [<its time_rotating>] }`.
  After 180 days a plan shows the replacement; a rotation is
  `apply -replace=time_rotating.<name>`, which replaces the token with it.
- Outputs `cert_manager_token`, `external_dns_token`, both `sensitive`.

Why both zones: the six Certificates in `gateway` (four for `nedsi.io`
names, two for `lilalala.com`) are issued by `letsencrypt` through this
token, and external-dns publishes HTTPRoute hostnames in both zones.
`docs/secrets.md` says `lilalala.com` only; the task corrects it.

Why 210 days: `secret-age` fails on Mondays once a row is past 180 days,
so a reminder can come up to 7 days late. An expiry at 180 days would break
DNS-01 renewals and DNS updates on the day the reminder fires; 30 days of
grace keeps the enforcement without that outage.

Rejected: no expiry (rotation enforced only by our own check, as today);
`expires_on` at exactly 180 days (above); an IP condition on the WAN
address (it is dynamic, and external-dns must update records after it
changes); account-owned tokens (one person owns the account; the user
tokens behave the same for this use and match today's).

Consumers: cert-manager reads the Secret at each solve, so nothing
restarts. external-dns reads `CF_API_TOKEN` at start: the task bumps a
`restartedAt` pod annotation in `infrastructure/external-dns/values.yaml`
in a second pull request after the sealed file has synced, as
`usage-exporter` does.

## Tailscale keys

Files under `bootstrap/tailscale-keys/`: `providers.tf` (`tailscale`
pinned, tailnet `ned-si.github`, backend key
`bootstrap/tailscale-keys/terraform.tfstate`, the encryption block),
`main.tf`, `variables.tf`, `outputs.tf`, `seal.tsv`, `.terraform.lock.hcl`.
The provider block holds no credential: it reads the bootstrap client from
the environment.

| Resource | Scopes | Tags | Used by |
| --- | --- | --- | --- |
| `tailscale_oauth_client.operator` | `devices:core`, `auth_keys`, `services` | `tag:k8s-operator` | the operator, as today |
| `tailscale_oauth_client.talos_nodes` | `auth_keys` | `tag:talos` | the four nodes' `TS_AUTHKEY` |
| `tailscale_federated_identity.policy_test` | `policy_file:read`, `devices:core:read`, `devices:posture_attributes:read` | - | `tailscale-policy.yaml` on pull requests |
| `tailscale_federated_identity.policy_apply` | `policy_file`, `devices:core:read`, `devices:posture_attributes` | - | `tailscale-policy.yaml` on `main` |

The extra `devices:*` scopes are the ones Tailscale requires next to
`policy_file:read` and `policy_file`.

Every federated identity has issuer `https://token.actions.githubusercontent.com`,
the audience Tailscale generates, and claim rules that bind it to one
workflow and event, the same `sub` values `bootstrap/github-oidc` trusts:

| Identity | `sub` | `job_workflow_ref` |
| --- | --- | --- |
| `policy_test` | `repo:ned-si/homelab:pull_request` | `ned-si/homelab/.github/workflows/tailscale-policy.yaml@*` |
| `policy_apply` | `repo:ned-si/homelab:ref:refs/heads/main` | `ned-si/homelab/.github/workflows/tailscale-policy.yaml@refs/heads/main` |

Pull requests from forks get no OIDC token, as for AWS. Client IDs and
audiences are not secrets: the task writes them into the workflow from
`tofu output`. Sensitive outputs: `operator_client_secret`,
`talos_nodes_client_secret`; plain: `operator_client_id` and the IDs and
audiences of the identities.

Why a separate nodes' client: today the nodes log in with the operator's
client secret, so one secret sits in two places with two rotations, and the
operator's client must own `tag:talos`. With its own client holding only
`auth_keys` and `tag:talos`, the policy drops `tag:k8s-operator` as owner of
`tag:talos` (`"tag:talos": []`): a leaked operator secret can no longer join
a device as a Talos node. The task proves the nodes' client still creates a
`tag:talos` key under that policy by creating a single-use, ephemeral test
key and deleting it.

Why an OAuth client for the nodes and not a `tailscale_tailnet_key`: an
auth key expires within 90 days, and the nodes use it only to log in again
after their state is lost (`TS_AUTH_ONCE=true`; the node key lives on the
EPHEMERAL partition). An expired key would surface only at a node rebuild,
and each renewal is a config apply on four nodes. The OAuth client does not
expire; it rotates with the 180-day class.

Node rollout: after the sealed `talos/talenv.sops.yaml` merges,
`task talos:genconfig`, then `task talos:apply -- <node>` one node at a
time. Only the `ExtensionServiceConfig` changes; Talos restarts the
extension, which keeps its state and does not log in again, so the node
leaves the tailnet for seconds and the LAN is untouched. The old client is
revoked only after all four nodes run the new config.

Operator rollout: after `platform/secrets/tailscale-operator.sops.yaml`
syncs, a `restartedAt` bump on the operator Deployment in a second pull
request; the API proxy and every Tailscale proxy reconnect.

Pentest client: no workflow reads `PENTEST_TS_OAUTH_CLIENT_ID` or
`PENTEST_TS_OAUTH_SECRET`, so the operator revokes the client and deletes
both Actions secrets with the old operator client. The stolen-session
runbook and the setup-credentials table of `docs/pentest/README.md` then
say that the pentest workflow, when it is built (a new issue), runs
`tailscale/github-action` with `oauth-client-id` and `audience` of a
`tailscale_federated_identity` in this module, tag `tag:pentest`, bound to
that workflow file.

Rejected: the operator on a federated identity now (it needs the cluster's
service-account issuer reachable from Tailscale, which #714 builds; a new
issue then); importing the existing clients (the API never returns a
secret, so an imported client could not be sealed); keeping the policy
workflow's OAuth client (a stored secret where none is needed).

## Seal script

`scripts/tofu-seal.sh <module> [--rotate]`, from `scripts/canary-aws-seal.sh`,
generalised by a `seal.tsv` in each module:

```text
# <output>	<sealed file>	<placeholder in the file's .example>	<value pattern>
cert_manager_token	infrastructure/secrets/cloudflare-cert-manager.sops.yaml	PUT_THE_CERT_MANAGER_CLOUDFLARE_TOKEN_HERE	^[A-Za-z0-9_-]{40,}$
```

It reads the outputs once with `scripts/tofu.sh <module> output -json`
into the Python process on stdin and checks every value against its
pattern. Then, for each sealed file named in `seal.tsv`, it takes the
file's `.example` from the `---` line on, replaces each placeholder with
its value, pipes the result into `sops --encrypt --filename-override
<file>`, writes a temporary file next to the target and checks that it
decrypts with the local identity. Only when every temporary file of the
module has passed does it move them all into place, then set their dates
in `ci/secret-rotation.tsv` to the UTC day. On any failure it removes the
temporary files, leaves every sealed file as it was and exits 1. It prints
only the paths it wrote. Without `--rotate` it refuses to replace an
existing file.

`talos/talenv.sops.yaml` gets a template `talos/talenv.sops.yaml.example`
(`TS_OAUTH_SECRET: PUT_THE_TALOS_NODES_CLIENT_SECRET_HERE`), like every
other sealed file.

Rejected: one script per module (the same pipeline twice); writing values
to the git-ignored plaintext file and re-sealing with `scripts/seal-secrets-from-env.sh`
(a plaintext copy of every minted key on disk).

## GitHub Apps

The operator creates three Apps once in the GitHub UI (Settings, Developer
settings, GitHub Apps): GitHub has no API to create an App or one of its
private keys. Each: owner `ned-si`, "Only on this account", webhook off,
installed on `ned-si/homelab` only, one private key downloaded and sealed
or stored at once, the file deleted after.

| App | Repository permissions | Private key goes to | Consumers |
| --- | --- | --- | --- |
| `ned-si-homelab-automation` | Contents, Pull requests, Issues: read and write | Actions secret `HOMELAB_AUTOMATION_APP_KEY` (`gh secret set` from stdin) | `auto-rollback.yaml`, `auto-rollback-lift.yaml` |
| `ned-si-homelab-status` | Commit statuses: read and write | `platform/secrets/argocd-notifications.sops.yaml`, `github-privateKey` | Argo CD Notifications |
| `ned-si-homelab-reader` | Contents, Actions, Checks, Commit statuses, Pull requests, Issues: read | `apps/secrets/homelab-dashboard-github.sops.yaml` and `platform/secrets/github-exporter-github.sops.yaml`, `private-key`; the bootstrap state | the collector's and github-exporter's token sidecars; Argo CD's repository credential |

Metadata read comes with every App. App IDs, client IDs and installation
IDs are not secrets and go into the manifests and workflows.

The reader's permissions are what its consumers call today: the collector
uses `/search/issues`, `actions/workflows/<wf>/runs` (`github.go`) and
GraphQL `/graphql` for lead time (`dora.go`: pull requests and
`mergeCommit.status.contexts`; GraphQL takes no anonymous call);
github-exporter uses `actions/workflows`, `actions/runs/<id>/jobs`,
`check-runs/<id>/annotations`, `pulls` and `issues` (`exporter.py`). An
installation token has only the permissions it is minted with, so
Contents alone would turn those calls into `403`s.

Why three Apps: whoever holds an App's private key can mint a token with
every permission of that App. One App would put Contents write in the
cluster and give the dashboard collector, a pod next to a public web role,
the power to post the status that triggers a rollback. With three, the
cluster holds no write to code, and only Argo CD holds status write.

Rejected: one App (above); keeping fine-grained tokens (they act as the
operator's account, are made by hand and are what the issue removes);
GitHub App workload federation for Actions (public preview since
2026-12-18, organisation-owned Apps only; `ned-si` is a user account).

### Actions

`auto-rollback.yaml` (`act`) and `auto-rollback-lift.yaml` mint a token
with `actions/create-github-app-token` (pinned by SHA, `client-id`, the
private key from `HOMELAB_AUTOMATION_APP_KEY`, `owner: ned-si`,
`repositories: homelab`, and only the job's `permission-*` inputs), and pass
it as `PR_TOKEN`. A token from an App, unlike `GITHUB_TOKEN`, starts `ci` on
the pull request it opens, which is why the PAT existed.

An installation token lives one hour, and the `Keep` step polls up to 60
times a minute. `act` mints one token for `Revert` and a second one right
before `Keep`, and `Keep` gets `MAX_POLLS: 55`, so its last push falls
inside its token's hour. A revert still open after 55 minutes merges on its
own when `ci` passes, as after 60 today.

The drill: a `workflow_dispatch` dry run of `auto-rollback.yaml` gains a
step `token-check`, only on dry runs, that mints the token with `act`'s
permissions and creates and deletes the branch
`auto-rollback/token-check-<run id>`. It proves the key and the write
permission without a revert.

### Argo CD Notifications and the status relay

Today `service.webhook.github-dispatch` sends both the success commit
status and the `argo-degraded` dispatch with `Authorization: Bearer
$github-token`. The webhook takes only static headers, so an installation
token cannot go there. The native `github` service of the
notifications-engine that Argo CD 3.6.7 ships can send a
`repositoryDispatch` with the App's token, but `POST
/repos/{owner}/{repo}/dispatches` needs Contents write, which would put
write to code in the cluster. The status App holds only Commit statuses
write, and a workflow turns its failure status into the dispatch.

New wiring in `bootstrap/argocd-values.yaml`:

- `service.github` with the status App's `appID`, `installationID` and
  `privateKey: $github-privateKey`; the Secret stays
  `argocd-notifications-github`, its key becomes `github-privateKey`. The
  webhook service and `github-token` are removed.
- `template.argocd-commit-status` becomes a `github` template: `repoURLPath`
  the literal `https://github.com/ned-si/homelab.git`, `revisionPath` the
  same revision expression as today's path, `status.state: success`,
  `status.label: argocd/{{ .app.metadata.name }}`, `message: Synced` (the
  status description). The dashboard's DORA figures read these statuses
  unchanged.
- The three `argo-degraded-*` templates become `github` templates with
  `status.state: failure`, `status.label:
  argocd-rollback/{{ .app.metadata.name }}`, `message` the trigger
  (`on-sync-failed`, `on-health-degraded`, `on-health-progressing`), and a
  `revisionPath` that picks this repository's revision with today's
  fallbacks (`syncResult.revision`, this repository's entry of
  `syncResult.revisions`, then `operation.sync.revision` and its list).
  Triggers, conditions and `oncePer` stay as they are.
- The subscription's recipient becomes `github` (the service, no
  recipient value) instead of `github-dispatch`; its four triggers stay.

New workflow `.github/workflows/argo-status-relay.yaml`:

- `on: status` and `workflow_dispatch` (inputs `context`, `sha`, always a
  dry run). `permissions: {}`; the job has `contents: write`, which a
  `repository_dispatch` needs.
- The job runs when `github.event.sender.login` is
  `ned-si-homelab-status[bot]` and the context starts with `argocd`, or on
  `workflow_dispatch`. Its script, `scripts/ci/argo-status-relay.sh`, reads
  every value from `env`, exits 0 for an `argocd/` status (a success; the
  run shows the sender check works), and for a `failure`
  `argocd-rollback/<app>` status checks `<app>` against
  `^[a-z0-9][a-z0-9-]{0,62}$`, the SHA against `^[0-9a-f]{40}$` and the
  description against the three triggers, then sends `argo-degraded` with
  `{"app", "trigger", "revision"}` (and `"dry_run": true` on
  `workflow_dispatch`) with `GITHUB_TOKEN`. GitHub starts workflows on a
  `repository_dispatch` sent with `GITHUB_TOKEN`.
- `auto-rollback.yaml` does not change its trigger, payload handling or
  run name, so its guard rails and the several-apps check are untouched.

Cost: every commit status on the repository starts a relay run. Argo CD
writes the only ones today, one per application that synced a new revision.
The latency added before `decide` is the relay run, well under the
300-second outage-guard wait.

Rejected: the `github` service's `repositoryDispatch` (supported by the
notifications-engine Argo CD 3.6.7 ships): a dispatch needs Contents write
on the status App, which would put write to code in the cluster; an
in-cluster job that mints an installation token into the
Secret every 50 minutes (Secret write in `argo` and a component that makes
credentials inside the cluster, which the issue rules out); `deployment` and
`deployment_status` (each app would appear as an environment on the public
repository page); `on: status` in `auto-rollback.yaml` itself (every status
would add a run the several-apps check counts); keeping a fine-grained token
for the webhook only (Contents write in the cluster, the reason for this
change).

### Token sidecar

A new subcommand of the `homelab-dashboard` binary:

```text
homelab-dashboard github-app-token --app-id <id> --installation-id <id> \
  --key-file /var/run/secrets/github-app/private-key \
  --repository homelab \
  --permissions contents:read,actions:read,checks:read,statuses:read,pull_requests:read,issues:read \
  --out /var/run/secrets/github/token --every 50m

homelab-dashboard github-app-token --check --out /var/run/secrets/github/token
```

It signs an RS256 JWT for the App (issued 60 s in the past, expiring in
9 minutes, as GitHub asks), calls
`POST /app/installations/<id>/access_tokens` limited to the repository and
permissions given, writes the token to `--out` through a temporary file and
a rename, and repeats every `--every`, retrying a failure with backoff
capped at 5 minutes. When the written token's `expires_at` passes without
a new one, it removes `--out`, so the consumers fall back to anonymous
calls instead of sending an expired token and getting `401`. It logs the
expiry, never the token, and exposes no port.

`--check` exits 0 when `--out` holds a token written less than 55 minutes
ago (its modification time; a token lives 60 minutes, so it is valid for
more than 5 minutes more), and 1 otherwise. It is the sidecar's startup
probe.

Standard library only (`crypto/rsa`, `crypto/x509`, `encoding/pem`,
`net/http`); tests with `httptest` cover the JWT claims and signature, the
request body, the atomic write, the retry, the removal of an expired token
and `--check` on a missing, fresh and old file.

In the collector and github-exporter pods it runs as a native sidecar
(`initContainers` with `restartPolicy: Always`), from the pinned
`homelab-dashboard` image, with the hardening of its pod. The App key
Secret is mounted into the sidecar only; a `medium: Memory` `emptyDir`
(1Mi) is mounted at `/var/run/secrets/github` in both containers. The
consumers already read that file before each call and treat a missing file
as no token, so they need no code change. The sidecar has

```yaml
startupProbe:
  exec:
    command: ["/homelab-dashboard", "github-app-token", "--check", "--out", "/var/run/secrets/github/token"]
  periodSeconds: 2
  failureThreshold: 150
```

so the main container starts only once the first token is written (the
image is distroless, with the binary at `/homelab-dashboard` and no `test`
binary). github-exporter's `starting` line and its first collection then
run with a token; after 5 minutes without a token the pod fails to start
and shows it. The `--app-id` and `--installation-id` values sit in the
manifests.

Rejected: JWT signing in github-exporter (Python's standard library cannot
sign RS256, and a dependency means a custom image); the logic inside the
collector only (github-exporter would still need it); a shared token
service (a Deployment and a network path for a token).

### Argo CD repository credential

`bootstrap/main.tf` `kubernetes_secret_v1.repo_credentials` keeps its name,
namespace and label, and its data becomes `type`, `url`, `githubAppID`,
`githubAppInstallationID` and `githubAppPrivateKey`. Variables
`github_app_id`, `github_app_installation_id` and `github_app_private_key`
(sensitive, passed as `TF_VAR_github_app_private_key` from the decrypted
reader key, never a file) replace `git_username` and `git_token` in
`bootstrap/variables.tf`; `terraform.tfvars.example`, the state comment of
`bootstrap/providers.tf` ("the Git PAT") and the `TF_VAR_git_token` hint
of `scripts/secrets-inventory.sh` follow.

The apply is targeted: `scripts/tofu.sh bootstrap plan
-target=kubernetes_secret_v1.repo_credentials` must show only that Secret
changing in place; then the same `apply`. The root module also needs
`TF_VAR_sops_age_key` (required, no default; exported as in
`docs/bootstrap.md`, "OpenTofu alternative") and the admin kubeconfig at
its default `kubeconfig_path`, which its providers read. An untargeted apply of the
bootstrap root would also move the Cilium and Argo CD releases, which Argo
CD owns.

Why keep a credential at all: the repository is public, but anonymous git
and API traffic shares the home address's rate limit with
`website-publisher` and every other anonymous caller.

### Scorecard

`SCORECARD_TOKEN` stays a fine-grained token, read-only on this
repository. With `publish_results: true`, Scorecard accepts a job of only
`actions/checkout`, `actions/upload-artifact`,
`github/codeql-action/upload-sarif`, `ossf/scorecard-action` and
`step-security/harden-runner`: no step can mint an App token, and a token
cannot pass from another job. It is the one documented exception among
the fine-grained tokens, in `docs/secrets.md`.

### Pentest App

The pentest GitHub App (`docs/pentest/README.md`, Setup credentials) was
made in the UI on 2026-11-09; its ID and key are the Actions secrets
`PENTEST_APP_ID` and `PENTEST_APP_PRIVATE_KEY`. It is already an App, so
nothing replaces it. Task 7 gives it a row in `docs/secrets.md` (source:
GitHub App, made in the UI; class `api-token`; rotation: a second key in
the App's settings, store it, delete the old one) among the credentials
nothing checks yet. Its `actions-secret:PENTEST_APP_PRIVATE_KEY` row in
`ci/secret-rotation.tsv` comes with the pentest workflow that reads it:
`secret_rotation.py coverage` fails an `actions-secret:` row no tracked
workflow reads.

Rejected: dropping `repo_token` (the default token cannot read classic
branch protection, so the Branch-Protection check would lose its score);
publishing off (the README badge).

## Rotation records

| Row | Class | After this spec |
| --- | --- | --- |
| `infrastructure/secrets/cloudflare-cert-manager.sops.yaml` | `api-token` | date of the apply |
| `infrastructure/secrets/cloudflare-external-dns.sops.yaml` | `api-token` | date of the apply |
| `platform/secrets/tailscale-operator.sops.yaml` | `api-token` | date of the apply |
| `talos/talenv.sops.yaml` | `api-token` | date of the apply |
| `platform/secrets/argocd-notifications.sops.yaml` | `api-token` | status App key |
| `apps/secrets/homelab-dashboard-github.sops.yaml` | `api-token` (was `credential`) | reader App key |
| `platform/secrets/github-exporter-github.sops.yaml` | `api-token` (was `credential`) | reader App key |
| `actions-secret:HOMELAB_AUTOMATION_APP_KEY` | `api-token` | new row |
| `actions-secret:SCORECARD_TOKEN` | `api-token` | unchanged |

The reader key also sits in the encrypted bootstrap state; it rotates with
its two sealed copies, in the same task run, like `RESTIC_PASSWORD`'s copies.
A GitHub App rotation: generate a second key in the App's settings, seal or
store it, merge, prove the consumer, delete the old key.

## Docs

Each task updates the docs of what it changes, so they are true after each
merge: `docs/secrets.md` (rotation table rows, the `actions-secret` list,
the class table), `docs/remote-access.md` (Talos API auth key, policy
workflow), `docs/bootstrap.md` (the repository credential),
`docs/decisions.md` ("Automatic rollback": the App, the relay),
`docs/homelab-dashboard.md` and `docs/observability.md` (the sidecar),
`docs/networking.md` (the zones of the Cloudflare tokens),
`docs/pentest/README.md` and `docs/pentest/runbooks/stolen-session.md`
(the pentest Tailscale client), and the comments
of `tofu.yaml` and the modules. The last task writes the section "Minted by
OpenTofu" of `docs/secrets.md` (which credential comes from where, the
bootstrap credentials, the rotation commands) and its "Why it is like
this" entries, then closes the spec.

## Verification

| Step | Check | Rollback |
| --- | --- | --- |
| Cloudflare apply and seal | the token verify call and policy read; external-dns logs after the restart; a `cmctl renew` of `techradar-nedsi-io` | revert the sealed files' PR: the old tokens still work until the operator deletes them, which happens only after these checks |
| Tailscale operator | operator Ready; `kubectl get nodes` through the API proxy; Tailscale proxies (`tag:k8s`) online in the console | revert the sealed file and the restart; the old client lives until all checks pass |
| Talos nodes | per node, `talosctl -n talos-<node> version` over the tailnet and `talosctl -n <LAN IP> health` | `task talos:apply -- <node>` from the previous commit; the old client is still valid |
| Policy workflow | green `test` on the PR, green `apply` after the merge | revert the workflow PR; the old OAuth client is deleted only after a green `apply` |
| `tag:talos` owner | the `test` action, then a test key from the nodes' client | revert the policy line |
| Actions App | the `token-check` dry run | revert; `AUTO_ROLLBACK_TOKEN` stays until the Argo CD task has merged too |
| Argo CD Notifications and relay | the next `argocd/<app>` status by the status App; `success` relay runs; a relay `workflow_dispatch` ending in an `auto-rollback` dry run | revert the values and the sealed file; the old PAT still works until deleted |
| Token sidecar | `homelab_dashboard_github_token_valid` 1 across a refresh; github-exporter `"token": true`; no `401` or `403` in either consumer and no `block failed` warning for a GitHub figure; `lead_time_seconds` after a refresh | revert; consumers fall back to anonymous calls on a missing file |
| Argo CD repository credential | targeted plan; `root` reconciles the next commit; no repo-server authentication error | re-apply the target with the old PAT, kept until this check passes |

Unit, in CI: `tofu fmt` and `tofu validate` of both modules in the `ci` job;
`tests/test_tofu_seal.py` and `tests/test_tofu_sh.py` with stubs;
`tests/test_argocd_notifications.py` for the new templates;
`tests/test_argo_status_relay.py` for the relay's parsing and refusals;
the Go tests of the sidecar; `secret_rotation.py coverage`. Live,
read-only except the drills and the `cmctl renew` named above.

Not testable without breaking an app: a real `argo-degraded` from a failing
sync through the relay. The template tests, the relay tests, the success
runs that prove the sender check and the dispatch drill cover each link.
