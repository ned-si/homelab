# Car charging: evcc

Who does what: evcc decides the charging and stores sessions and their
cost; Home Assistant holds the house's sensors, feeds evcc and carries out
its commands, and its buttons only tell evcc the choice; Grafana shows
the history. Details in
[home-automation.md](../home-automation.md#who-does-what).

evcc (namespace `evcc`) decides how much current the car may draw. It
cannot command the wall charger, so it commands the car: it publishes to
`car-cmd/#` on Mosquitto, and Home Assistant's command bridge
(`apps/home/config/evcc-automations.yaml`) turns that into actions on the
car key board. The car's state comes back over Home Assistant's state
stream (`ha-state/#`). Flow and decisions: spec `solar-surplus-charging`,
[design.md](../../.kiro/specs/solar-surplus-charging/design.md).

evcc runs one replica. Its meters are grid and solar power from the same
state stream (`sensor.reseau_power` and `sensor.solaire_puissance`), and
its default mode is solar only ([Charging defaults](#charging-defaults)).

Before you start: the shell of
[Before you start](alerts/README.md#before-you-start), with `kubectl` on
the cluster, and Docker running (`open -a Docker`) for
`scripts/evcc-config.sh check`.

## Change the config

evcc's whole `evcc.yaml` is the key `evcc.yaml` of
`apps/secrets/evcc-config.sops.yaml`. The file is sealed because it holds
the MQTT password and the wall charger's template.
`apps/secrets/evcc-config.sops.yaml.example` has the same structure with
`<placeholders>`.

1. In a worktree off `origin/main`:

   ```sh
   scripts/evcc-config.sh edit
   ```

   This opens the decrypted file in `$EDITOR` through `task secrets:edit`,
   then runs `check`. Expected last line:
   `evcc-config: checkconfig ok (evcc/evcc:<version>@sha256:<digest>)`.
2. If you change the template's structure, change the `.example` the same
   way. `tests/test_evcc.py` checks that its MQTT topics match the bridge
   and the stream.
3. Open the PR. `check` only parses the file: it does not build devices or
   reach them. A config that evcc cannot load makes the pod crash-loop, so
   Argo CD reports the app degraded and the automatic rollback reverts the
   merge.
4. evcc reads the file only at start. When the sealed file changed,
   `edit` sets the Secret's key `revision` and the annotation
   `homelab.lilalala.com/config-revision` in `apps/evcc/deployment.yaml`
   to the UTC time: run `task render` and commit both. The merge then
   rolls evcc, and the init container `wait-config` holds the new pod
   until `secrets-apps` has synced the Secret
   ([secrets.md](../secrets.md#a-config-read-only-at-start)).
   `tests/test_evcc.py` fails a sealed edit without the bump. The rollout
   ends a fast session
   ([Fast mode and evcc restarts](#fast-mode-and-evcc-restarts)).

Never add devices, meters or vehicles in evcc's UI: they would live in
`evcc.db`, outside git. List what evcc runs:
`curl -s -m 10 http://127.0.0.1:7070/api/state | jq '.loadpoints[0] | {chargerName, vehicleName, mode}'`
through the port-forward below.

## Settings in evcc.db

evcc 0.320 ignores the loadpoint's `minCurrent` and `maxCurrent` in
`evcc.yaml` and keeps them in `evcc.db` (defaults 6 A and 16 A). These are
the only settings held there. Set them, and set them again after a restore
of `evcc.db`, with evcc running:

```sh
scripts/evcc-config.sh settings 1
```

Expected: `evcc-config: minCurrent=1 maxCurrent=15`. The command opens a
`kubectl port-forward` to `svc/evcc`, posts both values and reads them back
from `/api/state`. It exits 1 when evcc is not running or when the values
do not match.

Where the two values come from (measured 2026-12-23):

- Minimum 1 A: the lowest current the car holds over Bluetooth. Set to 5,
  4, 3, 2 and 1 A while charging, the wall charger read 5.1, 4.0, 3.1, 2.1
  and 1.2 A per phase; at 1 A the car takes about 0.8 kW on three phases.
  This is the floor of solar-only charging: evcc starts once the export
  is above it.
- Maximum 15 A: the wall charger's pilot current (`sensor.voiture_charger_max`).
  The car never draws more than the pilot, and the car key board takes
  the range of `number.voiture_charging_amps` from the car, so a 16 A
  command is rejected. The pilot comes from the wall charger's own
  maximum, set at commissioning for the circuit breaker and cable. Raise
  evcc's maximum only after an electrician has raised that.

The admin password of evcc's UI is in `evcc.db` too, stored hashed, and
kept in the operator's password manager. With a new or lost `evcc.db`,
evcc asks for it at the first visit, and any `household` member who opens
https://charge.lilalala.com first could set it. Set it at once through the
port-forward (step 3 of the
[supervised control test](#supervised-control-test)).

After a restore of `evcc.db` (the restic repository `evcc/data`,
[backups.md](../backups.md#how-to-restore)), run
`scripts/evcc-config.sh settings 1` again with evcc running, and check
that the admin password still works.

## Charging defaults

Owner decision, 2026-12-09: the car charges from the solar surplus only,
and fast only when the operator asks for it.

| Setting | Value | Where it lives |
| --- | --- | --- |
| Default mode | `smart` (solar only), applied again on every unplug | loadpoint `mode: pv` in `evcc.yaml`, which evcc 0.316 and later reads as `smart` |
| Always charge | off: no charging at the minimum power from the grid when the surplus is low | `evcc.db`, set in evcc's UI; it replaced the old `minpv` mode and stays set across unplugs |
| Grid top-up | none: start after 1 minute of export above the minimum charging power, stop after 3 minutes of import | loadpoint `enable` and `disable` thresholds 0 in `evcc.yaml`, evcc's default delays |
| Charge limit | 90% | the car, `number.voiture_charging_limit`; evcc reads it and sets none of its own |
| Minimum state of charge | none | nothing set in evcc |
| Charge plans | none by default; Plan sets a one-off plan ([Charging choices](#charging-choices)) | the car's plan in `evcc.db`, deleted by evcc when reached or expired |
| Minimum and maximum current | 1 A and 15 A | `evcc.db` ([Settings in evcc.db](#settings-in-evccdb)) |

Do not set a minimum state of charge, a limit, a plan, always charge, the
solar share or the thresholds in evcc's UI without the operator: evcc keeps them in `evcc.db`, where they
override `evcc.yaml`. The one exception is the one-off plan of the Plan
choice.

Set the charge limit once in Home Assistant: `number.voiture_charging_limit`
to 90. The car keeps it without evcc. Check evcc's side:

```sh
kubectl -n evcc port-forward svc/evcc 7070:7070 > /dev/null 2>&1 &
PF=$!
sleep 3
curl -s -m 10 http://127.0.0.1:7070/api/state | jq '(.result // .) | {
  grid: .grid.power, pv: .pvPower,
  loadpoint: (.loadpoints[0] | {mode, alwaysCharge, solarShare, minSoc, limitSoc, vehicleLimitSoc}),
  car: (.vehicles.car | {minSoc: (.minSoc // 0), plan: (.plan // null), repeatingPlans})}'
kill "$PF"
```

Expected: `grid` and `pv` within 10 s of what Home Assistant shows for
`sensor.reseau_power` and `sensor.solaire_puissance` (grid negative while
exporting); the loadpoint's `"mode": "smart"`, `"alwaysCharge": "off"`,
`"solarShare": 1`, `"minSoc": 0`,
`"limitSoc": 0` and `"vehicleLimitSoc": 90`; the car's `"minSoc": 0`,
`"plan": null` and no `repeatingPlans`. With no surplus, a car plugged in
stops within 4 minutes and stays stopped. With a plan picked, the car's
`plan` shows its target and time instead of `null`.

## Charging choices

The operator picks one of three choices, in evcc's UI or with the
scripts of `apps/home/config/evcc-scripts.yaml` (buttons on the Car
dashboard and the watch). The scripts only publish evcc's MQTT setters;
evcc decides the charging.

| Choice | Script | evcc state | What the script publishes | Ends |
| --- | --- | --- | --- | --- |
| Solar | `script.charge_solar` | mode `smart`, no plan | `smart` to `evcc/loadpoints/1/mode/set`, then the plan delete to `evcc/vehicles/car/planSoc/set` | never: the default |
| Plan | `script.charge_plan` | mode `smart`, a plan of 90% by the next 06:00 | `smart`, then `{"time": "<next 06:00 with offset>", "value": 90}` | evcc deletes the plan when it is reached, or at 06:00 when the car is not charging |
| Fast | `script.charge_fast` | mode `now`, no plan | the plan delete, then `now` | on unplug or an evcc restart, back to Solar |

The plan delete is `{"time": "0001-01-01T00:00:00Z", "value": 0}`. With a
plan, evcc charges from the surplus as in Solar and buys only what is
still missing from the grid, at full power, in the cheapest hours before
06:00. A plan does not read the solar forecast (an evcc limitation): sun
counts once it shines. The plan survives an unplug.

Home Assistant shows the result, from evcc's own topics:
`sensor.charge_choice` (`Solar`, `Plan`, `Fast` or `Off`, from
`select.mode_de_charge` and the plan), `sensor.charge_plan_target` (%, 0
without a plan, from `evcc/loadpoints/1/effectivePlanSoc`) and
`sensor.charge_plan_time` (from `evcc/loadpoints/1/effectivePlanTime`).
A plan set in evcc's UI shows as `Plan` too.

Check evcc's side through the port-forward of
[Charging defaults](#charging-defaults):

```sh
curl -s -m 10 http://127.0.0.1:7070/api/state | jq '(.result // .) | {mode: .loadpoints[0].mode, plan: .vehicles.car.plan}'
```

Expected: Solar `{"mode": "smart", "plan": null}`, Plan `"mode": "smart"`
with `"plan": {"soc": 90, "time": "<next 06:00>"}`, Fast
`{"mode": "now", "plan": null}`.

## Solar forecast

evcc shows the expected solar production from
[Open-Meteo](https://open-meteo.com/en/pricing): no account, no key, free
for non-commercial use up to 10,000 calls a day; evcc calls it about 24
times a day. The `tariffs.solar` block is in the sealed `evcc.yaml`
because it holds the house's location (town level); the location never
goes into a committed file. The `.example` shows the keys: `az` is the
compass bearing minus 180 (0 south, -90 east, 90 west), `dec` the tilt
from horizontal.

Change it as in [Change the config](#change-the-config); the merge
restarts evcc, so not during a fast session
([Fast mode and evcc restarts](#fast-mode-and-evcc-restarts)).
Check it with the port-forward of [Charging defaults](#charging-defaults)
and:

```sh
curl -s -m 10 http://127.0.0.1:7070/api/state |
  jq '(.result // .).forecast.solar | {today: .today.energy, tomorrow: .tomorrow.energy, scale}'
```

Expected: `tomorrow` above 0 (Wh). After 14 days with data, a `scale`
(production over forecast, median) outside 0.8-1.2 means the array's
parameters need a look.

The forecast does not change charging in solar-only mode: `smart` follows
the measured surplus. Charge plans do not read it either
([evcc's docs](https://docs.evcc.io/en/tariffs)); only evcc's optimizer,
which needs a sponsor token (none here), would.

Open-Meteo down when evcc starts: evcc starts and charges without the
forecast, logs `creating tariff ... failed` and tries again every 15
minutes. Down later: evcc retries every hour and keeps the last data. Do
not paste those log lines anywhere: they carry the coordinates.

evcc publishes the forecast on MQTT for Home Assistant:
`evcc/site/forecast/solar` (JSON with `today.energy`, `tomorrow.energy`,
`scale` and `timeseries`) and `evcc/site/tariffSolar` (expected power now,
in W). Home Assistant turns them into the MQTT sensors
`sensor.solar_forecast_rest_of_today` and `sensor.solar_forecast_tomorrow`
(kWh, no state class, so no statistics: a forecast is not a meter) and
`sensor.solar_forecast_power` (W, a measurement), in
`apps/home/config/configuration.yaml`; the Home dashboard's Energy now
section shows them on one card. The Energy dashboard shows a forecast only
from an integration with an energy platform, so not these.

## Tariff

evcc knows the utility's double tariff, so a charge plan buys its grid
energy in the cheapest hours before the deadline. `tariffs.currency` and
`tariffs.grid` (type `fixed` with `zones`) are in the sealed `evcc.yaml`
because the prices identify the utility; the `.example` shows the
structure with placeholders.

| Hours, Europe/Zurich | Price | In `tariffs.grid` |
| --- | --- | --- |
| Monday to Friday, 06:00-22:00 | normal | `price` |
| Monday to Friday, 22:00-06:00 | reduced | zone `days: mon-fri`, `hours: "0-6,22-0"` |
| Saturday and Sunday, all day | reduced | zone `days: "sat,sun"` |

- The schedule is the utility's public tariff sheet. It matches the
  meter's two registers ([grid reader](grid-reader.md)).
- The prices are the energy component, without VAT, as in the sealed
  `energy-tariffs` that Grafana uses. Grid fees and taxes do not change
  which hours are cheaper. evcc's session costs show the energy part only.
- On days of high solar production in its grid the utility may apply the
  reduced price during the day. evcc cannot know that ahead and counts
  the normal price.
- No feed-in price. In 2026 the utility pays a quarterly reference price,
  and from 2027 the 15-minute market price, so a fixed value would soon be
  wrong. It would only change evcc's savings figures, never charging.
- The tariff alone never charges from the grid: `smart` follows the
  surplus and no cost limit is set. Only a charge plan or fast mode uses
  grid power.

A price change: put the new period line in
`apps/secrets/energy-tariffs.sops.yaml` ahead
([secrets](../secrets.md)). evcc's fixed tariff has no start date, so
change `evcc.yaml` with `scripts/evcc-config.sh edit` for the day the
price applies, merge, then `kubectl -n evcc rollout restart deploy/evcc`,
not during a fast session
([Fast mode and evcc restarts](#fast-mode-and-evcc-restarts)). Check it
with the port-forward of [Charging defaults](#charging-defaults) and:

```sh
curl -s -m 10 http://127.0.0.1:7070/api/tariff/grid | jq '(.result // .).rates[:3]'
curl -s -m 10 http://127.0.0.1:7070/api/state | jq '(.result // .) | {currency, smartCostLimit, tariffGrid}'
```

Expected: 15-minute rates for the coming days, each `start` from Monday
to Friday 06:00-21:45 local at the normal price and every other at the
reduced one; `"currency": "CHF"`, `"smartCostLimit": null` and
`tariffGrid` the price of now.

## Fast mode and evcc restarts

Fast mode (`now`) is set at runtime, in evcc's UI or with
`script.charge_fast` or the select `Mode de charge` in Home Assistant. evcc applies the loadpoint's `mode`
from `evcc.yaml` when it starts and when the car is unplugged, so an evcc
restart (an image bump by Renovate, a config change, a pod moved to
another node) ends a fast session. Pick fast again after the restart.

## evcc down for long

The car keeps the last current evcc set, and a charge that evcc stopped
resumes only on a re-plug. If evcc is down for more than a day, or will be:

1. In Home Assistant, set `number.voiture_charging_amps` to 15.
2. Turn `switch.voiture_charger` on, or unplug the car and plug it back
   in.

Expected: `sensor.voiture_charger_current` near 15 A within two minutes.
The car then charges as it did before evcc, up to its own charge limit.

## Supervised control test

Run it with the operator at home, after a change to the command bridge,
the board or evcc's vehicle.
The car must be plugged in and the car key board paired. It proves that
the pod runs hardened, that the UI answers behind Keycloak, that wake,
start, stop and the current reach the car through Mosquitto, the command
bridge and the board, that Home Assistant sets evcc's mode, that the car
charges with evcc stopped, and that the backup runs.

1. In Home Assistant, check that `sensor.voiture_iec_61851` is enabled
   (the board creates it disabled) and shows `B` or `C`.
2. Stop Argo CD from undoing the scale steps below, and check that evcc
   runs:

   ```sh
   kubectl -n argo annotate application evcc argocd.argoproj.io/skip-reconcile=true
   kubectl -n evcc rollout status deploy/evcc --timeout=120s
   ```

   Expected: `deployment "evcc" successfully rolled out`.
3. Open a port-forward in a second terminal and leave it running for the
   rest of the test:

   ```sh
   kubectl -n evcc port-forward svc/evcc 7070:7070
   ```

   Open `http://127.0.0.1:7070`. If evcc asks for a new admin password
   (`evcc.db` new or lost), set it now,
   before anyone uses the public route, so that nobody else sets it
   first. Then, in the first
   terminal: `scripts/evcc-config.sh settings 1`. Expected:
   `evcc-config: minCurrent=1 maxCurrent=15`.
4. The pod runs as non-root with a read-only root filesystem:

   ```sh
   kubectl -n evcc get pod -l app.kubernetes.io/name=evcc \
     -o jsonpath='{.items[0].spec.securityContext.runAsUser} {.items[0].spec.containers[0].securityContext.readOnlyRootFilesystem}{"\n"}'
   ```

   Expected: `65532 true`.
5. The public UI: a member of `household` signs in at
   https://charge.lilalala.com. Expected: Keycloak's sign-in, then
   evcc's UI with the loadpoint and the car shown connected (the wall
   charger's status). An account in neither `household` nor `admins` is
   refused.
6. Wake: leave the car untouched until it sleeps (the car's own app, or
   `scripts/esphome.sh logs car-key`, shows it asleep). In Home
   Assistant, press `button.voiture_wake_up`. Expected: within a minute
   the car is awake and `sensor.voiture_battery` shows a fresh value.
7. Fast mode: `curl -s -m 10 -X POST http://127.0.0.1:7070/api/loadpoints/1/mode/now`.
   Within a minute, Home Assistant shows `switch.voiture_charger` on,
   `number.voiture_charging_amps` at 15, and the car charging.
8. Current: in evcc's UI at `http://127.0.0.1:7070`, lower the
   loadpoint's maximum current to 8 A, or
   `curl -s -m 10 -X POST http://127.0.0.1:7070/api/loadpoints/1/maxcurrent/8`.
   Expected: `number.voiture_charging_amps` goes to 8, and
   `sensor.voiture_charger_current` follows within two minutes. Restore
   the maximum with `scripts/evcc-config.sh settings 1`. Expected:
   `evcc-config: minCurrent=1 maxCurrent=15`.
9. Stop: `curl -s -m 10 -X POST http://127.0.0.1:7070/api/loadpoints/1/mode/off`.
   Expected: within 60 s, `switch.voiture_charger` goes off and the car
   stops charging.
10. Mode from Home Assistant: set the select `Mode de charge` to `now`.
    Expected: evcc's UI shows fast mode, and the car charges again within
    a minute.
11. evcc stopped while charging: with the car charging in fast mode, stop
    evcc:

    ```sh
    kubectl -n evcc scale deploy/evcc --replicas=0
    ```

    Expected: 5 minutes later, `sensor.voiture_charger_current` is still
    above 0. Unplug the car and plug it back in, with evcc still at 0.
    Expected: the car charges (`sensor.voiture_charger_power` above 0, or
    `sensor.voiture_charger_current` near 15 A, in Home Assistant).
    Then start evcc again:

    ```sh
    kubectl -n evcc scale deploy/evcc --replicas=1
    kubectl -n evcc rollout status deploy/evcc --timeout=120s
    ```

    The port-forward ended with the old pod: start it again in the second
    terminal. Expected: evcc starts in mode `smart` (from `evcc.yaml`) and,
    with no surplus, stops the charge within 4 minutes, so it controls the
    car again.
12. Backup: a Job created from `evcc-backup` runs on evcc's node; the
    first one creates the repository:

    ```sh
    kubectl -n evcc create job evcc-backup-manual --from=cronjob/evcc-backup
    kubectl -n evcc wait --for=condition=complete job/evcc-backup-manual --timeout=15m
    kubectl -n evcc logs job/evcc-backup-manual | tail -1
    kubectl -n evcc delete job evcc-backup-manual
    ```

    Expected: `job.batch/evcc-backup-manual condition met`, then
    `PASS: evcc.db in the snapshot`.
13. Stop the port-forward (Ctrl-C), make sure evcc runs and hand it back
    to Argo CD:

    ```sh
    kubectl -n evcc scale deploy/evcc --replicas=1
    kubectl -n argo annotate application evcc argocd.argoproj.io/skip-reconcile-
    ```

    Expected: in Argo CD, `evcc` is `Synced` and `Healthy`, with 1 pod.
14. Set the mode back to `smart` in evcc's UI or with `Mode de charge`, or
    unplug the car: it then charges from the surplus only.

If a step fails, go straight to step 13.

## The wall charger's address changes

evcc reads the wall charger's local API on `192.168.1.156`, TCP 80: the
car's connection, the contactor, power and session energy. The address
is a DHCP lease in the router's pool, so a lost lease or a router reset
can move it. evcc then logs errors for the charger and stops controlling
the car, which keeps its last current. To fix it:

1. Find the new address (`lan_device_present` in Grafana, or `arp -an`),
   then check its local API:
   `curl -s -m 5 http://<address>/api/1/vitals | jq .vehicle_connected`.
   Expected: `true` or `false`.
2. `scripts/evcc-config.sh edit`: set the charger's `host: <address>`.
3. In `infrastructure/network-policies/59-evcc.yaml`, policy `evcc`, set
   the wall charger rule's `toCIDR` to `<address>/32`. Run `task render`.
   `tests/test_evcc.py` requires exactly one such rule.
4. Put both changes in one PR; the merge restarts evcc.

## Rotate the MQTT password

The `evcc` password is in two Secrets: the `evcc` key of
`apps/secrets/mosquitto-users.sops.yaml` and `mqtt.password` in
`evcc.yaml`. Change both in one PR, or evcc loses the broker:

1. Generate a new password: `openssl rand -base64 24 | pbcopy`.
2. `task secrets:edit -- apps/secrets/mosquitto-users.sops.yaml`: paste it
   as `evcc`.
3. `scripts/evcc-config.sh edit`: paste it as `mqtt.password`.
4. Update the `apps/secrets/evcc-config.sops.yaml` row in
   `ci/secret-rotation.tsv` to today's date.

## Rollback

Revert evcc's PRs. Argo CD prunes the app; the `evcc-data` volume is
`Retain`. The car keeps charging on its own, at the current and limit it
last received.
