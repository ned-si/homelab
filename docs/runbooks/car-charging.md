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

## Supervised control test

This is a one-off check in stage 1, done while the operator is at home.
The car must be plugged in and the car key board paired. It proves that
start, stop and the current reach the car through Mosquitto, the command
bridge and the board. Then evcc goes back to 0 replicas.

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
   terminal: `scripts/evcc-config.sh settings 6`. Expected: it reads back
   6 and 16.
4. The public route: open `https://charge.lilalala.com/` in a private
   window. Expected: Keycloak's sign-in; a member of `household` or
   `admins` then sees evcc's UI; an account in neither group is refused.
5. Fast mode: `curl -s -m 10 -X POST http://127.0.0.1:7070/api/loadpoints/1/mode/now`.
   Within a minute, Home Assistant shows `switch.voiture_charger` on,
   `number.voiture_charging_amps` at 16, and the car charging.
6. Current: `curl -s -m 10 -X POST http://127.0.0.1:7070/api/loadpoints/1/maxcurrent/10`.
   Expected: `number.voiture_charging_amps` goes to 10, and
   `sensor.voiture_charger_current` follows within two minutes. Restore
   the maximum with `scripts/evcc-config.sh settings 6`.
7. Stop: `curl -s -m 10 -X POST http://127.0.0.1:7070/api/loadpoints/1/mode/off`.
   Expected: `switch.voiture_charger` goes off and the car stops charging.
8. First backup, while the evcc pod runs (the Job follows it to its node):

   ```sh
   kubectl -n evcc create job --from=cronjob/evcc-backup evcc-backup-first
   kubectl -n evcc wait --for=condition=complete job/evcc-backup-first --timeout=600s
   kubectl -n evcc logs job/evcc-backup-first | grep evcc.db
   kubectl -n evcc delete job evcc-backup-first
   ```

   Expected: `job.batch/evcc-backup-first condition met`, and the log
   lists `/data/evcc.db` in the snapshot.
9. Stop the port-forward (Ctrl-C), put evcc back to 0 and hand it back to
   Argo CD:

   ```sh
   kubectl -n evcc scale deploy/evcc --replicas=0
   kubectl -n argo annotate application evcc argocd.argoproj.io/skip-reconcile-
   ```

   Expected: in Argo CD, `evcc` is `Synced` and `Healthy`, with 0 pods.
10. The car stays stopped. To charge as before, turn `switch.voiture_charger`
   on in Home Assistant, or unplug the car and plug it back in.

If a step fails, go straight to step 9.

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
