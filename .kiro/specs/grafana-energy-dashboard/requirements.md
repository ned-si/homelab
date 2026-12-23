---
kind: change
status: active
created: 2026-12-23
issue: 2872
---
# Requirements: grafana-energy-dashboard

## Introduction

Home Assistant has live solar production (the solar bridge, since
2026-12-23), grid import and export per tariff register (the grid reader,
since 2026-12-16), car charging and the heating zones. Its own Energy
dashboard shows them, but only inside Home Assistant and without costs per
register, seasons, or heating against the outdoor temperature.

The operator asked on 2026-12-23 for an energy and home dashboard in the
main Grafana (`grafana.lilalala.com`): solar production, house consumption,
grid import and export, self-consumption, car charging, heating against
outdoor temperature, trends over days, months and seasons, and costs from
the utility's tariff. Issue #2872, part of #1072. The public panel on the
nedsi.io dashboard (solar only) is its own issue, not this spec, apart from
the recording rules it reads (Requirement 4).

Non-goals: export revenue (no feed-in price given), network fees, taxes
and fixed fees in the costs, the HA Energy dashboard itself, and any house
value other than solar production in a recording rule.

## Glossary

- **Prometheus**: the main Prometheus of kube-prometheus-stack, which
  scrapes Home Assistant's `/api/prometheus` every 60 s (ServiceMonitor
  `home/home-assistant`) and keeps 30 days.
- **Statistics**: Home Assistant's long-term statistics in
  `home-assistant-postgresql`: tables `statistics` (hourly),
  `statistics_short_term` (5-minute, about 10 days) and `statistics_meta`.
- **`ha-statistics`**: the Grafana PostgreSQL datasource on the statistics,
  logging in as the role `ha_statistics_reader`.
- **Register 1, register 2**: the grid reader's import (and export)
  counters `sensor.reseau_energy_import_tariff_1` and `_2`. Register 1
  counts the normal tariff, register 2 the reduced tariff.
- **Tariff periods**: rows `valid_from`, normal price, reduced price, in CHF
  per kWh, sealed in `apps/secrets/energy-tariffs.sops.yaml` and loaded into
  `homelab.tariffs`.
- **Zurich day, Zurich month**: calendar day and month in `Europe/Zurich`.
- **Season**: meteorological, December to February is winter, counted in
  the year of its January.

## Requirements

### Requirement 1: Data path

**User story:** As the operator, I want the dashboard to show the same
numbers as Home Assistant, over all the history it keeps, so that I can
compare days, months and seasons.

1. Panels for now and up to 30 days SHALL query Prometheus through the
   dashboard variable `datasource`. Check: `tests/test_dashboards.py`.
2. Panels for today, days, months, seasons and costs SHALL query
   `ha-statistics` through the dashboard variable `statistics`. Check:
   `tests/test_dashboards.py`.
3. The role `ha_statistics_reader` SHALL log in with `SELECT` on
   `statistics`, `statistics_short_term`, `statistics_meta` and
   `homelab.tariffs` only, with no superuser, createdb, createrole,
   replication or bypassrls attribute and a connection limit. Check:
   `tests/test_ha_statistics_reader.py`; through Grafana, a query on
   `states` fails with `permission denied`.
4. Every SQL target SHALL read only the tables the role is granted. Check:
   `tests/test_dashboards.py::test_sql_reads_only_granted_tables`.
5. Every PromQL target SHALL aggregate over the `pod` and `instance`
   labels, so a Home Assistant restart does not split a line. Check: review
   of `platform/kube-prometheus-stack/dashboards/home-energy.json`.

### Requirement 2: Panels

**User story:** As the operator, I want one dashboard with the house's
energy and heating, so that I see at a glance what the house produces,
uses and costs.

1. The dashboard `Home / Energy` (uid `home-energy`) SHALL have the rows
   Now, Today, Power, Days, Months and seasons, Costs, Car and Heating, as
   in [design.md](design.md#panels). Check: `tests/test_dashboards.py`
   (`EXPECTED_UIDS`), and the screenshot in the PR of task 6.
2. House consumption SHALL be import plus solar minus export, and
   self-consumed solar solar minus export, never below 0. Check: review
   of the SQL in the dashboard.
3. The overview dashboard SHALL link the new dashboard
   (observability-alerting Requirement 5.2). Check: review of
   `homelab-overview.json`.

### Requirement 3: Costs

**User story:** As the operator, I want import costs from what the meter
counted on each register, so that the reduced tariff during the day is
priced right.

1. The cost of an hour SHALL be the import of register 1 times the normal
   price plus the import of register 2 times the reduced price, of the
   tariff period whose `valid_from` is the latest on or before that Zurich
   day. Check: review of the SQL in the dashboard.
2. Hours before the first tariff period SHALL have no cost. Check: review
   of the SQL.
3. Export SHALL be shown in kWh with no revenue. Check: review of the
   dashboard.
4. The tariff periods SHALL be loaded from the sealed `energy-tariffs` on
   every `home` sync; a file that does not load SHALL keep the previous
   periods and SHALL NOT fail the sync. Check:
   `tests/test_ha_statistics_reader.py`, the log of
   `job/statistics-reader-setup`.

### Requirement 4: Recording rules

**User story:** As the operator, I want the public dashboard to read only
solar production, so that nothing public shows when the house is empty.

1. The group `homelab.home-energy.recording` SHALL hold exactly three
   rules, `home:solar_power_watts:max`, `home:solar_energy_today_kwh:max`
   and `home:solar_energy_month_kwh:max`, each selecting only
   `sensor.solaire_*` entities. Check:
   `tests/test_home_energy.py::test_no_recording_rule_reads_the_grid`.
2. Today's rule SHALL read a Home Assistant utility meter that resets at
   Zurich midnight, and the month's one that resets at the start of the
   Zurich month, both from `sensor.solaire_production_totale`. Check:
   `tests/test_home_energy.py`, `tests/prometheus/home_energy_test.yaml`.

### Requirement 5: Public repository

**User story:** As the operator, I want the repository to stay free of
anything that names the utility, the house or its rooms.

1. No file in git SHALL hold the utility's name, a tariff price, a room
   name or an address; panel legends SHALL come from labels at run time.
   Check: review; `tests/test_dashboards.py` reads no price.

### Requirement 6: The reader's password

**User story:** As the operator, I want the reader's password handled like
every other credential.

1. The password SHALL be generated locally and sealed in
   `apps/secrets/ha-statistics-reader.sops.yaml` (the role) and
   `platform/secrets/grafana-datasource-ha-statistics.sops.yaml` (the
   datasource), with one value. Check: `scripts/secrets-check.sh`.
2. `docs/secrets.md` SHALL name it as the exception to "PostgreSQL
   passwords never exist in git" and give its rotation. Check: review.
3. Both files and `energy-tariffs` SHALL have rows in
   `ci/secret-rotation.tsv`. Check: `scripts/ci/secret_rotation.py coverage`.

### Requirement 7: Network

1. The ingress of `home-postgres` SHALL gain 5432 from Grafana and from
   the setup Job only, and Grafana's egress 5432 to
   `home-assistant-postgresql` only. Check: `task render:check`,
   `tests/test_security_controls.py`.
