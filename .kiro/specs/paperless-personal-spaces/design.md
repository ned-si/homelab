# Design: paperless-personal-spaces

## Overview

Paperless already keeps documents apart by owner. A document belongs to
its uploader, and an account without a grant cannot see another account's
document, find it, download it or read its notes. What is missing is
around that. New accounts get no permission at all. The household share
grants `readers` view whatever the owner. The gate admits the household
only. This design adds one base group, `members`, that every account
gets. It makes the nightly pass grant `readers` only on the operator's
documents and correspondents, and it disables the owner-blind `share`
workflow. It keeps the git taxonomy shared and makes correspondents per
owner. It adds a nightly owner check, then opens the Keycloak gate and the
portal tile. A live API check with throwaway accounts proves the isolation
before the gate opens.

Technology, locked once this design is approved: Paperless-ngx 3.5.1 and
its REST API version 10; `apps/paperless/config/apply.py` and a new
`scripts/paperless-isolation-check.py`, both in Python 3 with the stdlib
(`urllib`, `json`), the check adding Django, Pillow and img2pdf from the
Paperless image, tested with pytest against a fake transport; the realm's
`access.conf`; the portal's Go catalogue and golden files. No new image,
CronJob, Secret or network rule.

## Current state (live, 2026-12-03, read-only)

| What | Value |
| --- | --- |
| Version | `ghcr.io/paperless-ngx/paperless-ngx:3.5.1` |
| Gate | `paperless=admins household` |
| Accounts | `consumer` (id 1, internal), `AnonymousUser`, `nedsi-admin` (superuser), `nedsi` (the operator, `editors`), `automation` (superuser), `canary` (3 direct permissions) |
| SSO mapping | `SOCIAL_ACCOUNT_SYNC_GROUPS=False`, `SOCIAL_ACCOUNT_DEFAULT_GROUPS=[]`, auto signup on |
| Groups | `editors` (22 permissions, the operator), `readers` (10 view permissions, nobody yet: the partner has not logged in) |
| Content | 3 documents and 4 correspondents, all owned by the operator, `readers` view on all of them; none in the trash, none tagged `private`; the 14 tags, 11 types and 5 saved views have no owner |
| File tasks | 5,634, of which 5,509 have no owner: scheduled jobs (`mail_fetch`, `check_workflows`, `train_classifier`, `sanity_check`, `bulk_update`) and 10 `consume_file`/`api_upload` tasks whose `input_data` holds the uploaded file name |
| Sharing | workflow `share` (order 10): view for `readers` on every web or API upload. Nightly pass: `readers` view on every document without `private` and on every correspondent |

What Paperless 3.5.1 does, read in its source in the running image:

- A document, correspondent, saved view or tag with an owner is visible to
  its owner, to accounts or groups with an object grant, and to
  superusers. One **without** an owner is visible to every account that
  has the model's view permission. Any account with the model's change
  permission can then change it, and set its owner
  (`OwnedObjectSerializer.update`: `is_unowned` passes the check).
- The API gives a new object its caller as owner unless the request sends
  `owner`.
- Matching is owner-aware. `match_correspondents`, `match_tags` and
  `match_document_types` only consider objects the document's owner may
  view (`permitted_object_ids`, which includes objects granted to the
  owner). Ownerless types and tags therefore match for everyone. A
  member's correspondents match that member's uploads, and the uploads of
  anyone they were shared with.
- `/api/users/` and `/api/groups/` need the model permissions `view_user`
  and `view_group`. Users have no owner, so the permission lists all of
  them, deactivated accounts included. `UserSerializer` returns `id`,
  `username`, `email`, `first_name`, `last_name`, `date_joined`,
  `is_staff`, `is_active`, `is_superuser`, `groups`, `user_permissions`,
  `inherited_permissions` and `is_mfa_enabled`. With `view_group`, a
  member also sees who is in each group.
- File tasks (`TasksViewSet.get_queryset`): non-staff accounts with
  `view_paperlesstask` see their own tasks and every unowned one. Trash:
  own documents only. Statistics: own documents unless
  `view_global_statistics`. Autocomplete and full-text search are
  filtered by the caller.
- Notes: reading needs view on the document, adding one needs change on
  it.
- Duplicates are consumed with a warning, because
  `PAPERLESS_CONSUMER_DELETE_DUPLICATES` is unset.
- Workflow triggers filter on file name, path, mail rule, tags, types,
  correspondents, storage paths and custom fields. None filters on the
  owner.
