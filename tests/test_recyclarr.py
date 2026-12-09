"""The rendered recyclarr CronJob runs the CLI, not the server.

Recyclarr 9 images run a long-lived server and reject bare CLI arguments; the
CronJob names the binary and clears the server URL so each run starts an
ephemeral server (docs/theater.md).
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

THEATER = Path(__file__).resolve().parent.parent / "deploy" / "apps" / "theater"
CRONJOB = THEATER / "cronjob-recyclarr-sync.yaml"
# The v9 entrypoint exits 1 on these as the first argument.
BARE_CLI = {"sync", "list", "delete", "config", "migrate", "state"}


def doc(path: Path) -> dict:
    out = subprocess.run(["yq", "-o=json", "-I=0", ".", str(path)], check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def container() -> dict:
    (c,) = doc(CRONJOB)["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"]
    return c


def test_runs_the_cli_binary():
    args = container()["args"]
    assert args[0] not in BARE_CLI and not args[0].startswith("-"), f"entrypoint rejects {args[0]!r}"
    assert args[:2] == ["recyclarr", "sync"]


def test_ephemeral_server():
    env = {e["name"]: e.get("value") for e in container().get("env", [])}
    assert env.get("RECYCLARR_SERVER_URL") == "", "the CLI would wait for a server that is not running"


def test_base_urls_carry_the_url_base():
    # Recyclarr 9 does not follow the redirect an app with a URLBASE sends.
    config = doc(THEATER / "configmap-recyclarr-config.yaml")["data"]["recyclarr.yml"]
    for app in ("sonarr", "radarr"):
        containers = doc(THEATER / f"deployment-{app}.yaml")["spec"]["template"]["spec"]["containers"]
        (c,) = [c for c in containers if c["name"] == app]
        base = {e["name"]: e.get("value") for e in c["env"]}[f"{app.upper()}__SERVER__URLBASE"]
        urls = re.findall(rf"base_url: (http://{app}\.\S+)", config)
        assert urls and all(u.endswith(base) for u in urls), f"{app}: {urls} must end with {base}"


# The Anime profile (docs/theater.md, Quality profiles). Guide values from the
# TRaSH Sonarr JSON: the highest group tier in french-anime-multi (FR Anime
# Tier 01), the largest streaming score (default streaming-services-general)
# and version score (v4).
ORIGINAL_FRENCH = "10e77b96ae4770a7de645a91a53ce29a"
X265_HD = "47435ece6b99a0b477caf360e79ba0bb"
RESOLUTIONS = {"290078c8b266272a5cc8e251b5e2eb0b", "c99279ee27a154c2f20d1d505cc99e25"}
TOP_TIER, STREAMING_MAX, VERSION_MAX = 1650, 75, 4


def recyclarr(tmp_path: Path) -> dict:
    # Written out so yq reads the embedded YAML; `!env_var` parses as a string.
    f = tmp_path / "recyclarr.yml"
    f.write_text(doc(THEATER / "configmap-recyclarr-config.yaml")["data"]["recyclarr.yml"])
    return doc(f)


def sonarr(tmp_path: Path) -> dict:
    return recyclarr(tmp_path)["sonarr"]["series"]


def anime_scores(cfg: dict) -> dict[str, int]:
    return {
        tid: a["score"]
        for block in cfg["custom_formats"]
        for a in block["assign_scores_to"]
        if a["name"] == "Anime" and "score" in a
        for tid in block["trash_ids"]
    }


def test_anime_profile(tmp_path):
    cfg = sonarr(tmp_path)
    (p,) = [p for p in cfg["quality_profiles"] if p["name"] == "Anime"]
    assert p["score_set"] == "french-anime-multi"
    assert p["min_upgrade_format_score"] == 100
    (group,) = p["qualities"]
    assert p["upgrade"]["until_quality"] == group["name"]
    assert not [q for q in group["qualities"] if "Remux" in q or "2160p" in q]
    multi = anime_scores(cfg)[ORIGINAL_FRENCH]
    assert p["upgrade"]["until_score"] == multi, "upgrades stop once a MULTi file is in"
    assert multi > TOP_TIER, "a MULTi release must beat every group tier"


def test_anime_minimum_needs_a_group_tier(tmp_path):
    cfg = sonarr(tmp_path)
    (p,) = [p for p in cfg["quality_profiles"] if p["name"] == "Anime"]
    resolution = max(s for t, s in anime_scores(cfg).items() if t in RESOLUTIONS)
    assert resolution + STREAMING_MAX + VERSION_MAX < p["min_format_score"]


def test_anime_x265_is_a_fallback(tmp_path):
    cfg = sonarr(tmp_path)
    (p,) = [p for p in cfg["quality_profiles"] if p["name"] == "Anime"]
    scores = anime_scores(cfg)
    x265, multi = scores[X265_HD], scores[ORIGINAL_FRENCH]
    resolution = max(s for t, s in scores.items() if t in RESOLUTIONS)
    assert x265 < 0, "H.264 beats the same release in HEVC"
    assert multi + x265 >= p["min_format_score"], "a MULTi HEVC release without a tier qualifies"
    # The best MULTi HEVC file stays an upgrade step below a tierless H.264
    # MULTi release, hence below the cutoff too: H.264 replaces it.
    best = multi + TOP_TIER + resolution + STREAMING_MAX + VERSION_MAX + x265
    assert best + p["min_upgrade_format_score"] <= multi
    # x265 (HD) does not match 2160p; the profile must not allow it.
    assert not [q for g in p["qualities"] for q in g["qualities"] if "2160p" in q]


def test_x265_blocks_the_other_profiles(tmp_path):
    cfg = recyclarr(tmp_path)
    x265 = {"sonarr": X265_HD, "radarr": "dc98083864ea246d05a42df0d05f81cc"}
    for app, inst in (("sonarr", "series"), ("radarr", "movies")):
        (block,) = [b for b in cfg[app][inst]["custom_formats"] if x265[app] in b["trash_ids"]]
        scores = {a["name"]: a["score"] for a in block["assign_scores_to"] if a["name"] != "Anime"}
        assert scores and set(scores.values()) == {-10000}, f"{app}: {scores}"


def test_quality_size_overrides(tmp_path):
    qualities = sonarr(tmp_path)["quality_definition"]["qualities"]
    assert {q["name"] for q in qualities} == {"Bluray-1080p", "Bluray-720p", "HDTV-1080p", "HDTV-720p"}
    assert {q["min"] for q in qualities} == {5}
