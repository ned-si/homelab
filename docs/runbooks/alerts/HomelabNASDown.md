# HomelabNASDown

`critical`, pages. Rule: [`platform/kube-prometheus-stack/routes/nas-watch.yaml`](../../../platform/kube-prometheus-stack/routes/nas-watch.yaml),
evaluated by the `nas-watch` Prometheus, which has no volume on the NAS
([observability.md](../../observability.md#nas-watch)).
Shell: [Before you start](README.md#before-you-start). Needs the LAN.

## What it means

The cluster has not reached the NAS (`192.168.1.228`) on `instance` for 10
minutes: port 443 (TrueNAS API, which democratic-csi needs), 2049 (NFS,
media and local backups) or 3260 (iSCSI, every PVC). Every app with a volume
is down or about to be, and so are Keycloak and the main Prometheus.

## Confirm

From the Mac, on the LAN:

```sh
ping -c3 192.168.1.228
for p in 443 2049 3260; do printf 'NAS :%-5s ' "$p"; nc -z -G 3 -w 3 192.168.1.228 "$p" && echo open || echo CLOSED; done
```

Expected while it fires: no ping reply, or a port `CLOSED`.

## Fix

1. No ping, and the NAS is dark (no fan, no power LED): it does not power on
   by itself after a power loss. Press its power button. Wait about 5
   minutes and rerun the checks.
2. No ping, and the NAS is on: check its network cable is in the `B8:28`
   port of the Digitus card and the basement switch has link and power. A
   switch power-cycle is safe. If the link is fine, the NAS is hung (it can
   freeze at a power dip with its fans and LEDs on, postmortem
   [2026-11-15](../../postmortems/2026-11-15-nas-hung.md)): hold its power
   button until it turns off, press it again, and rerun the checks after
   about 5 minutes.
3. Ping answers but a port is `CLOSED`: in the web UI
   (`https://192.168.1.228`, TrueNAS SCALE) start the NFS or iSCSI service
   under **System → Services**, and check pool `homelab` is ONLINE under
   **Storage**.
4. Once the ports are open, the cluster recovers on its own within about 10
   minutes. Then clean up what does not retry:
   - delete pods still stuck in `ContainerCreating`, `Unknown` or
     `CrashLoopBackOff`
     ([cold-start.md: The NAS does not start by itself](../cold-start.md#the-nas-does-not-start-by-itself-after-a-power-loss));
   - re-run each CronJob whose last run failed while the NAS was down
     (`kubectl -n <ns> create job --from=cronjob/<cronjob> <cronjob>-manual`;
     backups only when the last success is over 24 hours old), then delete
     its failed Jobs to clear `KubeJobFailed`;
   - delete a failed Argo CD hook Job (`kubectl -n <ns> delete job <job>`);
     Argo CD recreates it on the next sync.

## Resolved when

All three ports answer, the `nas-watch` Prometheus shows `1` for each, and
`kubectl get pods -A | grep -Ev 'Running|Completed'` is empty within 15
minutes:

```sh
kubectl --request-timeout=10s get --raw \
  '/api/v1/namespaces/monitoring/pods/prometheus-nas-watch-0:9090/proxy/api/v1/query?query=probe_success' \
  | jq -r '.data.result[] | "\(.metric.instance) \(.value[1])"'
```

Expected: `192.168.1.228:443 1`, `192.168.1.228:2049 1`, `192.168.1.228:3260 1`.

## Find out why

Once the NAS answers, read its previous boot's journal over SSH as `root`.
The only key `root` accepts is democratic-csi's, in Secret
`democratic-csi/iscsi-democratic-csi-driver-config` (`driver-config-file.yaml`,
`sshConnection.privateKey`). The NAS host key comes from its API, over TLS
checked against the NAS CA, so the Mac's `known_hosts` is not needed. From
the repository root:

```sh
umask 077
kubectl -n democratic-csi get secret iscsi-democratic-csi-driver-config \
  -o jsonpath='{.data.driver-config-file\.yaml}' | base64 -d > /tmp/nas-dc.yaml
yq -r '.sshConnection.privateKey' /tmp/nas-dc.yaml > /tmp/nas.key
printf 'Authorization: Bearer %s\n' "$(yq -r '.httpConnection.apiKey' /tmp/nas-dc.yaml)" > /tmp/nas.hdr
curl -sS -m 20 --cacert platform/truenas-exporter/nas-ca.crt -H @/tmp/nas.hdr \
  https://192.168.1.228/api/v2.0/ssh \
  | jq -r '.host_ed25519_key_pub | @base64d' | sed 's/^/192.168.1.228 /' > /tmp/nas.known_hosts
rm -f /tmp/nas-dc.yaml /tmp/nas.hdr
nas() { ssh -i /tmp/nas.key -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=5 \
  -o UserKnownHostsFile=/tmp/nas.known_hosts root@192.168.1.228 "$@"; }
nas journalctl --list-boots --no-pager | tail -2
nas journalctl -b -1 -n 3 --no-pager -o short-iso --utc
nas "journalctl -b 0 -k --no-pager -o short-iso --utc | grep 'Machine Check:'"
nas "journalctl -b -1 --no-pager | grep -E 'systemd-shutdown|reboot: (Restarting|Power down)'"
rm -f /tmp/nas.key /tmp/nas.known_hosts
```

Expected: two boots, the last lines of the previous one, then:

| What the last two commands show | Meaning |
| --- | --- |
| `Bank 27: faa000000000080b` and `Bank 5: bea0000000000108`, no shutdown line | The CPU reset the NAS after a machine check (#2544). The journal stops on ordinary lines. A reset that lasts less than 10 minutes fires only [NASRebooted](NASRebooted.md). |
| A `systemd-shutdown` or `reboot:` line | A clean reboot or shutdown: check the TrueNAS audit log for who asked. |
| Neither | Power loss or a hang ended by the power button. |

NAS times in `--list-boots` are in its time zone, `America/Los_Angeles`.

## Links

- [cold-start.md: NAS first, alone](../cold-start.md#step-2-nas-first-alone)
- [sre.md: Toil register](../../sre.md#toil-register) (the power button)
