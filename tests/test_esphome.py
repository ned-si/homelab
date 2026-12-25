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
# Every board with firmware in esphome/, all reached by Home Assistant
# (tests/test_home_energy.py).
BOARDS = {"solar-bridge": "192.168.1.21", "car-key": "192.168.1.23"}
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


@pytest.mark.parametrize("stub", STUBS.values(), ids=STUBS)
def test_stub_has_no_forbidden_or_write_component(stub):
    assert not set(load(stub)) & (FORBIDDEN | WRITES | {"time", "external_components"})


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
    ip = ipaddress.ip_address(address)
    assert ipaddress.ip_address("192.168.1.21") <= ip <= ipaddress.ip_address("192.168.1.49")
    common = load(ESPHOME / "common.yaml")["wifi"]
    assert common["manual_ip"] == {"static_ip": "${address}", "gateway": "0.0.0.0", "subnet": "255.255.255.0"}
    assert isinstance(common["ssid"], Secret)


def test_addresses_are_unique():
    assert len(set(BOARDS.values())) == len(BOARDS)


def test_no_external_components_in_git():
    files = [p for p in ESPHOME.rglob("*.yaml") if "secrets" not in p.relative_to(ESPHOME).parts]
    assert len(files) >= 5
    for p in files:
        assert "external_components" not in load(p), p


def test_example_holds_only_placeholders():
    out = subprocess.run(["yq", "-o=json", ".stringData", str(ESPHOME / "secrets" / "esphome.sops.yaml.example")],
                         check=True, capture_output=True, text=True).stdout
    data = yaml.safe_load(out)
    assert set(data) == {"secrets.yaml", "inverter.yaml", "inverter.patch", "car.yaml", "car-listener.yaml"}
    secrets_ = yaml.safe_load(data["secrets.yaml"])
    assert secrets_ and all(re.fullmatch(r"<.+>", str(v)) for v in secrets_.values())
    for package in ("inverter.yaml", "inverter.patch", "car.yaml", "car-listener.yaml"):
        assert re.fullmatch(r"<.+>", data[package].strip()), package


# The fake ESPHome logs its argv; `config` prints $FAKE_ESPHOME_CONFIG when
# set; `compile` writes a factory image where ESPHome's build puts it
# ($FAKE_FIRMWARE as both images when set) and copies the inverter package
# it was given to $FAKE_ESPHOME_PACKAGE, the local component's files to
# $FAKE_ESPHOME_PACKAGE.files.
FAKE_ESPHOME = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_ESPHOME_LOG"
case $1 in
  config)
    if [ -n "${FAKE_ESPHOME_CONFIG:-}" ]; then cat "$FAKE_ESPHOME_CONFIG"; else printf 'esphome:\\n  name: fake\\n'; fi ;;
  compile)
    d=$(dirname "$2")/.esphome/build/$(basename "$2" .yaml)/.pioenvs/fake
    mkdir -p "$d"
    if [ -n "${FAKE_FIRMWARE:-}" ]; then
      cp "$FAKE_FIRMWARE" "$d/firmware.bin" && cp "$FAKE_FIRMWARE" "$d/firmware.factory.bin"
    else
      printf 'image' > "$d/firmware.factory.bin"
    fi
    if [ -n "${FAKE_ESPHOME_PACKAGE:-}" ]; then
      cp "$(dirname "$2")/inverter.yaml" "$FAKE_ESPHOME_PACKAGE"
      c=$(dirname "$2")/component/esphome/components
      if [ -d "$c" ]; then (cd "$c" && find . -type f | sort > "$FAKE_ESPHOME_PACKAGE.files" && cat demo/recovery.h > "$FAKE_ESPHOME_PACKAGE.recovery.h" 2>/dev/null); fi
    fi ;;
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


