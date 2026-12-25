"""evcc, the command bridge and the state stream agree on topics and entities.
One list of MQTT topics and one set of the car key board's entity IDs; the
Mosquitto ACL, Home Assistant's stream, MQTT entities and automations are
checked against them, so the files of two apps cannot drift apart
(.kiro/specs/solar-surplus-charging/design.md#invariants).
"""
from __future__ import annotations
import re
from datetime import datetime, timedelta, timezone
import yaml
from conftest import REPO
from test_home_energy import HTTPS, IDS as ENERGY_IDS, PRIVATE
HOME = REPO / "apps" / "home" / "config"
CONFIG = HOME / "configuration.yaml"
AUTOMATIONS = HOME / "evcc-automations.yaml"
SCRIPTS = HOME / "evcc-scripts.yaml"
ACL = HOME / "mosquitto" / "acl"
SEALED = REPO / "apps" / "secrets" / "evcc-config.sops.yaml"
EXAMPLE = REPO / "apps" / "secrets" / "evcc-config.sops.yaml.example"
POLICY = REPO / "infrastructure" / "network-policies" / "59-evcc.yaml"
DEPLOYMENT = REPO / "apps" / "evcc" / "deployment.yaml"
REVISION = "homelab.lilalala.com/config-revision"
DNS = {"io.kubernetes.pod.namespace": "kube-system", "k8s-app": "kube-dns"}
MOSQUITTO = {"io.kubernetes.pod.namespace": "home", "app.kubernetes.io/name": "mosquitto"}
# The car key board's entities as Home Assistant names them (device
# `Voiture`); the predicted IDs until the live device is added.
ENTITIES = {
    "switch.voiture_charger",
    "number.voiture_charging_amps",
    "number.voiture_charging_limit",
    "button.voiture_wake_up",
    "sensor.voiture_battery",
    # Disabled by default in Home Assistant: enabled once for the stream.
    "sensor.voiture_iec_61851",
}
# evcc's grid and solar meters (stage 2), from the energy readers' mapping.
METERS = {"grid": "sensor.reseau_power", "pv": "sensor.solaire_puissance"}
STREAMED = [
    "sensor.voiture_battery",
    "number.voiture_charging_limit",
    "number.voiture_charging_amps",
    "sensor.voiture_iec_61851",
    *METERS.values(),
]
# evcc's solar forecast: the day totals as JSON, the power expected now in W.
FORECAST = ["evcc/site/forecast/solar", "evcc/site/tariffSolar"]
TOPICS = [
    "evcc/loadpoints/1/chargePower",
    "evcc/loadpoints/1/sessionEnergy",
    "evcc/loadpoints/1/mode",
    "evcc/loadpoints/1/mode/set",
    "evcc/loadpoints/1/effectivePlanSoc",
    "evcc/loadpoints/1/effectivePlanTime",
    *FORECAST,
    "evcc/vehicles/car/planSoc/set",
    "car-cmd/charge",
    "car-cmd/current",
    "car-cmd/wakeup",
    *(f"ha-state/{e.replace('.', '/')}/state" for e in STREAMED),
]
# Home Assistant's birth message, sent on every reconnect to the broker.
BIRTH = "homeassistant/status"
EVCC_ACL = ["readwrite evcc/#", "write car-cmd/#", "read ha-state/#"]
BOARD_ENTITY = re.compile(r"\b(?:switch|number|button|sensor|binary_sensor)\.voiture_[a-z0-9_]+")


class Loader(yaml.SafeLoader):
    """Home Assistant's tags: !include <file>, !env_var <name>, !secret <key>."""


for tag in ("!include", "!env_var", "!secret"):
    Loader.add_constructor(tag, lambda loader, node: f"{node.tag} {loader.construct_scalar(node)}")


def config() -> dict:
    return yaml.load(CONFIG.read_text(), Loader=Loader)


def automations() -> dict[str, dict]:
    return {a["id"]: a for a in yaml.safe_load(AUTOMATIONS.read_text())}


