# Design: kubernetes-api-keycloak-login

## Overview

The API servers gain one JWT authenticator for the Keycloak realm
`homelab`. An admin's `kubectl` runs kubelogin, which logs in through the
browser against a new public Keycloak client `kubernetes` and passes the ID
token to the API server. The API server checks the token against the
realm's keys and maps it to `oidc:<username>` with groups `oidc:<group>`;
one ClusterRoleBinding gives `oidc:admins` `cluster-admin`.

```text
kubectl --exec--> kubelogin --browser, PKCE--> auth.lilalala.com (client kubernetes, admins + OTP)
kubectl --ID token--> 192.168.1.11:6443 --jwt authenticator--> oidc:<user>, oidc:admins --> cluster-admin
kube-apiserver --discovery, JWKS (NAT loopback)--> auth.lilalala.com
```

Technology, locked by this design: Kubernetes structured authentication
(`AuthenticationConfiguration`, rendered by Talos from the
`KubeAuthenticationConfig` document); a control-plane patch applied by
`scripts/talos-genconfig.sh`;
the realm-settings Job (`platform/keycloak/realm/apply.sh`, kcadm) for the
client; one Kustomize-rendered ClusterRoleBinding; kubelogin v1.36.x on the
Mac; bash and pytest for the checks.

The Kubernetes side is three files: the patch, two invariants in
`talos-validate.sh`, and the patch in the rehearsal's list. The Keycloak
side is a new `cli_clients` key in `platform.conf` and the code in
`apply.sh` that creates and reads back such a client.

## Authenticator

`talos/patches/kube-authentication.yaml`, listed under
`controlPlane.patches` in `talos/talconfig.yaml` after `etcd-subnet.yaml`:

```yaml
apiVersion: v1alpha1
kind: KubeAuthenticationConfig
configuration:
  anonymous:
    enabled: true
    conditions:
      - path: /livez
      - path: /readyz
      - path: /healthz
  jwt:
    - issuer:
        url: https://auth.lilalala.com/realms/homelab
        audiences:
          - kubernetes
      claimValidationRules:
        - expression: 'claims.azp == "kubernetes"'
          message: the token was not issued to the kubernetes client
      claimMappings:
        username:
          claim: preferred_username
          prefix: "oidc:"
        groups:
          claim: groups
          prefix: "oidc:"
```

Decisions:

- **Talos document, control-plane patch.** Talos 1.14 owns the file behind
  `--authentication-config` through `KubeAuthenticationConfig` and rejects
  `--oidc-*`, `authentication-config` and `anonymous-auth` in
  `KubeAPIServerConfig` `extraArgs` (Talos 1.14 configuration reference,
  read with `talosctl docs --config` v1.14.8 on 2026-12-23).
  `scripts/talos-genconfig.sh` patches the base's `KubeAuthenticationConfig`
  with `talosctl machineconfig patch`: rendered on 2026-12-25 with
  throwaway secrets, the patch produced the merged document with the `jwt`
  entry on the control planes, none on the worker, and `talosctl validate
  --mode metal` passed. It goes in `controlPlane.patches` with
  the other Kubernetes component documents (`controlplane-metrics.yaml`).
  Rejected: `--oidc-*` flags, which Talos and the API server refuse
  next to `--authentication-config`.
- **The whole configuration in the patch.** The default document holds
  the anonymous block; the patch repeats it so the result does not depend
  on how Talos merges an unstructured field. `talos-validate.sh` checks the
  rendered anonymous paths.
- **`azp` rule.** `aud` is the client ID for Keycloak ID tokens, but any
  realm client with an audience mapper naming `kubernetes` would mint an
  accepted token. Requiring `azp == "kubernetes"` ties the token to the one
  client whose login is gated to `admins` with OTP. Rejected: audience
  alone.
