"""Car drive data is derived from the car key board only (docs/home-automation.md#car-data).

No battery capacity, make or model in git: trip energy comes from the
calibration sensor, which the car's own charging numbers set.
"""
from __future__ import annotations

import json
import re
import subprocess

import pytest

from conftest import REPO

CONFIG = REPO / "apps" / "home" / "config" / "configuration.yaml"
CAR_KEYS = ["template car", "sensor car"]
CFG = json.loads(subprocess.run(["yq", "-o=json", ".", str(CONFIG)], check=True, capture_output=True,
                                text=True).stdout)
ENTITY = re.compile(r"\b(?:sensor|binary_sensor|switch|number|select|button|lock|cover|climate|weather|light)"
                    r"\.[a-z0-9_]+")


def strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from strings(v)


def template_sensors():
    return {s["unique_id"]: s for block in CFG["template car"] for s in block.get("sensor", [])}


@pytest.mark.parametrize("uid, unit, state_class", [
    ("car_odometer", "km", "total_increasing"),
    ("car_battery_energy_per_percent", "kWh", "measurement"),
    ("car_trip", "km", "measurement"),
    ("car_trip_consumption", "kWh/100km", "measurement"),
    ("car_driving_distance", "km", "total_increasing"),
    ("car_driving_energy", "kWh", "total_increasing"),
    ("car_charged_energy", "kWh", "total_increasing"),
    ("car_consumption_30_days", "kWh/100km", "measurement"),
    ("car_charged_consumption_30_days", "kWh/100km", "measurement"),
])
def test_template_sensors(uid, unit, state_class):
    s = template_sensors()[uid]
    assert s["unit_of_measurement"] == unit and s["state_class"] == state_class


def test_trip_attributes():
    attrs = template_sensors()["car_trip"]["attributes"]
    assert {"distance_km", "battery_points", "energy_kwh", "consumption_kwh_100km", "percent_per_100km",
            "away_minutes", "outside_temperature", "charged_on_the_way", "ended"} <= set(attrs)


def flat(text):
    return " ".join(text.split())


def test_charged_energy_ignores_the_drift_after_a_session():
    """A rise adds the difference, a drop of more than 10 % is a new session, a smaller drop adds nothing.

    The session energy drifts down by small steps for hours after a session (33.82, 33.80, 33.14).
    """
    state = flat(template_sensors()["car_charged_energy"]["state"])
    assert "{% elif new >= last %}{{ (total + new - last) | round(3) }}" in state
    assert "{% elif new < last * 0.9 %}{{ (total + new) | round(3) }}" in state
    assert state.endswith("{% else %}{{ total }}{% endif %}")
    session = flat(template_sensors()["car_charged_energy"]["attributes"]["session"])
    assert session.startswith("{{ trigger.to_state.state | float(none) if trigger.id == 'session'")


def test_charged_on_the_way_ignores_the_drift():
    trip = next(b for b in CFG["template car"] if any(s["unique_id"] == "car_trip" for s in b.get("sensor", [])))
    charged = flat(next(a for a in trip["actions"] if "variables" in a)["variables"]["charged"])
    assert "session > trip.session + 0.1 or session < trip.session * 0.9" in charged
    assert "!=" not in charged


def test_statistics():
    stats = {s["unique_id"]: s for s in CFG["sensor car"]}
    assert set(stats) == {"car_driving_distance_30_days", "car_driving_energy_30_days",
                          "car_charged_energy_30_days", "car_odometer_30_days"}
    for s in stats.values():
        assert s["platform"] == "statistics" and s["state_characteristic"] == "change"
        assert s["max_age"] == {"days": 30} and s["entity_id"].startswith("sensor.car_")


def test_statistics_for_the_seasons():
    customize = CFG["homeassistant"]["customize"]
    for eid in ["sensor.voiture_battery", "sensor.voiture_range", "sensor.voiture_outside_temperature"]:
        assert customize[eid] == {"state_class": "measurement"}
    assert customize["sensor.voiture_energy_added"] == {"state_class": "total_increasing"}


def test_reads_only_the_car():
    for key in CAR_KEYS:
        for text in strings(CFG[key]):
            for eid in ENTITY.findall(text):
                assert eid.startswith(("sensor.voiture_", "sensor.car_")), (key, eid)
    platforms = {t["trigger"] for block in CFG["template car"] for t in block.get("triggers", [])}
    assert platforms == {"state", "homeassistant"}


def test_idle_delay_is_set_once():
    text = CONFIG.read_text()
    assert len(re.findall(r"idle_minutes: \d+", text)) == 1
    trip = next(b for b in CFG["template car"] if any(s["unique_id"] == "car_trip" for s in b.get("sensor", [])))
    assert {"minutes": "{{ idle_minutes }}"} in [t.get("for") for t in trip["triggers"]]


def test_no_battery_capacity_in_git():
    """Multiplications use only 100 (per 100 km), the mile and the 10 % reset rule; energy comes from the calibration."""
    for key in CAR_KEYS:
        for text in strings(CFG[key]):
            for a, b in re.findall(r"([0-9.]+)\s*\*|\*\s*([0-9.]+)", text):
                assert (a or b) in {"100", "1.609344", "0.9"}, (key, text)
    trip = next(b for b in CFG["template car"] if any(s["unique_id"] == "car_trip" for s in b.get("sensor", [])))
    assert "sensor.car_battery_energy_per_percent" in json.dumps(trip["actions"])


def test_one_text_line_per_trip():
    """The logbook card skips sensors with a unit; the summary has none, so the logbook lists the trips."""
    summary = template_sensors()["car_trip_summary"]
    assert "unit_of_measurement" not in summary and "state_class" not in summary
    block = next(b for b in CFG["template car"] if any(s["unique_id"] == "car_trip_summary" for s in b["sensor"]))
    assert block["triggers"] == [{"trigger": "state", "entity_id": "sensor.car_trip", "attribute": "ended"}]
