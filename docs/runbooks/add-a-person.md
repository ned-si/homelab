# Add or remove a person

Give someone access to the household's services, or take it away. Most apps
log in through Keycloak (realm `homelab`) and create their own account on
the person's first login; access is decided by Keycloak groups. Plex and
Jellyfin are off SSO and keep their own accounts.

Preconditions:

- The Keycloak admin console,
  `https://keycloak-admin.tail32a1fc.ts.net/admin/master/console/` (tailnet, owner or admin device), as the master `admin`
  (password and OTP, [keycloak-otp.md](keycloak-otp.md)). Switch the realm
  selector to `homelab` for every step below.
- An admin account in each app you configure: the operator's account (group
  `admins`) or the app's local break-glass admin.
- For Plex: the server owner's plex.tv account. For Jellyfin: a Jellyfin
  administrator.
- For the Paperless household roles: a checkout of this repository with `sops` and the age key
  ([secrets.md](../secrets.md)).

## Who gets what

The groups come from `platform/keycloak/realm/access.conf`; a user in no
group can log in to no app ([architecture.md](../architecture.md#per-app-access)).

| Keycloak group | For | Apps |
| --- | --- | --- |
| `household` | the household members | Immich, Audiobookshelf, Calibre-Web, Mealie, Paperless, Home Assistant |
| `relatives` | relatives | Immich, Audiobookshelf, Calibre-Web, Mealie, Paperless |
| `friends` | friends | Immich, Audiobookshelf, Calibre-Web, Mealie, Paperless |
| `admins` | the operator | every app, plus OTP at every password login |
| `HomeAssistantAdmins` | Home Assistant administrators | Home Assistant, as an administrator |
| `TheaterAdmins` | the *arr admin UIs | `https://theater.lilalala.com/arr/<app>` |
| `ArgoCDAdmins` | Argo CD | `https://argo.lilalala.com` |
| none | Plex, Seerr and Jellyfin only | their own accounts, see [Plex](#9-plex) and [Jellyfin](#10-jellyfin); Seerr takes the Plex account |

Every friend and relative also joins one subgroup of their group
(`platform/keycloak/realm/groups.conf`). A subgroup is a label: it opens
no app and changes no app; the top-level group does that
([decisions.md](../decisions.md#keycloak-subgroups-are-labels)).

| Subgroup | For |
| --- | --- |
| `friends/amicale` | friends from the amicale |
| `friends/band` | band members |
| `friends/misc` | other friends |
| `relatives/peru` | relatives in Peru |
| `relatives/switzerland` | relatives in Switzerland |
| `relatives/switzerland/cousins` | the younger cousins; a direct member of `relatives` and of `cousins`, not of `switzerland` |

A person in a subgroup only, without the top-level group, passes
Keycloak's own check but gets a 403 at the portal, whose proxy reads the
group names in the token. Always join both.

Opening an app outside your groups shows Keycloak's "Access denied" page
and counts as a failed login for brute-force detection: after 10 failures
the account waits 60 s, then longer (`sessions.conf`). Tell the person which
apps they have.

## Add a person

### 1. Create the Keycloak user

1. Users, Add user:
   - Username: lower case, no spaces, stable. Calibre-Web names its account
     after it and Audiobookshelf matches existing accounts by it.
   - Email: required. Immich, Mealie and Paperless key their accounts on it.
   - First name, Last name: what the apps display.
   - Email verified: On. The admin sets every address; Mealie is configured
     for that (`OIDC_REQUIRES_EMAIL_VERIFICATION=false`).
   - Required user actions: leave empty.
   - Join groups: `household`, `relatives` or `friends`, as in the table
     above. A friend or relative also joins their subgroup, the deepest
     one (`friends/band`, `relatives/switzerland/cousins`): Join groups
     shows the top-level groups, and the arrow next to `friends` or
     `relatives` opens its subgroups. A future Home Assistant
     administrator also joins `HomeAssistantAdmins` now, before their
     first Home Assistant login ([step 8](#8-home-assistant)).
   - Create.
2. Credentials, Set password: a temporary password, Temporary On. Keycloak
   adds the required action Update Password, so the person picks their own at
   the first login. Give them the temporary password in person or through the
   password manager, never by plain email.

   Or by e-mail, when the person is not at hand: Credentials, Credential
   reset, Reset actions Update Password, Expires in 72 hours, Send email.
   Keycloak sends it from `homelab@nedsi.io` through Proton (`platform.conf`
   `smtp`); the person sets their password from the link. A missed link:
   send it again.

   The homelab never sends verification e-mails (`verifyEmail` off and the
   required action Verify Email disabled, applied by the
   keycloak-realm-settings Job): the only automated mails are a password
   reset the operator triggers and the one a person asks for with "Forgot
   Password?" on the sign-in page (`resetPasswordAllowed`, `sessions.conf`).
3. OTP: only members of `admins` need it. They get the realm role
   `mfa-required` and Keycloak asks them to set up an authenticator after the
   password (required action `CONFIGURE_TOTP`, `platform.conf`
   `mfa_groups=admins`). Do not add Configure OTP for anyone else; they can
   turn it on themselves in the account console (Account security, Signing
   in). Enrolment and a lost phone: [keycloak-otp.md](keycloak-otp.md).

Expected: Users, the user, Groups lists the groups you picked, for a
friend both paths (`/friends` and `/friends/band`); Details shows Enabled
On and Email verified On. Only one path for a friend or relative: Join
group and add the missing one.

Language: the login pages and Keycloak's e-mails (reset password, execute
actions) follow the user's language (attribute `locale`).
A user without one gets French (`platform.conf` `default_locale=fr`); the
realm also offers Spanish and English (`locales`). Spanish is set per user
for those who need it. E-mails sent from the admin console follow the
user's language, not the admin's browser. To change it:

- The person: the language selector on the login page, or the account
  console (`https://auth.lilalala.com/realms/homelab/account/`), Personal
  info, the language field. Either stores it on their user.
- The admin: Users, the user, Details, the language field (user attribute
  `locale`: `fr`, `es` or `en`), Save. Empty it to go back to the
  default.

Check with the person: they open
`https://auth.lilalala.com/realms/homelab/account/`, log in with the
temporary password and set a new one. Expected: the account console with
their name.

#### With the Admin API

For agents and scripts: sub-step 1 (the user and both groups) through the
Admin API, with `kubectl` to the cluster (LAN or tailnet), `curl` and
`jq`, on the `homelab` client `onboarding` (client credentials), which
can manage users and group membership of `homelab` and nothing else
(`platform.conf` `onboarding_client`). An
agent never sets a password and never sends an e-mail (no
`execute-actions-email`, no `send-verify-email`): sub-step 2 stays with
the operator in the console. The person's name and address go from the
operator's local file into the request only, never into chat, a file in
git, an issue, a pull request or a log.

1. Port-forward and a token per request (the tokens are short-lived). The secret goes from `kubectl` to `curl`'s standard
   input and the token reaches `curl` as a header file, so neither is
   ever in a variable, an argument or the output:

   ```sh
   kubectl -n keycloak port-forward svc/keycloak-http 18080:8080 >/tmp/kc-pf.log 2>&1 &
   PF=$!
   R=http://localhost:18080/admin/realms/homelab
   kc_token() {
     kubectl -n keycloak get secret keycloak-onboarding -o jsonpath='{.data.ONBOARDING_CLIENT_SECRET}' |
       base64 -d |
       curl -sS -m 10 -d grant_type=client_credentials -d client_id=onboarding \
         --data-urlencode client_secret@- \
         http://localhost:18080/realms/homelab/protocol/openid-connect/token |
       jq -r .access_token
   }
   api() { curl -sS -m 10 -H @<(printf 'Authorization: Bearer %s\n' "$(kc_token)") "$@"; }
   api "$R" | jq -r .realm
   ```

   Expected: `homelab`. `null` or an error: wait for the port-forward
   (`cat /tmp/kc-pf.log`) and run the last line again.
2. The ids of the top-level group and of the deepest subgroup:

   ```sh
   TOP=friends SUB=friends/band
   TOP_ID=$(api "$R/group-by-path/$TOP" | jq -r .id)
   SUB_ID=$(api "$R/group-by-path/$SUB" | jq -r .id)
   echo "$TOP_ID $SUB_ID"
   ```

   Expected: two UUIDs. `null`: the path is not in the realm; the
   subgroups are the lines of `groups.conf`, and the top-level group is
   the first part of the path.
3. Create the user. The operator writes the person's details to `person.local.json` in the
   root of the main checkout (git-ignored by `*.local.*`), mode 600. The
   agent runs these steps from there, passes the file to `curl` and
   never prints it:

   ```json
   {"username": "<username>", "email": "<email>", "firstName": "<first name>", "lastName": "<last name>",
    "enabled": true, "emailVerified": true, "attributes": {"locale": ["fr"]}}
   ```

   For a person who already has a user, the file holds
   `{"username": "<username>"}` only: skip the second line below.
   `locale` is `fr`, `es` or `en` ([Language](#1-create-the-keycloak-user)).

   ```sh
   F=person.local.json
   api -X POST "$R/users" -H 'Content-Type: application/json' -o /dev/null -w '%{http_code}\n' --data @"$F"
   ```

   Expected: `201`. `409`: the username or e-mail exists; look the person
   up in step 4 instead. `400`: a field is missing (the user profile
   requires `email`, `firstName` and `lastName`).
4. The user's id:

   ```sh
   USER_ID=$(api "$R/users?username=$(jq -r .username "$F")&exact=true" | jq -r '.[0].id')
   echo "$USER_ID"
   ```

   Expected: one UUID. `null`: no user has that username.
5. Join both groups:

   ```sh
   api -X PUT "$R/users/$USER_ID/groups/$TOP_ID" -o /dev/null -w '%{http_code}\n'
   api -X PUT "$R/users/$USER_ID/groups/$SUB_ID" -o /dev/null -w '%{http_code}\n'
   ```

   Expected: `204` twice. To move a person to another subgroup: step 2
   with the old subgroup as `SUB`, then
   `api -X DELETE "$R/users/$USER_ID/groups/$SUB_ID" -o /dev/null -w '%{http_code}\n'`
   (`204`), step 2 again with the new `SUB`, then the second line above.
6. Read back. This is the safeguard: nothing else checks it in time. The
   Job's `WARN group /<path>: <n> member(s) not in /<top-level>` shows
   only in its log, at the next Keycloak sync, and no alert fires on it.

   ```sh
   api "$R/users/$USER_ID/groups" | jq -r '.[].path' | sort
   ```

   Expected: exactly the two paths, for example `/friends` and
   `/friends/band` (a cousin: `/relatives` and
   `/relatives/switzerland/cousins`). One missing: run step 5 again.
7. Clean up:

   ```sh
   kill "$PF"; rm "$F"; unset PF R F TOP SUB TOP_ID SUB_ID USER_ID; unset -f kc_token api
   ```

   Expected: no output; `person.local.json` is gone.

The operator then gives the temporary password or sends the reset
e-mail (sub-step 2) in the console, and the person continues with step 2.

### 2. First login in each app

The person logs in once to each app they will use, in a browser or the
mobile app. That login creates their account; the per-app settings below
need it to exist. Audiobookshelf and Calibre-Web work at that first login:
every library, read and download. Immich albums cannot be shared with the
person before that login, because their Immich account does not exist yet.

| App | Address | Mobile app |
| --- | --- | --- |
| Immich | `https://media.lilalala.com` | Immich: server `https://media.lilalala.com`, the OAuth login button |
| Mealie | `https://cook.lilalala.com` | the web app |
| Paperless | `https://archive.lilalala.com` | the web app |
| Audiobookshelf | `https://audiobooks.lilalala.com`, "Login with Keycloak" | Audiobookshelf (Android; the iOS app is a full TestFlight beta): server `https://audiobooks.lilalala.com`, "Login with Keycloak". Third-party apps cannot do OpenID: the server allows only `audiobookshelf://oauth` |
| Calibre-Web | `https://read.lilalala.com`, the OAuth login button | the web app; OPDS and KOReader sync need a local password, which SSO accounts lack, and Kobo sync is off |
| Home Assistant | `https://home.lilalala.com` | Home Assistant Companion: server `https://home.lilalala.com`, then the device code at `/auth/oidc/device` in a browser |

Immich, Mealie, Paperless and Home Assistant send the browser straight to
Keycloak. If Keycloak shows "Access denied", the user is not in a group that
the app's line in `access.conf` lists: fix the groups (step 1).

### 3. Immich

Configured in the SOPS Secret `immich-config`
(`apps/secrets/immich-config.sops.yaml.example` shows the structure): OAuth
with `autoLaunch` and `autoRegister` on. The first login creates a normal
(non-admin) user with the Keycloak email and name. If an Immich account with
that email already exists and is not linked to another login, the first
login is attached to it. Administration, Settings is read-only because the
config comes from the file; per-user settings are not.

1. Storage quota: Administration, Users, the user, Edit user, Quota size in
   GiB. Empty means unlimited, the default for new accounts here: the config
   sets no `defaultStorageQuota` and the realm sends no `immich_quota` claim.
   Every library shares the `immich-data` volume (2 TiB), so a quota keeps
   one phone's backup from filling it. Leave Storage label empty: applying a
   label moves files on the library volume.

   Expected: Administration, Users shows the quota next to the user.
2. Partner sharing (one person's whole library visible to another): each
   person, in their own account, Account settings, Partner sharing, Add
   partner, picks the other user. It works in one direction; for both, each
   adds the other. The partner then sees them under Sharing and can turn on
   "Show in timeline".
3. Shared albums: once the person has logged in to Immich, the album's
   owner opens it, Share, and picks users. Each
   invited user is an Editor (can add photos) or a Viewer. For someone
   without an account, Share, Create link instead, with an expiry and
   optionally a password; the link opens without a login.

### 4. Paperless

Paperless creates the account on the first login and puts it into
`members`: the person gets their own, empty space and can upload at once.
Nothing to add to the member list, except for the household roles: for
those, follow [paperless.md, Add a person](../paperless.md#add-a-person)
(their email goes into `readers` or `editors` in
`apps/secrets/paperless-config.sops.yaml`, through a pull request).

Expected: the next `paperless-apply` log counts one more account in
`group members: <n> account(s)`; for a household role, `group readers: <n>
listed account(s) found` and the person sees the editor's documents.

### 5. Mealie

`apps/mealie/deployment.yaml`: OIDC on, `OIDC_AUTO_REDIRECT=true`,
`ALLOW_SIGNUP=false`. `ALLOW_SIGNUP` closes only the local registration form;
the first Keycloak login creates the user in Mealie's default group, where
the recipes are shared, and in the Mealie household `Guests`
(`DEFAULT_HOUSEHOLD`). Meal plans, shopping lists and cookbooks are per
Mealie household, so within the hour the CronJob `mealie-households`
(`apps/mealie/households.yaml`) moves every user of `Guests` into a
household of their own, `Guest <first part of the user id>`: their plans
and lists are private to them. No `OIDC_ADMIN_GROUP` is set, so admin rights
are given in Mealie by an admin.

- A relative or a friend: no Mealie step.
- A household member: after their first login, as a Mealie admin, Admin
  settings, Users, the user, Household: `Family`, Save. The empty
  `Guest <id>` household left behind can be deleted in Admin settings,
  Households.

The `Guests` household must exist (Admin settings, Households): if
`DEFAULT_HOUSEHOLD` names a missing one, the first login of every new user
fails ([mealie#6379](https://github.com/mealie-recipes/mealie/issues/6379)).

Expected: Admin settings, Users lists the person, in their own household
(or `Family`); the last `mealie-households` log says `0 user(s) moved`.

### 6. Audiobookshelf

OpenID settings live in the app's database ([books.md](../books.md#login)):
auto register on, existing accounts matched by username, the local login
kept for the `root` break-glass account. The first login creates an account
of type `user` with every library (Audiobooks, Podcasts) and downloads on:
no step.

Expected: right after their first login, the person sees both libraries
and can download.

### 7. Calibre-Web

Login type "Use OAuth", generic provider, settings in its database
([books.md](../books.md#login)). The first login creates an account named
after the Keycloak username (an existing account is matched by name, then by
email). The default role, set in `apps/books/calibre-web.yaml`, gives the
new account the eBook viewer and downloads, no admin or upload: no step.
"Allow Editing Public Shelves", if they share shelves, is ticked by an
admin in Admin, Users, the user.

Expected: right after their first login, the person can open and download
a book.

### 8. Home Assistant

`apps/home/config/configuration.yaml`, `auth_oidc` (hass-oidc-auth): the
login page redirects to Keycloak, and the first login creates a normal user.
Members of the Keycloak group `HomeAssistantAdmins` become administrators;
add the person to that group in step 1 only if they should change the setup.
`hass-oidc-auth` sets the admin role only when it creates the user, so the
group must be joined before their first Home Assistant login; later, change
it in Home Assistant (Settings, People).

Expected: Settings, People, Users (advanced mode on) lists the user.

### 9. Plex

Plex is off SSO: its TV apps cannot do a Keycloak login. People use their
own plex.tv account (or a managed user), and the server owner grants access
at `https://app.plex.tv`. The server publishes itself at
`https://theater.lilalala.com` (Settings, Network, Custom server access URLs).

Pick one:

- A friend or relative with their own Plex account: a line in the
  invitation list, then `scripts/plex-invite.py` (below). They accept the
  invitation at plex.tv. Then send them `https://wishlist.lilalala.com`:
  they sign in there with the same plex.tv account to ask for films and
  series ([seerr.md](../seerr.md)).
- A child: Settings, Plex Home, add a managed user: a name, a restriction
  profile (Younger Kid, Older Kid or Teen), the libraries, and optionally a
  PIN. A managed user has no email and no password; the home's apps switch
  to it with Switch User. Inviting an existing regular account into the Plex
  Home needs Plex Pass, and so do custom restrictions
  ([Plex Home](https://support.plex.tv/articles/204234313-example-plex-home-setup/)).
  A child whose share is the French libraries with the label filter
  ([theater.md](../theater.md#french-libraries)) also joins
  `household/kids` in step 1, so the portal shows what is available to
  them next to the full counts.

Invitations go through `scripts/plex-invite.py`, from the list
`plex-invites.local.tsv` in the root of the main checkout (git-ignored by
`*.local.*`). One person per line: their plex.tv email or Plex username,
then optionally a tab and the libraries, comma-separated; `#` starts a
comment. Without libraries the person gets `Movies` and `TV Shows`; `Home
Videos` and `Music` only when the line names them. The full format is in
`scripts/plex-invite.py --help`.

```sh
export PLEX_TOKEN=$(sops -d --extract '["stringData"]["PLEX_TOKEN"]' apps/secrets/plex-token.sops.yaml)
scripts/plex-invite.py plex-invites.local.tsv           # dry run: prints "would invite"
scripts/plex-invite.py --apply plex-invites.local.tsv   # sends the invitations
unset PLEX_TOKEN
```

The script turns off downloads (sync), camera upload and channels for each
invitation, and skips anyone plex.tv already knows for the server (a
friend, a shared user, a Plex Home user) or with a pending invitation: it
never changes or removes an existing share, so the managed child account's
label filter stays as it is. A rerun after a failed invitation sends only
the missing ones. Its output names people: keep it on the Mac, out of
issues and pull requests.

Remote playback: since 2025-04-29, playing personal videos away from the
server's network needs a Plex Pass on the server owner's account or a Remote
Watch Pass on the viewer's
([Plex](https://support.plex.tv/articles/requirements-for-remote-playback-of-personal-media/)).
On the home network it stays free.

TV apps: install Plex, choose Sign in, and enter the code shown at
`https://plex.tv/link` while logged in as the person (for a managed user, as
the home's owner, then Switch User on the TV).

The Plex watchlist import in Sonarr and Radarr reads only the server owner's
watchlist ([theater.md](../theater.md#plex-watchlist)); a friend's watchlist
starts no download.

Expected: the person's apps list the server and the shared libraries.

### 10. Jellyfin

Jellyfin at `https://cinema.lilalala.com` keeps local accounts: SSO for it
waits on #730.

1. As a Jellyfin administrator: Dashboard, Users, Add user. A name and a
   password; "Enable access to all libraries" or pick the libraries;
   Create.
2. For a child: the user's Parental control tab, Maximum allowed parental
   rating, Save.
3. Leave "Allow this user to manage the server" off.

Apps: server address `https://cinema.lilalala.com`. On a TV, choose Quick
Connect (on, [architecture.md](../architecture.md#sessions)): the TV shows a
code, and the person enters it on their phone, logged in to Jellyfin, under
Settings, Quick Connect.

Expected: the person logs in and sees the libraries you picked.

## Open an app to more people

The gate maps groups only, so an app cannot be opened to one person.

1. Add a group to the app's line in `platform/keycloak/realm/access.conf`:
   an existing audience group, or a new one named for its members (for
   example `neighbours`) when the audience is different. Describe a new
   group in the file's header. Open a pull request and merge. Only
   top-level groups go there: `apply.sh`'s static check, run in CI by
   `tests/bash/test_keycloak_realm.sh`, rejects a subgroup path or leaf
   name, and a rule for one subgroup, such as the cousins, needs its own
   spec ([decisions.md](../decisions.md#keycloak-subgroups-are-labels)).
2. After the sync, the `keycloak-realm-settings` log shows
   `ok   client <client> access groups=<groups, sorted>` with the group, and
   `creating group` for a new one.
3. Add the people to the group (Users, the user, Groups, Join group).

Expected: the person logs in to the app; the other apps are unchanged.

## Remove a person

Keycloak access and app sessions are separate. Taking the groups away stops
every new SSO login at once, but app sessions last long (Immich tokens do
not expire, Mealie and Paperless keep a session for a year,
[architecture.md](../architecture.md#sessions)), so each app account is
removed in the app too.

1. Keycloak: Users, the user, Groups: leave every group, the subgroup
   too (Direct membership lists both). Sessions: Sign out. Details:
   Enabled Off, Save.

   Expected: a login to any app shows "Access denied" or "Account is
   disabled".
2. In each app the person used:

   | App | Where | What goes with it |
   | --- | --- | --- |
   | Immich | Administration, Users, the user's menu, Delete user | The account is disabled at once; its photos, videos and albums are deleted after 7 days (Immich's default delay). Copy anything others want to keep first: a shared album shows another person's photos but does not copy them |
   | Paperless | as `nedsi-admin`, Settings, Users & Groups, the account, Active off ([paperless.md](../paperless.md#remove-a-person)); for a household role, also its member-list entry | The session ends at once; their documents stay, owned by them |
   | Mealie | Admin settings, Users, delete | Their account |
   | Audiobookshelf | Settings, Users, delete | Their progress and bookmarks |
   | Calibre-Web | Admin, Users, the user, Delete User | Their shelves and reading state; the library stays |
   | Home Assistant | Settings, People, Users (advanced mode on), the user, Delete; their phone under Settings, Devices & services, Mobile App | Their login tokens and the phone's device |
   | Plex | `https://app.plex.tv`, Settings, Manage Library Access (or Plex Home), the user, remove | Their access to the server; their plex.tv account stays theirs |
   | Seerr | after Plex: `https://wishlist.lilalala.com`, Users, the user, Delete ([seerr.md](../seerr.md#remove-a-person)) | Their Seerr account and its sessions; Seerr does not recheck the Plex share of a live session |
   | Jellyfin | Dashboard, Users, the user, Delete; check Dashboard, Devices | Their account and devices |

3. A tailnet device of theirs, if any: remove it
   ([remote-access.md](../remote-access.md#revoke-a-device)).
4. Delete the Keycloak user (Users, the user, Delete) only after step 2.
   Calibre-Web and Audiobookshelf match accounts by username, and Immich,
   Mealie and Paperless by email: a new Keycloak user with the same username
   or email would take over an app account that is still there.

## Rollback

- A person added by mistake: remove them as above.
- Groups taken away by mistake: join them again; new logins work at once.
- An Immich user deleted by mistake: Administration, Users, Restore, within
  the 7 days. Every other app deletion is final; restoring one means
  restoring that app's backup ([backups.md](../backups.md)).
