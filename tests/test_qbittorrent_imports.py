"""apps/theater/qbittorrent-cleanup.yaml: the blocked-import pass (imports.py).

Table tests drive decide() and importable() alone. Integration tests run cleanup.py
against the cleanup tests' fake server, extended with the routes the pass uses.
"""
import copy
import importlib.util
import json
import os
import subprocess
import sys
import time

import pytest

from conftest import FIXTURES
from test_qbittorrent_cleanup import DAY, HOUR, IMPORTS, OWNER_ENV, RULES, SOURCE, Fake

QUEUE = json.loads((FIXTURES / "sonarr-4.0.20-queue-blocked.json").read_text())["records"][0]
SCAN = json.loads((FIXTURES / "sonarr-4.0.20-manualimport.json").read_text())[0]
RADARR_SCAN = json.loads((FIXTURES / "radarr-7.0.3-manualimport.json").read_text())[0]
SERIES, FILM = 101, 301
DANGER = "Caution: Found executable file with extension: '.exe'"


@pytest.fixture(scope="module")
def imp(tmp_path_factory):
    path = tmp_path_factory.mktemp("imports") / "imports.py"
    path.write_text(IMPORTS)
    spec = importlib.util.spec_from_file_location("imports_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def tor(n=1, category="tv-shows", private=False, force=False, tags="", done=2 * HOUR, path=None):
    now = int(time.time())
    return {"hash": f"{n:040x}", "state": "stalledUP", "progress": 1, "category": category, "tags": tags,
            "force_start": force, "private": private, "time_active": DAY, "last_activity": now,
            "added_on": now - 2 * DAY, "dlspeed": 0,
            "completion_on": done if done <= 0 else now - done,
            "content_path": path or f"/data/torrents/{category}/Release.{n}"}


def srec(rid, t, episode, messages=(), state="importBlocked", indexer="Example (Prowlarr)", series=SERIES):
    r = copy.deepcopy(QUEUE)
    r.update(id=rid, downloadId=t["hash"].upper(), seriesId=series, episodeId=episode, indexer=indexer,
             trackedDownloadState=state, statusMessages=[{"title": "Release", "messages": list(messages)}])
    return r


def rrec(rid, t, messages=(), film=FILM):
    r = srec(rid, t, 0, messages)
    for k in ("seriesId", "episodeId", "seasonNumber", "episodeHasFile"):
        r.pop(k)
    r["movieId"] = film
    return r


def sfile(t, episodes, name="e.mkv", rejections=(), languages=("English",), series=SERIES):
    f = copy.deepcopy(SCAN)
    f.update(path=f"{t['content_path']}/{name}", downloadId=t["hash"].upper(),
             series=dict(f["series"], id=series), episodes=[{"id": e, "seriesId": series} for e in episodes],
             rejections=[{"reason": r, "type": ty} for r, ty in rejections],
             languages=[{"id": 1, "name": n} for n in languages])
    return f


def rfile(t, name="f.mkv", rejections=(), film=FILM, languages=("English",)):
    f = copy.deepcopy(RADARR_SCAN)
    f.update(path=f"{t['content_path']}/{name}", downloadId=t["hash"].upper(), movie=dict(f["movie"], id=film),
             rejections=[{"reason": r, "type": ty} for r, ty in rejections],
             languages=[{"id": 1, "name": n} for n in languages])
    return f


def dl(imp, t, records, app="sonarr"):
    rec = {"downloadId": records[0]["downloadId"], "ids": [r["id"] for r in records],
           "indexers": [r["indexer"] for r in records], "completed": records}
    return imp.download(app, t, rec, records, RULES)


# The decision table, rule by rule.

T = tor()
SONARR = {
    "dangerous message": ([srec(1, T, 10, [DANGER])], [sfile(T, [10], "x.exe")], {10}, None, "standard",
                          "HD-Original", ("reject", "dangerous")),
    "dangerous file, no message": ([srec(1, T, 10)], [sfile(T, [10], "x.scr")], {10}, None, "standard",
                                   "HD-Original", ("reject", "dangerous")),
    "dangerous beats no targets": ([srec(1, T, 10, [DANGER])], [sfile(T, [10], "x.exe")], set(), True,
                                   "standard", "HD-Original", ("reject", "dangerous")),
    "environment message": ([srec(1, T, 10, ["Import failed, path does not exist or is not accessible by Sonarr: "
                                             "/data/torrents/tv-shows/Release.1"])], [], {10}, None, "standard",
                            "HD-Original", ("leave", "environment")),
    "temporary rejection": ([srec(1, T, 10)], [sfile(T, [10], rejections=[("Locked file", "temporary")])], {10},
                            None, "standard", "HD-Original", ("leave", "environment")),
    "already imported": ([srec(1, T, 10), srec(2, T, 11)], [sfile(T, [10], rejections=[("x", "permanent")])],
                         set(), True, "standard", "HD-Original", ("clear", "already-imported")),
    "not an upgrade": ([srec(1, T, 10)], [sfile(T, [10], rejections=[("Not a Custom Format upgrade", "permanent")])],
                       set(), False, "standard", "HD-Original", ("reject-no-search", "not-upgrade")),
    "two files on one episode": ([srec(1, T, 10)], [sfile(T, [10], "a.mkv"), sfile(T, [10], "b.mkv")], {10}, None,
                                 "standard", "HD-Original", ("leave", "ambiguous")),
    "two files on one episode, one also fine": ([srec(1, T, 10), srec(2, T, 11)],
                                                [sfile(T, [11], "c.mkv"), sfile(T, [10], "a.mkv"),
                                                 sfile(T, [10], "b.mkv")], {10, 11}, None, "standard",
                                                "HD-Original", ("leave", "ambiguous")),
    "importable": ([srec(1, T, 10)], [sfile(T, [10])], {10}, None, "standard", "HD-Original",
                   ("import", "importable")),
    "kids with French": ([srec(1, T, 10)], [sfile(T, [10], languages=["French", "English"])], {10}, None,
                         "standard", "HD-Kids-FR", ("import", "importable")),
    "kids without French": ([srec(1, T, 10)], [sfile(T, [10])], {10}, None, "standard", "HD-Kids-FR",
                            ("leave", "kids-fr-language")),
    "archive": ([srec(1, T, 10, ["Found archive file, might need to be extracted"])], [], {10}, None, "standard",
                "HD-Original", ("reject", "no-media")),
    "no files": ([srec(1, T, 10, ["No files found are eligible for import in /data/torrents/tv-shows/Release.1"])],
                 [], {10}, None, "standard", "HD-Original", ("reject", "no-media")),
    "no video file": ([srec(1, T, 10)], [sfile(T, [10], "e.nfo")], {10}, None, "standard", "HD-Original",
                      ("reject", "no-media")),
    "samples only": ([srec(1, T, 10)], [sfile(T, [10], rejections=[("Sample", "permanent")])], {10}, None,
                     "standard", "HD-Original", ("reject", "no-media")),
    "incomplete": ([srec(1, T, 10), srec(2, T, 11)], [sfile(T, [10], rejections=[("Not an upgrade", "permanent")])],
                   {11}, None, "standard", "HD-Original", ("reject", "incomplete")),
    "mismatch": ([srec(1, T, 10)], [sfile(T, [99], rejections=[("Unexpected episode", "permanent")])], {10}, None,
                 "standard", "HD-Original", ("reject", "mismatch")),
    "maps to nothing": ([srec(1, T, 10)], [sfile(T, [], rejections=[("Unknown Series", "permanent")])], {10}, None,
                        "standard", "HD-Original", ("reject", "mismatch")),
    "anime mismatch": ([srec(1, T, 10)], [sfile(T, [99], rejections=[("Unexpected episode", "permanent")])], {10},
                       None, "anime", "HD-Original", ("leave", "anime-mismatch")),
    "unknown rejection": ([srec(1, T, 10)], [sfile(T, [10], rejections=[("Unable to determine if file is a sample",
                                                                         "permanent")])], {10}, None, "standard",
                          "HD-Original", ("leave", "unknown")),
    "empty scan without a message": ([srec(1, T, 10)], [], {10}, None, "standard", "HD-Original",
                                     ("leave", "unknown")),
    # Release names and paths are cut before matching.
    "release name with Locked and Archive File": (
        [srec(1, T, 10, ["Episode 1x09 was not found in the grabbed release: Series Locked Archive File S01E09"])],
        [sfile(T, [99], rejections=[("Unexpected episode", "permanent")])], {10}, None, "standard", "HD-Original",
        ("reject", "mismatch")),
    "path with Locked and Archive File, empty scan": (
        [srec(1, T, 10, ["Episode 1x01 is in /data/torrents/tv-shows/Locked Archive File permission/x.mkv"])],
        [], {10}, None, "standard", "HD-Original", ("leave", "unknown")),
}


@pytest.mark.parametrize("records, scan, targets, before, kind, profile, want", SONARR.values(), ids=SONARR.keys())
def test_sonarr_table(imp, records, scan, targets, before, kind, profile, want):
    dec = imp.decide(dl(imp, T, records), scan, targets, before, kind, profile, RULES)
    assert (dec.decision, dec.reason) == want
    if want[0] == "import":
        assert dec.files == scan


F = tor(2, category="movies")
RADARR = {
    "edition pin": ([rrec(1, F)], [rfile(F)], {FILM}, "HD-Original Extended", ("leave", "edition-pin")),
    "edition pin, theatrical": ([rrec(1, F)], [rfile(F)], {FILM}, "HD-Original Theatrical", ("leave", "edition-pin")),
    "two files for the film": ([rrec(1, F)], [rfile(F, "a.mkv"), rfile(F, "b.mkv")], {FILM}, "HD-Original",
                               ("leave", "ambiguous")),
    "importable": ([rrec(1, F)], [rfile(F)], {FILM}, "HD-Original", ("import", "importable")),
    "kids without French": ([rrec(1, F)], [rfile(F)], {FILM}, "HD-Kids-FR", ("leave", "kids-fr-language")),
    "another film": ([rrec(1, F)], [rfile(F, film=999, rejections=[("Wrong movie", "permanent")])], {FILM},
                     "HD-Original", ("reject", "mismatch")),
}


@pytest.mark.parametrize("records, scan, targets, profile, want", RADARR.values(), ids=RADARR.keys())
def test_radarr_table(imp, records, scan, targets, profile, want):
    dec = imp.decide(dl(imp, F, records, "radarr"), scan, targets, None, None, profile, RULES)
    assert (dec.decision, dec.reason) == want


@pytest.mark.parametrize("t, records, reason", [
    (tor(private=True), [srec(1, T, 10, [DANGER])], "dangerous"),
    (tor(force=True), [srec(1, T, 10, [DANGER])], "dangerous"),
    (tor(private=None), [srec(1, T, 10, [DANGER])], "dangerous"),
    (tor(), [srec(1, T, 10, [DANGER], indexer="C411 (Prowlarr)")], "dangerous"),
])
def test_keep_seeding_torrent_is_never_rejected(imp, t, records, reason):
    dec = imp.decide(dl(imp, t, records), [], {10}, None, "standard", "HD-Original", RULES)
    assert dec == imp.Decision("leave", "keep-seeding", [], reason)


def test_keep_seeding_torrent_is_still_cleared(imp):
    t = tor(private=True)
    dec = imp.decide(dl(imp, t, [srec(1, t, 10)]), [], set(), True, "standard", "HD-Original", RULES)
    assert (dec.decision, dec.reason) == ("clear", "already-imported")


def test_malformed_status_messages_are_unknown(imp):
    r = srec(1, T, 10)
    r["statusMessages"] = [{"title": "x", "messages": "not a list"}]
    dec = imp.decide(dl(imp, T, [r]), [sfile(T, [10])], {10}, None, "standard", "HD-Original", RULES)
    assert (dec.decision, dec.reason) == ("leave", "unknown")


# What makes a file importable.

@pytest.mark.parametrize("change, ok", [
    (lambda f: None, True),
    (lambda f: f.update(rejections=[{"reason": "Not an upgrade", "type": "permanent"}]), False),
    (lambda f: f.update(path="/data/torrents/tv-shows/Other/e.mkv"), False),
    (lambda f: f.update(path="/data/torrents/tv-shows/Release.12/e.mkv"), False),  # sibling of Release.1
    (lambda f: f.update(path="/data/torrents/tv-shows/Release.1/../Release.12/e.mkv"), False),
    (lambda f: f.update(path=f["path"][:-4] + ".nfo"), False),
    (lambda f: f.update(series={"id": SERIES + 1}), False),
    (lambda f: f.update(episodes=[{"id": 10}, {"id": 12}]), False),  # 12 is not a target
    (lambda f: f.update(episodes=[]), False),
    (lambda f: f.update(languages="English"), False),
])
def test_importable(imp, change, ok):
    f = sfile(T, [10])
    change(f)
    assert imp.importable(f, dl(imp, T, [srec(1, T, 10)]), {10, 11}, "HD-Original", RULES) is ok


def test_single_file_torrent_path_is_the_content_path(imp):
    t = tor(path="/data/torrents/tv-shows/Release.1.mkv")
    f = sfile(t, [10])
    f["path"] = t["content_path"]
    assert imp.importable(f, dl(imp, t, [srec(1, t, 10)]), {10}, "HD-Original", RULES)


@pytest.mark.parametrize("languages, ok", [(["English"], False), (["English", "French"], True)])
def test_kids_profile_needs_french(imp, languages, ok):
    f = sfile(T, [10], languages=languages)
    assert imp.importable(f, dl(imp, T, [srec(1, T, 10)]), {10}, "HD-Kids-FR", RULES) is ok


@pytest.mark.parametrize("completion, due", [
    (lambda now: -1, False), (lambda now: 0, False), (lambda now: now - 59 * 60, False),
    (lambda now: now - 61 * 60, True),
    (lambda now: now + HOUR, False),  # the clock not set yet after a node start
])
def test_grace(imp, completion, due):
    now = time.time()
    t = tor()
    t["completion_on"] = int(completion(now))
    assert imp.candidate(t, RULES, now) is due


@pytest.mark.parametrize("change", [
    lambda t: t.update(tags="keep"), lambda t: t.update(category="private"),
    lambda t: t.update(category="movies-editions"), lambda t: t.update(category="films-4k"),
    lambda t: t.update(progress=0.99),
])
def test_not_a_candidate(imp, change):
    t = tor()
    change(t)
    assert not imp.candidate(t, RULES, time.time())


def test_strike_tags_do_not_keep_a_torrent_out(imp):
    assert imp.candidate(tor(tags="cleanup-strike-1"), RULES, time.time())


@pytest.mark.parametrize("message, cut", [
    ("Episode 1x01 was not found in the grabbed release: Locked Archive File", "Episode 1x01 was not found in the"),
    ("No files found are eligible for import in /data/torrents/Locked", "No files found are eligible for import in"),
    ("Caution: Found executable file with extension: '.exe'", "Caution: Found executable file with extension: '.exe'"),
])
def test_cut(imp, message, cut):
    assert imp.cut(message) == cut


def test_sonarr_entry_has_only_the_scanned_fields(imp):
    f = sfile(T, [10, 11])
    d = dl(imp, T, [srec(1, T, 10), srec(2, T, 11)])
    assert imp.entry(f, d) == {
        "path": f["path"], "folderName": f["folderName"], "seriesId": SERIES, "episodeIds": [10, 11],
        "releaseType": "singleEpisode", "quality": f["quality"], "languages": f["languages"],
        "releaseGroup": "GROUP", "indexerFlags": 0, "downloadId": T["hash"].upper()}


def test_radarr_entry_has_no_series_fields(imp):
    f = rfile(F)
    f.pop("folderName")
    assert imp.entry(f, dl(imp, F, [rrec(1, F)], "radarr")) == {
        "path": f["path"], "movieId": FILM, "quality": f["quality"], "languages": f["languages"],
        "releaseGroup": "GROUP", "indexerFlags": 0, "downloadId": F["hash"].upper()}


# The pass against fake servers.

class ImportFake(Fake):
    """The cleanup fake plus the routes the import pass reads and the ManualImport command."""

    def __init__(self):
        super().__init__()
        for c in self.settings.values():
            c["enableCompletedDownloadHandling"] = True
        self.media = {"sonarr": {"copyUsingHardlinks": True}, "radarr": {"copyUsingHardlinks": True}}
        self.profiles = {"sonarr": [{"id": 7, "name": "HD-Original"}, {"id": 8, "name": "HD-Kids-FR"}],
                         "radarr": [{"id": 7, "name": "HD-Original"}, {"id": 8, "name": "HD-Kids-FR"},
                                    {"id": 9, "name": "HD-Original Extended"},
                                    {"id": 10, "name": "HD-Original Theatrical"}]}
        self.scans = {}           # (app, downloadId) -> scan; a lower-case id gets [], like the apps
        self.imported = {}        # (app, downloadId) -> history records
        self.series = {SERIES: {"id": SERIES, "seriesType": "standard", "qualityProfileId": 7}}
        self.episodes = {}        # id -> hasFile
        self.movies = {}          # id -> {"id", "hasFile", "qualityProfileId"}
        self.gains_file = set()   # episode ids that have a file from their second read on
        self.reads = {}
        self.fills = True         # a ManualImport gives its items a file
        self.command_status = "completed"

    def episode(self, i):
        self.reads[i] = self.reads.get(i, 0) + 1
        return {"id": i, "hasFile": self.episodes[i] or (i in self.gains_file and self.reads[i] > 1)}

    def arr_extra(self, app, method, path, query, raw):
        q = {k: v[0] for k, v in query.items()}
        if method == "GET" and path == "/config/mediamanagement":
            return 200, self.media[app]
        if method == "GET" and path == "/qualityprofile":
            return 200, self.profiles[app]
        if method == "GET" and path == "/manualimport":
            return 200, self.scans.get((app, q["downloadId"]), [])
        if method == "GET" and path == "/history":
            return 200, {"page": 1, "pageSize": 100, "totalRecords": 0,
                         "records": self.imported.get((app, q["downloadId"]), [])}
        if method == "GET" and path.startswith("/series/"):
            return 200, self.series[int(path.split("/")[-1])]
        if method == "GET" and path == "/episode":
            return 200, [self.episode(int(i)) for i in query["episodeIds"]]
        if method == "GET" and path.startswith("/movie/"):
            return 200, self.movies[int(path.split("/")[-1])]
        if method == "POST" and path == "/command":
            body = json.loads(raw)
            if self.fills:
                for f in body["files"]:
                    for i in f.get("episodeIds", []):
                        self.episodes[i] = True
                    if "movieId" in f:
                        self.movies[f["movieId"]]["hasFile"] = True
            return 201, {"id": 5, "name": body["name"], "status": "queued"}
        if method == "GET" and path == "/command/5":
            return 200, {"id": 5, "status": self.command_status}
        return None

    def writes_to(self, *apps):
        return [c for c in self.calls if c[0] != "GET" and any(c[1].startswith(f"/arr/{a}/") for a in apps)]

    def blocked_show(self, n, episodes, scan=None, messages=(), have=(), imported=False, done=2 * HOUR, **kw):
        """A complete tv-shows torrent with one blocked record per episode."""
        t = tor(n, done=done, **kw)
        self.torrents.append(t)
        self.queues["sonarr"] += [srec(n * 100 + i, t, e, messages) for i, e in enumerate(episodes)]
        for e in episodes:
            self.episodes.setdefault(e, e in have)
        self.scans[("sonarr", t["hash"].upper())] = [sfile(t, [e]) for e in episodes] if scan is None else scan(t)
        if imported:
            self.imported[("sonarr", t["hash"].upper())] = [{"eventType": "downloadFolderImported"}]
        return t

    def blocked_film(self, n, profile=7, scan=None, messages=()):
        t = tor(n, category="movies")
        self.torrents.append(t)
        self.queues["radarr"].append(rrec(n * 100, t, messages, film=FILM + n))
        self.movies[FILM + n] = {"id": FILM + n, "hasFile": False, "qualityProfileId": profile}
        self.scans[("radarr", t["hash"].upper())] = [rfile(t, film=FILM + n)] if scan is None else scan(t)
        return t


def imports_rules(**change):
    rules = copy.deepcopy(RULES)
    rules["imports"].update(actions=True)
    rules["imports"].update(change)
    return rules


@pytest.fixture
def fake():
    f = ImportFake()
    f.start()
    yield f
    f.server.shutdown()


@pytest.fixture
def run(fake, tmp_path):
    (tmp_path / "cleanup.py").write_text(SOURCE)
    (tmp_path / "imports.py").write_text(IMPORTS)

    def go(rules=None, dry=False):
        text = json.dumps(imports_rules() if rules is None else rules)
        for app, port in (("sonarr", 8989), ("radarr", 7878), ("lidarr", 8686), ("lazylibrarian", 5299)):
            text = text.replace(f"http://{app}.theater.svc.cluster.local:{port}", f"http://127.0.0.1:{fake.port}")
        (tmp_path / "rules.json").write_text(text)
        env = dict(os.environ, **OWNER_ENV, RULES=str(tmp_path / "rules.json"), DRY_RUN="1" if dry else "0",
                   QBITTORRENT_USER="cleanup", QBITTORRENT_PASS="x")
        env["QBITTORRENT_URL"] = env["PUSHGATEWAY"] = f"http://127.0.0.1:{fake.port}"
        return subprocess.run([sys.executable, str(tmp_path / "cleanup.py")], capture_output=True, text=True,
                              env=env, timeout=120)
    return go


def bulk(fake, app="sonarr"):
    return [c[2] for c in fake.calls_to("DELETE", f"/arr/{app}/api/v3/queue/bulk")]


def commands(fake, app="sonarr"):
    return [json.loads(c[3]) for c in fake.calls_to("POST", f"/arr/{app}/api/v3/command")]


def test_scan_and_history_use_the_queue_download_id(fake, run):
    t = fake.blocked_show(1, [10], have={10}, imported=True)
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    (scan,) = fake.calls_to("GET", "/arr/sonarr/api/v3/manualimport")
    assert scan[2] == {"downloadId": t["hash"].upper(), "filterExistingFiles": "true"}
    (history,) = fake.calls_to("GET", "/arr/sonarr/api/v3/history")
    assert history[2]["downloadId"] == t["hash"].upper()
    assert f"clear {t['hash'].upper()} sonarr tv-shows: already-imported" in r.stdout


def test_import_is_one_manual_import_by_ids(fake, run):
    t = fake.blocked_show(1, [10, 11])
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    (body,) = commands(fake)
    assert (body["name"], body["importMode"]) == ("ManualImport", "copy")
    assert [(f["seriesId"], f["episodeIds"], f["downloadId"], f["releaseType"]) for f in body["files"]] == [
        (SERIES, [10], t["hash"].upper(), "singleEpisode"), (SERIES, [11], t["hash"].upper(), "singleEpisode")]
    assert fake.episodes == {10: True, 11: True}
    ((_, figures),) = fake.pushes()
    assert figures['qbittorrent_import_handled{owner="sonarr",action="imported"}'] == "2"
    assert figures['qbittorrent_import_blocked{owner="sonarr",reason="importable",decision="import"}'] == "1"
    assert figures["qbittorrent_import_actions_enabled"] == "1"
    ((method, event),) = fake.pushes("qbittorrent-cleanup-import-event")
    assert method == "PUT"
    assert next(iter(event)) == ('automation_event_timestamp_seconds{source="qbittorrent-cleanup",kind="import",'
                                 'app="theater",what="1 blocked import handled",result="ok",'
                                 'url="/d/homelab-automation"}')


def test_radarr_import(fake, run):
    t = fake.blocked_film(1)
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    ((f,),) = [b["files"] for b in commands(fake, "radarr")]
    assert f["movieId"] == FILM + 1 and f["downloadId"] == t["hash"].upper()
    assert not {"seriesId", "episodeIds", "releaseType"} & set(f)
    assert fake.movies[FILM + 1]["hasFile"]


def test_completed_command_without_file_fails_the_run(fake, run):
    fake.fills = False
    t = fake.blocked_show(1, [10])
    r = run()
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"ERROR import completed without file {t['hash'].upper()} sonarr" in r.stdout
    ((_, figures),) = fake.pushes()
    assert figures['qbittorrent_import_handled{owner="sonarr",action="imported"}'] == "0"


def test_failed_command_fails_the_run(fake, run):
    fake.command_status = "failed"
    t = fake.blocked_show(1, [10])
    r = run()
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"ERROR import failed {t['hash'].upper()} sonarr" in r.stdout


def test_target_that_gained_a_file_is_not_imported(fake, run):
    fake.gains_file = {10}
    t = fake.blocked_show(1, [10])
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert commands(fake) == []
    assert f"import skipped {t['hash'].upper()} sonarr" in r.stdout


def test_clear_keeps_the_torrent(fake, run):
    t = fake.blocked_show(1, [10, 11], have={10, 11}, imported=True, private=True, force=True)
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert bulk(fake) == [{"removeFromClient": "false", "blocklist": "false", "skipRedownload": "true"}]
    assert json.loads(fake.calls_to("DELETE", "/arr/sonarr/api/v3/queue/bulk")[0][3]) == {"ids": [100, 101]}
    assert fake.find(t["hash"]) is not None
    assert fake.calls_to("POST", "/api/v2/torrents/delete") == []


def test_torrent_gone_after_a_clear_fails_the_run(fake, run):
    fake.drop_on_clear = True
    t = fake.blocked_show(1, [10], have={10}, imported=True)
    r = run()
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"ERROR torrent {t['hash']} removed by sonarr" in r.stdout


def test_keep_seeding_reject_sends_nothing(fake, run):
    t = fake.blocked_show(1, [10], messages=[DANGER], private=True)
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake.writes() == []
    assert f"WARNING keep-seeding {t['hash'].upper()} sonarr: would reject (dangerous)" in r.stdout
    ((_, figures),) = fake.pushes()
    assert figures['qbittorrent_import_blocked{owner="sonarr",reason="keep-seeding",decision="leave"}'] == "1"
    assert 7000 <= int(figures["qbittorrent_import_left_age_seconds"]) <= 7300


@pytest.mark.parametrize("have, imported, query", [
    ((), False, {"removeFromClient": "true", "blocklist": "true", "skipRedownload": "false"}),
    ({10}, False, {"removeFromClient": "true", "blocklist": "true", "skipRedownload": "true"}),
])
def test_public_reject(fake, run, have, imported, query):
    fake.keep_in_client = True  # the pass deletes what the app left, inside save_root
    t = fake.blocked_show(1, [10], messages=[] if have else [DANGER], have=have, imported=imported,
                          scan=lambda t: [sfile(t, [10], rejections=[("Not a Custom Format upgrade", "permanent")])])
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert bulk(fake) == [query]
    assert fake.find(t["hash"]) is None
    assert f"deleted {t['hash']} in qBittorrent after sonarr" in r.stdout


def test_torrent_outside_save_root_is_not_deleted(fake, run):
    fake.keep_in_client = True
    t = fake.blocked_show(1, [10], messages=[DANGER], path="/data/torrents")
    r = run()
    assert r.returncode == 1, r.stdout + r.stderr
    assert fake.calls_to("POST", "/api/v2/torrents/delete") == []
    assert f"ERROR torrent {t['hash']} left by sonarr: content outside /data/torrents/, not deleted" in r.stdout


def test_no_request_touches_library_files_or_profiles(fake, run):
    fake.blocked_show(1, [10])                                       # import
    fake.blocked_show(2, [20], messages=[DANGER])                    # reject
    fake.blocked_show(3, [30], have={30}, imported=True)             # clear
    fake.blocked_film(4)                                             # import
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    paths = [c[1] for c in fake.calls]
    assert not any(p for p in paths if "episodefile" in p or "moviefile" in p or "rename" in p)
    writes = {(c[0], c[1].split("/api/v3")[1]) for c in fake.writes_to("sonarr", "radarr")}
    assert writes == {("POST", "/command"), ("DELETE", "/queue/bulk")}
    assert "imports: blocked 4 (clear 1, import 2, reject 1), imported 2, rejected 1, cleared 1" in r.stdout


@pytest.mark.parametrize("rules, dry", [(imports_rules(actions=False), False), (imports_rules(), True)])
def test_actions_off_and_dry_run_only_read(fake, run, rules, dry):
    a = fake.blocked_show(1, [10])
    b = fake.blocked_show(2, [20], messages=[DANGER])
    fake.blocked_show(3, [30], have={30}, imported=True)
    r = run(rules=rules, dry=dry)
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake.writes_to("sonarr", "radarr") == []
    assert fake.writes() == []
    assert f"would import {a['hash'].upper()} sonarr tv-shows: importable" in r.stdout
    assert f"would reject {b['hash'].upper()} sonarr tv-shows: dangerous" in r.stdout
    assert "imports (actions off): blocked 3" in r.stdout
    if not dry:
        ((_, figures),) = fake.pushes()
        assert figures["qbittorrent_import_actions_enabled"] == "0"
        assert figures['qbittorrent_import_blocked{owner="sonarr",reason="dangerous",decision="reject"}'] == "1"
        assert figures['qbittorrent_import_handled{owner="sonarr",action="rejected"}'] == "0"
        assert figures["qbittorrent_import_left_age_seconds"] == "0"
        assert fake.pushes("qbittorrent-cleanup-import-event") == []


@pytest.mark.parametrize("setting", ["enableCompletedDownloadHandling", "autoRedownloadFailed",
                                     "autoRedownloadFailedFromInteractiveSearch"])
def test_download_client_setting_off_stops_every_action(fake, run, setting):
    fake.settings["sonarr"][setting] = False
    fake.blocked_show(1, [10])
    fake.blocked_show(2, [20], messages=[DANGER])
    fake.blocked_film(3)
    r = run()
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"ERROR sonarr: {setting} is off: no blocked-import action for it" in r.stdout
    assert fake.writes_to("sonarr") == []
    assert len(commands(fake, "radarr")) == 1


@pytest.mark.parametrize("setup, message", [
    (lambda f: f.media["sonarr"].update(copyUsingHardlinks=False), "copyUsingHardlinks is off: no import for it"),
    (lambda f: f.profiles["sonarr"].pop(), "profile HD-Kids-FR missing: no import for it"),
])
def test_import_check_off_stops_imports_not_removals(fake, run, setup, message):
    setup(fake)
    fake.blocked_show(1, [10])
    fake.blocked_show(2, [20], messages=[DANGER])
    r = run()
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"ERROR sonarr: {message}" in r.stdout
    assert commands(fake) == []
    assert len(bulk(fake)) == 1


def test_caps_oldest_completion_first(fake, run):
    shows = [fake.blocked_show(n, [n * 10], done=(20 - n) * HOUR) for n in range(1, 5)]
    rejects = [fake.blocked_show(n, [n * 10], messages=[DANGER], done=(20 - n) * HOUR) for n in range(5, 11)]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    imported = [b["files"][0]["episodeIds"] for b in commands(fake)]
    assert imported == [[10], [20], [30]]
    assert f"deferred {shows[3]['hash'].upper()} tv-shows: over imports.max_imports" in r.stdout
    assert len(bulk(fake)) == 5
    assert f"deferred {rejects[5]['hash'].upper()} tv-shows: over imports.max_removals" in r.stdout
    assert fake.find(rejects[5]["hash"]) is not None


def test_owner_error_leaves_others(fake, run):
    fake.failing = {"radarr"}
    fake.blocked_film(1)
    fake.blocked_show(2, [20])
    r = run()
    assert r.returncode == 1, r.stdout + r.stderr
    assert "ERROR radarr: /config/downloadclient: HTTP 500" in r.stdout
    assert len(commands(fake)) == 1
    ((_, figures),) = fake.pushes()
    assert "qbittorrent_import_left_age_seconds" not in figures  # the last value stays


def test_scan_error_leaves_the_download(fake, run):
    t = fake.blocked_show(1, [10])
    fake.scans[("sonarr", t["hash"].upper())] = {"not": "a list"}
    r = run()
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"ERROR sonarr: /manualimport: list expected: {t['hash'].upper()}" in r.stdout
    assert f"leave {t['hash'].upper()} sonarr tv-shows: unknown" in r.stdout


def test_empty_scan_is_left_with_a_warning(fake, run):
    t = fake.blocked_show(1, [10], scan=lambda t: [])
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"WARNING empty scan {t['hash'].upper()} sonarr" in r.stdout
    assert fake.writes() == []


@pytest.mark.parametrize("record", [
    lambda t: srec(1, t, 10, state="importing"), lambda t: dict(srec(1, t, 10), status="downloading"),
    lambda t: srec(1, t, 10, state="failedPending"), lambda t: {k: v for k, v in srec(1, t, 10).items()
                                                                if k != "episodeId"},
])
def test_other_records_are_left_alone(fake, run, record):
    t = tor(1)
    fake.torrents = [t]
    fake.queues["sonarr"] = [record(t)]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake.calls_to("GET", "/arr/sonarr/api/v3/manualimport") == []
    assert "imports: blocked 0," in r.stdout


def test_lazylibrarian_snatched_complete_is_left(fake, run):
    t = tor(1, category="ebooks")
    fake.torrents = [t]
    fake.history = [{"DownloadID": t["hash"], "Status": "Snatched", "BookID": "b1"}]
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert {c[2]["cmd"] for c in fake.calls if c[1] == "/arr/lazylibrarian/api"} == {"readCFG", "getHistory"}
    assert fake.writes() == []
    ((_, figures),) = fake.pushes()
    assert figures['qbittorrent_import_blocked{owner="lazylibrarian",reason="ll-unprocessed",decision="leave"}'] == "1"


def test_import_pass_runs_while_nothing_moves(fake, run):
    fake.transfer = {"connection_status": "disconnected", "dl_info_speed": 0, "up_info_speed": 0}
    fake.blocked_show(1, [10])
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "disconnected: no strikes" in r.stdout
    assert len(commands(fake)) == 1
