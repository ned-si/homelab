# Design: grafana-energy-dashboard

## Overview

One Grafana dashboard, `Home / Energy` (uid `home-energy`), on two
datasources:

- **Prometheus**, already scraping Home Assistant's `/api/prometheus`
  every 60 s, for "now" and up to 30 days at full resolution: power, the
  heating zones, outdoor temperature. Nothing new to deploy.
- **Home Assistant's long-term statistics** in `home-assistant-postgresql`,
  for today, days, months, seasons and costs, through a new Grafana
  PostgreSQL datasource `ha-statistics` that logs in as
  `ha_statistics_reader`, with `SELECT` on `statistics`,
  `statistics_short_term`, `statistics_meta` and `homelab.tariffs` only.

## Data path

| | Prometheus only | **Statistics in Postgres, Prometheus for now** | A second Prometheus with long retention |
| --- | --- | --- | --- |
| Correctness | counter maths on 60 s samples; days aligned to UTC, no calendar months | **Home Assistant's own hourly sums (the numbers of its Energy dashboard, meter resets handled); Zurich days, months and seasons in SQL** | as Prometheus only |
| History depth | 30 days (`retention: 30d`, the volume is full) | **since each entity's first statistic, kept forever, already backed up (Barman WAL, nightly pg_dump, restic)** | from its deploy day; the earlier grid history is lost; a new volume with no backup |
| Upkeep | none | a role, a password sealed twice, a grant Job, two network rules; SQL follows Home Assistant's statistics schema (`metadata_id`, `start_ts`, `sum`, `mean`) | a Prometheus, a volume, scrape config, network rules, a datasource |

Rejected:

- **Prometheus only**: no months or seasons; more retention for every
  series does not fit the volume.
- **A second Prometheus with long retention** (the `nas-watch` pattern):
  duplicates data Home Assistant already keeps and backs up, starts empty,
  adds a volume with no backup, and still has no calendar grouping.
- **`pg_read_all_data` for the reader**: one declarative line, but any
  Grafana user could then query the `states` table, which holds presence
  and location attributes; Grafana is public behind Keycloak. Per-table
  grants instead.
- **Home Assistant's REST or WebSocket statistics API, InfluxDB, Thanos,
  Mimir, VictoriaMetrics**: new components, or no Grafana datasource.
- **Grid recording rules in Prometheus**: not needed (the dashboard queries
  the raw `hass_*` series), and media-home keeps every grid entity out of
  recording rules.

Consequences:

- The reader's password is sealed in git, in two files with one value: the
  role's Secret in `home` and the datasource provisioning Secret in
  `monitoring`. CloudNativePG generates no password for a managed role, so
  this is the exception to "PostgreSQL passwords never exist in git";
  `docs/secrets.md` says so. Nothing in the repo copies a Secret across
  namespaces.
- The datasource is a Secret labelled `grafana_datasource: "1"` in
  `monitoring`. Grafana's datasource sidecar watches its own namespace and
  reloads it without a restart; the chart values do not change.
- Prometheus splits a series on every Home Assistant restart (labels `pod`
  and `instance` change), so every PromQL in the dashboard aggregates with
  `max by (entity)` or `max(...)`.

## The role and the Job

CloudNativePG has no field for grants, so:

- `apps/home/database.yaml`: `spec.managed.roles` gets
  `ha_statistics_reader` (login, no other attribute, a connection limit,
  `passwordSecret: ha-statistics-reader`). Roles reconcile online.
- `apps/home/statistics-reader.yaml`: a PostSync Job
  `statistics-reader-setup` (wave 5, before the smoke) logs in as the
  owner `app`, waits for the role, grants `SELECT` on the three statistics
  tables, creates `homelab.tariffs` if missing and reloads it from the
  sealed CSV in one transaction, then grants `USAGE` on `homelab` and
  `SELECT` on the table. A CSV that does not load rolls back, keeps the
  previous rows and logs a failure line, without failing the sync: a bad
  reseal must not trigger a rollback of unrelated Home Assistant changes.

## Tariffs

The grid reader's two import registers take turns on a fixed weekly
schedule: register 1 counts weekdays by day, register 2 nights and
weekends. That is the utility's double tariff, so register 1 is the normal
price and register 2 the reduced one.

- Cost is computed per register, never from the clock: the utility may
  switch to the reduced tariff during the day when local solar production
  is high, and the register shows it.
- The prices are the energy component only, as the operator gave them.
  Sealing all-in prices instead is a reseal, not a code change.
- Prices are not in git: they identify the utility, and the utility the
  region. They live in the sealed `home/energy-tariffs`
  (`tariffs.csv`, one line `valid_from,normal,reduced` per period), loaded
  into `homelab.tariffs`. A new year's prices are one line, sealable ahead
  of time; history keeps its own prices.
- No feed-in price: export is shown in kWh only.

## Panels

Variables `datasource` (Prometheus) and `statistics`
(`grafana-postgresql-datasource`); every panel uses one of them, never a
uid, never Mixed.

| Row | Source | Shows |
| --- | --- | --- |
| Now | Prometheus | solar W, grid W (+ import, − export), house W, self-consumption %, car kW, outdoor °C |
| Today | statistics, 5-minute rows | solar, house, import, export kWh; self-sufficiency %; import cost |
| Power | Prometheus, at most 30 days | solar, house, import, export, car |
| Days | statistics, 31 days | house split into self-consumed solar and import, export, car; self-consumption and self-sufficiency rates |
| Months and seasons | statistics | monthly bars over a year; a table per season and year over all history |
| Costs | statistics | cost per day and per month by register; reduced-register share; the loaded tariff periods (dates only) |
| Car | statistics, Prometheus | car kWh per day and month, car share of the house; charging power |
| Heating | Prometheus, statistics | per zone current and target temperature with outdoor; daily mean indoor and outdoor; daily house kWh against outdoor °C |

SQL pattern: per statistic, `sum - lag(sum)` over `start_ts` on the hourly
`statistics` (on `statistics_short_term` for today), buckets by Zurich day
or month, derived values floored at 0. House = import 1 + import 2 + solar
− export 1 − export 2. Cost per hour from the tariff period of that Zurich
day.

## Recording rules

The public dashboard reads three solar rules and nothing else from the
house. Today's rule moves from the inverter's own daily counter, which
cannot reset at midnight (the inverter sleeps at night and the bridge has
no clock), to a Home Assistant utility meter on
`sensor.solaire_production_totale` with a daily cycle; a second meter with
a monthly cycle feeds a new month rule. Home Assistant resets both in its
time zone, Zurich.

## Order

1. Seal the reader's password and the tariff periods.
2. Network rules.
3. The role and the Job (syncs `home`, no restart).
4. The utility meters and the indoor temperature (restarts Home Assistant).
5. The recording rules.
6. The dashboard.
7. Close this spec.
