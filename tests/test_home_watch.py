"""The watch's scripts act only on the expected entities, and opening a part
of the car takes two taps (docs/home-automation.md#watch).
"""
from __future__ import annotations

import json
import subprocess

import yaml

from conftest import REPO
from test_evcc import Loader, config

SCRIPTS = REPO / "apps" / "home" / "config" / "watch-scripts.yaml"
TWO_TAPS = "watch_two_taps"
# Every (action, entity) a watch script can reach; these through two taps.
TWO_TAP_ACTIONS = {
    ("cover.open_cover", "cover.voiture_frunk"),
    ("cover.open_cover", "cover.voiture_trunk"),
    ("cover.open_cover", "cover.voiture_windows"),
    ("cover.open_cover", "cover.garage_garage_door"),
    ("cover.close_cover", "cover.garage_garage_door"),
}
ONE_TAP_ACTIONS = {
    ("cover.close_cover", "cover.voiture_windows"),
    ("climate.set_hvac_mode", "climate.voiture_climate"),
    ("climate.turn_off", "climate.voiture_climate"),
    ("select.select_option", "select.voiture_front_left_seat_climate"),
    ("select.select_option", "select.voiture_front_right_seat_climate"),
    ("switch.turn_on", "switch.voiture_heated_steering"),
    ("switch.turn_off", "switch.voiture_heated_steering"),
    ("select.select_option", "select.mode_de_charge"),
    ("light.turn_off", "{{ lamps }}"),
}
# The charging choices of evcc-scripts.yaml and the defrost buttons of
# car-scripts.yaml, called without a target.
SCRIPT_ACTIONS = {"script.charge_solar", "script.charge_plan", "script.charge_fast",
                  "script.car_defrost_on", "script.car_defrost_off"}


def scripts() -> dict[str, dict]:
    return yaml.load(SCRIPTS.read_text(), Loader=Loader)


def wrappers() -> dict[str, dict]:
    """Scripts that hand their action to the two-tap script."""
    return {k: s for k, s in scripts().items()
            if any(step.get("action") == f"script.{TWO_TAPS}" for step in s["sequence"])}


def handed(wrapper: dict) -> dict:
    """The data a wrapper hands to the two-tap script."""
    (step,) = [s for s in wrapper["sequence"] if s.get("action") == f"script.{TWO_TAPS}"]
    return step["data"]


def test_scripts_are_included():
    conf = config()
    assert conf["script watch"] == "!include watch-scripts.yaml"
    assert conf["script"] == "!include scripts.yaml"


def test_every_script_is_named_and_has_a_mode():
    for key, script in scripts().items():
        assert key.startswith("watch_"), key
        assert script.get("alias") and script.get("mode"), key


def test_actions_are_exactly_the_expected_ones():
    direct, called = set(), set()
    for key, script in scripts().items():
        if key == TWO_TAPS:
            continue
        for step in script["sequence"]:
            if step.get("action", f"script.{TWO_TAPS}") == f"script.{TWO_TAPS}":
                continue
            if "target" in step:
                direct.add((step["action"], step["target"]["entity_id"]))
            else:
                called.add(step["action"])
    via = {(handed(w)["service"], handed(w)["entity"]) for w in wrappers().values()}
    assert via == TWO_TAP_ACTIONS
    assert direct == ONE_TAP_ACTIONS
    assert called == SCRIPT_ACTIONS
    assert "lock." not in SCRIPTS.read_text()


def test_opening_a_cover_takes_two_taps():
    for key, script in scripts().items():
        if key == TWO_TAPS:
            continue
        for step in script["sequence"]:
            assert step.get("action") != "cover.open_cover", key
            assert "garage" not in str(step.get("target")), key


def test_all_off_skips_groups_and_wall_switch_only_lamps():
    """All off turns off what sensor.lights_on counts, resolved at runtime by label."""
    lamps = scripts()["watch_lights_all_off"]["variables"]["lamps"]
    lights_on = next(s for block in config()["template"] for s in block.get("sensor", [])
                     if s.get("unique_id") == "lights_on")["state"]
    for rule in ("rejectattr('attributes.is_hue_group', 'eq', true)",
                 "rejectattr('entity_id', 'in', label_entities('wall_switch_only'))"):
        assert rule in lamps
        assert rule in lights_on


def test_two_taps_keeps_its_allow_list_and_gap():
    script = scripts()[TWO_TAPS]
    text = json.dumps(script)
    assert script["sequence"][0]["value_template"] == "{{ service in ['cover.open_cover', 'cover.close_cover'] }}"
    assert "now() - states[confirm_timer].last_changed >= timedelta(seconds=2)" in text
    for timer in config()["timer"].values():
        assert timer["duration"] == "00:00:10"
        assert not timer.get("restore")


def test_each_wrapper_has_its_own_timer():
    timers = {f"timer.{k}" for k in config()["timer"]}
    used = [handed(w)["confirm_timer"] for w in wrappers().values()]
    assert len(used) == len(set(used))
    assert set(used) == timers


def test_init_container_copies_the_scripts():
    """The rendered Deployment copies the file from the ConfigMap that carries it."""
    deploy = REPO / "deploy" / "apps" / "home"
    dep = json.loads(subprocess.run(["yq", "-o=json", ".", str(deploy / "deployment-home-assistant.yaml")],
                                    check=True, capture_output=True, text=True).stdout)
    init = {c["name"]: c for c in dep["spec"]["template"]["spec"]["initContainers"]}
    assert "cp /git/watch-scripts.yaml /config/watch-scripts.yaml" in init["config"]["args"][0]
    cm_name = next(v["configMap"]["name"] for v in dep["spec"]["template"]["spec"]["volumes"]
                   if v["name"] == "git-config")
    cm = json.loads(subprocess.run(["yq", "-o=json", ".", str(deploy / f"configmap-{cm_name}.yaml")],
                                   check=True, capture_output=True, text=True).stdout)
    assert cm["data"]["watch-scripts.yaml"] == SCRIPTS.read_text()
