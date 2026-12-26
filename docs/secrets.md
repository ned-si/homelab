# Secrets

Every credential the cluster needs is a SOPS-encrypted file in git, encrypted to
one age key. Argo CD decrypts them at sync time with KSOPS. The private key has
exactly three copies, listed below: the Mac that runs this repository, the
password manager and the Secret `argo/sops-age`.

## The key

- Public key (recipient): the `age:` entries in `.sops.yaml`.
- Private key: `~/.config/sops/age/keys.txt` on the Mac (mode 600), the
  password manager, and `argo/sops-age` (key `keys.txt`), mounted into the
  repo-server at `/sops-age/keys.txt`.

Lose it and every secret must be recreated; leak it and every secret in git,
including history, is readable. Check that the three copies agree:

```sh
age-keygen -y ~/.config/sops/age/keys.txt
grep -o 'age1[0-9a-z]*' .sops.yaml | sort -u
kubectl -n argo get secret sops-age -o jsonpath='{.data.keys\.txt}' | base64 -d | age-keygen -y
```

Expected: the same `age1...` public key three times, and nothing else.

## Layout

| Directory | Files (`*.sops.yaml`) | Application |
| --- | --- | --- |
| `infrastructure/secrets/` | `cloudflare-cert-manager`, `cloudflare-external-dns`, `democratic-csi-iscsi` | `secrets-infrastructure` (wave -25) |
| `platform/secrets/` | `keycloak-admin`, `grafana-oidc`, `grafana-admin`, `s3-backup`, `alertmanager-notify`, `argocd-notifications`, `argocd-oidc`, `cnpg-backup-s3`, `usage-exporter`, `aws-exporter`, `outside-probe`, `keycloak-proxy-clients`, `tailscale-operator`, `headlamp-sso`, `hubble-sso`, `keycloak-automation`, `keycloak-pentest`, `keycloak-smtp`, `syncthing-sso`, `paperless-export`, `node-autorecover-bmc`, `grafana-datasource-ha-statistics` | `secrets-platform` (wave -25) |
| `apps/secrets/` | `immich-config`, `mealie-oidc`, `mealie-households`, `paperless-secrets`, `paperless-automation`, `paperless-canary`, `paperless-export`, `paperless-config`, `plex-claim`, `recyclarr-api-keys`, `theater-sso`, `homelab-dashboard-push`, `homelab-dashboard-github`, `seerr`, `evohome`, `ha-statistics-reader`, `energy-tariffs` | `secrets-apps` (wave -25) |
| `esphome/secrets/` | `esphome` (build secrets of the solar bridge, decrypted only by `scripts/esphome.sh`) | none, not applied |

Each file is a Kubernetes Secret with its own `metadata.namespace`; only
`data`/`stringData` values are encrypted (`.sops.yaml`), so names and namespaces
stay readable in a diff. Each has a `.example` template next to it that says
what the value is and how to generate it. Each Application's directory has
a `secret-generator.yaml` that lists the files KSOPS decrypts.
`esphome/secrets/` has no generator, and Argo CD never reads it.

The three Application directories are the only ones Argo CD builds with
kustomize, and the only ones not rendered into `deploy/`: rendering them
would write plaintext.

Not here, on purpose: PostgreSQL passwords. CloudNativePG generates them into
`<cluster>-app` Secrets, so they never exist in git in any form.

The exception is a managed role, for which CloudNativePG generates no
password: `ha_statistics_reader`, Grafana's read-only login on Home
Assistant's statistics. Its password is generated locally and sealed twice
with one value, `apps/secrets/ha-statistics-reader.sops.yaml` (namespace
`home`, for the role) and
`platform/secrets/grafana-datasource-ha-statistics.sops.yaml` (namespace
`monitoring`, for the datasource), because nothing copies a Secret across
namespaces.

No hand-set key in a chart-managed Secret either: a chart upgrade can rewrite
it. The Argo CD Keycloak client secret is its own sealed Secret,
`argocd-oidc-keycloak`, not a key of `argo/argocd-secret`.

## Everyday work

Edit a sealed file (decrypts to a temp file, opens `$EDITOR`, re-encrypts on
save):

```sh
task secrets:edit -- platform/secrets/keycloak-admin.sops.yaml
```

