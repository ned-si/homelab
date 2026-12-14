# Design: friends-media-requests

## Overview

Friends get two things: Plex libraries shared with their own plex.tv
account, and a request page at `https://wishlist.lilalala.com` where they
ask for films and series. The request page is Seerr v3.5.2 in a new app
`seerr` (directory `apps/seerr/`, Application `seerr`, namespace `seerr`).
A browser reaches it through the shared Gateway, with no Keycloak gate;
Seerr signs the person in with Plex, and only plex.tv accounts the Plex
server is shared with get in. Requests are
approved automatically within a quota and go to the film and series
managers in `theater`, which download them as they do the owner's
watchlist today.

Seerr stores users and requests in a CloudNativePG cluster,
`seerr-postgresql`, backed up like the other clusters. Its `settings.json`
is written by a PostSync Job from git, so the config volume holds nothing
that matters. Plex invitations are sent by `scripts/plex-invite.py`, run by
an agent on the Mac from the operator's local list.

Technology stack, locked by this design: Seerr `ghcr.io/seerr-team/seerr`
v3.5.2 by digest;
CloudNativePG with the Barman Cloud plugin; Python 3 standard library for
the settings Job (the `python` image of `arr-import-lists`) and for the
invite script; Kustomize, Argo CD, Cilium network policies, promtool and
pytest as in the rest of the repository.

## Why #731 was blocked

