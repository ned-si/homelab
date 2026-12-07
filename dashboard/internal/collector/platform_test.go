package collector

import (
	"context"
	"errors"
	"os"
	"regexp"
	"strings"
	"testing"
	"time"

	"github.com/google/go-cmp/cmp"
	promv1 "github.com/prometheus/client_golang/api/prometheus/v1"
	"github.com/prometheus/common/model"

	"github.com/ned-si/homelab/dashboard/internal/snapshot"
)

const sloRules = "../../../platform/kube-prometheus-stack/routes/slo.yaml"

var (
	spaces       = regexp.MustCompile(`\s+`)
	afterOpen    = regexp.MustCompile(`([({\[]) `)
	beforeClose  = regexp.MustCompile(` ([)}\]])`)
	appsMatcher  = regexp.MustCompile(`app=~"([^"]+)"`)
	exporterFile = "../../../platform/outside-probe/exporter.py"
)

// normalise collapses whitespace and drops the spaces next to brackets, so
// a multi-line rule compares with a one-line query.
func normalise(s string) string {
	s = strings.TrimSpace(spaces.ReplaceAllString(s, " "))
	return beforeClose.ReplaceAllString(afterOpen.ReplaceAllString(s, "$1"), "$1")
}

// firstExpr is the expr block of the first rule recording name in rules.
func firstExpr(t *testing.T, rules, name string) string {
	t.Helper()
	lines := strings.Split(rules, "\n")
	for i, l := range lines {
		if strings.TrimSpace(l) != "- record: "+name {
			continue
		}
		for j := i + 1; j < len(lines); j++ {
			if strings.TrimSpace(lines[j]) != "expr: |" {
				continue
			}
			indent := len(lines[j]) - len(strings.TrimLeft(lines[j], " "))
			var block []string
			for _, b := range lines[j+1:] {
				if strings.TrimSpace(b) != "" && len(b)-len(strings.TrimLeft(b, " ")) <= indent {
					break
				}
				block = append(block, b)
			}
			return strings.Join(block, "\n")
		}
	}
	t.Fatalf("no rule %s with an expr block in %s", name, sloRules)
	return ""
}

// The daily bars use the expression of the 30-day rule (design 12): its
// first slo:probe_error:ratio_rate30d is the apps rule of
// homelab.slo.sli-long.
func TestProbeRatioMatchesRule(t *testing.T) {
	b, err := os.ReadFile(sloRules)
	if err != nil {
		t.Fatal(err)
	}
	rule := firstExpr(t, string(b), "slo:probe_error:ratio_rate30d")
	m := appsMatcher.FindStringSubmatch(rule)
	if m == nil {
		t.Fatalf("no app matcher in %s", rule)
	}
	want := normalise(rule)
	got := normalise("1 - avg by (app) (" + probeRatio(`job="blackbox-public", app=~"`+m[1]+`"`, "30d") + ")")
	if got != want {
		t.Errorf("probeRatio differs from the rule:\n got %s\nwant %s", got, want)
	}
}

// The platform's queries name series the rules and the exporter define.
func TestPlatformQueriesExist(t *testing.T) {
	rules, err := os.ReadFile(sloRules)
	if err != nil {
		t.Fatal(err)
	}
	exporter, err := os.ReadFile(exporterFile)
	if err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{"slo:platform_measured_since:timestamp_seconds", "slo:platform_freshness_bound:seconds"} {
		if !strings.Contains(string(rules), "- record: "+name) {
			t.Errorf("%s records no %s", sloRules, name)
		}
	}
	if !strings.Contains(string(rules), "labels: {app: platform}") {
		t.Errorf("%s records no platform error", sloRules)
	}
	for _, name := range []string{"outside_probe_last_read_timestamp_seconds", "outside_probe_up",
		"outside_probe_last_round_timestamp_seconds", "outside_probe_outage_start_timestamp_seconds",
		"outside_probe_outage_end_timestamp_seconds"} {
		if !strings.Contains(string(exporter), `"`+name+`"`) {
			t.Errorf("%s exports no %s", exporterFile, name)
		}
	}
}

