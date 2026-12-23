# Design: solar-surplus-charging

## Overview

evcc runs in the cluster as its own app and decides, every 30 seconds, how
much current the car may draw. It cannot tell the wall charger anything,
because the wall charger has no control interface, so it tells the car.
The car is reached over Bluetooth by the car key board, an ESP32-S3 in the
garage running ESPHome with a community component for the car's Bluetooth
key protocol and the car's driver key role. Home Assistant is the
only client of the board, over the encrypted ESPHome native API, as it is
for the solar bridge. evcc and Home Assistant talk over Mosquitto only:
Home Assistant's state stream publishes the car's state and, in stage 2,
grid and solar power; evcc publishes its state for Home Assistant and its
car commands, which two automations from git (the command bridge) turn into
actions on the board's entities. evcc reads the wall charger's local API
directly, read-only, for the car's connection status and the charging
power.

```mermaid
flowchart LR
  browser[Browser] --> gw[Gateway .254] --> sso[evcc-sso oauth2-proxy] --> evcc[evcc]
  gw --> ha[Home Assistant]
  evcc -- "HTTP 80, read-only" --> wc[Wall charger]
  evcc <-- "MQTT 1883: evcc/#, car-cmd/#, ha-state/#" --> mq[Mosquitto]
  ha <-- MQTT --> mq
  ha -- "ESPHome API, TCP 6053" --> ck[Car key board .23] -- Bluetooth --> car[Car]
  ha -- "ESPHome API" --> sb[Solar bridge .21]
  ha -- "local API" --> gr[Grid reader]
  wc -- cable --> car
```

