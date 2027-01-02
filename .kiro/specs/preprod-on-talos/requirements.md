---
kind: change
status: active
created: 2027-01-02
issue: 3159
---

# Requirements: preprod-on-talos

## Introduction

The pre-production stage ([testing.md, layer 3](../../../docs/testing.md#3-pre-production-kind))
boots an ephemeral kind cluster from a `kindest/node` image pinned in
`.github/workflows/ci.yaml`, dry-runs all of `deploy/` server-side and boots
the stateless workloads of `ci/kind-workloads.txt`. kind publishes node
images only with its own releases, so a new Kubernetes minor cannot be
rehearsed until kind ships one:

- Kubernetes v1.38.0 was released on 2026-12-16, and Renovate opened #2647
  (`ghcr.io/siderolabs/kubelet` v1.38.0) on 2026-12-17.
- On 2027-01-02 the newest `kindest/node` tag is still v1.37.0, from kind
  v0.33.0 (2026-08-26): 17 days after the release, no image.

The operator asked to replace kind so that a new minor is rehearsed as soon
as it is released (#3159). This spec replaces the kind cluster with a Talos
cluster in Docker at the Kubernetes version of `talos/talconfig.yaml`, runs
it beside kind until it has proven itself, then removes kind. The
candidates and the decision are in the [design](design.md#candidates).

What it delivers is a rehearsal as soon as the stage's Talos supports the
new minor, which the live upgrade needs first anyway. On the release day
that holds only for a minor the pinned Talos already supports. For 1.38
the earliest point was 2026-12-25, when `TALOSCTL_VERSION` reached v1.15.0
(#3101), 9 days after the release; kind still has no image.

Two findings shape the scope. First, #2647 also fails without kind: the
`talos` job rejects Kubernetes 1.38 on Talos 1.14 (`talos-genconfig:
Kubernetes 1.38 is outside 1.33-1.37 for Talos 1.14`), so the live upgrade
needs Talos 1.15 on the nodes first (#2858, rolling out on 2027-01-02).
Second, the `talos-upgrade` job already rehearses node upgrades on a Talos
QEMU cluster without kind; this spec leaves it unchanged.

## Glossary

- **Stage**: the pre-production checks of one CI job: CRDs, the
  server-side dry run of `deploy/`, the boot of the listed workloads.
- **Kind stage**: today's `preprod` job (`scripts/ci/kind-preprod.sh`),
  renamed `preprod-kind` in task 1.
- **Talos stage**: the new `preprod` job (`scripts/ci/talos-preprod.sh`):
  a Talos cluster created by `talosctl cluster create docker`.
- **Stage Kubernetes version**: `kubernetesVersion` of `talos/talconfig.yaml`
  at the checked-out commit, or the `preprod_kubernetes` input of a manual
  dispatch.
- **Stage Talos image**: `PREPROD_TALOS_IMAGE` in `ci.yaml`,
  `ghcr.io/siderolabs/talos` at `TALOSCTL_VERSION`, pinned by digest.
- **Trial**: the period in which both stages run and only the kind stage
  gates `ci`.
- **Green run**: a completed `ci` run in which every step of the Talos
  stage concluded `success` or `skipped`.
- **Workload list**: `ci/kind-workloads.txt`, renamed
  `ci/preprod-workloads.txt` in task 2.

## Requirement 1: A pre-production stage without kind

**User story:** As the operator, I want pre-production to run on the
cluster's own OS and network stack, so that it needs no third-party node
image and tests what the nodes run.

1. THE `preprod` job SHALL create a throwaway cluster with
   `talosctl cluster create docker`: one control plane, one worker, the
   stage Talos image, no Flannel and no kube-proxy.
   (`scripts/ci/talos-preprod.sh`, `.github/workflows/ci.yaml`)
2. THE cluster SHALL run the stage Kubernetes version, the exact patch
   release, not only its minor, and the stage Talos version. THE `create`
   stage SHALL fail unless every node's kubelet and the API server report
   the stage Kubernetes version and every node reports `TALOSCTL_VERSION`.
   (the version check of `create`, `tests/bash/test_talos_preprod.sh`)
3. THE cluster SHALL run Cilium at the chart version of
   `ci/helm-releases.yaml` with `infrastructure/cilium/values.yaml`, as the
   nodes do, installed after every CRD is established.
4. THE stage SHALL run the three checks of the kind stage unchanged in
   meaning: the CRDs (the sources pinned in `ci/schemas/SOURCES.txt`,
   sha256-checked, then the CRDs vendored in `deploy/`), a server-side dry
   run of all of `deploy/` as `argocd-controller`, and the boot of the
   workload list (every Deployment rolls out, every Service gets a ready
   endpoint, every Valkey answers `PING` through its Service).
5. THE boot SHALL run each image at the digest written in `deploy/`,
   pulled by the nodes; no digest is stripped.
6. THE `preprod` job SHALL run on a GitHub-hosted arm64 runner, so the
   boot runs the `linux/arm64` variants the nodes run.
7. THE job SHALL hold no credentials: `permissions: contents: read`, no
   secret, no cluster credential; the throwaway cluster's keys are
   generated in the job and die with the runner.

## Requirement 2: A new minor is rehearsed as soon as the stage's Talos supports it

**User story:** As the operator, I want a Renovate pull request that moves
`kubernetesVersion` to be rehearsed at the new version as soon as the
stage's Talos supports that minor, so that no test image delays it beyond
what the live upgrade waits for anyway.

1. WHEN a pull request changes `kubernetesVersion` in `talos/talconfig.yaml`,
   THE `preprod` job SHALL run on it at the new version.
   (`scripts/ci/ci_scope.py`: `talos/**` runs `preprod`;
   `tests/test_ci_scope.py`)
2. THE stage SHALL need no pin in this repository per Kubernetes version:
   the kubelet (`ghcr.io/siderolabs/kubelet:<version>`) and the control
   plane images come from the version Talos is asked to run, as on the
   nodes.
3. WHEN `ghcr.io/siderolabs/kubelet:<version>` does not exist, THE stage
   SHALL fail before it creates a cluster, with an error naming the image.
4. THE stage SHALL NOT check Talos's support matrix itself: the stage
   Talos decides at create. The live upgrade keeps its own check (the
   `talos` job's `talos-genconfig`). After promotion (task 5), a pull
   request for a minor the stage Talos does not support yet fails
   `preprod`, as it fails `talos`.

## Requirement 3: A manual rehearsal of another version

**User story:** As the operator, I want to rehearse a version before any
pull request asks for it.

1. THE `ci` workflow's `workflow_dispatch` SHALL accept an optional input
   `preprod_kubernetes`. WHEN it is set, THE Talos stage SHALL run that
   version in place of `talos/talconfig.yaml`'s.
2. WHEN `preprod_kubernetes` is set and is not of the form `vX.Y.Z`
   (digits only), THE stage SHALL fail before it creates anything, with an
   error naming the input. (`tests/bash/test_talos_preprod.sh`)
3. THE input SHALL change nothing but the stage Kubernetes version; every
   other job runs as on any dispatch.

## Requirement 4: The gate keeps its rules

**User story:** As the operator, I want the CI gate to stay one check with
the same scoping rules while its pre-production stage changes.

1. `ci` SHALL stay the only required check, and SHALL need every other
   job of `ci.yaml` and loop over exactly those jobs.
   (`tests/test_ci_workflow.py`: `test_ci_needs_every_job`,
   `test_ci_loop_matches_needs`)
2. THE `preprod` scope SHALL be `true` for `deploy/`, `talos/`,
   `infrastructure/cilium/` and every shared input, on every push to
   `main`, every dispatch and the daily run, and WHEN `scope` fails or
   writes nothing (fail closed). Every repository path the Talos stage
   reads SHALL run `preprod`. (`tests/test_ci_scope.py`, a guard test over
   the paths `scripts/ci/talos-preprod.sh` names)
3. WHILE the trial lasts, a Talos stage that ends `failure` or
   `cancelled` SHALL NOT fail `ci` or the workflow run: `ci` prints a
   warning naming the result. The kind stage SHALL gate `ci` as today.
   A Talos stage still queued holds `ci`: queue time is not bounded
   ([design, Two jobs, one gate](design.md#two-jobs-one-gate)).
   (`tests/test_ci_workflow.py`: `test_ci_accepts_a_skip_only_when_scope_ruled_it_out`)
4. After promotion (task 5) the Talos stage SHALL gate `ci`; after task 6
   it SHALL be the only pre-production stage.

## Requirement 5: Pins

1. `PREPROD_TALOS_IMAGE` SHALL be `ghcr.io/siderolabs/talos:<TALOSCTL_VERSION>@sha256:<64 hex>`.
   (repo-policy `talosctl-version-match`, `tests/test_repo_policy.py`)
2. Every tool the job installs (talosctl, kubectl, helm, yq) SHALL be
   pinned by version and by a linux/arm64 sha256
   (`<TOOL>_ARM64_SHA256`) and checked before it runs; the amd64
   downloads keep their URLs and `<TOOL>_SHA256`.
   (`scripts/ci/install-tool.sh`, `tests/bash/test_install_tool.sh`)
3. Every action SHALL be pinned by commit SHA. (`scripts/ci/check-pins.sh`)
4. `ci.yaml` SHALL NOT pin the stage Kubernetes version; only
   `talos/talconfig.yaml` does, moved by Renovate.
5. The Kubernetes component images (kubelet, `kube-apiserver`,
   `kube-controller-manager`, `kube-scheduler`, etcd, CoreDNS) are pulled
   by the tags Talos derives from the stage Kubernetes version, as on the
   nodes (talconfig pins no digest). This is the one exception to digest
   pinning: a digest per version is the per-version pin Requirement 2.2
   removes. The Cilium images come by digest from the chart, and every
   boot image by digest from `deploy/`. (`docs/testing.md`, "Why it is
   like this")

## Requirement 6: Proof, then removal

1. THE kind stage SHALL stay and gate until the Talos stage has 30
   consecutive green runs that span at least 3 calendar days (UTC) and
   include at least 10 runs on `main`. Each counted run's `preprod` job
   SHALL start at most 5 minutes later, from its creation, than
   `preprod-kind` in the same run, and the median of `preprod`'s own
   duration (start to end) SHALL be at most 10 minutes
   ([design, The verdict](design.md#the-verdict)). A red run is left out
   only when its re-run fails again at the same check and the promotion
   pull request lists it with the issue that fixes it.
2. A CI run SHALL rehearse Kubernetes v1.38.0 on the Talos stage, with
   #2647 left unmerged and the live cluster untouched. WHEN it fails, THE
   spec SHALL record why and what is left.
3. THE Talos stage SHALL gate `ci` (promotion) in its own pull request,
   after the trial. THE kind stage SHALL be removed in its own pull
   request, after the promotion's run on `main` is green.

## Requirement 7: The Talos rollout keeps its CI job

1. No task SHALL change the `talos` or `talos-upgrade` jobs,
   `scripts/ci/talos-upgrade-rehearsal.sh`, `ci/talos-rehearsal/`,
   `TALOSCTL_VERSION` or `scripts/lib/talos.sh`.
2. `scripts/ci/install-tool.sh` SHALL install the amd64 tools the
   `talos-upgrade` job uses exactly as before: same URLs, same checksum
   keys. (`tests/bash/test_install_tool.sh`)

## Requirement 8: Docs and lists say what runs

1. `docs/testing.md` SHALL describe the stage that runs: both stages
   during the trial, the Talos stage alone after task 6, with its "Why it
   is like this" entry and the rejected options.
2. THE tech radar SHALL carry kind in `hold` and Talos in Docker in
   `trial` during the trial, then in `adopt` after task 6.
   (`techradar/entries.yaml`, `scripts/ci/techradar-check.sh`)
3. THE workload list and every doc that names it SHALL use
   `ci/preprod-workloads.txt`; the steering (`tech.md`, `structure.md`)
   SHALL name no kind cluster after task 6.

## Non-functional requirements

- Wall time: the Talos stage's median duration at most 10 minutes, and
  its wait for a runner at most 5 minutes beyond the kind stage's in the
  same run, so it does not become `ci`'s critical path (today a `ci` run
  on `main` completes 7 to 11 minutes after it starts; the kind stage's
  median is 3.6 minutes). The median from the run's start to the job's
  end is reported, not judged: it includes the account's 20-job queue.
- Runner use: one runner per run in which `preprod` is in scope, as today;
  two during the trial.
- Flakiness: 30 consecutive green runs bound the flake rate below 10% at
  95% confidence before the stage gates (rule of three).
- Public repository: no secret, no cluster credential, no personal data
  in the job, its logs or the spec.

## Acceptance criteria

1. On task 1's pull request, `preprod` runs on the arm64 runner at the
   stage Talos image (Talos v1.15.0) and talconfig's `kubernetesVersion`
   at the pull request head (v1.37.4 on 2027-01-02); its `create` step
   passes the version check and prints `versions: talos v1.15.0 on 2
   nodes, kubelet <version> on 2 nodes, apiserver <version>`, and its log
   shows `dry-run: <n> objects accepted ... rc=0`, `boot: <n>
   Deployment(s), <m> Service(s), rc=0` and `ok    valkey` for both
   Valkeys.
2. `python3 -m pytest tests/test_ci_workflow.py tests/test_ci_scope.py
   tests/test_repo_policy.py -q` and `bash tests/bash/test_install_tool.sh`,
   `bash tests/bash/test_talos_preprod.sh` pass.
3. A `ci` dispatch on a scratch branch with `preprod_kubernetes=v1.38.0`
   shows `preprod` green, its version check passed at v1.38.0, or the spec
   records why not and what is left.
4. `bash tests/bash/test_talos_preprod.sh` shows `versions` failing for
   `PREPROD_KUBERNETES=1.38` with an error naming the input, before any
   `docker` or `talosctl` call. (A dispatch runs every job, so this is not
   proven by a dispatch.)
5. The promotion pull request's body lists the 30 green runs that satisfy
   Requirement 6.1, with their run IDs.
6. After task 6, `git grep -n -i -E 'kind create|kindest|KIND_(VERSION|SHA256|NODE_IMAGE)|kind-preprod|kind-workloads' -- ':!.kiro/specs/preprod-on-talos/' ':!.kiro/specs/cnpg-drain-on-upgrade/'`
   finds nothing outside closed-spec links at a commit, in active and
   living specs alike (cnpg-drain-on-upgrade's kind job is #741's to move;
   this spec is deleted in task 7). When task 6 keeps the kind tool for
   another job on `main`, `KIND_VERSION`, `KIND_SHA256` and the `kind`
   case of `scripts/ci/install-tool.sh` are the allowed matches. `ci`
   passes on `main`.
7. `git diff <base>..<head> -- scripts/ci/talos-upgrade-rehearsal.sh ci/talos-rehearsal/ scripts/lib/talos.sh`
   is empty for every pull request of this spec, and the `talos` and
   `talos-upgrade` job blocks of `ci.yaml` are identical before and after
   (`yq '.jobs.talos, .jobs."talos-upgrade"'`).
8. #2647 is not merged by this spec, and no task runs `kubectl`,
   `talosctl` or any write against the live cluster.

## Out of scope

- Upgrading the live cluster to Kubernetes 1.38, and merging #2647. What
  #2647 still needs besides a stage is listed in the
  [design](design.md#what-2647-still-needs).
- The `talos-upgrade` rehearsal: its provisioner, its triggers, and
  sharing code with it.
- Booting upstream charts in pre-production (#2196).
- The `cnpg-maintenance` proof job that cnpg-drain-on-upgrade (#741)
  plans on kind ([design, Other users of kind](design.md#other-users-of-kind)).
- Pre-release Kubernetes versions (`-rc.N`) as dispatch input.
- A registry cache for the nodes' image pulls.

## Assumptions

Each is checked in task 1's pull request; the
[design](design.md#risks-and-fallbacks) says what happens when one fails.

- GitHub offers the hosted label `ubuntu-26.04-arm` to this public
  repository (else `ubuntu-24.04-arm`, then amd64: design risk 2).
- `talosctl` v1.15.0 `cluster create docker` takes the flags v1.14.8 shows
  (`--image`, `--kubernetes-version`, `--workers`, `--config-patch*`,
  `--cpus-*`, `--memory-*`, `--talosconfig-destination`).
- Cilium 1.20 with the repository's values runs on Talos nodes in Docker
  on the runner's kernel.
- A job-level `continue-on-error: true` keeps the workflow run's
  conclusion `success` while the job's steps keep their real conclusions.
