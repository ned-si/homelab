"""Verdict of the anime batch gate (docs/theater.md, "Anime batches").

scripts/anime-batch-gate.sh saves the API answers in a directory; this module
reads them and prints `go` (exit 0) or `wait: <rule>, ...` (exit 1). Exit 2:
an argument out of range, or a file that is not what the API returns.

  anime_batch_gate.py check <episodes> <seasons> <titles> <estimate-GB>
  anime_batch_gate.py since
  anime_batch_gate.py verdict <dir> <episodes> <seasons> <titles> <estimate-GB>
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
from pathlib import Path

USAGE = "usage: anime-batch-gate.sh <episodes 1-250> <seasons 1-50> <titles 1-20> <estimate-GB 1-300>"
LIMITS = (("episodes", int, 1, 250), ("seasons", int, 1, 50), ("titles", int, 1, 20),
          ("estimate", float, 1, 300))
DISK_PCT = 85
ANIME_QUEUE_MAX = 25
QUEUED_MAX = 20
NYAA = "nyaa.si"
NYAA_QUERY_LIMIT = 3000
# Prowlarr names of the French trackers whose Sonarr copies carry MULTi as
# Original (-2) and French (2).
FRENCH = ("world-torrent", "c411")
MULTI = [-2, 2]
FILES = ("torrents", "sonarr-queue", "sonarr-indexer", "sonarr-health",
         "prowlarr-indexer", "prowlarr-indexerstatus", "prowlarr-indexerstats")
# Sonarr 4 has no indexer status endpoint: its back-off shows as these health
# checks, whose message ends with the indexer names.
BACK_OFF_CHECKS = ("IndexerStatusCheck", "IndexerLongTermStatusCheck")
# Answers that wrap their list in an object, and the key of the list.
WRAPPED = {"sonarr-queue": "records", "prowlarr-indexerstats": "indexers"}


class GateError(Exception):
    """An argument out of range or an unreadable API answer: exit 2."""


def parse_args(argv: list[str]) -> dict:
    if len(argv) != len(LIMITS):
        raise GateError(USAGE)
    args = {}
    for value, (name, kind, low, high) in zip(argv, LIMITS):
        try:
            number = kind(value)
        except ValueError:
            raise GateError(f"{name} {value!r} is not a number; {USAGE}") from None
        if not low <= number <= high:
            raise GateError(f"{name} {value} out of range {low}-{high}; {USAGE}")
        args[name] = number
    return args


def parse_df(text: str) -> dict:
    """`df -kP` output -> the share's size and used space in bytes."""
    try:
        fields = text.strip().splitlines()[-1].split()
        return {"size": int(fields[1]) * 1024, "used": int(fields[2]) * 1024}
    except (IndexError, ValueError):
        raise GateError("disk usage: not df -kP output") from None


def load(directory: Path) -> dict:
    try:
        data = {"df": parse_df((directory / "df.txt").read_text())}
        for name in FILES:
            try:
                data[name] = json.loads((directory / f"{name}.json").read_text())
            except ValueError as e:
                raise GateError(f"cannot read {name}: {e}") from None
    except OSError as e:
        raise GateError(f"cannot read the API answers: {e}") from None
    for name in FILES:
        value = data[name]
        if name in WRAPPED:
            value = value.get(WRAPPED[name]) if isinstance(value, dict) else None
        if not isinstance(value, list):
            raise GateError(f"{name}: unexpected answer")
    return data


def field(indexer: dict, name: str):
    return next((f.get("value") for f in indexer.get("fields", []) if f.get("name") == name), None)


def prowlarr_id(indexer: dict) -> int | None:
    """Sonarr's copies of Prowlarr indexers carry the Prowlarr id in baseUrl (`/<id>/`)."""
    m = re.search(r"/(\d+)/?$", field(indexer, "baseUrl") or "")
    return int(m.group(1)) if m else None


