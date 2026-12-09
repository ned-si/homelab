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
