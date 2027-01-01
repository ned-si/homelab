"""apps/theater/plex-label-sync/: the label mirror between Plex libraries.

Unit tests import label-sync.py; the run tests point it at a fake Plex.
"""
import http.server
import importlib.util
import json
import queue
import threading
import time
import urllib.parse

import pytest

from conftest import REPO

SOURCES = REPO / "apps/theater/plex-label-sync"


@pytest.fixture(scope="module")
def sync():
    spec = importlib.util.spec_from_file_location("label_sync", SOURCES / "label-sync.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def item(rk, guid, *ids):
    return {"ratingKey": rk, "guid": guid, "Guid": [{"id": i} for i in ids]}


def test_shipped_rules(sync):
    rules = sync.load_rules(str(SOURCES / "rules.json"))
    assert [p["target"] for p in rules["pairs"]] == ["Films (FR)", "Séries (FR)"]


@pytest.mark.parametrize("rules", [
    {"label": "", "pairs": [{"source": "A", "target": "B"}]},
    {"label": "x", "pairs": []},
    {"label": "x", "pairs": [{"source": "A", "target": "A"}]},
    {"label": "x", "pairs": [{"source": "A"}]},
    {"label": "x", "pairs": [{"source": "A", "target": "B"}], "extra": 1},
])
def test_rules_rejected(sync, tmp_path, rules):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(rules))
    with pytest.raises(sync.SyncError):
        sync.load_rules(str(path))


def test_keys_skip_per_item_guids(sync):
    assert sync.keys(item("1", "local://1", "tmdb://5")) == {"tmdb://5"}
    assert sync.keys(item("1", "plex://movie/a", "tmdb://5")) == {"plex://movie/a", "tmdb://5"}
    unmatched = dict(item("1", "local://1"), Media=[{"Part": [{"file": "/media/movies/a/a.mkv"}]}])
    assert sync.keys(unmatched) == {"file:///media/movies/a/a.mkv"}


def test_plan(sync):
    source = [item("1", "plex://a", "tmdb://1"), item("2", "plex://b", "tmdb://2"),
              item("3", "plex://c", "tmdb://3"), item("4", "local://4")]
    target = [item("11", "plex://a2", "tmdb://1"),   # labelled in source, matched by tmdb
              item("12", "plex://b", "imdb://x"),    # unlabelled in source, labelled here
              item("13", "plex://z"),                # matches nothing: left alone
              item("14", "plex://c")]                # labelled on both sides
    add, remove, missing = sync.plan(source, {"1", "3", "4"}, target, {"12", "13", "14"})
    assert (add, remove, missing) == (["11"], ["12"], ["4"])


def test_plan_editions_match_by_file(sync):
    def edition(rk, path):
        return dict(item(rk, "plex://e", "tmdb://9"), Media=[{"Part": [{"file": path}]}])

    source = [edition("1", "/m/film/film.mkv"), edition("2", "/m/film {edition-VF}/vf.mkv")]
    target = [edition("11", "/m/film/film.mkv"), edition("12", "/m/film {edition-VF}/vf.mkv")]
    add, remove, missing = sync.plan(source, {"2"}, target, {"11"})
    assert (add, remove, missing) == (["12"], ["11"], [])


def film(rk, added, folder, *ids):
    return dict(item(rk, ids[0], *ids), addedAt=added, Media=[{"Part": [{"file": f"{folder}/{rk}.mkv"}]}])


def remembered(sync, *items):
    return [sync.remember(i) for i in items]


def test_restore_passes_the_label_to_the_upgrade(sync):
    old = film("1", 100, "/m/Film (2020)", "plex://f", "tmdb://1")
    new = film("9", 200, "/m/Film (2020)", "plex://f", "tmdb://1")
    restores, ambiguous, memory = sync.restore(remembered(sync, old), [new], set(), 1000)
    assert (restores, ambiguous) == ({"9": "1"}, [])
    assert memory == remembered(sync, new)


