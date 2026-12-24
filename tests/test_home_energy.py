"""Firmware, energy store, recorder and network policy agree on the energy readers.

One mapping of (device, entity name) to entity ID, derived the way Home
Assistant derives it (lowercase, accents dropped, other characters to
`_`): the boards' from their firmware, the grid reader's from its core
integration after the rename to `Réseau`. The store and the rules cannot
drift from what the readers publish
(docs/home-automation.md#entities).
"""
from __future__ import annotations

import fnmatch
import json
import re
import subprocess
import unicodedata

from conftest import REPO
from test_esphome import BOARDS, ESPHOME, load, parts

STORE = REPO / "apps" / "home" / "config" / "energy-store.json"
CONFIG = REPO / "apps" / "home" / "config" / "configuration.yaml"
POLICY = REPO / "deploy" / "infrastructure" / "network-policies" / "ciliumnetworkpolicy-home-assistant.yaml"
DOMAINS = {"sensor": "sensor", "text_sensor": "sensor", "binary_sensor": "binary_sensor"}

FIRMWARE = {
    ("Solaire", "Puissance"): "sensor.solaire_puissance",
    ("Solaire", "Production du jour"): "sensor.solaire_production_du_jour",
    ("Solaire", "Production totale"): "sensor.solaire_production_totale",
    ("Solaire", "État"): "sensor.solaire_etat",
    ("Solaire", "Connexion Bluetooth"): "sensor.solaire_connexion_bluetooth",
    ("Solaire", "Signal Bluetooth"): "sensor.solaire_signal_bluetooth",
    ("Solaire", "Statut"): "binary_sensor.solaire_statut",
    ("Solaire", "Signal Wi-Fi"): "sensor.solaire_signal_wi_fi",
    # The car key board: only common.yaml's entities are in git.
    ("Voiture", "Statut"): "binary_sensor.voiture_statut",
    ("Voiture", "Signal Wi-Fi"): "sensor.voiture_signal_wi_fi",
}
# The grid reader's core integration names its entities in English.
READER = {
    ("Réseau", "Power"): "sensor.reseau_power",
    ("Réseau", "Energy import"): "sensor.reseau_energy_import",
    ("Réseau", "Energy export"): "sensor.reseau_energy_export",
    ("Réseau", "Energy import tariff 1"): "sensor.reseau_energy_import_tariff_1",
    ("Réseau", "Energy import tariff 2"): "sensor.reseau_energy_import_tariff_2",
    ("Réseau", "Energy export tariff 1"): "sensor.reseau_energy_export_tariff_1",
    ("Réseau", "Energy export tariff 2"): "sensor.reseau_energy_export_tariff_2",
    ("Réseau", "Wi-Fi SSID"): "sensor.reseau_wi_fi_ssid",
}
# Home Assistant utility meters on the solar total (configuration.yaml), for
# calendar days and months in Zurich time.
METERS = {
    "sensor.solaire_production_journaliere": "daily",
    "sensor.solaire_production_mensuelle": "monthly",
}
IDS = set(FIRMWARE.values()) | set(READER.values()) | set(METERS)


def slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def named(node):
    """Every map with a `name` under an entity list (also nested, as the inverter package's)."""
    if isinstance(node, dict):
        if "name" in node:
            yield node["name"]
        for v in node.values():
            yield from named(v)
    elif isinstance(node, list):
        for v in node:
            yield from named(v)


def firmware_entities() -> dict[tuple[str, str], str]:
    out = {}
    for board in BOARDS:
        device = load(ESPHOME / f"{board}.yaml")["substitutions"]["friendly_name"]
        for doc in parts(board):
            for component, domain in DOMAINS.items():
                for name in named(doc.get(component) or []):
                    assert (device, name) not in out, (device, name)
                    out[(device, name)] = f"{domain}.{slug(device)}_{slug(name)}"
    return out


def test_mapping_matches_the_firmware():
    assert firmware_entities() == FIRMWARE


def test_reader_ids_follow_home_assistant():
    assert all(v == f"sensor.{slug(d)}_{slug(n)}" for (d, n), v in READER.items())


