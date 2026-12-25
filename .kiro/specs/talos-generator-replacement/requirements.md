---
kind: change
status: active
created: 2026-12-23
issue: 2878
---
# Requirements: talos-generator-replacement

## Introduction

talhelper renders the Talos machine configs from `talos/`. Its repository
was archived on 2026-08-26; the last release, 3.1.17, vendors the Talos
config library at 1.14.0-alpha.2 and refuses `talosVersion: v1.15.0` in
both `validate` and `genconfig`. Every Talos workflow runs it: the CI job
`talos`, `task talos:genconfig`, `talos:apply`, `talos:upgrade` and
`talos:upgrade-k8s` (through `talhelper gencommand`), and the CronJob
`system-upgrade/talos-drift`. Talos 1.15.0 was released on 2026-12-23, and
the same day the operator agreed to run Talos 1.15 and Kubernetes 1.38 on
the morning of 2026-12-24. The issue, #2878, asks for a replacement before
then.

This spec replaces talhelper with talosctl, which CI, the CronJob and the
operator's Mac already pin, and keeps every byte of the machine configs the
nodes run.

Measured on 2026-12-23 ([design, What the nodes run](design.md#what-the-nodes-run)):

- The running configs use the document layout of the 1.14.0-alpha.2
  library. Every maintained generator renders the final 1.14 or the 1.15
  layout instead, with other defaults. One of those defaults renames the
  secretbox key that encrypts every Secret in etcd from `key1` to `key2`.
- `talosctl gen config` does not check that the Kubernetes version suits
  the Talos version. talhelper did, and that check keeps #2647
  (Kubernetes 1.38) red while main is on Talos 1.14.
- Renovate PR #2858 (Talos v1.15.0) has GitHub auto-merge on (a draft
  labelled `no-automerge`, auto-merge off, since 2026-12-24), and its only
  red check is `talos`, because talhelper refuses v1.15.0. A generator on
  main that accepts Talos 1.15 would let #2858 go green after its next
  rebase and merge at any hour, before the orchestrator's go.

Assumptions:

- "talhelper 3.1.17's output" means what `scripts/talos-genconfig.sh` writes
  today: talhelper's render, then the documents in `talos/patches/talosctl/`
  applied with `talosctl machineconfig patch`. The nodes run that, so it is
  the reference.
- The Taskfile ports keep the talosctl commands `talhelper gencommand`
  prints today. No new behaviour is added, with one deliberate exception:
  the generated `talosconfig` loses talhelper's default nodes (1.4).
- A byte comparison is only meaningful with the same talosctl binary on
  both sides. The bytes depend on the talosctl version (for example, the
  quoting of `auto: off`), and the nodes re-encode both sides before they
  compare.

## Glossary

- **Render**: the four machine configs and `talosconfig` that
  `scripts/talos-genconfig.sh` writes to `talos/clusterconfig/`.
- **talhelper pipeline**: the render of `scripts/talos-genconfig.sh` on
  `main` at `18361500`: `talhelper genconfig --offline-mode`, then the
  `talos/patches/talosctl/` documents applied with talosctl.
- **New generator**: the talosctl-only render this spec adds
  (`scripts/talos-render.sh` until the switch, `scripts/talos-genconfig.sh`
  after it).
- **Base**: `talos/base/controlplane.yaml` and `talos/base/worker.yaml`. They
  hold the machine config layout the talhelper pipeline renders, without
  secrets, versions or node values.
- **Node patch**: `talos/nodes/<hostname>.yaml`, the values that differ
  between nodes.
- **Bundle**: the Talos secrets bundle: the sealed `talos/talsecret.sops.yaml`,
  `talosctl gen secrets` output (CI) or `talosctl gen secrets
  --from-controlplane-config` output (the drift check).
- **Same talosctl**: one talosctl binary renders both sides of a
  comparison.
- **Switch**: the pull request after which nothing runs talhelper (task 3).
- **Range table**: `TALOS_K8S_RANGES` in `scripts/lib/talos.sh`, the
  Kubernetes minors each Talos minor supports.
- **Phase (b)**: the Talos 1.15.0 rollout on 2026-12-24, after the
  orchestrator's go. It is not a task of this spec; this spec only
  specifies the one change it makes to the generator (the 1.15 line of the
  range table, on #2858). Planned for 2026-12-24; now step (c) of the
  2026-12-28 runbook.

## Requirement 1: The new generator renders what the nodes run

**User story:** As the operator, I want the replacement to render exactly
the configs the nodes run, so that changing the tool changes nothing on the
cluster.

1. With `talosVersion: v1.14.9`, `kubernetesVersion: v1.37.4` and the sealed
   `talos/talsecret.sops.yaml` and `talos/talenv.sops.yaml` as they are, the
   four machine configs of the new generator SHALL be byte-identical to the
   talhelper pipeline's with the same talosctl. This SHALL hold for the
   talosctl of `TALOSCTL_VERSION`, for the operator's talosctl and for
   talosctl v1.15.0.
2. Until the switch, the CI job `talos` SHALL render both ways from one
   throwaway bundle, with workload isolation off and on, and fail unless
   every file is byte-identical.
3. For each node, `talosctl apply-config --dry-run` of the new render SHALL
   print the same output as for the talhelper pipeline's render. The check
   is read-only.
4. The generated `talosconfig` SHALL have the context `homelab`, the three
   control plane addresses as endpoints in file order, and the cluster's OS
   CA, like talhelper's. Its client certificate SHALL be accepted by the
   nodes. Its `nodes` SHALL not be set: talhelper set all four, so a
   command without `-n` reached every node, and every command in the
   repository and the docs already passes `-n`.
5. `talos/talsecret.sops.yaml` and `talos/talenv.sops.yaml` SHALL not change:
   no re-seal, no new secret.
6. IF the comparison in 1.1 is not byte-identical, THEN the switch SHALL NOT
   merge until every differing line is listed in the pull request with the
   reason it means the same, and 1.3 holds for every node.

## Requirement 2: Any Talos minor, with the Kubernetes guard

**User story:** As the operator, I want Talos 1.15 and later to render
without a new tool release, so that an archived dependency never blocks an
upgrade again.

1. The new generator SHALL render any `talosVersion` of the form
   `vX.Y.Z` whose minor has a line in the range table. On main, the table
   has one line: Talos 1.14 takes Kubernetes 1.33 to 1.37. The line for a
   new Talos minor SHALL land in the pull request that bumps `talosVersion`
   to it, and CI SHALL fail when the table holds a minor above
   `talosVersion`'s. For Talos 1.15 (1.33 to 1.38), that is the phase (b)
   commit on #2858.
2. IF `kubernetesVersion` is outside the range of the Talos minor, or the
   minor has no range, THEN the generator SHALL fail and name the range and
   the support matrix. With Talos 1.14 on main, #2647 (Kubernetes 1.38)
   therefore stays red, as it is today, and #2858 (Talos 1.15.0) stays red
   until the phase (b) commit.
3. A change of `talosVersion` SHALL change only the installer image line in
   the render. A change of `kubernetesVersion` SHALL change only the kubelet
   image line, plus the four component image lines on control planes. New
   Talos defaults never enter the configs through a version bump.
4. The render SHALL pass `talosctl validate --mode metal` with the talosctl
   of `TALOSCTL_VERSION` and with talosctl v1.15.0.

## Requirement 3: Fewer tools, nothing new to trust

**User story:** As the operator, I want the archived tool gone and nothing
less trustworthy in its place.

1. After the switch, nothing SHALL install, pin, run or name talhelper in
   `scripts`, `.github`, `Taskfile.yml`, `platform`, `ci` or `talos`,
   comments included. After the last task, the docs SHALL name
   talhelper only as the tool that was replaced.
2. The new generator SHALL use only talosctl, yq, sops (on the Mac, for the
   sealed files) and POSIX shell tools. talosctl is pinned as today. yq is
   pinned by version and sha256 in CI and by digest in the CronJob. The
   `talos` job and the CronJob pin yq. The bash unit tests run on the
   runner's mikefarah yq v4, as `tests/test_ci_workflow.py` does, and
   `test_talos_lib.sh` fails unless `yq --version` names mikefarah v4.
3. No secret value SHALL appear in git, in a log, in a pull request or in
   any process argument list. The base and the node patches SHALL hold no
   secret. Rendered files SHALL be mode 0600. Intermediate files SHALL stay
   in a temp dir that is removed on exit. Errors SHALL name the field, never
   the value.
4. The Image Factory schematic ID SHALL be recorded next to the schematic in
   `talos/talconfig.yaml`, and CI SHALL fail unless it is the sha256 of the
   schematic's canonical form, which is how the Image Factory computes it.

## Requirement 4: The CI job, the Taskfile tasks and the drift check

**User story:** As the operator, I want every Talos workflow to keep working
as it does today, on the new generator.

1. The CI job `talos` SHALL keep every invariant of
   `scripts/ci/talos-validate.sh` and add: the secretbox key is named `key1`,
   with one key, on control planes only; the image lines carry the pinned
   versions; each node's hostname and address match `talos/talconfig.yaml`;
   every node has a node patch and every node patch has a node; the base and
   the node patches hold no secret material and no image line; the native
   1.14 layout documents (`KubeletConfig`, `UnattendedInstallConfig`,
   `VolumeConfig`) are absent; the generated `talosconfig` has no default
   nodes; the range table's highest Talos minor is `talosVersion`'s; and
   the checks of 2.2 and 2.3.
2. `task talos:genconfig`, `talos:apply`, `talos:upgrade`,
   `talos:upgrade-k8s` and `talos:etcd-snapshot` SHALL run the same talosctl
   commands as today ([design, Node commands](design.md#node-commands)).
   `task talos:image-url` SHALL print exactly one line on stdout, the bare
   disk image URL, equal to `talhelper genurl image --offline-mode -n
   <any node>`, so that `URL=$(task talos:image-url)` works.
3. The CronJob `talos-drift` SHALL keep its schedule, its check script and
   its metrics, and SHALL render main with the new generator. The talhelper
   image volume SHALL be replaced by a yq image volume.
4. The switch SHALL be one pull request. The generator, the CI job and the
   CronJob change together, so main never has a generator that one of its
   callers cannot run.
5. With a sealed bundle, the generator SHALL find the age identity as
   today's script does (`scripts/lib/sops-age.sh`): in `SOPS_AGE_KEY_FILE`,
   `~/.config/sops/age/keys.txt` or the macOS default.

## Requirement 5: The cluster is not touched

**User story:** As the operator, I want this change to leave the nodes
alone, because the Talos 1.15 window is the next morning.

1. No task SHALL apply a config to a node or upgrade one. The only live
   calls are read-only: `talosctl apply-config --dry-run`, `talosctl
   version` and `kubectl get` or `logs` with the read-only kubeconfig. A
   check it is refused moves to the rollout runbook's pre-flight.
2. The admin kubeconfig and the admin talosconfig in
   `~/homelab-backups/talos/` SHALL keep working. Nothing rotates a
   certificate or a key.
3. After the switch, the next scheduled `talos-drift` run SHALL succeed and
   report, per node, the same result as the talhelper pipeline's dry-run
   recorded in task 1.

## Acceptance criteria

1. Task 1's pull request shows, with the sealed secrets, `identical` for the
   four machine configs under each of the three talosctl binaries of 1.1.
   (Requirement 1.1)
2. The CI job `talos` on task 1's pull request runs the equivalence step and
   passes, with isolation off and on. (1.2)
3. Task 1's pull request shows, for each of the four nodes, the same
   `apply-config --dry-run` output for both renders, given as line counts.
   This is checked with renders from the talosctl of `TALOSCTL_VERSION` and
   from talosctl v1.15.0. (1.3, 5.3)
4. `talosctl --talosconfig talos/clusterconfig/talosconfig -n 192.168.1.239
   version --short` answers with a server version after the new generator
   ran. The context, endpoints and CA match talhelper's `talosconfig`, and
   `.contexts.homelab.nodes` is null in the new one (talhelper's lists four
   addresses). CI checks the same three fields and the null `nodes`. (1.4,
   5.2)
5. `git diff origin/main -- talos/talsecret.sops.yaml talos/talenv.sops.yaml`
   is empty on every pull request of this spec. (1.5)
6. On main after the switch, in CI: with `kubernetesVersion: v1.38.0` (and
   `talosVersion: v1.14.9`), the generator exits non-zero and names
   `1.33-1.37`; with `talosVersion: v1.15.0` (and `kubernetesVersion:
   v1.37.4`), it exits non-zero with `no Kubernetes range for Talos 1.15`.
   CI derives both cases from main's versions (the next Kubernetes minor
   above the range, the next Talos minor), so they hold after phase (b)
   without an edit. A copy of the range table with a line for the next
   Talos minor fails the table check. #2858's latest `talos` run fails,
   with that message if it is rebased before phase (b). (2.1, 2.2)
7. In CI, a patch bump of `talosVersion` (`v1.14.10`) changes only the
   installer image line of each render. A patch bump of `kubernetesVersion`
   (`v1.37.5`) changes only the kubelet image line on every node and the
   four component image lines on each control plane. Each changed line
   carries the new version. (2.3)
8. Every render passes `talosctl validate --mode metal` in CI, and task 1
   records the same check with talosctl v1.15.0. (2.4)
9. After the switch, `git grep -n talhelper -- scripts .github Taskfile.yml
   platform ci talos` on main is empty. After task 5, `git grep -n talhelper
   -- docs README.md .kiro/steering` lists only `docs/talos.md` "Why it is
   like this". (3.1)
10. The `talos` job log shows `downloaded` or `cached` for
    `https://github.com/mikefarah/yq/releases/download/v4.55.1/yq_linux_amd64`
    and `installed yq`: `install-tool.sh` verifies `YQ_SHA256`.
    `tests/bash/test_install_tool.sh` installs `yq` with the right sha256
    and fails (exit 1, `sha256 mismatch`) with a wrong one. The vuln-scan
    step passes with `YQ: {ecosystem: Go, package:
    github.com/mikefarah/yq/v4}` in `ci/vuln-scan.yaml`. The CronJob's yq
    reference matches `ghcr.io/mikefarah/yq:4.55.1@sha256:[0-9a-f]{64}`.
    (3.2)
11. CI fails when `schematicID` is not the hash of `schematic`, tested with a
    one-character change. (3.4)
12. `tests/bash/test_talos_run.sh` shows the argv of every task command, and
    each one equals the `talhelper gencommand` output recorded in
    [design, Node commands](design.md#node-commands). (4.2)
13. The first `talos-drift` Job after the switch is Complete. Its log
    (read-only kubeconfig) shows per node the task 1 dry-run result:
    `DRIFT: <n> line(s)` where the dry-run differed, `matches main`
    otherwise. The Pushgateway timestamp is read in the runbook pre-flight.
    (4.3, 5.3)
14. No PR of this spec runs `apply-config` without `--dry-run`, `upgrade` or
    `upgrade-k8s`. Each PR body lists every live command it ran. (5.1)
15. `tests/bash/test_talos_lib.sh` decrypts a sealed bundle with a fake
    `sops` that fails unless `SOPS_AGE_KEY_FILE` is set, with the identity
    only in `$HOME/.config/sops/age/keys.txt`, and passes. (4.5)
16. `task talos:image-url | wc -l` prints `1`, and `URL=$(task
    talos:image-url)` holds
    `https://factory.talos.dev/image/<schematicID>/<talosVersion>/metal-arm64.raw.xz`
    and nothing else. (4.2)

## Out of scope

- The Talos 1.14.9 and 1.15 rollouts and Kubernetes 1.38: run separately,
  after the orchestrator's go. The 1.15 line of the range table belongs to
  the Talos 1.15 rollout (phase (b), on #2858), not to a task here.
- Moving the configs to the native multi-document layout of current Talos.
  That migration has its own risks (the `key1` rename among them) and gets
  its own issue, labelled `deferred`, opened by task 5.
- The generator of the disaster-recovery cluster: the
  `disaster-recovery-strategy` design names talhelper for `talos/dr/`. Task 5
  opens an issue for that spec.
- `TALOSCTL_VERSION` drift (#2879), the deprecated admission metric (#2880)
  and the automerge window for Talos and Kubernetes minors (#2881).
- Changing tuppr, the rehearsal job `talos-upgrade` or any machine config
  value.
