"""platform/usage-exporter/exporter.py: collect() against canned API answers."""
from __future__ import annotations

import base64
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "platform" / "usage-exporter" / "exporter.py"
CREDS = ("IMMICH_API_KEY", "JELLYFIN_API_KEY", "PLEX_TOKEN", "AUDIOBOOKSHELF_API_KEY",
         "CALIBRE_WEB_USER", "CALIBRE_WEB_PASSWORD")

ANSWERS = {
    "/api/server/statistics": {"photos": 10, "videos": 2, "usage": 1000, "usageByUser": [
        {"userId": "u1", "userName": "alice", "photos": 7, "videos": 1, "usage": 600, "quotaSizeInBytes": None},
        {"userId": "u2", "userName": "bob", "photos": 3, "videos": 1, "usage": 400, "quotaSizeInBytes": 5000},
        {"userId": "u3", "userName": "bob", "photos": 0, "videos": 0, "usage": 0, "quotaSizeInBytes": None}]},
    "/Items/Counts": {"MovieCount": 5, "SeriesCount": 2, "EpisodeCount": 40, "ItemCount": 47},
    "/Sessions": [{"UserName": "alice", "NowPlayingItem": {"Type": "Movie"}},
                  {"UserName": "alice", "NowPlayingItem": {"Type": "Episode"}},
                  {"UserName": "bob"}],
}

# Names the library answers hold, which must never reach /metrics or a log line.
TITLE, AUTHOR, USER, DEVICE, LIBRARY = "Secret Film Title", "Jane Q Author", "viewer-alice", "Living Room TV", "Family Movies"
PRIVATE = (TITLE, AUTHOR, USER, DEVICE, LIBRARY)
TOKEN, ABS_KEY, CW_USER, CW_PASSWORD = "plex-tok-123", "abs-key-456", "usage-exporter", "cw-pass-789"
SIZE0 = "&X-Plex-Container-Start=0&X-Plex-Container-Size=0"


def library_routes() -> dict:
    return {
        "/library/sections": {"MediaContainer": {"size": 6, "Directory": [
            {"key": "1", "type": "movie", "agent": "tv.plex.agents.movie", "title": LIBRARY},
            {"key": "2", "type": "show", "agent": "tv.plex.agents.series", "title": "Series"},
            {"key": "7", "type": "movie", "agent": "tv.plex.agents.movie", "title": "Films 2"},
            {"key": "3", "type": "movie", "agent": "com.plexapp.agents.none", "title": "Home Videos"},
            {"key": "6", "type": "movie", "agent": "tv.plex.agents.none", "title": "Other videos"},
            {"key": "4", "type": "photo", "agent": "com.plexapp.agents.none", "title": "Photos"},
            {"key": "5", "type": "artist", "agent": "tv.plex.agents.music", "title": "Music"}]}},
        "/library/sections/1/all?type=1" + SIZE0: {"MediaContainer": {"size": 0, "totalSize": 500}},
        "/library/sections/7/all?type=1" + SIZE0: {"MediaContainer": {"size": 0, "totalSize": 64}},
        "/library/sections/2/all?type=2" + SIZE0: {"MediaContainer": {"size": 0, "totalSize": 91}},
        "/library/sections/2/all?type=4" + SIZE0: {"MediaContainer": {"size": 0, "totalSize": 2739}},
        "/status/sessions": {"MediaContainer": {"size": 2, "Metadata": [
            {"title": TITLE, "User": {"title": USER}, "Player": {"title": DEVICE, "local": True}},
            {"title": TITLE, "User": {"title": USER}, "Player": {"title": DEVICE}}]}},
        "/api/libraries": {"libraries": [
            {"id": "lib_books-1", "name": LIBRARY, "mediaType": "book"},
            {"id": "lib_books-2", "name": "More books", "mediaType": "book"},
            {"id": "lib_pod", "name": "Podcasts", "mediaType": "podcast"}]},
        "/api/libraries/lib_books-1/stats": {"totalItems": 12, "totalDuration": 36000.7,
                                             "authorsWithCount": [{"name": AUTHOR}], "longestItems": [{"title": TITLE}]},
        "/api/libraries/lib_books-2/stats": {"totalItems": 3, "totalDuration": 3599.6},
        "/opds/stats": {"books": 40, "authors": 25, "categories": 3, "series": 2},
    }