- `PAPERLESS_SOCIAL_ACCOUNT_DEFAULT_GROUPS` (a comma-separated list) puts
  a new social account into the named groups. `paperless/adapter.py`
  does `Group.objects.filter(name__in=group_names)` and then
  `user.groups.add(*groups)`, so a group that does not exist is skipped
  without an error.

## Who sees what, after this change

| Account | Own documents | The operator's documents | Another member's documents | Correspondents |
| --- | --- | --- | --- | --- |
| The operator (`editors`, `members`) | view, change, delete | (his own) | only if shared with him | his own |
| The partner (`readers`, `members`) | view, change, delete | view, unless `private` | only if shared with her | her own, and view on the operator's |
| A relative or friend (`members`) | view, change, delete | only if shared with them | only if shared with them | their own |
| `nedsi-admin`, `automation` | everything | everything | everything | everything |
| `canary` | its own canary pages | none | none | none |

Every member can read the shared taxonomy and list accounts and groups.
Nobody but the superusers can change the taxonomy.

## Decisions

### One base group for everyone: `members`

Every account except the exempt ones goes into a new group `members`. The
group carries the base permissions. Two mechanisms do it, so there is no
gap:

- `PAPERLESS_SOCIAL_ACCOUNT_DEFAULT_GROUPS=members` in
  `apps/paperless/deployment.yaml`. A first Keycloak login lands in
  `members` at once, with an empty space and the right to upload.
