# Paperless

Paperless-ngx at `https://archive.lilalala.com`, namespace `paperless`. It
holds the household's finished documents: letters, bills, statements,
contracts, certificates. Working documents stay where they are edited. What
it must do is [media-home](../.kiro/specs/media-home/requirements.md)
Requirement 7; this page says how it works and how to operate it.

| What | Where |
| --- | --- |
| App | `apps/paperless/deployment.yaml`: one replica, SQLite in `paperless-data`, Valkey queue, OCR `fra+eng+spa+deu`, time zone `Europe/Zurich`, dates `DMY` |
| Taxonomy as code | `apps/paperless/config/paperless.json`, applied by `config/apply.py` (`apply.yaml`) |
| Backup and export | `apps/paperless/backup.yaml`, 02:30 UTC |
| Restore test | `platform/backup-verify/restore-paperless.yaml`, the 3rd of the month |
| Ingest canary | `apps/paperless/canary.yaml`, every 6 hours |
| Isolation check | `scripts/paperless-isolation-check.py`, by hand in the pod |
| Import of existing files | `scripts/paperless-import.py`, from the Mac |

## Uploading

The web app is the only way in, besides the one-off import below. Log in at
`https://archive.lilalala.com` through Keycloak, then:

- on a computer: the upload button on the dashboard, or drag and drop files
  onto it;
- on a phone: the same page in the browser; its file picker offers a file or
  a new photo from the camera. Nothing is installed on the phone.

