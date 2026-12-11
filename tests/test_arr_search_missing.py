"""apps/theater/arr-search-missing.yaml: the nightly bounded search for missing items.

Unit tests import search.py from the ConfigMap. Integration tests run it against one fake
server that answers as qBittorrent, Sonarr, Radarr and the Pushgateway and records every call.
"""
import copy
import http.server
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse

import pytest

from conftest import REPO

MANIFEST = REPO / "apps/theater/arr-search-missing.yaml"
DAY = 86400
KEYS = {"SONARR_API_KEY": "s", "RADARR_API_KEY": "r"}


def configmap_key(key):
    return subprocess.run(["yq", f'.data["{key}"] | select(. != null)', str(MANIFEST)],
                          capture_output=True, text=True, check=True).stdout


SOURCE = configmap_key("search.py")
RULES = json.loads(configmap_key("rules.json"))


@pytest.fixture(scope="module")
def search(tmp_path_factory):
    path = tmp_path_factory.mktemp("search") / "search.py"
    path.write_text(SOURCE)
    spec = importlib.util.spec_from_file_location("search", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def ep(i, series=1, season=1, searched=None):
    e = {"id": i, "seriesId": series, "seasonNumber": season, "monitored": True, "hasFile": False}
    if searched is not None:
        e["lastSearchTime"] = iso(searched)
    return e


def movie(i, searched=None, available=True):
    m = {"id": i, "isAvailable": available, "monitored": True, "hasFile": False}
    if searched is not None:
        m["lastSearchTime"] = iso(searched)
    return m


def show(i, files=None, kind="standard"):
    """A series whose seasons have the given file counts ({season: files})."""
    return {"id": i, "seriesType": kind, "seasons": [
        {"seasonNumber": n, "statistics": {"episodeFileCount": f}} for n, f in (files or {1: 0}).items()]}


NOW = time.time()
OLD = NOW - 30 * DAY


# --- order and plans -------------------------------------------------------------------------

def test_never_searched_first_then_oldest(search):
    records = [movie(1, NOW - 2 * DAY), movie(2), movie(3, NOW - 9 * DAY), movie(4)]
    assert [m["id"] for m in search.search_order(records)] == [2, 4, 3, 1]


def test_fractional_and_bad_times(search):
    assert search.parse_time("2026-03-20T21:39:59.1234567Z") == pytest.approx(
        search.parse_time("2026-03-20T21:39:59Z") + 0.123456, abs=1e-6)
    assert search.parse_time("yesterday") is None
    assert search.parse_time(None) is None


def test_radarr_plan_available_not_queued_not_recent(search):
    movies = [movie(1, OLD), movie(2), movie(3, available=False), movie(4, NOW - 3600), movie(5, OLD - DAY)]
    plan = search.radarr_plan(movies, {2}, RULES, 20, NOW)
    assert [b["movieIds"] for b, _ in plan] == [[5], [1]]
    assert all(b["name"] == "MoviesSearch" and n == 1 for b, n in plan)


def test_radarr_plan_budget(search):
    plan = search.radarr_plan([movie(i) for i in range(1, 30)], set(), RULES, 20, NOW)
    assert len(plan) == 20 and plan[0][0]["movieIds"] == [1]


def test_season_without_files_gets_one_season_search(search):
    eps = [ep(i) for i in range(1, 11)]
    plan = search.sonarr_plan(eps, [show(1)], set(), RULES, 100, NOW)
    assert plan == [({"name": "SeasonSearch", "seriesId": 1, "seasonNumber": 1}, 10)]


def test_season_with_files_gets_episode_search(search):
    eps = [ep(1), ep(2, searched=OLD), ep(3)]
    plan = search.sonarr_plan(eps, [show(1, {1: 4})], set(), RULES, 100, NOW)
    assert plan == [({"name": "EpisodeSearch", "episodeIds": [1, 3, 2]}, 3)]


def test_queued_or_recent_episode_breaks_the_season(search):
    eps = [ep(1), ep(2), ep(3, searched=NOW - 3600)]
    plan = search.sonarr_plan(eps, [show(1)], {2}, RULES, 100, NOW)
    assert plan == [({"name": "EpisodeSearch", "episodeIds": [1]}, 1)]


def test_seasons_in_order_of_their_oldest_episode(search):
    eps = [ep(1, series=1, searched=NOW - 2 * DAY), ep(2, series=2, searched=OLD), ep(3, series=3)]
    plan = search.sonarr_plan(eps, [show(1, {1: 3}), show(2, {1: 3}), show(3, {1: 3})], set(), RULES, 100, NOW)
    assert [b["episodeIds"] for b, _ in plan] == [[3], [2], [1]]


def test_budget_is_episodes_and_caps_each_command(search):
    eps = [ep(i, series=1) for i in range(1, 81)] + [ep(i, series=2) for i in range(100, 160)]
    plan = search.sonarr_plan(eps, [show(1, {1: 1}), show(2, {1: 1})], set(), RULES, 100, NOW)
    assert [n for _, n in plan] == [50, 30, 20]
    assert plan[1][0]["episodeIds"][:2] == [51, 52]


def test_big_season_waits_unless_first(search):
    eps = [ep(1, series=1, searched=OLD)] + [ep(i, series=2) for i in range(10, 130)]
    shows = [show(1, {1: 5}), show(2)]
    # Series 2 never searched: first, so its 120-episode season goes even above 100.
    plan = search.sonarr_plan(eps, shows, set(), RULES, 100, NOW)
    assert plan == [({"name": "SeasonSearch", "seriesId": 2, "seasonNumber": 1}, 120)]
    eps = [ep(1, series=1)] + [ep(i, series=2, searched=OLD) for i in range(10, 130)]
    plan = search.sonarr_plan(eps, shows, set(), RULES, 100, NOW)
    assert plan == [({"name": "EpisodeSearch", "episodeIds": [1]}, 1)]


def test_long_anime_season_gets_episode_searches(search):
    eps = [ep(i) for i in range(1, 61)]
    plan = search.sonarr_plan(eps, [show(1, kind="anime")], set(), RULES, 100, NOW)
    assert [(b["name"], n) for b, n in plan] == [("EpisodeSearch", 50), ("EpisodeSearch", 10)]
    short = search.sonarr_plan(eps[:12], [show(1, kind="anime")], set(), RULES, 100, NOW)
    assert short[0][0]["name"] == "SeasonSearch"


def test_back_off_names_and_unknown_wording(search):
    names = {"Nyaa.si (Prowlarr)", "Knaben (Prowlarr)"}
    health = [{"source": "IndexerLongTermStatusCheck",
               "message": "Indexers unavailable due to failures for more than 6 hours: Nyaa.si (Prowlarr)"},
              {"source": "DownloadClientCheck", "message": "x: Knaben (Prowlarr)"}]
    assert search.backed_off(health, names) == {"Nyaa.si (Prowlarr)"}
    assert search.backed_off([{"source": "IndexerStatusCheck", "message": "changed"}], names) == names


def test_night_gate(search):
    disk = {"totalSpace": 1000 * 10**9, "freeSpace": 500 * 10**9}
    queued = [{"state": "queuedDL", "progress": 0, "amount_left": 0}] * 21
    assert search.night_gate(queued, disk, 0, RULES).startswith("qBittorrent queue 21")
    assert search.night_gate(queued[:20], disk, 0, RULES) is None
    big = [{"state": "downloading", "progress": 0.1, "amount_left": 300 * 10**9}]
    assert search.night_gate(big, disk, 0, RULES) is None
    assert search.night_gate(big, disk, 50 * 10**9, RULES).startswith("disk 85 %")
    done = [{"state": "uploading", "progress": 1, "amount_left": 400 * 10**9}]
    assert search.night_gate(done, disk, 0, RULES) is None


def test_rules_file_loads(search, tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(RULES))
    assert search.load_rules(str(path), KEYS)["apps"]["sonarr"]["max_items"] == 100


@pytest.mark.parametrize("change, message", [
    (lambda r: r.pop("max_queued"), "max_queued: missing"),
    (lambda r: r.update(extra=1), "extra: unknown key"),
    (lambda r: r.update(disk_percent=99), "disk_percent: int 50-95"),
    (lambda r: r.update(disk_path="data"), "disk_path: absolute path"),
    (lambda r: r.update(apps={}), "apps: radarr and/or sonarr"),
    (lambda r: r["apps"].update(lidarr=r["apps"]["sonarr"]), "apps: radarr and/or sonarr"),
    (lambda r: r["apps"]["sonarr"].update(max_items=0), "apps.sonarr.max_items: int 1-500"),
    (lambda r: r["apps"]["radarr"].pop("estimate_gb"), "apps.radarr: url, key_env"),
    (lambda r: r["apps"]["radarr"].update(url="radarr:7878"), "apps.radarr.url"),
    (lambda r: r["apps"]["radarr"].update(key_env="NOPE"), "NOPE not set"),
])
def test_invalid_rules(search, tmp_path, change, message):
    rules = copy.deepcopy(RULES)
    change(rules)
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(rules))
    with pytest.raises(search.RulesError, match=message):
        search.load_rules(str(path), KEYS)