- `apply.py`'s member pass puts every non-exempt account into `members`
  on every run (PostSync and nightly), and takes the exempt accounts out.
  This covers accounts that existed before (the operator's `nedsi`) and
  any account the default missed, for example a signup while the group
  did not exist yet during the rollout.

`members` is marked in `paperless.json` with `"everyone": true`. The SOPS
member list keeps naming only `editors` and `readers`, and `lint_members`
rejects a `members` key. Membership of `members` follows from having an
account, and the Keycloak gate decides who can have one.

Rejected: putting relatives and friends on the SOPS member list. Each new
person would need a PR before they could upload, and their email would go
into SOPS for no access decision. Rejected: Keycloak group sync. It would
mirror Keycloak's groups into Paperless and give `household` a meaning
inside Paperless, but the roles inside Paperless are not the Keycloak
groups. Rejected: the env default alone, which leaves the existing
accounts out and has no reconciliation.

### The permissions of `members`

| Model | Permissions | Why |
| --- | --- | --- |
| document | view, add, change, delete | upload and manage own documents; the object grants decide which |
| note | view, add, change, delete | notes on documents the member can see or change |
| correspondent | view, add, change, delete | personal correspondents ([Taxonomy](#taxonomy-shared-or-per-user)) |
| document type, tag, custom field, saved view | view | the shared taxonomy |
| UI settings | view, add, change | own dashboard and preferences |
| user, group (`auth`) | view | the share dialog ([Sharing](#sharing-between-people)) |

Codenames in `paperless.json`: `view_document`, `add_document`,
`change_document`, `delete_document`, `view_note`, `add_note`,
`change_note`, `delete_note`, `view_correspondent`, `add_correspondent`,
`change_correspondent`, `delete_correspondent`, `view_documenttype`,
`view_tag`, `view_customfield`, `view_savedview`, `view_uisettings`,
`add_uisettings`, `change_uisettings`, `view_user`, `view_group` (21).

Not granted: any add, change or delete on types, tags, custom fields,
saved views, storage paths, workflows, mail accounts and rules, users,
groups and share links; `view_paperlesstask` and
`change_paperlesstask`; `view_global_statistics`;
`view_system_monitoring`; the application configuration.

No file-task permission, because Paperless shows every unowned task to
any account that may view tasks. Live, 10 unowned upload tasks hold the
operator's file names in `input_data`, and the scheduled jobs' results
are unowned too. Members follow their uploads through the upload notices
in the web app, and find the result in their documents. `editors` keeps
the task permissions. Rejected: giving the 10 tasks an owner and counting
unowned upload tasks every night. It depends on serializer fields nobody
has checked, and it still shows the scheduled jobs' results to every
member.

`apply.py` holds the same list as the constant `MEMBERS_ALLOWED`. `lint()`
fails when the `everyone` group in `paperless.json` holds a permission
outside it. To widen the base therefore takes a change in two places, one
of them code with a test. The PostSync run fails before its first write,
so the sync fails and the automatic rollback reverts the merge.

`editors` and `readers` keep their permissions. The operator and the
partner hold `members` too, and the union is the same or wider.
`editors` keeps `view_global_statistics`, so the operator sees the total
count of documents across accounts (a number, not their content).

### Sharing between people

The owner shares through Paperless's permissions dialog, which lists
accounts and groups. That needs `view_user` and `view_group`, so every
member sees every account's username, name, email, join date, groups,
permissions, superuser and MFA flags, and whether it is active,
deactivated accounts included. It also tells them who is in `readers`
(the partner) and in `editors` (the operator). The people are
the operator's household, relatives and friends, all in the same Keycloak
realm. `docs/paperless.md` says so plainly.

Groups a member may pick: `members` (everyone with an account), `readers`
(the partner) and `editors` (the operator). The user guide in
`docs/paperless.md` says to share with a person by name, or with
`members` for everyone, and never to remove the owner.

Rejected: share links. They are anonymous public URLs, outside Keycloak,
that work for anyone who gets the link. Granting them would add an
internet-facing way to read documents that no login protects. Rejected:
sharing with groups only (`view_group` without `view_user`). It hides the
account list, but the only groups are "everyone", "the partner" and "the
operator", so a person could not share with one relative.

### The household rule, owner-aware

The workflow `share` gives `readers` view on every upload, and a trigger
cannot filter on the owner, so it has to go. `apply.py` deletes nothing,
so `paperless.json` keeps `share` with `"enabled": false`. The next
PostSync disables it in place, and the trigger and the action stay visible
in git.

The nightly passes become owner-aware. `E` is the set of account ids in
`editors` after the member pass.

- Documents: for each document whose `owner` is in `E`, `readers` view if
  and only if the document has no `private` tag (today's rule, limited to
  `E`). Documents of other owners are not touched, whatever grants they
  carry. A grant to `readers` that a member set on purpose stays.
- Correspondents: for each correspondent whose `owner` is in `E` and that
  lacks `readers` view, grant it. Others are not touched.

The `private` workflow stays as it is. It removes `readers` view and
change from any document tagged `private`, whoever owns it. For a member
who shared a document with `readers`, the tag means the same thing as for
the operator.

The partner now sees a new upload by the operator at the next nightly run
(04:40 UTC), not at consumption. Before, the window ran the other way: a
document was readable from consumption until it was tagged `private`.
Now the operator has until the night to tag it, and the permissions dialog
shares at once when he wants that.

Rejected: an hourly schedule for `paperless-apply-nightly`. It works with
the same code, but brings 24 Jobs a day and a "nightly" Job that is not
nightly, for a delay that matters little for finished paperwork. If the
household wants it, it is one schedule line. Rejected: a Paperless webhook
action calling an in-cluster service on each upload. That is a new
service with credentials, for the same result. Rejected: keeping `share`
and revoking at night. Everyone's uploads would be readable by the
partner until the night.

### Taxonomy: shared or per user

| Object | Shared or per user | Reasons |
| --- | --- | --- |
| Document types | Shared, from git, read-only | The retention periods (`Retain until`) and the corpus tests that keep keywords from colliding hang on the types in git. Per-user types would have no retention period and no test. The types (Invoice, Receipt, Statement, ...) fit anyone's paperwork and name nobody |
| Tags | Shared, from git, read-only | The workflows (`tax-relevant`, `private`), the `to-pay` QR-bill rule, the `inbox` tag and the saved views refer to tags in git. The areas (`housing`, `car`, `health`, ...) are generic. A personal tag needs `add_tag`, and with it a member could also create an ownerless tag, visible to every account, whose name `apply.py` would log as unmanaged. Tag names that people type can be personal (a doctor, a child's name). A shared tag must be generic, because it goes into the public repository |
| Custom fields | Shared, from git, read-only | Paperless custom fields have no owner. A field one member creates is visible to all, so nobody but git creates them |
| Saved views | Shared, from git, read-only | Each view's results are filtered by the viewer, so the shared views show each member their own documents |
| Correspondents | Per owner, never in git | They are real names: banks, insurers, doctors, employers, landlords. A shared list would tell every member who the others deal with. Matching only uses the correspondents the uploader may view, so a member's correspondents match their own uploads and those of anyone they shared them with. Two members can each have a correspondent with the same name (Paperless's uniqueness is per owner) |

The household exception: the operator's correspondents are readable by
`readers` (the nightly pass), so the partner sees the names on his
documents. A document shared with someone shows its correspondent only if
that is shared too. Otherwise Paperless shows it as private. The user
guide says to share the correspondent along with the document when the
name matters.

Personal tags and saved views are deferred. If someone asks, a new issue
gives members add, change and delete on their own tags and views.
`apply.py` would then manage only ownerless objects and report owned ones
by count.

### Every document and correspondent has an owner

An ownerless document is visible to every member, and any member can
change it and make it theirs. No supported path creates one. Web and API
uploads are owned by the uploader, the consume folder is unused and the
mail import is off. A person can still create one by removing the owner
in the dialog or by sending `owner: null`.

The nightly run counts ownerless documents and correspondents from the
lists it already fetches (`owner` is added to the document fields). After
every other pass it logs `ownerless: <d> document(s), <c>
correspondent(s)` and exits 1 if either count is above 0. The Job fails,
and `KubeJobFailed` appears on the Alerts dashboard as INFO (only
`-backup-` Jobs page). The run changes nothing about them, because only a
person can tell whose it is. `docs/paperless.md` gives the steps: as
`nedsi-admin`, Documents filtered on "Owner: not assigned", ask, set the
owner. The PostSync run does not check, so the condition never fails a
sync and never reverts an unrelated merge.

Rejected: giving ownerless objects to `nedsi-admin` automatically. It is
fail-closed, but it would take a document away from a person who removed
the owner on purpose, without telling them. Rejected: a Pushgateway metric
and an `action: human` alert. Nobody else is exposed except the people who
already share the instance, and the cause is a person's own action, so it
is not worth a page.

### What "private" does not cover

The superusers `nedsi-admin` (break-glass, password in
`paperless-secrets`) and `automation` (API token in
`paperless-automation`) read every document. So do the nightly export,
the restic snapshots in S3 and the monthly restore test. `docs/paperless.md`
says this, and the operator tells people when he invites them. That
message is outside this spec.

## Changes by file

| File | Change | Task |
| --- | --- | --- |
| `apps/paperless/config/paperless.json` | group `members` with `"everyone": true` and the permissions above; workflow `share` `"enabled": false` | 1 |
| `apps/paperless/config/apply.py` | `MEMBERS_ALLOWED`, `everyone` groups in `lint`, `lint_members` and `member_pass`; owner-aware document and correspondent passes; the ownerless count; docstring | 1 |
| `tests/test_paperless_apply.py` | the cases under [Testing](#testing) | 1 |
| `apps/paperless/deployment.yaml` | `PAPERLESS_SOCIAL_ACCOUNT_DEFAULT_GROUPS=members`, with a one-line comment | 1 |
| `apps/paperless/apply.yaml` | header comment: "every account into `members`; the `readers` view on the editors' documents and correspondents" | 1 |
| `scripts/paperless-isolation-check.py`, `tests/test_paperless_isolation_check.py` | [The live check](#the-live-check) | 1 |
| `docs/paperless.md` | Access (roles table with `members`), Sharing, the household rule and its timing, the taxonomy table's "Who changes them", ownerless objects, removing a person, what private does not cover, "Why it is like this" | 1 |
| `deploy/apps/paperless/...` | `task render` output | 1 |
| `platform/keycloak/realm/access.conf` | `paperless=admins household relatives friends`; the header comment's `relatives` and `friends` lines gain "documents" | 2 |
| `portal/internal/web/catalogue.go`, `portal/internal/web/testdata/page-friends-*.golden.html` | Paperless `Groups` = the four groups; regenerated goldens | 2 |
| `docs/paperless.md` | "Access": the four groups | 2 |
| `docs/decisions.md` | new entry [Paperless: a private space for everyone](#the-decision-entry) | 1 |
| `docs/architecture.md` | group table: Paperless in the `relatives` and `friends` rows | 2 |
| `README.md` | Services row: "Yes (a private space per person; the household shares by default)" | 2 |
| `docs/threat-model.md` | Documents row: members, private by default, the account list, the superusers | 2 |
| `docs/runbooks/add-a-person.md` | section 4 Paperless: no list entry needed except for the household roles; removing a person ends their session by deactivating the account | 2 |
| `.kiro/specs/household-access-groups/requirements.md` | Requirement 3 and the Paperless defaults row: "superseded by paperless-personal-spaces" | 2 |
| `.kiro/specs/media-home/requirements.md`, `design.md` | Requirement 7.3 and the decisions row: members and the household rule | 3 |

### `apply.py` in detail

- `MEMBERS_ALLOWED`: a frozenset of the 21 codenames above.
- `lint(config)`: at most one group has `"everyone": true`. Its
  permissions must be a subset of `MEMBERS_ALLOWED`. Each error message
  names the permission and the group, never a person.
- `lint_members(members, config)`: a key that names an `everyone` group is
  an error: `member list: members is not a listed group`.
- `group_payload` ignores the `everyone` key, which is not sent to
  Paperless.
- `member_pass(client, members, group_ids, everyone_ids, log) ->
  tuple[int, set[int]]`: for every user whose username is not in
  `EXEMPT_ACCOUNTS`, `wanted` also holds every id in `everyone_ids`. For
  the exempt accounts it holds nothing, as today, so they leave `members`
  too. It returns the change count, which `run()` adds to its total as
  today, and the ids of the accounts in `editors` after the pass (`E`).
  The `everyone` groups stay out of the "listed accounts found" loop;
  instead the log gains one line per such group, `group members: <n>
  account(s)`.
- `nightly(client, config, ids, editors: set[int], log) -> int`: the
  document list asks for
  `fields=id,owner,document_type,created,tags,custom_fields,permissions`.
  `correspondent_pass(client, readers, editors, log)` and
  `document_pass(client, docs, readers, editors, private, log)` act only
  on objects whose `owner` is in `editors`. Their PATCH bodies keep the
  existing shape: `set_permissions` with `view` only, users kept as they
  are, so change grants and user grants are never touched. Then
  `ownerless_check(docs, correspondents, log)` returns the two counts.
  `run()` raises `ConfigError("ownerless: ...")` after the log line
  `paperless-apply: <n> change(s)`, so the exit code is 1 and every change
  is already made.
- When `editors` does not exist, `E` is empty and the passes grant
  nothing. The log says `group editors missing: no readers grants`.
- Existing tests that change with the owner-aware passes:
  `test_correspondent_pass_grants_readers_view_and_keeps_other_grants`
  (its correspondent's `owner=5` must be in `editors`) and
  `test_share_and_private_workflows_use_the_readers_group` (`share` is
  now disabled).

### Deployment

```yaml
            # Every Keycloak login starts in `members`, its own space
            # (spec paperless-personal-spaces); apply.py reconciles.
            - name: PAPERLESS_SOCIAL_ACCOUNT_DEFAULT_GROUPS
              value: "members"
```

Changing the env restarts Paperless (`Recreate`), so task 1 merges in the
weekday window. The PostSync `paperless-apply` then creates `members` and
fills it.

### The gate and the portal

`access.conf` line `paperless=admins household relatives friends`. The
realm Job (`keycloak-realm-settings`) maps the four groups to the client
role `paperless.access`. No Keycloak e-mail is sent: no user changes, no
execute-actions. The portal's catalogue test fails unless the Paperless
entry has the same four groups, so both change in one PR. The `page-friends-*`
golden files gain the Paperless tile. Relatives see it after the next
`homelab-portal` image digest bump, which `portal-publish` and Renovate
make.

### The decision entry

`docs/decisions.md`, after "Seerr in English", in the file's format (a
`## ` heading, the decision, "Why:", "Rejected:"):

```markdown
## Paperless: a private space for everyone

Paperless is open to `household`, `relatives` and `friends` (operator,
2026-12-02). Each person's documents and correspondents are theirs and
private by default. They share one by name in the permissions dialog.
The operator's documents stay readable by his partner unless tagged
`private`. Document types, tags, custom fields and saved views are shared
from git; correspondents are per person, because they are real names.
This replaces the household-only Paperless of 2026-11-04.

Why: the operator wants relatives and friends to be able to use it too,
and Paperless keeps documents apart by owner, so one instance with its
backups, export and restore test serves everyone.

Rejected: one shared archive for everyone, which mixes private papers; a
second Paperless instance for the others, which doubles the backups and
restore tests. Details: spec paperless-personal-spaces,
[paperless.md](paperless.md).
```

## External inputs and validation

| Input | Rules | On failure |
| --- | --- | --- |
| `paperless.json` group `members` | optional `"everyone": true` on at most one group; its permissions a subset of `MEMBERS_ALLOWED`; every codename a string | `ConfigError` before any request. PostSync: the sync fails and auto-rollback reverts the merge. Logged at error, one line per problem |
| Member list (`paperless-config`, `config.json`) | the existing rules (an object, lists of non-empty strings, no exempt account, no entry in two groups), plus no key naming an `everyone` group | as above |
| `PAPERLESS_SOCIAL_ACCOUNT_DEFAULT_GROUPS` | one name, `members`. A missing group at signup is skipped without an error (`paperless/adapter.py` filters the groups by name) | the member pass adds the account at the next run |
| API answers in the passes | `owner` is an int or null; `permissions.view.groups` a list | a missing key is a bug in the fake or an API change: `KeyError` fails the run (exit 1), as today |
| `access.conf` | one `<clientId>=<groups>` per line (existing realm checks) | the realm Job fails; Keycloak keeps the previous mapping |

## Error handling

| Operation | Failure | Recoverable? | Caller gets | Logged |
| --- | --- | --- | --- | --- |
| PostSync `paperless-apply` | lint error (permission outside the allow-list, `members` in the list) | fatal for the sync | exit 1, sync failed, auto-rollback reverts | stderr `paperless-apply: FAILED: ...`, no names |
| PostSync | `400` on the `members` upsert (an unknown codename) | fatal for the sync | as above | the API's error, truncated to 500 bytes (it names the codename) |
| PostSync | `5xx` or no connection | retried 3 times, then fatal | as above | as today |
| Nightly | ownerless objects | the passes finish; fatal for the Job | exit 1, `KubeJobFailed` INFO | `ownerless: <d> document(s), <c> correspondent(s)` |
| Nightly | `readers` or `editors` missing | the passes skip what needs them, the run succeeds | exit 0 | one line naming the missing group |
| Signup while `members` does not exist yet | the account has no group until the next run | recovers by itself (PostSync minutes later, or the nightly run) | an empty dashboard until then | the member pass counts it |
| Live check | a case differs from the table | the check fails; cleanup still runs | exit 1, the table with the failing row | stdout, statuses and counts only |
| Live check cleanup | a delete fails or rows owned by the throwaway accounts remain | manual | exit 2 and the leftover object kinds and counts; the accounts are kept, so the leftovers stay owned | stdout; as `nedsi-admin`, the operator deletes the leftovers, then the `isolation-*` accounts |
| Realm Job | Keycloak unreachable | retried by the Job, as today | the gate keeps the old groups | the Job's log |

## Invariants and who enforces them

| Invariant | Enforced by | Why there |
| --- | --- | --- |
| Who may log in | Keycloak gate (`access.conf`) | the only point before an account exists; Paperless has no group gate |
| A document is visible to its owner, grantees and superusers only | Paperless's object permissions | it is the data layer, and every API and UI path goes through it |
| Every non-exempt account is in `members` | Paperless signup default and `apply.py`'s member pass | the default acts at once; the pass corrects drift and old accounts |
| `members` holds nothing beyond the allow-list | `apply.py` lint, before any write | a wider base would reach every relative and friend; failing the sync reverts it |
| `readers` see the editors' documents only (and what members chose to share with them) | `apply.py` nightly, `share` disabled, `private` workflow | workflows cannot filter on the owner; the nightly pass can |
| Every document and correspondent has an owner | `apply.py` nightly (detects; a person fixes) | Paperless allows ownerless objects; only a superuser listing sees them all |
| The portal tile matches the gate | portal catalogue test in CI | the two lists live in two files |

## Edge cases

- **The partner's first login.** She lands in `members` at once (the env)
  and in `readers` at the next run, since the SOPS list names her by
  email. She can upload from the first minute and reads the operator's
  documents after the next run.
- **A member shares with `readers`.** The grant stays: the nightly pass
  does not touch documents outside `E`. `private` on that document removes
  it.
- **The operator shares one of his documents with a friend.** The user
  grant stays: the pass only adds or removes the `readers` group in the
  view grant and resends the users unchanged.
- **The operator leaves `editors`.** His documents stop being reconciled.
  The existing `readers` grants stay until someone changes them.
- **Two members upload the same file.** Both are consumed, each owns a
  copy. The second uploader's upload notice may warn of a duplicate id it
  cannot open. That tells them only that the content already exists.
- **The partner's uploads and the operator's correspondents.** Matching
  uses the correspondents the uploader may view, so the partner's uploads
  can match the operator's correspondents. She can view them but not
  change them. The same holds for any correspondent shared with a person
  or a group.
- **Canary pages.** They are owned by `canary`, outside `E`, so `readers`
  no longer see them during the minutes they exist.
- **Retention on a member's documents.** `Retain until` is set from the
  shared types on everyone's documents. The bulk edit changes only that
  field. The `private` workflow fires on the update and removes nothing
  that was not already private.
- **A removed person.** Taking them out of their Keycloak group blocks new
  logins only: the Paperless session lasts a year. The runbook
  deactivates the Paperless account (`is_active` off, as `nedsi-admin`),
  which ends the session at once. Their documents stay, owned by them.
  Deleting them is a separate decision, made with the person.
- **Storage.** There is no quota per person. Uploads share the 100Gi
  `paperless-media` volume, the 100Gi `paperless-export` volume and OCR on
  one node. The PVC filling alerts and the ingest canary's
  `PaperlessIngestSlow` watch them.
- **The account list.** Members see every account, including `nedsi-admin`,
  `automation` and `canary`. Their names are already public in this
  repository.
- **Throwaway accounts during the check.** A PostSync or nightly run in
  the middle would take R out of `readers`. The check runs outside 04:40
  UTC and outside a sync of `paperless`, and stops after 15 minutes.

## The live check

`scripts/paperless-isolation-check.py`, run once in task 1 after the merge,
and again whenever a Paperless major changes permissions:

```sh
kubectl -n paperless exec -i deploy/paperless -c paperless -- \
  python3 - < scripts/paperless-isolation-check.py
```

The pod already runs as `paperless` (uid 1000), so the command has no
`s6-setuidgid`. `python3 -` reads the script from stdin and runs it as
`__main__`, with the working directory `/usr/src/paperless/src` on
`sys.path`. `main()` sets `DJANGO_SETTINGS_MODULE=paperless.settings`
(`setdefault`) and calls `django.setup()` itself; the module imports
Django, Pillow and img2pdf only inside `main()`, and ends with
`if __name__ == "__main__": sys.exit(main())`. Django's `manage.py shell`
is not used: it runs stdin with its own `__name__`, so the guard would
never fire, and it falls back to an interactive console when stdin is
not ready at once.

With the ORM, the script creates three accounts, `isolation-a`,
`isolation-b` and `isolation-r`: all in `members`, R also in `readers`,
each with an API token held in memory only. It then calls the REST API
at `http://localhost:8000` with `urllib` (`localhost` is always in
Paperless's allowed hosts). Nothing leaves the pod, and nothing is
printed but the case table. The cases are a pure function,
`run_cases(request, task_result)`: `request` sends one HTTP call as A, B
or R, and `task_result` reads one file task through the ORM, because
members have no task permission.
`tests/test_paperless_isolation_check.py` drives it with fakes that
return the expected answers, and checks that a wrong one fails.

The test PDF is built the way `canary.make_pdf` builds its page (Pillow
`ImageFont.load_default(size=...)`, then img2pdf): a random 12-digit
number on one line and `Kontoauszug` on the next. The word is ASCII,
matches the type Statement and the tag `finance` in `paperless.json`,
and has no accent for the OCR to misread.

| # | As | Request | Expected |
| --- | --- | --- | --- |
| 1 | A | `POST /api/documents/post_document/` with the test PDF | 200 and a task id; `task_result` (ORM) polled until `SUCCESS` with a related document, within 10 minutes |
| 2 | A | `GET /api/documents/<id>/` | 200, `owner` = A, type Statement, `finance` among its tags (shared matching works on a member's upload) |
| 3 | B | `GET /api/documents/<id>/`, `/download/`, `/notes/` | not 2xx |
| 4 | A, then B | `GET /api/documents/?query=<number>` and `/api/search/autocomplete/?term=<first 6 digits>` | A: count 1 and a match, polled for up to 3 minutes; then B: count 0, no match |
| 5 | B | `GET /api/documents/?id__in=<id>` | count 0 (the list path without full-text search) |
| 6 | B; A | B `POST /api/documents/bulk_edit/` `{"documents": [<id>], "method": "delete"}`; then A `GET /api/documents/<id>/` | not 2xx; 200 |
| 7 | R | `GET /api/documents/<id>/` | not 2xx (a member's upload is not shared with `readers`) |
| 8 | R | `GET` one document owned by an `editors` member without `private` (the lowest such id, read only) | 200 (the household rule) |
| 9 | B | the same document | not 2xx |
| 10 | A | `POST /api/correspondents/` named `isolation-<number>` | 201, `owner` = A |
| 11 | A, then B and R | `GET /api/correspondents/?name__iexact=isolation-<number>` | A: count 1; then B and R: count 0 |
| 12 | A | `PATCH /api/documents/<id>/` `set_permissions.view.users=[B]` | 200 |
| 13 | B | `GET /api/documents/<id>/`; `PATCH` its title | 200; not 2xx (view only) |
| 14 | A | `PATCH` the grant away | 200; then B `GET` not 2xx |
| 15 | B; A | B `POST /api/tags/`; A `POST /api/share_links/` for its own document | 403; 403 |
| 16 | B | `GET /api/tasks/` | 403 (no task permission, so no unowned task is visible) |
| 17 | A | `GET /api/users/?page_size=1` | 200 (the share dialog's list) |

The whole check stops after 15 minutes; a case still waiting then fails.

Cleanup, in `finally` and in this order:

1. Through the API, A deletes the document and empties it from the trash
   (`POST /api/trash/` with `{"action": "empty", "documents": [<id>]}`,
   as `canary.py` does; without the list it empties all of A's trash),
   then deletes the correspondent.
2. Through the ORM, the script counts the rows still owned by the three
   accounts: `Document.global_objects` (the trash included),
   `Correspondent`, `Note` and `PaperlessTask`, A's upload task excluded.
3. If that count is not 0, it prints the object kinds and counts, keeps
   the accounts and exits 2. `Document.owner` and `PaperlessTask.owner`
   are `on_delete=SET_NULL`, so deleting the accounts first would turn a
   leftover into an unowned object visible to every member.
4. Otherwise it deletes A's `PaperlessTask` rows, then the three
   accounts, which removes their tokens.

Exit codes: 0 when all cases pass and the cleanup is complete, 1 when a
case failed and the cleanup is complete, 2 when the cleanup is
incomplete.

## Testing

Unit tests (pytest, fake API, in CI):

- the `members` lint: a permission outside `MEMBERS_ALLOWED` fails, two
  `everyone` groups fail, and the real `paperless.json` passes;
- `lint_members` rejects a `members` key;
- the member pass: a new account and the operator's account join
  `members`; `canary`, `automation` and `nedsi-admin` are taken out of it;
  listed accounts still join `editors` and `readers`; the returned `E`;
- the document pass: an editor's document without `private` gains
  `readers`, with `private` loses it; a member's document with a `readers`
  grant and one without are both left alone; the PATCH body keeps user
  grants and has no `change` key;
- the correspondent pass: only the editors' correspondents are granted;
- the ownerless check: counts in the log, no write to those objects,
  exit 1 after the other passes, and no check in PostSync mode;
- `share` disabled: the PostSync sends `enabled: false`, and a second run
  reports 0 changes;
- the isolation check's `run_cases` against a fake.

Integration (live, task 1): the live check, the PostSync and nightly logs,
and a restart with the new env. Task 2: the realm log, and the portal's Go
tests and goldens in CI.

## Rollout and rollback

1. Task 1 (weekday 08:00-21:00Z, restarts Paperless): private spaces with
   the gate still closed. Nobody new can log in, so nothing is exposed
   while it settles. Then the live check.
2. Task 2 (weekday 08:00-21:00Z, Keycloak): only after task 1's check
   passed. This is the order the re-check required: the owner-aware
   sharing before the gate.
3. Task 3: the area spec and the close.

Rollback. Reverting task 2 closes the gate. People already logged in keep
their session, so closing for real also means deactivating their accounts
(runbook). Reverting task 1 re-enables `share` and restores the owner-blind
passes. Because `apply.py` deletes nothing, it leaves the group `members`
in Paperless with its permissions and members, and reverting task 1 while
the gate is open would expose members' uploads to `readers` again. So
task 1 is never reverted alone after task 2. A full rollback reverts task
2 first, then task 1, then `nedsi-admin` deletes `members` in Settings,
Users & Groups.

## Known limits

- Members see every account's username, name, email, join date, groups,
  permissions, superuser and MFA flags, and whether it is active. That is
  the price of sharing by name. It is stated in `docs/paperless.md`.
- Members have no file-task view. They follow an upload through the
  upload notices in the web app only, and a failed consumption shows
  there, not in a task list. The operator confirms on a member's first
  visit that the web upload and its notice work without the task
  permission; if not, that becomes a new issue.
- The operator's superuser accounts, the export and the backups hold every
  document. "Private" means private from other members.
- The UI's sharing dialog is Paperless's own. The live check proves the
  API underneath. The operator confirms on his next visit that the dialog
  lists accounts for a non-staff account, and if not, that becomes a new
  issue.
- No quota per person (see Edge cases).
- A member who removes the owner of their own document makes it visible
  to every member. It stays visible until a person fixes it after the
  nightly report.
