"""The release and pack choice rules (docs/theater.md, "Anime batches").

  media_pick.py release <file> <estimate-MB>     # <file>: Sonarr GET /release
  media_pick.py pack <file> <en|fr> <series>     # <file>: Prowlarr GET /search

Prints the `guid` of the pick, or `none`. Exit 2 when <file> is not a JSON
list or an argument is wrong. Entries without `guid`, `seeders` or `size`
are dropped.
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata

# Release-name language words: lang-guard.py's (apps/theater/lazylibrarian.yaml),
# plus Japanese, so a raw pack never passes as English or French. A test keeps
# the copy equal.
TAGS = {
    "en": {"eng", "english"},
    "fr": {"fre", "fra", "french", "francais", "truefrench", "vf", "vff"},
    "es": {"spa", "spanish", "espanol", "castellano"},
    "de": {"ger", "deu", "german", "deutsch"},
    "it": {"ita", "italian", "italiano"},
    "nl": {"dut", "nld", "dutch", "nederlands"},
    "pt": {"por", "portuguese", "portugues"},
    "sv": {"swe", "swedish", "svensk", "svenska"},
    "da": {"dan", "danish", "dansk"},
    "no": {"nor", "norwegian", "norsk"},
    "pl": {"pol", "polish", "polski"},
    "ru": {"rus", "russian"},
    "ja": {"jpn", "japanese", "raw"},
}

# The formats the `Anime` profile scores -10000 (TRaSH anime profile with the
# french-anime-multi score set, apps/theater/recyclarr.yaml).
REJECTING = {"Anime Raws", "Anime LQ Groups", "AV1", "Dubs Only", "Language: Not Original"}
NOT_ORIGINAL = "Language: Not Original"
# Titles that list their subtitle languages, which Sonarr reads as audio.
SUBTITLE_LIST = (re.compile(r"(?i)multi(ple)?[ ._-]?sub(s|titles?)?\b"),
                 re.compile(r"(?i)\bsubs?\b.*(\[[a-z]{2,3}(-[a-z]{2})?\]){2,}"))
DUB = re.compile(r"(?i)\b(dub|dubbed|vf|vff|french|truefrench)\b")
ENGLISH = re.compile(r"(?i)\b(eng|english)\b")
FRENCH_SUBS = {"VOSTFR", "FR Anime Tier 01", "FR Anime Tier 02", "FR Anime Tier 03", "FR Anime FanSub"}
ENGLISH_TIER = re.compile(r"^Anime (BD|Web) Tier \d+")
SCORE_REJECTION = re.compile(r"^Custom Formats .* have score -?\d+ below Series profile minimum -?\d+$")

PREFIX = r"(?:v|vol\.?\s?|volumes?\s|t|tomes?\s)"
VOLUME_RANGE = re.compile(rf"\b{PREFIX}(\d{{1,3}})\s?(?:-|à|to)\s?{PREFIX}?(\d{{1,3}})\b", re.I)
VOLUME = re.compile(rf"\b{PREFIX}(\d{{1,3}})\b", re.I)
NYAA_ENGLISH = "literature english translated"


class PickError(Exception):
    """A wrong argument or input file: exit 2."""


def entries(items) -> list[dict]:
    if not isinstance(items, list):
        raise PickError("not a JSON list")
    return [r for r in items if isinstance(r, dict) and r.get("guid")
            and isinstance(r.get("seeders"), int) and isinstance(r.get("size"), int)]


def subtitle_list(title: str) -> bool:
    return any(p.search(title) for p in SUBTITLE_LIST)


def subtitles(release: dict) -> set[str]:
    """Subtitle languages a release shows: from its formats or its title."""
    names = {cf.get("name") for cf in release.get("customFormats") or []}
    title = release.get("title", "")
    shown = set()
    if names & FRENCH_SUBS:
        shown.add("fr")
    if any(ENGLISH_TIER.match(n or "") for n in names) or subtitle_list(title) or ENGLISH.search(title):
        shown.add("en")
    return shown


def release_eligible(release: dict) -> bool:
    if release["seeders"] < 1:
        return False
    if not all(SCORE_REJECTION.match(r) for r in release.get("rejections") or []):
        return False
    title = release.get("title", "")
    bad = {cf.get("name") for cf in release.get("customFormats") or []} & REJECTING
    if subtitle_list(title) and not DUB.search(title):
        bad.discard(NOT_ORIGINAL)
    return not bad and bool(subtitles(release))


def pick_release(releases: list[dict], estimate_mb: float) -> dict | None:
    """Most seeders, then the size closest to the estimate per episode."""
    ranked = [(-r["seeders"], abs(r["size"] / 1e6 - estimate_mb), i, r)
              for i, r in enumerate(entries(releases)) if release_eligible(r)]
    return min(ranked, key=lambda x: x[:3])[3] if ranked else None


def norm(text: str) -> str:
    """Lowercase words without accents or punctuation, joined by spaces."""
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(w for w in re.split(r"[^a-z0-9]+", text) if w)


def languages(title: str, skip: set[str]) -> set[str]:
    words = set(norm(title).split()) - skip
    return {code for code, tags in TAGS.items() if words & tags}


def volumes(title: str) -> int:
    """Width of the widest volume range in the title, 1 for a single volume, 0 for none."""
    widths = [int(b) - int(a) + 1 for a, b in VOLUME_RANGE.findall(title) if 0 < int(a) <= int(b)]
    if widths:
        return max(widths)
    return 1 if any(int(n) > 0 for n in VOLUME.findall(title)) else 0


def nyaa_english(result: dict) -> bool:
    return norm(result.get("indexer", "")).startswith("nyaa") and any(
        norm(c.get("name", "")) == NYAA_ENGLISH for c in result.get("categories") or [])


def pack_eligible(result: dict, lang: str, series: str) -> bool:
    title = result.get("title", "")
    if result["seeders"] < 1 or f" {norm(series)} " not in f" {norm(title)} " or not volumes(title):
        return False
    found = languages(title, set(norm(series).split()))
    if found - {lang}:
        return False
    return lang in found or (lang == "en" and nyaa_english(result))


def pick_pack(results: list[dict], lang: str, series: str) -> dict | None:
    """Widest volume range, then most seeders, then the smallest size."""
    ranked = [(-volumes(r["title"]), -r["seeders"], r["size"], i, r)
              for i, r in enumerate(entries(results)) if pack_eligible(r, lang, series)]
    return min(ranked, key=lambda x: x[:4])[4] if ranked else None


def main(argv: list[str]) -> int:
    try:
        if len(argv) == 3 and argv[0] == "release":
            try:
                estimate = float(argv[2])
            except ValueError:
                raise PickError(f"estimate-MB {argv[2]!r} is not a number") from None
            pick = pick_release(read(argv[1]), estimate)
        elif len(argv) == 4 and argv[0] == "pack" and argv[2] in ("en", "fr") and norm(argv[3]):
            pick = pick_pack(read(argv[1]), argv[2], argv[3])
        else:
            raise PickError("usage: media_pick.py release <file> <estimate-MB> | pack <file> <en|fr> <series>")
    except PickError as e:
        print(f"media_pick: {e}", file=sys.stderr)
        return 2
    print(pick["guid"] if pick else "none")
    return 0


def read(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        raise PickError(f"cannot read {path}: {e}") from None


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
