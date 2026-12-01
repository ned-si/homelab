---
kind: change
status: done
created: 2026-12-01
closed: 2026-12-01
issue: 1987
---
# Requirements: ha-solar-energy

## Summary

Home Assistant runs in the cluster (`apps/home/`) with a Postgres recorder
and backups, but it reads no energy data: no integration for the solar
inverter or the utility smart meter is set up and the Energy dashboard has
never been configured (#1987). This spec makes the solar and grid part of
spec [home-automation](../home-automation/) concrete (its Requirement 4.1
and task 5, for the inverter and the meter).

The goal: Home Assistant's Energy dashboard shows the solar production
live, plus grid import and export if the utility smart meter's customer
interface can be read, from local integrations only. No vendor cloud, no
subscription, no vendor app.

What the investigation of 2026-12-01 found
([design, Findings](design.md#findings)):

- The solar inverter is not on the IP network. Its only local interface is
  classic Bluetooth. Home Assistant's Bluetooth proxy speaks Bluetooth Low
  Energy only, so it cannot reach it.
- The utility smart meter has a DSMR P1 customer interface on an RJ12
  socket. It is off until the utility enables it.

The answer is two small ESPHome boards on the home Wi-Fi, which Home
Assistant reaches by fixed address through one Cilium egress rule: the
**solar bridge** reads the inverter over classic Bluetooth, the **grid
reader** reads the meter's customer interface. The firmware is code in
`esphome/`, built and flashed from the operator's Mac.

The work splits in two. What ships without hardware is this spec's tasks:
the firmware sources and their build, the Home Assistant side, the alerts
and the docs. What needs the operator or hardware (asking the utility,
buying and placing the boards, the first USB flash, adding the devices in
the Home Assistant UI) is in two `blocked` issues opened by task 1
([design, Hardware and operator work](design.md#hardware-and-operator-work)).
The spec closes when its tasks are done; the go-live checks of the
hardware run in those issues.

Binding operator decisions: no vendor cloud or subscription; no IoT VLAN;
never a router DMZ; the public dashboard may later read solar production
only, never household consumption; risky changes on weekdays 08:00-21:00Z
only; new household-facing Home Assistant text is in French and ships
without his review.

## Glossary

- **Solar inverter**: the household's photovoltaic inverter. Reachable only
  over classic Bluetooth today.
- **Utility smart meter**: the grid meter of the utility, with a customer
  interface (DSMR P1, RJ12) that the utility must enable.
- **Solar bridge**: an original ESP32 board (the only ESP32 variant with
  classic Bluetooth) near the inverter, running ESPHome with a community
  component for the inverter's Bluetooth protocol. ESPHome node
  `solar-bridge`, address `192.168.1.21`, Home Assistant device `Solaire`.
- **Grid reader**: an ESP32 board on the meter's customer interface,
  running ESPHome's `dsmr` component. Node `grid-reader`, address
  `192.168.1.22`, Home Assistant device `Réseau`.
- **The boards**: the solar bridge and the grid reader.
- **Inverter package**: the part of the solar bridge's firmware that names
  the inverter's protocol component and its settings. It names the vendor,
  so it is stored only inside the SOPS-encrypted build secrets
  ([design, What stays out of git](design.md#what-stays-out-of-git)).
- **Build secrets**: `esphome/secrets/esphome.sops.yaml`: the boards'
  ESPHome `secrets.yaml` and the inverter package, encrypted.
- **Native API**: ESPHome's Home Assistant API, TCP 6053, encrypted with a
  per-board pre-shared key (Noise). Home Assistant connects to the board.
- **Energy store**: Home Assistant's `/config/.storage/energy`, the Energy
  dashboard's configuration. Here it comes from git
  (`apps/home/config/energy-store.json`).
- **Hardware issues**: the two `blocked` issues for the operator's and the
  hardware steps, one per board.

## Requirements

### Requirement 1: Solar production from the inverter, locally

**User story:** As the operator, I want Home Assistant to read the solar
production from the inverter itself, with no vendor cloud or app in the
path.

1. THE solar bridge SHALL read the inverter over classic Bluetooth and
   publish to Home Assistant, through the native API, the entities of
   [design, Entities](design.md#entities): current power (W), today's
   production (kWh), total production (kWh, `total_increasing`), the
   inverter's state, and its own Bluetooth and Wi-Fi diagnostics.
2. THE solar bridge SHALL poll the inverter every 30 seconds while the sun
   is up and SHALL not poll at night (the component's night mode, from
   Home Assistant's home location).
3. THE solar bridge SHALL only read: its firmware SHALL define no
   `button`, `switch`, `number` or `select` and send no command that
   changes the inverter (no clock sync, no setting).
4. THE total production SHALL drop a reading of 0 and any reading below
   the last one since boot, so a Bluetooth glitch cannot look like a
   counter reset to the Energy dashboard; power readings outside
   0-20000 W SHALL be dropped.
5. Entity names SHALL be in French and generic
   ([design, Entities](design.md#entities)); entity IDs follow from them.

### Requirement 2: Grid import and export from the meter's customer interface

**User story:** As the operator, I want grid import and export from the
utility's own meter, read locally, once the utility enables its customer
interface.

1. THE grid reader SHALL read the DSMR P1 telegrams of the meter's
   customer interface with ESPHome's `dsmr` component and publish import
   power, export power, net grid power (import minus export), import and
   export energy per tariff, and import and export totals
   ([design, Entities](design.md#entities)).
2. Power entities SHALL update at most every 10 seconds (average over the
   period) and energy entities at most every 60 seconds, although the
   meter sends a telegram every second.
3. IF the utility states that the interface is encrypted, THEN its key
   SHALL go into the build secrets and the firmware SHALL set the `dsmr`
   `decryption_key` from it; the key never appears in git in plain text.
4. IF the utility's format is not DSMR text (a binary HDLC/DLMS stream),
   THEN the grid reader is not built as designed and a new issue records
   the format and the component it needs.
5. THE grid reader SHALL only listen: it holds the interface's data
   request line high and writes nothing to the meter.

### Requirement 3: The cluster reaches the boards, and nothing more

**User story:** As the operator, I want Home Assistant to reach the two
boards without host networking, without exposing the MQTT broker and
without the boards reaching the internet.

1. Home Assistant SHALL stay a normal pod: no `hostNetwork`, no USB, no
   Bluetooth, Pod Security unchanged.
2. THE `home-assistant` CiliumNetworkPolicy SHALL allow egress to
   `192.168.1.21/32` and `192.168.1.22/32` on TCP 6053 only; no other rule
   changes, and Mosquitto stays in-cluster.
3. EACH board SHALL have its fixed address set in its firmware
   (`192.168.1.21`, `192.168.1.22`, outside the router's DHCP pool
   `.50`-`.199`), so no router reservation is needed, with gateway
   `0.0.0.0` and no DNS server, so it has no route off the subnet.
4. EACH board's native API SHALL require its own encryption key, and its
   OTA update its own password; both are generated, sealed in the build
   secrets, and never printed.
5. THE firmware SHALL contain no component that opens a connection to the
   internet or offers a local UI: no `mqtt`, `http_request`, `web_server`,
   `captive_portal`, Wi-Fi fallback access point, `sntp` time or
   `dashboard_import`; mDNS is disabled.

### Requirement 4: The Energy dashboard comes from git

**User story:** As the operator, I want the Energy dashboard configured
from git, so a rebuild restores it and a pull request changes it.

1. THE energy store SHALL be `apps/home/config/energy-store.json`, written
   over `/config/.storage/energy` by the `config` init container on every
   start, like `.storage/http`.
2. IT SHALL define one solar source (total production, with the current
   power as its rate) and one grid source (import total, export total,
   net grid power as its rate), with no cost tracking
   ([design, Energy dashboard](design.md#energy-dashboard)).
3. EVERY statistic ID in it SHALL be an entity ID the firmware defines;
   a test fails otherwise.

### Requirement 5: Recorder and backups

**User story:** As the operator, I want the energy history kept and
backed up with what exists, without the recorder growing out of bounds.

1. Energy entities SHALL be kept by the existing recorder
   (`home-assistant-postgresql`): states for 30 days (`purge_keep_days`),
   hourly long-term statistics for ever, which the Energy dashboard reads.
2. THE existing backups SHALL cover them with no change: WAL and daily base
   backups to S3, the nightly `pg_dump` and the config volume to restic
   `home/configs`.
3. THE throttling of Requirements 1.2 and 2.2 SHALL keep the new state rows
   under 60,000 a day ([design, Recorder](design.md#recorder-and-backups)).

### Requirement 6: Alerts only when a person has to act

**User story:** As the operator, I want to know within days when a board
or its readings stop, and never to be paged for it.

1. Nothing in this spec SHALL page: the house has power whatever the
   boards do, so no alert carries `action: human`.
2. `EnergyReaderDown` (`action: review`) SHALL fire when a board's status
   sensor has been off in Home Assistant for 1 hour.
3. `EnergyReadingsMissing` (`action: review`) SHALL fire when a board is
   online but its main reading is missing: no grid power for 1 hour, or no
   solar power above 0 W for 2 days.
4. Both SHALL stay silent while a board does not exist yet, while Home
   Assistant itself is down (that already pages), and the solar readings
   alert for a board added less than 2 days ago. `EnergyReadingsMissing`
   SHALL stay silent while its board is offline.
5. Each SHALL have a runbook in `docs/runbooks/alerts/`, a promtool test
   and a line in `tests/alertmanager/routes.txt` routing it to `null`.

### Requirement 7: Firmware as code

**User story:** As the operator, I want the boards' firmware rebuilt the
same way from git by anyone with the age key.

1. THE firmware sources SHALL be in `esphome/`, with the ESPHome version
   pinned with hashes in `esphome/requirements.txt` and updated by
   Renovate.
2. `scripts/esphome.sh` SHALL validate, build, flash (USB or OTA), show
   logs and copy a board's API key to the clipboard, decrypting the build
   secrets into a private temporary directory that it always removes.
3. `scripts/esphome.sh` SHALL refuse to build while a build secret still
   holds a `<placeholder>` or fails its format check
   ([design, Validation](design.md#validation)), naming the key and never
   the value.
4. CI SHALL validate both boards' configuration (`esphome config`) on every
   pull request touching `esphome/`, without the age key, using generated
   throw-away secrets and a committed stand-in for the inverter package.
5. THE inverter's community component SHALL be pinned by full commit SHA
   inside the inverter package.

### Requirement 8: The public repository names no device

**User story:** As the operator, I want the repo to describe categories
and protocols, never the household's brands, models, counts or rooms.

1. Git, issues and pull requests SHALL say "the solar inverter", "the
   utility smart meter", "the solar bridge", "the grid reader". Standard
   protocols (DSMR P1, classic Bluetooth, ESPHome) are named; vendor
   protocols, products and the utility are not.
2. THE inverter package SHALL exist only inside the build secrets. No
   YAML file under `esphome/` (the boards, `common.yaml`, `ci/`) has an
   `external_components` key; prose in docs may name the key.
3. Device-specific facts (models, the inverter's Bluetooth address, the
   utility's answers) SHALL stay in the operator's local inventory file
   or the build secrets.

### Requirement 9: Hooks for later work

**User story:** As the operator, I want later work (surplus charging, the
public dashboard) to read the same values without new integrations, and
consumption never to leave the house.

1. Prometheus SHALL record `home:solar_power_watts:max` and
   `home:solar_energy_today_kwh:max` from the solar entities; no recording
   rule SHALL read a grid entity.
2. THE public dashboard (public-website task 8, in the homelab-dashboard
   app) SHALL read only those two series; household consumption and grid
   flows are never collected or shown (homelab-dashboard Requirement 2.5).
   That work is not part of this spec.
3. evcc (home-automation task 17) SHALL be able to read solar and net grid
   power from Home Assistant; grid power updates every 10 seconds
   (Requirement 2.2), which home-automation Requirement 20.3 asks for.

### Requirement 10: Documentation

**User story:** As someone who was not there, I want to rebuild, reflash
and debug the boards from the docs alone.

1. `docs/runbooks/esphome-devices.md` SHALL cover the build, the first USB
   flash, OTA updates, logs, adding a board to Home Assistant, rotating
   its keys, updating the inverter component, a meter swap and the
   fallback for the inverter.
2. `docs/home-automation.md` SHALL gain an Energy section (the boards,
   the entities, the energy store, the egress rule) and correct its LAN
   egress note.
3. `docs/threat-model.md` (The LAN), the README layout, the steering
   `structure.md`, the tech radar (ESPHome), the area spec `media-home` and
   home-automation task 5 SHALL reflect this spec.

## Non-functional requirements

- Cost: no subscription. Hardware for both boards about CHF 35-60
  ([design, Hardware and operator work](design.md#hardware-and-operator-work)).
- Availability: none promised. The boards carry no SLO; the house runs the
  same with them off.
- Household text: device and entity names in French, shipped without
  review (operator rule of 2026-11-30).
- Changes that restart Home Assistant: weekdays 08:00-21:00Z.

## Acceptance criteria

Criteria 1-9 are checked by this spec's tasks; 10-15 need the hardware and
are checked in the hardware issues.

1. `ci` runs the `esphome` job on a pull request touching `esphome/`, and
   `esphome config` passes for `solar-bridge` and `grid-reader`;
   otherwise the job succeeds with `checked=false`. [7.4]
2. `tests/test_esphome.py` passes: no forbidden component in either board
   (3.5), no `button`, `switch`, `number` or `select` on the solar bridge
   (1.3), no `external_components` key in any YAML under `esphome/` (8.2),
   API key and OTA password from `!secret` on both (3.4), static addresses
   `192.168.1.21` and `192.168.1.22` with gateway `0.0.0.0` and no DNS
   server (3.3); `ESPHOME_STUB=1 scripts/esphome.sh config` passes with
   `sops` off `PATH` (7.4). [1.3, 3.3-3.5, 7.4, 8.2]
3. `scripts/esphome.sh config grid-reader` on the Mac exits 0;
   with a `<placeholder>` left in the build secrets,
   `scripts/esphome.sh compile solar-bridge` exits 1 and names the key.
   [7.2, 7.3]
4. `ci/secret-rotation.tsv` lists `esphome/secrets/esphome.sops.yaml` and
   `scripts/leak-check.sh` reports it encrypted. [3.4]
5. `tests/test_home_energy.py` passes: the energy store parses, has version
   1 minor 3, exactly one solar and one grid source, and every statistic ID
   is an entity ID derived from the firmware; the `home-assistant` policy
   allows exactly the two board addresses on 6053/TCP, matching the
   firmware. [3.2, 4.2, 4.3]
6. After task 2's sync: the `config` init container logs
   `ok: configuration.yaml, .storage/http and .storage/energy from git`;
   Home Assistant is Running with no `energy` error in its log;
   `kubectl -n home get cnp home-assistant -o yaml` shows the 6053 rule.
   [3.1, 3.2, 4.1]
7. The promtool tests pass: `EnergyReaderDown` fires after 1 hour offline;
   `EnergyReadingsMissing` fires after 1 hour without grid power and after
   2 days without solar power above 0; neither fires with no board series,
   with nightly zeros and daytime production, with Home Assistant down,
   or for a board added at 20:00 with no power series yet; a board offline
   (status 0, still available) fires `EnergyReaderDown` only; both route
   to `null`. [6]
8. After task 3's sync, Prometheus lists both alerts inactive and both
   recording rules; no recording rule reads a `reseau_` entity
   (`tests/test_home_energy.py`). [6, 9.1]
9. The docs links resolve in `ci`; `https://techradar.nedsi.io/` lists
   ESPHome. [10]
10. With the solar bridge flashed and added: `hass_binary_sensor_state{entity="binary_sensor.solaire_statut"}`
    is 1 and `home:solar_power_watts:max` is above 0 at noon on a clear
    day. [1.1, 1.2, hardware issue]
11. The Energy dashboard shows the solar source with no validation
    warning, and the next day an hourly production graph for the day
    before. [1.1, 4.2, hardware issue]
12. Over 7 days the solar bridge has fewer than 10 Bluetooth reconnects a
    day and `EnergyReaderDown` has not fired. [1.1, hardware issue]
13. With the grid reader on the enabled interface: `sensor.reseau_puissance`
    updates every 10 seconds, the import total matches the meter's display
    to 0.01 kWh, and the Energy dashboard's grid source has no warning.
    [2.1, 2.2, 4.2, hardware issue]
14. One day after both boards are live, the recorder holds fewer than
    60,000 new state rows for their entities. [5.3, hardware issue]
15. `curl -m 5 http://192.168.1.21/` and `http://192.168.1.22/` from the
    Mac fail (no web server), and `esphome logs` over the API needs the
    key. [3.4, 3.5, hardware issue]

## Out of scope

- Buying, wiring and placing the boards, the utility request and the first
  flash: the hardware issues (operator and hardware steps).
- The inverter vendor's network module and its integration: the fallback
  if the solar bridge fails its 7-day trial (criterion 12), a new issue
  then ([design, Fallback](design.md#fallback-for-the-inverter)).
- Energy costs and tariffs in the Energy dashboard.
- The heat pump, the EV charger and evcc: home-automation tasks 5 and 17.
- Solar on the public dashboard: public-website task 8 in the
  homelab-dashboard app.
- An in-cluster ESPHome builder or automatic OTA on merge
  ([design, Why it is like this](design.md#why-it-is-like-this)).
- The finding that the `world:443` egress rule also matches LAN hosts: its
  own issue ([design, Found on the way](design.md#found-on-the-way)).
- Any VLAN, router DMZ or MQTT broker exposure.

## Decided defaults

| Topic | Default | Reason |
| --- | --- | --- |
| Inverter path | Solar bridge: an original ESP32 with ESPHome and the community classic-Bluetooth component, pinned by commit | The inverter has no network interface; Bluetooth is its only local one; Home Assistant's Bluetooth proxy is BLE only ([design, The inverter path](design.md#the-inverter-path)) |
| Meter path | Grid reader: an original ESP32 with ESPHome `dsmr`, wired to the interface | Native API, no MQTT exposure, no vendor firmware or app; same board and toolchain as the bridge ([design, The meter path](design.md#the-meter-path)) |
| Cluster to boards | One `toCIDR` egress rule, TCP 6053, two /32 | The existing pattern (`zigbee2mqtt` to `.20`); no host network |
| Addresses | `192.168.1.21` (bridge), `192.168.1.22` (reader), set in firmware | Free in 30 days of ARP data (2026-12-01); the device range of home-automation |
| Firmware build | On the operator's Mac with `scripts/esphome.sh` (uv, pinned ESPHome), first flash over USB, then OTA | Two boards; no builder pod with LAN OTA access and decrypted secrets |
| Vendor-specific firmware | Inside the SOPS build secrets as one block | The repo is public and names no device |
| Energy dashboard | `.storage/energy` from git, overwritten on every start | One source of truth; a PR adds or fixes a source |
| Polling | Inverter every 30 s; grid power averaged over 10 s, energy every 60 s | Enough for the dashboard and evcc; bounds the recorder |
| Alerts | Two `action: review` alerts, no page | Nothing here is urgent ([docs/sre.md](../../../docs/sre.md#paging)) |
| Names | Devices `Solaire` and `Réseau`, entity names in French | Household-facing text is French |
| Merge | Each task merges on green `ci` and is checked live where it changes the cluster | Same as the other specs |
