# Homelab dashboard

`https://homelab.nedsi.io/` is the homelab's public dashboard: live
availability per app against the 99.5% target, certificates, cluster,
security and project figures, and the solar production. It is
first-party Go code in [`dashboard/`](../dashboard/), deployed by the
Application `homelab-dashboard` from
[`apps/homelab-dashboard/`](../apps/homelab-dashboard/). Its requirements
are Requirements 2 and 3 of the area spec
[first-party-sites](../.kiro/specs/first-party-sites/requirements.md#requirement-2-the-public-dashboard);
the decisions are under [Why it is like this](#why-it-is-like-this).

## How it works

One binary, `homelab-dashboard`, one image, two Deployments in namespace
`homelab-dashboard`:

```text
Prometheus ─────┐                                   ┌──> web :8080 ──> Gateway ──> reader
GitHub API ─────┼──> collector ── signed POST :9465 ┤    (public key only,
Scorecard API ──┘    (push key, GitHub token,       │     no token, no egress)
                      egress)                       └──> every web pod (headless Service)
```

| Role | Deployment | Holds | Reaches |
| --- | --- | --- | --- |
| `collect` | `homelab-dashboard-collector` | Secret `homelab-dashboard-push` (`private-key`), Secret `homelab-dashboard-github` (`token`) | Prometheus 9090, the web pods' 9465, `world` 443 (GitHub, Scorecard), `otel-fanout` 4318 |
| `web` | `homelab-dashboard-web` | ConfigMap `homelab-dashboard-push-pubkey` (`public-keys`) | `otel-fanout` 4318 and cluster DNS only |

Both roles send their traces, logs and metrics over OTLP to `otel-fanout`
for the stack comparison ([observability.md](observability.md#stack-comparison));
nothing else leaves the web pod.

- Every 60 s the collector reads Prometheus (GitHub on a slower cadence,
  the Scorecard API hourly),
  builds the snapshot, validates it against the embedded schema and the
  compiled allow-list of shown apps, signs it with Ed25519 and posts it to
  `POST /v1/snapshot` on port 9465 of every web pod, through the headless
  Service `homelab-dashboard-web-push`.
- The web pod checks the size, the signature, the freshness (at most 5 min
  old, 1 min ahead) and the schema, keeps the last good snapshot in memory
  and renders the page on every request with `html/template`.
- Port 8080 answers only `GET` and `HEAD` on `/`, `/fr/` (`/fr` is a
  `301` to it), `/snapshot.json`, `/assets/dashboard.<hash>.css`,
  `/theme.css` and `/set-theme/<light|dark><path>`
  ([website.md](website.md#theme)); anything else is `404`, any other
  method `405`. Port 9465 is in no HTTPRoute, port 9464 (`/metrics`, `/healthz`,
  `/readyz`) neither.
- Neither pod mounts a ServiceAccount token
  (`automountServiceAccountToken: false`). Both run as UID 65532 with a
  read-only root file system, all capabilities dropped and the
  `RuntimeDefault` seccomp profile. The namespace is default-deny
  (`infrastructure/network-policies/90-enforcement.yaml`), the allow-list is
  [`56-homelab-dashboard.yaml`](../infrastructure/network-policies/56-homelab-dashboard.yaml).
- The HTTPRoute `homelab-dashboard/homelab-dashboard` sets the same security
  headers and CSP as the other sites; the server sets them too.
  `tests/test_security_controls.py` keeps both CSPs equal. Plain HTTP and
  `blog.nedsi.io/homelab/` are `301`s served by the website's nginx
  ([networking.md](networking.md#nedsiio)).

### The snapshot

`snapshot.json` is the only thing that crosses from the collector to the
web role: `schema_version` 18, `generated_at`, and one block per card, each
with its own `as_of`.

| Block | Holds |
| --- | --- |
| `availability` | `days` (30 Zurich dates, the last one today), `platform` (fixed id `platform`) and one entry per shown app: `state`, `availability_30d`, `error_budget_remaining_30d`, 30 `availability_daily` values |
| `certificates` | `days_left` per shown certificate |
| `cluster` | Nodes, versions, Argo CD counts, `node_use[]` per node name, `nas`, `gateway`, `restarts_24h`, `volumes`, and `databases`: numbers only, no string |
| `project` | The DORA keys, `rework`, Renovate's share, the median `ci` run, the last five `ci_runs` |
| `security` | One entry per compiled signal: `count_24h`, `count_7d`, the shares and their totals, 28 `buckets` |
| `supply_chain` | One entry per first-party image (`level`, `verified`, `builder`), `vulnerabilities_applicable`, and `scorecard` (`score`, `date`, every check) |
| `solar` | `power_watts` (never null: 0 while the inverter sleeps), `today_kwh` and `month_kwh` (the Zurich day and month so far, `null` without a series); nothing else from the house |

The schema, `dashboard/internal/snapshot/snapshot.schema.json` (JSON Schema
2020-12, `additionalProperties: false` at every level, body at most
64 KiB), is embedded in the binary. `snapshot.Validate` runs it, then what a
schema cannot say: the apps, certificates, signals, images and check names
equal the compiled lists of `shown.go`, in order; no id or node name matches
the hidden pattern; `days` is consecutive and ends on the Zurich date of
`generated_at`; no `as_of` is after `generated_at`; every "of" count is at
most its total. The collector runs it before every push, the web role on
every push it receives. Percentages and the error budget are kept at full
precision: the page rounds them once.

The web role accepts only the version it embeds. During a rollout that
changes it, pushes of the other version are refused (`reason="schema"`) and
the last good snapshot stays, for the minute or two until both Deployments
run the same digest.

### Collector

One loop ticks every 60 s. Each cycle has a 50 s deadline and each HTTP call
10 s; a due project refresh runs first, with its own 3 minutes, because its
GraphQL pages and `ALERTS` range queries take longer than a cycle.

| Block | Refreshed |
| --- | --- |
| `availability`, `certificates`, `cluster`, `security`, `supply_chain`, `solar` | Every cycle; the 29 finished days of the daily bars once, at the first cycle after each Zurich midnight and at start-up, held in memory |
| `project` | Every 15 min with the GitHub token, hourly without (no DORA figures without it: the last ones are kept for an hour, then `null`) |
| `supply_chain.scorecard` | Hourly, one attempt an hour whatever the result |

A block that fails keeps its last value and is retried next cycle (the
project at its next refresh, or after `X-RateLimit-Reset` plus 30 s on a
rate limit). The collector pushes only once it holds every block. Nothing
persists: a restart recomputes from Prometheus. A first project refresh
that fails only on the median `ci` run or the DORA figures holds the block
with those figures `null` ("No data") until a refresh succeeds, so a
restart does not withhold the snapshot.

`homelab-dashboard collect --once --dry-run` runs one collection and prints
the snapshot instead of pushing ([Build, release and verify](#build-release-and-verify)).

### Sources

- **Prometheus**, `PROM_URL` (default
  `http://kube-prometheus-stack-prometheus.monitoring.svc:9090`), instant
  queries at the cycle's time: the SLO recording rules and probes for
  availability, the public probes' `probe_ssl_earliest_cert_expiry`,
  node-exporter, kube-state-metrics, `truenas_*`, Envoy's Gateway counters,
  `argocd_app_info`, kubelet volume stats, the security sources, the
  Kyverno results, the `cluster:*` database aggregates and the three
  `home:solar_*` rules of PrometheusRule `homelab-home-energy`. Every query
  aggregates in PromQL, so no namespace, pod or volume name reaches the
  collector. The queries are in `dashboard/internal/collector/` (`live.go`,
  `use.go`, `security.go`, `databases.go`, `supply.go`, `platform.go`,
  `solar.go`),
  each pinned by a test against a fake Prometheus. The cluster figures
  come from Prometheus, not the Kubernetes API, so the collector needs no
  ClusterRole.
- **GitHub**, `https://api.github.com`, repository `ned-si/homelab`: the
  search API for the pull requests merged in the window and Renovate's; one
  GraphQL query for each merged pull request's labels, files under
  `deploy/` or `clusters/`, merge commit and `argocd/*` commit statuses;
  the `ci.yaml` runs on `main`, in 24-hour slices for the median. GitHub's
  search returns at most 1,000 results, so the GraphQL query reads the
  window in 7-day slices; a slice above the cap fails the DORA figures
  rather than undercount. The token is a fine-grained read-only token for public
  repositories with no expiry, reviewed yearly (`credential` in
  `ci/secret-rotation.tsv`), mounted `optional` at
  `/var/run/secrets/github/token`. The anonymous quota is 60 calls an hour
  shared by the WAN address, so without the file the collector refreshes
  hourly. On a `401` it logs `github token rejected`, sets
  `homelab_dashboard_github_token_valid` to 0, keeps the last figures and
  does not fall back to anonymous calls, which would hide an expired token.
- **Scorecard**, the public API, hourly, no token ([Scorecard](#scorecard)).

### Pushing

1. Validate the document ([The snapshot](#the-snapshot)). A failure logs
   every error, counts `source="validation"` and pushes nothing.
2. Sign the exact body with the Ed25519 private key at
   `/var/run/secrets/push/private-key` (PKCS #8 PEM).
3. Resolve the headless `homelab-dashboard-web-push`
   (`publishNotReadyAddresses: true`) and `POST
   http://<address>:9465/v1/snapshot` to every address, with
   `Snapshot-Signature: ed25519=<base64>`.
4. Count each answer in `homelab_dashboard_push_total{result}`.

A web pod that misses a push gets the next one a minute later.

### Web

The web role renders the page on every request from the snapshot in memory,
with `Cache-Control: no-cache`; `ETag` is the hash of the body and
`If-None-Match` gets `304`. The stylesheet is served as
`/assets/dashboard.<sha256-8>.css`, `immutable` for a year. There is no
automatic refresh: reloads disturb screen readers (WCAG 2.2.1).

The page is a grid of cards: `repeat(auto-fill, minmax(17rem, 1fr))`, so a
card alone on its row stays one track wide, one track below `40rem` (it
reads from 320 px), at most `72rem` wide. Charts are inline SVG built in
`chart.go` from numbers only, styled by class. The colours are the site's
palette ([website.md](website.md#theme)); `dashboard.css` holds none.

Port 9464 serves `/metrics`, `/healthz` and `/readyz`. The web role is ready
once it holds a valid snapshot, or 120 s after start, so a new pod gets data
before it takes traffic and the page still comes up while the collector is
down; the collector is ready once its first cycle has started. Both servers
use `ReadHeaderTimeout` 5 s, `ReadTimeout` and `WriteTimeout` 10 s,
`IdleTimeout` 120 s (above the Gateway Envoy's 60 s upstream idle timeout,
so Envoy closes an idle connection first), `MaxHeaderBytes` 8 KiB, and shut
down within 10 s on `SIGTERM`.

### Push receiver

Port 9465 is in the headless Service only and in no HTTPRoute. It answers
only `POST /v1/snapshot`; everything else is `404`.

| Check, in order | Answer on failure |
| --- | --- |
| Body at most 64 KiB, `Content-Type: application/json` | `413`, `400` |
| `Snapshot-Signature` verifies against one of the public keys | `401` |
| `generated_at` newer than the current snapshot's, at most 5 min old, at most 1 min ahead | `409` |
| Schema, `Validate` and the allow-lists | `400` |
| All pass: the snapshot is swapped in atomically | `204` |

The signature is checked before the body is parsed, so an unsigned request
costs one signature check. Each refusal counts in
`homelab_dashboard_push_rejected_total{reason}` and logs the reason, never
the body. The public keys are read from the mounted ConfigMap every 30 s
([Rotate the push key](#rotate-the-push-key)). A leaked private key lets a
pod that can reach 9465 publish false figures until the key is rotated
([threat-model.md](threat-model.md)).

### Kubernetes

`apps/homelab-dashboard/`, rendered to `deploy/apps/homelab-dashboard/`,
Application `clusters/homelab/apps/homelab-dashboard.yaml`, namespace
`homelab-dashboard` (Pod Security `restricted`, `Prune=false`).

- Both Deployments: one replica, `maxSurge: 1`, `maxUnavailable: 0`, image
  by digest, the `default` ServiceAccount with
  `automountServiceAccountToken: false`, UID 65532, read-only root file
  system, capabilities dropped, `RuntimeDefault` seccomp, requests
  `10m`/`16Mi`, limit `96Mi`, `GOMEMLIMIT` below it, liveness `/healthz`
  and readiness `/readyz` on 9464. Web mounts the ConfigMap
  `homelab-dashboard-push-pubkey` at `/etc/homelab-dashboard/`; the
  collector mounts Secret `homelab-dashboard-push` and the optional
  `homelab-dashboard-github`.
- Secrets in `apps/secrets/` (`homelab-dashboard-push.sops.yaml`,
  `homelab-dashboard-github.sops.yaml`), each with its `.example`, both
  `credential` in `ci/secret-rotation.tsv`.
- Services: `homelab-dashboard-web` (8080) and the headless
  `homelab-dashboard-web-push` (9465). No Service for the collector.
- HTTPRoute `homelab-dashboard` on the Gateway listener
  `https-nedsi-homelab` with Certificate `homelab-nedsi-io`
  (`infrastructure/gateway/`); external-dns creates the A record, DNS only.
  `http://` is the `website-http` route's `301`.
- PodMonitor; the PostSync smoke Job checks the Service, then
  `https://homelab.nedsi.io/` through the Gateway: `200` and the headers,
  `404`, `405`, `/snapshot.json` parses. Its deliberate `404` and `POST` go
  to the Service, so they add nothing to the Security card.
- Network policies,
  [`56-homelab-dashboard.yaml`](../infrastructure/network-policies/56-homelab-dashboard.yaml),
  enforced:

  | Pod | Ingress | Egress |
  | --- | --- | --- |
  | web | the Gateway, the smoke Job and `o11y-loadgen` on 8080; the collector on 9465; Prometheus on 9464 | `otel-fanout` 4318 |
  | collector | Prometheus on 9464 | Prometheus 9090; web 9465; `world` 443; `otel-fanout` 4318 |
  | smoke | none | web 8080; the Gateway on 443 |

  `world`, not `toFQDNs`: Cilium FQDN rules route all DNS through its
  proxy.
- `ci/kind-workloads.txt` boots the web Deployment and its Services in the
  `preprod` job (ready after 120 s without a push); the collector stays out,
  it needs Prometheus and its Secret.

### Metrics

Prefix `homelab_dashboard_`, both roles on 9464, one PodMonitor.

| Metric | Role | Labels |
| --- | --- | --- |
| `build_info` | both | `version`, `goversion`, `role` |
| `collect_runs_total`, `collect_duration_seconds` | collector | `block` (one per block refresh: `availability`, `certificates`, `cluster`, `project`, `security`, `supply_chain`, `solar`, `scorecard`), `result` |
| `collect_errors_total` | collector | `source` (`prometheus`, `github`, `scorecard`, `validation`) |
| `push_total` | collector | `result` (`accepted`, `rejected`, `error`) |
| `github_ratelimit_remaining`, `github_token_valid` | collector | none |
| `push_rejected_total` | web | `reason` (`size`, `content_type`, `signature`, `replay`, `schema`, `allowlist`) |
| `snapshot_age_seconds`, `block_age_seconds` | web | `block` for the second; without a snapshot, the age counts from the process start |
| `http_requests_total`, `http_request_duration_seconds` | web | `code`, `method` (`GET`, `HEAD`, `other`) |

No label carries a path, so a scanner cannot grow the series count.
`HomelabDashboardSnapshotStale`
(`platform/kube-prometheus-stack/routes/homelab-dashboard-alerts.yaml`)
pages when the snapshot served is older than 48 h for 30 min; a person has
to act after two days without an accepted push. A fresh deployment does not
page at once, and one that never gets a snapshot pages after 48 h. A
shorter stall, a stale block and `github_token_valid` at 0 are INFO on the
Automation dashboard. Tests: `tests/prometheus/homelab_dashboard_test.yaml`.

Both roles log JSON lines (`log/slog`) to stdout, read with `kubectl logs`;
accepted pushes are counted, not logged.

## Operate

```sh
kubectl -n homelab-dashboard get pods
curl -sI https://homelab.nedsi.io/ | head -1
curl -s https://homelab.nedsi.io/snapshot.json | jq -r .generated_at
```

Expected: two pods `Running`, `HTTP/1.1 200 OK`, a time less than two
minutes old.

| Task | How |
| --- | --- |
| Logs | `kubectl -n homelab-dashboard logs deploy/homelab-dashboard-collector --since=1h`; the web role logs one JSON line per request |
| Force a push | `kubectl -n homelab-dashboard rollout restart deploy/homelab-dashboard-collector` |
| Stale figures | the alert [HomelabDashboardSnapshotStale](runbooks/alerts/HomelabDashboardSnapshotStale.md) (no accepted push for 48 h) |
| Probe | `probe_success{app="homelab"}`, job `blackbox-public`, in the SLO like every user-facing app ([sre.md](sre.md)) |
| Deploy-time check | the PostSync smoke Job checks the Service, then `https://homelab.nedsi.io/` through the Gateway: `200`, the headers, `405`, `404` |

### Rotate the push key

The web pod accepts any of the one or two public keys in
`apps/homelab-dashboard/push-pubkey.yaml` and re-reads the file every 30 s,
so a rotation needs no release. One merge each:

1. Generate a new key pair (`openssl genpkey -algorithm ed25519`) and add
   its public key (`openssl pkey -pubout`) as a second PEM block.
2. Reseal the private key into `apps/secrets/homelab-dashboard-push.sops.yaml`
   (key `private-key`), as in its `.example`.
3. Once `homelab_dashboard_push_total{result="accepted"}` grows again,
   drop the old public key.

The rotation table, with the GitHub token, is in
[secrets.md](secrets.md#rotating-a-credential).

## Build, release and verify

Local checks, from the repository root, with Go and golangci-lint on `PATH`:

```sh
scripts/ci/dashboard-check.sh --all
```

Expected: every step `==` with no `FAIL`, exit 0. It runs `go mod verify`,
`go mod tidy -diff`, golangci-lint (`dashboard/.golangci.yaml`), `go vet`,
`govulncheck`, `go test -race` with the golden pages and `go build`. The same
script is the `dashboard` job of `ci` ([testing.md](testing.md#2-static-ci)).

A dry run against the live Prometheus prints the snapshot instead of pushing:

```sh
kubectl -n monitoring port-forward svc/kube-prometheus-stack-prometheus 9090 &
cd dashboard && go run ./cmd/homelab-dashboard collect --once --dry-run \
  --prometheus-url http://127.0.0.1:9090 --github-token-file /nonexistent | jq .
kill %1
```

Expected: the snapshot as JSON on stdout (a missing token file means
anonymous GitHub calls), logs on stderr.

Release: a merge to `main` that touches `dashboard/` runs
`.github/workflows/dashboard-publish.yaml`. It smoke-tests the image, builds
`linux/arm64` and `linux/amd64` with an SBOM and SLSA provenance, attests the
provenance, signs the index keyless with cosign, tags it `main` and notifies
ntfy on failure. Before signing, it checks with `gh attestation verify`
that the provenance names `dashboard-publish.yaml` on `main` and a
GitHub-hosted runner; `site-publish` does the same for the site image.
Renovate then opens the digest bump of `apps/homelab-dashboard/` (group
`homelab-dashboard`), which automerges on green CI. Kyverno's
`verify-own-images` checks the signature and the provenance in the cluster.

Verify the running image:

```sh
img=$(kubectl -n homelab-dashboard get deploy homelab-dashboard-web \
  -o jsonpath='{.spec.template.spec.containers[0].image}')
cosign verify \
  --certificate-identity https://github.com/ned-si/homelab/.github/workflows/dashboard-publish.yaml@refs/heads/main \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  "ghcr.io/ned-si/homelab-dashboard@${img#*@}"
gh attestation verify "oci://ghcr.io/ned-si/homelab-dashboard@${img#*@}" --owner ned-si
```

Expected: cosign prints the verified signature payload; `gh` prints
`Verification succeeded!`.

### Code style

The Go code follows the
[Google Go Style Guide](https://google.github.io/styleguide/go/).
`dashboard/.golangci.yaml` (golangci-lint v2) enforces what a linter can:
`gofmt` and `goimports`; `govet`, `staticcheck` with every check, `errcheck`,
`errorlint`, `revive` (exported names, package comments, naming, error
strings, context as first argument and more), `gosec`, `bodyclose`, `noctx`,
`misspell`, and `nolintlint` with a reason on every `//nolint`. Review
checks the rest: names without stutter and no `Get` prefix, no `util` or
`common` package, `context.Context` first and never stored, errors wrapped
with `%w` in lower case, a doc comment on every exported name, table tests
with `cmp.Diff(want, got)` (`github.com/google/go-cmp`, test only).

### CI on pull requests

The `dashboard` job of `ci` runs `scripts/ci/dashboard-check.sh` and is in
the `needs` of the final `ci` job. On a pull request it runs when the
change touches `dashboard/` or a shared input such as `scripts/ci/` or
`.github/` ([path scoping](testing.md#path-scoping)), and on every push to
`main`.

| Step | Fails when |
| --- | --- |
| `go mod verify`, `go mod tidy -diff` | A module does not match `go.sum`, or `go.mod` is not tidy |
| `golangci-lint run` (version and sha256 pinned in `ci.yaml`) | Any finding, formatting included |
| `go vet ./...` | Any finding |
| `go tool govulncheck ./...` | A known vulnerability in reachable code |
| `go test -race -count=1 ./...` with coverage | Any test, the golden pages included |
| `go build ./cmd/homelab-dashboard` | It does not build |
| Builder image against `go.mod` | The builder's Go version differs from the `toolchain` line, or the `go` line without one |
| [Screenshot check](#screenshot-check) | See below |

`govulncheck` is a `tool` directive in `go.mod`, so its version and checksum
are in `go.sum` and it is not in the image. CodeQL analyses the Go code
too (`codeql.yaml`, `build-mode: manual`). The markup rules are not
repeated in Go: `tests/test_site_markup.py` runs `site_markup.Checker` over
every `internal/web/testdata/*.golden.html`, the navigation bar included.
The web tests write the headers they assert to
`internal/web/testdata/headers.golden`, and `tests/test_security_controls.py`
compares its CSP with the HTTPRoute's.

### Screenshot check

`scripts/ci/dashboard-screenshots.sh`, a step of the same job:

1. Build the binary, start `web` on `127.0.0.1` with a throwaway key and
   push the full fixture with `internal/tools/pushfixture`.
2. Render the page with `chrome-headless-shell` (Chrome for Testing, pinned
   with its checksum) at 390, 1024, 1440, 1920 and 2560 px wide, in the dark
   theme, the light theme and French.
3. Fail when Chrome exits non-zero, a PNG is missing or empty, Chrome's log
   has a CSP violation (`Refused to`) or a failed load, the access log has a
   status other than `200`, or `internal/tools/gridcheck` finds a card off
   the column grid or a lone card stretched across its row.
4. Upload the PNGs as the `dashboard-screenshots` artefact.

No pixel comparison: the rendering changes with every browser update. The
golden HTML and the markup checks catch regressions; the screenshots prove
the page renders under the real CSP and show what it looks like.

### Publishing

`.github/workflows/dashboard-publish.yaml` runs on a push to `main` that
touches `dashboard/` or the workflow, and by hand:

1. Smoke before any push: build `linux/amd64`, run `web` read-only with a
   test key, push a signed fixture (`204`), then `200` with every header,
   `405`, `404`, `/readyz`, `401` on an unsigned push, and `version`.
2. Build `linux/arm64` and `linux/amd64` with `--sbom=true
   --provenance=mode=max`, push `:<sha>`, check the index lists both
   platforms and run `version` on arm64 under QEMU.
3. Attest the index with `actions/attest-build-provenance`
   (`push-to-registry: true`), then verify the attestation names this
   workflow on `main` and a GitHub-hosted runner.
4. Sign and verify keyless with cosign, identity
   `https://github.com/ned-si/homelab/.github/workflows/dashboard-publish.yaml@refs/heads/main`.
5. Tag the signed digest `main`; ntfy at low priority on any failure.

The image (`dashboard/Dockerfile`) is a static binary built with
`CGO_ENABLED=0 -trimpath` on the `golang` builder, on
`gcr.io/distroless/static-debian13:nonroot`, both pinned by digest. The
GHCR package is public, so the cluster pulls without a credential.

### Renovate

- `gomod` updates `dashboard/go.mod` (with `go mod tidy`), grouped; the Go
  toolchain and the `golang` builder image share one pull request, so the
  version check passes.
- The `dockerfile` manager updates both `FROM` lines of `dashboard/Dockerfile`.
- `ghcr.io/ned-si/homelab-dashboard` digests: group `homelab-dashboard`,
  automerge, no release age; that pull request is the deploy.

### Which SLSA build level

Both first-party images are at SLSA v1.0 Build L2:
`actions/attest-build-provenance` signs the provenance with the workflow's
OIDC identity through Sigstore, in the job that builds, on a GitHub-hosted
runner. BuildKit's provenance alone is L1 (unsigned). Not L3: the build
steps run in that same job and could ask for the same token. L3 needs the
build in a reusable workflow or the SLSA GitHub generator, which changes the
signing identity Kyverno, `ci/image-signers.yaml` and the inventory check.

The level and the builder text ("GitHub-hosted runner, <workflow> on main")
are compiled in `dashboard/internal/snapshot/shown.go`. The publishing
workflows fail when the fresh attestation names another workflow, ref or
runner, so the compiled text cannot drift from the evidence. The page shows
the level only when Kyverno verified the provenance. The README badge
states the same level.

### Provenance

- `dashboard-publish` and `site-publish` attest the image and push the
  Sigstore bundle as an OCI referrer, then check it with `gh attestation
  verify --signer-workflow --source-ref refs/heads/main
  --deny-self-hosted-runners`.
- Kyverno's `verify-own-images` reads that bundle as is and checks, per
  image, a SLSA v1 provenance (`https://slsa.dev/provenance/v1`) on the
  running digest, signed by the image's own workflow on `main`, with
  `runner_environment` `github-hosted`.
- kube-state-metrics exports every PolicyReport result as
  `kyverno_policyreport_result_info` (`customResourceState` cannot filter
  list elements); the ServiceMonitor keeps only `verify-own-images` at
  scrape time. `tests/test_ksm_policyreport.py` applies that relabelling as
  Prometheus does.
- The collector joins the results with `kube_pod_container_info` by Pod and
  reduces them to one value per image: `null` when no running Pod has a
  result, `false` when one has a result other than `pass`, `true`
  otherwise. Kyverno's one result per Pod covers signature and provenance
  together, so a missing provenance and a failed signature look the same.
  No namespace or Pod name leaves the collector.

### Signature verification in the cluster

`infrastructure/kyverno-policies/verify-own-images.yaml` has one attestor
per first-party image and one validation per image prefix, so each image is
bound to its own workflow: a single attestor with every identity would let
`site-publish` sign a dashboard image and pass. It runs in Audit, fail-open.
`tests/test_security_controls.py` checks that every `ghcr.io/ned-si/*`
entry of `ci/image-signers.yaml` matches exactly one attestor and one
validation, and the `--gate-own` check of the `security` job verifies new
digests in pull requests.

## Cards

Every figure is live: the collector refreshes each block every 60 s, the
project block every 15 min. A card whose block is more than 5 min older than
the snapshot (60 min for the project) says "Figures from <time>".

Every time window is rolling and ends now: at the cycle, at the last
evaluation of the recording rule it reads, or at the project block's last
GitHub refresh. None is a calendar month, week or day, except the daily
bars, which are Zurich days from midnight to midnight (23 and 25 hours on
the days summer time starts and ends), the last one from midnight to now,
and the solar card's today and this month, from Zurich midnight and the
first of the month to now
([first-party-sites 3.5](../.kiro/specs/first-party-sites/requirements.md#requirement-3-the-public-dashboards-figures)).

| Card | Shows | Source |
| --- | --- | --- |
| Availability, Platform (first) | The homelab as seen from the internet: state (the last outside round, "No data" when it is older than the freshness bound), the rolling 30 days, the error budget left, 30 daily bars; one line says it is up when more than half of the sites answer from the internet. Every figure is "No data" without a read of the outside probe in the last hour | `slo:availability:ratio_rate30d{app="platform"}`, `slo:error_budget_remaining:ratio_rate30d{app="platform"}`, `slo:platform_measured_since:timestamp_seconds`, and for the bars the outages of `outside-probe-exporter` over each day from the first round ([observability.md](observability.md#outside-probe)) |
| Availability, one per shown app | State ("Up", "Down", "No data"), the rolling 30 days, the error budget left, 30 daily bars, the last one today so far | for the bars, the expression of the `slo:probe_error` rules over each day: probe results and failed scrapes, with gaps between scrapes as failed probes; `slo:availability:ratio_rate30d`, `slo:error_budget_remaining:ratio_rate30d` ([sre.md](sre.md#service-level)) |
| Cluster | Per node and for the NAS: utilisation, saturation, errors (USE), and the days until the NAS pool is 85% used at the 30-day trend; at the Gateway: requests per second, `5xx` share and p95 over a rolling 5 min (RED); Argo CD Synced and Healthy, restarts over a rolling 24 h, volumes, versions | node-exporter, kube-state-metrics, `truenas_*`, Envoy, `argocd_app_info`, kubelet volume stats, all summed in PromQL |
| Cluster, Databases and backups | Over every CloudNativePG database, no name: the databases seen in the rolling 24 h, how many are up and the data they hold; WAL archiving (archiving, files archived in the rolling 24 h); base backups in the rolling 26 h and the oldest; the shortest point-in-time recovery window; the weekly restore tests passed in the rolling 8 days, the rows compared and the median time to a restored copy; the lowest backup freshness over the rolling 30 days | The label-free `cluster:cnpg_*` aggregates of PrometheusRule `homelab-databases` ([backups.md](backups.md#reading-the-results)) and `min(slo:backup_freshness:ratio_rate30d{kind="cnpg"})` |
| Cluster, Databases and backups, other engines | The SQLite apps seen in the rolling 24 h and up, their nightly backups in the rolling 26 h and the restore tests passed in the rolling 8 days; the Valkey/Redis instances seen and up, marked not backed up | The label-free `cluster:sqlite_*` and `cluster:valkey_redis_instances*` aggregates of the same PrometheusRule ([Other engines](#other-engines)) |
| Project | The four DORA metrics with their band and the overall level (the lowest of the four bands, "No data" when one is missing), the rework rate without a band, Renovate's share, the median `ci` run, the last five `ci` runs on `main` | GitHub, the `action: human` alerts ([DORA figures](#dora-figures)) |
| Supply chain | Per first-party image (`homelab-dashboard`, `homelab-site`): "Build L2" when Kyverno verified its provenance on every Pod with a report, "Verified", "Not verified" or "No data", and the builder | `kyverno_policyreport_result_info{policy="verify-own-images"}` from kube-state-metrics, joined with `kube_pod_container_info` by Pod and counted per image ([Provenance](#provenance), [Which SLSA build level](#which-slsa-build-level)) |
| Supply chain, Scorecard | The repository's OpenSSF Scorecard score out of 10 and the date of its run, every check in alphabetical order with its score in its status colour (or "Not applicable" when Scorecard gives `-1`), Scorecard's reason and, under Branch-Protection, Code-Review, Contributors and Signed-Releases, a note saying why the score is on purpose; Vulnerabilities shows the applicable findings of our own code instead of its score ("OK" at 0, "Warning" above), with Scorecard's score and count as all findings, incl. not applicable; a link to the [full report](https://scorecard.dev/viewer/?uri=github.com/ned-si/homelab) | `https://api.securityscorecards.dev/projects/github.com/ned-si/homelab`, hourly, no token ([Scorecard](#scorecard)); `vuln:applicable:count{scan="own-code"}` ([observability.md](observability.md#applicable-findings)) |
| Security | Per signal: the count of the rolling 24 h and 7 days, its share of the requests or sign-ins, and the 7 days in 28 six-hour bars. Signals: unknown host or path (no route, and `404` from the static sites), refused by an app (`401` and `403`, the `403` part in the detail), method not allowed (`405`), failed sign-ins, deployments blocked by policy (Kyverno and Pod Security in enforce mode), ingress packets dropped from the internet, runtime detections, runtime attempts blocked. Under the 4xx tiles, the `4xx` the Gateway answered itself, which no tile can attribute | Envoy's counters on the shared Gateway, `keycloak_user_events_total`, `apiserver_admission_webhook_rejection_count`, `pod_security_evaluations_total`, `hubble_drop_total` from `reserved:world`, the firings of the `Runtime*` alerts (`RuntimeBlocked` apart, counted on its own tile); each one sum over the cluster, the queries in `shownSignals` of `dashboard/internal/snapshot/shown.go` |
| Certificates | Days left per shown certificate | `probe_ssl_earliest_cert_expiry` of the public probes |
| Solar production | The current output (W, kW with one decimal from 1000 W), today's and this month's production in kWh (Zurich day and month), neutral tiles; no consumption, grid, car or heating | The three `home:solar_*` recording rules of PrometheusRule `homelab-home-energy` ([home-automation.md](home-automation.md#entities)); no power series (the inverter asleep) reads 0 W, no energy series "No data" |

The page shows the cards in this order, then "Coming later". From the
Cluster card down, every figure is a stat tile: a label above its value,
the status colour on the value or, for a word, as a left border. Every
percentage has two decimals: the snapshot keeps full precision and the page
rounds once, half to even; the status colours read the raw values.

Our own traffic stays out of the Gateway's `4xx` and `405` figures: public
probes expect only `2xx` or `3xx` (repo-policy `public-probe-codes`), and
the smoke hooks send their deliberate `404` and `POST` to the Service. The
weekly `dast` scan and the quarterly pentest still cross the Gateway from
GitHub's runners, which Envoy cannot tell apart, so the Gateway tiles say
so.

The shown apps are Immich, Mealie, Paperless-ngx, Plex, Syncthing,
Keycloak, Observability (Grafana, Prometheus and Alertmanager), the
landing page, the blog and this dashboard, after the Platform card. The
section's intro says how they are measured: each app every 30 seconds
through its public name, time without a measurement counted as down, the
platform from the internet every 5 minutes. An app or the platform with
fewer than 30 days of data shows "since <date>" in grey, with no status
word and no budget.
Adding an app is a change to `dashboard/internal/snapshot/shown.go` and a
release.

## Databases

The "Databases and backups" group of the Cluster card counts every database
and names none: the collector reads only label-free aggregates, so the
hidden apps' databases count like the others and cannot be told apart.
Three facts shape the rules:

- **Time since the last archived WAL file is not a health signal.** A
  database that writes nothing archives nothing. Archiving fails only when
  the last failure is newer than the last success, the rule of
  `CNPGWALArchivingFailing`.
- **Instance pods restart, and their series gap.** While an instance pod is
  rescheduled its database has no series, and it comes back with a new
  `instance` label. The rules take `up` as the maximum over the last
  10 minutes (the shortest `for:` of the CNPG alerts) and the Barman
  timestamps as the maximum over the rolling 26 h, by database first, so a
  restart changes no figure and an old series carries no stale value.
- **A new Pushgateway pod starts empty**, and a living one serves the last
  pushed result however old. So the restore-test rules read the rolling
  8 days of history and bound a pass by its own age, as `BackupVerifyStale`
  does.

### Recording rules

PrometheusRule `homelab-databases`
([`platform/kube-prometheus-stack/routes/databases.yaml`](../platform/kube-prometheus-stack/routes/databases.yaml))
has per-database rules keyed by `namespace` and `cluster` (by `cluster`
alone for the restore tests, whose Pushgateway `target` is the cluster
name), then the `cluster:cnpg_*` aggregates the collector reads. Rules of
one group run in order at one instant, so each aggregate reads the
per-database rules of the same evaluation.

| Group | Interval | Records |
| --- | --- | --- |
| `homelab.databases` | 1 min | `cnpg_cluster:seen_24h` (the denominator of every "<n> of <m>": a database that stops reporting still counts for 24 h), `up`, WAL failing and behind (more than 5 files `ready`), base backup age, failure and recovery window; the aggregates of databases, up, data size (app databases only), WAL archiving and behind, files archived in 24 h, fresh base backups, the oldest base backup, the shortest recovery window |
| `homelab.databases.restore` | 2 min | The last run and last success of each restore test over 8 days, its rows and duration; passed (the latest run passed and is under 8 days old), failed (the latest visible run is newer than its success, or has none), pending (first seen under 8 days ago with no test on record), rows summed and median duration over the passes of the rolling 8 days; the SQLite restore counts |
| `homelab.databases.engines` | 1 min | [Other engines](#other-engines) |

A database with neither a pass nor a failure is overdue: the Pushgateway
still serves a pass older than 8 days, or has no series at all. The restore
rules match on `cluster` alone, which holds while cluster names are unique
across namespaces. The groups have no alerts: the CNPG and backup-verify
alerts already page per database. `tests/prometheus/databases_test.yaml`,
in the `promtool` job, covers a healthy cluster, a restart with a new
`instance` label, a database gone for good, every failure of WAL, base
backups and restore tests, both kinds of overdue, a Pushgateway restart,
the other engines, and that every aggregate has no label.

The collector reads each aggregate with one instant query
(`dashboard/internal/collector/databases.go`); a missing count rule reads 0,
a missing figure rule `null`. It clamps `up`, `base_fresh`, `wal_archiving`
and the restore counts to `count`, because the two groups run up to
2 minutes apart.

### Other engines

| Engine | Found by | Backup |
| --- | --- | --- |
| SQLite | A static inventory, `db_sqlite:app:info`, one series per app: namespace, the container that owns the file, its restic CronJob and, where the weekly restore test requires the database file, its restore target. Nothing finds an embedded file from outside its pod | Nightly restic to S3 (`slo:backup_fresh{kind="restic"}`); the weekly restore test for the apps that have a restore target |
| Valkey and Redis | The container image, `kube_pod_container_info{image_spec=~"(.+/)?(valkey\|redis)[:@].+"}` | None: queues and caches in memory, rebuilt by their app |

An app counts once, however many files it has. A new Valkey or Redis
instance counts without an inventory change. Up is
`kube_pod_container_status_ready` over the last 10 minutes, as for
PostgreSQL. The inventory names apps in the rule file only, as
`backup-slo-targets.yaml` does; the collector's queries are bare rule
names and the page names engines, never apps. Not counted: etcd, the
Prometheus TSDB and the Trivy cache (platform stores), Syncthing's
index and other databases rebuilt by the app; SQLite data size, which needs
an exec into the pods.

## Languages

The page is in English at `/` and in French at `/fr/`;
`/snapshot.json` is the same for both. Every string the page prints is in
the message catalogue `catalogues` in `dashboard/internal/web/i18n.go`,
one map per language (`en`, `fr`) under the same keys. The templates
print `{{index .T "<key>"}}`, and running text goes through `em`, which
sets `*text*` in `<em>`. A `%s` is filled in by `locale.f`, in the same
order in both languages.

Numbers and dates come from the `locale` in the same file, not from the
catalogue. French has a decimal comma and a narrow no-break space
(U+202F) between groups of digits and before `%` and units, so 99.957
shows `99,96 %` with the same half-to-even rounding as English. Times
are in Zurich: `20 novembre 2026, 17:00`.

To add or change a string:

1. Add the key to both maps of `catalogues`, the French one per the
   [translation conventions](website.md#translation-conventions).
2. Print it in `templates/page.html` or `templates/layout.html`, or use
   it in `render.go` through `l.t("<key>")` or `l.f("<key>", ...)`.
3. Rewrite the golden pages, English and French, and read the diff:

   ```sh
   cd dashboard && go test ./internal/web -update && git diff --stat internal/web/testdata
   ```

   Expected: `ok`, and only the golden pages you meant to change. A string
   shown only in another state of the page (budgets exhausted, alarms,
   cards under 30 days, stale figures) is an edit in `TestPageStates`
   (`internal/web/states_test.go`): change it there by hand.
4. Run `scripts/ci/dashboard-check.sh --all` from the repository root.

`TestCatalogue` fails on a key in one language only, an empty value, an
em dash, "bot", a different number of `%s` than English, and a shown app
or security signal without its name. `TestFrenchFormats` holds the
French numbers and dates. A string change reaches the page with the next
image deploy.

## Scorecard

The repository's `scorecard` workflow runs OpenSSF Scorecard on every push
to `main` and weekly, and publishes the result to the public Scorecard
API. The collector fetches it once an hour, without a token, and follows
redirects only to `https://` Scorecard hosts. It keeps every check,
sorted by name, a score of `-1` (not applicable) as `null`, and drops a
check whose name is not in the compiled list of
`dashboard/internal/snapshot/shown.go` or already seen, whose score is
outside -1 to 10, or whose reason is over 160 characters or has a
control character; each dropped check counts in
`homelab_dashboard_collect_errors_total{source="scorecard"}`. A failed
fetch keeps the last result; after an hour the panel says from when.
The notes under four checks are compiled in the web role
(`checkNotes` in `dashboard/internal/web/render.go`); the scores and
reasons are Scorecard's own. Vulnerabilities is the exception: Scorecard
counts every advisory in the repository's lock files, incl. not
applicable, so the tile's value is the applicable count of our own scan
(`supply_chain.vulnerabilities_applicable`), with Scorecard's reason as
the detail and its score in the note; without a count it is Scorecard's.
Compare with the API:

```sh
curl -s https://api.securityscorecards.dev/projects/github.com/ned-si/homelab | jq -c '.score, .date, ([.checks[] | [.name, .score]] | sort)'
curl -s https://homelab.nedsi.io/snapshot.json | jq -c '.supply_chain.scorecard | .score, .date, [.checks[] | [.name, .score // -1]]'
```

## Privacy rules

- Shown apps and certificates are compiled allow-lists; a test fails when a
  download tool (`sonarr` and the rest) is added.
- Never household energy consumption; solar production is the only Home
  Assistant value the page may show. `TestSolarIsTheOnlyHouseValue`
  fails when the collector sends any other `home:` or `hass_` query.
- Cluster figures are aggregated in PromQL: the collector never receives a
  namespace, pod or volume name. The incident count reads the paging
  alerts' labels to tell firings apart; none reaches the snapshot.
- The databases are counted and summed in Prometheus, by recording rules
  whose aggregates have no label: the collector reads no database,
  namespace or pod name, and `cluster.databases` holds numbers only. The
  hidden apps' databases count like the others and are never singled out,
  so there is no per-database row. The same holds for the SQLite and
  Valkey/Redis counts: the page names engines, never apps.
- The platform entry of `snapshot.json` (schema version 18) carries
  numbers, its state and the fixed id `platform` and name `Platform`
  only; the outside probe never names a hidden app.
- The security card shows only cluster-wide counts by category: no
  address, path, route, user, rule or alert name. It shows no brute-force
  lockout count: Keycloak locks existing accounts only, so the count would
  tell a stranger which usernames exist.
- The access log keeps time, method, path, status, bytes and duration: no
  client address, user agent, referrer or query string.

## DORA figures

The project block of `snapshot.json` carries the four DORA metrics and the
rework rate over the rolling 30 days ending at the fetch, defined so anyone
can recount them from the repository
([first-party-sites 3.10](../.kiro/specs/first-party-sites/requirements.md#requirement-3-the-public-dashboards-figures)):

| Metric | Keys | Counted as |
| --- | --- | --- |
| Deployment frequency | `deploys_30d` | Pull requests merged into `main` |
| Lead time for changes | `lead_time_seconds`, `lead_time_count` | Median from a pull request's creation to the first `argocd/<application>` commit status `success` on its merge commit within 24 h of the merge; the merge itself for a change outside `deploy/` and `clusters/` |
| Change failure rate | `failed_changes_30d`, `change_failure_rate` | Rollbacks (label `auto-rollback`, or a title starting with "revert") and fix forwards (label `fix-forward`, [sre.md](sre.md#fix-forward)) over the deploys |
| Time to restore | `incidents_30d`, `restore_seconds` | Median duration of the incidents that started in the window and ended: continuous firings of `action: human` alerts, and rollbacks from the reverted merge to the revert's sync; overlapping ones count once. A firing already going on when the window starts, and a rollback of a change merged before it, are left out |
| Rework rate | `rework.count`, `rework.deploys`, `rework.rate` | Rollbacks and fix forwards, plus the merges that change `deploy/` or `clusters/` with a `fix:`, `fix(<scope>):` or `fix!:` title merged during an incident or in the 24 h after it ends, each pull request once, over the deploys. DORA added it in 2024; it has no band, because the 2023 clusters the bands come from predate it |

They need the GitHub token (GraphQL), as does the median `ci` run (every
successful run of the window, listed in 24-hour slices). Without the token
they keep the value of the last refresh with it for an hour, then show
"No data". Recount them for the window of the live snapshot:

```sh
kubectl -n monitoring port-forward svc/kube-prometheus-stack-prometheus 9090 &
curl -s https://homelab.nedsi.io/snapshot.json >/tmp/snapshot.json
scripts/dashboard-dora-check.sh --compare /tmp/snapshot.json --prometheus http://localhost:9090
```

Expected: one `ok` line per figure, then `dashboard-dora-check: equal
within one pull request and one minute`.

The script shares no code with the collector, so the two counts are
independent. It searches in the same 7-day slices and exits 1 when one is
above the search cap of 1,000. The sync time comes from Argo CD Notifications: trigger
`on-deployed` in `bootstrap/argocd-values.yaml` sets the commit status
`argocd/<application>` `success` once per revision when a sync ends
Healthy. The label `fix-forward` is set on a pull request that repairs a
merged change that broke production instead of reverting it; pull requests
from before the label have none.

### DORA bands

The four performance clusters of the
[2023 Accelerate State of DevOps report](https://dora.dev/research/2023/dora-report/)
as thresholds: the report's ranges as boundaries, and each cluster's change
failure rate as its upper bound.

| Metric | `elite` | `high` | `medium` | `low` |
| --- | --- | --- | --- | --- |
| Deployment frequency (deploys over 30 days) | 30 or more | 4 to 29 | 1 to 3 | 0 |
| Lead time for changes | Under 1 day | 1 day to 1 week | 1 week to 1 month | Over 1 month |
| Change failure rate | 5% or less | Over 5% to 10% | Over 10% to 15% | Over 15% |
| Time to restore | Under 1 hour | 1 hour to 1 day | 1 day to 1 week | Over 1 week |

"None" (no incident in 30 days) is `elite` with the words "No incident". The
overall level is the lowest of the four bands, in its colour, and "No data"
when any metric has none.

## Status colours

Every figure's colour is a function in `dashboard/internal/web/status.go`,
tested on each boundary, and every colour has its word next to it.
Availability over 30 days is `ok` with more than 25% of the error budget
left, `warn` from 0% to 25%, `bad` below 0%. One day is `ok` from 99.5%,
`warn` from 96.25%, `bad` below. A certificate is "Valid" above 21 days,
"Renewal late" from 7 to 21, "Expiring" below 7. The cluster figures read
"OK", "Warning" or "Critical"; where an alert exists, its threshold is the
card's. A security signal where one event is worth a look reads "None"
or "Seen"; the others read "Usual", or "Above usual" when the 24 h count
is above 20 and three times the daily mean of the 6 days before. No
security figure is red: the alerts page, the card counts. An image's
provenance reads "Verified" in green or "Not verified" in amber. The
Scorecard score is "OK" from 7.0, "Warning" from 4.0, "Critical" below,
and so is each check, out of 10: "OK" from 7, "Warning" from 4,
"Critical" below, "Not applicable" without a colour for a `-1`; the
Vulnerabilities check reads "OK" with no applicable finding and
"Warning" with any.
The database tiles turn where the CNPG, backup-verify and backup-freshness
alerts fire: "Down" when a database seen in the rolling 24 h has not been
up for 10 minutes; WAL archiving "Behind" (amber) with more than 5 files
waiting, "Failing" when one fails or is down; base backups "Stale" with
none in 26 h or a failed one since the last good one; restore tests
"Overdue" (amber) without a pass in 8 days, "Failed" when the latest
failed, "Pending" (green) when the only databases without a pass were
first seen under 8 days ago and have no test on record yet, with one
detail line per reason ("1 new, not yet tested"); backup freshness "Missed" under 99%. The recovery window has no
colour, and with no database reporting every tile reads "No data". The
other engines follow the same "Down" rule; SQLite backups is "Stale" when
an app has no backup in 26 h, otherwise "Failed" when a restore test
failed, and an engine with none seen reads "No data". The DORA
metrics show their band: "Elite" and "High" in green,
"Medium" in amber, "Low" in red.

The cluster thresholds ("A to B" includes both ends, so a value on a
boundary takes the middle class; a `null` figure is `none`, "No data"):

| Figure | `ok` | `warn` | `bad` | Source |
| --- | --- | --- | --- | --- |
| Node CPU, memory; NAS CPU, memory | Below 80% | 80% to 95% | Above 95% | Dashboard default |
| Node disk (`/var`) | Below 85% | 85% to 92% | Above 92% | `NodeFilesystemNearlyFull`, `-CriticallyFull` |
| Node pressure (each) | Below 10% | 10% to 25% | Above 25% | Dashboard default |
| Node network errors, NAS errors | 0 | — | Above 0 | Dashboard default, `NASPoolDeviceErrors` |
| Node ready | Ready | — | "Not ready" | `kube_node_status_condition` |
| NAS pool | Below 80% | 80% to 90% | Above 90%, or not healthy | `NASPoolNearlyFull`, `-CriticallyFull`, `NASPoolUnhealthy` |
| NAS load per core | Below 1 | 1 to 2 | Above 2 | Dashboard default |
| Gateway `5xx` share | Below 0.5% | 0.5% to 5% | Above 5% | 0.5% is the SLO's error rate |
| Gateway p95 | Below 1 s | 1 s to 5 s | Above 5 s | Dashboard default |
| Argo CD | All Synced and Healthy | Any not | — | Auto-rollback acts on Degraded |
| Restarts in 24 h | 0 to 5 | 6 to 20 | Above 20 | Dashboard default |
| Fullest volume | Below 85% | 85% to 95% | Above 95% | `PersistentVolumeNearlyFull`, `-CriticallyFull` |

The status rules read the raw snapshot values, never the rounded text: a
budget of 25.004% is "Met" while it reads "25.00%", and a day from 99.495%
reads "99.50%" and is `warn`. Every text and status colour reaches 4.5:1 on
`--panel` and on the darker `--tile` (`TestContrast`).

## Error handling

| Operation | Failure | Result | Seen as |
| --- | --- | --- | --- |
| Prometheus query | Connection, non-200, empty result | The block keeps its last value, retried next cycle | `collect_errors_total{source="prometheus"}`, a log line with the figure |
| GitHub call | Network, rate limit, a 7-day search slice over 1,000 results | Last project figures kept (on the first refresh, the failed median or DORA figures `null`), next try at the next refresh or after the reset | `source="github"`, `github_ratelimit_remaining` |
| GitHub `401` | Token rejected | Last project figures kept, no anonymous fallback | `github_token_valid` 0 (INFO) |
| Scorecard fetch | Any, or a check that breaks a rule | The last result kept; a bad check dropped | `source="scorecard"` |
| Validation | Any rule | Nothing pushed | `source="validation"`, one log line per error |
| Push | Connection, non-`204` | Retried next cycle | `push_total{result}` |
| Push received | Size, type, signature, replay, schema, allow-list | Refused, the current snapshot kept | `push_rejected_total{reason}` |
| No accepted push for 48 h | — | The page says from when | `HomelabDashboardSnapshotStale` pages |
| Database rules | A `cluster:*` rule missing | A count reads 0, a figure `null`; without `cluster:cnpg_databases:count` every tile is "No data" | The dry run |
| Publish | Build, smoke, provenance, signature | Nothing tagged `main`, nothing deployed | ntfy, low priority |
| Kyverno | Unsigned, foreign identity, no provenance | Audit result `fail`; the Supply chain tile "Not verified" | Security dashboard |

## Why it is like this

- **A Go app, not a script.** One static binary on a distroless base,
  `html/template`'s contextual escaping for a public page, the standard
  library for HTTP, JSON and Ed25519, and `vet`, golangci-lint,
  `govulncheck`, the race detector and fuzzing built in or one pinned binary
  away. Python stays fine for the repository's scripts. Rejected: the
  nightly Python publisher in a ConfigMap that it replaced (no build, no
  signature, HTML built from strings).
- **Two roles in one binary and one image.** The boundary is the runtime
  configuration, which Kyverno and the network policies check: no token, no
  Secret, no route out for the web pod. The collector's code in the web
  image can do nothing without its key, its token or its egress. Rejected:
  two images (twice the signing, SBOMs and digest bumps for no isolation
  gained); one process that reads Prometheus and serves the internet.
- **A signed push every minute.** The public pod gets live figures with no
  Kubernetes rights and no egress to the cluster; it holds only a public
  key, which forges nothing, and the freshness window stops a replayed or
  rolled-back snapshot. Rejected: a ConfigMap the collector patches (a Role,
  an API write a minute, a kubelet sync delay), the web pod pulling (egress
  on the public pod), a shared volume (`ReadWriteOnce` iSCSI for a few KiB),
  HMAC (a shared secret on the public pod that can also forge pushes), mTLS
  (certificates and a TLS server for one in-cluster hop).
- **The collector as a Deployment.** A long-running process has real
  metrics per block and waits for GitHub's rate-limit reset. Rejected: a
  CronJob (a Job a minute, no metrics without a Pushgateway).
- **Rendered on every request by the web role.** The templates, stylesheet
  and server are tested together, and the page is never older than the last
  push. Rejected: HTML made by the collector (two processes agreeing on the
  layout, the web role serving markup it did not produce); an automatic
  page refresh (it disturbs screen readers).
- **Its own host.** `homelab.nedsi.io` gets its own route, certificate and
  CSP, serves from `/` and shares no path with the blog's nginx. Rejected:
  `blog.nedsi.io/homelab/` and `nedsi.io/homelab/` (a path-prefix split of
  another site's host, the app's assets under a prefix).
- **A dashboard, not a page of text.** It is the project's showcase, so it
  reads like an observability tool: cards, big numbers, status colours tied
  to the SLO and the error-budget policy, charts built on the server as SVG
  so the CSP needs no script. Rejected: a client-side chart library
  (JavaScript, `script-src`, a dependency to patch).
- **Everything live and rolling.** The page shows an outage or a power cut
  while it happens, as an observability dashboard does, and a rolling
  window moves by the minute like the SLO it is judged against, where a
  calendar window jumps at midnight or on the 1st. The daily bars stay
  Zurich days, the one unit a reader reads as a day. Rejected: availability
  over finished days only (the first design).
- **Thresholds from the alerts.** Where an alert exists, a tile turns where
  it fires, so the page and the pager never disagree; the other thresholds
  are marked as dashboard defaults. No tile has a warning band where its
  alert has none, so the nightly backup cycle never turns a tile amber.
- **Figures summed in PromQL.** The collector never receives a namespace,
  pod, volume or database name, so no later change to the page can leak
  one, and the hidden apps need no exception: they count like the others.
  Rejected: per-app or per-namespace figures; reading the Kubernetes API (a
  ClusterRole for numbers Prometheus has).
- **Databases in recording rules.** The joins over database names stay in
  Prometheus, where promtool tests them and from where only label-free
  numbers leave. Rejected: one row per database (the hidden ones left out
  or named); the joins in the collector's queries (names in its answers,
  tested only against a fake Prometheus); new alerts (the CNPG and
  backup-verify alerts already page).
- **Every database engine, by inventory or by image.** SQLite files cannot
  be found from outside their pod, so they are a reviewed list in the rule
  file, as the restic targets are; the servers are found by image, so a new
  instance counts on its own. Valkey and Redis are shown as not backed up,
  because they hold queues and caches that are rebuilt. Rejected: an exporter per engine (none is scraped, and up
  comes from kube-state-metrics for all of them); etcd and the other
  platform stores (not app databases).
- **Security as cluster-wide counts.** A count says the defences turn
  things away without saying where they stand; someone probing learns only
  that they were counted. Our own traffic is kept out at the source:
  public probes expect `2xx` or `3xx`, deliberate failures go to Services.
  Rejected: per-rule or per-route breakdowns (a map of the defences), raw
  Tetragon events (about 750,000 a day, nearly all from allow-listed
  actors), Kyverno PolicyReport failures (posture, not denials), a
  brute-force lockout count (it would tell which usernames exist), a scanner
  paths count (no metric carries a path), and a `bad` status (the alerts
  page; the card reports).
- **DORA from GitHub and Argo CD's commit statuses.** A reader can recount
  each metric from public pull requests, labels, commit statuses and `ci`
  runs, plus the `action: human` alerts. The bands are the 2023 report's,
  what readers compare with, and the overall level is the lowest band, so
  one weak metric is never averaged away. Rejected: the sync time from
  Prometheus (`argocd_app_info` carries no revision) or the Argo CD API
  (rights for the collector); titles alone for a fix forward (they cannot
  tell one from any other fix).
- **Rework rate without a band, and only fixes during or after an
  incident.** DORA publishes no thresholds for it, and an invented band
  would claim a comparison that does not exist. Without the incident
  condition every routine `fix` would count and the metric would measure
  commit types.
- **Percentages rounded once, half to even.** The snapshot keeps full
  precision and `strconv.FormatFloat(v, 'f', 2, 64)` rounds once, so no
  figure carries the error of two roundings; an exact tie rounds to the
  even digit with no extra code. Rejected: half up (a second rounding step).
- **Security bars: 7 days in 28 six-hour bars.** The last four bars are
  the 24 h figure, and one chart per tile keeps the eight tiles readable on
  a phone. Rejected: 168 hourly bars (under a pixel each at 390 px), a 24 h
  chart and a 7 d chart per tile.
- **Gateway RED from Envoy.** Envoy's downstream counters on the Gateway
  listeners see every public request, because the Gateway is their one
  entry point. Rejected: Hubble's HTTP metrics, which see only part of the
  traffic.
- **Cards on `auto-fill` tracks.** The grid keeps its empty tracks, so a
  card alone on the last row stays one track wide; no lone card stretches
  across a row. Rejected: a wrapping flexbox (the last row's cards grow to
  fill it).
- **The Google Go Style Guide.** A published standard a reader already
  knows, and golangci-lint checks most of it; review checks the rest.
- **Stat tiles.** A label belongs to its value when both share a box and
  sit closer to each other than to anything else, and one label style
  everywhere makes the hierarchy readable at a glance. The tile is darker
  than the card because a lighter one would put the red under 4.5:1.
  Rejected: bold labels alone (figures still run together), a coloured box
  per status (colour on the label too, read as an alarm).
- **SLSA level stated, not computed.** The level is a property of the build,
  which changes only with the publishing workflow; the page shows it next
  to the cluster's live verification, and the workflow fails when the
  evidence stops matching. Rejected: verifying Sigstore bundles in the
  collector (a large dependency for a check Kyverno already makes).
- **Scorecard from its API, every check.** The JSON has the checks and
  reasons, and the browser fetches nothing, so the CSP is unchanged. Every
  check in name order, which does not move between runs as a score order
  would: picking the lowest three had no rationale. A note says why a red
  or yellow check is on purpose and never changes Scorecard's score.
  Signed-Releases stays "Not applicable": the images are signed and attested
  on GHCR, and GitHub releases made only for Scorecard would duplicate them.
- **Screenshots without a pixel diff.** A golden image breaks on every
  browser update for reasons that are not regressions; the golden HTML
  catches those.
- **Versioning by commit.** `main` is production and every merge that
  touches `dashboard/` is a release; the image, its signature, SBOM and
  provenance name the commit. Rejected: semantic-version tags and a release
  bot (a second merge path for one deployer).
- **No library counts.** The Plex and book counts moved to the household
  portal, which shows each person what is available to them; the public
  page keeps the platform. The schema refuses a `libraries` block since
  version 15.
- **Home Assistant stays in its own UI.** Rebuilding control or home
  dashboards here would add a write path into the house to a project whose
  public part writes nothing. Solar production is the one value the page
  reads.