def acl() -> dict[str, list[str]]:
    blocks: dict[str, list[str]] = {}
    user = None
    for line in ACL.read_text().splitlines():
        line = line.strip()
        if line.startswith("user "):
            user = line.split()[1]
            blocks[user] = []
        elif line.startswith("topic "):
            blocks[user].append(line.removeprefix("topic "))
    return blocks


def matches(pattern: str, topic: str) -> bool:
    """Mosquitto's wildcards: `+` one level, `#` the rest."""
    p, t = pattern.split("/"), topic.split("/")
    for i, part in enumerate(p):
        if part == "#":
            return True
        if i >= len(t) or part not in ("+", t[i]):
            return False
    return len(p) == len(t)


def triggers(automation: dict) -> list[dict]:
    return automation["triggers"]


def choices(automation: dict) -> list[dict]:
    (choose,) = [a["choose"] for a in automation["actions"] if "choose" in a]
    return choose


def test_evcc_acl_block():
    assert acl()["evcc"] == EVCC_ACL


def test_only_home_assistant_and_evcc_command_the_car():
    for topic in ("car-cmd/charge", "car-cmd/current", "car-cmd/wakeup"):
        writers = {
            user
            for user, rules in acl().items()
            for rule in rules
            if rule.split()[0] in ("write", "readwrite") and matches(rule.split()[1], topic)
        }
        assert writers == {"homeassistant", "evcc"}, topic


def test_evcc_reaches_every_topic_it_uses():
    rules = acl()["evcc"]
    for topic in TOPICS:
        assert any(matches(r.split()[1], topic) for r in rules), topic


def test_stream_publishes_the_streamed_entities():
    stream = config()["mqtt_statestream"]
    assert stream["base_topic"] == "ha-state"
    assert stream["include"]["entities"] == STREAMED


def test_republish_equals_the_stream():
    (auto,) = [a for a in automations().values() if any(t.get("topic") == BIRTH for t in triggers(a))]
    assert triggers(auto) == [{"trigger": "mqtt", "topic": BIRTH, "payload": "online"}]
    published = []
    for action in auto["actions"]:
        assert action["action"] == "mqtt.publish"
        data = action["data"]
        assert data["retain"] is True
        (entity,) = re.findall(r"states\('([^']+)'\)", data["payload"])
        assert data["topic"] == f"ha-state/{entity.replace('.', '/')}/state"
        published.append(entity)
    assert published == STREAMED


def test_trigger_topics_are_known():
    topics = {t["topic"] for a in automations().values() for t in triggers(a)}
    assert topics - {BIRTH} <= set(TOPICS)
    assert {"car-cmd/charge", "car-cmd/current", "car-cmd/wakeup"} <= topics


def test_mqtt_entity_topics_are_known():
    mqtt = config()["mqtt"]
    for entity in mqtt["sensor"] + mqtt["select"]:
        for key in ("state_topic", "command_topic"):
            if key in entity:
                assert entity[key] in TOPICS, entity[key]


def test_mode_select_options():
    (select,) = config()["mqtt"]["select"]
    assert select["options"] == ["off", "smart", "now"]


MODE_SET = "evcc/loadpoints/1/mode/set"
PLAN_SET = "evcc/vehicles/car/planSoc/set"
PLAN_DELETE = '{"time": "0001-01-01T00:00:00Z", "value": 0}'


def scripts() -> dict[str, dict]:
    return yaml.safe_load(SCRIPTS.read_text())


def published(script: dict) -> list[tuple[str, str]]:
    steps = []
    for step in script["sequence"]:
        assert step["action"] == "mqtt.publish"
        assert set(step["data"]) == {"topic", "payload"}
        assert step["data"]["topic"] in TOPICS, step["data"]["topic"]
        steps.append((step["data"]["topic"], step["data"]["payload"]))
    return steps


def test_charge_scripts_are_included():
    assert config()["script evcc"] == "!include evcc-scripts.yaml"


