#!/usr/bin/env python3
"""Render the stack comparison dashboards from platform/o11y-compare/bench/queries*.json.

    scripts/o11y-dashboards-render.py           # write the four dashboard files and the allow-list
    scripts/o11y-dashboards-render.py --check   # exit 1 when a committed file differs

Experiment A, from queries.json: platform/o11y-compare/grafana/o11y-compare-a.json
(Grafana, uid o11y-compare-a, shipped as a ConfigMap) and
platform/o11y-compare/signoz/o11y-compare-a.json (a SigNoz v2 dashboard,
schemaVersion v6, the body scripts/o11y-signoz-dashboards.py sends).
Experiment B, from queries-b.json: platform/o11y-compare/grafana/o11y-compare-slo.json
(Grafana, uid o11y-compare-slo) and platform/o11y-compare/honeycomb/o11y-compare-slo.json
(the calculated fields, saved queries and board scripts/o11y-honeycomb-board.py
sends). Each holds its file's entries with `panel: true`, in file order, each
panel's query equal to its entry's body; the Honeycomb board also holds one
query per alert window. From dashboard/internal/telemetry/allowed-keys.json:
platform/o11y-compare/values-otel-fanout-honeycomb.yaml, otel-fanout's
transform/honeycomb processor, which keeps only those keys on what goes to
Honeycomb. Exit 2 when a query file breaks a rule of validate() or the key
file one of validate_allowed(); nothing is written then.

Stdlib only. Spec: .kiro/specs/observability-stack-choice (design "Dashboards",
"SLO dashboards").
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

QUERIES_B = Path("platform/o11y-compare/bench/queries-b.json")
GRAFANA_B_OUT = Path("platform/o11y-compare/grafana/o11y-compare-slo.json")
HONEYCOMB_OUT = Path("platform/o11y-compare/honeycomb/o11y-compare-slo.json")
ALLOWED_KEYS = Path("dashboard/internal/telemetry/allowed-keys.json")
HONEYCOMB_VALUES_OUT = Path("platform/o11y-compare/values-otel-fanout-honeycomb.yaml")

TITLE = "O11y compare / homelab-dashboard"
UID = "o11y-compare-a"
TITLE_B = "O11y compare / SLO"
UID_B = "o11y-compare-slo"
IDS = ("M1", "M2", "M3", "L1", "L2", "L3", "L4", "T1", "T2", "T3", "T4", "T5")
IDS_B = ("S1", "S2", "S3", "S4", "S5", "S6", "H1", "H2", "H3", "A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8")
RANGES = ("1h", "24h", "72h")
SECONDS = {"5m": 300, "30m": 1800, "1h": 3600, "6h": 21600, "24h": 86400, "72h": 259200}
ALERT_WINDOWS = ("5m", "30m", "1h", "6h")
ALERT_KINDS = ("condition", "counts")
CONTENDERS = {"a": ("grafana", "signoz"), "b": ("grafana", "honeycomb")}
# The datasets of B's two roles (design, open fact 7) and the two calculated fields.
HONEYCOMB_DATASETS = ("homelab-dashboard-web", "homelab-dashboard-collector")
CALCULATED_FIELDS = ("sli_available", "sli_fast")
HONEYCOMB_OPS = ("COUNT", "SUM", "AVG", "COUNT_DISTINCT", "HEATMAP", "MAX", "MIN", "P50", "P90", "P95", "P99")
HONEYCOMB_UI = "https://ui.eu1.honeycomb.io"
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
NOTE_B = "Rendered from platform/o11y-compare/bench/queries-b.json by scripts/o11y-dashboards-render.py; do not edit."
# Keys go into OTTL string literals and YAML scalars unquoted, so only this shape.
ATTRIBUTE_KEY = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*$")
OTTL_WIDTH = 96


def validate(doc: dict) -> list[str]:
    """Every rule a query file must meet; an empty list when it does."""
    errors: list[str] = []
    experiment = doc.get("experiment")
    contenders = CONTENDERS.get(experiment)
    if contenders is None:
        return [f"experiment: {experiment!r} is not one of {sorted(CONTENDERS)}"]
    if experiment == "b":
        return validate_b(doc)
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


def validate_b(doc: dict) -> list[str]:
    """The rules of queries-b.json: contenders grafana and honeycomb, ids S1-S6, H1-H3, A1-A8 in order."""
    errors: list[str] = []
    if not isinstance(doc.get("about"), str) or not doc["about"]:
        errors.append("about: missing")
    fields = doc.get("calculated_fields")
    if (not isinstance(fields, list) or not all(isinstance(f, dict) for f in fields)
            or [f.get("alias") for f in fields] != list(CALCULATED_FIELDS)):
        errors.append(f"calculated_fields: aliases are not exactly {list(CALCULATED_FIELDS)}")
    else:
        errors += [f"calculated_fields {f['alias']}: no expression" for f in fields
                   if not isinstance(f.get("expression"), str) or not f["expression"]]
    queries = doc.get("queries")
    if not isinstance(queries, list) or not all(isinstance(q, dict) for q in queries):
        return errors + ["queries: not a list of objects"]
    ids = [q.get("id") for q in queries]
    if ids != list(IDS_B):
        errors.append(f"queries: ids {ids} are not exactly {list(IDS_B)}, in that order")
    for q in queries:
        errors += [f"{q.get('id')}: {e}" for e in _entry_b_errors(q)]
    return errors


def _entry_b_errors(q: dict) -> list[str]:
    errors = []
    if not isinstance(q.get("title"), str) or not q["title"]:
        errors.append("title: missing")
    if q.get("range") not in RANGES:
        return errors + [f"range: {q.get('range')!r} is not one of {list(RANGES)}"]
    if not isinstance(q.get("panel"), bool):
        errors.append("panel: not a boolean")
    signal, request = q.get("signal"), q.get("request_type")
    if signal not in DATASOURCES:
        return errors + [f"signal: {signal!r} is not one of {sorted(DATASOURCES)}"]
    if request not in REQUEST_TYPES:
        return errors + [f"request_type: {request!r} is not one of {list(REQUEST_TYPES)}"]
    if "signoz" in q:
        errors.append("signoz: not a contender of experiment b")
    if not isinstance(q.get("grafana"), dict):
        errors.append("grafana: no body")
    else:
        errors += _grafana_errors(q["grafana"], signal)
    step = q.get("step_s")
    if request == "time_series" and (not isinstance(step, int) or step <= 0):
        errors.append(f"step_s: {step!r}: a time series needs a step in seconds")
    is_alert = str(q.get("id")).startswith("A")
    if is_alert:
        errors += _alert_errors(q.get("alert"), q.get("grafana"))
    elif "alert" in q:
        errors.append("alert: only the A entries carry one")
    if q.get("honeycomb") is not None:
        errors += _honeycomb_errors(q["honeycomb"], q, is_alert)
    elif q.get("panel") is True:
        errors.append("honeycomb: no body (every panel has one)")
    return errors


def _alert_errors(alert, grafana) -> list[str]:
    if not isinstance(alert, dict):
        return ["alert: missing"]
    errors = []
    if alert.get("kind") not in ALERT_KINDS:
        errors.append(f"alert.kind: {alert.get('kind')!r} is not one of {list(ALERT_KINDS)}")
    elif alert["kind"] == "counts" and len((grafana or {}).get("targets") or []) != 2:
        errors.append("alert.kind counts: needs two grafana targets, bad and all")
    t = alert.get("threshold")
    if isinstance(t, bool) or not isinstance(t, (int, float)) or not 0 < t < 1:
        errors.append(f"alert.threshold: {t!r} is not an error ratio between 0 and 1")
    w = alert.get("windows")
    if (not isinstance(w, list) or len(w) != 2 or not all(x in ALERT_WINDOWS for x in w)
            or SECONDS[w[0]] <= SECONDS[w[1]]):
        errors.append(f"alert.windows: {w!r} is not a long and a short window of {list(ALERT_WINDOWS)}")
    return errors


def _honeycomb_errors(body, q: dict, is_alert: bool) -> list[str]:
    if not isinstance(body, dict) or set(body) != {"dataset", "query"} or not isinstance(body["query"], dict):
        return ["honeycomb: not an object with exactly dataset and query"]
    errors = []
    if body["dataset"] not in HONEYCOMB_DATASETS:
        errors.append(f"honeycomb.dataset: {body['dataset']!r} is not one of {list(HONEYCOMB_DATASETS)}")
    query = body["query"]
    if {"time_range", "start_time", "end_time"} & set(query):
        errors.append("honeycomb.query: time_range, start_time and end_time come from the render")
    calcs = query.get("calculations")
    if not isinstance(calcs, list) or not calcs or not all(isinstance(c, dict) for c in calcs):
        return errors + ["honeycomb.query.calculations: not a non-empty list of objects"]
    for c in calcs:
        if c.get("op") not in HONEYCOMB_OPS:
            errors.append(f"honeycomb.query.calculations: op {c.get('op')!r} is not one of {list(HONEYCOMB_OPS)}")
        elif c["op"] != "COUNT" and not c.get("column"):
            errors.append(f"honeycomb.query.calculations: {c['op']} needs a column")
    if is_alert:
        (first, *rest) = calcs
        if (rest or first.get("op") != "AVG" or first.get("column") not in CALCULATED_FIELDS or "name" in first
                or {"formulas", "granularity", "orders", "limit", "havings"} & set(query)):
            errors.append("honeycomb.query: a trigger-shaped query is one unnamed AVG of a calculated field, "
                          "without formulas, granularity, orders, limit or havings")
        return errors
    span = SECONDS[q["range"]]
    granularity = query.get("granularity", q.get("step_s") if q.get("request_type") == "time_series" else None)
    if granularity is not None and (q.get("request_type") != "time_series" or not isinstance(granularity, int)
                                    or not span / 1000 <= granularity <= span):
        errors.append(f"honeycomb.query.granularity: {granularity!r} is not a time series step "
                      f"between {span // 1000} and {span} seconds")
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
    return _grafana(panels(doc), UID, TITLE, NOTE, QUERIES.name, _grafana_type)


def render_grafana_b(doc: dict) -> dict:
    kinds = {"time_series": "timeseries", "scalar": "stat", "raw": "table"}
    return _grafana(panels(doc), UID_B, TITLE_B, NOTE_B, QUERIES_B.name, lambda q: kinds[q["request_type"]])


def _grafana(entries: list[dict], uid_: str, title: str, note: str, source: str, panel_type) -> dict:
    out = []
    for i, q in enumerate(entries):
        uid, kind = DATASOURCES[q["signal"]]
        ds = {"type": kind, "uid": uid}
        unit = (q.get("units") or {}).get("grafana")
        out.append({
            "id": i + 1,
            "title": q["title"],
            "description": f"{source} {q['id']}",
            "type": panel_type(q),
            "datasource": ds,
            "gridPos": {"h": 8, "w": 12, "x": 12 * (i % 2), "y": 8 * (i // 2)},
            "targets": [{"refId": chr(ord("A") + j), "datasource": ds, **t}
                        for j, t in enumerate(q["grafana"]["targets"])],
            "fieldConfig": {"defaults": {"unit": unit} if unit else {}, "overrides": []},
            "options": {},
        })
    return {
        "uid": uid_,
        "title": title,
        "description": note,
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


def _window(w: str) -> str:
    return f"{w[:-1]} {w[-1]}"


def honeycomb_queries(doc: dict) -> list[dict]:
    """One saved query per panel and per alert window, with the time range the body leaves out."""
    out = []
    for q in doc["queries"]:
        body = q.get("honeycomb")
        if not body:
            continue
        if "alert" in q:
            below = round(1 - q["alert"]["threshold"], 6)
            column = body["query"]["calculations"][0]["column"]
            for w in q["alert"]["windows"]:
                out.append({
                    "key": f"{q['id']}-{w}",
                    "name": f"{q['id']} {q['title']}, {_window(w)} window",
                    "description": f"{QUERIES_B.name} {q['id']}: true when AVG({column}) < {below}",
                    "dataset": body["dataset"],
                    "query_style": "table",
                    "query": {**body["query"], "time_range": SECONDS[w]},
                })
            continue
        query = {**body["query"], "time_range": SECONDS[q["range"]]}
        if q["request_type"] == "time_series":
            query.setdefault("granularity", q["step_s"])
        out.append({
            "key": q["id"],
            "name": q["title"],
            "description": f"{QUERIES_B.name} {q['id']}",
            "dataset": body["dataset"],
            "query_style": "graph" if q["request_type"] == "time_series" else "table",
            "query": query,
        })
    return out


def render_honeycomb(doc: dict) -> dict:
    queries = honeycomb_queries(doc)
    datasets = sorted({q["dataset"] for q in queries})
    return {
        "description": NOTE_B,
        "derived_columns": [{"dataset": d, **f} for d in datasets for f in doc["calculated_fields"]],
        "queries": queries,
        "board": {"name": TITLE_B, "description": NOTE_B, "type": "flexible", "layout_generation": "auto"},
    }


def validate_allowed(doc) -> list[str]:
    """allowed-keys.json: a resource list and a list per span name, every key a plain dotted name."""
    if not isinstance(doc, dict) or not isinstance(doc.get("resource"), list) or not isinstance(doc.get("spans"), dict):
        return ["not an object with a resource list and a spans object"]
    lists = {"resource": doc["resource"], **{f"spans.{k}": v for k, v in doc["spans"].items()}}
    errors = []
    for where, keys in lists.items():
        if not isinstance(keys, list) or not all(isinstance(k, str) and ATTRIBUTE_KEY.match(k) for k in keys):
            errors.append(f"{where}: not a list of attribute keys")
    return errors


def honeycomb_keys(allowed: dict) -> tuple[list[str], list[str]]:
    """The resource list as is, and the union of every span's list: one span context serves them all."""
    return list(allowed["resource"]), sorted({k for keys in allowed["spans"].values() for k in keys})