func pct(x float64) *float64 { return &x }

func TestPlatformDaily(t *testing.T) {
	at := func(y int, m time.Month, d, h int) time.Time { return zurich(y, m, d, h, 0) }
	days := func(now time.Time) []time.Time {
		out := make([]time.Time, snapshot.Days)
		for i := range out {
			out[i] = snapshot.AddDays(snapshot.Day(now), i-(snapshot.Days-1))
		}
		return out
	}
	same := func(a, b *float64) bool {
		if a == nil || b == nil {
			return a == b
		}
		return near(a, *b)
	}
	now := at(2026, 12, 20, 12)
	tests := []struct {
		name    string
		now     time.Time
		since   time.Time
		outages []outage
		// want is the value of each index; any other index is null when
		// before is set, 100 otherwise.
		want   map[int]*float64
		before int
	}{
		{
			name: "before the first round, then its day", now: now, since: at(2026, 12, 18, 6), before: 27,
		},
		{
			name: "an outage across midnight", now: now, since: at(2026, 12, 19, 6), before: 28,
			outages: []outage{{at(2026, 12, 19, 23), at(2026, 12, 20, 1)}},
			want:    map[int]*float64{28: pct(100 * (1 - 1.0/18)), 29: pct(100 * (1 - 1.0/12))},
		},
		{
			name: "a 23-hour day", now: at(2026, 3, 31, 12), since: at(2026, 1, 1, 0),
			outages: []outage{{at(2026, 3, 29, 10), at(2026, 3, 29, 11)}},
			want:    map[int]*float64{27: pct(100 * (1 - 1.0/23))},
		},
		{
			name: "a 25-hour day", now: at(2026, 10, 27, 12), since: at(2026, 1, 1, 0),
			outages: []outage{{at(2026, 10, 25, 10), at(2026, 10, 25, 11)}},
			want:    map[int]*float64{27: pct(96)},
		},
		{
			name: "an outage longer than the day", now: now, since: at(2026, 1, 1, 0),
			outages: []outage{{at(2026, 12, 18, 0).Add(-time.Hour), at(2026, 12, 19, 0).Add(time.Hour)}},
			want:    map[int]*float64{26: pct(100 * (1 - 1.0/24)), 27: pct(0), 28: pct(100 * (1 - 1.0/24))},
		},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			got := platformDaily(tc.outages, tc.since, tc.now, days(tc.now))
			for i, v := range got {
				want, ok := tc.want[i]
				if !ok {
					want = pct(100)
					if i < tc.before {
						want = nil
					}
				}
				if !same(v, want) {
					t.Errorf("day %d = %v, want %v", i, show(v), show(want))
				}
			}
		})
	}
}

func show(v *float64) any {
	if v == nil {
		return nil
	}
	return *v
}

// mapQuerier answers each query with its vector, nothing for any other.
type mapQuerier struct {
	answers map[string]model.Vector
	fail    bool
}

func (m *mapQuerier) Query(_ context.Context, query string, _ time.Time) (model.Vector, error) {
	if m.fail {
		return nil, errors.New("prometheus down")
	}
	return m.answers[query], nil
}

func (m *mapQuerier) QueryRange(context.Context, string, promv1.Range) (model.Matrix, error) {
	return nil, errors.New("no range queries")
}

func one(v float64) model.Vector {
	return model.Vector{{Metric: model.Metric{}, Value: model.SampleValue(v)}}
}

func byOutage(pairs map[string]float64) model.Vector {
	var out model.Vector
	for k, v := range pairs {
		out = append(out, &model.Sample{Metric: model.Metric{"outage": model.LabelValue(k)}, Value: model.SampleValue(v)})
	}
	return out
}

