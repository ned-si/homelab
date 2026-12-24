"""Checks for the Grafana dashboards in platform/kube-prometheus-stack/dashboards.

Structure only: every file is valid JSON, uids are unique and stable, every
panel and target uses a datasource variable (`${datasource}` for Prometheus,
`${statistics}` for Home Assistant's statistics), panel ids are unique and
panels do not overlap. When promtool is on PATH (CI), every PromQL expression
is also parsed by `promtool check rules`. SQL reads only the tables the
reader role is granted (apps/home/statistics-reader.yaml). Every dashboard
ConfigMap carries its Grafana folder (annotation `grafana_folder`).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent
DASH_DIR = REPO / "platform" / "kube-prometheus-stack" / "dashboards"
DASHBOARDS = sorted(DASH_DIR.glob("*.json"))
EXPECTED_UIDS = {"home-energy", "homelab-overview", "homelab-security", "homelab-cicd", "homelab-lan", "homelab-network", "homelab-nodes", "homelab-storage", "homelab-usage", "home", "homelab-aws", "homelab-data-protection", "homelab-automation", "homelab-alerts", "home-heating", "home-car", "home-lights"}


def load(path: Path) -> dict:
    return json.loads(path.read_text())


def all_panels(board: dict) -> list[dict]:
    out = []
    for p in board.get("panels", []):
        out.append(p)
        out.extend(p.get("panels", []))
    return out


def annotations(board: dict) -> list[dict]:
    return board.get("annotations", {}).get("list", [])


def exprs(board: dict) -> list[str]:
    panel = [t["expr"] for p in all_panels(board) for t in p.get("targets", []) if "expr" in t]
    return panel + [a["expr"] for a in annotations(board) if "expr" in a]


@pytest.mark.parametrize("path", DASHBOARDS, ids=lambda p: p.name)
def test_annotations_use_the_variable(path):
    for a in annotations(load(path)):
        assert a.get("datasource", {}).get("uid") == "${datasource}", a["name"]
        assert a.get("expr", "").strip(), a["name"]


def test_expected_dashboards_present():
    assert {load(p)["uid"] for p in DASHBOARDS} == EXPECTED_UIDS


def test_kustomization_lists_every_file():
    kust = (DASH_DIR / "kustomization.yaml").read_text()
    for p in DASHBOARDS:
        assert f"- {p.name}" in kust, f"{p.name} is not in the configMapGenerator"


SQL_TYPE = "grafana-postgresql-datasource"
VARIABLES = {"${datasource}", "${statistics}"}


@pytest.mark.parametrize("path", DASHBOARDS, ids=lambda p: p.name)
def test_datasource_is_the_variable(path):
    board = load(path)
    variables = [v for v in board["templating"]["list"] if v.get("type") == "datasource"]
    assert [v["name"] for v in variables] in (["datasource"], ["datasource", "statistics"])
    assert variables[0]["query"] == "prometheus"
    assert variables[0]["current"]["value"] == "prometheus"
    if len(variables) == 2:
        assert variables[1]["query"] == SQL_TYPE
        assert variables[1]["current"]["value"] == "ha-statistics"
    allowed = {f"${{{v['name']}}}" for v in variables}
    for p in all_panels(board):
        if p["type"] in ("row", "text"):
            continue
        uid = p.get("datasource", {}).get("uid")
        assert uid in allowed, p["title"]
        for t in p["targets"]:
            assert t.get("datasource", {}).get("uid") == uid, p["title"]


@pytest.mark.parametrize("path", DASHBOARDS, ids=lambda p: p.name)
def test_panel_ids_unique_and_no_overlap(path):
    panels = all_panels(load(path))
    ids = [p["id"] for p in panels]
    assert len(ids) == len(set(ids))
    cells = {}
    for p in panels:
        g = p["gridPos"]
        assert 0 <= g["x"] and g["x"] + g["w"] <= 24, p["title"]
        for x in range(g["x"], g["x"] + g["w"]):
            for y in range(g["y"], g["y"] + g["h"]):
                assert (x, y) not in cells, f"{p['title']} overlaps {cells[(x, y)]}"
                cells[(x, y)] = p["title"]


@pytest.mark.parametrize("path", DASHBOARDS, ids=lambda p: p.name)
def test_every_query_panel_has_an_expression(path):
    for p in all_panels(load(path)):
        if p["type"] in ("row", "text"):
            continue
        assert p["targets"], p["title"]
        key = "rawSql" if p["datasource"]["uid"] == "${statistics}" else "expr"
        assert all(t.get(key, "").strip() for t in p["targets"]), p["title"]


GRANTS = REPO / "apps" / "home" / "statistics-reader.yaml"


def granted_tables() -> set[str]:
    text = GRANTS.read_text()
    found = set()
    for target in re.findall(r"GRANT SELECT ON TABLE (.+?) TO ha_statistics_reader", text):
        found |= {t.strip().removeprefix("public.") for t in target.split(",")}
    return found


def test_sql_reads_only_granted_tables():
    """Grafana's reader sees the statistics and tariffs only, never `states`."""
    granted = granted_tables()
    assert {"statistics", "statistics_meta"} <= granted
    queries = [t["rawSql"] for path in DASHBOARDS for p in all_panels(load(path)) for t in p.get("targets", [])
               if "rawSql" in t]
    assert queries
    for q in queries:
        ctes = set(re.findall(r"\b(\w+)\s+AS\s*\(", q, re.I))
        tables = set(re.findall(r"\b(?:FROM|JOIN)\s+(?!LATERAL\b)([A-Za-z_][\w.]*)", q, re.I))
        read = {t.removeprefix("public.") for t in tables} - ctes
        assert read and read <= granted, read - granted


