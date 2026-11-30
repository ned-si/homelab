# Design: drum-charts-site-audio

## Overview

drum-charts already builds each song's MP3 and publishes it in the song's
release. Its `site-data` step gains one thing: it copies each song's MP3
into the site data next to the PDF, so the signed data image carries the
MP3s and `:main` moves. Nothing else in the drum-charts flow changes. In
this repository the generator accepts those MP3s, and a new file,
`drumcharts/audio.json`, lists the songs whose audio was audited complete,
each with the release tag that was audited. A song gets a native
`<audio controls preload="none">` player and an MP3 download on its
English and French pages only when the list names its current release
tag. Only those MP3s are copied into the `homelab-site` image, under
`/audio/<slug>.mp3`. Today that is `tool-schism` and
`trivium-until-the-world-goes-cold`
([requirements, The audit](requirements.md#the-audit)). `charts.nedsi.io`
moves to its own HTTPRoute, whose CSP adds `media-src 'self'`; the other
hosts keep theirs. The drum-charts merge doubles as the test of the
publish chain, whose gap of 2026-11-27 is explained and fixed under
[The publish chain](#the-publish-chain).

```
drum-charts push to main (task 2)
  -> charts: builds the changed charts, fetches the other charts' PDF and MP3
  -> site-data.py: PDFs, page images, MP3s, charts.json (schema 2, unchanged)
  -> site-data: PDF and MP3 digests equal the releases? -> :<sha>, :main
homelab
  -> Renovate pin pull request -> site-publish: render with drumcharts/audio.json
     (player and /audio/<slug>.mp3 for the listed songs only)
  -> homelab-site digest pull request -> Argo CD -> PostSync smoke
```

## Where the MP3 comes from

| Option | For | Against |
| --- | --- | --- |
| **The data image, served same-origin at `/audio/<slug>.mp3`** (chosen) | CSP gains only `media-src 'self'`; no third-party request, so public-website Requirement 4 and the privacy page stay true and drum-charts-site Requirement 4.1 ("no third-party resource") holds; the `download` attribute works (browsers ignore it across origins); `Cache-Control` and byte ranges are nginx's, set and tested here; the bytes are verified like the PDFs (digest against the release in drum-charts, SHA-256 live in `charts-check.sh`); the per-song flow already fetches each chart's current release assets, so the MP3 follows the same version as the PDF | A drum-charts change (a few lines in `site-data.py` and `build.yaml`); the data image grows from about 10 MiB to about 64 MiB (14 MP3s, 1.7 to 7.3 MB); `homelab-site` grows by about 14 MB (only the two complete MP3s) |
| A link to the release asset, `https://github.com/ned-si/drum-charts/releases/download/<tag>/<slug>.mp3` | No drum-charts change; the manifest already has each song's tag, so the link follows the per-song flow; no image growth | The CSP needs `media-src https://github.com` and the redirect target (`release-assets.githubusercontent.com`, which GitHub has renamed before; a rename breaks playback silently); every play sends the reader's address to GitHub, a third-party request the privacy page would have to name; `download` is ignored cross-origin; GitHub's caching and signed redirect URLs, not ours; the shared CSP of the `website` route would carry GitHub hosts for every host unless split anyway |

The MP3s are reproducible across builds (drum-charts-site design,
Workflow: the PDFs differ between runs, the MP3s do not), so they do not
change the "files equal `:main`" comparison of the per-song flow: `:main`
moves once when the MP3s first enter the data, then only when a song
changes.

## The audio list

`drumcharts/audio.json`, in this repository:

```json
{
  "schema": 1,
  "complete": {
    "tool-schism": "tool-schism-2026-11-26-5387aa2",
    "trivium-until-the-world-goes-cold": "trivium-until-the-world-goes-cold-2026-11-27-478e181"
  }
}
```

A song gets audio when all three hold: its slug is a key of `complete`,
the value equals the song's `release` in the manifest, and the data holds
`<slug>.mp3`. Otherwise it gets no player, no download and no file under
`/audio/`.

| Option | For | Against |
| --- | --- | --- |
| **A list here, keyed by slug with the audited release tag** (chosen) | No chart changes (the brief forbids it); the site's policy lives with the site; a one-line pull request adds or removes a song; a chart or `lib/` change gives a new tag, so a song is never assumed complete after an edit nobody audited | A re-audit and a pull request here after a chart is written out |
| A marker in the chart (`% audio: complete`) read by `site-data.py` | The author states it next to the notes | Changes two charts now, which republishes them; a marker survives an edit that breaks completeness |
| An automated completeness check in drum-charts | No list to keep | The text repeats are free-form `\markuplist` lines ("only 2 last bars", "same than the last one"); parsing them is not deterministic |
| Slug only, no tag | Simpler | A chart edit that adds a text repeat keeps the player on incomplete audio |

A stale entry (another tag, no MP3 in the data, a slug not in the
manifest) is not an error: the generator prints a warning and renders
that song without audio. Failing would turn every Renovate pin pull
request for an edited chart red until someone re-audits, which blocks
chart updates. `scripts/charts-check.sh` prints the stale entries, so the
operator sees them on demand. A malformed file is an error: it is edited
here, so its own pull request fails.

JSON, not YAML: the generator is standard library only. The meaning of
the file is in `docs/drum-charts.md` (JSON holds no comment).

### The follow-up's hook

The operator (2026-11-30) wants the list not hard-coded: a follow-up
writes out the 12 incomplete charts so their MIDI covers the whole song
while the printed chart stays the same (MIDI-only music behind LilyPond
tags, `\unfoldRepeats` in the `\midi` block), and a fixed chart should
get its player with no change here. Doing that in this spec is a big
change: a per-song field in `charts.json` changes the manifest contract
both repositories decode strictly (a schema bump, ordered across two
repositories), a marker in two charts now republishes them, and the
reviewed design and tests would be redone. So this spec keeps the static
list, and the follow-up replaces it:

- drum-charts: each song's `.ly` carries a marker (for example
  `% audio: complete`), set when its MIDI covers the chart;
  `site-data.py` writes it into `charts.json` as a per-song field
  (`"audio": true`, schema 3) and copies the MP3 only for those songs.
- This repository: the generator takes the flag from the manifest
  instead of `audio.json`; `Decide` reads `c.Audio` in place of the list,
  so the rest (the `MP3` field, `Render(d, with)`, the markup, the route,
  the checks) stays. `drumcharts/audio.json` and `-audio` are removed.
- The audit method of [the requirements](requirements.md#the-audit)
  stays the test a marker is set by.

## drum-charts changes (task 2)

- `.github/workflows/build.yaml`, `charts` job, the fetch of the charts
  with `build: false`: download every asset the plan names for the
  chart, not only the PDF. The step is renamed "Fetch the other charts'
  PDFs and MP3s from their releases" and keeps reading the list on
  descriptor 3, so `gh` cannot read it on its standard input:

  ```bash
  set -euo pipefail
  while IFS=$'\t' read -r tag assets <&3; do
    args=()
    for a in $assets; do args+=(--pattern "$a"); done
    gh release download "$tag" "${args[@]}" --dir build
  done 3< <(jq -r '.charts[] | select(.build | not) | [.tag, (.assets | join(" "))] | @tsv' build/plan.json)
  ```

  The plan's `assets` already list `<slug>.pdf` and `<slug>.mp3` for a
  song and `legend.pdf` alone for the legend. The pull request changes
  `build.yaml`, so its own run uses `--build-all` and fetches nothing:
  the loop first runs on `main`, after the merge.
- `scripts/site-data.py`: for each song, after its page images,
  `shutil.copyfile(build/<slug>.mp3, out/<slug>.mp3)`. A missing MP3, an
  empty one or one over 16 MiB is an `::error file=songs/<slug>.ly::`
  annotation and exit 1 after all songs. No MP3 for the legend. The
  manifest does not change (schema 2): the file's presence says it.
  The usage line and docstring name the MP3s.
- `site-data` job, the digest step, renamed "Check the PDFs and MP3s
  are the releases'": the job has only the `site-data-<sha>` artifact,
  no `plan.json`, so the loop runs over `charts.json` and requires every
  file (a missing MP3 fails):

  ```bash
  while IFS=$'\t' read -r slug tag kind <&3; do
    names="$slug.pdf"; [ "$kind" = song ] && names="$names $slug.mp3"
    for n in $names; do
      want=$(jq -r --arg t "$tag" --arg n "$n" '[.[][] | select(.tag_name == $t and .draft == false) | .assets[] | select(.name == $n) | .digest] | first // empty' "$RUNNER_TEMP/releases.json")
      got="sha256:$(sha256sum "build/site-data/$n" | cut -d' ' -f1)"
      [ "$got" = "$want" ] || { echo "::error::$n is $got, the release $tag has ${want:-no such asset}"; status=1; }
    done
  done 3< <(jq -r '(.legend | ["legend", .release, "legend"]), (.songs[] | [.slug, .release, "song"]) | @tsv' build/site-data/charts.json)
  ```
- `Makefile`: `site-data: pdf` becomes `site-data: pdf audio`, so
  `make site-data` builds the MP3s `site-data.py` now requires.
- `tests/test_site_data.py`: `song()` also writes `build/<slug>.mp3`
  (`b"ID3" + bytes(16)`), so the existing tests keep passing; a song
  without an MP3 fails (the test deletes it); the MP3 is copied byte for
  byte; the legend gets none.
- README, CI section: the site data holds the MP3s. Local build section:
  `make site-data` now needs FluidSynth and FFmpeg too.

## This repository

### Code

| File | Change |
| --- | --- |
| `drumcharts/audio.json` | New, [The audio list](#the-audio-list) |
| `drumcharts/cmd/drumcharts/main.go` | Flag `-audio <file>`, required; `render -data <dir> -audio <file> -out <dir>`. Runs `LoadAudio`, then `Load`, then `Decide`, prints each warning to stderr, then `Render` and `Write` |
| `drumcharts/internal/site/audio.go` | `LoadAudio(path string) (Audio, error)`, strict decoding and the rules below; `func (a Audio) Decide(d *Data) (with map[string]bool, warnings []string)` uses each song's `c.Release` and `c.MP3 != nil`, and warns for listed slugs not in `d.Songs` |
| `drumcharts/internal/site/manifest.go` | `Chart` gains `MP3 []byte`, nil when the data has none. In `Load`'s extra-file loop, `<slug>.mp3` is allowed for a song slug; `readChart` reads it with `readFile(root, slug+".mp3", MaxAudio)` and applies the header rule; `legend.mp3` stays "not part of the site data". `MaxAudio = 16 << 20`; `MaxTotal` 64 MiB to 128 MiB |
| `drumcharts/internal/site/render.go` | `func Render(d *Data, with map[string]bool) (Files, error)`: for `with[slug]`, copy the song's `MP3` to `audio/<slug>.mp3` (0644, the directory 0755); `songView` gains `Audio string` (`/audio/<slug>.mp3`, empty otherwise), `Listen`, `DownloadMP3` |
| `drumcharts/internal/site/assets/song.html` | The markup below |
| `drumcharts/internal/site/assets/charts.css` | `.audio` below |
| `drumcharts/internal/site/i18n.go` | `song.listen`, `song.download_mp3` in `en` and `fr` |
| `drumcharts/internal/site/testdata/` | `data/sum41-fat-lip.mp3` and `data/soad-toxicity.mp3` (a few bytes each, starting with `ID3`); `audio.json` listing `sum41-fat-lip` at its fixture tag and `underschool-element-petit-tom` at another tag; `golden/` regenerated (`go test -update`), with `audio/sum41-fat-lip.mp3` and the player on `/sum41-fat-lip/` and `/fr/sum41-fat-lip/` only |
| `drumcharts/internal/site/*_test.go` | The cases of acceptance criterion 6 |
| `scripts/ci/drumcharts-check.sh`, `.github/workflows/site-publish.yaml` | `-audio "$root/drumcharts/audio.json"` (`../audio.json` from `drumcharts/`) on the render; `site-publish` paths need nothing new (`drumcharts/**` covers the file) |

Warnings go to stderr as `drumcharts: audio.json: <slug>: <reason>; no
player` with the reasons `release is <tag>, audited <tag>`, `no
<slug>.mp3 in the data` and `not in the manifest`, sorted; the exit code
stays 0.

### Validation

The generator owns these rules (the data crosses a repository boundary;
the list is the one place that decides). New or changed rows only:

| Input | Rule | On failure |
| --- | --- | --- |
| `<slug>.mp3` in the data | Optional, only for a slug of `songs`; a regular file of 1 byte to 16 MiB; its first bytes are `ID3`, or `0xFF` followed by a byte whose top three bits are set (an MPEG frame sync) | `<file>: <rule>`, exit 1, no output |
| `legend.mp3`, any other `.mp3`, any `.wav`, `.ogg` or other file | Not in the exact file set (the existing rule) | As today |
| All files | At most 128 MiB together (64 MiB before: the 14 MP3s are about 54 MiB) | As today |
| `-audio` | Required flag; a regular file of at most 64 KiB | `audio.json: <rule>`, exit 1 |
| `audio.json` | One JSON object, strict (`DisallowUnknownFields`, nothing after it); `schema` required integer `1`; `complete` required object, may be empty, at most 200 keys | As above |
| a key of `complete` | The slug rule of drum-charts-site (`^[a-z0-9]+(-[a-z0-9]+)*$`, at most 80 characters, not reserved) | As above |
| a value of `complete` | `<key>-` then `^(\d{4}-\d{2}-\d{2})-([0-9a-f]{7})$`, a valid date | As above |
| a stale entry | Another tag, no MP3, or a slug not in the manifest | Warning, no audio for it, exit 0 |

### The pages

A song page with audio (the legend never has audio):

```html
<p class="links"><a class="button" href="/pdf/tool-schism.pdf" download>Download the PDF</a> · <a href="/audio/tool-schism.mp3" download>Download the MP3</a> · <a href="/">All charts</a> · <a href="/legend/">Legend</a></p>
<p class="updated">Version of ...</p>
<div class="audio">
<p id="listen">Listen to the chart (drums only)</p>
<audio controls preload="none" src="/audio/tool-schism.mp3" aria-labelledby="listen"></audio>
</div>
<div class="sheets">...
```

`<audio>` has no child content: fallback content shows only where the
browser lacks the element, not where it cannot decode MP3, so the one
download link sits next to the PDF's. The French page is the same with the French strings; `src` and `href`
are the same `/audio/` path, as for `/pdf/` and `/pages/`. A song
without audio renders exactly as today.

`charts.css`, no colour literal:

- `.audio { margin: 1rem 0; }`
- `.audio p { margin: 0 0 0.25rem; }`
- `.audio audio { display: block; width: 100%; max-width: 40rem; }`

The native controls follow the theme through the palettes'
`color-scheme` (`theme-dark.css`, `theme-light.css`), so no new
property.

### Serving

- nginx: no change. `/audio/<slug>.mp3` falls under the charts server's
  `location /` (`try_files $uri $uri/ =404`, `Cache-Control: public,
  max-age=300`, the same as the HTML: the URL is not versioned, so a
  chart update replaces the file at the same address). The image's
  `mime.types` maps `mp3` to `audio/mpeg`; nginx answers byte ranges for
  static files, which Safari needs to play. No `Content-Disposition`: the
  player fetches the same URL, and the link's `download` attribute saves
  it (same origin).
- `apps/website/httproute.yaml`: `website` drops the hostname
  `charts.nedsi.io` and the parent `https-nedsi-charts`; a new HTTPRoute
  `website-charts` in namespace `website` takes them, with the same
  rule, backend (`website:8080`) and the same seven headers, the CSP
  being:

  ```
  default-src 'none'; style-src 'self'; img-src 'self'; media-src 'self'; font-src 'self';
  base-uri 'none'; form-action 'none'; frame-ancestors 'none'; upgrade-insecure-requests
  ```

  `website-http` (port 80) does not change. `task render` writes
  `deploy/apps/website/httproute-website-charts.yaml`. No listener,
  certificate or network policy change: the listener and its
  certificate exist, and the backend is the same Service. external-dns
  reads `gateway-httproute`, so the `charts.nedsi.io` record's source
  moves from `website/website` to `website/website-charts`; task 1
  checks live that the record keeps its value.

| Option | For | Against |
| --- | --- | --- |
| **Its own HTTPRoute for `charts.nedsi.io`** (chosen) | `media-src` only where audio is served; Gateway API matches rules by path and headers, not by hostname, so a second route is the way to give one host other headers | Seven headers in two places; guarded by a test ([Checks](#checks)) |
| `media-src 'self'` in the shared CSP | One line | Widens the CSP of four hosts that serve no media |
| The CSP from nginx for the charts server | No new route | The Gateway sets the same header with `set`, which overwrites it; two owners of one header |

### Checks

| Check | Where | Change |
| --- | --- | --- |
| `site_markup.py` media rule (charts only) | CI, over the render | `<audio>` allowed with `controls`, `preload="none"`, `src` matching `^/audio/[a-z0-9]+(-[a-z0-9]+)*\.mp3$`, no `autoplay`, `loop` or `muted`, and no child content; an `href` or `src` ending in `.mp3` allowed only with that path; `<video>`, `<source>`, `<embed>`, `<object>` and the other extensions (`.wav`, `.ogg`, `.oga`, `.flac`, `.m4a`, `.aac`, `.opus`, `.mid`, `.midi`) still refused; the docstring follows. `tests/test_site_markup.py`: criterion 7 |
| `tests/test_security_controls.py` | CI, `tests` job | `test_charts_route_headers_match_website`: the two routes' header sets are equal but the CSP, and the charts CSP equals the `website` CSP with `img-src 'self';` replaced by `img-src 'self'; media-src 'self';` |
| `scripts/ci/site-serve-check.sh` | `site` job, golden tree | `header charts.nedsi.io /audio/sum41-fat-lip.mp3 content-type audio/mpeg`; `check 206` with `-H 'Range: bytes=0-1'`; `check 404 /audio/soad-toxicity.mp3` (in the data, not listed); `/sum41-fat-lip/` and `/fr/sum41-fat-lip/` in the `200` list |
| `scripts/ci/layout-check.sh` | `site` job | No change. It measures `sum41-fat-lip`'s nav and body at 390 and 1920, which the player does not move. The 320 px requirement is checked by the screenshots of acceptance criterion 9 |
| `site-publish` image smoke | Before the push, real data | A loop over `"$GITHUB_WORKSPACE"/site/charts-public/audio/*.mp3`, the build context copied into the image, requesting each one through nginx: `200` and `Content-Type: audio/mpeg` with `Host: charts.nedsi.io`, `206` on `Range: bytes=0-1`, and the song page `/<slug>/` contains `src="/audio/<slug>.mp3"`; `/audio/legend.mp3` `404` |
| PostSync smoke (`apps/website/kustomization.yaml`) | After every sync | `https://charts.nedsi.io/` has a CSP containing `media-src 'self'`; `https://nedsi.io/` and `https://blog.nedsi.io/` have a CSP without `media-src`; `404` for `/audio/does-not-exist.mp3` through the Service with `Host: charts.nedsi.io`. No fixed song: a song can be renamed or lose its audio, and the image smoke has already checked every MP3 in this image |
| `scripts/charts-check.sh` | By hand; tasks 2 and 3 | Below |

`scripts/charts-check.sh` reads `drumcharts/audio.json` from the
checkout it runs in (`$(dirname "$0")/../drumcharts/audio.json`, run
from an up-to-date `main`), with `jq`. Per song:

- Listed with the song's current release tag: the English and the French
  page each contain `<audio controls preload="none" src="/audio/<slug>.mp3"`
  and `href="/audio/<slug>.mp3" download`; `/audio/<slug>.mp3` answers
  `200 audio/mpeg`, its SHA-256 equals the release's `<slug>.mp3` digest,
  `Range: bytes=0-1` gives `206`. Prints `ok   /<slug>/ (<n> pages,
  <tag>, audio)`.
- Otherwise: no `<audio` on the page, and `/audio/<slug>.mp3`,
  `/pdf/<slug>.mp3`, `/<slug>.mp3` answer `404`. Prints `ok   /<slug>/
  (<n> pages, <tag>, no audio)`; a listed song with another tag first
  prints `WARN <slug>: drumcharts/audio.json has <old>, the release is
  <tag>` (exit code unchanged).
- The last line gains `, <k> with audio`.

### Strings

Approved by the operator on 2026-11-30; the catalogue takes this text as
is.

| Key | English | French |
| --- | --- | --- |
| `song.listen` | Listen to the chart (drums only) | Écouter la partition (batterie seule) |
| `song.download_mp3` | Download the MP3 | Télécharger le MP3 |

No other string changes. `TestCatalogue` keeps both languages' keys
equal.

## The publish chain

On 2026-11-27 the pin pull request #1909 (`ghcr.io/ned-si/drum-charts`
`8878081` to `10fd109`) merged at 2026-11-28 02:36Z as commit `2e1afc5`,
merged by `app/github-actions`, and no `site-publish` run followed; the
next one is a `workflow_dispatch` at 2026-11-30 08:18Z. The cause on
record: `renovate-next.yaml` turns on auto-merge for Renovate pull
requests with the workflow's `GITHUB_TOKEN` (its own comment: "Such a
merge triggers no push workflows"). GitHub then merges as
`github-actions`, and a push made with `GITHUB_TOKEN` starts no workflow,
so `site-publish`'s `push` trigger never fires. The chain runs by itself
only when Renovate turned on auto-merge itself.

The #1909 evidence confirms the cause: #1909 had auto-merge turned on
by `app/github-actions`, was merged by `app/github-actions`, and no
`push` run of `site-publish` followed, while #1864, #1866 and #1877,
merged by `app/renovate`, each had a `push` run within seconds. (#1909
did not close unmerged: GitHub shows it `MERGED` at
2026-11-28T02:36:08Z.)

Task 3 ships the catch-up below in its own pull request
(`Spec: drum-charts-site-audio#3`, no separate issue), whatever task
2's chain shows. The report records that chain's merge actors and run
events (`gh pr view <n> --json mergedBy` for the pin and the
`homelab-site` digest pull requests, `gh run list --workflow
site-publish.yaml --json event,headSha`), and names any step that still
needed a person. The digest pull request needs no workflow (Argo CD
follows `main`). No run is started by hand: if the catch-up pull
request merges first, it touches `.github/workflows/site-publish.yaml`,
which is in the workflow's `push` paths, and a `pr-merge.sh` merge fires
`push`, so the publish runs on its own.

The catch-up:

- `site-publish.yaml` gains `schedule: - cron: "20,50 * * * *"` and a
  first job `due` (`contents: read`, `actions: read`; checkout with
  `fetch-depth: 0`) running `scripts/ci/publish-due.sh site-publish.yaml
  site drumcharts scripts/ci/drumcharts-data.sh
  .github/workflows/site-publish.yaml`. On `push` and
  `workflow_dispatch` it prints `due=true` at once. On `schedule`:
  `want` = `git log -1 --format=%H origin/main -- <paths>`, `last` = the
  `headSha` of the newest completed `site-publish` run on `main` whose
  conclusion is `success` or `failure` (`gh run list --workflow
  site-publish.yaml --branch main --status completed --json
  headSha,conclusion --jq '[.[] | select(.conclusion == "success" or
  .conclusion == "failure")][0].headSha'`); `due=false` when `want` is
  an ancestor of or equal to `last` (`git merge-base --is-ancestor`),
  `due=true` otherwise or when there is no such run. The `publish` job
  gets `needs: due` and `if: needs.due.outputs.due == 'true'`.
- A failed publish is retried by a re-run or a dispatch, as today, not
  by the schedule, so a repeating failure sends one notification, not
  one every 30 minutes. A scheduled run with `due=false` ends `success`
  and still counts as `last`; that is safe, because `due=false` means
  every site input up to that commit was already published.
- `tests/bash/test_publish_due.sh`, sourcing `tests/bash/lib.sh` like
  the other bash tests (`tests/run-bash-tests.sh` runs only
  `tests/bash/test_*.sh` and `tests/smoke/test_*.sh`): up to date,
  behind, behind a failed run (`due=false`), no completed run, `gh`
  failing (exit 1).
- The lag after a `GITHUB_TOKEN` merge: at most 30 minutes plus the run.

| Option | For | Against |
| --- | --- | --- |
| **A scheduled catch-up in `site-publish`, publishing only when `main` has site inputs newer than the last successful run** (chosen) | Repairs every missed trigger, whatever merged it; deterministic; no new token | Up to 30 minutes of lag; a scheduled job every 30 minutes that usually ends at once |
| A GitHub App or a personal token for `renovate-next` | Merges trigger push workflows again | A long-lived credential; the operator rejected it on 2026-11-27 (drum-charts-per-song-releases, The tag's commit) |
| `renovate-next` dispatches `site-publish` | Immediate | It turns auto-merge on before the merge happens, so a dispatch in the same run would build the old `main`; a later scheduled run could dispatch (`GITHUB_TOKEN` may trigger `workflow_dispatch`), but the catch-up lets `site-publish` own its own inputs and covers any `GITHUB_TOKEN` merge, not only Renovate's |
| Let Renovate merge on its own (`platformAutomerge`) | No workflow change | `renovate-next` turns auto-merge on because Renovate did not (#837); changing that touches the whole train |

If `dashboard-publish.yaml` (same `push` trigger) shows the same gap,
that is a separate issue, not this spec.

## Technology stack

Locked with this design. No new tool.

| Where | What |
| --- | --- |
| drum-charts | The existing `build.yaml` jobs, `gh`, `jq`, Python 3 standard library |
| This repository | The Go generator (standard library: `encoding/json`, `bytes`); `html/template`; bash, `gh`, `jq`, `curl`, `shasum` in `charts-check.sh`; Python for `site_markup.py` and pytest; the Gateway API `HTTPRoute` on Cilium; nginx of the `homelab-site` image; GitHub Actions `schedule` for the catch-up |

## Error handling

| Operation | Failure | Recoverable | What the caller gets | Logged |
| --- | --- | --- | --- | --- |
| drum-charts fetch of the other charts' assets | An MP3 missing on a release or the download fails | Transient: rerun; a missing asset is a broken release, which the plan already rebuilds (it counts a release without every asset as not released) | `charts` fails, nothing published | `gh`'s message |
| `site-data.py` | A song without an MP3, empty or over 16 MiB | Fatal; fixed by a commit | Exit 1, one `::error file=songs/<slug>.ly::` per song | Annotations |
| `site-data` job | An MP3 differs from its release asset | Fatal: a broken workflow change | Job fails, `:main` unchanged, the site keeps its data | `::error::<slug>.mp3 is ...` |
| Generator | An MP3 rule, the total size, or `audio.json` malformed | Fatal for the pull request | Exit 1, `<file>: <rule>` lines, no output; `ci` red, nothing deployed | stderr |
| Generator | A stale entry in `audio.json` | Not an error | The song renders without audio; exit 0 | One warning line on stderr |
| nginx | `/audio/<slug>.mp3` of a song without audio | Not an error | `404` with the headers | Access log |
| Browser | MP3 cannot play | The MP3 download link next to the PDF's | The reader saves the file | None |
| `website-charts` route | Not accepted by the Gateway (a typo) | Fatal for the sync | `charts.nedsi.io` answers `404` from the Gateway; the PostSync smoke fails, Argo CD marks the sync failed and the automatic rollback reverts the merge | PostSync log, Argo CD event |
| `publish-due.sh` | `gh` or `git` fails | Transient: the next schedule retries (a failed `due` job does not count as `last`) | `due` job fails, nothing published; the existing `site-publish` failure notification (low priority) | Job log |
| `charts-check.sh` | Any difference | Shows a fault or a lag | Exit 1, `FAIL ...` | stdout |

## Invariants

| Invariant | Owner | Why there |
| --- | --- | --- |
| Only audited-complete audio is published | The generator, from `audio.json` and the manifest's tag; `charts-check.sh` live | The last step before publishing, the one place that sees both the list and the data |
| The served MP3 is the release's | drum-charts' `site-data` digest check; `charts-check.sh` live | The same artifact flow as the PDFs |
| Audio only as the native player, same origin | `site_markup.py`'s charts media rule; `media-src 'self'` in the CSP behind it | Markup checked in CI, the browser enforces the CSP |
| `media-src` only on `charts.nedsi.io` | The `website-charts` HTTPRoute; the route test; the PostSync smoke | Headers are set at the Gateway |
| The charts route's other headers equal the `website` route's | `test_charts_route_headers_match_website` | Two copies of one header set |

## Testability

| What | How |
| --- | --- |
| MP3 and `audio.json` rules, stale entries | Table tests in `audio_test.go` and `manifest_test.go` on copies of the fixture |
| Pages | The golden tree: player and download on the listed fixture song in English and French, none elsewhere; `audio/` holds exactly the listed MP3 |
| Markup rule | `tests/test_site_markup.py` |
| Route headers | `tests/test_security_controls.py` |
| Serving | `site-serve-check.sh` (golden), the `site-publish` image smoke (real data), the PostSync smoke |
| drum-charts | `tests/test_site_data.py`; `build` on the pull request and `main` |
| End to end | `charts-check.sh` live; screenshots of criterion 9 |
| Publish catch-up | `tests/bash/test_publish_due.sh` with a stub `gh` and a temporary git repository; live: the first scheduled run after a `GITHUB_TOKEN` merge publishes |

## Edge cases

- A listed chart is edited, or `lib/` changes (every tag changes): the
  player disappears with the next deploy; `charts-check.sh` prints a
  `WARN` per stale entry. After a new audit, a pull request sets the new
  tag. A `lib/audio.ly` change can change every MP3, so this is the
  intended default.
- An incomplete chart is written out in drum-charts: nothing changes on
  the site until an audit and a pull request add it to the list.
- A listed song renamed or removed: warning, no audio; the entry is
  removed in the next pull request touching the list.
- The data image before task 2 (no MP3s): every listed song warns `no
  <slug>.mp3 in the data` and the site is unchanged, so task 1 can merge
  first. Task 2 then moves `:main` once.
- A reader on a browser that cannot play MP3: the MP3 download link
  next to the PDF's.
- `preload="none"`: no request until play; the page weight is unchanged.
- Range requests across the Gateway: Cilium's Envoy passes `Range` and
  `206` through; criterion 3 checks it live.
- A cached MP3 after a chart update: at most 5 minutes stale
  (`max-age=300`), as the HTML.
- Fountains of Wayne has two song releases
  (`...-2026-11-20-fe3a366`, `...-2026-11-27-7122ec9`); the site and the
  check use the newest, as today. It is incomplete either way.

## Why it is like this

- Same-origin MP3 from the data image: the one choice that keeps the CSP
  at `'self'`, sends nothing to a third party, and lets the existing
  digest checks cover the audio.
- A list keyed by release tag: the brief forbids chart changes, the
  completeness test is not automatable today, and the tag makes any edit
  drop the claim until someone looks again.
- A stale entry warns instead of failing: a red pin pull request would
  hold every chart update for an audit.
- Its own route for the charts host: Gateway API sets headers per rule,
  and rules cannot match a hostname.
- A scheduled catch-up for `site-publish`: merges made through
  `GITHUB_TOKEN` start no workflow, and a long-lived token was rejected.
