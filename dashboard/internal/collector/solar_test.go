package collector

import (
	"context"
	"errors"
	"net/http"
	"regexp"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/google/go-cmp/cmp"
	promv1 "github.com/prometheus/client_golang/api/prometheus/v1"
	"github.com/prometheus/client_golang/prometheus/testutil"
	"github.com/prometheus/common/model"

	"github.com/ned-si/homelab/dashboard/internal/snapshot"
)

// recorder is a Querier that records every query it is sent, and fails
// those that start with fail.
type recorder struct {
	Querier
	fail    string
	mu      sync.Mutex
	queries []string
}

func (r *recorder) add(query string) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.queries = append(r.queries, query)
	if r.fail != "" && strings.HasPrefix(query, r.fail) {
		return errors.New("boom")
	}
	return nil
}

func (r *recorder) Query(ctx context.Context, query string, at time.Time) (model.Vector, error) {
	if err := r.add(query); err != nil {
		return nil, err
	}
	return r.Querier.Query(ctx, query, at)
}

func (r *recorder) QueryRange(ctx context.Context, query string, rg promv1.Range) (model.Matrix, error) {
	if err := r.add(query); err != nil {
		return nil, err
	}
	return r.Querier.QueryRange(ctx, query, rg)
}

func TestSolar(t *testing.T) {
	tests := []struct {
		name    string
		missing []string
		want    snapshot.Solar
	}{
		{"by day", nil, snapshot.Solar{AsOf: "2026-11-20T13:00:00+01:00", PowerWatts: 2140.6, TodayKWh: f64(9.42), MonthKWh: f64(63.2)}},
		// The inverter sleeps: no power series.
		{"at night", []string{solarPowerQuery}, snapshot.Solar{AsOf: "2026-11-20T13:00:00+01:00", TodayKWh: f64(9.42), MonthKWh: f64(63.2)}},
		{"no energy series", []string{solarTodayQuery, solarMonthQuery}, snapshot.Solar{AsOf: "2026-11-20T13:00:00+01:00", PowerWatts: 2140.6}},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			e := newEnv(t, zurich(2026, 11, 20, 13, 0), http.StatusNoContent)
			for _, q := range tc.missing {
				delete(e.fake.solar, q)
			}
			if diff := cmp.Diff(tc.want, e.push(t).Solar, approx); diff != "" {
				t.Errorf("solar mismatch (-want +got):\n%s", diff)
			}
		})
	}
}

func TestSolarNegativeReadsZero(t *testing.T) {
	e := newEnv(t, zurich(2026, 11, 20, 13, 0), http.StatusNoContent)
	e.fake.solar[solarPowerQuery], e.fake.solar[solarTodayQuery] = -3, -0.01
	s := e.push(t).Solar
	if s.PowerWatts != 0 || s.TodayKWh == nil || *s.TodayKWh != 0 {
		t.Errorf("solar = %+v, want 0 W and 0 kWh today", s)
	}
}

// A Prometheus error on a solar query keeps the last solar block.
func TestSolarErrorKeepsLastBlock(t *testing.T) {
	e := newEnv(t, zurich(2026, 11, 20, 13, 0), http.StatusNoContent)
	first := e.push(t).Solar
	e.c.Prometheus = &recorder{Querier: e.c.Prometheus, fail: solarTodayQuery}
	e.fake.solar[solarPowerQuery] = 10
	e.now = e.now.Add(time.Minute)
	if diff := cmp.Diff(first, e.push(t).Solar); diff != "" {
		t.Errorf("solar after a failed query (-want the last block +got):\n%s", diff)
	}
	if got := testutil.ToFloat64(e.m.Runs.WithLabelValues("solar", "failure")); got != 1 {
		t.Errorf("collect_runs_total{solar,failure} = %v, want 1", got)
	}
}

// TestSolarIsTheOnlyHouseValue: of every query the collector sends, the
// only ones about the house are the three solar rules (first-party-sites
// Requirement 3.15).
func TestSolarIsTheOnlyHouseValue(t *testing.T) {
	e := newEnv(t, zurich(2026, 11, 20, 13, 0), http.StatusNoContent)
	e.withToken(t)
	r := &recorder{Querier: e.c.Prometheus}
	e.c.Prometheus = r
	if _, _, err := e.c.Collect(t.Context(), e.now); err != nil {
		t.Fatal(err)
	}
	house := regexp.MustCompile(`home:|hass_`)
	var got []string
	for _, q := range r.queries {
		if house.MatchString(q) && !slices.Contains(got, q) {
			got = append(got, q)
		}
	}
	slices.Sort(got)
	want := []string{solarTodayQuery, solarMonthQuery, solarPowerQuery}
	slices.Sort(want)
	if diff := cmp.Diff(want, got); diff != "" {
		t.Errorf("house queries mismatch (-want +got):\n%s", diff)
	}
	// The recorder saw the whole collection, range queries included.
	for _, q := range []string{"count(kube_node_info)", alertExpr} {
		if !slices.Contains(r.queries, q) {
			t.Errorf("query %q not recorded", q)
		}
	}
}