def parse_time(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    # .NET writes up to 7 fractional digits; fromisoformat takes 6.
    try:
        t = dt.datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", value.replace("Z", "+00:00")))
    except ValueError:
        raise GateError(f"not a time: {value!r}") from None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def sonarr_backed_off(health: list[dict], indexers: list[dict]) -> set:
    """Ids of the Sonarr indexers its back-off checks name. A check that names
    none of them (a changed message) counts for all, so it waits, never passes."""
    ids = {i.get("name"): i.get("id") for i in indexers}
    backed_off = set()
    for check in health:
        if check.get("source") in BACK_OFF_CHECKS:
            names = (check.get("message") or "").rpartition(": ")[2].split(", ")
            backed_off |= {ids[n] for n in names if n in ids} or set(ids.values())
    return backed_off


def disabled(statuses: list[dict], indexer_id: int | None, now: dt.datetime) -> bool:
    for s in statuses:
        if s.get("indexerId") == indexer_id:
            till = parse_time(s.get("disabledTill"))
            if till and till > now:
                return True
    return False


def verdict(data: dict, args: dict, now: dt.datetime) -> list[str]:
    """The rules that say wait, in the order of the docs; empty means go."""
    wait = []
    df = data["df"]
    left = sum(t.get("amount_left", 0) for t in data["torrents"] if t.get("progress", 0) < 1)
    estimate = int(args["estimate"] * 1e9)
    if (df["used"] + left + estimate) * 100 >= df["size"] * DISK_PCT:
        wait.append("disk")

    anime = [r for r in data["sonarr-queue"]["records"] if (r.get("series") or {}).get("seriesType") == "anime"]
    if len(anime) > ANIME_QUEUE_MAX:
        wait.append("anime-queue")

    if sum(t.get("state") == "queuedDL" for t in data["torrents"]) > QUEUED_MAX:
        wait.append("queued")

    sonarr = data["sonarr-indexer"]
    backed_off = sonarr_backed_off(data["sonarr-health"], sonarr)
    if any((i.get("enableRss") or i.get("enableAutomaticSearch"))
           and (i.get("id") in backed_off or disabled(data["prowlarr-indexerstatus"], prowlarr_id(i), now))
           for i in sonarr):
        wait.append("indexers")

    prowlarr = {i.get("name", "").lower(): i for i in data["prowlarr-indexer"]}
    nyaa = prowlarr.get(NYAA)
    if not nyaa or not nyaa.get("enable"):
        wait.append("nyaa")

    nyaa_stats = next((s for s in data["prowlarr-indexerstats"]["indexers"]
                       if nyaa and s.get("indexerId") == nyaa.get("id")), {})
    used = nyaa_stats.get("numberOfQueries", 0) + nyaa_stats.get("numberOfRssQueries", 0)
    t = args["titles"]
    if used + args["seasons"] * t + args["episodes"] * 2 * t > NYAA_QUERY_LIMIT:
        wait.append("nyaa-limit")

    def copies(name: str) -> list[dict]:
        pid = (prowlarr.get(name) or {}).get("id")
        return [i for i in sonarr if pid is not None and prowlarr_id(i) == pid]

    french_ok = all(copies(n) and all(sorted(field(c, "multiLanguages") or []) == MULTI for c in copies(n))
                    for n in FRENCH)
    if not french_ok or any(field(c, "multiLanguages") for c in copies(NYAA)):
        wait.append("multi-languages")
    return wait


def main(argv: list[str]) -> int:
    try:
        if argv[:1] == ["check"]:
            parse_args(argv[1:])
            return 0
        if argv[:1] == ["since"]:
            since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)
            print(since.strftime("%Y-%m-%dT%H:%M:%SZ"))
            return 0
        if argv[:1] == ["verdict"] and len(argv) >= 2:
            args = parse_args(argv[2:])
            wait = verdict(load(Path(argv[1])), args, dt.datetime.now(dt.timezone.utc))
            print(f"wait: {', '.join(wait)}" if wait else "go")
            return 1 if wait else 0
        raise GateError("usage: anime_batch_gate.py check|since|verdict <dir> ...")
    except GateError as e:
        print(e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
