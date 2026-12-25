"""tuppr's health-check read access: rbac.healthCheckRules in platform/tuppr/values.yaml.

Every health check in platform/tuppr/upgrades/ needs get, list and watch on
its kind, and the rules grant nothing else: only those verbs, no `*`, no
Secrets. Each check is a function, tested on fixtures, then run on the
repository.
"""
from __future__ import annotations

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
VALUES = REPO / "platform" / "tuppr" / "values.yaml"
UPGRADES = REPO / "platform" / "tuppr" / "upgrades"
READ = {"get", "list", "watch"}


def health_checks(directory: Path) -> list[dict]:
    """Every spec.healthChecks entry of the upgrade resources in directory."""
    checks = []
    for path in sorted(directory.glob("*.yaml")):
        for doc in yaml.safe_load_all(path.read_text()):
            if doc and doc.get("kind") in {"TalosUpgrade", "KubernetesUpgrade"}:
                checks += doc.get("spec", {}).get("healthChecks", [])
    return checks


def resource(check: dict) -> tuple[str, str]:
    """(API group, resource) of a health check. Plural by `s`: an irregular kind fails closed."""
    api_version = check["apiVersion"]
    group = api_version.rsplit("/", 1)[0] if "/" in api_version else ""
    return group, check["kind"].lower() + "s"


def uncovered(checks: list[dict], rules: list[dict]) -> list[str]:
    """Health checks whose kind no rule lets tuppr get, list and watch."""
    missing = []
    for check in checks:
        group, res = resource(check)
        if not any(group in r.get("apiGroups", []) and res in r.get("resources", [])
                   and READ <= set(r.get("verbs", [])) for r in rules):
            missing.append(f"{check['apiVersion']} {check['kind']}")
    return missing


def too_broad(rules: list[dict]) -> list[str]:
    """Rules that grant more than get, list and watch, use `*`, or match Secrets."""
    bad = []
    for i, rule in enumerate(rules):
        values = rule.get("apiGroups", []) + rule.get("resources", []) + rule.get("verbs", [])
        if any("*" in v for v in values):
            bad.append(f"rule {i}: *")
        if "secrets" in rule.get("resources", []):
            bad.append(f"rule {i}: secrets")
        if set(rule.get("verbs", [])) - READ:
            bad.append(f"rule {i}: verbs {sorted(set(rule['verbs']) - READ)}")
        if rule.get("nonResourceURLs"):
            bad.append(f"rule {i}: nonResourceURLs")
    return bad


NODE = {"apiVersion": "v1", "kind": "Node"}
APP = {"apiVersion": "argoproj.io/v1alpha1", "kind": "Application"}
NODE_RULE = {"apiGroups": [""], "resources": ["nodes"], "verbs": ["get", "list", "watch"]}


def test_uncovered_fixtures() -> None:
    assert uncovered([NODE], [NODE_RULE]) == []
    assert uncovered([NODE, APP], [NODE_RULE]) == ["argoproj.io/v1alpha1 Application"]
    assert uncovered([NODE], [{**NODE_RULE, "verbs": ["get", "list"]}]) == ["v1 Node"]
    assert uncovered([APP], [{**NODE_RULE, "apiGroups": ["apps"], "resources": ["applications"]}]) != []


def test_too_broad_fixtures() -> None:
    assert too_broad([NODE_RULE]) == []
    assert too_broad([{"apiGroups": ["*"], "resources": ["*"], "verbs": ["get", "list", "watch"]}]) != []
    assert too_broad([{**NODE_RULE, "resources": ["secrets"]}]) == ["rule 0: secrets"]
    assert too_broad([{**NODE_RULE, "verbs": ["get", "patch"]}]) == ["rule 0: verbs ['patch']"]
    assert too_broad([{**NODE_RULE, "resources": ["nodes/*"]}]) == ["rule 0: *"]


def test_health_checks_found() -> None:
    kinds = {c["kind"] for c in health_checks(UPGRADES)}
    assert {"Node", "Application"} <= kinds


def test_every_health_check_kind_is_readable() -> None:
    rules = yaml.safe_load(VALUES.read_text())["rbac"]["healthCheckRules"]
    assert uncovered(health_checks(UPGRADES), rules) == []


def test_health_check_rules_are_read_only_and_narrow() -> None:
    rules = yaml.safe_load(VALUES.read_text())["rbac"]["healthCheckRules"]
    assert rules
    assert too_broad(rules) == []
