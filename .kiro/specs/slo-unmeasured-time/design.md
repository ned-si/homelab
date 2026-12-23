# Design: slo-unmeasured-time

## Overview

Two rule changes, one per objective, both on #2251's gap
(`slo:sli_gap_seconds`) and scrape-failure (`slo:probe_scrape_failed`)
series.

- Latency: the slow ratios read `slo:probe_fast` and a copy of the
  scrape failures with one selector, as the availability ratios read
  `probe_success`, and add the gap's probe intervals to the denominator.
  Unmeasured time is slow.
- Freshness: at the first evaluation after a gap, each backup target gets
  the part of the gap it was fresh, from its age at that moment. The gap
  enters the denominator once; the fresh part enters the numerator.
  Unmeasured time is stale only past 26 hours.

Both use recorded series that start empty when they are deployed, so no
figure moves on deploy (#2251's "from now on, without a cutoff").

## Root cause

Read on 2026-12-23 against the live Prometheus (read-only, through the
API server's service proxy), rules at `origin/main` `071a7c7a`.

1. **Latency.** `slo:probe_fast` is
   `probe_success * (probe_duration_seconds <= bool threshold)`, so it
   has a sample only where `probe_success` has one, and
   `avg_over_time(slo:probe_fast[w])` divides by those. Since #2251
   deployed (2026-12-08) Prometheus recorded three gaps: 1,890 s on
   2026-12-10, 180 s on 2026-12-11 and 5,880 s on 2026-12-13, 265 probe
   intervals in all, 0.31% of a 30-day window and so about a third of
   each app's 1% latency budget. Each public target also had 6 to 9
   scrape failures in 30 days. Availability counts all of them; latency
   counts none. On 2026-12-23 the 30-day latency figure read above
   availability for two apps: theater 0.9969 against 0.9683, wishlist
   0.9900 against 0.6760. Most of that difference is the weighting of a
   probe target replaced inside the window (seen on the way); the rest is
   the unmeasured time.
2. **Freshness.** `slo:backup_fresh` is evaluated every 2 minutes from
   `kube_cronjob_status_last_successful_time` and the Barman Cloud
   plugin's `last_available_backup_timestamp`.
   `avg_over_time(slo:backup_fresh[30d])` divides by the evaluations that
   happened. While Prometheus is dead nothing is evaluated: a backup that
   went stale during the outage weighs nothing, and one that stayed fresh
   weighs nothing either. On 2026-12-23 every restic target read 0.99972
   and one CNPG cluster 0.99994; the three gaps above weighed nothing.

## Decisions

### Latency: unmeasured time is slow

`docs/sre.md` already counts a failed probe as slow, and #2251 made
unmeasured time a failed probe. Counting it as slow keeps fast a subset
of up: the latency figure can never read above availability for the same
inputs (Requirement 1.5), which a dashboard row showing both relies on.
The cost is small next to the 1% budget: a 2- to 5-minute Prometheus
reschedule costs 0.3% to 1% of an app's monthly latency budget, and an
outage long enough to matter fires an availability burn, which already
keeps the latency alerts quiet for a day.

Rejected:

- Excluding unmeasured time (today's behaviour): latency reads above
  availability whenever Prometheus was down, and the two objectives
  disagree on what a missing probe means.
- Counting scrape failures and not gaps: the long gaps are the outages
  that took the apps down (#2251, Root cause); half the fix.
- A separate "latency coverage" figure: one more number to explain,
  where the availability rules already settled the question.

### Latency: from deploy, through copies

`slo:sli_gap_seconds` and `slo:probe_scrape_failed` have recorded since
2026-12-08. Reading them directly would charge every app the 265
intervals of 2026-12-10 to 2026-12-13 on the day of the deploy, about a
third of every latency budget at once, against the operator's decision
of 2026-12-07 that a corrected calculation applies from the moment it is
live. Two copies in `homelab.slo.sli`, right after their sources, start
empty instead:

```yaml
- record: slo:latency_gap_seconds
  expr: slo:sli_gap_seconds
- record: slo:latency_scrape_failed
  expr: slo:probe_scrape_failed{job="blackbox-public"}
```

Rules of a group run in order, so each copy reads the sample its source
wrote in the same evaluation; the source writes a stale marker at the
next one, so a gap is copied once. The copies stay after the 30 days:
two series at a few samples a month, where a cleanup PR would gain
nothing measurable.

Rejected: reading the sources (moves every latency figure on deploy); a
cutoff timestamp in the rules (#2251 rejected it: a constant to maintain
and later remove).

### Latency: the ratio

Each `slo:probe_slow:ratio_rate<w>` takes the availability form with
`slo:probe_fast` in place of `probe_success`:

```promql
1 - avg by (app) (
  sum by (job, instance, app) (
    sum_over_time({__name__=~"slo:probe_fast|slo:latency_scrape_failed",
                   job="blackbox-public", app=~"<latency apps>"}[w])
  )
  / (
    sum by (job, instance, app) (
      count_over_time({__name__=~"slo:probe_fast|slo:latency_scrape_failed",
                       job="blackbox-public", app=~"<latency apps>"}[w])
    )
    + scalar(sum_over_time(slo:latency_gap_seconds[w]) or vector(0)) / 30
  )
)
```

`<latency apps>` is the app list of `homelab.slo.latency-thresholds`.
`slo:latency_scrape_failed` keeps the `scrape: failed` label of its
source, so the selector never sees two series with one label set.
`slo:probe_fast` is unchanged. The 2h and 6h windows stay in the 30-second
group, the 1d, 3d and 30d windows in the 2-minute group, as today.

### Freshness: stale only past 26 hours

A gap in the measurement is not a gap in the facts: the last-success
timestamps are kept by Kubernetes and the Barman Cloud plugin, and the
first evaluation after the gap reads them. With the gap ending at `b`,
its length `g` and the target's age `a` at `b`:

- No success inside the gap: the age at a time `t` of the gap was
  `a - (b - t)`, so the target was fresh until `b - a + 26 h` and stale
  after: stale seconds `clamp(a - 26 h, 0, g)`.
- A success inside the gap (`a < g`): fresh from it to `b`; before it the
  age is unknown and counts as fresh. The same formula gives 0 stale.
- No age (a restic CronJob without a successful run, no series): the
  whole gap is stale, as the rule already treats such a target.

So per target the fresh seconds of a gap are `clamp(g + 26 h - a, 0, g)`.
The one optimistic case is a target already stale before the gap whose
backup succeeded during it: the stretch from the gap's start to that
success counts as fresh. It needs a broken backup that heals during a
Prometheus outage, and it is bounded by the gap.

Rejected:

- Counting the whole gap as not fresh, as availability does: the backups
  run on their own schedule whether Prometheus is up or not. The NAS
  migration gap of 2026-11-17 (12 h 32 min) would have spent 174% of
  every target's 7.2-hour monthly budget for backups that were fresh.
- Excluding gaps (today's behaviour): a Prometheus outage of three days
  in which the backups also stopped would weigh nothing.
- Reconstructing the age before the gap per target: a 31-day lookback
  per target every 2 minutes (28 targets, about 600,000 samples an
  evaluation) to correct only the optimistic case above.
- A gap of the freshness inputs themselves (kube-state-metrics or the
  CNPG pods not scraped): a second gap definition, and the restic
  fallback already counts a missing kube-state-metrics as stale.

### Freshness: the rules

In `homelab.backup-slo` (2-minute interval), in this order:

1. `slo:backup_age_seconds{kind, namespace, target}`: `time()` less the
   last success, per target (restic per CronJob of
   `slo:backup_target:info`, CNPG the minimum over the cluster's pods).
2. `slo:backup_fresh` reads it (`< bool 93600`), with the restic fallback
   `or slo:backup_target:info{kind="restic"} * 0` as today: one
   definition of the 26 hours.
3. `slo:backup_gap_seconds`: `sum_over_time(slo:sli_gap_seconds[2m]) > 0`,
   the gaps recorded since the previous evaluation. New, so it starts
   empty at deploy.
4. `slo:backup_gap_fresh_seconds{kind, namespace, target}`:
   `clamp(g + 93600 - slo:backup_age_seconds, 0, g)` with
   `g = scalar(slo:backup_gap_seconds)`, `and on () slo:backup_gap_seconds`
   so it exists only at a gap.
5. The ratio:

```promql
(
  sum_over_time(slo:backup_fresh[30d])
  + (sum_over_time(slo:backup_gap_fresh_seconds[30d]) / 120
     or sum_over_time(slo:backup_fresh[30d]) * 0)
)
/ (
  count_over_time(slo:backup_fresh[30d])
  + scalar(sum_over_time(slo:backup_gap_seconds[30d]) or vector(0)) / 120
)
```

The `or ... * 0` keeps a target that had no gap in the window. Without a
gap the ratio is today's average (Requirement 2.5).

`slo:sli_gap_seconds` is the gap less one 30-second interval, read here
in 2-minute evaluations: a gap of `G` seconds misses about `G / 120`
evaluations and counts `(G - 30) / 120`, within one evaluation. Each gap
sample falls in exactly one `[2m]` window of consecutive evaluations.

## Edge cases

- Prometheus alive while `blackbox-public` is not scraped (its Probes
  gone): the freshness group keeps evaluating and the gap is added when
  scrapes resume, so that stretch counts twice. A fresh target's ratio
  does not move; a stale one's counts its staleness twice. The latency
  rules can count up to 5 minutes twice in the same case, as
  `slo:probe_fast` keeps reading the last `probe_success` within the
  lookback. Both bounded, both in the conservative direction.
- A target first seen after a gap: charged the gap in its denominator
  while the gap is in the window, as availability does
  ([sre.md](../../../docs/sre.md#service-level)).
- A restart loop of Prometheus: latency follows availability, whose fast
  burn silences the latency alerts for a day; freshness counts nothing
  stale while ages stay under 26 hours.
- A missed 2-minute evaluation that drops a gap sample: the gap then
  weighs nothing for freshness, today's behaviour, counted in
  `prometheus_rule_group_iterations_missed_total`.

## Testing

promtool cases, with input series of `probe_success`,
`probe_duration_seconds`, `up` and `slo:sli_gap_seconds` or the
freshness inputs:

Latency (`tests/prometheus/slo_test.yaml`):

1. A 10-minute gap: `slo:probe_slow:ratio_rate2h` rises by the gap's
   probe intervals over the window's, for every latency app.
2. Two scrapes 120 s apart: no gap, ratio unchanged; 150 s: 120 s counted.
3. A window of scrape failures only: `slo:probe_slow:ratio_rate2h` is 1.
4. Fast probes, a gap and failed scrapes on the same inputs:
   `slo:latency:ratio_rate30d <= slo:availability:ratio_rate30d`.
5. A gap that fires `SLOErrorBudgetBurnFast`: `SLOLatencyBudgetBurnSlow`
   stays quiet (unchanged behaviour).

Freshness (`tests/prometheus/backup_slo_test.yaml`):

1. No gap: the ratio equals `avg_over_time(slo:backup_fresh[30d])`.
2. A 12-hour gap, the target 20 hours old after it: the whole gap fresh.
3. The same gap, the target 30 hours old after it: 4 hours stale, 8
   fresh.
4. A success inside the gap: the whole gap fresh.
5. A restic target with no last success: the whole gap stale.
6. Two targets, one gap: each gets its own fresh part, the denominator
   the same gap.

## Rollout and rollback

Each task is one PR, merged in the day; nothing pages on deploy, as the
new series start empty. Checks after the sync: the groups `health: ok`,
the 30-day figures unchanged (acceptance 2), the group durations under
1 s. Rollback: revert the PR; the copies and the new series stop, and
the figures go back to dividing by the samples that exist.

## Seen on the way

A probe target whose URL changed inside the window keeps two `instance`
series for 30 days. `avg by (app)` weighs both the same, and the global
gap counts in full against the short one, so wishlist's 30-day
availability read 0.6760 on 2026-12-23 while both of its targets' raw
success rates were above 0.993. Its own issue: it is about availability,
and task 1 copies whatever form the availability ratio has then.
