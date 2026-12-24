# NASPoolForecast85
`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/nas-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/nas-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).
## What it means
At the growth of the last 30 days (linear fit of the pool's used bytes),
pool `pool` reaches 85% used within 90 days (recording rule
`nas:pool_days_until_85pct:30d`), for 6 hours running. Nothing is urgent:
it is the lead time for a storage decision. `NASPoolNearlyFull` warns at
80% used, `NASPoolCriticallyFull` pages at 90%.
## Confirm
```sh
q 'nas:pool_days_until_85pct:30d'
q 'nas:pool_days_until_85pct:90d'
q 'nas:pool_growth_bytes_per_day:30d / 1e9'
q 'topk(5, deriv(truenas_dataset_used_bytes{dataset=~"homelab/.+"}[30d]) * 86400 / 1e9)'
```
Expected while it fires: under 90 days at the 30-day trend, the growth in
GB a day, and the datasets growing fastest. The 90-day figure exists once
Prometheus holds 89 days of the pool (retention is 30 days today, so it is
empty); when it exists and is much longer, the last month grew faster than
usual.
## Fix
Decide, do not delete on the spot. The options, to weigh with the growth
above:
1. A dataset that should not grow (a backup repository whose prune
   stopped, a log volume): fix its cause, as in
   [NASPoolFillingUp](NASPoolFillingUp.md#fix).
2. Clean up media nobody watches, by a rule on play history, through the
   media apps (never by hand on the NAS).
3. Add one disk to the RAIDZ1 vdev (RAIDZ expansion in TrueNAS SCALE): a
   one-way change, with a fresh backup and in the day.
4. A separate HDD pool for bulk media, so the iSCSI volumes keep their
   pool.
Not options: re-encoding to x265/HEVC (TV and phone compatibility) and
cloud storage for media (cost, egress, latency).
## Resolved when
`nas:pool_days_until_85pct:30d` is above 90 or absent (usage flat or
shrinking); the alert clears.
## Links
- [NASPoolFillingUp](NASPoolFillingUp.md), [NASPoolNearlyFull](NASPoolNearlyFull.md)
- Storage dashboard: `/d/homelab-storage`
