package web

import (
	"testing"

	"github.com/google/go-cmp/cmp"

	"github.com/ned-si/homelab/dashboard/internal/snapshot"
)

// The solar tiles are neutral: W below 1000, kW with one decimal from it,
// kWh with one decimal, "No data" without a series.
func TestSolarTiles(t *testing.T) {
	today := 9.44
	tests := []struct {
		name string
		l    *locale
		s    snapshot.Solar
		want []tile
	}{
		{"by day", english, snapshot.Solar{PowerWatts: 2140.6, TodayKWh: &today}, []tile{
			{Label: "Now", Value: []part{{"2.1", "kW"}}},
			{Label: "Today", Value: []part{{"9.4", "kWh"}}},
			{Label: "This month", Status: statusNone, Word: "No data"},
		}},
		{"under 1000 W", english, snapshot.Solar{PowerWatts: 999.4}, []tile{
			{Label: "Now", Value: []part{{"999", "W"}}},
			{Label: "Today", Status: statusNone, Word: "No data"},
			{Label: "This month", Status: statusNone, Word: "No data"},
		}},
		{"rounds up to 1000 W", english, snapshot.Solar{PowerWatts: 999.6, TodayKWh: &today, MonthKWh: &today}, []tile{
			{Label: "Now", Value: []part{{"1.0", "kW"}}},
			{Label: "Today", Value: []part{{"9.4", "kWh"}}},
			{Label: "This month", Value: []part{{"9.4", "kWh"}}},
		}},
		{"at night", english, snapshot.Solar{}, []tile{
			{Label: "Now", Value: []part{{"0", "W"}}},
			{Label: "Today", Status: statusNone, Word: "No data"},
			{Label: "This month", Status: statusNone, Word: "No data"},
		}},
		{"in French", french, snapshot.Solar{PowerWatts: 2140.6, TodayKWh: &today, MonthKWh: &today}, []tile{
			{Label: "Maintenant", Value: []part{{"2,1", "\u202fkW"}}},
			{Label: "Aujourd’hui", Value: []part{{"9,4", "\u202fkWh"}}},
			{Label: "Ce mois-ci", Value: []part{{"9,4", "\u202fkWh"}}},
		}},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			if diff := cmp.Diff(tc.want, solarTiles(tc.l, tc.s)); diff != "" {
				t.Errorf("solar tiles mismatch (-want +got):\n%s", diff)
			}
		})
	}
}
