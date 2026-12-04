# ArgoCDAppStillOutOfSync

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/argocd-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/argocd-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

The Application `name` has been OutOfSync for 3 hours and self-heal has not
closed the gap. The usual cause: a chart upgrade stopped rendering some
objects in an Application with `prune: false`
([architecture.md: Sync policy](../../architecture.md#sync-policy)). The live
objects stay, marked `requiresPruning`, and every self-heal sync skips them.
The apps run as before, so it can wait days.

Seen with the argo-cd chart, which dropped the notifications controller's
ClusterRole and ClusterRoleBinding (#1644, fixed for good by #1647), and with
the tailscale-operator chart, which dropped Role and RoleBinding `proxies`
(#2169).

If `ArgoCDSyncStuck` fires for the same Application, follow
[ArgoCDSyncStuck](ArgoCDSyncStuck.md) instead: a sync failed.

## Confirm

```sh
kubectl -n argo get application <name> -o json |
  jq -r '.status.resources[] | select(.status != "Synced") |
    "\(.group // ""):\(.kind):\(.namespace // "")/\(.name) requiresPruning=\(.requiresPruning // false)"'
```

Expected while it fires: one line per object that differs from git, in the
`<group>:<kind>:<namespace>/<object>` form step 2 takes. A line with
`requiresPruning=true` is an object git no longer renders. A line with
`requiresPruning=false` is drift: go to step 5.

## Fix

1. For each `requiresPruning=true` object, check that nothing uses it. For a
   ServiceAccount, Role or RoleBinding, list the ServiceAccounts the pods run
   as:
   `kubectl -n <namespace> get pods -o jsonpath='{range .items[*]}{.spec.serviceAccountName}{"\n"}{end}' | sort -u`.
   Expected: the object's ServiceAccount is not listed. Stop and open an issue
   if the list holds a CustomResourceDefinition (pruning it deletes every
   object of its kind), a PersistentVolumeClaim, a Namespace, a StatefulSet or
   a CNPG Cluster.
2. Prune only those objects, one `--resource` per object (an empty group for
   core kinds: `:ServiceAccount:<namespace>/<object>`):

   ```sh
   kubectl --request-timeout=120s exec -n argo sts/argocd-application-controller -- \
     argocd app sync <name> --core --app-namespace argo --prune \
       --resource <group>:<kind>:<namespace>/<object>
   ```

   Expected: `Phase: Succeeded` and `pruned` next to each listed object only.
   Never `kubectl delete` them, and never a sync with `--prune` and no
   `--resource`. The Argo CD UI does the same: Sync, tick Prune, select only
   the listed objects.
3. Check the app: `kubectl -n <namespace> get pods` shows every pod Running,
   as before.
4. When the same Application does it again, make pruning safe for it, in its
   own pull request: annotate the chart's CRDs
   `argocd.argoproj.io/sync-options: Prune=false,Delete=false`, then set
   `prune: true` with the sync option `PruneLast=true`. The argo-cd chart does
   it through a value (`crds.annotations`, #1647). A chart without such a
   value, such as tailscale-operator: set `installCRDs: false` and serve the
   CRDs from their own source with that annotation.
5. Drift without `requiresPruning`: open the diff in
   `https://argo.lilalala.com/applications/argo/<name>`. A field another
   controller rewrites goes in the Application's `ignoreDifferences`, in a
   pull request.

## Resolved when

`kubectl -n argo get application <name> -o jsonpath='{.status.sync.status}'`
prints `Synced`, and the alert and `ArgoCDAppOutOfSync` clear.

## Links

- [observability.md: Argo CD alerts](../../observability.md#argo-cd-alerts)
- [architecture.md: Sync policy](../../architecture.md#sync-policy)
- [decisions.md: No prune where a deletion is an outage](../../decisions.md#no-prune-where-a-deletion-is-an-outage)
- `https://argo.lilalala.com/applications/argo/<name>`
