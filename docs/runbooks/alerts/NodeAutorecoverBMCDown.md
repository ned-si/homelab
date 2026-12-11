# NodeAutorecoverBMCDown

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/node-autorecover/rules.yaml`](../../../platform/node-autorecover/rules.yaml).
Shell: [Before you start](README.md#before-you-start). Needs the LAN.

## What it means

For an hour, every `node-autorecover` run failed to log in to the Turing Pi
2 BMC and read the slots' power. Until it can, no node is power-cycled
automatically; `HomelabNodeDown` still pages for a node that goes down.

## Confirm

```sh
kubectl -n system-upgrade logs -l app.kubernetes.io/name=node-autorecover --tail=20
dscacheutil -q host -a name turingpi.local
openssl s_client -connect 192.168.1.194:443 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256
tpi --host turingpi.local power status
```

Expected while it fires: `checks: ... BMC DOWN` and a `WARNING BMC ...`
line that says which step failed.

## Fix

1. `timed out` or `refused`: the BMC is off the network or changed address
   (a DHCP lease). If `turingpi.local` resolves to a new address, set
   `BMC_HOST` in `platform/node-autorecover/cronjob.yaml` and the `toCIDR`
   in `infrastructure/network-policies/86-node-autorecover.yaml`.
2. `certificate fingerprint differs`: a firmware reinstall made a new
   certificate. Check it is the BMC (the web UI at `https://turingpi.local`),
   then set `BMC_FINGERPRINT` to the new value.
3. `HTTP 403` or `HTTP 401` on `/api/bmc/authenticate`: the BMC password
   changed. Seal the new login into
   `platform/secrets/node-autorecover-bmc.sops.yaml` and update its date in
   `ci/secret-rotation.tsv`.

## Resolved when

A run logs `BMC ok` and pushes `node_autorecover_bmc_up 1`.

## Links

- [node-autorecover.md](../node-autorecover.md)
- [node-power-cycle.md](../node-power-cycle.md)
