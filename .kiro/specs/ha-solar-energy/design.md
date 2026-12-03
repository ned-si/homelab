# Design: ha-solar-energy

## Overview

Two devices on the home Wi-Fi bring the energy data to Home Assistant.
The **solar bridge**, an original ESP32 near the solar inverter, reads
the inverter over classic Bluetooth with a community ESPHome component;
Home Assistant's core `esphome` integration connects to its encrypted
native API on TCP 6053. The **grid reader**, a ready-made P1 reader with
a local API, plugs into the utility smart meter's DSMR P1 customer
interface; the reader's core Home Assistant integration polls its local
API (v2 over HTTPS with a token, or v1 over HTTP) every 5 seconds. Home
Assistant stays a normal pod and reaches both by fixed address through
`toCIDR` egress rules in the existing `home-assistant`
CiliumNetworkPolicy. The solar bridge's firmware is code in `esphome/`,
built and flashed from the operator's Mac by `scripts/esphome.sh`; its
vendor-specific part lives only inside the SOPS-encrypted build secrets,
and the grid reader's brand and integration name stay out of git, so the
public repo names no device. The Energy dashboard's configuration comes
from git and is written over `/config/.storage/energy` on every start.
The recorder and its backups already cover the data. Two `action:
review` alerts and two solar recording rules complete it. What needs
hardware or the operator is in two `blocked` issues.

