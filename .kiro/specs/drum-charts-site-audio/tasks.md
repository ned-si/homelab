# Tasks: drum-charts-site-audio

One PR per task, in order; each names its repository. In this
repository, merges go through `scripts/pr-merge.sh`, live merges on
weekdays 08:00-21:00Z; in ned-si/drum-charts, a squash merge on a green
`build`, signed commits. No task writes to the cluster outside Argo CD,
and no task changes a chart. Defaults:
[requirements.md](requirements.md#decided-defaults).

- [x] 1. The site side (**ned-si/homelab**, live): `drumcharts/audio.json`
      with the two complete songs; the generator's `-audio` flag, MP3
      rules, `audio/` output, player markup, `charts.css` and the two
      strings in `en` and `fr` (as the operator approved them); the
      fixture, the
      golden tree and the tests; `-audio` in `drumcharts-check.sh` and
      `site-publish.yaml`; the `site_markup.py` media rule and its tests;
      the `website-charts` HTTPRoute and `test_charts_route_headers_match_website`;
      the serve check, layout check, `site-publish` image smoke and
      PostSync smoke cases; `scripts/charts-check.sh`; `task render`
      ([design, This repository](design.md#this-repository)). The data
      has no MP3 yet, so no page changes. The new and changed HTTPRoute
      files match `pentest-schedule.yaml`'s big-change paths, so the
      merge comments on the pentest-run issue that an out-of-cycle run
      is suggested; that is expected, and the report links the comment.
      Check: `ci` green; live, acceptance criterion 1, the PostSync
      smoke green, and the site otherwise unchanged (the generator warns
      `no tool-schism.mp3 in the data`; `charts-check.sh` prints `ok`
      for each song before `/tool-schism/`, then fails there (no player)
      until task 2 deploys); after the sync, `dig +short charts.nedsi.io`
      returns the same value as before and the external-dns logs show no
      error for `charts.nedsi.io`. [2, 3.5, 4]
      Done: #1947.
- [x] 2. The MP3s in the site data (**ned-si/drum-charts**): the fetch of
      every plan asset, `site-data.py` copying the MP3s, the digest loop
      over PDFs and MP3s, the `Makefile` (`site-data: pdf audio`),
      `tests/test_site_data.py`, the README
      ([design, drum-charts changes](design.md#drum-charts-changes-task-2)).
      Its merge moves `:main` and starts the chain of task 3. Check:
      `build` green on the pull request and on `main`; the fetch loop
      first runs on `main` (the pull request's run uses `--build-all`),
      and that first `main` run shows 2 assets downloaded per unbuilt
      song; acceptance criterion 10. [1.1, 1.2]
      Done: ned-si/drum-charts#20.
- [x] 3. The publish chain (**ned-si/homelab**): follow task 2's chain to
      the deploy and record, per step, the pull request, its
      `mergedBy` and each workflow run's event
      ([design, The publish chain](design.md#the-publish-chain)). The
      #1909 evidence confirms the cause, so this task ships the catch-up
      in its own pull request (`Spec: drum-charts-site-audio#3`, no
      separate issue), whatever this chain shows. The report records
      this chain's merge actors and run events, names any step that
      still needed a person, and states that #1909 merged (it did not
      autoclose). Then, on the deployed site: acceptance criteria 2-5
      and 9 live, in English and French. [3, 5]
      Done: #1948; chain #1953, #1959, #1954, no step by hand.
- [x] 4. Docs and the superseded lines (**ned-si/homelab**):
      `docs/drum-charts.md` (the MP3s in the data, `audio.json` and its
      meaning, how a written-out chart gets its player back: a new audit
      by the method of [the audit](requirements.md#the-audit), then the
      new tag in the list; the `charts-check.sh` output);
      `docs/website.md` (the `website-charts` route and its CSP, and the
      `site-publish` catch-up of task 3); the lines of
      drum-charts-site and drum-charts-per-song-releases listed under
      [Supersedes](requirements.md#supersedes) for task 4. Check: links
      resolve; a newcomer can tell from the docs which songs have audio
      and why. [all]
      Done: #1947, #1948.

The last task ticked sets `status: done`, `closed:`, and closes #1939.
The chain report and the incomplete-audio list
([the audit](requirements.md#the-audit)) go in the run's final report.
