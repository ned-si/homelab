"""The garage door: the scripts move it only from a settled state, the
automations only tell, and meross_lan is pinned by tag and commit
(docs/home-automation.md#garage-door).
"""
from __future__ import annotations

import json
import re
import subprocess

import yaml

from conftest import REPO
from test_evcc import AUTOMATIONS as EVCC_AUTOMATIONS, Loader, config
from test_home_watch import handed, wrappers
from test_renovate_config import managers_for, py_re

HOME = REPO / "apps" / "home" / "config"
SCRIPTS = HOME / "garage-scripts.yaml"
AUTOMATIONS = HOME / "garage-automations.yaml"
COVER = "cover.garage_garage_door"
SENSOR = "binary_sensor.garage_door"
NOTIFY = "script.notify_house"
SOURCE = "apps/home/home-assistant.yaml"
RENDERED = "deploy/apps/home/deployment-home-assistant.yaml"


def scripts() -> dict[str, dict]:
    return yaml.load(SCRIPTS.read_text(), Loader=Loader)


def automations() -> dict[str, dict]:
    return {a["id"]: a for a in yaml.safe_load(AUTOMATIONS.read_text())}


def actions(node) -> list[str]:
    """Every action called anywhere under node, nested blocks included."""
    if isinstance(node, dict):
        own = [node["action"]] if isinstance(node.get("action"), str) else []
        return own + [a for v in node.values() for a in actions(v)]
    if isinstance(node, list):
        return [a for v in node for a in actions(v)]
    return []


def test_files_are_included():
    conf = config()
    assert conf["script garage"] == "!include garage-scripts.yaml"
    assert conf["automation garage"] == "!include garage-automations.yaml"


def test_scripts_act_only_from_a_settled_state():
    s = scripts()
    assert set(s) == {"garage_door_open", "garage_door_close"}
    for key, (action, settled) in {"garage_door_open": ("cover.open_cover", "closed"),
                                   "garage_door_close": ("cover.close_cover", "open")}.items():
        script = s[key]
        assert script["alias"].startswith("Garage: ") and script["icon"].startswith("mdi:"), key
        assert (script["mode"], script["max_exceeded"]) == ("single", "silent"), key
        assert script["sequence"] == [
            {"condition": "state", "entity_id": COVER, "state": settled},
            {"action": action, "target": {"entity_id": COVER}},
        ], key


def test_watch_taps_check_the_settled_state():
    garage = {k: w for k, w in wrappers().items() if handed(w)["entity"] == COVER}
    settled = {"cover.open_cover": "closed", "cover.close_cover": "open"}
    assert {handed(w)["service"] for w in garage.values()} == set(settled)
    for key, w in garage.items():
        assert w["sequence"][0] == {"condition": "state", "entity_id": COVER,
                                    "state": settled[handed(w)["service"]]}, key


def test_no_automation_moves_a_cover():
    for path in (AUTOMATIONS, EVCC_AUTOMATIONS):
        called = actions(yaml.safe_load(path.read_text()))
        assert called and not [a for a in called if a.startswith("cover.")], path.name


def test_automations_only_notify():
    autos = automations()
    assert set(autos) == {"garage_opened", "garage_left_open"}
    for key, auto in autos.items():
        assert set(actions(auto["actions"])) == {NOTIFY}, key
        for step in auto["actions"]:
            if step.get("action") == NOTIFY:
                assert set(step["data"]) == {"title", "message"}, key
                assert step["data"]["title"] == "Garage door", key


def test_opened_names_the_person_or_the_wall_button():
    auto = automations()["garage_opened"]
    assert auto["mode"] == "queued"
    assert auto["triggers"] == [{"trigger": "state", "entity_id": COVER, "from": "closed",
                                 "to": ["opening", "open"]}]
    who = auto["actions"][0]["variables"]["who"]
    for part in ("trigger.to_state.context.user_id", "states.person", "attributes.user_id",
                 "the wall button or a remote"):
        assert part in who, part


def test_left_open_after_30_minutes_or_at_22_once_per_opening():
    auto = automations()["garage_left_open"]
    assert auto["triggers"] == [
        {"trigger": "state", "entity_id": SENSOR, "to": "on", "for": {"minutes": 30}},
        {"trigger": "time", "at": "22:00:00"},
    ]
    state, once = auto["conditions"]
    assert state == {"condition": "state", "entity_id": SENSOR, "state": "on"}
    assert " ".join(once["value_template"].split()) == (
        "{{ this.attributes.last_triggered is none or "
        "this.attributes.last_triggered < states.binary_sensor.garage_door.last_changed }}")


def test_state_sensor_follows_the_cover():
    (sensor,) = [s for t in config()["template"] for s in t.get("binary_sensor", [])
                 if s.get("unique_id") == "garage_door"]
    assert sensor["name"] == "Garage door" and sensor["device_class"] == "garage_door"
    assert sensor["state"] == "{{ not is_state('cover.garage_garage_door', 'closed') }}"
    assert COVER in sensor["availability"]


def rendered() -> tuple[dict, dict]:
    deploy = REPO / "deploy" / "apps" / "home"
    dep = json.loads(subprocess.run(["yq", "-o=json", ".", str(deploy / "deployment-home-assistant.yaml")],
                                    check=True, capture_output=True, text=True).stdout)
    cm_name = next(v["configMap"]["name"] for v in dep["spec"]["template"]["spec"]["volumes"]
                   if v["name"] == "git-config")
    cm = json.loads(subprocess.run(["yq", "-o=json", ".", str(deploy / f"configmap-{cm_name}.yaml")],
                                   check=True, capture_output=True, text=True).stdout)
    return {c["name"]: c for c in dep["spec"]["template"]["spec"]["initContainers"]}, cm


def test_init_container_copies_the_files_from_the_configmap():
    init, cm = rendered()
    for path in (SCRIPTS, AUTOMATIONS):
        assert f"cp /git/{path.name} /config/{path.name}" in init["config"]["args"][0]
        assert cm["data"][path.name] == path.read_text()


def test_meross_lan_is_pinned_by_tag_and_commit():
    init, _ = rendered()
    args = init["custom-components"]["args"][0]
    assert re.search(r"# renovate-tag: depName=krahabb/meross_lan\n\s*MEROSS_LAN_VERSION=v\d+\.\d+\.\d+\n"
                     r"\s*MEROSS_LAN_COMMIT=[a-f0-9]{40}\n", args)
    assert '"https://github.com/krahabb/meross_lan/archive/$MEROSS_LAN_COMMIT.zip"' in args
    assert 'grep -q "\\"version\\": \\"${MEROSS_LAN_VERSION#v}\\"" "$src/manifest.json"' in args
    assert "meross_lan $MEROSS_LAN_VERSION" in args


def test_renovate_moves_tag_and_commit_together():
    # A tag bump without its commit would fail the manifest check and the start.
    for path in (SOURCE, RENDERED):
        text = (REPO / path).read_text()
        (mgr,) = [m for m in managers_for(path) if m["datasourceTemplate"] == "github-tags"]
        (hit,) = [m for s in mgr["matchStrings"] for m in re.finditer(py_re(s), text)]
        assert hit["depName"] == "krahabb/meross_lan", path
        assert hit["currentValue"].startswith("v") and re.fullmatch(r"[a-f0-9]{40}", hit["currentDigest"])
        others = [m for m in managers_for(path) if m is not mgr]
        overlap = [m["description"] for m in others for s in m["matchStrings"]
                   for o in re.finditer(py_re(s), text) if o.start() < hit.end() and hit.start() < o.end()]
        assert not overlap, path
