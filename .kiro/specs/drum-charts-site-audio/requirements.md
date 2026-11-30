---
kind: change
status: done
created: 2026-11-30
closed: 2026-11-30
issue: 1939
---
# Requirements: drum-charts-site-audio

## Introduction

Every song release of [ned-si/drum-charts](https://github.com/ned-si/drum-charts)
holds an MP3 of the drum part, rendered from the chart's MIDI
([drum-charts-per-song-releases](../drum-charts-per-song-releases/requirements.md)).
The charts site at `https://charts.nedsi.io/` serves no audio today: the
[drum-charts-site](../drum-charts-site/requirements.md) spec decided "no
audio" (operator, 2026-11-26), and `scripts/charts-check.sh` expects each
MP3 to answer `404`. The operator now wants the MP3s on the site
(2026-11-27: "for next Monday we can add the mp3 to the website as well,
they're on Github anyway").

His concern (2026-11-30): some charts write repeated parts as text
("Verse 2 like Verse 1", "x4") instead of notes, so the MIDI, and the MP3
made from it, skips those parts and does not follow the song. This spec
answers it with the audit below and publishes the player and the
download only for the charts whose audio covers the whole chart. No
chart changes in this spec.

The site rules of drum-charts-site stay: no JavaScript, the shared layout,
the light and dark theme, English and French, the CSP and headers of
[public-website](../public-website/requirements.md) Requirement 3.2,
widened only by what audio needs.

Non-goals are listed under [Out of scope](#out-of-scope).

## The audit

Measured on 2026-11-30 on drum-charts `main` at `7122ec9`. There are 14
song charts; the 15th release is the legend, which has no audio. Each MP3
is the one of the song's current release. No song file and nothing under
`lib/` changed between those releases and `7122ec9`, so each MP3 is the
current chart's.

Method:

- MP3 duration: `ffprobe` on the release asset.
- Played bars: the chart built with the repository's own `make midi`
  (`lib/audio.ly`, `\unfoldRepeats`, so volta, unfold and percent repeats
  all play), once for the whole song and once per score. Bars come from
  the MIDI's end tick and its time-signature map; a bar of 2/4, 5/8 or
  12/8 counts as one. The per-score sums equal the whole-song MIDI.
- Charted bars: the played bars, plus every section the chart names only
  as text between its scores (the `\markuplist` lines such as "Chorus",
  "Verse - only 2x", "Break - 16x"), each counted as the played length of
  that section scaled to the stated count or subset. Every "N×" label in
  a score was compared with its `\repeat volta N`.
- Expected duration: the charted bars at each section's charted tempo,
  without the ring-out. Each MP3 runs 2 to 10 s past its MIDI because the
  last notes ring out.
- Verdict: **COMPLETE** when the played bars equal the charted bars,
  otherwise **INCOMPLETE**.

| Song (slug) | MP3 | Played bars | Charted bars | Expected | Verdict | Missing in the audio |
| --- | --- | --- | --- | --- | --- | --- |
| `blink182-whats-my-age-again` | 1:18 | 45 | 75 | 1:55 | INCOMPLETE | After Post-Chorus: "Verse - 8x before fill" (about 9 bars), "Chorus" (9). After Bridge: "Chorus - 3 times (12 bars)" (12) |
| `bloodhound-gang-foxtrot-uniform-charlie-kilo` | 2:03 | 65 | 109 | 3:12 | INCOMPLETE | After Chorus: Intro (9), Verse (17), Pre-Chorus (10), Chorus (8) |
| `fountains-of-wayne-stacys-mom` | 2:29 | 68 | 102 | 3:28 | INCOMPLETE | After the first Chorus: "Intro - only 4 last bars" (4), Verse (16), Pre-Chorus (4). After the third Chorus: "Chorus - same than the last one" (10) |
| `korn-did-my-time` | 2:35 | 61 | 94 | 3:55 | INCOMPLETE | After Verse: Chorus (8), Verse (9), Chorus (8). After Breakdown-2: Chorus (8) |
| `korn-here-to-stay` | 3:24 | 82.9 | 109.8 | 4:26 | INCOMPLETE | After Chorus: "Verse - only 2x" (8), Pre-Chorus (4), Chorus (7.9). After Breakdown: "Verse - only 2 last bars" (2), Pre-Chorus (4), "Chorus - last bar without fill" (7.9). The Outro is the reverse case: marked 4× (8 bars) but coded `\repeat volta 8`, so the audio plays 15 bars |
| `linkin-park-one-step-closer` | 2:03 | 47 | 62 | 2:34 | INCOMPLETE | Verse-2: its first bar is marked "3×" with no `\repeat`, so it plays once (2 bars missing). After Pre-Chorus: Chorus (4), Verse-1 (4), Verse-2 (5) |
| `muse-time-is-running-out` | 3:54 | 89 | 117 | 5:05 | INCOMPLETE | After the first Bridge 2: "Verse 1 - 12x" (12), Pre-Chorus 2 (8), Chorus 2 (8) |
| `papa-roach-last-resort` | 2:57 | 63 | 75 | 3:19 | INCOMPLETE | After Post-Chorus: Verse (8), Chorus (4). Chorus 2 is labelled 4× but its endings run to 8 passes and the audio plays 8; counted as matching |
| `ratm-killing-in-the-name` | 2:56 | 64.25 | 114.5 | 5:05 | INCOMPLETE | After Break: Verse (8), Chorus (4), Bridge (10.25), "Break - 16x" (16). After Pre-Outro: "Break - 12x" (12) |
| `soad-toxicity` | 3:06 | 60 | 72 | 3:31 | INCOMPLETE | After Chorus1: Verse1 (12 bars of 12/8) |
| `sum41-fat-lip` | 2:37 | 121 | 145 | 2:58 | INCOMPLETE | After Post-Chorus: Verse (8), Pre-Chorus (8), Chorus (8) |
| `tool-schism` | 6:32 | 208 | 208 | 6:29 | COMPLETE | Nothing |
| `trivium-until-the-world-goes-cold` | 5:24 | 218 | 218 | 5:17 | COMPLETE | Nothing |
| `underschool-element-petit-tom` | 3:18 | 81.9 | 97.9 | 3:46 | INCOMPLETE | After the first Chorus: Verse (8). After Bridge 2: "Outro 1 - 4x" (4), "Outro 2 - 4x" (4) |

Fractional bars are pickups or short bars written that way in the chart.
The incomplete MP3s, ring-out included, run 21 s (Fat Lip: 2:37 against
2:58) to 2:09 (Killing In The Name: 2:56 against 5:05) short of the
charted song.

Result: two charts have complete audio, `tool-schism` (release
`tool-schism-2026-11-26-5387aa2`) and `trivium-until-the-world-goes-cold`
(release `trivium-until-the-world-goes-cold-2026-11-27-478e181`). The
other 12 are incomplete. Making one complete means writing its repeated
parts as notes in drum-charts, which the operator decides per song later.

## Glossary

- **Charts site**, **song**, **slug**, **legend**, **data image**, **pin**,
  **generator**, **manifest**: as defined in
  [drum-charts-site](../drum-charts-site/requirements.md#glossary).
- **Release tag**: a song's current release, `<slug>-<yyyy-mm-dd>-<7 hex>`,
  the manifest's `release` field
  ([drum-charts-per-song-releases](../drum-charts-per-song-releases/design.md#manifest-schema-2)).
- **MP3**: `<slug>.mp3`, an asset of the song's release.
- **Complete audio**: the MP3 plays every bar the chart asks for, notes
  and text, as measured by [the audit](#the-audit).
- **Audio list**: `drumcharts/audio.json` in this repository, the songs
  whose audio was audited complete, each with the release tag audited
  ([design, The audio list](design.md#the-audio-list)).
- **Player**: a native `<audio controls preload="none">` element.

## Requirement 1: The MP3s in the site data

**User story:** As the operator, I want the MP3s to reach the site the way
the PDFs do, with no step by hand.

1. THE drum-charts site data SHALL hold each song's MP3, byte-identical to
   the MP3 of the song's current release; the legend has none.
2. THE drum-charts `site-data` job SHALL fail when an MP3 in the data
   differs from its release asset (SHA-256), as it does for the PDFs.
3. THE generator SHALL accept one optional `<slug>.mp3` per song in the
   data and refuse any other audio file, an MP3 for the legend, or an MP3
   that is not one (the rules of [design, Validation](design.md#validation)).

## Requirement 2: Only complete audio is published

**User story:** As a drummer, I want the audio on a chart's page to be
the song as charted, or nothing.

1. A song SHALL get the player and the MP3 download only when the audio
   list names its slug with its current release tag and the data holds
   its MP3. Every other song's page SHALL show neither, and its MP3 SHALL
   not be served.
2. THE audio list SHALL hold, when this spec closes, exactly
   `tool-schism` at `tool-schism-2026-11-26-5387aa2` and
   `trivium-until-the-world-goes-cold` at
   `trivium-until-the-world-goes-cold-2026-11-27-478e181`.
3. WHEN a listed song's release tag changes (its chart or `lib/` changed),
   THE song SHALL lose its player until the audio list names the new tag.
   This SHALL NOT fail the build, so a chart update is never blocked.
4. `scripts/charts-check.sh` SHALL report each listed song whose tag no
   longer matches.

## Requirement 3: The player and the download

**User story:** As a drummer, I want to play the drum part next to the
chart, on my phone or my screen, or save it.

1. ON the English and the French page of a song with complete audio, THE
   charts site SHALL show, above the sheets, a label, a player
   (`<audio controls preload="none">`, no `autoplay`, no `loop`) labelled
   by it, and a link that downloads the MP3 (`download` attribute) next
   to the PDF download.
2. THE MP3 SHALL be served from the charts site itself at
   `/audio/<slug>.mp3` as `audio/mpeg`, answer byte-range requests with
   `206`, and carry the headers of public-website Requirement 3.2.
3. THE player SHALL load nothing before the reader presses play.
4. THE page SHALL work in the light and the dark theme, from 320 px wide
   without horizontal scrolling, with no JavaScript.
5. EVERY new string SHALL come from the message catalogue in English and
   French ([design, Strings](design.md#strings)); the French SHALL be the
   text the operator approved (2026-11-30).

## Requirement 4: The CSP

**User story:** As the operator, I want the audio to widen the CSP only
where it is needed.

1. `charts.nedsi.io` responses SHALL carry the CSP of public-website
   Requirement 3.2 plus `media-src 'self'`, and nothing else added.
2. THE other hosts (`nedsi.io`, `www.nedsi.io`, `blog.nedsi.io`,
   `techradar.nedsi.io`) SHALL keep their CSP unchanged, with no
   `media-src`.
3. ON the charts site, `site_markup.py` SHALL allow `<audio>` only as in
   3.1 with `src` under `/audio/` ending in `.mp3`, and links to `.mp3`
   only under `/audio/`; `<video>`, `<source>`, `<embed>`, `<object>` and
   links to other audio or MIDI files stay refused.

## Requirement 5: The publish chain runs by itself

**User story:** As the operator, I want a drum-charts change to reach the
site with no workflow started by hand.

1. WHEN the drum-charts change of this spec merges, THE chain (drum-charts
   `:main` moves, Renovate's pin pull request, its merge, `site-publish`,
   the `homelab-site` digest pull request, the Argo CD sync) SHALL be
   observed and its result reported, with the pull request numbers, who
   merged each and how each workflow run was triggered.
2. THE cause of 2026-11-27 (`site-publish` started by hand after the
   pin pull request #1909 merged, as `app/github-actions`) is confirmed
   by the #1909 evidence
   ([design, The publish chain](design.md#the-publish-chain)). Task 3
   SHALL ship the catch-up in its own pull request, whatever the chain
   of 5.1 shows, and the report SHALL name any step that still needed a
   person.

## Non-functional requirements

- Size: the MP3s add about 54 MiB to the data image (the 14 MP3s,
  1.7 to 7.3 MB each) and about 14 MB to the `homelab-site` image (the two
  complete ones).
- Privacy: no third-party request; the privacy page stays true.
- Language: British English; no em dashes.

## Acceptance criteria

1. `curl -sI https://charts.nedsi.io/` has a `Content-Security-Policy`
   equal to the blog's plus `media-src 'self'`; `curl -sI
   https://blog.nedsi.io/` and `https://nedsi.io/` have no `media-src`.
   [4.1, 4.2]
2. `https://charts.nedsi.io/tool-schism/` and
   `/trivium-until-the-world-goes-cold/`, and both under `/fr/`, hold one
   `<audio controls preload="none" src="/audio/<slug>.mp3">` and one link
   `href="/audio/<slug>.mp3" download`. [2.1, 3.1]
3. `curl -sI https://charts.nedsi.io/audio/tool-schism.mp3` returns `200`,
   `Content-Type: audio/mpeg` and the headers of public-website
   Requirement 3.2; with `Range: bytes=0-1` it returns `206`; its SHA-256
   equals the release asset's. [1.1, 3.2]
4. For each of the 12 incomplete songs, its page has no `<audio>` and no
   link to an `.mp3`, and `/audio/<slug>.mp3`, `/pdf/<slug>.mp3` and
   `/<slug>.mp3` answer `404`. [2.1]
5. `scripts/charts-check.sh` passes live and prints `audio` for the two
   complete songs and `no audio` for the others. [2, 3]
6. Generator unit tests: a data MP3 for the legend, an MP3 over 16 MiB, a
   file with neither an `ID3` header nor an MPEG frame sync, a `.wav`, an
   audio list with an unknown key, a bad slug or a bad tag each fail; a
   listed song with another tag, a listed song without an MP3 and a
   listed slug not in the manifest each render with no player and a
   warning; the golden tree has the player on exactly the listed fixture
   song. [1.3, 2.1, 2.3]
7. `tests/test_site_markup.py`: a charts page with the player of 3.1
   passes; with `autoplay`, with `src` outside `/audio/`, with `<video>`
   or with a link to a `.wav` it fails; a blog page with
   `<picture><source>` still passes. [4.3]
8. `scripts/ci/site-serve-check.sh` passes with the golden tree's MP3
   (`200 audio/mpeg`, `206` on a range); the website PostSync smoke checks
   the two CSPs of criterion 1 and a `404` for an unknown MP3; the
   `site-publish` image smoke checks every `/audio/*.mp3` in the image.
   [3.2, 4]
9. Screenshots at 320x640, 390x844 and 1920x1080, light and dark, of
   `/tool-schism/` and `/fr/tool-schism/` (the French label is longer)
   show the label, the player and the download link, with no horizontal
   scrollbar; at 320x640 each shows
   `document.documentElement.scrollWidth <= 320`. [3.4]
10. In drum-charts, `build` is green on the pull request and on `main`;
    `:main`'s `/charts/` holds 14 MP3s whose SHA-256 equal their release
    assets. [1.1, 1.2]
11. The chain report of Requirement 5 names each pull request, its merge
    actor and each workflow run's event, names any step that still
    needed a person, links the catch-up pull request, and states that
    #1909 merged (2026-11-28T02:36:08Z, by `app/github-actions`) rather
    than closing unmerged. [5]

## Out of scope

- Changing any chart: the 12 incomplete charts are written out by a
  follow-up (operator, 2026-11-30: their MIDI covers the whole song, the
  printed chart stays the same). That follow-up replaces the audio list
  with a per-song flag in the data, so a fixed chart gets its player
  without a change here
  ([design, The follow-up's hook](design.md#the-follow-ups-hook)).
- An automated completeness check in drum-charts (parsing the text
  repeats is not deterministic today).
- An MP3 column or icon on the home page, and a note on song pages
  without audio.
- Audio for the legend, MIDI downloads, a playlist, streaming formats.
- The same missing-push-workflow gap for `dashboard-publish`: an issue if
  the chain check finds it there too.

## Supersedes

These lines of other specs change when the task named here merges, and
that task edits them to point here:

| Spec and line | Becomes | Task |
| --- | --- | --- |
| drum-charts-site requirements, Introduction, "No audio is published" | Points here (edited by this spec's pull request) | spec |
| drum-charts-site requirements, Requirement 3.9 and Out of scope, "Audio of any kind" | Points here (edited by this spec's pull request) | spec |
| drum-charts-site requirements, Requirement 1.1, "It SHALL contain no audio file"; acceptance criterion 3 | The MP3s are in the data; only complete audio is served | 4 |
| drum-charts-site design, Validation, "an `.mp3` ... is an error"; Invariants, "No audio on the charts site"; Navigation and links, the media rule | This spec's rules | 4 |
| drum-charts-per-song-releases design, The live check, step 3 (MP3 answers `404`) | `404` only for songs without complete audio | 4 |

## Decided defaults

| Topic | Default | Reason |
| --- | --- | --- |
| Which songs | Only songs audited complete, by release tag (the brief's default) | An MP3 that skips a third of the song misleads a drummer practising with it |
| Where the decision lives | `drumcharts/audio.json` here, slug and audited tag | Changes no chart; a one-line pull request flips a song; a chart edit drops the player until re-audited ([design](design.md#the-audio-list)) |
| MP3 source | The data image, served same-origin at `/audio/<slug>.mp3` | `media-src 'self'` only, no third party, `download` works, the bytes are checked like the PDFs ([design](design.md#where-the-mp3-comes-from)) |
| CSP scope | `media-src 'self'` on `charts.nedsi.io` only, through its own HTTPRoute | The other hosts serve no media |
| Player | Native `<audio controls preload="none">`, no autoplay | No JavaScript; nothing loads before play |
| Strings | English and French of [design, Strings](design.md#strings), approved by the operator on 2026-11-30 | The operator's rule for French text |
| Hard-coded list | Kept for this spec; the follow-up that writes out the 12 charts replaces it with a per-song flag in the data ([design, The follow-up's hook](design.md#the-follow-ups-hook)) | A flag in the data changes the manifest contract across both repositories and two charts; too big for this spec |
