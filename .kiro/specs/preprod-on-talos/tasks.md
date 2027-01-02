# Tasks: preprod-on-talos

One pull request per task, in order, except task 4 (a CI run). Each pull
request carries `Spec: preprod-on-talos#<n>`, is merged with
`scripts/pr-merge.sh` on a green `ci`, and ticks the tasks merged before
it with their pull request numbers (task 4 with its run ID). CI is the
gate. No task writes to the live cluster, and none merges or rebases
#2647. Model and effort per
[agent-models.md](../../steering/agent-models.md): `.github/`,
`scripts/ci/` and `ci/` are always Opus; every review claude-opus-5.5
high; merges claude-haiku-5.5 low (`onModelNotOffered: inherit`).

No task changes the `talos` or `talos-upgrade` jobs,
`scripts/ci/talos-upgrade-rehearsal.sh`, `ci/talos-rehearsal/`,
`TALOSCTL_VERSION` or `scripts/lib/talos.sh`, so the Talos rollout on
#2858 keeps its job ([design](design.md#the-talos-rollout-on-2858)). Each
pull request checks it:
`git diff origin/main...HEAD -- scripts/ci/talos-upgrade-rehearsal.sh ci/talos-rehearsal/ scripts/lib/talos.sh`
is empty, and `yq '.jobs.talos, .jobs."talos-upgrade"' .github/workflows/ci.yaml`
is the same on `origin/main` and the branch.