def test_promql_parses(tmp_path):
    if shutil.which("promtool") is None:
        pytest.skip("promtool not installed (CI installs it in the tests job)")
    rules = []
    for path in DASHBOARDS:
        for i, e in enumerate(exprs(load(path))):
            # Dashboard variables are not PromQL; none are used in queries today.
            assert "$" not in e, f"{path.name}: template variable in query: {e}"
            rules.append({"record": f"dashboard:check:{path.stem.replace('-', '_')}_{i}", "expr": e})
    f = tmp_path / "dashboards.rules.json"
    f.write_text(json.dumps({"groups": [{"name": "dashboards", "rules": rules}]}))
    r = subprocess.run(["promtool", "check", "rules", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr

KPS_VALUES = REPO / "platform" / "kube-prometheus-stack" / "values.yaml"
O11Y_KUST = REPO / "platform" / "o11y-compare" / "grafana" / "kustomization.yaml"


def uid_of(filename: str) -> str:
    return load(DASH_DIR / filename)["uid"]


def test_every_dashboard_has_its_folder():
    kust = yaml.safe_load((DASH_DIR / "kustomization.yaml").read_text())
    for entry in kust["configMapGenerator"]:
        (f,) = entry["files"]
        uid = uid_of(f)
        want = "Home" if uid == "home" or uid.startswith("home-") else "Platform"
        got = entry.get("options", {}).get("annotations", {}).get("grafana_folder")
        assert got == want, f"{f}: grafana_folder {got!r}, want {want!r}"


def test_o11y_compare_dashboards_in_experiments():
    kust = yaml.safe_load(O11Y_KUST.read_text())
    assert kust["generatorOptions"]["annotations"]["grafana_folder"] == "Experiments"


def test_sidecar_reads_the_folder_annotation():
    dashboards = yaml.safe_load(KPS_VALUES.read_text())["grafana"]["sidecar"]["dashboards"]
    assert dashboards["folderAnnotation"] == "grafana_folder"
    assert dashboards["provider"]["foldersFromFilesStructure"] is True
    assert dashboards["annotations"]["grafana_folder"] == "Platform components"
