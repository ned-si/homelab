---
kind: change
status: active
created: 2026-12-09
issue: 2418
---

# Requirements: solar-surplus-charging

## Introduction

The household car charges at the wall charger in the garage at full power
whenever it is plugged in. The house has a solar inverter, and its
electricity has a day price and a lower night price, so every kWh the car
takes from the solar surplus is a kWh the house does not buy. Home
Assistant already holds the energy setup from spec `ha-solar-energy`: the
solar bridge (an ESPHome board that reads the inverter, not flashed yet,
#2005) and the grid reader (a ready-made P1 reader on the utility meter,
arriving around 2026-12-14, #2006).

This spec adds the charge controller, evcc, and the car key board: an
ESP32-S3 board in the garage that holds a Bluetooth key of the car and
passes evcc's charging commands to it. The wall charger cannot be
controlled from outside, so evcc controls the charge through the car. It
replaces task 17 of spec `home-automation` (#1072), whose decisions it keeps
unless the design says otherwise.

Household rules that apply (operator, 2026-11-05 and 2026-12-09): no cloud
service and no subscription (the solar forecast from a free public API with
no account is the owner's exception, 2026-12-23); evcc is reachable by the household like Home
Assistant, but the operator is its only user (since 2026-12-25 the household
opens it from its portal tile); the work runs in two stages
so that the board and evcc are live before the grid reader arrives.

Device models, the car, the house and its layout stay out of git: the
spec, the code and the docs use the generic terms of the glossary. The
models, the comparison of the Bluetooth key projects and the addresses
observed on the LAN are in the operator's local findings file.

## Glossary

- **Charge controller**: evcc, app and namespace `evcc`, at
  `charge.lilalala.com`.
- **Car key board**: the ESP32-S3 board `car-key` in the garage, Home
  Assistant device `Voiture`, fixed address `192.168.1.23`. It runs ESPHome
  with a community component for the car's Bluetooth key protocol.
- **Car key**: the key pair the board creates and the car accepts at
  pairing, with the car's driver key role (design: The key role, driver).
- **Wall charger**: the charging station in the garage. It has a local
  read-only API (power, energy, car connected) and no control interface.
- **Command bridge**: two Home Assistant automations from git that turn
  evcc's MQTT commands into actions on the car key board's entities.
- **State stream**: Home Assistant's `mqtt_statestream` integration,
  configured in git, which publishes chosen entity states to MQTT for evcc.
- **Surplus**: solar production minus house consumption, read as the
  negative grid power at the grid reader.
- **Stage 1**: the car key board and evcc with the car and the wall
  charger, before the grid reader. **Stage 2**: the grid and solar meters
  in evcc and solar-surplus charging live.

## Requirement 1: The car key board

**User story:** As the operator, I want a board in the garage that can
start, stop and limit the car's charge over Bluetooth, so that no vehicle
cloud is needed.

1. THE car key board SHALL run ESPHome built from `esphome/car-key.yaml`
   with `scripts/esphome.sh`, on the pinned ESPHome of
   `esphome/requirements.txt`, like the solar bridge.
2. THE Bluetooth key component SHALL be a community ESPHome component
   pinned by a full 40-hex commit SHA inside the encrypted build secrets;
   no file under `esphome/` outside `secrets/` SHALL name it. The
   component's protocol library likewise, pinned by SHA in the same
   package.
3. THE board SHALL have the fixed address `192.168.1.23` in its firmware,
   with gateway `0.0.0.0` and no DNS server; no web server, fallback
   hotspot, captive portal, mDNS, MQTT, `http_request`, SNTP or
   `dashboard_import`.
4. THE board's native API SHALL need its own encryption key and OTA its own
   password, both in the build secrets.
5. THE car key SHALL be created with the driver key role; the build SHALL
   fail when the decrypted component configuration asks for any other role.
6. THE first flash SHALL be possible from a home PC in a browser (the
   operator's Mac has no USB); every later flash SHALL go over the air from
   the Mac.
7. THE car's identifiers (VIN, Bluetooth address) SHALL exist only in the
   encrypted build secrets.

## Requirement 2: Home Assistant shows the car

**User story:** As the operator, I want the car's charge state in Home
Assistant, so that I see it next to the house's energy.

1. Home Assistant SHALL connect to the car key board over the ESPHome
   native API at `192.168.1.23:6053`, through the 6053 rule of the
   `home-assistant` policy, and no other network policy SHALL name
   `192.168.1.23`; other hosts and pods are kept out by the board's API
   encryption key (6.2).
2. Home Assistant SHALL show the car's battery level, charge limit,
   charging state, charging current and charger power from the board, and
   evcc's mode, charge power and session energy from MQTT.
3. A household member with Home Assistant access SHALL be able to pick
   one of three charging choices from Home Assistant's buttons and the
   watch: Solar (evcc's mode `smart` without a charge plan), Plan (`smart`
   with a one-off plan of 90% by the next 06:00, 5.8) and Fast (`now`
   without a plan). The buttons SHALL only publish evcc's MQTT setters;
   evcc decides the charging.
4. WHEN the car key board has been offline for 1 hour THEN a `review`
   alert SHALL fire (an INFO event, no page).
5. Home Assistant SHALL show the active choice (Solar, Plan, Fast or Off)
   from evcc's own state, and with Plan its target and time, whether the
   choice was made in Home Assistant, on the watch or in evcc's UI.

## Requirement 3: The charge controller runs as code

**User story:** As the operator, I want evcc configured from git and
backed up like every other app, so that it can be rebuilt.

1. evcc SHALL run as app `evcc` in namespace `evcc`, one replica, from a
   digest-pinned image with an arm64 variant, under `restricted` Pod
   Security, non-root, read-only root filesystem.
2. evcc's configuration SHALL be the key `evcc.yaml` of the SOPS Secret
   `apps/secrets/evcc-config.sops.yaml`, mounted read-only, with an
   `.example` that shows its structure and a `ci/secret-rotation.tsv` row;
   it SHALL pass `evcc checkconfig` of the pinned image before it is
   sealed.
3. THE evcc templates used SHALL need no sponsor token.
4. evcc's state (sessions, settings) SHALL live on the PVC `evcc-data`
   (`iscsi-retain`), backed up nightly by restic to S3 under the 24 h
   freshness rule, with a weekly sample restore in `backup-verify`.
5. evcc SHALL reach only cluster DNS, Mosquitto, the wall charger's local
   API and, for the solar forecast (5.7), public addresses on TCP 443; its
   namespace SHALL enforce default-deny both ways from the first sync.
6. evcc's web UI SHALL be at `https://charge.lilalala.com` on the shared
   Gateway, behind an oauth2-proxy that admits the Keycloak groups `admins`
   and `household`.
7. WITH evcc stopped THEN the car SHALL charge after it is plugged in
   again, at the last current set in the car.

## Requirement 4: evcc controls the car

**User story:** As the operator, I want evcc to start, stop and set the
current of the charge, so that it can follow the sun.

1. evcc SHALL read the wall charger read-only (status, power, energy) and
   control the charge through the car: start, stop, current, wake. IF the
   wall charger cannot join the home Wi-Fi THEN evcc SHALL take status and
   power from the car instead (design: the wall charger).
2. evcc's commands to the car SHALL travel over MQTT to the command bridge;
   evcc SHALL hold no Home Assistant credential and have no network path to
   Home Assistant or the car key board.
3. Only evcc and Home Assistant SHALL be able to publish the command topics
   (Mosquitto ACL); the command bridge SHALL ignore a payload outside its
   allowed values and log a warning.
4. evcc SHALL read the car's battery level, charge limit and current over
   the state stream.

## Requirement 5: Charging follows the solar surplus (stage 2)

**User story:** As the operator, I want the car to charge from the solar
surplus by default, so that the house buys as little electricity for it as
possible.

1. evcc SHALL read grid power from the grid reader and solar power from the
   solar bridge, both through Home Assistant's state stream, the grid
   updated on every telegram of the utility meter (about every 15 seconds;
   evcc's control loop runs every 30 seconds).
2. THE default mode SHALL be solar only (owner, 2026-12-09): the car
   charges only from the surplus, whatever its state of charge, and not
   otherwise. No minimum state of charge is charged from the grid, grid
   power never tops up a low surplus, and no charge plan or ready-by target
   is set unless the operator picks Plan (5.8). Solar stays the default
   and applies again on every unplug. The exception is up to evcc's
   disable delay after plug-in, when the car starts charging on its own.
3. THE car's charge limit SHALL be 90%, set in the car, so that it holds
   without evcc and in every mode.
4. THE operator SHALL be able to switch to fast mode (all the power the
   wall charger gives, grid included) and back, from evcc's UI or Home
   Assistant. WHEN the car is unplugged THEN evcc SHALL return to solar
   only, so that fast mode never carries over to the next session.
5. THE loadpoint's minimum current SHALL be the lowest current the car is
   measured to hold over Bluetooth, and its maximum the wall charger's
   pilot current (15 A, measured 2026-12-23), set through evcc's API and checked by
   `scripts/evcc-config.sh settings`.
6. A surplus-charging test session SHALL be recorded: at least 60 minutes
   in solar-only mode where the charge current follows the surplus, and
   the charge stops within evcc's disable delay (3 minutes) of the house
   starting to import. IF no day by 2026-12-22 gives an export of at least
   the charging floor for 60 minutes THEN the best session SHALL be
   recorded instead (at least 15 minutes following the surplus, and a stop
   on import within the delay), and the 60-minute session SHALL become a
   deferred issue.
7. evcc SHALL show the expected solar production from a forecast service
   that needs no account, key or subscription. The site's location SHALL
   exist only in the sealed `evcc.yaml`. The forecast SHALL NOT change when
   the car charges in solar-only mode, and evcc SHALL start and charge when
   the service is unreachable.
8. WHEN the operator picks Plan THEN evcc SHALL hold a one-off plan for
   the car of 90% by the next 06:00 Europe/Zurich, in mode `smart`: the
   car charges from the surplus first, and evcc buys what is still missing
   from the grid in the cheapest hours before the deadline. evcc SHALL
   delete the plan when it is reached or has expired; Solar and Fast
   SHALL delete it. A plan does not read the solar forecast (an evcc
   limitation, design: Charging choices).
9. evcc SHALL know the utility's double tariff: the normal price on
   weekdays 06:00-22:00 and the reduced price at night and at weekends, in
   CHF, the energy component as the operator gave it. The prices SHALL
   exist only in the sealed `evcc.yaml`, and no feed-in price SHALL be
   configured.

## Requirement 6: Security of the car key

**User story:** As the operator, I want the car key to do as little as
possible, so that a stolen board or a compromised pod cannot open or move
the car.

1. THE car key's role SHALL be the driver role, the one the car pairs with
   (the charging-only role failed to pair, design: The key role, driver);
   evcc's commands SHALL stay limited to charging (start, stop, current,
   charge limit) by the Mosquitto ACL and the command bridge; the operator
   SHALL read the role in the car's key list at pairing and the result
   SHALL be in the stage 1 report.
2. A host on the LAN SHALL not be able to send a command to the board:
   every API call needs the board's encryption key.
3. THE car key SHALL be removable from the car's key list at any time
   without affecting the other keys, and the runbook SHALL say how.

## Non-functional requirements

- Stage 1 live before stage 2 starts (grid reader around 2026-12-14),
  stage 2 within two working days of the grid reader and the solar bridge
  being in Home Assistant, before 2026-12-23. Stage 2's test session
  depends on the weather (5.6).
- Changes are PRs with green CI, merged with `scripts/pr-merge.sh` on
  weekdays 08:00-21:00Z. Live steps that restart Home Assistant run on a
  weekday during the day (Zurich).
- No new paid service, subscription or purchase.

## Acceptance criteria

1. `ESPHOME_STUB=1 scripts/esphome.sh config car-key` exits 0 in CI, and
   `tests/test_esphome.py` passes for both boards (address, no gateway, no
   UI, no outbound client, API key and OTA password from `!secret`, no
   `external_components` key outside `secrets/`).
2. `scripts/esphome.sh config car-key` fails with `guard role` when the
   decrypted package sets a role other than the driver role.
3. `ping -c 3 192.168.1.23` from the Mac answers; Home Assistant's device
   `Voiture` shows `binary_sensor.voiture_statut` on, and
   `hass_binary_sensor_state{entity="binary_sensor.voiture_statut"}` is 1.
4. `kubectl -n home get cnp home-assistant -o yaml` lists
   `192.168.1.23/32` on TCP 6053; `tests/test_home_energy.py` scans every
   `CiliumNetworkPolicy` under `infrastructure/network-policies/` and
   `apps/` for `192.168.1.23` and allows it only in `home-assistant`.
5. The car's key list shows the board's key; its role is recorded in the
   stage 1 report as the driver role.
6. Argo CD shows `evcc` Synced and Healthy; the pod runs as non-root with a
   read-only root filesystem; `kubectl -n evcc get cnp` shows the
   enforcement switch with ingress and egress `true`.
7. `curl -s -m 10 -o /dev/null -w '%{http_code}' https://charge.lilalala.com/`
   returns 302 to Keycloak; after login, a member of `household` sees
   evcc's UI and a user outside `admins` and `household` is refused.
8. With the car plugged in and evcc in fast mode, evcc starts the charge;
   setting the mode to off stops it within two control cycles (60 s);
   lowering the loadpoint's maximum current in evcc's UI to 8 A sets the
   car's charging current to 8 A, read back in Home Assistant; then
   `scripts/evcc-config.sh settings` sets the maximum back to 15 A and
   reads it back. `button.voiture_wake_up` wakes the asleep car with the
   board's key.
9. Home Assistant shows the car's charging state and evcc's mode, and
   setting the mode in Home Assistant changes it in evcc's UI.
10. With the car charging in fast mode and `evcc` scaled to 0, the car
    still charges after 5 minutes; unplugged and plugged back in with evcc
    still at 0, it charges (charger power above 0 in Home Assistant); after
    the scale back, evcc controls it again.
11. A restic snapshot tagged `evcc-data` exists in `s3:evcc/data` and
    contains `/data/evcc.db`; `backup-verify`'s next run restores it.
12. From the Mac, `nc -vz -G 3 192.168.1.23 6053` connects, and an ESPHome
    API client without the key cannot list the board's entities.
13. Stage 2: evcc's UI shows grid and solar power that match Home
    Assistant's within 10 s; the test session of 5.6 (60 minutes, or the
    fallback session and its deferred issue) is in the report with its
    start time, the current steps and the grid import.
14. Stage 2 defaults: evcc's loadpoint shows mode solar only, `minSoc` 0
    and no plan; the car reports a charge limit of 90%. After a session in
    fast mode, unplugging and plugging the car back in shows solar only
    again, and with no surplus the car stops within 4 minutes of plug-in
    and stays stopped.
15. evcc's `/api/state` has `forecast.solar` with `tomorrow.energy` above
    0 and the UI shows the forecast; no committed file holds the site's
    coordinates; with the forecast service unreachable, evcc starts
    (checked with the pinned image on the Mac).
16. evcc's `/api/tariff/grid` lists every hour of Monday to Friday
    06:00-22:00 local at the normal price and every other hour at the
    reduced price; `/api/state` has `currency` `CHF`; no committed file,
    PR or commit holds a price or the utility's name.
17. Plan from Home Assistant sets evcc's plan for the car to 90% at the
    next 06:00 with mode `smart`; Home Assistant shows `Plan`, 90% and that
    time; on a weekday evening, every slot of the plan lies in reduced
    hours.
18. Fast from Home Assistant sets mode `now` and deletes the plan; Solar
    sets mode `smart` and deletes the plan; Home Assistant shows `Fast`
    and `Solar`.
19. A plan set in evcc's UI shows as `Plan` in Home Assistant, and its
    deletion as `Solar`.
20. The watch's charging tiles call the same three scripts, and give the
    results of AC 17 and 18.

## Out of scope

- A heat pump, a home battery, market tariffs, a feed-in price,
  repeating plans, and grid charging outside a plan.
- The car maker's cloud API and any paid relay.
- Controlling the wall charger itself: it offers no control interface.
- The wall charger's own Home Assistant integration: evcc publishes its
  power and session data to Home Assistant.
- Flash encryption and secure boot on the board (an irreversible eFuse
  change); removing the key from the car's key list is the response to a
  stolen board.
- An SLO for evcc (design: Availability).
- Renaming the vendor rows that `docs/home-automation.md` has today beyond
  the charger and car rows this spec touches; the rest is
  `home-automation` task 1.