Never decrypt in place and re-encrypt by hand: that is how plaintext gets
committed. Never edit a sealed file in a text editor either: the SOPS MAC covers
every value, so even a metadata change makes the whole file fail to decrypt, at
Argo CD sync time.

Add a new secret:

```sh
cp apps/secrets/<name>.sops.yaml.example apps/secrets/<name>.sops.yaml
$EDITOR apps/secrets/<name>.sops.yaml          # real values
task secrets:seal -- apps/secrets/<name>.sops.yaml
task secrets:leak-check
```

Then add `- ./<name>.sops.yaml` to that directory's `secret-generator.yaml`.
Seal first, list second: a listed file that does not exist fails the whole
`secrets-<layer>` Application and every Secret in it.

Merge a new Secret in its own pull request, before the one that uses it.
Sync waves order the Applications only when their layer syncs them; on a
merge each Application notices the new commit on its own poll, so
`secrets-apps` can sync minutes after the app (Home Assistant waited 5
minutes in `CreateContainerConfigError` for `home/evohome`, #2681). `ci`
takes longer than that, and the consumer's branch has to pass it again on
top of the Secret, so the Secret is in the cluster first. Repo-policy rule
`secret-before-consumer` fails a pull request whose pods need a Secret it
adds, unless a pod on `main` already needed it. An Argo CD hook Job (such
as `keycloak-realm-settings`) counts its `optional` references too: it runs
once per sync and skips a Secret that has not synced yet (#1620).

Bulk sealing: `task secrets:seal:all` fills every template from
`secrets.local.env` (git-ignored, plaintext, mode 600, kept only on the Mac) and
proves each file decrypts. Keep the password manager as the record of every
value; `secrets.local.env` is a working file.

The AWS canary key is the exception: it never passes through
`secrets.local.env` or the password manager. AWS creates it on the `tofu`
apply (IAM user `ned-si-homelab-backups-admin`, no permissions), and the
operator seals it from the state:

```sh
aws login --profile homelab --region eu-central-1
scripts/canary-aws-seal.sh             # --rotate to replace the sealed file
```

It pipes `tofu output -json canary_access_key` into `sops --encrypt` and
writes `platform/secrets/s3-backup-admin.sops.yaml` (Secret
`backup-verify/s3-backup-admin`), then proves the file decrypts. Expected:
the path on stdout and nothing else; on any failure exit 1 and no file (an
existing one is kept). No plaintext file is written, and no scanner
allowlist names the decoy: a scanner that flags it means plaintext leaked,
so rotate it ([canary-tokens.md](runbooks/canary-tokens.md)).

## Read-only automation access

Tools that only inspect the platform (MCP servers, agents) get read-only
credentials that live outside the repository, under `~/homelab-backups/agent/`
(mode 600):

| Credential | Defined in | Grants |
| --- | --- | --- |
| Kubernetes ServiceAccount `kube-system/agent-readonly` | `platform/agent-access/rbac.yaml` | ClusterRole `view` plus read on nodes; no Secrets, no exec |
| Argo CD account `agent` (API key only) | `bootstrap/argocd-values.yaml`, `accounts.agent` | `role:readonly` |
| Grafana service account `agent-readonly` | Grafana API (Grafana has no service account provisioning); kept in `grafana.db` on PVC `monitoring/kube-prometheus-stack-grafana`, so it survives restarts | Viewer |

Kubernetes kubeconfigs hold short-lived tokens only (no token Secret, finding
P8 of the 2026-11-10 assessment). Mint one with the operator's kubeconfig
(prints the file and its expiry, never the token; default 12h):

```sh
scripts/agent-kubeconfig.sh readonly            # kubeconfig-readonly
scripts/agent-kubeconfig.sh pentest-setup 4h    # kubeconfig-pentest-setup, per run
```

A token is not renewed: after its 12 hours the kubeconfig gets `Unauthorized`.
On the operator's Mac a session-start hook re-mints `kubeconfig-readonly`
when it has under 6 hours left, so every agent session starts with a working
one. With `KUBECONFIG` set to it:

```sh
kubectl auth can-i list pods -A                                   # yes
kubectl auth can-i get secrets -A                                 # no
kubectl auth can-i create pods --subresource=exec -A              # no
kubectl auth can-i create pods --subresource=portforward -A       # no
kubectl auth can-i create deployments -A                          # no
kubectl auth can-i create serviceaccounts --subresource=token -A  # no
```

The pentest setup credential (ServiceAccount
`pentest/pentest-setup`, `platform/pentest/rbac.yaml`, docs/pentest/README.md
Setup credentials) is minted per run, so its pod-create in `theater` exists
only while a run is going. Its check:
`kubectl auth can-i create pods -n pentest` is `yes`,
`kubectl auth can-i get secrets -n pentest` is `no`. A token cannot be
revoked before it expires; to cut one early, delete and recreate the
ServiceAccount.

Argo CD token: `argocd account generate-token --account agent`
as an admin. Grafana token: Administration, Service accounts,
`agent-readonly`, Add token. Revoke the Argo CD token
(`argocd account delete-token`) or the Grafana token.

## Rotation periods

Every sealed file has a row in `ci/secret-rotation.tsv`: its class and the
date its values were last set. The class sets how long a value may live:

| Class | Period | What |
| --- | --- | --- |
| `api-token` | 180 days | Keys and tokens for an outside system or the NAS: AWS IAM keys (`s3-backup`, `cnpg-backup-s3`, `aws-exporter`), Cloudflare, the GitHub token (`argocd-notifications`), TrueNAS (`democratic-csi-iscsi`), the read-only healthchecks.io key (`outside-probe`), and `usage-exporter`, whose Jellyfin key is admin-level, and the Plex account token |
| `credential` | 365 days | Passwords, OIDC client secrets and app API keys inside the homelab |
| `static` | on compromise only | `talsecret` (the Talos PKI; rotating it is a CA rotation), `alertmanager-notify` (the ntfy topic and the heartbeat URL; a new topic means re-subscribing the phone), `plex-claim` (single use) |

An Actions secret with no sealed copy gets its own row,
`actions-secret:<NAME>`: `SCORECARD_TOKEN` (`api-token`; a fine-grained token,
read-only on this repository, that lets Scorecard read branch protection) and
`OUTSIDE_PROBE_PING_URL` (`static`, like the heartbeat URL: the ping URL of
the healthchecks.io check `homelab-outside`, also in the encrypted
`bootstrap/outside-probe` state and the outside probe function's encrypted
configuration). A leaked ping URL lets someone send fake rounds; rotate it
from the check's page, set the Actions secret again (value on stdin) and
re-run the `tofu` workflow on `main`.

Credentials outside git follow the same classes: the Actions secret
`AUTO_ROLLBACK_TOKEN` (the same value as `argocd-notifications`, so the same
row), `NTFY_TOPIC` (`static`), the NAS root password and the DNS registrar
and Cloudflare account logins (`credential`). Nothing checks the last three;
rotate them with their sealed neighbours.

Checks (dates only, never a value):

- `scripts/ci/secret_rotation.py coverage` (repo-policy, every pull request):
  every `*.sops.yaml` has exactly one row, no row is stale (an
  `actions-secret:` row is stale when no workflow reads the secret), classes
  and dates are valid.
- `scripts/ci/secret_rotation.py age` (workflow `secret-age`, Mondays 07:00
  UTC): any row past its period fails the run, and the failure posts to ntfy.
  Rows due within 30 days are listed in the run log.

Run both locally:

```sh
python3 scripts/ci/secret_rotation.py coverage
python3 scripts/ci/secret_rotation.py age
```

Expected: `secret-rotation <mode>: <n> row(s), 0 failure(s), ...` and exit 0.
After a rotation (below), set the file's date in `ci/secret-rotation.tsv` to
the day of the change, in the same pull request. A new sealed file gets its
row in the pull request that adds it.

## Rotating a credential

The general pattern: create the new value at its source, put it in the sealed
file, merge, let Argo CD sync, restart the consumer if it reads the value only
at start, prove the new value works and the old one is refused, then record the
new value in the password manager.

| Credential | Source of truth | Sealed file, key | Notes |
| --- | --- | --- | --- |
| Keycloak admin | Keycloak master realm (`kcadm.sh set-password`) | `platform/secrets/keycloak-admin.sops.yaml`, `password` | `KC_BOOTSTRAP_ADMIN_PASSWORD` only applies to an empty database: change the user in Keycloak first, then bump `kubectl.kubernetes.io/restartedAt` in `platform/keycloak/deployment.yaml`. Its OTP is not in git: reset it as in [keycloak-otp.md](runbooks/keycloak-otp.md#reset-a-lost-authenticator) |
| Keycloak automation client `realm-settings` (master realm) | the sealed file: the `keycloak-realm-settings` Job sets it on the client | `platform/secrets/keycloak-automation.sops.yaml`, `REALM_SETTINGS_CLIENT_SECRET` | `secrets.local.env` key `KEYCLOAK_REALM_SETTINGS_CLIENT_SECRET`. Rotate in Keycloak first: master realm, Clients, `realm-settings`, Credentials, Regenerate; put the new value in `secrets.local.env`, re-seal the file, merge. The Job reads the Secret at start, so it must already match the client |
| Keycloak pentest setup client `pentest-setup` (`homelab` realm) | the sealed file: the `keycloak-realm-settings` Job sets it on the client | `platform/secrets/keycloak-pentest.sops.yaml`, `PENTEST_SETUP_CLIENT_SECRET` | generated, in no password manager; it can manage only the pentest test user. Rotate: generate a new value (the template's command), re-seal, merge; the Job sets it on the next sync |
| Keycloak SMTP login (sender `homelab@nedsi.io`, 365 days) | Proton, Settings, All settings, IMAP/SMTP, SMTP tokens: one token for that address, no expiry | `platform/secrets/keycloak-smtp.sops.yaml`, `SMTP_USER`, `SMTP_PASSWORD`; `secrets.local.env` keys `HOMELAB_SMTP_USER`, `HOMELAB_SMTP_TOKEN` | Reach: sends mail as that address only. Generate a new token, put it in `secrets.local.env`, re-seal, merge; the `keycloak-realm-settings` Job writes it to the realm on the sync. Check: realm `homelab`, Realm settings, Email, Test connection. Then delete the old token in Proton |
| OIDC client secrets (Grafana, Immich, Mealie, Paperless) | Keycloak, Clients, *client*, Credentials, Regenerate | `grafana-oidc`, `immich-config` (inside `immich-config.yaml`), `mealie-oidc`, `paperless-secrets` (`PAPERLESS_SOCIALACCOUNT_PROVIDERS`) | |
| Home Assistant statistics reader (365 days) | the sealed files, generated with the template's command | `apps/secrets/ha-statistics-reader.sops.yaml`, `password` (Secret `home/ha-statistics-reader`), and `platform/secrets/grafana-datasource-ha-statistics.sops.yaml`, `secureJsonData.password` in `ha-statistics.yaml` (Secret `monitoring/grafana-datasource-ha-statistics`) | Reach: `SELECT` on Home Assistant's three statistics tables and `homelab.tariffs`, from inside the cluster only. Generate one value, reseal both files in one PR, merge; CloudNativePG sets the new password on the role (`cnpg.io/reload`) and the sidecar reloads the datasource. The Grafana panels on `ha-statistics` fail between the two syncs |
| Energy tariff periods (not a credential) | the utility's yearly tariff sheet | `apps/secrets/energy-tariffs.sops.yaml`, `tariffs.csv` | Sealed because the prices identify the utility. Add the next period's line ahead with `task secrets:edit`, merge; the next `home` sync loads it into `homelab.tariffs` |
| Grafana built-in `admin` (break-glass) | the sealed file; Grafana stores it in `grafana.db` | `platform/secrets/grafana-admin.sops.yaml`, `admin-password` (Secret `monitoring/grafana-admin`); `secrets.local.env` key `GRAFANA_ADMIN_PASSWORD` | Grafana reads it only when it creates `grafana.db`: after a change, set it with `grafana cli admin reset-admin-password` and restart the pod, as in [grafana-break-glass.md](runbooks/grafana-break-glass.md#rotate) |
| Argo CD OIDC client secret | Keycloak, Clients, `argocd`, Credentials, Regenerate | `platform/secrets/argocd-oidc.sops.yaml`, `clientSecret` (Secret `argo/argocd-oidc-keycloak`); `secrets.local.env` key `ARGOCD_OIDC_CLIENT_SECRET` | re-seal, merge; `argocd-server` reads the Secret without a restart. Logins fail between the Regenerate and the sync |
| Seerr API key (365 days) | the sealed file, generated with the template's command | `apps/secrets/seerr.sops.yaml`, Secret `seerr`, `API_KEY` | Reach: Seerr's admin API, from the internet too (Seerr is public, no gate): rotate at once if it leaks. Seerr reads it at start: re-seal, merge, restart `seerr`. The same Secret copies `PLEX_TOKEN` from `plex-token`, `RADARR_API_KEY` and `SONARR_API_KEY` from `recyclarr-api-keys`: rotate those together |
| Mealie `mealie-households` API token (180 days) | Mealie: an API token of the admin `nedsi-admin`, named `mealie-households` (User profile, API Tokens, or `POST /api/users/api-tokens`) | `apps/secrets/mealie-households.sops.yaml`, `MEALIE_API_TOKEN`; `secrets.local.env` key `MEALIE_HOUSEHOLDS_TOKEN` | Reach: Mealie tokens have no scope, so this one is a full Mealie admin, from the internet too (`https://cook.lilalala.com/api/`). Only `mealie-households` uses it (`apps/mealie/households.yaml`). Create the new token, re-seal, merge, then delete the old one in API Tokens; the next run reads the Secret at start |
| Paperless admin | `manage.py changepassword` in the pod | `paperless-secrets`, `PAPERLESS_ADMIN_PASSWORD` | |
| Paperless `automation` API token (180 days) | Paperless: the `rest_framework.authtoken` `Token` of the user `automation`, deleted and re-created with `manage.py shell` in the pod (the container already runs as uid 1000) | `apps/secrets/paperless-automation.sops.yaml`, `PAPERLESS_API_TOKEN`; `secrets.local.env` key `PAPERLESS_AUTOMATION_TOKEN` | Reach: `automation` is a Paperless superuser with no usable password, so the token reads and changes every document, correspondent, tag and setting, and it works on the public `https://archive.lilalala.com/api/`: a leaked token works from the internet until the token is deleted. Only `paperless-apply` (PostSync) and `paperless-apply-nightly` use it (`apps/paperless/apply.yaml`). Re-seal, merge; both read the Secret at start, and the old token stops working once it is deleted |
| Paperless `canary` API token (180 days) | the sealed file: generated locally (`openssl rand -hex 20`) and set as the `rest_framework.authtoken` `Token` key of the user `canary` with `manage.py shell` in the pod (the container already runs as uid 1000) | `apps/secrets/paperless-canary.sops.yaml`, `PAPERLESS_API_TOKEN`; `secrets.local.env` key `PAPERLESS_CANARY_TOKEN` | Reach: `canary` has no group and no superuser flag, only add, view and delete document, so the token sees and deletes only the canary's own pages, through the public `/api/` too. Only `paperless-canary` uses it (`apps/paperless/canary.yaml`). Set the new key on the user, re-seal, merge; the next run reads the Secret at start |
| Paperless export passphrase (on compromise only) | the sealed files, generated once | `apps/secrets/paperless-export.sops.yaml` and its copy for the restore test `platform/secrets/paperless-export.sops.yaml`, `passphrase`; `secrets.local.env` key `PAPERLESS_EXPORT_PASSPHRASE` | Encrypts only the social account tokens in the export's `manifest.json`; the documents and other fields stay plain. Exports taken before a change keep the old value, so keep it in the password manager until their snapshots have expired. Re-seal both files in one PR, merge; the next `paperless-backup` run uses the new value, and `backup-verify-paperless` fails until a new export exists |
| Paperless member list (when someone joins or leaves) | not a credential: who is editor and who is reader | `apps/secrets/paperless-config.sops.yaml`, `config.json` | Personal data, so sealed. `sops edit` the file, merge; the PostSync `paperless-apply` moves the accounts ([paperless.md](paperless.md#access)) |
| homelab-dashboard push key (365 days) | the sealed file: generated with `openssl genpkey -algorithm ed25519` and piped into sops, as in the template | `apps/secrets/homelab-dashboard-push.sops.yaml`, `private-key` (collector only); the public key in `apps/homelab-dashboard/push-pubkey.yaml`, `public-keys` | Reach: signs snapshots the web pods accept, so a leaked key can change the public figures on the dashboard, nothing else. Three merges: add the new public key next to the old one; reseal the private key; drop the old public key. The web pods re-read the keys every 30 s; restart the collector after the reseal syncs |
| homelab-dashboard GitHub token (no expiry, reviewed every 365 days) | GitHub, Settings, Developer settings, Fine-grained tokens: Public repositories, read-only, no expiry (accepted: it reads only public data) | `apps/secrets/homelab-dashboard-github.sops.yaml`, `token` (collector only); `secrets.local.env` key `HOMELAB_DASHBOARD_GITHUB_TOKEN` | Reach: public data only, at a higher rate limit. Without it the collector calls GitHub anonymously once an hour. Regenerate, re-seal, merge, restart the collector; on a `401` it logs `github token rejected` and `homelab_dashboard_github_token_valid` drops to 0 |
| TrueNAS API key | TrueNAS UI, API Keys | `democratic-csi-iscsi`, `apiKey` in `driver-config-file.yaml` | restart the democratic-csi controller and node pods, test a volume attach, then delete the old key |
| TrueNAS SSH key | new keypair, public key on the NAS | `democratic-csi-iscsi`, `privateKey` | remove the old public key from the NAS afterwards |
| Cloudflare tokens | Cloudflare dashboard: one token per consumer, Zone Read + DNS Edit on `lilalala.com` only | `cloudflare-cert-manager`, `cloudflare-external-dns`, `api-token` | check external-dns logs and a certificate renewal, then revoke the old token |
| Automatic rollback GitHub token | GitHub, fine-grained token, `ned-si/homelab` only, Contents + Pull requests + Issues + Commit statuses read and write | `platform/secrets/argocd-notifications.sops.yaml`, `github-token`, and the Actions secret `AUTO_ROLLBACK_TOKEN` | the same value in both places; see [decisions.md](decisions.md#automatic-rollback) |
| S3 backup keys, `RESTIC_PASSWORD` | `bootstrap/aws-backup` outputs | `platform/secrets/s3-backup.sops.yaml` | the same `RESTIC_PASSWORD` in every namespace; changing it needs `restic key add` on every repository first |
| Usage exporter keys (180 days) | Immich: Account Settings, API Keys, permission `server.statistics` only. Jellyfin: Dashboard, API Keys, app `usage-exporter`; Jellyfin keys cannot be scoped, so this one is admin-level. Plex: `PLEX_TOKEN` is a copy of `apps/secrets/plex-token.sops.yaml` and rotates with it (Plex has no read-only token). Audiobookshelf and Calibre-Web: the local users `usage-exporter`, read-only, made as in [books.md](books.md#login) | `platform/secrets/usage-exporter.sops.yaml`, `IMMICH_API_KEY`, `JELLYFIN_API_KEY`, `PLEX_TOKEN`, `AUDIOBOOKSHELF_API_KEY`, `CALIBRE_WEB_USER` (not secret), `CALIBRE_WEB_PASSWORD`; `secrets.local.env` keys `USAGE_IMMICH_API_KEY`, `USAGE_JELLYFIN_API_KEY`, `USAGE_PLEX_TOKEN`, `USAGE_AUDIOBOOKSHELF_API_KEY`, `USAGE_CALIBRE_WEB_PASSWORD` | re-seal per the template; once `secrets-platform` has synced, bump `restartedAt` in `platform/usage-exporter/deployment.yaml` in a second pull request (in the same one the pod can restart before the Secret changes); check `usage_source_up` is 1, then delete the old key in the app. Only the exporter pod is allowed to Jellyfin by `jellyfin-usage` (`infrastructure/network-policies/15-theater-metrics.yaml`), which only binds once theater enforcement is on; Jellyfin is public at `cinema.lilalala.com`, so a leaked key works from anywhere until it is deleted |
| healthchecks.io read-only key (180 days) | healthchecks.io, the heartbeat's project, Settings, API Access: the read-only key | `platform/secrets/outside-probe.sops.yaml`, `api-key` (Secret `monitoring/outside-probe`); `secrets.local.env` key `HEALTHCHECKS_READONLY_KEY` | Reach: reads the project's checks and their pings, changes nothing; it cannot see the ping URLs. Create a new read-only key, re-seal, merge, restart `outside-probe-exporter` once `secrets-platform` has synced; check `outside_probe_source_up` is 1, then revoke the old key. Sealed as `PENDING-HEALTHCHECKS_READONLY_KEY` until the key exists |
| github-exporter GitHub token (no expiry, reviewed every 365 days) | GitHub, Settings, Developer settings, Fine-grained tokens: Public repositories, read-only, no expiry (accepted: it reads only public data) | `platform/secrets/github-exporter-github.sops.yaml`, `token` (Secret `monitoring/github-exporter-github`); `secrets.local.env` key `GITHUB_EXPORTER_GITHUB_TOKEN` | Reach: public data only, at 5,000 requests an hour instead of 60 per IP. Without it the exporter calls GitHub anonymously and a restart can wait up to an hour for its first collection. Regenerate, re-seal, merge; the mounted file updates in place, the next collection uses it (`"token": true` in the `starting` log line after a restart). Sealed as `PENDING-GITHUB_EXPORTER_GITHUB_TOKEN` until the token exists |
| AWS canary key (IAM user `ned-si-homelab-backups-admin`, on a touch or a leak only) | `bootstrap/aws-backup` output `canary_access_key`; in no password manager | `platform/secrets/s3-backup-admin.sops.yaml`, Secret `backup-verify/s3-backup-admin` (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION`) | A decoy that grants nothing ([canary-tokens.md](runbooks/canary-tokens.md)). New key by hand, the `tofu` workflow refuses a replacement: `scripts/tofu.sh bootstrap/aws-backup apply -replace=aws_iam_access_key.canary`, then `scripts/canary-aws-seal.sh --rotate`, merge, run the `aws-key` drill |
| CNPG S3 key (IAM user `ned-si-homelab-backups-cnpg`) | `bootstrap/aws-backup` outputs `cnpg_access_key_id`, `cnpg_secret_access_key`; `secrets.local.env` keys `CNPG_S3_ACCESS_KEY_ID`, `CNPG_S3_SECRET_ACCESS_KEY` | `platform/secrets/cnpg-backup-s3.sops.yaml`, Secret `cnpg-backup-s3` (`ACCESS_KEY_ID`, `ACCESS_SECRET_KEY`) in immich, keycloak, mealie, theater, home, seerr | rotate with a new `aws_iam_access_key`, re-seal, then check `ContinuousArchiving` on every cluster |

## A config read only at start

A workload that reads a sealed file only at start keeps the old value after
a merge that changes only the Secret: the Deployment is unchanged, so
nothing rolls. Restarting it in the same pull request races `secrets-<layer>`
(the two Applications sync independently), and a Secret under a new name
fails repo-policy `secret-before-consumer`. The pattern, first used by evcc
(#2979, `apps/evcc/deployment.yaml`, `scripts/evcc-config.sh edit`):

1. The Secret keeps its name and gets a key `revision`, the UTC time of the
   edit (`yyyymmdd-hhmmss`). It is not secret, but sops encrypts every
   `stringData` value.
2. The pod template carries the same value in the annotation
   `homelab.lilalala.com/config-revision`. A new value rolls the pod.
3. An init container mounts the Secret volume (with the `revision` item, no
   `subPath`, so the kubelet updates it in place), reads the annotation
   through the downward API (`fieldRef`
   `metadata.annotations['homelab.lilalala.com/config-revision']`) and waits
   until the mounted `revision` file equals it. It gives up after 10
   minutes with both values in its log; the pod then crash-loops in its
   init container, Argo CD reports the app degraded and the automatic
   rollback reverts the merge.
4. The edit sets both values in one step (`sops set` on
   `["stringData"]["revision"]`, then the annotation), then `task render`.
5. A test fails when the annotation is older than the sealed file's sops
   `lastmodified` by more than 10 minutes, which catches an edit through
   `task secrets:edit` alone. CI cannot decrypt the file, so it cannot
   compare the two values; the init container does, at start.

## Rotating the age key

Two-phase, so Argo CD can always decrypt:

1. Generate a new identity and add it next to the old one, locally and in the
   cluster:

   ```sh
   age-keygen -o /tmp/new-age.txt
   cat /tmp/new-age.txt >> ~/.config/sops/age/keys.txt
   kubectl -n argo create secret generic sops-age \
     --from-file=keys.txt="$HOME/.config/sops/age/keys.txt" \
     --dry-run=client -o yaml | kubectl apply -f -
   ```

   Wait until the repo-server sees both (`/sops-age/keys.txt` updates in place
   within about a minute).
2. Add the new public key to both `age:` lists in `.sops.yaml`, run
   `sops updatekeys -y <file>` on every `*.sops.yaml`, merge, and check every
   `secrets-*` Application syncs.
3. Remove the old public key from `.sops.yaml`, `sops updatekeys -y` every file
   again, merge, check the syncs.
4. Remove the old identity from `~/.config/sops/age/keys.txt` and from
   `argo/sops-age` (same `kubectl apply` as step 1), store the new private key
   in the password manager, delete `/tmp/new-age.txt`.

Re-encrypting to a new key does not protect values already readable with the
old key in git history: rotate the credentials themselves if the old key leaked.

## How Argo CD decrypts

- `bootstrap/argocd-values.yaml` adds an init container (`viaductoss/ksops`)
  that installs `ksops` into the repo-server, mounts `sops-age`, and sets
  `SOPS_AGE_KEY_FILE=/sops-age/keys.txt`.
- `configs.cm.kustomize.buildOptions: --enable-alpha-plugins --enable-exec`,
  because KSOPS is a kustomize exec plugin.

That flag enables exec plugins for every kustomize build on the repo-server.
Pre-rendering everything else into `deploy/` limits it to the three `*/secrets`
directories. The rest of the exposure is accepted for a repository with one
author; a shared cluster would need a per-plugin CMP sidecar instead.

## Checks

None needs the age key, so all run in CI and pre-commit:

- `scripts/leak-check.sh` (`task secrets:leak-check`): no `*.sops.yaml` without
  a SOPS envelope, no private-key armour, no age secret key, no plaintext
  `kind: Secret` payload, and no credential as a literal value anywhere Argo CD
  syncs or renders from (an `env` literal, a `client_secret:` in Helm values),
  including the `.example` templates.
- `scripts/secrets-check.sh` (`task lint:secrets`, strict in CI): every file a
  KSOPS generator lists exists and is sealed. A missing file would otherwise
  pass every other check and stall a whole layer.
- `scripts/placeholder-check.sh` (`task lint:placeholders`): no `REPLACE-ME`,
  `CHANGEME` and similar in anything Argo CD syncs; deferrals go in
  `scripts/placeholder-allowlist.tsv`, each with the command that removes it.
- `scripts/ci/repo_policy.py` rule `secret-before-consumer` (pull requests
  only): no rendered pod needs a Secret that the same pull request adds;
  for hook Jobs, `optional` references count.
- gitleaks on every pull request, and GitHub secret scanning with push
  protection on the repository.

## Failure modes

| Symptom | Cause |
| --- | --- |
| Secret never appears, Application Synced | file not listed in `secret-generator.yaml` |
| `no key could decrypt the data` | `sops-age` missing or holding the wrong key, or `SOPS_AGE_KEY_FILE` wrong |
| A whole layer stuck at its first wave | a `secrets-*` Application cannot render; `scripts/secrets-check.sh` names the file |
| `MAC mismatch` | a sealed file was edited outside `sops` |
| A new pod in `CreateContainerConfigError: secret "<name>" not found` right after a merge | the Secret and its consumer merged together and `secrets-<layer>` has not polled yet; it syncs within minutes, or refresh it in Argo CD |
| `failed to load age identities` on macOS with the key present | sops looks in `~/Library/Application Support/sops/age/keys.txt` on macOS; the `secrets:*` tasks source `scripts/lib/sops-age.sh`, which points it at `~/.config/sops/age/keys.txt` |

## Exposure history

Before the repository became public, its history held plaintext credentials
(NAS root SSH key and API key, Cloudflare token, application admin passwords,
OIDC client secrets). They were moved into SOPS, the values still in use were
rotated or retired, and the history was rewritten; the owner tracks the
remaining items privately. GitHub keeps old commits reachable through
pull-request refs, so treat anything that was ever committed in plaintext as
public.

## Why it is like this

- SOPS with age: secrets can be prepared before the cluster exists (a rebuild),
  git stays the source of truth, and nothing else has to run. Rejected: Sealed
  Secrets (needs the cluster's certificate to encrypt), External Secrets plus a
  vault (another always-on service and its own bootstrap secret; a sealed vault
  after every power cut blocks the cluster).
- One key for the cluster: one person administers it. A second recipient (a
  recovery key) is one more `age:` entry and `sops updatekeys`.
- Rotation age from a dated table in git, not from the cluster: a Secret's
  `creationTimestamp` (`kube_secret_created`) does not move when Argo CD
  updates its values, and `sops.lastmodified` moves on every re-seal, even with
  the same values. Rejected: an in-cluster Prometheus alert on Secret age.
- Grouped per layer, not per app: three exec-plugin directories instead of one
  per app.
