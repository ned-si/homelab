# Jamulus

A [Jamulus](https://jamulus.io) server (GPL-2.0) for playing music
together live from different places: each player's client sends its audio
to the server, which mixes it and sends every player the mix back with low
latency. Namespace `jamulus`, manifests in `apps/jamulus/`, Argo CD
Application `jamulus`, image `ghcr.io/ned-si/homelab-jamulus` built from
`jamulus/`. Operating it: [runbooks/jamulus.md](runbooks/jamulus.md).

| What | Value |
| --- | --- |
| Address from the house | `192.168.1.202:41124`, always |
| Address from outside | `jam.lilalala.com:41124`, only while the [router rule](#from-outside-the-house) exists |
| Protocol | UDP 41124, nothing else |
| Players | 8 at most; the ninth gets "server full" |
| Login | none: Jamulus has no accounts or passwords |
| Directory | none: the server is not listed anywhere |

## Connect

1. Install the client from [jamulus.io](https://jamulus.io) (Windows,
   macOS, Linux). Upstream's advice holds: wired network rather than
   Wi-Fi, wired headphones, and an audio interface if you have one.
2. Open Settings, My Profile, and set an alias and an instrument. Anyone
   who can reach the server reads these, with country, city and skill, so
   leave out what you would not share.
3. In Settings, Audio/Network Setup: Buffer Delay 64 samples if the sound
   card allows it (128 otherwise), Jitter Buffer on Auto, Audio Channels
   Mono (or Mono-in/Stereo-out), Audio Quality Normal or High.
4. Connect, type the server address (table above) in Server Address,
   Connect. Expected: the mixer shows your channel and everyone else's.
   The client keeps the address in its history.

Bandwidth per player, each way, as the client's "Audio Stream Rate" shows
it with 64-sample buffers (upstream `CChannel::GetUploadRateKbps`, release
3.12.6):

| Audio Quality | Mono | Stereo |
| --- | --- | --- |
| Normal | 600 kbit/s | 678 kbit/s |
| High | 684 kbit/s | 906 kbit/s |

The server sends each player its mix at the rate that player chose, so the
home line carries the sum of the players' rates in each direction: under
8 Mbit/s each way with 8 players. Larger buffers lower the rate and add
latency.

## What the server runs

`apps/jamulus/deployment.yaml` starts `jamulus-headless` with exactly
these arguments (`tests/test_jamulus.py` fails on any other):

| Argument | Effect |
| --- | --- |
| `--server --nogui` | Headless server |
| `--port 41124` | The one UDP port |
| `--numchannels 8` | At most 8 players |
| `--fastupdate` | 64-sample frames for clients that use them: lower latency |
| `--discononquit` | Clients are told to disconnect when the server stops |

No directory, no recording, no JSON-RPC API, no HTML status page, no log
file. The pod runs as UID 65532 with a read-only root filesystem, no
capabilities, no ServiceAccount token, no volume but a 16 MiB `/tmp`, under
Pod Security `restricted`. The namespace's network policy is enforced: only
UDP 41124 comes in, and nothing goes out but cluster DNS
(`infrastructure/network-policies/58-jamulus.yaml`).

The Service `jamulus/jamulus` is a LoadBalancer pinned to `192.168.1.202`,
without node ports ([networking.md](networking.md#loadbalancer-ips)).

## From outside the house

Players outside the LAN reach the server only while the operator keeps a
port forward on the router: UDP 41124 to `192.168.1.202`. It is off by
default. Open it for a session, close it afterwards:
[runbooks/jamulus.md](runbooks/jamulus.md#1-open-the-server-to-the-internet).
`jam.lilalala.com` resolves to the WAN address whether the rule exists or
not; without it, nothing answers there.

## What a stranger can do

Host and port are public in this repository, so while the router rule
exists anyone can use the server. Someone who knows `jam.lilalala.com:41124`
can:

- Join without a login, under any name, hear the mix of everyone
  connected, play or make noise into it, send chat messages, and see the
  other players' names.
- Take channels until the cap of 8, which locks the band out.
- Flood UDP at the WAN address, which fills the home uplink for the whole
  household.
- Without joining and without a log line: read who is connected (alias,
  country, city, instrument, skill) and the server version.
- Use the server as a UDP reflector: a request with a spoofed source is
  answered to that source, and the player list is larger than the request.
- Exploit a parsing bug in the server, if one exists. They would land in
  the pod above, which reaches no other app, no LAN host and no cluster API.

They cannot read household data or change the server's configuration:
Jamulus has no admin interface over UDP. The port 41124 instead of the
default 22124 only stops scans that try the default. Threats, controls and
residuals: [threat-model.md](threat-model.md#internet-to-jamulus-41124-udp-on-1921681202).
On abuse: [runbooks/jamulus.md](runbooks/jamulus.md#6-abuse).

## Monitoring

- `jamulus-probe` in `monitoring` sends a Jamulus protocol ping to
  `192.168.1.202:41124` on every scrape and exports `jamulus_up`,
  `jamulus_ping_seconds` and `jamulus_clients`
  ([observability.md](observability.md)).
- `JamulusDown` (`action: review`, no notification) fires after 15 minutes
  without an answer ([runbook](runbooks/alerts/JamulusDown.md)).
- No SLO: sessions are by appointment and the public path exists only while
  the router rule does ([sre.md](sre.md)).
- The server logs each audio connection (`<time>, <address>, connected
  (<n>)`) to the console; Vector ships it to SigNoz
  (`k8s.namespace.name = jamulus`). Reading the player list leaves no line.

## Image

No official image exists. `.github/workflows/jamulus-publish.yaml` builds
`jamulus/Dockerfile`: the upstream `jamulus-headless` package from the
release's apt repository, verified against the committed upstream key
`jamulus/jamulus-release-key.asc` (fingerprint
`1FC2EFC5F88868F6FC6A06398E8516F926E4AD0E`, expires 2030-07-26), on
`debian:bookworm-slim` pinned by digest, for arm64 and amd64. apt refuses
the repository when `InRelease` is not signed by that key, so a changed or
expired upstream key fails the build instead of installing unverified
bytes. The image runs as UID and GID 65532; its default `CMD` is an
unregistered server, and the Deployment passes the full arguments.

### Files

| Path | Holds |
| --- | --- |
| `jamulus/Dockerfile` | The image; `ARG JAMULUS_TAG` is the upstream release |
| `jamulus/jamulus-release-key.asc` | The upstream release key, a byte copy of the release's `key.asc` |
| `jamulus/jamulus-ping` | The protocol ping ([below](#jamulus-ping)) |
| `scripts/ci/jamulus-smoke.sh` | Runs an image as the cluster does and pings it; used by `ci` and the publish workflow |
| `scripts/ci/jamulus-check.sh` | The `ci` job `jamulus`: writes `checked=false` and exits 0 unless the change touches `jamulus/`, `scripts/ci/jamulus-*.sh` or `platform/jamulus-probe/`; otherwise builds `linux/amd64` with `--load` and runs the smoke |
| `.github/workflows/jamulus-publish.yaml` | Build, attest, sign, tag `:main` ([Publishing](#publishing)) |

### jamulus-ping

The server answers a connectionless `CLM_PING_MS` (message 1001) from any
sender with the same message (upstream `src/protocol.cpp`). A frame is
little-endian: tag `0x0000` (2 bytes), message id (2), counter (1, 0 for
connectionless messages), body length (2), body, CRC (2). The CRC is
CRC-16/GENIBUS (polynomial `0x1021`, initial `0xFFFF`, output inverted;
check value `0xD64E` for `123456789`). With a timestamp of 0 the request
is constant and the reply byte-identical:

```
00 00 e9 03 00 04 00 00 00 00 00 6f 60
```

`jamulus-ping [host] [port]` (defaults `127.0.0.1`, `41124`) sends those
13 bytes over bash's `/dev/udp`, reads the reply with `head -c 13` under a
2-second `timeout`, and exits 0 only on the exact echo, 1 otherwise, 2 on
a bad port. The pod's probes and the PostSync smoke run it;
`tests/test_jamulus.py` checks that its bytes equal the probe's encoding of
message 1001, so the two cannot drift.

### Publishing

`jamulus-publish.yaml` follows `dashboard-publish.yaml`. It runs on a push
to `main` touching `jamulus/**`, `scripts/ci/jamulus-smoke.sh` or itself,
and on `workflow_dispatch`:

1. Build `linux/amd64` with `--load` and run
   `scripts/ci/jamulus-smoke.sh jamulus:smoke` before anything is pushed.
2. Build both platforms (arm64 under QEMU, since its `RUN apt-get`
   executes), push the index with BuildKit SBOM and provenance, attest SLSA
   provenance (`attest-build-provenance`), sign keyless with cosign and
   verify the signature.
3. Check that the arm64 image prints the version of `JAMULUS_TAG`, then tag
   the digest `:main`. A failure pushes no `:main`, the running image stays,
   and `GitHubWorkflowFailed` (`action: review`) fires for `jamulus-publish`.

`scripts/ci/jamulus-smoke.sh <image>` checks `--version`, starts the image
read-only, as 65532, with every capability dropped and the cluster's
arguments, waits up to 20 s for `jamulus-ping` to answer, runs the probe's
`--once` against it (`clients=0`), prints the container log and exits with
the first failure.

### CI, signing and Renovate

- `ci.yaml`: the `jamulus` job (`scripts/ci/jamulus-check.sh`) is in the
  `ci` job's `needs`.
- The signer identity is
  `https://github.com/ned-si/homelab/.github/workflows/jamulus-publish.yaml@refs/heads/main`,
  issuer `https://token.actions.githubusercontent.com`. It is listed in
  `ci/image-signers.yaml`, so the CI gate blocks an unsigned digest, and is
  the `jamulus` attestor of the Kyverno policy `verify-own-images`
  (Audit), which reports what runs.
- Renovate: a custom regex manager reads `ARG JAMULUS_TAG=rX_Y_Z` in
  `jamulus/Dockerfile` from upstream's GitHub releases; beta tags
  (`r4_0_0beta4`) do not match and are never offered. A release update
  automerges on green `ci`, whose `jamulus` job builds and pings the new
  image. The rule "Deploy each new Jamulus image at once" deploys each new
  `:main` digest with no release age, like the dashboard's. The `FROM`
  digest is in the `image digests` group.

## The app

| Path | Holds |
| --- | --- |
| `infrastructure/namespaces/namespaces.yaml` | Namespace `jamulus`, Pod Security `restricted` for `enforce`, `warn` and `audit` |
| `clusters/homelab/apps/jamulus.yaml` | Application `jamulus`, project `apps`, path `deploy/apps/jamulus` |
| `apps/jamulus/serviceaccount.yaml` | ServiceAccount `jamulus`, no token |
| `apps/jamulus/deployment.yaml` | The server |
| `apps/jamulus/service.yaml` | The LoadBalancer ([Network](#network)) |
| `apps/jamulus/smoke.yaml` | PostSync Job `jamulus-smoke` |
| `ci/kind-workloads.txt` | The ServiceAccount and the Deployment: stateless, no Secret, so `preprod` boots it on kind |

- One replica, strategy `Recreate`: a session lives in one process, and
  two servers behind one address would split the players.
  `terminationGracePeriodSeconds: 10`; with `--discononquit` clients are
  told to disconnect at once.
- Requests `cpu: 100m`, `memory: 64Mi`, limit `memory: 256Mi`. The headless
  server loads and saves no settings file and logs to the console, so the
  read-only root needs only the 16 MiB `/tmp`.
- Probes, both `exec: ["jamulus-ping"]`: readiness every 10 s, failure
  threshold 3; liveness every 20 s, failure threshold 6, so a restart takes
  two minutes without an answer.
- PostSync smoke: the shared `components/postsync-smoke` speaks HTTP only,
  so `jamulus-smoke` pings the Service `jamulus:41124` up to 6 times, 5 s
  apart (`activeDeadlineSeconds: 120`). A failure fails the sync, and
  auto-rollback reverts the merge.

## Network

UDP 41124 everywhere: the server's `--port`, the container port, the
Service port and target, the policy, the probe target and the router rule.

The Service `jamulus/jamulus` is a LoadBalancer with
`lbipam.cilium.io/ips: "192.168.1.202"` (pool `pool-2`), one port UDP
41124, `externalTrafficPolicy: Cluster` and
`allocateLoadBalancerNodePorts: false`. Cilium L2 announcements answer ARP
for `.202` from one node, and the kube-proxy replacement forwards to the
pod from any node, which needs `Cluster`. A default LoadBalancer gets a
node port on every node; the L2 path needs none, so none is allocated.

| File | Policy | Rules |
| --- | --- | --- |
| `infrastructure/network-policies/58-jamulus.yaml` | `jamulus` | Ingress UDP 41124 from `world`, `host` and `remote-node` (players; `host` and `remote-node` when the announcing node SNATs to a pod on another node), from `jamulus-smoke` and from `jamulus-probe` in `monitoring`. No egress rule |
| same file | `jamulus-smoke` | Egress UDP 41124 to the server |
| `infrastructure/network-policies/90-enforcement.yaml` | `enforce-default-deny` in `jamulus` | Ingress and egress enforced, kubelet probes in, cluster DNS out |
| `infrastructure/network-policies/88-monitoring.yaml` | `jamulus-probe` | Egress UDP 41124 to the server |

Replies to admitted players need no egress rule: connection tracking passes
them. The server opens no connection of its own (no directory), so cluster
DNS is its whole egress. The Service's hostname annotation names
`jam.lilalala.com` for external-dns's `service` source
([networking.md](networking.md#dns)), but external-dns ignores its `alpha`
prefix: no record is published, and the name resolves only through the
`*.lilalala.com` wildcard until #1742 lands.

## Probe

blackbox-exporter has no UDP prober, so `platform/jamulus-probe/` is a
stdlib Python exporter on the pattern of `platform/usage-exporter`: one
replica in `monitoring` on the pinned `python` Alpine image, UID 65534,
read-only root, port 9174, scraped every 30 s with a 10 s timeout.
`TARGETS` is `192.168.1.202:41124`.

On each scrape it sends `CLM_PING_MS_WITHNUMCLIENTS` (message 1002) with a
1 s timeout, up to 3 attempts; the server answers with its client count. A
reply counts only when it is 14 bytes, tag 0, id 1002, length 5, with a
matching CRC. It exports `jamulus_up`, and while that is 1,
`jamulus_ping_seconds` and `jamulus_clients`, labelled `target`. It logs a
`warning` when a target goes down and an `info` when it comes back,
nothing per scrape.

`python3 platform/jamulus-probe/exporter.py --once <host:port>` runs the
same ping once and prints `up clients=<n> rtt=<s>s` (exit 0) or
`down <reason>` (exit 1). It runs on the Mac, in the smoke script and in
the external pentest, which reports `answers` or `no answer` without
failing.

## Invariants

| Invariant | Enforced by |
| --- | --- |
| The server never registers with a directory | The Deployment arguments; `tests/test_jamulus.py` fails on any directory or server-info option |
| Only UDP 41124 reaches the pod | The Service ports and the `jamulus` allow-list under the enforced switch |
| The pod opens no connection | The enforced egress switch (DNS only), namespace-wide |
| One port number in every place | `tests/test_jamulus.py` across the Deployment, Service, policy, probe target and `jamulus-ping` |
| No node ports | `allocateLoadBalancerNodePorts: false`, checked by the same test |
| The image comes from `jamulus-publish` on `main` | The CI gate on own images; Kyverno `verify-own-images` (Audit) |
| The installed bytes are upstream's | apt with the committed key |
| Remote access only by the operator's choice | The router rule, outside the repository |

## Error handling

| Failure | What happens |
| --- | --- |
| apt rejects `InRelease` (key changed or expired), a package or the arm64 build is missing | The build fails: `ci` red on a pull request; on `main` nothing is pushed, the running image stays, `GitHubWorkflowFailed` (review) |
| The smoke gets no answer, a wrong version, or the server exits read-only or non-root | The job fails with the container log; nothing is pushed |
| Push, attestation, signing or verification fails | No `:main` tag, nothing deployed; re-run |
| The pod cannot pull the digest (`ImagePullBackOff`) | The Application stays Progressing and `ArgoCDAppStillProgressing` pages after 1 hour; revert the last `homelab-jamulus` digest bump. An unsigned digest never merges: the CI gate fails the pull request |
| The server exits at start (bad argument, port in use) | CrashLoopBackOff, Degraded, auto-rollback reverts after 5 minutes |
| The probes get no echo | Not Ready, no endpoint; two minutes without an echo restarts the container |
| The PostSync smoke gets no echo in 6 tries | The sync fails and auto-rollback reverts the merge (`kubectl -n jamulus logs job/jamulus-smoke`) |
| `.202` taken by a LAN device | LB-IPAM still assigns it and the in-cluster probe stays up while LAN players reach the other device; a ping from the Mac shows the conflict |
| `.202` outside the pool after a pool change | The Service stays pending; `JamulusDown` after 15 minutes |
| The probe gets no answer, or is down | `jamulus_up` 0 or absent; `JamulusDown` after 15 minutes |
| The router rule is missing or wrong | Remote players get no answer, the external pentest reports `no answer`; LAN players are unaffected |
| Strangers join or flood while the rule exists | Unknown names in the client, `jamulus_clients` up, connection lines in SigNoz; disable the rule first ([runbook](runbooks/jamulus.md#6-abuse)) |

## Why it is like this

- A central server over SonoBus: SonoBus is peer to peer, so every player
  sends to every other and the upload grows with each player. With a
  server in the cluster, each player keeps one connection.
- Our own image: none is official, the maintained community image is one
  person's build and signing identity, and upstream publishes signed .deb
  packages. Building from those puts no third party between upstream and
  the cluster and gives the image the signature and provenance our policies
  read.
- Debian 12 as the base, not 13: the package depends on the Qt 5 library
  names that Debian 12 ships; Debian 13 renamed them (`libqt5core5t64`).
  Moving is a one-line change, gated by the same smoke test.
- Port 41124, not the default 22124: it hides the server from scans for
  Jamulus servers and costs players typing the port once. One number end
  to end, rather than mapping 41124 outside to 22124 inside, keeps logs,
  policies and probes readable.
- Unlisted, the LAN always, the internet through the router rule: friends
  join with the plain client, and the operator decides when the port is
  open. Jamulus has no password, accounts, allow-list or rate limit, and
  Cilium cannot rate-limit ingress per source, so who can reach the port is
  the only control. Rejected: the tailnet only, which makes every friend
  install Tailscale and adds a proxy hop, and possibly a relay, to a
  protocol that needs low latency. It stays the fallback if strangers show
  up. A public directory listing invites strangers by design.
- The DNS name from external-dns's `service` source, limited to
  LoadBalancer Services with the hostname annotation: the name sits on the
  Service it names, and `--force-default-targets` publishes the WAN address
  as for the Gateway. Rejected: a placeholder HTTPRoute (the Gateway would
  answer HTTPS on a name that is not a website), a `DNSEndpoint` (a new CRD
  for one record, and a second copy of the WAN address), and a record by
  hand in Cloudflare (not managed).
- At most 8 channels: a band plus guests, and a bound on what one
  stranger can take while the port is open.
- `--fastupdate`: lower latency for the players; the RK3588 and the fibre
  line have the headroom for 8 of them.
- Pod probes exec `jamulus-ping` over UDP. Rejected: probing the JSON-RPC
  TCP port, which would add a control API to reach.
- A probe exporter of our own: blackbox-exporter has no UDP prober, and a
  TCP or JSON-RPC check would not show that the UDP server answers.
- A review alert and no SLO: sessions are by appointment, and the public
  path exists only while the router rule does, so a public figure would
  measure the operator's switch ([sre.md](sre.md)).