# --- runs against a fake server ---------------------------------------------------------------

class Fake:
    """qBittorrent, Sonarr, Radarr and the Pushgateway, routed by path."""

    def __init__(self):
        self.torrents = []
        self.disk = {"path": "/data", "totalSpace": 1000 * 10**9, "freeSpace": 600 * 10**9}
        self.missing = {"sonarr": [ep(i) for i in range(1, 6)], "radarr": [movie(i) for i in range(1, 4)]}
        self.series = [show(1)]
        self.queue = {"sonarr": [], "radarr": []}
        self.indexers = [{"name": "Nyaa.si (Prowlarr)", "enableAutomaticSearch": True},
                         {"name": "Knaben (Prowlarr)", "enableAutomaticSearch": True},
                         {"name": "C411 (Prowlarr)", "enableAutomaticSearch": False}]
        self.health = {"sonarr": [], "radarr": []}
        self.back_off_after = {}  # app -> commands after which every indexer backs off
        self.command_state = "completed"
        self.commands = {"sonarr": [], "radarr": []}
        self.failing = set()
        self.calls = []

    def writes(self):
        return [c for c in self.calls if c[0] != "GET" and c[1] != "/api/v2/auth/login"]

    def pushes(self):
        return [c[3] for c in self.calls if c[1] == "/metrics/job/arr-search-missing-event"]

    def start(self):
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def reply(self, status, body=None):
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                if self.path.startswith("/api/v2/auth/login"):
                    self.send_header("Set-Cookie", "SID=fake; path=/")
                self.end_headers()
                if status != 204:
                    self.wfile.write(json.dumps(body).encode())

            def handle_any(self, method):
                url = urllib.parse.urlsplit(self.path)
                query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                fake.calls.append((method, url.path, query, raw))
                if url.path.startswith("/metrics/job/"):
                    return self.reply(200, {})
                app = next((a for a in ("sonarr", "radarr") if url.path.startswith(f"/arr/{a}/")), None)
                if app in fake.failing:
                    return self.reply(500, {"error": "boom"})
                if app:
                    if self.headers.get("X-Api-Key") != KEYS[f"{app.upper()}_API_KEY"]:
                        return self.reply(401, {})
                    return self.arr(app, method, url.path.removeprefix(f"/arr/{app}/api/v3"), query, raw)
                if url.path == "/api/v2/auth/login":
                    return self.reply(204)
                if url.path == "/api/v2/torrents/info":
                    return self.reply(200, fake.torrents)
                return self.reply(404)

            def page(self, records, query):
                p, size = int(query["page"]), int(query["pageSize"])
                return self.reply(200, {"page": p, "pageSize": size, "totalRecords": len(records),
                                        "records": records[(p - 1) * size:p * size]})

            def arr(self, app, method, path, query, raw):
                if method == "GET" and path == "/queue/status":
                    return self.reply(200, {"totalCount": len(fake.queue[app])})
                if method == "GET" and path == "/queue":
                    return self.page(fake.queue[app], query)
                if method == "GET" and path == "/wanted/missing":
                    return self.page(fake.missing[app], query)
                if method == "GET" and path == "/indexer":
                    return self.reply(200, fake.indexers)
                if method == "GET" and path == "/health":
                    return self.reply(200, fake.health[app])
                if method == "GET" and path == "/diskspace":
                    return self.reply(200, [{"path": "/", "totalSpace": 1, "freeSpace": 1}, fake.disk])
                if method == "GET" and path == "/series":
                    return self.reply(200, fake.series)
                if method == "POST" and path == "/command":
                    fake.commands[app].append(json.loads(raw))
                    if len(fake.commands[app]) == fake.back_off_after.get(app):
                        fake.health[app] = [{"source": "IndexerStatusCheck",
                                             "message": "Indexers unavailable due to failures: Nyaa.si (Prowlarr)"}]
                    return self.reply(201, {"id": len(fake.commands[app]), "status": "queued"})
                if method == "GET" and path.startswith("/command/"):
                    return self.reply(200, {"id": int(path.rsplit("/", 1)[1]), "status": fake.command_state})
                return self.reply(404, {})

            def do_GET(self):
                self.handle_any("GET")

            def do_POST(self):
                self.handle_any("POST")

            def do_PUT(self):
                self.handle_any("PUT")

            def log_message(self, *args):
                pass

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def fake():
    f = Fake()
    f.start()
    yield f
    f.server.shutdown()


