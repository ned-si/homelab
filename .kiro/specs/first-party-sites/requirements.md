---
kind: area
status: living
created: 2026-12-09
---
# Requirements: first-party-sites

## Introduction

The sites this repository builds itself, as opposed to the apps it runs:

| Site | Host | Source | Served by |
| --- | --- | --- | --- |
| Landing page | `nedsi.io` | `apps/website/landing/` | The `website` nginx pod, from a ConfigMap |
| Blog | `blog.nedsi.io` | `site/` (Hugo) | The `website` pod, from the `homelab-site` image |
| Dashboard | `homelab.nedsi.io` | `dashboard/` (Go) | The `homelab-dashboard` app |
| Tech radar | `techradar.nedsi.io` | `techradar/` (Go), rendered into `apps/website/techradar/` | The `website` pod, from a ConfigMap |
| Drum charts | `charts.nedsi.io` | `drumcharts/` (Go), rendered by `site-publish` | The `website` pod, from the `homelab-site` image |
| Household portal | `lilalala.com` | `portal/` (Go) | The `portal` app, behind Keycloak |

Every public page shares one layout, a dark and a light theme, English and
French, and the CSP of the shared Gateway. The requirements of the sites
still on a change spec arrive when it closes. Detail:
[docs/website.md](../../../docs/website.md),
[docs/homelab-dashboard.md](../../../docs/homelab-dashboard.md),
[docs/techradar.md](../../../docs/techradar.md),
[docs/drum-charts.md](../../../docs/drum-charts.md).

