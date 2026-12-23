# Design: public-pastebin

## Overview

PrivateBin runs as one Deployment in a new namespace `privatebin`, from
the upstream image `ghcr.io/privatebin/fs` (nginx and php-fpm under s6),
with its configuration in a generated ConfigMap and its pastes on a 5 GiB
iSCSI volume. An HTTPRoute on the shared Gateway publishes it at
`https://paste.nedsi.io` with no gate, on its own pair of listeners and
its own certificate. Everything around it follows the latest additions:
`charts.nedsi.io` for the certificate, the listeners and the route,
`http-redirect.yaml` for the redirect, Seerr for the probe and the SLO,
evcc for a network policy enforced from the start, Jamulus for an open
public service with its abuse runbook. The new parts are small: a Node script that does a
real encrypted round trip, a review alert on create requests read from
Hubble's existing HTTP metrics, and a decision that pastes have no backup.

Technology, locked by this design: the PrivateBin 2.x release line on the
`ghcr.io/privatebin/fs` image; Kubernetes manifests rendered with Kustomize
into `deploy/apps/privatebin/`; Gateway API HTTPRoutes on the shared
Cilium Gateway and a cert-manager Certificate; Cilium network policy; Prometheus rules
with promtool tests; pytest for the manifest invariants; Node (standard
library only, Node 20 or later) for the round-trip script; Go for the
portal change, in the existing module.

## Image

`ghcr.io/privatebin/fs:<release>@sha256:<index digest>`, today `2.1.1`
with index digest `sha256:6400d39ae485eb638939461ff5eea284bd5b4373040fdfb18e744beef999c7b5`
(read 2026-12-23). The implementer re-reads the digest of the tag at
implementation time and checks that the index lists `linux/arm64`; the
`renovate: datasource=docker depName=ghcr.io/privatebin/fs` comment above
the image line lets Renovate update both.

Why this image: it is upstream's own, and its build verifies the release
tarball against PrivateBin's GPG key and the Alpine packages against
Alpine's keys. The `fs` variant is the all-in-one image without the AWS
SDK, the Google Cloud library and the PDO drivers: the Filesystem backend
needs none of them, so they are attack surface for nothing. GHCR rather
than Docker Hub: the same images, without Docker Hub's anonymous pull
limit on the home address. The numeric tag is rebuilt by upstream for
Alpine security fixes; the digest pin turns each rebuild into a Renovate
PR, gated by CI like every other update.

Rejected: `privatebin/nginx-fpm-alpine` (the same app plus the unused
backends); the `stable` or `latest` tags (not a release, rebuilt nightly);
building our own image (upstream's build already verifies the release,
and an own image adds a publish workflow for no gain).

