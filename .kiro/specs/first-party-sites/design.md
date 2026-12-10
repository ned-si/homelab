# Design: first-party-sites

## Overview

```mermaid
flowchart LR
  DC[ned-si/drum-charts: signed data image :main] -- Renovate pin --> SRC[drumcharts/source.yaml]
  SRC --> SP[site-publish: verify, render]
  HUGO[site/: Hugo] --> SP
  SP --> IMG[homelab-site image] -- Renovate digest --> WEB[website nginx pod]
  CM[landing and tech radar ConfigMaps] --> WEB
  DASH[dashboard/] --> DI[homelab-dashboard image] --> DA[homelab-dashboard app]
  PORT[portal/] --> PI[homelab-portal image] --> PA[portal app]
  WEB --> GW[shared Gateway: headers, CSP]
  DA --> GW
  PA --> GW
```

Static pages are rendered before deployment and served by one nginx pod;
the dashboard and the portal are Go servers of their own. Every image is
built and signed by a workflow here and deployed through a Renovate digest
pull request, so `main` holds the exact version of every site.

## Components

| Path | Role |
| --- | --- |
| `drumcharts/source.yaml`, `scripts/ci/drumcharts-data.sh` | The pin of the drum-charts data image; its signature check and extraction ([drum-charts.md](../../../docs/drum-charts.md#the-pin)) |
| `drumcharts/cmd/drumcharts/`, `drumcharts/internal/site/` | The generator: validation and the SVG allow-list (`manifest.go`, `svg.go`), the audio list (`audio.go`), the pages (`render.go`, `assets/`), the catalogue (`i18n.go`), the fixture and golden tree (`testdata/`) ([drum-charts.md](../../../docs/drum-charts.md#the-manifest)) |
| `drumcharts/audio.json` | The songs whose audio was audited complete, by release tag ([drum-charts.md](../../../docs/drum-charts.md#audio)) |
| `.github/workflows/site-publish.yaml`, `scripts/ci/publish-due.sh`, `site/Dockerfile` | Renders the charts into the `homelab-site` image, smoke-tests and signs it; the catch-up of `GITHUB_TOKEN` merges ([website.md](../../../docs/website.md#publishing)) |
| `apps/website/nginx.conf`, `apps/website/httproute.yaml` (`website-charts`), `infrastructure/gateway/` (`certificate-charts-nedsi.yaml`, the `*-nedsi-charts` listeners) | Serving `charts.nedsi.io` ([drum-charts.md](../../../docs/drum-charts.md#serving)) |
| `scripts/ci/drumcharts-check.sh`, `scripts/ci/site-serve-check.sh`, `scripts/ci/layout-check.sh`, `scripts/ci/site_markup.py`, the PostSync smoke in `apps/website/kustomization.yaml` | The checks ([drum-charts.md](../../../docs/drum-charts.md#checks)) |
| `scripts/charts-check.sh` | The live check against the current release of each chart ([drum-charts.md](../../../docs/drum-charts.md#the-live-check)) |
| `dashboard/internal/snapshot/` | `snapshot.json`: types, the embedded schema, `Validate`, the compiled lists of `shown.go` ([homelab-dashboard.md](../../../docs/homelab-dashboard.md#the-snapshot)) |
| `dashboard/internal/collector/` | The collector: Prometheus, GitHub and Scorecard reads, the signed push ([homelab-dashboard.md](../../../docs/homelab-dashboard.md#collector)) |
| `dashboard/internal/web/` | The web role: push receiver, routes, headers, the page, the status rules, the catalogue ([homelab-dashboard.md](../../../docs/homelab-dashboard.md#web)) |
| `apps/homelab-dashboard/`, `infrastructure/network-policies/56-homelab-dashboard.yaml` | Both Deployments, the Services, the HTTPRoute, the public key, the policies ([homelab-dashboard.md](../../../docs/homelab-dashboard.md#kubernetes)) |
| `platform/kube-prometheus-stack/routes/databases.yaml`, `homelab-dashboard-alerts.yaml` | The label-free database aggregates and the stale alert ([homelab-dashboard.md](../../../docs/homelab-dashboard.md#recording-rules), [Metrics](../../../docs/homelab-dashboard.md#metrics)) |
| `.github/workflows/dashboard-publish.yaml`, `scripts/ci/dashboard-check.sh`, `scripts/ci/dashboard-screenshots.sh`, `scripts/dashboard-dora-check.sh` | Publishing, the `dashboard` job, the screenshot step, the DORA recount ([homelab-dashboard.md](../../../docs/homelab-dashboard.md#build-release-and-verify)) |
| `site/assets/css/theme-dark.css`, `theme-light.css`, `syntax.css`, their copies (`task site:layout-sync`) | The palette, the syntax colours ([website.md](../../../docs/website.md#palette)) |
| `apps/website/nginx.conf` (maps), `apps/website/theme.conf`, `dashboard/internal/web/public.go` | `/theme.css` and `/set-theme/` on every `nedsi.io` host ([website.md](../../../docs/website.md#how-the-theme-is-served)) |
| `site/hugo.toml`, `site/i18n/`, `site/layouts/`, `scripts/site.sh`; the catalogues in `dashboard/`, `techradar/`, `drumcharts/` | English and French ([website.md](../../../docs/website.md#languages)) |
| `scripts/ci/site_contrast.py`, `scripts/ci/site_markup.py`, `scripts/ci/site-check.sh` | Contrast, markup, translations, copies ([website.md](../../../docs/website.md#contrast)) |
| `portal/`, `apps/portal/`, `infrastructure/network-policies/57-portal.yaml`, `infrastructure/gateway/certificate-lilalala-apex.yaml` | The household portal, its gate, policies and apex ([portal.md](../../../docs/portal.md#how-it-works)) |
| `.github/workflows/portal-publish.yaml`, `scripts/ci/portal-check.sh` | The portal's `portal` job and publishing ([portal.md](../../../docs/portal.md#build-release-and-verify)) |

## Decisions

| Decision | Where |
| --- | --- |
| A signed data image pinned by digest, rendered into `homelab-site`; strict validation here; same-origin MP3s for audited songs only, keyed by release tag; its own route for `media-src`; SVG pages through `<img>`; cards with first-page thumbnails; one release per chart tagged from git | [drum-charts.md, Why it is like this](../../../docs/drum-charts.md#why-it-is-like-this) |
| One copied layout file with a byte check; one palette; a stylesheet that varies by cookie, not HTML; one `light` cookie on `nedsi.io` with no banner; the language in the path; fallback stubs | [website.md, Why it is like this](../../../docs/website.md#why-it-is-like-this) |
| The dashboard as a Go app in two roles with a signed push; its own host; everything live and rolling; thresholds from the alerts; figures summed in PromQL; DORA from GitHub; SLSA Build L2 stated, verified by Kyverno | [homelab-dashboard.md, Why it is like this](../../../docs/homelab-dashboard.md#why-it-is-like-this), [decisions.md](../../../docs/decisions.md#the-public-dashboard-is-a-first-party-go-app) |
| The portal as its own module and image behind oauth2-proxy, trusting forwarded headers; the download apps absent from the catalogue; groups cross-checked with `access.conf`; counts from Prometheus; its own apex certificate and a DNS-only CNAME; no SLO | [portal.md, Why it is like this](../../../docs/portal.md#why-it-is-like-this) |

## Error handling

| Operation | Failure | What happens |
| --- | --- | --- |
| `drumcharts-data.sh` | Malformed pin, missing or foreign signature | Exit 1; the pin pull request stays red and unmerged, the site keeps its data |
| `drumcharts-data.sh` | Pull or Sigstore lookup fails | Transient: one `gh run rerun --failed` |
| `drumcharts render` | A validation rule, a malformed `audio.json`, a write error | Exit 1, one `<file>: <rule>` line each, no output; `ci` red, nothing deployed |
| `drumcharts render` | A stale `audio.json` entry | A warning on stderr; the song renders without audio; exit 0 |
| `site-publish` | Any step | Nothing pushed; the running site stays; the workflow-failure notification |
| PostSync smoke | Any case | Argo CD marks the sync failed and the automatic rollback reverts the merge, within its outage guard |
| Blackbox probe | `charts.nedsi.io` down | The `charts` SLO burn-rate alerts |
| Dashboard collector | A source fails | The block keeps its last value and the card says from when after 5 minutes (60 for the project); `homelab_dashboard_collect_errors_total{source}` ([homelab-dashboard.md](../../../docs/homelab-dashboard.md#error-handling)) |
| Dashboard web role | A push fails a check | Refused, the last good snapshot kept; `homelab_dashboard_push_rejected_total{reason}`; no accepted push for 48 h pages `HomelabDashboardSnapshotStale` |
| `dashboard-publish` | Build, smoke, provenance, signature | Nothing tagged `main`, nothing deployed; ntfy at low priority |
| `charts-check.sh` | Any difference | `FAIL <first difference>`, exit 1; a lag until both Renovate pull requests deploy is normal ([drum-charts.md](../../../docs/drum-charts.md#when-it-lags)) |
| Theme endpoint | Another theme, a bad path, a cross-site or prefetch request | `404`, or `303` without `Set-Cookie`; the page stays as it was ([website.md](../../../docs/website.md#how-the-theme-is-served)) |
| Portal | No identity headers, Prometheus down, a render error | No tiles; the last figures, hidden after 24 h; `500` for that request ([portal.md](../../../docs/portal.md#error-handling)) |
| Portal gate | Keycloak unreachable, bad config, gate down | The gate's `5xx`; crash-loop and rollback; the Gateway's `503` |