def test_store_format():
    store = json.loads(STORE.read_text())
    assert (store["version"], store["minor_version"], store["key"]) == (1, 3, "energy")
    data = store["data"]
    # The car's charging energy, a statistic through `customize` in configuration.yaml.
    assert data["device_consumption"] == [{"stat_consumption": "sensor.voiture_energy_added", "name": "Voiture"}]
    # Migration adds it only from minor version 1; without it the frontend never leaves its spinner.
    assert data["device_consumption_water"] == []
    out = subprocess.run(["yq", '.homeassistant.customize."sensor.voiture_energy_added".state_class', str(CONFIG)],
                         check=True, capture_output=True, text=True)
    assert out.stdout.strip() == "total_increasing"
    solar = [s for s in data["energy_sources"] if s["type"] == "solar"]
    grid = [s for s in data["energy_sources"] if s["type"] == "grid"]
    assert len(solar) == 1 and len(grid) == 2 and len(data["energy_sources"]) == 3
    assert solar[0] == {"type": "solar", "stat_energy_from": "sensor.solaire_production_totale",
                        "stat_rate": "sensor.solaire_puissance", "config_entry_solar_forecast": None}
    common = {"type", "name", "stat_energy_from", "stat_energy_to", "stat_cost", "entity_energy_price",
              "number_energy_price", "stat_compensation", "entity_energy_price_export",
              "number_energy_price_export", "cost_adjustment_day"}
    # One source per tariff; the net power on the first only (Home Assistant
    # rejects a power sensor in two grid sources). Register 1 grows on weekdays
    # 06:00-22:00 (HT), register 2 at night and at weekends (BT), #2634.
    assert set(grid[0]) == common | {"stat_rate"} and set(grid[1]) == common
    assert grid[0]["stat_rate"] == "sensor.reseau_power"
    for (n, name), g in zip(((1, "HT"), (2, "BT")), grid):
        assert (g["name"], g["stat_energy_from"], g["stat_energy_to"]) == (
            f"Tarif {name}", f"sensor.reseau_energy_import_tariff_{n}", f"sensor.reseau_energy_export_tariff_{n}")
        assert all(g[k] is None for k in ("stat_cost", "entity_energy_price", "number_energy_price",
                                          "stat_compensation", "entity_energy_price_export",
                                          "number_energy_price_export"))


def test_solar_meters():
    """Today's and the month's solar rules read these (media-home 5.12)."""
    out = subprocess.run(["yq", "-o=json", ".utility_meter", str(CONFIG)], check=True,
                         capture_output=True, text=True)
    meters = json.loads(out.stdout)
    assert {f"sensor.{k}": v["cycle"] for k, v in meters.items()} == METERS
    for m in meters.values():
        assert m["source"] == "sensor.solaire_production_totale"
        assert m["source"] in FIRMWARE.values()
        assert m["periodically_resetting"] is False
    out = subprocess.run(["yq", "-o=json", ".recorder.exclude", str(CONFIG)], check=True,
                         capture_output=True, text=True)
    exclude = json.loads(out.stdout)
    for entity in METERS:
        assert entity not in exclude["entities"]
        assert not any(fnmatch.fnmatchcase(entity, g) for g in exclude["entity_globs"]), entity


def store_ids() -> set[str]:
    sources = json.loads(STORE.read_text())["data"]["energy_sources"]
    return {v for s in sources for k, v in s.items() if k.startswith("stat_") and v}


def test_store_ids_come_from_the_mapping():
    assert store_ids() and store_ids() <= IDS


def test_recorder_keeps_what_the_dashboard_reads():
    """Statistics come from recorded states; the exclusion bounds the 5 s poll (media-home 5.11)."""
    out = subprocess.run(["yq", "-o=json", ".recorder.exclude", str(CONFIG)], check=True,
                         capture_output=True, text=True)
    exclude = json.loads(out.stdout)
    assert exclude == {"entity_globs": ["sensor.reseau_*_phase_*"],
                       "entities": ["sensor.reseau_energy_import", "sensor.reseau_energy_export"]}
    for entity in store_ids():
        assert entity not in exclude["entities"]
        assert not any(fnmatch.fnmatchcase(entity, g) for g in exclude["entity_globs"]), entity


HTTPS = [{"ports": [{"port": "443", "protocol": "TCP"}]}]
HUE = {"toCIDR": ["192.168.1.185/32"], "toPorts": HTTPS}
GARAGE = {"toCIDR": ["192.168.1.65/32"], "toPorts": [{"ports": [{"port": "80", "protocol": "TCP"}]}]}
PRIVATE = ["192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12", "169.254.0.0/16", "127.0.0.0/8"]


