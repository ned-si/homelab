---
kind: change
status: active
created: 2026-12-23
issue: 711
---

# Requirements: kubernetes-api-keycloak-login

## Introduction

Every person who uses `kubectl` on the LAN today does it with the Talos
admin kubeconfig: a client certificate for user `admin` in group
`system:masters`, which cannot be revoked short of a CA rotation
([threat-model.md](../../../docs/threat-model.md), asset "Admin
kubeconfig"). The audit log shows `admin` for every request, and nothing
asks for a second factor. Issue #711 asks for the Kubernetes API to accept
Keycloak logins, with a ClusterRoleBinding from a Keycloak group, the
admin certificate kept as break-glass only, rolled out one control plane
at a time. The threat model lists it as planned; #712 (Headlamp with
per-user tokens) waits on it.

What is in place (read 2026-12-23):

- Every kube-apiserver already runs with
  `--authentication-config=/system/config/kubernetes/kube-apiserver/authentication-config.yaml`.
  The file is an `AuthenticationConfiguration`
  (`apiserver.config.k8s.io/v1beta1`) with `jwt: []` and anonymous access
  only for `/livez`, `/readyz` and `/healthz`. Talos renders it from the
  machine-config document `KubeAuthenticationConfig`, and rejects every
  `--oidc-*` flag. The change is one `jwt` entry.
