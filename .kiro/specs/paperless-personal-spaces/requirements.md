---
kind: change
status: done
created: 2026-12-03
closed: 2026-12-03
issue: 2094
---
# Requirements: paperless-personal-spaces

## Introduction

Paperless-ngx at `https://archive.lilalala.com` is for the household only.
Keycloak admits the groups `admins` and `household`
(`platform/keycloak/realm/access.conf`). Inside Paperless one editor, the
operator, owns every document, and the group `readers`, his partner, reads
them unless they carry the tag `private`
([paperless-documents](../paperless-documents/) Requirement 6,
[household-access-groups](../household-access-groups/) Requirement 3).

On 2026-12-02 the operator decided to open Paperless to relatives and
friends, each with their own space. A person's documents are private to
them by default and shared only if they choose. The household rule stays:
the operator edits his own documents, his partner reads them by default,
and the `private` tag hides one. This replaces the household-only decision
of 2026-11-04.

Read-only check of the live app on 2026-12-03 (Paperless 3.5.1):

- A new Keycloak account gets no Paperless group and no permission. It
  sees an empty dashboard and cannot upload. That holds for the partner
  too, once she logs in.
- Sharing does not look at the owner. The workflow `share` gives
  `readers` view on every web or API upload. The nightly run gives
  `readers` view on every document without `private` and on every
  correspondent. If the gate opened today, the partner could read every
  relative's and friend's documents and correspondents.
- Paperless holds 3 documents and 4 correspondents, all owned by the
  operator. None is in the trash or tagged `private`. The 14 tags, 11
  document types and 5 saved views have no owner.

This spec gives every account a private space, makes the household share
look at the owner, decides which parts of the taxonomy are shared, opens
the gate to relatives and friends, and records the new decision.

Non-goals are listed under [Out of scope](#out-of-scope).

## Glossary

- **Account**: a Paperless user. Keycloak logins create them on first
  login. `consumer` (id 1) and `AnonymousUser` are internal to Paperless.
  The API does not list them, and they are never deleted.
- **Exempt accounts**: `nedsi-admin` (break-glass superuser), `automation`
  (superuser, the configuration Jobs) and `canary` (the ingest canary).
  No group rule applies to them.
- **Member**: any other account. Members are in the Paperless group
  `members`.
- **Owner**: the account a document or correspondent belongs to. An
  upload belongs to its uploader.
- **Share**: a view or change grant, on one document or correspondent, to
  another account or a group. Only the owner sets it.
- **Household rule**: documents owned by a member of `editors` (the
  operator) are viewable by the group `readers` (his partner), except those
  tagged `private`.
- **Shared taxonomy**: the document types, tags, custom fields and saved
  views defined in `apps/paperless/config/paperless.json`. They have no
  owner and every member can read them.

## Requirements

### Requirement 1: Household, relatives and friends can log in

**User story:** As a relative or a friend, I want to sign in to Paperless
with my usual account, so I can keep my own papers there.

#### Acceptance criteria

1. THE Keycloak gate of the client `paperless` SHALL admit the groups
   `admins`, `household`, `relatives` and `friends`. Any other user SHALL
   get Keycloak's "Access denied". (test: the `keycloak-realm-settings`
   log lists the four groups for `paperless`)
2. THE household portal SHALL show the Paperless tile to the same four
   groups. (test: the portal's catalogue test, which compares it with
   `access.conf`, and the `page-friends-*` golden files)
3. Login SHALL stay Keycloak only. Mail import, the consume folder and the
   OCR languages (`fra+eng+spa+deu`) SHALL stay as they are. The web app
   and the API SHALL stay the only ways in.

### Requirement 2: Every member has a private space

**User story:** As a member, I want my documents visible to me only, so I
can file private papers next to people I know.

#### Acceptance criteria

1. EVERY account created by a Keycloak login SHALL be in the group
   `members` from its first login. EVERY run of the configuration Job
   (PostSync and nightly) SHALL put every account except the exempt ones
   into `members`, and SHALL take the exempt accounts out of it. (test:
   `apply.py` unit tests)