Stage 1 (now, before 2026-12-14): the board, Home Assistant's side, evcc
with the wall charger and the car, its UI, its backups. evcc has no site
meters yet, so only the modes off, minimum and fast do anything; that is
enough to prove control end to end, and the loadpoint's default mode is
`off` ([Charging defaults](#charging-defaults)). Stage 2 (grid reader and solar bridge
in Home Assistant): the two meters in evcc, the charging defaults, the
car's measured minimum current, and the recorded test session.

Technology, locked once this design is approved: ESPHome (the pinned
`esphome/requirements.txt`, esp-idf framework) on the ESP32-S3; the
community Bluetooth key component pinned by SHA in the build secrets; evcc
`0.320.0` (`evcc/evcc`, multi-arch with arm64, by digest; Renovate keeps it
current); Mosquitto and Home Assistant as deployed; oauth2-proxy as in
`apps/syncthing/sso.yaml`; restic to S3 as in `apps/syncthing/backup.yaml`.

## Decisions

### The Bluetooth key: an ESPHome component

Four maintained projects were compared on maintenance, fit with the
ESP32-S3 and this repo, evcc support, Home Assistant integration and the
security of the key (sources, dates and numbers in the operator's local
findings file):

| Option | Why not, or why |
| --- | --- |
| A community ESPHome component (chosen) | Two and a half years old, the most used of the four, monthly releases, its maintainer also owns the protocol library it builds on, and an ESP32-S3 target in its CI. It is an ESPHome external component, so it goes through the solar bridge's build path: `scripts/esphome.sh`, a pinned SHA in the encrypted build secrets, a fixed address without gateway, an encrypted native API. It offers the charging-only and the driver role ([The key role](#the-key-role-driver)). Home Assistant gets its entities natively. Cost: evcc has no template for it, so evcc drives it through MQTT and the command bridge, and car commands depend on Home Assistant being up. |
| A fork of the same component | More entities, same model; the upstream owns the protocol library and its fixes land there first. |
| A stand-alone firmware with a browser installer and an evcc-compatible HTTP API | evcc's stock Bluetooth vehicle template speaks its API, and it pairs only with the charging-only role. Rejected: it takes its address by DHCP only, and the router cannot reserve one outside its pool; it needs a gateway (a watchdog pings it), NTP and the internet for its updates; its HTTP API has no authentication, so any LAN host can start or stop charging, wake the car, read its data, change its Wi-Fi or VIN and regenerate its key; one maintainer, six months old. |
| A Linux Bluetooth proxy (the reference of evcc's stock template) | Needs a Linux host with Bluetooth in the garage: hardware the household does not own and an unmanaged host. |

### The key role: driver

The charging-only role was the first choice: start, stop, current and
charge limit, no doors and no driving. It did not pair: on 2026-12-16 the
car showed the prompt for six requests with that role and never answered
the board (189 s timeout, the component's latest release and protocol
library; upstream reports the same, without a fix). The operator chose the
driver role on the same component (2026-12-16): "if someone is in our Home
Assistant panel, we have big issue anyway".

- Risk: the key can unlock and drive. Who holds the board's API key
  (Home Assistant admins, the build secrets) or the board itself can use
  it; Home Assistant shows the lock, door and climate entities.
- Bounds: evcc still commands only charging (the Mosquitto ACL and the
  command bridge's topics); the board's API needs its encryption key; the
  key is removed from the car's key list at once if the board is lost.
- Result (2026-12-17): the driver role paired on the same component; the
  car asked three times to accept the key. The fork is not needed.

### evcc to the car: MQTT and a command bridge

evcc's `custom` vehicle reads and writes MQTT topics. Its commands
(`chargeenable`, `maxcurrent`, `wakeup`) publish to `car-cmd/charge`,
`car-cmd/current` and `car-cmd/wakeup`; the command bridge in Home
Assistant calls `switch.turn_on` or `switch.turn_off`, `number.set_value`
and `button.press` on the board's entities. The car's state comes back over
the state stream. evcc then holds no Home Assistant credential and has no
network path to Home Assistant or the board; Mosquitto's ACL decides who
may command the car.

Rejected: evcc's Home Assistant vehicle template. Its authentication is now
an OAuth login done in evcc's UI (the `token` option is ignored), so evcc
would keep a Home Assistant refresh token, which can call any service in
the house because Home Assistant has no per-entity rights, and evcc would
need ingress into Home Assistant. Rejected too: ESPHome's web server on the
board for evcc to call. It adds a LAN-facing HTTP UI that the repo's
ESPHome invariants forbid, with plain-text basic auth.

### Meters: through Home Assistant's state stream

The solar bridge can only reach evcc through Home Assistant (evcc does not
speak the ESPHome API), so solar power comes over the state stream. Grid
power takes the same path, `sensor.reseau_power` (Home Assistant polls the
grid reader every 5 seconds and the stream publishes on change), instead of
evcc's own template for the grid reader. One path for both meters means
one place to fix when the reader's DHCP address changes
([runbooks/grid-reader.md](../../../docs/runbooks/grid-reader.md#address-change)),
no second egress rule, and no second poller on the reader. The cost is one
more hop: a Home Assistant restart leaves evcc's meters stale for a minute
or two, during which the car keeps its last current
([Error handling](#error-handling)).

### The wall charger: read-only, by its local API

evcc's template for this wall charger reads its local API (car connected,
contactor closed, per-phase current and voltage, session energy) and sends
start, stop and current to the loadpoint's vehicle. Its status does not
depend on Bluetooth, so evcc knows the car is plugged in even when the
board cannot reach the car. Rejected: evcc's vehicle-only charger, which
takes status and power from the car alone and loses both whenever
Bluetooth drops. The wall charger keeps its DHCP lease inside the pool (it
has no static setting and the router cannot reserve outside the pool); the
address is in evcc's config and in evcc's egress rule.

Its local API is not confirmed yet: the address in the LAN inventory did
not answer on 2026-12-09, and such chargers are often commissioned only on
their setup hotspot. Task 4 starts with a precondition. The operator
confirms the wall charger is on the home Wi-Fi, and joins it through its
setup hotspot with the vendor's installer app if not. The agent then finds
its address (`lan_device_present`, or ARP by the vendor's OUI) and records
that `curl -s -m 5 http://<addr>/api/1/vitals` returns JSON with
`vehicle_connected`. Fallback, if the charger cannot join the Wi-Fi:
evcc's vehicle-only charger, at the cost above (no status and no power
while Bluetooth is down), and no wall charger rule in evcc's egress.

Outcome of task 4: the wall charger joined the home Wi-Fi on 2026-12-11
and answers `/api/1/vitals` at `192.168.1.156` (a DHCP lease in the
pool), so stage 1 ships the primary design: the wall charger's template
with that host, and its `/32` on TCP 80 in `59-evcc.yaml`. evcc `0.320`
refuses a `custom` vehicle that sets `chargeenable` and `maxcurrent` but
no `status`, so the vehicle also reads `status` from `ha-state/sensor/voiture_iec_61851/state`, the
board's IEC 61851 sensor (letters A, B, C, E, F), which joins the state
stream and the republish. The board creates that sensor disabled; it is
enabled in Home Assistant before evcc first runs. The loadpoint's
status comes from the wall charger; an address change is in the
[runbook](../../../docs/runbooks/car-charging.md#the-wall-chargers-address-changes).

### Configuration in one encrypted file

evcc's whole `evcc.yaml` is the key `evcc.yaml` of the SOPS Secret
`apps/secrets/evcc-config.sops.yaml`, because the charger template names
the vendor and the file holds the MQTT password. The `.example` beside it
has the same structure with `<placeholders>`. `scripts/evcc-config.sh
check` decrypts it into a private temporary directory and runs `evcc
checkconfig` in the pinned image with Docker on the Mac before any PR that
changes it. `checkconfig` only parses the file: it neither instantiates
templates nor reaches devices. The real guard is at start: a config evcc
cannot load crash-loops the pod, Argo CD reports it degraded and the
automatic rollback reverts the merge. Devices added in evcc's UI would
live in `evcc.db`, outside git: the runbook forbids it, and the stage
checks list evcc's devices through its API.

Two settings cannot be in git. evcc `0.320.0` ignores the loadpoint's
`minCurrent` and `maxCurrent` in `evcc.yaml` (kept for compatibility, with
a log line) and reads them from `evcc.db`, defaults 6 A and 16 A.
`scripts/evcc-config.sh settings <minCurrent>` sets them through a
`kubectl port-forward`: `POST /api/loadpoints/1/mincurrent/<A>` and
`POST /api/loadpoints/1/maxcurrent/15`. It then reads `GET /api/state` and
fails unless `.loadpoints[0].minCurrent` and `.maxCurrent` match. The
runbook lists these two values as the only settings held in `evcc.db`,
re-applied with that command after a restore.

### Solar forecast: Open-Meteo, no account

evcc shows the expected solar production from Open-Meteo (template
`open-meteo`, Requirement 5.7): no key, no account, no subscription; free
for non-commercial use up to 10,000 calls a day, data CC BY 4.0. evcc
calls it about once an hour. Home Assistant already uses Open-Meteo for
the outdoor temperature. The location (town level, no street or parcel)
and the array's size and orientation are in the sealed `evcc.yaml` only;
the `.example` shows `<placeholders>`. One `tariffs.solar` item: the
panels face one way.

The forecast does not change surplus charging. The mode solar only follows
the measured surplus at the grid meter; the forecast feeds the UI's
forecast and energy views and evcc's optimizer, which runs only with a
sponsor token (none here, Requirement 3.3). With no plan and no `minSoc`,
charging behaves as without it.

Open-Meteo down at start: evcc retries for about a minute, logs the
failure, starts without the forecast and tries again every 15 minutes
(`tariff/wrapper.go`); later failures are retried every hour and the last
data is kept. evcc logs the request URL, which carries
the coordinates, so those log lines are never pasted into git, a PR or an
issue. Egress is TCP 443 to public addresses, private ranges excepted
(`world` would include the LAN; `toFQDNs` would route all DNS through
Cilium's L7 proxy).

Rejected: Forecast.Solar's public tier (12 calls an hour per IP, shared by
the home's one address, two days at 1 h resolution, more needs a paid
plan); Solcast and evcc's other solar templates (an account and a key);
Home Assistant's Forecast.Solar integration feeding evcc (a second path,
the same limits). Home Assistant sensors from evcc's MQTT forecast topics
are a separate issue, #2973.

### Availability: no SLO, no portal tile

The operator is evcc's only user and the car charges without it
(Requirement 3.7), so an evcc outage costs some surplus, nothing a person
must act on now. Like the operator tools in
[product.md](../../steering/product.md), evcc carries no SLO and no
public probe; Kubernetes' workload alerts cover a crash loop. No portal
tile: the operator is its only user. The board gets one `review` alert
because an offline board silently ends solar charging.

## The car key board

### Firmware

`esphome/car-key.yaml`:

```yaml
# The car key board: holds the car's Bluetooth key with the driver role;
# evcc commands only charging (docs/home-automation.md#charging). The key
# component and its car settings are in the build secrets (key car.yaml).
substitutions:
  name: car-key
  friendly_name: Voiture
  address: 192.168.1.23

packages:
  common: !include common.yaml
  car: !include car.yaml

esp32:
  board: esp32-s3-devkitc-1
  variant: esp32s3
  flash_size: 8MB
  framework:
    type: esp-idf

psram:
  mode: octal
  speed: 80MHz

api:
  encryption:
    key: !secret car_key_api_key

ota:
  - platform: esphome
    password: !secret car_key_ota_password
```

`esphome/common.yaml` loses its `esp32:` block, which moves unchanged into
`esphome/solar-bridge.yaml` (`board: esp32dev`, esp-idf). The solar bridge's
compiled configuration does not change; the PR shows `esphome config
solar-bridge` before and after with the same output.

The encrypted package `car.yaml` (build secrets) holds:

- the component's `external_components` entry (the repository and a 40-hex
  `ref:`);
- its protocol library as an ESP-IDF managed component,
  `esp32.framework.components` with the library's repository and a 40-hex
  `ref:`, the commit of the tag that the chosen component release's
  `packages/board.yml` names. The component does not pull the library
  itself; ESPHome merges this entry into `car-key.yaml`'s `esp32:` block,
  so the name stays out of committed files;
- the `ble_client` with `!secret car_ble_address`;
- the component block with `vin: !secret car_vin`, `role: DRIVER`,
  `charging_amps_max: 16` (default 32, so the board's
  own number entity refuses more than the wall charger's rating) and the
  component's default poll intervals;
- optionally, the `esp32_ble_tracker` scan settings of upstream's
  `packages/project.yml`.

A second package, `car-listener.yaml`, holds the same `external_components`
and `esp32.framework.components` entries and only the component's
listener, which logs the car's Bluetooth address when it sees the VIN's
advertisement.

### Build script

`scripts/esphome.sh <config|compile|upload|logs|key|factory> <solar-bridge|car-key> [--device <port|address>] [--listen] [--out <file>]`:

- `car-key` is a second board. Its secret keys are `wifi_ssid`,
  `wifi_password`, `car_key_api_key`, `car_key_ota_password`, `car_vin`
  and `car_ble_address`; the solar bridge's keys stay as they are. Each
  board validates only its own keys plus the Wi-Fi.
- `--listen` (car-key only) builds with `car-listener.yaml` in place of
  `car.yaml`, and then `car_ble_address` may still be a placeholder.
- `factory --out <file>` compiles and copies ESPHome's
  `firmware.factory.bin` to `<file>` with mode 600, refusing to overwrite,
  and prints its SHA-256. The image contains the Wi-Fi password and the
  board's keys: the output path must be outside the repository (the script
  refuses a path under the repository root).
- New rules: `car_vin` matches `^[A-HJ-NPR-Z0-9]{17}$`; `car_ble_address`
  matches the inverter address rule; `car_key_api_key` and
  `car_key_ota_password` as the solar bridge's.
- `guard role` (car-key, real package): runs on ESPHome's validated output
  (`$work/config.out`, the component block's `role`), which shows the default
  when the key is absent and normalises case, and requires exactly
  `DRIVER` ([The key role](#the-key-role-driver)). The component's default
  is also the driver role, so a missing key passes; a default that changes
  upstream fails the build.
- The 40-hex `ref:` check covers the `ref:` of `external_components` and
  of `esp32.framework.components[]` in `car.yaml` and
  `car-listener.yaml`.
- `guard read-only` and `guard entities` stay solar-bridge only: the car
  key's entities come from the component's code, not from YAML.
- `ESPHOME_STUB=1` uses `esphome/ci/car-stub.yaml`: a package with no
  entities and no vendor component (a comment and `substitutions: {}`;
  `common.yaml` already defines the `status` sensor), enough for `esphome
  config` in CI.

`tests/test_esphome.py` checks both boards' committed YAML (address in
`192.168.1.21`-`.49`, gateway `0.0.0.0`, no DNS, no UI, no outbound client,
`!secret` API key and OTA password, no `external_components` outside
`secrets/`) and the new script rules with generated secrets.
`scripts/ci/esphome-check.sh` runs `config` for both boards.

### First flash, in a browser

The operator's Mac cannot use USB, so the first image goes through a home
PC:

1. On the Mac: `scripts/esphome.sh factory car-key --listen --out
   ~/car-key-listener.factory.bin`, then copy the file to the NAS share
   `bits_and_pieces` (the household machines sign in as `nedsi`).
2. On the home PC, in Chrome or Edge: `https://web.esphome.io`, Connect,
   pick the board's serial port, Install, choose the file. Then delete the
   file from the share and from the Mac.
3. Power the board in the garage. It joins the Wi-Fi at `192.168.1.23`;
   `LANNewDeviceSeen` fires once for it (expected).
4. On the Mac: `scripts/esphome.sh logs car-key --listen` while the car is
   parked nearby; the listener logs the car's Bluetooth address. The agent
   writes it to `car_ble_address` with `task secrets:edit`.
5. `scripts/esphome.sh upload car-key` over the air: the real firmware.

The copy on the share holds the board's secrets for minutes, on a LAN-only
share with a password; it is deleted after the flash.

### Pairing

In the car, with the board powered: Home Assistant, device `Voiture`, the
`Pair BLE Key` button; the operator taps the key card on the console
reader and confirms on the screen. The car's key list then shows a new
key; the operator renames it and reads its role. Removing that key in the
car's key list revokes the board at once; the board's `Regenerate key`
button and a new pairing replace it.

## Home Assistant

- Egress: `192.168.1.23/32` joins the `toCIDR` list of the existing TCP
  6053 rule in `home-assistant`
  (`infrastructure/network-policies/70-home.yaml`), so there is still one
  6053 rule. `tests/test_home_energy.py` asserts that rule's `toCIDR`
  equals the boards' addresses; `car-key` joins both `BOARDS` constants
  (`tests/test_home_energy.py`, `tests/test_esphome.py`), and
  `binary_sensor.voiture_statut` joins the test's entity mapping (for
  `CarKeyOffline`). A new test scans every `CiliumNetworkPolicy` under
  `infrastructure/network-policies/` and `apps/` for `192.168.1.23` and
  allows it only in `home-assistant`.
- The board is added once in the UI (ESPHome, host `192.168.1.23`, port
  6053, key from `scripts/esphome.sh key car-key`). The entity IDs follow
  from the device name `Voiture` and the component's entity names
  (`switch.voiture_charger`, `number.voiture_charging_amps`,
  `number.voiture_charging_limit`, `button.voiture_wake_up`,
  `sensor.voiture_battery`, `sensor.voiture_charger_power`,
  `sensor.voiture_charging`); task 2 records the real IDs from the live
  device into `tests/test_evcc.py`, which every file below is checked
  against.
- The MQTT integration does not exist yet. The operator adds it once in
  the UI: broker `mosquitto.home.svc.cluster.local`, port 1883, user
  `homeassistant`, the password copied by
  `sops -d --extract '["stringData"]["homeassistant"]' apps/secrets/mosquitto-users.sops.yaml | pbcopy`.
- `apps/home/config/configuration.yaml` gains:

  ```yaml
  # The state stream for evcc (spec solar-surplus-charging): retained
  # states under ha-state/<domain>/<object_id>/state; republished on
  # Home Assistant's birth message (evcc-automations.yaml).
  mqtt_statestream:
    base_topic: ha-state
    include:
      entities:
        - sensor.voiture_battery
        - number.voiture_charging_limit
        - number.voiture_charging_amps
        # Stage 2: sensor.reseau_power, sensor.solaire_puissance

  # The command bridge, from git like this file.
  automation evcc: !include evcc-automations.yaml

  mqtt:
    sensor:
      - name: Puissance de charge
        state_topic: evcc/loadpoints/1/chargePower
        unit_of_measurement: W
        device_class: power
      - name: Energie de la session
        state_topic: evcc/loadpoints/1/sessionEnergy
        unit_of_measurement: Wh
        device_class: energy
    select:
      - name: Mode de charge
        state_topic: evcc/loadpoints/1/mode
        command_topic: evcc/loadpoints/1/mode/set
        options: ["off", "smart", "now"]
  ```

  Topic names from evcc's `server/mqtt.go` keys; every topic above is in
  the single list that `tests/test_evcc.py` checks. The options are the
  modes evcc publishes since 0.316 (evcc-io/evcc#32490 renamed `pv` to
  `smart` and turned `minpv` into the `alwaysCharge` setting): a state
  outside the options makes Home Assistant log an invalid option and
  show no mode.

  `evcc-automations.yaml` joins the ConfigMap generator of
  `apps/home/kustomization.yaml`, and the `config` init container copies
  it next to `configuration.yaml` on every start, like the other git
  files. The change restarts Home Assistant, so it merges on a weekday
  during the day.
- `apps/home/config/evcc-automations.yaml`, the command bridge's two
  automations and the stream's republish, `mode: queued`:
  - `car-cmd/charge`: payload `true` turns `switch.voiture_charger` on,
    `false` off; anything else writes a warning with `system_log.write`
    and does nothing.
  - `car-cmd/current`: an integer from 1 to 16 (the car's lower limit and
    the wall charger's rating, fixed here and not coupled to evcc's
    minimum) sets `number.voiture_charging_amps`; anything else, a
    warning. `car-cmd/wakeup` presses `button.voiture_wake_up` (same
    automation, a `choose` on the topic).
  - Republish: trigger `platform: mqtt`, `topic: homeassistant/status`,
    `payload: online` (Home Assistant's birth message, sent on every
    reconnect to the broker); action `mqtt.publish` with `retain: true` of
    the streamed states to their `ha-state/...` topics. Mosquitto runs with
    `persistence false`, so a broker restart drops every retained message,
    and the stream publishes only on a change. `tests/test_evcc.py` checks
    that the republished entities equal the stream's list.
- Alert `CarKeyOffline` (`action: review`, routed to `null`) in
  `platform/kube-prometheus-stack/routes/home-energy.yaml`:
  `hass_binary_sensor_state{entity="binary_sensor.voiture_statut"} == 0`
  for 1 hour; runbook `docs/runbooks/alerts/CarKeyOffline.md`; a case in
  `tests/prometheus/home_energy_test.yaml` and `tests/alertmanager/routes.txt`.

## Mosquitto

- User `evcc`: a key in `apps/secrets/mosquitto-users.sops.yaml` (and the
  `.example`); its ACL block in `apps/home/config/mosquitto/acl`:

  ```
  # evcc: its own tree, the car commands for the command bridge, and the
  # state stream.
  user evcc
  topic readwrite evcc/#
  topic write car-cmd/#
  topic read ha-state/#
  ```

  Only `homeassistant` (`readwrite #`) and `evcc` can publish to
  `car-cmd/#`.
- The `mosquitto` policy in `70-home.yaml` admits `app.kubernetes.io/name:
  evcc` from namespace `evcc` on 1883.

## The evcc app

Files under `apps/evcc/`: `kustomization.yaml`, `deployment.yaml`,
`service.yaml`, `pvc.yaml`, `sso.yaml` and `sso-alpha-config.yaml` (as
syncthing's), `httproute.yaml`, `backup.yaml`; the Application
`clusters/homelab/apps/evcc.yaml` (as `seerr.yaml`) and its line in the
`kustomization.yaml`; `evcc` in the destinations of
`clusters/homelab/bootstrap/project-apps.yaml` and in
`infrastructure/namespaces/namespaces.yaml` (Pod Security `restricted`);
`apps/secrets/evcc-config.sops.yaml` and `evcc-sso.sops.yaml` (cookie
secret and client secret) with their `.example` files and the secret
generator entries; an `s3-backup` document for namespace `evcc` in
`platform/secrets/s3-backup.sops.yaml` (Backups); `ci/image-signers.yaml` (`evcc/evcc`,
`unsigned: no signature published` unless the check finds one).

- Deployment `evcc`, `strategy: Recreate` (one RWO volume). Stage 1
  ships `replicas: 0`: until the
  meters are in, evcc must not change how the car charges, and with mode
  `off` it would stop every charge. The runbook's supervised control test
  scales it to 1 by hand, then back to 0. Task 9 sets one replica.
  image `evcc/evcc:0.320.0@sha256:71b4eacd8c1c859925d36c6b9400fa5cc93d33fb1da918dee1b72b53c1a3f8ad`
  with a Renovate comment, args `evcc --config /etc/evcc/evcc.yaml`;
  `runAsUser: 65532`, `fsGroup: 65532`, `readOnlyRootFilesystem: true`, all
  capabilities dropped, `automountServiceAccountToken: false`; `HOME=/data`
  and `TZ=Europe/Zurich`; volumes: the Secret's `evcc.yaml` read-only at
  `/etc/evcc`, PVC `evcc-data` (1Gi, `iscsi-retain`) at `/data`, an
  `emptyDir` at `/tmp`; readiness and liveness `httpGet /` on 7070, the
  check of the image's own HEALTHCHECK (evcc has no health route).
  Requests 20m CPU and 64Mi, limit 256Mi.
- Service `evcc` on 7070, ClusterIP. Only the proxy reaches it.
- `evcc.yaml` (structure; the real values only in the Secret):

  ```yaml
  network: {schema: https, host: charge.lilalala.com, port: 7070}
  interval: 30s
  database: {type: sqlite, dsn: /data/evcc.db}   # a map in 0.320
  mqtt:
    broker: mosquitto.home.svc.cluster.local:1883
    topic: evcc
    user: evcc
    password: <the evcc key of mosquitto-users>
  chargers:
    - name: wall
      type: template
      template: <the wall charger's>
      host: <its address>
  vehicles:
    - name: car
      type: custom
      title: Voiture
      capacity: <kWh>
      soc: {source: mqtt, topic: ha-state/sensor/voiture_battery/state}
      status: {source: mqtt, topic: ha-state/sensor/voiture_iec_61851/state}
      limitsoc: {source: mqtt, topic: ha-state/number/voiture_charging_limit/state}
      getmaxcurrent: {source: mqtt, topic: ha-state/number/voiture_charging_amps/state}
      chargeenable: {source: mqtt, topic: car-cmd/charge, payload: "${chargeenable}"}
      maxcurrent: {source: mqtt, topic: car-cmd/current, payload: "${maxcurrent}"}
      wakeup: {source: mqtt, topic: car-cmd/wakeup, payload: "1"}
  site:
    title: Maison
    meters: {}        # stage 2: grid and pv, below
  loadpoints:
    - title: Garage
      charger: wall
      vehicle: car
      mode: "off"     # stage 2: pv, applied again on every unplug
  ```

  No `minCurrent` or `maxCurrent`: evcc reads them from `evcc.db`, set by
  `scripts/evcc-config.sh settings`
  ([Configuration](#configuration-in-one-encrypted-file)).

  Stage 2 adds two `custom` meters, `grid` (power from
  `ha-state/sensor/reseau_power/state`, timeout 60s) and `pv` (from
  `ha-state/sensor/solaire_puissance/state`, `unavailable` mapped to 0 by
  the source's `regex: ^-?[0-9.]+$` with `default: "0"`, no timeout
  because the solar bridge is silent at night), the
  `enable` and `disable` thresholds, and the charging defaults below.
- evcc's UI asks for an admin password at the first visit. Once the route
  is live, any `household` member who opens it first could set it, so the
  operator sets it through `kubectl port-forward` at the start of the
  supervised control test (evcc's first run, at 0 replicas until then),
  before anyone opens the route, and keeps it in his password manager
  (stored hashed in `evcc.db`). Task 9 starts evcc at the sync, so that
  test passes before task 9 merges.
- `infrastructure/network-policies/59-evcc.yaml`: `evcc` ingress from
  `evcc-sso` on 7070 and from the backup Job (none: the Job reads the
  volume); egress to DNS, `mosquitto` in `home` on 1883, and the wall
  charger's `/32` on 80, and TCP 443 to public addresses, private ranges
  excepted, for the solar forecast (evcc's update check uses it too).
  `evcc-sso`: ingress from the Gateway
  entities on 4180, egress to DNS, `evcc` on 7070 and `world` on 443
  (Keycloak by its public name). The backup Jobs: DNS and `world` on 443.
  The `evcc` block in `90-enforcement.yaml` enforces both directions from
  the first sync, like `seerr` and `portal`.
- SSO: `proxy_clients` gains `evcc:household`, `clients.conf` the
  redirect URI `https://charge.lilalala.com/oauth2/callback` and its web
  origin, `access.conf` the line `evcc=admins household`,
  `groups_scope_clients` gains `evcc`; `EVCC_CLIENT_SECRET` goes into
  `platform/secrets/keycloak-proxy-clients.sops.yaml` (as theater's) and
  the same value into `evcc-sso`; the proxy's
  `allowedGroups` are `admins` and `household`. HTTPRoute `evcc` on
  `charge.lilalala.com` with the security headers of
  `apps/seerr/httproute.yaml`; external-dns publishes the name.
  `docs/pentest/scope.yaml` gains it in `in_scope.public_hostnames`
  (repo-policy's `scripts/pentest-scope-check.sh` compares it with
  `scripts/published-hostnames.sh`, which derives the names from
  `deploy/` and needs no edit). No blackbox probe and no outside-probe
  target (no SLO); `.zap/rules.tsv` only if the DAST job reports the new
  host.
- `ci/secret-rotation.tsv`: rows for `evcc-config` (credential) and
  `evcc-sso` (credential); the build secrets' new board keys fall under the
  existing `esphome/secrets/esphome.sops.yaml` row, the backup key under
  the `platform/secrets/s3-backup.sops.yaml` row (its date updated), and
  `EVCC_CLIENT_SECRET` under the `keycloak-proxy-clients` row. The `evcc`
  MQTT password is in both `mosquitto-users` and `evcc-config`: the
  runbook's rotation step changes both in one PR.

## Backups

evcc's state is small (sessions, settings, the UI password); its config is
git. repo-policy's `scripts/check-restic-repos.sh` fails both on a
`restic_repos` entry no manifest writes and on a manifest repository
missing from `restic_repos`, so the change takes two PRs. Task 6 adds only
the writer `evcc = "evcc"` to `restic_writers` in
`bootstrap/aws-backup/main.tf` (IAM user, policy and access key), applied
by the `tofu` workflow. Task 7 seals the writer's key into a new
`s3-backup` document for namespace `evcc` in
`platform/secrets/s3-backup.sops.yaml` and its `.example` (the comment's
"nine copies" becomes ten), with the shared `RESTIC_PASSWORD`, as every
restic job reads the Secret `s3-backup` in its own namespace. The same PR
adds `"evcc/data", # apps/evcc/backup.yaml` to `restic_repos` with
`apps/evcc/backup.yaml`; the `tofu` workflow after its merge adds the
lifecycle rule. `apps/evcc/backup.yaml` copies
`apps/syncthing/backup.yaml`: CronJob `evcc-backup` at 02:10 (pod affinity
to evcc's node, RWO volume), tag `evcc-data`, then `evcc-prune` monthly.
`evcc.db` is a live SQLite file and the image has no `sqlite3`, so the
snapshot is best effort, as Grafana's is; a damaged copy loses session
history, not charging.

Stage 1 ships both CronJobs suspended and lists them in
`ci/non-backup-cronjobs.txt`: at 0 replicas, `evcc-backup`'s pod affinity
has no evcc pod to follow, and `evcc-prune` would find no repository,
since only `evcc-backup` runs `restic init`. The supervised control test
runs one backup Job by hand, which creates the repository. Task 9, with
evcc at one replica, sets `suspend: false` on both, moves them to
`ci/active-cronjobs.txt`, adds the `slo:backup_target:info` record
`{kind: restic, namespace: evcc, cronjob: evcc-backup}` to
`platform/kube-prometheus-stack/routes/backup-slo-targets.yaml` and the
line `evcc-data|s3:evcc/data|evcc-data|/data/evcc.db` to
`platform/backup-verify/scripts/restic-targets.txt` (the weekly verify
would fail without a snapshot before), and updates `docs/backups.md`.
`slo:backup_fresh` counts a target without a successful run as stale, so
task 9 merges on the same UTC day as the supervised control test's backup
Job: the target is fresh from the sync until the 02:10 run.

## Charging defaults

Owner decision, 2026-12-09: charge from the solar surplus only, and fast
only when the operator asks for it. Task 9 sets them.

| Setting | Value | Where it lives |
| --- | --- | --- |
| Default mode | `smart` (solar only): the car charges only from the surplus, whatever its state of charge, and not otherwise | loadpoint `mode: pv` in `evcc.yaml`, the alias that evcc 0.316 and later reads as `smart` with always charge off |
| Always charge | off: no charging at the minimum power from the grid when the surplus is low | evcc's `alwaysCharge`, in `evcc.db`; it replaced the `minpv` mode and is not reset by an unplug |
| Manual fast mode | `now` (fast): everything the wall charger gives, grid included, switched on and off by the operator in evcc's UI or Home Assistant | evcc's mode, at runtime; with `mode` set in `evcc.yaml`, evcc does not restore a persisted mode, so an evcc restart (a Renovate image bump, for example) ends a fast session |
| After a session | evcc returns to `smart` when the car is unplugged, so a fast session never carries over to the next plug-in | evcc applies the loadpoint's configured `mode` on every disconnect; that is the reason the default lives in `evcc.yaml` |
| Charge limit | 90% | the car's own charge limit, set once through `number.voiture_charging_limit` and kept by the car without evcc; evcc reads it (`limitsoc`) and sets no limit of its own, so fast mode stops at 90% too |
| Minimum state of charge from the grid | none | evcc's vehicle `minSoc` stays 0 |
| Minimum and maximum current | 1 A, the measured minimum (task 10), and 15 A, the wall charger's pilot current: the car draws no more, and the car key board takes the range of `number.voiture_charging_amps` from the car | `evcc.db`, set by `scripts/evcc-config.sh settings` |
| Grid top-up when the surplus is low | none: `enable.threshold: 0` (start only when the export exceeds the minimum charging power, for 1 minute), `disable.threshold: 0` (stop when the house imports, for 3 minutes, evcc's default delays) | loadpoint `enable` and `disable` in `evcc.yaml` |
| Charge plans, ready-by targets | none by default; Plan sets a one-off 90% by 06:00 (Home Assistant, the watch or evcc's UI) | the car's plan in `evcc.db`, deleted by evcc when reached or expired ([Charging choices](#charging-choices)) |
| Tariff | the utility's double tariff, energy component: normal on weekdays 06:00-22:00, reduced otherwise | `tariffs.grid` in `evcc.yaml` ([Tariff](#tariff)) |

The modes offered in Home Assistant's select are `off`, `smart` and
`now`. evcc's always charge stays reachable in its own UI but is not
used, so Home Assistant has no control for it. The operator's controls are
the three charging choices below; the select stays as the bridge's view
of evcc's mode.

In stage 1 the loadpoint's `mode` is `off`: without a grid meter evcc
cannot compute a surplus, so `pv` would never charge and the operator's
own charging would look broken. Fast mode works in stage 1. Stage 1 `off`
means the car charges only when the operator picks fast, whereas today it
charges on every plug-in; the stage 1 operator message says so. Task 9
sets `mode: pv` with the meters.

The wall charger charges on three phases and neither it nor the car can
switch to one. At 6 A the floor is about 4.1 kW (3 x 230 V x 6 A), more
than a December day's surplus most days, so solar-only charging may rarely
start in winter, and with no grid top-up the car then does not charge
unless the operator switches to fast. The car may hold a lower current
over Bluetooth. evcc cannot command it (its minimum is 6 A until changed),
so task 10 measures with `evcc` scaled to 0 and the car charging: it sets
`number.voiture_charging_amps` in Home Assistant to 5, 4, 3, 2 and 1 A,
reads `sensor.voiture_charger_current` and the wall charger's power after
2 minutes at each, scales evcc back, and sets evcc's minimum to the lowest
value the car held with `scripts/evcc-config.sh settings <A>`. The bridge's
range stays 1-16 A.

## Charging choices

Owner decision, 2026-12-23: three choices, the same in evcc's UI, on
Home Assistant's Car dashboard and on the watch (Requirement 2.3, 5.8).

| Choice | evcc state | What Home Assistant publishes | Ends |
| --- | --- | --- | --- |
| Solar (default) | mode `smart`, no plan | `smart` to `evcc/loadpoints/1/mode/set`, then `{"time": "0001-01-01T00:00:00Z", "value": 0}` (the plan delete) to `evcc/vehicles/car/planSoc/set` | never |
| Plan | mode `smart`, plan 90% by the next 06:00 | `smart`, then `{"time": "<next 06:00, RFC 3339 with offset>", "value": 90}` | evcc deletes the plan when the car reaches it, or once its time has passed with the car not charging; it survives an unplug |
| Fast | mode `now`, no plan | the plan delete, then `now` | on unplug or an evcc restart, back to Solar |

- Three Home Assistant scripts in `apps/home/config/evcc-scripts.yaml`
  (`charge_solar`, `charge_plan`, `charge_fast`), included as
  `script evcc:`. Each step is an `mqtt.publish` to evcc's setters,
  nothing else, so "the buttons only tell evcc" holds: evcc decides when
  and how fast.
- 06:00 is computed in Home Assistant's time zone (Europe/Zurich):
  `today_at('06:00')`, plus a day when that is not after now. A day added
  to an aware time keeps 06:00 across a DST change. evcc refuses a time in
  the past, so the script never sends one.
- What Home Assistant shows, from evcc's topics: `Charge plan target`
  (`evcc/loadpoints/1/effectivePlanSoc`, 0 without a plan) and
  `Charge plan time` (`evcc/loadpoints/1/effectivePlanTime`, Unix seconds,
  empty without a plan), and the template sensor `Charge choice`: `Fast`
  for `now`, `Off` for `off`, `Plan` for `smart` with a plan target above
  0, `Solar` otherwise. The loadpoint's default vehicle is the car, so
  these show the car's plan while it is unplugged too. evcc's
  `vehicles/car/plan/*` topics are not used: they stay retained after a
  delete.
- The Car dashboard gets a Charging section first: the choice, the plan's
  target and time (shown only with Plan), and three buttons. Dashboards
  live in Home Assistant's storage, so this is a live edit after the
  dashboard rebuild, and the dashboard builder carries it.
- The watch's charging tiles call the same three scripts.
- A plan works in `smart`: outside its slots the car charges from the
  surplus as in Solar, inside them at full power; `off` wins over a plan.
  evcc recomputes the plan from the current state of charge each cycle,
  so sun that has shone counts and the plan buys only what is missing, in
  the cheapest hours of the tariff before 06:00.
- Plans do not read the solar forecast. evcc's docs say charging plans do
  not consider it (https://docs.evcc.io/en/tariffs), and the code agrees:
  only the optimizer uses it, and that needs a sponsor token
  (Requirement 3.3). A plan set in the evening therefore charges in the
  night's reduced hours; forecast sun after the deadline does not help.

Rejected: a fourth option on the select `Mode de charge` (evcc has no plan
mode; the select mirrors `evcc/loadpoints/1/mode` and would reject the
state); a REST call from Home Assistant to evcc (no network path,
Requirement 4.2).

## Tariff

evcc's planner needs a price forecast to pick cheap hours. The utility's
double tariff is a `fixed` grid tariff with zones in the sealed
`evcc.yaml`:

```yaml
tariffs:
  currency: CHF
  grid:
    type: fixed
    price: <normal price, CHF/kWh>       # weekdays 06:00-22:00
    zones:
      - {days: mon-fri, hours: "0-6,22-0", price: <reduced price, CHF/kWh>}
      - {days: "sat,sun", price: <reduced price, CHF/kWh>}
```

- The schedule is from the utility's public tariff sheet: reduced on
  weekdays 22:00-06:00 and all weekend. The meter's two registers agree
  (`docs/runbooks/grid-reader.md`). The sheet also lets the utility apply
  the reduced price by day on days of high solar production in its grid;
  evcc cannot know those days, and they only lower the real cost.
- The prices are the energy component only, as the operator gave them,
  the same figures as Grafana's sealed `energy-tariffs`. The planner
  picks hours by price order, which the network and tax parts do not
  change; evcc's session costs show the energy part only.
- The prices identify the utility, so they exist only in the sealed file;
  the `.example` has placeholders. The schedule and `CHF` are in clear.
- No feed-in price: the utility pays a quarterly reference price in 2026
  and the market price from 2027, so a fixed value would be wrong within
  weeks, and it changes only evcc's savings figures, never charging.
- A price change reseals `apps/secrets/energy-tariffs.sops.yaml` and
  `evcc.yaml` on the same day, then evcc restarts.
- No `planner` override and no `smartCostLimit`: grid charging happens
  only inside a plan or in Fast.

## Error handling

| Operation | Failure | Recoverable | What happens | Logged |
| --- | --- | --- | --- | --- |
| evcc reads a stream topic | No message for `timeout` (grid 60 s), or a payload that is not a number | Yes, at the next message | The meter read errors; evcc skips the control decision of that cycle and the car keeps its last current | evcc ERROR, each cycle |
| evcc reads solar at night | The bridge is offline, the state is `unavailable` | Yes | The source's `regex` default maps it to 0 W | none |
| evcc publishes a car command | Mosquitto down | Yes | The publish fails; evcc retries next cycle; the car keeps its last state | evcc ERROR |
| The command bridge acts | Home Assistant restarting, or the board offline | Yes | The command is lost (topics are not retained, so an old command is never replayed); the car keeps its state until evcc's next decision that changes it, and evcc's UI shows the charger's real status from the wall charger | Home Assistant WARN for the unavailable entity |
| The command bridge gets a bad payload | Not `true`/`false`, or a current outside its range | Yes | Ignored | Home Assistant `system_log` WARNING with the topic and the payload |
| The board calls the car | Car asleep or out of range | Yes | The component wakes it for a command (the driver key can wake the car); out of range the entities go stale, and the wall charger still reports the car connected | ESPHome log WARN |
| Mosquitto restarts | Retained stream topics dropped (`persistence false`) | Yes, when Home Assistant reconnects | The stream topics are empty until Home Assistant's birth message triggers the republish; evcc shows no state of charge meanwhile; charging control is unaffected (status from the wall charger) | evcc ERROR for the empty topics |
| evcc starts | The wall charger not on the Wi-Fi | No, until it joins or the fallback charger is configured | The loadpoint errors at start and evcc controls nothing; the car charges on its own | evcc ERROR |
| evcc restarts | Image bump or pod move during a fast session | Yes, by hand | The configured mode applies; the fast session ends | none |
| evcc reads the wall charger | Address changed or charger offline | Yes, after the address fix | The loadpoint errors and evcc stops controlling; the car keeps its last current | evcc ERROR; the runbook's address change |
| evcc starts | `evcc.yaml` invalid | No, until fixed | The pod crash-loops; Argo CD degraded; the automatic rollback reverts the merge | evcc FATAL at start |
| Board build | A secret missing or malformed, a role other than the driver role, a short `ref:` | No, until fixed | Exit 1, nothing flashed, the error names the key, never the value | stderr |
| A charging button | Mosquitto down | Yes, at the next tap | The publish fails; evcc keeps its mode and plan | Home Assistant ERROR for the script |
| A plan time | In the past | Yes | evcc refuses it ("timestamp is in the past"); the script always sends the next 06:00 | evcc ERROR |
| Backup Job | S3 or restic error | Yes | The Job fails and retries (`backoffLimit: 2`); the existing CronJob failure and backup freshness alerts fire as for the other restic jobs | Job log |

## Validation of external inputs

| Input | Required | Type and limits | On failure |
| --- | --- | --- | --- |
| `car_vin` (build secrets) | car-key, except `config` | 17 characters `[A-HJ-NPR-Z0-9]` | exit 1, `secret car_vin: 17 characters A-H J-N P R-Z 0-9` |
| `car_ble_address` | car-key without `--listen` | `XX:XX:XX:XX:XX:XX`, uppercase hex | exit 1 |
| `car_key_api_key`, `car_key_ota_password` | car-key | base64 of 32 bytes; 32 hex | exit 1 |
| `ref:` in `car.yaml`, `car-listener.yaml` | yes | 40 hex | exit 1 |
| `role:` in `car.yaml` | yes, at least once | exactly `DRIVER` | exit 1, `guard role` |
| `role:` in `car-listener.yaml` | never | none | exit 1, `guard role` |
| `factory --out` | with `factory` | a new file outside the repository | exit 2 |
| `car-cmd/charge` payload | yes | `true` or `false` | ignored, warning |
| `car-cmd/current` payload | yes | integer, 1 to 16 | ignored, warning |
| Stream payloads into evcc | yes | a number; the car's values and grid power have no default, solar defaults to 0 | read error, cycle skipped |
| `evcc.yaml` | yes | `evcc checkconfig` passes | not sealed (the script exits 1); at runtime, crash-loop and rollback |

## Invariants

| Invariant | Owner | Why there |
| --- | --- | --- |
| The car key has the driver role, and evcc commands only charging | `guard role` in `scripts/esphome.sh`; the operator's check in the car at pairing; the Mosquitto ACL | The role is fixed when the key is created; the build is the last point before that, and the car's key list is the only ground truth |
| Only Home Assistant can talk to the board | The board's API encryption key (firmware); `tests/test_home_energy.py`: no policy but `home-assistant` names `192.168.1.23` | The LAN cannot be filtered (no router firewall), and Cilium's `world` entity and the audit-mode namespaces let other pods open the port, so the key is the control; the test keeps the cluster's allow-lists to one policy |
| Only evcc and Home Assistant command the car | Mosquitto ACL (git) | The broker is the one place every command passes |
| evcc reaches only DNS, Mosquitto and the wall charger | `59-evcc.yaml` with enforcement on; `tests/test_evcc.py` | Network policy is the only control on a pod's egress |
| No device brand, model or car identifier in git | The encrypted packages and `evcc.yaml`; `tests/test_esphome.py`; `tests/test_evcc.py` (no plaintext `evcc.yaml` under `apps/`) | The repository is public |
| The car charges without evcc | The car's own charge limit and current (the car) | A cluster outage must not strand the car |
| Topics agree across evcc, the bridge and the stream | `tests/test_evcc.py`: the `.example`'s topics, the automations' triggers and the stream's entities against one list | Three files in two apps drift silently otherwise |

## Testing

- Unit, in CI: `tests/test_esphome.py` (both boards, the new rules, the
  role guard with a generated package), `tests/test_home_energy.py` (the
  6053 rule's two addresses, `.23` named only by `home-assistant`), new
  `tests/test_evcc.py` (ACL block, topics, the stream's entities and the
  republished ones, evcc's egress, no plaintext config, the automations'
  payload checks present), `tests/prometheus/home_energy_test.yaml`
  (`CarKeyOffline`), `tests/alertmanager/routes.txt`, kubeconform,
  Kyverno and repo policy over `deploy/`.
- `tests/test_evcc.py` also checks the tariff block of the `.example`
  (structure, placeholders, no feed-in, no planner), the three charging
  scripts (only `mqtt.publish` to known topics, the payloads, the 06:00
  template) and that `Charge choice` reads only the mode and the plan
  target; `tests/test_home_watch.py` that the watch's charging tiles call
  the scripts.
- On the Mac: the tariff's rates from the pinned evcc image with stand-in
  prices; the charging scripts and sensors on a throwaway Home Assistant
  with a local Mosquitto.
- On the Mac before sealing: `scripts/evcc-config.sh check`;
  `scripts/esphome.sh config car-key` with the real secrets.
- Not in the kind boot: evcc needs its Secret and a PVC
  (`ci/kind-workloads.txt` admits neither).
- Live, per stage: the acceptance criteria, in the report.

## Rollback

- Board: the previous firmware over the air (`git revert`, then `upload`);
  the car's key list removes the key in seconds.
- evcc: a revert of its PRs; Argo CD prunes the app; the PVC is `Retain`.
  The car charges as before evcc existed.
- Home Assistant: a revert of the configuration PR; the next start drops
  the stream and the bridge.
- Keycloak: a revert of the realm lines; `apply.sh` keeps clients it did
  not create, so the `evcc` client is deleted by hand in the admin console
  if wanted.

## Docs

- `docs/home-automation.md`: a "Charging" section (the flow, the board,
  the bridge, the defaults, why it is like this); the Devices rows for the
  charger and the car become generic ("EV charger: local API, read-only,
  through evcc"; "Car: Bluetooth key board, local"); the mermaid names
  categories.
- `docs/runbooks/esphome-devices.md`: the car key board (build, factory
  image, first flash in a browser, the listener, pairing, key rotation and
  removal).
- `docs/runbooks/car-charging.md`: evcc config edits with
  `scripts/evcc-config.sh`; the minimum and maximum current as the only
  settings in `evcc.db`, re-applied with `scripts/evcc-config.sh settings`
  after a restore; the wall charger's address change; the charging
  defaults, and that an evcc restart ends a fast session; "evcc down for
  long: set `number.voiture_charging_amps` to 15 in Home Assistant" (a
  charge evcc stopped resumes only on a re-plug, at the last current set);
  the MQTT password rotation in both Secrets in one PR; the stage checks;
  the solar forecast (source, how to change it, the checks, outage).
- `docs/home-automation.md` "Who does what": evcc decides charging and
  stores sessions and costs; Home Assistant holds the house's sensors and
  feeds evcc, and its buttons only tell evcc; Grafana holds history and
  analysis. The runbook links it, and documents the charging choices and
  the tariff.
- `docs/backups.md`, `docs/networking.md` (the address `.23`),
  `README.md` Services table, `techradar/entries.yaml` (evcc, Open-Meteo).
