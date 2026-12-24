---
kind: change
status: active
created: 2026-12-23
issue: 715
---
# Requirements: api-keys-from-iac

## Introduction

The credentials the cluster and CI hold for outside accounts are made by
hand in web consoles today: two Cloudflare API tokens, three Tailscale
OAuth clients (the operator's, sealed in two places, and two in Actions
secrets: the policy workflow's and the pentest's), five GitHub personal
access tokens and the pentest GitHub App. Each rotation is a console
session, a copy and paste into the git-ignored plaintext file and a re-seal. Issue #715
asks for every key that has an API to be created by OpenTofu, for a GitHub
App instead of the fine-grained tokens, and for TrueNAS, Plex and Home
Assistant tokens to stay manual.

What the issue already decided:

- Cloudflare tokens come from `cloudflare_api_token`; the Tailscale
  operator's client and the nodes' auth credential come from the Tailscale
  provider; a GitHub App replaces the fine-grained tokens.
- Keys for outside accounts are made by OpenTofu, never minted by something
  running in the cluster. This spec reads that as: no in-cluster controller
  creates credentials at an outside account. A consumer that exchanges its
  own key for a short-lived token at use (a GitHub App installation token,
  a Tailscale access token) is not minting a key.
- TrueNAS, Plex and Home Assistant tokens stay manual.

