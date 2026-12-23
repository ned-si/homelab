---
kind: change
status: active
created: 2026-12-23
issue: 2405
---
# Requirements: public-pastebin

## Introduction

There is no place to hand over a block of text that should not sit in a
chat history or an e-mail. Issue #2405 asks for a pastebin:
[PrivateBin](https://github.com/PrivateBin/PrivateBin) (zlib licence),
where the browser encrypts each paste and the server stores only
ciphertext; the key stays in the link's fragment, which browsers never send.

The operator decided the scope when he opened the issue (2026-12-09):

- Public, with no Keycloak gate, for creating and for reading. Usage is
  monitored; if strangers or bots start using it, creation moves behind
  SSO (the Gateway can route only the create requests through Keycloak).
- Pastes expire after 1 week by default, with choices from 5 minutes to
  1 year plus burn after reading; discussions off.
- The usual app checklist: spec first, an arm64 image pinned by digest, a
  network policy, backups or a decision that pastes are disposable, an SLO
  probe, a portal tile, and a usage signal (pastes per day) so abuse is
  visible.

The operator settled four preferences on 2026-12-23: the portal tile for
`admins` only, file attachments off (text only, overriding the issue's
"uploads up to about 10 MB"), the hostname `paste.nedsi.io` (a public
service goes on the public identity `nedsi.io`; `lilalala.com` is for
private and household services), and small, plain resources: the app
will rarely be used, so an OOM-kill and restart under huge or abusive
input is accepted.

This spec adds the app `privatebin` at `https://paste.nedsi.io`, held to
the practices of the other apps. Being public without a login, it is the
second accepted exception to "UIs are public behind Keycloak SSO", after
Seerr; the decision record names it (Requirement 2.4). Non-goals are under
[Out of scope](#out-of-scope).

## Glossary

- **PrivateBin**: the pastebin, image `ghcr.io/privatebin/fs` (the
  Filesystem-only variant), in namespace `privatebin`.
- **Paste**: one text document stored by PrivateBin: ciphertext, its
  authenticated parameters (`adata`) and its expiry.
- **Link**: `https://paste.nedsi.io/?<paste id>#<key>`. The part after
  `#` is the key; it never reaches the server.
- **Create request**: an HTTP `POST`, `PUT` or `DELETE` to PrivateBin
  through the Gateway, whether PrivateBin stores the paste or refuses it.
  PrivateBin treats all three methods as a create, or as a delete when
  the body carries `pasteid` and `deletetoken`.
- **Usage query**: the one PromQL expression for create requests per day,
  used by the alert, the dashboard, the tests and the checks:
  `sum(increase(hubble_http_requests_total{reporter="client", destination="privatebin", method=~"POST|PUT|DELETE"}[1d]))`.
- **Burn after reading**: a paste the server deletes when it is first read.
- **Gateway address**: the address PrivateBin sees as the client of every
  request (`REMOTE_ADDR`): the Gateway's Envoy, not the person.

## Requirement 1: Zero knowledge

**User story:** As a user, I want what I paste to be readable only by the
people I give the link to, so that a server breach does not expose it.

1. PrivateBin SHALL encrypt and decrypt every paste in the browser (format
   version 2, AES-256-GCM); the server SHALL receive and store only the
   ciphertext, the `adata` and the expiry.
2. No server-side feature SHALL receive a key or a full link: no URL
   shortener, no e-mail sent by the server, no third-party script or
   style (PrivateBin's default Content-Security-Policy).
3. Discussions SHALL be off, so a paste has no comments and no
   commenter's address hash is stored.
4. Logs SHALL never hold a key. The pod's access log holds paste ids,
   delete tokens of delete requests and client addresses
   (`X-Forwarded-For`); these reach SigNoz, which only admins open.

## Requirement 2: Who may create and read

**User story:** As a user, I want to create and open pastes from any
device without signing in, so that sharing takes seconds.

1. WHEN a browser opens `https://paste.nedsi.io/` THEN the shared Gateway
   SHALL send it straight to PrivateBin, with no Keycloak gate, for
   reading and for creating.
2. The route SHALL attach to the listener `https-nedsi-paste` only; plain
   HTTP SHALL get a 301 to HTTPS from the route `privatebin-redirect` on
   the listener `http-nedsi-paste`.
3. PrivateBin SHALL have no Keycloak client and no oauth2-proxy.
4. `docs/decisions.md` SHALL record "public without SSO" as an accepted
   exception to "UIs public behind SSO", with the reason and the rejected
   options.
5. The runbook SHALL describe the fallback the operator chose: creation
   behind Keycloak while reading links stay public. Building it is a new
   issue, opened when the usage signal shows abuse (Requirement 5.3) or on
   the first confirmed abuse report, whichever comes first; it is not part
   of this spec.
6. The runbook SHALL say how an abuse report reaches the operator and how
   it is handled, with no contact address published in the app or in git.

## Requirement 3: Limits and abuse protection

**User story:** As the operator, I want pastes to be small, short-lived and
slow to create in bulk, so that the app cannot become free file hosting.

1. A new paste SHALL expire after 1 week unless the author picks another
   choice. The choices SHALL be 5 minutes, 10 minutes, 1 hour, 1 day,
   1 week, 1 month and 1 year; there SHALL be no "never".
2. Burn after reading SHALL be offered and not preselected. A burn paste
   SHALL be deleted on the server by its first read.
3. A paste SHALL be at most 2 MiB of encrypted data (`sizelimit`
   2097152); PrivateBin SHALL refuse a larger one.
4. File attachments SHALL be off (operator, 2026-12-23): text only.
5. The password option SHALL stay on: an author may add a password that
   the link alone does not carry.
6. PrivateBin SHALL accept at most one create request per 10 seconds from
   the Gateway address: one budget per Gateway node, shared by every
   client. Normally one node holds the Gateway; a lease move gives a
   second budget for at most 10 seconds
   ([design, Rate limit](design.md#rate-limit)).
7. An expired paste SHALL never be served; PrivateBin deletes it when it is
   read and purges expired pastes in batches when pastes are created.
8. PrivateBin SHALL offer no URL shortener, no template selection and no
   discussion.
9. An anonymous client SHALL not be able to evict the pod or write request
   bodies to node disks: every scratch volume is memory-backed and
   size-limited. Huge or abusive input may OOM-kill the container, which
   restarts; that is accepted (operator, 2026-12-23).

## Requirement 4: Storage, no backup

**User story:** As the operator, I want pastes kept until they expire and
no copy beyond that, so that "burn after reading" means what it says.

1. Pastes, the server salt and the rate-limit state SHALL live on the PVC
   `privatebin-data`, 5 GiB, StorageClass `iscsi-retain`, with
   `Delete=false,Prune=false`.
2. Pastes SHALL have no backup: they are disposable by decision
   ([design, No backup](design.md#no-backup)). `docs/backups.md`
   ("What is not backed up") and the RPO table of `docs/sre.md` SHALL say
   so.
3. Losing the volume SHALL lose every paste and nothing else: a new empty
   volume and a new server salt bring the app back.

## Requirement 5: Monitoring

**User story:** As the operator, I want to know that the pastebin answers
and how much it is used, so that I see abuse before it costs anything.

1. `paste` SHALL carry the 99.5% availability SLO over 30 days, tier 2,
   measured by the public probe of `https://paste.nedsi.io/`, with the
   latency threshold 0.25 s.
2. The number of create requests per day SHALL be the usage query (see
   the Glossary), over every create method, shown on the Homelab / Usage
   dashboard with the volume's used bytes.
3. WHEN more than 50 create requests reach PrivateBin in 24 hours THEN
   `PastebinCreatesHigh` (`action: review`) SHALL fire, with a runbook.
4. The volume SHALL be covered by the existing volume alerts:
   `PersistentVolumeFillingUp` (review), `PersistentVolumeNearlyFull` and
   `PersistentVolumeCriticallyFull` (pages). Their runbooks, and the
   `description` annotation of `PersistentVolumeNearlyFull`, SHALL send
   `privatebin/privatebin-data` to
   `docs/runbooks/privatebin.md#a-full-volume`, which says never to grow
   the volume: delete the flood (`administration --list-ids`, `--delete`),
   then open the gate issue. No PrivateBin-specific page exists.
5. The pod's logs SHALL reach SigNoz through Vector like every other pod
   (`k8s.namespace.name = privatebin`).

## Requirement 6: Security

**User story:** As the operator, I want the app with the largest open
surface to be the most contained one.

1. The pod SHALL run under Pod Security `restricted`: uid 65534, gid 82,
   read-only root filesystem, every capability dropped, seccomp
   `RuntimeDefault`, no service account token, resource requests and a
   memory limit.
2. The image SHALL be `ghcr.io/privatebin/fs` at a release tag pinned by
   its index digest, the index SHALL list `linux/arm64`, and Renovate
   SHALL update it. `ci/image-signers.yaml` SHALL record it as unsigned.
3. The `privatebin` namespace SHALL be enforced by its network policy from
   its first sync: ingress only from the Gateway, the kubelet and the
   PostSync smoke Job, on 8080; egress only cluster DNS.
4. Kyverno's baseline policies SHALL admit the pod without a
   PolicyException; `stateful-on-control-planes` SHALL place it on a
   control plane.
5. Tetragon SHALL cover the pod with no exception, and the pod SHALL carry
   the pod-token canary.
6. `paste.nedsi.io` SHALL be in the pentest scope, and the threat model
   SHALL describe the new boundary with its residual risks.
7. The route SHALL set HSTS, `X-Content-Type-Options`,
   `Permissions-Policy` and `Access-Control-Allow-Origin:
   https://paste.nedsi.io` (so no third-party page can read the API's
   answers or send its JSON requests from its visitors' browsers), and
   leave PrivateBin's stricter Content-Security-Policy, `X-Frame-Options`
   and `Referrer-Policy` in place.
8. `paste.nedsi.io` SHALL have its own Certificate and its own pair of
   Gateway listeners, like the other `nedsi.io` names; the public A record
   SHALL be DNS only (not proxied by Cloudflare).

## Requirement 7: Findable and explained

**User story:** As a user, I want to find the pastebin and know what it
does with my data.

1. The household portal SHALL show a PrivateBin tile to the `admins`
   group only, and its "How it works" entry in French, Spanish and
   English.
2. PrivateBin SHALL show the browser's language when it ships that
   language, offer a language selector, and use French otherwise.
3. `docs/privatebin.md` and `docs/runbooks/privatebin.md` SHALL describe
   the app, its limits, its monitoring, deleting a paste, a full volume,
   an abuse report, the fallback gate and upgrades; the README,
   `product.md` and the tech radar SHALL list it.

## Non-functional requirements

- Cost: nothing paid; 5 GiB on the NAS.
- Capacity: at 2 MiB per paste the volume holds about 2,500 full-size
  pastes. At the rate limit (one 2 MiB paste per 10 s, about 0.7 GiB an
  hour) a flood fills it in about 7 hours. `PastebinCreatesHigh` (review)
  shows the flood within about 25 minutes; `PersistentVolumeNearlyFull`
  pages at about 6.5 hours and `PersistentVolumeCriticallyFull` at about
  6.9 hours, both before the volume is full. A full volume stops new
  pastes only; reads keep working.
- Memory: requests 64 MiB, limit 256 MiB: enough for text pastes at
  household use. No headroom for abusive input: an OOM-kill and restart
  is accepted (operator, 2026-12-23).
- Repository is public: no personal data, no paste content, no link with a
  key in git, issues, PRs or reports.
- The portal entry in three languages; the app falls back to French.

## Acceptance criteria

1. Without a session, `curl -s -o /dev/null -w '%{http_code}'
   https://paste.nedsi.io/` prints `200`, the body contains `PrivateBin`,
   and there is no redirect to `auth.lilalala.com`. `curl -s -o /dev/null
   -w '%{http_code} %{redirect_url}' http://paste.nedsi.io/` prints `301`
   and a URL starting with `https://paste.nedsi.io`. [2.1, 2.2]
2. `node scripts/paste-roundtrip.mjs https://paste.nedsi.io/` exits 0 and
   prints `create ok`, `read ok`, `delete ok`, `burn ok` and `rate limit
   ok`: an encrypted paste is created, read back and decrypted to the
   same text, deleted with its delete token, a burn paste answers once and
   then no longer exists, and a second create within 10 seconds is
   refused. [1.1, 3.2, 3.6, 3.7]
3. `tests/test_privatebin.py` passes: `conf.php` has no `never` expiry, no
   option above 31536000 seconds, default `1week`, `discussion = false`,
   `sizelimit = 2097152`, `fileupload = false`, traffic `limit = 10`
   with no `header`, `exempted` or `creators`, no `urlshortener`, model
   `Filesystem`; the image is pinned by digest; the pod hardening of 6.1;
   the three scratch volumes are `medium: Memory` with `sizeLimit` 16Mi,
   96Mi and 256Mi and the memory limit is 256Mi; the route `privatebin`
   has the one hostname `paste.nedsi.io`, `sectionName: https-nedsi-paste`
   and the headers of 6.7; the route `privatebin-redirect` has the same
   hostname, `sectionName: http-nedsi-paste` and one `RequestRedirect`
   (`scheme: https`, `statusCode: 301`); no Keycloak client or
   oauth2-proxy renders for `privatebin`. [1.2, 1.3, 2.2, 2.3, 3, 6.1,
   6.2, 6.7]
4. The response headers of `https://paste.nedsi.io/` include
   `Strict-Transport-Security`, PrivateBin's `Content-Security-Policy`
   (with `default-src 'none'`), `X-Frame-Options: deny`,
   `Referrer-Policy: no-referrer` and `Access-Control-Allow-Origin:
   https://paste.nedsi.io`; in the output of `STRICT_HEADERS=1
   scripts/tls-check.sh`, the `=== paste.nedsi.io ===` block shows
   `strict-transport-security`, `content-security-policy`,
   `x-frame-options` and `x-content-type-options` present and no
   failure. [6.7]
5. `kubectl -n privatebin get pvc privatebin-data` is `Bound`, 5Gi,
   `iscsi-retain`; no restic or other backup job names `privatebin`; the
   backups doc lists pastes as not backed up. [4]
6. `slo:availability:ratio_rate30d{app="paste"}` exists and
   `probe_success{app="paste"}` is 1; the promtool test fires
   `SLOErrorBudgetBurnFast` for `paste`. [5.1]
7. The promtool test fires `PastebinCreatesHigh` at 51 `POST` create
   requests in 24 hours, fires at 51 `PUT` requests, and does not fire at
   50; after a real paste, the usage query is above 0. [5.2, 5.3]
8. The `privatebin` policy report has no `fail`, the namespace's three PSA
   labels are `restricted`, the pod runs on a control plane, and
   `kubectl -n privatebin get cnp enforce-default-deny -o
   jsonpath='{.spec.enableDefaultDeny}'` shows ingress and egress `true`.
   [6.1, 6.3, 6.4]
9. `scripts/canary-drill.sh pod-token` pages for the PrivateBin plant like
   the others; `tests/test_canary_tokens.py` passes. [6.5]
10. `scripts/pentest-scope-check.sh` passes with `paste.nedsi.io`;
    `dig +short paste.nedsi.io @1.1.1.1` is the `--default-targets`
    address (DNS only, not a Cloudflare proxy address);
    `kubectl -n gateway get certificate paste-nedsi-io` is `Ready=True`
    and the Gateway's listeners `http-nedsi-paste` and `https-nedsi-paste`
    are `Programmed=True`. [6.6, 6.8]
11. The portal's golden page for `admins` shows the PrivateBin tile and
    "How it works" entry; those of `household`, `relatives` and `friends`
    do not, and `faq.signin.a` is unchanged. [7.1]
12. `docs/runbooks/alerts/PersistentVolumeNearlyFull.md` and
    `PersistentVolumeCriticallyFull.md` link
    `docs/runbooks/privatebin.md#a-full-volume` for `privatebin-data`,
    the `PersistentVolumeNearlyFull` description says not to grow it,
    and that runbook section says not to grow the volume. [5.4]
13. `docs/runbooks/privatebin.md` has the sections "An abuse report" and
    "The fallback gate", and `docs/threat-model.md` names the domain-wide
    risk to `nedsi.io`. [2.5, 2.6, 6.6]

## Out of scope

- Creation behind Keycloak: the fallback, built in a new issue only when
  the usage signal shows abuse (Requirement 2.5).
- File sharing: attachments are off (operator, 2026-12-23).
- The public homelab dashboard (`homelab.nedsi.io`): its app list is fixed
  and the pastebin adds nothing a visitor needs.
- The outside probe (`bootstrap/outside-probe`): the platform figure keeps
  its 12 names; `docs/sre.md` names `paste` among the apps it skips.
- Content scanning or moderation: the server cannot read pastes by design.
- A per-person rate limit: PrivateBin keys its limiter on the whole
  forwarded header, which a client can vary ([design, Rate
  limit](design.md#rate-limit)).
- A database or object-store backend.

## Decided defaults

| Topic | Default | Reason |
| --- | --- | --- |
| App | PrivateBin 2.1.1, `ghcr.io/privatebin/fs`, by digest | Zero knowledge by design, maintained (2.1.1 on 2026-11-04), arm64 in the index, the release tarball GPG-verified at build; the `fs` variant leaves out the S3, GCS and PDO code ([design, Image](design.md#image)) |
| Access | Public for creating and reading, no Keycloak (operator, 2026-12-09) | One link works for anyone the author sends it to; SSO on creation is the fallback |
| Hostname | `paste.nedsi.io` (operator, 2026-12-23) | Public, so on the public identity `nedsi.io`; `lilalala.com` is for private and household services (structure.md, Naming) |
| App and namespace | `privatebin` | The naming rule: directory, Application and namespace share one name |
| Expiry | Default 1 week; 5 min to 1 year; no "never" (operator, 2026-12-09) | Nothing indefinite |
| Burn after reading | Offered, not preselected | Preselected, a link shared with two people works once |
| Size | 2 MiB of encrypted data per paste | Text only; a smaller flood unit |
| Attachments | Off (operator, 2026-12-23) | Text only; the issue's "uploads up to about 10 MB" is overridden |
| Discussions | Off (operator, 2026-12-09) | No comments, no stored address hashes |
| Rate limit | 1 create per 10 s, one budget per Gateway node | Unspoofable; a household never notices it ([design, Rate limit](design.md#rate-limit)) |
| CORS | `Access-Control-Allow-Origin: https://paste.nedsi.io` on the route | PrivateBin answers `*`; the official client is same-origin, so no other site needs it |
| Scratch space and memory | Memory-backed `emptyDir`s; 64Mi request, 256Mi limit | Bodies stay off the eMMC; rare text use, an OOM restart under abuse is accepted (operator, 2026-12-23; [design, The app](design.md#the-app)) |
| HTTP redirect | Its own `RequestRedirect` route on `http-nedsi-paste` | The website's nginx would send `paste.nedsi.io` to `nedsi.io` (its `$https_host` map) and would tie the app to another namespace ([design, Route](design.md#route)) |
| Abuse reports | Through the Cloudflare account e-mail and the registrar; no published address; the first confirmed report opens the gate issue | A listing of `nedsi.io` would take the operator's public sites down |
| Storage | PVC `privatebin-data`, 5 GiB, `iscsi-retain` | The Filesystem backend needs no database; Retain like every data volume |
| Backup | None: pastes are disposable | A backup would outlive burn after reading and expiry under the bucket's object lock ([design, No backup](design.md#no-backup)) |
| SLO | 99.5%, tier 2 (`paste`) | Like the other public sites and household apps of tier 2 |
| Usage signal | Create requests per day from Hubble's HTTP metrics; review alert above 50 per 24 h | No new exporter; review, because deciding on SSO can wait a day |
| Network policy | Enforced from the first sync | Known flows only; like `evcc` |
| Portal tile | `admins` (operator, 2026-12-23) | Widening it is one line in the catalogue |
| Language | The browser's language when PrivateBin ships it, selector on, French otherwise | The household speaks French, Spanish and English |
| Merge | Live tasks on weekdays 08:00-21:00Z; the new app and the Gateway change with the operator reachable | Run conventions; task 2 touches the shared Gateway |
