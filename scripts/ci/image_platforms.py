#!/usr/bin/env python3
"""Every pinned image digest the cluster pulls has a linux/arm64 manifest (#2307).

Collects each `<name>[:tag]@sha256:<digest>` in deploy/ and each `FROM` of a
Dockerfile (except `--platform=$BUILDPLATFORM` stages, which run on the
CI builder), deduplicated by name@digest, and reads its manifest with
`docker buildx imagetools inspect`. Passes: an index listing linux/arm64, or a
single manifest whose config says linux/arm64. An empty index (python
3.15.2-alpine3.25 on 2026-12-08), a digest the registry does not have or any
other definite answer fails.

--base <rev>: only digests absent from those files at <rev> (pull requests).
--cache <file>: name@digest lines that passed before; a digest's content never
changes, so they are skipped and new passes appended.
Timeouts, 429 and 5xx are retried; when the retries run out the image is a
warning, not a failure, so a registry outage never blocks a merge or a revert.

Exit 1 on any failure, 2 on a usage or git error. DOCKER_BIN overrides docker.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# name (a registry port only before a /), optional tag, digest
REF = re.compile(r"(?<![\w./:@-])([a-z0-9][a-z0-9._/-]*(?::[0-9]+/[a-z0-9._/-]+)?)(?::[\w.-]+)?@(sha256:[0-9a-f]{64})")
FROM = re.compile(r"^\s*FROM\s+(.*)$", re.I | re.M)
DIGEST = r"@sha256:[0-9a-f]{64}"
TRANSIENT = re.compile(r"timeout|timed out|deadline exceeded|connection reset|connection refused|no such host"
                       r"|unexpected EOF|\b429\b|too many requests|toomanyrequests|\b5\d\d\b", re.I)
BACKOFF = (5, 15, 45)
CALL_TIMEOUT = 60
WORKERS = 8
INDEX_TYPES = ("application/vnd.oci.image.index.v1+json",
               "application/vnd.docker.distribution.manifest.list.v2+json")


class Transient(Exception):
    pass


def tracked(root: Path) -> list[str]:
    out = subprocess.run(["git", "-C", str(root), "ls-files", "--cached", "--others", "--exclude-standard",
                          "--", "deploy", "*Dockerfile"],
                         capture_output=True, text=True, check=True).stdout
    return [p for p in out.splitlines() if p.startswith("deploy/") or p.rsplit("/", 1)[-1] == "Dockerfile"]


def refs_in(path: str, text: str) -> list[tuple[str, str]]:
    """(name, digest) pairs; Dockerfiles count only FROM lines that run on the target platform."""
    if path.rsplit("/", 1)[-1] == "Dockerfile":
        text = "\n".join(m.group(1) for m in FROM.finditer(text) if "$BUILDPLATFORM" not in m.group(1))
    return [(re.sub(r"^docker\.io/(library/)?", "", m.group(1)), m.group(2)) for m in REF.finditer(text)]


def collect(root: Path) -> dict[str, set[str]]:
    """name@digest -> files that use it."""
    images: dict[str, set[str]] = {}
    for p in tracked(root):
        f = root / p
        if not f.is_file():
            continue
        for name, digest in refs_in(p, f.read_text(errors="replace")):
            images.setdefault(f"{name}@{digest}", set()).add(p)
    return images


def base_digests(root: Path, base: str) -> set[str]:
    p = subprocess.run(["git", "-C", str(root), "grep", "-h", "-o", "-I", "-E", DIGEST, base,
                        "--", "deploy", "*Dockerfile"], capture_output=True, text=True)
    if p.returncode not in (0, 1):
        raise SystemExit(f"image_platforms: git grep at {base}: {(p.stderr or '').strip()[:200]}")
    return {d.lstrip("@") for d in p.stdout.split()}


def run(docker: str, args: list[str], sleep=time.sleep) -> str:
    """stdout of a docker call; retries transient failures, Transient when they run out."""
    err = ""
    for attempt in range(len(BACKOFF) + 1):
        try:
            p = subprocess.run([docker, "buildx", "imagetools", "inspect", *args],
                               capture_output=True, text=True, timeout=CALL_TIMEOUT)
            rc, err = p.returncode, (p.stderr or "").strip()
        except subprocess.TimeoutExpired:
            rc, err = 124, f"timeout after {CALL_TIMEOUT}s"
        if rc == 0:
            return p.stdout
        if not TRANSIENT.search(err):
            raise ValueError(err.splitlines()[-1] if err else f"docker exit {rc}")
        if attempt < len(BACKOFF):
            sleep(BACKOFF[attempt])
    raise Transient(err.splitlines()[-1] if err else "registry error")


def platforms(doc: dict) -> list[str]:
    return sorted({f"{(m.get('platform') or {}).get('os')}/{(m.get('platform') or {}).get('architecture')}"
                   for m in doc.get("manifests") or []
                   if (m.get("annotations") or {}).get("vnd.docker.reference.type") != "attestation-manifest"})


def inspect(docker: str, ref: str) -> tuple[str, str]:
    """(ok|fail|warn, detail) for one name@digest."""
    try:
        doc = json.loads(run(docker, ["--raw", ref]))
        if doc.get("mediaType") in INDEX_TYPES or "manifests" in doc:
            found = platforms(doc)
            if "linux/arm64" in found:
                return "ok", "index"
            return "fail", f"index without linux/arm64 (platforms: {', '.join(found) or 'none'})"
        cfg = json.loads(run(docker, [ref, "--format", "{{json .Image}}"]))
        plat = f"{cfg.get('os')}/{cfg.get('architecture')}"
        return ("ok", "single manifest") if plat == "linux/arm64" else ("fail", f"single manifest for {plat}")
    except Transient as e:
        return "warn", f"registry unavailable after {len(BACKOFF)} retries: {e}"
    except (ValueError, AttributeError) as e:
        return "fail", str(e)[:300]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".", help="repository root (default .)")
    ap.add_argument("--base", default="", help="check only digests absent at this git revision")
    ap.add_argument("--cache", help="file of name@digest lines that passed before")
    a = ap.parse_args(argv)
    root = Path(a.root)
    start = time.monotonic()

    images = collect(root)
    todo = sorted(images)
    if a.base:
        before = base_digests(root, a.base)
        todo = [r for r in todo if r.split("@", 1)[1] not in before]
    cache = Path(a.cache) if a.cache else None
    passed = set(cache.read_text().split()) if cache and cache.is_file() else set()
    cached = [r for r in todo if r in passed]
    todo = [r for r in todo if r not in passed]

    print("### Image platforms (linux/arm64)\n")
    scope = f"new against {a.base[:12]}" if a.base else "all"
    print(f"Digests: {len(images)} in deploy/ and Dockerfiles; {scope}: {len(todo) + len(cached)}, "
          f"cached {len(cached)}, to check {len(todo)}.\n")
    results: list[tuple[str, str, str]] = []
    if todo:
        docker = os.environ.get("DOCKER_BIN") or shutil.which("docker")
        if not docker:
            print("image_platforms: docker not found (needs docker buildx)", file=sys.stderr)
            return 2
        with ThreadPoolExecutor(WORKERS) as pool:
            results = [(r, *res) for r, res in zip(todo, pool.map(lambda r: inspect(docker, r), todo))]
    for ref, status, detail in results:
        if status != "ok":
            print(f"- {'FAIL' if status == 'fail' else 'WARN'} {ref} ({', '.join(sorted(images[ref]))}): {detail}")
    new = [r for r, s, _ in results if s == "ok"]
    if cache and new:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text("".join(f"{r}\n" for r in sorted(passed | set(new))))
    failed = sum(1 for _, s, _ in results if s == "fail")
    warned = sum(1 for _, s, _ in results if s == "warn")
    print(f"\nPassed {len(new)}, failed {failed}, unresolved {warned} in {time.monotonic() - start:.1f}s.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