Until task 5 (2026-12-03) the grid reader was a second ESPHome board
wired to the interface; the operator replaced it with the ready-made
reader ([The meter path](#the-meter-path)).

```mermaid
flowchart LR
  inv[Solar inverter] -- classic Bluetooth --> sb[Solar bridge .21, ESPHome]
  meter[Utility smart meter] -- DSMR P1, RJ12 --> gr[Grid reader, DHCP reservation]
  ha[Home Assistant pod, namespace home] -- "native API, TCP 6053, encrypted\nCilium toCIDR /32" --> sb
  ha -- "local API, TCP 443 (v2) or 80 (v1)\nCilium toCIDR /32" --> gr
  ha --> pg[(recorder: home-assistant-postgresql)]
  prom[Prometheus] -- /api/prometheus --> ha
  prom --> rules[home-energy rules: 2 review alerts, 2 solar recording rules]
  mac[Operator's Mac: scripts/esphome.sh] -- "USB first, then OTA 3232" --> sb
  app[Vendor's phone app] -. "once: Wi-Fi onboarding, local API switch" .-> gr
```

Stack, fixed by this design: ESPHome (the Python package, pinned with
hashes in `esphome/requirements.txt`) on an original ESP32 board
(`esp32dev`, ESP-IDF framework); the community classic-Bluetooth inverter
component pinned by full commit SHA; a ready-made P1 reader with its
vendor firmware; Home Assistant's core `esphome` integration and the
reader's core integration in the existing
`ghcr.io/home-assistant/home-assistant:2026.11.3` image; Cilium
`CiliumNetworkPolicy`; SOPS with the repo's age key; a PrometheusRule with
promtool tests; pytest; bash; uv on the Mac.

## Findings

From the investigation of 2026-12-01 (read-only; device details in the
operator's local inventory file):

| Item | Finding |
| --- | --- |
| Home Assistant | 2026.11.3, container install (no Supervisor, so no add-ons), no host network, USB or Bluetooth. Integrations set up: the lights' bridge and the onboarding defaults; no `esphome`, `mqtt` or `dsmr` entry; `.storage/energy` does not exist |
| Custom integrations | No HACS; the `custom-components` init container installs pinned releases. Not needed here: both energy readers use core integrations |
| Inverter on the LAN | Not on the network: no vendor MAC in 30 days of ARP data (`lan_device_present`), no answer to the vendor's discovery broadcast, nor at its link-local fallback address, no mDNS service. Its datasheet lists Bluetooth as standard and a network module as a retrofit |
| Bluetooth proxy | Home Assistant's ESPHome `bluetooth_proxy` relays Bluetooth Low Energy only; the inverter speaks classic Bluetooth (serial profile), so a proxy cannot reach it |
| Meter | DSMR P1 customer interface on RJ12, off by default, enabled remotely by the utility. Most likely plain DSMR 5 text at 115200 baud; some utilities encrypt or send binary HDLC/DLMS, which only the utility can confirm. The interface powers a small reader |
| Utility's answer (2026-12-03) | The interface is on, free of charge, plain DSMR text, unencrypted, no key. Which register is HT and which BT: not said |
| Ready-made reader (2026-12-03) | Wi-Fi 2.4 GHz, powered by the interface, set up once in the vendor's phone app. Local API v1 (HTTP 80, no authentication, a switch in the app) and, on recent firmware, v2 (HTTPS 443, a token granted by pressing the reader's button). No static address setting: a DHCP reservation gives it a fixed one. Its core Home Assistant integration polls every 5 seconds and prefers v2; it exposes a `Cloud connection` switch |
| Integration entities (Home Assistant 2026.11) | Entity IDs come from the device name and the English entity names: `Power` (net, negative while exporting), `Energy import`, `Energy export`, `Energy import tariff 1`, `2`, and the same for export (only when the meter sends both tariffs; an export counter at 0 at setup is disabled), `Tariff`, `Wi-Fi SSID` (diagnostic), per-phase power, voltage and current. While the reader is unreachable every entity is `unavailable`; while the meter sends nothing the readings are `unknown`, but the Wi-Fi SSID, from the reader itself, stays available |
| Router | DHCP pool `.50`-`.199`; it cannot reserve outside its pool ([docs/networking.md](../../../docs/networking.md)). The access points have no DHCP |
| Network policy | `home` is enforced both ways; `home-assistant` egress allows DNS, its Postgres, Mosquitto 1883 and `world:443`. A LAN device on another port needs a `toCIDR` rule |
| Addresses | No ARP answer in `192.168.1.0`-`.49` in 30 days except the router and the API VIP; `.20` is the Zigbee Pi's (not seen) |
| Recorder | CNPG `home-assistant-postgresql`, `purge_keep_days: 30`, long-term statistics kept for ever, WAL and base backups, nightly dump; nothing new needed |
| Metrics | The `prometheus:` filter exports `sensor` and `binary_sensor`; `hass_entity_available`, `hass_binary_sensor_state`, `hass_sensor_power_w`, `hass_sensor_energy_kwh` exist |
| ESPHome status sensor | ESPHome's status sensor stays available; its state is the connection (`off` while the board is offline), so `hass_binary_sensor_state`, not `hass_entity_available`, tells whether a board is online |

## The inverter path

| Option | How | Verdict |
| --- | --- | --- |
| **A. Solar bridge** (chosen) | Original ESP32 within Bluetooth range of the inverter and Wi-Fi range of an access point, ESPHome with the community classic-Bluetooth component (beta; tested by its author on a sibling model with the same protocol), native API to Home Assistant | Local, no new protocol on the cluster side, the board costs about CHF 12-16, no electrician |
| B. Linux board with a Bluetooth tool publishing to MQTT | A small Linux computer near the inverter | Proven, but needs Mosquitto exposed on the LAN (a LoadBalancer address, a user, an ingress rule) and an unmanaged Linux host |
| C. ESP32 Arduino firmware publishing to MQTT | As A, over MQTT | Same MQTT exposure as B; A is cleaner |
| D. The vendor's network module | Fitted inside the inverter by an electrician, Ethernet to a switch, a community Home Assistant integration over the vendor's UDP protocol | The most robust, about EUR 100-145 plus the electrician; the fallback if A fails ([below](#fallback-for-the-inverter)) |
| E. Host network or a Bluetooth adapter on a node | The pod or a node talks Bluetooth | Not possible: the nodes are in the rack, far from the inverter, and `hostNetwork` buys only discovery ([docs/home-automation.md](../../../docs/home-automation.md#why-it-is-like-this)) |

A wins because it adds nothing to the cluster's attack surface beyond one
encrypted TCP port on one LAN address, and it is the cheapest to try. Its
risk is the component's beta state on this model; the 7-day trial in the
solar hardware issue (acceptance criterion 12) decides whether D is
needed.

### Fallback for the inverter

If the solar bridge fails its trial (more than 10 Bluetooth reconnects a
day, or production missing on clear days), the solar hardware issue
records the result and a new `type/spec` issue covers D: the network
module (purchase and electrician), a cable to a switch, the community
integration installed by the `custom-components` init container, a fixed
address and a `toCIDR` rule on the vendor's UDP port. The solar bridge's
entities are then replaced, so the energy store and the rules change in
that spec.

## The meter path

| Option | Verdict |
| --- | --- |
| **A ready-made P1 reader with a local API and a core Home Assistant integration** (chosen, operator, 2026-12-03) | Plug and play: no soldering, no USB flash (the operator's Mac cannot flash over USB), probably cheaper all in than the board, the parts and the cable. Home Assistant polls it locally. Costs: the vendor's app once for the Wi-Fi onboarding and the local API switch, and vendor firmware on the LAN |
| ESP32 with ESPHome `dsmr`, wired to the interface (tasks 1-4) | Native API, no vendor firmware or app; but wiring, a resistor and a capacitor, and a first flash over USB. Removed by task 5 |
| A ready-made reader whose stock firmware publishes over MQTT, or one reflashed with ESPHome | MQTT needs Mosquitto on the LAN; reflashing needs the USB flash this choice avoids |
| A Zigbee reader | Reported not to work with this meter type |

The meter sends a telegram every second. The reader checks and parses
them and serves the latest values on its local API; the integration polls
every 5 seconds. Home Assistant uses v2 (HTTPS, a per-client token) when
the reader's firmware offers it: setting it up asks for a press of the
reader's button within 5 minutes. v1 (plain HTTP, no authentication, read
by anything on the LAN) only if v2 is missing; it needs the app's `Local
API` switch, which the operator turns on anyway so either works.

## Reaching the boards from the cluster

Home Assistant connects out to each reader; nothing on the LAN connects
in. The pod's traffic leaves with its node's address, which is on the
readers' subnet, so they need no route back. The egress rules in
`infrastructure/network-policies/70-home.yaml`, appended to
`home-assistant`'s `egress` after the Mosquitto rule (task 2 had `.22`
in the first; task 5 removed it):

```yaml
    # ESPHome native API of the solar bridge (esphome/, docs/home-automation.md#energy),
    # its fixed address set in its firmware.
    - toCIDR:
        - 192.168.1.21/32
      toPorts:
        - ports:
            - port: "6053"
              protocol: TCP
    # The grid reader's local API (docs/runbooks/grid-reader.md): v2 on 443, v1 on 80,
    # at the address the router reserves for it.
    - toCIDR:
        - 192.168.1.<reader>/32
      toPorts:
        - ports:
            - port: "80"
              protocol: TCP
            - port: "443"
              protocol: TCP
```

The second rule lands with the reserved address, in the go-live PR of
the grid hardware issue; until then Home Assistant cannot reach the
reader on 80 (`world:443` already matches LAN hosts, #2007, but the
explicit rule stays correct if that is fixed).

The file's header gets one sentence after "by address on their own
ports (docs/home-automation.md).", replacing "None is set up yet:" (the
discovery note that follows starts "Before the egress flip"): "The
energy boards (`192.168.1.21`-`.22`, TCP 6053) are the first LAN devices
in `home-assistant`'s egress." `90-enforcement.yaml` is unchanged (`home`
is already enforced). No ingress rule, no LoadBalancer, no Mosquitto
change. The rule is harmless before the boards exist: nothing answers on
those addresses.

Addresses: `192.168.1.21` (solar bridge), in the device range
`192.168.1.21`-`.49` of home-automation (outside the DHCP pool
`.50`-`.199`), set in the firmware's `wifi.manual_ip`. The solar hardware
issue pings it from the Mac before the first flash; an answer means the
address is taken, and the issue picks the next free one in a PR that
changes the firmware, the rule and the tests together. The grid reader
has no static address setting, and the router cannot reserve outside its
pool, so it gets a DHCP reservation inside the pool, on the router (the
access points have no DHCP). If the router offers no reservation, the
reader keeps its lease while it stays powered; an address change shows
as `EnergyReaderDown{reader="grid"}`, and the runbook moves the rule and
the integration entry to the new address.

## What stays out of git

The repo is public: brands, models, counts and rooms stay out. Standard
protocols (DSMR P1, classic Bluetooth, ESPHome) are fine; the inverter's
community component is not, because its repository and YAML keys name
the vendor. Nor is the grid reader's integration, whose name is the
vendor's: docs say "the reader's core integration", and the operator's
local inventory names it. Its entity names (`Power`, `Energy import
tariff 1`) are generic and appear in git. So the inverter package (the `external_components` source
pinned by SHA and the component's sensor block) is one block string in
the build secrets, key `stringData.inverter.yaml`, written to disk only
inside `scripts/esphome.sh`'s temporary directory. The rest of the
firmware is plain and reviewable. This follows the Frigate config of
home-automation (Requirement 13.2): a whole document as one encrypted
value.

`esphome/ci/inverter-stub.yaml` stands in for the package in CI and in
the tests: template entities with the same names, units and classes, no
vendor component. `scripts/esphome.sh` fails a build when the real
package's entity names differ from the stub's, so the energy store and
the rules always match what the board publishes.

## Firmware

### Files

| Path | Holds |
| --- | --- |
| `esphome/common.yaml` | The package the solar bridge includes ([below](#commonyaml)) |
| `esphome/solar-bridge.yaml` | The solar bridge ([below](#solar-bridgeyaml)) |
| `esphome/ci/inverter-stub.yaml` | The stand-in for the inverter package |
| `esphome/requirements.in` | `esphome==<latest stable at task 1>` |
| `esphome/requirements.txt` | Its lock, from `uv pip compile --universal --generate-hashes --python-version 3.13 esphome/requirements.in -o esphome/requirements.txt` (the command in its header) |
| `esphome/secrets/esphome.sops.yaml` | The build secrets ([below](#build-secrets)) |
| `esphome/secrets/esphome.sops.yaml.example` | Their template, placeholders only |
| `scripts/esphome.sh` | Validate, build, flash, logs, key ([below](#build-script)) |
| `scripts/ci/esphome-check.sh` | The `esphome` CI job ([below](#ci)) |
| `tests/test_esphome.py` | Firmware rules ([Testing](#testing)) |

### common.yaml

```yaml
# Shared by the energy boards (docs/home-automation.md#energy). No web UI,
# no fallback hotspot, no mDNS, no internet client: Home Assistant connects
# to the native API by address. !secret values come from the build secrets.
esphome:
  name: ${name}
  friendly_name: ${friendly_name}

esp32:
  board: esp32dev
  framework:
    type: esp-idf

wifi:
  ssid: !secret wifi_ssid
  password: !secret wifi_password
  manual_ip:
    static_ip: ${address}
    gateway: 0.0.0.0
    subnet: 255.255.255.0

mdns:
  disabled: true

logger:
  level: INFO

binary_sensor:
  - platform: status
    name: Statut

sensor:
  - platform: wifi_signal
    name: Signal Wi-Fi
    update_interval: 60s
    entity_category: diagnostic
```

ESPHome requires a `gateway` key; it is set to 0.0.0.0 so the board has
no route off the subnet (home-automation design, Device addresses), and
no `dns1` or `dns2` is set. Home Assistant's traffic leaves with a node
address and the Mac flashes from the same subnet, so neither needs a
route. If ESPHome rejects 0.0.0.0, the value is the board's own address,
`gateway: ${address}`. `api` and
`ota` are in each board's file, because ESPHome does not resolve
substitutions inside `!secret`, and passing a secret through a
substitution would print it unmasked in `esphome config`.

### solar-bridge.yaml

```yaml
# The solar bridge: reads the solar inverter over classic Bluetooth (only
# the original ESP32 has it). The inverter package is in the build secrets
# (key inverter.yaml); scripts/esphome.sh writes it next to this file.
substitutions:
  name: solar-bridge
  friendly_name: Solaire
  address: 192.168.1.21

packages:
  common: !include common.yaml
  inverter: !include inverter.yaml

api:
  encryption:
    key: !secret solar_bridge_api_key

ota:
  - platform: esphome
    password: !secret solar_bridge_ota_password
```

The inverter package, in the build secrets:

- `external_components`: the component's git repository, `ref:` the full
  SHA of its latest commit at task 1 (the component has no releases; the
  SHA stays out of git too, since it identifies the repository),
  `components:` its one component, `refresh: never`.
- The component's sensor block: `update_interval: 30s`, the inverter's
  Bluetooth address and user password from `!secret
  inverter_bluetooth_address` and `!secret inverter_password`, the
  component's default inter-request delay, night mode on (its default:
  disconnect after sunset plus 30 minutes, reconnect at sunrise, from
  Home Assistant's `zone.home`), and only the entities of
  [Entities](#entities) with their names and filters. No `button`, no
  clock sync, no per-phase or per-string values, no serial number. If
  the component needs a clock, the only allowed source is `time: -
  platform: homeassistant`, never `sntp` (Requirement 3.5).
- Filters: power `range` 0-20000 W (out of range dropped); total
  production a lambda that drops 0 and any value below the last one since
  boot:

  ```yaml
  filters:
    - lambda: |-
        static float last = 0;
        if (x <= 0 || x < last) return {};
        last = x;
        return x;
  ```

### grid-reader.yaml (tasks 1-4, removed by task 5)

Kept as the record of the hand-wired option; task 5 deletes the file and
its build secrets ([The grid reader](#the-grid-reader)).

```yaml
# The grid reader: DSMR P1 telegrams from the utility smart meter's customer
# interface (docs/runbooks/esphome-devices.md#wiring-the-grid-reader).
substitutions:
  name: grid-reader
  friendly_name: Réseau
  address: 192.168.1.22

packages:
  common: !include common.yaml

api:
  encryption:
    key: !secret grid_reader_api_key

ota:
  - platform: esphome
    password: !secret grid_reader_ota_password

# The data line is open collector: inverted, with a 1 kOhm pull-up to 3.3 V.
# GPIO25 is free on WROOM and WROVER modules (GPIO16/17 drive WROVER's PSRAM).
uart:
  id: p1
  rx_pin:
    number: GPIO25
    inverted: true
  baud_rate: 115200
  rx_buffer_size: 3000

# Telegrams can carry relayed sub-meter readings: room for long ones.
dsmr:
  uart_id: p1
  max_telegram_length: 3000

sensor:
  - platform: dsmr
    power_delivered:
      id: import_w
      name: Puissance soutirée
      unit_of_measurement: W
      accuracy_decimals: 0
      filters:
        - multiply: 1000
        - clamp: {min_value: 0, max_value: 50000, ignore_out_of_range: true}
        - throttle_average: 10s
    power_returned:
      id: export_w
      name: Puissance injectée
      # same unit, accuracy and filters as power_delivered
    energy_delivered_tariff1:
      id: import_t1
      name: Soutirage tarif 1
      filters: [throttle: 60s]
    energy_delivered_tariff2:
      id: import_t2
      name: Soutirage tarif 2
      filters: [throttle: 60s]
    energy_returned_tariff1:
      id: export_t1
      name: Injection tarif 1
      filters: [throttle: 60s]
    energy_returned_tariff2:
      id: export_t2
      name: Injection tarif 2
      filters: [throttle: 60s]
  - platform: template
    name: Puissance
    unit_of_measurement: W
    device_class: power
    state_class: measurement
    accuracy_decimals: 0
    update_interval: 10s
    lambda: |-
      if (std::isnan(id(import_w).state) || std::isnan(id(export_w).state)) return {};
      return id(import_w).state - id(export_w).state;
  - platform: template
    name: Soutirage total
    unit_of_measurement: kWh
    device_class: energy
    state_class: total_increasing
    accuracy_decimals: 3
    update_interval: 60s
    lambda: |-
      if (std::isnan(id(import_t1).state) || std::isnan(id(import_t2).state)) return {};
      return id(import_t1).state + id(import_t2).state;
  - platform: template
    name: Injection total
    # the same with export_t1 and export_t2
```

The implementer writes out the two "same as" blocks in full. The tariff
entities say "tarif 1" and "tarif 2", not high and low tariff: which
counter is which is the utility's convention, recorded in the grid
hardware issue; renaming them is a later PR. If the utility encrypts the
telegrams, the grid hardware issue adds `decryption_key: !secret
grid_reader_decryption_key` under `dsmr:` and the key to the build
secrets (Requirement 2.3).

### The grid reader

No firmware of ours: the reader runs its vendor's. Setup, once (grid
hardware issue): the operator onboards it in the vendor's app (2.4 GHz
Wi-Fi), turns on `Local API` for it in the app's settings, and reserves
its address on the router. Then, in Home Assistant: Settings, Devices
and services, Add integration, the reader's integration, the reserved
address; if Home Assistant asks for it, someone at the meter presses the
reader's button for 2 seconds within 5 minutes (v2). Then:

- Rename the device `Réseau` (device page, the pencil) and accept the
  offer to rename its entity IDs: `sensor.p1_meter_power` becomes
  `sensor.reseau_power`, and so on. The entity names stay the
  integration's, shown in French by Home Assistant.
- Enable any disabled per-tariff export counter (one at 0 kWh at setup).
- Switch off `Cloud connection` on the device page (Requirement 2.3).
- Read `sensor.reseau_tariff` on a weekday at noon: that tariff is HT;
  a PR names the two grid sources `Tarif HT` and `Tarif BT`
  (`name` key of the energy store).

`configuration.yaml` excludes from the recorder what the Energy
dashboard does not read and that changes every poll:

```yaml
recorder:
  # The grid reader polls every 5 s: its per-phase values and its two
  # totals (the per-tariff counters carry the same energy) are not
  # recorded (spec ha-solar-energy, R5.3). Prometheus still reads them.
  exclude:
    entity_globs:
      - sensor.reseau_*_phase_*
    entities:
      - sensor.reseau_energy_import
      - sensor.reseau_energy_export
```

### Entities

Home Assistant derives each entity ID from the device name and the
entity name (lowercase, accents dropped, other characters to `_`).
`tests/test_home_energy.py` computes the IDs the same way for the solar
bridge, and holds the grid reader's IDs as a list (they come from the
integration, after the rename), so the energy store, the rules and the
firmware cannot drift apart.

| Board | Name | Entity ID | Unit, class | Rate |
| --- | --- | --- | --- | --- |
| Solaire | Puissance | `sensor.solaire_puissance` | W, power, measurement | 30 s, daytime |
| Solaire | Production du jour | `sensor.solaire_production_du_jour` | kWh, energy, total_increasing | 30 s, daytime |
| Solaire | Production totale | `sensor.solaire_production_totale` | kWh, energy, total_increasing | 30 s, daytime |
| Solaire | État | `sensor.solaire_etat` | text | on change |
| Solaire | Connexion Bluetooth | `sensor.solaire_connexion_bluetooth` | text, diagnostic | on change |
| Solaire | Signal Bluetooth | `sensor.solaire_signal_bluetooth` | dBm, diagnostic | 30 s |
| Solaire | Statut | `binary_sensor.solaire_statut` | connectivity | on change |
| Solaire | Signal Wi-Fi | `sensor.solaire_signal_wi_fi` | dBm, diagnostic | 60 s |
| Réseau | Power | `sensor.reseau_power` | W, import minus export | 5 s |
| Réseau | Energy import tariff 1, tariff 2 | `sensor.reseau_energy_import_tariff_1`, `_2` | kWh, energy, total_increasing | 5 s |
| Réseau | Energy export tariff 1, tariff 2 | `sensor.reseau_energy_export_tariff_1`, `_2` | kWh, energy, total_increasing | 5 s |
| Réseau | Energy import, Energy export | `sensor.reseau_energy_import`, `sensor.reseau_energy_export` | kWh, totals, not recorded | 5 s |
| Réseau | Tariff | `sensor.reseau_tariff` | enum, the active register | 5 s |
| Réseau | Wi-Fi SSID | `sensor.reseau_wi_fi_ssid` | text, diagnostic: the reader is reachable | 5 s |

The grid rows are the integration's (Home Assistant 2026.11) after the
rename to `Réseau`; tasks 1-4 had firmware entities with French names
(`sensor.reseau_puissance`, `_soutirage_total`, ...), never live.

If Home Assistant registers an entity under another ID (a name collision,
a naming change in a release), the live check of the hardware issue
catches it (`hass_entity_available` has no such entity) and a PR renames
the firmware entity or follows the new ID in the energy store, the rules,
the recorder exclusion and the test's mapping.

### Build secrets

`esphome/secrets/esphome.sops.yaml` is Secret-shaped so the repo's
generic SOPS rule (`encrypted_regex: ^(data|stringData)$`) encrypts it;
it is never applied to the cluster and no `secret-generator.yaml` lists
it.

```yaml
# Build secrets of the energy boards (esphome/, docs/runbooks/esphome-devices.md).
# Never applied to the cluster. Edit: task secrets:edit -- esphome/secrets/esphome.sops.yaml
apiVersion: v1
kind: Secret
metadata:
  name: esphome-build
stringData:
  secrets.yaml: |
    wifi_ssid: <2.4 GHz Wi-Fi name>
    wifi_password: <its password>
    solar_bridge_api_key: <openssl rand -base64 32>
    solar_bridge_ota_password: <openssl rand -hex 16>
    inverter_bluetooth_address: <XX:XX:XX:XX:XX:XX, on the inverter's type label>
    inverter_password: <the inverter's user password>
  inverter.yaml: |
    <the inverter package, design.md#solar-bridgeyaml>
```

That is the `.example` (task 5 removed the grid reader's two keys from
it and from the sealed file). Task 1 seals the real file with the keys
and passwords generated (never printed) and the inverter package
written in full; the Wi-Fi and inverter values stay `<placeholders>`
until the operator fills them with `task secrets:edit` (hardware issues).
`ci/secret-rotation.tsv` gets the row `esphome/secrets/esphome.sops.yaml
credential <date>`. Rotating a key: a new value, a reflash over OTA with
the old OTA password still on the board, then the new API key in Home
Assistant (runbook).

### Build script

`scripts/esphome.sh <command> <board> [--device <serial port or address>]`,
board `solar-bridge` (and `grid-reader` until task 5):

| Command | Does |
| --- | --- |
| `config` | Validates the board's configuration and runs the guards |
| `compile` | `config`, then builds the firmware |
| `upload` | `compile`, then flashes: over USB with `--device /dev/cu.<port>`, otherwise OTA to the board's address |
| `logs` | Streams the board's log over the native API |
| `key` | Copies the board's API key to the clipboard (`pbcopy`), prints only `copied the <board> API key` |

Steps, in order:

1. Tools: `yq`, and `uv` or `python3` 3.11 or later, always; `sops` only
   when the command decrypts (not under `ESPHOME_STUB=1`); `pbcopy` only
   for `key`. Missing: exit 2 with the tool's name.
2. ESPHome: a virtualenv in `${XDG_CACHE_HOME:-$HOME/.cache}/homelab-esphome/<sha256 of requirements.txt>`,
   created when missing with `uv venv --python 3.13` (or `python3 -m
   venv`) and `pip install --require-hashes -r esphome/requirements.txt`.
3. A private working directory: `mktemp -d`, `chmod 700`, removed by a
   `trap` on `EXIT INT TERM`. ESPHome's build directory is inside it, so
   no generated source with secrets survives; PlatformIO's toolchain
   cache in `~/.platformio` holds no secret.
4. Secrets: `. scripts/lib/sops-age.sh && sops_age_env`, then `sops -d
   --extract '["stringData"]["secrets.yaml"]'` and `'["stringData"]["inverter.yaml"]'`
   into the directory. With `ESPHOME_STUB=1` (CI and tests) it skips SOPS,
   generates random values in the right formats and copies
   `esphome/ci/inverter-stub.yaml` as `inverter.yaml`. With
   `ESPHOME_STUB=secrets` (the Mac, before the operator's values exist) it
   generates the secrets but decrypts the real inverter package, so the
   vendor component can be compiled early. `upload` and `logs` refuse to
   run under either stub mode (exit 2).
5. Validation of every secret ([Validation](#validation)). A value that
   is still a `<placeholder>` fails `compile`, `upload` and `logs`; for
   `config` it is replaced, in the working directory only, by a generated
   value of the right format, with the notice `placeholder <key>: stub
   value used`, so the configuration can be checked before the operator
   has filled the Wi-Fi and inverter values.
6. Copy `esphome/*.yaml`, then `esphome config <dir>/<board>.yaml` into a
   file (ESPHome masks `!secret` values unless `--show-secrets`).
7. Guards on that output, with `yq`: the solar bridge has no `button`,
   `switch`, `number` or `select`; the set of entity names (`sensor`,
   `text_sensor`, `binary_sensor`) equals the one from the same run with
   the stub. Either failing: exit 1 naming the guard.
8. The command (`esphome compile`, `esphome upload --device`, `esphome
   logs --device <address>`).

### CI

`scripts/ci/esphome-check.sh [--all]` copies the shape of
`scripts/ci/jamulus-check.sh`: without `--all` it writes `checked=false`
and exits 0 unless `${ESPHOME_BASE:-HEAD^1}..HEAD` touches `esphome/`,
`scripts/esphome.sh` or `scripts/ci/esphome-check.sh`; otherwise it runs
`ESPHOME_STUB=1 scripts/esphome.sh config solar-bridge` (and the same for
`grid-reader` until task 5). `ci.yaml` gets a job `esphome` like `jamulus`
(ubuntu-26.04, 15 minutes, `contents: read`, checkout with `fetch-depth:
2`), added to the `ci` job's `needs` and loop. `esphome config` does not
compile, so CI needs no toolchain; compiling happens on the Mac before
each flash.

Renovate: `'pip-compile'` added to `enabledManagers`, with
`'pip-compile': { managerFilePatterns: ['/^esphome/requirements\\.txt$/'] }`
so it reruns the header's `uv pip compile` command, and a package rule
`matchManagers: ['pip_requirements'], matchFileNames: ['esphome/requirements.txt'], enabled: false`
so the file has one owner. An ESPHome update automerges on a green `ci`
(which validates the solar bridge). It changes no board: a board runs the
firmware of its last flash until someone runs `upload` (runbook). The
inverter component's SHA is inside the build secrets, invisible to
Renovate; the runbook says how to move it.

## Home Assistant

### Energy dashboard

`apps/home/config/energy-store.json`, in the format of Home Assistant
2026.11's energy store (`homeassistant/components/energy/data.py`:
storage version 1, minor version 3, one unified grid source per
import/export pair, a power sensor in at most one of them, an optional
`name`). Since task 5: one grid source per tariff, the net power on the
first:

```json
{
  "version": 1,
  "minor_version": 3,
  "key": "energy",
  "data": {
    "energy_sources": [
      {
        "type": "solar",
        "stat_energy_from": "sensor.solaire_production_totale",
        "stat_rate": "sensor.solaire_puissance",
        "config_entry_solar_forecast": null
      },
      {
        "type": "grid",
        "name": "Tarif 1",
        "stat_energy_from": "sensor.reseau_energy_import_tariff_1",
        "stat_energy_to": "sensor.reseau_energy_export_tariff_1",
        "stat_rate": "sensor.reseau_power",
        "stat_cost": null,
        "entity_energy_price": null,
        "number_energy_price": null,
        "stat_compensation": null,
        "entity_energy_price_export": null,
        "number_energy_price_export": null,
        "cost_adjustment_day": 0
      },
      {
        "type": "grid",
        "name": "Tarif 2",
        "stat_energy_from": "sensor.reseau_energy_import_tariff_2",
        "stat_energy_to": "sensor.reseau_energy_export_tariff_2",
        "stat_cost": null,
        "entity_energy_price": null,
        "number_energy_price": null,
        "stat_compensation": null,
        "entity_energy_price_export": null,
        "number_energy_price_export": null,
        "cost_adjustment_day": 0
      }
    ],
    "device_consumption": []
  }
}
```

- `apps/home/kustomization.yaml`: `energy-store.json=config/energy-store.json`
  in the `home-assistant-config` generator (the hash suffix restarts the
  pod when it changes).
- `apps/home/home-assistant.yaml`, `config` init container: `cp
  /git/energy-store.json /config/.storage/energy` after the `http` copy;
  the log line becomes `ok: configuration.yaml, .storage/http and
  .storage/energy from git`; the container's comment says the Energy
  dashboard is set in git, and an edit in the UI is lost at the next
  start.
- If the reader exposes no per-tariff counters (a meter with one
  register), the go-live PR replaces the two grid sources with one on
  `sensor.reseau_energy_import` and `_export` and drops them from the
  recorder exclusion.
- Before the readers exist, the Energy dashboard shows a warning per
  source (no statistics yet). Nobody uses it yet; it clears when the
  entities report.
- A later Home Assistant release with a newer store minor version
  migrates the file in memory on every start, so the file keeps working.
  The test pins version 1, minor 3; moving to a newer minor is a PR that
  updates the file and the test together.

### Recorder and backups

Nothing changes. States go to `home-assistant-postgresql` and are purged
after 30 days; hourly long-term statistics, which the Energy dashboard
reads, are kept for ever. WAL archiving and the daily base backup (Barman
Cloud to S3), the nightly `pg_dump` and the config volume in restic
`home/configs` cover both; the energy store is also in git.

Rows a day, from the rates in [Entities](#entities) (Home Assistant
writes a row only when the value changes): grid power every 5 s
(17,280); the active import counter at most once a poll while importing
and the active export counter while exporting, at most 17,280 together;
the tariff and the SSID a few; solar, four numeric about every 30 s over
16 hours of daylight in June (7,680); its Wi-Fi signal every 60 s
(1,440). About 43,700 rows a day at most, under the 60,000 of
Requirement 5.3, because the totals and the per-phase entities are not
recorded ([The grid reader](#the-grid-reader)); recording them would add
up to 17,280 for the totals and 17,280 per per-phase entity.

## Alerts and recording rules

`platform/kube-prometheus-stack/routes/home-energy.yaml`, PrometheusRule
`homelab-home-energy` in `monitoring`, listed in the routes
`kustomization.yaml` after `jamulus-alerts.yaml`:

```yaml
groups:
  - name: homelab.home-energy.recording
    rules:
      # The only house values the public dashboard may read (spec ha-solar-energy, R9).
      - record: home:solar_power_watts:max
        expr: max(hass_sensor_power_w{entity="sensor.solaire_puissance"})
      - record: home:solar_energy_today_kwh:max
        expr: max(hass_sensor_energy_kwh{entity="sensor.solaire_production_du_jour"})
  - name: homelab.home-energy
    rules:
      - alert: EnergyReaderDown
        expr: hass_binary_sensor_state{entity="binary_sensor.solaire_statut"} == 0
        for: 1h
        labels: {severity: warning, action: review, reader: solar}
      - alert: EnergyReaderDown
        expr: hass_entity_available{entity="sensor.reseau_wi_fi_ssid"} == 0
        for: 1h
        labels: {severity: warning, action: review, reader: grid}
      - alert: EnergyReadingsMissing
        expr: |
          (
            max_over_time(hass_sensor_power_w{entity="sensor.solaire_puissance"}[2d]) <= 0
            or on () absent_over_time(hass_sensor_power_w{entity="sensor.solaire_puissance"}[2d])
          )
          and on () hass_binary_sensor_state{entity="binary_sensor.solaire_statut"} == 1
          and on () count_over_time(hass_binary_sensor_state{entity="binary_sensor.solaire_statut"}[1h] offset 2d) > 0
        for: 10m
        labels: {severity: warning, action: review, reader: solar}
      - alert: EnergyReadingsMissing
        expr: |
          absent_over_time(hass_sensor_power_w{entity="sensor.reseau_power"}[1h])
          and on () hass_entity_available{entity="sensor.reseau_wi_fi_ssid"} == 1
        for: 10m
        labels: {severity: warning, action: review, reader: grid}
```

Each alert has `runbook_url`, `summary` and `description` annotations as
in `arr-alerts.yaml`; the summaries name the reader ("the solar bridge",
"the grid reader"). The grid rules read the reader's entities since task
5: the Wi-Fi SSID comes from the reader itself, so it is `unavailable`
only while Home Assistant cannot reach the reader (Home Assistant's
exporter sets `hass_entity_available` to 0 for both `unavailable` and
`unknown`, and drops the value series), while the power goes `unknown`
when the meter sends nothing.

- Nothing pages: a dead board loses data, not power, and days of delay
  cost nothing a person can act on now ([docs/sre.md](../../../docs/sre.md#paging)).
- Silent before the readers exist: every expression needs a reader's
  status series (the solar bridge's `hass_binary_sensor_state`, the grid
  reader's `hass_entity_available` for its SSID), which appears only when
  the reader is added to Home Assistant. A reader offline has its status
  at 0, so only `EnergyReaderDown` fires, not the readings alert too. Silent while Home Assistant is down: no `hass_*`
  series at all, and Home Assistant down already pages through its probe.
- `EnergyReadingsMissing{reader="solar"}` covers a broken Bluetooth link
  (no power series for 2 days while the board is online) and an inverter
  that produces nothing (a fault, a tripped breaker): 2 days, because a
  snowy or very dark winter day can stay at 0 W. Night gaps do not
  matter: the window spans days. The `offset 2d` term keeps it silent
  for a board added less than 2 days ago (a board added in the evening
  has no power series until sunrise).
- `EnergyReadingsMissing{reader="grid"}`: the meter sends every second, so
  an hour without grid power while the reader answers means the interface
  was switched off, the reader sits loose in the socket, or the utility
  changed the format or encrypted it.
- `tests/prometheus/home_energy_test.yaml`; `tests/alertmanager/routes.txt`
  lines `null alertname=EnergyReaderDown severity=warning reader=solar`
  and `null alertname=EnergyReadingsMissing severity=warning reader=grid`;
  `docs/runbooks/alerts/EnergyReaderDown.md` and
  `EnergyReadingsMissing.md` with their index rows; a row in the review
  table of `docs/sre.md`: "A home energy board or its readings (no user
  impact; the house runs the same)" | `EnergyReaderDown`,
  `EnergyReadingsMissing`.

## Later hooks

- **Public dashboard**: public-website task 8, in the homelab-dashboard
  collector, reads `home:solar_power_watts:max` and
  `home:solar_energy_today_kwh:max` and nothing else from the house.
  Grid entities have no recording rule; `tests/test_home_energy.py`
  fails if one is added. The collector's own allow-list
  (homelab-dashboard Requirement 2.5) is where "never consumption" is
  enforced for the public page. Night: the solar power series has gaps
  at night while the bridge sleeps; that task decides how the page shows
  them ("A missing solar sensor leaves the solar section out" today).
- **evcc** (home-automation task 17): reads `sensor.solaire_puissance` and
  `sensor.reseau_power` from Home Assistant; grid power every 5 seconds
  meets home-automation Requirement 20.3.
- **Costs**: the per-tariff counters exist, so prices can be added to the
  grid source later (a PR to the energy store).
- **Heat pump**: home-automation, another ESPHome board on its service
  port, the same pattern (an address, the rule, the firmware).

## Error handling

| Operation | Failure | Recoverable? | Caller gets | Logged |
| --- | --- | --- | --- | --- |
| `esphome.sh`, tools | `yq`, `uv`/`python3` missing or too old; `sops` missing when decrypting; `pbcopy` missing for `key` | Yes, install | Exit 2, `missing: <tool>` on stderr | stderr only |
| `esphome.sh`, venv | `pip install --require-hashes` fails (network, hash mismatch) | Yes, rerun; a hash mismatch is a broken lock (regenerate it) | Exit 1, pip's error | stderr |
| `esphome.sh`, decrypt | No age key, MAC mismatch | Yes, `scripts/age-key.sh` | Exit 1, `cannot decrypt esphome/secrets/esphome.sops.yaml` | stderr, no value |
| `esphome.sh`, validation | A placeholder or a bad format | Yes, `task secrets:edit` | Exit 1, `secret <key>: <rule>` | stderr, the key only |
| `esphome.sh`, config | Schema error, or a guard fails | Yes, fix the YAML | Exit 1, ESPHome's error (secrets masked) or the guard's name | stderr |
| `esphome.sh`, compile | Toolchain download, build error (a component change) | Yes; for the inverter component, go back to the last good SHA | Exit 1 | stderr |
| `esphome.sh`, upload OTA | Board offline, wrong OTA password, upload cut | Yes: the board keeps its old firmware; ESPHome safe mode after repeated boot failures still accepts OTA; else USB | Exit 1, ESPHome's error | stderr |
| `esphome.sh`, upload USB | No such port, wrong board | Yes | Exit 1 | stderr |
| `esphome.sh`, any | Interrupted | Yes | Exit 130 | The trap removes the working directory |
| `esphome-check.sh` (CI) | Install or `esphome config` fails | Fix in the PR | Red `esphome` job, so red `ci` | Job log (stub secrets only) |
| `config` init container, energy copy | `cp` fails (volume full or read-only) | Via auto-rollback of the merge, or a fix | Init container exits 1 (`set -e`), pod not Ready, Argo CD degraded, auto-rollback reverts | Kubelet events, the init container log |
| Home Assistant, energy store | Malformed or unknown format | Yes, a PR | Energy dashboard empty or default; the rest of Home Assistant runs | Home Assistant log, `energy` error. The test prevents malformed JSON |
| Home Assistant to a board | Board offline, Wi-Fi loss, wrong key | Yes: the integration retries with backoff; a wrong key needs the key re-entered in the UI | Entities `unavailable`, the status sensor `off`; `EnergyReaderDown` after 1 hour | Home Assistant log, warning |
| Home Assistant to the grid reader | Reader offline, new address, local API switched off, token revoked (reader reset) | Yes: the integration retries; a new address is Reconfigure plus the egress rule; API off or token revoked raise a repair in Home Assistant (switch it on in the app, or press the button) | Entities `unavailable`; `EnergyReaderDown` after 1 hour | Home Assistant log, repairs |
| Solar bridge to inverter | Bluetooth out of range, inverter off at night, the vendor's phone app holding the single Bluetooth link | Yes, the component reconnects; night is expected | Inverter entities unavailable; `EnergyReadingsMissing` after 2 days | Board log, `Connexion Bluetooth` entity |
| Solar bridge, bad reading | 0 or a decrease of the total, power out of range | Yes, dropped | The previous value stays | Not logged (filter) |
| Grid reader, telegrams | Interface off, reader loose, encrypted or binary format | Interface off: the utility. Encryption or binary: a new issue | Readings `unknown`; `EnergyReadingsMissing` after 1 hour | The vendor's app shows the meter status |
| Grid reader, meter replaced | Counters restart lower | Yes, nothing to do | Home Assistant counts a new cycle (`total_increasing`); see the note | None |
| Board | Power loss | Yes, boots and rejoins Wi-Fi | Entities unavailable meanwhile | Home Assistant log |
| Board | No Home Assistant connection for 15 minutes | Yes | The board reboots (ESPHome's `reboot_timeout`) and retries | Board log |

Note on the meter swap: the grid totals have no monotonic filter (the
meter's CRC protects the values), so after a meter swap the lower values
pass at once and Home Assistant counts a new cycle (`total_increasing`).
Only the solar total has the filter; the runbook's meter-swap section
only checks that the Energy dashboard shows no spike.

## Validation

| Input | Where | Rule | On failure |
| --- | --- | --- | --- |
| `wifi_ssid` | Build secrets | Required, 1-32 bytes, not a placeholder | `esphome.sh` exit 1 |
| `wifi_password` | Build secrets | Required, 8-63 characters (WPA2) | exit 1 |
| `<board>_api_key` | Build secrets | Required, base64 of exactly 32 bytes | exit 1 (ESPHome rejects it too) |
| `<board>_ota_password` | Build secrets | Required, 32 hex characters | exit 1 |
| `inverter_bluetooth_address` | Build secrets | Required for the solar bridge, `^([0-9A-F]{2}:){5}[0-9A-F]{2}$` | exit 1 for `solar-bridge` only |
| `inverter_password` | Build secrets | Required for the solar bridge, 1-12 characters (the component's limit) | exit 1 for `solar-bridge` only |
| `inverter.yaml` | Build secrets | Contains `external_components` with a 40-hex `ref:`; entity names equal the stub's | exit 1 |
| `<board>` argument | Command line | `solar-bridge` | exit 2 with usage |
| `--device` | Command line | Optional; `/dev/cu.*` that exists, or an IPv4 address | exit 2 |
| Inverter readings | Firmware | Power 0-20000 W; total above 0 and not decreasing since boot | Dropped |
| DSMR telegrams | The grid reader's firmware | Its own CRC check | Telegram dropped |
| Energy store | `tests/test_home_energy.py` | Valid JSON, version 1 minor 3, key `energy`, one solar and two grid sources with the keys above, IDs from the mapping, none excluded from the recorder | `ci` red |

## Invariants

| Invariant | Enforced by | Why there |
| --- | --- | --- |
| No device brand, model, count or room in git | The encrypted inverter package; `tests/test_esphome.py` (no `external_components` key in any YAML under `esphome/`); review | A denylist test would itself have to name the brands |
| The solar bridge only reads the inverter | Firmware: no `button`, `switch`, `number`, `select` (test on the committed files, guard on the decrypted package) | The firmware is the only code that talks to the inverter |
| The solar bridge makes no outbound connection and offers no UI | Firmware: forbidden components (test) | The LAN is untrusted and there is no VLAN; the device is the only control point |
| Only Home Assistant reaches the readers from the cluster: the bridge on 6053, the grid reader on 80 and 443 | `home-assistant` CiliumNetworkPolicy (test); other `home` pods have no such rule | The namespace is enforced; the rule is the allow-list |
| Board access needs a secret | ESPHome: API encryption key, OTA password | A LAN host can open the port |
| The grid reader sends no readings out | Its `Cloud connection` switch off (go-live check) | Its vendor firmware is the only control; it has no other setting for it |
| The Energy dashboard's statistics exist | No energy store entity in the recorder exclusion (test) | Statistics come from recorded states |
| Energy dashboard = git | The init container's overwrite on every start | Same as `.storage/http` |
| Firmware, reader, energy store and rules agree on entity IDs | `tests/test_home_energy.py` (one mapping), `esphome.sh` guard | Several files, one name list |
| Consumption is never public | No grid recording rule (test); the homelab-dashboard collector's allow-list | The collector is the only public reader |

## Testing

Unit, in `ci`:

- `tests/test_esphome.py`: loads the committed YAML with a loader that
  accepts `!secret` and `!include`; checks the forbidden components on
  the solar bridge and the stub, no write components on the solar bridge and
  the stub, `!secret` for `api.encryption.key` and `ota[].password`, the
  `manual_ip` addresses, `manual_ip.gateway` `0.0.0.0` and no
  `dns1` or `dns2`, `mdns.disabled`, no `ap` under `wifi`, no top-level
  `external_components` key in any `esphome/**/*.yaml` except
  `esphome/secrets/` (prose in docs may name the key), and that the
  `.example` holds only placeholders. One case runs `ESPHOME_STUB=1
  scripts/esphome.sh config solar-bridge` with `sops` removed from `PATH`
  and expects exit 0.
- `tests/test_home_energy.py`: the one mapping of entity names to IDs
  (slug of device and entity name, computed with `unicodedata`), checked
  against the firmware and the stub, plus the grid reader's IDs; the
  energy store's format and IDs, none excluded from the recorder; the
  `home-assistant` policy's ESPHome rule equals the solar bridge's
  address on 6053/TCP, and any other `toCIDR` rule is one `/32` on 80 and
  443/TCP; the PrometheusRule's entity selectors exist in the mapping; no
  recording rule selects a `reseau_` entity.
- `tests/prometheus/home_energy_test.yaml` (promtool): each alert fires
  at its threshold and not before; no series: no alert; nightly zeros
  with daytime power: no solar alert; the solar bridge offline
  (`hass_binary_sensor_state` 0 with `hass_entity_available` 1) or the
  grid reader offline (its SSID `hass_entity_available` 0, no power
  series): `EnergyReaderDown` and no readings alert; a board added at
  20:00 with no power series yet: no solar alert.
- `esphome` job: `esphome config` for the solar bridge with stub secrets.

Integration, live, in the tasks: the init container's log line, the
policy object, the rules in Prometheus. With hardware, in the hardware
issues: acceptance criteria 10-15.

Not testable in CI: the vendor component's behaviour, the grid reader's
firmware and the meter's format. The 7-day trial and the meter's display
comparison cover them.

## Hardware and operator work

Two `blocked` issues, opened by task 1 with `area/home`, `type/operator`
and `blocked`, on the board in Backlog. Their bodies use the generic
names of this spec. Each has the operator's checklist, then the agent's
steps and checks.

**"Energy: the solar bridge on the inverter"**

Operator:

1. Check that the inverter's Bluetooth is on (its setting is not off; the
   factory default is on) and that no network module or cable is fitted.
2. Buy an original ESP32 board (not S2, S3 or C-series), with pins, and a
   USB power supply: about CHF 12-16 plus the supply.
3. Fill in, with `task secrets:edit -- esphome/secrets/esphome.sops.yaml`:
   the 2.4 GHz Wi-Fi name and password, the inverter's Bluetooth address
   (type label) and its user password if it was changed from the factory
   one.
4. Set Home Assistant's home location in the UI if it is not set (the
   bridge sleeps from sunset to sunrise there).
5. Plug the board into the Mac by USB once and tell the agent the port
   (or run `scripts/esphome.sh upload solar-bridge --device /dev/cu.<port>`).
6. Place it within Bluetooth range of the inverter and Wi-Fi range of an
   access point, on its power supply.
7. In Home Assistant: Settings, Devices and services, Add integration,
   ESPHome, host `192.168.1.21`, port 6053, then the key from
   `scripts/esphome.sh key solar-bridge`.

Agent: ping `192.168.1.21` before the flash (no answer expected);
record `.21` and the board in the operator's local inventory file (not
in git); the USB flash; after placement, `scripts/esphome.sh logs solar-bridge` shows
Wi-Fi above -75 dBm and the inverter connected; acceptance criteria 10,
11 and 15 the next day; criterion 12 after 7 days, then the issue closes.
`LANNewDeviceSeen` fires once for the new board (review, expected). If
criterion 12 fails: the [fallback](#fallback-for-the-inverter) issue.

**"Energy: the meter's customer interface and the grid reader"** (#2006,
rewritten by task 5)

Operator:

1. Done 2026-12-03: the utility enabled the interface (plain DSMR, no
   key).
2. Buy the ready-made reader (the local inventory names it).
3. Plug it into the meter's P1 port (RJ12, behind the meter's flap); the
   port powers it.
4. Onboard it with the vendor's phone app on the 2.4 GHz Wi-Fi, then
   turn on `Local API` for it in the app's settings.
5. Reserve its address on the router (DHCP, inside the pool) and give it
   to the agent.
6. Be at the meter when the agent adds it to Home Assistant, to press
   its button if Home Assistant asks (v2).

Agent: record the address and the reader in the local inventory file
(not in git); the go-live PR with the reader's `toCIDR` rule (80 and 443
to its `/32`) and the address in the runbook; add it in Home Assistant,
rename it `Réseau` with its entity IDs, enable a disabled export
counter, switch off its cloud connection (runbook); acceptance criteria
13, 14 and 15; the tariff names from `sensor.reseau_tariff` (a PR). No
per-tariff counters: the single-source fallback of
[Energy dashboard](#energy-dashboard) (a PR).

Purchases: the solar bridge about CHF 10-30 with a supply; the grid
reader one device.

## What the operator decides

Work follows each default until the operator answers.

| Question | Default |
| --- | --- |
| Grid reader hardware: the ESP32 wired by hand, or a ready-made reader for this interface? | Decided 2026-12-03: a ready-made P1 reader with a local API, through its core integration (task 5) |
| The grid reader's cloud connection | Off once Home Assistant reads it; on for a firmware update, then off again |
| If the solar bridge fails its trial: the network module and an electrician? | A new spec issue with the cost, decided then |
| Tariff names in Home Assistant | `Tarif 1` and `Tarif 2` until `sensor.reseau_tariff` shows which is HT, then `Tarif HT` and `Tarif BT` |

## Found on the way

The `home-assistant` rule `toEntities: [world]` on 443 also matches LAN
hosts (Cilium's `world` is everything outside the cluster). That is why
the lights' bridge on 443 works without a `toCIDR` rule, and why
`docs/home-automation.md` and the header of `70-home.yaml` are wrong when
they say every LAN device needs one. Task 1 opens an issue (`area/home`,
`type/task`): decide whether to accept it (and fix the docs) or to
exclude `192.168.1.0/24` from that rule and add the bridge's address.
Task 4 corrects the sentence in `docs/home-automation.md` either way, to:
"`world:443` also matches LAN hosts, so a LAN device on 443 needs no
rule; any other port needs a `toCIDR` rule (#<world:443 issue>)."

## Why it is like this

- An ESPHome board for the inverter, not MQTT: the native API is
  encrypted per board, Home Assistant connects out, and Mosquitto stays
  in the cluster. Every MQTT option needs a LAN-facing broker.
- A ready-made reader for the meter, not a second board: the meter path
  needs no Bluetooth, so a plug-in reader with a local API and a core
  integration does the job without wiring or a USB flash. Its vendor
  firmware and one-time app are the price; its cloud stays off.
- A board for Bluetooth, not host networking or a node adapter: classic
  Bluetooth has a range of metres and the nodes are not near the
  inverter; `hostNetwork` would also lift Home Assistant out of its
  normal pod.
- Firmware built on the Mac, not in the cluster: one board changes
  rarely. An in-cluster builder with OTA on merge would hold decrypted
  Wi-Fi credentials in a pod with LAN egress and flash a board without a
  person near it. If boards multiply, that is a new issue.
- The vendor-specific part encrypted, not on a private fork: one repo, one
  key, one review flow.
- The Energy dashboard in git, overwritten: one source of truth; the
  household does not edit it; a PR adds a source.