#731 ("Seerr as the media request front door") was created on 2026-10-26
from `media-home` task 19 with the labels `type/spec`, `blocked`,
`area/media`. Its body reads "Once others request media: CNPG Postgres,
per-user request rules, Keycloak login." The operator's notes from the same
weeks give the reason: the request app was "deferred, since only the
operator adds content today. Add it when family or friends request media"
(operator to-do list), and on 2026-11-03 "The request app for others is
Seerr (#731, blocked): leave it." The label `blocked` ("waits on something
outside the repo") stood for that outside condition: nobody but the
operator wanted media yet. No comment, PR or note records a technical
reason. #1949 (2026-11-30) is that condition met.

Checked on 2026-11-30 for a technical blocker, none found:

| Check | Result |
| --- | --- |
| Upstream state | `seerr-team/seerr`, not archived, last push 2026-11-30, 13.4k stars; releases v3.5.0 (2026-09-28), v3.5.1 (2026-10-21), v3.5.2 (2026-11-12). `sct/overseerr` is archived (last push 2026-02-15); the Jellyseerr repository now redirects to `seerr-team/seerr` |
| Licence | MIT (GitHub API) |
| arm64 | `ghcr.io/seerr-team/seerr:v3.5.2` is an OCI index (`sha256:aadee014b40e28cf9aa4928bc9d1183a6eb08f8c44d543cddc9efdcb16549be2`) with `linux/amd64` and `linux/arm64` (`sha256:1d675c28…`); the Dockerfile builds native modules for `linux/arm64` |
| Signature | cosign keyless, identity `https://github.com/seerr-team/seerr/.github/workflows/release.yml@refs/tags/v<version>`, issuer `https://token.actions.githubusercontent.com` (upstream "Verifying Signed Artifacts"), plus a CycloneDX SBOM attestation |
| Runs non-root | `USER node:node` (uid 1000), port 5055, config in `/app/config` |
| Database | SQLite or PostgreSQL (`DB_TYPE=postgres`, `DB_HOST`, `DB_USER`, `DB_PASS`, `DB_NAME`) |
| Plex | Plex sign-in, library sync and "users with access to the server" check against plex.tv |
| OIDC or proxy auth | None in v3.5.2: OIDC is open PR #2715 (issue #183), forward auth open PR #1564 (issue #1221). A constraint on sign-in, not a blocker |
| Advisories (GitHub, 2026) | GHSA-rc4w-7m3r-c2f7 (high, unauthenticated account registration on Plex instances through the Jellyfin endpoint, 2026-02-27), GHSA-gx3h-3jg5-q65f (missing authentication on push subscriptions), GHSA-mc6w-69r3-62h8 (high, path traversal to RCE through the avatar proxy cache, 2026-07-28), GHSA-849x-56wc-5rrv (high, unauthenticated image-proxy disk fill, 2026-11-16), and three authenticated data leaks or permission bugs. All are fixed in the releases named in them; they decide the sign-in below |

## Sign-in

Three options were weighed; the operator chose the first on 2026-12-01
([decisions](../../../docs/decisions.md#seerr-one-plex-login-an-accepted-risk)).

- **Plex sign-in only, Seerr public (chosen).** One account for a friend
  (the plex.tv account they already need for Plex) and one login. Seerr
  admits only plex.tv accounts the server is shared with. Seerr's
  pre-login surface faces the internet: four of its 2026 advisories were
  reachable before any login, one a path to code execution, all fixed
  upstream. The operator accepts that risk as for any maintained app;
  Renovate keeps the image current, the pod is hardened and the network
  policy bounds what Seerr reaches. A review alert for a security release
  not yet deployed is #1995.
- **Keycloak gate, then Plex sign-in (the first design, rejected).** An
  oauth2-proxy admitting the Keycloak groups, then Seerr's own login: a
  second login for every friend, because Seerr can neither trust a proxy
  header nor speak OIDC in v3.5.2.
- **One Keycloak login (rejected).** A Plex-to-OIDC bridge, a small
  service that would turn the Plex sign-in into OIDC, is
  security-sensitive code to write and maintain and changes the login of
  everyone who uses Plex. A local fork of Seerr with OIDC or proxy auth
  gains nothing on security: the known advisories are fixed upstream, a
  fork cannot fix the bugs nobody has found yet, and it adds a rebase on
  every release.

Until the settings Job has created user 1, Seerr is not published. Seerr
makes the first account that signs in with Plex its admin, and leaves the
Jellyfin login open while no media server is set, so a public Seerr before
the Job would let anyone take user 1. Task 4 ships the app without an
HTTPRoute; task 5 adds the Job, which signs the owner in from the owner
token; task 9 adds the HTTPRoute after task 5 has run, and
`tests/test_seerr.py` fails if a route renders without the Job.

A plex.tv account then needs only the Plex share (the operator's
invitation list) to get in; a Keycloak account plays no part.

Seerr's settings: `localLogin: false` (no password users, so no
password-reset or registration path), `mediaServerLogin: true`,
`newPlexLogin: true` (a shared account signing in for the first time gets
the defaults; no manual import), Jellyfin and Emby not configured. The owner
is Seerr user 1, created from the owner token (see
[Settings Job](#settings-job)), and signs in with Plex like everyone else.

## Approval and quotas

Operator approval would make every request wait for a person, which the
product principle "no human gates" rules out, and would need a
notification channel that is not the paging one. Auto-approval with a
quota is a fixed rule instead: `defaultPermissions = REQUEST (32) |
AUTO_APPROVE (128) = 160`; `defaultQuotas = {movie: {quotaLimit: 3,
quotaDays: 7}, tv: {quotaLimit: 3, quotaDays: 7}}` (Seerr counts seasons
for series). The owner is `ADMIN` and exempt. Not granted: `REQUEST_VIEW`
(other users' requests stay private between friends), `REQUEST_4K*`,
`REQUEST_ADVANCED` (profile and folder choice), `AUTO_REQUEST*` (watchlist
auto-requests), issues, `MANAGE_*`. The operator can change one user in
Seerr's Users page (quota override, remove auto-approve); the Job sets only
defaults, which apply to new users, so it never undoes such a change.

Without `REQUEST_ADVANCED` or `MANAGE_REQUESTS`, Seerr drops a request's
profile, folder and tags server-side (`MediaRequest.request`, v3.5.2), so a
friend's request always uses `HD-Original`; only the owner can pick
`HD-Kids-FR`. A request never changes a title the managers already have
with a file: Radarr's add skips a film with a file, and Sonarr's update of
an existing series keeps its profile (`server/api/servarr/`). The one case
that sets the profile is a film Radarr has unmonitored and without a file
(none on 2026-12-03). To let one friend request the French children's
version, give that user "Advanced Requests" in Seerr (Users, Edit,
Permissions): a per-user permission, kept by the Job.

Auto-approved requests use the automatic search of the managers, which
today reaches the public indexers and freeleech-only private ones; the
private indexer without freeleech is `Manual only`
([docs/theater.md](../../../docs/theater.md#indexers)). Nothing in
Prowlarr changes, and `scripts/check-indexers.sh` stays the check.

## Libraries

The Plex server `homelab-theater` has four libraries (read on 2026-11-30):
`Movies` (key 1), `TV Shows` (2), `Music` (3), `Home Videos` (4).

- Invitees get `Movies` and `TV Shows` by default. `Home Videos` holds the
  household's digitised family videos: shared only when the operator's
  list names it for a person (a relative, for example). `Music` likewise:
  Seerr does not request music.
- Seerr enables only `Movies`, `TV Shows` and `Anime` (Sonarr's second
  root folder). Seerr shows "recently added"
  and availability from its enabled libraries to every user, so an enabled
  `Home Videos` would list family videos to friends. Seerr's library sync
  drops libraries with the `com.plexapp.agents.none` agent, so `Home
  Videos` may never appear in Seerr; that is fine.
- The managed child account keeps its share exactly: label filter `lila`
  on every library plus all of `Home Videos`. No task writes to plex.tv
  shares except `plex-invite.py`, which only creates shares for new
  invitees.

## Plex invitations

`scripts/plex-invite.py` (Python 3 standard library) is run on the Mac by
an agent, never in the cluster:

```sh
PLEX_TOKEN=$(sops -d --extract '["stringData"]["PLEX_TOKEN"]' apps/secrets/plex-token.sops.yaml) \
  scripts/plex-invite.py plex-invites.local.tsv            # dry run
PLEX_TOKEN=... scripts/plex-invite.py --apply plex-invites.local.tsv
```

The list `plex-invites.local.tsv` sits in the root of the main checkout
(worktrees are removed after merge), git-ignored by the `*.local.*` rule. One invitee per line, tab-separated:
`<plex.tv email or username>` and an optional comma-separated list of
library titles; `#` starts a comment. The operator writes it (or dictates
it); without it, no run with `--apply` happens.

Steps, all against plex.tv with the owner token in `X-Plex-Token`:

1. Validate every line (see [Input validation](#input-validation)); any
   error exits 2 before the first request.
2. `GET https://plex.tv/api/v2/resources?includeHttps=1`: the owned server
   named `homelab-theater` gives the machine identifier.
3. `GET https://plex.tv/api/servers/<machine>` (XML): the `Section`
   elements map library titles to plex.tv section ids. A title in the list
   that is not there fails the run (exit 2).
4. `GET https://plex.tv/api/users` (XML, friends and Home users) and
   `GET https://plex.tv/api/servers/<machine>/shared_servers` (XML): an
   invitee whose email or username (case-insensitive) matches any of them
   is skipped: `skip <invitee>: already known, unchanged`. `GET
   https://plex.tv/api/invites/requested` (XML, the sent invitations not
   yet accepted, `Invite` elements with `email` or `friendlyName`, the
   endpoint python-plexapi's `pendingInvites(includeSent=True)` reads): a
   case-insensitive match is skipped: `skip <invitee>: invitation pending,
   unchanged`.
5. For each remaining invitee: dry run prints `would invite <invitee>:
   <titles>`; `--apply` sends `POST
   https://plex.tv/api/servers/<machine>/shared_servers` with JSON
   `{"server_id": "<machine>", "shared_server": {"library_section_ids":
   [<ids>], "invited_email": "<invitee>"}, "sharing_settings":
   {"allowSync": "0", "allowCameraUpload": "0", "allowChannels": "0",
   "filterMovies": "", "filterTelevision": "", "filterMusic": ""}}` (the
   request python-plexapi's `inviteFriend` sends) and prints `invited
   <invitee>: <titles>`.

The script has no code path that sends `PUT` or `DELETE`; the HTTP helper
accepts only `GET` and `POST`, and `POST` only to the `shared_servers`
URL. Output stays on the Mac: it names invitees, so it is never pasted
into an issue, PR or committed file.

The invitee accepts at plex.tv (email from Plex), installs Plex, and sees
the server. Remote playback works for them because the owner's account has
a lifetime Plex Pass (`subscription.active: true, plan: lifetime` on
2026-11-30).

## Remote streams

Plex on the RK3588 transcodes in software. The `arr-import-lists` Job
already sets Plex preferences (`ScheduledLibraryUpdatesEnabled`,
`ScheduledLibraryUpdateInterval`) through `PUT
http://plex.theater.svc.cluster.local:32400/:/prefs` and prints them on one
joined `plex:` line. The stream cap is a separate step: `GET /:/prefs`
first, and if `WanPerUserStreamCount` is not among the settings the Job
fails with `plex: no preference WanPerUserStreamCount`; else `PUT
/:/prefs?WanPerUserStreamCount=2` when the value differs, and print
`plex: WanPerUserStreamCount=2` on its own line. Task 7 confirms the id
with a read-only `GET /:/prefs` from the Mac before the PR, so the
auto-rollback of a failed sync is not the test.

## The app

Files under `apps/seerr/`:

| File | Objects |
| --- | --- |
| `kustomization.yaml` | namespace `seerr`; resources below; components `presync-backup` (`MODE=cnpg`, `CLUSTERS=seerr-postgresql`, `IMAGE_CHECKS=clusters.postgresql.cnpg.io/seerr-postgresql`, the image replacement as in `apps/mealie/`) and `postsync-smoke` (`http://seerr:5055/api/v1/status?checkUpdateAvailable=false`) |
| `database.yaml` | `Cluster seerr-postgresql`: 1 instance, the image of `mealie-postgresql` (`ghcr.io/cloudnative-pg/postgresql:18.7-minimal-trixie@sha256:84dec7a9…`, same Renovate comment), 5 GiB, `bootstrap.initdb` (database `app`, owner `app`), plugin `barman-cloud.cloudnative-pg.io` with `serverName: seerr-postgresql`, resources as `mealie-postgresql`, `Delete=false,Prune=false` |
| `cnpg-backup.yaml` | `ObjectStore cnpg-backup` (as `apps/mealie/cnpg-backup.yaml`, wave -1) and `ScheduledBackup seerr-postgresql-daily` at `0 20 1 * * *` (01:20 UTC, after the last base backup of the staggered window, 01:10) |
| `pvc.yaml` | `seerr-config`, 1 GiB, `iscsi-retain`, `ReadWriteOnce` |
| `deployment.yaml` | `seerr`, 1 replica, `Recreate` |
| `service.yaml` | `seerr` ClusterIP 5055 |
| `httproute.yaml` | `wishlist.lilalala.com` on Gateway `shared`, section `https`, `/` to `seerr:5055`, the standard response headers of `apps/mealie/httproute.yaml`; the default route timeout (Seerr has no long-lived requests); task 9, after the settings Job has run ([Sign-in](#sign-in)) |
| `settings.yaml` | ConfigMap `seerr-settings` (the script) and the PostSync Job `seerr-settings` |

### Deployment

- Image `ghcr.io/seerr-team/seerr:v3.5.2@sha256:aadee014b40e28cf9aa4928bc9d1183a6eb08f8c44d543cddc9efdcb16549be2`
  with `# renovate: datasource=docker depName=ghcr.io/seerr-team/seerr`.
- Env: `TZ=Europe/Zurich`, `LOG_LEVEL=info`, `PORT=5055`,
  `CONFIG_DIRECTORY=/app/config`, `DB_TYPE=postgres`,
  `DB_HOST=seerr-postgresql-rw`, `DB_PORT=5432`, `DB_NAME=app`, `DB_USER`
  and `DB_PASS` from Secret `seerr-postgresql-app` (`username`,
  `password`), `API_KEY` from Secret `seerr` (Seerr then keeps that key,
  `settings/index.ts` `generateApiKey`).
- Pod: `runAsNonRoot`, `runAsUser: 1000`, `runAsGroup: 1000`, `fsGroup:
  1000`, `seccompProfile: RuntimeDefault`, `automountServiceAccountToken:
  false`. Container: `readOnlyRootFilesystem: true`,
  `allowPrivilegeEscalation: false`, drop `ALL`. Writable paths:
  `/app/config` (the PVC), `emptyDir` at `/tmp` and `/app/.next/cache`. If
  Seerr writes elsewhere at start, the task adds that path as an `emptyDir`
  and names it in a comment; it does not drop the read-only root.
- Probes: readiness `GET /api/v1/status?checkUpdateAvailable=false` (no GitHub version check, #2053) every 10 s; liveness the same, 30 s
  period, failure threshold 5, initial delay 60 s (migrations run at start).
- Resources: requests 50m CPU, 256 Mi; limit 1 Gi. Resized from the 14-day
  figures like the other apps (#726) later, not here.

### Settings Job

PostSync Job `seerr-settings`, image of `arr-import-lists`, env `API_KEY`,
`PLEX_TOKEN`, `RADARR_API_KEY`, `SONARR_API_KEY` from Secret `seerr`; same
pod hardening; `backoffLimit: 2`, `activeDeadlineSeconds: 900`. Script
`settings.py`, standard library, base `http://seerr.seerr.svc.cluster.local:5055/api/v1`:

1. Wait for `GET /status` to answer 200, up to 5 minutes.
2. `GET /settings/main` with `X-Api-Key: API_KEY`. Seerr maps the API key
   to user 1, so 403 means there is no user 1: `POST /auth/plex
   {"authToken": PLEX_TOKEN}` creates the owner (Seerr makes the first Plex
   user `ADMIN`), then the same GET must answer 200, else the Job exits 1
   with `seerr: bootstrap failed`. 200 means a user exists: no sign-in.
   Every later call uses `X-Api-Key: API_KEY`. `GET /settings/public` gives
   `initialized` for step 7.
3. `POST /settings/plex` with `ip: plex.theater.svc.cluster.local`, `port:
   32400`, `useSsl: false`, `webAppUrl: https://watch.lilalala.com/web`;
   `POST /settings/plex/library/sync`; then `PUT
   /settings/plex/library/<id> {"enabled": true|false}` so that exactly
   `Movies`, `TV Shows` and `Anime` are enabled and any other listed
   library is disabled. A missing `Movies`, `TV Shows` or `Anime` fails
   the Job; an absent `Home Videos` or `Music` does not.
4. Radarr: `POST /settings/radarr/test` (host
   `radarr.theater.svc.cluster.local`, port 7878, base URL `/arr/radarr`,
   key) gives the profiles and root folders; the entry named `Films` is
   created (`POST /settings/radarr`) or updated (`PUT
   /settings/radarr/<id>`). Seerr's PUT replaces the whole entry, so the
   Job builds, compares and writes the full object: `name`, `hostname`,
   `port`, `apiKey`, `useSsl: false`, `baseUrl`, `activeProfileId` (of
   `HD-Original`), `activeProfileName: "HD-Original"`, `activeDirectory`
   (the first root folder's path), `tags: []`, `is4k: false`, `isDefault:
   true`, `externalUrl: ""`, `syncEnabled: true` (Seerr's Radarr and
   Sonarr scans skip a server without it, so a title added outside Seerr
   would show no status), `preventSearch: false`,
   `tagRequests: false`, `overrideRule: []`, and for Radarr
   `minimumAvailability: "released"`. Sonarr likewise (`Séries`, port
   8989, base `/arr/sonarr`), plus `seriesType: "standard"`,
   `animeSeriesType: "standard"`, `activeAnimeProfileId` and
   `activeAnimeProfileName` of `HD-Original`, `activeAnimeDirectory` (the
   same root), `animeTags: []`, `enableSeasonFolders: true`,
   `monitorNewItems: "all"`. Other entries are left alone and reported
   (`radarr: extra entry <name>, left`).
5. `POST /settings/main` with the fields of
   [Approval and quotas](#approval-and-quotas) and `applicationUrl:
   https://wishlist.lilalala.com`, `localLogin: false`, `mediaServerLogin:
   true`, `newPlexLogin: true`, `mediaServerType: 1` (Plex; set here too
   because only the first Plex sign-in sets it, so a rebuild with a
   restored database would leave it unset and the Jellyfin login open),
   `locale: en` ([decisions](../../../docs/decisions.md#seerr-in-english)),
   `discoverRegion: CH`,
   `streamingRegion: CH`, `cacheImages: false`, `partialRequestsEnabled:
   true`. `POST /settings/network` with `trustProxy: true`,
   `csrfProtection: false`: Seerr's CSRF option blocks every external API
   call that changes data, which includes this Job's, and plain-HTTP
   access, which the port-forward break-glass uses. Seerr's session cookie
   is `SameSite=Lax`, which stops cross-site form
   posts. Seerr reads both network options only at start, so they apply
   from the next pod start (the next image bump or node rollout); until
   then Seerr sees the Gateway's address as the client, which changes no
   access decision. `docs/seerr.md` says so.
6. Notification agents: `GET /settings/notifications/<agent>` for every
   agent, `webpush` included; an enabled one is turned off by POSTing the
   object from the GET with `enabled: false` (Seerr's POST replaces the
   whole agent object).
7. `POST /settings/initialize` if `initialized` was false.

Each section compares the current values with the wanted ones and writes
only on a difference, printing `seerr: <section> ok` or `seerr: <section>
updated`. HTTP errors print method, path and status, never the body of a
request (it can hold a key) and never a header.

### Secrets

- `apps/secrets/seerr.sops.yaml` (and `.example`): Secret `seerr` (`API_KEY`
  48 random characters; `PLEX_TOKEN` the same value as
  `apps/secrets/plex-token.sops.yaml`; `RADARR_API_KEY`, `SONARR_API_KEY`
  the same values as `apps/secrets/recyclarr-api-keys.sops.yaml`),
  listed as `- ./seerr.sops.yaml` in `apps/secrets/secret-generator.yaml`
  so that KSOPS renders it. The `.example` header names each "must equal"
  pair; `docs/secrets.md`
  rotation rows get them; `ci/secret-rotation.tsv` gets the file
  (`credential`).
- `platform/secrets/cnpg-backup-s3.sops.yaml`: one more document for
  namespace `seerr`, the same values as the others (edited with `sops`,
  values never printed).

### Keycloak

Nothing: Seerr has no Keycloak client ([Sign-in](#sign-in)).

### Namespace, project and CI lists

`infrastructure/namespaces/namespaces.yaml` gets `seerr` with the three
PSA labels `restricted` (the `home` namespace already runs a CNPG cluster
and both hook components under `restricted`) and `Delete=false,Prune=false`;
`clusters/homelab/bootstrap/project-apps.yaml` the destination;
`clusters/homelab/apps/seerr.yaml` the Application (as `mealie.yaml`,
with the CNPG `ignoreDifferences`) and its line in
`clusters/homelab/apps/kustomization.yaml`; `scripts/ci/repo_policy.py`
`"seerr"` in `APP_NAMESPACES`; `ci/image-signers.yaml` an entry with
`issuer: https://token.actions.githubusercontent.com` and `subjectRegExp:
'^https://github\.com/seerr-team/seerr/\.github/workflows/release\.yml@refs/tags/v.+$'`.
Nothing goes in `ci/kind-workloads.txt`: every Seerr workload needs a PVC
or a Secret.

### Backups and restore tests

The Barman cluster backups as above, plus: `seerr seerr-postgresql` in
`platform/backup-verify/scripts/postgres-targets.txt`, a Role
`backup-verify-source` in namespace `seerr` in
`platform/backup-verify/rbac.yaml` (as the `mealie` one, names
`seerr-postgresql` and `seerr-postgresql-app`), `seerr/seerr-postgresql` in
`KNOWN` of `scripts/verify-barman-restore.sh`, `apps/seerr/cnpg-backup.yaml`
in the lists of `scripts/set-backup-target.sh`, and `seerr` in the
namespace list of the `backup-verify` egress to source primaries in
`infrastructure/network-policies/80-backup-verify.yaml` (and in its
comment), because `backup-verify` is enforced. In the schedule table of
`docs/backups.md`, the row `00:00–01:10` becomes `00:00–01:20` with
`seerr-postgresql 01:20` appended, still before the 01:30
`immich-library-backup-local`. No restic repository: `settings.json` is rebuilt by the
Job, the vapid keys and session secret are regenerated (web-push
subscriptions and Seerr sessions are lost, which costs one sign-in), and
logs are in SigNoz. So `bootstrap/aws-backup/main.tf` does not change.

## Network

New file `infrastructure/network-policies/57-seerr.yaml` (in
`kustomization.yaml`), in audit (`enableDefaultDeny: false`) until task 6:

- `seerr` (`app.kubernetes.io/name: seerr`): ingress 5055 from
  `ingress` (the Gateway), `seerr-settings` and `postsync-smoke`, and from
  `host`;
  egress DNS, `seerr-postgresql` 5432, `theater` pods `radarr` 7878,
  `sonarr` 8989, `plex` 32400, and `world` 443 (plex.tv,
  api.themoviedb.org, image.tmdb.org, the GitHub version check).
- `seerr-settings`: egress DNS and `seerr` 5055.
- The database, backup and hook policies: copies of `mealie-postgres`,
  `mealie-postgres-backups`, `hook-jobs` and `postsync-smoke` of
  `50-mealie.yaml` with the names changed (CNPG operator, Barman to S3,
  the API server for the hook Jobs).
- `90-enforcement.yaml`: an `enforce-default-deny` switch for `seerr`,
  `false` in task 4, `true` in task 6.

`10-theater.yaml` gains ingress rules on `radarr` 7878, `sonarr` 8989 and
`plex` 32400 from `io.kubernetes.pod.namespace: seerr` with
`app.kubernetes.io/name: seerr` only (the settings Job calls only Seerr).
The flip in task 6
runs `scripts/netpol-observe.sh seerr --since 12h` first: no would-drop
flow, else no flip and the missing rule is added.

## Probe and SLO

- `platform/blackbox-exporter/probes/probes.yaml`, `public-https`:
  `https://wishlist.lilalala.com/api/v1/status?checkUpdateAvailable=false` (the relabeling gives
  `app="wishlist"`). The endpoint is unauthenticated in Seerr; it shows the version, which is public in the
  image tag anyway.
- `platform/kube-prometheus-stack/routes/slo.yaml`: `wishlist` in every
  `app=~` list (nine today, including `slo:sli_coverage:ratio_rate30d`) and an `slo:app:info{app: wishlist, namespace: seerr}`.
  `tests/prometheus/slo_test.yaml` gets a fast-burn case for `wishlist`.
- `docs/sre.md`: the row `wishlist | Seerr | 2` and `wishlist` in the tier 2
  RTO row. The existing burn alerts page as for every tier 2 app.

## Public surfaces

- `dashboard/internal/snapshot/shown.go`: `seerr|wishlist` added to the
  `hidden` pattern, with a test case in `snapshot_test.go` ("hidden live
  app" for `seerr` and `wishlist`). No change to `shown`.
- `techradar/internal/radar/model.go`: `seerr` added to `denied`, with a
  case in `model_test.go`.
- `docs/pentest/scope.yaml`: `wishlist.lilalala.com` in `public_hostnames`,
  in task 9 with the HTTPRoute: `scripts/published-hostnames.sh` prints it
  once the route renders, and repo-policy fails while the two differ.
- `docs/threat-model.md`: a boundary "request app": spoofing (a friend's
  plex.tv account; only shared accounts get a Seerr user), tampering (a
  request is a download on the public indexers, bounded by quota),
  information disclosure (Seerr's database holds each user's Plex token and
  email; backups in S3 with SSE-S3), denial of service (quota; the image
  proxy's cache off), elevation (Seerr's admin is the owner only; the Job's
  API key is in SOPS).
- The README Services table gets the row `Seerr | Requests | seerr |
  wishlist | Yes`.

## Docs

`docs/seerr.md` (what it is, sign-in, quotas and how to override one user,
the settings Job and its check, network options applying from the next
pod start, break-glass `kubectl -n seerr port-forward
svc/seerr 5055:5055` which still needs a Plex sign-in, the one-login
accepted risk, backups and restore); `docs/runbooks/add-a-person.md` (the
friend path: a line in the invitation list, the invite run, then the
Seerr address; removal: Plex share, Seerr user delete); `docs/theater.md` (Plex for friends, remote-stream cap,
requests arrive from Seerr); `.kiro/steering/product.md` and
`structure.md` (the services table, the app); area specs `media-home` and
`access-identity`.

## Operator steps

None is needed to build or run the app. To invite people the operator
gives his list: for each person the plex.tv email or username, relative or
friend, and the libraries if not `Movies` and `TV Shows`. No Keycloak
account is needed for Plex or Seerr. Without
the list, task 8 opens a `blocked` issue "Send the Plex invitations from
the operator's list" and the spec still closes.

## Error handling

| Operation | Failure | Recoverable? | Caller gets | Logged |
| --- | --- | --- | --- | --- |
| Seerr start | Database unreachable | Yes, pod restarts | Readiness fails; the Gateway answers 503 | Seerr error log, SigNoz |
| Seerr start | PVC not writable | No, fix the manifest | CrashLoop | Seerr error log; `KubePodCrashLooping` |
| Settings Job, bootstrap | `GET /settings/main` not 200 after `POST /auth/plex` | No | Job fails, sync fails | `seerr: bootstrap failed` |
| Settings Job, wait | Seerr not up in 5 min | Retried twice (`backoffLimit`) | Sync failed, auto-rollback after the guard | `seerr: not ready after 300 s` |
| Settings Job, bootstrap | plex.tv rejects the owner token (401) | No: reseal the token | Job fails, sync fails | `auth/plex: HTTP 401` |
| Settings Job, any call | HTTP 4xx/5xx | No for 4xx (a setting is wrong); 5xx retried by `backoffLimit` | Job fails | method, path, status; no body |
| Settings Job, libraries | `Movies`, `TV Shows` or `Anime` missing | No | Job fails | `plex: no library <title>` |
| Settings Job, managers | Profile `HD-Original` missing | No | Job fails | `radarr: no profile HD-Original` |
| Seerr sign-in | plex.tv down | Yes | Existing Seerr sessions work; new sign-ins fail with Seerr's error | Seerr warn log |
| Request | Manager unreachable | Seerr retries on its schedule | The request stays "approved", not sent | Seerr error log |
| Invite script | Invalid list | No, fix the list | Exit 2, nothing sent | stderr, line number |
| Invite script | Token missing or 401 | No | Exit 3, nothing sent | stderr |
| Invite script | One POST fails | Yes, rerun; sent ones are skipped as pending or known | Exit 1 after the others | `failed <invitee>: HTTP <n>` |
| Plex prefs | Preference id missing | No | `arr-import-lists` fails, sync fails | `plex: no preference WanPerUserStreamCount` |

## Input validation

- Invitation list: UTF-8 text, at most 20 data lines per run (a guard
  against a wrong file). Invitee required: an email matching
  `^[^@\s]+@[^@\s]+\.[^@\s]+$` or a username matching
  `^[A-Za-z0-9_.-]{1,64}$`. Libraries optional: comma-separated, each an
  exact title of the server (`Movies`, `TV Shows`, `Music`, `Home
  Videos`), no duplicates. A repeated invitee is an error. Any error exits
  2 before any request, naming the line number, not the invitee.
- `PLEX_TOKEN`: required, non-empty, no whitespace; else exit 3.
- Settings Job env: the four keys required and non-empty; else exit 1
  before any call.
- Seerr requests from users: validated by Seerr (TMDB ids, quota); the
  quota is enforced by Seerr's request route.

## Invariants

| Invariant | Owner | Why there |
| --- | --- | --- |
| Only shared plex.tv accounts get a Seerr user | Seerr (`checkUserAccess` against the owner's server) | Seerr is the only place that knows the plex.tv share |
| Seerr's port only from the Gateway and its Jobs | Cilium policy (enforced from task 6) | Nothing else in the cluster needs Seerr |
| No public route before user 1 | Task order and `tests/test_seerr.py` | Seerr makes the first Plex sign-in its admin |
| Settings match git | The PostSync Job, every sync | Argo CD cannot diff `settings.json` |
| `Home Videos` never in Seerr | The Job's library step | Seerr shows enabled libraries to all users |
| Existing Plex shares untouched | `plex-invite.py` (GET/POST only, skip known and pending) | The child account's label share has no API to restore its restriction profile |
| Download apps off public surfaces | Dashboard `hidden`, radar `denied`, empty `externalUrl` | Compiled checks refuse a name; the UI never links them |
| No invitee data in git | `*.local.*` git-ignore and gitleaks; the script's output not committed | Public repository |

## Testing

- Unit: `tests/test_plex_invite.py` (pytest, a fake opener): parsing and
  every validation error; dry run makes only GETs; `--apply` POST body and
  URL; skip of a known friend, a shared user, a Home user and a pending
  invitation (no POST); default and
  listed libraries; exit codes 0/1/2/3; no PUT or DELETE possible.
  `tests/test_seerr_settings.py` loads `settings.py` from the ConfigMap and
  runs it against a fake Seerr API that replaces whole objects on PUT and
  on agent POST, as Seerr does: the bootstrap branch (403, sign-in, then
  200) and the skip branch (200), a failed bootstrap (exit 1),
  idempotence (second run all `ok`), library enabling with and without
  `Home Videos`, full manager entries, every agent off, `mediaServerType`
  restored, no secret in output.
- Static: `tests/test_seerr.py` over `deploy/apps/seerr/`: image by
  digest, `API_KEY` from the Secret, no `seerr-sso` object, an HTTPRoute
  only with the settings Job and its backend `seerr:5055`,
  `readOnlyRootFilesystem`,
  PSA labels; Kyverno, kubeconform and repo policy in `ci`.
- Rules: promtool `slo_test.yaml` case for `wishlist`.
- Dashboard and radar: Go tests for the new hidden and denied terms.
- Integration, live (read-only checks in each task): the sync, the
  PostSync Jobs, the acceptance criteria's `curl` and API reads, the
  policy report, the netpol audit.
- Not automated: a friend's real sign-in and request. The operator or an
  agent with a test Plex account does it once in task 8; the pentest test
  user is not used (it is not shared on Plex).

## Edge cases

- A friend removed from Plex but with a live Seerr session: Seerr does not
  recheck the share; removal deletes the Seerr user (runbook).
- The owner token resealed after a Plex re-claim: update both
  `plex-token.sops.yaml` and `seerr.sops.yaml`; Seerr's stored owner token
  updates at the owner's next Plex sign-in.
- A request for a title already in Plex: Seerr shows it available (library
  sync) and refuses the request.
- Seerr's first sync with a restored database (DR): the Job finds a user,
  gets 200 on `GET /settings/main`, skips the bootstrap and rewrites the
  settings, `mediaServerType` included.
- A household member in `household` only, without a Plex share: refused by
  Seerr until shared; the household already has Plex access.
- The child account: a managed Home user has no plex.tv login of its own,
  so it cannot sign in to Seerr.

## Found on the way

- `GET https://plex.tv/api/v2/friends` with JSON accept returned a non-JSON
  body on 2026-11-30; the script uses the XML `api/users` and
  `shared_servers` endpoints instead. No issue: nothing in the repository
  calls v2 friends.