def egress() -> list[dict]:
    out = subprocess.run(["yq", "-o=json", ".", str(POLICY)], check=True, capture_output=True, text=True)
    return json.loads(out.stdout)["spec"]["egress"]


def test_policy_allows_exactly_the_readers():
    rules = [r for r in egress() if "toCIDR" in r]
    esphome = [r for r in rules if r["toPorts"] == [{"ports": [{"port": "6053", "protocol": "TCP"}]}]]
    assert len(esphome) == 1
    addresses = [f"{load(ESPHOME / f'{b}.yaml')['substitutions']['address']}/32" for b in BOARDS]
    assert esphome[0]["toCIDR"] == addresses
    assert [r for r in rules if r == HUE] == [HUE]
    assert [r for r in rules if r == GARAGE] == [GARAGE]
    # The grid reader's local API, once its reserved address is known (#2006).
    reader = [r for r in rules if r not in esphome and r not in (HUE, GARAGE)]
    assert len(reader) <= 1
    for r in reader:
        assert len(r["toCIDR"]) == 1 and r["toCIDR"][0].endswith("/32")
        assert r["toCIDR"][0] not in addresses
        assert r["toPorts"] == [{"ports": [{"port": "80", "protocol": "TCP"},
                                           {"port": "443", "protocol": "TCP"}]}]


def test_https_egress_excepts_the_lan():
    """`world` matches LAN hosts too (#2007): a LAN device needs its own toCIDR rule."""
    rules = egress()
    assert all(set(r) <= {"toEndpoints", "toCIDR", "toCIDRSet", "toPorts"} for r in rules)
    (internet,) = [r for r in rules if "toCIDRSet" in r]
    assert internet == {"toCIDRSet": [{"cidr": "0.0.0.0/0", "except": PRIVATE}], "toPorts": HTTPS}


CAR_KEY = re.compile(r"192\.168\.1\.23(?![0-9])")


def policies() -> list[tuple[str, dict]]:
    """Every Cilium policy document in the sources, with its file."""
    out = []
    for root in (REPO / "infrastructure" / "network-policies", REPO / "apps"):
        for path in sorted(root.rglob("*.yaml")):
            if "CiliumNetworkPolicy" not in path.read_text():
                continue
            docs = subprocess.run(["yq", "-o=json", "-I=0", ".", str(path)], check=True,
                                  capture_output=True, text=True).stdout
            out += [(str(path.relative_to(REPO)), d) for d in map(json.loads, docs.splitlines())
                    if d and d.get("kind") in ("CiliumNetworkPolicy", "CiliumClusterwideNetworkPolicy")]
    return out


def test_only_home_assistant_reaches_the_car_key():
    """The board's API key is the control; the allow-lists stay at one policy."""
    found = policies()
    assert len(found) > 20
    naming = {(f, d["metadata"]["name"]) for f, d in found if CAR_KEY.search(json.dumps(d))}
    assert naming == {("infrastructure/network-policies/70-home.yaml", "home-assistant")}


# Home Assistant's sun, the daylight of SolarBridgeNotConnected; core
# entities, not a reader's.
SUN = {"sensor.sun_next_rising", "sensor.sun_next_setting"}
RULE = REPO / "deploy" / "platform" / "kube-prometheus-stack" / "routes" / "prometheusrule-homelab-home-energy.yaml"
SELECTOR = re.compile(r'entity="([^"]+)"')


def rule_groups() -> list[dict]:
    out = subprocess.run(["yq", "-o=json", ".", str(RULE)], check=True, capture_output=True, text=True)
    return json.loads(out.stdout)["spec"]["groups"]


def test_rule_selectors_come_from_the_mapping():
    exprs = [r["expr"] for g in rule_groups() for r in g["rules"]]
    found = {e for x in exprs for e in SELECTOR.findall(x)}
    assert found and found <= IDS | SUN


def test_no_recording_rule_reads_the_grid():
    recorded = [r for g in rule_groups() for r in g["rules"] if "record" in r]
    assert {r["record"] for r in recorded} == {"home:solar_power_watts:max", "home:solar_energy_today_kwh:max",
                                               "home:solar_energy_month_kwh:max"}
    assert all("reseau_" not in r["expr"] for r in recorded)
    for r in recorded:
        found = SELECTOR.findall(r["expr"])
        assert found and all(e.startswith("sensor.solaire_") for e in found), r["record"]
        assert "entity=~" not in r["expr"] and "entity!" not in r["expr"], r["record"]
