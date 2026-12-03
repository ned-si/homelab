# Tasks: paperless-personal-spaces

One PR per task, in order, each `Spec: paperless-personal-spaces#<n>`,
merged with `scripts/pr-merge.sh`; CI is the gate. Tasks 1 and 2 are
**live**. Task 1 restarts Paperless and task 2 changes Keycloak, so they
merge only on weekdays, 08:00-21:00Z. Task 2 merges only after task 1's
live check has passed: the owner-aware sharing goes in before the gate
opens ([design, Rollout](design.md#rollout-and-rollback)). Live checks are
read-only except the live check of task 1, which creates and deletes its
own throwaway accounts. No e-mail is sent to anyone. Defaults:
[requirements.md](requirements.md#decided-defaults).

- [x] 1. Private spaces, gate still closed (**live**, restarts Paperless, #2108):
      in `apps/paperless/config/paperless.json`, the group `members`
      (`"everyone": true`, the 21 permissions) and `share`
      `"enabled": false`. In `apply.py`: `MEMBERS_ALLOWED`, the
      `everyone` lint and member-list rule, `members` in the member pass,
      the owner-aware document and correspondent passes, and the ownerless
      count. The `tests/test_paperless_apply.py` cases of
      [design, Testing](design.md#testing).
      `PAPERLESS_SOCIAL_ACCOUNT_DEFAULT_GROUPS=members` in
      `deployment.yaml`, the `apply.yaml` header comment,
      `scripts/paperless-isolation-check.py` with its test, the
      `docs/paperless.md` changes of
      [design, Changes by file](design.md#changes-by-file), the entry
      "Paperless: a private space for everyone" in `docs/decisions.md`
      ([design, The decision entry](design.md#the-decision-entry)), and
      `task render`.
      Check: `ci` green. After the sync, the
      `paperless-apply` log has `created groups members`,
      `updated workflows share` and `group members: 1 account(s)`, and a
      second run (`kubectl -n paperless create job
      --from=cronjob/paperless-apply-nightly paperless-apply-now`)
      logs `ownerless: 0 document(s), 0 correspondent(s)` and reports no
      change except the `Retain until` pass. Then the live check of
      [design, The live check](design.md#the-live-check), outside 04:40
      UTC, with the command given there: all 17 cases pass and the
      script exits 0. The PR records the
      case table (statuses and counts only). The next `paperless-canary`
      run logs `PASS`. [2.1-2.5, 3.1-3.3, 4.1-4.5, 5.1-5.3, 6.1, 6.2,
      7.1, 7.2, 8.1, 8.2, 8.3]
- [x] 2. Open the gate (**live**, Keycloak, #2111): `paperless=admins household
      relatives friends` in `platform/keycloak/realm/access.conf` and its
      header comment, the Paperless entry in
      `portal/internal/web/catalogue.go` and the regenerated
      `page-friends-*` goldens, `docs/paperless.md` "Access", `docs/architecture.md`, `README.md`,
      `docs/threat-model.md`, `docs/runbooks/add-a-person.md`, and the
      "superseded" note on household-access-groups Requirement 3 and its
      Paperless defaults row.
      Check: `ci` green (realm tests, portal tests and goldens). The
      `keycloak-realm-settings` log lists `admins household relatives
      friends` for `paperless`. Keycloak's admin events show no
      execute-actions or e-mail. After the next `homelab-portal` digest
      bump, a `friends` page renders the Paperless tile (golden). No new
      alerts 15 minutes after the sync. [1.1-1.3, 8.4]
- [x] 3. Close (#PRNUM): media-home Requirement 7.3 and its design row "Paperless"
      describe members and the household rule; this spec `status: done`
      with `closed:`, its row moved to "Change specs, done" in
      `.kiro/specs/README.md`, and #2094 closed. [8.4]