Non-goals:
- The content of [ned-si/drum-charts](https://github.com/ned-si/drum-charts)
  (the charts, their engraving and audio) and its release process beyond
  what this repository reads: the signed data image and the song releases.
- Search, filters or a per-song history on the charts site: one list, the
  history in the drum-charts releases.
- On the dashboard: per-app or per-namespace figures, anything that names a
  pod, a volume, a database or a hidden app; household energy consumption
  and every Home Assistant value but solar production; Home Assistant
  control; the library counts, which the household portal shows instead;
  SLSA Build L3 and the provenance check in Deny.

## Requirements

### Requirement 1: The drum charts site

**User story:** As a drummer, I want to read a chart on my phone or my
screen, download it, and play its drum part when the audio covers the
whole song, with every chart as drum-charts last released it and no
manual step after a merge there.

#### Acceptance criteria

1. THE site data SHALL come from `ghcr.io/ned-si/drum-charts:main`,
   pinned by digest in `drumcharts/source.yaml`; Renovate SHALL follow the
   digest of `:main` in a pull request of its own, automerged on green
   `ci` with no release age. (`scripts/ci/drumcharts-data.sh` refuses any
   other form; `.github/renovate.json5` rule "Deploy each new drum-charts
   data image at once")
2. BEFORE the data is read, CI and `site-publish` SHALL verify its cosign
   signature against the identity
   `https://github.com/ned-si/drum-charts/.github/workflows/build.yaml@refs/heads/main`
   and stop on any other. (`scripts/ci/drumcharts-data.sh`; step "another
   signer identity fails" of `scripts/ci/drumcharts-check.sh`)
3. WHEN `main` changes `drumcharts/`, `site/`,
   `scripts/ci/drumcharts-data.sh` or `site-publish.yaml`, THE
   `site-publish` workflow SHALL render the charts into the `homelab-site`
   image, also after a merge made with `GITHUB_TOKEN`, through its `due`
   job after every `renovate-next` run and on its schedule.
   (`.github/workflows/site-publish.yaml`, `scripts/ci/publish-due.sh`,
   `tests/bash/test_publish_due.sh`)
4. THE generator SHALL accept manifest schema 2 only, each chart with a
   release tag `<slug>-<yyyy-mm-dd>-<7 hex>` and a 40-hex commit that
   starts with the tag's hex, and the exact file set of
   [docs/drum-charts.md](../../../docs/drum-charts.md#the-manifest). WHEN
   any rule breaks, it SHALL print one `<file>: <rule>` line per problem,
   exit 1 and leave no output. (`drumcharts/internal/site/manifest_test.go`)
5. A page image SHALL hold only the elements and attributes of the SVG
   allow-list and only references to `#<id>` inside itself; the generator
   SHALL refuse any other file. (`svg_test.go`, also over the real page
   images in the `drumcharts` job)
6. THE home page SHALL show every song once as a card: one link to
   `/<slug>/` holding the first page image as an A4 thumbnail with
   `loading="lazy"` and its alt text, the title and the artist; under it
   the page count and a PDF link with `download`. Cards SHALL be ordered by
   artist, then title, case-insensitive, from the manifest, and the page
   SHALL give the number of songs and the date of the newest chart
   version. (the golden tree in `render_test.go`)
7. EACH song page and the legend page SHALL show every page image in order
   with a text alternative, on a white sheet in both themes; the PDF
   download `/pdf/<slug>.pdf`, served with `Content-Disposition:
   attachment`; the chart's version date and a link to its song release.
   (the golden tree; `scripts/ci/site-serve-check.sh`)
8. A song SHALL get the player (`<audio controls preload="none"
   src="/audio/<slug>.mp3">`) and an MP3 download only when
   `drumcharts/audio.json` lists its slug at its current release tag and
   the data holds its MP3; only those MP3s SHALL be in the image. WHEN an
   entry is stale, THE generator SHALL warn and render the song without
   audio, and a malformed `audio.json` SHALL fail. (`audio_test.go`; the
   golden tree; the `site-publish` image smoke over every
   `/audio/*.mp3`)
9. `charts.nedsi.io` SHALL be served by the `website` nginx pod from the
   `homelab-site` image through the HTTPRoute `website-charts`, whose
   headers equal the `website` route's except the CSP, which adds
   `media-src 'self'`; no other host SHALL send a `media-src`. Only `GET`
   and `HEAD` SHALL be answered (`405` otherwise), unknown paths `404`,
   HTTP `301` to HTTPS, MP3s as `audio/mpeg` with `206` on a range.
   (`test_charts_route_headers_match_website` in
   `tests/test_security_controls.py`; `scripts/ci/site-serve-check.sh`;
   the website PostSync smoke)
10. THE pages SHALL hold no JavaScript, inline style, form, iframe, web
    font or third-party resource. On `charts.nedsi.io`, `<audio>` SHALL
    appear only as in 8 and `.mp3` links only under `/audio/`; `<video>`,
    `<source>`, `<embed>`, `<object>` and links to other audio or MIDI
    files SHALL be refused. (`scripts/ci/site_markup.py` over the render,
    `tests/test_site_markup.py`)
11. EVERY page SHALL carry the shared layout, the navigation bar with
    "Charts" ("Partitions" in French) marked current, the preferences and
    the footer, in English at `/` and in French under `/fr/`, every string
    from the generator's catalogue in both languages and song titles and
    artists untranslated. (`NAV` in `site_markup.py`; `TestCatalogue`;
    `scripts/ci/layout-check.sh`)
12. EVERY pull request that touches what the charts site reads SHALL run
    the `drumcharts` job: the `go` line of `dashboard/go.mod`, `go mod
    verify` and `tidy`, golangci-lint, `go vet`, govulncheck, `go test
    -race`, the signature check and render of the pinned data, and
    `site_markup.py` over the pages. (`scripts/ci/drumcharts-check.sh`)
13. `scripts/charts-check.sh` SHALL compare the live site with the
    current release of each chart: the songs on drum-charts' `main`, one
    page image per PDF page, the PDF's and the listed MP3's SHA-256, the
    release link, and `404` for every other MP3; a stale `audio.json`
    entry SHALL be a `WARN` line, not a failure. (run by hand,
    [docs/drum-charts.md](../../../docs/drum-charts.md#the-live-check))
14. `charts.nedsi.io` SHALL be in the pentest scope and probed as app
    `charts` with the 99.5% SLO. (`scripts/pentest-scope-check.sh`;
    `platform/blackbox-exporter/probes/probes.yaml`,
    `tests/prometheus/slo_test.yaml`)
15. THE home page SHALL carry a short intro with a link to the legend,
    the attribution "the songs belong to their authors" and a link to the
    source repository, and no licence (it stays in drum-charts).
    (`home.intro` and `home.credits` in `drumcharts/internal/site/i18n.go`;
    the golden tree)
16. THE pages SHALL read without horizontal scrolling from 320 px wide
    and allow zooming (no `maximum-scale` or `user-scalable` in the
    viewport). THE home grid SHALL show two cards per row at 320 and
    390 px and six at 1920x1080, no title or artist cut off, each card
    with a visible keyboard focus outline and nothing else focusable
    inside it. A song page SHALL show two sheets side by side from `60rem`
    wide and one column below. (the golden tree fixes the viewport, the
    markup and `charts.css`; `scripts/ci/layout-check.sh` checks the
    shared layout of the charts home and a song page at 1920x1080 and
    390x844; no check counts the columns or measures 320 px)

### Requirement 2: The public dashboard

**User story:** As the operator, I want the dashboard's public part to know
nothing and reach nothing, and its image to be traceable to a reviewed
commit, so a flaw in it exposes no internal service or credential.

#### Acceptance criteria

1. THE web role SHALL run with no ServiceAccount token, no Secret and no
   Kubernetes right; its ingress SHALL be the shared Gateway, the PostSync
   smoke Job and `o11y-loadgen` on 8080, the collector on 9465 and
   Prometheus on 9464, and its only egress OTLP to `otel-fanout` on 4318.
   (`infrastructure/network-policies/56-homelab-dashboard.yaml`, enforced
   by `90-enforcement.yaml`; `automountServiceAccountToken: false` in
   `apps/homelab-dashboard/web.yaml`)
2. THE collector SHALL have no route from the Gateway, no Service and no
   listener but its metrics port 9464, no ServiceAccount token, and egress
   only to the Prometheus Service on 9090, the web pods' 9465, `world` on
   443 (GitHub and the Scorecard API) and `otel-fanout` on 4318. (the same
   policy file; `apps/homelab-dashboard/collector.yaml`)
3. THE collector SHALL pass the web role nothing but the snapshot, signed
   with Ed25519. WHEN a push arrives, THE web role SHALL keep it only if it
   is at most 64 KiB of JSON, verifies against one of the public keys of
   ConfigMap `homelab-dashboard-push-pubkey`, has a `generated_at` newer
   than the current snapshot's, at most 5 minutes old and at most 1 minute
   ahead, and passes the schema and `Validate`; otherwise it SHALL answer
   `413`, `400`, `401`, `409` or `400` and keep the last good snapshot.
   (`TestPushChecks`, `TestPushNewerReplacesAndKeyRotation` in
   `dashboard/internal/web/`)
4. THE public port SHALL answer `405` to any method but `GET` and `HEAD`;
   to `GET` and `HEAD` it SHALL serve `/`, `/fr/`, `/snapshot.json`, the
   stylesheet, `/theme.css` and `/set-theme/<theme><path>`, and answer
   `404` on any other path, each with the security headers and the CSP of
   the other sites, set by the server and by the HTTPRoute.
   (`TestHeadersOnEveryResponse`, `internal/web/testdata/headers.golden`;
   `tests/test_security_controls.py` keeps both CSPs equal; the PostSync
   smoke)
5. THE access log SHALL keep time, method, path, status, bytes and
   duration, and no client address, user agent, referrer or query string.
   (`TestAccessLog`)
6. THE page SHALL be rendered by `html/template` on every request, with no
   JavaScript, inline style, form, iframe, web font or third-party
   resource; every chart SHALL be inline SVG built from numbers.
   (`TestChartMarkup`; `tests/test_site_markup.py` over every
   `internal/web/testdata/*.golden.html`)
7. EVERY pull request that touches `dashboard/` SHALL run the `dashboard`
   job: `go mod verify`, `go mod tidy -diff`, golangci-lint with the Google
   Go Style Guide configuration, `go vet`, govulncheck, `go test -race`
   with the golden pages, `go build`, and the builder image's Go version
   against `go.mod`; any finding fails `ci`. (`scripts/ci/dashboard-check.sh`,
   `dashboard/.golangci.yaml`)
8. THE same job SHALL render the page in a pinned `chrome-headless-shell`
   at 390, 1024, 1440, 1920 and 2560 px, dark, light and French, and fail
   on a browser error, a CSP violation, a failed load or a card off the
   column grid; the screenshots SHALL be attached to the run.
   (`scripts/ci/dashboard-screenshots.sh`, `internal/tools/gridcheck`)
9. A merge to `main` that touches `dashboard/` SHALL build one distroless,
   non-root image for `linux/arm64` and `linux/amd64` with an SBOM and a
   SLSA v1 provenance from GitHub artifact attestations, check that the
   provenance names `dashboard-publish.yaml` on `main` and a GitHub-hosted
   runner, sign it keyless with cosign and only then tag it `main`.
   (`.github/workflows/dashboard-publish.yaml`; `site-publish.yaml` does the
   same for `homelab-site`)
10. THE cluster SHALL run the image by digest, deployed by a Renovate
    pull request, and Kyverno's `verify-own-images` SHALL check, in Audit,
    each first-party image's signature and provenance against its own
    publishing workflow on `main`. (`tests/test_security_controls.py`:
    one attestor and one validation per `ci/image-signers.yaml` entry;
    `tests/test_ksm_policyreport.py`)
11. THE binary SHALL report its commit with `version`, in its first log
    line and in `homelab_dashboard_build_info`. (the publish smoke runs
    `version` on both platforms)
12. BOTH roles SHALL expose Prometheus metrics on 9464 whose labels never
    carry a request path, and `HomelabDashboardSnapshotStale` SHALL page
    (`action: human`) when the snapshot served is older than 48 hours, with
    its runbook. (`TestNoLabelFromPath`;
    `tests/prometheus/homelab_dashboard_test.yaml`)
13. THE dashboard SHALL be served at `https://homelab.nedsi.io/` through
    the shared Gateway with its own HTTPRoute and certificate, DNS only;
    `http://` and `https://blog.nedsi.io/homelab/<path>` SHALL answer `301`
    to it; the host SHALL be in the pentest scope and probed as app
    `homelab` with the 99.5% SLO. (`scripts/ci/site-serve-check.sh`;
    `scripts/pentest-scope-check.sh`;
    `platform/blackbox-exporter/probes/probes.yaml`,
    `tests/prometheus/slo_test.yaml`)

### Requirement 3: The public dashboard's figures

**User story:** As a reader, I want to see at a glance that the homelab
runs, how it is delivered and how it defends itself, without learning
anything that helps an attacker or shows who is home.

#### Acceptance criteria

1. THE snapshot SHALL validate against the embedded JSON Schema of
   `schema_version` 15 (`additionalProperties: false` at every level) and
   `Validate`, in the collector before every push and in the web role on
   every push. (`TestValidateAcceptsFixture`, `TestValidateRefuses`,
   `FuzzValidate`)
2. THE shown apps, certificates, security signals, first-party images and
   Scorecard checks SHALL be compiled lists in
   `dashboard/internal/snapshot/shown.go`; the download and indexer
   tooling and the request app SHALL never be queried, written or
   rendered. (`TestShownAppsAreNotHidden`, `TestShownCertsAreNotHidden`,
   `TestHidden`; `TestPushChecks` refuses an app or a certificate outside
   the lists)
3. EVERY cluster figure SHALL be per node, for the NAS, for the Gateway as
   a whole or summed in PromQL, and the database figures label-free
   aggregates of PrometheusRule `homelab-databases`; NO figure SHALL name a
   namespace, a pod, a volume, a database or an app outside the shown apps.
   (`TestNoNamesInSnapshot`, `TestNoFreeText`, `TestDatabasesNumbersOnly`,
   `TestDatabasesNameNothing`)
4. EVERY block SHALL be refreshed each 60 s cycle, the project block every
   15 minutes with the GitHub token and hourly without, the Scorecard
   result hourly; WHEN a block's `as_of` is more than 5 minutes older than
   `generated_at` (60 for the project), THE card SHALL say from when, and
   with no snapshot the page SHALL say "No figures yet".
   (`TestProjectCadence`, `TestBlockStaleness`, `TestPageStates`)
5. EVERY time window SHALL be rolling and end now, and its small text SHALL
   say "rolling"; the daily bars SHALL be Zurich days from midnight to
   midnight, today's from midnight to now. (`TestRollingWindows`,
   `TestTodayWindow`, `TestDays`, `dashboard/internal/collector/windows_test.go`)
6. THE page SHALL show, in order, the intro, Availability, Cluster, the
   project card, Supply chain, Security, Certificates and "Coming later",
   with every figure from the Cluster card down as a stat tile.
   (`TestSectionOrder`, `TestStatTiles`)
7. THE Platform card and one card per shown app SHALL show the current
   state, the rolling 30 days against 99.5%, the error budget left and 30
   daily bars; WHEN an app has fewer than 30 days of data, its figure SHALL
   read "since <first day>" in the neutral colour, with no status word and
   no budget. (`TestPlatformBlock`, `TestProbeDownSameCycle`,
   `TestSinceCardsAreNeutral`)
8. EVERY percentage SHALL be kept at full precision in the snapshot and
   rounded once, to two decimals, half to even, when the page prints it;
   statuses SHALL read the raw values. (`TestPercent`, `TestRounding`,
   `TestPercentagesTwoDecimals`, `TestValidateFullPrecision`)
9. EVERY status SHALL come from one function of
   `dashboard/internal/web/status.go`, whose thresholds are those of the
   alert where one exists, with its word next to its colour, and every text
   and status colour SHALL reach 4.5:1 on both the card and the tile
   background. (`TestStatusRules`, `TestClusterRules`, `TestCertificateRule`,
   `TestContrast`)
10. THE project card SHALL show the four DORA metrics over the rolling 30
    days with their band from DORA's 2023 report, the overall level (the
    lowest band), the rework rate with its counts and no band, Renovate's
    share, the median `ci` run and the last five `ci` runs on `main`, each
    defined so that it can be recounted from GitHub and the `action: human`
    alerts. (`TestDORABands`, `TestRework`, `TestIncidentsStartInWindow`;
    `scripts/dashboard-dora-check.sh --compare`)
11. THE security card SHALL show the compiled signals, each one PromQL sum
    over the whole cluster with its count over the rolling 24 h and 7 days,
    its share where it has a denominator and 28 six-hour bars, and no
    address, path, route, user, rule or alert name; no text on the page
    SHALL say "observe mode". A signal SHALL be expected-zero or background
    and never `bad`. Public probes SHALL expect only `2xx` or `3xx`, so our
    own traffic adds no `4xx`. (`TestSignalQueries`, `TestSecurityRules`,
    `TestSparkBars`, `TestRollingWindows`; repo-policy `public-probe-codes`)
12. THE Supply chain section SHALL show "Build L2" for each first-party
    image only while Kyverno has verified its provenance, and the
    repository's OpenSSF Scorecard score with every check in name order, its
    score coloured like the total, Scorecard's reason and the compiled notes;
    the Vulnerabilities check SHALL show the applicable findings of our own
    scan. (`TestImageTiles`, `TestSupplyChain`, `TestScorecardTiles`,
    `TestVulnerabilitiesCheck`, `TestScorecardDropsChecks`)
13. THE Cluster card SHALL have a "Databases and backups" group: for
    PostgreSQL the databases seen and up, WAL archiving, base backups,
    point-in-time recovery, restore tests and backup freshness; for the
    other engines the SQLite apps and their backups, Valkey and Redis, and
    ClickHouse, the last two marked not backed up. Each status SHALL turn
    where its CNPG, backup-verify or backup-freshness alert fires, and a
    scrape gap under 10 minutes SHALL change none. (`TestDatabaseRules`,
    `TestDatabaseTiles`, `TestEngineTiles`;
    `tests/prometheus/databases_test.yaml` in the `promtool` job)
14. EVERY string SHALL exist in English at `/` and in French at `/fr/`,
    with French number and date formats. (`TestCatalogue`,
    `TestFrenchFormats`, `TestLanguages`)
