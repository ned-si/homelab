"""The boards' firmware keeps its invariants.

No outbound client or UI, secrets from !secret, fixed addresses with no
route off the subnet, no vendor component in git, the solar bridge read
only and the car key's role checked
(docs/home-automation.md#invariants). The real `esphome config` run is the
`esphome` CI job; here scripts/esphome.sh runs against a fake ESPHome, with
no network and no real sops.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import os
import re
import secrets
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from conftest import REPO

ESPHOME = REPO / "esphome"
SCRIPT = REPO / "scripts" / "esphome.sh"
STUB = ESPHOME / "ci" / "inverter-stub.yaml"
CAR_STUB = ESPHOME / "ci" / "car-stub.yaml"
STUBS = {"inverter.yaml": STUB, "car.yaml": CAR_STUB}
# The boards Home Assistant reaches (tests/test_home_energy.py).
BOARDS = {"solar-bridge": "192.168.1.21"}
# Every board with firmware in esphome/.
FIRMWARE_BOARDS = {"solar-bridge": "192.168.1.21", "car-key": "192.168.1.23"}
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
    """The board file and its packages, the stubs standing in for the sealed ones."""
    doc = load(ESPHOME / f"{board}.yaml")
    docs = [doc]
    for inc in (doc.get("packages") or {}).values():
        assert isinstance(inc, Include), board
        docs.append(load(STUBS.get(inc, ESPHOME / inc)))
    return docs


def components(docs: list[dict]) -> set[str]:
    return {k for d in docs for k in d}


@pytest.mark.parametrize("board", FIRMWARE_BOARDS)
def test_no_outbound_client_or_ui(board):
    docs = parts(board)
    assert not components(docs) & FORBIDDEN
    times = [t for d in docs for t in d.get("time") or []]
    assert all(t.get("platform") != "sntp" for t in times)
    (wifi,) = [d["wifi"] for d in docs if "wifi" in d]
    assert "ap" not in wifi
    (mdns,) = [d["mdns"] for d in docs if "mdns" in d]
    assert mdns == {"disabled": True}


@pytest.mark.parametrize("stub", STUBS.values(), ids=STUBS)
def test_stub_has_no_forbidden_or_write_component(stub):
    assert not set(load(stub)) & (FORBIDDEN | WRITES | {"time", "external_components"})


def test_solar_bridge_only_reads():
    assert not components(parts("solar-bridge")) & WRITES


@pytest.mark.parametrize("board", FIRMWARE_BOARDS)
def test_api_and_ota_secrets(board):
    doc = load(ESPHOME / f"{board}.yaml")
    key = doc["api"]["encryption"]["key"]
    assert isinstance(key, Secret) and key == f"{board.replace('-', '_')}_api_key"
    assert doc["ota"] and all(isinstance(o["password"], Secret) for o in doc["ota"])


@pytest.mark.parametrize("board,address", FIRMWARE_BOARDS.items())
def test_fixed_address_without_route_or_dns(board, address):
    assert load(ESPHOME / f"{board}.yaml")["substitutions"]["address"] == address
    ip = ipaddress.ip_address(address)
    assert ipaddress.ip_address("192.168.1.21") <= ip <= ipaddress.ip_address("192.168.1.49")
    common = load(ESPHOME / "common.yaml")["wifi"]
    assert common["manual_ip"] == {"static_ip": "${address}", "gateway": "0.0.0.0", "subnet": "255.255.255.0"}
    assert isinstance(common["ssid"], Secret)


def test_addresses_are_unique():
    assert len(set(FIRMWARE_BOARDS.values())) == len(FIRMWARE_BOARDS)
    assert BOARDS.items() <= FIRMWARE_BOARDS.items()


def test_no_external_components_in_git():
    files = [p for p in ESPHOME.rglob("*.yaml") if "secrets" not in p.relative_to(ESPHOME).parts]
    assert len(files) >= 5
    for p in files:
        assert "external_components" not in load(p), p


def test_example_holds_only_placeholders():
    out = subprocess.run(["yq", "-o=json", ".stringData", str(ESPHOME / "secrets" / "esphome.sops.yaml.example")],
                         check=True, capture_output=True, text=True).stdout
    data = yaml.safe_load(out)
    assert set(data) == {"secrets.yaml", "inverter.yaml", "car.yaml", "car-listener.yaml"}
    secrets_ = yaml.safe_load(data["secrets.yaml"])
    assert secrets_ and all(re.fullmatch(r"<.+>", str(v)) for v in secrets_.values())
    for package in ("inverter.yaml", "car.yaml", "car-listener.yaml"):
        assert re.fullmatch(r"<.+>", data[package].strip()), package


# The fake ESPHome logs its argv; `config` prints $FAKE_ESPHOME_CONFIG when
# set; `compile` writes a factory image where ESPHome's build puts it.
FAKE_ESPHOME = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_ESPHOME_LOG"
case $1 in
  config)
    if [ -n "${FAKE_ESPHOME_CONFIG:-}" ]; then cat "$FAKE_ESPHOME_CONFIG"; else printf 'esphome:\\n  name: fake\\n'; fi ;;
  compile)
    d=$(dirname "$2")/.esphome/build/$(basename "$2" .yaml)/.pioenvs/fake
    mkdir -p "$d" && printf 'image' > "$d/firmware.factory.bin" ;;
esac
exit 0
"""
# The fake sops serves stringData keys from $FAKE_SOPS_DIR and logs them.
FAKE_SOPS = """#!/bin/sh
[ "$1" = -d ] && [ "$2" = --extract ] || exit 1
key=${3#'["stringData"]["'}
key=${key%'"]'}
printf '%s\\n' "$key" >> "$FAKE_SOPS_LOG"
cat "$FAKE_SOPS_DIR/$key"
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


def car_secrets(**over: str) -> dict:
    values = {
        "wifi_ssid": "stub-" + secrets.token_hex(4),
        "wifi_password": secrets.token_hex(16),
        "car_key_api_key": base64.b64encode(secrets.token_bytes(32)).decode(),
        "car_key_ota_password": secrets.token_hex(16),
        "car_vin": "".join(secrets.choice("ABCDEFGHJKLMNPRSTUVWXYZ0123456789") for _ in range(17)),
        "car_ble_address": ":".join(f"{b:02X}" for b in secrets.token_bytes(6)),
    }
    values.update(over)
    return values


def car_package(external_ref: str | None = None, library_ref: str | None = None) -> dict:
    return {
        "external_components": [{"source": {"type": "git", "url": "https://example.org/component.git",
                                             "ref": external_ref or secrets.token_hex(20)}}],
        "esp32": {"framework": {"components": [{"name": "library", "source": "https://example.org/library.git",
                                                "ref": library_ref or secrets.token_hex(20)}]}},
    }


@pytest.fixture
def sealed(env, tmp_path):
    """The real-secrets path: a fake sops serving generated build secrets."""
    e, tmpdir, log = env
    e = dict(e)
    del e["ESPHOME_STUB"]
    bindir = Path(e["PATH"].split(os.pathsep)[0])
    (bindir / "sops").write_text(FAKE_SOPS)
    (bindir / "sops").chmod(0o755)
    store = tmp_path / "sealed"
    store.mkdir()
    out = tmp_path / "config.out"
    out.write_text("esphome:\n  name: car-key\nvehicle:\n  role: CHARGING_MANAGER\n")
    e.update({"SOPS_AGE_KEY": "unused", "FAKE_SOPS_DIR": str(store), "FAKE_SOPS_LOG": str(tmp_path / "sops.log"),
              "FAKE_ESPHOME_CONFIG": str(out)})

    def write(secrets_: dict | None = None, car: dict | None = None, listener: dict | None = None,
              config_out: str | None = None) -> None:
        (store / "secrets.yaml").write_text(yaml.safe_dump(secrets_ or car_secrets()))
        (store / "car.yaml").write_text(yaml.safe_dump(car or car_package()))
        (store / "car-listener.yaml").write_text(yaml.safe_dump(listener or car_package()))
        if config_out is not None:
            out.write_text(config_out)

    write()
    return e, write, tmp_path / "sops.log", log


def run(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(SCRIPT), *args], env=env, capture_output=True, text=True)


@pytest.mark.parametrize("board", FIRMWARE_BOARDS)
def test_stub_config_needs_no_sops(env, board):
    e, tmpdir, log = env
    r = run(e, "config", board)
    assert r.returncode == 0, r.stderr
    assert f"config ok: {board}" in r.stdout
    assert re.fullmatch(rf"config \S+/{board}\.yaml\n", log.read_text())
    assert not list(tmpdir.iterdir())


def test_stub_refuses_upload(env):
    e, tmpdir, log = env
    assert run(e, "upload", "solar-bridge").returncode == 2
    assert not log.exists()


@pytest.mark.parametrize("board", ["heat-pump", "grid-reader"])
def test_unknown_board(env, board):
    e, _, _ = env
    assert run(e, "config", board).returncode == 2


@pytest.mark.parametrize("args", [
    ["config", "solar-bridge", "--listen"],
    ["compile", "car-key", "--out", "/tmp/x.bin"],
    ["factory", "car-key"],
])
def test_flag_misuse(env, args):
    e, _, log = env
    assert run(e, *args).returncode == 2
    assert not log.exists()


def test_factory_writes_a_private_image(env, tmp_path):
    e, tmpdir, log = env
    out = tmp_path / "car-key.factory.bin"
    r = run(e, "factory", "car-key", "--out", str(out))
    assert r.returncode == 0, r.stderr
    assert out.read_bytes() == b"image"
    assert out.stat().st_mode & 0o777 == 0o600
    assert f"sha256: {hashlib.sha256(b'image').hexdigest()}" in r.stdout
    assert not list(tmpdir.iterdir())


def test_factory_resolves_a_relative_path_from_the_caller(env, tmp_path):
    e, tmpdir, log = env
    r = subprocess.run([str(SCRIPT), "factory", "car-key", "--out", "car-key.factory.bin"],
                       env=e, cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "car-key.factory.bin").read_bytes() == b"image"


def test_factory_refuses_a_path_in_the_repository(env):
    e, _, log = env
    out = REPO / "esphome" / "car-key.factory.bin"
    r = run(e, "factory", "car-key", "--out", str(out))
    assert r.returncode == 2 and "outside the repository" in r.stderr
    assert not out.exists() and not log.exists()


def test_factory_refuses_an_existing_file(env, tmp_path):
    e, _, log = env
    out = tmp_path / "car-key.factory.bin"
    out.write_text("keep")
    assert run(e, "factory", "car-key", "--out", str(out)).returncode == 2
    assert out.read_text() == "keep" and not log.exists()


@pytest.mark.parametrize("config_out,ok", [
    ("vehicle:\n  role: CHARGING_MANAGER\n", True),
    ("vehicle:\n  role: DRIVER\n", False),
    ("vehicle:\n  vin: '**'\n", False),
    ("vehicle:\n  role: CHARGING_MANAGER\nother:\n  role: DRIVER\n", False),
])
def test_role_guard(sealed, config_out, ok):
    e, write, _, _ = sealed
    write(config_out="esphome:\n  name: car-key\n" + config_out)
    r = run(e, "config", "car-key")
    assert (r.returncode == 0) is ok, r.stderr
    if not ok:
        assert r.returncode == 1 and "guard role" in r.stderr


def test_listener_holds_no_key(sealed):
    e, write, _, log = sealed
    write(config_out="esphome:\n  name: car-key\nvehicle:\n  role: CHARGING_MANAGER\n")
    r = run(e, "compile", "car-key", "--listen")
    assert r.returncode == 1 and "guard role: the listener package defines a key" in r.stderr
    assert "compile" not in log.read_text()


@pytest.mark.parametrize("vin", ["ABCDEFGHIJKLMNOPQ", "ABCDEFGH123456", "abcdefgh12345678x"])
def test_vin_rule(sealed, vin):
    e, write, _, _ = sealed
    write(secrets_=car_secrets(car_vin=vin))
    r = run(e, "compile", "car-key")
    assert r.returncode == 1
    assert "secret car_vin: 17 characters A-H J-N P R-Z 0-9" in r.stderr
    assert vin not in r.stderr + r.stdout


def test_vin_placeholder_only_for_config(sealed):
    e, write, _, _ = sealed
    write(secrets_=car_secrets(car_vin="<the car's VIN>"))
    assert run(e, "config", "car-key").returncode == 0
    r = run(e, "compile", "car-key")
    assert r.returncode == 1 and "secret car_vin: still a placeholder" in r.stderr


def test_ble_address_placeholder_only_with_listen(sealed):
    e, write, sops_log, log = sealed
    write(secrets_=car_secrets(car_ble_address="<from the listener>"))
    r = run(e, "compile", "car-key")
    assert r.returncode == 1 and "secret car_ble_address: still a placeholder" in r.stderr
    write(secrets_=car_secrets(car_ble_address="<from the listener>"), config_out="esphome:\n  name: car-key\n")
    r = run(e, "compile", "car-key", "--listen")
    assert r.returncode == 0, r.stderr
    assert sops_log.read_text().splitlines()[-2:] == ["secrets.yaml", "car-listener.yaml"]
    assert "compile" in log.read_text()


@pytest.mark.parametrize("package", [
    car_package(external_ref="v2026.1.0"),
    car_package(library_ref="abc123"),
    {"external_components": car_package()["external_components"]},
])
def test_car_package_refs(sealed, package):
    e, write, _, _ = sealed
    write(car=package)
    r = run(e, "config", "car-key")
    assert r.returncode == 1 and "needs a 40-hex ref" in r.stderr