def test_restore_forgets_a_label_removed_on_purpose(sync):
    kept = film("1", 100, "/m/Film (2020)", "plex://f")
    assert sync.restore(remembered(sync, kept), [kept], set(), 1000) == ({}, [], [])


@pytest.mark.parametrize("candidate", [
    film("9", 50, "/m/Film (2020)", "plex://f"),                  # added before the lost item
    film("9", 200, "/m/Film (2020) {edition-VF}", "plex://f"),    # a second edition's folder
    film("9", 200, "/m/Film (2020)", "plex://other"),             # another title
    item("9", "local://9"),                                       # no GUID to match on
])
def test_restore_keeps_waiting_without_a_replacement(sync, candidate):
    old = film("1", 100, "/m/Film (2020)", "plex://f")
    restores, ambiguous, memory = sync.restore(remembered(sync, old), [candidate], set(), 1000)
    assert (restores, ambiguous) == ({}, [])
    assert memory == [dict(sync.remember(old), lost=1000)]


def test_restore_skips_a_labelled_candidate_and_two_candidates(sync):
    old = film("1", 100, "/m/F", "plex://f")
    a, b = film("8", 200, "/m/F", "plex://f"), film("9", 300, "/m/F", "plex://f")
    assert sync.restore(remembered(sync, old), [a], {"8"}, 1000)[:2] == ({}, [])
    assert sync.restore(remembered(sync, old), [a, b], set(), 1000)[:2] == ({}, ["1"])


def test_restore_forgets_after_the_ttl(sync):
    lost = dict(sync.remember(film("1", 100, "/m/F", "plex://f")), lost=1000)
    assert sync.restore([lost], [], set(), 1000 + sync.LOST_TTL)[2] == [lost]
    assert sync.restore([lost], [], set(), 1001 + sync.LOST_TTL)[2] == []


def test_restore_shows_match_without_folders(sync):
    old = dict(item("1", "plex://show/s", "tvdb://3"), addedAt=100)
    new = dict(item("9", "plex://show/s", "tvdb://3"), addedAt=200)
    assert sync.restore(remembered(sync, old), [new], set(), 1000)[0] == {"9": "1"}


class FakePlex(http.server.BaseHTTPRequestHandler):
    """Plex and the Kubernetes API's state ConfigMap on one port."""
    sections, items, labels, puts, state, patches = {}, {}, {}, [], None, []
    STATE = "/api/v1/namespaces/theater/configmaps/plex-label-sync-state"

    def log_message(self, *a):
        pass

    def reply(self, doc, code=200):
        body = json.dumps(doc).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_PATCH(self):
        assert self.path == self.STATE and self.headers["Authorization"] == "Bearer k"
        assert self.headers["Content-Type"] == "application/merge-patch+json"
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakePlex.state = body["data"]["state.json"]
        FakePlex.patches.append(json.loads(FakePlex.state))
        self.reply({})

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path == self.STATE:
            assert self.headers["Authorization"] == "Bearer k"
            if self.state == "denied":
                return self.reply({}, 403)
            return self.reply({"data": {"state.json": self.state}} if self.state else {})
        assert self.headers["X-Plex-Token"] == "t"
        parts = u.path.strip("/").split("/")
        if u.path == "/library/sections":
            return self.reply({"MediaContainer": {"Directory": list(self.sections.values())}})
        if parts[:2] == ["library", "sections"] and parts[3] == "all":
            rows = self.items[parts[2]]
            if "label" in q:
                rows = [r for r in rows if q["label"] in self.labels.get(r["ratingKey"], [])]
            return self.reply({"MediaContainer": {"Metadata": rows}})
        if parts[:2] == ["library", "metadata"]:
            tags = [{"tag": t} for t in self.labels.get(parts[2], [])]
            return self.reply({"MediaContainer": {"Metadata": [{"ratingKey": parts[2], "Label": tags}]}})
        self.send_error(404)

    def do_PUT(self):
        u = urllib.parse.urlparse(self.path)
        FakePlex.puts.append((u.path, dict(urllib.parse.parse_qsl(u.query))))
        self.reply({})


