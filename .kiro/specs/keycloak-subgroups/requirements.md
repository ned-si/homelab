---
kind: change
status: done
created: 2026-12-03
closed: 2026-12-03
issue: 2133
---
# Requirements: keycloak-subgroups

## Introduction

The realm `homelab` has flat audience groups: `household`, `relatives` and
`friends` ([household-access-groups](../household-access-groups/)). The
operator wants finer labels inside two of them, for access rules that come
later:

| Parent | Subgroups |
| --- | --- |
| `friends` | `friends/amicale`, `friends/band`, `friends/misc` |
| `relatives` | `relatives/peru`, `relatives/switzerland`, `relatives/switzerland/cousins` |

Every current member of `friends` and `relatives` goes to the subgroup the
operator's validated mapping gives them. The proposal puts friends in
`friends/amicale`, and relatives in `relatives/peru` when their Keycloak
language (attribute `locale`) is `es`, otherwise in
`relatives/switzerland`; the operator may correct any line.
`friends/band`, `friends/misc` and `relatives/switzerland/cousins` start
empty; cousins get their own access later. The top-level groups keep their
names.

Nobody's access changes. Members keep their top-level group and also join
their subgroup, so every gate sees what it sees today; the subgroups are
labels only ([design, The decision](design.md#the-decision)). A member of
a nested subgroup (`relatives/switzerland/cousins`) is a direct member of
the top-level audience group and of the deepest subgroup only; roles on
the intermediate subgroup reach them by inheritance.

Non-goals:

- An access rule for any subgroup. The first one (cousins) gets its own
  change spec, which also teaches `apply.sh` to map a role to a subgroup
  ([design, A rule on a subgroup later](design.md#a-rule-on-a-subgroup-later)).
- Renaming `friends` or `relatives`.
- Group membership in git: it stays in Keycloak, so the public repo holds
  no names (access-identity, non-goals). The proposed mapping lives only
  in the operator's git-ignored files.
- Immich album sharing by group: Immich has no user groups (#1073).
- Any e-mail to anyone. No execute-actions e-mail, no invitation.

## Glossary

- **Audience group**: `household`, `relatives` or `friends`, listed on
  the `access.conf` line of each app that audience may open.
- **Subgroup**: a Keycloak child group of an audience group, written by its
  path (`friends/amicale`). Its **leaf name** is the last part (`amicale`).
- **Groups claim**: the `groups` claim of the ID token, access token and
  userinfo, written by the group-membership mapper of the client scope
  `groups`.
- **Gate**: anything that admits or denies a user, or picks their role, by
  group: a client's `access-<client>` flow (Keycloak client role `access`,
  `access.conf`), an oauth2-proxy `allowedGroups` list, the portal's tile
  filter, Grafana's `role_attribute_path`, Argo CD's `policy.csv`, Home
  Assistant's `auth_oidc.roles`.
- **Gate decision**: for one user and one gate, admitted or denied, and the
  role given (Grafana Admin or Viewer, Argo CD `role:admin`, Home Assistant
  administrator, the portal's tiles).

## Requirements

### Requirement 1: The subgroups are realm code

**User story:** As the operator, I want the subgroups in git and checked on
every sync, like the rest of the realm, so that a console click cannot
drift them.

#### Acceptance criteria

1. THE realm SHALL have the six subgroups of the introduction, each under
   its parent. (`platform/keycloak/realm/groups.conf`; the
   `keycloak-realm-settings` log, `ok   group <path>=present`)
2. WHEN a subgroup of `groups.conf` is missing, THE Job SHALL create it.
   THE Job SHALL NOT delete a group; a live subgroup that `groups.conf`
   does not list SHALL be a `WARN` line, never a deletion. (`apply.sh`)
3. A subgroup SHALL hold no role mapping of its own: it inherits its
   parent's, and `access.conf` stays the only place that grants an app. A
   role mapped to a subgroup SHALL fail the Job. (`ok   group <path> role
   mappings=none`)
4. EVERY leaf name SHALL be unique in `groups.conf` and SHALL differ from
   every top-level group named in `access.conf` and `platform.conf`
   (`mfa_groups`, `proxy_clients`, `pentest_group`) and from every live
   top-level group; otherwise the Job SHALL fail before its first write.
   (static checks, `tests/bash/test_keycloak_realm.sh`; the live check
   right after the login, `FAIL group <path>: <leaf> is a top-level
   group`)
5. THE parent of a subgroup SHALL be an audience group listed in
   `access.conf` and not in `mfa_groups`, or a subgroup listed on an
   earlier line. (static checks)
6. `access.conf`, `mfa_groups`, `proxy_clients` and `pentest_group` SHALL
   NOT name a leaf name: `apply.sh` resolves those names among the
   top-level groups only, and would create a new top-level group instead.
   (static checks)
7. WHEN `groups.conf` is missing or empty, THE Job SHALL fail before its
   first write. (`FAIL groups.conf: missing or empty`)

### Requirement 2: The groups claim keeps its shape

**User story:** As the operator, I want every gate that reads the groups
claim to keep matching bare top-level names, so that adding a subgroup
never changes who gets in.

#### Acceptance criteria

1. THE group-membership mapper of the client scope `groups` SHALL keep
   `full.path` `false`: the claim lists each of the user's direct groups by
   its name (`friends`, `amicale`), never by its path. THE Job SHALL set
   it and read it back with the other settings that shape the claim; a
   missing scope `groups`, or a count of group mappers in it other than
   one, SHALL fail the Job, which creates neither. (`ok   client scope
   groups mapper full.path=false claim.name=groups multivalued=true
   id.token.claim=true access.token.claim=true userinfo.token.claim=true`)
2. EVERY group name a gate in the repo matches against the claim SHALL be a
   top-level group of the realm files, never a leaf name of `groups.conf`.
   (repo-policy `keycloak-group-names`, `tests/test_repo_policy.py`)
3. THE scope `groups` SHALL be a default client scope of `argocd`,
   `grafana-oauth`, `headlamp`, `home-assistant`, `hubble`, `portal`,
   `signoz`, `syncthing` and `theater-sso`, and neither default nor
   optional on the other clients of `access.conf`. THE Job SHALL read
   both lists of each `access.conf` client and fail on any other value.
   (`ok   client <client> scope groups=default|absent`;
   [design, Evidence](design.md#evidence))

### Requirement 3: Placement without an access change

**User story:** As a friend or a relative, I want to keep exactly the apps
I have, while the operator labels me.

#### Acceptance criteria

1. BEFORE any membership change, THE agent SHALL write the proposed
   mapping (person, current group, new subgroup) to the operator's
   git-ignored file `.agents/private/keycloak-subgroups.md`, and the
   operator SHALL validate it.
2. WHEN the mapping is validated, EVERY member of `friends` and
   `relatives` SHALL join the subgroup the validated mapping gives them;
   the proposal defaults to `friends/amicale` for friends, and to
   `relatives/peru` for `locale=es`, else `relatives/switzerland`, for
   relatives. The subgroup column of the validated file SHALL always win
   over the default. IF someone was added to, removed from or moved
   between `friends` and `relatives` since the validation, THE agent SHALL
   stop and ask. Nobody SHALL leave a group. `friends/band`,
   `friends/misc` and `relatives/switzerland/cousins` SHALL stay empty
   unless the validated mapping says otherwise.
3. FOR one member of each subgroup that gets members (`friends/amicale`,
   `relatives/peru`, `relatives/switzerland`), THE groups claim after the
   change SHALL be the claim before plus the leaf name (compared as
   sets), THE `resource_access`, `realm_access`, `aud` and `scope` of the
   access token SHALL be identical on every client of `access.conf`, and
   EVERY gate decision of the
   [inventory](design.md#consumer-inventory) SHALL be unchanged; checked
   through the Admin API without logging in as the person.
   ([design, Verification](design.md#verification))
4. IF any of 3.3 differs, THE agent SHALL remove every membership it added
   in that run at once and stop.
5. THE issue, the pull requests and the repo SHALL hold no name and no
   e-mail address: counts and pass or fail only.

### Requirement 4: New people go straight into a subgroup

**User story:** As the operator, I want to add a new band member or cousin
in one step and have them reach the same apps as their audience.

#### Acceptance criteria

1. THE runbook [add-a-person.md](../../../docs/runbooks/add-a-person.md)
   SHALL say to join the audience group and the deepest subgroup
   together, in the admin console and through the Admin API (the steps an
   agent runs), with the expected result of each step:
   `GET /users/<id>/groups` lists both paths. That check is the
   safeguard.
2. WHEN a member of a subgroup is not a direct member of its top-level
   group, THE Job SHALL log `WARN group /<path>: <n> member(s) not in
   /<top-level>`, with the count and no name: that person would pass the
   Keycloak gates (inherited roles) but not the portal gate (claim). The
   line appears only in the Job log, at the next `keycloak` sync, and
   nothing alerts on it.

### Requirement 5: The decision is documented

**User story:** As someone reading the public repo, I want to know what the
subgroups do and why members are in two groups.

#### Acceptance criteria

1. `docs/decisions.md` SHALL have the entry "Keycloak subgroups are
   labels", with the decision, the reason and the alternatives rejected.
2. `docs/architecture.md` (per-app access) SHALL describe the subgroups,
   `groups.conf` and the double membership.
3. THE area spec [access-identity](../access-identity/) SHALL gain the
   criteria of Requirements 1.1 and 2.1 when this spec closes.
