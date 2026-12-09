#!/usr/bin/env python3
"""Render the experiment A dashboards from platform/o11y-compare/bench/queries.json.

    scripts/o11y-dashboards-render.py           # write both dashboard files
    scripts/o11y-dashboards-render.py --check   # exit 1 when a committed file differs

Writes platform/o11y-compare/grafana/o11y-compare-a.json (Grafana, uid
o11y-compare-a, shipped as a ConfigMap) and
platform/o11y-compare/signoz/o11y-compare-a.json (a SigNoz v2 dashboard,
schemaVersion v6, the body scripts/o11y-signoz-dashboards.py sends). Both
hold the queries.json entries with `panel: true`, in file order, each panel's
query equal to its entry's body. Exit 2 when queries.json breaks a rule of
validate(); nothing is written then.

Stdlib only. Spec: .kiro/specs/observability-stack-choice (design "Dashboards").
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
QUERIES = Path("platform/o11y-compare/bench/queries.json")
GRAFANA_OUT = Path("platform/o11y-compare/grafana/o11y-compare-a.json")
SIGNOZ_OUT = Path("platform/o11y-compare/signoz/o11y-compare-a.json")

TITLE = "O11y compare / homelab-dashboard"
UID = "o11y-compare-a"
IDS = ("M1", "M2", "M3", "L1", "L2", "L3", "L4", "T1", "T2", "T3", "T4", "T5")
RANGES = ("1h", "24h", "72h")
CONTENDERS = {"a": ("grafana", "signoz")}
# Grafana data source uid per signal (platform/o11y-compare/resources/grafana-datasources.yaml).
DATASOURCES = {"metrics": ("o11y-prom", "prometheus"), "logs": ("o11y-loki", "loki"),
               "traces": ("o11y-tempo", "tempo")}
REQUEST_TYPES = ("time_series", "scalar", "raw")
# The OTLP copy only: Vector ships the same stdout lines with scope `vector`,
# so a logs body without this conjunct counts every record twice.
LOGS_SCOPE = re.compile(r"^scope_name = 'homelab-dashboard'( AND .+)?$")
SIGNOZ_PANEL = {"time_series": "signoz/TimeSeriesPanel", "scalar": "signoz/TablePanel",
                "raw": "signoz/ListPanel"}
SIGNOZ_QUERY = {"promql": "signoz/PromQLQuery", "builder_query": "signoz/BuilderQuery"}
NOTE = "Rendered from platform/o11y-compare/bench/queries.json by scripts/o11y-dashboards-render.py; do not edit."


def validate(doc: dict) -> list[str]:
    """Every rule queries.json must meet; an empty list when it does."""
    errors: list[str] = []
    experiment = doc.get("experiment")
    contenders = CONTENDERS.get(experiment)
    if contenders is None:
        return [f"experiment: {experiment!r} is not one of {sorted(CONTENDERS)}"]
    placeholder = doc.get("trace_id_placeholder")
    if not isinstance(placeholder, str) or not placeholder:
        errors.append("trace_id_placeholder: missing")
    queries = doc.get("queries")
    if not isinstance(queries, list):
        return errors + ["queries: not a list"]
    ids = [q.get("id") for q in queries]
    if sorted(ids, key=str) != sorted(IDS):
        errors.append(f"queries: ids {ids} are not exactly {list(IDS)}")
    for q in queries:
        errors += [f"{q.get('id')}: {e}" for e in _entry_errors(q, contenders, placeholder)]
    return errors


def _entry_errors(q: dict, contenders: tuple[str, ...], placeholder) -> list[str]:
    errors = []
    if not isinstance(q.get("title"), str) or not q["title"]:
        errors.append("title: missing")
    if q.get("range") not in RANGES:
        errors.append(f"range: {q.get('range')!r} is not one of {list(RANGES)}")
    if not isinstance(q.get("panel"), bool):
        errors.append("panel: not a boolean")
    signal = q.get("signal")
    if signal not in DATASOURCES:
        return errors + [f"signal: {signal!r} is not one of {sorted(DATASOURCES)}"]
    for c in contenders:
        if not isinstance(q.get(c), dict):
            errors.append(f"{c}: no body")
    if errors:
        return errors
    errors += _grafana_errors(q["grafana"], signal)
    errors += _signoz_errors(q["signoz"], signal, q["panel"])
    if q["signoz"].get("requestType") == "time_series":
        steps = {s.get("step", s.get("stepInterval")) for s in _specs(q["signoz"])}
        if not isinstance(q.get("step_s"), int) or steps != {q["step_s"]}:
            errors.append(f"step_s: {q.get('step_s')!r} differs from the SigNoz steps {sorted(steps, key=str)}")
    uses_placeholder = isinstance(placeholder, str) and placeholder in json.dumps([q[c] for c in contenders])
    if uses_placeholder == q["panel"]:
        errors.append("the trace ID placeholder belongs to the benchmark-only entry, and only there")
    return errors


def _grafana_errors(body: dict, signal: str) -> list[str]:
    errors = []
    if body.get("datasource_uid") != DATASOURCES[signal][0]:
        errors.append(f"grafana.datasource_uid: {body.get('datasource_uid')!r} is not {DATASOURCES[signal][0]!r}")
    targets = body.get("targets")
    if not isinstance(targets, list) or not targets or not all(isinstance(t, dict) for t in targets):
        return errors + ["grafana.targets: not a non-empty list of objects"]
    for t in targets:
        if {"refId", "datasource"} & set(t):
            errors.append("grafana.targets: refId and datasource come from the render")
        if not (t.get("expr") or t.get("query")):
            errors.append("grafana.targets: a target without a query")
    return errors


def _specs(body: dict) -> list[dict]:
    queries = (body.get("compositeQuery") or {}).get("queries") or []
    return [e.get("spec") or {} for e in queries if isinstance(e, dict)]


def _signoz_errors(body: dict, signal: str, panel: bool) -> list[str]:
    errors = []
    if body.get("noCache") is not True:
        errors.append("signoz.noCache: not true")
    if body.get("schemaVersion") != "v1":
        errors.append("signoz.schemaVersion: not v1")
    if body.get("requestType") not in REQUEST_TYPES:
        errors.append(f"signoz.requestType: {body.get('requestType')!r} is not one of {list(REQUEST_TYPES)}")
    if {"start", "end"} & set(body):
        errors.append("signoz: start and end come from the benchmark")
    queries = (body.get("compositeQuery") or {}).get("queries")
    if not isinstance(queries, list) or not queries:
        return errors + ["signoz.compositeQuery.queries: empty"]
    if panel and len(queries) != 1:
        errors.append("signoz.compositeQuery.queries: a panel takes exactly one query")
    for e in queries:
        kind, spec = e.get("type"), e.get("spec") or {}
        if kind not in SIGNOZ_QUERY:
            errors.append(f"signoz query type {kind!r} is not one of {sorted(SIGNOZ_QUERY)}")
        elif (kind == "promql") != (signal == "metrics"):
            errors.append(f"signoz: {signal} takes {'promql' if signal == 'metrics' else 'builder_query'}")
        elif kind == "builder_query" and spec.get("signal") != signal:
            errors.append(f"signoz.spec.signal: {spec.get('signal')!r} is not {signal!r}")
        if signal == "logs" and not LOGS_SCOPE.match((spec.get("filter") or {}).get("expression", "")):
            errors.append("signoz logs filter: must start with scope_name = 'homelab-dashboard' AND ...")
    return errors


def panels(doc: dict) -> list[dict]:
    return [q for q in doc["queries"] if q["panel"]]


def _grafana_type(q: dict) -> str:
    request = q["signoz"]["requestType"]
    if request == "time_series":
        return "timeseries"
    if q["signal"] == "logs":
        return "logs" if request == "raw" else "bargauge"
    return "table"


def render_grafana(doc: dict) -> dict:
    out = []
    for i, q in enumerate(panels(doc)):
        uid, kind = DATASOURCES[q["signal"]]
        ds = {"type": kind, "uid": uid}
        unit = (q.get("units") or {}).get("grafana")
        out.append({
            "id": i + 1,
            "title": q["title"],
            "description": f"queries.json {q['id']}",
            "type": _grafana_type(q),
            "datasource": ds,
            "gridPos": {"h": 8, "w": 12, "x": 12 * (i % 2), "y": 8 * (i // 2)},
            "targets": [{"refId": chr(ord("A") + j), "datasource": ds, **t}
                        for j, t in enumerate(q["grafana"]["targets"])],
            "fieldConfig": {"defaults": {"unit": unit} if unit else {}, "overrides": []},
            "options": {},
        })
    return {
        "uid": UID,
        "title": TITLE,
        "description": NOTE,
        "tags": ["o11y-compare"],
        "timezone": "utc",
        "schemaVersion": 39,
        "version": 1,
        "editable": False,
        "graphTooltip": 0,
        "time": {"from": "now-24h", "to": "now"},
        "refresh": "",
        "links": [],
        "annotations": {"list": []},
        "templating": {"list": []},
        "panels": out,
    }


def render_signoz(doc: dict) -> dict:
    out, items = {}, []
    for i, q in enumerate(panels(doc)):
        pid = q["id"].lower()
        body = q["signoz"]
        (query,) = body["compositeQuery"]["queries"]
        unit = (q.get("units") or {}).get("signoz")
        out[pid] = {
            "kind": "Panel",
            "spec": {
                "display": {"name": q["title"], "description": f"queries.json {q['id']}"},
                "plugin": {"kind": SIGNOZ_PANEL[body["requestType"]],
                           "spec": {"formatting": {"unit": unit}} if unit else {}},
                "queries": [{"kind": body["requestType"],
                             "spec": {"name": query["spec"]["name"],
                                      "plugin": {"kind": SIGNOZ_QUERY[query["type"]], "spec": query["spec"]}}}],
                "links": [],
            },
        }
        items.append({"x": 6 * (i % 2), "y": 6 * (i // 2), "width": 6, "height": 6,
                      "content": {"$ref": f"#/spec/panels/{pid}"}})
    return {
        "schemaVersion": "v6",
        "name": UID,
        "tags": [],
        "spec": {
            "display": {"name": TITLE, "description": NOTE},
            "variables": [],
            "panels": out,
            "layouts": [{"kind": "Grid", "spec": {"items": items}}],
            "duration": "24h",
            "links": [],
        },
    }


def dumps(obj: dict) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def render(doc: dict) -> dict[Path, str]:
    return {GRAFANA_OUT: dumps(render_grafana(doc)), SIGNOZ_OUT: dumps(render_signoz(doc))}


def main(argv: list[str] | None = None, root: Path = REPO) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when a committed file differs from its render")
    args = parser.parse_args(argv)
    doc = json.loads((root / QUERIES).read_text())
    errors = validate(doc)
    if errors:
        for e in errors:
            print(f"{QUERIES}: {e}", file=sys.stderr)
        return 2
    stale = []
    for rel, text in render(doc).items():
        path = root / rel
        current = path.read_text() if path.exists() else None
        if current == text:
            continue
        if args.check:
            stale.append(rel)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        print(f"wrote {rel}")
    if stale:
        for rel in stale:
            print(f"{rel} differs from its render: run scripts/o11y-dashboards-render.py", file=sys.stderr)
        return 1
    if args.check:
        print("dashboards: up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