2. `members` SHALL be able to: upload; view, change and delete documents
   and notes they have rights on; add, view, change and delete their own
   correspondents; view the shared taxonomy; keep their own UI settings;
   list accounts and groups to share with. IT SHALL hold no other
   permission, and no file-task permission in particular: Paperless shows
   unowned tasks to every account that may view tasks, and the unowned
   upload tasks carry other people's file names. Its permissions SHALL be
   a subset of an allow-list in `apply.py`, and a configuration outside
   the allow-list SHALL fail before any change. (test: `apply.py` unit
   tests, and the live check: B gets 403 on `/api/tasks/`)
3. WHEN a member uploads a document, THE document SHALL be owned by that
   member. No other account except the superusers SHALL be able to read,
   find, download or change it until the owner shares it. (test: the live
   check of Requirement 7, cases A to B and A to R)
4. WHEN a member creates a correspondent, THE correspondent SHALL be owned
   by that member and visible to no other member, except under
   Requirement 4.3. (test: the live check)
5. THE member list in SOPS (`paperless-config`) SHALL NOT name the group
   `members`. Membership of `members` is not a list. (test: `apply.py`
   unit tests)

### Requirement 3: Sharing is the owner's choice

**User story:** As a member, I want to share one document with one
person, and to take the share back.

#### Acceptance criteria

1. THE owner of a document or correspondent SHALL be able to grant view or
   change to named accounts or to a group, and to remove the grant,
   through the object's permissions dialog or the API. (test: the live
   check, share and unshare)
2. No automated pass SHALL add or remove a share on a document or a
   correspondent whose owner is not in `editors`. The exception is the
   `private` workflow, which removes the `readers` grants from any document
   tagged `private`. (test: `apply.py` unit tests)
3. Members SHALL NOT be able to create share links. Share links are
   anonymous public URLs, outside Keycloak. (test: the live check, a share
   link request is refused)

### Requirement 4: The household rule stays

**User story:** As the operator, I want my partner to keep reading my
documents by default, and nobody else's unless they share them.

#### Acceptance criteria

1. FOR every document owned by a member of `editors`, THE nightly run
   SHALL give `readers` view if and only if the document has no `private`
   tag. A new upload by the operator becomes readable by `readers` at the
   next nightly run (04:40 UTC). The owner can share it at once through
   the permissions dialog. (test: `apply.py` unit tests)
2. WHEN a document gets the tag `private`, THE `readers` view and change
   SHALL be removed at once (the workflow `private`, unchanged).
3. FOR every correspondent owned by a member of `editors`, THE nightly run
   SHALL give `readers` view. Other correspondents SHALL NOT be touched.
   (test: `apply.py` unit tests)
4. THE workflow `share` SHALL be disabled. It cannot filter on the owner.
   (test: `paperless.json` and the PostSync log)
5. THE partner SHALL be in `members` like everyone, so she can upload
   documents of her own. They are private to her by default.

### Requirement 5: Shared taxonomy, personal correspondents

**User story:** As a member, I want the same types and tags as everyone,
so matching works for me, and my own list of who writes to me.

#### Acceptance criteria

1. THE document types, tags, custom fields and saved views SHALL stay
   defined in git, without an owner, readable by every member and
   changeable by none. Matching on them SHALL work on every member's
   uploads. (test: the live check's upload gets the matched type and tags
   of its text)
2. Correspondents SHALL be per owner and SHALL never be in git.
3. THE `Retain until` recomputation and the workflows `tax-relevant` and
   `private` SHALL apply to every document, whoever owns it.

### Requirement 6: Every document and correspondent has an owner

**User story:** As the operator, I want to know when an object has lost its
owner, because Paperless then shows it to every account, and any member
can change it and take it.

#### Acceptance criteria

1. THE nightly run SHALL count the documents and the correspondents that
   have no owner. It SHALL log the two counts only (no names, titles or
   ids). WHEN either count is above 0, IT SHALL finish every other pass
   and then exit non-zero. (test: `apply.py` unit tests)
2. THE nightly run SHALL NOT change such an object. Only a person can tell
   who its owner should be.

