# Design: keycloak-subgroups

## Overview

Six subgroups go into the realm through a new file,
`platform/keycloak/realm/groups.conf`, which the PostSync Job
`keycloak-realm-settings` applies and reads back like the other
`realm/*.conf` files. The current members of `friends` and `relatives`
then join one subgroup each through the Admin API, after the operator
validates the mapping, and keep their top-level group. Nothing that a gate
reads changes, except one extra name in the groups claim that no gate
lists.

## Evidence

Read-only, 2026-12-03: the repo at `origin/main` `f7f490f7`, and GET
requests to the Admin API of the realm `homelab` with the master client
`realm-settings` (client credentials). Per-user results are in the
operator's git-ignored files only.

### Keycloak's group mapper

The realm has one group-membership mapper
(`oidc-group-membership-mapper`), named `groups`, in the client scope
`groups`:

| Setting | Live value |
| --- | --- |
| `claim.name` | `groups` |
| `full.path` | `false` |
| `id.token.claim`, `access.token.claim`, `userinfo.token.claim` | `true` |
| `introspection.token.claim`, `lightweight.claim` | `false` |
| `multivalued` | `true` |

No client has a group mapper of its own. The scope `groups` is not a realm
default scope: `apply.sh` adds it to each `proxy_clients` client, and it was
added by hand to the others. It is a default client scope of `argocd`,
`grafana-oauth`, `headlamp`, `home-assistant`, `hubble`, `portal`,
`signoz`, `syncthing` and `theater-sso`, and neither default nor optional
on `immich`, `mealie`, `paperless`, `audiobookshelf` and `calibre-web`:
those five never receive the claim.

The realm optional scope `microprofile-jwt` also writes a claim named
`groups`, from realm roles (`oidc-usermodel-realm-role-mapper`). No client
config in the repo requests that scope, and subgroups add no realm role.

`full.path=false` means the claim lists the name of each group the user is
a direct member of, without its parents. Keycloak's own example tokens
(`GET /clients/<id>/evaluate-scopes/generate-example-id-token?userId=<id>`)
for one member of each audience group on `portal` gave `["friends"]`,
`["relatives"]` and `["household"]`. With the subgroup added, a friend's
claim becomes `["friends", "amicale"]`; with `full.path=true` it would be
`["/friends", "/friends/amicale"]`.

### Keycloak's own gates

`access.conf` maps the client role `access` to top-level groups; live, the
role of each of the 14 gated clients is mapped to exactly the groups of
its line. A Keycloak subgroup inherits its parent's role mappings, so a
member of `friends/amicale` holds `immich.access` through `friends` even
without being a direct member of `friends`. The Keycloak gates
(`access-<client>` flows, "Condition - user role") would therefore admit a
subgroup-only member. The claim-based gates below would not: they see
`amicale`, not `friends`.

### Consumer inventory

Every place that admits, denies or picks a role by group, with what it
matches and what the decision (members keep their top-level group and join
a subgroup) changes for it.

