# Automatic node power-cycle (node-autorecover)

An RK1 whose `rk_gmac` network card freezes keeps its kernel running: no
ping, no Talos API, no kubelet, and Talos's panic reboot never fires. A
power cycle of that slot alone brings it back within 3 minutes (2026-12-06
and 2026-12-10 on `homelab-cp-2`, 2026-12-11 on `homelab-w-1`).
`node-autorecover` does that power cycle when nobody is around. This page
says how it decides, how to switch it off and how to check it.

- Code: [`platform/node-autorecover/autorecover.py`](../../platform/node-autorecover/autorecover.py),
  CronJob `system-upgrade/node-autorecover`, every 2 minutes.
- Pages: [NodeAutorecoverGaveUp](alerts/NodeAutorecoverGaveUp.md). Review:
  [NodeAutorecoverStale](alerts/NodeAutorecoverStale.md),
  [NodeAutorecoverBMCDown](alerts/NodeAutorecoverBMCDown.md),
  [NodeAutorecoverBlind](alerts/NodeAutorecoverBlind.md).
- Why it is built like this: [decisions.md](../decisions.md#a-frozen-nic-is-power-cycled-automatically).

## What a run does

1. Reads the nodes from the API, its power-cycle history (ConfigMap
   `node-autorecover-state`), tuppr's upgrades and Alertmanager's silences.
2. Probes every node from its own pod: a TCP connect to the Talos API
   (50000) and the kubelet (10250), three rounds 5 seconds apart. A node is
   unreachable when nothing answers in any round.
3. Checks its own position: a TCP connect to the router (`192.168.1.1:53`),
   a login to the BMC with a read of the slots' power, and each control
   plane's `/readyz/etcd` on its own API server.
4. Power-cycles a node only when every condition below holds: off, 10
   seconds, on, and the slot read back as on.

| Condition | Why |
| --- | --- |
| The node is NotReady for 10 minutes and unreachable | Planned reboots kept nodes NotReady for 6 minutes at most (tuppr, 2026-11-24 and 2026-12-09) |
| No other node is NotReady or unreachable | Several at once is the switch or the power (2026-10-15), not one NIC |
| The router and the BMC answer the run | A run that is itself cut off decides nothing |
| No tuppr upgrade is in a phase other than `Completed`, `Pending`, `HealthChecking` or `MaintenanceWindow` | tuppr reboots nodes in the others; in `HealthChecking` it waits for every node Ready, so it cannot move on while the frozen node is down |
| The node is not cordoned and no silence mutes `HomelabNodeDown` for it | Planned maintenance |
| The BMC reports the slot powered on | Someone switched it off on purpose |
| A control plane: the other two are Ready, reachable and their API servers read etcd | etcd keeps quorum without it |
| Fewer than 2 power-cycles of this node in the last 24 hours | The budget |
| No earlier power-cycle is still waiting for its node to come back | One at a time |

After a cycle, the node has 10 minutes to turn Ready. Each step is in the
run's log (`kubectl -n system-upgrade logs job/<job>`), one line per node.

## What notifies

- A power-cycle that works: an event on Homelab / Automation
  (`source="node-autorecover"`, result `pending`, then `ok`). No page:
  `HomelabNodeDown` holds while a fresh run handles the node.
- [NodeAutorecoverGaveUp](alerts/NodeAutorecoverGaveUp.md) pages when the
  node is down and the runs will not cycle it again: `budget` (2 in 24 h),
  `not-recovered` (not Ready 10 minutes after a cycle), `power-on-failed`.
- A node that is down but blocked by a guard (several nodes, maintenance,
  quorum, BMC or router unreachable) is not handled: `HomelabNodeDown` pages
  after 15 minutes, as before.
- Runs that stop, a BMC they cannot use, or a Ready node they cannot
  check (unreachable from the run's pod, or a control plane whose etcd
  check fails) wait on the Alerts dashboard (`NodeAutorecoverStale`,
  `NodeAutorecoverBMCDown`, [NodeAutorecoverBlind](alerts/NodeAutorecoverBlind.md));
  after 10 minutes without a run `HomelabNodeDown` no longer holds.

## Switch it off

| For | Do | Undo |
| --- | --- | --- |
| One node, while you work on it | `kubectl cordon <node>` | `kubectl uncordon <node>` |
| A node or everything, up to 12 h, no git, best-effort | `scripts/maintenance-silence.sh node/<node> 2h "<reason>"` or `... cluster ...` | `scripts/maintenance-silence.sh --expire <id>` |
| Everything, until further notice | A pull request that sets `DRY_RUN` to `"1"` in [`cronjob.yaml`](../../platform/node-autorecover/cronjob.yaml): the runs only log what they would do | The same with `"0"` |

A dry run pushes nothing, so `NodeAutorecoverStale` lists it on the Alerts
dashboard until it is back on.

Cordon the node before any manual work that can keep it off the network
for more than a few minutes: a flash, a long debug, and `task talos:apply` or
`task talos:upgrade` on it (neither cordons: `talos:upgrade` runs with
`--drain=false`). Cordon needs neither Alertmanager nor git. A silence is
best-effort: when the runs cannot read Alertmanager (it ran on the node you
work on, for example), they act as if there were none.

## Check it

Read-only: the last run's log.

```sh
kubectl -n system-upgrade get cronjob node-autorecover
kubectl -n system-upgrade logs -l app.kubernetes.io/name=node-autorecover --tail=20
```

Expected: `checks: router ok, BMC ok, tuppr idle, silenced none`, one line
per node with `Ready, reachable, power on` and ending in `: ok`, each control
plane's line also with `etcd ok`, and
`decision: nothing to do (all nodes healthy)`. A line ends in `: ok` even
with `UNREACHABLE` or `etcd FAIL` on a Ready node: those mean the run cannot
check that node ([NodeAutorecoverBlind](alerts/NodeAutorecoverBlind.md)).

A dry run now, from the CronJob:

```sh
kubectl -n system-upgrade create job --from=cronjob/node-autorecover node-autorecover-manual --dry-run=client -o yaml \
  | yq '(.spec.template.spec.containers[0].env[] | select(.name == "DRY_RUN")).value = "1"' \
  | kubectl apply -f -
kubectl -n system-upgrade wait --for=condition=complete --timeout=300s job/node-autorecover-manual
kubectl -n system-upgrade logs job/node-autorecover-manual
kubectl -n system-upgrade delete job node-autorecover-manual
```

The power-cycle history and the budget:

```sh
kubectl -n system-upgrade get configmap node-autorecover-state -o jsonpath='{.data.cycles}' | jq .
```

## After an automatic power-cycle

The node is back; what its outage left behind is not. Same as after a manual
cycle ([node-power-cycle.md](node-power-cycle.md#4-verify)): pods stuck
`ContainerCreating` with a `Multi-Attach` event clear once the node released
its iSCSI volumes; a pod whose iSCSI mount died during the outage shows
`failed to stat .../mount` or I/O errors and needs deleting, one at a time;
the democratic-csi controller may need a restart. The node's kernel log of
the freeze is gone with the reboot (the serial console is read only before a
manual cycle).

## Rotate or change

- The BMC login: `platform/secrets/node-autorecover-bmc.sops.yaml` (keys
  `username`, `password`), the same login `tpi` asks for; update it and its
  date in `ci/secret-rotation.tsv` after changing the BMC password.
- The BMC's address (`BMC_HOST`, a DHCP lease on the router) or its
  certificate (`BMC_FINGERPRINT`, changes with a BMC firmware reinstall): in
  `cronjob.yaml`, and the address also in
  `infrastructure/network-policies/86-node-autorecover.yaml`. The fingerprint:
  `openssl s_client -connect 192.168.1.194:443 </dev/null | openssl x509 -noout -fingerprint -sha256`.
- Timeouts and the budget: the constants at the top of `autorecover.py`,
  with their tests in `tests/test_node_autorecover.py`.

## Limits

- It cannot tell a frozen NIC from a hung kernel; both get the same cycle.
- It runs in the cluster: with two nodes down, or the API unreachable, it
  does nothing (by design).
- A run's pod on the node that freezes never terminates. The CronJob uses
  `concurrencyPolicy: Replace` and a 110-second deadline, so the next
  schedule drops that Job and starts a fresh run.
- A power-off the BMC refuses is not counted when the slot still reads as
  on; the next run tries again within the budget. That run, like one whose
  state write fails before the power-off, releases the `HomelabNodeDown`
  hold, so a failure that repeats pages after 15 minutes.
- If the Pushgateway was on the frozen node and has not moved yet,
  `HomelabNodeDown` may page during a cycle that works.
- The BMC login can do everything the BMC can (flash, power every slot):
  only this CronJob mounts it, and its egress is limited to the BMC, the
  router's DNS port, the nodes' Talos API and kubelet ports, the API
  servers, Alertmanager and the Pushgateway.
