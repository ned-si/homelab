# Tasks: ha-solar-energy

One PR per task, in order, each `Spec: ha-solar-energy#<n>`, merged with
`scripts/pr-merge.sh` on a green `ci`. Task 2 restarts Home Assistant and
merges only on weekdays 08:00-21:00Z. No task writes to the cluster
outside Argo CD; the live checks are read-only. "No new alerts" means
`ALERTS{alertstate="firing"}` holds the same alerts 15 minutes after the
sync as before the merge. PR titles and bodies use the generic names of
the spec (the solar inverter, the utility smart meter, the solar bridge,
the grid reader). Defaults: [requirements.md](requirements.md#decided-defaults).

What needs hardware or the operator is not a task: it is in the two
`blocked` issues that task 1 opens
([design, Hardware and operator work](design.md#hardware-and-operator-work)),
with acceptance criteria 10-15 as their checks.

- [x] 1. Firmware and its build (**not live**): `esphome/common.yaml`,
      `esphome/solar-bridge.yaml`, `esphome/grid-reader.yaml`,
      `esphome/ci/inverter-stub.yaml`, `esphome/requirements.in` and its
      hash-pinned `esphome/requirements.txt`, `esphome/secrets/esphome.sops.yaml`
      (API keys and OTA passwords generated and never printed, the
      inverter package in full with the component's SHA, Wi-Fi and
      inverter values as placeholders) and its `.example`, the
      `ci/secret-rotation.tsv` row, `scripts/esphome.sh`,
      `scripts/ci/esphome-check.sh`, the `esphome` job in `ci.yaml` (and in
      `ci`'s `needs` and loop), the Renovate `pip-compile` manager and the
      `pip_requirements` exclusion, `tests/test_esphome.py`
      ([design, Firmware](design.md#firmware)). Then open the two
      hardware issues and the `world:443` issue of
      [design, Found on the way](design.md#found-on-the-way), each on the
      board in Backlog.
      Check: the `esphome` job ran and passed on the PR; acceptance
      criteria 1-4; on the Mac `ESPHOME_STUB=1 scripts/esphome.sh compile
      grid-reader` and `ESPHOME_STUB=secrets scripts/esphome.sh compile
      solar-bridge` exit 0; after each run no `tmp.*` directory of the
      script is left under `$TMPDIR`; the three issues are on the board;
      after merge, the Renovate dependency dashboard lists `esphome` under
      `pip-compile` and its log has no "unsupported option" warning for
      the lock's header.
      [1.2-1.5, 2.1-2.3, 2.5, 3.3-3.5, 7, 8] (#2010)
- [x] 2. Home Assistant side (**live**, restarts Home Assistant): the
      `toCIDR` rule and the header sentence (text in
      [design, Reaching the boards](design.md#reaching-the-boards-from-the-cluster)) in
      `infrastructure/network-policies/70-home.yaml`,
      `apps/home/config/energy-store.json`, its line in the
      `home-assistant-config` generator, the `cp` and the log line in the
      `config` init container of `apps/home/home-assistant.yaml`,
      `tests/test_home_energy.py` (the entity mapping, the store, the
      policy), `task render`
      ([design, Reaching the boards](design.md#reaching-the-boards-from-the-cluster),
      [Energy dashboard](design.md#energy-dashboard)).
      Check: acceptance criteria 5 and 6; Applications `home` and the
      network-policies Application Synced and Healthy; the Home Assistant
      pod Running with 0 restarts; Job `postsync-smoke` Complete; no new
      alerts. [1.5, 3.1, 3.2, 4, 5.1, 5.2] (#2015)
- [x] 3. Rules and alerts (**live**, Prometheus rules only):
      `platform/kube-prometheus-stack/routes/home-energy.yaml` and its
      line in the routes `kustomization.yaml`,
      `tests/prometheus/home_energy_test.yaml`, the two
      `tests/alertmanager/routes.txt` lines,
      `docs/runbooks/alerts/EnergyReaderDown.md` and
      `EnergyReadingsMissing.md` with their index rows, the new row in the
      review table of `docs/sre.md` (text in
      [design, Alerts](design.md#alerts-and-recording-rules)), the rule checks in `tests/test_home_energy.py`,
      `task render` ([design, Alerts and recording rules](design.md#alerts-and-recording-rules)).
      Check: acceptance criteria 7 and 8; the `promtool` and
      `alertmanager` jobs green; no new alerts. [6, 9.1] (#2018)
- [x] 4. Docs and done (**live** for the radar):
      `docs/runbooks/esphome-devices.md` (build, first USB flash, OTA,
      logs, adding a board to Home Assistant, rotating its keys, updating
      the inverter component's SHA, wiring the grid reader with data to
      GPIO25 and a 470-1000 µF capacitor across 5 V and GND, USB power as
      the brownout fallback, a meter swap, the inverter fallback), the Energy section, the generic device rows,
      the mermaid and the corrected LAN egress sentence (text in
      [design, Found on the way](design.md#found-on-the-way)) of
      `docs/home-automation.md`, the `docs/secrets.md` Layout row
      `esphome/secrets/` | `esphome` (build secrets of the energy boards,
      decrypted only by `scripts/esphome.sh`) | none, not applied, the energy boards under The LAN in
      `docs/threat-model.md`, the `esphome/` row of the README layout and
      of `.kiro/steering/structure.md`, the ESPHome radar entry
      (`quadrant: platform`, `trial`, `moved: new`, `reason` and
      `reason_fr`, link
      `docs/home-automation.md#energy`) and the re-rendered radar, the
      energy part of the area spec `media-home`, a pointer to this spec in
      home-automation task 5 (inverter and meter). Then this spec's header
      `status: done`, `closed:`, its row moved to "Change specs, done" in
      `.kiro/specs/README.md` with the two hardware issues named, and
      #1987 closed with links to them.
      Check: links resolve in `ci`; acceptance criterion 9; the runbook
      alone lets a newcomer reflash a board over OTA.
      [9.2, 9.3, 10] (#2020)

- [x] 5. The ready-made grid reader (**live**, restarts Home Assistant;
      operator decision of 2026-12-03, [requirements, Summary](requirements.md#summary)):
      delete `esphome/grid-reader.yaml` and the grid reader's keys from
      the build secrets and their `.example`; `scripts/esphome.sh`,
      `scripts/ci/esphome-check.sh` and the `esphome` job's comment for
      the solar bridge only; `tests/test_esphome.py` for one board;
      the ESPHome `toCIDR` rule to `192.168.1.21/32` only and the header
      of `infrastructure/network-policies/70-home.yaml`; the recorder
      exclusion in `apps/home/config/configuration.yaml`
      ([design, The grid reader](design.md#the-grid-reader)); the energy
      store with the two tariff sources
      ([design, Energy dashboard](design.md#energy-dashboard)); the grid
      rules and their promtool tests
      ([design, Alerts](design.md#alerts-and-recording-rules));
      `tests/test_home_energy.py` (the grid reader's IDs, the store, the
      recorder exclusion, the policy rule for the reader); `task render`;
      the new runbook `docs/runbooks/grid-reader.md` and its index row;
      `docs/runbooks/esphome-devices.md` without the grid reader; both
      alert runbooks; the Energy section, the device rows and the mermaid
      of `docs/home-automation.md`; `docs/threat-model.md` (The LAN),
      `docs/secrets.md`, the README and `structure.md` `esphome/` rows,
      the area spec `media-home`. Then #2006 rewritten for the
      ready-made reader (operator and agent steps, criteria 13-15), this
      spec's header `status: done`, `closed:`, its index row back under
      "Change specs, done", and #1987 closed.
      Check: acceptance criteria 1, 2, 5 and 7 in `ci`; after the sync,
      criterion 6 (no `recorder` error), Applications `home` and the
      network-policies Application Synced and Healthy, the Home Assistant
      pod Running with 0 restarts, Job `postsync-smoke` Complete, no new
      alerts. [2, 3, 4.2, 4.3, 5.3, 6, 8, 10] (#2110)

The last task ticked sets `status: done`, `closed:`, and closes #1987.
