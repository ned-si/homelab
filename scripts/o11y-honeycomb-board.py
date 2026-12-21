#!/usr/bin/env python3
"""Create or replace the Honeycomb board of experiment B, its saved queries and calculated fields.

    scripts/o11y-honeycomb-board.py --dry-run
    scripts/o11y-honeycomb-board.py

Reads platform/o11y-compare/honeycomb/o11y-compare-slo.json, rendered from
queries-b.json by scripts/o11y-dashboards-render.py. The configuration key
comes from platform/secrets/o11y-honeycomb-config.sops.yaml, key config-key,
decrypted with sops (never printed, never in argv) and is sent as
X-Honeycomb-Team to https://api.eu1.honeycomb.io. In order:

- each calculated field, found by alias: created, or updated in place;
- each saved query: the query is created (Honeycomb returns the same id for
  the same specification) and its annotation, found by name, created or
  pointed at it;
- the board, found by name: created, or replaced in place.

Prints one JSON object: the board URL and one query template URL per saved
query, for the operator's check. --dry-run makes the same reads and lists
what it would write, writing nothing. Exit 2 on a bad board file, 1 on a
failed step (key, auth, calculated field, query, annotation, board), named
on stderr.

Stdlib only. Spec: .kiro/specs/observability-stack-choice (design "SLO dashboards").
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

REPO = Path(__file__).resolve().parent.parent
BOARD = Path("platform/o11y-compare/honeycomb/o11y-compare-slo.json")
SECRET = Path("platform/secrets/o11y-honeycomb-config.sops.yaml")
SOPS_LIB = Path("scripts/lib/sops-age.sh")
API = "https://api.eu1.honeycomb.io"
UI = "https://ui.eu1.honeycomb.io"
TIMEOUT_S = 15

# The key goes from sops to yq to this process's stdout pipe only.
KEY_SCRIPT = (
    'set -o pipefail; . "$1" && sops_age_env >&2 && sops -d "$2" '
    '| yq -e \'select(.stringData["config-key"] != null) | .stringData["config-key"]\''
)


class InputError(Exception):
    """A bad board file: exit 2 before any request."""


class StepError(Exception):
    def __init__(self, step: str, detail: str):
        super().__init__(f"{step}: {detail}")
        self.step = step
        self.detail = detail


def load(root: Path = REPO) -> dict:
    try:
        doc = json.loads((root / BOARD).read_text())
    except (OSError, ValueError) as e:
        raise InputError(f"{BOARD}: {e}") from None
    board, columns, queries = doc.get("board"), doc.get("derived_columns"), doc.get("queries")
    if not isinstance(board, dict) or not board.get("name"):
        raise InputError(f"{BOARD}: no board name")
    if not isinstance(columns, list) or not all(isinstance(c, dict) and c.get("dataset") and c.get("alias")
                                                 and c.get("expression") for c in columns):
        raise InputError(f"{BOARD}: derived_columns need dataset, alias and expression")
    if not isinstance(queries, list) or not queries or not all(
            isinstance(q, dict) and q.get("dataset") and q.get("name") and isinstance(q.get("query"), dict)
            for q in queries):
        raise InputError(f"{BOARD}: queries need dataset, name and query")
    names = [(q["dataset"], q["name"]) for q in queries]
    if len(set(names)) != len(names):
        raise InputError(f"{BOARD}: two saved queries share a name")
    return doc


class Honeycomb:
    def __init__(self, key: str, base: str = API):
        self.key = key
        self.base = base.rstrip("/")

    def call(self, method: str, path: str, step: str, body: dict | None = None, missing_ok: bool = False):
        """One JSON request; any HTTP or transport error becomes a StepError named step (404 is None when allowed)."""
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        req.add_header("X-Honeycomb-Team", self.key)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        where = f"{method} {path.split('?')[0]}"
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 404 and missing_ok:
                return None
            raise StepError(step, f"{where} answered {e.code}: {_error_text(e)}") from None
        except (urllib.error.URLError, OSError) as e:
            raise StepError(step, f"{where} failed: {e}") from None
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            raise StepError(step, f"{where} answered no JSON") from None


def _error_text(e: urllib.error.HTTPError) -> str:
    try:
        doc = json.loads(e.read() or b"{}")
    except ValueError:
        return "no JSON body"
    if isinstance(doc, dict):
        return str(doc.get("error") or doc.get("title") or doc)[:300]
    return str(doc)[:300]


def _q(dataset: str) -> str:
    return urllib.parse.quote(dataset, safe="")


def query_url(team: str, env: str, q: dict) -> str:
    """The query template link: opening it runs the saved query's specification."""
    spec = urllib.parse.quote(json.dumps(q["query"], sort_keys=True, separators=(",", ":")), safe="")
    return f"{UI}/{team}/environments/{env}/datasets/{_q(q['dataset'])}?query={spec}"


