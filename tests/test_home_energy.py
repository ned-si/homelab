"""Firmware, energy store and network policy agree on the energy boards.

One mapping of (device, entity name) to entity ID, derived the way Home
Assistant derives it (lowercase, accents dropped, other characters to
`_`), so the store and the rules cannot drift from what the boards publish
(.kiro/specs/ha-solar-energy/design.md#entities).
"""
from __future__ import annotations

import json
import re
import subprocess
import unicodedata

from conftest import REPO
from test_esphome import BOARDS, ESPHOME, load, parts

STORE = REPO / "apps" / "home" / "config" / "energy-store.json"
POLICY = REPO / "deploy" / "infrastructure" / "network-policies" / "ciliumnetworkpolicy-home-assistant.yaml"
DOMAINS = {"sensor": "sensor", "text_sensor": "sensor", "binary_sensor": "binary_sensor"}

MAPPING = {
    ("Solaire", "Puissance"): "sensor.solaire_puissance",
    ("Solaire", "Production du jour"): "sensor.solaire_production_du_jour",
    ("Solaire", "Production totale"): "sensor.solaire_production_totale",
    ("Solaire", "État"): "sensor.solaire_etat",
    ("Solaire", "Connexion Bluetooth"): "sensor.solaire_connexion_bluetooth",
    ("Solaire", "Signal Bluetooth"): "sensor.solaire_signal_bluetooth",
    ("Solaire", "Statut"): "binary_sensor.solaire_statut",
    ("Solaire", "Signal Wi-Fi"): "sensor.solaire_signal_wi_fi",
    ("Réseau", "Statut"): "binary_sensor.reseau_statut",
    ("Réseau", "Signal Wi-Fi"): "sensor.reseau_signal_wi_fi",
    ("Réseau", "Puissance soutirée"): "sensor.reseau_puissance_soutiree",
    ("Réseau", "Puissance injectée"): "sensor.reseau_puissance_injectee",
    ("Réseau", "Puissance"): "sensor.reseau_puissance",
    ("Réseau", "Soutirage tarif 1"): "sensor.reseau_soutirage_tarif_1",
    ("Réseau", "Soutirage tarif 2"): "sensor.reseau_soutirage_tarif_2",
    ("Réseau", "Injection tarif 1"): "sensor.reseau_injection_tarif_1",
    ("Réseau", "Injection tarif 2"): "sensor.reseau_injection_tarif_2",
    ("Réseau", "Soutirage total"): "sensor.reseau_soutirage_total",
    ("Réseau", "Injection total"): "sensor.reseau_injection_total",
}
IDS = set(MAPPING.values())


def slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def named(node):
    """Every map with a `name` under an entity list (also nested, as dsmr's)."""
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
    assert firmware_entities() == MAPPING


def test_store_format():
    store = json.loads(STORE.read_text())
    assert (store["version"], store["minor_version"], store["key"]) == (1, 3, "energy")
    data = store["data"]
    assert data["device_consumption"] == []
    solar = [s for s in data["energy_sources"] if s["type"] == "solar"]
    grid = [s for s in data["energy_sources"] if s["type"] == "grid"]
    assert len(solar) == 1 and len(grid) == 1 and len(data["energy_sources"]) == 2
    assert solar[0] == {"type": "solar", "stat_energy_from": "sensor.solaire_production_totale",
                        "stat_rate": "sensor.solaire_puissance", "config_entry_solar_forecast": None}
    g = grid[0]
    assert set(g) == {"type", "stat_energy_from", "stat_energy_to", "stat_rate", "stat_cost",
                      "entity_energy_price", "number_energy_price", "stat_compensation",
                      "entity_energy_price_export", "number_energy_price_export", "cost_adjustment_day"}
    assert (g["stat_energy_from"], g["stat_energy_to"], g["stat_rate"]) == (
        "sensor.reseau_soutirage_total", "sensor.reseau_injection_total", "sensor.reseau_puissance")
    assert all(g[k] is None for k in ("stat_cost", "entity_energy_price", "number_energy_price",
                                      "stat_compensation", "entity_energy_price_export",
                                      "number_energy_price_export"))


def test_store_ids_come_from_the_firmware():
    sources = json.loads(STORE.read_text())["data"]["energy_sources"]
    ids = {v for s in sources for k, v in s.items() if k.startswith("stat_") and v}
    assert ids and ids <= IDS


def test_policy_allows_exactly_the_boards():
    out = subprocess.run(["yq", "-o=json", ".", str(POLICY)], check=True, capture_output=True, text=True)
    egress = json.loads(out.stdout)["spec"]["egress"]
    rules = [r for r in egress if "toCIDR" in r]
    assert len(rules) == 1
    addresses = {f"{load(ESPHOME / f'{b}.yaml')['substitutions']['address']}/32" for b in BOARDS}
    assert set(rules[0]["toCIDR"]) == addresses and len(rules[0]["toCIDR"]) == 2
    assert rules[0]["toPorts"] == [{"ports": [{"port": "6053", "protocol": "TCP"}]}]


RULE = REPO / "deploy" / "platform" / "kube-prometheus-stack" / "routes" / "prometheusrule-homelab-home-energy.yaml"
SELECTOR = re.compile(r'entity="([^"]+)"')


def rule_groups() -> list[dict]:
    out = subprocess.run(["yq", "-o=json", ".", str(RULE)], check=True, capture_output=True, text=True)
    return json.loads(out.stdout)["spec"]["groups"]


def test_rule_selectors_come_from_the_firmware():
    exprs = [r["expr"] for g in rule_groups() for r in g["rules"]]
    found = {e for x in exprs for e in SELECTOR.findall(x)}
    assert found and found <= IDS


def test_no_recording_rule_reads_the_grid():
    recorded = [r for g in rule_groups() for r in g["rules"] if "record" in r]
    assert {r["record"] for r in recorded} == {"home:solar_power_watts:max", "home:solar_energy_today_kwh:max"}
    assert all("reseau_" not in r["expr"] for r in recorded)
