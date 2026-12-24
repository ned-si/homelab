"""The car's defrost buttons act only on the climate entity, and defrost on
starts the climate first (docs/home-automation.md#dashboards).
"""
from __future__ import annotations

import yaml

from conftest import REPO
from test_evcc import Loader, config
from test_home_garage import rendered

SCRIPTS = REPO / "apps" / "home" / "config" / "car-scripts.yaml"
CLIMATE = "climate.voiture_climate"


def scripts() -> dict[str, dict]:
    return yaml.load(SCRIPTS.read_text(), Loader=Loader)


def steps(key: str) -> list[tuple[str, str, dict]]:
    return [(s["action"], s["target"]["entity_id"], s["data"]) for s in scripts()[key]["sequence"]]


def test_scripts_are_included():
    assert config()["script car"] == "!include car-scripts.yaml"


def test_only_the_defrost_buttons():
    assert set(scripts()) == {"car_defrost_on", "car_defrost_off"}
    for key, script in scripts().items():
        assert script.get("alias") and script.get("mode") == "single", key


def test_defrost_on_starts_the_climate_first():
    assert steps("car_defrost_on") == [
        ("climate.set_hvac_mode", CLIMATE, {"hvac_mode": "heat_cool"}),
        ("climate.set_preset_mode", CLIMATE, {"preset_mode": "Defrost"}),
    ]


def test_defrost_off_only_resets_the_preset():
    assert steps("car_defrost_off") == [("climate.set_preset_mode", CLIMATE, {"preset_mode": "Normal"})]


def test_init_container_copies_the_scripts():
    init, cm = rendered()
    assert f"cp /git/{SCRIPTS.name} /config/{SCRIPTS.name}" in init["config"]["args"][0]
    assert cm["data"][SCRIPTS.name] == SCRIPTS.read_text()
