# Tasks: api-keys-from-iac

One PR per task, in order, each `Spec: api-keys-from-iac#<n>`, merged with
`scripts/pr-merge.sh`; CI is the gate. Tasks marked **live** change a
credential that the cluster, the nodes or CI use, and merge only on
weekdays 09:00-16:59 Zurich with the operator reachable. Task 5 is node
work: an etcd snapshot (`talosctl etcd snapshot`) first, then
`scripts/maintenance-silence.sh node/<node> 30m "<reason, PR #>"` per node,
one node at a time. No task changes data, so no backup is taken (24 h
freshness rule). An old credential is deleted only after its replacement
has passed the task's check, so each live task rolls back by a revert while
the old one still works ([design, Verification](design.md#verification)).

Operator hands-on steps, which no agent can do: the bootstrap credentials
and the applies (the AWS login for the state is the operator's), creating
the three GitHub Apps and their keys, and deleting the old tokens and
clients in the consoles. Each task lists its steps; the agent prepares the
PR and the commands and runs the read-only checks. The one live write an
agent may run is task 2's `cmctl renew`, with the admin kubeconfig. The Cloudflare tasks
merge before 2027-04-03, the Tailscale ones before 2027-04-14 and tasks 7-8
before 2027-04-05, when today's tokens fall due.

Model and effort per [agent-models.md](../../steering/agent-models.md):
each task names its areas and the model that writes it. Defaults:
[requirements.md](requirements.md#decided-defaults).

- [ ] 1. The seal script and the bootstrap prompt. Areas: `scripts/`,
      `talos/`, `tests/`. Model: claude-opus-5.5 high.
      Files: `scripts/tofu-seal.sh` ([design, Seal
      script](design.md#seal-script)); in `scripts/tofu.sh`, the silent
      prompt for `CLOUDFLARE_API_TOKEN` (module `bootstrap/cloudflare-tokens`)
      and `TAILSCALE_OAUTH_CLIENT_ID`, `TAILSCALE_OAUTH_CLIENT_SECRET`
      (module `bootstrap/tailscale-keys`) when unset, exported to `tofu`
      only; `talos/talenv.sops.yaml.example`; `tests/test_tofu_seal.py`
      and `tests/test_tofu_sh.py` with stub `tofu` and `sops` on `PATH`.
      Check: both tests pass in the `tests` job and assert no value in
      stdout, stderr or any stub's argv, nothing written on a bad shape, a
      failed encryption or a failed decrypt, both sealed files and the
      rotation records unchanged and no temporary file left when the
      second of two files fails, a refusal without `--rotate`, and the
      rotation record set to the UTC day; shellcheck passes.
      [4.1-4.3, 5.2]
- [ ] 2. Cloudflare tokens minted and sealed (**live**). Areas:
      `bootstrap/`, `infrastructure/`, `ci/`, `.github/`, `docs/`. Model:
      claude-opus-5.5 high.
      Files: `bootstrap/cloudflare-tokens/` ([design, Cloudflare
      tokens](design.md#cloudflare-tokens)) with its lock file for
      `darwin_arm64` and `linux_amd64`, its `seal.tsv`; the module in the
      `tofu init + validate` loop of `.github/workflows/ci.yaml`; the two
      sealed files and their rows in `ci/secret-rotation.tsv` (written by
      the seal script); the Cloudflare row and zones in `docs/secrets.md`
      and `docs/networking.md`.
      Operator: create the bootstrap token (design, Where the modules run),
      `scripts/tofu.sh bootstrap/cloudflare-tokens init`, `plan`, `apply`,
      `scripts/tofu-seal.sh bootstrap/cloudflare-tokens --rotate`, push.
      Check: the plan creates two tokens and two `time_rotating` and
      nothing else; a read of both tokens' policies and `expires_on`, and
      `GET /user/tokens/verify` `active` for each sealed token (`curl -H
      @<(...)`), recorded in the PR without values; after the sync, the
      operator, or the agent with the admin kubeconfig as this task's one
      allowed live write, runs `cmctl renew -n gateway techradar-nedsi-io`
      with `cmctl` v2.7.0 (`cmctl_darwin_arm64` from the
      `cert-manager/cmctl` release, SHA-256
      `ef60662d2d1c35077680a65271541e4ea64a552693ab176ce2068c406bed0038`,
      checked with `shasum -a 256` before use), and the Certificate ends
      `Ready=True` with a new `notBefore`; `secret_rotation.py coverage`
      passes. The old tokens stay until task 3.
      [1.1-1.3, 1.5, 4.4, 5.1, 6.2]
- [ ] 3. external-dns on the new token, the old Cloudflare tokens deleted
      (**live**). Areas: `infrastructure/`, `docs/`. Model:
      claude-opus-5.5 high.
      Files: a `restartedAt` pod annotation in
      `infrastructure/external-dns/values.yaml`, `task render`.
      Operator, after the check: delete the two old tokens and the
      bootstrap token in the Cloudflare dashboard.
      Check: external-dns restarted after the Secret had synced, logs with
      no `403` for 15 minutes and one record update or `All records are
      already up to date`; after the deletions, the token list shows the
      two minted tokens only (names in the PR).
      [1.4, 5.1]
- [ ] 4. Tailscale module and the policy workflow on federated identities
      (**live**). Areas: `bootstrap/`, `platform/`, `talos/`, `ci/`,
      `.github/`, `docs/`. Model: claude-opus-5.5 high.
      Files: `bootstrap/tailscale-keys/` ([design, Tailscale
      keys](design.md#tailscale-keys)) with its lock file and `seal.tsv`;
      the module in the `ci.yaml` validate loop (no `tofu.yaml` plan);
      `tailscale-policy.yaml` on `policy_test` and `policy_apply`
      (`oauth-client-id`, `audience`, `id-token: write`, no secret); the
      sealed `platform/secrets/tailscale-operator.sops.yaml` and
      `talos/talenv.sops.yaml` with their rotation records; the
      `tailscale-policy` text in `docs/remote-access.md`.
      Operator: create the bootstrap client, `scripts/tofu.sh
      bootstrap/tailscale-keys init`, `plan`, `apply` (if Tailscale
      refuses child scopes the bootstrap client lacks, add them to it and
      apply again), `scripts/tofu-seal.sh bootstrap/tailscale-keys
      --rotate`, push.
      Check: the module's plan, run by the operator, pasted in the PR
      without sensitive values; a green `test` run on the PR; after the
      merge, a green `apply` run; `secret_rotation.py coverage` passes.
      The operator still runs on the old client; the nodes are unchanged.
      [2.1, 2.2, 2.4, 4.4, 5.1, 6.2]
- [ ] 5. The operator and the nodes on the new clients, `tag:talos`
      without an owner (**live**, node work). Areas: `platform/`,
      `bootstrap/`, `talos/`, `docs/`. Model: claude-opus-5.5 high.
      Files: a `restartedAt` bump on the operator Deployment;
      `"tag:talos": []` and its comment in
      `bootstrap/tailscale/policy.hujson`; the comment above `nodes:` in
      `talos/talconfig.yaml`; the Talos API section of
      `docs/remote-access.md`; the pentest Tailscale client in
      `docs/pentest/runbooks/stolen-session.md` and the setup-credentials
      table of `docs/pentest/README.md` (a federated identity of
      `bootstrap/tailscale-keys` when the pentest workflow is built; that
      workflow is a new issue, opened by this task); `task render`.
      After the merge: `task talos:genconfig`, then for each of `cp-1`,
      `cp-2`, `cp-3`, `w-1`: silence, `task talos:apply -- <node>`, check,
      next node.
      Operator, after the checks: revoke the old operator client, the old
      policy client, the pentest client and the bootstrap client; delete
      the Actions secrets `TS_POLICY_OAUTH_CLIENT_ID`,
      `TS_POLICY_OAUTH_SECRET`, `PENTEST_TS_OAUTH_CLIENT_ID` and
      `PENTEST_TS_OAUTH_SECRET`.
      Check: operator pod Ready and `kubectl --context <tailnet context>
      get nodes` through the API proxy; the `tag:k8s` proxies online; per
      node, `talosctl -n talos-<node> version` over the tailnet and
      `talosctl -n <LAN IP> health`; a green policy `test` and `apply`; a
      single-use ephemeral `tag:talos` key created with the nodes' client
      and deleted; the trust-credential list shows only the minted
      clients and identities (names in the PR); `gh secret list` without
      the four secrets; repo-policy passes (pentest runbooks).
      [2.3-2.6, 5.1]
- [ ] 6. The token sidecar. Areas: `dashboard/`. Model: claude-sonnet-5.5
      medium.
      Files: the subcommand `github-app-token` in
      `dashboard/cmd/homelab-dashboard/` and its package ([design, Token
      sidecar](design.md#token-sidecar)), its tests, the README of the
      module.
      Check: the `dashboard` CI job (golangci-lint, vet, govulncheck,
      `go test ./...`) passes, with tests for the JWT claims and signature
      against a generated key, the access-token request body (repository
      and the six permissions), the atomic write, the refresh interval, the
      backoff, the removal of `--out` once its token's `expires_at` has
      passed, `--check` (0 on a fresh file, 1 on a missing or 55-minute-old
      one), and no token in the logs; `dashboard/Dockerfile` still puts
      the binary at `/homelab-dashboard`.
      [3.6]
- [ ] 7. The three GitHub Apps, Actions on the automation App (**live**).
      Areas: `.github/`, `ci/`, `scripts/ci/`, `docs/`. Model:
      claude-opus-5.5 high.
      Operator first: create `ned-si-homelab-automation`,
      `ned-si-homelab-status` and `ned-si-homelab-reader` ([design, GitHub
      Apps](design.md#github-apps)), install each on `ned-si/homelab` only,
      generate one key each; `gh secret set HOMELAB_AUTOMATION_APP_KEY
      --repo ned-si/homelab < <key file>`, then delete that file; keep the
      other two key files for tasks 8-10 in the password manager only.
      Files: `actions/create-github-app-token` pinned by SHA in
      `auto-rollback.yaml` (`act`: one token for `Revert`, one for `Keep`,
      `MAX_POLLS: 55`; the dry-run `token-check` step) and
      `auto-rollback-lift.yaml`; their header comments; the
      `AUTO_ROLLBACK_TOKEN` message and comments of
      `scripts/ci/auto-rollback-act.sh` and `scripts/ci/auto-rollback-keep.sh`
      and the matching assertion in `tests/bash/test_auto_rollback.sh`;
      `actions-secret:HOMELAB_AUTOMATION_APP_KEY` in
      `ci/secret-rotation.tsv`; the automatic-rollback rows of
      `docs/secrets.md` and `docs/decisions.md`; the pentest App's row in
      `docs/secrets.md` ([design, Pentest App](design.md#pentest-app)).
      Check: each App's settings page (permissions, installation) recorded
      in the PR; a `workflow_dispatch` dry run of `auto-rollback.yaml`
      whose `token-check` creates and deletes
      `auto-rollback/token-check-<run id>`; `rg AUTO_ROLLBACK_TOKEN .github
      scripts tests` finds nothing; `tests/bash/test_auto_rollback.sh`
      passes; `secret_rotation.py coverage` passes.
      `AUTO_ROLLBACK_TOKEN` stays until task 8 has merged.
      [3.1, 3.2, 3.10, 6.2]
- [ ] 8. Argo CD Notifications on the status App and the status relay
      (**live**). Areas: `bootstrap/`, `platform/`, `.github/`,
      `scripts/ci/`, `tests/`, `docs/`. Model: claude-opus-5.5 high.
      Files: `service.github` and the four templates in
      `bootstrap/argocd-values.yaml`, without the webhook ([design, Argo CD
      Notifications and the status relay](design.md#argo-cd-notifications-and-the-status-relay));
      the sealed `platform/secrets/argocd-notifications.sops.yaml` with
      `github-privateKey` (piped from the key file into sops) and its
      template and rotation record; `.github/workflows/argo-status-relay.yaml`;
      `scripts/ci/argo-status-relay.sh`; `tests/test_argocd_notifications.py`
      for the new templates; `tests/test_argo_status_relay.py`;
      `docs/decisions.md` (automatic rollback); `task render`.
      Operator, after the check: delete the automatic-rollback fine-grained
      token and the Actions secret `AUTO_ROLLBACK_TOKEN`.
      Check: the tests pass; after the sync, the next `argocd/<app>` status
      on `main` is created by `ned-si-homelab-status[bot]` and its relay
      run is `success`; a `workflow_dispatch` of the relay with a past
      `argocd-rollback/<app>` context and its SHA starts an `auto-rollback`
      run whose `decide` reports a dry run; `argocd-notifications-controller`
      logs no GitHub error for an hour; the dashboard's DORA figures still
      count the new syncs.
      [3.3-3.5, 3.8, 6.2, 6.3]
- [ ] 9. The collector and github-exporter on the reader App (**live**).
      Areas: `apps/`, `platform/`, `docs/`. Model: claude-opus-5.5 high.
      Files: the sidecar, the memory volume and the key mount in
      `apps/homelab-dashboard/collector.yaml` and
      `platform/github-exporter/deployment.yaml`; the sealed
      `apps/secrets/homelab-dashboard-github.sops.yaml` and
      `platform/secrets/github-exporter-github.sops.yaml` with
      `private-key`, their templates and rotation records (`api-token`);
      `docs/homelab-dashboard.md`, `docs/observability.md` and their rows
      in `docs/secrets.md`; `task render`.
      Operator, after the check: delete the two public-read fine-grained
      tokens.
      The sidecar asks for
      `contents:read,actions:read,checks:read,statuses:read,pull_requests:read,issues:read`
      and has the `--check` startup probe of the design.
      Check: both pods Running with the sidecar; the policy reports of
      both namespaces have no `fail`; `homelab_dashboard_github_token_valid`
      is 1 for an hour across a token refresh; github-exporter's
      `starting` line shows `"token": true`; neither consumer logs a `401`
      or a `403` for an hour and the collector logs no `block failed, last
      value kept` for a GitHub figure; `lead_time_seconds` is present in
      the snapshot after a refresh.
      [3.6, 3.8, 6.2]
- [ ] 10. The Argo CD repository credential on the reader App (**live**).
      Areas: `bootstrap/`, `docs/`. Model: claude-opus-5.5 high.
      Files: `kubernetes_secret_v1.repo_credentials` in `bootstrap/main.tf`,
      the variables in `bootstrap/variables.tf`, `terraform.tfvars.example`
      and the state comment of `bootstrap/providers.tf` ([design, Argo CD
      repository credential](design.md#argo-cd-repository-credential));
      the `TF_VAR_git_token` hint of `scripts/secrets-inventory.sh`;
      `docs/bootstrap.md`.
      Operator: with the admin kubeconfig at its default path, export
      `TF_VAR_sops_age_key` as in `docs/bootstrap.md` ("OpenTofu
      alternative") and `TF_VAR_github_app_private_key` from the decrypted
      reader key, run `scripts/tofu.sh bootstrap plan
      -target=kubernetes_secret_v1.repo_credentials`, then the same
      `apply`; after the check, delete the repository-read token.
      Check: the targeted plan changes only that Secret, in place; `root`
      reconciles the next commit on `main`; the repo-server logs no
      authentication error for an hour; the fine-grained token list holds
      only the Scorecard token of the inventory (names in the PR).
      [3.7, 3.8, 3.9]
- [ ] 11. Docs and closing. Areas: `docs/`, `.kiro/specs/`. Model:
      claude-opus-5.5 medium.
      Files: the section "Minted by OpenTofu" and the "Why it is like this"
      entries of `docs/secrets.md` (the decisions of the design with their
      rejected options), the cross-cutting ones in `docs/decisions.md`;
      then close the spec per [README, Closing a change
      spec](../README.md#closing-a-change-spec): fold the requirements that
      hold into [access-identity](../access-identity/requirements.md),
      repoint every link to this spec, delete the directory, a closed line
      in the index, `Closes #715`. Never `status: done`.
      Check: `rg -n 'AUTO_ROLLBACK_TOKEN|git_token|TS_POLICY_OAUTH' docs
      .github bootstrap scripts` finds nothing; `gh secret list` and the
      sealed files' templates hold no credential that can mint; repo-policy
      passes with spec-lifecycle active.
      [4.5, 5.3, 6.1, 6.3]

## To settle at implementation

Open points from the spec review (2026-12-23, iteration 2: approved with
minor findings). Each names the task that settles it.

- The pentest workflow already has an issue (task 5). #2373 lists the
  stolen-session runner workflow for the `tag:pentest` node. Where the
  spec says "a new issue" for it (task 5, design Overview and the
  pentest section, requirements Out of scope), it names #2373, and task
  5 comments on #2373 (the federated identity of
  `bootstrap/tailscale-keys`) instead of opening one.
- The `tag:pentest` comment in the tailnet policy (task 5). Task 5's
  files add `bootstrap/tailscale/policy.hujson`'s comment above
  `"tag:pentest": []`: the key will come from a federated identity of
  the pentest workflow (#2373), and no client exists today.
- The sidecar's image (task 9). The subcommand exists only in an image
  built after task 6. Task 9 starts after the Renovate digest bump that
  contains task 6 has merged, both sidecars use the digest
  `apps/homelab-dashboard/collector.yaml` has then, and the check adds
  `kubectl get pod` showing the sidecar `started: true`.
- One stale line for the closing `rg` (task 7). `docs/decisions.md`
  "Squash merge" names "a GitHub App or a wider `AUTO_ROLLBACK_TOKEN`".
  Task 7 rewrites it as "a GitHub App with Contents write to rebuild
  agent branches server-side", so the check of 6.3 and task 11 passes.
- The startup probe and the automatic rollback (task 9, design). A pod
  whose sidecar gets no token stays in Init, goes `Degraded`, and
  `auto-rollback` reverts the app's last revision. One sentence in the
  design says so: a key rotation is therefore its own PR, so the revert
  undoes it.
- Requirement 3.9's task (tasks 10 and 11). 3.9 is checked in
  `docs/secrets.md`, which task 11 writes: task 11 lists `[3.9, 4.5,
  5.3, 6.1, 6.3]` and task 10 `[3.7, 3.8]`.
- `tofu.yaml` in the Docs sentence (task 2). No task changes
  `tofu.yaml`. Drop it from design.md's Docs sentence, or add its
  comment (the minting modules are applied by hand, see
  `docs/secrets.md`) to task 2's files.
