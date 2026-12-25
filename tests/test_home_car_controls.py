"""The Overview and Assist leave out the car's controls (#2720, docs/home-automation.md#dashboards).

Fixture names are neutral on purpose: no control name in git may point at
the car's make.
"""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys

import pytest

from conftest import REPO

SRC = REPO / "apps" / "home" / "config" / "hide-car-controls.py"
spec = importlib.util.spec_from_file_location("hide_car_controls", SRC)
hcc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hcc)

HIDDEN = ["lock.voiture_doors", "cover.voiture_trunk", "button.voiture_sound_horn", "switch.voiture_alarm"]
SHOWN = ["button.voiture_wake_up", "switch.voiture_charger", "switch.voiture_heated_steering",
         "sensor.voiture_battery", "number.voiture_charging_amps", "climate.voiture_climate",
         "lock.porte_entree", "switch.solaire_test"]


def registry(*entities: dict) -> dict:
    return {"version": 1, "minor_version": 18, "key": "core.entity_registry",
            "data": {"entities": list(entities), "deleted_entities": []}}


def entity(entity_id: str, hidden_by: str | None = None, options: dict | None = None) -> dict:
    return {"entity_id": entity_id, "hidden_by": hidden_by, "platform": "esphome", "options": options or {}}


def run(path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SRC), str(path)], capture_output=True, text=True)


def test_hides_the_controls_and_nothing_else(tmp_path):
    path = tmp_path / "core.entity_registry"
    path.write_text(json.dumps(registry(*map(entity, HIDDEN + SHOWN))))
    path.chmod(0o600)
    out = run(path)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == f"ok: {len(HIDDEN)} newly hidden, {len(HIDDEN)} removed from Assist"
    after = {e["entity_id"]: e for e in json.loads(path.read_text())["data"]["entities"]}
    assert {k: e["hidden_by"] for k, e in after.items()} == {**dict.fromkeys(HIDDEN, "user"), **dict.fromkeys(SHOWN)}
    assert {k: e["options"] for k, e in after.items()} == {
        **dict.fromkeys(HIDDEN, {"conversation": {"should_expose": False}}), **dict.fromkeys(SHOWN, {})}
    assert path.stat().st_mode & 0o777 == 0o600
    assert not (tmp_path / "core.entity_registry.tmp").exists()


def test_second_run_writes_nothing(tmp_path):
    path = tmp_path / "core.entity_registry"
    path.write_text(json.dumps(registry(*map(entity, HIDDEN + SHOWN))))
    assert run(path).returncode == 0
    before = path.read_bytes()
    out = run(path)
    assert out.returncode == 0 and out.stdout.strip() == "ok: 0 newly hidden, 0 removed from Assist"
    assert path.read_bytes() == before


def test_keeps_another_reason_to_hide():
    reg = registry(entity("cover.voiture_trunk", hidden_by="integration"))
    assert hcc.hide(reg) == ([], ["cover.voiture_trunk"])
    assert reg["data"]["entities"][0]["hidden_by"] == "integration"
    assert reg["data"]["entities"][0]["options"]["conversation"] == {"should_expose": False}


def test_removing_from_assist_keeps_other_options():
    reg = registry(entity("cover.voiture_trunk", options={
        "conversation": {"should_expose": True, "aliases": []}, "cloud.alexa": {"should_expose": True}}))
    assert hcc.hide(reg) == (["cover.voiture_trunk"], ["cover.voiture_trunk"])
    assert reg["data"]["entities"][0]["options"] == {
        "conversation": {"should_expose": False, "aliases": []}, "cloud.alexa": {"should_expose": True}}


def test_watch_helpers_are_hidden_and_off_assist():
    reg = registry(*map(entity, ["script.watch_x", "timer.watch_x", "script.other", "timer.other"]))
    assert hcc.hide(reg) == (["script.watch_x", "timer.watch_x"], ["script.watch_x", "timer.watch_x"])
    other = [e for e in reg["data"]["entities"] if e["entity_id"].endswith(".other")]
    assert [(e["hidden_by"], e["options"]) for e in other] == [(None, {}), (None, {})]


def test_no_registry_yet(tmp_path):
    out = run(tmp_path / "core.entity_registry")
    assert out.returncode == 0 and "nothing to hide" in out.stdout
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("text", ["{not json", json.dumps({"data": {}})])
def test_unreadable_registry_fails_and_is_left_as_it_is(tmp_path, text):
    path = tmp_path / "core.entity_registry"
    path.write_text(text)
    assert run(path).returncode != 0
    assert path.read_text() == text


def test_the_evcc_bridge_controls_stay_visible():
    used = set(re.findall(r"\b[a-z_]+\.voiture_[a-z0-9_]+", (REPO / "apps" / "home" / "config" /
                                                             "evcc-automations.yaml").read_text()))
    assert {"switch.voiture_charger", "button.voiture_wake_up"} <= used
    assert not [e for e in used if hcc.to_hide(e)]


def test_init_container_runs_it_before_home_assistant():
    """The rendered Deployment calls the script from the ConfigMap that carries it."""
    deploy = REPO / "deploy" / "apps" / "home"
    dep = json.loads(subprocess.run(["yq", "-o=json", ".", str(deploy / "deployment-home-assistant.yaml")],
                                    check=True, capture_output=True, text=True).stdout)
    init = {c["name"]: c for c in dep["spec"]["template"]["spec"]["initContainers"]}
    assert "python3 /git/hide-car-controls.py /config/.storage/core.entity_registry ||" in init["config"]["args"][0]
    cm_name = next(v["configMap"]["name"] for v in dep["spec"]["template"]["spec"]["volumes"]
                   if v["name"] == "git-config")
    cm = json.loads(subprocess.run(["yq", "-o=json", ".", str(deploy / f"configmap-{cm_name}.yaml")],
                                   check=True, capture_output=True, text=True).stdout)
    assert cm["data"]["hide-car-controls.py"] == SRC.read_text()