- [ ] 1. The Talos stage beside kind, on trial. Areas: `.github/`,
      `scripts/ci/`, `ci/`, `tests/`, `docs/`, `.kiro/specs/`. Model:
      claude-opus-5.5 high.
      Files: `.github/workflows/ci.yaml` (the kind job renamed
      `preprod-kind` with its steps unchanged; the new `preprod` job; the
      pins `PREPROD_TALOS_IMAGE` and `<TOOL>_ARM64_SHA256` for talosctl,
      kubectl, helm and yq; the `preprod_kubernetes` dispatch input; `ci`'s
      needs, loop, scope mapping and trial warning; the header comment),
      `.github/actionlint.yaml` (`ubuntu-26.04-arm`),
      `scripts/ci/talos-preprod.sh` (new, with `READS`),
      `ci/talos-preprod/registry-mirrors.yaml` (new),
      `scripts/ci/install-tool.sh` (arm64 for the four tools),
      `scripts/ci/ci_scope.py` (`talos/**` and `infrastructure/cilium/**`
      also `preprod`), `scripts/ci/repo_policy.py`
      (`talosctl-version-match` checks `PREPROD_TALOS_IMAGE`),
      `tests/bash/test_talos_preprod.sh` (new),
      `tests/bash/test_install_tool.sh`, `tests/test_ci_workflow.py`,
      `tests/test_ci_scope.py`, `tests/test_repo_policy.py`,
      `docs/talos.md` (Upgrades: `PREPROD_TALOS_IMAGE` and the arm64
      sha256 move with `TALOSCTL_VERSION`, by hand, no `# renovate:`
      comment), `.kiro/specs/gitops-delivery/requirements.md`
      (Requirement 2, criterion 2: `preprod-kind` in the list of jobs `ci`
      needs, and the trial clause "or is `preprod` ending `failure` or
      `cancelled` during the preprod-on-talos trial", which only warns).
      Pins: the index digest of `ghcr.io/siderolabs/talos:v1.15.0`; each
      arm64 sha256 from the upstream release's checksum file, checked
      against a download.
      Also: a comment on #741 ([design, Other users of kind](design.md#other-users-of-kind)).
      Talos rollout: does not touch `talos-upgrade`; the job's amd64
      installs through `install-tool.sh` are unchanged and tested; the
      `talos` plan does not rehearse this pull request. Compatible at any
      time.
      Check: `python3 -m pytest tests/test_ci_workflow.py tests/test_ci_scope.py tests/test_repo_policy.py -q`,
      `bash tests/bash/test_talos_preprod.sh`,
      `bash tests/bash/test_install_tool.sh`, `scripts/ci/shellcheck-all.sh`,
      `scripts/ci/check-pins.sh`, `scripts/ci/repo-policy.sh`; on the
      pull request's run: acceptance 1, `preprod-kind` green, `ci` green.
      When `preprod` has not started 15 minutes after `preprod-kind`,
      take the next runner of [risk 2](design.md#risks-and-fallbacks) in
      this pull request before it merges.
      The first run settles the
      [risks](design.md#risks-and-fallbacks) 1 to 4 and the
      [open points](design.md#to-settle-at-implementation); this pull
      request records each outcome in `design.md`.
      [1, 2, 3, 4.1-4.3, 5, 7; acceptance 1, 2, 4, 7]
- [ ] 2. The workload list renamed. Areas: `ci/`, `scripts/ci/`, `docs/`,
      `.kiro/`. Model: claude-opus-5.5 high.
      `git mv ci/kind-workloads.txt ci/preprod-workloads.txt`, its header
      naming both stages; `WORKLOADS` in `scripts/ci/kind-preprod.sh` and
      `scripts/ci/talos-preprod.sh`, and `READS`; every tracked mention:
      `docs/testing.md`, `docs/homelab-dashboard.md`, `docs/jamulus.md`,
      `docs/observability.md`, `.kiro/steering/structure.md`, the
      gitops-delivery design table, and the path in the active specs that
      name it (observability-stack-choice, public-pastebin, public-website,
      read-only-root-filesystem, solar-surplus-charging), a path change
      only.
      Talos rollout: `ci/` is read by the two pre-production stages only.
      Check: `git grep -n kind-workloads` prints nothing; both stages green
      on the pull request's run; `python3 -m pytest tests/test_ci_scope.py -q`.
      [8.3]
- [ ] 3. `docs/testing.md`, the tech radar and the steering. Areas:
      `docs/`, `techradar/`, `apps/website/techradar/` (generated),
      `.kiro/steering/`. Model: claude-opus-5.5 medium.
      `docs/testing.md`: layer 3's row and section describe both stages
      during the trial (the Talos stage's cluster, versions, arm64 runner,
      the `preprod_kubernetes` input, the trial rule and where the verdict
      goes), and "Why it is like this" gets the decision with the rejected
      candidates, and the one exception to digest pinning (the Kubernetes
      component images by Talos's tags, Requirement 5.5). The kind stage's
      duration: "about two minutes" becomes the median measured from the
      jobs API on the day. `techradar/entries.yaml`: "Talos in Docker" (tools,
      `trial`, `moved: new`, link `docs/testing.md`), kind to `hold`
      (`moved: down`), `updated:`; `task techradar:render`.
      `.kiro/steering/tech.md`: Checks item 3 names both stages. A comment
      on #2196 ([design, Other users of kind](design.md#other-users-of-kind)).
      Talos rollout: documentation only. Another run's docs pass may edit
      the same files; `scripts/pr-merge.sh` rebases on a conflict.
      Check: `scripts/ci/techradar-check.sh`, `scripts/ci/repo-policy.sh`,
      `python3 -m pytest tests/test_repo_policy.py -q`.
      [5.5, 8.1, 8.2]
- [ ] 4. The v1.38 rehearsal. A CI run, no pull request. Model:
      claude-opus-5.5 high throughout: the step pushes a branch and starts
      a dispatch, which is not a merge.
      The steps of [design, The v1.38 rehearsal](design.md#the-v138-rehearsal):
      a scratch branch at `main` (never a dispatch on `main` itself),
      `gh workflow run ci.yaml --ref ci/k8s-1.38-rehearsal -f
      preprod_kubernetes=v1.38.0`, a bounded wait, the `preprod` job read,
      the branch deleted.
      Record on this task: the run ID, green or red, the `versions` line,
      the version check's line and the dry-run and boot summaries; when
      red, each failing check with its cause and one issue per fix (a
      kubectl skew error opens [risk 8](design.md#risks-and-fallbacks)'s
      issue).
      Talos rollout: a separate run with its own concurrency group; start
      it when no `ci` run of #2858 is in progress. #2647 stays as it is;
      nothing touches the live cluster.
      [3, 6.2; acceptance 3, 8]
- [ ] 5. The Talos stage gates `ci`. Areas: `.github/`, `tests/`,
      `docs/`. Model: claude-opus-5.5 high.
      Precondition: the verdict of [design, The verdict](design.md#the-verdict)
      passes, computed from the API on the day; task 4 is recorded.
      Files: `.github/workflows/ci.yaml` (no `continue-on-error` on
      `preprod`, no trial warning, the comments), `tests/test_ci_workflow.py`,
      `docs/testing.md` (both stages gate until task 6),
      `.kiro/specs/gitops-delivery/requirements.md` (the trial clause
      removed).
      Body: the verdict (each counted run's ID, date, event and class,
      every excluded red run with its re-run ID and its issue), the median
      duration, the largest extra wait over `preprod-kind`, and the
      reported median from the run's start to the job's end.
      Talos rollout: on #2858's next run the Talos stage gates; it runs
      `PREPROD_TALOS_IMAGE`, not #2858's `talosVersion`, so it passes there
      exactly when it passes on `main`.
      Check: `python3 -m pytest tests/test_ci_workflow.py -q`; after the
      merge, the push run on `main` has `preprod` and `preprod-kind` green.
      [4.4, 6.1, 6.3; acceptance 5]
- [ ] 6. Kind removed. Areas: `.github/`, `scripts/ci/`, `tests/`,
      `docs/`, `techradar/`, `.kiro/`. Model: claude-opus-5.5 high.
      Precondition: task 5's push run on `main` is green.
      Everything in [design, Removing kind](design.md#removing-kind),
      including the radar (Talos in Docker to `adopt`), the steering, the
      `docs/testing.md` anchor, `preprod-kind` out of the job list in
      `.kiro/specs/gitops-delivery/requirements.md`, and the
      `kind-preprod.sh` mentions in
      `.kiro/specs/gitops-delivery/requirements.md`,
      `.kiro/specs/gitops-delivery/design.md` and
      `.kiro/specs/observability-stack-choice/tasks.md`. When another job on `main` installs
      kind, keep the tool and its two pins for it and open an issue to
      move that job ([design, Other users of kind](design.md#other-users-of-kind)).
      Talos rollout: the `talos` and `talos-upgrade` blocks are not in the
      diff.
      Check: acceptance 6 and 7, `python3 -m pytest tests/ -q`,
      `bash tests/bash/test_install_tool.sh`, `scripts/ci/techradar-check.sh`,
      `scripts/ci/repo-policy.sh`; `ci` green on the pull request and on
      `main` after the merge.
      [4.4, 6.3, 8; acceptance 6, 7]
- [ ] 7. Close the spec. Areas: `.kiro/specs/`, `docs/`. Model:
      claude-opus-5.5 medium.
      Fold what holds into gitops-delivery (Requirement 2, criterion 4:
      the Talos stage, each check named, and its design table row) and
      platform-talos (the `PREPROD_TALOS_IMAGE` rule next to the
      rehearsal's criterion); check that `docs/testing.md` "Why it is like
      this" carries the decision with its rejected options; repoint every
      `.kiro/specs/preprod-on-talos` link; delete the directory and give it
      a closed line in the index
      ([README](../README.md#closing-a-change-spec)). `Closes #3159`.
      Talos rollout: specs and docs only.
      Check: `python3 -m pytest tests/test_repo_policy.py -q`,
      `scripts/ci/repo-policy.sh`.
