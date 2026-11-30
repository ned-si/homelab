#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Check https://charts.nedsi.io against the current song release of each
# ned-si/drum-charts chart
# (.kiro/specs/drum-charts-per-song-releases/design.md#the-live-check): the
# song pages linked from / are exactly the songs in songs/ on main, and per
# chart (the songs and the legend) its page has one page image per PDF page
# and links its release, /pdf/<slug>.pdf has the SHA-256 of the release's
# asset. A song that drumcharts/audio.json lists at its current release has
# the player and the MP3 download on its English and French pages, and
# /audio/<slug>.mp3 is the release's MP3 (200 audio/mpeg, 206 on a range);
# any other chart has neither and its MP3 answers 404
# (.kiro/specs/drum-charts-site-audio/design.md#checks). A chart's current
# release is its newest published <slug>-<yyyy-mm-dd>-<7 hex> release.
#
# A Renovate digest pull request not merged yet shows here as a difference:
# the site lags the releases until it deploys. A listed song whose release
# moved on is a WARN line, not a failure: it needs a new audit.
#
# Needs gh, jq, curl, pdfinfo and shasum. Reads drumcharts/audio.json of the
# checkout it runs from: run it from an up-to-date main.
#
# USAGE
#   scripts/charts-check.sh      one ok line per chart with its tag and
#                                audio or no audio; exit 1 on the first
#                                difference, printed
# ---------------------------------------------------------------------------
set -euo pipefail

