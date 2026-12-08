package collector

import (
	"context"
	"time"

	"github.com/prometheus/common/model"

	"github.com/ned-si/homelab/dashboard/internal/snapshot"
)

// The platform's queries (spec availability-counts-outages, design 12): the
// outside probe's facts, read through outside-probe-exporter.
const (
	platformAvailability = `slo:availability:ratio_rate30d{app="platform"}`
	platformBudget       = `slo:error_budget_remaining:ratio_rate30d{app="platform"}`
	platformSince        = `slo:platform_measured_since:timestamp_seconds`
	platformReadAge      = `time() - max(outside_probe_last_read_timestamp_seconds)`
	platformState        = `max(outside_probe_up) and on () (time() - max(outside_probe_last_round_timestamp_seconds)` +
		` < on () slo:platform_freshness_bound:seconds)`
	platformStarts = `min by (outage) (outside_probe_outage_start_timestamp_seconds)`
	platformEnds   = `max by (outage) (outside_probe_outage_end_timestamp_seconds)`
)

const (
	// maxReadAge is the age of the last read of the outside probe after
	// which no platform figure is shown, as the recording rule does.
	maxReadAge = time.Hour
	// The bounds of an outage's start and end around now; the exporter
	// clamps starts to 32 days.
	outageLookback = 40 * 24 * time.Hour
	outageAhead    = 10 * time.Minute
)

// outage is one span of time the outside probe saw the platform down.
type outage struct {
	start, end time.Time
}

// platform reads the platform's entry of the availability block at now and
// the number of outage series dropped as invalid. Without a read of the
// outside probe in the last hour every figure is null and the state none.
func platform(ctx context.Context, q Querier, now time.Time) (snapshot.LiveApp, int, error) {
	p := snapshot.LiveApp{ID: snapshot.PlatformID, Name: snapshot.PlatformName, State: snapshot.StateNone,
		AvailabilityDaily: make([]*float64, snapshot.Days)}
	age, err := optional(ctx, q, "platform_read_age", platformReadAge, now)
	if err != nil || age == nil || *age >= maxReadAge.Seconds() {
		return p, 0, err
	}
	if p.State, err = platformUp(ctx, q, now); err != nil {
		return p, 0, err
	}
	avail, err := optional(ctx, q, "platform_availability_30d", platformAvailability, now)
	if err != nil {
		return p, 0, err
	}
	if avail != nil {
		x := snapshot.ToPercent(*avail)
		p.Availability30d = &x
	}
	budget, err := optional(ctx, q, "platform_error_budget_remaining_30d", platformBudget, now)
	if err != nil {
		return p, 0, err
	}
	if budget != nil {
		x := snapshot.BudgetPercent(*budget)
		p.ErrorBudgetRemaining30d = &x
	}
	since, err := optional(ctx, q, "platform_measured_since", platformSince, now)
	if err != nil || since == nil {
		return p, 0, err
	}
	outages, dropped, err := platformOutages(ctx, q, now)
	if err != nil {
		return p, dropped, err
	}
	today := snapshot.Day(now)
	days := make([]time.Time, snapshot.Days)
	for i := range days {
		days[i] = snapshot.AddDays(today, i-(snapshot.Days-1))
	}
	p.AvailabilityDaily = platformDaily(outages, time.Unix(int64(*since), 0), now, days)
	return p, dropped, nil
}

// platformUp is up while the last round, younger than the freshness bound,
// was up; none without a fresh round.
func platformUp(ctx context.Context, q Querier, now time.Time) (string, error) {
	up, err := optional(ctx, q, "platform_state", platformState, now)
	switch {
	case err != nil || up == nil:
		return snapshot.StateNone, err
	case *up >= 1:
		return snapshot.StateUp, nil
	default:
		return snapshot.StateDown, nil
	}
}

// platformOutages joins the outage series by their outage label and drops
// a pair with a missing half, an end before its start, or a time outside
// [now - 40 days, now + 10 minutes].
func platformOutages(ctx context.Context, q Querier, now time.Time) ([]outage, int, error) {
	starts, err := query(ctx, q, "platform_outage_starts", platformStarts, now)
	if err != nil {
		return nil, 0, err
	}
	ends, err := query(ctx, q, "platform_outage_ends", platformEnds, now)
	if err != nil {
		return nil, 0, err
	}
	endOf := byLabel(ends, "outage")
	lo, hi := now.Add(-outageLookback), now.Add(outageAhead)
	in := func(t time.Time) bool { return !t.Before(lo) && !t.After(hi) }
	var out []outage
	dropped := 0
	seen := map[string]bool{}
	for _, s := range starts {
		key := string(s.Metric[model.LabelName("outage")])
		seen[key] = true
		e, ok := endOf[key]
		start, end := time.Unix(int64(s.Value), 0), time.Unix(int64(e), 0)
		if !ok || end.Before(start) || !in(start) || !in(end) {
			dropped++
			continue
		}
		out = append(out, outage{start: start, end: end})
	}
	for key := range endOf {
		if !seen[key] {
			dropped++
		}
	}
	return out, dropped, nil
}

// platformDaily is the platform's availability per Zurich day in percent:
// for the day [d0, d1), d1 the next midnight or now for today, null when
// d1 is not after since, else 1 less the outages' share of [max(d0, since), d1).
func platformDaily(outages []outage, since, now time.Time, days []time.Time) []*float64 {
	out := make([]*float64, len(days))
	for i, d0 := range days {
		d1 := snapshot.AddDays(d0, 1)
		if i == len(days)-1 || d1.After(now) {
			d1 = now
		}
		if !d1.After(since) {
			continue
		}
		lo := d0
		if since.After(lo) {
			lo = since
		}
		if !d1.After(lo) {
			continue
		}
		var down time.Duration
		for _, o := range outages {
			a, b := o.start, o.end
			if a.Before(lo) {
				a = lo
			}
			if b.After(d1) {
				b = d1
			}
			if b.After(a) {
				down += b.Sub(a)
			}
		}
		x := snapshot.ToPercent(min(1, max(0, 1-down.Seconds()/d1.Sub(lo).Seconds())))
		out[i] = &x
	}
	return out
}
