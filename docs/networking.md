# Networking

One flat LAN, one public entrypoint (the shared Gateway on `192.168.1.254`),
two other forwarded ports, and a third for Jamulus while remote players are
wanted. The address table is in the README's
[Networking](../README.md#networking) section.

## LAN and router

- LAN `192.168.1.0/24`, the only subnet: LoadBalancer IPs are LAN addresses,
  not a separate range, so the router needs no route to reach them. The ISP
  router (Sunrise Connect Box 3 Fiber,
  `192.168.1.1`) is the gateway, the DHCP server (pool `.50`-`.199`) and the DNS
  forwarder. The TP-Link Decos are access points only.
- The router cannot reserve addresses outside its pool and has no static
  routes. Every infrastructure address is therefore set on the device itself:
  the four nodes in their Talos machine configs
  ([`talos/talconfig.yaml`](../talos/talconfig.yaml), `nodes[].networkInterfaces`),
  the NAS on its `enp7s0f0` port. Everything static lives outside the DHCP pool.
- ESPHome boards set their address in their firmware (`wifi.manual_ip`,
  gateway `0.0.0.0`, no DNS server), in the device range `.21`-`.49`: the
  solar bridge `192.168.1.21`, the car key board `192.168.1.23`. Only
  Home Assistant's policy reaches them, on TCP 6053
  ([home-automation.md](home-automation.md#reaching-the-boards-from-the-cluster)).
- The router's DNS forwarder answers NXDOMAIN for bare names such as
  `kubernetes`.
- NAT loopback works: public names resolve to the WAN IP and answer from inside
  the house.
- Port forwards:

  | Port | Target | What |
  | --- | --- | --- |
  | 80, 443 TCP | `192.168.1.254` | every public hostname (the shared Gateway) |
  | 22000 TCP and UDP | `192.168.1.201` | Syncthing sync protocol |
  | 50000 TCP | `192.168.1.200` | qBittorrent seeding |
  | 41124 UDP | `192.168.1.202` | Jamulus, only while remote players are wanted |

- The WAN address is dynamic. Its only copy in git is `--default-targets` in
  `infrastructure/external-dns/values.yaml`. Re-check it after a router reboot:

  ```sh
  curl -s -4 -m 10 https://ifconfig.me; echo
  grep default-targets infrastructure/external-dns/values.yaml
  ```

  Expected: the same address twice. If they differ, follow
  [wan-ip-change.md](runbooks/wan-ip-change.md).
- The Turing Pi 2 BMC takes a DHCP address (currently `192.168.1.194`, the
  address the `lan-icmp` Probe pings in
  `platform/blackbox-exporter/probes/lan.yaml`); reach it as `turingpi.local`. Its
  slots Node 1 to Node 4 hold `homelab-cp-1`, `homelab-cp-2`, `homelab-cp-3`
  and `homelab-w-1`, in that order
  ([node-power-cycle.md](runbooks/node-power-cycle.md)).

## Flow control

Ethernet flow control (802.3x pause frames) is off on each node's uplink
`end0` (driver `rk_gmac-dwmac`, PHY RTL8211F, 1 Gbit/s to the Turing Pi 2
switch):

- The `nic-flow-control` DaemonSet in `kube-system`
  (`infrastructure/nic-flow-control/`) runs on every node labelled
  `homelab.lilalala.com/nic-flow-control=disabled`. It does what
  `ethtool -A end0 autoneg off rx off tx off` does, which also stops
  advertising pause to the switch, and checks again every 60 s. A NIC reset
  brings the advertisement back; the pod clears it once per reset. The pod
  is Ready only while flow control is off.
- Talos sets the label (`talos/patches/nic-flow-control-label.yaml`), so a
  node gets it when `task talos:apply -- <node>` reaches it, without a reboot.
- Turning it off renegotiates the link: the node is off the network for
  about 4 s. After a boot, pause is negotiated as before until the pod runs.
- The switch and the NAS keep their own settings. The Turing Pi 2 BMC has no
  setting for its switch.

Check a node:

```sh
talosctl -n <node-ip> dmesg | grep 'end0: Link is Up' | tail -1
kubectl -n kube-system get pods -l app.kubernetes.io/name=nic-flow-control -o wide
```

Expected: `rk_gmac-dwmac fe1c0000.ethernet end0: Link is Up - 1Gbps/Full - flow
control off`, and one pod `1/1 Running` per node. The pod's log has one JSON
line per change; `"off": true` is the state wanted, and `"partner"` says
whether the switch port advertises pause.

To turn it back on for a node: remove the patch from `talos/talconfig.yaml`,
`task talos:apply -- <node>` (Talos removes the label, the pod goes), then
`talosctl -n <node-ip> reboot`. The kernel keeps the setting until the driver
starts again.

## RX-stall watchdog

The RK1's GMAC (stmmac) can stop receiving for good while it still
transmits: when an RX buffer refill fails in the 4 GB DMA zone, the ring runs
dry and no RX interrupt comes again. No TX watchdog fires, so the driver never
resets itself (the freezes of 2026-12-06, 12-10 and 12-11, #2247).

The same `nic-flow-control` pod watches `end0` every 5 s:

- Trigger: `rx_packets` flat for 30 s while `tx_packets` rises and the
  carrier is up.
- Action: one JSON log line `"event": "rx-stall"` with every `ethtool -S`
  counter and the DMA zone of `/proc/zoneinfo`, then the link down and up.
  `stmmac_open` refills the ring with an allocation that can wait. It also
  turns pause back on, so the pod turns it off again before the link has
  negotiated: the link drops once (2 carrier changes), the node is off the
  network for about 4 s, and Talos re-adds its routes. A line
  `"event": "bounced"` follows, with `"ok"`.
- Limit: one bounce per 10 min per pod. A stall within that window is logged
  once (`"bounce": false`); a node that stays cut off is power-cycled by
  node-autorecover ([runbook](runbooks/node-autorecover.md)).

Bounce one node by hand (same limit), then read the pod's log:

```sh
pod=$(kubectl -n kube-system get pods -l app.kubernetes.io/name=nic-flow-control \
  --field-selector spec.nodeName=<node> -o name)
kubectl -n kube-system exec "$pod" -- kill -USR1 1
kubectl -n kube-system logs "$pod" --since=2m
```

node-exporter reads the counters that tell the mechanism apart: ethtool on
`end0` (`node_ethtool_received_pkt_n`, `node_ethtool_mmc_received_framecount_gb`,
`node_ethtool_mmc_received_fifo_overflow`, `node_ethtool_received_process_stopped_irq`,
`node_ethtool_fatal_bus_error_irq`) and zoneinfo (`node_zoneinfo_*{zone="DMA"}`).
A stall is MAC frames rising with `received_pkt_n` flat. `NodeNicRxFifoOverflow`
and `NodeDmaZoneLow` are INFO alerts on the Alerts dashboard.

## Kubernetes API VIP

Talos holds `192.168.1.11:6443` itself: `vip.ip` on each control plane's
interface in [`talos/talconfig.yaml`](../talos/talconfig.yaml). One control
plane, elected through etcd, carries the address and answers ARP for it; when
it goes down, another takes it within seconds. Without etcd quorum there is no
VIP. `talosctl` talks to the node IPs, not the VIP
([talos.md](talos.md#nodes)).

```sh
export TALOSCONFIG=talos/clusterconfig/talosconfig   # after task talos:genconfig
talosctl -n 192.168.1.247,192.168.1.238,192.168.1.239 get addresses | grep 192.168.1.11
```

Expected: one line, on the control plane that holds the VIP.

## LoadBalancer IPs

Cilium LB-IPAM hands out LoadBalancer addresses from two pools without
selectors (`infrastructure/cilium/ip-pools.yaml`):

| Pool | Range | Who |
| --- | --- | --- |
| `pool-1` | `192.168.1.254/32` | the shared Gateway |
| `pool-2` | `192.168.1.200`-`.227` | every other LoadBalancer Service |

Addresses the router forwards to are pinned with the `lbipam.cilium.io/ips`
annotation: `.254` on the Gateway (through `spec.infrastructure.annotations`),
`.200` on `theater/qbittorrent-seed`, `.201` on `syncthing/syncthing-protocol`,
`.202` on `jamulus/jamulus`. `.203` on `theater/plex-lan` is pinned too
because Plex advertises it to LAN clients
([theater](theater.md#plex-on-the-lan)); the router does not forward to it.

Cilium L2 announcements answer ARP for these addresses
(`infrastructure/cilium/l2-announcement-policy.yaml`, LoadBalancer IPs only),
one lease per Service. The address is on no node interface; the lease holder
answers for it.

With `externalTrafficPolicy: Cluster` and kube-proxy replacement, any node that
answers forwards correctly, so for most Services a holder change is not a
fault. When the holder is not the pod's node, Cilium SNATs the client to the
holder's `10.244.x` address before it sends the connection over the tunnel.
qBittorrent needs the real peer address (libtorrent counts only public
sources as incoming, otherwise it reports `firewalled`), so its pod and the
`.200` announcement are pinned to `homelab-w-1`: the `default` policy skips
Services labelled `homelab.lilalala.com/l2-node`, and the `qbittorrent-seed`
policy announces them from that node only. Every other Service is announced
from any node. L2 announcements do not work with
`externalTrafficPolicy: Local`; no Service here sets it.

```sh
kubectl -n kube-system get lease cilium-l2announce-theater.qbittorrent-seed \
  -o jsonpath='{.spec.holderIdentity}{"\n"}'
kubectl -n theater get pod -l app.kubernetes.io/name=qbittorrent -o wide
```

Expected: `homelab-w-1` for both.

```sh
kubectl get svc -A --field-selector spec.type=LoadBalancer
```

Expected: `gateway/cilium-gateway-shared` on `192.168.1.254`,
`theater/qbittorrent-seed` on `192.168.1.200`, `syncthing/syncthing-protocol` on
`192.168.1.201`, `jamulus/jamulus` on `192.168.1.202` (`41124/UDP`, no node
port), `theater/plex-lan` on `192.168.1.203` (`32400/TCP`).

## Gateway

Cilium implements the Gateway API (GatewayClass `cilium`, experimental-channel
CRDs at the version in `infrastructure/gateway-api/kustomization.yaml`, from
the `gateway-api` Application). One shared
Gateway serves every public hostname (`infrastructure/gateway/`):

```
router 80/443 -> 192.168.1.254 = Service gateway/cilium-gateway-shared
  Gateway gateway/shared
    :80  listener http  -> HTTPRoute gateway/https-redirect -> 301 to https
    :443 listener https -> one HTTPRoute per hostname, in the app's namespace
    TLS: one wildcard certificate, *.lilalala.com (Secret wildcard-lilalala-tls)
    :80/:443 listeners http-apex/https-apex -> lilalala.com (the portal)
```

| Hostname | HTTPRoute | Backend |
| --- | --- | --- |
| `argo` | `argo/argocd` | `argocd-server:80` (Argo CD runs `server.insecure: true`) |
| `auth` | `keycloak/keycloak` | Keycloak |
| `grafana` | `monitoring/grafana` | Grafana |
| `media` | `immich/immich` | Immich |
| `theater` | `theater/theater` | `/` Plex, `/arr/<app>` Sonarr, Radarr, Lidarr, Prowlarr |
| `cinema` | `theater/jellyfin` | Jellyfin |
| `archive` | `paperless/paperless` | Paperless-ngx |
| `cook` | `mealie/mealie` | Mealie |
| `syncthing` | `syncthing/syncthing` | `syncthing-sso` (oauth2-proxy, Keycloak group `admins`) → Syncthing UI |
| `hubble` | `hubble/hubble` | `hubble-sso` (oauth2-proxy, Keycloak group `admins`) → Hubble UI |
| `signoz` | `signoz/signoz` | `signoz-sso` (oauth2-proxy, Keycloak group `admins`) → SigNoz |

Household services get everyday-word hostnames (`media`, `theater`, `cook`,
`archive`); platform and operator tools keep their technical names (`argo`,
`grafana`, `headlamp`, `hubble`, `signoz`, `auth`).

- Every route sets `parentRefs` with `sectionName: https`. Without it the route
  also answers on plain HTTP and skips the redirect.
- Every route sets `timeouts.request: 0s`, which removes Envoy's default 15 s
  route timeout (streams, uploads). Envoy streams request bodies, so uploads have
  no size limit.
- The redirect's `Location` carries `:443` (`https://<host>:443/`), because
  Cilium sets the port explicitly. Browsers treat it as the same URL.
- Every rule of every route on the `https` listener sets security headers (see
  below); CI rule `route-security-headers` requires at least HSTS and
  `X-Content-Type-Options`.

### nedsi.io

The public sites have their own listeners on the same Gateway, one pair
(`http-nedsi*` on 80, `https-nedsi*` on 443) per name:

| Name | HTTPS backend | Certificate (Secret) | Redirects |
| --- | --- | --- | --- |
| `nedsi.io` | `website/website`, nginx, the landing page | `nedsi-io-tls` | - |
| `www.nedsi.io` | `website/website` | `nedsi-io-tls` | `301` to `https://nedsi.io/<path>` |
| `blog.nedsi.io` | `website/website`, nginx, the Hugo blog | `nedsi-io-tls` | `/homelab`, `/homelab/<path>`: `301` to `https://homelab.nedsi.io/<path>` |
| `homelab.nedsi.io` | `homelab-dashboard/homelab-dashboard`, the web role ([homelab-dashboard.md](homelab-dashboard.md)) | `homelab-nedsi-io-tls` | - |
| `techradar.nedsi.io` | `website/website`, nginx, the tech radar ([techradar.md](techradar.md)) | `techradar-nedsi-io-tls` | - |
| `charts.nedsi.io` | `website/website`, nginx, the drum charts ([drum-charts.md](drum-charts.md)), through its own route `website-charts` ([website.md](website.md#security-headers)) | `charts-nedsi-io-tls` | - |

Plain HTTP on all six goes to the `website-http` route, nginx port 8081,
which answers `301` to `https://<name>/<path>` (`www` folds into the apex).
The redirects live in `apps/website/nginx.conf`, not on the Gateway, because
Cilium writes `:443` into a `RequestRedirect`'s `Location`.

### lilalala.com apex

The apex has its own listeners, `http-apex` on 80 and `https-apex` on 443,
since the wildcard listeners do not match it. `https-apex` terminates with
the certificate `lilalala-apex` (Secret `lilalala-apex-tls`) and serves the
household portal: HTTPRoute `portal/portal` → `portal-sso` (oauth2-proxy,
Keycloak groups `admins`, `household`, `relatives`, `friends`) → `portal`
([portal.md](portal.md)).
`http-apex` is a second parent of `gateway/https-redirect`, so
`http://lilalala.com/` answers `301` to `https://lilalala.com:443/`.

### Security headers

Each rule carries a `ResponseHeaderModifier` filter with `set`, which
replaces the header the app sends. A header the app already sets with an equal
or stricter value is left out, so the app's value stays.

| Header | Value |
| --- | --- |
| `Strict-Transport-Security` | `max-age=31536000; includeSubDomains` |
| `X-Content-Type-Options` | `nosniff` |
| `Permissions-Policy` | `camera=(), microphone=(), payment=(), usb=()` |
| `Referrer-Policy` | `strict-origin-when-cross-origin` |
| `X-Frame-Options` | `SAMEORIGIN` |
| `Content-Security-Policy` | `frame-ancestors 'self'; base-uri 'self'; object-src 'none'` |

The CSP only restricts framing, `<base>` and plugins, so it cannot break an
app's scripts or styles. Per host, what the app keeps:

| Host | Left to the app |
| --- | --- |
| `argo`, `read` | CSP, `X-Frame-Options` |
| `audiobooks` | CSP, Referrer-Policy |
| `archive` | Referrer-Policy (`same-origin`), `X-Frame-Options` |
| `auth` | CSP, `X-Frame-Options`, Referrer-Policy: Keycloak sets them per page, and its `login-status-iframe` must stay frameable |
| `grafana` | `X-Frame-Options` (`deny`); the CSP has `frame-ancestors 'none'` |
| `home` | Referrer-Policy, `X-Frame-Options`, Permissions-Policy (Assist uses the microphone) |
| `syncthing` | `X-Frame-Options` |
| `theater` `/arr/qbittorrent` | CSP, Referrer-Policy |

`ebooks` answers a 302 to `read` until 2027-03-31; the Gateway sets HSTS,
`nosniff`, `X-Frame-Options` and the CSP on that redirect.

```sh
STRICT_HEADERS=1 scripts/tls-check.sh
```

Expected: `tls-check passed`. The weekly `dast` workflow runs the same check.

There is no ingress controller and no `Ingress` object in the cluster.

```sh
kubectl -n gateway get gateway shared
kubectl get httproute -A
```

Expected: `PROGRAMMED True` with address `192.168.1.254`, then 11 routes (the
ten above plus `gateway/https-redirect`). A route that exists but serves 404 has
almost always failed to attach: read `Accepted` and `ResolvedRefs` in
`kubectl -n <ns> get httproute <name> -o yaml`.

## DNS

external-dns (chart version in `clusters/homelab/infrastructure/external-dns.yaml`),
provider Cloudflare, policy `upsert-only`
(it creates and updates records, never deletes them), TXT registry with the
default owner. Every record is an A record to the single `--default-targets`
address, DNS only (not proxied). Two sources:

| Source | Publishes |
| --- | --- |
| `gateway-httproute` | the `hostnames` of every HTTPRoute on the shared Gateway |
| `service` | the `external-dns.kubernetes.io/hostname` annotation of a `LoadBalancer` Service (`--service-type-filter=LoadBalancer`): only `jam.lilalala.com` on `jamulus/jamulus` |

A LoadBalancer Service without the annotation publishes nothing (no
`--fqdn-template`). The wildcard redirect route opts out with
`external-dns.kubernetes.io/controller: none`; CI requires that
annotation on any wildcard route. external-dns v0.22 and later ignore the
old `external-dns.alpha.kubernetes.io/` prefix, so CI (repo-policy
`external-dns-annotation-prefix`) rejects it everywhere but the docs.

```sh
dig +short jam.lilalala.com @1.1.1.1; dig +short TXT a-jam.lilalala.com @1.1.1.1
```

Expected: the `--default-targets` address, then a TXT value containing
`external-dns/resource=service/jamulus/jamulus`.

The `nedsi.io` apex is the exception: a CNAME to `www.nedsi.io` (DNS only,
flattened by Cloudflare), set once by hand in the Cloudflare dashboard.
external-dns names its ownership TXT record `a-` plus the first label, which
for the apex is `a-nedsi.io`, outside the zone, so it cannot own an apex record
([external-dns#6125](https://github.com/kubernetes-sigs/external-dns/issues/6125)).
It leaves the unowned CNAME alone, and the CNAME follows `www.nedsi.io`, which
it owns, so a WAN change needs no extra step.

```sh
dig +short nedsi.io @1.1.1.1; dig +short www.nedsi.io @1.1.1.1
```

Expected: the same address twice, the one in `--default-targets`.

The `lilalala.com` apex is handled the same way, for the same reason: a CNAME
to `auth.lilalala.com`, DNS only, set by hand next to the ProtonMail MX, SPF,
verification TXT and CAA records, which stay as they are. The portal cannot
work without Keycloak, so `auth` exists as long as the apex is in use.

```sh
dig +short lilalala.com @1.1.1.1; dig +short auth.lilalala.com @1.1.1.1
dig +short MX lilalala.com @1.1.1.1
```

Expected: the same address twice, then `mail.protonmail.ch` and
`mailsec.protonmail.ch`.

There is no `*.lilalala.com` record: a name resolves only when an HTTPRoute
or an annotated Service publishes it, or when it is set by hand like the
apex.

```sh
dig +short zz-nothere-8812.lilalala.com @1.1.1.1
```

Expected: nothing.

### Deleting a record by hand

`upsert-only` leaves the records of removed hostnames in Cloudflare. Delete
a record together with its ownership TXT (`a-<name>`, and `<name>` for the
records of older external-dns versions), after the object that published it
is gone or opted out; otherwise external-dns recreates it within a minute.
The external-dns token (Zone Read, DNS Edit on `lilalala.com`) is enough.
Needs `sops`, `jq` and `curl`; the token stays in a shell variable, out of
argv and output. From the repository root:

```sh
TOKEN=$(sops -d --extract '["stringData"]["api-token"]' infrastructure/secrets/cloudflare-external-dns.sops.yaml)
cf() { curl -sS -m 15 -H @<(printf 'Authorization: Bearer %s\n' "$TOKEN") "$@"; }
API=https://api.cloudflare.com/client/v4
ZONE=$(cf "$API/zones?name=lilalala.com" | jq -r '.result[0].id')
NAME='<name>.lilalala.com'
cf "$API/zones/$ZONE/dns_records?per_page=500" \
  | jq -r --arg n "$NAME" '.result[] | select(.name == $n or .name == "a-" + $n)
      | [.id, .type, .name, .content] | @tsv'
```

Expected: the A record and its TXT records, one per line, id first. Delete
each id:

```sh
cf -X DELETE "$API/zones/$ZONE/dns_records/<id>" | jq .success
```

Expected: `true` per id. Run the listing again two minutes later: it prints
nothing (external-dns did not recreate the record). Then `unset TOKEN`.
`dig +short <name>.lilalala.com @1.1.1.1` prints nothing once the record's
300 s TTL has passed.

## Certificates

cert-manager (chart version in `clusters/homelab/infrastructure/cert-manager.yaml`),
ClusterIssuer `letsencrypt`, DNS-01 through Cloudflare
(token in Secret `cert-manager/cloudflare-api-token-secret`). The Gateway uses
`gateway/wildcard-lilalala` for `*.lilalala.com`
(`infrastructure/gateway/certificate.yaml`), and `gateway/lilalala-apex` for
the apex, which the wildcard does not cover
(`certificate-lilalala-apex.yaml`). DNS-01 needs no inbound port 80.

```sh
kubectl -n gateway get certificate wildcard-lilalala lilalala-apex
```

Expected: `READY True`.

## Network policy

`infrastructure/network-policies/` holds a `CiliumNetworkPolicy` set per app
namespace (`backup-verify`, `books`, `evcc`, `home`, `immich`, `keycloak`, `mealie`,
`monitoring`, `paperless`, `portal`, `syncthing`, `theater`), synced by the Application
`network-policies` (infrastructure layer, wave 30, prune on, self-heal off).
Every allow-list ships with
`enableDefaultDeny: {ingress: false, egress: false}`; enforcement is opt-in per
namespace and direction in `90-enforcement.yaml`.

| Namespace | Ingress | Egress |
| --- | --- | --- |
| `paperless`, `immich`, `mealie`, `books`, `backup-verify`, `keycloak`, `portal`, `syncthing`, `theater`, `monitoring`, `home`, `seerr`, `evcc` | enforced | enforced |

In `syncthing`, `apps/syncthing/network-policy.yaml` (`syncthing-gui`,
`syncthing-sso`) also enforces ingress on the StatefulSet and the SSO proxy,
with the app; the switch covers the other pods (backup and smoke Jobs).
`portal` follows the same model: `apps/portal/network-policy.yaml` (`portal`,
`portal-sso`, wave -1) admits only the gate and the smoke Job to the page,
which trusts the forwarded identity headers; beyond the switch's DNS, the
portal pod reaches only Prometheus (`portal-egress` in `57-portal.yaml`).

In `evcc` (`59-evcc.yaml`), evcc admits only `evcc-sso` and reaches only
DNS, Mosquitto in `home` on 1883 and the wall charger (`192.168.1.156/32`,
TCP 80, a DHCP lease), and TCP 443 to public addresses, private ranges
excepted as in `home-assistant`, for the solar forecast (Open-Meteo; its
update check uses it too). `evcc-sso` reaches evcc and Keycloak by its public name
(`world` 443); the backup Jobs reach DNS and S3 (`world` 443).

The break-glass (delete the
switch, then hold every merge and revert) and the flip procedure are in
[runbooks/netpol-enforcement.md](runbooks/netpol-enforcement.md).

With only such policies selecting a pod, Cilium enables policy for it and adds
a wildcard-allow rule last, so `cilium-dbg endpoint list` shows `Enabled` and
traffic is unchanged. A flow that no allow-list rule covers is allowed by that
wildcard rule (Hubble match type `all`): it would be dropped once the namespace
is switched to default-deny.

```sh
kubectl get cnp -A | grep -v -E 'headlamp|hubble' | wc -l
```

Expected: the policy count plus the header line (108 today).

NFS and iSCSI are mounted by the kubelet and `iscsid` in the host network
namespace, so a pod policy never sees that traffic. The NAS export allow-list is
what limits it ([runbooks/nfs-hardening.md](runbooks/nfs-hardening.md)).

Pods do not reach the NAS at all: `95-nas-egress.yaml`, the one
`CiliumClusterwideNetworkPolicy`, denies pod egress to `192.168.1.228` for
every namespace except `democratic-csi` (the CSI controller, the TrueNAS
exporter) and the blackbox exporter's probes. Pod traffic leaves with the
node's address, so the export allow-list alone cannot tell a pod from the
kubelet (pentest 2026-11-10, P1). It is a deny with default-deny off and does
not depend on the switches above.

`96-nas-nfs.yaml` (`deny-pod-nfs-to-nas`) closes NFS on `192.168.1.228:2049`,
TCP and UDP, to every pod but the blackbox exporter, `democratic-csi`
included (NFS2ROOT, #1774). It is a deny with default-deny off, like
`95-nas-egress.yaml`. Repo-policy rule `nas-nfs-deny` fails CI if the
rendered policy is removed or changed.

## Metrics

The Cilium agents export datapath metrics (`cilium_*`, port 9962) and Hubble
flow metrics (`hubble_*`, port 9965); Envoy, which serves the Gateway,
exports `envoy_*` on 9964 and the operator `cilium_operator_*` on 9963.
Prometheus scrapes them through the PodMonitors in
`platform/kube-prometheus-stack/routes/cilium-monitors.yaml`.

| Hubble metric | Labels |
| --- | --- |
| `hubble_flows_processed_total` | type, subtype, verdict, source, destination |
| `hubble_drop_total` | reason, protocol, source, destination |
| `hubble_tcp_flags_total` | flag, family, source, destination |
| `hubble_icmp_total` | type, family, source, destination |
| `hubble_http_requests_total`, `hubble_http_request_duration_seconds` | method, protocol, status, reporter, source, destination |
| `hubble_policy_verdicts_total` | direction, match, action, source, destination (workload), source_namespace, destination_namespace |

`source` and `destination` are the namespace (the workload for
`hubble_policy_verdicts_total`), or the reserved identity
(`world`, `host`, `remote-node`, ...) for endpoints outside a namespace. HTTP
metrics cover traffic through Envoy, which today is the Gateway. Hubble DNS
metrics are off: they need Cilium's DNS proxy, which only runs with an FQDN
policy; CoreDNS's metrics cover DNS.

```sh
kubectl get --raw '/api/v1/namespaces/monitoring/services/kube-prometheus-stack-prometheus:9090/proxy/api/v1/query?query=count%20by%20(job)%20(up%7Bjob%3D~%22.*cilium.*%22%7D%3D%3D1)' |
  jq -r '.data.result[] | "\(.metric.job) \(.value[1])"'
```

Expected: `monitoring/cilium-agent 8` (two endpoints on four nodes),
`monitoring/cilium-envoy 4`, `monitoring/cilium-operator` with one per
operator replica.

### Would-be drops

A policy verdict with `match="all"` in a namespace with allow-lists is a
connection no allow-list rule covers: allowed today by Cilium's wildcard rule,
dropped once that namespace and direction are switched to default-deny
(`infrastructure/network-policies/90-enforcement.yaml`). Recording rules in
`platform/kube-prometheus-stack/routes/netpol.yaml`, no alert:

| Series | Meaning |
| --- | --- |
| `netpol:would_drop:rate5m{namespace, direction}` | would-be drops per second |
| `netpol:would_drop:series{namespace, direction}` | `match="all"` series present now |
| `netpol:would_drop:increase7d{namespace, direction}` | would-be drops in 7 days, from the rate (0 where verdicts but none) |
| `netpol:would_drop:seen7d{namespace, direction}` | most `match="all"` series present at once in 7 days (0 where verdicts but none) |
| `netpol:ready_to_enforce{namespace, direction}` | 1 = `increase7d` below 1 and `seen7d` 0, with verdicts 7 days ago |

The rate misses a connection seen once: Hubble creates the counter series at
that first connection, so Prometheus' first sample is already 1 and
`increase()` counts nothing (the same after each Cilium agent restart).
`seen7d` catches it, because the series exists. The `netpol.ready` group runs
every 2 minutes, below Prometheus' 5-minute lookback delta, so an instant
query always returns the readiness series.

The Homelab / Network dashboard, row "Network policy (not enforced): would-be
drops", shows them and the top source and destination workloads. Ports are
not in the metric: `hubble observe --type policy-verdict` through the relay
has them.

## Debugging

### Hubble

Hubble runs inside each Cilium agent. Hubble relay (`hubble-relay` in
`kube-system`) merges the flows of every node; the Hubble UI reads them from
the relay. Both come with the `cilium` release (`hubble.relay`, `hubble.ui` in
`infrastructure/cilium/values.yaml`).

The UI is at `https://hubble.lilalala.com` (`platform/hubble-access`, Argo
CD app `hubble-access`, namespace `hubble`):

```text
Gateway --> hubble-sso (oauth2-proxy) --> hubble-ui (kube-system) --> hubble-relay
```

- Login: the oauth2-proxy `hubble-sso` with the Keycloak client `hubble`
  (`proxy_clients`, `platform_clients`, `access.conf`), group `admins` only,
  a fresh login after 12 hours. The UI itself has no login.
- Network: CiliumNetworkPolicies with default-deny ingress
  (`platform/hubble-access/network-policy.yaml`). Only the Gateway reaches
  `hubble-sso`, only `hubble-sso` reaches `hubble-ui`, and only `hubble-ui`
  (and Prometheus, for metrics) reaches `hubble-relay`.
- When Keycloak is down, use the hubble CLI below.

Flows of the whole cluster, from the Mac (`brew install hubble`):

```sh
kubectl -n kube-system port-forward svc/hubble-relay 4245:80 &
hubble observe --server localhost:4245 --namespace theater --last 50
hubble status --server localhost:4245
kill %1
```

Expected from `hubble status`: `Connected Nodes: 4/4`.

What one namespace does on the network, grouped for its allow-list
(`scripts/netpol-observe.sh`, read-only), with the same port-forward running:

```sh
scripts/netpol-observe.sh mealie --since 1h      # live: peers, ports, match type
kubectl -n monitoring port-forward svc/kube-prometheus-stack-prometheus 9090 &
scripts/netpol-observe.sh mealie --days 7        # history: peers and match type, no ports
```

Expected: a tab-separated table, one row per direction, peer, port and
protocol (live) with a count; match `all` rows are flows no allow-list rule
covers, the would-be drops. `--days` lists every series present in the
window: a row with count 0 is a flow seen once (or once after an agent
restart), still a would-be drop.

#### Hubble certificates

The relay and the agents' Hubble servers authenticate each other with mTLS.
The chart's certgen (`hubble.tls.auto.method: cronJob`) issues them from the
CA in `kube-system/cilium-ca`, which it reuses (or creates on a new cluster):

| Secret | Used by | Validity |
| --- | --- | --- |
| `cilium-ca` | the CA (`ca.crt`, `ca.key`) | until 2029-10-13 |
| `hubble-server-certs` | the agents' Hubble servers on :4244 | 365 days from issue |
| `hubble-relay-client-certs` | the relay, as client | 365 days from issue |

certgen runs on every sync of the `cilium` Application (a PostSync hook Job)
and every four months (CronJob `kube-system/hubble-generate-certs`, 03:00 on
the 1st). Agents and relay reload the files without a restart. Argo CD does
not track these Secrets: certgen replaces them, labels included.

Re-issue now (the same run the CronJob makes):

```sh
kubectl -n kube-system create job --from=cronjob/hubble-generate-certs hubble-generate-certs-now
kubectl -n kube-system wait --for=condition=complete job/hubble-generate-certs-now --timeout=120s
kubectl -n kube-system delete job hubble-generate-certs-now
```

Expected: `job.batch/hubble-generate-certs-now condition met`, then the relay
log shows `Connected` for each node within a minute.

Alerts: `HubbleRelayPeersNotReady` (an expired or wrongly signed certificate
shows here first), `HubbleRelayAbsent`, `HubbleCertRenewalStale` (no
successful CronJob run for 130 days); a failed certgen Job also fires
`KubeJobFailed` (`platform/kube-prometheus-stack/routes/hubble-alerts.yaml`).

certgen refuses to issue a certificate that would outlive the CA, so from
2028-10-13 its runs fail (`KubeJobFailed`). Rotate the CA before then: delete
the Secret `cilium-ca` and re-issue as above. certgen creates a new CA and
both certificates in one run.

Without the relay, read flows on the node that runs the pod:

```sh
kubectl -n kube-system get pods -l k8s-app=cilium -o wide
kubectl -n kube-system exec <cilium-pod-on-that-node> -c cilium-agent -- \
  hubble observe --namespace theater --last 50
kubectl -n kube-system exec <cilium-pod-on-that-node> -c cilium-agent -- \
  hubble observe --verdict DROPPED --last 50
```

## Why it is like this

- One shared Gateway on Cilium, replacing ingress-nginx (cited as ADR 0007 and
  ADR 0011 in code comments). ingress-nginx is retired upstream, Cilium was
  already the CNI and ships a Gateway API controller, and Gateway API routes
  live next to each app. The Gateway holds `.254`, the single address the
  router forwards 80 and 443 to. Rejected: another ingress controller, which
  keeps a second data plane beside Cilium.
- Cilium updates prove the data path, because one automerged patch left the
  Gateway without listeners for two hours
  ([postmortem](postmortems/2026-10-23-gateway-cilium-xds.md)); the checks
  are gitops-delivery
  [Requirement 5](../.kiro/specs/gitops-delivery/requirements.md#requirement-5-cilium-changes-are-rehearsed-timed-and-undo-themselves):
  - `envoy.xdsMode: ads` set in the values: a chart default change cannot
    switch the mode silently. Rejected: `none`, the 1.20.4 default, which
    is its own change.
  - Argo CD is the only field manager of the Cilium objects; the bootstrap's
    `helm` entries were deleted, because they kept the stale key. Rejected:
    reinstalling Cilium through Argo CD, which is a CNI outage.
  - The Gateway smoke runs in the Talos rehearsal, which already installs
    Cilium with the repo's values on Talos. Rejected: a kind job (amd64, a
    different CNI setup).
  - A PostSync smoke on the `cilium` Application. Rejected: an Argo CD
    health check, which is object-level and stayed green during the outage.
  - A 3-day release age and a weekday window instead of no automerge:
    Cilium stays current without a person, and a failure lands when
    someone sees it.
  - `GatewayDown` from the SLO probes, at half the targets, which is never
    one app's fault. Rejected: Envoy listener metrics; the probes already
    measure what users see.
- Hubble relay and UI from the Cilium chart, versioned with the agents. The
  UI is public behind Keycloak like every admin UI. Rejected: a tailnet-only
  Ingress (its first setup), no safer than SSO and group gating.
- Hubble certificates from the chart's certgen as a CronJob and a PostSync
  hook, reusing `cilium-ca`. Rejected: the chart's helm method, whose
  `lookup` Argo CD does not run, so each render signed a new Secret with a
  throw-away CA; and cert-manager, whose CRDs the bootstrap installs after
  Cilium.
- Would-be drops from Cilium's own policy verdicts: with only allow-lists
  selecting a pod, Cilium adds a wildcard-allow rule, and a flow it allows is
  match type `all`. Rejected: cluster-wide `policyAuditMode`, which stops
  enforcing every policy and restarts every agent; and per-endpoint audit
  mode, imperative and lost on a pod restart.
- Allow-lists written by a person from `scripts/netpol-observe.sh`'s table,
  one comment per rule. Rejected: generating the YAML, because Cilium's rule
  grammar has choices (entities, CIDRs, labels) a script should not make.
- Allow-lists in the one `network-policies` Application, not with each app:
  reverting a policy does not revert the app.
- The WAN IP in exactly one place: CI rule `wan-ip-single-source`. Two copies
  drift after the next ISP address change.
- The `nedsi.io` apex as a hand-made CNAME to `www.nedsi.io`, not an
  external-dns record: no external-dns setting lets it own an apex without
  renaming its ownership records. Rejected: a `--txt-prefix` ending in a dot,
  the upstream advice, which renames every ownership record and leaves all the
  existing ones unowned, so external-dns would stop updating any of them.
- Flow control off on the nodes. With it on, a node whose NIC hangs (the
  `rk_gmac` TX watchdog, `NETDEV WATCHDOG: transmit queue 0 timed out`) can
  keep the switch from sending, and the stall spreads through the Turing Pi
  switch to the NAS, the other nodes and the uplink. A node that honours
  pause frames stops transmitting too, which is what that watchdog reports.
  Without pause frames a full queue drops packets and TCP slows down end to
  end. A DaemonSet because Talos 1.14 cannot set pause (its `EthernetConfig`
  covers rings, channels, features and Wake-on-LAN only) and the kernel it
  ships (6.18) ignores the stmmac `flow_ctrl` module parameter. The label
  from Talos keeps the rollout node by node and covers a rebuilt node.
  Rejected: a custom kernel or device-tree overlay, a Talos image to
  maintain; an ethtool image, a whole distribution to patch for one ioctl.
- Static addresses on the devices, not DHCP reservations: the router cannot
  reserve outside its pool.
- The API VIP from Talos, not kube-vip: it is part of the machine config in
  git instead of a hand-written static pod per control plane. Cilium L2
  announcements are the only LoadBalancer announcer.
