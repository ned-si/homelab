# Tasks: talos-generator-replacement

The rules for every task:

- One PR per task, in order. Each title is a Conventional Commit under 70
  characters; each body carries `Spec: talos-generator-replacement#<n>`.
- Merge with `scripts/pr-merge.sh <n>`, with the environment of the run
  conventions. Commits are signed; never `--no-verify`. CI is the gate.
- No task applies a config to a node or upgrades one. The live calls
  allowed are read-only: `talosctl apply-config --dry-run`, `talosctl
  version`, and `kubectl get` and `logs` with the read-only kubeconfig. A
  check it is refused moves to the rollout runbook's pre-flight.
  Every PR body lists each live command it ran, where, and the result.
- Rendered files, bundles and dry-run outputs stay in a temp dir and are
  deleted at the end. The PR body never holds a config value, a diff of a
  config or a hash of one; it gives `identical`, `same` and line counts.

Tasks 1 to 3 merge before the Talos 1.15 rollout (from 2026-12-28;
[design, Sequencing](design.md#sequencing-with-2026-12-24)). No task
touches a node, so each merges on green `ci` at any hour, but none while
node work runs.
No task adds the Talos 1.15 entry of the range table. Phase (b) adds it on
#2858 after the go, so that auto-merged PR stays red until then ([design,
Versions](design.md#versions)).
Tasks 4 and 5 follow under the same rule.

Model and effort follow [agent-models.md](../../steering/agent-models.md).
Each PR body names the model and effort that wrote it.

- [x] 1. The talosctl generator beside talhelper, with the proof (#3067).
      **Areas:** `talos/`, `scripts/`, `scripts/ci/`, `.github/`, `ci/`,
      `tests/`. **Model:** claude-opus-5.5, high (run brief, 2026-12-25).

      **Files:**
      - `talos/base/controlplane.yaml` and `talos/base/worker.yaml`,
        derived once from talhelper 3.1.17 for v1.14.9 ([design, The
        base](design.md#the-base)).
      - `talos/nodes/homelab-cp-1.yaml`, `homelab-cp-2.yaml`,
        `homelab-cp-3.yaml` and `homelab-w-1.yaml` ([design, Node
        patches](design.md#node-patches)).
      - `schematicID:` in `talos/talconfig.yaml`, and no other change
        there.
      - `scripts/lib/talos.sh` and `scripts/talos-render.sh` (the
        generator of [design, The generator](design.md#the-generator)
        under its temporary name), with `TALOS_DIR` support,
        `talos_decrypt` sourcing `scripts/lib/sops-age.sh`, and the range
        table `TALOS_K8S_RANGES="1.14:1.33-1.37"` with no 1.15 entry
        ([design, Versions](design.md#versions)).
      - `yq` in `scripts/ci/install-tool.sh`, `YQ_VERSION` and
        `YQ_SHA256` in `.github/workflows/ci.yaml`, with the `talos` job
        installing `talhelper talosctl yq` and its cache key, and `YQ` in
        `ci/vuln-scan.yaml` ([design, CI job](design.md#ci-job-talos)).
        `YQ_SHA256` is field `N + 1` of the `yq_linux_amd64` line of the
        release's `checksums`, `N` being the line of `SHA-256` in
        `checksums_hashes_order`, read only after `cosign verify-blob`
        of `checksums.bundle` passes.
      - The equivalence step in `scripts/ci/talos-validate.sh`.
      - `tests/bash/test_talos_lib.sh`, and the `yq` case in
        `tests/bash/test_install_tool.sh`.

      No code comment links this spec; comments link `docs/talos.md`.

      **Check:**
      - `ci` is green, and the `talos` log shows the equivalence step `ok`
        for all eight files (four nodes, isolation off and on).
      - The `talos` log shows `downloaded` or `cached` for
        `https://github.com/mikefarah/yq/releases/download/v4.55.1/yq_linux_amd64`
        and `installed yq`. The `tests` job runs the `yq` cases of
        `test_install_tool.sh` and the `talos_decrypt` cases of
        `test_talos_lib.sh`. The vuln-scan step passes with the `YQ`
        entry. `scripts/ci/check-pins.sh` passes as for any workflow
        change.
      - The PR body gives the certificate identity `cosign verify-blob`
        printed for yq's `checksums.bundle`.
      - The PR body gives [design, The proof](design.md#the-proof-task-1)
        steps 1 to 3: `identical` for four nodes under three talosctl
        binaries; for `talosconfig`, `identical` context, endpoints and
        CA, and `nodes` lengths `4` and `0`; for each node and each of the
        two renders, `same` with line counts (these are the baseline) and
        `installer-only: yes|no`; and the server tag from `talosctl
        version`.
      - `git diff origin/main -- talos/talsecret.sops.yaml
        talos/talenv.sops.yaml` is empty.

      If a comparison differs, stop and report (requirement 1.6).

      [1.1-1.6, 2.4, 3.2, 3.3, 4.5, 5.1, 5.2; acceptance 1-5, 8, 10, 14, 15]

- [x] 2. The node commands without `talhelper gencommand` (#3072).
      **Areas:** `scripts/`, `Taskfile.yml`, `tests/`, `docs/`.
      **Model:** claude-opus-5.5, high (the script acts on the nodes).

      **Files:**
      - `scripts/talos-run.sh` ([design, Node
        commands](design.md#node-commands)).
      - In `Taskfile.yml`: `talos:apply`, `talos:upgrade` and
        `talos:upgrade-k8s` call it after `talos:genconfig`; `talos:run`
        goes; `talos:image-url` is new, with `silent: true`, no
        `talos:genconfig` and no node argument.
      - `tests/bash/test_talos_run.sh`, holding the recorded
        `talhelper gencommand` strings of the design as expected argv.
      - The `talos:image-url` row in `docs/talos.md` "Commands". The
        `upgrade-k8s` worker refusal is unchanged from talhelper and needs
        no new line.

      **Check:**
      - `ci` is green and the test covers every case listed in [design,
        Testing](design.md#testing).
      - `task talos:image-url` prints exactly one line,
        `https://factory.talos.dev/image/21cb209fd2bf7aa421d4f2ae391ca60c97b25694cda234c067f992a2709f0646/v1.14.9/metal-arm64.raw.xz`,
        and `task talos:image-url | wc -l` prints `1`. It equals
        `cd talos && talhelper genurl image --offline-mode -n homelab-w-1`.
      - `task --dry talos:apply -- homelab-w-1` lists `talos:genconfig`
        and `scripts/talos-run.sh apply homelab-w-1`.
      - Nothing runs against a node.

      [4.2; acceptance 12, 14, 16]

- [x] 3. The switch: the generator, the CI job and the CronJob together (#3074).
      **Areas:** `scripts/`, `scripts/ci/`, `.github/`, `ci/`, `platform/`,
      `deploy/`, `talos/`, `Taskfile.yml`, `docs/`, `README.md`,
      `.kiro/steering/`, `.sops.yaml`, `tests/`. **Model:**
      claude-opus-5.5, high (run brief, 2026-12-25).

      **Files:**
      - `git mv scripts/talos-render.sh scripts/talos-genconfig.sh` over
        the talhelper script.
      - `talos/talconfig.yaml` in the shape of [design, talconfig.yaml
        after the switch](design.md#talconfigyaml-after-the-switch), with
        the schematic moved to `.schematic`.
      - In `scripts/ci/talos-validate.sh`, every task 3 change of [design,
        CI job](design.md#ci-job-talos), including the negative cases.
      - In `.github/workflows/ci.yaml`, drop `TALHELPER_*` and talhelper
        from the `talos` job's install, cache key and step name. Drop
        talhelper from `scripts/ci/install-tool.sh` and `TALHELPER` from
        `ci/vuln-scan.yaml`. Update the vuln-scan tests or fixtures if
        they name it.
      - The yq image volume in `platform/talos-drift/cronjob.yaml` and the
        header comments of `cronjob.yaml` and `check.sh` ([design, The
        drift CronJob](design.md#the-drift-cronjob)), then `task render`.
      - `talhelper` out of the `task tools` list.
      - The Renovate description in `.github/renovate.json5`, the
        `.sops.yaml` comment, and the comments in
        `talos/patches/talosctl/*.yaml`.
      - The docs of [design, Docs](design.md#docs) for task 3, with the
        "Why it is like this" bullets of the design in `docs/talos.md`,
        the range table and no-default-node lines, and step 3 of
        `docs/runbooks/node-replacement.md` as `URL=$(task
        talos:image-url)`.
      - `TALOS_K8S_RANGES` keeps its one `1.14` entry. This PR adds no
        `1.15` entry ([design, Versions](design.md#versions)).

      **Check before merging:**
      - With the sealed files and one talosctl, origin/main's
        `scripts/talos-render.sh` and the branch's
        `scripts/talos-genconfig.sh` render `identical` for four nodes.
        With a throwaway bundle, they do so with isolation off and on.
      - The yq image index lists `linux/arm64`, the Dockerfile at the tag
        installs `/usr/bin/yq`, and the reference is pinned by the index
        digest.
      - `git diff origin/main -- deploy/platform/talos-drift/` changes only
        the volumes, the mounts, `PATH` (yq last) and comments.
      - `ci` is green, with the cases of acceptance 6, 7 and 11 and the
        range-table check in the `talos` log.
      - `git grep -n talhelper -- scripts .github Taskfile.yml platform ci
        talos` is empty.
      - Phase (b) rehearsal, local, not committed. Copy `scripts/` and
        `talos/` of the branch into a temp dir. In the copy, set
        `talosVersion: v1.15.0` and the 1.15 entry of [design,
        Versions](design.md#versions). With a throwaway bundle, the copy
        renders four files, and they pass `talosctl validate --mode metal`
        with talosctl v1.15.0 and with the `TALOSCTL_VERSION` binary.
        Against the copy's v1.14.9 render, the diff has only the installer
        pair per file. The PR body records `ok` or the failing step. A
        failure is reported to the orchestrator before the merge, because
        it predicts a red #2858 after the phase (b) commit.
      - `gh pr view 2858 --repo ned-si/homelab --json state,autoMergeRequest`
        before the merge: `OPEN`, and the PR body records whether
        auto-merge is on. Nothing changes on #2858.

      **Check after merging, read-only:**
      - `kubectl -n system-upgrade get cronjob talos-drift -o
        jsonpath='{.spec.jobTemplate.spec.template.spec.volumes[*].name}'`
        lists `yq` and not `talhelper`.
      - The live CronJob's `volumes`, the `check` container's
        `volumeMounts` and `PATH` equal main's render (`kubectl -n
        system-upgrade get cronjob talos-drift -o yaml`, read-only), so
        Argo CD synced it. The Application's status is forbidden to the
        read-only ServiceAccount (`applications.argoproj.io`); the runbook
        pre-flight reads it with the admin kubeconfig.
      - #2858 is open and unmerged. If it is rebased before phase (b), its
        `talos` job fails with `no Kubernetes range for Talos 1.15`. `git
        show origin/main:platform/tuppr/upgrades/talos-upgrade.yaml`
        targets `v1.14.9` and no PR of this spec changed `platform/tuppr/`;
        the live `TalosUpgrade/cluster` (target and suspend annotation) is
        forbidden to the read-only ServiceAccount at cluster scope and is
        read in the runbook pre-flight.
      - The first scheduled run after the merge (05:40Z) meets acceptance
        13; if none has run when the build ends, the runbook pre-flight
        reads the latest Job and its log.

      [1.4, 1.5, 2.1-2.4, 3.1-3.4, 4.1-4.4, 5.1-5.3; acceptance 4-11, 13, 14, 16]

- [x] 4. One `patches/` directory (#3077). Do it after the 2026-12-24 windows.
      **Areas:** `talos/`, `scripts/`, `scripts/ci/`, `docs/`,
      `.kiro/specs/`. **Model:** claude-opus-5.5, high.

      **Files:**
      - `git mv` `talos/patches/talosctl/kmsg-log.yaml`,
        `security-profile.yaml`, `tailnet-hosts.yaml` and
        `controlplane/talos-api-access.yaml` into `talos/patches/`.
      - In `talos/talconfig.yaml`, append the first three, in that order,
        to `patches`, and `talos-api-access.yaml` to
        `controlPlane.patches`.
      - The generator drops the `talosctl/` globs and applies
        `WORKLOAD_ISOLATION` to the listed patch that holds
        `SecurityProfileConfig`.
      - `PATCHES_ALL` and `PATCHES_CP` paths in
        `scripts/ci/talos-upgrade-rehearsal.sh`.
      - The moved files' comments, and the `clusterPodNets` comment of
        `talos/patches/firewall-metrics.yaml`.
      - `docs/talos.md` Layout and "Why it is like this" (the
        `patches/talosctl/` bullet goes), and the `talos/patches/` row of
        the `platform-talos` design.

      **Check:**
      - With one throwaway bundle and one talosctl, origin/main and the
        branch render `identical` for four nodes, isolation off and on.
        With the sealed files too.
      - `ci` is green. The `talos-upgrade` rehearsal runs, because
        `talos/patches/` changed, and passes.
      - The next `talos-drift` run keeps each node's `talos_config_drift`
        value.

      [1.1, 4.1]

- [ ] 5. Docs, radar, follow-up issues, then close the spec.
      **Areas:** `docs/`, `techradar/`, `apps/website/techradar/`,
      `deploy/`, `README.md`, `.kiro/specs/`. **Model:** claude-opus-5.5,
      medium.

      **Files:**
      - In `techradar/entries.yaml`, `talhelper` moves to `ring: hold`
        with the reason "Archived upstream in 2026-08 and refused Talos
        1.15; the machine configs are a fixed base patched with talosctl",
        plus its French text. Then the radar page and `task render`.
      - The remaining docs that name talhelper, outside "Why it is like
        this", and the comments that point at removed `talconfig.yaml`
        keys: `infrastructure/cilium/l2-announcement-policy.yaml`,
        `infrastructure/cilium/values.yaml`,
        `platform/kube-prometheus-stack/values.yaml` and
        `ci/talos-rehearsal/no-flannel.yaml`.
        `bootstrap/tailscale/policy.hujson` is not edited:
        `.github/workflows/tailscale-policy.yaml` pushes the tailnet policy
        on every change to that file, a live change; it gets an issue
        (below).

      **Open these issues** (labels, then the board in Backlog), linked
      from the closing PR:
      - "Move the Talos machine configs to the native multi-document
        layout", `type/spec`, `area/platform`, `deferred` until Talos
        deprecates a field the base uses. The body has the layout table
        of [design, What the nodes run](design.md#what-the-nodes-run) and
        the `key1` finding.
      - "disaster-recovery-strategy: choose the Talos config generator for
        the DR cluster", `type/task`, `area/platform`, referencing #918.
        That spec's design names a talhelper config for `talos/dr/`.
      - The comment in `bootstrap/tailscale/policy.hujson` that points at
        a removed `talconfig.yaml` key, `type/task`, `area/platform`: a
        change to that file is pushed live by
        `.github/workflows/tailscale-policy.yaml`.

      **Then close** per [README](../README.md#closing-a-change-spec):
      - Fold Requirements 1 to 4, as they hold on main, into
        `platform-talos` Requirements 1 and 3. Each criterion names its
        check (`talos-validate.sh` invariants, `test_talos_lib.sh`,
        `test_talos_run.sh`, the CronJob).
      - Add its glossary entry "Render" and its design rows for
        `talos/base/` and `talos/nodes/`.
      - Turn its decision row "talhelper rather than the OpenTofu Talos
        provider" into "a fixed base patched by talosctl", linked to
        `docs/talos.md#why-it-is-like-this`.
      - Check that the four "Why it is like this" bullets of the design are
        in `docs/talos.md`, next to the OpenTofu provider rejection.
      - Repoint every `.kiro/specs/talos-generator-replacement` link,
        delete the directory and add the closed line in the index. The PR
        says `Closes #2878`.

      **Check:**
      - `ci` is green (repo-policy `spec-lifecycle`, links).
      - Acceptance 9, second part, holds.
      - The radar page shows talhelper on hold.
      - Both issues are on the board.

      [3.1; acceptance 9; all]

The last task closes the spec and #2878.
