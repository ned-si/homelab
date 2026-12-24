"""apps/theater/qbittorrent-cleanup.yaml: the stale-download rules and the cleanup script.

Unit tests import cleanup.py from the ConfigMap. Integration tests run it against one fake
server that answers as qBittorrent, Sonarr, Radarr, Lidarr and LazyLibrarian and records every call.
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

MANIFEST = REPO / "apps/theater/qbittorrent-cleanup.yaml"
HOUR, DAY = 3600, 86400
STRIKE_PREFIX = "cleanup-strike-"


def configmap_key(key):
    return subprocess.run(["yq", f'.data["{key}"] | select(. != null)', str(MANIFEST)],
                          capture_output=True, text=True, check=True).stdout


SOURCE = configmap_key("cleanup.py")
IMPORTS = configmap_key("imports.py")
RULES = json.loads(configmap_key("rules.json"))
OWNER_ENV = {"SONARR_API_KEY": "s", "RADARR_API_KEY": "r", "LIDARR_API_KEY": "li", "LAZYLIBRARIAN_API_KEY": "l"}


@pytest.fixture(scope="module")
def cleanup(tmp_path_factory):
    path = tmp_path_factory.mktemp("cleanup") / "cleanup.py"
    path.write_text(SOURCE)
    (path.parent / "imports.py").write_text(IMPORTS)
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location("cleanup", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(path.parent))
    return mod


def torrent(n, state="metaDL", category="tv-shows", active=2 * HOUR, idle=None, tags="",
            private=None, force=False, progress=0, dlspeed=0):
    now = int(time.time())
    return {"hash": f"{n:040x}", "state": state, "progress": progress, "category": category,
            "tags": tags, "force_start": force, "private": private, "time_active": active,
            "last_activity": now - (active if idle is None else idle),
            "added_on": now - 10 * DAY + n, "dlspeed": dlspeed,
            "completion_on": now - DAY if progress >= 1 else -1, "content_path": f"/data/torrents/{category}/t{n}"}


def strikes(n):
    return f"{STRIKE_PREFIX}{n}" if n else ""


# Rules before the owners are read.

@pytest.mark.parametrize("active, verdict", [(59 * 60, "fresh"), (61 * 60, "candidate")])
def test_metadata_after_one_hour_of_active_time(cleanup, active, verdict):
    assert cleanup.classify(torrent(1, active=active), RULES, time.time()) == (verdict, None)


@pytest.mark.parametrize("active, idle, verdict", [
    (6 * HOUR, 5 * HOUR, "fresh"),
    (6 * HOUR, 7 * HOUR, "candidate"),
    (5 * HOUR, 7 * HOUR, "fresh"),  # queued time does not count as active time
])
def test_stalled_after_six_hours_without_data(cleanup, active, idle, verdict):
    t = torrent(1, state="stalledDL", active=active, idle=idle, private=False)
    assert cleanup.classify(t, RULES, time.time()) == (verdict, None)


@pytest.mark.parametrize("state, extra", [
    ("queuedDL", {}), ("stoppedDL", {}), ("stalledUP", {}), ("uploading", {}), ("checkingDL", {}),
    ("moving", {}), ("error", {}), ("missingFiles", {}), ("downloading", {}),
    ("forcedDL", {"force": True, "dlspeed": 5000}),
    ("metaDL", {"progress": 1}),
])
def test_other_states_and_complete_torrents_are_never_candidates(cleanup, state, extra):
    t = torrent(1, state=state, active=3 * DAY, idle=3 * DAY, **extra)
    assert cleanup.classify(t, RULES, time.time()) == ("fresh", None)


@pytest.mark.parametrize("kwargs, reason", [
    ({"category": "films-4k"}, "protected-category"),  # no metadata after 2 h: still never touched
    ({"category": "films-4k", "state": "stalledDL", "idle": DAY, "active": DAY}, "protected-category"),
    ({"category": "films-4k", "state": "forcedMetaDL", "force": True}, "protected-category"),
    ({"state": "forcedMetaDL", "force": True}, "forced"),
    ({"state": "forcedDL", "force": True, "idle": DAY, "active": DAY}, "forced"),
    ({"state": "stalledDL", "private": True, "idle": DAY, "active": DAY}, "private"),
    ({"category": "private"}, "private"),
    ({"category": ""}, "uncategorised"),
    ({"category": "movies-editions"}, "no-owner"),
    ({"tags": "ed-3"}, "tagged"),
    ({"tags": "cleanup-strike-2, books-run-1"}, "tagged"),
])
def test_protections(cleanup, kwargs, reason):
    assert cleanup.classify(torrent(1, **kwargs), RULES, time.time()) == ("protected", reason)


@pytest.mark.parametrize("change", [
    lambda t: t.pop("time_active"),
    lambda t: t.update(hash="xyz"),
    lambda t: t.update(force_start="false"),
    lambda t: t.update(private="no"),
    lambda t: t.pop("private"),
    lambda t: t.update(tags=None),
    lambda t: t.update(added_on=1.5),
    lambda t: t.pop("completion_on"),
    lambda t: t.update(content_path=None),
])
def test_invalid_torrent_is_protected(cleanup, change):
    t = torrent(1)
    change(t)
    assert cleanup.classify(t, RULES, time.time()) == ("protected", "invalid")


@pytest.mark.parametrize("record, kind, private, result", [
    (None, "arr", None, ("protected", "untracked")),
    ({"ids": [1], "indexers": ["C411 (Prowlarr)"]}, "arr", None, ("protected", "private-indexer")),
    ({"ids": [1], "indexers": ["iptorrents"]}, "arr", False, ("protected", "private-indexer")),
    ({"ids": [1], "indexers": []}, "arr", None, ("protected", "private-unknown")),
    ({"ids": [1], "indexers": []}, "arr", False, ("stale", None)),
    ({"ids": [1], "indexers": ["LimeTorrents (Prowlarr)"]}, "arr", None, ("stale", None)),
    ({"ids": [], "indexers": []}, "lazylibrarian", None, ("stale", None)),
])
def test_owner_confirmation(cleanup, record, kind, private, result):
    assert cleanup.confirm(torrent(1, private=private), record, kind, RULES) == result


def test_metadata_strikes_then_removal(cleanup):
    t = torrent(1)
    assert cleanup.next_tags(t, True, RULES) == ("cleanup-strike-1", [], False)
    t["tags"] = "cleanup-strike-1"
    assert cleanup.next_tags(t, True, RULES) == ("cleanup-strike-2", ["cleanup-strike-1"], False)
    t["tags"] = "cleanup-strike-2"
    assert cleanup.next_tags(t, True, RULES) == (None, [], True)


def test_strikes_cleared_when_not_stale(cleanup):
    t = torrent(1, tags="cleanup-strike-2")
    assert cleanup.next_tags(t, False, RULES) == (None, ["cleanup-strike-2"], False)
    assert cleanup.next_tags(torrent(2), False, RULES) == (None, [], False)


def test_torrent_resumed_from_the_queue_gets_six_sightings(cleanup):
    # Downloaded, queued for days, started again: stale on its first sighting.
    t = torrent(1, state="stalledDL", active=8 * HOUR, idle=4 * DAY, private=False)
    assert cleanup.classify(t, RULES, time.time()) == ("candidate", None)
    for n in range(1, 6):
        add, drop, now = cleanup.next_tags(t, True, RULES)
        assert (add, now) == (strikes(n), False)
        t["tags"] = add
    assert cleanup.next_tags(t, True, RULES) == (None, [], True)


def test_metadata_strikes_carry_over_into_stalled(cleanup):
    t = torrent(1, state="stalledDL", tags="cleanup-strike-2", private=False)
    assert cleanup.next_tags(t, True, RULES) == ("cleanup-strike-3", ["cleanup-strike-2"], False)


def test_rules_file_loads(cleanup, tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(RULES))
    assert cleanup.load_rules(str(path), OWNER_ENV) == RULES


@pytest.mark.parametrize("change, message", [
    (lambda r: r.update(metadata_hours=0.1), "metadata_hours"),
    (lambda r: r.update(stalled_hours=200), "stalled_hours"),
    (lambda r: r.update(metadata_strikes=0), "metadata_strikes"),
    (lambda r: r.update(stalled_strikes=2), "stalled_strikes"),
    (lambda r: r.update(stalled_strikes=6.0), "stalled_strikes"),
    (lambda r: r.update(max_removals=True), "max_removals"),
    (lambda r: r.update(max_removals=51), "max_removals"),
    (lambda r: r.update(private_indexers=[]), "private_indexers"),
    (lambda r: r.update(private_indexers=[""]), "private_indexers"),
    (lambda r: r.pop("protected_categories"), "protected_categories: missing"),
    (lambda r: r.update(protected_categories="films-4k"), "protected_categories: list"),
    (lambda r: r.update(protected_categories=[""]), "protected_categories: list"),
    (lambda r: r["protected_categories"].append("movies"), "protected_categories: movies has an owner"),
    (lambda r: r.pop("owners"), "owners: missing"),
    (lambda r: r.update(extra=1), "extra: unknown key"),
    (lambda r: r.update(owners=[]), "owners"),
    (lambda r: r["owners"].update({"": r["owners"]["movies"]}), "empty category"),
    (lambda r: r["owners"]["movies"].update(app="readarr"), "owners.movies: app"),
    (lambda r: r["owners"]["movies"].update(kind="lazylibrarian"), "owners.movies: kind"),
    (lambda r: r["owners"]["music"].update(kind="lazylibrarian"), "owners.music: kind"),
    (lambda r: r["owners"]["music"].update(key_env="NOT_SET"), "owners.music: key_env"),
    (lambda r: r["owners"]["movies"].update(url="ftp://radarr"), "owners.movies: url"),
    (lambda r: r["owners"]["movies"].update(key_env="NOT_SET"), "owners.movies: key_env"),
    (lambda r: r["owners"]["movies"].pop("key_env"), "owners.movies"),
    (lambda r: r["owners"]["audiobooks"].update(url="http://other/api"), "owners.audiobooks: differs"),
    (lambda r: r.pop("imports"), "imports: missing"),
    (lambda r: r.update(imports=[]), "imports: object expected"),
    (lambda r: r["imports"].pop("save_root"), "imports.save_root: missing"),
    (lambda r: r["imports"].update(extra=1), "imports.extra: unknown key"),
    (lambda r: r["imports"].update(actions="false"), "imports.actions"),
    (lambda r: r["imports"].update(grace_minutes=9), "imports.grace_minutes"),
    (lambda r: r["imports"].update(grace_minutes=1441), "imports.grace_minutes"),
    (lambda r: r["imports"].update(max_imports=11), "imports.max_imports"),
    (lambda r: r["imports"].update(max_imports=1.0), "imports.max_imports"),
    (lambda r: r["imports"].update(max_removals=21), "imports.max_removals"),
    (lambda r: r["imports"].update(video_extensions=[]), "imports.video_extensions"),
    (lambda r: r["imports"].update(video_extensions=[".MKV"]), "imports.video_extensions"),
    (lambda r: r["imports"].update(dangerous_extensions=["exe"]), "imports.dangerous_extensions"),
    (lambda r: r["imports"]["dangerous_extensions"].append(".mkv"), "imports.video_extensions: overlaps"),
    (lambda r: r["imports"].update(kids_profiles=[""]), "imports.kids_profiles"),
    (lambda r: r["imports"].update(edition_profiles="HD-Original Extended"), "imports.edition_profiles"),
    (lambda r: r["imports"].update(kids_language=""), "imports.kids_language"),
    (lambda r: r["imports"].update(save_root="/data/torrents"), "imports.save_root"),
    (lambda r: r["imports"].update(save_root="/"), "imports.save_root"),
])
def test_invalid_rules(cleanup, tmp_path, change, message):
    rules = copy.deepcopy(RULES)
    change(rules)
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(rules))
    with pytest.raises(cleanup.RulesError, match=message):
        cleanup.load_rules(str(path), OWNER_ENV)


# The script against fake servers.

class Fake:
    """One server for qBittorrent, Sonarr, Radarr, Lidarr and LazyLibrarian, routed by path."""

    def __init__(self):
        self.torrents = []
        self.transfer = {"connection_status": "firewalled", "dl_info_speed": 1000, "up_info_speed": 2000}
        self.queues = {"sonarr": [], "radarr": [], "lidarr": []}
        self.settings = {app: {"autoRedownloadFailed": True, "autoRedownloadFailedFromInteractiveSearch": True}
                         for app in self.queues}
        self.blacklist_failed = [1]
        self.history = []
        self.failing = set()
        self.keep_in_client = False
        self.drop_on_clear = False  # the app removes the torrent even with removeFromClient=false
        self.push_failing = set()
        self.calls = []

    def find(self, h):
        return next((t for t in self.torrents if t["hash"] == h), None)

    def tags(self, h):
        return self.find(h)["tags"]

    def arr_extra(self, app, method, path, query, raw):
        """(status, body) for the routes a subclass adds, or None."""
        return None

    def calls_to(self, method, path):
        return [c for c in self.calls if c[0] == method and c[1] == path]

    def writes(self):
        """Writes to qBittorrent and the owners; the pushes are in pushes()."""
        return [c for c in self.calls if c[0] != "GET" and c[1] != "/api/v2/auth/login"
                and not c[1].startswith("/metrics/")]

    def pushes(self, group="qbittorrent-cleanup"):
        """(method, {series: value}) per push to the Pushgateway group."""
        out = []
        for method, path, _, raw in self.calls:
            if path == f"/metrics/job/{group}":
                series = dict(ln.rsplit(" ", 1) for ln in raw.splitlines() if ln and not ln.startswith("#"))
                out.append((method, series))
        return out

    def start(self):
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def reply(self, status, body=None):
                data = b"" if body is None else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                if self.path.startswith("/api/v2/auth/login"):
                    self.send_header("Set-Cookie", "SID=fake; path=/")
                self.end_headers()
                if status != 204:
                    self.wfile.write(data)

            def handle_any(self, method):
                url = urllib.parse.urlsplit(self.path)
                query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                form = {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
                fake.calls.append((method, url.path, query, raw))
                if url.path.startswith("/metrics/job/"):
                    return self.reply(500 if url.path.split("/")[-1] in fake.push_failing else 200)
                app = next((a for a in ("sonarr", "radarr", "lidarr", "lazylibrarian")
                            if url.path.startswith(f"/arr/{a}/")), None)
                if app in fake.failing:
                    return self.reply(500, {"error": "boom"})
                if app == "lazylibrarian":
                    return self.lazylibrarian(query)
                if app:
                    api = f"/arr/{app}/api/" + ("v1" if app == "lidarr" else "v3")
                    return self.arr(app, method, url.path.removeprefix(api), query, raw)
                return self.qbittorrent(method, url.path, query, form)

            def qbittorrent(self, method, path, query, form):
                if path == "/":
                    return self.reply(200, {})
                if path == "/api/v2/auth/login":
                    return self.reply(204)
                if path == "/api/v2/transfer/info":
                    return self.reply(200, fake.transfer)
                if path == "/api/v2/torrents/info":
                    hashes = set(query["hashes"].split("|")) if "hashes" in query else None
                    return self.reply(200, [t for t in fake.torrents if hashes is None or t["hash"] in hashes])
                if method == "POST" and path in ("/api/v2/torrents/addTags", "/api/v2/torrents/removeTags"):
                    for h in form["hashes"].split("|"):
                        t = fake.find(h)
                        held = [s.strip() for s in t["tags"].split(",") if s.strip()]
                        if path.endswith("addTags"):
                            held.append(form["tags"])
                        else:
                            held = [s for s in held if s != form["tags"]]
                        t["tags"] = ", ".join(held)
                    return self.reply(200)
                if method == "POST" and path == "/api/v2/torrents/delete":
                    gone = set(form["hashes"].split("|"))
                    fake.torrents = [t for t in fake.torrents if t["hash"] not in gone]
                    return self.reply(200)
                return self.reply(404)

            def arr(self, app, method, path, query, raw):
                if method == "GET" and path == "/config/downloadclient":
                    return self.reply(200, fake.settings[app])
                if method == "GET" and path == "/queue":
                    page, size = int(query["page"]), int(query["pageSize"])
                    records = fake.queues[app]
                    return self.reply(200, {"page": page, "pageSize": size, "totalRecords": len(records),
                                            "records": records[(page - 1) * size:page * size]})
                if method == "DELETE" and path == "/queue/bulk":
                    ids = set(json.loads(raw)["ids"])
                    gone = {r["downloadId"].lower() for r in fake.queues[app] if r["id"] in ids}
                    fake.queues[app] = [r for r in fake.queues[app] if r["id"] not in ids]
                    client = query.get("removeFromClient") == "true"
                    if (client and not fake.keep_in_client) or fake.drop_on_clear:
                        fake.torrents = [t for t in fake.torrents if t["hash"] not in gone]
                    return self.reply(200, {})
                multi = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                extra = fake.arr_extra(app, method, path, multi, raw)
                return self.reply(*extra) if extra else self.reply(404)

            def lazylibrarian(self, query):
                if query.get("apikey") != OWNER_ENV["LAZYLIBRARIAN_API_KEY"]:
                    return self.reply(200, "Invalid api key")
                if query["cmd"] == "readCFG" and query.get("name") == "blacklist_failed":
                    return self.reply(200, fake.blacklist_failed)
                if query["cmd"] == "getHistory":
                    return self.reply(200, fake.history)
                return self.reply(200, "Unknown command")

            def do_GET(self):
                self.handle_any("GET")

            def do_POST(self):
                self.handle_any("POST")

            def do_DELETE(self):
                self.handle_any("DELETE")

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
    script = tmp_path / "cleanup.py"
    script.write_text(SOURCE)
    (tmp_path / "imports.py").write_text(IMPORTS)

    def go(dry=False, rules=None):
        text = json.dumps(RULES if rules is None else rules)
        for app, port in (("sonarr", 8989), ("radarr", 7878), ("lidarr", 8686), ("lazylibrarian", 5299)):
            text = text.replace(f"http://{app}.theater.svc.cluster.local:{port}", f"http://127.0.0.1:{fake.port}")
        path = tmp_path / "rules.json"
        path.write_text(text)
        env = dict(os.environ, **OWNER_ENV, RULES=str(path), DRY_RUN="1" if dry else "0",
                   QBITTORRENT_USER="cleanup", QBITTORRENT_PASS="x")
        env["QBITTORRENT_URL"] = env["PUSHGATEWAY"] = f"http://127.0.0.1:{fake.port}"
        return subprocess.run([sys.executable, str(script)], capture_output=True, text=True, env=env, timeout=60)
    return go


def queue_record(rid, t, indexer="LimeTorrents (Prowlarr)"):
    return {"id": rid, "downloadId": t["hash"].upper(), "indexer": indexer}


def snatched(t, aux="eBook"):
    return {"DownloadID": t["hash"], "Status": "Snatched", "BookID": "b1", "AuxInfo": aux}


def deletes(fake, app):
    return fake.calls_to("DELETE", f"/arr/{app}/api/v3/queue/bulk")


def test_metadata_strikes_then_sonarr_removal(fake, run):
    t = torrent(1)
    fake.torrents = [t]
    fake.queues["sonarr"] = [queue_record(7, t)]
    for n in (1, 2):
        r = run()
        assert r.returncode == 0, r.stdout + r.stderr
        assert fake.tags(t["hash"]) == strikes(n)
        assert f"strike {t['hash']} tv-shows metaDL {n}/3" in r.stdout
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    (call,) = deletes(fake, "sonarr")
    assert call[2] == {"removeFromClient": "true", "blocklist": "true", "skipRedownload": "false"}
    assert json.loads(call[3]) == {"ids": [7]}
    assert fake.torrents == []
    assert f"removed {t['hash']} tv-shows metaDL via sonarr" in r.stdout
    assert "removed 1 (lazylibrarian 0, lidarr 0, radarr 0, sonarr 1)" in r.stdout
    assert fake.calls_to("POST", "/api/v2/torrents/delete") == []


def test_metadata_strikes_then_lidarr_removal(fake, run):
    t = torrent(1, category="music")
    fake.torrents = [t]
    fake.queues["lidarr"] = [queue_record(9, t)]
    for _ in (1, 2):
        assert run().returncode == 0
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    (call,) = fake.calls_to("DELETE", "/arr/lidarr/api/v1/queue/bulk")
    assert call[2] == {"removeFromClient": "true", "blocklist": "true", "skipRedownload": "false"}
    assert json.loads(call[3]) == {"ids": [9]}
    assert fake.torrents == []
    assert f"removed {t['hash']} music metaDL via lidarr" in r.stdout


def test_strikes_cleared_when_downloading_again(fake, run):
    t = torrent(1, state="downloading", tags="cleanup-strike-2")
    fake.torrents = [t]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake.tags(t["hash"]) == ""
    assert fake.calls_to("GET", "/arr/sonarr/api/v3/queue") == []


@pytest.mark.parametrize("kwargs", [
    {"tags": "cleanup-strike-1, ed-3"},
    {"tags": "cleanup-strike-1", "progress": 1, "state": "stalledUP"},
    {"tags": "cleanup-strike-1", "state": "forcedMetaDL", "force": True},
])
def test_struck_torrent_that_gets_protected_loses_its_strikes(fake, run, kwargs):
    t = torrent(1, **kwargs)
    fake.torrents = [t]
    fake.queues["sonarr"] = [queue_record(7, t)]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert STRIKE_PREFIX not in fake.tags(t["hash"])
    assert fake.calls_to("POST", "/api/v2/torrents/addTags") == []
    assert deletes(fake, "sonarr") == []


def test_protected_torrents_get_no_strike(fake, run):
    fake.torrents = [
        torrent(1, state="forcedMetaDL", force=True),
        torrent(2, state="stalledDL", private=True, active=DAY, idle=DAY),
        torrent(3, category="private"),
        torrent(4, category=""),
        torrent(5, category="movies-editions"),
        torrent(6, category="games"),
        torrent(7, tags="ed-3"),
        torrent(8, tags="cleanup-strike-2"),   # owner record from a private indexer
        torrent(9, tags="cleanup-strike-2"),   # no indexer and no metadata yet
        torrent(10, category="movies", tags="cleanup-strike-2"),  # untracked
        torrent(11, category="films-4k", tags="cleanup-strike-2", active=DAY),
    ]
    fake.queues["sonarr"] = [queue_record(1, fake.torrents[7], "C411 (Prowlarr)"),
                             queue_record(2, fake.torrents[8], None)]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake.calls_to("POST", "/api/v2/torrents/addTags") == []
    assert fake.calls_to("POST", "/api/v2/torrents/delete") == []
    assert deletes(fake, "sonarr") == deletes(fake, "radarr") == []
    assert len(fake.torrents) == 11
    assert all(STRIKE_PREFIX not in t["tags"] for t in fake.torrents)
    assert ("protected 11 (forced 1, no-owner 2, private 2, private-indexer 1, private-unknown 1, "
            "protected-category 1, tagged 1, uncategorised 1, untracked 1)") in r.stdout


def test_at_most_ten_removals_oldest_first(fake, run):
    fake.torrents = [torrent(n, category="ebooks", tags="cleanup-strike-2") for n in range(1, 13)]
    fake.history = [snatched(t) for t in fake.torrents]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    removed = [c[3] for c in fake.calls_to("POST", "/api/v2/torrents/delete")]
    assert len(removed) == 10
    # torrent(n) is added n seconds after torrent(n - 1): 11 and 12 are the youngest.
    assert [t["hash"] for t in fake.torrents] == [f"{11:040x}", f"{12:040x}"]
    assert all(t["tags"] == "cleanup-strike-2" for t in fake.torrents)
    assert all("deleteFiles=true" in body for body in removed)


@pytest.mark.parametrize("transfer, line", [
    ({"connection_status": "disconnected", "dl_info_speed": 0, "up_info_speed": 500}, "disconnected: no strikes"),
    ({"connection_status": "firewalled", "dl_info_speed": 0, "up_info_speed": 0}, "no transfer: no strikes"),
])
def test_no_strikes_while_nothing_moves(fake, run, transfer, line):
    fake.transfer = transfer
    due, fresh = torrent(1, tags="cleanup-strike-2"), torrent(2, state="downloading", tags="cleanup-strike-1")
    fake.torrents = [due, fresh]
    fake.queues["sonarr"] = [queue_record(7, due)]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert line in r.stdout
    assert fake.writes() == []
    assert not any(c[1].startswith("/arr/") for c in fake.calls)
    ((method, series),) = fake.pushes()  # a complete run: the figures and the success time
    assert method == "POST"
    assert series["qbittorrent_download_speed_bytes"] == str(transfer["dl_info_speed"])
    assert "qbittorrent_cleanup_last_success_timestamp_seconds" in series
    assert fake.pushes("qbittorrent-cleanup-event") == []


def test_pack_removed_in_one_bulk_call(fake, run):
    t = torrent(1, tags="cleanup-strike-2")
    fake.torrents = [t]
    fake.queues["sonarr"] = [queue_record(rid, t) for rid in (11, 12, 13)]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    (call,) = deletes(fake, "sonarr")
    assert json.loads(call[3]) == {"ids": [11, 12, 13]}


def test_lazylibrarian_hash_on_two_rows_removed_once(fake, run):
    t = torrent(1, category="audiobooks", tags="cleanup-strike-2")
    fake.torrents = [t]
    fake.history = [snatched(t, "eBook"), snatched(t, "AudioBook"),
                    {"DownloadID": None, "Status": "Failed"}, {"DownloadID": "f" * 40, "Status": "Seeding"}]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    (call,) = fake.calls_to("POST", "/api/v2/torrents/delete")
    assert urllib.parse.parse_qs(call[3]) == {"hashes": [t["hash"]], "deleteFiles": ["true"]}
    assert f"removed {t['hash']} audiobooks metaDL via lazylibrarian" in r.stdout


def test_lazylibrarian_only_snatched_rows_own_a_torrent(fake, run):
    t = torrent(1, category="ebooks", tags="cleanup-strike-2")
    fake.torrents = [t]
    fake.history = [dict(snatched(t), Status="Seeding")]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake.calls_to("POST", "/api/v2/torrents/delete") == []
    assert "untracked 1" in r.stdout


def test_torrent_left_after_the_owner_call_is_deleted(fake, run):
    fake.keep_in_client = True
    t = torrent(1, category="movies", tags="cleanup-strike-2")
    fake.torrents = [t]
    fake.queues["radarr"] = [queue_record(3, t)]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(deletes(fake, "radarr")) == 1
    assert len(fake.calls_to("POST", "/api/v2/torrents/delete")) == 1
    assert fake.torrents == []
    assert f"deleted {t['hash']} in qBittorrent after radarr" in r.stdout


@pytest.mark.parametrize("category, setup, setting", [
    ("tv-shows", lambda f: f.settings["sonarr"].update(autoRedownloadFailed=False), "autoRedownloadFailed is off"),
    ("tv-shows", lambda f: f.settings["sonarr"].update(autoRedownloadFailedFromInteractiveSearch=False),
     "autoRedownloadFailedFromInteractiveSearch is off"),
    ("ebooks", lambda f: setattr(f, "blacklist_failed", [0]), "blacklist_failed is [0], not [1]"),
])
def test_owner_setting_off_removes_nothing(fake, run, category, setup, setting):
    setup(fake)
    t = torrent(1, category=category, tags="cleanup-strike-2")
    fake.torrents = [t]
    fake.queues["sonarr"] = [queue_record(7, t)]
    fake.history = [snatched(t)]
    r = run()
    assert r.returncode == 1, r.stdout + r.stderr
    assert setting in r.stdout
    assert deletes(fake, "sonarr") == []
    assert fake.calls_to("POST", "/api/v2/torrents/delete") == []
    assert fake.tags(t["hash"]) == "cleanup-strike-2"


def test_owner_error_leaves_its_torrents_and_others_proceed(fake, run):
    fake.failing = {"radarr"}
    film = torrent(1, category="movies", tags="cleanup-strike-2")
    fresh_film = torrent(2, category="movies", state="downloading", tags="cleanup-strike-1")
    show = torrent(3, tags="cleanup-strike-2")
    fake.torrents = [film, fresh_film, show]
    fake.queues["sonarr"] = [queue_record(7, show)]
    r = run()
    assert r.returncode == 1, r.stdout + r.stderr
    assert "ERROR radarr: /config/downloadclient: HTTP 500" in r.stdout
    assert len(deletes(fake, "sonarr")) == 1
    assert deletes(fake, "radarr") == []
    assert [t["hash"] for t in fake.torrents] == [film["hash"], fresh_film["hash"]]
    assert fake.tags(film["hash"]) == "cleanup-strike-2"
    assert fake.tags(fresh_film["hash"]) == "cleanup-strike-1"
    # An errored run: POST keeps the last success time the Pushgateway holds.
    ((method, series),) = fake.pushes()
    assert method == "POST"
    assert "qbittorrent_cleanup_last_success_timestamp_seconds" not in series
    assert series['qbittorrent_cleanup_removed{owner="sonarr"}'] == "1"
    ((_, event),) = fake.pushes("qbittorrent-cleanup-event")
    assert 'result="failed"' in next(iter(event))


def test_stale_pass_stands_when_the_import_pass_fails(fake, run):
    # This fake knows no import route: the import pass fails on its blocked download.
    stale, done = torrent(1, tags="cleanup-strike-2"), torrent(2, state="stalledUP", progress=1)
    fake.torrents = [stale, done]
    fake.queues["sonarr"] = [queue_record(7, stale),
                             dict(queue_record(8, done), status="completed", trackedDownloadState="importBlocked",
                                  seriesId=1, episodeId=1)]
    r = run()
    assert r.returncode == 1, r.stdout + r.stderr
    (call,) = deletes(fake, "sonarr")
    assert json.loads(call[3]) == {"ids": [7]}
    assert f"removed {stale['hash']} tv-shows metaDL via sonarr" in r.stdout
    assert f"ERROR sonarr: /manualimport: HTTP 404: {done['hash'].upper()}" in r.stdout
    ((_, figures),) = fake.pushes()
    assert figures['qbittorrent_cleanup_removed{owner="sonarr"}'] == "1"
    assert figures['qbittorrent_import_blocked{owner="sonarr",reason="unknown",decision="leave"}'] == "1"
    assert "qbittorrent_cleanup_last_success_timestamp_seconds" not in figures


def test_invalid_rules_send_no_request(fake, run):
    r = run(rules=dict(RULES, metadata_strikes=0))
    assert r.returncode == 2, r.stdout + r.stderr
    assert "rules.json: metadata_strikes" in r.stdout
    assert fake.calls == []


def test_invalid_torrent_is_reported_and_left(fake, run):
    bad = torrent(1, tags="cleanup-strike-2")
    bad["time_active"] = "long"
    fake.torrents = [bad]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"WARNING invalid torrent {bad['hash']}" in r.stdout
    assert fake.writes() == []


def test_dry_run_only_reads(fake, run):
    show, book = torrent(1, tags="cleanup-strike-2"), torrent(2, category="ebooks", tags="cleanup-strike-2")
    new, done = torrent(3), torrent(4, state="downloading", tags="cleanup-strike-1")
    fake.torrents = [show, book, new, done]
    fake.queues["sonarr"] = [queue_record(7, show), queue_record(8, new)]
    fake.history = [snatched(book)]
    r = run(dry=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake.writes() == []
    assert {c[2]["cmd"] for c in fake.calls if c[1] == "/arr/lazylibrarian/api"} == {"readCFG", "getHistory"}
    assert f"would remove {show['hash']} tv-shows metaDL via sonarr" in r.stdout
    assert f"would remove {book['hash']} ebooks metaDL via lazylibrarian" in r.stdout
    assert f"would strike {new['hash']} tv-shows metaDL 1/3" in r.stdout
    assert f"would clear {done['hash']} tv-shows" in r.stdout
    assert "dry run: stale 3, struck 1, removed 2" in r.stdout
    assert len(fake.torrents) == 4
    assert not any(c[1].startswith("/metrics/") for c in fake.calls)


# Signals: the Pushgateway figures and the Automation event.

def test_downloads_counts_auto_managed_incomplete_ones(cleanup):
    ts = [torrent(1, state="queuedDL"), torrent(2, state="queuedDL", force=True),
          torrent(3, state="downloading"), torrent(4, state="stalledDL", private=False), torrent(5),
          torrent(6, state="forcedDL", force=True), torrent(7, state="stalledUP", progress=1),
          torrent(8, state="stoppedDL"), {"hash": "bad"}]
    assert cleanup.downloads(ts) == {"queued": 1, "started": 3}


def test_metrics_text(cleanup):
    lines = cleanup.metrics_text(0, {"queued": 4, "started": 10}, {"sonarr": 1, "radarr": 0},
                                 {"untracked": 2}, finished=1700000000.4).splitlines()
    assert "qbittorrent_download_speed_bytes 0" in lines
    assert 'qbittorrent_downloads{state="queued"} 4' in lines
    assert 'qbittorrent_downloads{state="started"} 10' in lines
    assert 'qbittorrent_cleanup_removed{owner="sonarr"} 1' in lines
    assert 'qbittorrent_cleanup_removed{owner="radarr"} 0' in lines
    assert 'qbittorrent_cleanup_protected{reason="untracked"} 2' in lines
    assert 'qbittorrent_cleanup_protected{reason="invalid"} 0' in lines
    assert len([ln for ln in lines if ln.startswith("qbittorrent_cleanup_protected{")]) == len(cleanup.REASONS)
    assert "qbittorrent_cleanup_last_success_timestamp_seconds 1700000000" in lines
    assert "last_success" not in cleanup.metrics_text(0, {"queued": 0, "started": 0}, {}, {})


def test_complete_run_pushes_the_event_then_the_figures(fake, run):
    t = torrent(1, tags="cleanup-strike-2")
    fake.torrents = [t, torrent(2, state="queuedDL"), torrent(3, state="downloading")]
    fake.queues["sonarr"] = [queue_record(7, t)]
    before = int(time.time())
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert [c[1] for c in fake.calls if c[1].startswith("/metrics/")] == [
        "/metrics/job/qbittorrent-cleanup-event", "/metrics/job/qbittorrent-cleanup"]
    ((method, event),) = fake.pushes("qbittorrent-cleanup-event")
    assert method == "PUT"
    ((series, value),) = event.items()
    assert series == ('automation_event_timestamp_seconds{source="qbittorrent-cleanup",kind="cleanup",'
                      'app="theater",what="1 stale download removed",result="ok",url="/d/homelab-automation"}')
    assert int(value) >= before
    ((method, figures),) = fake.pushes()
    assert method == "POST"
    assert figures["qbittorrent_download_speed_bytes"] == "1000"
    assert figures['qbittorrent_downloads{state="queued"}'] == "1"
    assert figures['qbittorrent_downloads{state="started"}'] == "2"
    assert figures['qbittorrent_cleanup_removed{owner="sonarr"}'] == "1"
    assert figures['qbittorrent_cleanup_removed{owner="lazylibrarian"}'] == "0"
    assert int(figures["qbittorrent_cleanup_last_success_timestamp_seconds"]) >= before


def test_run_without_removals_pushes_no_event(fake, run):
    fake.torrents = [torrent(1, state="downloading")]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake.pushes("qbittorrent-cleanup-event") == []
    ((_, figures),) = fake.pushes()
    assert "qbittorrent_cleanup_last_success_timestamp_seconds" in figures


@pytest.mark.parametrize("failing", ["qbittorrent-cleanup", "qbittorrent-cleanup-event"])
def test_failed_push_fails_the_run(fake, run, failing):
    fake.push_failing = {failing}
    t = torrent(1, tags="cleanup-strike-2")
    fake.torrents = [t]
    fake.queues["sonarr"] = [queue_record(7, t)]
    r = run()
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"WARNING push {failing}: HTTP Error 500" in r.stdout
    # A failed event push: the figures go without the success time.
    ((_, figures),) = fake.pushes()
    assert ("qbittorrent_cleanup_last_success_timestamp_seconds" in figures) == (failing == "qbittorrent-cleanup")
