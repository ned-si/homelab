# Home automation

Namespace `home`, manifests in `apps/home/`, Argo CD Application `home`.

| Component | Where | Purpose |
|---|---|---|
| Home Assistant | https://home.lilalala.com, Service `home-assistant:8123` | The hub: integrations, automations, dashboards |
| PostgreSQL `home-assistant-postgresql` | CNPG cluster, `apps/home/database.yaml` | The recorder (history and statistics) |
| Statistics reader | Role `ha_statistics_reader` (`apps/home/database.yaml`), PostSync Job `statistics-reader-setup` (`apps/home/statistics-reader.yaml`) | Grafana's read-only login: `SELECT` on `statistics`, `statistics_short_term`, `statistics_meta` and `homelab.tariffs` only |
| Mosquitto | Service `mosquitto.home:1883`, in-cluster only | MQTT broker for Zigbee2MQTT and ESPHome/MQTT devices |
| Zigbee2MQTT | Service `zigbee2mqtt:8080`, no route | Zigbee devices to MQTT; scaled to 0 until the coordinator is online |
| Grafana dashboard "Home" | uid `home` | The Home overview, first in the Home folder: solar, grid, car, heating and lights over days and months, Home Assistant's health, links to the other Home dashboards, Home Assistant and evcc's sessions; laid out for a phone |
| Grafana dashboard "Home / Energy" | uid `home-energy` | Solar, house, grid, car and import costs, now and over days, months and seasons, and house consumption against outdoor temperature ([observability.md](observability.md#dashboards)) |
| Grafana dashboards "Home / Heating", "Home / Car", "Home / Lights" | uids `home-heating`, `home-car`, `home-lights` | Heating zones against their targets, the car per month and against the weather, lamp-hours by month, hour and night ([observability.md](observability.md#dashboards)) |
| Energy readers | Solar bridge: ESPHome, `192.168.1.21`, firmware in `esphome/`; grid reader: a ready-made P1 reader, its reserved address | Solar production and grid import and export for the Energy dashboard ([Energy](#energy)) |
| Car key board | ESPHome, `192.168.1.23`, firmware in `esphome/` | The car's Bluetooth key, driver role, for evcc ([Charging](#charging)) |

```mermaid
flowchart LR
  phone[Browser / HA app] --> gw[Gateway .254] --> ha[Home Assistant]
  ha --> pg[(home-assistant-postgresql)]
  ha <--> mq[Mosquitto] <--> z2m[Zigbee2MQTT]
  z2m -- "TCP 20108" --> pi[Raspberry Pi .20, ser2net] -- USB --> coord[Zigbee coordinator]
  ha -- LAN --> lan[Lights bridge, cameras, Bluetooth proxy]
  ha -- "ESPHome API, TCP 6053" --> sb[Solar bridge .21] -- classic Bluetooth --> inv[Solar inverter]
  ha -- "ESPHome API, TCP 6053" --> ck[Car key board .23] -- Bluetooth --> car[Car]
  evcc[evcc] <-- "MQTT: evcc/#, car-cmd/#, ha-state/#" --> mq
  ha -- "local API, TCP 443 or 80" --> gr[Grid reader] -- DSMR P1 --> meter[Utility smart meter]
  ha -- internet --> cloud[Thermostat and appliance clouds]
  prom[Prometheus] -- /api/prometheus --> ha
```

## Configuration

- `apps/home/config/configuration.yaml` is copied over `/config/configuration.yaml`
  by the `config` init container on every start. Edits on the pod are lost.
- HTTP settings (reverse proxy, IP ban) are not YAML: Home Assistant 2026 keeps
  them in `/config/.storage/http`. `apps/home/config/http-store.json` is that
  file, written by the same init container. Trusted proxy: the pod CIDR
  `10.244.0.0/16` (Cilium's Envoy).
- Integrations, devices, areas, users and UI automations live in
  `/config/.storage` on PVC `home-assistant-config` (iscsi-retain, 5Gi).
- Location is set once in the UI (Settings, System, General), never in git:
  the repo is public.
- Pod network, no `hostNetwork`. Devices get a fixed address (DHCP reservation
  is not possible on the router, so a static IP on the device or a long
  lease) and are added by IP, so mDNS/SSDP discovery is not needed.

## Dashboards

| Dashboard | Where | Changed in |
| --- | --- | --- |
| Home (heating, energy, car, lights, what needs attention), the default for everyone | Sidebar, `/dashboard-home` | The UI (edit dashboard); stored in `/config/.storage` |
| Lights (rooms with brightness, colour temperature and scenes; a Data view) | Sidebar, `/dashboard-lights` | The UI; stored in `/config/.storage` |
| Heating (heating zones, outdoor temperature, faults) | Sidebar, `/dashboard-chauffage` | The UI; stored in `/config/.storage` |
| Car (car state, charging; a Drives view) | Sidebar, `/dashboard-voiture` | The UI; stored in `/config/.storage` |
| System (switch batteries, offline boards, unavailable entities, backups), admins only | Sidebar, `/dashboard-system` | The UI; stored in `/config/.storage` |
| Energy | Sidebar, `/energy` | `apps/home/config/energy-store.json` in a PR ([Energy](#energy)) |

- All in English. Built in the UI, or by a local builder from a snapshot of
  the live entities, on Sections views with the built-in tile, heading,
  energy and statistics cards; the Mushroom card adds the chips rows and
  one-line template summaries. Home is the system default dashboard
  (Settings, Dashboards, Set as default); a personal default chosen in a
  browser wins over it.
- The UI dashboards name rooms and the car's controls, so they stay in Home
  Assistant's storage, out of the public repo; the nightly restic backup of
  `home-assistant-config` keeps them.
- Custom cards are pinned in `apps/home/config/cards.yaml` (GitHub release,
  version, asset, SHA-256). The `custom-components` init container runs
  `apps/home/config/install-cards.py`: it downloads a card only when the
  installed version differs, checks the SHA-256 before it replaces the
  previous copy in `/config/www/cards/`, and rewrites
  `/config/.storage/lovelace_resources` with
  `/local/cards/<name>.js?v=<version>` for every verified card. A failed
  download or a mismatch keeps the previous copy and logs `warn:`; Home
  Assistant still starts. A resource added in the UI or the Marketplace is
  lost at the next start: add the card to `cards.yaml` in a PR instead.
  Renovate updates the version and the SHA-256 together, after 3 days.
- `sensor.lights_on` (template in `configuration.yaml`) counts the lamps
  that are on, without the Hue room and zone groups and the
  [wall-switch-only lamps](#wall-switch-only-lamps); it has statistics.
- The car dashboard leaves out the car's risky controls (locks, openings,
  horn, lights, software updates, alarm mode, key pairing). The
  auto-generated Overview skips hidden entities, so the `config` init
  container runs `apps/home/config/hide-car-controls.py` on every start: it
  hides every button, cover, lock and switch of the car except its `KEEP`
  list (wake-up, charger, heated steering, data refresh). The rule names
  domains, not controls, so no control name reaches the public repo, and a
  control that a firmware update adds starts hidden. To show one, add it to
  `KEEP` in a PR; unhiding it in the UI lasts until the next restart. It
  also hides the watch's scripts and timers (`script.watch_*`,
  `timer.watch_*`) and removes every entity it hides from Assist, so voice
  cannot reach a hidden control.
- Defrost: `apps/home/config/car-scripts.yaml` has `script.car_defrost_on`
  (climate on, then the climate preset `Defrost`, the car's max defrost)
  and `script.car_defrost_off` (preset `Normal`; the climate stays as it
  is). The Car dashboard's Climate buttons call them, the watch through
  `script.watch_car_defrost_on` and `script.watch_car_defrost_off`. The
  board keeps the preset it last sent: after a climate off, Home Assistant
  still shows `Defrost` until defrost off.
- Hiding is not a permission: Settings still lists the controls to admins,
  and any account can still use them through the API.
- Outdoor temperature: the core Open-Meteo integration (added in the UI,
  zone Home), and the template sensor `sensor.temperature_exterieure` in
  `configuration.yaml`, which turns its attribute into a sensor with
  statistics.

## Light buttons

- Every Hue switch stays on the Hue bridge: it reacts at once, dims
  smoothly and works while Home Assistant restarts.
- `apps/home/config/light-scripts.yaml` adds one-tap scripts on top, for
  the watch (favourites and Shortcuts tiles), the phone app and the Lights
  dashboard: morning, dinner, evening, movie, bedtime, goodnight. The
  watch's `script.watch_lights_all_off` is the all-off button.
- A Hue scene where one exists (`scene.turn_on`, one call, the bridge sets
  each lamp); lamps by ID with brightness and colour temperature
  otherwise.
- Every button script ends at once: the watch stops a still-running script
  on the next tap. Bedtime leaves the staircase dim and starts
  `script.lights_staircase_off_later` with `script.turn_on`, which does not
  wait; that helper turns the staircase off 3 minutes later, and a second
  Bedtime restarts the 3 minutes. Goodnight cancels it.
- Goodnight leaves the night ball alone: it is in no house zone.
- All off turns off the lamps `sensor.lights_on` counts, one by one: no
  Hue group, nothing labelled Wall switch only.
- The lamps and scenes each script may touch are listed in
  `tests/test_home_lights.py`; a new target needs that list changed too.

### Wall-switch-only lamps

Some lamps are switched by their wall switch only; they sit in their own
Hue room, kept for changing their colour or strength in the Hue app. With
the wall switch off they are unreachable, which is expected, not a fault.

- In Home Assistant they carry the label Wall switch only
  (`wall_switch_only`), and so do the Hue groups and scenes that would
  drive them. They stay visible: the Lights dashboard's last section,
  Wall switch only, switches them by hand. The label lives in the entity
  registry (`/config/.storage`), not in git: the lamps are named after
  rooms.
- Everything resolves the label at runtime with
  `label_entities('wall_switch_only')`: `sensor.lights_on`, the watch's all
  off, and the dashboards' lights-on line, Needs attention, the Lights
  dashboard's Unavailable list and the System dashboard's Unavailable
  entities. The dashboard builder keeps labelled lamps and every group
  that holds one out of the rooms, the scenes and the All lights off
  button.
- No light button names them (`tests/test_home_lights.py`). To give a lamp
  back to the scripts and the all off, remove the label in Settings,
  Entities.

## Login

Keycloak, through the custom component
[hass-oidc-auth](https://github.com/christiaangoossens/hass-oidc-auth)
(`auth_oidc`), pinned by release tag in the `custom-components` init
container; Renovate bumps it and its one extra Python dependency (joserfc).
The same container installs `dreame_vacuum` (MOVA robot) and its one missing
dependency, mini-racer (V8, for the map). mini-racer is held at 0.12.4, the
last release whose musllinux aarch64 wheel is really musl, and needs
libatomic from Alpine's package (sha256-pinned, on `LD_LIBRARY_PATH`).
uv installs both from Home Assistant's musllinux wheel index first
(`UV_EXTRA_INDEX_URL` in the image), and fails when that index has not built
a release yet, so Renovate opens their updates only 3 days after the PyPI
release (`minimumReleaseAge`, `.github/renovate.json5`).

- Client `home-assistant` in realm `homelab`: public, PKCE S256, redirect URI
  `https://home.lilalala.com/auth/oidc/callback` (in
  `platform/keycloak/realm/clients.conf`).
- Keycloak group `HomeAssistantAdmins`: Home Assistant administrator, with
  OTP. Every other user who passes the gate (`admins`, `household`) gets a
  normal user. `hass-oidc-auth` maps one group to its admin role and sets the
  role only when it creates the user, at the first login: to make an
  existing user an administrator, change it in Home Assistant (Settings,
  People).
- Break-glass: the local `owner` account at
  `https://home.lilalala.com/?skip_oidc_redirect=true`, password in the
  operator's password manager.
- Mobile app: server `https://home.lilalala.com`; the app shows a 6-digit
  code and the address `https://home.lilalala.com/auth/oidc/device`, which
  the person opens in a browser, signs in to with Keycloak and confirms
  (hass-oidc-auth's device sign-in).

## Metrics

ServiceMonitor `home/home-assistant` scrapes `/api/prometheus` every 60 s with
a long-lived token of `owner` (client name `prometheus`), SOPS Secret
`home-assistant-prometheus`, key `token`. The `prometheus:` filter in
`configuration.yaml` exports only domains that describe the house. To rotate:
HA profile, Security, Long-lived access tokens; create a new one, then
`task secrets:edit -- apps/secrets/home-assistant-prometheus.sops.yaml`, then
delete the old token.

## MQTT

No anonymous clients. Users and passwords are the keys of the SOPS Secret
`mosquitto-users` (`apps/secrets/mosquitto-users.sops.yaml`); the ACL is
`apps/home/config/mosquitto/acl`. Adding a user: a key in the Secret and a
block in the ACL. The Home Assistant MQTT integration is added once in the UI:
broker `mosquitto.home.svc.cluster.local`, port 1883, user `homeassistant`.

## Zigbee

The operator's USB coordinator sits on a Raspberry Pi outside the cluster
and is shared over TCP by ser2net, so no node needs USB passthrough. The Pi is
not managed by GitOps.

1. Flash Raspberry Pi OS Lite (64-bit) with Raspberry Pi Imager; set the
   hostname `zigbee`, a user, and an SSH key in the Imager settings.
2. Static IP `192.168.1.20` (outside the DHCP pool `.50`-`.199`):

   ```sh
   sudo nmcli con mod "Wired connection 1" ipv4.method manual \
     ipv4.addresses 192.168.1.20/24 ipv4.gateway 192.168.1.1 ipv4.dns 192.168.1.1
   sudo nmcli con up "Wired connection 1"
   ```

   Expected: `ip -4 addr show eth0` lists `192.168.1.20/24`.
3. Install ser2net and find the adapter:

   ```sh
   sudo apt update && sudo apt install -y ser2net
   ls -l /dev/serial/by-id/
   ```

   Expected: one entry such as `usb-ITead_Sonoff_Zigbee_3.0_USB_Dongle_Plus_...-if00-port0`.
4. `/etc/ser2net.yaml` (replace the device path):

   ```yaml
   connection: &zigbee
     accepter: tcp,20108
     enable: on
     options:
       kickolduser: true
     connector: serialdev,/dev/serial/by-id/<adapter>,115200n81,local
   ```

   | Coordinator | Chip | Zigbee2MQTT `adapter` | Baud |
   |---|---|---|---|
   | SONOFF ZBDongle-P, SLZB-06 | TI CC2652P | `zstack` | 115200 |
   | SONOFF ZBDongle-E, SLZB-06M/07 | Silicon Labs EFR32MG21/24 | `ember` | 115200 |
   | ConBee II / III | deCONZ | `deconz` | 115200 |

5. `sudo systemctl enable --now ser2net`, then from the Mac:
   `nc -vz 192.168.1.20 20108`. Expected: `succeeded`.
6. ser2net has no authentication: anyone on the LAN can open the port. Accept
   only the nodes (pods leave through their node's IP):

   ```sh
   sudo apt install -y nftables
   sudo nft add table inet zigbee
   sudo nft add chain inet zigbee in '{ type filter hook input priority 0; }'
   sudo nft add rule inet zigbee in tcp dport 20108 ip saddr '{ 192.168.1.238, 192.168.1.239, 192.168.1.240, 192.168.1.247 }' accept
   sudo nft add rule inet zigbee in tcp dport 20108 drop
   sudo sh -c 'nft list ruleset > /etc/nftables.conf' && sudo systemctl enable nftables
   ```

Then enable Zigbee2MQTT in one PR: set `ZIGBEE2MQTT_CONFIG_SERIAL_ADAPTER` in
`apps/home/zigbee2mqtt.yaml`, `replicas: 1`, and add `zigbee2mqtt-data`
(network key, coordinator backup, device list) to `apps/home/backup.yaml`.
Pairing is in the frontend: `kubectl -n home port-forward svc/zigbee2mqtt 8080`,
then http://localhost:8080, "Permit join".

Alternative: a network coordinator (SMLIGHT SLZB-06, Ethernet + PoE) speaks
the same TCP serial protocol on port 6638; only `serial.port` changes. It
removes the Pi but costs a new device.

## Devices

| Device | Integration | Local or cloud | Setup |
|---|---|---|---|
| Philips Hue lights | Philips Hue (bridge) | Local | Fixed IP on the bridge (`192.168.1.185`, its `toCIDR` rule on TCP 443), add the integration by IP, press the bridge button |
| MOVA V70 robot vacuum | Dreame Vacuum, community (HACS) integration [dreame-vacuum](https://github.com/Tasshack/dreame-vacuum) | Cloud | Add the integration in the UI with the MOVAhome account (the robot's app login); vacuum, map, rooms and consumables show up as entities |
| Plant sensors (~10, Zigbee) | Zigbee2MQTT, MQTT discovery | Local | Pair in Zigbee2MQTT; moisture and battery show up as entities in Home Assistant |
| Honeywell heating controller | Honeywell evohome (core, YAML only) | Cloud (TCC API, polled every 5 min) | The Honeywell Home login is in the sealed Secret `evohome` (`apps/secrets/evohome.sops.yaml`), read by `configuration.yaml` with `!env_var`; one `climate` entity per zone |
| Smoke alarms (brand TBD) | Depends on the brand: Zigbee models through Zigbee2MQTT; gateway models through their cloud | Local if Zigbee | Pick a Zigbee model for new purchases |
| Wi-Fi cameras | ONVIF, streams by RTSP | Local | Enable RTSP/ONVIF in the camera's app, fixed IP; recordings later in Frigate |
| Video doorbell (to buy) | ONVIF/RTSP, or the vendor's local integration | Local | Buy a model with local RTSP/ONVIF; avoid cloud-only doorbells |
| Geberit AquaClean | Bluetooth LE, community integration | Local | An ESP32 near the toilet running ESPHome `bluetooth_proxy`, added by IP; the AquaClean protocol needs a community (HACS) integration, check its state before relying on it |
| Fridge (hOn app) | hOn, community (HACS) integration | Cloud | hOn account login; no local API |
| EV charger | Local API, read-only, through evcc | Local | On the home Wi-Fi, a DHCP lease (`192.168.1.156`); evcc reads its status and power ([runbooks/car-charging.md](runbooks/car-charging.md#the-wall-chargers-address-changes)) |
| Car | Bluetooth key board, local | Local | [Charging](#charging); the board in [runbooks/esphome-devices.md](runbooks/esphome-devices.md#the-car-key-board) |
| Solar inverter | ESPHome, through the solar bridge (classic Bluetooth) | Local | [Energy](#energy); hardware and go-live in #2005 |
| Utility smart meter | The grid reader's core integration (a ready-made P1 reader on the DSMR P1 customer interface) | Local | [Energy](#energy); the interface is on (plain DSMR); hardware and go-live in #2006 |

Local devices added by IP need an egress rule first: the `home` namespace
enforces egress default-deny, so add the device's address and port as a
`toCIDR` rule to `home-assistant` in
`infrastructure/network-policies/70-home.yaml`. This holds on 443 too: the
HTTPS rule to the internet excepts the private ranges, the LAN included.

Custom (HACS) integrations go in like `auth_oidc`: a pinned release installed
by the `custom-components` init container, not through the HACS UI.

## Energy

Two devices on the 2.4 GHz Wi-Fi bring the energy data to Home Assistant,
from local interfaces only:

| Reader | Address | Reads | Home Assistant |
| --- | --- | --- | --- |
| Solar bridge (`esphome/solar-bridge.yaml`) | `192.168.1.21`, in its firmware | The solar inverter over classic Bluetooth, every 30 s while the sun is up | Core ESPHome integration, device `Solaire` |
| Grid reader, a ready-made P1 reader with a local API | A DHCP reservation on the router | The utility smart meter's DSMR P1 customer interface (RJ12), which powers it; polled every 5 s | The reader's core integration, device `Réseau` |

- The solar bridge is an original ESP32 (only that variant has classic
  Bluetooth). Its address is fixed in the firmware, outside the router's
  DHCP pool, with no gateway and no DNS server, so it has no route off the
  subnet. It has no web server, hotspot, mDNS or MQTT. Its native API
  needs an encryption key, and OTA a password. It only reads: its
  firmware has no button, switch, number or select. The inverter package
  (the community component, pinned by SHA) is inside the build secrets,
  so the repo names no device. The build applies a sealed patch to that
  component: after a rejected inverter password the bridge makes no
  further logon until it is powered off. Its clock comes from Home
  Assistant over the native API, so the component's night mode keeps it
  off the inverter from 30 minutes after sunset to sunrise. After 90
  minutes of daylight without inverter data it reboots itself, at most
  twice a day ([Recovery](#recovery)).
- The grid reader runs its vendor's firmware. It was set up once in the
  vendor's phone app (Wi-Fi and the `Local API` switch); Home Assistant
  reads it over the local API v2 (HTTPS, a token from a button press)
  when the reader offers it, else v1 (HTTP). Its cloud connection is off.
  Its product and integration name are in the operator's local inventory.
  Setup and repairs: [runbooks/grid-reader.md](runbooks/grid-reader.md).
- Entities:
  - `sensor.solaire_puissance` (W) and `sensor.solaire_production_totale`
    (kWh, which ignores zeros and decreases);
  - `sensor.reseau_power` (net, import minus export);
  - the per-tariff counters `sensor.reseau_energy_import_tariff_1`, `_2`
    and `sensor.reseau_energy_export_tariff_1`, `_2`.

  The grid entity names are the integration's, shown in French by Home
  Assistant. The full list is in [Entities](#entities), and
  `tests/test_home_energy.py` holds the mapping.
- Energy dashboard: `apps/home/config/energy-store.json` is written over
  `/config/.storage/energy` by the `config` init container on every start.
  It has one solar source and two grid sources, `Tarif HT` (register 1,
  with the net power) and `Tarif BT` (register 2), with no costs, and one individual device, the car
  (`sensor.voiture_energy_added`). A change made in the UI is lost at
  the next start; change the file in a PR instead.
- The solar source is in the store before the bridge is online, so the
  dashboard shows solar as soon as its entities appear. Until then
  Settings, Dashboards, Energy reports `sensor.solaire_production_totale`
  as not defined; that is expected.
- The car's energy is the energy added in the current charging session,
  which the car sends without a state class. `homeassistant.customize`
  in `configuration.yaml` makes it `total_increasing`, so a new session
  counts as a meter reset and the statistics add the sessions up. The
  board reads the car only near the house: a session charged elsewhere
  shows up when the car comes back, as if charged at home.
- Grafana reads the long-term statistics through the datasource
  `ha-statistics`, logged in as `ha_statistics_reader`. The role's table
  grants are not CloudNativePG's: the PostSync Job
  `statistics-reader-setup` grants them on every `home` sync, then loads
  the tariff periods from the sealed `energy-tariffs` into
  `homelab.tariffs` (one row per period: start day, normal and reduced
  price). A file that does not load keeps the previous rows and logs
  `FAIL: tariffs.csv not loaded`; the sync goes on. The role never sees
  `states`, which holds presence and location attributes.
  `tests/test_ha_statistics_reader.py` keeps it read-only.
- Recorder: the grid reader's per-phase entities and its two totals are
  excluded (`recorder.exclude` in `config/configuration.yaml`) to bound
  the rows of its 5 s poll; the dashboard reads the per-tariff counters.
- Egress: `toCIDR` rules in `home-assistant`
  (`infrastructure/network-policies/70-home.yaml`): TCP 6053 to the solar
  bridge and the car key board; TCP 80 and 443 to the grid reader once its address is reserved
  (#2006). Home Assistant connects out, and nothing on the LAN connects
  in ([Reaching the boards](#reaching-the-boards-from-the-cluster)).
- Alerts, all `action: review`:
  - [EnergyReaderDown](runbooks/alerts/EnergyReaderDown.md): a reader has
    been offline for 1 hour.
  - [EnergyReadingsMissing](runbooks/alerts/EnergyReadingsMissing.md): no
    grid power for 1 hour, or no solar power above 0 W for 2 days.
  - [SolarBridgeNotConnected](runbooks/alerts/SolarBridgeNotConnected.md):
    the solar bridge has not stayed connected to the inverter for an hour
    of daylight.
- Recording rules for the Grafana Home dashboards (the public dashboard
  reads no house value):
  `home:solar_power_watts:max` (W, `sensor.solaire_puissance`),
  `home:solar_energy_today_kwh:max` (kWh,
  `sensor.solaire_production_journaliere`, reset at Zurich midnight) and
  `home:solar_energy_month_kwh:max` (kWh,
  `sensor.solaire_production_mensuelle`, reset at the start of the Zurich
  month). No rule reads a grid entity.
- The solar bridge's build, flash, logs and key rotation are in
  [runbooks/esphome-devices.md](runbooks/esphome-devices.md); the grid
  reader's setup in [runbooks/grid-reader.md](runbooks/grid-reader.md).
  The hardware and its go-live checks are in #2005 (solar bridge) and
  #2006 (grid reader).

### Entities

Home Assistant derives each entity ID from the device name and the entity
name: lowercase, accents dropped, other characters to `_`.
`tests/test_home_energy.py` computes the solar bridge's IDs the same way
from its firmware and holds the grid reader's as a list, so the energy
store, the rules, the recorder exclusion and the firmware cannot drift
apart.

| Device | Name | Entity ID | Unit, class | Rate |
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
| Réseau | Wi-Fi SSID | `sensor.reseau_wi_fi_ssid` | text, diagnostic: the reader is reachable | 5 s |
| Utility meter | Solaire production journalière | `sensor.solaire_production_journaliere` | kWh, solar since Zurich midnight | with the solar total |
| Utility meter | Solaire production mensuelle | `sensor.solaire_production_mensuelle` | kWh, solar since the start of the Zurich month | with the solar total |
| Template | Température intérieure | `sensor.temperature_interieure` | °C, temperature, measurement: the house reading of `climate.home` | on change |

The two utility meters (`utility_meter` in `config/configuration.yaml`)
count `sensor.solaire_production_totale` per calendar day and month in Home
Assistant's time zone; the inverter's own daily counter cannot, as the
inverter sleeps at night. Both started at 0 on
the day they were added, so the first month is partial.
`sensor.temperature_interieure` gives the heating's house reading
long-term statistics.

The grid rows are the integration's after the device is renamed `Réseau`
([runbooks/grid-reader.md](runbooks/grid-reader.md)). The solar total drops
a reading of 0 and any reading below the last one since boot, and power
readings outside 0-20000 W are dropped, so a Bluetooth glitch cannot look
like a counter reset. The grid totals have no such filter: after a meter
swap Home Assistant counts a new cycle (`total_increasing`). If Home
Assistant registers an entity under another ID, `hass_entity_available`
has no such entity; a PR then follows the new ID in the energy store, the
rules, the recorder exclusion and the test's mapping.

Recorder load: Home Assistant writes a row only when a value changes. Grid
power every 5 s (17,280 a day), the active import or export counter at
most as often, the solar values about every 30 s in daylight and the Wi-Fi
signal every 60 s come to about 43,700 rows a day at most. Recording the
grid totals and the per-phase entities would add 17,280 each.

### Reaching the boards from the cluster

Home Assistant connects out to each device; nothing on the LAN connects
in. The pod's traffic leaves with its node's address, which is on the
devices' subnet, so they need no route back. The `toCIDR` rules in
`home-assistant`'s egress (`infrastructure/network-policies/70-home.yaml`):

| Device | Rule | In git |
| --- | --- | --- |
| Solar bridge, car key board | one rule, `192.168.1.21/32` and `192.168.1.23/32`, TCP 6053 (native API) | yes |
| Grid reader | its reserved `/32`, TCP 80 (local API v1) and 443 (v2) | yes |
| Hue bridge | `192.168.1.185/32`, TCP 443 | yes |

The HTTPS rule to the internet (`0.0.0.0/0` on 443) excepts the private
ranges, so it reaches no LAN device. `tests/test_home_energy.py` requires
the 6053 rule to match the boards' addresses in their firmware, the Hue
bridge's rule, at most one other `toCIDR` rule, a `/32` on 80 and 443, and
the private ranges excepted; it fails if any other Cilium policy under
`infrastructure/network-policies/` or `apps/` names `192.168.1.23`. No
ingress rule and no LoadBalancer.

Addresses: `192.168.1.21` and `192.168.1.23` are in the device range
`.21`-`.49`, outside the router's DHCP pool (`.50`-`.199`), and set in
each firmware's `wifi.manual_ip` with gateway `0.0.0.0` and no DNS
server. The grid reader
has no static address setting and the router cannot reserve outside its
pool, so it gets a DHCP reservation inside the pool. An address change
shows as `EnergyReaderDown{reader="grid"}`; the runbook moves the rule and
the integration entry.

### Alerts and recording rules

`platform/kube-prometheus-stack/routes/home-energy.yaml`, PrometheusRule
`homelab-home-energy`, tested by `tests/prometheus/home_energy_test.yaml`;
the alerts route to `null` (`tests/alertmanager/routes.txt`).

| Rule | Reader | Expression, in words |
| --- | --- | --- |
| `EnergyReaderDown` | solar | `hass_binary_sensor_state` of `binary_sensor.solaire_statut` at 0 for 1 hour |
| `EnergyReaderDown` | grid | `hass_entity_available` of `sensor.reseau_wi_fi_ssid` at 0 for 1 hour |
| `EnergyReadingsMissing` | solar | no solar power above 0 W for 2 days while the bridge is online, and the bridge was already reporting 2 days ago |
| `EnergyReadingsMissing` | grid | no grid power series for 1 hour while the reader's SSID entity is available |
| `SolarBridgeNotConnected` | solar | more than 20 changes of `sensor.solaire_connexion_bluetooth` in the last hour, for 1 hour, while the sun is up now and was up 1 hour ago |
| `home:solar_power_watts:max`, `home:solar_energy_today_kwh:max`, `home:solar_energy_month_kwh:max` | solar | power, today and this month (the two utility meters); read by the Grafana Home dashboards, not by the public dashboard |

- ESPHome's status sensor stays available while the board is offline; its
  state is the connection, so `hass_binary_sensor_state`, not
  `hass_entity_available`, says whether the bridge is online. The grid
  reader's SSID comes from the reader itself: it is `unavailable` only
  while Home Assistant cannot reach the reader, while the power goes
  `unknown` when the meter sends nothing.
- Every expression needs a reader's status series, which appears only when
  the reader is added, so nothing fires before. A reader offline fires
  `EnergyReaderDown` only. With Home Assistant down there is no `hass_*`
  series at all, and its own probe already pages.
- Solar waits 2 days because a snowy or very dark winter day can stay at
  0 W; the window spans the nights. The `offset 2d` term keeps it silent
  for a board added less than 2 days ago.
- The Bluetooth link to the inverter has no state metric: a bridge that
  cannot reach the inverter cycles its connection entity about 45 times an
  hour, a connected one a few times a day. Daylight is Home Assistant's
  sun, up when `sensor.sun_next_setting` comes before
  `sensor.sun_next_rising`; it must be up for the whole counted hour, so
  the retries of the night before the inverter wakes do not count.
- Grid waits 1 hour: the meter sends every second, so an hour without power
  while the reader answers means the interface was switched off, the
  reader sits loose, or the utility changed or encrypted the format.
- `tests/test_home_energy.py` fails if a recording rule selects a `reseau_`
  entity.

### Firmware

| Path | Holds |
| --- | --- |
| `esphome/common.yaml` | Shared settings: no web UI, no fallback hotspot, no mDNS, no internet client |
| `esphome/solar-bridge.yaml` | The solar bridge (original ESP32); the inverter package comes from the build secrets |
| `esphome/lib/recovery.h` | When the solar bridge reboots itself ([Recovery](#recovery)); the build copies it into the patched inverter component |
| `esphome/lib/recovery_test.cpp` | Its rules, compiled and run by `tests/test_esphome_recovery.py` |
| `esphome/car-key.yaml` | The car key board (ESP32-S3); the car package comes from the build secrets |
| `esphome/ci/inverter-stub.yaml` | Stands in for the inverter package in CI and the tests: the same entity names, units and classes, no vendor component |
| `esphome/ci/car-stub.yaml` | Stands in for the car package in CI and the tests: no entities, no vendor component |
| `esphome/requirements.in`, `requirements.txt`, `overrides.txt` | ESPHome, locked with hashes; Renovate (`pip-compile`) reruns the lock's header command |
| `esphome/secrets/esphome.sops.yaml` | The build secrets, never applied to the cluster; `.example` beside it. Keys: the boards' ESPHome `secrets.yaml`, the inverter package (`inverter.yaml`), the patch to the inverter component (`inverter.patch`), the car package (`car.yaml`) and the listener package (`car-listener.yaml`) |

The packages name the vendors (their community components and YAML
keys), so each is one encrypted value in the build secrets, its code
pinned by full commit SHA, and written to disk only inside the build
script's temporary directory. No YAML file under `esphome/` outside
`secrets/` has an `external_components` key. The solar bridge is built
from a local copy of the inverter component at its pinned SHA with the
sealed patch `inverter.patch` applied, never from the component as
published. The listener package scans
for the car's Bluetooth address before the car package can be built; it
holds no key.

#### Recovery

The solar bridge reboots itself when it has published no inverter data
for 90 minutes of daylight. The decision is `esphome/lib/recovery.h`; the
sealed patch calls it once a second from the ESPHome main loop, outside
the Bluetooth protocol task, so it runs while that task is stuck.

- Never without a valid clock (Home Assistant's time after each boot),
  never at night (the component's night mode: sunrise to 30 minutes after
  sunset, from Home Assistant's `zone.home`), never while the auth latch
  holds.
- The 90 minutes restart on every new sample, at night, without a clock
  and after every boot. In December the inverter wakes about 75 minutes
  after sunrise, inside that window.
- At most 2 reboots a local day, so at least 90 minutes apart. The count
  is in RTC memory: kept over software resets, cleared by a power-off.
- The reboot is `esp_restart()`, a reset of the whole chip with its
  Bluetooth controller, which is what a power cycle did.
- The auth latch is in RTC memory too, as a hash of the password: after
  a software reset (recovery, watchdog, crash) the board makes no logon
  while the stored hash matches its password, so a recovery reboot never
  brings a second logon with a rejected password. A power-off clears it
  (one attempt per power-on); a new password in new firmware gets its
  attempt.
- A hung main loop: ESPHome's task watchdog (5 s, on the loop task)
  resets the chip.
- Not covered: a board that no longer answers at all
  ([EnergyReaderDown](runbooks/alerts/EnergyReaderDown.md)), and a fault
  two reboots do not clear
  ([SolarBridgeNotConnected](runbooks/alerts/SolarBridgeNotConnected.md)).
- Log lines: `recovery: <reason>, <n> s without data, <n>/2 reboots today,
  reset reason <n>` every 10 minutes (`data`, `armed`, `night`, `no
  clock`, `latched`, `capped`), and `recovery: rebooting the board after
  90 min without inverter data in daylight (<n>/2 today)`. A failed
  protocol init logs the Bluetooth writes confirmed and failed since the
  connection, and the congestion flag.

On 2026-12-23 the bridge stopped getting answers to its protocol init
after a night of reconnects; one power cycle on 2026-12-25 fixed it. The
clock removes the night of reconnects; the reboot replaces the power cycle.

#### Build script

`scripts/esphome.sh <command> <solar-bridge|car-key> [--device <port|address>] [--listen] [--out <file>]`:

| Command | Does |
| --- | --- |
| `config` | Validates the configuration and runs the guards |
| `compile` | `config`, then builds the firmware |
| `upload` | `compile`, then flashes: USB with `--device /dev/cu.<port>`, otherwise OTA to the board's address |
| `logs` | Streams the board's log over the native API |
| `key` | Copies the board's API key to the clipboard, printing only `copied the <board> API key` |
| `factory` | `compile`, then copies the full flash image (for the first flash in a browser) to `--out <file>`: a new file, mode 600, outside the repository and the main checkout, because it holds the Wi-Fi password and the board's keys; prints its SHA-256 |

`--listen` (`car-key` only) builds the listener package in place of the
car package. A relative `--out` is taken from the directory the script
was run in.

1. Tools: `yq`, and `uv` or `python3` 3.11 or later; `sops` only when it
   decrypts; `git` for the solar bridge's real package; `pbcopy` only for
   `key`. Missing: exit 2 naming the tool.
2. ESPHome in a virtualenv under
   `${XDG_CACHE_HOME:-$HOME/.cache}/homelab-esphome/<hash of the lock>`,
   installed with `--require-hashes`.
3. A private working directory from `mktemp -d`, removed by a `trap` on
   exit; ESPHome's build directory is inside it, so no generated source
   with secrets survives.
4. The build secrets decrypted into it. `ESPHOME_STUB=1` (CI, tests)
   skips SOPS, generates values in the right formats and uses the stub;
   `ESPHOME_STUB=secrets` generates the secrets but decrypts the board's
   real package. `upload`, `logs` and `key` refuse either stub mode
   (exit 2).
5. Every secret is checked: Wi-Fi name 1-32 bytes, password 8-63
   characters, the API key base64 of 32 bytes, the OTA password 32 hex
   characters; for the solar bridge the inverter's Bluetooth address and
   password, for the car key board the VIN (17 characters, no I, O or Q)
   and the car's Bluetooth address. Each board checks only its own keys
   and the Wi-Fi. Every `ref:` of `external_components` and, in the car
   packages, of `esp32.framework.components` is a 40-hex commit SHA. A
   `<placeholder>` fails `compile`, `upload`, `logs` and `factory`;
   `config` replaces it with a stub value and says so. With `--listen`,
   the car's Bluetooth address may still be a placeholder. Errors name
   the key, never the value.
6. The solar bridge's real package (not `ESPHOME_STUB=1`): its one
   `external_components` entry is cloned with `git`, checked out at its
   SHA, `inverter.patch` applied (`git apply --check` first; failure:
   `secret inverter.patch: does not apply at the pinned ref`), and the
   package pointed at the local copy. The patched source must hold the
   auth-failure latch (`guard latch`) and include and call the recovery
   (`guard recovery`); `esphome/lib/recovery.h` is copied into each of its
   components. The component's URL is never printed.
7. `esphome config`, then the guards on its output. The solar bridge
   defines no `button`, `switch`, `number` or `select` (`guard read-only`),
   and its entity names equal the stub's (`guard entities`). On the car
   key board every `role` is `DRIVER` (ESPHome shows the component's
   default, also the driver role, when none is set); the listener must
   have no `role` at all (`guard role`).
   Any failure: exit 1.
8. The command itself. For the solar bridge's real package, `compile`,
   `upload` and `factory` then check every `firmware*.bin` of the build
   for the latch's and the recovery reboot's log texts, print `firmware
   <name> sha256 <hash>` per image, `guard latch: ok` and `guard recovery:
   ok`; a miss exits 1 before anything is uploaded or copied.

#### CI

`scripts/ci/esphome-check.sh`, the `ci` job `esphome`, writes
`checked=false` and exits 0 unless the change touches `esphome/`,
`scripts/esphome.sh` or the check itself; otherwise it runs
`ESPHOME_STUB=1 scripts/esphome.sh config <board>` for `solar-bridge` and
`car-key`, with no age key (`--all` runs both whatever changed).
`esphome config` does not compile, so CI needs no toolchain; compiling
happens on the Mac before each flash. An ESPHome update from Renovate
automerges on a green `ci` and changes no board until someone runs
`upload`. The components' SHAs are inside the build secrets, invisible
to Renovate ([inverter](runbooks/esphome-devices.md#updating-the-inverter-component),
[car key](runbooks/esphome-devices.md#updating-the-car-key-component)).

### Invariants

| Invariant | Enforced by |
| --- | --- |
| No device brand, model, count or room in git | The encrypted packages; `tests/test_esphome.py` (no `external_components` key under `esphome/`) |
| The solar bridge only reads the inverter | No `button`, `switch`, `number` or `select`: `tests/test_esphome.py` on the committed files, `guard read-only` on the decrypted package |
| A rejected inverter password is not retried | The sealed `inverter.patch`; `guard latch` on the patched source and on every firmware image before an upload (`tests/test_esphome.py` tests the guard) |
| The solar bridge reboots itself only in daylight, at most twice a day, never while latched | `esphome/lib/recovery.h` (`tests/test_esphome_recovery.py`); `guard recovery` on the patched source and on every firmware image |
| The car key has the driver role | `guard role` on the decrypted package: every `role` is `DRIVER`, none in the listener (`tests/test_esphome.py` tests the guard) |
| The boards make no outbound connection and offer no UI | No `mqtt`, `http_request`, `web_server`, `captive_portal`, fallback access point, `sntp` or `dashboard_import`, mDNS off, gateway `0.0.0.0` and no DNS server; the solar bridge's clock comes from Home Assistant (`tests/test_esphome.py`) |
| Board access needs a secret | The native API encryption key and the OTA password, from `!secret` (`tests/test_esphome.py`) |
| Only Home Assistant reaches the readers from the cluster | The `home-assistant` policy (`tests/test_home_energy.py`); no other `home` pod has such a rule |
| The grid reader sends no readings out | Its `Cloud connection` switch off (#2006) |
| The Energy dashboard's statistics exist | No entity of the energy store in the recorder exclusion (`tests/test_home_energy.py`) |
| The Energy dashboard is git | The `config` init container's overwrite on every start |
| The Overview shows none of the car's risky controls | `hide-car-controls.py` in the `config` init container on every start (`tests/test_home_car_controls.py`) |
| Consumption is never public | No grid recording rule (`tests/test_home_energy.py`); the homelab-dashboard collector's allow-list |

## Who does what

Three tools share the car and the house's electricity. Each has one job:

| Tool | Does | Holds |
| --- | --- | --- |
| evcc, https://charge.lilalala.com | Decides when and how fast the car charges: Solar, Plan or Fast | The tariff, the solar forecast, the charging sessions and their cost (`evcc.db`) |
| Home Assistant, https://home.lilalala.com | Reads the house's sensors: solar through the solar bridge, grid through the grid reader, the car through the car key board, heating. Feeds evcc the grid, solar and car values over MQTT and carries out evcc's commands to the car. Its charging buttons (Car dashboard, watch) only tell evcc the choice | The sensors' history and long-term statistics (the recorder, `home-assistant-postgresql`) |
| Grafana, https://grafana.lilalala.com | History and analysis: the dashboards "Home" (the overview: today, this month and 30 days, with links down), "Home / Energy" (solar, consumption, grid, car and the import cost per grid register, over days, months and seasons), "Home / Heating" (zones against their targets), "Home / Car" (per month and against the weather) and "Home / Lights" (lamp-hours) | Nothing of its own: it reads 30 days of Prometheus metrics and, through the datasource `ha-statistics`, Home Assistant's long-term statistics and the tariff periods (`homelab.tariffs`) |

Where to go:

- Pick Solar, Plan or Fast: Home Assistant's Car dashboard, the watch or
  evcc's UI. All three set the same thing in evcc.
- Today's charge, the plan and past sessions with their cost: evcc.
- The house now (solar, grid, heating, the car's battery): Home Assistant.
- Weeks and months back: Grafana.

A plan does not read the solar forecast (an evcc limitation): sun counts
once it shines, and the plan buys the rest from the grid in the cheapest
hours before 06:00
([runbooks/car-charging.md](runbooks/car-charging.md#charging-choices)).

## Charging

evcc (namespace `evcc`, `apps/evcc/`, UI at https://charge.lilalala.com
behind Keycloak, groups `admins` and `household`) decides how much current
the car may draw. The wall charger has no control interface, so evcc
commands the car.

```mermaid
flowchart LR
  evcc[evcc] -- "car-cmd/charge, current, wakeup" --> mq[Mosquitto]
  mq --> bridge[Command bridge in Home Assistant] -- "switch, number, button" --> ck[Car key board .23] -- Bluetooth --> car[Car]
  car --> ck --> ha[Home Assistant] -- "state stream ha-state/#" --> mq --> evcc
  gr[Grid reader] --> ha
  sb[Solar bridge .21] --> ha
  evcc -- "HTTP 80, read-only" --> wc[Wall charger .156]
```

- The car key board is an ESP32-S3 running ESPHome with a community
  component for the car's Bluetooth key protocol. Its key has the car's
  driver role, because the charging-only role did not pair; evcc still
  commands only charging (start and stop, current, charge limit) through
  the Mosquitto ACL and the command bridge. `guard role` in
  `scripts/esphome.sh` refuses any other role. Home Assistant is its only client, over the encrypted
  native API; an offline board raises `CarKeyOffline` (review).
- The command bridge (`apps/home/config/evcc-automations.yaml`) turns
  `car-cmd/charge` (`true` or `false`) into `switch.voiture_charger`,
  `car-cmd/current` (an integer from 1 to 16) into
  `number.voiture_charging_amps` and `car-cmd/wakeup` into
  `button.voiture_wake_up`. Any other payload is ignored with a warning in
  the Home Assistant log.
- The state stream (`mqtt_statestream`) publishes, retained, the car's
  battery level, charge limit, current and charge state
  (`sensor.voiture_iec_61851`, evcc's status), and evcc's two meters,
  grid power (`sensor.reseau_power`, positive while importing) and solar
  power (`sensor.solaire_puissance`), under
  `ha-state/<domain>/<object_id>/state`. Mosquitto keeps no retained
  message across a restart, so Home Assistant republishes them on every
  reconnect to the broker. evcc's own state comes back as the MQTT
  sensors `Puissance de charge`, `Energie de la session`,
  `Charge plan target` and `Charge plan time` and the select
  `Mode de charge`; `sensor.charge_choice` names the choice (Solar, Plan,
  Fast or Off). The scripts `charge_solar`, `charge_plan` and
  `charge_fast` (`apps/home/config/evcc-scripts.yaml`) only publish evcc's
  MQTT setters for the three choices
  ([runbooks/car-charging.md](runbooks/car-charging.md#charging-choices)).
- Only `homeassistant` and `evcc` may publish to `car-cmd/#` (the
  Mosquitto ACL). evcc's egress is DNS, Mosquitto, the wall charger's
  local API (TCP 80), which it only reads, and HTTPS to public addresses
  for the solar forecast (Open-Meteo,
  [runbooks/car-charging.md](runbooks/car-charging.md#solar-forecast)).
- Configuration: the whole `evcc.yaml` is sealed in
  `apps/secrets/evcc-config.sops.yaml`; the minimum and maximum current
  are the only settings in `evcc.db`. Both in
  [runbooks/car-charging.md](runbooks/car-charging.md).

Charging defaults (owner, 2026-12-09):

| Setting | Value |
| --- | --- |
| Default mode | solar only (`smart`, with always charge off): the car charges only from the surplus, and evcc applies it again on every unplug |
| Fast mode (`now`) | by hand, in evcc's UI or with the `Charge: fast` button; grid power included; ends on unplug or an evcc restart |
| Grid top-up | none: `enable` and `disable` thresholds 0, evcc's default delays (start after 1 minute of export above the minimum power, stop after 3 minutes of import) |
| Minimum state of charge from the grid, charge plans | none by default; Plan on request (90% by the next 06:00) |
| Charge limit | 90%, the car's own, kept by the car without evcc |
| Minimum and maximum current | 1 A and 15 A, in `evcc.db` |
| Charger | the wall charger's local API, read-only: the car's connection, power and session energy |

The wall charger charges on three phases, so the floor at 6 A is about
4.1 kW: on a winter day the surplus rarely reaches it, and the car then
charges only in fast mode.

`evcc-data` (the volume holding `evcc.db`) is backed up nightly by
`evcc-backup` and pruned monthly by `evcc-prune`
([backups.md](backups.md)).

## Car data

The car key board sees the car only within Bluetooth range of the house.
While the car is awake it reads, among others, the battery level, the
range, the energy added in the current charging session, the outside
temperature and the odometer; it never wakes the car to read, and keeps
the last values while the car is away. Speed, position, the car's own
trip meters and its charging history are not available over this
protocol. Everything below is derived in `configuration.yaml` from those
values, with no vendor cloud.

| Entity | What it is |
| --- | --- |
| `sensor.car_odometer` | The odometer in km, never lower than its last value, so a glitch cannot count as a meter reset; distance per day, week and month in statistics graphs |
| `sensor.car_battery_energy_per_percent` | kWh per battery percent: energy added divided by percent added, at the end of every home session that added at least 10 points. Both numbers are the car's, so it follows the battery's ageing |
| `sensor.car_trip` | The last trip's km; attributes: battery points used, energy (points times the calibration), kWh/100 km, % per 100 km, minutes away, outside temperature at the end, whether it charged on the way |
| `sensor.car_trip_consumption` | The last trip's kWh/100 km, with statistics |
| `sensor.car_driving_distance`, `sensor.car_driving_energy` | Totals over the trips that have a consumption |
| `sensor.car_charged_energy` | Every session's energy added, summed: the session energy goes back to 0 at each session, or straight to a lower value when the car comes back from a session away. It also drifts down by small steps for hours after a session, so only a drop of more than 10 % counts as a new session (Home Assistant's own reset rule) |
| `sensor.car_consumption_30_days` | Driving energy over driving distance, last 30 days |
| `sensor.car_charged_consumption_30_days` | Charged energy over odometer distance, last 30 days: also counts idle drain and heating while parked; wall-side losses are not in it (the car counts at the battery) |

Battery level, range and outside temperature have a state class through
`customize`, so their hourly means are kept for good; with the 30-day
consumptions, that shows a change over the months and winter against
summer. Every trip sets `sensor.car_trip_summary` to one line of text
(for example `12.4 km, 2.1 kWh, 16.9 kWh/100 km, 2 °C, 48 min away`), so
the logbook lists the trips; the logbook card leaves out sensors with a
unit, such as `sensor.car_trip`.

A trip opens when the odometer moves and closes when it has not moved for
20 minutes (`idle_minutes`). The board sees a car leave and come back,
not the stops in between, so a trip is a home-to-home loop. Limits:

- A trip longer than 20 minutes closes once while the car is away: a
  close under 1 km is not reported and carries its start into the next
  trip (within 12 hours).
- Battery and session energy at the start are the last values that held
  for 2 minutes at home: the car often comes back with its new odometer
  and battery in the same reading.
- A trip that charged on the way (session energy up by more than 0.1 kWh
  or down by more than 10 %, or the battery rose) has no consumption. A session charged away from home shows up
  when the car is back, as if at home, and only the last such session
  counts.
- Trip energy is unknown until the first home session of at least 10
  points sets the calibration; % per 100 km is there from the first trip.
- A restart of Home Assistant within 20 minutes of a trip's last move
  keeps the trip open until the next move.
- Consumption per hour of driving is not possible: minutes away include
  the stops.

The board's odometer entity is disabled by its integration; it was
enabled once in the entity registry, and the history starts on that day.
Older data does not exist locally.

## Backups

- Recorder: WAL archiving and a daily base backup to S3 (Barman Cloud plugin,
  `apps/home/cnpg-backup.yaml`), plus a nightly `pg_dump`.
- CronJob `home-assistant-backup` (05:40) copies the dump and
  `home-assistant-config` to the restic repository `home/configs`; the PreSync
  hook runs it before a sync when the last one is older than 24 h. Details and
  restore in [backups.md](backups.md).
- Mosquitto: nothing to back up (config in git, users in SOPS, no persistence).

## Next

- Zigbee2MQTT scale-up once the Pi is online (above).
- Frigate NVR for the cameras and the doorbell (needs storage sizing and,
  ideally, the RK3588 NPU).
- The Home Assistant MCP server integration, for an assistant with read-only
  access.

## Why it is like this

- The coordinator is on a Pi over TCP, not on a node: USB passthrough would
  pin Zigbee2MQTT to one node and needs a privileged pod. The alternative, a
  network coordinator, is kept as the upgrade path.
- The recorder is on CloudNativePG, not SQLite on the config volume: WAL
  archiving and point-in-time recovery like every other database here.
- No `hostNetwork`: discovery is the only thing it buys, and every device here
  can be added by IP. Kept out so Home Assistant stays a normal pod under
  `restricted` Pod Security.
- SSO through hass-oidc-auth: Home Assistant has no built-in OIDC. The
  component has stable, tagged releases and asks for no client secret. The
  local `owner` account stays for when Keycloak is down.
- The inverter through an ESPHome board, not MQTT: the inverter is not on
  the network and speaks classic Bluetooth only, which Home Assistant's
  Bluetooth proxy (BLE only) cannot reach. The native API is encrypted per
  board, Home Assistant connects out, and Mosquitto stays in the cluster.
  Rejected: a Linux board or Arduino firmware publishing over MQTT, which
  needs a LAN-facing broker; a Bluetooth adapter on a node, which sits in
  the rack, metres out of range. The fallback, if the bridge fails its
  7-day trial in #2005, is the inverter vendor's network module fitted by
  an electrician
  ([runbooks/esphome-devices.md](runbooks/esphome-devices.md#the-inverter-fallback)).
- A ready-made reader for the meter, not a second board (operator,
  2026-12-03): the meter path needs no Bluetooth, so a plug-in P1 reader
  with a local API and a core integration does the job without wiring or
  a USB flash. The price is its vendor firmware and the vendor's app once
  for the setup; its cloud connection stays off, so consumption does not
  leave the house. Rejected: an ESP32 wired to the interface (soldering
  and a USB flash), a reader publishing over MQTT (a LAN broker), a Zigbee
  reader (reported not to work with this meter type).
- Firmware built on the Mac, not in the cluster: one board changes rarely.
  An in-cluster builder with OTA on merge would hold decrypted Wi-Fi
  credentials in a pod with LAN egress and flash a board with nobody near
  it.
- The vendor-specific part encrypted in the build secrets, not on a
  private fork: the repo is public and names no device, and one repo keeps
  one key and one review flow. A denylist test would have to name the
  brands itself.
- The Energy dashboard in git, overwritten on every start: one source of
  truth, and a PR adds or fixes a source. Two grid sources, one per
  tariff, because the per-tariff counters carry the energy and each
  register has its own price.
- The energy alerts are review only: the house has power whatever the
  readers do, and days of delay cost nothing a person can act on now.
- Grafana's energy dashboard on two sources: Prometheus for now and up to
  30 days, Home Assistant's long-term statistics in
  `home-assistant-postgresql` for days, months, seasons and costs. The
  statistics are Home Assistant's own hourly sums (the numbers of its
  Energy dashboard, meter resets handled), kept since each entity's first
  reading and already backed up, and SQL groups them by Zurich day, month
  and season. Rejected: Prometheus only (30 days, the volume is full, no
  calendar months); a second Prometheus with long retention (duplicates
  what Home Assistant keeps, starts empty, a volume with no backup); Home
  Assistant's statistics API, InfluxDB, Thanos, Mimir or VictoriaMetrics
  (new components, or no Grafana datasource). The price: the SQL follows
  Home Assistant's statistics schema, so a release that changes it shows
  in the dashboard first.
- The reader has per-table grants, not `pg_read_all_data`: one line, but
  any Grafana user could then query `states`, which holds presence and
  location attributes, and Grafana is public behind Keycloak.
  CloudNativePG generates no password for a managed role and has no field
  for grants, so the password is sealed twice with one value (the role in
  `home`, the datasource in `monitoring`, nothing copies a Secret across
  namespaces) and a PostSync Job grants. A tariff file that does not load
  keeps the old periods without failing the sync, so a bad reseal does not
  roll back unrelated Home Assistant changes.
- Tariff prices sealed, not in git: they name the utility, and the
  utility the region. A new year's prices are one line in
  `energy-tariffs`, sealable ahead of time; history keeps its own prices.
  The prices are the energy component only; all-in prices would be a
  reseal, not a code change. No feed-in price was given, so export shows
  in kWh only.
- Cost per register, never from the clock: register 1 counts the normal
  tariff and register 2 the reduced one on a weekly schedule, but the
  utility may switch to the reduced tariff during the day when local
  solar is high, and only the register shows it.
- No grid recording rules: the dashboard reads the raw `hass_*` series,
  and no house value reaches the public dashboard. Today's and
  the month's solar come from Home Assistant utility meters, because the
  inverter's daily counter cannot reset at midnight (the inverter sleeps
  at night).
- The solar bridge recovers by rebooting itself, not by an outside power
  switch: the observed fault (Bluetooth connects, the protocol init gets
  no answer, a power cycle fixes it) is in the board's Bluetooth stack,
  and a chip reset clears it. The cap and the daylight rule keep it from
  becoming a reboot loop, and the latch in RTC memory keeps a reboot from
  becoming a logon loop. Rejected: restarting the Bluetooth stack in
  place (the component cannot de-initialise it, and on the original ESP32
  that path is fragile); a reboot every night (no power cycle at night,
  and it hides the fault); an ESP-IDF or ESPHome change (pinned by the
  lock, no known fix); a smart plug switched by Home Assistant (hardware
  to buy and fit, and a remote power cut is the repeated power cycle the
  bridge must avoid; kept for the case where `EnergyReaderDown` fires for
  the bridge). The clock is Home Assistant's, not SNTP, so the board still
  has no outbound client; with it the component would also set the
  inverter's clock after each logon, which the patch removes so the
  bridge stays read only.
- The car's Bluetooth key on an ESPHome board with a community component,
  not a stand-alone firmware or a Linux proxy: it shares the solar
  bridge's build path (pinned SHA in the build secrets, fixed address
  without gateway, encrypted native API). Its key has the driver role: the
  charging-only role did not pair (2026-12-16), and the operator accepted
  the driver role because Home Assistant access is already the trust
  boundary. Rejected: a stand-alone firmware with an evcc-compatible HTTP API
  (DHCP only, needs the internet, no authentication on its API, one
  maintainer); a fork of the component (the upstream owns the protocol
  library); a Linux Bluetooth proxy (a host in the garage the household
  does not own).
- evcc commands the car over MQTT and a command bridge in Home Assistant,
  not through evcc's Home Assistant template: that template keeps a Home
  Assistant refresh token, which can call any service in the house, and
  needs a path into Home Assistant. The board's web server was rejected
  too: a LAN-facing HTTP UI with plain-text basic auth.
- Meters reach evcc through the state stream, not evcc's own grid reader
  template: one path for both meters, no second poller and no second
  egress rule when the reader's address changes.
- Dashboard cards downloaded by checksum in the init container, not from
  the Marketplace: the Marketplace installs by clicks, pins nothing by
  checksum and keeps its state outside git. Rejected too: the JavaScript
  vendored in git (a minified blob in a public repo, and the config
  ConfigMap has a 1 MiB limit) and a custom Home Assistant image (an image
  build and digest bumps for one file). Mushroom over Bubble Card: Bubble
  Card's bundle calls GitHub's API and a translation service from the
  browser, so it does not run fully local; Mushroom does, and its look is
  the one Home Assistant's tile card grew from.
- Light buttons as Home Assistant scripts, not the Hue switches moved to
  Home Assistant: a switch has one owner, the Hue app or Home Assistant,
  and a switch owned by Home Assistant is dead while it restarts.
- evcc carries no SLO: the car charges without it. Its portal tile is for
  the household (operator, 2026-12-25).
- Solar only by default, with no grid top-up and no minimum state of
  charge (owner, 2026-12-09): the night price is lower, but solar is free,
  so the car takes grid power only when the operator asks for it (a
  charge plan or fast mode). The default lives in `evcc.yaml`, which evcc
  applies on every unplug, so a fast session never carries over.
