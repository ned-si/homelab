# Seerr

[Seerr](https://github.com/seerr-team/seerr) (MIT) is the request app: a
person with a Plex share asks for a film or a series at
`https://wishlist.lilalala.com`, and the film and series managers in
`theater` download it. Namespace `seerr`, manifests in `apps/seerr/`, Argo
CD Application `seerr`, image `ghcr.io/seerr-team/seerr` by digest
(Renovate updates it).

| What | Value |
| --- | --- |
| Address | `https://wishlist.lilalala.com`, public on the shared Gateway, no Keycloak gate |
| Sign-in | "Sign in with Plex" only; plex.tv accounts the Plex server is shared with |
| Approval | automatic, within the quota |
| Quota | 3 films and 3 seasons per rolling 7 days per user; the owner has none |
| Libraries | `Movies`, `TV Shows`, `Anime`; never `Home Videos` or `Music` |
| Language | English by default; each user can pick another in their profile |
| Database | CloudNativePG `seerr-postgresql`, WAL and a daily base backup to S3 |
| SLO | 99.5% over 30 days, tier 2, app `wishlist` ([sre.md](sre.md)) |

## Sign-in

Seerr has one login, its own Plex sign-in. Local (email and password),
Jellyfin and Emby sign-ins are off. A plex.tv account gets in only if the
Plex server is shared with it; at its first sign-in Seerr creates its user
with the defaults below. A Keycloak account plays no part. So a friend
needs two things: a Plex share
([add-a-person, Plex](runbooks/add-a-person.md#9-plex)) and this address.

The owner is Seerr's user 1, the admin. Seerr makes the first Plex sign-in
its admin, so the settings Job creates user 1 from the owner's Plex token
before anyone else can sign in, and `tests/test_seerr.py` fails if an
HTTPRoute renders without the Job.

No Keycloak gate in front of Seerr is an accepted risk:
[decisions.md](decisions.md#seerr-one-plex-login-an-accepted-risk). The
threat model has the boundary:
[threat-model.md](threat-model.md#internet-to-the-request-app-wishlistlilalalacom-on-the-gateway).

## Requests and quotas

New users get "Request" and "Auto-approve" and nothing else
(`defaultPermissions` 160): no 4K, no advanced requests, no watchlist
auto-requests, no view of other users' requests. An approved film goes to
the film manager on `HD-Original` with minimum availability "released"; a
series goes to the series manager on `HD-Original` with season folders.
The managers search with the indexers as they are
([theater.md](theater.md#indexers)).

The Job sets only defaults, which Seerr applies to new users, so a change
to one user stays. As the owner, in Seerr:

- Another quota for one user: Users, the user, Edit Settings, General:
  tick Enable Override next to Movie Request Limit or Series Request
  Limit, set the limit and the days, Save.
- One user may choose the profile, for example the French children's
  version `HD-Kids-FR`: Users, the user, Edit Settings, Permissions:
  Advanced Requests, Save. Without it Seerr drops a request's profile and
  folder, so everyone else gets `HD-Original`.
- No auto-approve for one user: the same page, Auto-Approve off. Their
  requests then wait for the owner under Requests.

A request never changes a title the managers already have with a file.

## Settings as code

The PostSync Job `seerr-settings` (`apps/seerr/settings.yaml`) writes
Seerr's settings on every sync of `seerr`: the Plex server and libraries,
the two managers, sign-in, default permissions and quotas, locale and
regions, the application URL, the network options, and every notification
agent off. Each section writes only when it differs. A change made in
Seerr's Settings pages to one of these is overwritten at the next sync;
change `settings.yaml` instead.

Check it:

```sh
kubectl -n seerr logs job/seerr-settings
```

Expected: one line per section, `seerr: bootstrap ok` to
`seerr: initialize ok`; `updated` instead of `ok` where the sync changed
something.

Seerr reads the network options (`trustProxy` on, CSRF protection off)
only at start: a change applies from the next pod start, the next image
bump or node rollout. CSRF protection stays off because it blocks the
Job's API writes and plain-HTTP access through a port-forward; the session
cookie is `SameSite=Lax`.

## Break-glass

When the public name is down, from the tailnet:

```sh
kubectl -n seerr port-forward svc/seerr 5055:5055
```

Open `http://localhost:5055` and sign in with Plex as usual; there is no
other login.

## Backups and restore

- `seerr-postgresql` (users, requests, quotas): WAL archiving and the
  ScheduledBackup `seerr-postgresql-daily` at 01:20 UTC to S3, the PreSync
  backup guard, and the weekly restore test in `backup-verify`
  ([backups.md](backups.md#databases)). Restore:
  [backups.md](backups.md#restore-a-postgres-cluster-from-s3).
- The config volume `seerr-config` has no backup: the Job rewrites
  `settings.json`. A rebuild loses Seerr's sessions and web-push
  subscriptions, which costs each user one sign-in.

## Remove a person

Remove their Plex share first, then delete their Seerr user (Users, the
user, Delete): Seerr does not recheck the share of a live session
([add-a-person, Remove a person](runbooks/add-a-person.md#remove-a-person)).

## Why it is like this

- Seerr over Overseerr: Overseerr is archived and Jellyseerr merged into
  Seerr.
- Plex sign-in only, without a Keycloak gate: one account and one login
  for a friend. A gate would add a second login, because Seerr can neither
  trust a proxy header nor speak OIDC; a Plex-to-OIDC bridge and a fork
  were rejected too ([decisions.md](decisions.md#seerr-one-plex-login-an-accepted-risk)).
- Auto-approval with a quota over approval by the owner: no human gate,
  and no notification channel besides the paging one. The quota bounds
  the NAS growth and the indexer load.
- English by default: in French, Seerr translates the film and series
  titles too ([decisions.md](decisions.md#seerr-in-english)).
- No notifications: no new credential, and the paging channel stays for
  alerts that need a person.
- Seerr is hidden from the public dashboard and the tech radar, and its
  manager settings have no external URL: it would reveal the download
  stack.