def sync(hc: Honeycomb, doc: dict, dry_run: bool) -> dict:
    actions: list[str] = []
    auth = hc.call("GET", "/1/auth", "auth")
    team = ((auth.get("team") or {}).get("slug")) or ""
    env = ((auth.get("environment") or {}).get("slug")) or ""
    if not team or not env:
        raise StepError("auth", "the key names no team or environment")

    for c in doc["derived_columns"]:
        ds, alias = c["dataset"], c["alias"]
        body = {k: c[k] for k in ("alias", "expression", "description") if k in c}
        found = hc.call("GET", f"/1/derived_columns/{_q(ds)}?alias={urllib.parse.quote(alias)}",
                        "calculated field", missing_ok=True)
        verb = "update" if found else "create"
        if dry_run:
            actions.append(f"would {verb} calculated field {alias} on {ds}")
        elif found:
            hc.call("PUT", f"/1/derived_columns/{_q(ds)}/{found['id']}", "calculated field", body)
            actions.append(f"updated calculated field {alias} on {ds}")
        else:
            hc.call("POST", f"/1/derived_columns/{_q(ds)}", "calculated field", body)
            actions.append(f"created calculated field {alias} on {ds}")

    annotations: dict[str, list[dict]] = {}
    queries, panels = [], []
    for q in doc["queries"]:
        ds = q["dataset"]
        if ds not in annotations:
            annotations[ds] = hc.call("GET", f"/1/query_annotations/{_q(ds)}", "annotation") or []
        matches = [a for a in annotations[ds] if a.get("name") == q["name"]]
        if len(matches) > 1:
            raise StepError("annotation", f"{len(matches)} saved queries named {q['name']!r} on {ds}; keep one")
        row = {"key": q.get("key"), "name": q["name"], "dataset": ds, "url": query_url(team, env, q)}
        queries.append(row)
        if dry_run:
            actions.append(f"would {'update' if matches else 'create'} saved query {q['name']!r} on {ds}")
            continue
        created = hc.call("POST", f"/1/queries/{_q(ds)}", "query", q["query"])
        note = {"name": q["name"], "description": q.get("description", ""), "query_id": created["id"]}
        if matches:
            ann = hc.call("PUT", f"/1/query_annotations/{_q(ds)}/{matches[0]['id']}", "annotation", note)
            actions.append(f"updated saved query {q['name']!r} on {ds}")
        else:
            ann = hc.call("POST", f"/1/query_annotations/{_q(ds)}", "annotation", note)
            actions.append(f"created saved query {q['name']!r} on {ds}")
        row.update(query_id=created["id"], annotation_id=ann["id"])
        panels.append({"type": "query", "query_panel": {"query_id": created["id"], "query_annotation_id": ann["id"],
                                                        "query_style": q.get("query_style", "graph")}})

    name = doc["board"]["name"]
    matches = [b for b in hc.call("GET", "/1/boards", "board") or [] if b.get("name") == name]
    if len(matches) > 1:
        raise StepError("board", f"{len(matches)} boards named {name!r}; keep one")
    board = {"name": name, "url": _board_url(team, env, matches[0]) if matches else None}
    if dry_run:
        actions.append(f"would {'replace' if matches else 'create'} board {name!r}")
    else:
        body = {**doc["board"], "panels": panels}
        if matches:
            saved = hc.call("PUT", f"/1/boards/{matches[0]['id']}", "board", body)
            actions.append(f"replaced board {name!r}")
        else:
            saved = hc.call("POST", "/1/boards", "board", body)
            actions.append(f"created board {name!r}")
        board = {"name": name, "id": saved["id"], "url": _board_url(team, env, saved)}
    return {"dry_run": dry_run, "actions": actions, "board": board, "queries": queries}


def _board_url(team: str, env: str, board: dict) -> str:
    return (board.get("links") or {}).get("board_url") or f"{UI}/{team}/environments/{env}/board/{board['id']}"


def config_key(root: Path = REPO, run: Callable = subprocess.run) -> str:
    try:
        r = run(["bash", "-c", KEY_SCRIPT, "bash", str(root / SOPS_LIB), str(root / SECRET)],
                capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        raise StepError("key", f"could not run sops: {e}") from None
    key = r.stdout.strip()
    if r.returncode != 0 or not key:
        last = (r.stderr.strip().splitlines() or ["no message"])[-1]
        raise StepError("key", f"cannot read {SECRET} key config-key ({last})")
    return key


def main(argv: list[str] | None = None, root: Path = REPO, base: str = API) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="read Honeycomb and list what would change")
    args = parser.parse_args(argv)
    try:
        doc = load(root)
    except InputError as e:
        print(f"error: input: {e}", file=sys.stderr)
        return 2
    try:
        result = sync(Honeycomb(config_key(root), base), doc, args.dry_run)
    except StepError as e:
        print(f"error: {e.step}: {e.detail}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
