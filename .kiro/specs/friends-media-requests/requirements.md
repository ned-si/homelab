---
kind: change
status: active
created: 2026-11-30
issue: 1949
---
# Requirements: friends-media-requests

## Introduction

The operator wants to open Plex to his friends and give them a way to ask
for films and series, which the theater stack then downloads (#1949,
2026-11-30: "I'd like to open Plex etc to my friends"). Today only he adds
titles, by hand or through his own Plex watchlist
([docs/theater.md](../../../docs/theater.md#plex-watchlist)).

This spec adds the request app [Seerr](https://github.com/seerr-team/seerr)
(MIT; the successor of Overseerr, with Jellyseerr merged in) as a new app,
`seerr`, at `https://wishlist.lilalala.com`, and the flow that shares Plex
libraries with friends through plex.tv invitations. The app is held to the
practices of the other apps: a CloudNativePG database with WAL and base
backups to S3, a hardened pod, a network policy, Keycloak in front, a
public probe with the 99.5% SLO, its settings as code, a pentest scope
entry and documentation.

Seerr was on the board as #731, labelled `blocked` since 2026-10-26. The
investigation below finds no technical blocker: the label waited for
someone other than the operator to want media, which #1949 now records
([design, Why #731 was blocked](design.md#why-731-was-blocked)). #731 is
closed as superseded by #1949 when this spec merges.

Binding operator decisions are copied in the run's operator context (the
access model, Plex sign-in by plex.tv accounts only, invitations only from
his list, the child account's label rule, the hostname rule, indexer limits
unchanged); every requirement below keeps them, except the rule that an app
behind Keycloak SSO asks for no login of its own afterwards. Seerr can
neither trust a proxy header nor speak OIDC in v3.5.2, so Requirement 1
asks for a Plex sign-in after the gate. The operator accepted this
exception on 2026-12-01
([decisions](../../../docs/decisions.md#seerr-two-logins-an-accepted-exception));
a `deferred` issue tracks its removal ([design, Sign-in](design.md#sign-in)).

Non-goals are listed under [Out of scope](#out-of-scope).

## Glossary

- **Seerr**: the request app, image `ghcr.io/seerr-team/seerr`, in namespace
  `seerr`.
- **Request**: a film, or one or more seasons of a series, that a Seerr user
  asks for. An approved request is sent to the film manager or the series
  manager in `theater`, which searches and downloads it.
- **Download apps**: the film, series, music, indexer, subtitle and torrent
  apps of `theater`. They stay off every public surface (the dashboard, the
  websites) and are named in public issues and PRs only when unavoidable.
- **Gate**: the oauth2-proxy `seerr-sso` in front of Seerr, Keycloak client
  `seerr`, groups `admins`, `household`, `relatives`, `friends`.
- **Seerr sign-in**: Seerr's own login, after the gate: "Sign in with Plex"
  only.
- **Invitee**: a person on the operator's invitation list, identified by a
  plex.tv email or username.
- **Shared libraries**: the Plex libraries an invitee receives: `Movies` and
  `TV Shows` unless the list names others.
- **Owner token**: the Plex account token of the server owner, the
  `PLEX_TOKEN` already sealed in `apps/secrets/plex-token.sops.yaml`.
- **Quota**: Seerr's per-user request limit over a rolling number of days.

## Requirement 1: Sign-in

**User story:** As a friend, I want to sign in to the request app with
accounts I already have, so that asking for a film takes a minute.

1. WHEN a browser without a gate session opens `https://wishlist.lilalala.com`
   THEN the gate SHALL send it to the Keycloak login of realm `homelab`.
2. WHEN a Keycloak user outside `admins`, `household`, `relatives` and
   `friends` signs in THEN Keycloak SHALL show "Access denied" and Seerr SHALL
   receive no request from that browser.
3. Seerr's sign-in SHALL offer "Sign in with Plex" only: local (email and
   password) sign-in SHALL be off, and so SHALL the Jellyfin and Emby
   sign-ins.
4. WHEN a plex.tv account without access to the Plex server signs in to
   Seerr THEN Seerr SHALL refuse it.
5. WHEN a plex.tv account with access to the Plex server signs in to Seerr
   for the first time THEN Seerr SHALL create its user with the default
   permissions and quotas of Requirement 2.
6. Seerr's port SHALL be reachable only from the gate, its own namespace's
   Jobs and the kubelet.
7. The gate SHALL let one path through without a session: `GET
   /api/v1/status`, for the public probe.
8. Until the settings Job has created Seerr's user 1 from the owner token,
   the gate SHALL admit only `admins`.

## Requirement 2: Requests, approval and quotas

**User story:** As the operator, I want requests to download on their own
within limits, so that I do not approve each one and the NAS does not fill.

1. A new Seerr user SHALL get the permissions "Request" and "Auto-approve"
   and nothing else.
2. Every user except the owner SHALL be limited to 3 films and 3 seasons
   per rolling 7 days, unless the operator sets a per-user override in
   Seerr.
3. An approved film request SHALL go to the film manager with the quality
   profile `HD-Original`, the first root folder and minimum availability
   "released"; an approved series request SHALL go to the series manager
   with `HD-Original`, season folders on.
4. 4K requests SHALL be off: no 4K server is configured.
5. Requests SHALL use the indexers as they are: no indexer, profile or limit
   change in the indexer manager (`scripts/check-indexers.sh` passes
   unchanged).
6. Seerr SHALL list as available only the Plex libraries `Movies` and
   `TV Shows`; `Home Videos` and `Music` SHALL NOT be enabled in Seerr. A
   library Seerr does not list (it drops libraries without a metadata
   agent) is not an error; a missing `Movies` or `TV Shows` is.

## Requirement 3: Settings as code

**User story:** As the operator, I want Seerr's configuration in git, so
that a rebuild or a UI change comes back to the reviewed state.

1. A PostSync Job SHALL apply Seerr's settings on every sync of `seerr`:
   the Plex server, the enabled libraries, the film and series managers,
   the sign-in options, the default permissions, the quotas, the locale,
   the regions, the application URL and the proxy trust.
2. WHEN `GET /api/v1/settings/main` with the API key answers 403 (Seerr has
   no user 1) THEN the Job SHALL create the owner by signing in with the
   owner token, SHALL fail unless the same GET then answers 200, and SHALL
   then apply the settings and mark Seerr initialised. WHEN it answers 200
   THEN the Job SHALL skip the sign-in.
3. THE Job SHALL be idempotent: a second run with no change SHALL change
   nothing and print one `ok` line per section.
4. Seerr's API key SHALL come from a sealed Secret (`API_KEY`), so the Job
   and a rebuild use the same key.
5. Seerr's interface language SHALL default to French; each user can pick
   another in their Seerr profile.

## Requirement 4: Plex for friends

**User story:** As the operator, I want my friends on Plex with the
libraries I choose, without clicking through plex.tv for each one.

1. `scripts/plex-invite.py` SHALL read the operator's list, a git-ignored
   local file, and SHALL send a plex.tv invitation only with `--apply`;
   without it, it SHALL print what it would send and send nothing.
2. An invitation SHALL share exactly the libraries listed for that invitee,
   `Movies` and `TV Shows` when none is listed; `Home Videos` SHALL be shared
   only when the list names it for that invitee.
3. THE script SHALL NOT change or remove an existing share, a friend or a
   Plex Home user: an invitee already known to plex.tv for this server, or
   with an invitation pending, SHALL be skipped and reported.
4. Invitations SHALL turn off downloads (sync), camera upload and channels.
5. No invitation SHALL be sent without the operator's list.
6. The managed child account and its share SHALL stay as they are: label
   filter `lila`, Home Videos, no change by any task of this spec.
7. Plex SHALL allow at most 2 simultaneous remote streams per user.

## Requirement 5: Public surfaces

**User story:** As the operator, I want friends to find the request app,
while the download stack stays out of public view.

1. The public name SHALL be `wishlist.lilalala.com`, an A record managed by
   external-dns, DNS only (not proxied).
2. The homelab dashboard SHALL NOT name Seerr or `wishlist`: `seerr` and
   `wishlist` SHALL be in the dashboard's hidden pattern.
3. The tech radar SHALL NOT name Seerr: `seerr` SHALL be in its denied
   terms.
4. Seerr's film and series manager settings SHALL have no external URL, so
   no Seerr page links a download app.
5. Seerr's pages and Seerr's notifications SHALL NOT be the operator's
   paging channel: Seerr sends no ntfy, email or webhook notification.

## Requirement 6: Reliability, backups and security

**User story:** As the operator, I want the new app to meet the same bar as
the others, so that it does not become the weak spot.

1. `wishlist` SHALL carry the 99.5% availability SLO over 30 days, tier 2,
   measured by the public probe of `https://wishlist.lilalala.com/api/v1/status`.
2. Seerr's database SHALL be the CloudNativePG cluster `seerr-postgresql`,
   with WAL archiving and a daily base backup to S3, the PreSync backup
   guard, and a weekly restore test in `backup-verify`.
3. Seerr's config volume SHALL hold nothing that the settings Job and the
   database cannot rebuild; it has no restic backup.
4. The Seerr pod SHALL run under Pod Security `restricted`, non-root, with a
   read-only root filesystem, no service account token, and resource
   requests and limits.
5. The image SHALL be pinned by digest and its cosign signature recorded in
   `ci/image-signers.yaml`; Renovate SHALL update it.
6. The `seerr` namespace SHALL be enforced by its network policy once a
   night of audit shows no flow it would drop.
7. `wishlist.lilalala.com` SHALL be in the pentest scope and the threat model
   SHALL describe the new boundary.

## Non-functional requirements

- Cost: nothing paid. The owner's plex.tv account has a lifetime Plex Pass
  (read from plex.tv on 2026-11-30), so friends stream remotely without a
  Remote Watch Pass.
- Growth: at the quotas, one user adds at most about 60 GB a week (3 films
  at about 10 GB, 3 seasons at about 10 GB). The pool had 15.4 TB free and
  was 49% used on 2026-11-30; `homelab/k8s` grew by about 1.25 TB in the
  last 30 days (`truenas_dataset_used_bytes`, summed over the exporter's
  pod restarts). Ten active users at their quota would add about 2.6 TB a
  month. The NAS alerts at 80% and 90% used stay the guard.
- Repository is public: no invitee, friend or relative name, email or Plex
  username in git, issues or PRs.
- Household-facing text is French by default.

## Acceptance criteria

1. Without a session, `curl -s -o /dev/null -w '%{http_code}'
   https://wishlist.lilalala.com/` prints `302` with a `Location` on
   `auth.lilalala.com`; `curl -s https://wishlist.lilalala.com/api/v1/status`
   prints Seerr's JSON with `"version"`. [1.1, 1.7]
2. `platform/keycloak/realm/access.conf` has `seerr=admins household
   relatives friends`, and the `keycloak-realm-settings` log shows `ok
   client seerr access groups=admins friends household relatives`. [1.2]
3. `GET /api/v1/settings/public` shows `localLogin: false`,
   `mediaServerLogin: true`, `newPlexLogin: true`, `mediaServerType: 1`
   (Plex),
   `initialized: true`, `locale: "fr"`. [1.3, 3.2, 3.5]
4. A second run of the settings Job prints only `ok` lines. [3.3]
5. With the API key, `GET /api/v1/settings/main` shows `defaultPermissions`
   160 and quotas 3 per 7 days for films and for seasons;
   `GET /api/v1/settings/plex/library` has exactly `Movies` and `TV Shows`
   enabled; `GET /api/v1/settings/radarr` and `/sonarr` each list one
   default, non-4K server on `HD-Original` with an empty `externalUrl`.
   [2, 5.4]
6. `tests/test_plex_invite.py` passes: dry run sends nothing; `--apply`
   sends one POST per new invitee with the listed library ids and sync,
   camera upload and channels off; an existing friend, a Home user or a
   pending invitation is skipped with no POST; `Home Videos` is shared only when listed; an
   invalid line fails the run before any request; the script never sends
   PUT or DELETE. [4.1-4.5]
7. After the invitations: the plex.tv share of each invitee lists the
   libraries of the list; the child account's share is unchanged (same
   libraries, filter `label=lila`). [4.2, 4.6]
8. Plex's `/:/prefs` shows `WanPerUserStreamCount` 2. [4.7]
9. `dig +short wishlist.lilalala.com @1.1.1.1` returns the
   `--default-targets` address. [5.1]
10. The dashboard and radar tests reject a snapshot or entry naming `seerr`
    or `wishlist`. [5.2, 5.3]
11. `slo:availability:ratio_rate30d{app="wishlist"}` exists; the promtool
    test fires `SLOErrorBudgetBurnFast` for `wishlist`. [6.1]
12. `kubectl -n seerr get cluster seerr-postgresql` is healthy with a base
    backup under 24 h old; `postgres-targets.txt` lists `seerr
    seerr-postgresql` and the next weekly restore test of it passes. [6.2]
13. The `seerr` policy report has no `fail`; the namespace's three PSA labels
    are `restricted`. [6.4]
14. `scripts/pentest-scope-check.sh` passes with `wishlist.lilalala.com`;
    `scripts/check-indexers.sh` exits 0 unchanged. [2.5, 6.7]

## Out of scope

- A Keycloak-only single login to Seerr: Seerr has no OIDC and no proxy
  authentication in v3.5.2 (upstream PR seerr-team/seerr#2715 and #1564 are
  open). A `deferred` issue tracks it.
- Jellyfin in Seerr, and Jellyfin for friends (#1817 stays backlog).
- Music requests: Seerr requests films and series only, and the music
  library is not shared by default.
- Plex watchlist auto-requests for friends (Seerr's "Auto-request"
  permission stays off); the owner's watchlist import is unchanged.
- Operator approval of requests and request notifications.
- Indexer manager limits and freeleech settings (later, per the operator).
- Keycloak accounts for invitees: created by the operator through
  [add-a-person](../../../docs/runbooks/add-a-person.md), step 1.
- A household portal tile for the request app (the portal is its own
  work).

## Decided defaults

| Topic | Default | Reason |
| --- | --- | --- |
| Request app | Seerr v3.5.2, `ghcr.io/seerr-team/seerr`, by digest | MIT, maintained (release 2026-11-12, commits on 2026-11-30), arm64 in the image index, cosign-signed releases, PostgreSQL support; Overseerr is archived ([design](design.md#why-731-was-blocked)) |
| Sign-in | Keycloak gate (`admins household relatives friends`), then Seerr's "Sign in with Plex" | Seerr had four unauthenticated or pre-auth advisories in 2026, one of them path traversal to RCE; the gate keeps strangers off those endpoints. The TV-app reason that keeps Plex off SSO does not apply to a web app ([design, Sign-in](design.md#sign-in)) |
| Second login | Accepted by the operator on 2026-12-01 as an exception to "no app login after SSO"; a Plex-to-OIDC bridge and a local fork of Seerr rejected ([decisions](../../../docs/decisions.md#seerr-two-logins-an-accepted-exception)) | Seerr cannot trust a proxy header or OIDC yet; its session lasts 30 days and the Plex step is one click when plex.tv is signed in |
| Approval | Auto-approve for everyone (operator, 2026-12-01) | CI-like rule: quotas decide, not a person ([design, Approval and quotas](design.md#approval-and-quotas)) |
| Quotas | 3 films and 3 seasons per 7 days per user; only the owner exempt (operator, 2026-12-01) | Bounds NAS growth and public-indexer load; the operator can override per user |
| Libraries for invitees | `Movies` and `TV Shows`; `Home Videos` only for the people the operator names; no `Music` (operator, 2026-12-01) | Home Videos are the household's own videos; Music is not requested |
| Plex share settings | Downloads (sync), camera upload, channels off; downloads off for good (operator, 2026-12-01, [decisions](../../../docs/decisions.md#no-plex-downloads-for-invitees)) | Files stay on the server; the operator is not sure copies on friends' devices would be legal; no upload into the owner's server |
| Remote streams | 2 per user | The RK3588 has no hardware transcoding for Plex; one friend cannot take the CPU |
| Hostname | `wishlist.lilalala.com` | An everyday word, next to `watch` (Plex) |
| App and namespace | `seerr` | A friend-facing app apart from the download apps, with its own Pod Security level and policy |
| Database | CloudNativePG `seerr-postgresql`, 1 instance | Users, requests and quotas are not rebuildable; same backups as the other clusters |
| Config volume | `seerr-config`, 1 GiB `iscsi-retain`, no restic | `settings.json` is rebuilt by the settings Job; image caching off |
| Language | French default (`locale: fr`), regions `CH` | Household-facing text in French |
| Notifications | None | No new credential; the paging channel stays for `action: human` |
| Dashboard and radar | Seerr hidden | It reveals the download stack |
| SLO | 99.5%, tier 2 (`wishlist`) | Like the other user-facing apps of tier 2 |
| Network policy | Audit at creation, enforced after one clean night | The operator's netpol rule (2026-11-05) |
| Merge | Live tasks in the weekday window 08:00-21:00Z only; a new app, Keycloak and Plex changes in the daytime | Run conventions |
