#!/usr/bin/env python3
"""Decide which ci jobs a pull request's changed files can affect.

Usage: ci_scope.py [--event NAME] (--base REV [--head REV] | --files PATH...)
                   [--github-output FILE] [--summary FILE] [--explain]

Each changed path gets the union of the RULES it matches. A SHARED path, a
path no rule matches, an empty list, an event other than pull_request or any
error runs every scope (fail closed: exit 0, a ::warning:: for the errors).
--github-output gets `all=` and `<scope>=` (true|false) for every scope, in
one write; --summary and --explain get the decision as a Markdown table.
Dry run for a branch: ci_scope.py --base origin/main --head HEAD --explain.
Rules and reasons: docs/testing.md#path-scoping.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

# The scoped jobs of ci.yaml, plus `manifests` (render's kubeconform and Kyverno steps).
SCOPES = ("tests", "promtool", "alertmanager", "talos", "preprod", "site", "dashboard", "techradar",
          "drumcharts", "portal", "jamulus", "esphome", "manifests")

# Inputs of every job, or of the checks that always run: a change runs everything.
SHARED = (
    ".github/**",
    "scripts/ci/**",
    "scripts/lib/**",
    "ci/**",
    "Taskfile.yml",
    ".pre-commit-config.yaml",
    "scripts/check-restic-repos.sh",
    "scripts/dast-zap.sh",
    "scripts/kyverno-vendor.sh",
    "scripts/leak-check.sh",
    "scripts/nas-maintenance.sh",
    "scripts/pentest-scope-check.sh",
    "scripts/placeholder-allowlist.tsv",
    "scripts/placeholder-check.sh",
    "scripts/published-hostnames.sh",
    "scripts/render-deploy.sh",
    "scripts/renovate-dryrun.js",
    "scripts/restic-rekey.sh",
    "scripts/secrets-check.sh",
    "scripts/secrets-inventory.sh",
    "scripts/site-denylist.sh",
    "scripts/site.sh",
    "scripts/tls-check.sh",
    "scripts/tofu.sh",
    "scripts/trivy-gate.sh",
    "scripts/trivy-waivers.sh",
    "scripts/vendor-upstream.sh",
    "scripts/zap_sarif.py",
)

_MANIFESTS = frozenset({"manifests", "tests"})

# Additive: a path gets the union of every rule it matches.
RULES: tuple[tuple[str, frozenset[str]], ...] = tuple((p, frozenset(s)) for p, s in (
    # The radar links into docs and specs (techradar-check.sh). Specs are
    # also read by test_evcc.py (no plaintext solar forecast).
    ("docs/**", {"techradar"}),
    (".kiro/specs/**", {"techradar", "tests"}),
    # Read by test_pentest_scope.py, test_vuln_enrich.py and triage.sh under test_triage.sh.
    ("docs/pentest/**", {"tests"}),
    ("docs/runbooks/**", {"tests"}),
    (".kiro/steering/**", set()),
    ("dashboard/**", {"dashboard"}),
    ("dashboard/internal/web/**", {"site"}),
    # drumcharts pins the same go line; test_vuln_scan.py lists every module.
    ("dashboard/go.mod", {"drumcharts", "tests"}),
    ("dashboard/internal/web/testdata/**", {"tests"}),
    ("dashboard/internal/telemetry/**", {"tests"}),
    ("dashboard/internal/collector/testdata/**", {"tests"}),
    ("portal/**", {"portal"}),
    # site-check.sh byte-checks the portal's layout and palette copies.
    ("portal/internal/web/**", {"site"}),
    ("techradar/**", {"techradar"}),
    ("drumcharts/**", {"drumcharts", "site"}),
    ("portal/go.mod", {"tests"}),
    ("techradar/go.mod", {"tests"}),
    ("drumcharts/go.mod", {"tests"}),
    ("site/**", {"site", "tests"}),
    ("site/assets/css/**", {"drumcharts"}),
    ("apps/website/**", {"site"}),
    ("apps/website/techradar/**", {"techradar"}),
    ("jamulus/**", {"jamulus", "tests"}),
    ("platform/jamulus-probe/**", {"jamulus"}),
    ("esphome/**", {"esphome", "tests"}),
    ("scripts/esphome.sh", {"esphome", "tests"}),
    # talos-preprod.sh reads kubernetesVersion and two node patches.
    ("talos/**", {"talos", "preprod", "tests"}),
    ("scripts/talos-genconfig.sh", {"talos", "tests"}),
    # tuppr's versions equal talconfig's; the talos plan rehearses Cilium and Gateway API changes.
    ("platform/tuppr/**", {"talos"}),
    # talos-preprod.sh installs Cilium with its values.
    ("infrastructure/cilium/**", {"talos", "preprod"}),
    ("infrastructure/gateway-api/**", {"talos"}),
    ("platform/keycloak/realm/access.conf", {"portal"}),
    ("platform/keycloak/realm/groups.conf", {"portal"}),
    ("platform/kube-prometheus-stack/values.yaml", {"alertmanager"}),
    ("tests/**", {"tests"}),
    ("tests/prometheus/**", {"promtool"}),
    ("tests/alertmanager/**", {"alertmanager"}),
    # kind-preprod.sh and talos-preprod.sh read deploy/; render-deploy --check keeps sources and deploy/ in step.
    ("deploy/**", {"manifests", "preprod", "tests"}),
    ("apps/**", _MANIFESTS),
    ("platform/**", _MANIFESTS),
    ("infrastructure/**", _MANIFESTS),
    ("clusters/**", _MANIFESTS),
    ("components/**", _MANIFESTS),
    ("bootstrap/**", _MANIFESTS),
    ("policies/**", _MANIFESTS),
    ("scripts/nas-canary/**", _MANIFESTS),
    ("scripts/**", {"tests"}),
))

# promtool-check.sh reads deploy/, alertmanager-test.sh platform/ and apps/.
PROMRULE_DIRS = ("deploy/", "platform/", "apps/")
PROMRULE = re.compile(r"(?m)^kind:\s*PrometheusRule\s*$")
PROMRULE_SCOPES = frozenset({"promtool", "alertmanager"})

Reader = Callable[[str], Iterable[str]]


@dataclass
class Decision:
    all: bool
    reason: str = ""
    scopes: dict[str, list[str]] = field(default_factory=lambda: {s: [] for s in SCOPES})
    warn: bool = False

    def runs(self, scope: str) -> bool:
        return self.all or bool(self.scopes.get(scope))


def everything(reason: str, warn: bool = False) -> Decision:
    return Decision(all=True, reason=reason, warn=warn)


def matches(pattern: str, path: str) -> bool:
    """An exact path, or `dir/**` for everything under dir/."""
    if pattern.endswith("/**"):
        return path.startswith(pattern[:-2])
    return path == pattern


def is_shared(path: str) -> bool:
    return any(matches(p, path) for p in SHARED)


def rule_scopes(path: str) -> frozenset[str] | None:
    """The scopes the path rules give, or None when no rule matches."""
    hits = [s for p, s in RULES if matches(p, path)]
    if "/" not in path and path.endswith(".md"):
        hits.append(frozenset())
    return frozenset().union(*hits) if hits else None


def is_promrule_candidate(path: str) -> bool:
    return path.startswith(PROMRULE_DIRS) and path.endswith((".yaml", ".yml"))


def classify(paths: Iterable[str], read: Reader) -> Decision:
    """Map changed paths to scopes; `read(path)` gives the head and base texts."""
    try:
        paths = list(paths)
        if not paths:
            return everything("no changed files", warn=True)
        decision = Decision(all=False)
        for path in paths:
            if is_shared(path):
                return everything(f"shared input {path}")
            scopes = rule_scopes(path)
            if scopes is None:
                return everything(f"no rule for {path}", warn=True)
            if is_promrule_candidate(path) and any(PROMRULE.search(t) for t in read(path)):
                scopes |= PROMRULE_SCOPES
            for s in scopes:
                decision.scopes[s].append(path)
        return decision
    except Exception as e:  # fail closed
        return everything(f"error: {e}", warn=True)


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, check=False)


def changed(base: str, head: str) -> list[str]:
    # --no-renames lists a move under both paths.
    r = git("diff", "--no-renames", "--name-only", "-z", base, head)
    if r.returncode != 0:
        raise RuntimeError(f"git diff {base} {head}: {r.stderr.decode(errors='replace').strip()}")
    return [p for p in r.stdout.decode().split("\0") if p]


def git_reader(base: str, head: str) -> Reader:
    def read(path: str) -> list[str]:
        texts = []
        for rev in (head, base):
            if git("cat-file", "-e", f"{rev}:{path}").returncode == 0:
                r = git("show", f"{rev}:{path}")
                if r.returncode != 0:
                    raise RuntimeError(f"git show {rev}:{path} failed")
                texts.append(r.stdout.decode(errors="replace"))
        return texts
    return read


def tree_reader(path: str) -> list[str]:
    p = Path(path)
    return [p.read_text(errors="replace")] if p.is_file() else []


def table(d: Decision) -> str:
    lines = ["| Scope | Decision | Triggered by |", "|---|---|---|"]
    for s in SCOPES:
        if d.all:
            why = f"everything: {d.reason}"
        else:
            files = d.scopes[s]
            why = ", ".join(f"`{f}`" for f in files[:3])
            if len(files) > 3:
                why += f" (+{len(files) - 3} more)"
        lines.append(f"| {s} | {'run' if d.runs(s) else 'skip'} | {why} |")
    return "\n".join(lines) + "\n"


def outputs(d: Decision) -> str:
    lines = [f"all={'true' if d.all else 'false'}"]
    lines += [f"{s}={'true' if d.runs(s) else 'false'}" for s in SCOPES]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ci jobs a change can affect")
    ap.add_argument("--event", default="pull_request", help="GitHub event; only pull_request is scoped")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--base", help="base revision (git mode)")
    src.add_argument("--files", nargs="+", help="changed paths, read from the working tree")
    ap.add_argument("--head", default="HEAD", help="head revision (git mode)")
    ap.add_argument("--github-output", help="file to append the outputs to ($GITHUB_OUTPUT)")
    ap.add_argument("--summary", help="file to append the Markdown table to ($GITHUB_STEP_SUMMARY)")
    ap.add_argument("--explain", action="store_true", help="print the table on stdout")
    args = ap.parse_args(argv)

    try:
        if args.event != "pull_request":
            decision = everything(f"event {args.event}")
        elif args.files is not None:
            decision = classify(args.files, tree_reader)
        else:
            decision = classify(changed(args.base, args.head), git_reader(args.base, args.head))
    except Exception as e:  # fail closed
        decision = everything(f"error: {e}", warn=True)

    if decision.warn:
        print(f"::warning::ci_scope: every job runs: {decision.reason}")
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as f:
            f.write(outputs(decision))
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as f:
            f.write("### ci scope\n\n" + table(decision))
    if args.explain:
        print(table(decision), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
