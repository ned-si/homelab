"""Dashboard cards are installed by checksum and listed as Lovelace resources
(docs/home-automation.md#dashboards).
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess

import pytest
import yaml

from conftest import REPO

SRC = REPO / "apps" / "home" / "config" / "install-cards.py"
PINS = REPO / "apps" / "home" / "config" / "cards.yaml"
spec = importlib.util.spec_from_file_location("install_cards", SRC)
ic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ic)

BODY = b"customElements.define('fake-card', class extends HTMLElement {});\n"


@pytest.fixture
def release(tmp_path, monkeypatch):
    """A fake release served from file:// URLs; returns (pins file, config dir, publish)."""
    root = tmp_path / "releases"
    monkeypatch.setattr(ic, "URL", f"file://{root}/{{repo}}/{{version}}/{{asset}}")
    monkeypatch.setattr(ic.time, "sleep", lambda _: None)

    def publish(version: str, body: bytes = BODY, sha256: str | None = None):
        asset = root / "o/fake" / version / "fake.js"
        asset.parent.mkdir(parents=True, exist_ok=True)
        asset.write_bytes(body)
        pins.write_text(yaml.safe_dump([{"name": "fake", "repo": "o/fake", "version": version, "asset": "fake.js",
                                         "sha256": sha256 or hashlib.sha256(body).hexdigest()}]))
        return asset

    pins = tmp_path / "cards.yaml"
    config = tmp_path / "config"
    return pins, config, publish


def items(config):
    return json.loads((config / ".storage" / "lovelace_resources").read_text())["data"]["items"]


def test_installs_and_writes_the_store(release, capsys):
    pins, config, publish = release
    publish("v1.0.0")
    assert ic.main(str(pins), str(config)) == 0
    assert (config / "www/cards/fake.js").read_bytes() == BODY
    assert (config / "www/cards/fake.version").read_text().strip() == "v1.0.0"
    assert "ok: fake v1.0.0" in capsys.readouterr().out
    store = json.loads((config / ".storage/lovelace_resources").read_text())
    assert store == {"version": 1, "minor_version": 1, "key": "lovelace_resources", "data": {"items": [
        {"id": ic.resource_id("fake"), "url": "/local/cards/fake.js?v=v1.0.0", "type": "module"}]}}
    assert (config / ".storage/lovelace_resources").stat().st_mode & 0o777 == 0o600


def test_second_run_downloads_nothing(release):
    pins, config, publish = release
    asset = publish("v1.0.0")
    assert ic.main(str(pins), str(config)) == 0
    asset.unlink()
    assert ic.main(str(pins), str(config)) == 0
    assert (config / "www/cards/fake.js").read_bytes() == BODY
    assert [i["url"] for i in items(config)] == ["/local/cards/fake.js?v=v1.0.0"]


@pytest.mark.parametrize("failure", ["checksum", "download"])
def test_failure_keeps_the_previous_copy(release, capsys, failure):
    pins, config, publish = release
    publish("v1.0.0")
    assert ic.main(str(pins), str(config)) == 0
    asset = publish("v1.1.0", body=b"tampered", sha256="0" * 64 if failure == "checksum" else None)
    if failure == "download":
        asset.unlink()
    capsys.readouterr()
    assert ic.main(str(pins), str(config)) == 0
    assert "warn: fake v1.1.0 not installed" in capsys.readouterr().out
    assert (config / "www/cards/fake.js").read_bytes() == BODY
    assert [i["url"] for i in items(config)] == ["/local/cards/fake.js?v=v1.0.0"]
    assert not [p for p in (config / "www/cards").iterdir() if p.name.startswith(".tmp-")]


def test_store_lists_only_verified_cards(release):
    pins, config, publish = release
    publish("v1.0.0", sha256="0" * 64)
    assert ic.main(str(pins), str(config)) == 0
    assert items(config) == []
    assert not (config / "www/cards/fake.js").exists()


def test_unreadable_pin_file_fails(tmp_path):
    assert ic.main(str(tmp_path / "missing.yaml"), str(tmp_path / "config")) != 0


def test_pins_are_complete():
    cards = yaml.safe_load(PINS.read_text())
    assert cards
    for card in cards:
        assert set(card) == {"name", "repo", "version", "asset", "sha256"}
        assert re.fullmatch(r"[0-9a-f]{64}", card["sha256"]), card["name"]
        assert card["version"].startswith("v"), card["name"]
        assert re.fullmatch(r"[a-z0-9-]+", card["name"])
    # The Renovate annotation stands on the line before each item.
    lines = PINS.read_text().splitlines()
    for i, line in enumerate(lines):
        if line.startswith("- name:"):
            assert lines[i - 1].startswith("# renovate-asset: depName="), line


def test_store_has_no_marketplace_path(tmp_path):
    cards = yaml.safe_load(PINS.read_text())
    cards_dir = tmp_path / "www/cards"
    cards_dir.mkdir(parents=True)
    for card in cards:
        (cards_dir / f"{card['name']}.js").write_text("x")
        (cards_dir / f"{card['name']}.version").write_text(card["version"])
    data = ic.store(cards, str(cards_dir))
    assert len(data["data"]["items"]) == len(cards)
    for item in data["data"]["items"]:
        assert item["url"].startswith("/local/cards/") and "/hacsfiles/" not in item["url"]


def test_init_container_runs_it_from_the_config_map():
    deploy = REPO / "deploy" / "apps" / "home"
    dep = json.loads(subprocess.run(["yq", "-o=json", ".", str(deploy / "deployment-home-assistant.yaml")],
                                    check=True, capture_output=True, text=True).stdout)
    init = {c["name"]: c for c in dep["spec"]["template"]["spec"]["initContainers"]}
    cc = init["custom-components"]
    assert "python3 /git/install-cards.py /git/cards.yaml /config ||" in cc["args"][0]
    assert {"name": "git-config", "mountPath": "/git", "readOnly": True} in cc["volumeMounts"]
    cm_name = next(v["configMap"]["name"] for v in dep["spec"]["template"]["spec"]["volumes"]
                   if v["name"] == "git-config")
    cm = json.loads(subprocess.run(["yq", "-o=json", ".", str(deploy / f"configmap-{cm_name}.yaml")],
                                   check=True, capture_output=True, text=True).stdout)
    assert cm["data"]["install-cards.py"] == SRC.read_text()
    assert cm["data"]["cards.yaml"] == PINS.read_text()
