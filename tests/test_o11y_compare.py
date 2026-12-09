"""platform/o11y-compare: the comparison's stores and collector (spec observability-stack-choice, Testability)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent / "platform" / "o11y-compare"
STORE = {"traces": "otlp_http/tempo", "logs": "otlp_http/loki", "metrics": "otlp_http/prom"}


def load(name: str) -> dict:
    return yaml.safe_load((ROOT / name).read_text())


def docs(name: str) -> list[dict]:
    return [d for d in yaml.safe_load_all((ROOT / name).read_text()) if d]


def keys(node) -> set[str]:
    """Every mapping key anywhere under node."""
    if isinstance(node, dict):
        return set(node) | {k for v in node.values() for k in keys(v)}
    if isinstance(node, list):
        return {k for v in node for k in keys(v)}
    return set()


def test_prometheus_scrapes_evaluates_and_sends_nothing():
    (prom,) = [d for d in docs("resources/prometheus.yaml") if d["kind"] == "Prometheus"]
    spec = prom["spec"]
    for k in ("alerting", "ruleSelector", "ruleNamespaceSelector", "serviceMonitorSelector",
              "podMonitorSelector", "probeSelector", "scrapeConfigSelector", "remoteWrite",
              "additionalScrapeConfigs", "additionalAlertManagerConfigs"):
        assert k not in spec, k
    assert spec["enableOTLPReceiver"] is True
    assert spec["enableRemoteWriteReceiver"] is False


def test_no_grafana_alerting_provisioned():
    for f in sorted((ROOT / "resources").glob("*.yaml")):
        for d in docs(f"resources/{f.name}"):
            labels = (d.get("metadata") or {}).get("labels") or {}
            assert "grafana_alert" not in labels, f.name
            if d.get("kind") != "ConfigMap" or labels.get("grafana_datasource") != "1":
                continue
            for body in d["data"].values():
                prov = yaml.safe_load(body)
                assert set(prov) == {"apiVersion", "datasources"}
                for ds in prov["datasources"]:
                    if ds["type"] in ("loki", "prometheus"):
                        assert ds["jsonData"]["manageAlerts"] is False, ds["name"]


def test_tempo_has_no_generator_and_no_remote_write():
    values = load("values-tempo.yaml")
    assert values["tempo"]["metricsGenerator"]["enabled"] is False
    assert "remote_write" not in keys(values)
    assert "remote_write" not in values["config"] and "metrics_generator" not in values["config"]


def test_loki_answers_nothing_from_a_results_cache():
    values = load("values-loki.yaml")
    assert values["loki"]["query_range"]["cache_results"] is False
    assert values["resultsCache"]["enabled"] is False and values["chunksCache"]["enabled"] is False


@pytest.mark.parametrize("signal", sorted(STORE))
def test_fanout_sends_each_signal_to_signoz_and_its_store(signal):
    config = load("values-otel-fanout.yaml")["config"]
    pipe = config["service"]["pipelines"][signal]
    assert pipe["receivers"] == ["otlp"]
    assert sorted(pipe["exporters"]) == sorted(["otlp_http/signoz", STORE[signal]])
    # One batch, last, so both exporters get the same batches.
    assert pipe["processors"].count("batch") == 1 and pipe["processors"][-1] == "batch"


def test_fanout_exporters_are_the_four_stores_with_own_queues():
    config = load("values-otel-fanout.yaml")["config"]
    exporters = {k: v for k, v in config["exporters"].items() if v is not None}
    assert set(exporters) == {"otlp_http/signoz", *STORE.values()}
    for name, e in exporters.items():
        assert e["sending_queue"]["enabled"] is True and e["sending_queue"]["queue_size"] == 1000, name
        assert e["retry_on_failure"]["max_elapsed_time"] == "10m", name
        assert "storage" not in e["sending_queue"], name
    assert set(config["service"]["pipelines"]) == set(STORE)


REPO = ROOT.parent.parent
# Resource keys the dashboard's code sets itself (dashboard/internal/telemetry).
CODE_RESOURCE_KEYS = {"service.name", "service.version", "telemetry.sdk.name",
                      "telemetry.sdk.language", "telemetry.sdk.version"}


@pytest.mark.parametrize("role", ["web", "collector"])
def test_dashboard_resource_attributes_are_the_allow_list(role):
    allowed = json.loads((REPO / "dashboard/internal/telemetry/allowed-keys.json").read_text())["resource"]
    (deploy,) = [d for d in yaml.safe_load_all((REPO / f"apps/homelab-dashboard/{role}.yaml").read_text())
                 if d and d["kind"] == "Deployment"]
    (container,) = deploy["spec"]["template"]["spec"]["containers"]
    env = {e["name"]: e for e in container["env"]}
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"]["value"] == "http://otel-fanout.o11y-compare.svc:4318"
    attrs = dict(kv.split("=", 1) for kv in env["OTEL_RESOURCE_ATTRIBUTES"]["value"].split(","))
    assert set(attrs) | CODE_RESOURCE_KEYS == set(allowed)
    assert not set(attrs) & CODE_RESOURCE_KEYS
    # Every $(VAR) is defined before OTEL_RESOURCE_ATTRIBUTES, or the kubelet
    # leaves it unexpanded.
    names = [e["name"] for e in container["env"]]
    for v in attrs.values():
        if v.startswith("$("):
            assert names.index(v[2:-1]) < names.index("OTEL_RESOURCE_ATTRIBUTES"), v