def _statement(text: str, indent: str) -> list[str]:
    """One statement as a YAML list item; a long one becomes a folded scalar, wrapped between list items."""
    if len(indent) + 4 + len(text) <= OTTL_WIDTH:
        return [f"{indent}- '{text}'"]
    lines, line = [], ""
    for word in text.split(" "):
        if line and len(indent) + 2 + len(line) + 1 + len(word) > OTTL_WIDTH:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}" if line else word
    return [f"{indent}- >-", *(f"{indent}  {x}" for x in [*lines, line])]


def _keep_keys(context: str, keys: list[str]) -> str:
    return f"keep_keys({context}.attributes, [{', '.join(json.dumps(k) for k in keys)}])"


def render_honeycomb_values(allowed: dict) -> str:
    resource, span = honeycomb_keys(allowed)
    groups = (
        ("resource", [_keep_keys("resource", resource)]),
        ("scope", [_keep_keys("scope", [])]),
        ("span", [_keep_keys("span", span), 'set(span.status.message, "")']),
        ("spanevent", [_keep_keys("spanevent", [])]),
    )
    out = [
        f"# Rendered from {ALLOWED_KEYS} by scripts/o11y-dashboards-render.py; do not edit.",
        "# The second value file of otel-fanout: the allow-list of pipeline traces/honeycomb",
        '# (.kiro/specs/observability-stack-choice/design.md, "Honeycomb set-up").',
        "config:",
        "  processors:",
        "    transform/honeycomb:",
        "      # A failing statement drops the batch for Honeycomb, never sends it unfiltered.",
        "      error_mode: propagate",
        "      trace_statements:",
    ]
    for context, statements in groups:
        out += [f"        - context: {context}", "          statements:"]
        for s in statements:
            out += _statement(s, "            ")
    return "\n".join(out) + "\n"


