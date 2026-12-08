"""scripts/media_pick.py: the Interactive Search release rule and the manga
pack rule on fixture lists (no real titles). No network."""
from __future__ import annotations

import ast
import copy
import importlib.util
import json
import subprocess
import sys

import pytest

from conftest import FIXTURES, REPO

spec = importlib.util.spec_from_file_location("media_pick", REPO / "scripts" / "media_pick.py")
mp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mp)

SCRIPT = REPO / "scripts" / "media_pick.py"
RELEASES = json.loads((FIXTURES / "anime-batch-gate" / "releases.json").read_text())
PACKS = json.loads((FIXTURES / "anime-batch-gate" / "packs.json").read_text())


def guids(items, keep):
    return [r for r in copy.deepcopy(items) if r.get("guid") in keep]


def test_tags_are_lang_guard_plus_japanese():
    source = subprocess.run(
        ["yq", 'select(.data["lang-guard.py"] != null) | .data["lang-guard.py"]',
         str(REPO / "apps/theater/lazylibrarian.yaml")],
        capture_output=True, text=True, check=True).stdout
    tags = next(ast.literal_eval(n.value) for n in ast.walk(ast.parse(source))
                if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "TAGS" for t in n.targets))
    assert mp.TAGS == {**tags, "ja": {"jpn", "japanese", "raw"}}


def test_release_most_seeders_among_eligible():
    assert mp.pick_release(RELEASES, 1200)["guid"] == "sublist"


def test_subtitle_list_title_stays_eligible():
    # Scored -10000 only by Language: Not Original, which reads [ENG][SPA] as audio.
    r = next(r for r in RELEASES if r["guid"] == "sublist")
    assert mp.release_eligible(r)
    assert mp.subtitles(r) == {"en"}


@pytest.mark.parametrize("guid", ["french-dub", "dubs-only", "raw", "too-big", "no-seed", "no-subs"])
def test_release_not_eligible(guid):
    assert not mp.release_eligible(next(r for r in RELEASES if r["guid"] == guid))


def test_entries_without_guid_or_seeders_are_dropped():
    assert [r["guid"] for r in mp.entries(RELEASES)] == [r["guid"] for r in RELEASES if r.get("guid")][:-1]


def test_french_subtitles_from_formats():
    assert mp.subtitles(next(r for r in RELEASES if r["guid"] == "vostfr")) == {"fr"}
    assert mp.subtitles(next(r for r in RELEASES if r["guid"] == "multi")) == {"fr"}
    assert mp.subtitles({"title": "x", "customFormats": [{"name": "Anime BD Tier 03 (Top Muxers)"}]}) == {"en"}


def test_release_ranking_without_the_leader():
    assert mp.pick_release(guids(RELEASES, {"multi", "vostfr", "raw"}), 1200)["guid"] == "multi"


def test_release_tie_on_seeders_takes_size_closest_to_estimate():
    a, b = guids(RELEASES, {"multi", "vostfr"})
    a["seeders"] = b["seeders"] = 7
    assert mp.pick_release([a, b], 450)["guid"] == "vostfr"
    assert mp.pick_release([a, b], 1100)["guid"] == "multi"


def test_release_none_eligible():
    assert mp.pick_release(guids(RELEASES, {"raw", "french-dub", "no-subs"}), 1200) is None


@pytest.mark.parametrize(("title", "listed"), [
    ("[G] Show - 01 [Multi-Sub]", True),
    ("[G] Show - 01 (Multi-Subs)", True),
    ("[G] Show - 01 [MultiSub]", True),
    ("[G] Show - 01 [Multiple Subtitles]", True),
    ("[G] Show - 01 (1080p) Subs [ENG][SPA][POR-BR]", True),
    ("[G] Show - 01 (1080p) [ENG]", False),
    ("[G] Show - 01 Multi Audio", False),
])
def test_subtitle_list_pattern(title, listed):
    assert mp.subtitle_list(title) is listed