@pytest.fixture
def run(fake, tmp_path):
    script = tmp_path / "search.py"
    script.write_text(SOURCE)

    def go(dry=False, rules=None):
        text = json.dumps(RULES if rules is None else rules)
        for app, port in (("sonarr", 8989), ("radarr", 7878)):
            text = text.replace(f"http://{app}.theater.svc.cluster.local:{port}", f"http://127.0.0.1:{fake.port}")
        path = tmp_path / "rules.json"
        path.write_text(text)
        env = dict(os.environ, **KEYS, RULES=str(path), DRY_RUN="1" if dry else "0",
                   QBITTORRENT_USER="search", QBITTORRENT_PASS="x")
        env["QBITTORRENT_URL"] = env["PUSHGATEWAY"] = f"http://127.0.0.1:{fake.port}"
        return subprocess.run([sys.executable, str(script)], capture_output=True, text=True, env=env, timeout=60)
    return go


def test_full_run_searches_both_apps_and_pushes_the_event(fake, run):
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake.commands["radarr"] == [{"name": "MoviesSearch", "movieIds": [i]} for i in (1, 2, 3)]
    assert fake.commands["sonarr"] == [{"name": "SeasonSearch", "seriesId": 1, "seasonNumber": 1}]
    assert "sonarr: missing 5, queue 0, searched 5 in 1 planned command(s)" in r.stdout
    [event] = fake.pushes()
    assert 'what="missing search: 5 episodes, 3 films",result="ok"' in event
    assert 'source="arr-search-missing",kind="search",app="theater"' in event


