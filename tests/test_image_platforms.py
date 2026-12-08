"""scripts/ci/image_platforms.py: collection, changed-only scope, cache, retries (fake docker, no network)."""
from __future__ import annotations

import json
import subprocess
import textwrap

import pytest

from conftest import write

import image_platforms as ipl

# python:3.15.2-alpine3.25 as Docker Hub served it on 2026-12-08 (Renovate
# #2302, an index with no manifests) and after the re-push (#2308).
BAD = "sha256:eb37f58646a901dc7727cf448cae36daaefaba79de33b5058dab79aa4c04aefb"
GOOD = "sha256:0adb5ca0d68229fc661b2fc72f3c2f78bdc6957addfb0e64df86b67de4c4d711"
SINGLE = "sha256:" + "a" * 64
AMD64 = "sha256:" + "b" * 64
BUILDER = "sha256:" + "c" * 64
EMPTY_INDEX = {"manifests": [], "mediaType": "application/vnd.oci.image.index.v1+json", "schemaVersion": 2}
GOOD_INDEX = {
    "schemaVersion": 2,
    "mediaType": "application/vnd.oci.image.index.v1+json",
    "manifests": [
        {"digest": "sha256:" + "1" * 64, "platform": {"architecture": "amd64", "os": "linux"}},
        {"digest": "sha256:" + "2" * 64, "platform": {"architecture": "arm64", "os": "linux", "variant": "v8"}},
        {"digest": "sha256:" + "3" * 64, "platform": {"architecture": "unknown", "os": "unknown"},
         "annotations": {"vnd.docker.reference.type": "attestation-manifest"}},
    ],
}
MANIFEST = {"schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json", "config": {}}

# Fake docker: `buildx imagetools inspect --raw <ref>` prints $FAKE_DIR/<hex>,
# `inspect <ref> --format ...` prints $FAKE_DIR/<hex>.config; a missing file is
# "not found". FAKE_TRANSIENT makes every call fail with a 503.
FAKE_DOCKER = textwrap.dedent(
    """\
    #!/bin/bash
    echo "$*" >> "$FAKE_LOG"
    if [ -n "${FAKE_TRANSIENT:-}" ]; then echo "ERROR: unexpected status: 503 Service Unavailable" >&2; exit 1; fi
    if [ "$4" = --raw ]; then ref=$5; f=${ref##*sha256:}; else ref=$4; f=${ref##*sha256:}.config; fi
    [ -f "$FAKE_DIR/$f" ] || { echo "ERROR: $ref: not found" >&2; exit 1; }
    cat "$FAKE_DIR/$f"
    """
)


def deployment(digest: str, name: str = "python") -> str:
    return f"""\
        apiVersion: apps/v1
        kind: Deployment
        metadata: {{name: app, namespace: app}}
        spec:
          template:
            spec:
              containers:
                - name: app
                  image: {name}:3.15.2-alpine3.25@{digest}
                  env:
                    - name: SIDECAR
                      value: docker.io/library/{name}:3.15.2-alpine3.25@{digest}
        """


@pytest.fixture
def repo(tmp_path, monkeypatch):
    fakes = tmp_path / "fake"
    fakes.mkdir()
    docker = fakes / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    for digest, doc in ((BAD, EMPTY_INDEX), (GOOD, GOOD_INDEX), (SINGLE, MANIFEST), (AMD64, MANIFEST),
                        (BUILDER, MANIFEST)):
        (fakes / digest[7:]).write_text(json.dumps(doc))
    (fakes / f"{SINGLE[7:]}.config").write_text(json.dumps({"architecture": "arm64", "os": "linux"}))
    (fakes / f"{AMD64[7:]}.config").write_text(json.dumps({"architecture": "amd64", "os": "linux"}))
    monkeypatch.setenv("DOCKER_BIN", str(docker))
    monkeypatch.setenv("FAKE_DIR", str(fakes))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "docker.log"))
    monkeypatch.delenv("FAKE_TRANSIENT", raising=False)
    monkeypatch.setattr(ipl, "BACKOFF", (0, 0, 0))
    root = tmp_path / "repo"
    write(root, "deploy/apps/app/deployment-app.yaml", deployment(GOOD))
    write(root, "site/Dockerfile", f"""\
        FROM --platform=$BUILDPLATFORM golang:1.27@{BUILDER} AS build
        FROM gcr.io/distroless/static:nonroot@{SINGLE}
        """)
    commit(root, "base")
    return root


