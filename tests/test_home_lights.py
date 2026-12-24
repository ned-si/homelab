"""The light buttons act only on the expected lamps and scenes, and each one
ends at once (docs/home-automation.md#light-buttons).
"""
from __future__ import annotations

import json
import subprocess

import yaml

from conftest import REPO
from test_evcc import Loader, config
from test_home_watch import scripts as watch_scripts

SCRIPTS = REPO / "apps" / "home" / "config" / "light-scripts.yaml"
HELPER = "lights_staircase_off_later"
# Every (action, entity) a light button can reach. Also the privacy guard:
# nothing outside this list, so no group or scene named after a person.
ACTIONS = {
    ("scene.turn_on", "scene.upstairs_read"),
    ("scene.turn_on", "scene.upstairs_dimmed"),
    ("scene.turn_on", "scene.kitchen_kitchen_read"),
    ("scene.turn_on", "scene.dining_dining_dimmed"),
    ("scene.turn_on", "scene.living_room_living_room_dimmed"),
    ("scene.turn_on", "scene.bedroom_bedroom_dimmed"),
    ("light.turn_off", "light.kitchen_kitchen"),
    ("light.turn_off", "light.dining_dining"),
    ("light.turn_off", "light.living_room_living_room_main"),
    ("light.turn_off", "light.upstairs"),
    ("light.turn_off", "light.office_office"),
    ("light.turn_off", "light.staircase_hallway"),
    ("light.turn_off", "light.downstairs"),
    ("light.turn_off", "light.hue_ambiance_candle_1"),
    ("light.turn_off", "light.hue_ambiance_candle_2"),
    ("light.turn_on", "light.living_room_living_room_corner"),
    ("light.turn_on", "light.extended_color_light_1_2"),
    ("light.turn_on", "light.staircase_hallway"),
    ("script.turn_on", f"script.{HELPER}"),
    ("script.turn_off", f"script.{HELPER}"),
}
GOODNIGHT_OFF = {
    "light.upstairs",
    "light.downstairs",
    "light.staircase_hallway",
    "light.hue_ambiance_candle_1",
    "light.hue_ambiance_candle_2",
}
# The night ball and the night table, and the group that holds them.
GOODNIGHT_KEEPS = {"light.hue_ambiance_lamp_1_3", "light.hue_ambiance_lamp_1_2", "light.unmanaged_unmanaged"}


def scripts() -> dict[str, dict]:
    return yaml.load(SCRIPTS.read_text(), Loader=Loader)


def targets(step: dict) -> list[str]:
    ids = step["target"]["entity_id"]
    return [ids] if isinstance(ids, str) else ids


def actions(script: dict) -> list[dict]:
    return [step for step in script["sequence"] if "action" in step]


def test_scripts_are_included():
    conf = config()
    assert conf["script lights"] == "!include light-scripts.yaml"
    assert conf["script watch"] == "!include watch-scripts.yaml"


def test_every_script_is_named_and_has_an_icon_and_a_mode():
    for key, script in scripts().items():
        assert key.startswith("lights_"), key
        assert script["alias"].startswith("Lights: "), key
        assert script["icon"].startswith("mdi:"), key
        assert script.get("mode"), key


def test_actions_are_exactly_the_expected_ones():
    reached = {(step["action"], entity) for script in scripts().values()
               for step in actions(script) for entity in targets(step)}
    assert reached == ACTIONS


def test_only_the_helper_waits():
    for key, script in scripts().items():
        waits = [s for s in script["sequence"] if "delay" in s or any(k.startswith("wait_") for k in s)]
        assert bool(waits) == (key == HELPER), key
        for step in actions(script):
            # script.<name> as an action waits for that script to finish.
            assert not step["action"].startswith("script.lights_"), key


def test_goodnight_keeps_the_night_lamps():
    off = {e for step in actions(scripts()["lights_goodnight"])
           if step["action"] == "light.turn_off" for e in targets(step)}
    assert off == GOODNIGHT_OFF
    assert not GOODNIGHT_KEEPS & {e for step in actions(scripts()["lights_goodnight"]) for e in targets(step)}


def test_no_key_shared_with_the_watch_scripts():
    assert not scripts().keys() & watch_scripts().keys()


def test_init_container_copies_the_scripts():
    """The rendered Deployment copies the file from the ConfigMap that carries it."""
    deploy = REPO / "deploy" / "apps" / "home"
    dep = json.loads(subprocess.run(["yq", "-o=json", ".", str(deploy / "deployment-home-assistant.yaml")],
                                    check=True, capture_output=True, text=True).stdout)
    init = {c["name"]: c for c in dep["spec"]["template"]["spec"]["initContainers"]}
    assert "cp /git/light-scripts.yaml /config/light-scripts.yaml" in init["config"]["args"][0]
    cm_name = next(v["configMap"]["name"] for v in dep["spec"]["template"]["spec"]["volumes"]
                   if v["name"] == "git-config")
    cm = json.loads(subprocess.run(["yq", "-o=json", ".", str(deploy / f"configmap-{cm_name}.yaml")],
                                   check=True, capture_output=True, text=True).stdout)
    assert cm["data"]["light-scripts.yaml"] == SCRIPTS.read_text()