class Fake:
    """One HTTP server answering like Plex, Audiobookshelf and Calibre-Web:
    routes are path -> JSON answer, or an int status code."""

    def __init__(self, routes: dict):
        self.routes, self.seen = routes, []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                fake.seen.append((self.path, self.headers))  # names case-insensitive
                answer = fake.routes.get(self.path, 404)
                body = b"" if isinstance(answer, int) else json.dumps(answer).encode()
                self.send_response(answer if isinstance(answer, int) else 200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, fmt, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def paths(self) -> list[str]:
        return [p for p, _ in self.seen]


def load(monkeypatch, **env):
    for k in CREDS:
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location("usage_exporter", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.http_get = mod.get
    mod.get = lambda url, headers: next(v for k, v in ANSWERS.items() if k in url)
    return mod


@pytest.fixture
def fake():
    f = Fake(library_routes())
    yield f
    f.server.shutdown()
    f.server.server_close()


def libraries(monkeypatch, fake, **env):
    """The module with the three library sources pointed at fake."""
    creds = {"PLEX_TOKEN": TOKEN, "AUDIOBOOKSHELF_API_KEY": ABS_KEY,
             "CALIBRE_WEB_USER": CW_USER, "CALIBRE_WEB_PASSWORD": CW_PASSWORD}
    creds.update(env)
    mod = load(monkeypatch, **{k: v for k, v in creds.items() if v is not None})
    # The real get, against the fake server, not load()'s canned answers.
    mod.get = mod.http_get
    mod.PLEX_URL = mod.AUDIOBOOKSHELF_URL = mod.CALIBRE_WEB_URL = fake.url
    return mod


def metrics(text: str) -> dict[str, float]:
    return {line.rsplit(" ", 1)[0]: float(line.rsplit(" ", 1)[1])
            for line in text.splitlines() if line and not line.startswith("#")}


def test_both_sources(monkeypatch):
    m = metrics(load(monkeypatch, IMMICH_API_KEY="k1", JELLYFIN_API_KEY="k2").collect())
    assert m['immich_assets{type="photo"}'] == 10
    assert m['immich_user_assets{type="video",user="bob",user_id="u2"}'] == 1
    assert m['immich_user_assets{type="video",user="bob",user_id="u3"}'] == 0
    assert m['immich_user_usage_bytes{user="alice",user_id="u1"}'] == 600
    assert m['immich_user_quota_bytes{user="bob",user_id="u2"}'] == 5000
    assert 'immich_user_quota_bytes{user="alice",user_id="u1"}' not in m
    assert m['jellyfin_items{type="movie"}'] == 5
    assert m['jellyfin_items{type="item"}'] == 47
    assert m["jellyfin_streams"] == 2
    assert m['jellyfin_user_streams{type="movie",user="alice"}'] == 1
    assert m['usage_source_up{source="immich"}'] == 1


def test_pending_key_skips_the_source(monkeypatch):
    m = metrics(load(monkeypatch, IMMICH_API_KEY="PENDING-USAGE_IMMICH_API_KEY").collect())
    assert m['usage_source_configured{source="immich"}'] == 0
    assert m['usage_source_configured{source="jellyfin"}'] == 0
    assert not any(k.startswith(("immich_", "jellyfin_", "usage_source_up")) for k in m)


def test_jellyfin_uses_the_authorization_header(monkeypatch):
    mod = load(monkeypatch, JELLYFIN_API_KEY="k2")
    seen = []

    def get(url, headers):
        seen.append((url, headers))
        return next(v for k, v in ANSWERS.items() if k in url)
    mod.get = get
    mod.collect()
    assert seen and all(h == {"Authorization": 'MediaBrowser Token="k2"'} for _, h in seen)


def test_failing_source_is_down(monkeypatch):
    mod = load(monkeypatch, IMMICH_API_KEY="k1")

    def boom(url, headers):
        raise OSError("refused")
    mod.get = boom
    m = metrics(mod.collect())
    assert m['usage_source_up{source="immich"}'] == 0


def test_a_source_failing_partway_publishes_none_of_its_gauges(monkeypatch):
    mod = load(monkeypatch, JELLYFIN_API_KEY="k2")

    def get(url, headers):
        if "/Sessions" in url:
            raise OSError("refused")
        return next(v for k, v in ANSWERS.items() if k in url)
    mod.get = get
    m = metrics(mod.collect())
    assert m['usage_source_up{source="jellyfin"}'] == 0
    assert not any(k.startswith("jellyfin_") for k in m)


def test_library_sources(monkeypatch, fake, capsys):
    mod = libraries(monkeypatch, fake)
    text = mod.collect()
    m = metrics(text)
    assert m['plex_library_items{type="movie"}'] == 564
    assert m['plex_library_items{type="show"}'] == 91
    assert m['plex_library_items{type="episode"}'] == 2739
    assert m["plex_streams"] == 2
    assert m["audiobookshelf_items"] == 15
    assert m["audiobookshelf_duration_seconds"] == 39600
    assert m["calibre_web_books"] == 40
    assert m["calibre_web_authors"] == 25
    for source in ("plex", "audiobookshelf", "calibre_web"):
        assert m[f'usage_source_configured{{source="{source}"}}'] == 1
        assert m[f'usage_source_up{{source="{source}"}}'] == 1
    # Personal media, photos, music and podcasts are never read.
    paths = fake.paths()
    assert not any(p.startswith(("/library/sections/3/", "/library/sections/4/", "/library/sections/5/",
                                 "/library/sections/6/")) for p in paths)
    assert "/api/libraries/lib_pod/stats" not in paths
    # The only labels are source and Plex's fixed types.
    labels = {k.split("{", 1)[1] for k in m if "{" in k}
    assert labels <= {f'source="{s}"}}' for s in ("immich", "jellyfin", "plex", "audiobookshelf", "calibre_web")} | {
        'type="movie"}', 'type="show"}', 'type="episode"}'}
    out = capsys.readouterr().out
    for name in PRIVATE:
        assert name not in text
        assert name not in out


def test_library_credentials_in_headers_only(monkeypatch, fake):
    libraries(monkeypatch, fake).collect()
    basic = "Basic " + base64.b64encode(f"{CW_USER}:{CW_PASSWORD}".encode()).decode()
    for path, headers in fake.seen:
        for secret in (TOKEN, ABS_KEY, CW_PASSWORD, basic.split()[1]):
            assert secret not in path
        if path.startswith(("/library/", "/status/")):
            assert headers.get("X-Plex-Token") == TOKEN
        elif path.startswith("/api/"):
            assert headers.get("Authorization") == f"Bearer {ABS_KEY}"
        else:
            assert path == "/opds/stats"
            assert headers.get("Authorization") == basic
        assert headers.get("Accept") == "application/json"


def test_plex_sessions_failing_leaves_no_plex_series(monkeypatch, fake, capsys):
    fake.routes["/status/sessions"] = 500
    m = metrics(libraries(monkeypatch, fake).collect())
    assert m['usage_source_up{source="plex"}'] == 0
    assert not any(k.startswith("plex_") for k in m)
    assert m['usage_source_up{source="audiobookshelf"}'] == 1
    assert m['usage_source_up{source="calibre_web"}'] == 1
    errors = [json.loads(line) for line in capsys.readouterr().out.splitlines() if '"error"' in line]
    assert [(e["source"], e["error"]) for e in errors] == [("plex", "HTTPError 500")]


@pytest.mark.parametrize("route, change", [
    ("/library/sections", lambda a: a["MediaContainer"]["Directory"][0].update(key="1/../7")),
    ("/library/sections", lambda a: a["MediaContainer"]["Directory"][0].update(key=True)),
    ("/library/sections/2/all?type=4" + SIZE0, lambda a: a["MediaContainer"].pop("totalSize")),
    ("/library/sections/2/all?type=4" + SIZE0, lambda a: a["MediaContainer"].update(totalSize=-1)),
    ("/library/sections/1/all?type=1" + SIZE0, lambda a: a["MediaContainer"].update(totalSize=True)),
    ("/status/sessions", lambda a: a["MediaContainer"].update(size="2")),
])
def test_bad_plex_answer_fails_the_source(monkeypatch, fake, capsys, route, change):
    change(fake.routes[route])
    m = metrics(libraries(monkeypatch, fake).collect())
    assert m['usage_source_up{source="plex"}'] == 0
    assert not any(k.startswith("plex_") for k in m)
    out = capsys.readouterr().out
    assert '"error": "BadAnswer"' in out
    for name in PRIVATE:
        assert name not in out


@pytest.mark.parametrize("route, change", [
    ("/api/libraries", lambda a: a["libraries"][0].update(id="../users")),
    ("/api/libraries/lib_books-1/stats", lambda a: a.update(totalItems=1.5)),
    ("/api/libraries/lib_books-1/stats", lambda a: a.update(totalDuration=False)),
    ("/api/libraries/lib_books-1/stats", lambda a: a.update(totalDuration=-3)),
])
def test_bad_audiobookshelf_answer_fails_the_source(monkeypatch, fake, route, change):
    change(fake.routes[route])
    m = metrics(libraries(monkeypatch, fake).collect())
    assert m['usage_source_up{source="audiobookshelf"}'] == 0
    assert not any(k.startswith("audiobookshelf_") for k in m)
    assert m['usage_source_up{source="plex"}'] == 1


def test_calibre_web_refused_is_down(monkeypatch, fake, capsys):
    fake.routes["/opds/stats"] = 401
    m = metrics(libraries(monkeypatch, fake).collect())
    assert m['usage_source_up{source="calibre_web"}'] == 0
    assert not any(k.startswith("calibre_web_") for k in m)
    assert '"error": "HTTPError 401"' in capsys.readouterr().out


@pytest.mark.parametrize("env", [
    {"CALIBRE_WEB_PASSWORD": "PENDING-operator", "AUDIOBOOKSHELF_API_KEY": "PENDING-operator"},
    {"CALIBRE_WEB_PASSWORD": None, "AUDIOBOOKSHELF_API_KEY": None},
])
def test_pending_or_missing_book_credentials_skip_the_sources(monkeypatch, fake, env):
    m = metrics(libraries(monkeypatch, fake, **env).collect())
    assert m['usage_source_configured{source="calibre_web"}'] == 0
    assert m['usage_source_configured{source="audiobookshelf"}'] == 0
    assert 'usage_source_up{source="calibre_web"}' not in m
    assert not any(k.startswith(("calibre_web_", "audiobookshelf_")) for k in m)
    assert m['usage_source_up{source="plex"}'] == 1
    assert not any(p.startswith(("/opds/", "/api/")) for p in fake.paths())
