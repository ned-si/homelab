"""Filter label mirror between Plex libraries (apps/theater/plex-label-sync.yaml)."""
import json
import os
import queue
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PLEX = os.environ.get("PLEX_URL", "http://plex.theater.svc.cluster.local:32400")
RULES_FILE = os.environ.get("RULES", "/scripts/rules.json")
PORT = int(os.environ.get("PORT", "8080"))
TYPES = {"movie": 1, "show": 2}
INTERVAL = 300      # a full sync at least this often, events or not
DEBOUNCE = 10       # quiet seconds after an event: a burst of edits is one sync
MAX_FAILURES = 3    # failed syncs in a row before the process exits (restart, alert)
STALE = 900         # /healthz fails when the loop has not turned for this long
last_beat = time.monotonic()


class SyncError(Exception):
    pass


def load_rules(path):
    try:
        with open(path) as f:
            rules = json.load(f)
    except (OSError, ValueError) as e:
        raise SyncError(f"rules.json: {e}")
    if not isinstance(rules, dict) or set(rules) != {"label", "pairs"}:
        raise SyncError("rules.json: label and pairs expected")
    if not isinstance(rules["label"], str) or not rules["label"].strip():
        raise SyncError("rules.json: label: non-empty string expected")
    pairs = rules["pairs"]
    if not isinstance(pairs, list) or not pairs:
        raise SyncError("rules.json: pairs: non-empty list expected")
    for p in pairs:
        if (not isinstance(p, dict) or set(p) != {"source", "target"}
                or not all(isinstance(v, str) and v for v in p.values()) or p["source"] == p["target"]):
            raise SyncError("rules.json: pairs: {source, target}, two different library titles expected")
    return rules


