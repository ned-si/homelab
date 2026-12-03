---
kind: change
status: done
created: 2026-12-01
closed: 2026-12-03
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
live, plus grid import and export from the utility smart meter's customer
interface, from local integrations only. No vendor cloud, no subscription;
a vendor app only for the grid reader's one-time Wi-Fi setup (amendment
of 2026-12-03, below).

What the investigation of 2026-12-01 found
([design, Findings](design.md#findings)):

- The solar inverter is not on the IP network. Its only local interface is
  classic Bluetooth. Home Assistant's Bluetooth proxy speaks Bluetooth Low
  Energy only, so it cannot reach it.
- The utility smart meter has a DSMR P1 customer interface on an RJ12
  socket. It is off until the utility enables it.

The answer is two small devices on the home Wi-Fi, which Home Assistant
reaches by fixed address through Cilium egress rules: the **solar
bridge**, an ESPHome board, reads the inverter over classic Bluetooth; the
**grid reader**, a ready-made P1 reader with a local API, reads the
meter's customer interface. The solar bridge's firmware is code in
`esphome/`, built and flashed from the operator's Mac; Home Assistant
reads the grid reader through its core integration.

Amendment of 2026-12-03 (task 5): the utility enabled the customer
interface; it sends plain DSMR text, unencrypted, with no key and no fee.
The operator chose a ready-made P1 reader for the grid side instead of
the hand-wired ESPHome board of tasks 1-4: no soldering, no USB flash
from the Mac, probably cheaper all in. Accepted trade-off: its first
setup goes through the vendor's phone app (Wi-Fi onboarding and the
local API switch); after that Home Assistant reads it locally and its
cloud features stay unused. Task 5 removes the grid reader's ESPHome
firmware and moves the energy store, the egress rule, the alerts and the
docs to the ready-made reader. The solar side is unchanged.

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
without his review; the grid reader's vendor app once, for its setup
(2026-12-03).

## Glossary

- **Solar inverter**: the household's photovoltaic inverter. Reachable only
  over classic Bluetooth today.
- **Utility smart meter**: the grid meter of the utility, with a customer
  interface (DSMR P1, RJ12) that the utility must enable.
- **Solar bridge**: an original ESP32 board (the only ESP32 variant with
  classic Bluetooth) near the inverter, running ESPHome with a community
  component for the inverter's Bluetooth protocol. ESPHome node
  `solar-bridge`, address `192.168.1.21`, Home Assistant device `Solaire`.
- **Grid reader**: a ready-made P1 reader with a local API, plugged into
  the meter's customer interface and powered by it, on the 2.4 GHz Wi-Fi.
  Home Assistant reads it through the reader's core integration, by the
  address the router reserves for it. Home Assistant device `Réseau`. Its
  brand and the integration's name stay out of git (Requirement 8).
- **Local API**: the grid reader's HTTP API on the LAN. v1: plain HTTP on
  TCP 80, no authentication, switched on in the vendor's app. v2: HTTPS
  on TCP 443 with a token that a button press on the reader grants.
- **The boards**: the solar bridge, the only ESPHome board since task 5.
  **Energy readers**: the solar bridge and the grid reader.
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
utility's own meter, read locally, with a reader I plug in rather than
build.

1. THE grid reader SHALL read the plain DSMR P1 telegrams of the meter's
   customer interface, and Home Assistant SHALL read it through the
   reader's core integration over its local API: net grid power (import
   minus export), import and export energy per tariff (HT and BT) and in
   total ([design, Entities](design.md#entities)).
2. THE integration SHALL use the local API v2 (HTTPS, token) when the
   reader's firmware offers it, otherwise v1 (HTTP, switched on in the
   vendor's app). No account, cloud feature or subscription of the vendor
   is used; the vendor's app serves only the Wi-Fi onboarding and the
   local API switch.
3. THE reader's cloud connection SHALL be switched off once Home
   Assistant reads it, so household consumption does not leave the house
   (Requirement 9); the operator may turn it on for a firmware update.
4. THE grid reader SHALL have a fixed address: a DHCP reservation on the
   router, since the reader has no static address setting.
5. IF the utility later encrypts the interface or changes its format,
   THEN a new issue records it; the reader cannot decrypt.
6. THE Home Assistant device SHALL be named `Réseau` when it is added,
   with its entity IDs renamed to match ([design, Entities](design.md#entities)).

### Requirement 3: The cluster reaches the energy readers, and nothing more

**User story:** As the operator, I want Home Assistant to reach the
energy readers without host networking and without exposing the MQTT
broker, and the solar bridge never to reach the internet.

1. Home Assistant SHALL stay a normal pod: no `hostNetwork`, no USB, no
   Bluetooth, Pod Security unchanged.
2. THE `home-assistant` CiliumNetworkPolicy SHALL allow egress to the
   solar bridge (`192.168.1.21/32`) on TCP 6053, and to the grid reader's
   address (`/32`) on TCP 80 and 443, nothing else; Mosquitto stays
   in-cluster. The grid reader's rule lands with its reserved address.
3. THE solar bridge SHALL have its fixed address set in its firmware
   (`192.168.1.21`, outside the router's DHCP pool `.50`-`.199`), with
   gateway `0.0.0.0` and no DNS server, so it has no route off the subnet.
4. THE solar bridge's native API SHALL require its own encryption key,
   and its OTA update its own password; both are generated, sealed in the
   build secrets, and never printed.
5. THE solar bridge's firmware SHALL contain no component that opens a
   connection to the internet or offers a local UI: no `mqtt`,
   `http_request`, `web_server`, `captive_portal`, Wi-Fi fallback access
   point, `sntp` time or `dashboard_import`; mDNS is disabled.
6. THE grid reader keeps its route to the internet (its vendor firmware
   needs it for the onboarding and updates); with its cloud connection
   off (Requirement 2.3) it sends no readings out.

### Requirement 4: The Energy dashboard comes from git

**User story:** As the operator, I want the Energy dashboard configured
from git, so a rebuild restores it and a pull request changes it.

1. THE energy store SHALL be `apps/home/config/energy-store.json`, written
   over `/config/.storage/energy` by the `config` init container on every
   start, like `.storage/http`.
2. IT SHALL define one solar source (total production, with the current
   power as its rate) and one grid source per tariff (import and export of
   that tariff; net grid power as the rate of the first), with no cost
   tracking ([design, Energy dashboard](design.md#energy-dashboard)).
   IF the reader exposes no per-tariff counters, THEN one grid source on
   the totals replaces them.
3. EVERY statistic ID in it SHALL be an entity ID of the solar bridge's
   firmware or of the grid reader's mapping, and none SHALL be excluded
   from the recorder; a test fails otherwise.

### Requirement 5: Recorder and backups

**User story:** As the operator, I want the energy history kept and
backed up with what exists, without the recorder growing out of bounds.

1. Energy entities SHALL be kept by the existing recorder
   (`home-assistant-postgresql`): states for 30 days (`purge_keep_days`),
   hourly long-term statistics for ever, which the Energy dashboard reads.
2. THE existing backups SHALL cover them with no change: WAL and daily base
   backups to S3, the nightly `pg_dump` and the config volume to restic
   `home/configs`.
3. THE solar bridge's polling (Requirement 1.2) and the recorder's
   exclusion of the grid reader's per-phase entities and of its two
   totals (the per-tariff counters carry the same energy) SHALL keep the
   new state rows under 60,000 a day; the integration polls every 5
   seconds and cannot be throttled
   ([design, Recorder](design.md#recorder-and-backups)).

### Requirement 6: Alerts only when a person has to act

**User story:** As the operator, I want to know within days when a board
or its readings stop, and never to be paged for it.

1. Nothing in this spec SHALL page: the house has power whatever the
   boards do, so no alert carries `action: human`.
2. `EnergyReaderDown` (`action: review`) SHALL fire when an energy
   reader has been offline in Home Assistant for 1 hour: the solar
   bridge's status sensor off, or the grid reader's Wi-Fi SSID entity
   unavailable.
3. `EnergyReadingsMissing` (`action: review`) SHALL fire when a reader is
   online but its main reading is missing: no grid power for 1 hour, or no
   solar power above 0 W for 2 days.
4. Both SHALL stay silent while a reader is not added yet, while Home
   Assistant itself is down (that already pages), and the solar readings
   alert for a board added less than 2 days ago. `EnergyReadingsMissing`
   SHALL stay silent while its reader is offline.
5. Each SHALL have a runbook in `docs/runbooks/alerts/`, a promtool test
   and a line in `tests/alertmanager/routes.txt` routing it to `null`.

### Requirement 7: Firmware as code

**User story:** As the operator, I want the solar bridge's firmware
rebuilt the same way from git by anyone with the age key.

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
4. CI SHALL validate the solar bridge's configuration (`esphome config`)
   on every pull request touching `esphome/`, without the age key, using
   generated throw-away secrets and a committed stand-in for the inverter
   package.
5. THE inverter's community component SHALL be pinned by full commit SHA
   inside the inverter package.

### Requirement 8: The public repository names no device

**User story:** As the operator, I want the repo to describe categories
and protocols, never the household's brands, models, counts or rooms.

1. Git, issues and pull requests SHALL say "the solar inverter", "the
   utility smart meter", "the solar bridge", "the grid reader" ("a
   ready-made P1 reader with a local API"). Standard protocols (DSMR P1,
   classic Bluetooth, ESPHome) are named; vendor protocols, products, the
   grid reader's integration and the utility are not.
2. THE inverter package SHALL exist only inside the build secrets. No
   YAML file under `esphome/` (the boards, `common.yaml`, `ci/`) has an
   `external_components` key; prose in docs may name the key.
3. Device-specific facts (models, the inverter's Bluetooth address, the
   utility's answers, the grid reader's product and integration name)
   SHALL stay in the operator's local inventory file or the build
   secrets.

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
   power from Home Assistant; grid power updates at least every 10 seconds
   (Requirement 2.1, polled every 5 seconds), which home-automation
   Requirement 20.3 asks for.

### Requirement 10: Documentation

**User story:** As someone who was not there, I want to rebuild, reflash
and debug the energy readers from the docs alone.

1. `docs/runbooks/esphome-devices.md` SHALL cover the build, the first USB
   flash, OTA updates, logs, adding the solar bridge to Home Assistant,
   rotating its keys, updating the inverter component and the fallback for
   the inverter; `docs/runbooks/grid-reader.md` SHALL cover the grid
   reader: its address, adding it to Home Assistant, the rename, the
   cloud switch, the egress rule, an address change and a meter swap.
2. `docs/home-automation.md` SHALL gain an Energy section (the boards,
   the entities, the energy store, the egress rule) and correct its LAN
   egress note.
3. `docs/threat-model.md` (The LAN), the README layout, the steering
   `structure.md`, the tech radar (ESPHome), the area spec `media-home` and
   home-automation task 5 SHALL reflect this spec.

## Non-functional requirements

- Cost: no subscription. The solar bridge about CHF 10-30; the grid
  reader one ready-made device
  ([design, Hardware and operator work](design.md#hardware-and-operator-work)).
- Availability: none promised. The energy readers carry no SLO; the house
  runs the same with them off.
- Household text: device and entity names in French, shipped without
  review (operator rule of 2026-11-30).
- Changes that restart Home Assistant: weekdays 08:00-21:00Z.

## Acceptance criteria

Criteria 1-9 are checked by this spec's tasks; 10-15 need the hardware and
are checked in the hardware issues.

1. `ci` runs the `esphome` job on a pull request touching `esphome/`, and
   `esphome config` passes for `solar-bridge`; otherwise the job succeeds
   with `checked=false`. [7.4]
2. `tests/test_esphome.py` passes: no forbidden component in the solar
   bridge (3.5), no `button`, `switch`, `number` or `select` on it (1.3),
   no `external_components` key in any YAML under `esphome/` (8.2), API
   key and OTA password from `!secret` (3.4), static address
   `192.168.1.21` with gateway `0.0.0.0` and no DNS server (3.3);
   `ESPHOME_STUB=1 scripts/esphome.sh config solar-bridge` passes with
   `sops` off `PATH` (7.4); `grid-reader` is an unknown board (exit 2).
   [1.3, 3.3-3.5, 7.4, 8.2]
3. `scripts/esphome.sh config solar-bridge` on the Mac exits 0;
   with a `<placeholder>` left in the build secrets,
   `scripts/esphome.sh compile solar-bridge` exits 1 and names the key.
   [7.2, 7.3]
4. `ci/secret-rotation.tsv` lists `esphome/secrets/esphome.sops.yaml` and
   `scripts/leak-check.sh` reports it encrypted. [3.4]
5. `tests/test_home_energy.py` passes: the energy store parses, has version
   1 minor 3, exactly one solar and two grid sources (tariff 1 with the
   rate, tariff 2 without), and every statistic ID is in the mapping (the
   firmware's or the grid reader's) and not excluded from the recorder;
   the `home-assistant` policy allows the solar bridge's address on
   6053/TCP, matching the firmware, and at most one other `toCIDR` rule:
   one `/32` on 80/TCP and 443/TCP. [3.2, 4.2, 4.3, 5.3]
6. After task 2's sync: the `config` init container logs
   `ok: configuration.yaml, .storage/http and .storage/energy from git`;
   Home Assistant is Running with no `energy` error in its log;
   `kubectl -n home get cnp home-assistant -o yaml` shows the 6053 rule.
   After task 5's sync: the same, with no `recorder` error and the 6053
   rule for `192.168.1.21/32` only. [3.1, 3.2, 4.1]
7. The promtool tests pass: `EnergyReaderDown` fires after 1 hour offline
   (the solar bridge's status 0, the grid reader's SSID entity
   unavailable); `EnergyReadingsMissing` fires after 1 hour without grid
   power and after 2 days without solar power above 0; neither fires with
   no reader series, with nightly zeros and daytime production, with Home
   Assistant down, or for a board added at 20:00 with no power series
   yet; a reader offline fires `EnergyReaderDown` only; both route to
   `null`. [6]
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
13. With the grid reader added: `sensor.reseau_power` updates at least
    every 10 seconds, each per-tariff import counter matches the meter's
    display for that register to 0.01 kWh, and the Energy dashboard's grid
    sources have no warning. [2.1, 4.2, hardware issue]
14. One day after both readers are live, the recorder holds fewer than
    60,000 new state rows for their entities. [5.3, hardware issue]
15. `curl -m 5 http://192.168.1.21/` from the Mac fails (no web server),
    and `esphome logs` over the API needs the key; the grid reader's
    integration entry uses the v2 API when the reader offers it, and its
    `Cloud connection` switch is off. [2.2, 2.3, 3.4, 3.5, hardware issue]

## Out of scope

- Buying and placing the readers, the utility request, the first flash
  and the grid reader's onboarding: the hardware issues (operator and
  hardware steps).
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
| Meter path | Grid reader: a ready-made P1 reader with a local API, through its core Home Assistant integration (operator, 2026-12-03) | Plug and play, no soldering or USB flash, probably cheaper all in; the vendor's app once for the setup ([design, The meter path](design.md#the-meter-path)) |
| Cluster to readers | `toCIDR` egress rules: the solar bridge `/32` on TCP 6053, the grid reader `/32` on TCP 80 and 443 | The existing pattern (`zigbee2mqtt` to `.20`); no host network |
| Addresses | `192.168.1.21` (bridge, set in firmware); the grid reader a DHCP reservation on the router | `.21` free in 30 days of ARP data (2026-12-01); the reader has no static address setting |
| Firmware build | On the operator's Mac with `scripts/esphome.sh` (uv, pinned ESPHome), first flash over USB, then OTA | Two boards; no builder pod with LAN OTA access and decrypted secrets |
| Vendor-specific firmware | Inside the SOPS build secrets as one block | The repo is public and names no device |
| Energy dashboard | `.storage/energy` from git, overwritten on every start | One source of truth; a PR adds or fixes a source |
| Polling | Inverter every 30 s; the grid reader every 5 s (the integration's fixed interval), its per-phase entities and totals not recorded | Enough for the dashboard and evcc; bounds the recorder |
| Alerts | Two `action: review` alerts, no page | Nothing here is urgent ([docs/sre.md](../../../docs/sre.md#paging)) |
| Names | Devices `Solaire` and `Réseau`; the solar entity names in French, the grid reader's from the integration (shown in French by Home Assistant) | Household-facing text is French |
| Grid tariffs | Two grid sources, `Tarif 1` and `Tarif 2`, until the go-live check reads which is HT | The utility did not say which register is which |
| Reader cloud | Switched off once Home Assistant reads the reader | Consumption stays in the house (Requirement 9) |
| Merge | Each task merges on green `ci` and is checked live where it changes the cluster | Same as the other specs |