def test_pack_english_widest_range():
    assert mp.pick_pack(PACKS, "en", "Example Saga")["guid"] == "en-72"


def test_pack_english_from_nyaa_category_without_language_word():
    packs = [p for p in PACKS if p["guid"] != "en-72"]
    assert mp.pick_pack(packs, "en", "Example Saga")["guid"] == "nyaa-en-72"


def test_pack_nyaa_category_does_not_make_it_french():
    assert mp.pick_pack(guids(PACKS, {"nyaa-en-72"}), "fr", "Example Saga") is None


def test_pack_french_widest_range():
    assert mp.pick_pack(PACKS, "fr", "example saga")["guid"] == "fr-72"


def test_pack_french_tomes_range():
    assert mp.pick_pack(guids(PACKS, {"fr-27"}), "fr", "Example Saga")["guid"] == "fr-27"


def test_pack_seeders_then_size_on_equal_range():
    a, b = guids(PACKS, {"en-72", "nyaa-en-72"})
    assert mp.pick_pack([b, a], "en", "Example Saga")["guid"] == "en-72"
    a["seeders"] = b["seeders"]
    assert mp.pick_pack([a, b], "en", "Example Saga")["guid"] == "nyaa-en-72"


@pytest.mark.parametrize("guid", ["raw-72", "en-fr-99", "chapters", "other", "dead"])
def test_pack_not_eligible(guid):
    assert mp.pick_pack(guids(PACKS, {guid}), "en", "Example Saga") is None
    assert mp.pick_pack(guids(PACKS, {guid}), "fr", "Example Saga") is None


@pytest.mark.parametrize(("title", "width"), [
    ("Saga v01-72", 72), ("Saga Vol. 1-27", 27), ("Saga T01-T27", 27), ("Saga Tomes 1 à 27", 27),
    ("Saga Volumes 3-5", 3), ("Saga v05", 1), ("Saga Tome 01", 1), ("Saga Vol.12", 1),
    ("Saga Chapter 12", 0), ("Saga 1080p x264", 0), ("Saga v10-v02", 1),
])
def test_volumes(title, width):
    assert mp.volumes(title) == width


def test_series_words_do_not_count_as_language():
    pack = {"guid": "g", "title": "Raw Hero v01-10 English", "seeders": 1, "size": 1, "indexer": "Knaben"}
    assert mp.pick_pack([pack], "en", "Raw Hero")["guid"] == "g"


def cli(*argv):
    return subprocess.run([sys.executable, str(SCRIPT), *argv], capture_output=True, text=True)


def test_cli_release_and_pack():
    path = str(FIXTURES / "anime-batch-gate" / "releases.json")
    assert cli("release", path, "1200").stdout == "sublist\n"
    assert cli("pack", str(FIXTURES / "anime-batch-gate" / "packs.json"), "fr", "Example Saga").stdout == "fr-72\n"


def test_cli_none(tmp_path):
    path = tmp_path / "r.json"
    path.write_text("[]")
    result = cli("release", str(path), "1200")
    assert (result.returncode, result.stdout) == (0, "none\n")


@pytest.mark.parametrize("argv", [
    ["release"], ["release", "{file}", "big"], ["pack", "{file}", "de", "Example Saga"],
    ["pack", "{file}", "en", "  "], ["pack", "{file}", "en"], ["other", "{file}"],
])
def test_cli_bad_arguments(tmp_path, argv):
    path = tmp_path / "r.json"
    path.write_text("[]")
    result = cli(*[a.replace("{file}", str(path)) for a in argv])
    assert result.returncode == 2
    assert "usage" in result.stderr or "number" in result.stderr


@pytest.mark.parametrize("content", ['{"records": []}', "not json"])
def test_cli_not_a_list(tmp_path, content):
    path = tmp_path / "r.json"
    path.write_text(content)
    assert cli("release", str(path), "1200").returncode == 2
    assert cli("pack", str(path), "en", "Example Saga").returncode == 2