def commit(root, msg: str) -> str:
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    if not (root / ".git").exists():
        subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", msg], check=True)
    return subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()


def calls(root) -> list[str]:
    log = root.parent / "docker.log"
    return log.read_text().splitlines() if log.exists() else []


def test_collect_dedupes_and_skips_build_platform_stages(repo):
    assert ipl.collect(repo) == {
        f"python@{GOOD}": {"deploy/apps/app/deployment-app.yaml"},
        f"gcr.io/distroless/static@{SINGLE}": {"site/Dockerfile"},
    }


def test_good_index_and_single_arm64_manifest_pass(repo, capsys):
    assert ipl.main(["--root", str(repo)]) == 0
    assert "Passed 2, failed 0" in capsys.readouterr().out


def test_empty_index_fails(repo, capsys):
    """The 2026-12-08 regression: Renovate #2302 pinned an index without manifests."""
    write(repo, "deploy/apps/app/deployment-app.yaml", deployment(BAD))
    assert ipl.main(["--root", str(repo)]) == 1
    out = capsys.readouterr().out
    assert f"FAIL python@{BAD}" in out
    assert "index without linux/arm64 (platforms: none)" in out


def test_single_amd64_manifest_and_unknown_digest_fail(repo, capsys):
    write(repo, "deploy/apps/a/deployment-a.yaml", deployment(AMD64, "amd"))
    write(repo, "deploy/apps/b/deployment-b.yaml", deployment("sha256:" + "d" * 64, "gone"))
    assert ipl.main(["--root", str(repo)]) == 1
    out = capsys.readouterr().out
    assert "single manifest for linux/amd64" in out
    assert "not found" in out


def test_base_checks_only_new_digests(repo, capsys):
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    assert ipl.main(["--root", str(repo), "--base", base]) == 0
    assert calls(repo) == []
    write(repo, "deploy/apps/app/deployment-app.yaml", deployment(BAD))
    commit(repo, "renovate")
    assert ipl.main(["--root", str(repo), "--base", base]) == 1
    assert len(calls(repo)) == 1
    assert "new against" in capsys.readouterr().out


def test_cache_skips_passed_digests_and_records_new_ones(repo, tmp_path):
    cache = tmp_path / "cache" / "passed.txt"
    assert ipl.main(["--root", str(repo), "--cache", str(cache)]) == 0
    assert cache.read_text().split() == [f"gcr.io/distroless/static@{SINGLE}", f"python@{GOOD}"]
    n = len(calls(repo))
    assert ipl.main(["--root", str(repo), "--cache", str(cache)]) == 0
    assert len(calls(repo)) == n


def test_failures_are_not_cached(repo, tmp_path):
    cache = tmp_path / "passed.txt"
    write(repo, "deploy/apps/app/deployment-app.yaml", deployment(BAD))
    assert ipl.main(["--root", str(repo), "--cache", str(cache)]) == 1
    assert f"python@{BAD}" not in cache.read_text()


def test_transient_errors_are_retried_and_only_warn(repo, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("FAKE_TRANSIENT", "1")
    cache = tmp_path / "passed.txt"
    assert ipl.main(["--root", str(repo), "--cache", str(cache)]) == 0
    out = capsys.readouterr().out
    assert "WARN python@" in out and "unresolved 2" in out
    assert len(calls(repo)) == 2 * (len(ipl.BACKOFF) + 1)
    assert not cache.exists()