| Consumer | Configured in | Reads | Matches | Impact of the decision |
| --- | --- | --- | --- | --- |
| Keycloak gate of the user apps (`immich`, `mealie`, `paperless`, `audiobookshelf`, `calibre-web`, `portal`) | `platform/keycloak/realm/access.conf`, applied by `apply.sh` | client role `access`, effective (group inheritance included) | `admins household relatives friends` | none: the role comes from the top-level group, still a direct membership; subgroups get no role mapping |
| Keycloak gate of `home-assistant` | `access.conf` | client role `access` | `admins HomeAssistantAdmins household` | none: no friend or relative is admitted before or after |
| Keycloak gate of the platform clients (`argocd`, `grafana-oauth`, `theater-sso`, `headlamp`, `hubble`, `signoz`, `syncthing`) | `access.conf` | client role `access` | `admins`, plus `ArgoCDAdmins` or `TheaterAdmins` | none: admin groups get no subgroup |
| Keycloak group mapper | client scope `groups` (live, set by hand; `apply.sh` attaches it to `proxy_clients`) | direct memberships | `full.path=false`: bare names | the claim gains the leaf name (`amicale`, `peru`, `switzerland`); the Job sets and reads back `full.path=false` (Requirement 2.1) |
| oauth2-proxy `portal-sso` | `apps/portal/sso-alpha-config.yaml` | groups claim | `allowedGroups` `admins household relatives friends` | none with the top-level kept; a subgroup-only member would get a 403 here |
| Portal tile filter | `portal/internal/web/catalogue.go` (`Groups` per tile), header from `X-Forwarded-Groups`, parsed in `portal/internal/web/identity.go`; household texts on `household` in `i18n.go` | groups claim, through the proxy | exact names; names no tile lists are ignored | none: same tiles and texts; the extra name matches nothing |
| oauth2-proxy `theater-sso` | `apps/theater/sso.yaml` | groups claim | `admins TheaterAdmins` | none |
| oauth2-proxy `headlamp-sso` | `platform/headlamp/resources/sso-alpha-config.yaml` | groups claim | `admins`; forwards the claim as `X-Forwarded-Group`, which Headlamp does not use for access (its ServiceAccount does, `rbac.yaml`) | none |
| oauth2-proxy `hubble-sso`, `signoz-sso`, `syncthing-sso` | `platform/hubble-access/sso-alpha-config.yaml`, `platform/signoz/resources/sso-alpha-config.yaml`, `apps/syncthing/sso-alpha-config.yaml` | groups claim | `admins` | none |
| Grafana | `platform/kube-prometheus-stack/values.yaml`, `role_attribute_path` | groups claim (ID token, userinfo) | `contains(groups[*], 'admins')`: Admin, else Viewer | none |
| Argo CD | `bootstrap/argocd-values.yaml`, `policy.csv`, `scopes: "[groups]"` | groups claim | `g, admins` and `g, ArgoCDAdmins` to `role:admin` (`g, agent` is the local account) | none |
| Home Assistant | `apps/home/config/configuration.yaml`, `auth_oidc.roles` (hass-oidc-auth) | groups claim | `admin: HomeAssistantAdmins`; every other admitted user is a normal user | none |
| Mealie | `apps/mealie/deployment.yaml` | no claim: no `OIDC_USER_GROUP`, no `OIDC_ADMIN_GROUP`, client without the scope `groups` | Keycloak gate only; households by `mealie-households`, not by group | none |
| Paperless gate | Keycloak gate (`access.conf`) | client role `access` | `admins household relatives friends` | none |
| Paperless group mapping | `apps/paperless/deployment.yaml` (`PAPERLESS_SOCIAL_ACCOUNT_DEFAULT_GROUPS=members`, no `PAPERLESS_SOCIAL_ACCOUNT_SYNC_GROUPS`); `apps/paperless/config/apply.py` member lists from `paperless-config` (SOPS) | no claim: client without the scope `groups` | `members` for every account; `readers` and `editors` by e-mail or username | none |
| Audiobookshelf | its database (Settings, Authentication; [books.md](../../../docs/books.md#login)) | no claim: client without the scope `groups`, so its optional group claim setting has nothing to read | Keycloak gate only; new accounts are type `user` | none |
| Calibre-Web | its database ([books.md](../../../docs/books.md#login)); role in `apps/books/calibre-web.yaml` | no claim: scopes `openid profile email`, client without the scope `groups` | Keycloak gate only; role 258 for every account | none |
| Immich | `apps/secrets/immich-config.sops.yaml` (`oauth`, structure in the `.example`) | no claim: scope `openid email profile`, no role or quota claim, client without the scope `groups` | Keycloak gate only | none |
| Seerr | `apps/seerr/` | not in Keycloak: Plex sign-in only, no realm client ([friends-media-requests design](../friends-media-requests/design.md)) | plex.tv accounts the server is shared with | none |
| Pentest user | `platform/keycloak/realm/platform.conf` `pentest_user`, `pentest_group=household` | the Job keeps it in `household` only | `household` | none |

The only gates that would break for a member of a subgroup alone are the
portal's two (proxy and tiles). Everything else either reads the Keycloak
role, which subgroups inherit, or matches admin groups that get no
subgroup.

## The decision

Members keep their top-level group and join their subgroup. The subgroups
hold no role mapping and no gate names them; they are labels for future
rules. `full.path` stays `false`.

| Option | Gates after the change | Cost | Verdict |
| --- | --- | --- | --- |
| **Both memberships, `full.path=false` (chosen)** | every gate sees what it sees today; the claim gains one name nobody lists | each person is in two groups; the Job warns about a subgroup member outside its top-level group (Requirement 4.2) | chosen: no gate changes, no app changes |
| Subgroup only, `full.path=false` | Keycloak gates pass (inherited roles); the portal denies at the proxy and shows no tiles | every portal list and tile would have to name every subgroup, and grow with each new one | rejected: breaks the portal now and spreads subgroup names into every gate |
| Subgroup only, `full.path=true` | every claim-based gate breaks until rewritten to paths (`/admins`); oauth2-proxy `allowedGroups` matches exact strings, so `/friends` does not admit `/friends/amicale` | rewrite of the six oauth2-proxy configs, the portal's catalogue, Grafana, Argo CD and Home Assistant; still one entry per subgroup | rejected: large, risky, and no gain for labels |
| A mapper that adds each parent's name | no built-in Keycloak mapper does it; a script mapper needs a provider JAR deployed with Keycloak | custom code in the identity provider | rejected |

### A rule on a subgroup later

When cousins get their own access, a change spec decides the rule. Two
things it has to change, because today they resolve names among top-level
groups only: `apply.sh` (`name_id groups`, used for `access.conf`,
`mfa_groups`, `proxy_clients`) must map the role to a subgroup by path,
and the repo-policy rule `keycloak-group-names` must allow that subgroup's
leaf name where the rule targets it, by an explicit entry. Until then the
static checks reject a leaf name in those places (Requirement 1.6).

## Changes by file

### `platform/keycloak/realm/groups.conf` (new)

```text
# Subgroups of the `homelab` realm, applied by apply.sh after access.conf.
# One path per line, parents first. A subgroup is a label: it gets no role
# (it inherits its parent's), and its members stay in the parent too, so
# every gate keeps matching the top-level name (docs/decisions.md,
# "Keycloak subgroups are labels"). The groups claim carries the last part
# of the path only (full.path=false), so leaf names are unique and never a
# top-level group's name. The Job creates missing subgroups, never deletes.
#   friends/amicale              friends from the amicale
#   friends/band                 band members
#   friends/misc                 other friends
#   relatives/peru               relatives in Peru
#   relatives/switzerland        relatives in Switzerland
#   relatives/switzerland/cousins  the younger cousins (their own access later)

friends/amicale
friends/band
friends/misc
relatives/peru
relatives/switzerland
relatives/switzerland/cousins
```

### `platform/keycloak/realm/apply.sh`

Static checks, before any kcadm call (`CHECK_ONLY=1` stops after them):

- each line matches `^[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)+$`;
- the first part is an audience group: named in `access.conf`, not in
  `mfa_groups`; a deeper path's parent is an earlier line;
- leaf names are unique, and none equals a top-level name of
  `access.conf`, `mfa_groups`, `proxy_clients` or `pentest_group`
  (that also covers Requirement 1.6).

Live, after the `access.conf` block:

| Step | kcadm (Admin API) | Check line |
| --- | --- | --- |
| A leaf name equal to a live top-level group fails before any write | `get groups --fields id,name` | `FAIL group <path>: <leaf> is a top-level group` |
| Create a missing subgroup | `get group-by-path/<path>`; if absent, `create groups/<parent id>/children -s name=<leaf>` | `ok   group /<path>=present` |
| No role mapping on a subgroup | `get groups/<id>/role-mappings` | `ok   group /<path> role mappings=none` |
| Unlisted live subgroup | `get groups/<id>/children` of each listed parent | `WARN group /<path> is not in groups.conf` |
| Member outside the parent | `get groups/<id>/members --fields id`, compared with the top-level group's | `WARN group /<path>: <n> member(s) not in /<parent>` |
| The claim's shape | the `groups` mapper of client scope `groups`: `update client-scopes/<id>/protocol-mappers/models/<id> -s 'config."full.path"=false'`, then read back | `ok   client scope groups mapper full.path=false` |

The Job never prints a user name; the membership check prints counts only.
`GROUPS_CONF` defaults to `/realm/groups.conf`; `platform/keycloak/kustomization.yaml`
adds the file to the `keycloak-realm-settings` ConfigMap.

### Repo-policy rule `keycloak-group-names`

In `scripts/ci/repo_policy.py`, with cases in `tests/test_repo_policy.py`.
It collects every group name a gate in the repo matches against the claim:

- `allowedGroups` of every oauth2-proxy alpha config
  (`**/sso-alpha-config.yaml`, the `theater-sso` ConfigMap in
  `apps/theater/sso.yaml`);
- the `g, <subject>, role:...` lines of `policy.csv` in
  `bootstrap/argocd-values.yaml`, except Argo CD local accounts
  (`accounts.<name>`);
- the quoted names in Grafana's `role_attribute_path`;
- the values of `auth_oidc.roles` in `apps/home/config/configuration.yaml`;
- the `Groups` of `portal/internal/web/catalogue.go` and
  `householdGroup` in `i18n.go`.

Each must be a top-level group of the realm files (`access.conf`,
`mfa_groups`, `proxy_clients`) and never a leaf name of `groups.conf`. A
future rule on a subgroup adds an explicit allow entry with its spec.

### Docs

- `docs/decisions.md`: "Keycloak subgroups are labels": members keep
  their top-level group, subgroups have no role and no gate, `full.path`
  stays `false`; why (the portal's gates match the claim, Keycloak's
  inheritance does not reach the claim); the options rejected above.
- `docs/architecture.md`, "Per-app access": `groups.conf`, the claim with
  `full.path=false`, the double membership.
- `docs/runbooks/add-a-person.md`: "Who gets what" lists the subgroups;
  step 1 joins the audience group and the subgroup; a new section "With
  the Admin API" for agents (below); the remove section leaves the
  subgroup too.
- `platform/keycloak/realm/access.conf` header: one line pointing to
  `groups.conf`.
- The operator's local `homelab-context` skill: one line pointing to the
  runbook (local file, not in a pull request).

## Memberships

No pull request: memberships stay out of git. The agent runs on a weekday,
08:00-21:00Z, from the operator's Mac, with a port-forward to
`svc/keycloak-http` and a token of the master client `realm-settings`
(client credentials; secret `keycloak/keycloak-automation`, key
`REALM_SETTINGS_CLIENT_SECRET`, never printed).

1. Regenerate the mapping from the live realm (members of `friends` and
   `relatives`, each user's `locale`) into
   `.agents/private/keycloak-subgroups.md` and compare it with the
   validated one. Any difference: stop and ask.
2. Snapshot, per person: `GET /users/<id>/groups`, and for the three
   sample users the example ID and access tokens on every client of the
   inventory (`GET /clients/<id>/evaluate-scopes/generate-example-id-token`
   and `.../generate-example-access-token`, `?userId=<id>&scope=openid`),
   into `.agents/private/`.
3. For each person: `PUT /users/<id>/groups/<subgroup id>`, then
   `GET /users/<id>/groups` lists the top-level group and the subgroup.
4. Verify (below). Any difference: `DELETE /users/<id>/groups/<subgroup id>`
   for every membership added in step 3, check `GET /users/<id>/groups`
   equals the snapshot, and stop.
5. Record on #2133: counts per subgroup and the verification table, pass
   or fail only.

A new person later, through the Admin API (the runbook's agent section):
`POST /users` (or the console), then `PUT /users/<id>/groups/<id of the
audience group>` and `PUT /users/<id>/groups/<id of the subgroup>`, the
ids from `GET /group-by-path/<path>`; expected: `GET /users/<id>/groups`
lists both paths. No execute-actions e-mail from an agent.

## Verification

For one member of `friends/amicale`, of `relatives/peru` and of
`relatives/switzerland`, before and after, with Keycloak's example tokens
(no login as the person, no session created):

| Check | Source | Expected after |
| --- | --- | --- |
| Direct groups | `GET /users/<id>/groups` | before plus the subgroup path |
| Groups claim, each client with the scope `groups` | example ID token and access token | before plus the leaf name, same order of the rest |
| No claim on the five clients without the scope | example tokens of `immich`, `mealie`, `paperless`, `audiobookshelf`, `calibre-web` | still no `groups` claim |
| `resource_access` on every client | example access token | identical |
| Keycloak gate per client | `GET /users/<id>/role-mappings/clients/<id>/composite` contains `access` | identical |
| oauth2-proxy gates | claim ∩ `allowedGroups` of each proxy in the inventory | identical admit or deny |
| Portal tiles and texts | claim against `catalogue.go` and `householdGroup` | identical tiles and texts |
| Grafana role, Argo CD role, Home Assistant role | claim against `role_attribute_path`, `policy.csv`, `auth_oidc.roles` | identical |

Every row identical, or the run reverts (step 4). The comparison is a
script in `.agents/` that reads the snapshots; it prints pass or fail per
row, never a name.

## Rollout and rollback

| Step | Change | Live effect | Rollback |
| --- | --- | --- | --- |
| Task 1 | `groups.conf`, `apply.sh`, the kustomization, tests, render; merged on a weekday 08:00-21:00Z (Keycloak) | six empty subgroups; the mapper write is a no-op (already `false`) | revert the PR; then delete the six empty subgroups in the console (the Job never deletes) |
| Task 2 | memberships through the Admin API, after the operator validates the mapping | claims gain one name; no gate decision changes | `DELETE` each added membership (step 4 above) |
| Task 3 | docs, repo-policy rule, runbook | none | revert |

Blast radius: Keycloak's realm `homelab`, every SSO app. Task 1 runs the
Job, whose failure fails the `keycloak` sync and triggers the automatic
rollback; that is why it merges in the weekday window.

## Testing

- `tests/bash/test_keycloak_realm.sh`: the repo's `groups.conf` passes;
  a malformed path, a parent not in `access.conf`, a parent in
  `mfa_groups`, a deeper path before its parent, a duplicate leaf name, a
  leaf name equal to a top-level group, and a leaf name in `access.conf`
  each fail with their message.
- `tests/test_repo_policy.py`: `keycloak-group-names` passes on the repo
  and fails on a leaf name in an `allowedGroups` list, in `catalogue.go`
  and in `policy.csv`, and on a gate naming a group the realm files do not
  define.
- Live, task 1: the Job log lines of the table above; the snapshot
  comparison of [Verification](#verification) gives identical results for
  the three sample users (no membership yet, so the tokens must match
  exactly).
