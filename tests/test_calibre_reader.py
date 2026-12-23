"""apps/books/reader: the comic reader files mounted over Calibre-Web Automated's.

The overrides are patched copies of the upstream files at BASE. While the
image is at another tag, the upstream files at that tag are fetched from
GitHub (the only network these tests use) and must still match BASE; a change
means the override is re-based on the new files (docs/books.md#comic-reader),
then BASE and UPSTREAM move to the new tag.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import urllib.error
import urllib.request

from conftest import REPO

BASE = "v4.0.8"
# Path under /app/calibre-web-automated/ in the image and in the upstream
# repository -> sha256 at BASE.
UPSTREAM = {
    "cps/templates/readcbr.html": "3eaa7feaa86af35231727dd3410577c7242f3de117af2f6cb6a239a8cd750b70",
    "cps/static/js/kthoom.js": "06f4e78a2ae12fe0dec813612c4504257ac328f3b6580c898b15061eb0c98cb4",
}
RAW = "https://raw.githubusercontent.com/crocodilestick/Calibre-Web-Automated/{tag}/{path}"
READER = REPO / "apps/books/reader"


def calibre_web() -> dict:
    out = subprocess.run(
        ["yq", "-o=json", "-I=0", 'select(.kind == "Deployment" and .metadata.name == "calibre-web")',
         str(REPO / "apps/books/calibre-web.yaml")],
        check=True, capture_output=True, text=True)
    return json.loads(out.stdout)["spec"]["template"]["spec"]


def image_tag() -> str:
    (c,) = [c for c in calibre_web()["containers"] if c["name"] == "calibre-web"]
    m = re.fullmatch(r"crocodilestick/calibre-web-automated:(v[0-9.]+)@sha256:[0-9a-f]{64}", c["image"])
    assert m, c["image"]
    return m.group(1)


def test_overrides_are_mounted_over_the_upstream_files():
    (c,) = [c for c in calibre_web()["containers"] if c["name"] == "calibre-web"]
    mounts = {m["mountPath"]: m.get("subPath") for m in c["volumeMounts"] if m["name"] == "reader"}
    assert mounts == {f"/app/calibre-web-automated/{p}": p.rsplit("/", 1)[1] for p in UPSTREAM}
    for p in UPSTREAM:
        assert (READER / p.rsplit("/", 1)[1]).is_file()
    # A re-base that copies upstream over the override drops the patch.
    assert "user-scalable=no" not in (READER / "readcbr.html").read_text()
    assert "function renderWindow()" in (READER / "kthoom.js").read_text()


def test_upstream_files_unchanged_since_base():
    tag = image_tag()
    if tag == BASE:
        return
    changed = []
    for path, want in UPSTREAM.items():
        try:
            with urllib.request.urlopen(RAW.format(tag=tag, path=path), timeout=30) as r:
                got = hashlib.sha256(r.read()).hexdigest()
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            got = "missing"
        if got != want:
            changed.append(path)
    assert not changed, (
        f"CWA {tag} changed {changed} since {BASE}: re-base apps/books/reader/ on them "
        "(docs/books.md#comic-reader), then update BASE and UPSTREAM")
