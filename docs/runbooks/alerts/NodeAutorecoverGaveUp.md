# NodeAutorecoverGaveUp

`critical`, `action: human`: notifies ntfy outside quiet hours. Rule: [`platform/node-autorecover/rules.yaml`](../../../platform/node-autorecover/rules.yaml).
Shell: [Before you start](README.md#before-you-start). Needs the LAN.

## What it means

Node `node` is NotReady and `node-autorecover` will not power-cycle it
again ([node-autorecover.md](../node-autorecover.md)). The `reason` label
says why:

- `budget`: it was power-cycled twice in the last 24 hours already. The
  freezes keep coming back, or the node fails in a way a power cycle does
  not fix.
- `not-recovered`: it was power-cycled and did not turn Ready within 10
  minutes.
- `power-on-failed`: the BMC did not confirm the power-on; the slot may be
  off. Every run retries it.

While this fires, `HomelabNodeDown` holds for that node: this is the one
page. Every other node stays protected only once this node is Ready again
(one at a time).

## Confirm

```sh
kubectl get nodes
kubectl -n system-upgrade logs -l app.kubernetes.io/name=node-autorecover --tail=20
kubectl -n system-upgrade get configmap node-autorecover-state -o jsonpath='{.data.cycles}' | jq .
tpi --host turingpi.local power status
```

Expected while it fires: the node `NotReady`, its run line ending in
`gave up: <reason>`, its cycles in the history, and the slot's power.

## Fix

1. Slot `off` (`power-on-failed`): `tpi --host turingpi.local power -n <slot> on`.
   If the BMC does not answer, see [NodeAutorecoverBMCDown](NodeAutorecoverBMCDown.md).
2. Slot on: follow [HomelabNodeDown](HomelabNodeDown.md) from step 1. Read
   the serial console before any further power cycle
   (`tpi --host turingpi.local uart -n <slot> get | tail -60`): a
   `NETDEV WATCHDOG` or DNS i/o timeouts with the kernel alive is the NIC
   freeze again; an oops or a stop mid-boot is something else.
3. `budget`: the NIC freezes keep coming back. Look for what loads that
   node's network (qBittorrent moved there, a backup) before a third cycle.
4. Still dead after a manual cycle: [node-replacement.md](../node-replacement.md).

## Resolved when

The node is Ready. The next run (2 minutes) closes its cycle and pushes
`gave_up 0`; the alert clears at that push.

## Links

- [node-autorecover.md](../node-autorecover.md)
- [node-power-cycle.md](../node-power-cycle.md)
- [HomelabNodeDown](HomelabNodeDown.md)
