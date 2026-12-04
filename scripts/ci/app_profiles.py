#!/usr/bin/env python3
"""Assertion profile for the root Application.

  root         clusters/homelab/root.yaml: name `root`, namespace `argo`, no
               finalizers, automated == {prune: false, selfHeal: true},
               targetRevision `main` (trunk-based), path deploy/clusters/homelab/bootstrap,
               repoURL equal to the config repository URL (`.git` stripped on
               both sides), `ServerSideApply=true` in syncOptions.

Used by scripts/ci/repo_policy.py on the files in git; the operator's local
apply-time tool applies the same profile to what it pipes into kubectl, and
both share the fixtures in tests/fixtures/apps/.

CLI: app_profiles.py <profile> <file>  -- exit 1 and one
line per failed assertion on stderr; no output on success.
"""
from __future__ import annotations

import json
import subprocess
import sys

CONFIG_REPO = "https://github.com/ned-si/homelab"


def _norm(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    return url[:-4] if url.endswith(".git") else url


def _common(doc: dict, name: str) -> list[str]:
    fails = []
    meta = doc.get("metadata") or {}
    if doc.get("kind") != "Application" or str(doc.get("apiVersion", "")).partition("/")[0] != "argoproj.io":
        fails.append("not an argoproj.io Application")
    if meta.get("name") != name:
        fails.append(f"metadata.name is {meta.get('name')!r}, expected {name!r}")
    if meta.get("namespace") != "argo":
        fails.append(f"metadata.namespace is {meta.get('namespace')!r}, expected 'argo'")
    if meta.get("finalizers"):
        fails.append("metadata.finalizers must be absent")
    return fails


def check_root(doc: dict, repo_url: str = CONFIG_REPO) -> list[str]:
    fails = _common(doc, "root")
    spec = doc.get("spec") or {}
    src = spec.get("source") or {}
    sync = spec.get("syncPolicy") or {}
    if sync.get("automated") != {"prune": False, "selfHeal": True}:
        fails.append("syncPolicy.automated must be exactly {prune: false, selfHeal: true}")
    if src.get("targetRevision") != "main":
        fails.append(f"source.targetRevision is {src.get('targetRevision')!r}, expected 'main'")
    if src.get("path") != "deploy/clusters/homelab/bootstrap":
        fails.append(f"source.path is {src.get('path')!r}, expected 'deploy/clusters/homelab/bootstrap'")
    if _norm(src.get("repoURL", "")) != _norm(repo_url):
        fails.append("source.repoURL is not the config repository")
    if "ServerSideApply=true" not in (sync.get("syncOptions") or []):
        fails.append("syncPolicy.syncOptions lacks ServerSideApply=true")
    return fails


PROFILES = {"root": check_root}


def load_one(path: str) -> dict:
    out = subprocess.run(["yq", "-o=json", "-I=0", ".", path], capture_output=True, text=True, check=True).stdout
    docs = [json.loads(line) for line in out.splitlines() if line.strip()]
    docs = [d for d in docs if isinstance(d, dict)]
    if len(docs) != 1:
        raise ValueError(f"{path}: expected exactly one document, found {len(docs)}")
    return docs[0]


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in PROFILES:
        print("usage: app_profiles.py root <file>", file=sys.stderr)
        return 64
    fails = PROFILES[argv[0]](load_one(argv[1]))
    for f in fails:
        print(f"{argv[0]}: {f}", file=sys.stderr)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
