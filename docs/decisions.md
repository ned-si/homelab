# Decisions

Cross-cutting decisions, one entry each: the decision, why, and the main
alternative rejected. Decisions that belong to one topic are at the end of that
topic's page ("Why it is like this"). When a decision changes, edit its entry
here; git history is the record.

Older code comments cite some of these by number:

| Cited as | Entry |
| --- | --- |
| ADR 0001 | [main is production](#main-is-production) (replaced the `deployed` tag) |
| ADR 0002 | [Adopt at parity, change afterwards](#adopt-at-parity-change-afterwards) |
| ADR 0007, ADR 0011 | [One shared Gateway](networking.md#why-it-is-like-this) (ingress-nginx removed) |
| ADR 0008 | [Backup CronJobs run only once reviewed](backups.md#why-it-is-like-this) |
| ADR 0012 | [LAN addressing is public](#lan-addressing-is-public) |

## main is production

Every Argo CD Application tracks `main`. A merge is a deployment: Argo CD
applies it within its 3-minute reconcile interval. A rollback is a revert pull
request. That includes `immich`: its database gets a PreSync base backup
before every sync, and the one irreversible step (Immich 3.0 and VectorChord)
is held back by Renovate caps and done by hand.

Why: with `selfHeal: true` on every Application, the desired state in git is the
only lever that sticks; one branch keeps "what is merged" and "what runs" the
same thing. The required `ci` check on every pull request is the gate, and
GitHub auto-merge merges on it.

Rejected: a `deployed` tag that a CD workflow moved forward after a health
check. It needed a runner with access to the cluster and a second notion of
"current", for a cluster run by one person, where review and deploy happen
together.

## Adopt at parity, change afterwards

The layered tree took over every running object byte-for-byte: same images,
chart versions, names and values. Every behaviour change (an upgrade, a probe,
a security context, a new app) ships as its own pull request afterwards.

Why: an adoption that also changes things cannot be told apart from an adoption
that breaks things. Parity makes the takeover diff empty apart from tracking
labels, so any other line in it is a finding.

Rejected: migrating to the hardened manifests in the same step.

## No prune where a deletion is an outage

App leaves sync with `prune: true`. The root, the three layers, `namespaces`,
`cilium`, `democratic-csi` and every leaf that ships CRDs (cert-manager,
CloudNativePG, kube-prometheus-stack, Gateway API) do not prune. Every PVC,
CNPG Cluster, StatefulSet and Namespace carries
`argocd.argoproj.io/sync-options: Delete=false,Prune=false`. No Application
carries the cascading `resources-finalizer`. CI (`scripts/ci/repo_policy.py`)
enforces the last two.

Why: pruning a CRD deletes every object of that kind, pruning the CNI or the
CSI driver takes the network or every volume down, and deleting an Application
object by mistake must not delete its app. Data volumes also use reclaim policy
`Retain` ([backups.md](backups.md#reclaim-policy)).

Rejected: prune everywhere, which is tidier and one mistake away from losing
data.

## Hand-installed only where git cannot reach

Two things run outside Argo CD: the Talos machine configs (OS, etcd, control
plane and the API VIP, rendered from `talos/` and applied with `task talos:*`,
[talos.md](talos.md)) and the bootstrap Secrets (`sops-age`, the repository
credential). Cilium, democratic-csi and Argo CD itself are installed once by
hand on a fresh cluster, then adopted by their Applications
([bootstrap.md](bootstrap.md)). Argo CD manages its own Helm release through
the Application `argocd` (`clusters/homelab/infrastructure/argocd.yaml`,
infrastructure layer, sync wave -15): an Argo CD upgrade is a pull request like
any other. That Application self-heals and prunes what a chart upgrade drops,
last (`PruneLast=true`); its CRDs carry `Delete=false,Prune=false`. If a sync
breaks Argo CD, the break-glass `helm upgrade` in that file's header repairs it.

Why: the Talos configs and the bootstrap Secrets are dependencies of Argo CD
itself, so it cannot apply them. Its own release can be adopted after the
first install, which removes the last hand-run upgrade.

Rejected: keeping the Argo CD release on the Helm CLI. Every upgrade was a
manual step outside review, and the release drifted from `main` between
upgrades.

## LAN addressing is public

The README and `docs/` list the LAN addresses of the router, nodes, NAS, API VIP
and LoadBalancer IPs.

Why: they are private RFC 1918 addresses, discoverable in seconds by anything
already on the LAN, and the runbooks need them to be copy-paste runnable. What
protects the cluster is authentication, network policy and the router, not the
addresses being unknown.

Rejected: placeholders everywhere, which makes every runbook a fill-in exercise
during an incident.

## Squash merge

GitHub squash-merges every pull request through auto-merge, requested by
`scripts/pr-merge.sh <pr>` for agent pull requests: one pull request is one
commit on `main` and one revert. GitHub signs the squash commit.

Why: with `main` deployed on merge, the unit of review, deployment and rollback
should be the same.

There is no merge queue: GitHub offers it only to repositories owned by an
organization, and this one belongs to a user account. Moving it would change
the image owner on `ghcr.io`, the OIDC trust and every Argo CD `repoURL`.

The rebase of a branch that is behind `main` stays local, in
`pr-merge.sh`, with the operator's signing key. GitHub's update-branch API
either adds a merge commit that `pr-metadata` rejects or rebases into
unsigned commits; a workflow rebuilding the branch would need a token other
than `GITHUB_TOKEN`, or a GitHub App.

The merge lock stays: strict protection lets one pull request merge per move
of `main`, and without the lock N concurrent runs would start up to
N + (N-1) + ... + 1 `ci` runs instead of N, against GitHub's limit of 20
concurrent jobs. Without strict the lock covers the rebase and the merge
request, and a run waits for a running `ci` outside it
([Merging without an up-to-date branch](#merging-without-an-up-to-date-branch)). Rejected: ordering the runs through GitHub state (the
oldest pull request with auto-merge on goes first), which has no heartbeat,
so a run that dies leaves its pull request at the head of the order.

The wrapper reads GitHub only through `gh api` and validates every value,
because parsing gh's human output broke it twice (gh 2.105 and 2.106 hints on
stderr, #1480, #1793). Rejected along with the organization move: a merge
server, and a GitHub App or a wider `AUTO_ROLLBACK_TOKEN` to rebuild agent
branches server-side, which would also replace the agents' signatures with
GitHub's.

A hold on every merge (the break-glass steps in
[netpol-enforcement.md](runbooks/netpol-enforcement.md) and
[pod-security.md](runbooks/pod-security.md)) sets the repository variable
`MERGE_FREEZE` before it turns auto-merge off, so that a running wrapper
does not turn it on again; a value ending with `(allow #<n>)` lets the
revert through.

Branch protection and the merge settings live in GitHub, not in a file
(expected values:
[gitops-delivery](../.kiro/specs/gitops-delivery/requirements.md)
requirements 2.1 and 2.9). `strict` is `false` while
[Merging without an up-to-date branch](#merging-without-an-up-to-date-branch)
holds; `true` turns it back on. To restore them, with an admin token:

```sh
gh api -X PUT repos/ned-si/homelab/branches/main/protection --input - >/dev/null <<'EOF'
{"required_status_checks":{"strict":false,"checks":[{"context":"ci","app_id":15368}]},
 "enforce_admins":true,
 "required_pull_request_reviews":{"dismiss_stale_reviews":true,"require_code_owner_reviews":false,"require_last_push_approval":false,"required_approving_review_count":0},
 "restrictions":null,"required_linear_history":true,"allow_force_pushes":false,"allow_deletions":false,
 "block_creations":false,"required_conversation_resolution":false,"lock_branch":false,"allow_fork_syncing":false}
EOF
gh api -X POST repos/ned-si/homelab/branches/main/protection/required_signatures >/dev/null
gh api -X PATCH repos/ned-si/homelab -F allow_merge_commit=false -F allow_squash_merge=true \
  -F allow_rebase_merge=false -F allow_auto_merge=true -F delete_branch_on_merge=true \
  -F allow_update_branch=false -F web_commit_signoff_required=false \
  -f squash_merge_commit_title=COMMIT_OR_PR_TITLE -f squash_merge_commit_message=COMMIT_MESSAGES \
  -f merge_commit_title=MERGE_MESSAGE -f merge_commit_message=PR_TITLE >/dev/null
gh api repos/ned-si/homelab/rulesets --jq '.[].id' | while read -r id; do
  gh api -X DELETE "repos/ned-si/homelab/rulesets/$id"
done
```

Expected: no output, exit 0. `15368` is the GitHub Actions app. The last
loop deletes every ruleset; the repository has none.

Rejected for now: rebase-merge, which keeps atomic commits on `main` but makes
every commit a deployment and every rollback a multi-commit revert.

## No human gates

Nothing waits for a person: Renovate automerges every update on green CI
(`.github/renovate.json5`), Argo CD deploys `main`, and a failed deploy is
reverted automatically ([Automatic rollback](#automatic-rollback)). The only
exclusions are technical caps with a stated reason and an upstream source: the
Immich database image (a VectorChord update or a PostgreSQL major is one-way),
majors of stateful data stores (Postgres, ClickHouse, ZooKeeper, Valkey/Redis,
MariaDB/MySQL: the pull request opens, a person merges it, because a store that
has run on the new major cannot go back; ClickHouse 26 for SigNoz, #559, was
the case), and versions a consumer does not support yet. Policy gates, once they exist, are Kyverno
policies, not approvals. The pre-commit hooks, dev tooling that is not
deployed, come as one pull request on Mondays,
because `renovatebot/pre-commit-hooks` released several times a day and each
merge moved `main` under the pull requests waiting for `ci` (#921); it
automerges like the rest.

Why: one operator, and the goal is a system that updates and heals at any time.
An approval queue only ages until someone clicks it.

Accepted gap: OpenSSF Scorecard's Code-Review check (and the review part of
Branch-Protection) stays low. Every change is merged without a second reviewer,
because there is no second person. The compensating controls are signed
commits, the required `ci` check on a protected `main` with linear history,
CodeQL and secret scanning on every push, and automatic rollback. Scorecard's
Contributors check stays at 0 for the same reason: one maintainer, no
organisation behind the repository.

Rejected: Dependency Dashboard approval for database and Immich majors, which
left updates pending indefinitely; required self-reviews or a bot approver,
which raise the score without anyone reviewing.

## The Renovate train follows every ci run

While `main` requires an up-to-date `ci` (strict), GitHub auto-merge does not
update a branch. The Renovate train (`.github/workflows/renovate-next.yaml`)
brings one Renovate pull request up to date at a time. Without strict it
ticks only a pull request GitHub cannot merge as it is
([Merging without an up-to-date branch](#merging-without-an-up-to-date-branch)). It runs after every push to `main`,
after every finished `ci` run (`workflow_run`, pull requests included), and on
a `*/30` schedule. The `ci` trigger covers the two events that fire no push: a
merge whose auto-merge the train turned on with `GITHUB_TOKEN`, and a
candidate whose `ci` fails. The schedule cannot be the fallback: GitHub ran 16
of its 331 slots from 2026-11-26 to 2026-12-03, and green pull requests waited
up to 6 hours (#2095). The train also skips a head whose `ci` runs all ended
without the `ci` check while no renovate-render run of its branch is still
going: only renovate-render approves a render commit's `action_required` runs,
and waiting for that check held every other update. It decides when the event
happens, so the end of every renovate-render run starts the train too.

Rejected: an update-branch workflow on push to `main`. With `GITHUB_TOKEN`
the new head starts no `ci`, so auto-merge waits indefinitely; with another token
Renovate sees a branch edited by someone else and stops updating it. The merge
form also adds a commit that `pr-metadata` rejects, and the rebase form leaves
the commits unsigned. Dropping "up to date before merging" was rejected here
for its risk: each update is tested against the `main` it was opened on, two
updates that pass alone but break together reach `main` untested, and a
`GITHUB_TOKEN` merge runs no `ci` on `main` afterwards either. It is dropped
for now anyway, for speed, with that risk accepted
([Merging without an up-to-date branch](#merging-without-an-up-to-date-branch)).

## Merging without an up-to-date branch

Since 2026-12-23, `main` no longer requires branches to be up to date before
merging: branch protection `required_status_checks.strict` is `false`, `ci`
is still required. Temporary and reversible: it goes back on when fewer pull
requests wait at once.

Why: with strict on, every merge left every other green pull request behind
`main`, so each one needed a rebase and a new `ci` run (11 to 19 minutes on
2026-12-23) before it could merge. That is one merge per `ci` run, with about
30 green pull requests waiting. Without strict, a green pull request merges
as it is unless it conflicts with `main`.

What follows the setting, read at run time:

- `scripts/pr-merge.sh` reads `strict` at the start (`PR_MERGE_REBASE`
  overrides it: `always` or `conflict`). Without strict it rebases only when
  GitHub reports a conflict (`mergeable: false`, merge state `dirty`) or the
  merge state `behind`, or when the head is behind and has no `ci` run; it
  waits for a running `ci` outside the merge lock, so the next green pull
  request does not wait for it. With strict, or when the protection is
  unreadable, it rebases whenever the head is behind, as before.
- The Renovate train ticks a pull request behind `main` only when its merge
  state is `behind` (GitHub reports it only under strict), `dirty`, or still
  unknown after five reads: the workflow token cannot read branch
  protection.
- `scripts/ci/auto-rollback-keep.sh` rebuilds an open revert only when GitHub
  reports it `behind`; otherwise it only checks that the revert still
  applies, so its `ci` is not restarted by every merge.

Accepted risk: two pull requests that pass alone but break together reach
`main` with no `ci` run on the pair; the `ci` run of the push to `main` is
the first to see it, and nothing acts on a red one yet (#2962). Renovate
updates also keep merging while a revert is open, since their auto-merge no
longer waits for a rebase.

To go back: set `strict` to `true` (the restore command in
[Squash merge](#squash-merge)); the scripts follow on their next run.

Rejected: merging the queue by hand as an exception, which skips the
wrapper's lock, freeze and revert guards; a merge queue, which needs an
organization ([Squash merge](#squash-merge)).

## Deterministic first

Deterministic first; AI only where determinism isn't possible, and for
summaries, pull requests and text. Tests, CI checks, alert rules, thresholds,
backup verification and automatic rollback are scripts and rules with fixed
inputs and outputs. AI may draft commit messages, pull request descriptions,
docs and incident summaries; a deterministic check still gates what merges.

Why: a gate that answers differently on the same input cannot be trusted,
tested or debugged at 3 a.m. Drafting text is where AI saves time without
deciding anything.

Rejected: AI in the decision path (an AI judging whether to alert, merge or
revert).

## Database majors fix forward

A database image bump (CloudNativePG Postgres) automerges like any update.
Its server and backup client share one Renovate dependency, so `pg_dump`
always matches the server. Before every sync of an
app with a database, a PreSync hook runs its verified backup
([backups.md](backups.md#databases)); a failed backup fails the sync.

A major upgrades the data files in place (CloudNativePG runs `pg_upgrade`), so
it is not reverted: CloudNativePG rejects a lower major on an existing cluster,
and the revert's sync fails. A broken major is fixed forward: fix the
configuration on `main`, or restore the pre-sync dump into a new cluster
([backups.md](backups.md#how-to-restore)).

Why: an automatic restore after a failed upgrade could overwrite data written
since, and a restore that runs unwatched must be the rehearsed one, not a new
code path. The PreSync backup makes fixing forward always possible.

Rejected: automatic restore from the dump on rollback, and approval gates on
database majors.

The Immich database is the exception: `immich-db` runs a pinned VectorChord
image that Renovate never updates (repo-policy `immich-db-image`), because a
VectorChord update needs an extension update and a reindex, and both it and
a Postgres major are one-way. It changes by hand, in place on the same
cluster ([immich-upgrade.md](runbooks/immich-upgrade.md)), and the rollback
is a restore of the fresh backup on the old image, since reverting the image
pull request leaves data the old image may not read. Rejected: a new cluster
with a dump and restore as the upgrade path (slower, more moving parts; it
stays the rollback), and letting Renovate manage the image.

## Automatic rollback

Argo CD Notifications sends a GitHub `repository_dispatch` (`argo-degraded`)
when any Application's sync fails, its health stays Degraded for 5 minutes
(`bootstrap/argocd-values.yaml`; a pod restart is Degraded for a minute), or it
turns Progressing within 15 minutes of a sync and stays so for 20 minutes,
once per Application and revision, with the
revision of that Application's last sync. `.github/workflows/auto-rollback.yaml`
then opens a revert pull request titled `revert: <title> (auto)`, label
`auto-rollback`, with auto-merge on, but only when every guard rail in
`scripts/ci/auto-rollback-decide.sh` holds: the commit is on `main` and no
later commit changed a file of that Application, it was merged under an hour
ago, it changed a file of that Application or the `enforce-default-deny`
switch of its destination namespace (a network-policy flip, #1012), the Application is not `cilium`,
`democratic-csi` or `tuppr` (except a `cilium` chart patch update, below), it would not be a second automatic revert in a row
(except, once, the same update merged again, below), the
revert applies on `main` without a conflict, and there is no outage.
Otherwise it does nothing and writes the reason to the run summary.

The Progressing trigger exists because Argo CD reports a stuck DaemonSet or
StatefulSet rollout as Progressing, never Degraded; only a Deployment turns
Degraded, at its progress deadline. The node-exporter crash loop after #1811
stayed Progressing for 12 hours and nothing reverted it (#1825). Over 30 days
no healthy rollout stayed Progressing longer than 12 minutes. Progressing that
starts later than 15 minutes after the sync (a node reboot, a Talos upgrade)
is not pinned on the merge. Rejected: reverting on
`KubeDaemonSetRolloutStuck` or `KubePodCrashLooping`, which needs a second
path from Alertmanager to the workflow, and a custom DaemonSet health check,
which has no timestamp to measure a stuck rollout against.

The commit does not have to be the newest one. The Renovate train merges the
next update minutes after the previous one, so a broken app is often behind a
later merge of another app (paperless on 2026-11-17, #1467). The revert is
`git revert` of that commit on top of `main`, so the later merges stay.
Rejected: making the train wait for each app to turn Healthy before the next
merge, which slows every update to catch the rare broken one. For the apps with a database, the
pull request says a revert does not undo a schema migration: restore from
backup.

A revert of a Renovate update also holds the version it took back for a
review. The revert commit adds a gate to `.github/renovate.json5`, above the
line `auto-rollback: review gates go above this line`: `matchDepNames` of the
annotation, `matchNewValue` of that one version, `automerge: false`, label
`no-automerge` (the Renovate train skips it) and a note in the pull request
body (`scripts/lib/auto_rollback.sh`). Renovate still opens that update, so it
is one click away once the cause is known. The run also opens a review issue
(`area/delivery`, `type/task`): what was reverted, the failing Application and
trigger, links to Argo CD, the commit, its pull request and the run. An agent
or the operator follows
[auto-rollback-review.md](runbooks/auto-rollback-review.md): merge the
version by hand, or close Renovate's pull request to skip it, then close the
issue with the reason. `.github/workflows/auto-rollback-lift.yaml`
(`scripts/ci/auto-rollback-lift.sh`, after each push to `main`, each closed
issue and once a day) removes a gate through an auto-merged pull request once
its issue is closed or a later Renovate commit moved the package; in that
case it closes the issue itself. So the file holds only open gates. Later
releases are never gated.

Without a gate, Renovate opened the same update again as soon as the revert
merged and automerged it: ClickHouse 26.12.2 on 2026-12-21 (#2694, reverted
by #2705, merged again as #2706). A digest-only update, or a version outside
an annotated `<key>: <value>` or `image: <repo>:<tag>` line, gets no gate and
no issue; for those the loop guard lets one more revert through when the
commit right after an automatic revert is the change it took back (same
patch-id), and only once. Rejected: `enabled: false` for the version (#2771),
which drops it for good with nobody asked to look and leaves a rule per
revert in the file; closing Renovate's new pull request, which races the
train's automerge; an `allowedVersions` rule, which would replace the cap
another rule sets for the same package (kubectl, mini-racer); and keeping
the gate state outside the file (a label set on Renovate's pull request by a
workflow), which races Renovate's own platform automerge.

While `main` requires an up-to-date `ci`, any other merge leaves the revert
BEHIND and auto-merge waits forever (#989). The same run then checks the pull
request once a minute for up to an hour (`scripts/ci/auto-rollback-keep.sh`):
each time `main` moves and GitHub reports the revert BEHIND, it rebuilds the
revert on the new `main` (`git merge-tree` and the review gate, then blobs,
tree and commit through the Git Data API, so GitHub signs it; the first
revert commit is built the same way) and moves the branch with
`AUTO_ROLLBACK_TOKEN`, so `ci` runs again. Without strict it only checks
that the revert still applies
([Merging without an up-to-date branch](#merging-without-an-up-to-date-branch)).
It stops when the pull request merges or closes, closes it when `main`
already undoes the commit, and fails the run when the revert no longer
applies or an hour has passed. Rejected: the "update branch" API (unsigned
merge commits) and `scripts/pr-merge.sh` (it needs the operator's signing key
and a lock on the Mac).

The outage guard (`scripts/ci/auto-rollback-guard.sh`) waits 5 minutes, then
holds the revert back when 3 or more apps failed within 10 minutes (counted
from this workflow's runs, named `auto-rollback <app>`), a node is NotReady or
has DiskPressure, or the NAS is unreachable (`HomelabNodeNotReady`,
`HomelabNodeDiskPressure`, `HomelabNASUnreachable` in
`platform/kube-prometheus-stack/routes/outage-alerts.yaml`, read from the
ntfy.sh guard topic, the Actions secret `NTFY_TOPIC` plus `-guard`, which
quiet hours do not mute). In an outage every app
degrades at once and the last merge is not the cause.

No GitHub issue for the failure itself: it is an alert (`homelab-argocd`,
[observability.md](observability.md#argo-cd-alerts)) that resolves on its own,
and the revert pull request is the record. The only issue is the review of a
reverted Renovate version, which asks for a decision. Rejected: an issue per
failure. It stays open after the app recovers, and an outage opens one per
app.

Test without side effects: `gh workflow run auto-rollback.yaml -f app=<app>
-f revision=<sha>` (dry run by default) prints the decision and creates
nothing.

It runs on a fine-grained token (resource owner `ned-si`, only
`ned-si/homelab`, Contents, Pull requests, Issues and Commit statuses read and
write), stored as the Actions secret `AUTO_ROLLBACK_TOKEN` and sealed in
`platform/secrets/argocd-notifications.sops.yaml`. To rotate it:

```sh
gh secret set AUTO_ROLLBACK_TOKEN --repo ned-si/homelab      # paste the token
# in secrets.local.env: AUTO_ROLLBACK_GITHUB_TOKEN=<the token>
rm platform/secrets/argocd-notifications.sops.yaml
scripts/seal-secrets-from-env.sh                             # re-seals that file only
```

and merge the re-sealed file.

Why: Renovate automerges every update on green CI, so a bad update must be
undone without waiting for a person. The pull request goes through the same CI
and branch protection as any other; it is opened with the owner's token because
GitHub Actions may not open pull requests here, and one opened by
`GITHUB_TOKEN` would not start CI. Reverting the CNI or the CSI driver is
itself a risky deploy, and a broken Argo CD cannot deploy any revert, so those
stay with a person. One exception: a commit that only moves the `cilium`
chart within one minor is reverted like any app (`cilium_patch_bump` in
`auto-rollback-decide.sh`), because a patch downgrade within a minor is safe
and is the fix ([postmortem](postmortems/2026-10-23-gateway-cilium-xds.md)).
Rejected: reverting every Cilium update; a minor downgrade or a values change
can break the CNI and stays a person's call.

Rejected: Argo CD's own rollback to a previous sync (`selfHeal` from `main`
undoes it within minutes), and reverting whatever merged last (several merges
can land close together; the failure is pinned on the Application's own last
sync).

## No service mesh

No Istio, no Linkerd. Zero-trust networking and traffic observability are
built from Cilium, which is already the CNI: identity-based
`CiliumNetworkPolicy` (written, not enforced yet, see
[networking.md](networking.md#network-policy)), WireGuard transparent
encryption (not enabled yet) and Hubble (metrics, relay and UI, see
[networking.md](networking.md#hubble)).

Why: a mesh adds a sidecar or proxy per pod and a second control plane on four
32 GB arm64 nodes, to deliver mostly what the CNI provides without them.

Rejected: a mesh now. Revisit if per-request retries or traffic splitting
across many services become a real need.

## Talos, built as a new cluster

The nodes run Talos Linux. Until October 2026 the cluster ran Ubuntu 22.04
with kubeadm, kube-vip for the API VIP and Ansible playbooks for the nodes.
Talos replaced it as a new cluster (kubeadm and Talos cannot be mixed in one
cluster), one node at a time on the same hardware and IPs, after every
database had an off-site backup. The data volumes stayed on the NAS and were
bound again as static PVs; the databases were recovered from their Barman
Cloud backups. The repository no longer carries the Ubuntu-era playbooks,
manifests or runbooks; git history does.

Why: Talos removes the hand-maintained node state (netplan, kube-vip manifest,
packages, kubeadm certificates). The whole node is one machine config in git.
It also replaced the vendor 5.10 kernel, which held Cilium below 1.18 and
Gateway API below 1.3.

Rejected: an in-place conversion, which does not exist.

## Drift detection without cluster credentials in GitHub

Each layer is reconciled where its credentials already live. Kubernetes
objects: Argo CD `selfHeal`. The AWS modules under `bootstrap/`: the `tofu`
workflow, with short-lived AWS credentials from GitHub OIDC, plans on pull
requests, applies on merge and corrects drift daily; it never applies a
destroy, and never applies the modules that grant its own access
([bootstrap.md](bootstrap.md#drift-detection)). Talos machine configs: a
daily CronJob in the cluster compares every node with the render of `main`
and alerts ([talos.md](talos.md#drift-check)).

Why: GitHub holds no kubeconfig or talosconfig, so a leaked workflow token or
a compromised action cannot reach the cluster. AWS through OIDC is a role
scoped to named resources, not a stored key.

Rejected: a self-hosted runner in the cluster with Kubernetes and Talos
credentials, and applying Talos config drift automatically (a config change
can reboot a node; the alert asks for `task talos:apply`).

## UIs public behind SSO, cluster APIs on the tailnet

Every web UI is a public HTTPRoute on the shared Gateway behind a Keycloak
login, gated by group (the client's own login flow and, for an oauth2-proxy,
its `allowedGroups`), with the security headers and the weekly DAST like any
other route. Only the cluster APIs stay off the internet: `kubectl` through
the Tailscale API server proxy, `talosctl` through each node's own Tailscale
(or the LAN); neither is ever on the Gateway
([remote-access.md](remote-access.md)). Headlamp moved to
`headlamp.lilalala.com` under this rule; the Hubble UI follows.

Why: a UI already has a strong login and per-group access, and one URL per
tool works from any device without the Tailscale app, with one redirect URI
per client. The APIs carry cluster-admin or `os:admin` credentials and have
no Keycloak in front, so the network stays their first boundary.

Rejected: tailnet-only UIs (the first Headlamp setup): two places to look
for a tool, a VPN on every device that opens one, and a corporate VPN on the
Mac that overlapped the tailnet range.

## SELinux labels on CSI volumes

Every iSCSI volume is mounted with
`context=system_u:object_r:ephemeral_t:s0`, the label Talos gives its own
user volumes, set as a StorageClass mount option and on each existing
PersistentVolume. One exception: the volume of `immich/immich-data` stays
unlabelled until the operator decides otherwise.

Why: Talos runs SELinux in permissive mode and cannot label a volume that a
CSI driver mounts. Without the label every file a pod touches is
`unlabeled_t`, and each access logs an AVC denial with five companion
records. On 2026-10-17 ClickHouse alone produced about 1,300 records a
second on one node, and shipping them to SigNoz made ClickHouse write more.
In enforcing mode those same accesses would fail, so labelled volumes are a
prerequisite of SELinux enforcing (wave 5, spec `platform-talos` task 13).

Rejected: dropping the records in Vector (hides the cause), turning SELinux
off (gives up enforcing mode) and `chcon -R` inside the volumes (the
labels would persist as xattrs, but every volume needs a privileged relabel
job with its app stopped).

The democratic-csi node plugin carries an `/etc/selinux/config` for this:
without one, libselinux reports SELinux disabled inside the container and
libmount silently drops `context=` from the mount. Rejected: kubelet's own
SELinux mounts (`CSIDriver.spec.seLinuxMount`), whose `context=` goes
through the same libmount, and a custom driver image, a fork to maintain.
Checks: platform-talos [Requirement 6](../.kiro/specs/platform-talos/requirements.md#requirement-6-iscsi-volumes-carry-the-selinux-label-talos-expects).

## Seafile removed

Seafile was removed on 2026-10-16. Nobody used it: shared documents live in
Google Docs, files that must sync between devices in Syncthing, and paperwork
belongs in Paperless. It was the most complex app here (its own MariaDB and
memcached, its configuration inside the volume instead of git, a pinned
MariaDB 10.11 and a manual port to Seafile 12 ahead).

The archive kept at removal was deleted on 2026-11-03 by operator decision:
it held nothing but a few test files. That archive was the restic repository
`seafile/shared`, the namespace `seafile` with its two claims, and the zvols
behind the PVs `pvc-2b0f41c1-041d-47a5-81cc-16371f05ea21` and
`pvc-2ed5ccbe-1e8d-4ab4-9ba1-8ac0bd74a126`.

The bucket policy denies `s3:DeleteObjectVersion` to everyone, so deleting
the repository only adds delete markers. Its object versions stay locked
until the `expire-noncurrent-versions` lifecycle rule removes them 30 days
later, like any pruned restic pack. This is expected: the policy stays as it
is ([backups.md](backups.md#immutable-versions)).

Rejected: upgrading to Seafile 12 to keep a file share no one opens.

## OTP for admins, client credentials for automation

Members of the `homelab` groups that grant an admin role (`admins`,
`ArgoCDAdmins`, `TheaterAdmins`, `HomeAssistantAdmins`) need a TOTP code at
every password login (realm role `mfa-required`, conditional subflows in `browser-loa` and
every `access-<client>` flow), and so does every user of the `master` realm,
which is the Keycloak admin console (flow `browser-otp`). The household keeps
password-only logins, with OTP optional. Policy: TOTP, 6 digits, 30 s, SHA1.
All of it is in `platform/keycloak/realm/platform.conf`, applied by the
`keycloak-realm-settings` Job.

Automation does not log in as a person. The Job uses the master client
`realm-settings` (client credentials, master role `admin`, secret in
`platform/secrets/keycloak-automation.sops.yaml`); the admin password is only
its fallback on a new database, before that client exists, and the Job binds
`browser-otp` only after a client login works. No other client uses a
password grant or a service account today: Argo CD, Grafana, the apps and the
oauth2-proxies use the authorization code flow. So no client of either realm
allows the password grant: the Job turns it off on every master client
(`admin-cli` included) once its client login works, and on every `homelab`
client outside `direct_grant_clients`. A new database starts with Keycloak's
defaults, so the password fallback still works on its first run; after
that, recovery without the client secret goes through `bootstrap-admin
service`. Both realms also run brute-force detection (temporary lockout
only) and keep login and admin events for 7 days.

Break-glass ([keycloak-otp.md](runbooks/keycloak-otp.md#break-glass)): the
`realm-settings` secret through `kubectl exec` and `kcadm.sh`, which deletes a
lost OTP credential; if that fails, Keycloak's `kc.sh bootstrap-admin
service` with the server stopped.

Why: a stolen admin password opens the admin console and every platform
tool; a second factor closes that. Moving the Job to its own client is what
makes OTP on the human admin possible: the same account cannot be both
OTP-protected in the browser and usable by a script with only a password.

Rejected: leaving the master realm password-only (the most powerful login
stays the weakest), OTP for every `homelab` user (OTP is required for the
admin groups and optional for everyone else), removing OTP from the master
`direct grant` flow so the Job could keep the password (a password grant
would bypass the OTP), and an unconditional OTP step in the master `direct grant` flow instead of
turning the grant off (`kcadm.sh` cannot send a code, so the password
fallback dies either way, and a password-and-code grant stays open on the
public token endpoint).

## Restic stale locks

Every restic CronJob removes stale locks itself: plain `restic unlock` after
`restic init` and before its first `check` or `forget`, and `--retry-lock 30m`
on every command that takes a lock ([backups.md](backups.md#locks)).

Why: on 2026-10-17 `immich-library-backup` failed at `restic check` on the
lock of a one-off pod that had died the day before (#919), and the lock had
to be removed by hand. `restic unlock` without flags removes only the locks
restic itself calls stale (not refreshed for 30 minutes; live processes
refresh every 5), so it is deterministic and cannot break a running job. The
wait in `--retry-lock` covers the other case, a live lock held by a
neighbouring job.

Rejected: reporting stale locks and leaving them for the operator (a page for
something a fixed rule can clear, and the backup still fails that night),
`unlock --remove-all` (removes live locks too and can corrupt a running
prune), and a custom age threshold such as 6 hours (restic has no flag for
it, and a script that parses lock files would duplicate restic's own rule).

## The public dashboard is a first-party Go app

The public dashboard is `homelab-dashboard`, served at
`https://homelab.nedsi.io/`, its own host (`blog.nedsi.io/homelab/`
redirects there permanently). It is the repository's own app: one Go module in `dashboard/`, one signed,
multi-arch distroless image `ghcr.io/ned-si/homelab-dashboard`, two roles.
The `collector` reads Prometheus and the public GitHub API in the cluster
and, every minute, pushes a schema-validated snapshot signed with Ed25519
to the `web` role's internal port. The `web` role checks the signature
and the snapshot's age, keeps it in memory and renders the page on every
request, with no ServiceAccount token, no Secret and no egress but its
OTLP telemetry; it holds only the public key. Neither role has a
Kubernetes right. It replaced a Python publisher in a ConfigMap and an
nginx server-side include. How it works, its figures and the decisions of
each card: [homelab-dashboard.md](homelab-dashboard.md#why-it-is-like-this).

Every figure is live, in rolling windows ending now, so the page shows an
outage or a power cut while it happens. The page is a dashboard of panels
with status colours against the 99.5% target and charts rendered on the
server as SVG, so it needs no JavaScript. Its own host gives it its own
route, certificate and CSP, with no path shared with the blog's nginx.
The Go code follows the Google Go Style Guide, enforced by golangci-lint.

Why: the page is public, so the code that answers it gets the same
treatment as any production service: a build in CI, tests including
golden HTML, golangci-lint, `go vet` and `govulncheck`, an SBOM, SLSA
provenance and a keyless cosign signature that Kyverno verifies, Renovate
for every dependency, metrics and an alert. Splitting the roles keeps the
point of the page: the part the internet reaches knows nothing and reaches
nothing, and a reader can shape no query. A signature, not a shared
secret, protects the push, so the web pod holds nothing that can forge
one. Go gives one static binary with no interpreter in the image, and
`html/template` escapes by context.

Home Assistant control and day-to-day home dashboards stay in Home
Assistant's own UI and companion app (spec home-automation). The public
page reads no house value: a solar card was added and then removed as not
fitting a platform page (operator, 2026-12-25). An internal view behind
Keycloak would need its own spec.

Rejected: keeping the Python publisher in a ConfigMap (no build, version
or signature, and HTML built from strings); one process that reads
Prometheus and serves the internet (the boundary is gone); two images for
the two roles (twice the signing and digest bumps, and no extra isolation,
since the web pod's configuration already denies credentials and egress);
the snapshot in a ConfigMap (an API write every minute, a kubelet sync
delay and a Role for the collector); the web role pulling from the
collector (the public pod would need egress); HMAC or mTLS on the push (a
forging secret on the public pod, or certificates for one in-cluster
hop); a dashboard product such as a public Grafana (JavaScript, a login
surface, and the internet reaching the metrics store).

## Seerr: one Plex login, an accepted risk

Seerr, the request app at `wishlist.lilalala.com`, is public on the shared
Gateway with its own "Sign in with Plex" only, and no Keycloak gate. Seerr
admits only plex.tv accounts the Plex server is shared with; local,
Jellyfin and Emby sign-ins are off. This is an accepted exception to "UIs
are public behind Keycloak SSO" (operator, 2026-12-01). Renovate keeps the
image current; a review alert for a security release not yet deployed is
#1995.

Why: one account and one login for a friend, the plex.tv account they
already need for Plex. Seerr's 2026 advisories are fixed upstream, and the
remaining risk is the normal one of any maintained app on the internet.
The pod stays hardened (Pod Security `restricted`, read-only root, no
service account token), the route keeps the security headers, and the
network policy limits what Seerr can reach.

Rejected: the Keycloak gate in front of Seerr (a second login for every
friend, because Seerr cannot trust a proxy header or speak OIDC); a
Plex-to-OIDC bridge, a small service that would turn the Plex sign-in into
OIDC (security-sensitive code to write and maintain, and it changes the
login of everyone who uses Plex); a local fork of Seerr (the known
advisories are fixed upstream, a fork cannot fix the bugs nobody has found
yet, and it adds a rebase on every release).
Details: [seerr.md](seerr.md#sign-in).

## No Plex downloads for invitees

Plex invitations (`scripts/plex-invite.py`) turn off downloads (sync),
camera upload and channels, for every invitee and for good (operator,
2026-12-01). Files stay on the server.

Why: shared films and series are streamed, not copied to devices outside
the household, and the operator is not sure such copies would be legal.
Camera upload would write into the owner's server.

Rejected: downloads to friends' phones for offline viewing, per person or
for everyone.

## Seerr in English

Seerr's interface language defaults to English (`locale: en` in
`apps/seerr/settings.yaml`), an exception to household-facing text in
French (operator, 2026-12-02). Each user can still pick French in their
Seerr profile.

Why: with French as the interface language, Seerr also shows the film and
series titles in French, which makes titles hard to recognise and request.

Rejected: French by default, the rule for household-facing text.

## Paperless: a private space for everyone

Paperless opens to `household`, `relatives` and `friends` (operator,
2026-12-02). Each person's documents and correspondents are theirs and
private by default. They share one by name in the permissions dialog.
The operator's documents stay readable by his partner unless tagged
`private`. Document types, tags, custom fields and saved views are shared
from git; correspondents are per person, because they are real names.
This replaces the household-only Paperless of 2026-11-04.

Why: the operator wants relatives and friends to be able to use it too,
and Paperless keeps documents apart by owner, so one instance with its
backups, export and restore test serves everyone.

Rejected: one shared archive for everyone, which mixes private papers; a
second Paperless instance for the others, which doubles the backups and
restore tests; relatives and friends on the SOPS member list, which needs
a PR per person and puts their email in git for no access decision;
Keycloak group sync, because the roles inside Paperless are not the
Keycloak groups. Details:
[media-home](../.kiro/specs/media-home/requirements.md) Requirement 7,
[paperless.md](paperless.md#why-it-is-like-this).

## One paging path: Alertmanager

Only Alertmanager pushes to the operator's phone (operator, 2026-12-03), on
the ntfy routes of [sre.md](sre.md#paging): a page is urgent and actionable,
everything else is an alert or an event on the dashboards. The one exception
is healthchecks.io, which notifies when Alertmanager itself has gone quiet.
Only the heartbeat check has an integration: the outside probe's check
`homelab-outside` has none (operator, 2026-12-07), and its silence is the
review alert `OutsideProbeBlind`
([observability.md](observability.md#outside-probe)).

- GitHub Actions workflows post nothing to ntfy. A failure on `main` of a
  publish, `dast`, `fuzz`, `secret-age`, `tailscale-policy` or `tofu` is
  `GitHubWorkflowFailed` (`action: review`), read from the github-exporter.
- Grafana alerting has no rules and no contact points.

Why: eleven workflows and three tools each could reach the phone with their
own rules, quiet hours and priorities. Alertmanager already has the classes,
quiet hours, grouping, inhibition and tests (`scripts/ci/alertmanager-test.sh`).

Rejected: keeping the workflow posts at low priority. They arrived as pushes
all the same (seven `renovate-render failed` on 2026-12-02 for one stuck
approval), none needed action that day.

## Keycloak subgroups are labels

The audience groups `friends`, `relatives` and `household` have subgroups
(`platform/keycloak/realm/groups.conf`, operator, 2026-12-03). A person in
a subgroup stays a direct member of its top-level group too. Subgroups hold
no role mapping and no gate names them: they are labels for access rules
that come later. The group mapper keeps `full.path=false`, so the groups
claim lists bare names, `["friends", "amicale"]`, and the new name matches
no gate.

Why: the portal's oauth2-proxy and its tile filter, Grafana, Argo CD and
Home Assistant read the groups claim, and the claim lists only the groups a
person is a direct member of. Keycloak's role inheritance reaches the
client role `access` but not the claim, so a person in `friends/amicale`
alone would pass the Keycloak gates and get a 403 at the portal. Keeping
both memberships leaves every gate as it is. The repo-policy rule
`keycloak-group-names` fails when a gate names a subgroup.

Rejected: subgroup membership only, with every portal list and tile naming
each subgroup (the lists grow with every subgroup); `full.path=true`
(every claim gate rewritten to paths, and oauth2-proxy matches exact
strings, so `/friends` still does not admit `/friends/amicale`); a mapper
that adds the parents' names (no built-in Keycloak mapper does it, and a
script mapper is custom code in the identity provider).

The household portal reads one subgroup, `kids`: next to the full Plex
counts it shows what the label-filtered Plex share of a child holds
([theater.md](theater.md#french-libraries)). It is display only, no gate,
so it needed no spec. A gate on a subgroup, such as one for the cousins,
still gets its own spec. Details:
[access-identity](../.kiro/specs/access-identity/requirements.md)
Requirement 2, [add-a-person.md](runbooks/add-a-person.md).

## One cloud: AWS

The homelab's cloud resources are in one AWS account, the one that holds the
backups; Cloudflare is DNS only (operator, 2026-12-07). Anything that must
run outside the house runs there, at no cost within the always-free tiers:
the outside probe is a Lambda function on an EventBridge Scheduler schedule
(`bootstrap/outside-probe`, [observability.md](observability.md#outside-probe)).
Its roles are bound by a permissions boundary that allows only writing their
own log group and invoking the function, and the `tofu` apply role can create
them only under that boundary ([bootstrap.md](bootstrap.md#drift-detection)),
so nothing there can reach the backups.

Why: one provider, one set of credentials and one OpenTofu workflow, already
in place with GitHub OIDC. Rejected: a Cloudflare Worker (a second cloud with
its own deploy path), GitHub Actions schedules (most scheduled runs of this
repository are dropped, #2095) and third-party uptime services (a new account
and one more party that could notify).

## A frozen NIC is power-cycled automatically

The CronJob `system-upgrade/node-autorecover` power-cycles a node's BMC slot
when the node is NotReady for 10 minutes and answers neither its Talos API
nor its kubelet, with at most 2 cycles per node in 24 hours (operator,
2026-12-11). It never acts with two nodes down, a control plane whose loss
would cost etcd its quorum, a run that cannot reach the router or the BMC, a
tuppr upgrade past its health checks, a cordoned or silenced node, or a slot the BMC
reports off. A cycle that works is an event on Homelab / Automation; a spent
budget or a node that does not come back pages `NodeAutorecoverGaveUp`, and
`HomelabNodeDown` holds while a run handles the node. How it works and how to
switch it off: [node-autorecover.md](runbooks/node-autorecover.md).

Why: an RK1 whose `rk_gmac` NIC freezes keeps its kernel running, so Talos's
panic reboot never fires, and each time (2026-12-06, 12-10, 12-11) a power
cycle of that slot alone had it Ready within 3 minutes. The household waited
for a person each time. The 10 minutes are above the longest planned
NotReady seen (6 minutes, tuppr, 2026-12-09) and keep a working cycle inside
`HomelabNodeDown`'s 15.

- A CronJob in the cluster, every 2 minutes: each run is a new pod on a
  Ready node. A Deployment's pod on the frozen node would hang there until
  its eviction 5 minutes later. `concurrencyPolicy: Replace` with a
  110-second deadline: a run's pod caught on the node that freezes never
  terminates, and with `Forbid` its Job would block every later run.
- Reachability from the run's pod by TCP (ports 50000 and 10250), next to
  the control plane's NotReady: no ICMP, so no `NET_RAW`.
- Quorum from each other control plane's own `/readyz/etcd`, which reads its
  local etcd member: no Talos API role and no Prometheus, which may be on
  the frozen node.
- The budget in a ConfigMap Argo CD creates and does not diff, written with
  its `resourceVersion`: the Role names that one object, and two runs
  cannot both act.
- The BMC certificate is self-signed and expired, so the run pins its
  SHA-256 and checks it before it sends the login.

Rejected: Talos's own watchdog timer (it reboots a node whose kernel stops
feeding it, and this kernel keeps running); a DaemonSet that reboots its own
node (nothing on a node without network can be told the node is unreachable,
and it would need host privileges); the runs on the Mac or the NAS (off when
the operator is away, and a second place holding the BMC login); a
dedicated BMC account (the BMC API has no roles, so it would hold the same
power); Prometheus as the detector (the frozen node may be the one it runs
on, and its iSCSI volume follows the node).

## A NAS reboot is ridden out

Every iSCSI session waits 900 seconds for the NAS (open-iscsi
`replacement_timeout`, 120 before), and the CronJob
`system-upgrade/iscsi-autorecover` recreates, one at a time, the pods whose
iSCSI mount died anyway (2026-12-14, #2545). How it works and how to switch
it off: [iscsi-autorecover.md](runbooks/iscsi-autorecover.md).

Why: on 2026-12-13 the NAS was away for 5 min 45 s. After 120 seconds every
session failed its queued I/O, XFS shut down on the volumes with writes in
flight, and a shut-down XFS stays shut down after the session logs back in.
35 pods were recreated by hand over 50 minutes, each with its node cordoned:
a replacement on the same node reuses the dead staging mount.

- 900 seconds is 2.6 times that outage and ends 5 minutes after
  `HomelabNASDown` pages, time to press the power button before a volume
  fails. Writers block that long instead of 2 minutes; the apps are down
  while the NAS is anyway. Queued I/O is retried when the NAS answers.
- The timeout goes in democratic-csi's node-stage Secrets
  (`node-db.node.session.timeo.replacement_timeout`), which the driver
  writes to each volume's node record before every login. Sessions staged
  before the change keep 120 until restaged; a write of 900 to their sysfs
  `recovery_tmo` overrides it live. At shutdown the kernel sets the timeout
  to 0, so a node reboot never waits on a dead NAS. CI: repo policy
  `iscsi-replacement-timeout`.
- A dead mount is told by one of two signals: a container waiting in
  `CreateContainerError` whose message is the runtime's `failed to stat
  ".../volumes/kubernetes.io~csi/<pv>/mount": ... input/output error` for
  one of the pod's iSCSI volumes, or the node's Talos API listing that mount
  with an I/O error. The listing also finds the Running pods on a dead mount
  (half of them on 12-13). `os:reader` may list; it cannot read files.
- Recovery cordons the node, deletes the pod with its UID as precondition,
  and uncordons once the replacement is placed elsewhere, or the old pod is
  gone and its volumes have left the node (a pod pinned to that node stages
  afresh), or after 3 minutes; then it waits up to 10 minutes for a Ready
  replacement before the next pod. Keycloak first, then monitoring, then the
  CNPG instances, then the rest.
- Guards: the NAS answers (through the blackbox exporter, pods may not
  reach the NAS) and has for 5 minutes; every node is Ready and none is
  cordoned but by the job itself; the pod's controller is a ReplicaSet, a
  StatefulSet or a CNPG Cluster; 2 recreates per workload and 60 in all in
  24 hours. RBAC: delete pods, patch nodes, its own state ConfigMap.
  Nothing on claims or volumes, nothing on a controller; Immich and CNPG
  get pod deletes like the rest.
- Pages only when the recovery fails: `ISCSIAutorecoverGaveUp` (budget, no
  controller) and `ISCSIMountsDeadUnrecovered` (dead mounts for 90 minutes).
  A recreate is an event on Homelab / Automation.

Rejected: the timeout in the Talos iscsi-tools extension's `iscsid.conf`
(the extension has no setting for it; overriding the file means a service
config on every node and an iscsid restart under live sessions, and the
driver rewrites the node record at each stage anyway); `-1`, queue forever
(a NAS that never returns leaves every writer hung with no error to act
on); 600 seconds (1.7 times the outage, ending at the page); multipath
(one portal). Detection from kubelet volume stats (the main Prometheus
dies with its iSCSI volume) or from dmesg's XFS shutdown (mapping `sdX` to
a volume needs `os:admin`); `kubectl exec` into the privileged CSI node pod
(node root for a CronJob); a privileged DaemonSet on the kubelet directory.
A delete without the cordon (the replacement reuses the dead mount); a node
reboot (too heavy); any claim or volume operation. An alert on
`CreateContainerError` in the nas-watch Prometheus: it scrapes only its
probe, and a main Prometheus that stays dead stops the Watchdog heartbeat,
which pages.

## Pre-change snapshots expire after 14 days

A pre-change ZFS snapshot on the NAS is named `pre-<topic>-<yyyymmdd>`, and
the CronJob `democratic-csi/nas-snapshot-janitor` destroys it 14 days after
its ZFS `creation` time, only while every `slo:backup_fresh` series is 1
(2026-12-23, #2862). Holds, clones, other names, TrueNAS's `update--*`
snapshots and everything outside pool `homelab` are never touched; what is
left past 14 days is listed by `NASSnapshotsPastExpiry`, a stopped janitor by
`NASSnapshotJanitorStale`, both review only. The permanent snapshot of the
Immich zvol ("never the newest") is dropped: the library has two restic
copies (S3 and the NAS), restore-tested weekly. How it works:
[backups.md: Pre-change snapshots](backups.md#pre-change-snapshots).

Why: manual snapshots piled up. `@pre-scale-20261117` held 174 GiB after 36
days and `@pre-talos` 842 GiB after 70, while the pool forecast neared 85%
(#2843). A snapshot is the rollback point of one change; problems show
within days, and restic (months) and CNPG (30 days of point-in-time
recovery) cover the rest. 14 days covers a weekend plus a week away, since
risky changes happen Monday to Friday. The age comes from ZFS, so a
mistyped date in a name cannot expire a fresh rollback point; the backup
gate fails closed. In the cluster next to `nas-iscsi-guard`: in git, with
unit tests, alerts tested in CI, the same API key and an enforced egress
policy.

Rejected: TrueNAS periodic snapshot task retention (it prunes only its own
naming schema, takes snapshots on a schedule and cannot check the
backups); a cron job or script on the NAS (outside git, no tests, no
metrics); a ZFS user property holding each snapshot's expiry (the UI cannot
set it when taking a snapshot, and a forgotten or mistyped property never
expires); the date in the name as the clock (a mistyped date deletes a
fresh rollback point); an alert only (the cleanup stays with a person);
7 days (shorter than a week away) and 30 days (hundreds of GiB with the
pool near its forecast); a gate on the Immich backups only (any app's
volume can be in a set); the figures from truenas-exporter (a 275-580 KB
snapshot listing on every 60-second scrape of a NAS that resets itself,
#2544, for a daily figure).

## Book trials dropped

Calibre-Web Automated stays the ebook library and Audiobookshelf the
audiobook one. Trials next to them, each removed with its client, route,
policies and volume:

- Grimmory (an ebook browser and reader at `library.lilalala.com`), tried
  and dropped on 2026-12-22: its browsing did not beat Calibre-Web once the
  library was cleaned up, and it sees new books only after a rescan.
- Komga (a manga and comics reader at `comics.lilalala.com`), tried and
  dropped on 2026-12-22: it makes one series per folder, and the Calibre
  layout has one folder per volume, so a 25-volume series shows as 25.

## No log store until the stack is chosen

On 2026-12-23, with SigNoz on its way out (#2886), Vector stopped shipping
pod and Talos logs. It still reads, parses and counts every event and
exports the metrics (`vector_log_events_total`, `vector_audit_records_total`,
which `AuditAVCRateHigh` and the parse ratio read); no store keeps the logs
until #801 chooses the observability stack, which then gets one sink in
`platform/vector/values.yaml`.

Why not point Vector at the comparison's `o11y-loki` meanwhile:

- It would fill up. Vector shipped about 6.5 GB of OTLP a day (4.9 M
  events); at a 10:1 ratio that is about 0.65 GB of chunks a day against
  Loki's 5 GiB volume (1.4% used), whose 60-day retention keeps experiment
  A's data until 2027-02-07 (#2488). The volume would be full in about a
  week, and Loki would stop ingesting the comparison's data too.
- It would change what the comparison measures: `o11y-loki` is a
  contender, and its bytes per item and query times are in the report.
- It would tie production logs to a disposable experiment, whose
  switch-off would become a logging outage, and need new ingress rules in
  its enforced default-deny namespace for Vector's host-network pods.

The cost: until then, pod logs are readable only with `kubectl logs` while
the kubelet keeps the files, and Talos logs with `talosctl logs` and
`talosctl dmesg` ([observability.md](observability.md#logs)).
Rejected: `o11y-loki` (above); keeping SigNoz and fixing ClickHouse (the
operator decided to remove it); a new production Loki now (it would pre-empt
#801).

## SigNoz removed

SigNoz (logs on ClickHouse, with ZooKeeper and the Altinity ClickHouse
operator) was removed on 2026-12-23 by operator decision (#2886). It had
been on trial since 2026-10-17 as the one place for signals (#801). In
December ClickHouse crash-looped (230 restarts in 19 hours) and the schema
migrator Job failed, so the Application stayed Degraded for a day and held
tuppr's health check, which blocks Talos upgrades. Logs alone took about
2 cores and a 50 GiB volume, and SigNoz was not part of the comparison's
experiment B.

Removed with it: the Application and its chart, the ClickHouse operator and
its CRDs, the Keycloak client `signoz` (kept deleted through
`removed_clients`), `signoz.lilalala.com`, its probe, alerts, SLO matchers,
backup target and CI entries. Its login decision (Keycloak first, then
SigNoz's own login, Google only on a Workspace domain) went with it.

Kept, for an article on the experiment (operator, 2026-12-23): the three
volumes, ClickHouse's logs and traces, the SigNoz database and ZooKeeper,
as Released PVs with their zvols
([backups.md](backups.md#kept-volumes)); and the restic repository
`signoz/metadata` with the last metadata snapshots and its IAM writer,
until the operator removes both (#2887). The next log store
is #801's choice
([No log store until the stack is chosen](#no-log-store-until-the-stack-is-chosen)).

## No spare Turing Pi board

A dead Turing Pi 2 board is replaced by ordering a new one; no spare is kept
at home (operator, 2026-12-23, #985). The homelab is down for the lead time,
and the steps are in
[cold-start.md](runbooks/cold-start.md#the-board-is-dead).

Why: a dead board loses no data. The volumes are on the NAS, the backups in
S3, and each RK1 keeps its install on its own eMMC, so the modules move to
the new board as they are. Rejected: a spare board, which shortens the
outage to the swap but is bought to sit unused.

## A sealed config change rolls its pod through a revision

evcc reads its sealed `evcc.yaml` only at start. `scripts/evcc-config.sh
edit` sets the Secret's key `revision` and the pod annotation
`homelab.lilalala.com/config-revision` to the UTC time of the edit
(2026-12-25, #2979). The annotation changes the pod template, so the merge
rolls the pod; the init container `wait-config` reads the annotation through
the downward API and waits until the mounted Secret has the same revision,
so a pod that starts before `secrets-apps` has synced does not start evcc
with the old file. `tests/test_evcc.py` fails when the annotation is older
than the file's sops `lastmodified` by more than 10 minutes, which catches a
sealed edit without the bump. The pattern is in
[secrets.md](secrets.md#a-config-read-only-at-start).

Why: a change to the sealed file alone updated the Secret but not the pod,
and the change stayed unapplied until a manual restart (#2976).

Rejected: a new Secret name on every edit (one PR, but repo-policy
`secret-before-consumer` refuses a pod that needs a Secret the same PR adds);
the new Secret and the Deployment change in two PRs (two merges per edit); a
renamed Secret mounted `optional` with a wait (gets around that rule); a
checksum annotation alone (the two Applications sync independently, so the
pod can roll before the Secret changes, the race
[secrets.md](secrets.md#rotating-a-credential) notes for usage-exporter);
Reloader (a new controller with write access to workloads, for one app); a
manual `rollout restart` after the merge (the gap itself).