def solar_secrets(**over: str) -> dict:
    values = {
        "wifi_ssid": "stub-" + secrets.token_hex(4),
        "wifi_password": secrets.token_hex(16),
        "solar_bridge_api_key": base64.b64encode(secrets.token_bytes(32)).decode(),
        "solar_bridge_ota_password": secrets.token_hex(16),
        "inverter_bluetooth_address": ":".join(f"{b:02X}" for b in secrets.token_bytes(6)),
        "inverter_password": "pw" + secrets.token_hex(4),  # never a YAML number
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
    out.write_text("esphome:\n  name: car-key\nvehicle:\n  role: DRIVER\n")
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


@pytest.mark.parametrize("board", BOARDS)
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
    ("vehicle:\n  role: DRIVER\n", True),
    ("vehicle:\n  role: CHARGING_MANAGER\n", False),
    ("vehicle:\n  vin: '**'\n", False),
    ("vehicle:\n  role: DRIVER\nother:\n  role: CHARGING_MANAGER\n", False),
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
    write(config_out="esphome:\n  name: car-key\nvehicle:\n  role: DRIVER\n")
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


LATCH = "latched, no retry until reboot"
REBOOT = "recovery: rebooting the board"
FULL = ('#include "recovery.h"', f'log("{LATCH}");', f'log("{REBOOT}");')


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def solar(sealed, tmp_path):
    """The solar bridge's sealed path: a local stand-in for the inverter
    component's repository, a patch adding the latch and the recovery
    reboot, and both sealed (#2867: the latch must be in every build;
    #3037: so must the recovery)."""
    e, _, sops_log, log = sealed
    e = dict(e)
    store = Path(e["FAKE_SOPS_DIR"])
    repo = tmp_path / "vendor-repo"
    comp = repo / "esphome" / "components" / "demo"
    comp.mkdir(parents=True)
    (comp / "__init__.py").write_text("")
    (comp / "demo.cpp").write_text("int logon() {\n  return 0;\n}\n")
    git(repo, "init", "--quiet")
    git(repo, "add", ".")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "base")
    sha = git(repo, "rev-parse", "HEAD").strip()

    def patch(*lines: str) -> str:
        cpp = comp / "demo.cpp"
        base = cpp.read_text()
        cpp.write_text(base.replace("  return 0;\n", "".join(f"  {ln}\n" for ln in lines) + "  return 0;\n"))
        diff = git(repo, "diff")
        cpp.write_text(base)
        return diff

    package_out = tmp_path / "package.yaml"
    firmware = tmp_path / "firmware.bin"
    e.update({"FAKE_ESPHOME_PACKAGE": str(package_out), "FAKE_FIRMWARE": str(firmware)})

    def write(patch_text: str | None = None, ref: str | None = None, firmware_text: str | None = None) -> None:
        (store / "secrets.yaml").write_text(yaml.safe_dump(solar_secrets()))
        (store / "inverter.yaml").write_text(yaml.safe_dump({
            "external_components": [{"source": {"type": "git", "url": str(repo), "ref": ref or sha},
                                     "components": ["demo"], "refresh": "0s"}]}))
        (store / "inverter.patch").write_text(patch(*FULL) if patch_text is None else patch_text)
        text = f"{LATCH}\x00{REBOOT}" if firmware_text is None else firmware_text
        firmware.write_bytes(b"\x00elf " + text.encode() + b"\x00")

    write()
    return e, write, patch, store, package_out, log


def calls(log: Path) -> list[str]:
    """The ESPHome commands run, none when ESPHome never started."""
    return [ln.split()[0] for ln in log.read_text().splitlines()] if log.exists() else []


def no_url(r: subprocess.CompletedProcess) -> None:
    assert "vendor-repo" not in r.stdout + r.stderr


