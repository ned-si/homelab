# Drum charts

`https://charts.nedsi.io/` shows every drum chart of
[`ned-si/drum-charts`](https://github.com/ned-si/drum-charts): one page per
song with its PDF pages as SVG images, and a link that downloads the PDF.
A song whose MP3 plays the whole chart also gets a player and an MP3
download ([Audio](#audio)). The pages are static HTML rendered by the Go generator in
[`drumcharts/`](../drumcharts/) into the `homelab-site` image, and served by
the `website` nginx pod like the tech radar. What the site must do, each
rule with its check, is Requirement 1 of the area spec
[first-party-sites](../.kiro/specs/first-party-sites/requirements.md#requirement-1-the-drum-charts-site);
the decisions are under [Why it is like this](#why-it-is-like-this).

The French pages are the same tree under `/fr/`, sharing the page images
and PDFs, with their words in the `fr` catalogue of
[`drumcharts/internal/site/i18n.go`](../drumcharts/internal/site/i18n.go).
A new French string goes to the operator before it is published, and
follows the
[translation conventions](website.md#translation-conventions).

## How a chart reaches the site

Each chart (every song and the legend) has its own releases,
`<slug>-<yyyy-mm-dd>-<sha7>`, named after its version commit: the newest
commit on `main` that changed `songs/<slug>.ly` (or `legend.ly`) or
`lib/`. A merge that changes one song publishes one release; a `lib/`
change publishes all of them. The `charts-<date>-<sha7>` releases are the
legacy ones from before per-song releases; nothing reads them.

A merge to `main` in drum-charts that changes the site data reaches the
site in two automerged Renovate hops, within hours. No step waits for a
person and no token crosses the repositories.

| Step | Where | What happens |
| --- | --- | --- |
| 1 | drum-charts, `build` workflow, `charts` job | `scripts/release-plan.py` computes each chart's version tag from git and lists the charts with no release under it; only those are engraved. The other charts' PDFs and MP3s are downloaded from their current releases, and `scripts/site-data.py` writes the site data (a manifest, schema 2, with each chart's tag and commit; the PDFs; one SVG per PDF page; each song's MP3) |
| 2 | `release` job, `main` only | Publishes one release per chart built, with its PDF and MP3, each marked Latest |
| 3 | `site-data` job, `main` only | Checks each PDF and MP3 against its release's asset. When the files equal those of `:main` it pushes nothing (`the site data equals :main; nothing published`), so a README-only merge stops here. Otherwise it pushes `ghcr.io/ned-si/drum-charts:<sha>`, signs it with cosign, then moves `:main` to it if the run is for the head of `main` |
| 4 | homelab, Renovate | Opens the `drum-charts` digest pull request on [`drumcharts/source.yaml`](../drumcharts/source.yaml) (`chore(deps): update ned-si/drum-charts to <sha7>`); the `drumcharts` CI job verifies, extracts and renders the new data; automerge on green `ci` |
| 5 | `site-publish` workflow | `scripts/ci/drumcharts-data.sh` verifies the signature and extracts the data, `drumcharts render -audio drumcharts/audio.json` writes `site/charts-public/` (the MP3s of the listed songs under `audio/`), the `homelab-site` image is built, signed and smoke-tested, every `/audio/*.mp3` in it included |
| 6 | Renovate | The `homelab-site` digest pull request on `apps/website/deployment.yaml`, automerged on green `ci` |
| 7 | Argo CD | The `website` app rolls; its PostSync smoke checks `charts.nedsi.io` through the Gateway (its CSP with `media-src 'self'`, the other hosts' without), and a failure reverts the merge |

The pin pull request merges through the `renovate-next` train, with the
workflow's `GITHUB_TOKEN`, so its merge fires no `push`: the `due` job of
`site-publish` catches it up ([website.md](website.md#publishing)). The
blackbox probe `https://charts.nedsi.io/` feeds the `charts` SLO
([sre.md](sre.md)). The host, certificate and listeners are in
[networking.md](networking.md#nedsiio); the layout and palette copies in
website.md ([Shared layout](website.md#shared-layout),
[Palette](website.md#palette)).

## The pin

[`drumcharts/source.yaml`](../drumcharts/source.yaml) holds one line that
the existing `image:` regex manager of Renovate reads:

```yaml
# renovate: datasource=docker depName=ghcr.io/ned-si/drum-charts
image: ghcr.io/ned-si/drum-charts:main@sha256:<index digest>
```

The Renovate rule "Deploy each new drum-charts data image at once" in
`.github/renovate.json5` gives each new digest of `:main` its own pull
request, automerged on green `ci` with no release age.

`scripts/ci/drumcharts-data.sh <out dir>` is the only reader of the pin,
in CI and in `site-publish`:

1. The `image:` line must match
   `^ghcr\.io/ned-si/drum-charts:main@sha256:[0-9a-f]{64}$`, else exit 1
   with `drumcharts/source.yaml: not a pinned drum-charts image`.
2. `cosign verify` with the issuer
   `https://token.actions.githubusercontent.com` and the identity
   `https://github.com/ned-si/drum-charts/.github/workflows/build.yaml@refs/heads/main`.
   `DRUMCHARTS_IDENTITY` overrides it for the negative test in
   `drumcharts-check.sh` only. A failure exits 1 with cosign's message.
3. `docker create --platform linux/amd64`, `docker cp <id>:/charts/.`,
   `docker rm` in a trap. No container runs; a missing `/charts` exits 1.

The data image holds the site data under `/charts/` and nothing else
(`FROM scratch`), for `linux/amd64` and `linux/arm64`. Its GHCR package
must be public ([When it lags](#when-it-lags)).

## The manifest

`charts.json`, schema 2, written by drum-charts' `scripts/site-data.py`:

```json
{
  "legend": {"commit": "<40 hex>", "pages": 1, "release": "legend-2026-11-20-fe3a366"},
  "schema": 2,
  "songs": [
    {"artist": "Tool", "commit": "<40 hex>", "pages": 3, "release": "tool-schism-2026-11-26-5387aa2", "slug": "tool-schism", "title": "Schism"}
  ]
}
```

The artist is the `title` of the song's `\header`, the title its
`subtitle`; `pages` comes from `pdfinfo`. `schema` changes only with a
change of the contract, in both repositories. A schema change lands in
drum-charts first; here the generator and the pin then move together in
one pull request, so `ci` checks the new generator on the new data.

The generator ([`manifest.go`](../drumcharts/internal/site/manifest.go),
[`svg.go`](../drumcharts/internal/site/svg.go)) validates the data before
it renders anything. drum-charts checks the same header and SVG rules
earlier, so a mistake shows on its own pull request first.

| Input | Rule |
| --- | --- |
| `charts.json` | A regular file of at most 1 MiB, valid UTF-8, one JSON object decoded strictly (unknown keys and trailing data refused) |
| `schema` | `2` |
| `release` (songs and legend) | `<slug>-` then `<yyyy-mm-dd>-<7 hex>`, a valid date (`legend-...` for the legend) |
| `commit` | 40 lower-case hex, starting with the release's 7 hex |
| `songs` | 1 to 200 |
| `slug` | `^[a-z0-9]+(-[a-z0-9]+)*$`, at most 80 characters, unique, not a site path (`fr`, `pdf`, `pages`, `audio`, `legend`, `set-theme`) |
| `artist`, `title` | 1 to 100 characters, no leading or trailing space, no control character, no U+2028 or U+2029 |
| `pages` | 1 to 3 (songs and legend) |
| The directory | Regular files only, exactly `charts.json`, `legend.pdf`, `legend-<1..n>.svg`, and per song `<slug>.pdf`, `<slug>-<1..pages>.svg` and an optional `<slug>.mp3`. Anything else, `legend.mp3` included, is `not part of the site data` |
| A PDF | Starts with `%PDF-`, at most 4 MiB |
| An MP3 | 1 byte to 16 MiB, starting with `ID3` or an MPEG frame sync |
| A page image | At most 4 MiB. Elements `svg`, `defs`, `g`, `path`, `use`, `rect`, `clipPath` only, presentation attributes only (no `style`, no event handler), `href` and `xlink:href` only to `#<id>`, `url(...)` only `url(#<id>)`; no `<!DOCTYPE>`, no processing instruction but the XML declaration, no text. Read with `encoding/xml` in strict mode, so no external entity loads. The root `viewBox` is `0 0 <w> <h>`, both above 0 and at most 10000; the `<img>` gets them rounded to integers (595 and 842 for A4) |
| All files | At most 128 MiB together |

Each broken rule is one `<file>: <rule>` line; the generator exits 1. It
renders into a temporary directory next to `-out` (which must not exist)
and renames it only when everything succeeded, with directories 0755 and
files 0644 whatever the umask, since nginx runs as uid 101 over
root-owned files.

## Serving

`drumcharts render` writes, and `site/Dockerfile` copies to
`/usr/share/nginx/charts/`:

| Path | What |
| --- | --- |
| `index.html` | The home page: one card per song, ordered by artist then title, case-insensitive |
| `<slug>/index.html`, `legend/index.html` | A song page; the legend page |
| `pages/<slug>-<n>.svg`, `.svg.gz` | The page images as validated, and gzipped (level 9, no name, no time, so the bytes are deterministic) |
| `pdf/<slug>.pdf` | The PDFs |
| `audio/<slug>.mp3` | The MP3s of the songs with audio ([Audio](#audio)) |
| `charts.css`, `layout.css`, `theme-dark.css`, `theme-light.css` | Stylesheets; nginx serves one palette as `/theme.css` |
| `fr/...` | The French pages |

The `charts.nedsi.io` server in
[`apps/website/nginx.conf`](../apps/website/nginx.conf):

- Only `GET` and `HEAD`; anything else answers `405`. Unknown paths
  answer `404`.
- `location /`: `try_files $uri $uri/ =404`, `Cache-Control: public,
  max-age=300`. The MP3s fall under it: the image's `mime.types` gives
  `audio/mpeg`, and nginx answers byte ranges (`206`), which Safari needs
  to play.
- `location /pages/`: `gzip_static` and `gzip_vary`, so a page image
  goes out as its `.svg.gz` (about 70 KiB instead of 0.6 MiB).
- `location /pdf/`: `Content-Disposition: attachment`.
- Port 8081 answers `301` to `https://charts.nedsi.io<path>`.

At the Gateway: the certificate `charts-nedsi-io` (namespace `gateway`,
secret `charts-nedsi-io-tls`), the listeners `https-nedsi-charts` and
`http-nedsi-charts`, the HTTPRoute `website-charts` on 443 and the shared
`website-http` on 80. `website-charts` in
[`apps/website/httproute.yaml`](../apps/website/httproute.yaml) sends the
headers of the `website` route, with `media-src 'self'` added to the CSP
([website.md](website.md#security-headers)). external-dns creates the A
record from it.

## Audio

Every song release holds an MP3 of the drum part, rendered from the
chart's MIDI, and the site data carries them all. Many charts write a
repeated part as text ("Verse - only 2x", "Chorus - same than the last
one") instead of notes, so their MIDI, and the MP3, skips that part. A
song gets the player (`<audio controls preload="none">`, nothing loads
before play) and an MP3 download only when its audio was audited
complete ([The audit](#the-audit)).

### The audio list

[`drumcharts/audio.json`](../drumcharts/audio.json) lists the songs with
complete audio, each with the release tag that was audited:

```json
{"schema": 1, "complete": {"tool-schism": "tool-schism-2026-11-26-5387aa2"}}
```

The generator gives a song the player when its slug is a key of
`complete`, the value is the song's current release tag, and the data
holds its MP3. Only those MP3s are copied into the image, at
`/audio/<slug>.mp3`; every other `/audio/` path answers `404`. Today
every song is listed.

The file is a regular file of at most 64 KiB, decoded strictly: `schema`
`1`, `complete` an object of at most 200 entries, each key a valid slug
and each value `<key>-<yyyy-mm-dd>-<7 hex>`. A malformed file fails `ci`.

A listed song whose release changes (its chart or `lib/` changed) loses
the player at the next deploy, without failing any build. The render
prints `drumcharts: audio.json: <slug>: release is <tag>, audited <tag>;
no player` (or `no <slug>.mp3 in the data`, or `not in the manifest`),
and `scripts/charts-check.sh` prints a `WARN` line for it.

To give a song its player back, or a first one after its chart is
written out:

1. Audit its current release ([The audit](#the-audit)).
2. Open a pull request that sets the song's new tag in
   `drumcharts/audio.json`. Its merge runs `site-publish` and deploys
   through the `homelab-site` digest pull request.

### The audit

A song's audio is complete when the bars its MIDI plays equal the bars
its chart asks for:

- Played bars: from the MIDI that drum-charts' `make midi` builds
  (`lib/audio.ly`, `\unfoldRepeats`, so volta, unfold and percent repeats
  all play), counted from the end tick and the time-signature map. A bar
  of any metre (2/4, 5/8, 12/8) counts as one.
- Charted bars: the played bars, plus every section the chart names only
  as text between its scores (the `\markuplist` lines such as "Chorus",
  "Break - 16x"), each counted as the played length of that section
  scaled to the stated count or subset. Every "N×" label in a score is
  compared with its `\repeat volta N`.
- Cross-check: the MP3's length (`ffprobe` on the release asset) against
  the charted bars at each section's tempo. An MP3 runs 2 to 10 s past
  its MIDI while the last notes ring out.

## Checks

| Check | Where | What it covers |
| --- | --- | --- |
| [`scripts/ci/drumcharts-check.sh`](../scripts/ci/drumcharts-check.sh) | The `drumcharts` job of `ci`, when a pull request touches `drumcharts/`, `dashboard/go.mod`, `site/assets/css/`, `scripts/ci/drumcharts*`, `scripts/ci/site_markup*`, `ci.yaml` or `site-publish.yaml` | The `go` line equals `dashboard/go.mod`'s; `drumcharts-data.sh` on the pin, and a failure with another signer identity; `go mod verify`, `go mod tidy -diff`, golangci-lint (`dashboard/.golangci.yaml`), `go vet`, govulncheck; `go test -race` (validation, the SVG allow-list over the real page images, the audio list, the catalogue, the golden tree byte for byte with its file modes); `drumcharts render` of the pinned data; `site_markup.py` over it |
| `scripts/ci/site-serve-check.sh` | `site` job | The golden tree mounted at `/usr/share/nginx/charts`: the pages in both languages `200`; the PDF's type and `attachment`; the SVG's type, `gzip` and `Vary`; the listed fixture MP3 `200 audio/mpeg` and `206` on a range, the unlisted one `404`; `404`, `405`, the `301` on port 8081; the theme cases |
| `scripts/ci/layout-check.sh` | `site` job | The charts home and a two-page song page, English and French, against the other public pages |
| `tests/test_site_markup.py`, `tests/test_security_controls.py` | `tests` job | The charts media rule; `test_charts_route_headers_match_website` |
| `site-publish` image smoke | Before the push, real data | `/`, `/legend/`, `/pdf/legend.pdf` `200`; `attachment`; a gzipped page image; `POST /` `405`; every `/audio/*.mp3` in the image `200 audio/mpeg`, `206` on a range, its song page holding the player; `/audio/legend.mp3` `404` |
| PostSync smoke ([`apps/website/kustomization.yaml`](../apps/website/kustomization.yaml)) | After every sync | Waits for the certificate; `/` with the headers, `/fr/`, `/pdf/legend.pdf` with `attachment`, `/pages/legend-1.svg`; `media-src 'self'` in the CSP of `charts.nedsi.io` and none on `nedsi.io` and `blog.nedsi.io`; `404` for an unknown MP3 and path, `405`, the `301`; the theme loop |
| [`scripts/charts-check.sh`](../scripts/charts-check.sh) | By hand | [The live check](#the-live-check) |
| Blackbox probe | Always | `probe_success{app="charts"}`, the `charts` SLO |

The legend is the fixed sample in the smoke tests because every release
has it; a song can be renamed or removed.

## The live check

```sh
scripts/charts-check.sh
```

Needs `gh`, `jq`, `curl`, `pdfinfo` and `shasum`; run it from an
up-to-date `main`, since it reads `drumcharts/audio.json` from the
checkout. It compares the site with the current release of each chart,
the newest published `<slug>-<date>-<sha7>` release (only runs for the
head of `main` publish, so creation order is version order): the song
pages linked from `/` are the `songs/*.ly` on `main`; per chart, one page
image per PDF page answering `200 image/svg+xml`, the page links its
release, and `/pdf/<slug>.pdf` has the SHA-256 of the release's asset. A
song listed at its current tag has the player and the MP3 link on its
English and French pages, and `/audio/<slug>.mp3` answers `200
audio/mpeg` with the SHA-256 of the release's MP3 and `206` on a range;
any other chart has no `<audio>` and no `.mp3` link, and its MP3 answers
`404` at `/audio/`, `/pdf/` and `/`. Expected: `ok   /legend/ (<n>
pages, <tag>, no audio)`, one `ok   /<slug>/ (<n> pages, <tag>, audio)`
or `(..., no audio)` line per song, then `charts-check:
https://charts.nedsi.io matches the current release of each of <n>
charts, <k> with audio`, exit 0. A `WARN <slug>: drumcharts/audio.json
has <old>, the release is <tag>` line names a stale entry ([Audio](#audio));
it does not fail the check. A `FAIL` line names the first difference,
such as `FAIL <slug>: no song release`. Shortly after a drum-charts merge a
difference is normal: the site lags until both Renovate pull requests have
deployed.

To see where it is stuck, compare the pin with `:main`:

```sh
git fetch origin && git show origin/main:drumcharts/source.yaml | grep '^image:'
docker buildx imagetools inspect ghcr.io/ned-si/drum-charts:main | grep '^Digest'
```

Same digest: the pin is current, so look at `site-publish` and the
`homelab-site` pull request. Different: look at the drum-charts pull
request below.

## When it lags

- `:main` did not move (the `release` or `site-data` job failed, or a
  rerun of an older run cancelled the newest run's pending `release` job).
  Rerun the failed jobs of the newest `main` run; it is idempotent: the
  version tags come from git, so it publishes only the releases still
  missing (reusing a draft a failed run left), and pushes and moves `:main`
  only when the site data differs from it.

  ```sh
  gh run list --repo ned-si/drum-charts --workflow build.yaml --branch main --limit 1 \
    --json databaseId,headSha,conclusion
  gh run rerun <databaseId> --repo ned-si/drum-charts
  ```

  A run that is not for the head of `main` succeeds with the notice
  `not the head of main; nothing published`; a run whose site data equals
  `:main` with `the site data equals :main; nothing published`. Neither is
  an error. Never rerun a `main` run from before the per-song releases: it
  runs the old workflow, which publishes a `charts-*` release.
- The pin pull request is red. Read the failing `drumcharts` step: a
  network error in `drumcharts-data.sh` gets one `gh run rerun --failed`;
  a signature, validation or render error is fixed in drum-charts, and its
  next merge updates the same pull request. The site keeps the previous
  data meanwhile.
- `drumcharts-data.sh` fails with `unauthorized`: the GHCR package
  `ghcr.io/ned-si/drum-charts` is private. Set it to public once in the
  package settings on GitHub; the REST API cannot change it.
- `site-publish` failed or the `homelab-site` pull request is red: as for
  any blog change ([website.md](website.md)).

## Why it is like this

- A signed data image, not release assets: Renovate can follow a digest,
  but it cannot gather the current release of every chart. The image is
  pinned in git and verified before use. Rejected: a pod that downloads the release
  (egress from the website pod, a site that changes without a commit);
  drum-charts dispatching a workflow or opening a pull request here (a
  token with write access to this repository).
- Rendered into the `homelab-site` image, not a ConfigMap or an app of its
  own: the PDFs exceed a ConfigMap's 1 MiB, and a second web server would
  bring its own image, signer identity and policies.
- The generator validates everything although drum-charts checks first:
  the data crosses a repository boundary, and the generator is the last
  step before publishing. Go, standard library only, like the tech radar;
  that is also why `audio.json` is JSON, not YAML.
- The MP3 from the data image, same origin, not a link to the release
  asset: the CSP gains only `media-src 'self'`, no reader's request goes
  to GitHub, the `download` attribute works, and the bytes are checked
  against the release like the PDFs.
- Audio only for audited songs, keyed by release tag: an MP3 that skips a
  third of the song misleads a drummer practising with it, completeness
  cannot be parsed from the charts' free-form text, and any chart edit
  drops the claim until someone audits again. Rejected: a marker in the
  chart (it survives an edit that breaks completeness) and the slug
  without a tag (same problem).
- A stale audio entry warns instead of failing: a red pin pull request
  would hold every chart update until someone audits again.
- Its own HTTPRoute for `charts.nedsi.io`: Gateway API sets headers per
  rule, and a rule cannot match a hostname. Rejected: `media-src 'self'`
  in the shared CSP (four hosts serve no media) and the CSP from nginx
  (the Gateway overwrites the header; two owners of one header).
- PDF pages as SVG through `<img>`: the only way to show a page on every
  phone without JavaScript, a frame or a CSP change. drum-charts renders
  them, because its CI already has poppler, and this repository keeps its
  rule that every tool is pinned by version and checksum. Rejected: PNG
  (blurry when zoomed, or large) and LilyPond's SVG backend (it needs web
  fonts).
- The home page as a grid of cards with the first page as thumbnail: the
  image is already in the data, validated and cached for the song page.
  Rejected: album covers (copyrighted, fetched from outside), a small PNG
  made in drum-charts (a data contract change) and one made here (a
  rasteriser outside the standard library). Title and artist sit under
  the thumbnail, not over it (no scrim over the notation), and the PDF
  link sits under the card, since a link cannot hold another link. The
  alt text is `First page of <title> by <artist>`, the operator's
  wording, although the link's name then holds the title and artist
  twice; an empty alt was rejected for dropping it. Two cards per row on
  a phone keep the thumbnails large enough to tell apart; six fill the
  72rem container at 1920 px.
- Sorted by artist, then title, from the header, never the slug: the
  charts are filed by artist, and file names abbreviate some artists.
- Rendered output not committed, unlike the radar: it follows binary data
  that changes with every release; CI renders the pinned data on every pull
  request that can change it.
- White sheets in both themes: the screen matches the PDF a reader
  downloads.
- One release per chart, tagged from git: a song change rebuilds and
  publishes that song only, and every run on a commit agrees on the tags,
  so a rerun publishes nothing twice. The git tag points at the head of
  `main` that published it, not the version commit: `GITHUB_TOKEN` cannot
  tag a commit whose workflows differ from `main`'s. Rejected: a GitHub
  App or a long-lived token with the `workflows` permission, a release
  index file committed by CI (a bot commit to `main` per release) and a
  rolling `<slug>-latest` release per song (15 more releases rewritten on
  every change).
- Each song release is marked Latest: otherwise the last legacy release
  would stay Latest and every `releases/latest` link would point at stale
  files. The legacy `charts-*` releases stay as they are, so saved links
  keep working.
- `:main` moves only for the head of `main`, and only when the site data
  changes: an older run finishing last cannot take the site back, and a
  README push rebuilds nothing.
- A renamed or removed song answers `404`, no redirect: renames are rare
  (a correction is an edit), and the old releases keep its history.
- A scheduled catch-up in `site-publish` instead of a token: merges made
  with `GITHUB_TOKEN` start no workflow, and a long-lived credential for
  the train was rejected.
