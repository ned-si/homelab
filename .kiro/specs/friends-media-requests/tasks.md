# Tasks: friends-media-requests

One PR per task, in order, each `Spec: friends-media-requests#<n>`, merged
with `scripts/pr-merge.sh`; CI is the gate. Tasks marked **live** change
the cluster and merge only on weekdays 08:00-21:00Z; tasks 3, 4, 5 and 7
(Keycloak, a new app, Plex) only in that daytime window and with the
operator reachable. Tasks 1 and 2 change no cluster state and can merge
outside that window. No task writes to the cluster outside Argo CD; the
live checks are read-only. "No new alerts" means
`ALERTS{alertstate="firing"}` holds the same alerts 15 minutes after the
sync as before the merge. PR titles and bodies say "the film and series
managers" rather than the app names wherever the diff allows. Defaults:
[requirements.md](requirements.md#decided-defaults).

When this spec merges, #731 is closed as superseded by #1949 and loses its
`blocked` label (not a task).

- [ ] 1. The invite script (**not live**): `scripts/plex-invite.py`,
      `tests/test_plex_invite.py`, and the list format and the friend path
      in `docs/runbooks/add-a-person.md`, section Plex. No example list is
      committed: the format is in the script's `--help` ([design, Plex
      invitations](design.md#plex-invitations)).
      Check: `ci` green; on the Mac, a dry run on a one-line list with a
      made-up email prints `would invite …: Movies, TV Shows` and makes
      only GET requests (no invitation in plex.tv's pending list); the
      child account's share is unchanged. [4.1-4.5]
- [ ] 2. Hidden on the public pages (**not live** until the next dashboard
      and site images): `seerr|wishlist` in the dashboard's `hidden`,
      `seerr` in the radar's `denied`, their Go tests ([design, Public
      surfaces](design.md#public-surfaces)), before any `wishlist` route
      exists. Check: `ci` green (dashboard and radar tests); after the
      image bumps, the dashboard and radar pages do not contain `seerr` or
      `wishlist` (`curl -s https://homelab.nedsi.io/ | grep -ci
      'seerr\|wishlist'` prints 0, same for `techradar.nedsi.io`).
      [5.2, 5.3]
- [ ] 3. The Keycloak client (**live**, Keycloak):
      `platform.conf` `proxy_clients`, `access.conf` (line and header),
      `clients.conf`, `realm-settings.yaml` env, `SEERR_CLIENT_SECRET` in
      `platform/secrets/keycloak-proxy-clients.sops.yaml` (and its
      `.example` header), the plaintext copy in `secrets.local.env`,
      `ci/secret-rotation.tsv` date, `seerr` in the portal's `notTiles` if
      `portal/` exists
      ([household-portal design](../household-portal/design.md#the-app-catalogue-and-tile-filter)),
      `task render` ([design, Keycloak](design.md#keycloak)). Check: the
      `keycloak-realm-settings` log shows `ok   client seerr access
      groups=admins friends household relatives` and still the `ok` line
      of client `mealie`; the Keycloak admin console lists client `seerr`
      with the redirect URI; an existing proxy login still works: `curl -s
      -o /dev/null -w '%{http_code} %{redirect_url}'
      https://syncthing.lilalala.com/` prints `302` and a URL on
      `auth.lilalala.com` with `client_id=syncthing`; no new alerts. [1.2]
- [ ] 4. The app (**live**, new app): namespace, project destination,
      Application, `apps/seerr/` without `settings.yaml`, the gate with
      `allowedGroups: [admins]` and the `/api/v1/status` skip-auth route,
      the Secrets of [design, Secrets](design.md#secrets) with
      `./seerr.sops.yaml` in `apps/secrets/secret-generator.yaml`, the
      `seerr` document in `cnpg-backup-s3.sops.yaml`, `57-seerr.yaml` in
      audit, the theater ingress rules, the `90-enforcement.yaml` switch at
      `false`, `seerr` in `80-backup-verify.yaml`, `APP_NAMESPACES`,
      `ci/image-signers.yaml`, `wishlist.lilalala.com` in
      `docs/pentest/scope.yaml`, the backup and restore lists and the
      `docs/backups.md` schedule row of [design,
      Backups](design.md#backups-and-restore-tests), `tests/test_seerr.py`,
      `task render`. Check: Application `seerr` Synced and Healthy; pod
      Running 1/1, 0 restarts; PostSync smoke Complete;
      `seerr-postgresql` healthy with a first base backup; the `seerr`
      policy report has no `fail` and the PSA labels are `restricted`;
      `dig +short wishlist.lilalala.com @1.1.1.1` is the
      `--default-targets` address; acceptance criterion 1;
      `scripts/pentest-scope-check.sh` passes; `tests/test_seerr.py`
      asserts the rendered gate admits only `admins`; Seerr shows its
      setup page to an `admins` member (the Job comes next); no new
      alerts.
      [1.1, 1.6-1.8, 5.1, 6.2-6.5]
- [ ] 5. Settings as code and the open gate (**live**):
      `apps/seerr/settings.yaml`, its resource line,
      `tests/test_seerr_settings.py`, the gate's `allowedGroups` widened to
      `[admins, household, relatives, friends]`, `seerr` moved from the
      portal's `notTiles` to its catalogue entry if `portal/` exists
      ([household-portal design](../household-portal/design.md#the-app-catalogue-and-tile-filter)),
      `task render` ([design,
      Settings Job](design.md#settings-job), [Sign-in](design.md#sign-in)).
      Check: the Job log ends with `seerr: initialize updated` on the first
      run and only `ok` lines on a second sync; Seerr's user 1 is the
      owner, created by the Job, not by hand (`GET /api/v1/user/1` with the
      API key shows the owner's plex.tv username); acceptance criteria 3
      and 5; `scripts/check-indexers.sh` exits 0; no new alerts.
      [1.3-1.5, 1.8, 2, 3, 5.4, 5.5]
- [ ] 6. Probe, SLO and enforcement (**live**): the probe target,
      `slo.yaml` and `slo_test.yaml`, `docs/sre.md`, the
      `90-enforcement.yaml` switch at `true` after
      `scripts/netpol-observe.sh seerr --since 12h` shows no would-drop
      flow, `docs/threat-model.md`, `task render` ([design, Probe and
      SLO](design.md#probe-and-slo), [Network](design.md#network)). Check:
      `probe_success{app="wishlist"}` is 1;
      `slo:availability:ratio_rate30d{app="wishlist"}` exists; acceptance
      criteria 1 and 13 after the flip; Seerr still answers and a sync of
      `seerr` is green; no new alerts. [6.1, 6.6, 6.7]
- [ ] 7. Plex remote-stream cap (**live**, Plex): first, from the Mac, a
      read-only `GET /:/prefs` on Plex confirms the id
      `WanPerUserStreamCount`; then the cap step in
      `apps/theater/arr-import-lists.yaml`, its test if the Job has one,
      `docs/theater.md`, `task render` ([design, Remote
      streams](design.md#remote-streams)). Check: the Job log has `plex:
      WanPerUserStreamCount=2` on its own line; acceptance criterion 8;
      Plex still plays on the LAN; no new alerts. [4.7]
- [ ] 8. Docs, invitations and done (**live** for the invitations):
      `docs/seerr.md`, `docs/theater.md`, `docs/runbooks/add-a-person.md`,
      the README row and docs index link, `product.md` and `structure.md`,
      the `media-home` and `access-identity` area specs ([design,
      Docs](design.md#docs)); the `deferred` issue "Seerr: Keycloak as the
      only login" (upstream #2715, #1564). With the operator's list: the
      invitations sent (`--apply`), then acceptance criterion 7, and one
      real sign-in and request by a shared account. Without the list: a
      `blocked` issue "Send the Plex invitations from the operator's
      list". Then this spec's header `status: done`, `closed:`, its row
      moved to "Change specs, done" in `.kiro/specs/README.md`, and #1949
      closed. Check: links resolve in `ci`; `docs/seerr.md` alone lets the
      operator change one user's quota. [all]

The last task ticked sets `status: done`, `closed:`, and closes #1949.
