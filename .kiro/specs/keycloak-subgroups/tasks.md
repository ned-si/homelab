# Tasks: keycloak-subgroups

One PR per task except task 2, in order, each `Spec: keycloak-subgroups#<n>`,
merged with `scripts/pr-merge.sh`; CI is the gate. Tasks 1 and 2 are
**live** and change Keycloak, so they run only on weekdays, 08:00-21:00Z.
No e-mail is sent to anyone. No name or e-mail address goes into git,
the issue or a PR.

- [ ] 1. The subgroups as realm code (**live**, Keycloak): the new
      `platform/keycloak/realm/groups.conf`; in `apply.sh` its static
      checks, the subgroup creation and read-back, the role-mapping check,
      the unlisted-subgroup and member-outside-parent warnings, and
      `full.path=false` on the `groups` mapper, set and read back
      ([design, Changes by file](design.md#changes-by-file)); the file in
      the `keycloak-realm-settings` ConfigMap
      (`platform/keycloak/kustomization.yaml`); the
      `tests/bash/test_keycloak_realm.sh` cases of
      [design, Testing](design.md#testing); `task render`.
      Check: `ci` green. After the sync, the `keycloak-realm-settings` log
      has `ok   group /<path>=present` and `role mappings=none` for the six
      paths, `ok   client scope groups mapper full.path=false`, no `FAIL`,
      no `WARN group` line. The example tokens of the three sample users
      are identical to their snapshots. No new alert 15 minutes after the
      sync. [1.1-1.6, 2.1]
- [ ] 2. The memberships (**live**, Admin API, no PR): after the operator
      validates `.agents/private/keycloak-subgroups.md`, the steps of
      [design, Memberships](design.md#memberships).
      Check: every row of [design, Verification](design.md#verification)
      identical for the three sample users; the next Job log has no
      `WARN group` line; a comment on #2133 with the counts per subgroup
      and the verification table, pass or fail only. [3.1-3.5]
- [ ] 3. Docs and the claim check: the repo-policy rule
      `keycloak-group-names` with its `tests/test_repo_policy.py` cases;
      `docs/decisions.md` "Keycloak subgroups are labels";
      `docs/architecture.md` "Per-app access";
      `docs/runbooks/add-a-person.md` (the subgroups in "Who gets what",
      both memberships in step 1, the Admin API section, the subgroup in
      "Remove a person"); the `access.conf` header line
      ([design, Docs](design.md#docs)).
      Check: `ci` green; the rule fails on a leaf name in a copy of
      `apps/portal/sso-alpha-config.yaml` (test case). [2.2, 2.3, 4.1, 4.2, 5.1, 5.2]
- [ ] 4. Close: access-identity Requirement 2 gains the criteria of
      Requirements 1.1 and 2.1 and its design the `groups.conf` row; this
      spec `status: done` with `closed:`, its row moved to "Change specs,
      done" in `.kiro/specs/README.md`, #2133 closed. [5.3]
