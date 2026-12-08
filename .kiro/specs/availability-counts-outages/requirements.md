---
kind: change
status: active
created: 2026-12-07
issue: 2251
---

# Requirements: availability-counts-outages

## Introduction

On 2026-12-06 from about 21:29Z to 22:13Z the homelab could not be reached
from the internet, and Prometheus was dead from 21:28:59Z to 22:31Z. The
outage appears in no availability figure: the Grafana SLO panels, the
recording rules and the public dashboard at `homelab.nedsi.io` all show
that day at 100% for most apps.

The cause is in the measurement, not in the rules' arithmetic
([design, Root cause](design.md#root-cause)). Every figure is
`avg_over_time(probe_success[w])`: the successful samples over the samples
that exist. A window with no sample leaves the numerator and the
denominator alike, so time that nobody measured weighs nothing. The
probes, Prometheus and the rule evaluation all run inside the house, so
the outages that matter most (LAN, NAS, cluster, power) stop the
measurement instead of failing it. The same mechanism hid about 24 hours
of gaps in the last 30 days, and the only outside check, the
healthchecks.io heartbeat, feeds no figure.

This spec makes unmeasured time count, adds a figure for the platform as a
whole as seen from the internet, and shows it next to the per-app figures
in Grafana and on the public dashboard.

Operator decisions, 2026-12-07:

- The 2026-12-06 outage is not added to any report, and nothing is
  backfilled or annotated: "if it wasn't taken into account so far, that's
  it". The corrected calculation applies from the moment it is live.
- Availability is measured properly for everything, including a general
  availability figure for the platform (the homelab reachable from the
  outside), next to the per-app numbers.
- No paid service, and the homelab's cloud stays on one provider, AWS (the
  account that holds the backups). Cloudflare is DNS only. Alertmanager
  stays the only paging path.

Every technical default (how absent data counts, where the outside vantage
point runs, how the platform figure is defined and shown) is decided in the
design with its reason. No owner decision is open
([Decisions](#decisions)).

## Glossary

- **SLO app**: an app with an `slo:app:info` series in
  `platform/kube-prometheus-stack/routes/slo.yaml`; the observability
  figure (`app="observability"`) is computed the same way without a target.
- **Probe result**: one `blackbox-public` (or, for observability,
  `blackbox-internal`) scrape of one target, every 30 seconds.
- **Scrape failure**: a probe scrape that returned no result (`up` 0, no
  `probe_success`), for example a blackbox-exporter that is down or a probe
  that ran past its 15-second scrape timeout.
- **Gap**: two consecutive `blackbox-public` scrapes, of any target, more
  than 2 minutes apart: Prometheus dead, stuck or not scraping. A gap
  counts as its length less one probe interval (30 s).
- **Outside probe**: a probe round every 5 minutes against the public names,
  run by an AWS Lambda function on an EventBridge Scheduler schedule in the
  homelab's AWS account, its result kept by a healthchecks.io check outside
  the house ([design, The outside probe](design.md#3-the-outside-probe)).
- **Freshness bound**: the age after which the latest outside round is
  stale: the round period plus the measured 95th percentile of the rounds'
  lag plus the exporter's read interval plus its scrape interval; 720
  seconds unless task 3.3 measures a lag over 60 seconds
  ([design, Cadence](design.md#cadence-and-the-freshness-bound)).
- **Platform figure**: the share of time the homelab answered from the
  internet, from the outside probe (`app="platform"`).
- **Hidden apps**: the download and request tooling the dashboard never
  names (`snapshot.Hidden`: theater, wishlist, the *arr apps).

## Requirement 1: Unmeasured time counts as down

**User story:** As the operator, I want time without measurements to count
against availability, so that an outage which also takes down the
measurement is not reported as perfect.

1. WHEN two consecutive probe scrapes are more than 2 minutes apart, THE
   availability rules SHALL count the time between them less one probe
   interval as failed probes for every SLO app and for the observability
   figure, in every window (5m, 30m, 1h, 2h, 6h, 1d, 3d, 30d).
2. WHEN a probe scrape fails, THE rules SHALL count it as a failed probe,
   also in a window that holds nothing but scrape failures.
3. Two consecutive scrapes 2 minutes apart or less SHALL NOT count as a
   gap. This is a deliberate threshold: Prometheus reschedules during node
   reboots take 2 to 5 minutes here and do count.
4. Gaps and scrape failures from before the rules are live SHALL NOT count:
   deploying the rules SHALL NOT change any 30-day figure, error budget or
   past daily bar.
5. A probe target that starts later (a new app) SHALL NOT be charged for
   the time before its first result, except a gap recorded earlier in the
   window, which counts against every target.
6. THE public dashboard's daily bars SHALL use the same definition as the
   rules, for single-probe apps and for the observability figure.

## Requirement 2: The platform figure

**User story:** As the operator, I want one number that says whether the
homelab as a whole was reachable from the internet, measured from outside
the house, so that a house-wide outage is counted even when everything
inside it is dead.

1. THE outside probe SHALL run a round every 5 minutes from outside the
   house, in the existing AWS account within its free tiers, against the
   public names of the SLO apps that are not hidden apps, with the checks
   of the in-cluster `http_2xx` module (2xx, valid TLS, no redirect, 10 s).
   At least 95% of the scheduled rounds SHALL be recorded, and the 95th
   percentile of their lag SHALL be inside the freshness bound.
2. A round SHALL be down when half or more of its names fail, the
   threshold of `GatewayDown`, and up otherwise.
3. THE round results SHALL be kept outside the house, so that a round
   taken while the house, the LAN, the NAS or the cluster is down is read
   back once the cluster is up again.
4. THE platform figure SHALL be the share of time up over the rolling 30
   days, or since the first round when that is shorter, published as
   `slo:availability:ratio_rate30d{app="platform"}` and
   `slo:error_budget_remaining:ratio_rate30d{app="platform"}` against
   99.5%.
5. WHILE the outside probe is silent, THE platform figure SHALL hold the
   state of the last round. IF for an hour the latest round is older than
   the freshness bound (72 minutes of silence with the 720-second bound),
   or no round was ever recorded, or the results cannot be read, THEN THE
   system SHALL raise the review alert `OutsideProbeBlind`.
6. THE platform figure SHALL NOT be computed from facts older than one
   hour: without a successful read of the outside results in the last hour,
   the platform series are absent.
7. Alertmanager SHALL stay the only paging path: the healthchecks.io check
   of the outside probe notifies nobody, and no new alert pages.

## Requirement 3: Dashboards

**User story:** As the operator and as a reader of the public dashboard, I
want the platform figure next to the per-app figures.

1. THE Grafana Homelab / Overview dashboard SHALL show, in its Service
   levels row, the platform's 30-day availability, its error budget left
   and the age of the last outside round; the existing per-app panels SHALL
   list `platform` with the apps.
2. THE public dashboard SHALL show a Platform card first in the
   Availability section, with its state, its 30-day figure, its budget and
   30 daily bars, under the same status and "since" rules as the app cards.
3. THE availability intro of the public dashboard SHALL say how apps and
   the platform are measured and that time without a measurement counts as
   down.

## Requirement 4: Privacy, secrets and least privilege

1. THE outside probe SHALL NOT probe a hidden app, and its logs SHALL hold
   no URL of a hidden app and no secret.
2. THE ping URL and the read-only API key SHALL live only in a GitHub
   Actions secret, the encrypted OpenTofu state, the Lambda function's
   encrypted configuration and a SOPS file, and SHALL appear in no log,
   metric, plan output or committed file.
3. THE outside probe's AWS resources SHALL have no access to the backup
   bucket or any other resource of the account, and the role that deploys
   them SHALL NOT be able to create a role with more than the probe needs.
4. THE snapshot SHALL gain numbers, the `state` field and the fixed id and
   name of the Platform card only.

## Requirement 5: French

1. EVERY new or changed string of the dashboard SHALL be in the English and
   the French catalogue.
2. THE French SHALL be written by the coder in the operator's French
   style and merged with the change; the operator reviews it live
   afterwards (operator, 2026-12-07).

## Requirement 6: Documentation

1. `docs/sre.md`, `docs/observability.md`, `docs/homelab-dashboard.md`,
   `docs/secrets.md`, `docs/bootstrap.md`, `docs/decisions.md`, the
   runbook of `OutsideProbeBlind` and the
   [observability-alerting](../observability-alerting/) living spec SHALL
   describe the new definitions as the current state, in the pull request
   that makes each change.

## Non-functional requirements

- Cost: nothing. The outside probe stays inside AWS's always-free tiers
  (Lambda, EventBridge Scheduler, CloudWatch Logs) and uses at most 5% of
  any of them; the aws-cost-exporter's figures show it. healthchecks.io's free plan
  has room for a second check. If any of it would cost money, it is an
  owner decision, not a default.
- Prometheus: the 30-day rule groups `homelab.slo.sli-long` and
  `homelab.slo.observability-long` may at most double their
  `prometheus_rule_group_last_duration_seconds` (0.29 s for
  `homelab.slo.sli-long` on 2026-12-07). The new 30-second rules read one
  series over 31 days and the probe targets' latest samples.
- One replica, arm64, images by digest, the hardening of the existing
  exporters.
- Deterministic: every figure is a recording rule or a pure function with a
  test; no AI anywhere in the measurement.

## Acceptance criteria

1. `tests/prometheus/slo_test.yaml` passes in the `promtool` job and holds
   the regression case of the 2026-12-06 mechanism: a public target with
   probe results, then 120 minutes with none, then results again. At the
   end its `slo:availability:ratio_rate30d` is 0.5 and its
   `slo:error_budget_remaining:ratio_rate30d` is -99, where the rules of
   `749fbd3a` give 1 and 1. [1.1]
2. The same file covers: two apps with the same gap both at 0.5; 120
   seconds between scrapes not counted (availability 1) and 150 seconds
   counting 120 seconds; 60 minutes of scrape failures after 60 minutes of
   results counted as failures (availability about 0.5); a target with
   only scrape failures in the window (`up` `0x20`, no `probe_success`)
   with `slo:probe_error:ratio_rate5m` 1 at 10 minutes; a target whose
   first result comes after 60 minutes, without a gap, at 1; a target that
   starts after a recorded gap at 0.96; the observability figure with a
   gap; `SLOErrorBudgetBurnFast` firing in the minutes after a gap longer
   than 5 minutes and `SLOErrorBudgetBurnFastPersistent` staying quiet;
   a 3-minute gap every 4 minutes for 40 minutes, with the result the
   design documents. [1.1-1.5]
3. The same file covers the platform rules: a 10-minute outage in 40
   minutes measured gives availability 0.75 and budget -49; an ongoing
   outage counts up to now; an outage outside the 30-day window counts only
   its part inside; without a read in the last hour the platform series are
   absent; the measured-since rule keeps the first round after the round
   series moves on; `OutsideProbeBlind` fires after an hour without the
   exporter, with failed reads, with rounds older than the freshness bound,
   or with reads succeeding but no round ever recorded, and stays silent
   with rounds younger than the bound. [2.4-2.6]
4. `tests/test_outside_probe_exporter.py` turns recorded flips into the
   expected outages (an ongoing one ends at the read time, a leading up
   flip opens nothing, no start before `now - WINDOW_DAYS`), refuses each
   invalid input of
   [design, Validation](design.md#validation-of-external-input) while
   keeping the last good read, and leaves the source out under the
   `PENDING` sentinel. [2.3, 2.5]
5. `tests/test_outside_probe_lambda.py` covers the round: down at half or
   more failed names, up below; a redirect, a non-2xx code, a TLS error and
   a timeout each count as a failed name; the up and `/fail` pings; an
   empty ping URL records nothing and logs a warning; no log line holds the
   ping URL. [2.1, 2.2, 4.1]
6. repo-policy fails when the outside probe's target list names a URL that
   is not a public Probe target, or a hidden app, or when a
   `blackbox-public` Probe interval is not 30s; `tests/test_repo_policy.py`
   covers each case. [2.1, 4.1]
7. Before the rules change: over 24 hours the check records at least 274
   of 288 rounds, and a 2-hour sample of its `last_ping` gives the
   95th-percentile lag the freshness bound uses. [2.1]
8. Collector tests pin the new daily-bar expression against the text of the
   rule in `slo.yaml` and the platform queries; a table test of the
   platform's daily values covers a day before the first round (null), the
   day of the first round, an outage across midnight split between the two
   days, a 23-hour and a 25-hour day, and stale facts (all null).
   `Validate` refuses a snapshot without `availability.platform` or with
   another id or name. [1.6, 2.4, 3.2, 4.4]
9. The golden pages (English, French, empty) show the Platform card first,
   the new intro, and "No data" for the platform without facts;
   `TestCatalogue` passes and the French follows the operator's
   style. [3.2, 3.3, 5.1, 5.2]
10. Live after the rules change: Grafana's Prometheus returns
    `slo:availability:ratio_rate30d{app="platform"}`; the overview shows the
    three platform panels and `platform` in panels 12 and 13; the exporter
    reports `outside_probe_source_up 1`; every per-app 30-day figure equals
    its value before the merge within 0.0001; the two 30-day rule groups
    at most doubled their duration. [1.4, 2.4, 3.1]
11. Live after the dashboard deploy: `https://homelab.nedsi.io/` and `/fr/`
    show the Platform card first, with the 30-day figure Grafana gives at
    the same minute; `snapshot.json` has schema version 14 and an
    `availability.platform` block with no name but "Platform"; the PostSync
    smoke passes. [3.2, 4.4]
12. The healthchecks.io check of the outside probe has no integration
    (operator, task 1), and `docs/decisions.md` says so next to the
    heartbeat exception. The `tofu` plan of `bootstrap/github-oidc` shows
    the apply role's IAM rights bound by the permissions boundary of
    [design, 6](design.md#6-aws-permissions). [2.7, 4.3]

## Out of scope

- Backfilling, recomputing or annotating the 2026-12-06 outage or any
  earlier gap (operator, 2026-12-07). It leaves the 30-day window on
  2027-01-05.
- Per-app figures from outside: the outside probe gives one platform bit.
  A per-app outside figure would need one healthchecks.io check per app.
- Merging the outside results into the per-app figures (a WAN-only outage
  stays in the platform figure only; [design, Decisions](design.md#decisions)).
- A new page or a change to `GatewayDown`, the heartbeat or the burn alerts.
- The latency SLO (`slo:probe_fast`) and the backup-freshness SLO, which
  also drop unmeasured time: they are not availability figures; #2260.
- The incident itself (qBittorrent load, cp-2's NIC, Ethernet flow
  control): the incident's own follow-ups.
- `docs/sre.md`'s paragraph saying GitHub Actions post to ntfy, which
  contradicts `docs/decisions.md` since 2026-12-03: #2259.

## Decisions

No owner decision is open. The operator's decisions of 2026-12-07 are
above. The technical defaults are decided in the design, each with its
reason: absent in-cluster data counts as down from the moment the rules
are live; the outside vantage point is an AWS Lambda function on an
EventBridge Scheduler schedule in the existing account, deployed by
OpenTofu, whose results a second healthchecks.io check keeps; silence of
the outside probe holds the last state; the platform is down when half or
more of the public names fail from outside; it carries the same 99.5%
target; Grafana and the public dashboard show it first in their
availability sections. The operator can overrule any of them in the spec
review.