def test_charge_scripts_only_tell_evcc():
    s = scripts()
    assert set(s) == {"charge_solar", "charge_plan", "charge_fast"}
    for script in s.values():
        assert script["mode"] == "single" and script["max_exceeded"] == "silent"
    assert published(s["charge_solar"]) == [(MODE_SET, "smart"), (PLAN_SET, PLAN_DELETE)]
    assert published(s["charge_fast"]) == [(PLAN_SET, PLAN_DELETE), (MODE_SET, "now")]
    (mode, (topic, plan)) = published(s["charge_plan"])
    assert mode == (MODE_SET, "smart") and topic == PLAN_SET
    for part in ("today_at('06:00')", "timedelta(days=1)", "'value': 90", "to_json"):
        assert part in plan, part


def test_plan_topic_names_the_example_vehicle():
    assert PLAN_SET == f"evcc/vehicles/{example()['vehicles'][0]['name']}/planSoc/set"


def test_charge_choice_reads_the_mode_and_the_plan():
    (choice,) = [s for t in config()["template"] for s in t.get("sensor", []) if s.get("unique_id") == "charge_choice"]
    text = choice["state"] + choice["availability"]
    assert set(re.findall(r"states\('([^']+)'\)", text)) == {"select.mode_de_charge", "sensor.charge_plan_target"}
    plan = {s["unique_id"]: s for s in config()["mqtt"]["sensor"] if "unique_id" in s}
    assert plan["evcc_plan_target"]["state_topic"] == "evcc/loadpoints/1/effectivePlanSoc"
    assert plan["evcc_plan_time"]["state_topic"] == "evcc/loadpoints/1/effectivePlanTime"


def test_home_assistant_reads_the_solar_forecast():
    rules = [r.split() for r in acl()["homeassistant"]]
    for topic in FORECAST:
        assert any(mode in ("read", "readwrite") and matches(p, topic) for mode, p in rules), topic


def test_solar_forecast_sensors():
    """Day totals are energy without a state class (no statistics); the power now is a measurement."""
    sensors = {s["unique_id"]: s for s in config()["mqtt"]["sensor"] if "unique_id" in s}
    solar, power = FORECAST
    for uid, day in (("evcc_solar_forecast_today", "today"), ("evcc_solar_forecast_tomorrow", "tomorrow")):
        s = sensors[uid]
        assert s["state_topic"] == solar
        assert (s["unit_of_measurement"], s["device_class"]) == ("kWh", "energy")
        assert "state_class" not in s
        assert s["value_template"] == f"{{{{ (value_json.{day}.energy / 1000) | round(2) }}}}"
    s = sensors["evcc_solar_forecast_power"]
    assert s["state_topic"] == power
    assert (s["unit_of_measurement"], s["device_class"], s["state_class"]) == ("W", "power", "measurement")


def test_command_bridge_checks_payloads():
    autos = automations()
    for auto in autos.values():
        assert auto["mode"] == "queued"
    charge = [c["conditions"] for c in choices(autos["evcc_car_charge"])]
    assert charge == ["{{ trigger.payload == 'true' }}", "{{ trigger.payload == 'false' }}"]
    current = choices(autos["evcc_car_current"])[0]["conditions"]
    assert "trigger.topic == 'car-cmd/current'" in current
    assert "is match('^[0-9]{1,2}$')" in current
    assert "| int >= 1" in current and "| int <= 16" in current
    for name in ("evcc_car_charge", "evcc_car_current"):
        (default,) = [a["default"] for a in autos[name]["actions"] if "choose" in a]
        assert default[0]["action"] == "system_log.write"
        assert default[0]["data"]["level"] == "warning"
        assert "trigger.topic" in default[0]["data"]["message"]
        assert "trigger.payload" in default[0]["data"]["message"]


def test_board_entities_come_from_one_list():
    car = set(STREAMED) - set(METERS.values())
    used = set(BOARD_ENTITY.findall(AUTOMATIONS.read_text())) | car
    assert used <= ENTITIES
    assert car <= ENTITIES


