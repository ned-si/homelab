# Car charging: evcc

evcc (namespace `evcc`) decides how much current the car may draw. It
cannot command the wall charger, so it commands the car: it publishes to
`car-cmd/#` on Mosquitto, and Home Assistant's command bridge
(`apps/home/config/evcc-automations.yaml`) turns that into actions on the
car key board. The car's state comes back over Home Assistant's state
stream (`ha-state/#`). Flow and decisions: spec `solar-surplus-charging`,
[design.md](../../.kiro/specs/solar-surplus-charging/design.md).

Until the grid and solar meters are in evcc (stage 2), the Deployment
stays at `replicas: 0` so that evcc changes nothing about how the car
charges. The only exception is the
[supervised control test](#supervised-control-test).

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
4. When evcc is running, it reads the file only at start. After the
   merge, run `kubectl -n evcc rollout restart deploy/evcc`.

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
scripts/evcc-config.sh settings 6
```

Expected: `evcc-config: minCurrent=6 maxCurrent=16`. The command opens a
`kubectl port-forward` to `svc/evcc`, posts both values and reads them back
from `/api/state`. It exits 1 when evcc is not running or when the values
do not match.

The admin password of evcc's UI is in `evcc.db` too, stored hashed, and
kept in the operator's password manager.

After a restore of `evcc.db` (the restic repository `evcc/data`,
[backups.md](../backups.md#how-to-restore)), run
`scripts/evcc-config.sh settings 6` again with evcc running, and check
that the admin password still works.

## Fast mode and evcc restarts

Fast mode (`now`) is set at runtime, in evcc's UI or with the select
`Mode de charge` in Home Assistant. evcc applies the loadpoint's `mode`
from `evcc.yaml` when it starts and when the car is unplugged, so an evcc
restart (an image bump by Renovate, a pod moved to another node) ends a
fast session. Pick fast again after the restart.

## evcc down for long

The car keeps the last current evcc set, and a charge that evcc stopped
resumes only on a re-plug. If evcc is down for more than a day, or will be:

1. In Home Assistant, set `number.voiture_charging_amps` to 16.
2. Turn `switch.voiture_charger` on, or unplug the car and plug it back
   in.

Expected: `sensor.voiture_charger_current` near 16 A within two minutes.
The car then charges as it did before evcc, up to its own charge limit.

## Supervised control test

This is a one-off check in stage 1, done while the operator is at home.
The car must be plugged in and the car key board paired. It proves that
the pod runs hardened, that the UI answers behind Keycloak, that wake,
start, stop and the current reach the car through Mosquitto, the command
bridge and the board, that Home Assistant sets evcc's mode, that the car
charges with evcc stopped, and that the backup runs. Then evcc goes back
to 0 replicas.

1. In Home Assistant, check that `sensor.voiture_iec_61851` is enabled
   (the board creates it disabled) and shows `B` or `C`.
2. Stop Argo CD from scaling evcc back down, then start evcc:

   ```sh
   kubectl -n argo annotate application evcc argocd.argoproj.io/skip-reconcile=true
   kubectl -n evcc scale deploy/evcc --replicas=1
   kubectl -n evcc rollout status deploy/evcc --timeout=120s
   ```

   Expected: `deployment "evcc" successfully rolled out`.
3. Open a port-forward in a second terminal and leave it running for the
   rest of the test:

   ```sh
   kubectl -n evcc port-forward svc/evcc 7070:7070
   ```

   On the first visit, open `http://127.0.0.1:7070` and set the admin
   password. Do this right after the scale-up, before anyone uses the
   public route, so that nobody else sets it first. Then, in the first
   terminal: `scripts/evcc-config.sh settings 6`. Expected:
   `evcc-config: minCurrent=6 maxCurrent=16`.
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
   `number.voiture_charging_amps` at 16, and the car charging.
8. Current: in evcc's UI at `http://127.0.0.1:7070`, lower the
   loadpoint's maximum current to 8 A, or
   `curl -s -m 10 -X POST http://127.0.0.1:7070/api/loadpoints/1/maxcurrent/8`.
   Expected: `number.voiture_charging_amps` goes to 8, and
   `sensor.voiture_charger_current` follows within two minutes. Restore
   the maximum with `scripts/evcc-config.sh settings 6`. Expected:
   `evcc-config: minCurrent=6 maxCurrent=16`.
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
    `sensor.voiture_charger_current` near 16 A, in Home Assistant).
    Then start evcc again:

    ```sh
    kubectl -n evcc scale deploy/evcc --replicas=1
    kubectl -n evcc rollout status deploy/evcc --timeout=120s
    ```

    The port-forward ended with the old pod: start it again in the second
    terminal. Expected: evcc starts in mode `off` (from `evcc.yaml`) and
    stops the charge within 60 s, so it controls the car again.
12. Backup: the sealed `s3-backup` Secret for namespace `evcc` must exist
    (task 7 of the spec). `evcc-backup` is suspended, but a Job created
    from it runs, on evcc's node, and its first run creates the
    repository:

    ```sh
    kubectl -n evcc create job evcc-backup-manual --from=cronjob/evcc-backup
    kubectl -n evcc wait --for=condition=complete job/evcc-backup-manual --timeout=15m
    kubectl -n evcc logs job/evcc-backup-manual | tail -1
    kubectl -n evcc delete job evcc-backup-manual
    ```

    Expected: `job.batch/evcc-backup-manual condition met`, then
    `PASS: evcc.db in the snapshot`. `backup-verify` does not restore
    `evcc/data` until its `restic-targets.txt` line lands with task 9;
    note that in the report.
13. Stop the port-forward (Ctrl-C), put evcc back to 0 and hand it back to
    Argo CD:

    ```sh
    kubectl -n evcc scale deploy/evcc --replicas=0
    kubectl -n argo annotate application evcc argocd.argoproj.io/skip-reconcile-
    ```

    Expected: in Argo CD, `evcc` is `Synced` and `Healthy`, with 0 pods.
14. The car stays stopped. To charge as before, turn `switch.voiture_charger`
    on in Home Assistant, or unplug the car and plug it back in.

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
4. Put both changes in one PR. If evcc is running, restart it after the
   merge: `kubectl -n evcc rollout restart deploy/evcc`.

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