def test_solar_bridge_builds_the_patched_component(solar):
    """#2867: the component ESPHome builds is the local, patched copy."""
    e, _, _, _, package_out, log = solar
    r = run(e, "compile", "solar-bridge")
    assert r.returncode == 0, r.stderr
    assert "guard latch: ok" in r.stdout and "guard recovery: ok" in r.stdout
    assert re.search(r"^firmware firmware\.bin sha256 [0-9a-f]{64}$", r.stdout, re.M)
    (entry,) = yaml.safe_load(package_out.read_text())["external_components"]
    assert entry["source"]["type"] == "local" and "refresh" not in entry
    assert entry["components"] == ["demo"]
    assert "compile" in calls(log)
    no_url(r)


def test_solar_bridge_needs_the_patch(solar):
    e, _, _, store, _, log = solar
    (store / "inverter.patch").unlink()
    r = run(e, "compile", "solar-bridge")
    assert r.returncode == 1 and "cannot decrypt" in r.stderr
    assert "compile" not in calls(log)


def test_solar_bridge_patch_must_apply(solar):
    e, write, _, _, _, log = solar
    write(patch_text="diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n")
    r = run(e, "compile", "solar-bridge")
    assert r.returncode == 1 and "does not apply" in r.stderr
    assert "compile" not in calls(log)
    no_url(r)


def test_solar_bridge_source_without_latch(solar):
    """#2867: a patch that drops the latch never reaches ESPHome."""
    e, write, patch, _, _, log = solar
    write(patch_text=patch('log("retrying");'))
    r = run(e, "compile", "solar-bridge")
    assert r.returncode == 1 and "guard latch" in r.stderr
    assert "compile" not in calls(log)


@pytest.mark.parametrize("firmware_text,guard", [
    (f"{LATCH} {REBOOT}", None),
    ("no latch here", "latch"),
    (LATCH, "recovery"),
])
def test_solar_bridge_upload_checks_the_firmware(solar, firmware_text, guard):
    """#2867, #3037: an image without the latch or the recovery is never uploaded."""
    e, write, _, _, _, log = solar
    write(firmware_text=firmware_text)
    r = run(e, "upload", "solar-bridge")
    called = calls(log)
    assert "compile" in called
    if guard is None:
        assert r.returncode == 0, r.stderr
        assert "guard latch: ok" in r.stdout and "guard recovery: ok" in r.stdout and "upload" in called
    else:
        assert r.returncode == 1 and f"guard {guard}: firmware" in r.stderr
        assert "upload" not in called


def test_solar_bridge_ref_must_exist(solar):
    e, write, _, _, _, log = solar
    write(ref=secrets.token_hex(20))
    r = run(e, "compile", "solar-bridge")
    assert r.returncode == 1 and "cannot check out" in r.stderr
    assert "compile" not in calls(log)
    no_url(r)


@pytest.mark.parametrize("lines", [FULL[1:], FULL[:2]], ids=["no-include", "no-reboot"])
def test_solar_bridge_source_without_recovery(solar, lines):
    """#3037: a patch without the recovery never reaches ESPHome."""
    e, write, patch, _, _, log = solar
    write(patch_text=patch(*lines))
    r = run(e, "compile", "solar-bridge")
    assert r.returncode == 1 and "guard recovery" in r.stderr
    assert "compile" not in calls(log)


def test_solar_bridge_gets_the_recovery_rules_from_git(solar):
    """#3037: the component builds esphome/lib/recovery.h as it is in git."""
    e, _, _, _, package_out, _ = solar
    r = run(e, "compile", "solar-bridge")
    assert r.returncode == 0, r.stderr
    files = Path(f"{package_out}.files").read_text().split()
    assert "./demo/recovery.h" in files
    assert Path(f"{package_out}.recovery.h").read_text() == (ESPHOME / "lib" / "recovery.h").read_text()


def test_solar_bridge_has_a_clock():
    """#3037: Home Assistant's time, so the night mode starts and the recovery knows the day."""
    (clock,) = load(ESPHOME / "solar-bridge.yaml")["time"]
    assert clock == {"platform": "homeassistant", "timezone": "Europe/Zurich"}
