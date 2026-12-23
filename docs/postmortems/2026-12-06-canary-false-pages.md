# 2026-12-06: False canary pages after the Prometheus gap

## Summary

`CanaryTokenTouched` paged four times at 22:32Z for mealie, paperless,
immich-server and plex. No process read a decoy: the four Tetragon counters
held the value 2 from the 2026-12-04 drill before and after a 56-minute
Prometheus data gap, and the recording rule counted them as new series when
the gap ended. No app was affected.

| | |
| --- | --- |
| Start / end | `2026-12-06 22:32Z` / `22:37Z` |
| Detected by | `CanaryTokenTouched` (`drill="false"`, page) |
| Apps affected | none |
| Budget spent | none |
| Data lost | none |
| Trigger | none of the [sre.md triggers](../sre.md#postmortems); every non-drill `CanaryTokenTouched` gets a postmortem (#2938) |

## Impact

The operator got an urgent page, outside any drill, on the evening of a LAN
outage, with no record of its cause until 2026-12-23. No decoy needs to be
rotated and no containment was needed.

## Timeline

| UTC | Event |
| --- | --- |
| 2026-12-04 08:54 | the canary drill reads the planted token in nine pods; each `homelab-canary-files` series is at 2 |
| 2026-12-06 21:33 | last Prometheus sample before the gap: its iSCSI volume fails in the LAN outage |
| 22:20 | Tetragon on cp-2 restarts after the node's power cycle; its five plant series are gone |
| 22:28 | the recovery work deletes `prometheus-0` |
| 22:29 | the new Prometheus process starts; samples return from 22:32Z (w-1) and 22:33Z (cp-1) |
| 22:32 | `CanaryTokenTouched` fires for mealie, paperless, immich-server and plex (`/usr/bin/cat`) |
| 22:37 | all four resolve by themselves once the 5-minute offset has data |
| 2026-12-23 | investigation: the counters did not move, the page was the rule |

## Cause

Confirmed (Prometheus queries through Grafana):

- `tetragon_policy_events_total{policy="homelab-canary-files"}` for the four
  paged series is 2 from 2026-12-04 08:54Z to 2026-12-08. A read on
  2026-12-06 would have raised it.
- `process_start_time_seconds{job="tetragon"}` for cp-1 and w-1 is unchanged
  from 2026-12-04 08:49Z, so the counters never reset.
- Prometheus has no samples for any target, `up` included, from 21:33Z to
  22:29Z.
- The recording rule `tetragon:policy_events:increase5m`
  ([`tetragon-alerts.yaml`](../../platform/kube-prometheus-stack/routes/tetragon-alerts.yaml))
  counts a new series with
  `tetragon_policy_events_total unless tetragon_policy_events_total offset 5m`,
  because `increase()` needs two samples. `CanaryTokenTouched` reads that
  record with no `for:`.
- The `node` labels are those of the 12-04 reads: at 22:34Z mealie ran on
  cp-3 and paperless and plex on cp-2, not where the alerts placed them.
- The recovery work ran `kubectl exec` only on named data paths. The token
  path appears in it only as `get pod -o jsonpath` output of `volumeMounts`,
  an API read.

Inferred, and fits the timings: on the first evaluations after the gap,
nothing existed 5 minutes earlier, so every surviving counter looked new.
The cp-2 plants did not page because their series ended with the Tetragon
restart. Every `Runtime*` alert reads the same record and would have paged
the same way for a surviving series not covered by an allowlist.

Not visible: the Tetragon events themselves. Tetragon's export keeps hours
and SigNoz 15 days, so the 12-06 events were gone by the time of the
investigation. The counters were enough.

## What went well

- The counters and the process start times answered the question on their
  own, two weeks later.
- The page resolved by itself after 5 minutes, and the investigation needed
  no exec into a pod and no touch of a decoy.

## What went badly

- Nobody recorded the page that night, so its cause stayed unknown for 17
  days and the canary looked noisy.
- No promtool test fed a series that disappears and returns with the same
  value.

## Where we got lucky

- cp-2's Tetragon restarted during the outage, so five more plants did not
  page.

## Action items

| Action | Type | Status |
| --- | --- | --- |
| The new-series branch ignores a series back after a scrape gap with its old value from the same Tetragon process; promtool cases for the gap, a higher value, a restart and a new series | prevent | #2954 |
| [CanaryTokenTouched](../runbooks/alerts/CanaryTokenTouched.md) Confirm: check that the counter rose and that `node` matches where the pod runs | detect | open |
| A postmortem for every non-drill `CanaryTokenTouched` and `Runtime*` page | detect | open, #2938 |
