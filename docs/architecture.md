# Architecture

Argo CD deploys the cluster from this repository: one root Application, three
layers, one Application per app. Every Application tracks `main`. This page is
the shape of that tree and why it has that shape; addresses are in
[networking.md](networking.md), first install in [bootstrap.md](bootstrap.md).

## Cluster

| Part | What |
| --- | --- |
| Board | Turing Pi 2, which powers all four slots on with the board |
| Nodes | 4x Turing RK1 (Rockchip RK3588, arm64, 32 GB RAM, 29 GB eMMC): `homelab-cp-1`..`cp-3` (control plane), `homelab-w-1` (worker) |
| OS | Talos Linux v1.14.2 (kernel 6.18, containerd 2.3), installed on the eMMC; static addresses in the node patches, [`talos/nodes/`](../talos/nodes) |
| Kubernetes | v1.37.1, etcd 3.7 on the three control planes, which also run workloads |
| API endpoint | `192.168.1.11:6443`, a VIP that Talos holds on one control plane ([talos.md](talos.md#nodes)) |
| CNI | Cilium 1.20.2: kube-proxy replacement, LB-IPAM with L2 announcements, Gateway API |
| Storage | TrueNAS SCALE 25.10.10 at `192.168.1.228` (interface `enp7s0f0`): iSCSI block volumes through democratic-csi, an NFS share for media, and one SMB share for the household's Windows and macOS machines, which sign in as `nedsi` (guests can connect but the dataset's ACL gives them no access to its folders) |
| GitOps | Argo CD v3.5.5 in namespace `argo` (Helm release `argocd`, chart argo-cd 10.10.3) |

Everything runs single-replica. Most workloads hold a `ReadWriteOnce` volume,
so a second replica could not mount it, and there is one storage backend
anyway. Talos and Kubernetes upgrades are Renovate pull requests, rehearsed
in CI and rolled out one node at a time by tuppr after the merge
([talos-cheatsheet.md](talos-cheatsheet.md#talos-and-kubernetes-upgrades)).
Replacing a failed node is a re-flash and an
`apply-config`
([talos-cheatsheet.md](talos-cheatsheet.md#adding-or-replacing-a-node)).

## The tree

```
bootstrap/root-app.yaml          applied once by hand (kubectl apply)
  root                           -> deploy/clusters/homelab/bootstrap
    project-{infrastructure,platform,apps}   AppProjects, wave -1
    layer-infrastructure         wave 1 -> deploy/clusters/homelab/infrastructure
    layer-platform               wave 2 -> deploy/clusters/homelab/platform
    layer-apps                   wave 3 -> deploy/clusters/homelab/apps
      one Application per app    -> deploy/<layer>/<app>/  or a Helm chart
```

`clusters/homelab/` holds only Argo CD objects (`root.yaml`, the AppProjects,
the layers and the leaf Applications). `infrastructure/`, `platform/` and
`apps/` hold only Kubernetes manifests and Helm values. `bootstrap/root-app.yaml`
and `clusters/homelab/root.yaml` are the same object; CI fails if they differ.

### Layers

| Layer | Applications | Depends on |
| --- | --- | --- |
| infrastructure | `namespaces`, `secrets-infrastructure`, `gateway-api`, `cilium`, `cilium-config`, `cert-manager`, `cert-manager-issuers`, `external-dns`, `gateway`, `democratic-csi`, `kyverno`, `kyverno-policies` | nothing |
| platform | `secrets-platform`, `cnpg`, `barman-cloud-plugin`, `kube-prometheus-stack`, `keycloak` | StorageClasses, certificates |
| apps | `secrets-apps`, `immich`, `mealie`, `paperless`, `syncthing`, `theater` | databases, identity, routing |

Sync waves inside `infrastructure`:

| Wave | Application | Why here |
| --- | --- | --- |
| -30 | `namespaces` | Secrets need their namespace |
| -25 | `secrets-infrastructure` | Before anything mounts one |
| -20 | `gateway-api` | CRDs before Cilium programs a Gateway |
| -10 | `cilium` | CNI |
| -5 | `cilium-config` | LB IP pools and the L2 policy need Cilium's CRDs |
| 0 | `cert-manager` | Its CRDs before any issuer |
| 5 | `cert-manager-issuers` | |
| 10 | `external-dns` | |
| 15 | `gateway` | The shared entrypoint |
| 20 | `democratic-csi` | StorageClasses before any PVC in later layers |
| 25 | `iscsi-volumes`, `nfs-storage` | Static `Retain` PVs (and the NFS PVCs) before the apps claim them |
| 26 | `kyverno` | Last: nothing in a cold start waits on it |
| 27 | `kyverno-policies` | Needs the ValidatingPolicy CRD |

`platform`: `secrets-platform` (-25), `cnpg` (0), `barman-cloud-plugin` (5), `kube-prometheus-stack` (10),
`keycloak` (20). `apps`: `secrets-apps` (-25), every app at 0.
Waves order a layer's sync, not each Application's own poll after a merge,
so a new Secret merges before the change that uses it
([secrets.md](secrets.md#everyday-work)).

On a cold start `cnpg` and `barman-cloud-plugin` fail once with `no matches for kind "PodMonitor"`,
because the Prometheus CRDs arrive with `kube-prometheus-stack` at wave 10. The
retry policy on every Application (5 tries, 5 s doubling to 3 min) absorbs it.

### Sync policy

| Applications | Automated | Prune |
| --- | --- | --- |
| `root`, the three layers, `namespaces` | yes, self-heal | no |
| `cilium`, `democratic-csi` | yes, self-heal | no |
| Static volumes: `iscsi-volumes`, `nfs-storage` | yes, self-heal | no |
| Leaves that ship CRDs: `gateway-api`, `cert-manager`, `cnpg`, `kube-prometheus-stack`, `kyverno`, `tailscale-operator`, `trivy-operator`, `tuppr` | yes, self-heal | no |
| `barman-cloud-plugin` (WAL archiving of every database) | yes, self-heal | no |
| `argocd` | yes, self-heal | yes, last; its CRDs carry `Delete=false,Prune=false` |
| Every other leaf, including `immich` | yes, self-heal | yes |

An object that a chart upgrade stops rendering in an Application with
`prune: false` stays live, marked `requiresPruning`, until a person prunes it
through Argo CD: `ArgoCDAppStillOutOfSync` lists the Application after 3
hours ([runbook](runbooks/alerts/ArgoCDAppStillOutOfSync.md)).

Every PVC, CNPG Cluster, StatefulSet and Namespace carries
`argocd.argoproj.io/sync-options: Delete=false,Prune=false`, and no Application
has the cascading `resources-finalizer`. The photo library PVC
`immich/immich-data` belongs to no Application. The reasons are in
[decisions.md](decisions.md#no-prune-where-a-deletion-is-an-outage).

### AppProjects

Each layer has an `AppProject`. None wildcards cluster-scoped kinds:

- `infrastructure`: an enumerated `clusterResourceWhitelist` (Namespace,
  PersistentVolume, ClusterIssuer, the two Cilium kinds, CRDs, ClusterRole and
  binding, CSIDriver, StorageClass, GatewayClass,
  ValidatingPolicy, the webhook and admission-policy kinds), each entry
  commented with what needs it.
- `platform`: a shorter enumerated list.
- `apps`: namespaced kinds only, in a fixed list of destination namespaces.

A kind that is not on the list cannot be created by that layer: the sync fails
and names the kind. That is why `infrastructure/network-policies/` uses
namespaced `CiliumNetworkPolicy`, not `CiliumClusterwideNetworkPolicy`. Widening
a list is a deliberate edit with the reason on the same line.

CI runs the same check before merge (repo-policy `appproject-kinds`): every
rendered object must pass its Application's AppProject, kinds and namespaces.
The scope of a custom kind comes from its rendered CRD; kinds whose CRD an
operator installs at runtime (Cilium, Tetragon, Talos) are listed in
`ci/crd-scopes.txt`.

## Admission policy (Kyverno)

Kyverno runs the same policy files as CI (`policies/kyverno/`, see
[testing.md](testing.md)). 17 policies are in Deny (16 baseline and `require-probes`): the ones with no
live finding outside the excluded namespaces once the PolicyExceptions
(`policies/kyverno/exceptions`) were in, and which block in CI over `deploy/`
and the rendered Helm apps (`BLOCKING` in `scripts/ci/kyverno.sh`). The rest
stay in Audit until their reports are clean. `require-requests-limits` waits
on #1406 (after the HA work of #917).

Every app container runs with one of two profiles
([Workload hardening](#workload-hardening)), checked in CI by the repo-policy
rule `pod-hardening`.

- `infrastructure/kyverno`: the chart, admission, reports and cleanup
  controllers (the cleanup controller runs the `DeletingPolicy`
  `delete-shutdown-pods`), background controller off, one replica each,
  namespace `kyverno` (PSA `restricted`). The cleanup controller skips what
  Kyverno's `resourceFilters` match, so `kube-system` is taken out of them
  (`config.resourceFiltersExcludeNamespaces`); the repo-policy rule
  `deleting-policy-filters` fails when a filter hides a workload namespace.
- `infrastructure/kyverno-policies`: renders `policies/kyverno` with every
  policy patched to `validationActions: [Audit]` (the 17 above `[Deny]`),
  `failurePolicy: Ignore` and a 3 s webhook timeout. The vendored files stay byte for byte upstream.
- Cold start: every webhook fails open (`forceFailurePolicyIgnore`) and skips
  `kube-system`, `argo`, `cilium`, `kyverno` and `tailscale`, so a missing or
  slow Kyverno never blocks pod creation.
- Reports: an hourly background scan writes `wgpolicyk8s.io/v1alpha2`
  `PolicyReport`s for every namespace, the excluded ones included.

Check:

```sh
kubectl --request-timeout=10s get validatingpolicies
kubectl --request-timeout=10s get validatingwebhookconfigurations -l webhook.kyverno.io/managed-by=kyverno \
  -o jsonpath='{range .items[*].webhooks[*]}{.name} {.failurePolicy}{"\n"}{end}'
kubectl --request-timeout=10s get policyreports -A | head
```

Expected: 27 policies, every webhook `Ignore`, reports in the app namespaces.

## Placement of stateful pods

The databases and the household's stateful apps run on the three control
planes, spread across them, and never on `homelab-w-1`, the qBittorrent node.
The `MutatingPolicy` `stateful-on-control-planes`
(`infrastructure/kyverno-policies/`) sets this on each pod when it is
created:

- Matched: every CloudNativePG instance (`cnpg.io/podRole=instance`), and the
  pods of audiobookshelf, calibre-web, grafana, home-assistant, jellyfin,
  keycloak, mealie, mosquitto, paperless, plex, seerr and syncthing, by
  namespace and app label. A pod with its own node affinity is left alone.
- Set: the label `homelab.lilalala.com/spread=stateful`, a required node
  affinity on `node-role.kubernetes.io/control-plane`, and a preferred pod
  anti-affinity against that label in every namespace, per node.
- Pods only (autogen off): a merge restarts nothing and Argo CD sees no
  drift. A running pod moves when it is next recreated.
- Fails open like every Kyverno webhook: with Kyverno down, a pod schedules
  without it and can land on `homelab-w-1`.

Check (no output when nothing is misplaced):

```sh
kubectl --request-timeout=10s get pods -A -l homelab.lilalala.com/spread=stateful \
  --field-selector spec.nodeName=homelab-w-1
```

## Admission policy (Pod Security)

Pod Security admission enforces one level per namespace, from the `enforce`
label in `infrastructure/namespaces/namespaces.yaml` (its header lists the
levels and why each namespace below `restricted` is there). It runs inside
the API server: no webhook, the same in a cold start and with Kyverno down.
`warn` and `audit` carry the target level, so a namespace below `restricted`
already reports what would fail. The labels set no version, so every level is
`latest`. PSA judges a Pod when it is created: changing a label never touches
a running Pod, only the next rollout, node drain, CronJob run or operator Job.

- Gate: a namespace moves to `restricted` (the flip, one namespace per pull
  request) after `scripts/psa-readiness.sh <namespace>` prints `READY`, with
  three read-only checks:
  - G1, a server dry-run of the `enforce=restricted` label: the API server
    warns about every existing Pod that fails;
  - G2, the namespace's PolicyReports: no `fail` of the Pod Security policies
    or `require-run-as-non-root-user` on a Pod or a controller (old
    ReplicaSets at 0 ignored), and `KyvernoReportsStale` silent;
  - G3, a server dry-run create of a Pod from every controller's template,
    which covers Deployments at 0, CronJobs between runs and StatefulSets
    whose Pod is gone.

  Pods that operators build (CloudNativePG instances and Jobs, tuppr's Jobs)
  are not in git: the flip pull request lists them, checked against the
  operator's source at the pinned version or with a server dry-run of an
  equivalent Pod.
- CI: `scripts/ci/kyverno.sh` makes the restricted set block for objects in
  the namespaces `namespaces.yaml` marks `enforce: restricted`, read at run
  time. It keeps for this check the Helm-rendered objects of the
  webhook-excluded namespaces that enforce `restricted` (today `argo` and
  `kyverno`), because PSA has no such exclusion.
- Operator releases: a tuppr, CloudNativePG or Barman Cloud plugin release
  can build Pods a level rejects, and CI cannot see them. Renovate merges
  those updates on weekdays, 09:00 to 16:59 Zurich (label
  `automerge-weekdays`), and
  [PodSecurityEnforceDenied](runbooks/alerts/PodSecurityEnforceDenied.md)
  pages when more than 5 Pods are rejected in enforce mode within
  30 minutes. A retrying controller passes 5 within minutes; a single
  rejected dry run does not. The metric has no namespace label: the
  `FailedCreate` events name the namespace.
- Way back: the break-glass, with the admin kubeconfig alone, is
  `skip-reconcile` on the `namespaces` Application, the namespace relabelled
  `baseline`, then the revert. Steps, the flip procedure and the Kyverno
  break-glass: [runbooks/pod-security.md](runbooks/pod-security.md).

## Workload hardening

Every app container runs with one of two security contexts, checked in CI by
the repo-policy rule `pod-hardening` in `APP_NAMESPACES`
(`scripts/ci/repo_policy.py`):

| Profile | Pod and container settings | For |
| --- | --- | --- |
| non-root | `runAsNonRoot`, the image's own uid and gid (else `1000:1000`, the `PUID`/`PGID` the apps use), seccomp `RuntimeDefault`, `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]` | an image with its own non-root user, or whose upstream documents a uid |
| root | the same without `runAsNonRoot` and without `runAsUser`, with only `CHOWN`, `DAC_OVERRIDE` and `FOWNER` added back, plus `KILL`, `SETGID` and `SETUID` for an image whose root supervisor switches to the app's uid (s6-overlay, `su-exec`, `gosu`) | an image that needs root at start, a container that sets `UMASK`, or a read-write NFS mount |

The image's own user is the image config's `User`, or the user its
entrypoint switches to, read from the image's `/etc/passwd` at the pinned
digest. `runAsUser: 0` is refused by `require-run-as-non-root-user` (Deny).
`KILL` lets an s6 supervisor stop the app it runs as another uid; without it
every stop ends in `SIGKILL` after the grace period. A root-profile container
has a `non-root` line with its reason in `ci/pod-hardening-gaps.txt`; the
media containers on the NFS share wait on #1407.

- Probes: readiness checks what serving needs. Liveness checks only the
  process (its port, or a health path free of database calls; else
  `tcpSocket`) and restarts the container only after at least 2 minutes of
  failures (by default every 30 s, 5 failures allowed). A startup probe (5 minutes) is added when the app
  took over 60 s to become Ready or runs migrations at start.
- `fsGroup`: only where files on a mounted claim belong to another uid or gid
  (`find <mount> \( ! -user <uid> -o ! -group <gid> \)` in the running
  container), with `fsGroupChangePolicy: OnRootMismatch`. Never on
  `immich-data`, on the Syncthing volume (Syncthing would sync the group
  change to every peer) or on an NFS mount, where it has no effect.
- Tokens: a Pod of the `default` ServiceAccount sets
  `automountServiceAccountToken: false`, and no binding grants a `default`
  account anything. A Pod that calls the API has its own ServiceAccount, named
  by a binding. In `APP_NAMESPACES`, an own account no binding names gets no
  token either (the Immich chart's accounts, through its pod options).
- Sizing of the operator-built Pods (the CloudNativePG instances, the
  `plugin-barman-cloud` sidecar, Prometheus, Alertmanager and the config
  reloader), the Tetragon and node-exporter DaemonSets and the
  infrastructure charts: from Prometheus over 14 days, a CPU request at the
  p95 of usage (10m to 1000m, no CPU limit), a memory request at the p95 of
  the working set (rounded up to 16Mi, at least 32Mi), and a memory limit at
  the largest of twice the 14-day maximum and twice the request (rounded up
  to 64Mi, at least 128Mi, at least 512Mi for `postgres`).
- The sidecar's resources sit in `ObjectStore.spec.instanceSidecarConfiguration`,
  and the plugin applies them only when it creates an instance Pod. Each
  `ObjectStore` therefore syncs before its `Cluster` (sync wave `-1`), and a
  change of the sidecar alone needs `kubectl cnpg restart` to reach a running
  instance.
- Moving a policy to Deny: `scripts/kyverno-deny-readiness.sh <policy>` prints
  `READY` when the policy has no `fail` outside the webhook-excluded namespaces
  and the reports are under 2 hours old. The pull request adds the policy to
  the `[Deny]` patch of `infrastructure/kyverno-policies/kustomization.yaml`
  and to `BLOCKING`, with a `PolicyException` for what a chart cannot set.
  [KyvernoDenied](runbooks/alerts/KyvernoDenied.md) pages when one policy
  rejects more than 5 requests within 30 minutes.

## deploy/: rendered manifests

Argo CD does not run kustomize for most of the tree. `scripts/render-deploy.sh`
renders every kustomization ahead of time into `deploy/`, and the Applications
point there. One file per object, named `<kind>-<name>.yaml` (for example
`deploy/apps/theater/deployment-sonarr.yaml`), so a directory listing is the list
of what runs.

```sh
task render          # regenerate deploy/ after changing a manifest
task render:check    # what CI runs: fails if deploy/ differs from its sources
```

`deploy/` is build output: never edit it by hand. The pre-commit hook
re-renders. The renderer's kustomize version is pinned in the header of
`scripts/render-deploy.sh`.

Not rendered:

- The three `*/secrets` directories. Rendering them runs KSOPS, which decrypts,
  so the output would be plaintext Secrets. `render-deploy.sh` refuses those
  paths, and their Applications point at the source directory and decrypt on
  the repo-server ([secrets.md](secrets.md)).
- Upstream Helm charts. They stay versioned `chart:` sources (Renovate bumps
  them) with values in a real file.

## Helm charts

Charts are multi-source Applications: the chart, plus this repository as
`ref: values` for the values file.

```yaml
sources:
  - repoURL: https://helm.cilium.io
    chart: cilium
    # renovate: datasource=helm depName=cilium registryUrl=https://helm.cilium.io
    targetRevision: 1.17.18
    helm:
      releaseName: cilium
      valueFiles:
        - $values/infrastructure/cilium/values.yaml
  - repoURL: https://github.com/ned-si/homelab.git
    targetRevision: main
    ref: values
```

A chart that needs extra manifests (a database, an HTTPRoute) gets a third
source with a `path`, as in `clusters/homelab/apps/immich.yaml`.

`releaseName` keeps the name of the Helm CLI release the Application took over
(`cilium`, `iscsi` for democratic-csi), so every object kept its name. Their old
`sh.helm.release.v1.*` Secrets are stale metadata. Never `helm uninstall` either
release: it deletes the CNI or the CSI driver.

The Argo CD release itself is not an Application. It is upgraded with the Helm
CLI from a merged commit, as described at the top of
`bootstrap/argocd-values.yaml`, with the chart version from
`ci/helm-releases.yaml`.

## Sessions

Long for user apps, short for platform tools. Keycloak holds one long SSO
session per device. User apps (Immich, Mealie, Paperless) log in
through it once and stay logged in. Platform tools (Argo CD, Grafana, the
`homelab` realm admin console) ask for the password again once the last
password login is 12 hours old.

| Where | Setting | Value |
| --- | --- | --- |
| Keycloak realm `homelab` | SSO session idle / max | 30 d / 365 d |
| | Remember me idle / max | 180 d / 365 d |
| | Offline session idle / max | 365 d / none |
| | Access token | 5 min |
| | Browser flow `browser-loa`: password step behind "Condition - Level of Authentication", level 1 | max age 12 h |
| | OTP after the password: required for realm role `mfa-required` (group `admins`), optional for everyone else | TOTP, 6 digits, 30 s, SHA1 |
| | ACR `platform` = level 1 (`acr.loa.map`); default ACR of `argocd`, `grafana-oauth`, `security-admin-console`, `headlamp`, `hubble`, `syncthing` | `platform` |
| Keycloak realm `master` (Keycloak admin) | sessions: defaults; browser flow `browser-otp`: password and OTP for every user | 30 min idle, 10 h max |
| Immich | built in: session tokens do not expire, cookies last 400 d; OAuth `autoLaunch` and `autoRegister` on; mobile redirect `app.immich:///oauth-callback` | none to set |
| Mealie | `TOKEN_TIME` | 8760 h |
| Paperless | `PAPERLESS_SESSION_COOKIE_AGE` | 365 d |
| Jellyfin, Plex clients | app tokens without expiry; Jellyfin Quick Connect is on; Plex sessions belong to the Plex account | none to set |
| Theater admin UIs (oauth2-proxy `theater-sso`) | `--cookie-expire`, `--cookie-refresh` | 365 d, refreshed hourly |
| Syncthing GUI (oauth2-proxy `syncthing-sso`) | `--cookie-expire`, `--cookie-refresh`; Syncthing's own GUI login is removed, and only the proxy reaches the GUI port | 12 h, refreshed hourly |
| Grafana | `login_maximum_inactive_lifetime_duration` / `login_maximum_lifetime_duration`; no refresh token | 12 h / 24 h |
| Argo CD | `oidc.config`: no refresh, no `offline_access` | Keycloak token lifetime |

How the 12 hours work: a client that requests ACR `platform` is only
satisfied by an SSO cookie whose level-1 (password) login is younger than the
max age; otherwise Keycloak shows the login form. Clients that request no ACR
are satisfied by the cookie alone, so the user apps never see the prompt.

OTP is part of the level-1 login. After the password, a holder of the realm
role `mfa-required` (`platform.conf` `mfa_role`, mapped to `mfa_groups`)
always gets the OTP Form; one without an authenticator is asked to set one up
(required action `CONFIGURE_TOTP`). Other users get the OTP Form only when
they set up OTP themselves. The Keycloak admin console (realm `master`) asks
every user for both. No client of either realm allows the password grant,
which would skip the OTP, and the `keycloak-realm-settings` Job logs in as
the master client `realm-settings` (client credentials), so the admin's OTP
does not stop it. Both realms run brute-force detection with a temporary
lockout only (`sessions.conf`; `platform.conf` `master_fields` for `master`)
and keep login and admin events for 7 days (`events_expiration`). Enrolment,
a lost phone and break-glass: [keycloak-otp.md](runbooks/keycloak-otp.md).

The realm values live in `platform/keycloak/realm/sessions.conf`,
`platform.conf`, `clients.conf` and `access.conf`. After every sync of the
`keycloak` Application, the PostSync Job `keycloak-realm-settings` writes them
with `kcadm.sh` and reads them back; a mismatch fails the Job and the sync.
Only what those files list is managed. Users, credentials, group members and
other client settings stay in the Keycloak admin console.

### Per-app access

`access.conf` lists the groups that may log in to each app client. Each
client gets a role `access`, mapped to exactly those groups, and its own
browser and direct-grant flows (`access-<client>`, `access-<client>-direct`):
the usual login, then "Condition - user role" (not `<client>.access`) and
"Deny access". The check runs after the SSO cookie too, so a session for one
app does not open another; a user outside the groups sees Keycloak's "Access
denied" page. A denial counts as a failed login for brute-force detection, so
a user who keeps opening an app they are not in can lock their account.

| Group | Apps |
| --- | --- |
| `admins` | every app; admin in Argo CD (`role:admin`), Grafana (org Admin) and the theater admin UIs; a normal user in Home Assistant |
| `household` | Immich, Audiobookshelf, Calibre-Web, Mealie, Paperless, Home Assistant |
| `relatives` | Immich, Audiobookshelf, Calibre-Web, Mealie, Paperless |
| `friends` | Immich, Audiobookshelf, Calibre-Web, Mealie, Paperless |
| `ArgoCDAdmins` | Argo CD, `role:admin` |
| `TheaterAdmins` | the theater admin UIs |
| `HomeAssistantAdmins` | Home Assistant, administrator |

Members of `admins` and of the three per-app admin groups need OTP
(`platform.conf` `mfa_groups`). Home Assistant admin needs
`HomeAssistantAdmins` even for `admins`: `hass-oidc-auth` maps one group to
its admin role (`roles.admin` in `apps/home/config/configuration.yaml`), and
sets the role only when it creates the Home Assistant user, at the first
login.

`friends` and `relatives` have subgroups, listed in `groups.conf` with
their parent first:

| Subgroup | For |
| --- | --- |
| `friends/amicale` | friends from the amicale |
| `friends/band` | band members |
| `friends/misc` | other friends |
| `relatives/peru` | relatives in Peru |
| `relatives/switzerland` | relatives in Switzerland |
| `relatives/switzerland/cousins` | the younger cousins |

A subgroup is a label: it has no role mapping, no gate names it, and its
members stay direct members of the top-level group, so they reach the
same apps ([decisions.md](decisions.md#keycloak-subgroups-are-labels)).
The groups claim (client scope `groups`, mapper `full.path=false`) lists
each direct group by its bare name: a friend in `friends/amicale` gets
`["friends", "amicale"]`. The Job creates missing subgroups and never
deletes one; it logs `WARN group /<path>: <n> member(s) not in
/<top-level>` for a member outside the top-level group, `WARN group
/<path> is not in groups.conf` for a subgroup made in the console, and
fails on a role mapped to a subgroup. Two checks keep subgroups out of
the gates: `apply.sh`'s static check fails when `access.conf` names a
subgroup path or leaf (CI runs it in `tests/bash/test_keycloak_realm.sh`),
and the repo-policy rule `keycloak-group-names` fails when an
oauth2-proxy, Argo CD, Grafana, Home Assistant or the portal names one.

A new user gets no app until they are in a group: Users, the user, Groups,
Join group; a friend or relative joins the top-level group and the
subgroup
([add-a-person.md](runbooks/add-a-person.md#1-create-the-keycloak-user)).
To give a group another app, add it to the client's line in
`access.conf` and merge. A different audience gets a new group named for
its members, never a grant to one person
([add-a-person.md](runbooks/add-a-person.md#open-an-app-to-more-people)).

To change a value, edit the file, run `task render` and merge. To check the
live realm:

```sh
kubectl -n keycloak logs job/keycloak-realm-settings
```

Expected: one `ok   <name>=<value>` line per managed value, `ok   flow
browser-loa: 13 executions`, `ok   flow browser-otp: 4 executions`, and no
`FAIL` line.

To end a session early (lost phone), sign the user out in the Keycloak admin
console (Users, the user, Sessions) and in the app itself (Immich: Account
settings, Authorized devices; Jellyfin: Dashboard, Devices; Plex: Account,
Authorized Devices).

## First-party code

Four images are built from this repository; everything else is upstream.

| Sources | Image | Workflow | Deployed by |
| --- | --- | --- | --- |
| `site/` (Hugo blog on nginx) | `ghcr.io/ned-si/homelab-site` | `site-publish.yaml` | `apps/website/` |
| `dashboard/` (Go, [homelab-dashboard.md](homelab-dashboard.md)) | `ghcr.io/ned-si/homelab-dashboard` | `dashboard-publish.yaml` | `apps/homelab-dashboard/` |
| `jamulus/` (the upstream Jamulus server, signed `.deb` on Debian) | `ghcr.io/ned-si/homelab-jamulus` | `jamulus-publish.yaml` | `apps/jamulus/` |
| `portal/` (Go, the household portal, [portal.md](portal.md)) | `ghcr.io/ned-si/homelab-portal` | `portal-publish.yaml` | `apps/portal/` |

The site is built for `linux/arm64`, the others for `linux/arm64` and
`linux/amd64`. Each carries an SBOM and a signed SLSA provenance attestation,
is signed keyless with cosign by its own workflow on `main`
(`ci/image-signers.yaml`), checked by Kyverno's `verify-own-images`,
and reaches the cluster by digest through a Renovate pull request. Go code
follows the Google Go Style Guide, enforced by `dashboard/.golangci.yaml` and
`portal/.golangci.yaml`.

Anyone can verify the pinned images, with no key to fetch: the signature
names the workflow that built the image, and the provenance its source
commit. From the repository root, with cosign and `gh` on `PATH`:

```sh
for pair in homelab-site:site-publish homelab-dashboard:dashboard-publish homelab-jamulus:jamulus-publish homelab-portal:portal-publish; do
  img=${pair%%:*} wf=${pair#*:}
  ref=$(grep -rhoE "ghcr.io/ned-si/$img:main@sha256:[0-9a-f]{64}" apps | head -1)
  cosign verify \
    --certificate-identity "https://github.com/ned-si/homelab/.github/workflows/$wf.yaml@refs/heads/main" \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com \
    "$ref" > /dev/null
  gh attestation verify "oci://ghcr.io/ned-si/$img@${ref#*@}" --owner ned-si
done
```

Expected: for each image, cosign prints `The cosign claims were validated`
on stderr and `gh` exits 0, printing `Verification succeeded!` in a
terminal. A signature by any
other workflow fails.

## Site-specific values

What changes if the house, the LAN or the NAS changes. Re-render after editing
any of the manifests (`task render`).

| Value | Where |
| --- | --- |
| WAN IP | `infrastructure/external-dns/values.yaml` (`--default-targets`), the only copy |
| API VIP `192.168.1.11` | `infrastructure/cilium/values.yaml` (`k8sServiceHost`), `bootstrap/variables.tf`, `talos/base/controlplane.yaml` (`endpoint`, cert SANs), `talos/nodes/homelab-cp-*.yaml` (`Layer2VIPConfig`) |
| Node addresses | `talos/talconfig.yaml` (`nodes:`) |
| LoadBalancer pools | `infrastructure/cilium/ip-pools.yaml` |
| Pinned LoadBalancer IPs | `infrastructure/gateway/gateway.yaml` (`.254`), `apps/theater/qbittorrent.yaml` (`.200`), `apps/syncthing/services.yaml` (`.201`) |
| NAS address | inline NFS volumes in `apps/theater/*.yaml` and `apps/immich/resources/backup-files.yaml` (the local Immich backup), `infrastructure/nfs-storage/*.yaml`, and three times in `infrastructure/secrets/democratic-csi-iscsi.sops.yaml` (API host, SSH host, iSCSI portal) |

`git grep -n 192.168.1.` lists every occurrence. Files carrying a
`SITE-SPECIFIC` comment are a subset of that list.

## Why it is like this

- Layers with sync waves: nothing in `apps` can be healthy before `platform`,
  nor `platform` before `infrastructure`, so a cold start converges on its own
  instead of needing manual sync ordering. Rejected: one flat app-of-apps.
- Rendered manifests: the pull request diff is exactly what the cluster
  receives, a sync does not depend on github.com for remote bases, and the
  kustomize exec flag that KSOPS needs applies to three directories instead of
  the whole repository. Rejected: Argo CD running kustomize at sync time.
- Enumerated AppProjects: `clusterResourceWhitelist` is the only thing that
  reports "this chart started creating a new kind of object". Rejected: the
  `default` project, where everything is allowed.
- Long sessions for user apps: one household, a handful of devices, and TV
  and phone apps that cannot easily sign in again. Repeated login prompts
  cost more than they protect; a lost device is handled by revoking its
  sessions. Rejected: short sessions with silent re-login, which most of these
  apps cannot do.
- Short sessions for platform tools: there is a single admin, and a stolen
  Argo CD or Grafana session is cluster-admin. Enforced once in Keycloak (a
  level-of-authentication max age) rather than per app, so every platform
  client gets the same rule. Rejected: per-client session lifetimes, which do
  not force a password when the SSO cookie is still valid.
- OTP by realm role, not for everyone: the admins hold cluster-admin tools,
  so OTP is required for the admin groups and optional for everyone else.
  Rejected: OTP for every user, and the `auth-conditional-otp-form`
  authenticator (deprecated in favour of conditional subflows).
- Realm settings applied by a Job with `kcadm.sh`, scoped to what two files
  list: it cannot reset users, credentials or other client settings. Rejected: a full
  realm import (keycloak-config-cli), which would make every client and
  mapper code first and is a larger change.
- Admission policies vendored from `kyverno/policies` byte for byte, with
  CI's `BLOCKING` list and the cluster's Deny patches choosing what blocks:
  CI and the cluster read the same files, and an upstream update is a diff
  of upstream's. Rejected: the `kyverno-policies` chart (Pod Security only,
  and CI would read rendered chart output) and editing `validationActions` in
  the vendored files. A homelab policy exists only where upstream has none or
  misses findings (`require-probes`).
- Kyverno is in the infrastructure layer, synced after `democratic-csi` and
  before `network-policies`: its policies are cluster guardrails, like the
  CNI. Rejected: the platform layer.
- Stateful pods are placed at admission (`stateful-on-control-planes`), so a
  recreate after an outage lands on the control planes without anyone
  moving it, and the merge restarts nothing. The node affinity is required:
  the anti-affinity score is normalised across nodes and would pull pods back
  to an empty `homelab-w-1`. Rejected: affinity in each manifest (every
  Deployment and CNPG `Cluster` rolls at once on merge), a `PreferNoSchedule`
  taint on `homelab-w-1` (moves every workload, Immich's own
  off-control-plane preference included, and needs a node apply), and
  `topologySpreadConstraints` (they count pods of one namespace only).
- Kyverno never blocks a cold start: every webhook fails open with a 3 s
  timeout, and reports come from background scans. Rejected:
  `failurePolicy: Fail`, where a dead webhook stops every pod. Pod Security
  admission, inside the API server, is the control that holds with Kyverno
  down.
- Expected findings are PolicyExceptions, one per workload with its reason,
  so a failing result means something new. Rejected: namespace exclusions,
  which also hide the next, unexpected finding there.
- Pod Security admission enforces, per namespace; Kyverno audits. PSA has no
  webhook to fail open and holds in a cold start. Rejected: Kyverno Deny as
  the only enforcement (its webhooks fail open by design), and a second copy
  of the restricted policies scoped to restricted namespaces (double reports
  for a rejection CI already gives before merge).
- The Kyverno restricted set, except `require-run-as-non-root-user` (Deny),
  stays in Audit cluster-wide until its reports are
  clean (#1021); CI blocks it only in namespaces that enforce `restricted`.
  Without that CI rule, a change that fails `restricted` merges and its Pods
  cannot start, and a `Recreate` Deployment stays down until the revert.
  Rejected: Deny now with a PolicyException per failing workload (it turns the
  findings into `skip`), and a second namespace list in `kyverno.sh` (it
  drifts from `namespaces.yaml`).
- The flip gate asks the API server for the PSA verdict itself (dry runs),
  over every template, CronJobs included. Rejected: the metric
  `pod_security_evaluations_total`, which has no namespace label, and a soak
  of days before each flip, which measures nothing when PSA judges Pod specs,
  not traffic.
- Every namespace has an explicit `enforce` label, `baseline` included: the
  level then holds on any cluster (the kind pre-production cluster, a
  rebuild), and repo-policy can require it. `enforce-version` stays
  `latest`, as `warn: latest` reports a tightened standard at the next apply.
  Rejected: relying on the Talos default, and pinning the version (a label
  bump in every namespace at each Kubernetes minor).
- The break-glass is `skip-reconcile` on the `namespaces` Application, then a
  relabel: it stops Argo CD restoring the label for that Application only.
  Rejected: scaling the application controller to 0 (stops every app and the
  auto-rollback's syncs), turning off self-heal (the layer above heals it
  back), and the git revert alone (10 to 20 minutes of CI while Pods cannot
  start). Flips merge Monday to Friday in the day; they touch no database,
  volume or running Pod, so they need no backup.
- Auto-rollback is only a backstop for a flip: a Deployment that cannot create
  Pods degrades after `progressDeadlineSeconds`, but a rejected CronJob Pod
  degrades nothing. Operator releases build Pods CI cannot see, so they page
  on any enforce denial (`PodSecurityEnforceDenied`) and merge on weekdays.
  Rejected: a post-sync CronJob that dry-runs a copy of the operator's Pod
  (the new spec exists only in the new release), running CloudNativePG and
  tuppr in the kind cluster (a database with storage on every `ci` run, and
  tuppr needs Talos), and `no-automerge` (a human gate).
- Non-root by evidence, not by trial: the image's own user or a uid upstream
  documents. Rejected: trying non-root on every image and reverting on
  failure (each failed try is an outage of a `Recreate` app), and a start test
  in a scratch namespace with empty volumes (the first-run path differs).
- A root profile rather than leaving root images alone: they still lose
  `NET_RAW`, `MKNOD` and the rest of the runtime's default set, privilege
  escalation and the unconfined seccomp profile, while `DAC_OVERRIDE` and
  `FOWNER` keep file access as it was. Rejected: dropping `KILL` (every stop
  of an s6 image ends in `SIGKILL`, which corrupts state such as
  qBittorrent's `ipc-socket`), and no change for root images (among them
  qBittorrent, open to the internet, and the media servers, off SSO).
- `immich-server` stays on the root profile (operator decision): it writes the
  photo library on `immich-data`, and non-root would need a recursive `chown`
  of the library. So `immich` stays `baseline`.
- Containers that run as root with a read-write NFS mount keep the root
  profile while the export's Mapall user is not known (operator decision,
  Jellyfin among them, #1407).
- `fsGroup` only where the ownership check asks: the apps have run as
  `PUID=1000` for years, so their files are already theirs. Rejected:
  `fsGroup` everywhere, which rewrites data it does not need to and, on
  Syncthing, syncs to every peer.
- A ratchet file of gaps rather than a list of hardened workloads: it fails CI
  on a regression and on a fixed gap still listed, so it only shrinks and
  says what is left. Rejected: Kyverno `BLOCKING` for the restricted set in
  the app namespaces (#1021's job), and review by eye.
- Resources and probes through chart values; a `PolicyException` only where a
  chart cannot set the field. Rejected: exceptions for every platform finding
  (they hide what values can fix), and post-render patches of charts (Argo CD
  renders them directly).
- `KyvernoDenied` reads the API server's
  `apiserver_admission_webhook_rejection_count`, already scraped, with the
  policy in the webhook name. A Deny policy that rejects a database instance
  Pod also takes away the CloudNativePG alerts' series. Rejected: scraping
  `kyverno_policy_results_total` (thousands of series for one alert), and
  `FailedCreate` events, which nothing alerts on.
- `readOnlyRootFilesystem` is not required (`require-ro-rootfs` in Audit,
  #1116): it needs a writable `emptyDir` for every path each image writes,
  found per app, and `restricted` does not ask for it.
- Grafana is the one view of the reports (kube-state-metrics over the
  PolicyReports, Kyverno's own metrics). Rejected: Policy Reporter and its
  UI, one more component for a count.
- The NAS runs TrueNAS SCALE (Community Edition), reached by the cluster
  only through its API, iSCSI and NFS. CORE, its FreeBSD predecessor, is in
  sustaining engineering only. The NAS has no console (no integrated GPU, the
  one PCIe slot holds the network card), so it moves between versions by the
  UI's manual update files, never by an ISO install.
- democratic-csi keeps the `freenas-iscsi` driver, which created every
  existing volume, with no fixed tool paths, so one config serves any
  TrueNAS version. Rejected: the API-only `freenas-api-iscsi` driver, which
  is experimental upstream.
- The iSCSI limit to the four nodes is kept from the cluster
  (`nas-iscsi-guard` every 10 minutes, `NASiSCSITargetOpen` after an hour):
  SCALE knows it only per target, and democratic-csi never sets it on the
  targets it creates. Rejected: setting it by hand in the UI, which misses
  every new volume.
- Planned NAS work stops the workloads with a NAS volume first
  (`scripts/nas-maintenance.sh down`, then `up`), and checks the NAS against
  a recorded baseline (`scripts/nas-check.py`). Every reboot would otherwise
  cut every iSCSI session (XFS shuts a filesystem down when its I/O fails)
  and hang every `hard` NFS mount. Rejected: letting the apps wait, which
  is what an unplanned outage does ([cold-start](runbooks/cold-start.md)).
- An unplanned NAS outage under 15 minutes only pauses iSCSI I/O (open-iscsi
  `replacement_timeout` 900 s), and `iscsi-autorecover` recreates the pods
  whose mount died anyway ([decisions.md](decisions.md#a-nas-reboot-is-ridden-out)).
- Cross-cutting decisions (`main` is production, prune policy, what is
  hand-installed): [decisions.md](decisions.md).