An upload of up to 10 pages is OCRed and findable by a full-text search
within 5 minutes; the ingest canary checks that every 6 hours. Every
account can upload. A new upload is owned by its uploader and private to
them ([Access](#access)). The editor's uploads become readable by the
readers at the next nightly run unless tagged `private`
([The household rule](#the-household-rule)). The mail import is off
(`PAPERLESS_EMAIL_TASK_CRON=disable`) and nothing writes to the consume
volume.

## Filing

Paperless files a document on consumption with matching rules; each person
reviews what lands in their `inbox` tag and fixes what matching missed.

| Object | Values | Who changes them |
| --- | --- | --- |
| Document types and retention | Invoice 5 years, Receipt 2, Statement 10, Tax 10, Payslip forever, Insurance forever, Contract forever, Medical 10, Official forever, Warranty forever, Letter 5 (set by hand) | git |
| Tags | area: `housing`, `car`, `health`, `finance`, `insurance`, `work`, `utilities`, `telecom`, `travel`, `family`; state: `inbox`, `to-pay` (a Swiss QR-bill), `tax-relevant` (added to Tax, Statement, Payslip, Insurance), `private`; `import:<source>` for imported files | git |
| Custom fields | `Retain until`, `Amount` (CHF), `Due date`, `Tax year` | git |
| Saved views | Inbox, To pay, Tax year, Retention expired, Recently added | git |
| Correspondents | banks, insurers, authorities, landlord: real names, so never in git | each person their own, in the UI |

Types, tags, custom fields and saved views are shared: every account reads
them and only git changes them. The retention periods, the corpus tests,
the workflows and the saved views hang on them, and their names are generic
because they are public. Correspondents are per person: they are real
names, and a shared list would show everyone who the others deal with.
Matching uses the correspondents the uploader may view, so each person's
correspondents match their own uploads. Two people can each have a
correspondent with the same name.

- Matching: each type has specific keywords in French, German and English
  (`Any`, quoted phrases) or a `Regex`; no keyword belongs to two types, and
  a corpus of synthetic texts (`tests/paperless/corpus/`) proves it in CI. A
  type moves to Paperless' automatic classifier only by a change in git,
  once 20 documents carry it.
- `Retain until` is recomputed every night (`paperless-apply-nightly`, 04:40
  UTC) from the type and the creation date; a date set by hand is
  overwritten. "Retention expired" lists what may go. Deleting is a person's
  decision; the trash keeps a document for 30 days.
- File names on disk and in the export:
  `<year>/<document type>/<created> <correspondent> <title>`
  (`PAPERLESS_FILENAME_FORMAT`). No storage paths.
- To change a type, tag, keyword, field or view: edit `paperless.json` and
  merge. The PostSync `paperless-apply` upserts it and deletes nothing; an
  object in Paperless but not in the file is only reported. Removing one is
  done in the UI as `nedsi-admin`, because it strips it from every document.

## Configuration as code

`apps/paperless/config/apply.py` (Python stdlib) applies `paperless.json`
through the REST API, by name: it creates what is missing, updates what
differs and deletes nothing. It runs as the PostSync Job `paperless-apply`
after each sync of `paperless`, and as the CronJob `paperless-apply-nightly`
at 04:40 UTC with `--nightly`, which adds the `Retain until` recomputation,
the [household rule](#the-household-rule) passes and the
[ownerless count](#objects-without-an-owner). Before them, the nightly
Job's init container deletes the `readers` grants Paperless leaves on
purged documents (`apply.py --orphan-grants`, from the database file: the
API cannot list them) and logs `orphan grants removed: <n>` (#2096).

- Document types, tags and saved views are written with `owner: null` and
  no object grants, so every account with the model's view permission sees
  them; groups, custom fields and workflows have no owner in Paperless.
- Before any change it lints the file: every phrase of an `Any` rule
  quoted, no keyword in two document types, the `members` permissions
  inside `MEMBERS_ALLOWED`. A failed lint or a `4xx` fails the run at once.
- It waits up to 10 minutes for `/api/` (a Paperless restart from the same
  sync) and retries connection errors and `5xx` three times, so only a
  configuration error fails the PostSync hook. A failed hook fails the sync
  and the automatic rollback reverts the merge; a failed nightly run shows
  as `KubeJobFailed`.
- It logs counts only, never a username, a correspondent or a title. Its
  unit tests (`tests/test_paperless_apply.py`) run against a fake API and
  assert the `owner` and `set_permissions` fields of every request.
- It authenticates as `automation`, a superuser, with the API token in
  `paperless-automation`: the nightly passes read every document, private
  ones included, and only a superuser sees every document whatever its
  grants. The token works on the public `/api/`
  ([Why it is like this](#why-it-is-like-this)).

## Access

Logging in goes through Keycloak only. The Keycloak groups `admins`,
`household`, `relatives` and `friends` may log in (`platform/keycloak/realm/access.conf`). Paperless
creates an account on the first login and puts it into the group `members`
(`PAPERLESS_SOCIAL_ACCOUNT_DEFAULT_GROUPS`), so a new login has its own,
empty space and can upload at once.

The Gateway strips `Authorization: Basic` headers from every request to
`archive.lilalala.com` (`apps/paperless/httproute.yaml`): Paperless takes
local passwords over Basic auth on `/api/`, past Keycloak, OTP and its
lockout (#1033). Sessions and `Token` headers pass unchanged.

Every document and correspondent has an owner: whoever uploaded or created
it. An account sees what it owns, what was shared with it or with one of
its groups, and the shared taxonomy. Nothing else.

| Role | Paperless groups | Can | Sees |
| --- | --- | --- | --- |
| Member (every account) | `members` | upload; view, change and delete own documents, notes and correspondents; view types, tags, custom fields and saved views; list accounts and groups, to share | own documents and correspondents, and what others shared with them |
| Editor (the operator) | `editors`, `members` | as a member, plus file tasks and statistics (the total count across accounts, not the documents) | as a member |
| Reader (the partner) | `readers`, `members` | as a member | as a member, plus the editor's documents without the `private` tag and his correspondents |
| `nedsi-admin` | none, superuser | everything | everything: break-glass only |
| `automation` | none, superuser, API token only | everything | everything: the configuration Jobs |
| `canary` | none, API token only, works on the public `/api/` | add, view and delete documents | its own canary pages, for the minutes they exist |

No group has rights on users, groups, workflows, mail, share links or
settings. The types, tags, custom fields, saved views and workflows are
owned by git (`apps/paperless/config/paperless.json`), so no group may
change them. `apply.py` refuses a `members` permission outside its
allow-list (`MEMBERS_ALLOWED`) before any change, so a wider base fails the
sync. Members have no file-task view: Paperless shows every task without an
owner to any account that may view tasks, and those hold other people's
file names. A member follows an upload through the upload notice in the
web app, and finds the result in their documents.

### What members see of each other

To share by name, the permissions dialog lists accounts and groups. So
every member sees every account's username, name, email, join date,
groups, permissions, superuser and MFA flags, and whether it is active,
deactivated accounts included. That shows who is in `readers` and in
`editors` too. They are the household, relatives and friends, all in the
same Keycloak realm. Nobody sees another member's documents or
correspondents unless they are shared.

### Who is in which group

The member list is the SOPS Secret `apps/secrets/paperless-config.sops.yaml`,
key `config.json`, one JSON value:

```json
{"editors": ["<username or email>"], "readers": ["<username or email>"]}
```

An entry matches a Paperless account by username or by the email of the
Keycloak account, in any case. `apply.py` (the PostSync Job
`paperless-apply` and the nightly CronJob `paperless-apply-nightly` at
04:40 UTC) puts the listed accounts into their group and takes every other
account out of both groups. `members` is not on the list: `apply.py` puts
every account except `nedsi-admin`, `automation` and `canary` into it, and
takes those three out. Its log has counts only:

```
group editors: 1 listed account(s) found
group readers: 1 listed account(s) found
group members: 2 account(s)
accounts: 0 membership change(s); 0 account(s) other than nedsi-admin, automation, canary with the superuser flag or direct permissions
```

A listed person who has not logged in yet shows as `not found (no Paperless
login yet)`. Paperless refuses nothing because of it.

### Add a person

1. In the Keycloak admin console, realm `homelab`, put the user in the group
   `household`, `relatives` or `friends`.
2. The person logs in once at `https://archive.lilalala.com`. They see an
   empty dashboard and can upload: that is expected.
3. Only for the household roles: add their email (or Paperless username)
   to `editors` or `readers`: `sops edit apps/secrets/paperless-config.sops.yaml`,
   open a pull request, merge. The PostSync `paperless-apply` adds them.
4. If the entry was already listed before their first login, the next
   nightly run adds them. To do it at once:

   ```sh
   kubectl -n paperless create job --from=cronjob/paperless-apply-nightly paperless-apply-now
   kubectl -n paperless wait --for=condition=complete job/paperless-apply-now --timeout=15m
   kubectl -n paperless logs job/paperless-apply-now
   kubectl -n paperless delete job paperless-apply-now
   ```

   Expected in the log: `group readers: 1 listed account(s) found`.

### Remove a person

1. Take them out of their Keycloak group. That blocks new logins only: the
   Paperless session lasts a year.
2. As `nedsi-admin`, Settings, Users & Groups: open their account and turn
   Active off. That ends the session at once. Their documents stay, owned
   by them; deleting them is a separate decision, made with the person.
3. For the household roles, also delete their entry in the member list and
   merge.

Deleting an account cannot be undone, and Paperless then sets the owner of
its documents to none, which makes them visible to every member. Give them
another owner, or delete them, first.

### Sharing

- Sharing is the owner's choice. Open the document or the correspondent,
  Permissions, and add a person by name for view or edit, or the group
  `members` for everyone. Removing the entry takes the share back.
- Never remove the owner: a document without an owner is visible to every
  member ([Objects without an owner](#objects-without-an-owner)).
- A shared document shows its correspondent only if the correspondent is
  shared too. Share both when the name matters.
- There are no share links. They would be anonymous public URLs, outside
  Keycloak.

### The household rule

- The nightly run (`paperless-apply-nightly`, 04:40 UTC) gives `readers`
  view on every document owned by a member of `editors` that has no
  `private` tag, and on every correspondent a member of `editors` owns. A
  new upload by the editor becomes readable by the readers at that run.
  Until then there is time to tag it `private`; to share it at once, use
  the permissions dialog.
- The `private` tag hides a document from the readers. The workflow
  `private` (the last one) removes their view and change rights when a
  document is added with the tag or edited while it has it, whoever owns
  it.
- Removing the `private` tag makes the document readable again after the
  nightly run, or at once through the document's permissions dialog.
- On the editor's documents, removing the readers' view in the dialog
  without the tag lasts only until the nightly run, which gives it back.
- The nightly run never touches other owners' documents or
  correspondents: a member who shares one with `readers` keeps that share
  until they remove it.
- The workflow `share` stays in `paperless.json`, disabled: a workflow
  cannot filter on the owner, so it would share everyone's uploads.

### Objects without an owner

A document or correspondent without an owner is visible to every member,
and any member can change it and make it theirs. Uploads always have one;
a person creates one by removing the owner in the permissions dialog or by
sending `owner: null` to the API.

The nightly run logs `ownerless: <d> document(s), <c> correspondent(s)`
after every other pass and fails when either count is above 0. The Job
failure shows as `KubeJobFailed` on the Alerts dashboard (INFO, no page).
The run changes nothing about them, because only a person can tell whose
they are:

1. Log in as `nedsi-admin` ([Break-glass](#break-glass)).
2. Documents, filter Owner: "Not assigned"; the same in Correspondents.
3. Ask who it belongs to, and set that owner.
4. Run the nightly Job at once with the commands under
   [Add a person](#add-a-person). Expected:
   `ownerless: 0 document(s), 0 correspondent(s)`.

### What private does not cover

Private means private from the other members. The superusers `nedsi-admin`
(break-glass, password in `paperless-secrets`) and `automation` (API token
in `paperless-automation`) read every document. So do the nightly export,
the restic snapshots in S3 and the monthly restore test. People are told
when they are invited.

### Isolation check

`scripts/paperless-isolation-check.py` proves on the live app that one
member cannot see another member's documents. Run it after a Paperless
major or a change to the permissions, over the tailnet, outside 04:40 UTC
and outside a sync of `paperless` (`apply.py` would take its reader out of
`readers`):

```sh
kubectl -n paperless exec -i deploy/paperless -c paperless -- \
  python3 - < scripts/paperless-isolation-check.py
```

It creates three throwaway accounts (`isolation-a`, `isolation-b`,
`isolation-r`), uploads one page as A and runs 17 cases through the API,
then deletes what it created and the accounts. It prints statuses and
counts only. Expected: 17 rows `PASS`, `cleanup: complete`, exit 0. Exit 1:
a case failed, the table shows which. Exit 2: the cleanup is incomplete and
the accounts are kept; as `nedsi-admin`, delete the leftovers the last line
names, then the `isolation-*` accounts.

### Dashboard

The saved views (Inbox, To pay, Tax year, Retention expired, Recently
added) belong to no account, so every account sees them under Documents,
Views, each with its own documents in them. Which views sit on the dashboard is each person's own UI setting:
Settings, Saved views, "Show on dashboard". Only the person's own session
can write it.

### Break-glass

The editor's account is not a superuser. For administration, log in as
`nedsi-admin` with the password in `paperless-secrets`, key
`PAPERLESS_ADMIN_PASSWORD`, at
`https://archive.lilalala.com/accounts/login/?loggedout=1`. The
`loggedout=1` parameter stops the page's JavaScript redirect to Keycloak
(`PAPERLESS_REDIRECT_LOGIN_TO_SSO`), so the local form stays. The Django
admin is then at `/admin/`.

If that login fails, set the flag back from the pod, over the tailnet:

```sh
kubectl -n paperless exec deploy/paperless -- python3 manage.py shell -c \
  "from django.contrib.auth.models import User; u = User.objects.get(username='nedsi-admin'); u.is_superuser = True; u.is_active = True; u.save(); print('ok')"
kubectl -n paperless exec -it deploy/paperless -- python3 manage.py changepassword nedsi-admin
```

Expected: `ok`, then the password prompt. Seal the new password in
`paperless-secrets` afterwards ([secrets.md](secrets.md)).

## Importing existing documents

Existing files go in once, from the Mac, with `scripts/paperless-import.py`.

1. Put each source's files in its own directory:
   `~/homelab-backups/paperless-import/<source>/`. The directory name is
   the source and goes into git as the tag `import:<source>`, so it must be
   generic (`mac`, `drive`). Sub-folders are fine; they do not become tags.
2. The tag must exist. None does yet: each source gets its tag in
   `apps/paperless/config/paperless.json` in a one-line PR, merged before
   its batch.
3. In the web app, as the editor: Profile, API Auth Token, create one.
4. Run a batch during the day, a few hundred files at a time:

   ```sh
   PAPERLESS_API_TOKEN=<editor's token> scripts/paperless-import.py ~/homelab-backups/paperless-import/<source> --limit 300
   ```

   Expected: `import:<source>: in <n>, created <c>, duplicates <d>, failed <f>`,
   the failures by reason class, and the path of the local report
   (`~/homelab-backups/paperless-import/.reports/<source>-<UTC>.csv`: one
   row per file with its status, document id and reason). Exit 0 without
   failures, 1 with failures, 2 when it stopped before the first upload
   (missing tag, non-generic name, no token).
5. Run it again until it uploads nothing new: a file whose content is
   already in Paperless counts as a duplicate and is not uploaded. The
   script looks up each file's SHA-256 (`checksum__iexact`) itself, because
   Paperless consumes a duplicate unless
   `PAPERLESS_CONSUMER_DELETE_DUPLICATES` is set, and it is not. A failed
   upload is not retried within a run, so a server error after Paperless
   queued the file never adds a second copy.
6. Delete the editor's token after the last batch.

Every file is uploaded as the editor with its tag, one at a time, and the
script waits for its consumption. The file names stay in the local report;
the counts of each batch go into this page.

## Backups, export and restore

`paperless/paperless-backup`, 02:30 UTC, one Job in three steps:

1. `db-copy`: a consistent copy of `db.sqlite3` through SQLite's backup API,
   checked with `PRAGMA integrity_check`.
2. `export`: `document_exporter` on that copy into the PVC `paperless-export`:
   the originals, the archived PDFs and `manifest.json`, with the readable
   file names above, plus `export-meta.json` with the document count.
3. `restic`: four snapshots in `paperless/media` on S3, tags
   `paperless-db`, `paperless-media`, `paperless-data`, `paperless-export`.

A failed step fails the Job before restic starts and pages as
`KubeJobFailed`. The export passphrase (Secret `paperless-export`) encrypts
only the social account tokens in `manifest.json`; the documents and every
other field stay plain.

Reading the documents without Paperless: restore the tag `paperless-export`
with the steps in [backups.md](backups.md#how-to-restore), for example
`restic restore latest --tag paperless-export --target <dir>`. The result is
plain PDFs and originals in `<year>/<document type>/` and a JSON manifest.

Every month (the 3rd, 19:00 UTC) `backup-verify/backup-verify-paperless`
restores the newest export and imports it into a throwaway Paperless in its
own pod. It passes when the imported documents, `manifest.json` and
`export-meta.json` count the same and a random PDF opens.
`PaperlessRestoreStale` fires after 35 days without a pass (`action:
review`: Alerts dashboard, no notification)
([runbook](runbooks/alerts/PaperlessRestoreStale.md)). Schedule and
retention: [backups.md](backups.md).

## Ingest canary

`paperless/paperless-canary`, at 01:00, 07:00, 13:00 and 19:00 UTC, as the
user `canary` (token in Secret `paperless-canary`):

1. It deletes, and empties from the trash, any `canary <number>` page an
   earlier run left behind, consumed after that run gave up (log line
   `leftovers: <n>`).
2. It uploads a generated one-page PDF with a random 12-digit number,
   drawn as an image so OCR has to read it (digits only: no look-alike
   letters).
3. It polls a full-text search for the number every 5 s, for up to 15 minutes.
4. It deletes the page and empties it from the trash.
5. It pushes `paperless_canary_success` and
   `paperless_canary_duration_seconds` to the Pushgateway.

It covers the path a web upload takes once it leaves the browser: the
API, the queue, OCR and the search index. Its hours stay clear of the 02:30
backup, whose export would fail on a document purged mid-run.

The Homelab / Data protection dashboard shows the last success and the
upload-to-findable time over 7 days. `PaperlessIngestFailing` pages after 13
hours without a success; `PaperlessIngestSlow` fires when two successful
runs in a row take over 5 minutes (`action: review`: Alerts dashboard, no
notification). Both runbooks are in `docs/runbooks/alerts/`.

Run it by hand:

```sh
kubectl -n paperless create job --from=cronjob/paperless-canary canary-now
kubectl -n paperless wait --for=condition=complete --timeout=25m job/canary-now
kubectl -n paperless logs job/canary-now
kubectl -n paperless delete job canary-now
```

Expected: `PASS findable after <n> s`.

## Why it is like this

- One way in, the web app. It works from a phone browser, so a mail import,
  a scanner folder or an app would add credentials and moving parts for
  nothing day to day. Another way in is a new issue.
- No source tags. There is one way in, and imported documents carry
  `import:<source>`, so a document without one came through the web app;
  a `source:web` tag would add nothing.
- No storage paths. The global `PAPERLESS_FILENAME_FORMAT` already gives
  one tree per year and document type, the layout the export and a reader
  without Paperless need. A storage path overrides it per document, and
  matching would have to pick it right every time. A type that needs
  another layout first needs `apply.py` to apply storage paths: today it
  applies groups, document types, tags, custom fields, saved views and
  workflows only, and ignores any other key in `paperless.json`.
- No archive serial numbers. ASN stickers only pay off when paper is kept
  in numbered boxes; they can be added later without re-filing.
- Git owns the taxonomy. Changes are reviewed and kept with the repo; the
  editor files documents and correspondents. Rejected: configuring it in the
  UI, where the backup is the only record.
- Correspondents are not in git: they are real names, and the repository is
  public. Rejected: correspondents in git even SOPS-encrypted (the names
  would be in every clone's history, and they change as letters arrive).
- Matching is explicit (`Any` keywords, `Regex`) because Paperless'
  automatic classifier needs training data a new archive does not have; a
  type moves to `Auto` in git once 20 documents carry it. When several
  types match, Paperless keeps the first by name, so the corpus test keeps
  keywords from colliding instead of the alphabet deciding.
- Each person owns their documents and correspondents, and Paperless's
  object permissions keep them apart, so one instance with its backups,
  export and restore test serves everyone. Types and tags are shared
  because the retention periods and the matching tests hang on them in git.
  Personal tags and views are not offered: a member who may add tags can
  also create ownerless ones that everyone sees.
- `members` is filled two ways, `PAPERLESS_SOCIAL_ACCOUNT_DEFAULT_GROUPS`
  at the first login and `apply.py` on every run, so accounts from before
  the group and any login the default missed are covered. Rejected:
  relatives and friends on the SOPS member list (a PR per person),
  Keycloak group sync (`PAPERLESS_SOCIAL_ACCOUNT_SYNC_GROUPS`; the roles
  inside Paperless are not the Keycloak groups), the env default alone
  (no reconciliation).
- The household share is a nightly pass, not a workflow: no Paperless
  workflow trigger filters on the owner. Rejected: an hourly run (24 Jobs
  a day for finished paperwork; one schedule line if wanted), a webhook to
  an in-cluster service (a new service with credentials), and keeping the
  `share` workflow and revoking at night (everyone's uploads readable by
  the readers until then).
- Members have no file-task view and no share links: tasks without an
  owner carry other people's file names, and a share link is a public URL
  outside Keycloak. Rejected: giving the unowned upload tasks an owner and
  counting them every night; it depends on serializer fields nobody has
  checked, and the scheduled jobs' results would still show to every
  member. Members may list accounts and groups, because the only
  groups are everyone, the partner and the operator, and sharing with one
  relative needs the account list.
- Ownerless objects fail the nightly run and are not fixed by it. Rejected:
  giving them to `nedsi-admin` (it takes a document from a person who
  removed the owner on purpose) and a paging alert (only people who
  already share the instance are exposed, by their own action).
- `automation` works through the public `/api/` with a superuser token.
  The alternative, a Django script in a Job pod on the live SQLite file,
  would be a second writer to the database and depend on Paperless'
  internal models, which change between majors; the REST API is versioned
  and `apply.py` is tested against a fake of it. The token lives in SOPS
  and is rotated through `ci/secret-rotation.tsv`.
- The nightly export makes the archive readable without Paperless. It runs
  inside the backup Job, as an init container after the database copy, so
  restic only ever snapshots a finished export and the counts come from one
  point in time. Rejected: a separate export CronJob, which races the
  backup when the export runs long; copying the database through
  `kubectl exec`, which gives a CronJob `pods/exec` rights. The copy uses
  SQLite's backup API on a read-write mount because the live database is in
  WAL mode, and a read-only reader misses the WAL's recent pages.
- The export lives on iSCSI (`paperless-export`), not on an NFS share the
  Mac could browse: the NAS exports are open to the whole LAN until #721
  scopes them, and the export is every document in plain files.
- SQLite stays: [runbooks/paperless-postgres.md](runbooks/paperless-postgres.md)
  explains why.
