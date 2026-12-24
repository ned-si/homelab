# Tasks: read-only-root-filesystem

One PR per task, in order, each `Spec: read-only-root-filesystem#<n>`,
merged with `scripts/pr-merge.sh`; CI is the gate. Tasks marked **live**
restart apps or change admission and merge only on weekdays 09:00-16:59
Zurich, after `scripts/maintenance-silence.sh <namespace> 30m
"read-only-root-filesystem task <n>, PR #<pr>"` (expired with `--expire
<id>` after the 15-minute checks); task 6 (Keycloak) and task 12 (Deny)
only with the operator reachable. The 24-hour log read of a container
task (Requirement 3.4, [design, Log reads](design.md#log-reads)) goes
into the PR body of the next container task, which starts only after it
finds no `Read-only file system` line; task 10's goes into task 12's.
No task is one-way and none touches a claim, so no ad-hoc backup (24 h
rule); no node work, so no etcd snapshot. No task writes to the cluster
outside Argo CD; the inventory runs are read-only. "No new alerts" means
`ALERTS{alertstate="firing"}` holds the same alerts 15 minutes after the
sync as before the merge.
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
      volume mount points dropped, a whiteout shown as `deleted`, the
      image files of a written directory shown as `image` lines from the
      lower layers, a read-only root and a missing upper directory
      exiting 1, any call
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
      init containers, `kc-seed` running `cp -R` (never `cp -a`),
      `kc-lib` 1Gi, `kc-data` and `tmp` 64Mi,
      `start --optimized`, [design, Keycloak](design.md#keycloak); each
      of the three `image:` lines preceded by `# renovate:
      datasource=docker depName=quay.io/keycloak/keycloak`, with the same
      `tag@digest`; the build options listed from `kc.sh show-config` or
      the 26.8.4 configuration reference), its gap line, `task render`.
      The local run is the four-step Docker volume run of [design,
      Inventory](design.md#inventory).
      Check: `grep -c 'image: quay.io/keycloak/keycloak:26'
      platform/keycloak/deployment.yaml` prints 3, each line after the
      comment, and `node scripts/renovate-dryrun.js` passes; the
      container checks; a sign-in through
      `auth.lilalala.com` to two apps; the log shows no build step and no
      build-time option warning; `probe_success{app="auth"}` stays 1
      after the restart; no new alerts. [2.3, 3.1-3.5]
- [ ] 7. Paperless (**live**). Areas: `apps/`, `deploy/`, `ci/`. Model:
      claude-opus-5.5 high.
      Files: `apps/paperless/deployment.yaml` (read-only root, `/run`
      64Mi, `/tmp` 2Gi, env
      `S6_YES_I_WANT_A_WORLD_WRITABLE_RUN_BECAUSE_KUBERNETES=1`, [design,
      Per container](design.md#per-container)), its gap line, `task render`.
      Check: the container checks; the container log has the s6 warning
      that `/run` belongs to uid 0 instead of 1000, is world-writable and
      that it was instructed to accept it, and no `fatal`; a multi-page
      scan dropped into the consume folder is OCR'd and searchable.
      [2.3, 3.1-3.5]
- [ ] 8. Audiobookshelf (**live**, `books`). Areas: `apps/`, `deploy/`,
      `ci/`. Model: claude-opus-5.5 high.
      Files: `apps/books/audiobookshelf.yaml` (read-only root,
      `/app/client-react/.next/cache`, `/tmp`), its gap line, `task render`.
      Check: the container checks; a cover image loads in the web app
      and an audiobook plays. [2.3, 3.1-3.5]
- [ ] 9. Immich server and machine learning (**live**). Areas: `apps/`,
      `ci/`. Model: claude-opus-5.5 high.
      Files: `apps/immich/values.yaml` (read-only root; `server`: `/tmp`,
      `/cache`, `/config`, `/data`; `machine-learning`: `/tmp`; [design,
      Per container](design.md#per-container); `immich-data` untouched),
      their two gap lines.
      Check: the container checks on both; a photo upload gets its
      thumbnail and a smart search returns it. [2.3, 3.1-3.5]
- [ ] 10. Jellyfin (**live**, `theater`). Areas: `apps/`, `deploy/`,
      `ci/`. Model: claude-opus-5.5 high.
      Files: `apps/theater/jellyfin.yaml` (read-only root; `/tmp`,
      `/var/tmp`, `/var/cache/fontconfig`, `/root/.aspnet`,
      `/jellyfin/Dictionaries`), its gap line, `task render`.
      Check: the container checks; a film plays in the browser with a
      transcode. [2.3, 3.1-3.5]
- [ ] 11. The exceptions (**live**, in Audit). Areas: `policies/kyverno/`,
      `deploy/`. Model: claude-opus-5.5 high.
      Files: new `democratic-csi-ro-rootfs.yaml`, `signoz-ro-rootfs.yaml`,
      `tetragon-ro-rootfs.yaml`, `calibre-web-ro-rootfs.yaml`,
      `theater-ro-rootfs.yaml` and their kustomization lines in
      `policies/kyverno/exceptions/` ([design, Exceptions and
      Deny](design.md#exceptions-and-deny)); the existing probes
      exceptions unchanged; `require-ro-rootfs` and the new files in
      `policies/kyverno/tests/exceptions/` with cases: a Pod
      `iscsi-democratic-csi-controller-<hash>-<id>`, a Pod
      `radarr-<hash>-<id>` labelled `radarr` and a Pod in `signoz`
      without a read-only root give `skip`; a writable Pod
      `radarr-postgresql-1` and a writable `theater` Pod labelled
      `jellyfin` give `fail`; `task render`.
      Check: `scripts/ci/kyverno.sh` green; run as CI does, with
      `KYVERNO_EXTRA` set to the `render_apps.py` output (the
      `render-policy` directory `scripts/ci/repo-policy.sh` writes under
      `RUNNER_TEMP`) and `require-ro-rootfs` added to `BLOCKING` locally
      (not committed), it reports no finding of it; after the sync the
      live PolicyReports show `skip` for the excepted workloads and
      `scripts/kyverno-deny-readiness.sh require-ro-rootfs` prints
      `K1 ok`. [4.1]
- [ ] 12. `require-ro-rootfs` to Deny (**live**, operator reachable).
      Areas: `infrastructure/`, `scripts/ci/`, `policies/kyverno/`,
      `deploy/`. Model: claude-opus-5.5 high.
      Precondition: `scripts/kyverno-deny-readiness.sh require-ro-rootfs`
      prints `READY` at least 7 days after task 10 merged; for each of
      the ten containers, the 7-day [log read](design.md#log-reads)
      finds no `Read-only file system` line: `kubectl logs
      --since=168h` only when the Pod is older than 7 days, its
      per-Pod restart counter rose by 0 and the first `--timestamps`
      line is within an hour of the window's start, else the cluster
      log store (SigNoz today, or the store #801 keeps) for that
      namespace and container. The PR body carries every output and
      the source of each read, task 10's
      24-hour read, and a line per run-time Pod creator (trivy-operator,
      tuppr, CloudNativePG) confirming at its pinned version that it sets
      a read-only root ([design, Exceptions and
      Deny](design.md#exceptions-and-deny)).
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

## To settle at implementation

Open points from the spec review (2026-12-23, iteration 3: three major,
two minor findings, no blocker; the re-wrap minor is done). The majors
change the log reads that gate every container task, so task 2 (runbook) settles them in the
design's Log reads section before task 3, the first container switch,
starts; tasks 3 to 10 and 12 then follow that section.

- Case-insensitive match (major; tasks 2-10, 12). `Read-only file
  system` is the libc text (C, Python, Java, .NET). Go prints `read-only
  file system` in lowercase and Node.js prints `EROFS: read-only file
  system, ...`, so `syncthing`, `audiobookshelf` and `immich-server`
  would read 0 while failing. Every read uses one pattern, named once in
  Log reads with that reason: `kubectl -n <ns> logs <pod> -c <container>
  --since-time=<start> | grep -Eci 'read-only file system|EROFS'`. The
  same pattern goes into the log-store read, the Decided defaults row
  and the runbook.
- The 24-hour read covers the container's start (major; Requirement
  3.4, tasks 3-10). `--since=<w>` opens after the Pod's start, where a
  missed path shows first. The window becomes the switched Pod's
  lifetime: the Pod is the one the sync created (`.status.startTime`
  after the merge); the restart `increase(...[24h])` is 0; the first line
  of `kubectl logs --timestamps --since-time=<startTime>` is within 2
  minutes of the container's `state.running.startedAt` (no rotation
  cut); the read is `--since-time=<startTime>` with the pattern above,
  otherwise the log store from `<startTime>`. The 15-minute checks add
  the same `grep` printing 0. The 7-day rule stays, with the new
  pattern.
- A runnable log-store fallback (major; Requirements 3.4 and 4.2, tasks
  3-10, 12). The SigNoz UI sits behind Keycloak with TOTP and `body`
  misses errors carried in JSON fields. The fallback is the ClickHouse
  read the repo already uses (`docs/runbooks/alerts/SigNozVolumeNearlyFull.md`),
  admin kubeconfig, after `DESCRIBE signoz_logs.logs_v2` confirms the
  column names: `kubectl -n signoz exec chi-signoz-clickhouse-cluster-0-0-0
  -c clickhouse -- clickhouse-client --format=TSV -q "SELECT count() FROM
  signoz_logs.logs_v2 WHERE timestamp >=
  toUnixTimestamp64Nano(toDateTime64('<start UTC>', 9)) AND
  resources_string['k8s.namespace.name'] = '<ns>' AND
  resources_string['k8s.container.name'] = '<container>' AND
  (match(body, '(?i)read-only file system|EROFS') OR arrayExists(v ->
  match(v, '(?i)read-only file system|EROFS'),
  mapValues(attributes_string)))"`, expected `0`. SigNoz keeps logs 15
  days. If Vector no longer ships logs to SigNoz when the task runs
  (#2956), the task names another log store before relying on a
  fallback.
- Init containers' `securityContext` (minor; task 6). `kc-seed` and
  `kc-build` carry the `keycloak` container's block plus the root flag:
  `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]`,
  `readOnlyRootFilesystem: true`; the pod-level `runAsUser: 1000`,
  `runAsGroup: 0` and `seccompProfile` apply unchanged.