The images carry no cosign signature and no provenance (`--provenance=false`
in upstream's `buildx.sh`). `ci/image-signers.yaml` gets
`repository: ghcr.io/privatebin/fs` with `unsigned: no signature published
(checked 2026-12-23)`.

## The app

Files under `apps/privatebin/`:

| File | Holds |
| --- | --- |
| `kustomization.yaml` | namespace `privatebin`; the resources below; `configMapGenerator` `privatebin-config` from `conf.php` (hash suffix, so a config change rolls the pod); components `postsync-smoke` (args `http://privatebin:8080/`) and, from task 5, `canary-plant` |
| `conf.php` | PrivateBin's configuration ([Configuration](#configuration)) |
| `deployment.yaml` | the Deployment below |
| `service.yaml` | ClusterIP `privatebin`, port `http` 8080 to `targetPort: http` |
| `pvc.yaml` | `privatebin-data`, 5Gi, `iscsi-retain`, `ReadWriteOnce`, annotation `argocd.argoproj.io/sync-options: Delete=false,Prune=false` |
| `httproute.yaml` | from task 2 ([Route](#route)) |

The Deployment `privatebin` (label `app.kubernetes.io/name: privatebin`):

- `replicas: 1`, `strategy: Recreate` (one RWO volume).
- Pod: `automountServiceAccountToken: false`; `securityContext`
  `runAsNonRoot: true`, `runAsUser: 65534`, `runAsGroup: 82`,
  `fsGroup: 82`, `fsGroupChangePolicy: OnRootMismatch`, `seccompProfile:
  RuntimeDefault`. The uid and gid are the image's (`USER 65534:82`), and
  upstream requires the data volume to be owned by them.
- Container `privatebin`: the image above, `imagePullPolicy:
  IfNotPresent`; `allowPrivilegeEscalation: false`,
  `readOnlyRootFilesystem: true`, `capabilities.drop: [ALL]`; port `http`
  8080; no `env` (the image sets `CONFIG_PATH=/srv/cfg`; `TZ` and `PHP_TZ`
  stay unset, so PHP runs in UTC: upstream warns that changing `PHP_TZ`
  later shifts the expiry of existing pastes).
- Mounts: `privatebin-data` at `/srv/data`; the ConfigMap at `/srv/cfg`
  (read-only, only `conf.php`); and three memory-backed scratch volumes,
  the other paths the image's `VOLUME` line declares writable:

  ```yaml
  volumes:
    - name: run         # s6's service copies, the php-fpm socket, the nginx pid
      emptyDir: {medium: Memory, sizeLimit: 16Mi}
    - name: tmp         # PHP spills php://input above 16 KiB here: 5 workers x 15 MiB
      emptyDir: {medium: Memory, sizeLimit: 96Mi}
    - name: nginx-tmp   # /var/lib/nginx/tmp: request bodies above 16 KiB, large FastCGI responses
      emptyDir: {medium: Memory, sizeLimit: 256Mi}
  ```

  The sizes are caps, not reservations. nginx and PHP keep the image's
  15 MiB body limit (`client_max_body_size`, `post_max_size`); PHP
  refuses a paste above 2 MiB only after it has read the body.

  All three are in memory on purpose. A disk-backed `emptyDir` over its
  `sizeLimit` gets the pod evicted by the kubelet, and disk-backed ones
  write every large body to the nodes' eMMC. A memory-backed `emptyDir`
  is a tmpfs of `sizeLimit` (SizeMemoryBackedVolumes, GA since 1.32).
  The pod's memory limit caps them as well; a burst that fills them
  OOM-kills the container, which is accepted (operator, 2026-12-23).
- Probes: readiness `httpGet /` on `http`, `periodSeconds: 10`,
  `timeoutSeconds: 5`, `failureThreshold: 3`; liveness the same path,
  `initialDelaySeconds: 10`, `periodSeconds: 30`, `timeoutSeconds: 5`,
  `failureThreshold: 3`. `GET /` renders the page without reading a
  paste, so a slow NAS does not restart the pod (task 1 confirms this
  against `lib/Controller.php` and `lib/Model.php` before merging; if `/`
  touches the store, the liveness probe moves to a `tcpSocket` on `http`).
- Resources, small and plain (operator, 2026-12-23):

  ```yaml
  resources:
    requests: {cpu: 20m, memory: 64Mi}
    # Small on purpose: text pastes, rare use. Huge or abusive input may
    # OOM-kill the container, which restarts (docs/decisions.md, operator 2026-12-23).
    limits: {memory: 256Mi}
  ```

  Nothing is sized for abusive input. Task 1 records the container's
  `container_memory_working_set_bytes` after the round trip in its PR;
  only if normal use exceeds 200 MiB does the limit go to 384Mi, with
  that measurement.

Placement: `privatebin/privatebin` joins the list of
`infrastructure/kyverno-policies/stateful-on-control-planes.yaml` and of
`docs/architecture.md` ("Placement of stateful pods"): a stateful
household app, like the others, off `homelab-w-1`.

Cluster wiring, as for Seerr: the Namespace in
`infrastructure/namespaces/namespaces.yaml` with the three PSA labels at
`restricted` and `Delete=false,Prune=false`; the destination in
`clusters/homelab/bootstrap/project-apps.yaml`; the Application
`clusters/homelab/apps/privatebin.yaml` (a copy of `seerr.yaml` without the
CNPG `ignoreDifferences`) and its line in `clusters/homelab/apps/kustomization.yaml`;
`"privatebin"` in `APP_NAMESPACES` of `scripts/ci/repo_policy.py`
(alphabetical, after `"portal"`). No Secret: PrivateBin generates its
server salt on the volume at the first create. Not in `ci/kind-workloads.txt`:
the pod has a PVC.

## Configuration

`apps/privatebin/conf.php`, an INI file whose first line is PrivateBin's
`;<?php http_response_code(403); /*` guard. Only these keys; every other
key keeps PrivateBin's default.

```ini
[main]
name = "PrivateBin"
basepath = "https://paste.nedsi.io/"
discussion = false
opendiscussion = false
password = true
; Requirement 3.4: text only
fileupload = false
burnafterreadingselected = false
defaultformatter = "plaintext"
sizelimit = 2097152
templateselection = false
languageselection = true
languagedefault = "fr"
qrcode = true
; a mailto: link built in the browser, the server sends nothing
email = true
icon = "none"
httpwarning = true
compression = "zlib"

[expire]
default = "1week"

[expire_options]
5min = 300
10min = 600
1hour = 3600
1day = 86400
1week = 604800
1month = 2592000
1year = 31536000

[traffic]
limit = 10

[purge]
limit = 300
batchsize = 10

[model]
class = Filesystem
[model_options]
dir = PATH "data"
```

Left out on purpose: `urlshortener` (it would send the full link, key
included, to the shortener), `cspheader` (the default is the strictest
and its `sandbox` keeps PDF previews off), `notice`, `info`, and in
`[traffic]` the keys `header`, `exempted` and `creators`. `email = true`
adds a button that opens the author's own mail client with the link; the
server sends nothing.

Inline comments stay on their own lines: the test's `configparser` would
otherwise keep them in the value.

Language: with `languageselection` on, PrivateBin takes the language
cookie, then the first of the browser's languages that it ships (French,
Spanish, English, German and many more), then `languagedefault`. Visitors
get their browser's language when PrivateBin has it, and French
otherwise.

## Rate limit

PrivateBin's limiter stores, per client key, the time of the last create
and refuses another within `limit` seconds. The key is an HMAC of
`REMOTE_ADDR`, or of the whole value of the header named in
`[traffic] header`.

Behind the Gateway, `REMOTE_ADDR` is the Envoy that proxies the request:
the one on the node holding the `.254` L2 lease. Without `header` the
limit is one budget per Gateway node, so normally one budget for
everyone: one create per 10 seconds, about 8,600 a day at most. That is
far above household use and cannot be bypassed. When the lease moves,
the new node's Envoy has its own key, which allows one extra create in
that 10-second window.

Rejected: `header = "X_FORWARDED_FOR"`. Envoy appends the peer address to
the `X-Forwarded-For` the client sent, and PrivateBin hashes the whole
string, so a client that sends a different header each time gets a fresh
budget each time. That is worse than one shared budget against a bot, and
it is the case the limiter exists for. `X-Envoy-External-Address` is not
set for LAN clients (Envoy treats private addresses as internal) and its
stripping from client requests depends on Cilium's Envoy settings, which
this repository does not control. A per-person limit is out of scope; if
abuse appears, creation moves behind Keycloak instead.

Cost: two household members creating within the same 10 seconds; the
second sees "Please wait 10 seconds between each post" and retries.

## No backup

Pastes get no restic backup and no NAS snapshot. Reasons:

- Burn after reading and expiry are the product. The restic repositories
  in S3 keep old object versions under a lock, so a backed-up paste would
  outlive its burn or its expiry for the retention period, in a copy
  nobody can delete.
- The server holds ciphertext without keys. A restore gives back pastes
  whose links still work, of which most have expired within a week.
- The volume holds nothing else worth restoring: the server salt and the
  limiter state are regenerated. A new salt invalidates the delete tokens
  of old pastes, which are gone with the volume anyway.

RPO: none, like the media library. RTO (tier 2): a service fault within
72 h; "restore" is a new empty volume. `docs/backups.md` adds "Pastes
(`privatebin-data`)" to "What is not backed up"; `docs/sre.md` adds a row
to the RPO table.

Rejected: a nightly restic backup like the app configs (the reasons
above); a Retain-less `iscsi` volume (every data volume is `Retain` by
rule; a deletion by mistake should stay recoverable for the operator,
even of disposable data).

## Route

`paste.nedsi.io` is served like `charts.nedsi.io`: the shared Gateway's
`http` and `https` listeners are `*.lilalala.com` only, so each `nedsi.io`
name has its own Certificate and its own listener pair.

- `infrastructure/gateway/certificate-paste-nedsi.yaml`: Certificate
  `paste-nedsi-io` in namespace `gateway`, `secretName:
  paste-nedsi-io-tls`, `commonName` and `dnsNames` `paste.nedsi.io`,
  ClusterIssuer `letsencrypt`, ECDSA 256 with `rotationPolicy: Always`,
  `duration: 2160h`, `renewBefore: 720h`; a copy of
  `certificate-charts-nedsi.yaml`. Its line in
  `infrastructure/gateway/kustomization.yaml`, after the charts one. Its
  own Certificate, so adding the name reissues no live one.
- `infrastructure/gateway/gateway.yaml`, after `https-nedsi-charts`, with
  the same comment style: `http-nedsi-paste` (HTTP, 80, `hostname:
  paste.nedsi.io`, routes from all namespaces) and `https-nedsi-paste`
  (HTTPS, 443, `hostname: paste.nedsi.io`, `tls.mode: Terminate`,
  `certificateRefs` Secret `paste-nedsi-io-tls`, kinds `HTTPRoute`). The
  Gateway goes from 16 to 18 listeners (Gateway API allows 64).

`apps/privatebin/httproute.yaml` holds two routes:

- `privatebin`: parent `gateway/shared` with `sectionName:
  https-nedsi-paste`, hostname `paste.nedsi.io`, one `PathPrefix /` rule
  with the spelled-out defaults, `timeouts.request: 0s`, backend
  `privatebin:8080`, and the headers below.
- `privatebin-redirect`: parent `gateway/shared` with `sectionName:
  http-nedsi-paste`, hostname `paste.nedsi.io`, one `PathPrefix /` rule
  with a `RequestRedirect` filter (`scheme: https`, `statusCode: 301`),
  like `infrastructure/gateway/http-redirect.yaml`. Its `Location` carries
  `:443` (`https://paste.nedsi.io:443/`), as on every lilalala.com name;
  browsers treat it as the same URL.

Rejected for the redirect: adding `paste.nedsi.io` to `apps/website`'s
`website-http` route like the other `nedsi.io` names. Its nginx answers
`301 https://$https_host$request_uri`, and the `$https_host` map sends
every unknown host to `nedsi.io`, so the website's config would have to
change too, and the pastebin's HTTP would depend on another namespace's
pod. The clean `Location` without `:443` is not worth either.

DNS: external-dns has no domain filter and publishes an A record for both
routes' hostname at its `--default-targets` address, DNS only, as for
`charts.nedsi.io`. Both routes name the same host and target, so it is
one record.

Repo policy's `route-security-headers` and `https-redirect-scheme` rules
look only at the `https` listener, so they do not see these routes;
`tests/test_privatebin.py` asserts the headers and the redirect instead,
as `tests/test_security_controls.py` does for `charts.nedsi.io`.

Security headers on `privatebin` (`ResponseHeaderModifier`, `set`):

| Header | Value |
| --- | --- |
| `Strict-Transport-Security` | `max-age=31536000; includeSubDomains` |
| `X-Content-Type-Options` | `nosniff` |
| `Permissions-Policy` | `camera=(), microphone=(), payment=(), usb=(), browsing-topics=()` |
| `Access-Control-Allow-Origin` | `https://paste.nedsi.io` |

PrivateBin's JSON API answers `Access-Control-Allow-Origin: *`
(`Controller.php`), which lets any third-party page read the API's answers
and send its JSON requests here from its visitors' browsers. The official
client is same-origin, so narrowing the header to our own origin costs
nothing. It does not stop a simple cross-origin `POST` with a `text/plain`
body, which `Request.php` still takes as a create: such blind creates go
through the same shared limiter as any other.

Left to the app, because PrivateBin's values are stricter (read from
PrivateBin 2.1.1's `Controller::_view` and the image's nginx `site.conf`):
`Content-Security-Policy` (`default-src 'none'`, `frame-ancestors 'none'`,
`sandbox`), `X-Frame-Options: deny`, `Referrer-Policy: no-referrer`. The
`Permissions-Policy` value adds PrivateBin's own `browsing-topics=()` to
ours, since `set` replaces the app's header. Task 1 records the headers of
the running pod (through a port-forward) in its PR; when one of the three
is missing there, task 2 sets the standard value of
[networking.md](../../../docs/networking.md#security-headers) for it
instead.

`docs/networking.md`: a `paste.nedsi.io` row in the `nedsi.io` table
(backend `privatebin/privatebin`, Secret `paste-nedsi-io-tls`, redirect
by its own route), the sentence under it corrected from "all six" to the
six names that use `website-http` plus the pastebin's own redirect, a
`paste.nedsi.io` row in "Per host, what the app keeps", and the listener
and certificate counts in the Gateway section.
`docs/pentest/scope.yaml` gets `paste.nedsi.io` in its one sorted list
(`in_scope.public_hostnames`), between `nedsi.io` and `read.lilalala.com`.

## Network

`infrastructure/network-policies/58-privatebin.yaml`, in the
kustomization, with `enableDefaultDeny: {ingress: false, egress: false}`
like every allow-list:

- `privatebin` (selector `app.kubernetes.io/name: privatebin`): ingress on
  8080/TCP from the entities `ingress`, `host` and `remote-node` (the
  Gateway and the kubelet, as in `57-seerr.yaml`) and from endpoints
  `app.kubernetes.io/name: postsync-smoke`; no egress rule.
- `postsync-smoke` (selector `app.kubernetes.io/name: postsync-smoke`):
  egress to `privatebin` on 8080/TCP, as the other namespaces' smoke
  policies.

`90-enforcement.yaml` gets the `privatebin` switch with ingress and egress
`true` from the start, the evcc pattern: kubelet probes in, cluster DNS
out. PrivateBin opens no connection (no shortener, no mail, no update
check), so the switch's DNS is all the egress it has. The `docs/networking.md`
enforcement table and policy count change with it.

## Usage signal and alert

Hubble already counts HTTP requests through the Gateway's Envoy by
destination namespace, method and status (`hubble_http_requests_total`,
[networking.md](../../../docs/networking.md#metrics)); on 2026-12-23 it
had `reporter="client"` series for every Gateway destination. Create
requests per day, the usage query of the requirements' Glossary, used
verbatim in the alert, the panel, the tests and every check:

```promql
sum(increase(hubble_http_requests_total{reporter="client", destination="privatebin", method=~"POST|PUT|DELETE"}[1d]))
```

PrivateBin's `Request.php` handles `POST`, `PUT` and `DELETE` alike: each
is a create, or a delete when the body carries `pasteid` and
`deletetoken`. Every POST, PUT and DELETE is counted: creates, refused
creates and JSON deletes. Deletes are rare and only overcount. It counts
attempts: PrivateBin answers `200` with `{"status":1}` for a refused
paste, so the status label cannot separate them, and a flood that the
limiter refuses still shows.

`platform/kube-prometheus-stack/routes/privatebin-alerts.yaml` (in that
directory's kustomization):

```yaml
- alert: PastebinCreatesHigh
  expr: sum(increase(hubble_http_requests_total{reporter="client", destination="privatebin", method=~"POST|PUT|DELETE"}[1d])) > 50
  for: 15m
  labels: {severity: warning, action: review, namespace: privatebin}
  annotations:
    runbook_url: https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/PastebinCreatesHigh.md
    summary: "More than 50 paste create requests in 24 hours"
```

50 is about ten times what a household of a few people creates in a busy
day, and below what a bot does in ten minutes at the limit. Review, not a
page: what a person must act on is a full volume or an abuse report, and
both reach the operator another way. If the series is absent, nothing
fires; the SLO probe and `ArgoCDAppStillProgressing` cover a missing app.

A full volume, timed at the rate limit (one 2 MiB paste per 10 s, about
0.7 GiB an hour): the 5 GiB volume holds about 2,500 full-size pastes and
is full after about 7 hours. `PastebinCreatesHigh` shows the flood after
about 25 minutes (51 creates take 8.5 minutes, then `for: 15m`).
`PersistentVolumeNearlyFull` (85%, 30 min) pages at about 6.5 hours and
`PersistentVolumeCriticallyFull` (95%, 10 min) at about 6.9 hours, both
before the volume is full. A full volume stops new pastes and nothing
else. Both alerts' runbooks say "grow the volume", which is wrong here: it
hands an abuser more space. Task 7 adds one line to
`docs/runbooks/alerts/PersistentVolumeNearlyFull.md` and
`PersistentVolumeCriticallyFull.md`, under "Fix" before the growing step:
"`privatebin/privatebin-data`: never grow it; follow
[privatebin.md, A full volume](../privatebin.md#a-full-volume)." The
`description` annotation of `PersistentVolumeNearlyFull` in
`platform/kube-prometheus-stack/routes/alerts.yaml` reaches the operator
before the runbook and says the alert "is fixable by editing
spec.resources.requests.storage on the PVC"; task 7 appends "Not for
privatebin/privatebin-data: never grow it, see
docs/runbooks/privatebin.md#a-full-volume." (`PersistentVolumeCriticallyFull`
has no description.) No new alert: the existing pages already fire for
this volume, and an earlier one would page on a flood the limiter makes
harmless to every other app.

The Homelab / Usage dashboard (`homelab-usage.json`) gets a row
"Pastebin (PrivateBin)" with two panels: create requests per day (the
query above, as a bar per day over 30 days) and the volume's used bytes
(`kubelet_volume_stats_used_bytes{namespace="privatebin",
persistentvolumeclaim="privatebin-data"}` against its capacity).

Tests: `tests/prometheus/privatebin_test.yaml` (promtool), `interval:
1m`. Each case's series is `0` for 1500 minutes (more than 24 h), then
steps to its count and stays there for 30 minutes (`'0x1500 51x30'`);
the alert is evaluated at `1525m`. The 1-day window then starts on a `0`
sample, so `increase()` returns the step exactly and does not
extrapolate. Cases: 51 `POST` fire, 51 `PUT` fire, 50 `POST` do not, 51
`POST` to another destination do not; the `routes.txt` line `null alertname=PastebinCreatesHigh
severity=warning namespace=privatebin`; `docs/runbooks/alerts/PastebinCreatesHigh.md`
and its row in the alerts runbook index; the `docs/sre.md` review table
row under "Quality, not an outage".

## Probe and SLO

- `platform/blackbox-exporter/probes/probes.yaml`, Probe `public-https`:
  target `https://paste.nedsi.io/` (the page, rendered without the
  store); the relabeling (`https://([^.]+)\..*`) makes `app="paste"`.
- `platform/kube-prometheus-stack/routes/slo.yaml`: `paste` in every
  `app=~"..."` list, `slo:app:info` with `{app: paste, namespace:
  privatebin}`, an `SLOTargetProbeAbsent` rule for `paste`, and
  `slo:latency_threshold_seconds` 0.25 for `paste` (the default until 14
  days of probes exist; `scripts/slo-latency-thresholds.sh` then decides).
- `tests/prometheus/slo_test.yaml`: the fast burn for `paste`, as for
  `wishlist`.
- `docs/sre.md`: `paste` in the Service level table (tier 2, "The
  pastebin, `paste.nedsi.io`", after `charts`), in the RTO
  tier 2 row, in the sentence naming the apps the outside probe skips
  (`theater`, `wishlist`, `paste`), and the RPO row of [No backup](#no-backup).

## Canary

The pod is the most exposed in the cluster (no login in front), so it
carries the pod-token canary, following
[canary-tokens.md, "Add a plant"](../../../docs/runbooks/canary-tokens.md#add-a-plant):
the component `../../components/canary-plant`, the patch of
`apps/seerr/kustomization.yaml` adapted to Deployment `privatebin`
(container `privatebin`), and the namespace's ServiceAccount, Secret, plant
and rendered files in `platform/canary-tokens/decoys.yaml`. The runbook's
lists of planted pods and namespaces ("Never touch") gain `privatebin`.
The merge runs under `scripts/canary-drill.sh pod-token --marker-only`,
then waits 30 minutes, then runs the drill. The image's processes run as
uid 65534 with `fsGroup` 82, so the 0644 mode of the plant is readable.

## Portal

`portal/internal/web/catalogue.go`, after `seerr`:

```go
{
	// No account: PrivateBin is public (docs/decisions.md).
	ID: "privatebin", URL: "https://paste.nedsi.io",
	Groups: []string{"admins"},
	Name:   same("PrivateBin"),
	Desc: map[string]string{"en": "Share text, encrypted",
		"fr": "Partager du texte, chiffré",
		"es": "Compartir texto, cifrado"},
},
```

The `ClientID` comment and `catalogue_test.go` admit `privatebin` beside
`plex` and `seerr` as tiles without a client: the test's `fixed` map gets
`"privatebin": {"admins"}`. The URL test accepts any `https` host, so
`nedsi.io` needs no change there. `i18n.go` gets `how.privatebin` in the
three languages, from this English:

> Text is encrypted in your browser before it leaves it. The key is in
> the link, after the #, so the server cannot read it: anyone with the
> link can, until the paste expires (after a week unless you choose
> otherwise) or, with "Burn after reading", after the first read. Add a
> password for anything sensitive. No account needed.

`faq.signin.a` stays unchanged: every group sees it, and only `admins`
gets the tile, so "No account needed" lives in `how.privatebin` alone. The golden files are regenerated. Translations publish without operator
review (the operator's rule of 2026-12-01).

## Docs

- `docs/privatebin.md`: what it is, the link and its key, limits, language,
  what a stranger can do, monitoring, the volume and no backup, invariants
  and error handling (from this design), "Why it is like this".
- `docs/runbooks/privatebin.md`, sections:
  - "Delete a paste": `kubectl -n privatebin exec deploy/privatebin --
    administration --delete <id>`, the id from the report, never the
    link's key. No user switch and no filesystem-wide search inside the
    pod (run conventions).
  - "Statistics": `administration --statistics`.
  - "A full volume" (the anchor the volume alerts link): never grow the
    volume. List the ids (`administration --list-ids`), read the usage
    panel and the access log in SigNoz for the flood's time range, delete
    the flood's pastes (`--delete`, or `--purge` for the expired ones),
    then open the gate issue.
  - "Abuse": the usage panel and the access log in SigNoz; delete what is
    abusive; open the issue "Put paste creation behind Keycloak".
  - "An abuse report":
    1. Reports arrive through the Cloudflare account's e-mail and the
       registrar's abuse process. No address is published, in the app or
       in git.
    2. Take the id: the part between `?` and `#` of the reported link.
       Never copy the key into an issue, a PR or a report.
    3. `kubectl -n privatebin exec deploy/privatebin -- administration
       --delete <id>`.
    4. Open the issue "Put paste creation behind Keycloak" the same day.
       Do not wait for `PastebinCreatesHigh`: the first confirmed report
       is a trigger on its own (Requirement 2.5).
  - "Upgrades": Renovate, then the round trip against the public name.
  - "The fallback gate", what the gate issue builds: an oauth2-proxy
    `privatebin-sso` (Keycloak client, group `household`), and in the
    HTTPRoute two rules ahead of the open one: one with three `matches`
    (`method: POST`, `method: PUT`, `method: DELETE`, each `PathPrefix
    /`) to `privatebin-sso`, and one `PathPrefix /oauth2/` to
    `privatebin-sso` so a person can sign in. Reads (`GET`) stay on the
    open rule. `conf.php` gets a `notice` linking `/oauth2/start?rd=/`,
    "sign in before creating". A `tests/test_privatebin.py` case then
    asserts all three methods route to the proxy.
- `docs/threat-model.md`: "Internet to the pastebin
  (`paste.nedsi.io` on the Gateway)": threats (S: none, no accounts;
  T: a paste replaced, impossible without the key, as GCM authenticates;
  I: the server, its logs and SigNoz hold ciphertext, ids, delete tokens
  and addresses, never keys; D: create floods and a full volume; E: a
  PrivateBin or PHP vulnerability), controls (Requirements 3 and 6),
  residuals (anyone can host up to 2 MiB of text per paste for up to a
  year under our name, for phishing or malware links, and we cannot see
  it; a phishing or malware paste can get `nedsi.io` listed or suspended
  by Safe Browsing, Cloudflare or the registrar, which takes the
  operator's public sites with it (the apex, the blog, the public
  dashboard, the tech radar, the drum charts) while the household's
  `lilalala.com` names and SSO stay out of it, so the control is speed:
  one confirmed report closes creation; the shared limiter lets one bot
  block creation for everyone; the Gateway is shared, so a PrivateBin
  compromise is contained by the pod's hardening and the enforced network
  policy, not by the listener).
- `docs/decisions.md`: "PrivateBin: public without SSO, on nedsi.io",
  the accepted exception, with small resources and an OOM restart under
  abusive input accepted (operator, 2026-12-23), and the rejected options (Keycloak on
  everything: a link sent outside the household would not open; Keycloak
  on creation now: the operator chose to watch usage first;
  `paste.lilalala.com`: `lilalala.com` is for private and household
  services, and an abuse listing would take the household's names and
  SSO down with it; attachments: off, so it stays a text pastebin).
- `docs/backups.md` and `docs/sre.md` as above; `docs/observability.md`
  (the Usage dashboard row); the README services row and docs index link;
  `.kiro/steering/product.md` (a "Pastebin | PrivateBin" row);
  `techradar/entries.yaml` (PrivateBin, quadrant `platform`, ring
  `trial`, `moved: new`, reason in English and French) and its rendered
  page.

## Invariants

| Invariant | Owner | Why there |
| --- | --- | --- |
| No "never" expiry, no option above 1 year | `conf.php`, checked by `tests/test_privatebin.py` | The server enforces the choices it offers; CI stops a config change |
| No URL shortener, no discussion, the default CSP | `conf.php`, same test | Each would let the server or a third party see a link or more data |
| One create per 10 s, not keyed on a header | `conf.php`, same test | A header-keyed limit is bypassable ([Rate limit](#rate-limit)) |
| The key never reaches the server | PrivateBin's client (fragment) | Browsers never send the fragment; the round-trip script never prints it |
| Only the Gateway, the kubelet and the smoke Job reach 8080; no egress | the enforced switch and `58-privatebin.yaml` | Namespace-wide, independent of the app |
| No backup of pastes | `docs/backups.md`; no backup Job renders for `privatebin` (the test) | Burn and expiry must hold |
| `PHP_TZ` never set | the Deployment, same test | A later change shifts stored expiries |
| No disk-backed `emptyDir`; the three sizes and the 256Mi limit | the Deployment, same test | On disk, bodies would wear the eMMC and a full volume would evict the pod |
| Text only, at most 2 MiB per paste | `conf.php`, same test | Attachments off by the operator's decision; a small paste is a small flood unit |
| `Access-Control-Allow-Origin` is our own origin | the HTTPRoute, same test | The route's `set` overrides PrivateBin's `*` for every response |
| Served on `https-nedsi-paste` only; HTTP redirects | the two HTTPRoutes, same test | Repo policy checks only the `https` listener, so the app's own test holds it |
| The pod is `restricted` | the namespace labels and Kyverno | Admission refuses anything else |

## Error handling

| Failure | Recoverable | What the caller sees | Logged |
| --- | --- | --- | --- |
| Create within 10 s of the previous one | yes, retry | `200` `{"status":1,"message":"Please wait 10 seconds between each post."}`, shown by the page | access log line (`POST /`) |
| Paste above 2 MiB | yes, smaller | `{"status":1}` "Document is limited to 2 MiB of encrypted data."; the page refuses a larger paste before sending | access log |
| Malformed or non-v2 data | no | `{"status":1}` "Invalid data." | access log |
| Read of an expired, burned or unknown id | no | `{"status":1}` "Document does not exist, has expired or has been deleted." | access log |
| Wrong delete token | no | "Wrong deletion token. Document was not deleted." | access log |
| Body above 15 MiB (only a non-browser client sends one) | yes, smaller | nginx `413` (HTML, not JSON) | nginx access log |
| Plain HTTP | yes | `301` to `https://paste.nedsi.io:443/<path>` from `privatebin-redirect` | none |
| Certificate not yet issued or renewal failing | until cert-manager succeeds | TLS handshake fails on `paste.nedsi.io` only; other listeners are unaffected | cert-manager events; the existing `CertificateNotReady` and `CertificateExpiringSoon` alerts cover the new Certificate with no change |
| Huge, parallel or abusive requests exhaust scratch space or memory | auto | that request fails; the container may be OOM-killed and restart within seconds | `OOMKilled` in events; the SLO burn alerts if it repeats |
| Volume full or not writable | until a person acts | create answers `{"status":1}` with PrivateBin's error, reads keep working | php-fpm error on stderr; at the flood rate `PersistentVolumeNearlyFull` and `...CriticallyFull` page before full, their runbooks and the description send to [A full volume](#docs) |
| NAS or iSCSI down | until the NAS returns | reads and creates fail, the page still loads | stderr; `HomelabNASDown`, iscsi-autorecover |
| Pod not Ready, crash loop | auto | the probe fails, `SLOErrorBudgetBurnFast` (info), then `...Persistent` (page) | events; auto-rollback reverts a merge |
| Bad `conf.php` (parse error) | revert | `500` on every request; PostSync smoke fails, auto-rollback reverts | stderr |
| Image cannot be pulled | revert the bump | old pod keeps serving; `ArgoCDAppStillProgressing` pages after 1 h | events |
| Create flood | until gated | other people wait for the shared budget | access log; `PastebinCreatesHigh` (review) |
| Round-trip script: "Please wait" on the first create | yes, once | waits 11 s and retries; a second refusal exits 1 | stdout only |
| Round-trip script: network error, `status` 1 where 0 is expected, decrypted text differs, burn paste readable twice, second create accepted | n/a | exit 1 with the failing step's name and PrivateBin's message | stdout only |

## Round-trip script

`scripts/paste-roundtrip.mjs <base URL>` (Node 20 or later, `node:crypto`
WebCrypto and `fetch` only; the Python standard library has no AES-GCM,
and `scripts/renovate-dryrun.js` is the precedent for Node). It writes
PrivateBin's format version 2: a random 32-byte key, a random 8-byte salt
and 16-byte IV, PBKDF2-SHA256 with 100,000 iterations to an AES-256-GCM
key, the `adata` `[[iv, salt, 100000, 256, 128, "aes", "gcm", "none"],
"plaintext", 0, <burn>]` as the additional data, and the JSON
`{"paste": "<text>"}` as the plaintext. Every request sends
`X-Requested-With: JSONHttpRequest`. Steps, each printing one line:

1. `create ok`: `POST` a paste (`meta.expire` `5min`) of a random text;
   expects `status` 0, an `id` and a `deletetoken`. If the answer is
   `status` 1 with "Please wait" (someone else created a paste within the
   last 10 s), it waits 11 seconds and retries once; a second refusal
   fails the step.
2. `read ok`: `GET ?<id>`; decrypts `ct` and compares the text.
3. `delete ok`: `GET ?pasteid=<id>&deletetoken=<token>`, then `GET ?<id>`
   answers `status` 1.
4. Waits 11 seconds (the limiter).
5. `burn ok`: `POST` a burn paste; `GET` it once (decrypts), a second
   `GET` answers `status` 1.
6. `rate limit ok`: right after step 5's `POST`, a third `POST` answers
   `status` 1 with "Please wait".

It prints neither the key nor a link with a fragment. Every paste it
leaves expires within 5 minutes. Run against a port-forward
(`http://127.0.0.1:8080/`) in task 1 and against the public name in
task 2; the runbook uses it after upgrades.

## Testability

- Unit, in CI: `tests/test_privatebin.py` (pytest over `deploy/` through
  `yq`, like `tests/test_seerr.py`, and over `apps/privatebin/conf.php`
  through `configparser.ConfigParser(inline_comment_prefixes=(";",),
  interpolation=None)`; the guard line starts with `;`, so it reads as a
  comment); the promtool
  tests; the portal's Go tests and golden files; repo policy
  (`APP_NAMESPACES`, the canary test, spec-lifecycle; its route rules
  skip the `nedsi.io` listeners, so the route headers and the redirect
  are in `tests/test_privatebin.py`); kubeconform over the rendered
  Gateway and Certificate.
- Integration, live: the PostSync smoke on every sync; the Certificate's
  `Ready` and the listeners' `Programmed` conditions; the round-trip
  script; the blackbox probe; the canary drill; `tls-check.sh`.
- Not testable automatically: what strangers do with a public pastebin.
  The usage alert and the volume alerts make it visible.

## Review responses

First review, 2026-12-23: every finding addressed, none backlogged.

| # | Finding | Response |
| --- | --- | --- |
| 1 | `PUT` and `DELETE` also create | The usage query counts `POST\|PUT\|DELETE` (Glossary, 5.2, acceptance 7, [Usage signal and alert](#usage-signal-and-alert)); a promtool case with 51 `PUT`; the fallback gate matches all three methods ([Docs](#docs)) |
| 2 | Disk-backed scratch space, eviction, eMMC | All three `emptyDir`s `medium: Memory` at 16Mi, 96Mi, 256Mi; limit 1Gi; Requirement 3.9, an invariant, two error rows, asserted by the test ([The app](#the-app)) |
| 3 | A full volume pages into "grow it" | Requirement 5.4 and acceptance 12; the two volume runbooks get a `privatebin-data` line in task 7; timing corrected in the NFR and the design |
| 4 | No report channel; domain-wide risk | Runbook "An abuse report"; the threat-model residual names `lilalala.com`; the first confirmed report triggers the gate (2.5, 2.6, acceptance 13) |
| 5 | `Access-Control-Allow-Origin: *` | Set to `https://paste.lilalala.com` on the route (6.7, [Route](#route)), asserted by the test |
| 6 | Readiness timeout | `timeoutSeconds: 5`; task 1 also confirms `/` does not read the store, else liveness moves to `tcpSocket` |
| 7 | Language fallback | Reworded in 7.2, Decided defaults and [Configuration](#configuration) |
| 8 | Two query strings | One usage query, defined in the Glossary and used verbatim |
| 9 | `configparser` and inline comments | Comments moved to their own lines; the parser is `ConfigParser(inline_comment_prefixes=(";",), interpolation=None)` |
| 10 | One budget per Envoy node | Reworded in 3.6 and [Rate limit](#rate-limit) |
| 11 | False round-trip failure | Step 1 retries once after 11 s on "Please wait" |
| 12 | `faq.signin.a` names PrivateBin to everyone | Left unchanged; "No account needed" only in `how.privatebin` |
| 13 | Fallback gate without sign-in | A `PathPrefix /oauth2/` rule to `privatebin-sso`; the `notice` links `/oauth2/start?rd=/` |
| 14 | Acceptance and test precision | Acceptance 4 scoped to the `paste.lilalala.com` block; the promtool series starts at `0` more than 24 h before evaluation at a 1-minute step; the nginx `413` row |

The hostname, the 1Gi limit and the 10 MiB values in the table above are
those of round 1; round 2 replaced them.

Second review, 2026-12-23, with the operator's decisions of the same day:
every finding addressed, none backlogged.

| # | Finding | Response |
| --- | --- | --- |
| 1 | Portal tile for `admins` only (operator) | `Groups: []string{"admins"}`, the test's `fixed` map, 7.1, acceptance 11 (the `household`, `relatives` and `friends` golden pages show no tile), task 6, Decided defaults ([Portal](#portal)) |
| 2 | Attachments off, text-sized limit (operator) | `fileupload = false`, `sizelimit = 2097152`; capacity about 2,500 pastes, about 7 h to full, both volume pages before full; error row, threat-model residual, portal strings; "File sharing" out of scope. nginx and PHP keep the image's 15 MiB, so the scratch sizes stay ([The app](#the-app)) |
| 3 | Hostname `paste.nedsi.io`, served like `charts.nedsi.io` (operator) | Certificate `paste-nedsi-io`, listeners `http-nedsi-paste` and `https-nedsi-paste`, the main route on `https-nedsi-paste`, an own `RequestRedirect` route `privatebin-redirect`; every name, the CORS origin, the probe, the pentest scope, the portal URL and the acceptance commands; task 2 gains `infrastructure/` and the Certificate and listener checks; blast radius `nedsi.io` in the threat model and Decided defaults ([Route](#route)). Requirement 6.8 added. The website's `website-http` route was rejected for the redirect: its `$https_host` map would send the name to `nedsi.io` |
| 4 | 1Gi does not cover the worst case | `limits.memory: 1280Mi` with the arithmetic (368 + 5 x 128 + 128 MiB); task 1 records `ini_get("memory_limit")` and recomputes if not `128M` |
| 5 | Acceptance 4's unnamed headers | Names `tls-check.sh`'s four `WANT_HEADERS` |
| 6 | The `PersistentVolumeNearlyFull` description says to grow the PVC | Task 7 appends the `privatebin-data` exception to the description in `alerts.yaml` (5.4, acceptance 12); task 7 moves to Opus high since it touches `platform/` |
| 7 | CORS reason overstated | 6.7 and [Route](#route) reworded; the design names the blind `text/plain` create that the header does not stop |

The 1280Mi limit and its arithmetic in round 2's row 4 were replaced in
round 3.

Third review, 2026-12-23, with the operator's decision O4 of the same
day: every finding addressed, none backlogged.

| # | Finding | Response |
| --- | --- | --- |
| 1 | Memory limit back down, no worst-case sizing (operator O4) | Requests 64Mi, `limits.memory: 256Mi` with the O4 comment; the three `medium: Memory` emptyDirs keep their sizes as caps; 3.9 accepts an OOM restart; NFR "Memory", acceptance 3, Decided defaults, the invariant and one merged error row updated; the arithmetic, the `memory_limit` paragraph and the "stays Ready" sentences removed; task 1 records `container_memory_working_set_bytes` after the round trip (384Mi only if normal use exceeds 200 MiB); the `docs/decisions.md` entry notes the accepted OOM restart ([The app](#the-app)) |
| 2 | Pentest scope is one sorted list | `paste.nedsi.io` between `nedsi.io` and `read.lilalala.com` in `in_scope.public_hostnames` ([Route](#route)) |
| 3 | Overview names Seerr for the route | `charts.nedsi.io` for the certificate, the listeners and the route, `http-redirect.yaml` for the redirect, Seerr for the probe and the SLO ([Overview](#overview)) |
