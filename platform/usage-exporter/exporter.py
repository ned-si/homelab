"""Usage exporter: Immich, Jellyfin, Plex, Audiobookshelf and Calibre-Web
library and usage figures (stdlib only).

Every INTERVAL seconds it reads
  Immich         GET /api/server/statistics    totals and per-user photos, videos, bytes
  Jellyfin       GET /Items/Counts             items per type
                 GET /Sessions                 streams playing now, per user
  Plex           GET /library/sections           movie and show sections, personal media left out
                 GET /library/sections/<k>/all   totalSize of movies, shows, episodes
                 GET /status/sessions            streams now (its size only)
                 GET /library/sections/<k>/label the label of the mirror libraries
  Audiobookshelf GET /api/libraries            book libraries with audio
                 GET /api/libraries/<id>/stats items and duration
  Calibre-Web    GET /opds/stats               books and authors
and serves gauges on :PORT/metrics. Each source needs its credentials in the
environment (IMMICH_API_KEY, JELLYFIN_API_KEY, PLEX_TOKEN,
AUDIOBOOKSHELF_API_KEY, CALIBRE_WEB_USER and CALIBRE_WEB_PASSWORD); a missing
one, or a PENDING-* sentinel, leaves that source out with
usage_source_configured 0. A source that fails publishes none of its gauges.

The Plex, Audiobookshelf and Calibre-Web gauges are counts with no label but
Plex's fixed `kind`, `share` and `type`: no title, author, library, label,
user or device reaches them, and a log line names the exception class only.
They feed the household portal (docs/observability.md).

A Plex section on the same folders as a section with a lower key is a mirror
(the French libraries, docs/theater.md): share="full" leaves it out. The
mirrors are the label-filtered share, so share="filtered" counts the items of
the mirrors that carry their one label; any other number of labels publishes
no filtered gauge.

Logs are JSON lines on stdout.
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

INTERVAL = int(os.environ.get("INTERVAL", "300"))
PORT = int(os.environ.get("PORT", "9172"))
IMMICH_URL = os.environ.get("IMMICH_URL", "http://immich-server.immich:2283")
JELLYFIN_URL = os.environ.get("JELLYFIN_URL", "http://jellyfin.theater:8096")
PLEX_URL = os.environ.get("PLEX_URL", "http://plex.theater:32400")
AUDIOBOOKSHELF_URL = os.environ.get("AUDIOBOOKSHELF_URL", "http://audiobookshelf.books:13378")
CALIBRE_WEB_URL = os.environ.get("CALIBRE_WEB_URL", "http://calibre-web.books:8083")

# Plex's agents of the "Other videos" libraries: personal media, left out.
PLEX_NO_AGENT = ("com.plexapp.agents.none", "tv.plex.agents.none")
# Plex item types per section type: movie 1, show 2, episode 4.
PLEX_TYPES = {"movie": (("movie", 1),), "show": (("show", 2), ("episode", 4))}
# Show sections counted as anime instead of series, by title.
PLEX_ANIME = frozenset(t.strip() for t in os.environ.get("PLEX_ANIME_LIBRARIES", "Anime").split(",") if t.strip())
# Every (kind, type) series, published for both shares, 0 included.
PLEX_SERIES = (("films", "movie"), ("series", "show"), ("series", "episode"), ("anime", "show"), ("anime", "episode"))
PLEX_SIZE0 = "&X-Plex-Container-Start=0&X-Plex-Container-Size=0"
PLEX_KEY = re.compile(r"\d{1,9}")
ABS_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")

_metrics = "# no data yet\n"
_lock = threading.Lock()


def log(level: str, msg: str, **kw) -> None:
    rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "level": level, "msg": msg}
    rec.update(kw)
    print(json.dumps(rec), flush=True)


def cred(name: str) -> str:
    v = os.environ.get(name, "").strip()
    return "" if not v or v.startswith("PENDING") else v


def get(url: str, headers: dict) -> object:
    req = urllib.request.Request(url, headers={"Accept": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def esc(v) -> str:
    return str(v).replace("\\", "\\\\").replace("\n", " ").replace('"', '\\"')


class Out:
    """Gauges grouped per metric family, as the text format requires."""

    def __init__(self):
        self.families: dict[str, list[str]] = {}

    def g(self, name: str, help_: str, value: float, **labels) -> None:
        fam = self.families.setdefault(name, [f"# HELP {name} {help_}", f"# TYPE {name} gauge"])
        lab = ",".join(f'{k}="{esc(v)}"' for k, v in sorted(labels.items()))
        fam.append(f"{name}{{{lab}}} {value}" if lab else f"{name} {value}")

    def merge(self, other: "Out") -> None:
        for name, fam in other.families.items():
            self.families.setdefault(name, fam[:2]).extend(fam[2:])

    def text(self) -> str:
        return "\n".join(line for fam in self.families.values() for line in fam) + "\n"


class BadAnswer(ValueError):
    """An answer without the expected shape; never carries the answer."""


def count(v) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise BadAnswer("count")
    return v


def seconds(v) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
        raise BadAnswer("duration")
    return v


def checked(v, pattern: re.Pattern) -> str:
    if isinstance(v, bool) or not isinstance(v, (str, int)) or not pattern.fullmatch(str(v)):
        raise BadAnswer("id")
    return str(v)


def container(answer) -> dict:
    mc = answer.get("MediaContainer") if isinstance(answer, dict) else None
    if not isinstance(mc, dict):
        raise BadAnswer("MediaContainer")
    return mc


def entries(v) -> list:
    if not isinstance(v, list) or not all(isinstance(e, dict) for e in v):
        raise BadAnswer("list")
    return v


def immich(o: Out, k: str) -> None:
    s = get(f"{IMMICH_URL}/api/server/statistics", {"x-api-key": k})
    for t in ("photos", "videos"):
        o.g("immich_assets", "Assets in Immich, by type.", s.get(t, 0), type=t.rstrip("s"))
    o.g("immich_usage_bytes", "Bytes used by all Immich assets.", s.get("usage", 0))
    for u in s.get("usageByUser", []):
        # Names are not unique in Immich; the id keeps two users apart.
        uid = u.get("userId", "unknown")
        user = u.get("userName") or uid
        for t in ("photos", "videos"):
            o.g("immich_user_assets", "Assets per Immich user, by type.", u.get(t, 0), user=user, user_id=uid, type=t.rstrip("s"))
        o.g("immich_user_usage_bytes", "Bytes used per Immich user.", u.get("usage", 0), user=user, user_id=uid)
        if u.get("quotaSizeInBytes"):
            o.g("immich_user_quota_bytes", "Storage quota per Immich user.", u["quotaSizeInBytes"], user=user, user_id=uid)


def jellyfin(o: Out, k: str) -> None:
    # Jellyfin 12 refuses the legacy X-Emby-Token header and api_key query.
    h = {"Authorization": f'MediaBrowser Token="{k}"'}
    counts = get(f"{JELLYFIN_URL}/Items/Counts", h)
    for key, n in sorted(counts.items()):
        m = re.fullmatch(r"(\w+?)Count", key)
        if m and isinstance(n, int):
            o.g("jellyfin_items", "Items in the Jellyfin libraries, by type.", n, type=m.group(1).lower())
    streams: dict[tuple[str, str], int] = {}
    for s in get(f"{JELLYFIN_URL}/Sessions?activeWithinSeconds=600", h):
        item = s.get("NowPlayingItem")
        if item:
            key = (s.get("UserName") or "unknown", (item.get("Type") or "unknown").lower())
            streams[key] = streams.get(key, 0) + 1
    o.g("jellyfin_streams", "Streams playing now, all users.", sum(streams.values()))
    for (user, kind), n in sorted(streams.items()):
        o.g("jellyfin_user_streams", "Streams playing now, per user and item type.", n, user=user, type=kind)


def plex_paths(d: dict) -> frozenset:
    paths = [loc.get("path") for loc in entries(d.get("Location", []))]
    if not all(isinstance(p, str) and p for p in paths):
        raise BadAnswer("Location")
    return frozenset(paths)


def plex_gauges(o: Out, share: str, totals: dict) -> None:
    for (kind, t), n in totals.items():
        o.g("plex_library_items", "Items in the Plex movie and show libraries, personal media left out, "
            "by kind, share (full, or the label-filtered share) and type.", n, kind=kind, share=share, type=t)


def plex(o: Out, k: str) -> None:
    # The token goes in a header only, so no URL or exception holds it.
    h = {"X-Plex-Token": k}
    sections = []
    for d in entries(container(get(f"{PLEX_URL}/library/sections", h)).get("Directory", [])):
        if d.get("type") not in PLEX_TYPES or d.get("agent") in PLEX_NO_AGENT:
            continue
        sections.append((checked(d.get("key"), PLEX_KEY), d))
    totals = dict.fromkeys(PLEX_SERIES, 0)
    sources, mirrors = {}, []
    for key, d in sorted(sections, key=lambda s: int(s[0])):
        paths = plex_paths(d)
        if (d["type"], paths) in sources:
            mirrors.append((key, d["type"], sources[(d["type"], paths)]))
            continue
        kind = "films" if d["type"] == "movie" else "anime" if d.get("title") in PLEX_ANIME else "series"
        if paths:
            sources[(d["type"], paths)] = kind
        for t, n in PLEX_TYPES[d["type"]]:
            mc = container(get(f"{PLEX_URL}/library/sections/{key}/all?type={n}{PLEX_SIZE0}", h))
            totals[(kind, t)] += count(mc.get("totalSize"))
    # The sessions answer lists users, players and titles: only its size is read.
    streams = count(container(get(f"{PLEX_URL}/status/sessions", h)).get("size"))
    plex_gauges(o, "full", totals)
    o.g("plex_streams", "Plex sessions playing, paused or buffering now, all users.", streams)
    if not mirrors:
        return
    part = Out()
    try:
        plex_filtered(part, h, mirrors)
        o.merge(part)
    except Exception as e:  # the full counts stand without it
        log("warning", "filtered share failed", source="plex", error=error_text(e))


def plex_filtered(o: Out, h: dict, mirrors: list) -> None:
    # The label names a person: it is read and used, never published or logged.
    labels = set()
    for key, _, _ in mirrors:
        for e in entries(container(get(f"{PLEX_URL}/library/sections/{key}/label", h)).get("Directory", [])):
            if not isinstance(e.get("title"), str) or not e["title"]:
                raise BadAnswer("label")
            labels.add(e["title"])
    if len(labels) != 1:
        raise BadAnswer("labels")
    q = urllib.parse.quote(labels.pop(), safe="")
    totals = dict.fromkeys(PLEX_SERIES, 0)
    for key, section_type, kind in mirrors:
        if section_type == "movie":
            mc = container(get(f"{PLEX_URL}/library/sections/{key}/all?type=1&label={q}{PLEX_SIZE0}", h))
            totals[(kind, "movie")] += count(mc.get("totalSize"))
        else:
            shows = entries(container(get(f"{PLEX_URL}/library/sections/{key}/all?type=2&label={q}", h)).get("Metadata", []))
            totals[(kind, "show")] += len(shows)
            totals[(kind, "episode")] += sum(count(s.get("leafCount")) for s in shows)
    plex_gauges(o, "filtered", totals)


def audiobookshelf(o: Out, k: str) -> None:
    h = {"Authorization": f"Bearer {k}"}
    answer = get(f"{AUDIOBOOKSHELF_URL}/api/libraries", h)
    items, duration = 0, 0.0
    for lib in entries(answer.get("libraries") if isinstance(answer, dict) else None):
        if lib.get("mediaType") != "book":
            continue
        lid = checked(lib.get("id"), ABS_ID)
        # The stats also list authors and titles: only the two totals are read.
        s = get(f"{AUDIOBOOKSHELF_URL}/api/libraries/{lid}/stats", h)
        if not isinstance(s, dict):
            raise BadAnswer("stats")
        # A book library without audio (the Ebooks library) holds ebooks,
        # already counted by calibre_web_books.
        if count(s.get("numAudioTracks")) == 0:
            continue
        items += count(s.get("totalItems"))
        duration += seconds(s.get("totalDuration"))
    o.g("audiobookshelf_items", "Items in the Audiobookshelf book libraries.", items)
    o.g("audiobookshelf_duration_seconds", "Total duration of the Audiobookshelf book libraries.", math.floor(duration))


def calibre_web(o: Out, user: str, password: str) -> None:
    basic = base64.b64encode(f"{user}:{password}".encode()).decode()
    s = get(f"{CALIBRE_WEB_URL}/opds/stats", {"Authorization": f"Basic {basic}"})
    if not isinstance(s, dict):
        raise BadAnswer("stats")
    o.g("calibre_web_books", "Books in the Calibre library.", count(s.get("books")))
    o.g("calibre_web_authors", "Authors in the Calibre library.", count(s.get("authors")))


SOURCES = (
    ("immich", ("IMMICH_API_KEY",), immich),
    ("jellyfin", ("JELLYFIN_API_KEY",), jellyfin),
    ("plex", ("PLEX_TOKEN",), plex),
    ("audiobookshelf", ("AUDIOBOOKSHELF_API_KEY",), audiobookshelf),
    ("calibre_web", ("CALIBRE_WEB_USER", "CALIBRE_WEB_PASSWORD"), calibre_web),
)


def error_text(e: Exception) -> str:
    # str() of an error can quote the answer (a title): the class only, and
    # the status of an HTTP error.
    if isinstance(e, urllib.error.HTTPError):
        return f"HTTPError {e.code}"
    return type(e).__name__


def collect() -> str:
    o = Out()
    for name, envs, fn in SOURCES:
        creds = [cred(env) for env in envs]
        ok = all(creds)
        o.g("usage_source_configured", "1 if the source has its credentials.", 1 if ok else 0, source=name)
        if not ok:
            continue
        part = Out()
        try:
            fn(part, *creds)
            o.merge(part)
            up = 1
        except Exception as e:  # one source failing keeps the others
            up = 0
            log("error", "collect failed", source=name, error=error_text(e))
        o.g("usage_source_up", "1 if the last read of the source succeeded.", up, source=name)
    o.g("usage_exporter_last_run_timestamp_seconds", "End of the last collection.", round(time.time()))
    return o.text()


def loop() -> None:
    global _metrics
    while True:
        started = time.time()
        body = collect()
        with _lock:
            _metrics = body
        log("info", "collected", seconds=round(time.time() - started, 2))
        time.sleep(max(30, INTERVAL - (time.time() - started)))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/metrics":
            with _lock:
                data = _metrics.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
        elif self.path == "/healthz":
            data = b"ok\n"
            self.send_response(200)
        else:
            data = b"not found\n"
            self.send_response(404)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):  # scrapes are not logged
        pass


if __name__ == "__main__":
    log("info", "starting", interval=INTERVAL, port=PORT,
        sources=[n for n, envs, _ in SOURCES if all(cred(e) for e in envs)])
    threading.Thread(target=loop, daemon=True).start()
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