site=https://charts.nedsi.io
repo=ned-si/drum-charts
audio="$(dirname "$0")/../drumcharts/audio.json"
jq -e '.complete | type == "object"' "$audio" >/dev/null || { echo "FAIL $audio is not an audio list" >&2; exit 1; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

die() {
  echo "FAIL $*" >&2
  exit 1
}

gh api "repos/$repo/contents/songs?ref=main" \
  --jq '.[] | select(.type == "file") | .name | select(endswith(".ly")) | rtrimstr(".ly")' \
  | sort >"$tmp/songs"
[ -s "$tmp/songs" ] || die "$repo has no songs/*.ly on main"
gh api --paginate --slurp "repos/$repo/releases" >"$tmp/releases.json"

curl -fsS -m 10 "$site/" -o "$tmp/index.html" || die "$site/ does not answer 200"
# Any link matching the slug rule is a song, except the legend and the language root.
{ grep -oE 'href="/[a-z0-9]+(-[a-z0-9]+)*/"' "$tmp/index.html" || true; } \
  | sed -E 's|href="/(.*)/"|\1|' | grep -vxE 'legend|fr' | sort -u >"$tmp/linked" || true
if ! diff -u "$tmp/songs" "$tmp/linked" >"$tmp/diff"; then
  die "the song pages linked from $site/ are not the songs of $repo:
$(cat "$tmp/diff")"
fi

# check_chart <slug> <page path>
check_chart() {
  slug=$1 page=$2
  # Slugs are [a-z0-9-], so the slug is safe inside the regex.
  release=$(jq -c --arg s "$slug" '
    [.[][] | select(.draft == false and (.tag_name | test("^" + $s + "-[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9a-f]{7}$")))]
    | sort_by(.created_at) | last' "$tmp/releases.json")
  [ "$release" != null ] || die "$slug: no song release"
  tag=$(jq -r .tag_name <<<"$release")
  digest=$(jq -r --arg n "$slug.pdf" '[.assets[] | select(.name == $n) | .digest] | first // empty' <<<"$release")
  [ -n "$digest" ] || die "$tag has no $slug.pdf"

  pdf="$tmp/$slug.pdf"
  curl -fsS -m 10 "$site/pdf/$slug.pdf" -o "$pdf" || die "$site/pdf/$slug.pdf does not answer 200"
  got="sha256:$(shasum -a 256 "$pdf" | cut -d' ' -f1)"
  [ "$got" = "$digest" ] || die "$site/pdf/$slug.pdf has $got, the asset of $tag $digest"
  pages=$(pdfinfo "$pdf" 2>/dev/null | sed -n 's/^Pages: *//p' || true)
  [ -n "$pages" ] || die "$site/pdf/$slug.pdf: no page count"

  curl -fsS -m 10 "$site$page" -o "$tmp/page.html" || die "$site$page does not answer 200"
  { grep -oE '<img [^>]*src="[^"]*"' "$tmp/page.html" || true; } | sed -E 's|.*src="([^"]*)"|\1|' >"$tmp/imgs"
  : >"$tmp/want-imgs"
  for i in $(seq 1 "$pages"); do
    echo "/pages/$slug-$i.svg" >>"$tmp/want-imgs"
  done
  if ! diff -u "$tmp/want-imgs" "$tmp/imgs" >"$tmp/diff"; then
    die "$site$page does not have one <img> per page of $slug.pdf ($pages):
$(cat "$tmp/diff")"
  fi
  while read -r src; do
    got=$(curl -s -m 10 -o /dev/null -w '%{http_code} %{content_type}' "$site$src") || got="000"
    [ "$got" = "200 image/svg+xml" ] || die "$site$src: got '$got', want '200 image/svg+xml'"
  done <"$tmp/imgs"
  grep -qF "href=\"https://github.com/$repo/releases/tag/$tag\"" "$tmp/page.html" \
    || die "$site$page does not link the release $tag"

  curl -fsS -m 10 "$site/fr$page" -o "$tmp/page-fr.html" || die "$site/fr$page does not answer 200"
  mp3="/audio/$slug.mp3"
  audited=$(jq -r --arg s "$slug" '.complete[$s] // empty' "$audio")
  if [ -n "$audited" ] && [ "$audited" = "$tag" ]; then
    for p in "$page" "/fr$page"; do
      f="$tmp/page.html"
      [ "$p" = "$page" ] || f="$tmp/page-fr.html"
      grep -qF "<audio controls preload=\"none\" src=\"$mp3\"" "$f" || die "$site$p has no player for $mp3"
      grep -qF "href=\"$mp3\" download" "$f" || die "$site$p has no download link to $mp3"
    done
    want=$(jq -r --arg n "$slug.mp3" '[.assets[] | select(.name == $n) | .digest] | first // empty' <<<"$release")
    [ -n "$want" ] || die "$tag has no $slug.mp3"
    got=$(curl -fsS -m 30 -o "$tmp/$slug.mp3" -w '%{http_code} %{content_type}' "$site$mp3") || got="000"
    [ "$got" = "200 audio/mpeg" ] || die "$site$mp3: got '$got', want '200 audio/mpeg'"
    got="sha256:$(shasum -a 256 "$tmp/$slug.mp3" | cut -d' ' -f1)"
    [ "$got" = "$want" ] || die "$site$mp3 has $got, the asset of $tag $want"
    got=$(curl -s -m 10 -o /dev/null -w '%{http_code}' -H 'Range: bytes=0-1' "$site$mp3") || got="000"
    [ "$got" = 206 ] || die "$site$mp3 with Range: bytes=0-1: got $got, want 206"
    with_audio=$((with_audio + 1))
    echo "ok   $page ($pages pages, $tag, audio)"
    return
  fi
  if [ -n "$audited" ]; then
    echo "WARN $slug: drumcharts/audio.json has $audited, the release is $tag"
  fi
  for f in "$tmp/page.html" "$tmp/page-fr.html"; do
    ! grep -qE '<audio|\.mp3"' "$f" || die "$site$page or its French page has audio, but $slug is not listed at $tag"
  done
  for path in "$mp3" "/pdf/$slug.mp3" "/$slug.mp3"; do
    got=$(curl -s -m 10 -o /dev/null -w '%{http_code}' "$site$path") || got="000"
    [ "$got" = 404 ] || die "$site$path: got $got, want 404"
  done
  echo "ok   $page ($pages pages, $tag, no audio)"
}

# Listed songs that are not in songs/ any more.
jq -r '.complete | keys[]' "$audio" | sort | comm -23 - "$tmp/songs" | while read -r slug; do
  echo "WARN $slug: drumcharts/audio.json lists it, $repo has no songs/$slug.ly"
done

with_audio=0
check_chart legend /legend/
while read -r slug; do
  check_chart "$slug" "/$slug/"
done <"$tmp/songs"

echo "charts-check: $site matches the current release of each of $(($(wc -l <"$tmp/songs") + 1)) charts, $with_audio with audio"
