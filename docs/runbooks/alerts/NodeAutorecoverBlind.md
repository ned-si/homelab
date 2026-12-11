# NodeAutorecoverBlind
`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/node-autorecover/rules.yaml`](../../../platform/node-autorecover/rules.yaml).
Shell: [Before you start](README.md#before-you-start).
## What it means
For 30 minutes, the `node-autorecover` runs saw a node Ready in the API but
could not reach it on the Talos API (50000) or the kubelet (10250), or, for a
control plane, could not read `/readyz/etcd` from its API server. The node
itself is fine; the runs' own path to it is broken. While it lasts, a frozen
node is not power-cycled: a second unreachable node counts as "several nodes
down", and a failing etcd check as a quorum risk. `HomelabNodeDown` still
pages for a node that goes down.
## Confirm
```sh
q 'node_autorecover_reachable{job="node-autorecover"}'
q 'node_autorecover_etcd_ok{job="node-autorecover"}'
kubectl -n system-upgrade logs -l app.kubernetes.io/name=node-autorecover --tail=20
```
Expected while it fires: `0` for the node, and its log line says
`Ready, UNREACHABLE` or `etcd FAIL`; an `etcd check <node>: ...` line names
the error.
## Fix
1. `UNREACHABLE` on a Ready node: the egress allow-list
   `infrastructure/network-policies/86-node-autorecover.yaml` (ports 50000
   and 10250 to `host`/`remote-node`). Hubble shows the drops:
   `hubble observe -n system-upgrade --verdict DROPPED`.
2. `etcd check ...: HTTP 403`: the ClusterRole's `/readyz/etcd` rule in
   `platform/node-autorecover/cronjob.yaml`.
3. `etcd check ...: ... CERTIFICATE_VERIFY_FAILED` or `hostname`: the API
   server certificate no longer lists the node's IP (a Talos `certSANs`
   change in `talos/`).
4. Timeouts on 6443: the `kube-apiserver` entity rule in the same network
   policy.
5. A dry run now to see the fix: [node-autorecover.md: Check it](../node-autorecover.md#check-it).
## Resolved when
A run reads every Ready node as reachable and every control plane's etcd as
ok; the alert clears at that push.
## Links
- [node-autorecover.md](../node-autorecover.md)
- [NodeAutorecoverStale](NodeAutorecoverStale.md)