func TestPlatformBlock(t *testing.T) {
	now := zurich(2026, 12, 20, 12, 0)
	since := snapshot.AddDays(snapshot.Day(now), -1).Add(6 * time.Hour)
	start := now.Add(-2 * time.Hour)
	fresh := map[string]model.Vector{
		platformReadAge:      one(120),
		platformState:        one(1),
		platformAvailability: one(0.9993),
		platformBudget:       one(0.86),
		platformSince:        one(float64(since.Unix())),
		platformStarts: byOutage(map[string]float64{
			"1": float64(start.Unix()),
			// An end before its start, a start without an end, a start
			// older than 40 days: dropped.
			"2": float64(now.Unix()),
			"3": float64(now.Unix()),
			"4": float64(now.Add(-41 * 24 * time.Hour).Unix()),
		}),
		platformEnds: byOutage(map[string]float64{
			"1": float64(start.Add(time.Hour).Unix()),
			"2": float64(now.Add(-time.Hour).Unix()),
			"4": float64(now.Unix()),
			// An end without a start.
			"5": float64(now.Unix()),
		}),
	}
	p, dropped, err := platform(t.Context(), &mapQuerier{answers: fresh}, now)
	if err != nil {
		t.Fatal(err)
	}
	if dropped != 4 {
		t.Errorf("dropped = %d, want 4", dropped)
	}
	want := snapshot.LiveApp{ID: "platform", Name: "Platform", State: snapshot.StateUp,
		Availability30d: pct(99.93), ErrorBudgetRemaining30d: pct(86)}
	got := p
	got.AvailabilityDaily = nil
	if diff := cmp.Diff(want, got, approx); diff != "" {
		t.Errorf("platform mismatch (-want +got):\n%s", diff)
	}
	if p.AvailabilityDaily[27] != nil || !near(p.AvailabilityDaily[28], 100) ||
		!near(p.AvailabilityDaily[29], 100*(1-1.0/12)) {
		t.Errorf("daily [27..29] = %v %v %v, want null, 100, %v", show(p.AvailabilityDaily[27]),
			show(p.AvailabilityDaily[28]), show(p.AvailabilityDaily[29]), 100*(1-1.0/12))
	}

	// Stale facts: no read for an hour.
	stale := map[string]model.Vector{}
	for k, v := range fresh {
		stale[k] = v
	}
	stale[platformReadAge] = one(3600)
	p, _, err = platform(t.Context(), &mapQuerier{answers: stale}, now)
	if err != nil {
		t.Fatal(err)
	}
	if p.State != snapshot.StateNone || p.Availability30d != nil || p.ErrorBudgetRemaining30d != nil {
		t.Errorf("stale platform = %+v, want none and null", p)
	}
	for i, v := range p.AvailabilityDaily {
		if v != nil {
			t.Errorf("stale daily[%d] = %v, want null", i, *v)
		}
	}
	if len(p.AvailabilityDaily) != snapshot.Days {
		t.Errorf("%d daily values, want %d", len(p.AvailabilityDaily), snapshot.Days)
	}

	// A round older than the freshness bound, or down.
	for _, tc := range []struct {
		state model.Vector
		want  string
	}{{nil, snapshot.StateNone}, {one(0), snapshot.StateDown}} {
		answers := map[string]model.Vector{}
		for k, v := range fresh {
			answers[k] = v
		}
		answers[platformState] = tc.state
		if p, _, _ := platform(t.Context(), &mapQuerier{answers: answers}, now); p.State != tc.want {
			t.Errorf("state with %v = %s, want %s", tc.state, p.State, tc.want)
		}
	}

	if _, _, err := platform(t.Context(), &mapQuerier{fail: true}, now); err == nil {
		t.Error("platform() with Prometheus down = nil error, want one")
	}
}

func near(a *float64, b float64) bool {
	return a != nil && *a-b < 1e-9 && b-*a < 1e-9
}
