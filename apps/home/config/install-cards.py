"""Install the pinned dashboard cards and list them as Lovelace resources.

The `custom-components` init container runs it before Home Assistant starts.
A card is downloaded only when its installed version differs from the pin in
cards.yaml, and its SHA-256 is checked before the previous copy is replaced.
Then .storage/lovelace_resources is rewritten with one module per verified
card, so a resource added in the UI is lost at the next start
(docs/home-automation.md#dashboards).

A failed download or a checksum mismatch keeps the previous copy and prints
`warn:`; exit 0, so Home Assistant still starts. Non-zero only on a pin file
it cannot read, which the init container logs without stopping.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
import urllib.request

import yaml

URL = "https://github.com/{repo}/releases/download/{version}/{asset}"
TRIES = 3
TIMEOUT = 120
STORE_KEY = "lovelace_resources"


def resource_id(name: str) -> str:
    """Stable per card, so the resource keeps its ID across restarts."""
    return hashlib.sha1(name.encode()).hexdigest()[:32]


def read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def write_atomic(path: str, data: bytes, mode: int = 0o644) -> None:
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def download(url: str) -> bytes:
    for attempt in range(1, TRIES + 1):
        try:
            with urllib.request.urlopen(url, timeout=TIMEOUT) as resp:
                return resp.read()
        except OSError:
            if attempt == TRIES:
                raise
            time.sleep(2 * attempt)
    raise AssertionError("unreachable")


def install(card: dict, cards_dir: str) -> None:
    """Download and verify one card unless its pinned version is installed; raise on failure."""
    name, version = card["name"], card["version"]
    if read(os.path.join(cards_dir, f"{name}.version")) == version:
        return
    data = download(URL.format(**card))
    digest = hashlib.sha256(data).hexdigest()
    if digest != card["sha256"]:
        raise ValueError(f"sha256 {digest} does not match the pin")
    write_atomic(os.path.join(cards_dir, f"{name}.js"), data)
    write_atomic(os.path.join(cards_dir, f"{name}.version"), f"{version}\n".encode())


def store(cards: list[dict], cards_dir: str) -> dict:
    """The resource store as Home Assistant writes it, one module per installed card."""
    items = []
    for card in cards:
        name = card["name"]
        version = read(os.path.join(cards_dir, f"{name}.version"))
        if version and os.path.isfile(os.path.join(cards_dir, f"{name}.js")):
            items.append({"id": resource_id(name), "url": f"/local/cards/{name}.js?v={version}", "type": "module"})
    return {"version": 1, "minor_version": 1, "key": STORE_KEY, "data": {"items": items}}


def main(pins: str, config_dir: str) -> int:
    try:
        with open(pins, encoding="utf-8") as f:
            cards = yaml.safe_load(f) or []
    except (OSError, yaml.YAMLError) as err:
        print(f"error: cannot read {pins}: {err}", file=sys.stderr)
        return 1
    cards_dir = os.path.join(config_dir, "www", "cards")
    os.makedirs(cards_dir, exist_ok=True)
    for card in cards:
        try:
            install(card, cards_dir)
            print(f"ok: {card['name']} {card['version']}")
        except (OSError, ValueError) as err:
            print(f"warn: {card['name']} {card['version']} not installed ({err})")
    storage = os.path.join(config_dir, ".storage")
    os.makedirs(storage, exist_ok=True)
    data = store(cards, cards_dir)
    write_atomic(os.path.join(storage, STORE_KEY), json.dumps(data, indent=2).encode(), 0o600)
    print(f"ok: {len(data['data']['items'])} Lovelace resources")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