- **No `email_verified` rule.** Users are created by hand without e-mail
  verification, and access is the group; the username, not the e-mail, is
  the identity ([remote-access.md](../../../docs/remote-access.md#headlamp)).
- **`preferred_username` with `oidc:`.** The realm does not let users edit
  their username (Keycloak's default, not overridden in `realm-settings`),
  and it reads well in the audit log. Rejected: `sub` (a UUID in every
  audit entry), `email` (not verified).
- **No `certificateAuthority`.** `auth.lilalala.com` has a Let's Encrypt
  certificate, verified with the API server image's system roots. Pinning
  a CA would break on the next chain change.
- **The public issuer URL.** The API server runs in the host network and
  cannot resolve cluster names; it reaches `auth.lilalala.com` through the
  router's NAT loopback to the Gateway, as every node does today. Rejected:
  an in-cluster `discoveryURL` (the host network has no cluster DNS, and
  the discovery URL must be `https`).

Signature algorithms: structured authentication accepts every RFC 7518
asymmetric algorithm; the realm signs with RS256. Keycloak key rotation
needs nothing: the authenticator refetches the JWKS for an unknown key ID.

## Keycloak client

`platform/keycloak/realm/platform.conf` gets a new key:

```text
# Public clients for command-line tools, space-separated. apply.sh creates
# each one if absent (public, standard flow only, PKCE S256, default scope
# `groups`, client sessions capped at cli_session_max seconds) and reads it
# back. Their redirect URIs (clients.conf) may be http://localhost:<port>,
# the RFC 8252 loopback form; no other client may use http.
cli_clients=kubernetes
cli_session_max=43200
```

and `kubernetes` joins `platform_clients` and `groups_scope_clients`.
`access.conf` gets `kubernetes=admins`. `clients.conf` gets
`kubernetes.redirectUris=http://localhost:8000 http://localhost:18000` and
no `webOrigins`.

`apply.sh`, after the `proxy_clients` block, for each `cli_clients`
entry: create the client with `publicClient=true`,
`standardFlowEnabled=true`, `implicitFlowEnabled=false`,
`directAccessGrantsEnabled=false`, `serviceAccountsEnabled=false`,
`webOrigins=[]`,
`attributes."pkce.code.challenge.method"=S256`,
`attributes."oauth2.device.authorization.grant.enabled"=false`,
`attributes."client.session.max.lifespan"=<cli_session_max>`; add the
`groups` default scope; read every value back with `check`, including
`check "client <c> webOrigins" "" "$(live_list "$live" webOrigins)"`. The
static checks accept `redirectUris:http://localhost:<1-5 digits>` (no
path) only when the client is in `cli_clients`; every other `http:` value
still fails. `$(conf cli_clients)` joins the `removed_clients` conflict
loop of the static checks, so a client cannot be both. The header comment
of `clients.conf` (redirect URIs are absolute `https://` URLs or an app
scheme) names the `cli_clients` loopback exception.
`tests/bash/test_keycloak_realm.sh` gets the cases: a loopback URI passes
for a `cli_clients` client, fails for another client, and
`http://localhost:8000/cb`, `http://127.0.0.1:8000` and
`http://example.org:8000` fail for both; a `cli_clients` client also in
`removed_clients` fails.

Decisions:

- **Authorization code with PKCE on a loopback redirect.** The flow
  kubelogin uses by default; the browser shows the realm's own login page
  with OTP. Rejected: the device flow (a user code sent by an attacker
  logs the victim into the attacker's session, and the client would need
  the device grant turned on); the password grant (off realm-wide, it skips OTP);
  a confidential client (a CLI cannot keep a secret).
- **Exact loopback URIs, not a localhost wildcard.** kubelogin binds
  `127.0.0.1:8000`, then `127.0.0.1:18000`, and sends
  `http://localhost:<port>`. Two exact URIs keep the rule that each list
  is the app's exact callback.
- **12-hour client session.** `accessTokenLifespan` is 300 s, so the ID
  token lives 5 minutes and kubelogin refreshes it. The realm's SSO
  session idles out after 30 days; capped at 12 hours on this client, a
  refresh token stops working 12 hours after the login, the same bound as
  the 12-hour `loa_max_age` of the platform clients.
- **A new `cli_clients` key.** The existing creators make confidential
  clients (`proxy_clients`, `automation_client`, `pentest_client`).
  Rejected: creating the client by hand in the admin console, which is
  not rebuilt with the realm.

The portal's catalogue test fails on an `access.conf` client that is
neither a tile nor in `notTiles`; `kubernetes` joins `notTiles` in
`portal/internal/web/catalogue.go`.

## RBAC

`platform/keycloak/kubernetes-access.yaml`, a resource of
`platform/keycloak/kustomization.yaml` (cluster-scoped, so the
kustomization's `namespace: keycloak` does not apply; the `platform`
AppProject allows ClusterRoleBindings):

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: oidc-admins
subjects:
  - apiGroup: rbac.authorization.k8s.io
    kind: Group
    name: oidc:admins
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: cluster-admin
```

Next to the client that issues the identity, as `tailnet-admins` lives
with the Tailscale operator. Rejected: `platform/agent-access/` (its job is
read-only automation); a new Application for one object.

Who ends up in `oidc:admins`: members of the top-level `admins` group. The
`groups` claim carries bare names (`full.path=false`), so a subgroup named
`admins` would match too. `groups.conf` cannot create one (static and live
leaf-name checks); one made by hand in the admin console can, and only a
Keycloak admin can make it. That residual goes in the threat model.

`tests/test_kubernetes_oidc.py` reads `deploy/`: exactly one binding has
an `oidc:` subject, `oidc-admins`, with the one subject `oidc:admins` and
role `cluster-admin`.

## CI

- `scripts/ci/talos-validate.sh`: for each control-plane config, the
  `KubeAuthenticationConfig` document (with its `doc_of` helper) has one
  `jwt` entry with the issuer, the audience `kubernetes`, the `azp` rule,
  both `oidc:` prefixes and claims, and anonymous on the three health
  paths only; the worker config has no such document. Each failure names
  the file and the field.
- `scripts/ci/talos-upgrade-rehearsal.sh`: next to `PATCHES_CP`, as the
  script already does for the firewall patch, `create()` writes a copy
  with the issuer rewritten to `https://auth.invalid/realms/homelab`
  (RFC 6761: never resolves) and passes it to the control plane:

  ```sh
  yq '.configuration.jwt[0].issuer.url = "https://auth.invalid/realms/homelab"' \
    talos/patches/kube-authentication.yaml > "$WORK/kube-authentication.yaml"
  args+=(--config-patch-controlplanes "@$WORK/kube-authentication.yaml")
  ```

  A change under `talos/patches/` already triggers the rehearsal.
  Its `verify` stage then proves that an API server starts and serves the
  certificate and ServiceAccount clients while the issuer is unreachable.
  The `azp` CEL expression is compiled at start, so a typo fails the
  rehearsal too.

## Rollout

Precondition. On 2026-12-23 all four nodes drift from `main`
(`talos_config_drift` 1, `TalosConfigDrift` firing) and TalosUpgrade
`cluster` is suspended by annotation, so an apply today would push every
other pending change of `main` onto the control planes in the same
window. Before task 2 merges, a manual `talos-drift` run
([talos.md, Drift check](../../../docs/talos.md#drift-check)) must print
`talos-drift: 0 node(s) differ from main`. After the merge the patch
changes only the control-plane configs, so the worker keeps matching
`main`, and each control plane's dry run (step 2) must show no difference
except the `KubeAuthenticationConfig` `jwt` entry. If either check fails,
task 2 stops; #2851 resolves the drift first.

Task 2 merges the patch, then applies it from a worktree at `main` on a
weekday 09:00-16:59 Zurich. Once, before the first node:

- `task talos:genconfig`; expected last line `talos-genconfig: 4 machine
  config(s) in <repo>/talos/clusterconfig`. `talos/clusterconfig/` is
  git-ignored and absent in a fresh worktree; steps 2 and 3 use this
  render.
- `task talos:etcd-snapshot`.
- A note of the firing alerts (`ALERTS{alertstate="firing"}`), the config
  hashes and each node's `talosctl -n <ip> read /proc/uptime`.

Per control plane, in the order `homelab-cp-1`, `homelab-cp-2`,
`homelab-cp-3`:

1. `scripts/maintenance-silence.sh node/<node> 30m "kubernetes OIDC, PR #<n>"`;
   `kubectl cordon <node>` ([talos.md](../../../docs/talos.md#commands)).
2. Dry run: `talosctl apply-config --talosconfig=talos/clusterconfig/talosconfig
   -n <ip> -f talos/clusterconfig/homelab-<node>.yaml --dry-run`, `<ip>`
   the node's address ([talos.md, Nodes](../../../docs/talos.md#nodes)).
   Expected: the diff shows only the `jwt` entry, and no reboot is
   announced.
3. Try: the same command with `--mode=try --timeout=5m` instead of
   `--dry-run`. Talos applies the config in memory and reverts by itself
   after 5 minutes.
4. Within the 5 minutes: `kubectl get --raw /readyz --server
   https://<ip>:6443` prints `ok`; the kube-apiserver mirror pod of the
   node has a new start time and a new `talos.dev/config-file-version`
   annotation; the node's config hash in Prometheus is new.
5. Wait until the try reverts: the node's config hash is back to the old
   value and `/readyz` through the node prints `ok`.
6. `task talos:apply -- <node>`, then step 4 again and `/proc/uptime`
   larger than before; `kubectl uncordon <node>`; expire the silence.

Why no reboot: Talos renders the file into
`/system/config/kubernetes/kube-apiserver/`, bumps its ConfigStatus
`static-pods` version (`1111` on 2026-12-23), and that version is the
`talos.dev/config-file-version` annotation of the kube-apiserver static
pod only; the kubelet restarts that one pod. The try and its revert add
two API server restarts per node, three in all with the permanent apply.
Meanwhile in-cluster clients reach the other two API servers through
KubePrism (`localhost:7445`); a `kubectl` on the VIP sees errors for the
seconds the VIP holder's API server is down. Step 2 confirms the
no-reboot path before anything changes; if the dry run announces a
reboot, the task stops.

After the last node: the three config hashes are equal, a manual
`talos-drift` run reports `0 node(s) differ from main`, and the firing
alerts are the set noted before the first node.

## Rollback

| Step | Rollback |
| --- | --- |
| Task 1 (client, binding) | Revert the PR; add `kubernetes` to `removed_clients` so the Job deletes the client. Nothing trusts the client before task 2 |
| Task 2, one node in try mode | Wait 5 minutes: Talos restores the previous config |
| Task 2, after the permanent apply | Revert the patch PR (`jwt: []`), then `task talos:apply -- <node>` per node in the same order; the API server restarts once more per node |
| Task 2, a node not ready 5 minutes after the apply | Stop the rollout; apply the config of the commit before the merge to that node from a worktree at that commit; open the revert PR |
| An API server that does not start at all | The other two serve; `talosctl -n <ip> logs kubelet` and `talosctl -n <ip> containers -k` show the error; the try-mode revert or the previous config brings it back |

## Break-glass and failure modes

| Failure | Effect | Path |
| --- | --- | --- |
| Keycloak down, or `auth.lilalala.com` unreachable from the nodes | New OIDC logins fail; cached ID tokens work until they expire (5 minutes) | Admin certificate on the LAN (`kubectl --context admin@homelab`); the Tailscale proxy when the operator pods run |
| API server restarted while the issuer is unreachable | It starts; the JWT authenticator retries in the background (rehearsed) | As above |
| Wrong claim mapping | `kubectl` gets `401` or `forbidden` | Admin certificate; fix the patch |
| User removed from `admins` or disabled | The next refresh fails; the cached ID token works for at most 5 minutes | - |
| Stolen Keychain entry | At most 12 hours of `cluster-admin`, LAN only | Log the user out in Keycloak (`users/<id>/logout`), which ends the refresh token |

The admin certificate stays where it is today (the Mac and the password
manager); `docs/remote-access.md` names it the break-glass. The Tailscale
proxy and `tailnet-admins` do not change. The agents' kubeconfig
(`scripts/agent-kubeconfig.sh readonly`) keeps working from any context
that can create ServiceAccount tokens; the script and
`platform/agent-access/` do not change.

## Mac setup

In the runbook `docs/runbooks/kubernetes-oidc-login.md`:

1. kubelogin v1.36.5 from the GitHub release:
   `kubelogin_darwin_arm64.zip`, sha256
   `59cd4f301122eeee5804db81d0d85d312f5aee5bdd65cb7265f742103a3acad7`
   (read 2026-12-23; the task re-reads the latest release and its
   digest), checked with `shasum -a 256 -c`, installed as
   `/usr/local/bin/kubectl-oidc_login`. Rejected: the Homebrew tap and
   krew, which follow the latest version without a checksum in git.
2. The context, written into the kubeconfig that holds the admin context:
   `kubectl config get-contexts` lists `admin@homelab` with cluster
   `homelab` (server `https://192.168.1.11:6443` and its CA). The new
   context reuses that cluster, adds the user, and becomes the current
   context; the admin certificate stays as the context `admin@homelab`.

   ```sh
   export KUBECONFIG=<the kubeconfig that holds admin@homelab>
   kubectl config set-credentials oidc-admin \
     --exec-api-version=client.authentication.k8s.io/v1 \
     --exec-interactive-mode=IfAvailable \
     --exec-command=kubectl --exec-arg=oidc-login --exec-arg=get-token \
     --exec-arg=--oidc-issuer-url=https://auth.lilalala.com/realms/homelab \
     --exec-arg=--oidc-client-id=kubernetes \
     --exec-arg=--grant-type=authcode \
     --exec-arg=--token-cache-storage=keyring
   kubectl config set-context homelab-oidc --cluster=homelab --user=oidc-admin
   kubectl config use-context homelab-oidc
   kubectl config current-context
   kubectl auth whoami
   ```

   Expected: `current-context` prints `homelab-oidc`; after the browser
   login, `Username oidc:<username>` and
   `Groups [oidc:admins ... system:authenticated]`.
3. Failed login; a Keycloak outage, with the break-glass `kubectl
   --context admin@homelab ...`; `kubectl oidc-login clean` to clear the
   cache. With keyring storage, `~/.kube/cache/oidc-login/` holds only
   `*.lock` files and the Keychain has a `kubelogin` item (`security
   find-generic-password -s kubelogin`).

## Docs

- `docs/remote-access.md`: a "Kubernetes API login" section (who, the
  context, the runbook link), the admin certificate as break-glass, and a
  "Why it is like this" entry with the rejected options above.
- `docs/threat-model.md`: the "Admin kubeconfig" row says break-glass; a
  new row for the OIDC login (the 12-hour bound, LAN only, the hand-made
  `admins` subgroup residual); the item leaves "Planned".
- `docs/talos.md`, "Machine config": the patch and what applying it does
  (no reboot, a kube-apiserver restart).
- `docs/runbooks/README.md`: the new runbook in the index.

## Verification

| Check | Where |
| --- | --- |
| Static: the rendered configs, the client rules, the binding | `scripts/ci/talos-validate.sh`, `tests/bash/test_keycloak_realm.sh`, `tests/test_kubernetes_oidc.py`, portal tests, in `ci` |
| The API server starts with an unreachable issuer | the `talos-upgrade` rehearsal |
| The client as configured | the realm-settings Job's read-back after the sync |
| Rights | `kubectl auth can-i` with `--as-group` (task 1) |
| No reboot, one API server at a time, all three on the new config | dry run, `/proc/uptime`, the mirror pod's annotation, the config hashes, `talos-drift` (task 2) |
| A real login with OTP, the 12-hour re-login | the operator, with the runbook (task 3) |
| Break-glass | `kubectl auth whoami` with the admin certificate after the rollout |
