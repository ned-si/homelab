# Tasks: kubernetes-api-keycloak-login

One PR per task, in order, each `Spec: kubernetes-api-keycloak-login#<n>`,
merged with `scripts/pr-merge.sh`; CI is the gate. Tasks marked **live**
change the cluster. Task 1 changes the live realm through the
realm-settings Job and merges on a weekday during the day. Task 2 is node
work: it merges and is applied on a weekday between 09:00 and 16:59
Zurich, after `task talos:etcd-snapshot`, each node under
`scripts/maintenance-silence.sh node/<node>`, one control plane at a time
([design, Rollout](design.md#rollout)). No backup is needed beyond the
24-hour rule: nothing here is one-way, and each step has its rollback
([design, Rollback](design.md#rollback)). "No new alerts" means
`ALERTS{alertstate="firing"}` holds the same alerts 15 minutes after the
change as before it, `TalosConfigDrift` excepted between task 2's merge
and its last apply. Defaults:
[requirements.md](requirements.md#decided-defaults). Model and effort per
[agent-models.md](../../steering/agent-models.md): each task names its
areas and the model that writes it.

- [ ] 1. The Keycloak client and the ClusterRoleBinding (**live**, realm
      Job and RBAC; harmless until task 2: nothing trusts the client yet).
      Areas: `platform/`, `tests/`, `portal/`. Model: claude-opus-5.5 high
      (it touches `platform/`).
      Files: `cli_clients` and `cli_session_max` in
      `platform/keycloak/realm/platform.conf`, `kubernetes` in its
      `platform_clients` and `groups_scope_clients`;
      `kubernetes=admins` in `access.conf`; the two loopback redirect URIs
      in `clients.conf`; the `cli_clients` static check and the create and
      read-back block in `apply.sh`
      ([design, Keycloak client](design.md#keycloak-client));
      `platform/keycloak/kubernetes-access.yaml` and its kustomization line
      ([design, RBAC](design.md#rbac)); the loopback cases in
      `tests/bash/test_keycloak_realm.sh`; `tests/test_kubernetes_oidc.py`;
      `kubernetes` in `notTiles` of `portal/internal/web/catalogue.go`;
      `task render`.
      Check: `ci` green (realm static checks, the new test, portal tests);
      the realm-settings Job of the sync Complete with `ok` lines for the
      client `kubernetes` (public, standard flow only, PKCE S256, no device
      grant, `client.session.max.lifespan=43200`, the two redirect URIs,
      default scope `groups`, `default.acr.values=platform`, access
      `admins`) and no `FAIL`; `kubectl get clusterrolebinding oidc-admins`
      exists; `kubectl auth can-i '*' '*' --as=oidc:probe
      --as-group=oidc:admins` prints `yes` and with
      `--as-group=oidc:household` prints `no`; no new alerts.
      [2.1, 2.2, 2.4-2.7, 3]
- [ ] 2. The authenticator on the control planes (**live**, node work,
      weekdays 09:00-16:59 Zurich). Areas: `talos/`, `scripts/ci/`. Model:
      claude-opus-5.5 high.
      Files: `talos/patches/kube-authentication.yaml` and its line under
      `controlPlane.patches` in `talos/talconfig.yaml`
      ([design, Authenticator](design.md#authenticator)); the invariants in
      `scripts/ci/talos-validate.sh`; the patch, with the issuer rewritten
      to `https://auth.invalid/realms/homelab`, in `PATCHES_CP` of
      `scripts/ci/talos-upgrade-rehearsal.sh` ([design, CI](design.md#ci)).
      Before merging: `ci` green with the `talos-upgrade` rehearsal run
      and passed (it is triggered by `talos/patches/`); if its `verify`
      stage fails with the unreachable issuer, stop: the design's
      start-up behaviour is wrong and the spec is revisited.
      After merging, from a worktree at `main`: the rollout of
      [design, Rollout](design.md#rollout), node by node, `homelab-cp-1`
      first; record in the PR, per node, the dry-run verdict, the try-mode
      `/readyz`, the old and new `talos.dev/config-file-version`, the
      config hash and `/proc/uptime` before and after.
      Check: the dry run announces no reboot on any node; every node's
      `/proc/uptime` keeps growing; `kubectl get --raw /readyz` through
      each node's address prints `ok`; the three config hashes are equal
      and differ from
      `sha256:d1089bbc92ecb675ca92375722ce55aefa7ea58490eb3b049027e8568aef63c0`;
      `talosctl -n 192.168.1.247 read
      /system/config/kubernetes/kube-apiserver/authentication-config.yaml`
      shows the `jwt` entry and the three anonymous paths; a manual
      `talos-drift` run prints `talos-drift: 0 node(s) differ from main`;
      `kubectl auth whoami` with the admin certificate shows `admin` in
      `system:masters`; `scripts/agent-kubeconfig.sh readonly`, then
      `kubectl get pods -A` with its kubeconfig, works; no new alerts.
      [1.1, 1.2, 1.5, 1.6, 4, 5, 6.2-6.4]
- [ ] 3. Docs, the login runbook and the first login (operator step at
      the end). Areas: `docs/`. Model: claude-opus-5.5 medium.
      Files: `docs/runbooks/kubernetes-oidc-login.md` with the steps of
      [design, Mac setup](design.md#mac-setup) (kubelogin re-read at
      writing time: version, asset digest, date) and its row in
      `docs/runbooks/README.md`; `docs/remote-access.md`,
      `docs/threat-model.md` and `docs/talos.md` as in
      [design, Docs](design.md#docs).
      Then the operator follows the runbook on the Mac: install, context,
      first login.
      Check: links resolve in `ci`; the operator reports `kubectl
      --context homelab-oidc auth whoami` showing `oidc:<username>` and
      `oidc:admins` after a login that asked for the OTP, and `kubectl
      --context homelab-oidc get nodes` listing four nodes; 12 hours or
      more after that login, the next command opens the login page
      again; no `oidc-login` file under `~/.kube/cache`.
      [1.3, 1.4, 2.3, 6.1, 7]
- [ ] 4. Close the spec. Areas: `.kiro/specs/`, `docs/`. Model:
      claude-opus-5.5 medium.
      Close per [README](../README.md#closing-a-change-spec): the
      requirements that hold, each criterion naming its check, become
      "Kubernetes API login through Keycloak" in the `access-identity`
      area spec, and the authenticator patch with its CI invariants a
      criterion in `platform-talos`; the decisions with their rejected
      options are in `docs/remote-access.md` ("Why it is like this",
      task 3); every `.kiro/specs/kubernetes-api-keycloak-login` link
      repointed; the directory deleted; the closed line in the index;
      `Closes #711`.
      Check: repo-policy `spec-lifecycle` green in `ci`; no link to the
      deleted directory. [all]

The last task closes the spec and #711. #712 (Headlamp with per-user
tokens) starts after it.