def dumps(obj: dict) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def render(doc: dict) -> dict[Path, str]:
    if doc["experiment"] == "b":
        return {GRAFANA_B_OUT: dumps(render_grafana_b(doc)), HONEYCOMB_OUT: dumps(render_honeycomb(doc))}
    return {GRAFANA_OUT: dumps(render_grafana(doc)), SIGNOZ_OUT: dumps(render_signoz(doc))}


def main(argv: list[str] | None = None, root: Path = REPO) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when a committed file differs from its render")
    args = parser.parse_args(argv)
    rendered: dict[Path, str] = {}
    invalid = False
    for source in (QUERIES, QUERIES_B):
        doc = json.loads((root / source).read_text())
        errors = validate(doc)
        for e in errors:
            print(f"{source}: {e}", file=sys.stderr)
        invalid = invalid or bool(errors)
        if not errors:
            rendered.update(render(doc))
    allowed = json.loads((root / ALLOWED_KEYS).read_text())
    errors = validate_allowed(allowed)
    for e in errors:
        print(f"{ALLOWED_KEYS}: {e}", file=sys.stderr)
    invalid = invalid or bool(errors)
    if not errors:
        rendered[HONEYCOMB_VALUES_OUT] = render_honeycomb_values(allowed)
    if invalid:
        return 2
    stale = []
    for rel, text in rendered.items():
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