def test_meters_come_from_the_energy_readers():
    assert set(METERS.values()) <= ENERGY_IDS


def test_automations_are_included():
    cfg = config()
    assert cfg["automation evcc"] == "!include evcc-automations.yaml"
    assert cfg["automation"] == "!include automations.yaml"


def example() -> dict:
    (secret,) = yaml.safe_load_all(EXAMPLE.read_text())
    return yaml.safe_load(secret["stringData"]["evcc.yaml"])


def mqtt_topics(node) -> list[str]:
    if isinstance(node, dict):
        own = [node["topic"]] if node.get("source") == "mqtt" else []
        return own + [t for v in node.values() for t in mqtt_topics(v)]
    if isinstance(node, list):
        return [t for v in node for t in mqtt_topics(v)]
    return []


def test_example_topics_are_known():
    cfg = example()
    assert cfg["mqtt"]["topic"] == "evcc"
    assert cfg["mqtt"]["user"] == "evcc"
    topics = mqtt_topics(cfg["vehicles"]) + mqtt_topics(cfg["meters"])
    assert topics and set(topics) <= set(TOPICS)
    assert set(topics) >= {f"ha-state/{e.replace('.', '/')}/state" for e in STREAMED}


def test_example_meters():
    """Grid and solar from the stream; solar reads 0 W while its bridge is offline."""
    cfg = example()
    meters = {m["name"]: m for m in cfg["meters"]}
    assert set(meters) == set(METERS)
    for name, entity in METERS.items():
        assert meters[name]["type"] == "custom"
        assert meters[name]["power"]["topic"] == f"ha-state/{entity.replace('.', '/')}/state"
    assert cfg["site"]["meters"] == {"grid": "grid", "pv": ["pv"]}
    grid, pv = meters["grid"]["power"], meters["pv"]["power"]
    assert grid["timeout"] == "60s" and "default" not in grid
    assert "timeout" not in pv
    pattern = re.compile(pv["regex"])
    assert pv["default"] == "0"
    assert pattern.search("2983.0") and pattern.search("0")
    assert not pattern.search("unavailable") and not pattern.search("unknown")


def test_example_charging_defaults():
    """Solar only and no grid top-up (design: Charging defaults); the currents live in evcc.db."""
    (lp,) = example()["loadpoints"]
    assert lp["mode"] == "pv"
    assert lp["enable"] == {"threshold": 0}
    assert lp["disable"] == {"threshold": 0}
    assert not {"minCurrent", "maxCurrent"} & set(lp)


def test_no_plaintext_evcc_config():
    """evcc.yaml is sealed; only its placeholder template is readable."""
    holders = {p for p in (REPO / "apps").rglob("*") if p.is_file() and "loadpoints:" in p.read_text(errors="ignore")}
    assert holders == {EXAMPLE}
    (secret,) = yaml.safe_load_all(SEALED.read_text())
    assert secret["stringData"]["evcc.yaml"].startswith("ENC[")
    assert "<" in example()["mqtt"]["password"]


