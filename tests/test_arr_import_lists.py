"""apps/theater/arr-import-lists.yaml: the Plex Watchlist picks its root folder by path.

Imports import-lists.py from the rendered ConfigMap; nothing calls an app.
"""
import importlib.util
import subprocess

import pytest

from conftest import REPO

CONFIGMAP = REPO / "deploy/apps/theater/configmap-arr-import-lists.yaml"


@pytest.fixture(scope="module")
def lists(tmp_path_factory):
    src = subprocess.run(["yq", '.data["import-lists.py"] | select(. != null)', str(CONFIGMAP)],
                         capture_output=True, text=True, check=True).stdout
    path = tmp_path_factory.mktemp("lists") / "import_lists.py"
    path.write_text(src)
    spec = importlib.util.spec_from_file_location("import_lists", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def folders(*paths):
    return [{"id": i, "path": p, "accessible": True} for i, p in enumerate(paths, 1)]


@pytest.mark.parametrize("order", [
    ("/data/media/tv-shows", "/data/media/anime"),
    ("/data/media/anime", "/data/media/tv-shows"),
])
def test_sonarr_takes_tv_shows(lists, order):
    assert lists.pick_root(folders(*order), lists.ROOTS["sonarr"]) == "/data/media/tv-shows"


@pytest.mark.parametrize("order", [
    ("/data/media/movies", "/data/media/anime-films"),
    ("/data/media/anime-films", "/data/media/movies"),
])
def test_radarr_takes_movies(lists, order):
    assert lists.pick_root(folders(*order), lists.ROOTS["radarr"]) == "/data/media/movies"


def test_missing_path_names_it(lists):
    with pytest.raises(SystemExit, match="no root folder /data/media/tv-shows"):
        lists.pick_root(folders("/data/media/anime"), lists.ROOTS["sonarr"])
