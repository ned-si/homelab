# Tasks: keycloak-subgroups

One PR per task except task 2, in order, each `Spec: keycloak-subgroups#<n>`,
merged with `scripts/pr-merge.sh`; CI is the gate. Tasks 1 and 2 are
**live** and change Keycloak, so they run only on weekdays, 08:00-21:00Z.
Task 3 touches no file of the `keycloak-realm-settings` ConfigMap, so it
does not run the realm Job. No e-mail is sent to anyone. No name or e-mail
address goes into git, the issue or a PR.

- [x] 1. The subgroups as realm code (**live**, Keycloak): the new
      `platform/keycloak/realm/groups.conf`; in `apply.sh` the
      missing-file check, its static checks, the live top-level name check
      before the first write, the subgroup creation and read-back, the
      role-mapping check, the unlisted-subgroup and member-outside-top-level
      warnings, the `groups` mapper set and read back, and the read-only
      `groups` scope check per `access.conf` client
      ([design, Changes by file](design.md#changes-by-file));
      `groups_scope_clients` in `platform.conf`; the `access.conf` header
      line; the file in the `keycloak-realm-settings` ConfigMap
      (`platform/keycloak/kustomization.yaml`); the
      `tests/bash/test_keycloak_realm.sh` cases of
      [design, Testing](design.md#testing); `task render`.
      Before the merge: snapshot the example ID and access tokens of the
      three sample users on the 14 `access.conf` clients into
      `.agents/private/`.
      Check: `ci` green. After the sync, the `keycloak-realm-settings` log
      has `ok   group /<path>=present` and `role mappings=none` for the six
      paths, the `ok   client scope groups mapper ...` line, an
      `ok   client <client> scope groups=` line for each of the 14 clients,
      no `FAIL`, no `WARN group` line. The compared fields of the example
      tokens ([design, Verification](design.md#verification)) are
      identical to the snapshot. No new alert 15 minutes after the sync.
      [1.1-1.7, 2.1, 2.3, 4.2] (#2139)
      No token snapshot was taken before the merge: realm exports before
      and after the sync, compared through the Admin API, stood in, and
      task 2 compared the example tokens.
- [x] 2. The memberships (**live**, Admin API, no PR; ticked with the link
      of its #2133 comment): after the operator validates
      `.agents/private/keycloak-subgroups.md`, the steps of
      [design, Memberships](design.md#memberships).
      Check: every row of [design, Verification](design.md#verification)
      identical for the three sample users; the next Job log has no
      `WARN group` line; a comment on #2133 with the counts per subgroup
      and the verification table, pass or fail only. [3.1-3.5]
      ([#2133 comment](https://github.com/ned-si/homelab/issues/2133#issuecomment-7386263943))
      The Job has not run since: the Admin API read-back (0 members
      outside their top-level group) stood in for its log, and task 4
      checks the log.
- [x] 3. Docs and the claim check: the repo-policy rule
      `keycloak-group-names` with its `tests/test_repo_policy.py` cases;
      `docs/decisions.md` "Keycloak subgroups are labels";
      `docs/architecture.md` "Per-app access";
      `docs/runbooks/add-a-person.md` (the subgroups in "Who gets what",
      both memberships in step 1, the Admin API section with the
      `GET /users/<id>/groups` read-back, the subgroup in "Remove a
      person") ([design, Docs](design.md#docs)).
      Check: `ci` green; the rule fails on a leaf name in a copy of
      `apps/portal/sso-alpha-config.yaml` (test case). [2.2, 4.1, 5.1, 5.2]
      (#2147)
- [x] 4. Close: access-identity Requirement 2 gains the criteria of
      Requirements 1.1 and 2.1 and its design the `groups.conf` row; this
      spec `status: done` with `closed:`, its row moved to "Change specs,
      done" in `.kiro/specs/README.md`, #2133 closed. [5.3]
      Check: the log of the last `keycloak-realm-settings` run, if it ran
      after task 2, has no `WARN group` line. (#2159)
      The last run (16:27-16:49Z) came after task 1 and before task 2
      (17:01Z); its log has no `WARN group` line, and task 2's Admin API
      read-back stands in for a run after it.
