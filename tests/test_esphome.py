"""The solar bridge's firmware keeps its invariants.

Read only, no outbound client or UI, secrets from !secret, fixed addresses
with no route off the subnet, and no vendor component in git
(.kiro/specs/ha-solar-energy/design.md#invariants). The real `esphome
config` run is the `esphome` CI job; here scripts/esphome.sh runs against a
fake ESPHome, with no network and no sops.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from conftest import REPO

ESPHOME = REPO / "esphome"
SCRIPT = REPO / "scripts" / "esphome.sh"
STUB = ESPHOME / "ci" / "inverter-stub.yaml"
BOARDS = {"solar-bridge": "192.168.1.21"}
FORBIDDEN = {"mqtt", "http_request", "web_server", "captive_portal", "dashboard_import"}
WRITES = {"button", "switch", "number", "select"}


class Secret(str):
    pass


class Include(str):
    pass


class Loader(yaml.SafeLoader):
    """ESPHome's tags: !secret <key> and !include <file>."""


Loader.add_constructor("!secret", lambda loader, node: Secret(loader.construct_scalar(node)))
Loader.add_constructor("!include", lambda loader, node: Include(loader.construct_scalar(node)))


def load(path: Path) -> dict:
    return yaml.load(path.read_text(), Loader=Loader) or {}


def parts(board: str) -> list[dict]:
    """The board file and its packages, the stub standing in for the inverter's."""
    doc = load(ESPHOME / f"{board}.yaml")
    docs = [doc]
    for inc in (doc.get("packages") or {}).values():
        assert isinstance(inc, Include), board
        docs.append(load(STUB if inc == "inverter.yaml" else ESPHOME / inc))
    return docs


def components(docs: list[dict]) -> set[str]:
    return {k for d in docs for k in d}


@pytest.mark.parametrize("board", BOARDS)
def test_no_outbound_client_or_ui(board):
    docs = parts(board)
    assert not components(docs) & FORBIDDEN
    times = [t for d in docs for t in d.get("time") or []]
    assert all(t.get("platform") != "sntp" for t in times)
    (wifi,) = [d["wifi"] for d in docs if "wifi" in d]
    assert "ap" not in wifi
    (mdns,) = [d["mdns"] for d in docs if "mdns" in d]
    assert mdns == {"disabled": True}


def test_stub_has_no_forbidden_or_write_component():
    assert not set(load(STUB)) & (FORBIDDEN | WRITES | {"time", "external_components"})


def test_solar_bridge_only_reads():
    assert not components(parts("solar-bridge")) & WRITES


@pytest.mark.parametrize("board", BOARDS)
def test_api_and_ota_secrets(board):
    doc = load(ESPHOME / f"{board}.yaml")
    key = doc["api"]["encryption"]["key"]
    assert isinstance(key, Secret) and key == f"{board.replace('-', '_')}_api_key"
    assert doc["ota"] and all(isinstance(o["password"], Secret) for o in doc["ota"])


@pytest.mark.parametrize("board,address", BOARDS.items())
def test_fixed_address_without_route_or_dns(board, address):
    assert load(ESPHOME / f"{board}.yaml")["substitutions"]["address"] == address
    ip = load(ESPHOME / "common.yaml")["wifi"]["manual_ip"]
    assert ip == {"static_ip": "${address}", "gateway": "0.0.0.0", "subnet": "255.255.255.0"}
    assert isinstance(load(ESPHOME / "common.yaml")["wifi"]["ssid"], Secret)


def test_no_external_components_in_git():
    files = [p for p in ESPHOME.rglob("*.yaml") if "secrets" not in p.relative_to(ESPHOME).parts]
    assert len(files) >= 3
    for p in files:
        assert "external_components" not in load(p), p


def test_example_holds_only_placeholders():
    out = subprocess.run(["yq", "-o=json", ".stringData", str(ESPHOME / "secrets" / "esphome.sops.yaml.example")],
                         check=True, capture_output=True, text=True).stdout
    data = yaml.safe_load(out)
    assert set(data) == {"secrets.yaml", "inverter.yaml"}
    secrets = yaml.safe_load(data["secrets.yaml"])
    assert secrets and all(re.fullmatch(r"<.+>", str(v)) for v in secrets.values())
    assert re.fullmatch(r"<.+>", data["inverter.yaml"].strip())


FAKE_ESPHOME = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_ESPHOME_LOG"
[ "$1" = config ] && printf 'esphome:\\n  name: fake\\n'
exit 0
"""


@pytest.fixture
def env(tmp_path):
    """No sops, a fake ESPHome in the script's venv path, an empty TMPDIR."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool in ("yq", "python3", "uv"):
        found = shutil.which(tool)
        if found:
            (bindir / tool).symlink_to(found)
    path = f"{bindir}{os.pathsep}/usr/bin{os.pathsep}/bin"
    assert shutil.which("sops", path=path) is None
    cache = tmp_path / "cache"
    lock = hashlib.sha256((ESPHOME / "requirements.txt").read_bytes()).hexdigest()
    fake = cache / "homelab-esphome" / lock / "bin" / "esphome"
    fake.parent.mkdir(parents=True)
    fake.write_text(FAKE_ESPHOME)
    fake.chmod(0o755)
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    log = tmp_path / "esphome.log"
    return {"PATH": path, "HOME": str(tmp_path), "XDG_CACHE_HOME": str(cache), "TMPDIR": str(tmpdir),
            "FAKE_ESPHOME_LOG": str(log), "ESPHOME_STUB": "1"}, tmpdir, log


def run(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(SCRIPT), *args], env=env, capture_output=True, text=True)


def test_stub_config_needs_no_sops(env):
    e, tmpdir, log = env
    r = run(e, "config", "solar-bridge")
    assert r.returncode == 0, r.stderr
    assert "config ok: solar-bridge" in r.stdout
    assert re.fullmatch(r"config \S+/solar-bridge\.yaml\n", log.read_text())
    assert not list(tmpdir.iterdir())


def test_stub_refuses_upload(env):
    e, tmpdir, log = env
    assert run(e, "upload", "solar-bridge").returncode == 2
    assert not log.exists()


@pytest.mark.parametrize("board", ["heat-pump", "grid-reader"])
def test_unknown_board(env, board):
    e, _, _ = env
    assert run(e, "config", board).returncode == 2