The issue's "CI with GitHub OIDC" holds where the outside account trusts
GitHub's OIDC tokens and nothing has to be sealed into git: the tailnet
policy workflow runs on federated identities with no stored secret. The
two minting modules are applied by
hand from the Mac, because their outputs must be sealed into SOPS files and
into the Talos config, Cloudflare has no OIDC trust, and a CI identity that
may create Tailscale OAuth clients would be the most powerful credential
in CI ([design, Where the modules run](design.md#where-the-modules-run)).

Non-goals are under [Out of scope](#out-of-scope). The secrets rules this
spec keeps are in [access-identity](../access-identity/requirements.md)
(Requirement 5) and [docs/secrets.md](../../../docs/secrets.md).

## Glossary

- **Minting module**: an OpenTofu root module under `bootstrap/` whose
  resources are credentials at an outside account:
  `bootstrap/cloudflare-tokens/` and `bootstrap/tailscale-keys/`.
- **Bootstrap credential**: the short-lived credential the operator creates
  in a console for one hand apply of a minting module and revokes after it.
  It is never written to a file, a variable file, git or an Actions secret.
- **Seal script**: `scripts/tofu-seal.sh`, which reads a minting module's
  outputs and writes them as SOPS ciphertext into the sealed files its
  `seal.tsv` names, printing nothing but the paths.
- **Federated identity**: a Tailscale trust credential that exchanges a
  GitHub Actions OIDC token for a Tailscale access token
  (`tailscale_federated_identity`); it has a client ID and an audience, and
  no secret.
- **GitHub App**: an App owned by the account `ned-si`, installed on
  `ned-si/homelab` only. Its consumers hold its private key and exchange it
  for an installation token that lives one hour.
- **Status relay**: the workflow `argo-status-relay.yaml`, which turns a
  failure commit status from Argo CD into the `argo-degraded`
  `repository_dispatch` that starts `auto-rollback.yaml`.
- **Token sidecar**: the subcommand `homelab-dashboard github-app-token`,
  run as a native sidecar, which writes a fresh installation token into a
  memory volume every 50 minutes.
- **Rotation record**: the row of a sealed file or Actions secret in
  `ci/secret-rotation.tsv` (class and last-set date).

## Requirements

### Requirement 1: Cloudflare tokens from OpenTofu

**User story:** As the operator, I want the cert-manager and external-dns
tokens created by OpenTofu with an enforced expiry, so that a rotation is
one command and a forgotten one cannot run forever.

#### Acceptance criteria

1. THE module `bootstrap/cloudflare-tokens/` SHALL create one
   `cloudflare_api_token` for cert-manager and one for external-dns, each
   with Zone Read and DNS Write on the zones `lilalala.com` and `nedsi.io`
   and nothing else (`tofu validate` in the `ci` job; a live read of each
   token's policies with the bootstrap credential, recorded in the PR).
2. EACH token SHALL carry `expires_on` 210 days after it is created, so
   Cloudflare refuses it 30 days after its 180-day rotation period ends
   (`tofu validate`; the token's `expires_on` in the live read).
3. WHEN the tokens are applied THE seal script SHALL write them to
   `infrastructure/secrets/cloudflare-cert-manager.sops.yaml` and
   `cloudflare-external-dns.sops.yaml`, key `api-token`, and set both rows
   of `ci/secret-rotation.tsv` to the day of the apply
   (`secret_rotation.py coverage` in repo-policy; `sops --decrypt` in the
   seal script).
4. WHEN the new tokens are live THE external-dns pod SHALL run with the new
   token and cert-manager SHALL renew a certificate with it, before the old
   tokens are deleted (Cloudflare's `GET /user/tokens/verify` answers
   `active` for each sealed token, sent with `curl -H @<(...)`;
   external-dns logs with no `403` after its restart; Certificate
   `gateway/techradar-nedsi-io` `Ready=True` with a new `notBefore` after
   `cmctl renew`; all recorded in the PR without values).
5. THE module SHALL have no plan or apply in CI: Cloudflare has no OIDC
   trust, and a stored token able to read or create tokens is what this
   change removes (`tofu.yaml` lists no `cloudflare-tokens` path; review).

### Requirement 2: Tailscale credentials from OpenTofu

**User story:** As the operator, I want the operator's client, the nodes'
auth credential and the policy workflow's credential made by OpenTofu,
each with only its own scopes, so that one leak does not open the others.

#### Acceptance criteria

1. THE module `bootstrap/tailscale-keys/` SHALL create the operator's
   OAuth client (scopes `devices:core`, `auth_keys`, `services`; tag
   `tag:k8s-operator`) and a separate nodes' OAuth client (scope
   `auth_keys`; tag `tag:talos`) (`tofu validate` in the `ci` job; the
   plan in the task's PR).
2. WHEN the clients are applied THE seal script SHALL write the operator's
   client to `platform/secrets/tailscale-operator.sops.yaml`
   (`client_id`, `client_secret`) and the nodes' client secret to
   `talos/talenv.sops.yaml` (`TS_OAUTH_SECRET`), and set both rotation
   records (`secret_rotation.py coverage`; `sops --decrypt` in the seal
   script).
3. WHEN the new operator client is live THE Tailscale operator SHALL run
   with it and the Kubernetes API proxy SHALL answer over the tailnet; WHEN
   each node has the new machine config THE node SHALL stay reachable with
   `talosctl` over the tailnet (operator pod Ready and `kubectl --context
   <tailnet context> get nodes`; `talosctl -n talos-<node> version` per
   node, recorded in the PR).
4. THE workflow `tailscale-policy.yaml` SHALL test pull requests with a
   federated identity that has `policy_file:read` and apply on `main` with
   one that has `policy_file`, each bound to that workflow file and its
   event, and the Actions secrets `TS_POLICY_OAUTH_CLIENT_ID` and
   `TS_POLICY_OAUTH_SECRET` SHALL be deleted (a green `test` run on the
   task's PR and a green `apply` run after its merge; `gh secret list`
   shows neither).
5. WHEN the nodes have moved THE tailnet policy SHALL leave `tag:talos`
   with no tag owner, so the operator's client can no longer tag a device
   as a Talos node, and the nodes' client SHALL still create a `tag:talos`
   key under that policy (the `test` action on the PR; a live test key
   created and deleted with the nodes' client, recorded in the PR).
6. THE pentest Tailscale OAuth client SHALL be revoked and the Actions
   secrets `PENTEST_TS_OAUTH_CLIENT_ID` and `PENTEST_TS_OAUTH_SECRET`
   deleted, since no workflow reads them; the pentest docs SHALL say that a
   federated identity of `bootstrap/tailscale-keys` replaces it when the
   pentest workflow is built (`gh secret list` shows neither; the
   trust-credential list, names in the PR; review of
   `docs/pentest/runbooks/stolen-session.md`).

### Requirement 3: GitHub Apps instead of fine-grained tokens

**User story:** As the operator, I want each GitHub consumer on an App
installation token that lives an hour and carries only its own
permissions, so that no long-lived token acts as my account.

#### Acceptance criteria

1. THREE GitHub Apps SHALL exist, owned by `ned-si`, installable on that
   account only, installed on `ned-si/homelab` only, with no webhook:
   `ned-si-homelab-automation` (Contents, Pull requests, Issues: read and
   write), `ned-si-homelab-status` (Commit statuses: read and write) and
   `ned-si-homelab-reader` (Contents, Actions, Checks, Commit statuses,
   Pull requests, Issues: read) (the App settings pages,
   recorded in each PR; `gh api /repos/ned-si/homelab/installation` per
   App).
2. THE workflows `auto-rollback.yaml` and `auto-rollback-lift.yaml` SHALL
   open, update and merge their pull requests with an installation token
   of `ned-si-homelab-automation` minted in the job, and no workflow SHALL
   read `AUTO_ROLLBACK_TOKEN` (`rg AUTO_ROLLBACK_TOKEN .github scripts`
   finds nothing; a dry-run drill that mints the token and creates and
   deletes a branch, recorded in the PR).
3. ARGO CD Notifications SHALL post commit statuses through its native
   `github` service with `ned-si-homelab-status`, and its webhook service
   SHALL be removed (`tests/test_argocd_notifications.py`; the next
   `argocd/<app>` status on `main` created by `ned-si-homelab-status[bot]`).
4. WHEN Argo CD reports a sync failure, a Degraded health or a stuck
   Progressing health that today sends `argo-degraded` THE status App
   SHALL post a `failure` status `argocd-rollback/<app>` with the trigger
   as its description, and THE status relay SHALL send the same
   `argo-degraded` `repository_dispatch` (app, trigger, revision) that
   starts `auto-rollback.yaml` unchanged
   (`tests/test_argocd_notifications.py`; `tests/test_argo_status_relay.py`;
   a `workflow_dispatch` drill of the relay that ends in an
   `auto-rollback` dry run, recorded in the PR).
5. THE status relay SHALL act only on statuses whose sender is
   `ned-si-homelab-status[bot]`; every `argocd/` status from that App SHALL
   produce a relay run that succeeds without dispatching, so a wrong
   sender check shows on the first sync (`tests/test_argo_status_relay.py`;
   `gh run list --workflow argo-status-relay.yaml` after the first sync
   shows `success` runs, recorded in the PR).
6. THE homelab-dashboard collector and github-exporter SHALL read an
   installation token of `ned-si-homelab-reader` from their existing token
   path, written by the token sidecar, with no change to their own code,
   and SHALL start only once the first token is written
   (`homelab_dashboard_github_token_valid` is 1 for an hour, across a token
   refresh; github-exporter's `starting` line shows `"token": true`;
   neither consumer logs a `401` or a `403` for an hour, and the collector
   logs no `block failed, last value kept` for a GitHub figure;
   `lead_time_seconds` is present after a refresh; `go test ./...` in
   `dashboard/` for the sidecar; all recorded in the PR).
7. THE Argo CD repository credential `argo/homelab-repo` SHALL use
   `githubAppID`, `githubAppInstallationID` and `githubAppPrivateKey` of
   `ned-si-homelab-reader`, and `bootstrap/variables.tf` SHALL have no
   `git_username` or `git_token` variable (`tofu validate`; a targeted plan that changes only
   that Secret; Application `root` reconciles the next commit on `main`).
8. WHEN every consumer of a fine-grained token has moved THE operator SHALL
   delete that token: the four of the inventory other than Scorecard's,
   and THE Actions secret `AUTO_ROLLBACK_TOKEN` SHALL be deleted (the
   operator's fine-grained token list, by token name in the PR;
   `gh secret list`).
9. THE Scorecard token `SCORECARD_TOKEN` SHALL stay a fine-grained token,
   documented as the one exception with its reason (`docs/secrets.md`,
   review).
10. THE pentest GitHub App SHALL be listed in `docs/secrets.md` with its
    source (made in the GitHub UI), the Actions secrets `PENTEST_APP_ID`
    and `PENTEST_APP_PRIVATE_KEY`, class `api-token` and its rotation; its
    rotation record SHALL come with the workflow that reads it, because
    `secret_rotation.py coverage` fails an `actions-secret:` row that no
    workflow reads (review; `secret_rotation.py coverage`).

### Requirement 4: Minted values reach SOPS without being seen

**User story:** As the operator of a public repository, I want a minted key
to go from OpenTofu into a SOPS file with no copy anywhere else, so that a
rotation leaves nothing to clean up.

#### Acceptance criteria

1. THE seal script SHALL pass every value from `tofu output -json` to
   `sops --encrypt` through pipes only: no plaintext file, no value in
   argv, stdout or stderr, and SHALL check each value's shape before
   sealing (`tests/test_tofu_seal.py` with a stub `tofu` and `sops`,
   asserting the outputs and the process arguments hold no value).
2. IF a value has the wrong shape, an encryption fails or a sealed file
   does not decrypt with the local identity THEN the seal script SHALL
   write nothing and exit 1, leaving every existing sealed file of the
   module unchanged, also when the failure is on its second file
   (`tests/test_tofu_seal.py`).
3. THE seal script SHALL refuse to replace an existing sealed file without
   `--rotate` (`tests/test_tofu_seal.py`).
4. THE state of every minting module SHALL be in the existing state bucket
   with client-side encryption enforced for state and plans, like every
   other module (`tofu validate`; review of `providers.tf`).
5. A rotation SHALL be `scripts/tofu.sh <module> apply -replace=<resource>`
   then `scripts/tofu-seal.sh <module> --rotate`, then the merge
   (`docs/secrets.md`, review).

### Requirement 5: No standing credential that can mint

**User story:** As the operator, I want no stored credential able to create
other credentials, so that the most powerful key exists only for the
minutes of an apply.

#### Acceptance criteria

1. THE Cloudflare bootstrap credential SHALL be a user API token with API
   Tokens Edit and Zone Read on the two zones, expiring the next day, and
   THE Tailscale bootstrap credential SHALL be an OAuth client with
   `oauth_keys` and `federated_keys`; the operator SHALL revoke each after
   the run (the console lists, recorded in the PR without values).
2. `scripts/tofu.sh` SHALL read a bootstrap credential only from its
   environment or a silent prompt, never from a file or an argument
   (`tests/test_tofu_sh.py` with a stub `tofu`).
3. NO Actions secret, sealed file or cluster Secret SHALL hold a credential
   that can create Cloudflare tokens, Tailscale trust credentials or GitHub
   App keys (review of `gh secret list` and of the sealed files'
   templates).

### Requirement 6: Documented and recorded

**User story:** As someone rebuilding this homelab, I want to know where
each outside credential comes from and how to rotate it.

#### Acceptance criteria

1. `docs/secrets.md` SHALL list, for every outside credential, its source
   (a minting module, a GitHub App, or manual with the reason), its sealed
   file or Actions secret and its rotation, and its "Why it is like this"
   SHALL hold the decisions of this spec with their rejected options
   (review; links resolve in repo-policy).
2. EVERY sealed file and Actions secret this spec adds or changes SHALL
   have its rotation record in the PR that changes it, the GitHub App keys
   in class `api-token` (`secret_rotation.py coverage`).
3. `docs/remote-access.md`, `docs/bootstrap.md`, `docs/decisions.md`
   (automatic rollback) and `docs/homelab-dashboard.md` SHALL describe the
   new credentials, with nothing left about the tokens they replace
   (review; `rg -n 'AUTO_ROLLBACK_TOKEN|git_token|TS_POLICY_OAUTH' docs
   .github bootstrap scripts` finds nothing).

## Decided defaults

| Topic | Default | Reason |
| --- | --- | --- |
| Where the minting modules run | By hand from the Mac with `scripts/tofu.sh` and a bootstrap credential | Outputs are sealed into git and the Talos config on the Mac; no Cloudflare OIDC; no minting identity in CI ([design](design.md#where-the-modules-run)) |
| Cloudflare token expiry | `expires_on` 210 days after creation | Cloudflare enforces rotation 30 days after the weekly `secret-age` failure, not on the same day |
| Cloudflare zones | `lilalala.com` and `nedsi.io`, Zone Read and DNS Write | Both zones have certificates by DNS-01 and records by external-dns today |
| Cloudflare IP condition | None | The WAN IP is dynamic; external-dns must keep working after it changes |
| Tailscale nodes' credential | Its own OAuth client, scope `auth_keys`, tag `tag:talos`, no expiry | A tailnet key expires in 90 days at most, and each renewal is a config apply on four nodes |
| Tailscale policy workflow | Federated identities, no stored secret | gitops-acl-action v1.5.2 takes a client ID and an audience |
| Tailscale CI plan | None | The plan job holds the state passphrase on same-repository pull requests, and the state holds the minted client secrets; drift comes only from console edits ([design](design.md#where-the-modules-run)) |
| Pentest Tailscale client | Revoked, its two Actions secrets deleted | No workflow reads it; a federated identity replaces it when the pentest workflow is built |
| Pentest GitHub App | Kept, documented in `docs/secrets.md`; rotation record with its workflow | Its key cannot come from an API; `coverage` fails a row no workflow reads |
| Tailscale operator | OAuth client, sealed | Its federated identity needs a public service-account issuer, which #714 builds |
| GitHub | Three Apps: automation (Actions), status (Argo CD Notifications), reader (Argo CD repository, dashboard, github-exporter) | A key held in the cluster can mint only its App's permissions; one App would put Contents write in the cluster |
| GitHub App keys | Created in the GitHub UI by the operator, class `api-token` (180 days) | GitHub has no API to create an App or its private key |
| GitHub App federation | Not used | The preview of 2026-12-18 supports organisation-owned Apps only; `ned-si` is a user account |
| Argo CD failure signal | Commit status `argocd-rollback/<app>` from the status App, relayed to the unchanged `argo-degraded` dispatch | A `repository_dispatch` needs Contents write; the status App holds only Commit statuses write, so the cluster cannot write code |
| Scorecard | Keeps `SCORECARD_TOKEN`, fine-grained, read-only | Publishing results limits the job to five approved actions, none of which mints a token |
| Token sidecar | A subcommand of the homelab-dashboard binary | One Go implementation for both consumers; Python's standard library cannot sign RS256 |
| Operator questions | None | The operator's hands-on steps (bootstrap credentials, the three Apps, deleting old tokens) are in the tasks |

## Out of scope

- TrueNAS, Plex and Home Assistant tokens: manual (issue #715).
- Keys of apps inside the homelab (Immich, Jellyfin, Mealie, Paperless,
  Keycloak clients, the healthchecks.io read-only key): their APIs are the
  apps' own and the existing rotation rules cover them.
- AWS keys: already outputs of `bootstrap/aws-backup`.
- The Tailscale operator on a federated identity: a new issue once #714 has
  published the cluster's service-account issuer.
- The pentest workflow that would read the pentest credentials: a new
  issue.
- Managing the tailnet policy itself with OpenTofu (`tailscale_acl`): the
  policy workflow stays.
- Organisation-owned Apps to get GitHub App federation.
