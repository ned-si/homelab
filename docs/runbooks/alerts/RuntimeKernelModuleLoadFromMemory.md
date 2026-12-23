# RuntimeKernelModuleLoadFromMemory

`warning`, `category: security`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. MITRE T1547.006 (kernel modules). Rule: [`platform/kube-prometheus-stack/routes/tetragon-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/tetragon-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

A kernel module was loaded from a memory buffer (`init_module`), seen by the observe-only policy `homelab-observe-module-load-data` (`platform/tetragon/observe/`, hook `security_kernel_load_data` with `LOADING_MODULE`). A load from a file (`finit_module`, as `insmod` does) is [RuntimeKernelModuleLoad](RuntimeKernelModuleLoad.md) instead. Loads on a node in its first 15 minutes after boot are left out (`tetragon:node_booted_recently`).

The hook is in its observe period (#2024): nothing is blocked, and nothing is allowlisted yet. Every event also fails the zero-hit gate of a later block ([tetragon-enforcement.md](../tetragon-enforcement.md#the-gate-before-a-flip)).

## Confirm

The alert names the hook, the binary and the namespace/workload (none: a host process). The event, with the parent process and arguments:

```sh
kubectl -n tetragon logs -l app.kubernetes.io/name=tetragon -c export-stdout --since=30m --prefix \
  | grep '"policy_name":"homelab-observe-module-load-data"' | tail -5
```

Read `process.binary`, `process.arguments`, `parent.binary` and `process.pod` (absent for a host process). The return value (`return.int_arg`) is 0 when the kernel allowed the load.

## Fix

- Known-good (a host component or a documented workload that loads modules this way): add one `unless` line for it to the alert in the rule file, with a promtool case in `tests/prometheus/tetragon_test.yaml` (PR), and record it in #2024 as an exception for the later block.
- A pod with no reason to load a module: handle it as [RuntimeKernelModuleLoad](RuntimeKernelModuleLoad.md#fix) does, the node as compromised.
