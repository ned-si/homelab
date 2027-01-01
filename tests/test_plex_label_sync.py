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


class FakePlex(http.server.BaseHTTPRequestHandler):
    sections, items, labels, puts = {}, {}, {}, []

    def log_message(self, *a):
        pass

    def reply(self, doc):
        body = json.dumps(doc).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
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
    FakePlex.puts = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakePlex)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"label": "kid", "pairs": [{"source": "Movies", "target": "Films (FR)"},
                                                           {"source": "TV Shows", "target": "Séries (FR)"}]}))
    monkeypatch.setattr(sync, "PLEX", f"http://127.0.0.1:{server.server_address[1]}")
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


def test_dry_run_writes_nothing(sync, plex, capsys):
    assert sync.sync_once(True)[0] == 0
    assert plex.puts == []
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