def test_config_revision_follows_every_edit():
    """evcc reads its config only at start (docs/secrets.md#a-config-read-only-at-start).
    `scripts/evcc-config.sh edit` writes the edit time to the Secret's `revision` and to the pod's
    annotation, seconds before sops stamps `lastmodified`, so a sealed edit without the bump fails here.
    The value inside the Secret is encrypted; wait-config compares it at start."""
    (secret,) = yaml.safe_load_all(SEALED.read_text())
    assert secret["metadata"]["name"] == "evcc-config"
    assert "revision" in secret["stringData"]
    (deployment,) = [d for d in yaml.safe_load_all(DEPLOYMENT.read_text()) if d]
    template = deployment["spec"]["template"]
    revision = template["metadata"]["annotations"][REVISION]
    assert re.fullmatch(r"\d{8}-\d{6}", revision), revision
    bumped = datetime.strptime(revision, "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc)
    sealed = datetime.strptime(secret["sops"]["lastmodified"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    assert timedelta(0) <= sealed - bumped <= timedelta(minutes=10), (revision, secret["sops"]["lastmodified"])
    spec = template["spec"]
    config = {v["name"]: v for v in spec["volumes"]}["config"]["secret"]
    assert config["secretName"] == "evcc-config"
    assert {"key": "revision", "path": "revision"} in config["items"]
    (wait,) = spec["initContainers"]
    (evcc,) = spec["containers"]
    # scripts/evcc-config.sh check runs the first evcc/evcc image in the file.
    assert wait["image"] == evcc["image"]
    env = {e["name"]: e for e in wait["env"]}
    assert env["REVISION"]["valueFrom"]["fieldRef"]["fieldPath"] == f"metadata.annotations['{REVISION}']"
    assert {"name": "config", "mountPath": "/etc/evcc", "readOnly": True} in wait["volumeMounts"]
    assert all("subPath" not in m for c in spec["containers"] for m in c["volumeMounts"])


def test_example_solar_forecast():
    """Open-Meteo, no key; the location and the array exist only in the sealed file."""
    tariffs = example()["tariffs"]
    assert set(tariffs) == {"currency", "grid", "solar"}
    (solar,) = tariffs["solar"]
    assert solar["type"] == "template" and solar["template"] == "open-meteo"
    assert set(solar) == {"type", "template", "lat", "lon", "dec", "az", "kwp", "ac"}
    for key in ("lat", "lon", "dec", "az", "kwp", "ac"):
        assert isinstance(solar[key], str) and "<" in solar[key], key


def test_example_grid_tariff():
    """Normal price weekdays 06:00-22:00, reduced otherwise; the prices exist only sealed."""
    tariffs = example()["tariffs"]
    assert tariffs["currency"] == "CHF"
    grid = tariffs["grid"]
    assert set(grid) == {"type", "price", "zones"}
    assert grid["type"] == "fixed"
    assert isinstance(grid["price"], str) and "<" in grid["price"]
    reduced = grid["zones"][0]["price"]
    assert isinstance(reduced, str) and "<" in reduced
    assert grid["zones"] == [
        {"days": "mon-fri", "hours": "0-6,22-0", "price": reduced},
        {"days": "sat,sun", "price": reduced},
    ]
    assert not {"feedin", "planner"} & set(tariffs)


def test_no_plaintext_solar_forecast():
    """Only the placeholder template names the forecast template in plain text."""
    roots = [REPO / d for d in ("apps", "docs", "infrastructure")] + [REPO / ".kiro" / "specs"]
    holders = {p for r in roots for p in r.rglob("*")
               if p.is_file() and "template: open-meteo" in p.read_text(errors="ignore")}
    assert holders == {EXAMPLE}


def test_evcc_egress_is_dns_mosquitto_the_wall_charger_and_https():
    (evcc,) = [d for d in yaml.safe_load_all(POLICY.read_text()) if d["metadata"]["name"] == "evcc"]
    egress = evcc["spec"]["egress"]
    endpoints = [r["toEndpoints"][0]["matchLabels"] for r in egress if "toEndpoints" in r]
    assert endpoints == [DNS, MOSQUITTO]
    (mq,) = [r for r in egress if r.get("toEndpoints", [{}])[0].get("matchLabels") == MOSQUITTO]
    assert mq["toPorts"] == [{"ports": [{"port": "1883", "protocol": "TCP"}]}]
    cidrs = [r for r in egress if "toCIDR" in r]
    (charger,) = cidrs
    (cidr,) = charger["toCIDR"]
    assert cidr.startswith("192.168.1.") and cidr.endswith("/32")
    assert charger["toPorts"] == [{"ports": [{"port": "80", "protocol": "TCP"}]}]
    (public,) = [r for r in egress if "toCIDRSet" in r]
    assert public == {"toCIDRSet": [{"cidr": "0.0.0.0/0", "except": PRIVATE}], "toPorts": HTTPS}
    assert all(set(r) <= {"toEndpoints", "toCIDR", "toCIDRSet", "toPorts"} for r in egress)
