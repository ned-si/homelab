# Tasks: read-only-root-filesystem

One PR per task, in order, each `Spec: read-only-root-filesystem#<n>`,
merged with `scripts/pr-merge.sh`; CI is the gate. Tasks marked **live**
restart apps or change admission and merge only on weekdays 09:00-16:59
Zurich, after `scripts/maintenance-silence.sh <namespace> 30m
"read-only-root-filesystem task <n>, PR #<pr>"` (expired with `--expire
<id>` once the checks pass); task 6 (Keycloak) and task 12 (Deny) only
with the operator reachable. No task is one-way and none touches a
claim, so no ad-hoc backup (24 h rule); no node work, so no etcd
snapshot. No task writes to the cluster outside Argo CD; the inventory
runs are read-only. "No new alerts" means `ALERTS{alertstate="firing"}`
holds the same alerts 15 minutes after the sync as before the merge.
Each container task re-runs `scripts/ro-rootfs-inventory.sh` and the
local `docker run --read-only` first and puts both outputs in its PR body
([design, Inventory](design.md#inventory)), then removes the container's
`ro-rootfs` line. Defaults: [requirements.md](requirements.md#decided-defaults).
Model and effort per [agent-models.md](../../steering/agent-models.md):
none of these areas is CI-strong, so every task is on Opus.

- [ ] 1. The `ro-rootfs` check and its gap lines. Areas: `scripts/ci/`,
      `ci/`, `tests/`. Model: claude-opus-5.5 high.
      First open two issues on the board (`area/security`): "readOnlyRootFilesystem
      for the root-profile s6 images" (`type/task`, `blocked`, on #1407)
      and "sizeLimit on the existing emptyDirs of the app namespaces"
      (`type/task`).
      Files: `ro-rootfs` in `HARDENING_CHECKS`, the check and the rule's
      docstring in `scripts/ci/repo_policy.py`
      ([design, The ro-rootfs check](design.md#the-ro-rootfs-check)), the
      cases in `tests/test_repo_policy.py` (a writable container without
      a line fails, a line for a read-only container fails, an init
      container counts, a namespace outside `APP_NAMESPACES` is not
      checked), the header and 19 `ro-rootfs` lines in
      `ci/pod-hardening-gaps.txt` with the reasons of Requirement 1.3.
      Check: `ci` green; `tests/test_repo_policy.py` passes; the file has
      19 `ro-rootfs` lines. [1.1-1.4]
- [ ] 2. The inventory script and the runbook. Areas: `scripts/`,
      `tests/`, `docs/`. Model: claude-opus-5.5 high (a script that reads
      the cluster).
      Files: `scripts/ro-rootfs-inventory.sh` ([design,
      Inventory](design.md#inventory)), `tests/bash/test_ro_rootfs_inventory.sh`
      (fake `kubectl` and `talosctl`: a writable container, kubelet and
      volume mount points dropped, a whiteout shown as `deleted`, a
      read-only root and a missing upper directory exiting 1, any call
      other than `kubectl get`, `talosctl read` or `talosctl ls`
      refused), `docs/runbooks/read-only-root.md` ([design, Docs](design.md#docs))
      and its row in `docs/runbooks/README.md`.
      Check: `ci` green; the bash test passes; a real run on the
      `immich/valkey` container prints `/data/dump.rdb` and nothing from
      a mount point. [2.1, 2.2, 2.4, 5.2]
- [ ] 3. Both Valkeys (**live**: `immich`, `paperless`). Areas: `apps/`,
      `deploy/`, `ci/`. Model: claude-opus-5.5 high.
      Files: `apps/immich/resources/valkey.yaml`, `apps/paperless/valkey.yaml`
      (read-only root, `/data` 256Mi, `/tmp` 64Mi, [design, Per
      container](design.md#per-container)), their two gap lines, `task render`.
      Check: `ci` green, `preprod` boots both Valkeys; the container
      checks of [design, Verification](design.md#verification) in both
      namespaces; Immich and Paperless process an upload. [2.3, 3.1-3.5]
- [ ] 4. Mealie (**live**). Areas: `apps/`, `deploy/`, `ci/`. Model:
      claude-opus-5.5 high.
      Files: `apps/mealie/deployment.yaml` (read-only root, `/tmp`), its
      gap line, `task render`.
      Check: the container checks; a recipe import from a URL works (it
      writes the image through `/tmp`). [2.3, 3.1-3.5]
- [ ] 5. Syncthing (**live**). Areas: `apps/`, `deploy/`, `ci/`. Model:
      claude-opus-5.5 high.
      Files: `apps/syncthing/statefulset.yaml` (read-only root, `/tmp`),
      its gap line, `task render`.
      Check: the container checks; `probe_success{app="syncthing"}` is 1;
      the log shows a secure connection established to the devices that
      were connected before the restart
      ([syncthing-hub](../../../docs/runbooks/syncthing-hub.md)). [2.3, 3.1-3.5]
- [ ] 6. Keycloak (**live**, operator reachable). Areas: `platform/`,
      `deploy/`, `ci/`. Model: claude-opus-5.5 high.
      Files: `platform/keycloak/deployment.yaml` (`kc-seed` and `kc-build`
      init containers, `kc-lib` 1Gi, `kc-data` and `tmp` 64Mi,
      `start --optimized`, [design, Keycloak](design.md#keycloak)), its
      gap line, `task render`.
      Check: the container checks; a sign-in through
      `auth.lilalala.com` to two apps; the log shows no build step and no
      build-time option warning; `probe_success{app="auth"}` stays 1
      after the restart; no new alerts. [2.3, 3.1-3.5]
- [ ] 7. Paperless (**live**). Areas: `apps/`, `deploy/`, `ci/`. Model:
      claude-opus-5.5 high.
      Files: `apps/paperless/deployment.yaml` (read-only root, `/run`
      64Mi, `/tmp` 2Gi), its gap line, `task render`.
      Check: the container checks; a multi-page scan dropped into the
      consume folder is OCR'd and searchable. [2.3, 3.1-3.5]
- [ ] 8. Audiobookshelf (**live**, `books`). Areas: `apps/`, `deploy/`,
      `ci/`. Model: claude-opus-5.5 high.
      Files: `apps/books/audiobookshelf.yaml` (read-only root,
      `/app/client-react/.next/cache`, `/tmp`), its gap line, `task render`.
      Check: the container checks; a cover image loads in the web app
      and an audiobook plays. [2.3, 3.1-3.5]
- [ ] 9. Immich server and machine learning (**live**). Areas: `apps/`,
      `ci/`. Model: claude-opus-5.5 high.
      Files: `apps/immich/values.yaml` (read-only root and the scratch
      volumes of [design, Per container](design.md#per-container) for
      `server` and `machine-learning`; `immich-data` untouched), their two
      gap lines.
      Check: the container checks on both; a photo upload gets its
      thumbnail and a smart search returns it. [2.3, 3.1-3.5]
- [ ] 10. Jellyfin (**live**, `theater`). Areas: `apps/`, `deploy/`,
      `ci/`. Model: claude-opus-5.5 high.
      Files: `apps/theater/jellyfin.yaml` (read-only root and its scratch
      volumes), its gap line, `task render`.
      Check: the container checks; a film plays in the browser with a
      transcode. [2.3, 3.1-3.5]
- [ ] 11. The exceptions (**live**, in Audit). Areas: `policies/kyverno/`,
      `deploy/`. Model: claude-opus-5.5 high.
      Files: `require-ro-rootfs` in the `policyRefs` of
      `democratic-csi-controller.yaml`, `democratic-csi-node.yaml`,
      `signoz-clickhouse-operator.yaml` and `tetragon.yaml`; new
      `signoz.yaml`, `calibre-web.yaml`, `theater-root-profile.yaml` and
      their kustomization lines in `policies/kyverno/exceptions/`
      ([design, Exceptions and Deny](design.md#exceptions-and-deny)),
      `task render`.
      Check: `scripts/ci/kyverno.sh` green; with `require-ro-rootfs`
      added to `BLOCKING` locally (not committed), `scripts/ci/kyverno.sh`
      reports no finding of it; the live PolicyReports show `skip` for
      the excepted workloads. [4.1]
- [ ] 12. `require-ro-rootfs` to Deny (**live**, operator reachable).
      Areas: `infrastructure/`, `scripts/ci/`, `policies/kyverno/`,
      `deploy/`. Model: claude-opus-5.5 high.
      Precondition: `scripts/kyverno-deny-readiness.sh require-ro-rootfs`
      prints `READY` at least 7 days after task 10 merged, and the log
      store shows no `Read-only file system` line from the in-scope
      containers over those 7 days (both outputs in the PR body).
      Files: the policy in the `[Deny]` patch of
      `infrastructure/kyverno-policies/kustomization.yaml`, `BLOCKING` in
      `scripts/ci/kyverno.sh`, a pass and a fail case in
      `policies/kyverno/tests/`, `task render`.
      Check: `ci` green; READY an hour after the sync; the live policy
      shows `validationActions: [Deny]`; no `KyvernoDenied`; no new
      alerts. [4.2-4.4]
- [ ] 13. Docs and close. Areas: `docs/`, `.kiro/specs/`. Model:
      claude-opus-5.5 medium.
      Files: `docs/architecture.md` (Workload hardening and "Why it is
      like this", [design, Docs](design.md#docs)). Then close this spec
      per [README](../README.md#closing-a-change-spec): the `ro-rootfs`
      check into Requirement 7 and the Deny move into Requirement 8 of
      the `security` area spec, each criterion naming its check; the
      decisions into `docs/architecture.md`; every
      `.kiro/specs/read-only-root-filesystem` link repointed; the
      directory deleted; the closed line in the index; `Closes #1116`.
      Check: `ci` green (repo policy `spec-lifecycle`); the architecture
      text matches the render. [5.1, 5.3; all]

The last task closes the spec and #1116.