@pytest.fixture()
def plex(sync, monkeypatch, tmp_path):
    FakePlex.sections = {
        "Movies": {"key": "1", "title": "Movies", "type": "movie"},
        "Films (FR)": {"key": "5", "title": "Films (FR)", "type": "movie"},
        "TV Shows": {"key": "2", "title": "TV Shows", "type": "show"},
        "Séries (FR)": {"key": "6", "title": "Séries (FR)", "type": "show"},
    }
    FakePlex.items = {
        "1": [item("100", "plex://a"), item("101", "plex://b")],
        "5": [item("500", "plex://a"), item("501", "plex://b")],
        "2": [item("200", "plex://s")],
        "6": [item("600", "plex://s")],
    }
    FakePlex.labels = {"100": ["kid"], "501": ["kid"], "200": ["kid"], "600": ["kid"], "500": ["other"]}
    FakePlex.puts, FakePlex.state, FakePlex.patches = [], None, []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakePlex)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"label": "kid", "pairs": [{"source": "Movies", "target": "Films (FR)"},
                                                           {"source": "TV Shows", "target": "Séries (FR)"}]}))
    sa = tmp_path / "sa"
    sa.mkdir()
    (sa / "token").write_text("k\n")
    (sa / "namespace").write_text("theater")
    url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(sync, "PLEX", url)
    monkeypatch.setattr(sync, "KUBE", url)
    monkeypatch.setattr(sync, "SA_DIR", str(sa))
    monkeypatch.setattr(sync, "RULES_FILE", str(rules))
    monkeypatch.setenv("PLEX_TOKEN", "t")
    yield FakePlex
    server.shutdown()


def test_run_adds_with_existing_labels_and_removes(sync, plex):
    assert sync.sync_once(False) == (0, {"1", "2"})
    assert plex.puts == [
        ("/library/sections/5/all", {"type": "1", "id": "500", "label.locked": "1",
                                     "label[0].tag.tag": "other", "label[1].tag.tag": "kid"}),
        ("/library/sections/5/all", {"type": "1", "id": "501", "label[].tag.tag-": "kid", "label.locked": "1"}),
    ]


def test_run_stores_the_labelled_items_once(sync, plex):
    sync.sync_once(False)
    assert plex.patches == [{"Movies": remembered(sync, item("100", "plex://a")),
                             "TV Shows": remembered(sync, item("200", "plex://s"))}]
    sync.sync_once(False)
    assert len(plex.patches) == 1   # unchanged: not written again


def test_run_restores_a_replaced_item_and_mirrors_it(sync, plex, capsys):
    old = film("100", 10, "/media/movies/A (2020)", "plex://a")
    plex.state = json.dumps({"Movies": remembered(sync, old)})
    plex.items["1"] = [film("102", 20, "/media/movies/A (2020)", "plex://a"), item("101", "plex://b")]
    plex.labels = {"501": ["kid"], "200": ["kid"], "600": ["kid"]}
    assert sync.sync_once(False)[0] == 0
    assert plex.puts[0] == ("/library/sections/1/all", {"type": "1", "id": "102", "label.locked": "1",
                                                        "label[0].tag.tag": "kid"})
    assert ("/library/sections/5/all", {"type": "1", "id": "500", "label.locked": "1",
                                        "label[0].tag.tag": "kid"}) in plex.puts
    assert "restore kid Movies 102 (replaces 100)" in capsys.readouterr().out
    assert [e["ratingKey"] for e in plex.patches[-1]["Movies"]] == ["102"]


def test_unreadable_state_still_mirrors_and_fails(sync, plex, capsys):
    plex.state = "denied"
    assert sync.sync_once(False)[0] == 1
    assert len(plex.puts) == 2 and plex.patches == []
    assert "ERROR plex-label-sync-state: GET /api/v1/namespaces/theater/configmaps/plex-label-sync-state: HTTP 403" \
        in capsys.readouterr().out


def test_invalid_state_starts_over(sync, plex, capsys):
    plex.state = '{"Movies": [{"ratingKey": 1}]}'
    assert sync.sync_once(False)[0] == 0
    assert "state.json invalid, starting empty" in capsys.readouterr().out
    assert [e["ratingKey"] for e in plex.patches[-1]["Movies"]] == ["100"]


