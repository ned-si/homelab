# RuntimeBlocked

`critical`, `category: security`, pages (not in quiet hours). MITRE T1611 (`homelab-block-userns`) or T1547.006 (`homelab-block-module-load`). Rule: [`platform/kube-prometheus-stack/routes/tetragon-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/tetragon-alerts.yaml); the policies and their exceptions live in `platform/tetragon/enforce/`.

Shell: [Before you start](README.md#before-you-start).

## What it means

A process in a pod did what an enforcing Tetragon policy stops: it created a user namespace without `CAP_SYS_ADMIN` (`homelab-block-userns`, the process is killed) or loaded a kernel module from a file (`homelab-block-module-load`, the load fails with `EPERM`). In `monitor` mode (before a policy's flip, or after a rollback) nothing was stopped and the event is a would-be block.

Either way, code in that pod tried to take the node. The block stops that attempt, not the intruder, who still runs in the pod. The other possibility is a wrong block: a legitimate workload doing this for the first time. The alert names the workload.

This alert inhibits `RuntimeEscapeToHost` and `RuntimeKernelModuleLoad` for the same hook, namespace, workload, binary and node, so one event pages once.

## Confirm

Blocked or only seen: the action counters, per policy and node (Grafana Explore). `signal` or `override` is a block; `monitor_signal` or `monitor_override` a would-be block:

```promql
sum by (policy, node, action) (increase(tetragon_tracingpolicy_selector_actions_total{policy=~"homelab-block-.+", action!="post"}[1h]))
```

The mode on each node (`MODE` column, `enforce` or `monitor`):

```sh
for p in $(kubectl -n tetragon get pods -l app.kubernetes.io/name=tetragon -o name); do
  kubectl -n tetragon exec "$p" -c tetragon -- tetra tracingpolicy list | grep homelab-block
done
```

The event, with the parent process and arguments, in Tetragon's export:

```sh
kubectl -n tetragon logs -l app.kubernetes.io/name=tetragon -c export-stdout --since=30m --prefix \
  | grep '"policy_name":"homelab-block-' | tail -5
```

Read `process.binary`, `process.arguments`, `parent.binary` and `process.pod`.

## Fix

- Not explained: treat the pod and its node as compromised. Cordon the node (`kubectl cordon <node>`), keep the pod for evidence (copy the export lines above before you scale its workload to 0), find how the code got in (the image, an exposed port, a dependency), rotate the secrets mounted in that namespace, and rebuild the node from its Talos config (`talosctl reset` then re-join) before uncordoning.
- A wrong block (a known workload with a documented need): the workload gets an exception, one PR that changes `platform/tetragon/enforce/exceptions.yaml`, the policy's `podSelector` and the tests together. Never a manual change in the cluster.
- A wrong block that breaks a workload now: put the enforcing policies back in `monitor` mode at once ([design, Rollback](../../../.kiro/specs/tetragon-enforcement/design.md#rollback)), then add the exception.