def test_dry_run_only_reads(fake, run):
    r = run(dry=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake.writes() == []
    assert "would search radarr MoviesSearch movie 1: 1 item(s)" in r.stdout
    assert "dry run: sonarr: missing 5" in r.stdout


def test_long_qbittorrent_queue_skips_the_night(fake, run):
    fake.torrents = [{"state": "queuedDL", "progress": 0, "amount_left": 1}] * 21
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake.commands == {"sonarr": [], "radarr": []}
    assert "skipped: qBittorrent queue 21 > 20" in r.stdout
    assert 'what="missing search skipped: qBittorrent queue 21 > 20",result="ok"' in fake.pushes()[0]


def test_full_disk_skips_the_night(fake, run):
    fake.disk["freeSpace"] = 200 * 10**9
    r = run()
    assert r.returncode == 0 and fake.commands == {"sonarr": [], "radarr": []}
    assert "skipped: disk" in r.stdout


def test_long_app_queue_skips_that_app(fake, run):
    fake.queue["radarr"] = [{"id": i, "movieId": 100 + i} for i in range(21)]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake.commands["radarr"] == [] and len(fake.commands["sonarr"]) == 1
    assert "radarr: skipped, queue 21 > 20" in r.stdout


def test_queued_items_are_left_out(fake, run):
    fake.queue["radarr"] = [{"id": 1, "movieId": 2}]
    fake.queue["sonarr"] = [{"id": 1, "episodeId": 3}]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert [c["movieIds"] for c in fake.commands["radarr"]] == [[1], [3]]
    assert fake.commands["sonarr"] == [{"name": "EpisodeSearch", "episodeIds": [1, 2, 4, 5]}]


def test_every_indexer_backed_off_skips_the_app(fake, run):
    fake.health["sonarr"] = [{"source": "IndexerStatusCheck",
                              "message": "Indexers unavailable due to failures: Nyaa.si (Prowlarr), Knaben (Prowlarr)"}]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake.commands["sonarr"] == [] and len(fake.commands["radarr"]) == 3
    assert "sonarr: skipped, no indexer with automatic search that is not backed off" in r.stdout


def test_one_indexer_already_backed_off_is_left_to_the_app(fake, run):
    fake.health["radarr"] = [{"source": "IndexerLongTermStatusCheck",
                              "message": "Indexers unavailable due to failures for more than 6 hours: Knaben (Prowlarr)"}]
    r = run()
    assert r.returncode == 0 and len(fake.commands["radarr"]) == 3


def test_new_back_off_stops_the_app(fake, run):
    fake.back_off_after = {"radarr": 1}
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(fake.commands["radarr"]) == 1 and len(fake.commands["sonarr"]) == 1
    assert "radarr: stopped, indexer back-off: Nyaa.si (Prowlarr)" in r.stdout
    assert 'what="missing search: 5 episodes, 1 films"' in fake.pushes()[0]


def test_failed_command_fails_the_run(fake, run):
    fake.command_state = "failed"
    r = run()
    assert r.returncode == 1
    assert "ERROR radarr MoviesSearch: failed" in r.stdout
    assert len(fake.commands["radarr"]) == 1
    assert 'result="failed"' in fake.pushes()[0]


def test_unreadable_disk_stops_the_night(fake, run):
    fake.failing = {"radarr"}
    r = run()
    assert r.returncode == 1
    assert "ERROR radarr /diskspace: HTTP 500" in r.stdout
    assert fake.commands == {"sonarr": [], "radarr": []}


def test_each_app_fails_on_its_own(fake, run):
    fake.indexers = "not a list"
    r = run()
    assert r.returncode == 1
    assert "ERROR radarr /indexer: list expected" in r.stdout
    assert "ERROR sonarr /indexer: list expected" in r.stdout


def test_invalid_rules_send_no_request(fake, run):
    rules = copy.deepcopy(RULES)
    rules["max_queued"] = -1
    r = run(rules=rules)
    assert r.returncode == 2 and fake.calls == []