def test_dry_run_writes_nothing(sync, plex, capsys):
    assert sync.sync_once(True)[0] == 0
    assert plex.puts == [] and plex.patches == []
    assert "would add 1, would remove 1" in capsys.readouterr().out


def test_source_without_labels_stops_that_pair(sync, plex, capsys):
    plex.labels = {"200": ["kid"], "600": ["kid"], "501": ["kid"]}
    assert sync.sync_once(False)[0] == 1
    assert plex.puts == []
    assert "ERROR Movies -> Films (FR): 'Movies': no item labelled kid" in capsys.readouterr().out


def test_missing_library_fails(sync, plex, capsys):
    del plex.sections["Séries (FR)"]
    assert sync.sync_once(False)[0] == 1
    assert "no library 'Séries (FR)'" in capsys.readouterr().out


@pytest.mark.parametrize("data, keys", [
    ('{"NotificationContainer": {"type": "timeline", "TimelineEntry": [{"sectionID": "2"}, {"sectionID": 6}]}}',
     ["2", "6"]),
    ('{"TimelineEntry": [{"sectionID": "2", "itemID": "200", "state": 5}]}', ["2"]),
    ('{"TimelineEntry": {"sectionID": "1"}}', ["1"]),
    ('{"sectionID": "1", "itemID": "100"}', ["1"]),
    ('{"TimelineEntry": [{"itemID": "100"}]}', [None]),
    ("{}", [None]),
])
def test_timeline_sections(sync, data, keys):
    assert sync.timeline_sections(data) == keys


def test_read_events_queues_timeline_sections_only(sync):
    stream = [b"event: ping\n", b"data: {}\n", b"\n",
              b"event: timeline\n", b'data: {"TimelineEntry": [{"sectionID": "2"}]}\n', b"\n",
              b"event: activity\n", b'data: {"Activity": {"sectionID": "1"}}\n', b"\n",
              b"event: timeline\n", b"data: not json\n", b"\n",
              b"data: {\"sectionID\": \"1\"}\n"]
    events = queue.Queue()
    sync.read_events(stream, events)
    assert [events.get_nowait() for _ in range(events.qsize())] == ["2", None]


def test_serve_syncs_at_start_after_source_events_and_on_interval(sync, monkeypatch):
    monkeypatch.setattr(sync, "DEBOUNCE", 0.05)
    monkeypatch.setattr(sync, "INTERVAL", 0.5)
    monkeypatch.setattr(sync, "MAX_FAILURES", 2)
    events = queue.Queue()
    for key in ("6", "2"):  # a target library edit is ignored, a source one syncs
        events.put(key)
    calls = []

    def fake_sync(dry):
        calls.append(time.monotonic())
        return (0 if len(calls) < 3 else 1), {"1", "2"}

    assert sync.serve(False, events, fake_sync) == 1
    assert len(calls) == 4
    assert calls[1] - calls[0] < 0.3          # the source event, after the debounce
    assert calls[2] - calls[1] >= 0.5         # no event: the interval
    assert calls[3] - calls[2] >= 0.5         # second failure in a row: exit


def test_serve_debounces_a_burst(sync, monkeypatch):
    monkeypatch.setattr(sync, "DEBOUNCE", 0.2)
    monkeypatch.setattr(sync, "INTERVAL", 0.6)
    monkeypatch.setattr(sync, "MAX_FAILURES", 1)
    events = queue.Queue()
    calls = []

    def fake_sync(dry):
        calls.append(time.monotonic())
        if len(calls) == 1:
            def burst():
                for _ in range(3):
                    events.put("2")
                    time.sleep(0.05)
            threading.Thread(target=burst, daemon=True).start()
            return 0, {"2"}
        return 1, {"2"}

    assert sync.serve(False, events, fake_sync) == 1
    assert len(calls) == 2
    assert 0.2 <= calls[1] - calls[0] < 0.6   # one sync for the burst, before the interval
