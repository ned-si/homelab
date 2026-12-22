---
kind: area
status: living
created: 2026-10-16
---
# Requirements: access-identity (as-is)

## Introduction

One Keycloak realm (`homelab`) signs users into every app that supports
OIDC; groups decide who reaches which app. Operators reach the cluster from
outside the house over Tailscale only. Secrets live in git, SOPS-encrypted to
one age key. This spec records that behaviour. Detail:
[docs/architecture.md](../../../docs/architecture.md#sessions),
[docs/remote-access.md](../../../docs/remote-access.md),
[docs/secrets.md](../../../docs/secrets.md),
[docs/threat-model.md](../../../docs/threat-model.md).

Non-goals:
- User accounts and group membership in git: they stay in the Keycloak admin
  console, so the public repo holds no names.

## Requirements

### Requirement 1: The realm is code

**User story:** As the operator, I want the realm settings in git and checked
on every sync, so that a console click cannot drift them silently.

#### Acceptance criteria

1. WHEN the `keycloak` Application syncs, THE PostSync Job
   `keycloak-realm-settings` SHALL write every value in
   `platform/keycloak/realm/*.conf` and read it back; a mismatch fails the
   sync. (`kubectl -n keycloak logs job/keycloak-realm-settings`: `ok` lines,
   no `FAIL`; `tests/bash/test_keycloak_realm.sh`)
2. THE app clients SHALL have exact redirect URIs. (`clients.conf`)
3. THE `homelab` realm SHALL detect brute force (`bruteForceProtected`):
   after 10 failures a wait of 60 s that grows to at most 15 minutes, failures
   forgotten after 12 hours, and no permanent lockout. (`sessions.conf`,
   read back by `keycloak-realm-settings`; `tests/bash/test_keycloak_realm.sh`)
4. EVERY client SHALL have `directAccessGrantsEnabled=false`, set and read
   back by the Job. (`apply.sh`; the `keycloak-realm-settings` log)

### Requirement 2: Per-app access by group

**User story:** As the operator, I want a new user to reach nothing until I
put them in a group, and a group to reach only its apps.

#### Acceptance criteria

1. FOR each client in `access.conf`, THE realm SHALL grant the client role
   `access` to exactly the listed groups and bind the client to its own
   browser and direct-grant flows that deny everyone else.
   (`apply.sh`, read back by `keycloak-realm-settings`)
2. WHEN a user outside the groups opens an app, even with an SSO session for
   another app, THE system SHALL show "Access denied". (the check runs after
   the cookie)
3. THE Argo CD local admin SHALL be off. (`admin.enabled: false` in `bootstrap/argocd-values.yaml`)
4. THE realm SHALL have the subgroups of
   `platform/keycloak/realm/groups.conf`, each under its
   parent; they are labels without a role of their own, and their members
   stay in the top-level group.
   ([decisions.md](../../../docs/decisions.md#keycloak-subgroups-are-labels);
   the `keycloak-realm-settings` log, `ok   group <path>=present`)
5. THE group-membership mapper of the client scope `groups` SHALL keep
   `full.path` `false`: the claim lists each of the user's direct groups by
   its name (`friends`, `amicale`), never by its path. THE Job SHALL set
   it and read it back with the other settings that shape the claim; a
   missing scope `groups`, or a count of group mappers in it other than
   one, SHALL fail the Job, which creates neither. (`ok   client scope
   groups mapper full.path=false claim.name=groups multivalued=true
   id.token.claim=true access.token.claim=true userinfo.token.claim=true`)
6. WHEN a subgroup of `groups.conf` is missing, THE Job SHALL create it and
   SHALL NOT delete a group; a live subgroup that `groups.conf` does not
   list SHALL be a `WARN` line, and a role mapped to a subgroup SHALL fail
   the Job. WHEN `groups.conf` is missing or empty, or a line breaks its
   rules (parents first, the parent an audience group of `access.conf`
   outside `mfa_groups`, leaf names unique and never a top-level group's
   name, live or in the realm files), THE Job SHALL fail before its first
   write. (`apply.sh`: `ok   group /<path> role mappings=none`,
   `FAIL groups.conf: ...`, `FAIL group <path>: <leaf> is a top-level
   group`; `tests/bash/test_keycloak_realm.sh`)
7. EVERY friend or relative SHALL be a direct member of their top-level
   group and of their deepest subgroup, so every gate keeps matching the
   top-level name. WHEN a member of a subgroup is not a direct member of
   its top-level group, THE Job SHALL log `WARN group /<path>: <n>
   member(s) not in /<top-level>`, a count without names; nothing alerts
   on it, so the read-back of `GET /users/<id>/groups` in
   [add-a-person.md](../../../docs/runbooks/add-a-person.md) is the
   safeguard.
8. THE scope `groups` SHALL be a default client scope of exactly the
   clients of `groups_scope_clients` in `platform.conf`, and neither
   default nor optional on the other clients of `access.conf`; THE Job
   SHALL read both lists of each client and fail on any other value.
   (`ok   client <client> scope groups=default|absent`)
9. EVERY group name a gate in the repo matches against the groups claim
   (oauth2-proxy `allowedGroups`, Argo CD `policy.csv`, Grafana's
   `role_attribute_path`, Home Assistant's `auth_oidc.roles`, the portal's
   catalogue) SHALL be a top-level group of the realm files, never a leaf
   name of `groups.conf`. An access rule on a subgroup needs its own change
   spec, which teaches `apply.sh` to map a role to a subgroup and allows
   that leaf name explicitly. (repo-policy `keycloak-group-names`,
   `tests/test_repo_policy.py`)

### Requirement 3: Long sessions for users, short for the platform

**User story:** As a household member, I want to log in once per device; as
the operator, I want platform tools to ask again every 12 hours.

#### Acceptance criteria

1. THE realm SHALL keep SSO sessions 30 d idle / 365 d max and offline
   sessions 365 d idle. (`sessions.conf`, read back)
2. WHEN a platform client (`argocd`, `grafana-oauth`, `headlamp`, the
   `security-admin-console`) requests ACR `platform` and the last password
   login is older than 12 h, THE realm SHALL ask for the password again.
   (`platform.conf`, flow `browser-loa`)
3. THE user apps SHALL keep their own sessions for about a year (Mealie,
   Paperless, the theater proxy) or without expiry (Immich).
   (table in [architecture.md](../../../docs/architecture.md#sessions))

### Requirement 4: Remote access without open ports

**User story:** As the operator, I want `kubectl` and a cluster UI from
anywhere, with nothing new exposed on the router.

#### Acceptance criteria

1. THE Tailscale operator SHALL run the Kubernetes API proxy in auth mode,
   mapping tailnet identity to the group `tailnet-admins` (cluster-admin); a
   device without a grant SHALL be denied. (`platform/tailscale-operator/resources/rbac.yaml`;
   `kubectl auth whoami` over the tailnet)
2. WHEN `bootstrap/tailscale/policy.hujson` changes, THE workflow
   `tailscale-policy` SHALL test it on the pull request and apply it on
   merge; a rejected policy fails and posts to ntfy.
3. THE Headlamp UI SHALL be served only at `https://headlamp.lilalala.com`
   on the shared Gateway, only to Keycloak group `admins`, and SHALL read
   without Secrets, exec or writes; an unauthenticated request SHALL get a
   302 to Keycloak. (`platform/headlamp/resources/`: HTTPRoute,
   `headlamp-sso`, RBAC, default-deny CiliumNetworkPolicies)
4. THE exit nodes `home-exit-0` and `home-exit-1` SHALL route members'
   internet traffic only (`autogroup:internet`), not the LAN or the cluster.
   (`platform/tailscale-operator/resources/exit-node.yaml`, `policy.hujson`)
5. THE Talos API SHALL be reachable over the tailnet by the owner and admins
   only, on TCP 50000 to `tag:talos`, and never from the internet; `tag:talos`
   SHALL reach nothing. (`policy.hujson`; platform-talos Requirement 5)
6. EVERY web UI SHALL be a public HTTPRoute behind Keycloak and group
   gating; `kubectl` and `talosctl` SHALL NOT be reachable through the
   Gateway. ([decisions.md](../../../docs/decisions.md#uis-public-behind-sso-cluster-apis-on-the-tailnet))

### Requirement 5: Secrets never in plaintext, never too old

**User story:** As the operator of a public repo, I want no secret readable
in git and every credential rotated on a schedule.

#### Acceptance criteria

1. EVERY Secret in git SHALL be a SOPS file encrypted to the age key, with no
   literal credential anywhere Argo CD syncs. (`scripts/leak-check.sh`,
   `scripts/secrets-check.sh`, `scripts/placeholder-check.sh`, gitleaks,
   GitHub push protection)
2. EVERY `*.sops.yaml` SHALL have one row in `ci/secret-rotation.tsv` with a
   class (`api-token` 180 d, `credential` 365 d, `static`).
   (`secret_rotation.py coverage` in repo-policy; `tests/test_secret_rotation.py`)
3. WHEN a row passes its period, THE weekly workflow `secret-age` SHALL fail
   and post to ntfy. (`secret_rotation.py age`)
4. THE automation credentials SHALL be read-only: ServiceAccount
   `agent-readonly` (no Secrets, no exec), Argo CD account `agent`
   (`role:readonly`), Grafana service account `agent-readonly` (Viewer).
   (`platform/agent-access/rbac.yaml`, `kubectl auth can-i get secrets -A` = `no`)
5. THE trivy ExposedSecretReports SHALL be readable by cluster admins only:
   no ClusterRole granting them SHALL aggregate into `view`, `edit` or
   `cluster-reader`. (MutatingAdmissionPolicy
   `exposed-secret-reports-admin-only`; `kubectl auth can-i list
   exposedsecretreports.aquasecurity.github.io -A
   --as=system:serviceaccount:headlamp:headlamp` = `no`, same for
   `kube-system:agent-readonly`)
6. NO credential SHALL be a key added by hand to a chart-managed Secret: the
   Argo CD Keycloak client secret is the sealed Secret
   `argo/argocd-oidc-keycloak`, and Keycloak SHALL accept it.
   (`scripts/smoke.sh` item 11, `tests/smoke/test_smoke.sh`)

### Requirement 6: A hardened public edge

**User story:** As the operator, I want every public route to send security
headers and the edge scanned weekly.

#### Acceptance criteria

1. EVERY rule of an HTTPRoute on the Gateway's `https` listener SHALL set the
   security response headers. (repo-policy `route-security-headers`)
2. THE weekly `dast` workflow SHALL fail on any HIGH ZAP alert without an
   IGNORE row (with its reason) in `.zap/rules.tsv`, and on a missing
   security header. (`scripts/dast-zap.sh`; `scripts/tls-check.sh` with
   `STRICT_HEADERS=1`)
3. THE namespaces that pass Pod Security `restricted` SHALL enforce it.
   (`infrastructure/namespaces/namespaces.yaml`)

### Requirement 7: OTP for admins

**User story:** As the operator, I want a stolen admin password to be useless
without my phone, while the household keeps logging in with a password only
and automation keeps working.

#### Acceptance criteria

1. WHEN a member of `admins`, `ArgoCDAdmins`, `TheaterAdmins` or
   `HomeAssistantAdmins` (realm role `mfa-required`) logs in with a
   password in the browser, THE realm SHALL require a TOTP code (6 digits,
   30 s, SHA1), and SHALL ask a member without one to enroll
   (`CONFIGURE_TOTP`). (`platform.conf` `mfa_role`, `mfa_groups`,
   `otp_policy`; flows `browser-loa`, `access-<client>`)
2. WHEN any other user logs in, THE realm SHALL ask for OTP only if that user
   set one up. (the `-otp` subflows)
3. WHEN a user logs in to the `master` realm (Keycloak admin console) in the
   browser, THE realm SHALL require password and TOTP. (flow `browser-otp`)
4. THE `keycloak-realm-settings` Job SHALL log in with the master client
   `realm-settings` (client credentials), and SHALL bind `browser-otp` and
   turn off the password grant of every master client only after that login
   works. (`platform.conf` `automation_client`, `apply.sh`)
5. A lost authenticator SHALL be recoverable without the admin console.
   ([keycloak-otp.md](../../../docs/runbooks/keycloak-otp.md#break-glass))
6. THE `master` realm SHALL run the brute-force detection of `homelab`, and
   both realms SHALL keep login and admin events for 7 days.
   (`platform.conf` `master_fields`, `events_expiration`; read back by
   `keycloak-realm-settings`)

### Requirement 8: Apps with their own sign-in

**User story:** As the operator, I want the few apps outside Keycloak to
admit only the people I share them with, so that skipping SSO opens
nothing else.

#### Acceptance criteria

1. Plex and Jellyfin SHALL stay off SSO, with their own accounts, so the
   TV apps can sign in; access to Plex SHALL be a plex.tv share the owner
   grants. ([add-a-person](../../../docs/runbooks/add-a-person.md#9-plex))
2. Seerr SHALL have no Keycloak client and no gate: its only login SHALL
   be "Sign in with Plex", admitting only plex.tv accounts the Plex server
   is shared with; local, Jellyfin and Emby sign-ins SHALL be off. An
   accepted risk
   ([decisions.md](../../../docs/decisions.md#seerr-one-plex-login-an-accepted-risk)).
   (`GET /api/v1/settings/public`; `tests/test_seerr.py`: no `seerr-sso`
   object, no client `seerr` in `platform/keycloak/`)
3. Seerr's admin SHALL be the owner only, created by the settings Job from
   the owner's Plex token before any route publishes Seerr; the Job's API
   key SHALL be sealed in `apps/secrets/seerr.sops.yaml`.
   (`tests/test_seerr.py`; `ci/secret-rotation.tsv`)
4. No invitee's name, email or Plex username SHALL be in git, issues or
   pull requests: the invitation list is a git-ignored `*.local.*` file and
   the invite script's output stays on the Mac.
   ([add-a-person](../../../docs/runbooks/add-a-person.md#9-plex))