def call(method, path, params=None):
    url = PLEX + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, method=method, headers={
        "X-Plex-Token": os.environ["PLEX_TOKEN"], "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        # The token is in a header, never in the URL: the path is safe to print.
        raise SyncError(f"{method} {path}: HTTP {e.code}")
    except (OSError, ValueError) as e:
        raise SyncError(f"{method} {path}: {e}")


def metadata(doc):
    return (doc or {}).get("MediaContainer", {}).get("Metadata", [])


def keys(item):
    """What an item is known by: Plex's GUID, the tmdb/tvdb/imdb ones, its files.

    The files match the items no agent matched (local://), which both
    libraries list with the same path.
    """
    out = {g["id"] for g in item.get("Guid", []) if isinstance(g, dict) and g.get("id")}
    guid = item.get("guid", "")
    # local:// and none:// are per item: they never match across libraries.
    if guid and not guid.startswith(("local://", "none://")):
        out.add(guid)
    out |= {"file://" + p["file"] for m in item.get("Media", []) for p in m.get("Part", [])
            if isinstance(p, dict) and p.get("file")}
    return out


def plan(source, source_labelled, target, target_labelled):
    """(to add, to remove, labelled source items without a target) as ratingKeys.

    A target item that matches no source item at all keeps its label as is.
    Editions of a film are separate items with the same GUIDs, so a key
    found on several source items identifies none of them: those items
    match by file only, and each edition keeps its own label.
    """
    seen, shared = set(), set()
    for item in source:
        k = keys(item)
        shared |= k & seen
        seen |= k
    wanted_keys, matched_keys = set(), set()
    for item in source:
        k = keys(item) - shared
        matched_keys |= k
        if item["ratingKey"] in source_labelled:
            wanted_keys |= k
    add, remove, found = [], [], set()
    for item in target:
        k = keys(item) - shared
        rk = item["ratingKey"]
        if k & wanted_keys:
            found |= k & wanted_keys
            if rk not in target_labelled:
                add.append(rk)
        elif k & matched_keys and rk in target_labelled:
            remove.append(rk)
    missing = [i["ratingKey"] for i in source
               if i["ratingKey"] in source_labelled and not (keys(i) - shared) & found]
    return sorted(add), sorted(remove), sorted(missing)


def section_items(key, **params):
    return metadata(call("GET", f"/library/sections/{key}/all", {"includeGuids": 1, **params}))


def labels_of(rk):
    items = metadata(call("GET", f"/library/metadata/{rk}"))
    if len(items) != 1:
        raise SyncError(f"/library/metadata/{rk}: one item expected")
    return [t["tag"] for t in items[0].get("Label", [])]


def add_label(section, kind, rk, label):
    # Plex replaces the whole label list: send the item's labels plus ours.
    tags = labels_of(rk) + [label]
    params = {"type": kind, "id": rk, "label.locked": 1}
    params.update({f"label[{i}].tag.tag": t for i, t in enumerate(tags)})
    call("PUT", f"/library/sections/{section}/all", params)


def remove_label(section, kind, rk, label):
    call("PUT", f"/library/sections/{section}/all",
         {"type": kind, "id": rk, "label[].tag.tag-": label, "label.locked": 1})


def sync_pair(pair, label, by_title, dry):
    src, dst = by_title.get(pair["source"]), by_title.get(pair["target"])
    for title, s in ((pair["source"], src), (pair["target"], dst)):
        if s is None:
            raise SyncError(f"no library '{title}'")
        if s["type"] not in TYPES:
            raise SyncError(f"'{title}': type {s['type']} not supported")
    if src["type"] != dst["type"]:
        raise SyncError(f"'{pair['source']}' and '{pair['target']}' differ in type")
    source = section_items(src["key"])
    source_labelled = {i["ratingKey"] for i in section_items(src["key"], label=label)}
    # A source that lost every label is a read error or a mistake: removing
    # the label everywhere would empty the filtered view, so stop instead.
    if not source_labelled:
        raise SyncError(f"'{pair['source']}': no item labelled {label}")
    target = section_items(dst["key"])
    target_labelled = {i["ratingKey"] for i in section_items(dst["key"], label=label)}
    add, remove, missing = plan(source, source_labelled, target, target_labelled)
    kind, would = TYPES[dst["type"]], "would " if dry else ""
    for rk in add:
        if not dry:
            add_label(dst["key"], kind, rk, label)
        print(f"{would}add {label} {pair['target']} {rk}", flush=True)
    for rk in remove:
        if not dry:
            remove_label(dst["key"], kind, rk, label)
        print(f"{would}remove {label} {pair['target']} {rk}", flush=True)
    for rk in missing:
        print(f"WARNING {pair['source']} {rk}: labelled, no match in {pair['target']} yet", flush=True)
    verbs = ("would add", "would remove") if dry else ("added", "removed")
    print(f"{pair['source']} -> {pair['target']}: labelled {len(source_labelled)}, "
          f"{verbs[0]} {len(add)}, {verbs[1]} {len(remove)}, unmatched {len(missing)}", flush=True)


def sync_once(dry):
    """Every pair once: (exit code, keys of the source libraries)."""
    try:
        rules = load_rules(RULES_FILE)
        dirs = (call("GET", "/library/sections") or {}).get("MediaContainer", {}).get("Directory", [])
        by_title = {d["title"]: d for d in dirs}
    except SyncError as e:
        print(f"ERROR {e}", flush=True)
        return 1, set()
    sources = {str(by_title[p["source"]]["key"]) for p in rules["pairs"] if p["source"] in by_title}
    failed = 0
    for pair in rules["pairs"]:
        try:
            sync_pair(pair, rules["label"], by_title, dry)
        except SyncError as e:
            print(f"ERROR {pair['source']} -> {pair['target']}: {e}", flush=True)
            failed += 1
    return (1 if failed else 0), sources


def timeline_sections(data):
    """The library key of each entry of one timeline event; None where it has none."""
    doc = json.loads(data)
    if isinstance(doc, dict):
        doc = doc.get("NotificationContainer", doc)
    entries = doc.get("TimelineEntry", [doc]) if isinstance(doc, dict) else []
    if isinstance(entries, dict):
        entries = [entries]
    return [str(e["sectionID"]) if isinstance(e, dict) and e.get("sectionID") not in (None, "") else None
            for e in entries]


def read_events(lines, events):
    """Queue the library keys of the timeline events of a server-sent event stream."""
    name = ""
    for raw in lines:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:") and name == "timeline":
            try:
                for key in timeline_sections(line[5:]):
                    events.put(key)
            except ValueError:
                events.put(None)
        elif not line:
            name = ""


def listen(events):
    """Follow Plex's notification stream for good, reconnecting after an error."""
    url = PLEX + "/:/eventsource/notifications?filters=timeline"
    while True:
        req = urllib.request.Request(url, headers={
            "X-Plex-Token": os.environ["PLEX_TOKEN"], "Accept": "text/event-stream"})
        try:
            # Plex pings every 10 s: a minute of silence is a dead connection.
            with urllib.request.urlopen(req, timeout=60) as r:
                print("event stream: connected", flush=True)
                read_events(r, events)
        except Exception as e:  # a broken chunk is not an OSError; this thread must not die
            print(f"WARNING event stream: {type(e).__name__}: {e}", flush=True)
        time.sleep(10)


def serve(dry, events, sync=sync_once):
    """Sync at start, DEBOUNCE s after the last event of a source library, and every INTERVAL s.

    An event without a library key, or before the first sync knows the
    sources, counts as a source event. Returns 1 after MAX_FAILURES
    failed syncs in a row.
    """
    global last_beat
    failures, sources, pending, next_full = 0, set(), None, time.monotonic()
    while True:
        last_beat = now = time.monotonic()
        due = next_full if pending is None else min(next_full, pending + DEBOUNCE)
        if now < due:
            try:
                key = events.get(timeout=due - now)
                if key is None or not sources or key in sources:
                    pending = time.monotonic()
                continue
            except queue.Empty:
                pass
        code, found = sync(dry)
        sources = found or sources
        pending, next_full = None, time.monotonic() + INTERVAL
        failures = failures + 1 if code else 0
        if failures >= MAX_FAILURES:
            print(f"ERROR {failures} failed syncs in a row: exiting", flush=True)
            return 1


class Health(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        ok = self.path == "/healthz" and time.monotonic() - last_beat < STALE
        self.send_response(200 if ok else 503)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, fmt, *args):  # probes are not logged
        pass


def main():
    dry = os.environ.get("DRY_RUN", "0")
    if dry not in ("0", "1"):
        print("ERROR DRY_RUN: 0 or 1 expected", flush=True)
        return 2
    if not os.environ.get("PLEX_TOKEN"):
        print("ERROR PLEX_TOKEN required", flush=True)
        return 2
    events = queue.Queue()
    threading.Thread(target=listen, args=(events,), daemon=True).start()
    threading.Thread(target=ThreadingHTTPServer(("", PORT), Health).serve_forever, daemon=True).start()
    print(f"syncing at start, {DEBOUNCE} s after a timeline event and every {INTERVAL} s"
          + (", dry run" if dry == "1" else ""), flush=True)
    return serve(dry == "1", events)


if __name__ == "__main__":
    sys.exit(main())
