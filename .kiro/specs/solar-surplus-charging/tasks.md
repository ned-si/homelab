# Tasks: solar-surplus-charging

One pull request per task, in this order unless a task says otherwise,
each `Spec: solar-surplus-charging#<n>`, from a worktree off `origin/main`,
merged with `scripts/pr-merge.sh` after green CI on a weekday between
08:00 and 21:00Z. Live steps that restart Home Assistant run on a weekday
during the day (Zurich). The operator's hands-on steps go to the
orchestrator in one message per stage. The stage 1 message holds: the
wall charger on the home Wi-Fi (task 4's precondition), the first flash,
the pairing, the MQTT integration entry, evcc's admin password, and that
with mode `off` the car charges only when the operator picks fast (today
it charges on every plug-in). Models, the car's identifiers and
the comparison stay in the local findings file; PRs, commits and docs use
the glossary's terms. Requirement numbers in brackets, acceptance criteria
as AC.

## Stage 1: the board and evcc, before the grid reader

- [x] 1. Car key firmware, branch `feat/car-key-firmware`, title
      `feat(esphome): car key board firmware and build`:
      `esphome/car-key.yaml`, the `esp32:` block moved from
      `esphome/common.yaml` into `esphome/solar-bridge.yaml`,
      `esphome/ci/car-stub.yaml`, the build secrets' `.example` keys
      (`car_key_api_key`, `car_key_ota_password`, `car_vin`,
      `car_ble_address`, `car.yaml`, `car-listener.yaml`),
      `scripts/esphome.sh` (board `car-key`, `--listen`, `factory --out`,
      the new rules, `guard role` on the validated `config.out`, the
      `ref:` check on `external_components` and
      `esp32.framework.components` of both packages),
      `scripts/ci/esphome-check.sh` for both boards,
      `tests/test_esphome.py`, the car key part of
      `docs/runbooks/esphome-devices.md`. The real values sealed with
      `task secrets:edit`: Wi-Fi as today, new API key and OTA password,
      the packages with the component's latest release SHA, its protocol
      library pinned by the SHA of the tag that release's
      `packages/board.yml` names, and `charging_amps_max: 16`; the VIN by
      the operator. Before the merge: `esphome config solar-bridge` output
      unchanged; `scripts/esphome.sh compile car-key --listen` and
      `compile car-key` exit 0 on the Mac with the real secrets. After the
      merge: the listener factory image for the operator's first flash,
      path and SHA-256 in the stage 1 message. Check: AC 1, AC 2.
      [1.1-1.7] (#2497)
- [x] 2. Home Assistant reaches the board, branch `feat/car-key-egress`,
      title `feat(home): egress to the car key board and its alert`:
      `192.168.1.23/32` added to the existing TCP 6053 rule in
      `70-home.yaml`, `tests/test_home_energy.py` (`car-key` in `BOARDS`
      here and in `tests/test_esphome.py`, `binary_sensor.voiture_statut`
      in the entity mapping, the scan for `.23` in other policies),
      `CarKeyOffline` in
      `home-energy.yaml` with its test, route line and runbook; `task
      render`. After the merge and the first flash: the listener's address
      into `car_ble_address`, `scripts/esphome.sh upload car-key` over the
      air, the board added in Home Assistant, its entity IDs recorded for
      task 3, then the operator's pairing. Check: AC 3, AC 4, AC 12; the
      key's role read in the car (AC 5). [2.1, 2.4, 6.1, 6.2] (#2506)
- [x] 3. The MQTT side of Home Assistant, branch `feat/home-evcc-mqtt`,
      title `feat(home): state stream and command bridge for evcc`:
      Mosquitto user `evcc` (key in `mosquitto-users`, its ACL block, a
      generated password), the `mosquitto` policy admitting `evcc`
      pods, `mqtt_statestream`, `automation evcc:` with
      `apps/home/config/evcc-automations.yaml` (the bridge, current range
      1-16 A, and the republish on Home Assistant's birth message), the
      `mqtt:` sensors and the mode select, the `config` init container
      copying the new file, `tests/test_evcc.py` (ACL, topics, stream and
      republished entities, payload checks, the entity IDs of task 2);
      `task render`. Needs the operator's MQTT
      integration entry first (stage 1 message). Check: from the Mac,
      `mosquitto_sub` as `evcc` on `ha-state/#` through a port-forward
      shows the car's battery level; a publish of `car-cmd/current` with
      `99` logs the warning and changes nothing; after a Mosquitto restart
      the `ha-state/#` topics are back once Home Assistant reconnects.
      [2.2, 2.3, 4.2-4.4] (#2511)
- [x] 4. The evcc app, branch `feat/evcc-app`, title `feat(evcc): charge
      controller app`. Precondition (stage 1 message): the operator
      confirms the wall charger is on the home Wi-Fi, joining it through
      its setup hotspot with the vendor's installer app if not; the agent
      finds its address (`lan_device_present`, or ARP by the vendor's OUI)
      and records that `curl -s -m 5 http://<addr>/api/1/vitals` returns
      JSON with `vehicle_connected`. If it cannot join, the vehicle-only
      charger instead (design: the wall charger). Contents: namespace
      `evcc` (restricted), the Application and
      the AppProject destination, `apps/evcc/` (Deployment, Service, PVC),
      `apps/secrets/evcc-config.sops.yaml` with its `.example` and
      rotation row, `scripts/evcc-config.sh` (`check`, `edit`,
      `settings`),
      `59-evcc.yaml` and the `evcc` enforcement block,
      `ci/image-signers.yaml`, `tests/test_evcc.py` (egress, no plaintext
      config), `docs/runbooks/car-charging.md`; stage 1 `evcc.yaml` (the
      wall charger, the car, no site meters, loadpoint mode `off` until
      task 9; fast mode by hand); `task
      render`. As built: the wall charger is on the Wi-Fi
      (`192.168.1.156`, 2026-12-11), so the charger is its template with
      that host and one `/32` rule on TCP 80; the vehicle also
      reads `status` from `sensor.voiture_iec_61851` through the stream
      (evcc 0.320 needs it); the Deployment ships `replicas: 0`, so the
      admin password, `settings 6` and AC 8 move into the supervised
      control test of `docs/runbooks/car-charging.md`. Before the merge: `scripts/evcc-config.sh check` exits 0;
      the image's arm64 variant confirmed by its manifest. After the
      merge: Argo CD `Synced` and `Healthy` at 0 pods and the enforcement
      switch (AC 6, first and last part). Check, in the supervised control
      test: the pod's security context (AC 6), evcc shows the car
      connected while plugged in, AC 8 (if the board's key cannot wake
      the car, `wakeup` comes out of the vehicle and the bridge in a
      follow-up PR). [3.1-3.3, 3.5, 3.7, 4.1, 5.5] (#2525)
- [x] 5. evcc's UI behind Keycloak, branch `feat/evcc-sso`, title
      `feat(evcc): charge.lilalala.com behind Keycloak`: the realm lines
      (`proxy_clients`, `clients.conf`, `access.conf`,
      `groups_scope_clients`), `EVCC_CLIENT_SECRET` in
      `platform/secrets/keycloak-proxy-clients.sops.yaml` and
      `apps/secrets/evcc-sso.sops.yaml` with its rotation row,
      `apps/evcc/sso.yaml`, `sso-alpha-config.yaml`, `httproute.yaml`,
      `charge.lilalala.com` in `docs/pentest/scope.yaml`
      (`in_scope.public_hostnames`; `scripts/published-hostnames.sh`
      derives it and is not edited), no blackbox probe; `task render`.
      After the merge: the 302 to Keycloak and an outsider refused (AC 7,
      first and last part). Check, in the supervised control test: a
      `household` member sees evcc's UI (AC 7), AC 9. [3.6] (#2575)
- [x] 6. Backup repository, branch `feat/evcc-backup-repo`, title
      `feat(bootstrap): restic writer for evcc`: only `evcc = "evcc"` in
      `restic_writers` in `bootstrap/aws-backup/main.tf` (a `restic_repos`
      entry without its manifest fails `scripts/check-restic-repos.sh`);
      applied by the `tofu` workflow after the merge. Check: the plan adds
      one IAM user, its policy and access key, and changes nothing else.
      [3.4] (#2509)
- [x] 7. evcc backups, branch `feat/evcc-backup`, title `feat(evcc):
      nightly backup of the evcc state`: `apps/evcc/backup.yaml`
      (`evcc-backup`, `evcc-prune`) and `"evcc/data", #
      apps/evcc/backup.yaml` in `restic_repos` together, the backup Jobs'
      policy, the writer's key as an `s3-backup` document for namespace
      `evcc` in `platform/secrets/s3-backup.sops.yaml` and its `.example`
      (that row's date updated in `ci/secret-rotation.tsv`), both in the
      PR before it merges, `docs/backups.md`; `task render`. With evcc at
      0 replicas both CronJobs ship suspended and are listed in
      `ci/non-backup-cronjobs.txt`; no `restic-targets.txt` line and no
      SLO record yet (task 9). After the merge, the `tofu` workflow adds
      the lifecycle rule. Check: the supervised control test's manual Job
      succeeds and creates the repository; AC 11 first half (the
      `backup-verify` restore waits for task 9). [3.4] (#2584)
- [x] 8. Stage 1 docs and checks, branch `docs/evcc-stage-1`, title
      `docs(home): charging with evcc, stage 1`: the Charging section and
      the generic charger and car rows in `docs/home-automation.md`,
      `docs/networking.md`, the `README.md` Services table,
      `techradar/entries.yaml`; `docs/runbooks/car-charging.md` lines for
      the 16 A reset when evcc is down for long, the `evcc.db` settings and
      a fast session ending on an evcc restart; the stage 1 checks (AC
      3-12, AC 10 with evcc at 0 replicas and a re-plug) in the run's
      report, run through the supervised control test of
      `docs/runbooks/car-charging.md` (AC 8 to 11). [2, 3, 6] (#2591)

## Stage 2: surplus charging, once the grid reader and the solar bridge are in

- [x] 9. Meters and charging defaults, branch `feat/evcc-surplus`, title
      `feat(evcc): grid and solar meters and charging defaults`: the
      `grid` and `pv` meters, `enable` and `disable` thresholds 0 and
      loadpoint `mode: pv` in `evcc.yaml` (design: Charging defaults),
      `sensor.reseau_power` and `sensor.solaire_puissance` in the state
      stream, `tests/test_evcc.py`, the defaults in
      `docs/runbooks/car-charging.md`. It also ends stage 1's holds: the
      Deployment at `replicas: 1`; `evcc-backup` and `evcc-prune` at
      `suspend: false` and moved from `ci/non-backup-cronjobs.txt` to
      `ci/active-cronjobs.txt`; the `slo:backup_target:info` record
      `{kind: restic, namespace: evcc, cronjob: evcc-backup}` in
      `backup-slo-targets.yaml`; the line
      `evcc-data|s3:evcc/data|evcc-data|/data/evcc.db` in
      `platform/backup-verify/scripts/restic-targets.txt`;
      `docs/backups.md` (the suspended notes, the freshness count) and the
      Charging section of `docs/home-automation.md`. Before the merge,
      with the operator at home: main's supervised control test (evcc
      scaled up by hand from 0, the admin password set through the
      port-forward before anyone opens the route, `settings 6`, wake,
      fast, 8 A, stop, the manual `evcc-backup` Job that creates the
      repository) passed and recorded in the run's report, since this
      PR starts evcc at the sync with nobody at the port-forward. The
      merge on the same UTC day as that Job, once
      `kubectl -n evcc get cronjob evcc-backup -o jsonpath='{.status.lastSuccessfulTime}'`
      shows it: the new SLO target is then fresh from the sync until the
      02:10 run, where otherwise `BackupNotFresh` pages 15 minutes after
      the sync. If the merge slips a day, run the Job (step 12) again
      first. After the merge: the car's charge
      limit set to 90% through `number.voiture_charging_limit` and read
      back; evcc's `minSoc` read as 0 and no plan in its UI. Starts only
      when #2005 and #2006 have their entities in Home Assistant. Check:
      AC 13 first half, AC 14. [5.1-5.4] (#2873)
- [x] 10. Minimum current, branch `feat/evcc-min-current`, title
      `feat(evcc): the car's measured minimum current`: with `evcc` scaled
      to 0 and the car charging, `number.voiture_charging_amps` set in
      Home Assistant to 5, 4, 3, 2 and 1 A, `sensor.voiture_charger_current`
      and the wall charger's power read after 2 minutes at each, evcc
      scaled back; the lowest held value set with `scripts/evcc-config.sh
      settings <A>` and recorded in `docs/runbooks/car-charging.md`. The
      bridge's range stays 1-16 A. Check: `settings` reads the value back.
      [5.5] (#2972)
- [ ] 11. The test session, no PR unless the runbook changes: the
      60-minute solar-only session on a sunny day, with the start time,
      the current steps and the grid import in the report. If no day by
      2026-12-22 gives an export of at least the floor for 60 minutes:
      the best session achieved (at least 15 minutes following the
      surplus, and a stop on import within the delay) in the report, and a
      deferred issue "60-minute surplus session" (`area/home`) on the
      board, linked from task 12. Check: AC 13. [5.6]
- [ ] 11a. Solar forecast, branch `feat/evcc-solar-forecast`, title
      `feat(evcc): solar forecast from Open-Meteo`: the `tariffs.solar`
      block in the sealed `evcc.yaml` and its `.example`, the 443 rule in
      `59-evcc.yaml`, `tests/test_evcc.py`, the runbook section, the
      Charging section, `docs/networking.md`, the radar; after the merge a
      `rollout restart` and the forecast read in `/api/state`. Check:
      AC 15. [3.5, 5.7]
- [x] 11b. The tariff, branch `feat/evcc-double-tariff`, title
      `feat(evcc): the double tariff for charge plans`: `tariffs.currency`
      and `tariffs.grid` in the sealed `evcc.yaml` next to the forecast's
      `tariffs.solar`, the `.example` with placeholders,
      `tests/test_evcc.py`, the runbook's Tariff section and the "Why it
      is like this" bullet on solar only; the rates checked on the pinned
      image with stand-in prices; after the merge a `rollout restart`.
      Check: AC 16. [5.9] (#2986)
- [x] 11c. The charging choices in Home Assistant, branch
      `feat/home-charging-choices`, title
      `feat(home): solar, plan and fast charging buttons`:
      `apps/home/config/evcc-scripts.yaml` (`charge_solar`, `charge_plan`,
      `charge_fast`), the `Charge plan target`, `Charge plan time` and
      `Charge choice` sensors, the config generator and the init
      container, `tests/test_evcc.py`, the runbook's Charging choices and
      the Charging section; the scripts and sensors on a throwaway Home
      Assistant before the PR. After the merge, live: the three choices
      from Home Assistant and a plan from evcc's UI, then the Charging
      section first in the Car dashboard's Car view, after the dashboard
      rebuild. Check: AC 17-19. [2.3, 2.5, 5.2, 5.8] (#2984)
- [x] 11d. The watch, branch `feat/watch-charge-plan`, title
      `feat(home): the three charging choices on the watch`:
      `watch_charge_solar` and `watch_charge_fast` call the scripts of
      11c, a new `watch_charge_plan`, `tests/test_home_watch.py`. Check:
      AC 20. [2.3] (#2987)
- [x] 11e. Who does what, branch `docs/charging-who-does-what`, title
      `docs(home): who does what between evcc, HA and Grafana`: the
      section in `docs/home-automation.md`, the runbook's summary and its
      link, the ticks of 11b-11e. [2.3, 2.5] (#2996)
- [ ] 12. Close the spec, branch `docs/close-solar-surplus-charging`:
      fold the requirements that hold into the area spec `media-home`
      and the decisions into `docs/home-automation.md` ("Why it is like
      this"), tick `home-automation` task 17 with this spec's PRs,
      repoint every link to `.kiro/specs/solar-surplus-charging`, delete
      the directory, a closed line in the index; the PR body says
      `Closes #2418`.