- Talos `v1.14.9` in `talos/talconfig.yaml`, the nodes on `v1.14.8`,
  Kubernetes `v1.37.4`. All four nodes drift from `main`
  (`talos_config_drift` is 1 and `TalosConfigDrift` fires for each), and
  TalosUpgrade `cluster` is suspended by annotation, so tuppr rolls
  nothing out. An apply now would push those other changes too; #2851
  brings the nodes back to `main` first, and the rollout waits on it
  ([design, Rollout](design.md#rollout)).
- Keycloak 26.8.4, realm `homelab` at `https://auth.lilalala.com`; its
  discovery document names that issuer and signs with RS256. Groups and
  clients are code in `platform/keycloak/realm/`; `admins` needs OTP
  ([keycloak-otp.md](../../../docs/runbooks/keycloak-otp.md)).
- Other identities that stay: the Tailscale API server proxy, which
  impersonates `tailnet-admins` (bound to `cluster-admin`), and the
  agents' read-only kubeconfig (`scripts/agent-kubeconfig.sh`, ServiceAccount
  `kube-system/agent-readonly`).

The issue settles the scope: OIDC through structured authentication, a
group binding, the certificate as break-glass. There are no open operator
questions. Non-goals are under [Out of scope](#out-of-scope).

## Glossary

- **API server**: kube-apiserver on each of the three control planes
  (`homelab-cp-1` `192.168.1.247`, `homelab-cp-2` `.238`, `homelab-cp-3`
  `.239`), behind the API VIP `https://192.168.1.11:6443`.
- **JWT authenticator**: the `jwt` entry of the API server's
  `AuthenticationConfiguration`, which trusts ID tokens from one issuer.
- **Issuer**: `https://auth.lilalala.com/realms/homelab`.
- **The client**: the new public Keycloak client `kubernetes` in realm
  `homelab`.
- **kubelogin**: [int128/kubelogin](https://github.com/int128/kubelogin),
  the `kubectl oidc-login` plugin that runs the login in a browser, caches
  the tokens and hands the ID token to `kubectl`.
- **OIDC context**: the kubeconfig context `homelab-oidc` on the operator's
  Mac, in the kubeconfig that holds `admin@homelab`: the existing cluster
  `homelab` (the API VIP and its CA) and the user `oidc-admin`, kubelogin
  as an exec credential. It is the current context.
- **Admin certificate**: the kubeconfig from `talosctl kubeconfig`, user
  `admin`, group `system:masters`.
- **Config hash**: the `hash` label of
  `apiserver_authentication_config_controller_last_config_info` per API
  server instance. Today all three are
  `sha256:d1089bbc92ecb675ca92375722ce55aefa7ea58490eb3b049027e8568aef63c0`.

## Requirements

### Requirement 1: Admins log in to the Kubernetes API with Keycloak

**User story:** As an admin, I want `kubectl` to log me in through Keycloak,
so that I use my own identity, with OTP, instead of a shared certificate.

#### Acceptance criteria

1. THE API server SHALL trust ID tokens from the issuer whose `aud`
   contains `kubernetes` and whose `azp` is `kubernetes` (the rendered
   control-plane configs, `scripts/ci/talos-validate.sh`).
2. THE API server SHALL map the `preferred_username` claim to the user
   name `oidc:<username>` and the `groups` claim to the groups
   `oidc:<group>` (`scripts/ci/talos-validate.sh`; live read
   `kubectl --context homelab-oidc auth whoami`).
3. WHEN an admin runs `kubectl --context homelab-oidc get nodes` without a
   cached token THEN kubelogin SHALL open the Keycloak login in the browser
   with the authorization code flow and PKCE S256, and `kubectl` SHALL list
   the four nodes after the login (operator check, task 3).
4. WHILE the cached ID token is valid or its refresh token is accepted,
   THE OIDC context SHALL work without a new login (operator check,
   task 3).
5. THE API server SHALL keep anonymous access to `/livez`, `/readyz` and
   `/healthz` only (`scripts/ci/talos-validate.sh`; live read
   `talosctl read` of `authentication-config.yaml`).
6. THE OIDC context SHALL reach the API server on the LAN at the API VIP;
   the API server SHALL stay off the internet and the Gateway (live read:
   no HTTPRoute or port forward to 6443, `docs/networking.md`).

### Requirement 2: Only admins, with a fresh OTP login, get rights

**User story:** As the operator, I want a Keycloak login to give
cluster rights to the `admins` group only, so that no household account,
stolen session or other client's token reaches the cluster.

#### Acceptance criteria

1. THE cluster SHALL bind the group `oidc:admins` to `cluster-admin` with
   one ClusterRoleBinding, and no other `oidc:` subject SHALL appear in
   any RoleBinding or ClusterRoleBinding (`tests/test_kubernetes_oidc.py`
   over `deploy/`).
2. WHEN a user outside `admins` logs in to the client THEN Keycloak SHALL
   deny the login (`access.conf` `kubernetes=admins`; the realm-settings
   Job's read-back).
3. WHEN an `admins` member logs in THEN Keycloak SHALL ask for the OTP
   (`mfa_groups` holds `admins`; operator check, task 3).
4. WHEN the last password login is older than 12 hours THEN Keycloak SHALL
   show the login form again (the client is in `platform_clients`; the
   Job's read-back of `default.acr.values=platform`).
5. THE client SHALL limit its client sessions to 12 hours, so that a
   cached refresh token stops working 12 hours after the login (the Job's
   read-back of `client.session.max.lifespan=43200`).
6. IF `groups.conf` names a subgroup whose leaf is a top-level group
   such as `admins` THEN the realm-settings Job SHALL fail before any
   write, so `oidc:admins` means the top-level group (the existing
   leaf-name checks of `apply.sh`, static and live;
   `tests/bash/test_keycloak_realm.sh`). A subgroup made by hand in the
   admin console is outside this check
   ([design, RBAC](design.md#rbac)).
7. `kubectl auth can-i '*' '*' --as=oidc:probe --as-group=oidc:admins`
   SHALL print `yes`, and the same with `--as-group=oidc:household`
   SHALL print `no` (live read, task 1).

### Requirement 3: The client is code

**User story:** As the operator, I want the `kubernetes` client created
and checked by the realm-settings Job, so that it is rebuilt with the
realm and cannot drift.

#### Acceptance criteria

1. THE realm-settings Job SHALL create the client `kubernetes` if absent,
   as a public client with the standard flow only (no implicit flow, no
   password grant, no service account, no device grant), PKCE S256
   required, the `groups` client scope as a default scope, and read each
   value back (the Job's log: `ok` lines, no `FAIL`).
2. THE client's redirect URIs SHALL be exactly `http://localhost:8000` and
   `http://localhost:18000`, kubelogin's loopback addresses (RFC 8252
   section 7.3), and it SHALL have no web origin (the Job's read-back of
   `redirectUris` and of an empty `webOrigins`).
3. THE static checks of `apply.sh` SHALL accept an `http://localhost:<port>`
   redirect URI only for a client listed in `cli_clients`, and SHALL still
   reject every other `http:` URI (`tests/bash/test_keycloak_realm.sh`).
4. THE household portal SHALL list `kubernetes` among the clients that are
   not tiles (`portal/internal/web/catalogue_test.go`).

### Requirement 4: Shipped as Talos config, rehearsed in CI

**User story:** As the operator, I want the authenticator in the Talos
machine config, validated and rehearsed by CI, so that a broken document
never reaches a node.

#### Acceptance criteria

1. THE `KubeAuthenticationConfig` document SHALL live in
   `talos/patches/kube-authentication.yaml`, a control-plane patch of
   `talos/talconfig.yaml`, and SHALL carry the whole configuration
   (anonymous and `jwt`) (`scripts/ci/talos-validate.sh`).
2. THE `talos` CI check SHALL fail unless each control-plane config has
   exactly one `KubeAuthenticationConfig` with the values of Requirement
   1, and the worker config has none (`scripts/ci/talos-validate.sh`).
3. THE `talos-upgrade` rehearsal SHALL boot its control plane with the
   patch, its issuer replaced by an unresolvable one, and SHALL pass its
   `verify` stage: the API server starts and serves certificate and
   ServiceAccount clients while the issuer is unreachable
   (`scripts/ci/talos-upgrade-rehearsal.sh`, the PR's `ci`).
4. THE `KubeAPIServerConfig` SHALL carry no `oidc-*`, `authentication-config`
   or `anonymous-auth` argument (`talosctl validate --mode metal` rejects
   them; `scripts/ci/talos-validate.sh`).

### Requirement 5: Rolled out one control plane at a time, without a reboot

**User story:** As the operator, I want the change applied node by node
with a check between nodes, so that a bad config costs one API server, not
the cluster.

#### Acceptance criteria

1. THE rollout SHALL start only when a manual `talos-drift` run before
   the merge prints `talos-drift: 0 node(s) differ from main` and, after
   the merge, each control plane's dry run shows no difference except the
   `KubeAuthenticationConfig` `jwt` entry; otherwise it SHALL stop until
   #2851 is resolved. It SHALL then apply the merged config with `task
   talos:apply -- <node>` to `homelab-cp-1`, then `homelab-cp-2`, then
   `homelab-cp-3`, on a weekday between 09:00 and 16:59 Zurich, after an
   etcd snapshot and a `scripts/maintenance-silence.sh node/<node>`
   silence (task 2 record).
2. WHEN the config is applied to a control plane THEN Talos SHALL apply
   it without a reboot: `--dry-run` reports no reboot, the node's
   `/proc/uptime` does not reset, and only the kube-apiserver static pod
   restarts (its `talos.dev/config-file-version` annotation changes) (live
   read, task 2).
3. WHEN a control plane has the new config THEN `kubectl get --raw
   /readyz` through that node's address SHALL print `ok`, and its config
   hash SHALL differ from the glossary's before the next node starts
   (live read, Prometheus).
4. WHEN the rollout ends THEN the three config hashes SHALL be equal, and
   `talos-drift` SHALL report `0 node(s) differ from main` (Prometheus;
   `talos_config_drift`).
5. IF a control plane is not ready 5 minutes after its apply THEN the
   rollout SHALL stop and roll that node back (task 2 record in the PR:
   the node's `/readyz` and the rollback taken).

### Requirement 6: Break-glass and the existing paths keep working

**User story:** As the operator, I want the certificate, the tailnet proxy
and the agents' access to work as today, so that a Keycloak outage never
locks me out.

#### Acceptance criteria

1. THE admin certificate SHALL keep `cluster-admin` and SHALL stay where it
   is today (the Mac, the password manager); `docs/remote-access.md` SHALL
   name it the break-glass path (live read `kubectl auth whoami` with it;
   the doc).
2. THE Tailscale API server proxy and the `tailnet-admins` binding SHALL
   not change (`platform/tailscale-operator/resources/rbac.yaml` unchanged
   in the task diffs).
3. THE agents' read-only access SHALL not change: ServiceAccount
   `kube-system/agent-readonly`, `platform/agent-access/` and
   `scripts/agent-kubeconfig.sh` stay as they are, and the minted
   kubeconfig still lists pods (task diffs; live read after task 2).
4. WHILE Keycloak or the issuer is unreachable, THE API server SHALL keep
   serving certificate and ServiceAccount clients, and only new OIDC
   logins SHALL fail (Requirement 4.3; `docs/remote-access.md`).

### Requirement 7: Documented and reproducible on the Mac

**User story:** As an admin, I want one runbook that sets up the OIDC
context and says what to do when it fails, so that the login is the
everyday path.

#### Acceptance criteria

1. `docs/runbooks/kubernetes-oidc-login.md` SHALL install kubelogin at a
   pinned version with its sha256 checked, write the OIDC context into
   the kubeconfig that holds `admin@homelab` and make it the current
   context, show the first login and its expected `auth whoami`, and cover
   a failed login, a Keycloak outage (the break-glass, `kubectl --context
   admin@homelab`) and clearing the token cache (the runbook; operator
   check, task 3: `kubectl config current-context` prints `homelab-oidc`).
2. kubelogin SHALL keep its tokens in the macOS Keychain
   (`--token-cache-storage=keyring`); `~/.kube/cache/oidc-login` SHALL
   hold lock files only (operator check, task 3).
3. `docs/remote-access.md`, `docs/threat-model.md` and `docs/talos.md`
   SHALL describe the login, the break-glass and the patch; the threat
   model SHALL move the item from "Planned" to the controls with its
   residual risks (the docs; links resolve in repo-policy).

## Decided defaults

| Topic | Default | Reason |
| --- | --- | --- |
| Mechanism | One `jwt` entry in Talos `KubeAuthenticationConfig` | The API server already reads a structured config; Talos rejects `--oidc-*` flags ([design, Authenticator](design.md#authenticator)) |
| Issuer | `https://auth.lilalala.com/realms/homelab` | The realm's public issuer; the nodes reach it through the router's NAT loopback |
| Client | Public client `kubernetes`, auth code + PKCE S256, loopback redirects | A CLI cannot keep a secret; RFC 8252 loopback rather than the phishable device flow ([design, Keycloak client](design.md#keycloak-client)) |
| Audience and token | `aud` and `azp` `kubernetes`, the ID token | Only this client's tokens pass, even if another client gains an audience mapper |
| Claims | User `oidc:` + `preferred_username`, groups `oidc:` + `groups` | Readable audit entries; the prefix keeps clear of `system:` and of ServiceAccount names |
| `email_verified` rule | None | Users are created without e-mail verification and access is the group, never the e-mail ([remote-access.md](../../../docs/remote-access.md)) |
| RBAC | `oidc:admins` -> `cluster-admin`, nothing else | The issue's scope; no household group gets cluster access |
| Session | Fresh login after 12 h (platform client), client session max 12 h | The rule of the other cluster-admin clients; bounds a stolen refresh token |
| Token cache | macOS Keychain | Not a plain file under `~/.kube` |
| kubelogin | v1.36.5, `kubelogin_darwin_arm64.zip` sha256 `59cd4f301122eeee5804db81d0d85d312f5aee5bdd65cb7265f742103a3acad7` (read 2026-12-23) | Pinned by version and checksum; the task re-reads the latest release |
| Break-glass | Admin certificate, stored as today; the Tailscale proxy unchanged | The issue; the proxy is its own decision ([decisions.md](../../../docs/decisions.md#uis-public-behind-sso-cluster-apis-on-the-tailnet)) |
| Rollout | One control plane at a time, weekdays 09:00-16:59 Zurich | Node work rule; in-cluster clients reach the other two API servers through KubePrism while one restarts |

## Out of scope

- Headlamp with per-user tokens: #712, after this spec.
- OIDC through the tailnet: the Tailscale proxy in auth mode drops client
  credentials and impersonates; remote `kubectl` stays on the proxy.
- Moving the admin certificate off the Mac or rotating the cluster CA.
- Roles narrower than `cluster-admin` for other groups.
- OIDC for the Talos API (`talosctl` keeps its mTLS `talosconfig`).
- Changing the agents' credentials or the scripts that use the admin
  certificate today.