### Requirement 7: The isolation is proven on the live app

**User story:** As the operator, I want proof that one member cannot see
another member's documents before relatives and friends get in.

#### Acceptance criteria

1. BEFORE the gate opens (Requirement 1.1), a live check through the
   Paperless REST API SHALL use three throwaway accounts: A and B in
   `members`, R in `members` and `readers`. IT SHALL prove the case table
   of the [design](design.md#the-live-check) and SHALL delete the
   accounts and everything they created. Its output is status codes and
   counts, and the pull request records it.
2. No Keycloak test user is used. The only one, in `household`, is
   disabled, and enabling it is a Keycloak change this spec does not need.

### Requirement 8: The decision and the docs follow

**User story:** As a reader of the repository, I want the current access
rule written down, with why it changed.

#### Acceptance criteria

1. `docs/decisions.md` SHALL hold an entry for the new decision. It SHALL
   say what it replaces (the household-only Paperless of 2026-11-04), why,
   and the main alternative rejected.
2. `docs/paperless.md` SHALL describe the members, sharing, the household
   rule and its timing, the shared taxonomy, the owner check, how to
   remove a person, and who can still read every document: the
   superusers `nedsi-admin` and `automation`, and the backups and the
   export.
3. `docs/paperless.md` SHALL say that, to share by name, every member sees
   every account's username, name, email, join date, groups, permissions,
   superuser and MFA flags, and whether it is active, deactivated
   accounts included.
4. `docs/architecture.md`, `README.md`, `docs/threat-model.md`,
   `docs/runbooks/add-a-person.md`, household-access-groups Requirement 3
   and media-home Requirement 7.3 SHALL match the new rule.

## Decided defaults

The operator decided the rows marked with his name. The other rows are
defaults with their reason. Each is a line in git, so changing one later
is one PR.

| Topic | Decision | Reason |
| --- | --- | --- |
| Who may log in (operator, 2026-12-02) | `admins`, `household`, `relatives`, `friends` | Paperless for everyone, each in their own space |
| Default visibility (operator, 2026-12-02) | Private to the owner; shared only by the owner | "Their documents are private to them by default" |
| Household rule (operator, 2026-12-02) | The operator's documents readable by his partner unless tagged `private` | Kept from paperless-documents |
| When the partner sees a new upload | At the next nightly run, or at once if the operator shares it in the dialog | No Paperless workflow can filter on the owner. A share at upload time would also share everyone else's uploads. The delay also leaves time to tag a document `private` before she sees it. Rejected: an hourly run (one schedule line if wanted) |
| How people share | The permissions dialog, to accounts or groups; members may list accounts and groups | Paperless's own sharing, inside Keycloak. Cost: every member sees every account's username, name, email, join date, groups, permissions, superuser and MFA flags, and whether it is active. Rejected: share links (anonymous public URLs) and group-only sharing (too coarse to share with one person) |
| Tags, document types, custom fields, saved views | Shared, from git, read-only | [design, Taxonomy](design.md#taxonomy-shared-or-per-user) |
| Correspondents | Per owner | Real names. A shared list would show each person's banks, doctors and employers to everyone |
| Ownerless objects | Counted every night; the run fails; nothing changed automatically | Only a person can tell the right owner |
| Proof | Throwaway accounts through the API | No usable test user exists |

## Out of scope

- Personal tags, document types or saved views. They are a new issue if
  someone asks ([design](design.md#taxonomy-shared-or-per-user)).
- Share links, per-person storage quotas, mail import, the consume folder,
  other ways in.
- Keycloak group sync into Paperless (`PAPERLESS_SOCIAL_ACCOUNT_SYNC_GROUPS`
  stays off).
- The 119 leftover `readers` grants on deleted document ids (#2096).
- Moving `automation` off the public `/api/` (paperless-documents, Known
  limits).
- The break-glass commands in `docs/paperless.md`, which fail on
  `s6-setuidgid` (#2099).
- The portal's user guide and the message to the people being invited
  (separate work).
- Deleting any account, and the internal `consumer` user in particular.
