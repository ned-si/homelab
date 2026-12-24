package collector

import (
	"context"
	"time"

	"github.com/ned-si/homelab/dashboard/internal/snapshot"
)

// The solar queries, the only house values the collector reads: label-free
// recording rules of PrometheusRule homelab-home-energy
// (docs/homelab-dashboard.md#privacy-rules).
const (
	solarPowerQuery = "home:solar_power_watts:max"
	solarTodayQuery = "home:solar_energy_today_kwh:max"
	solarMonthQuery = "home:solar_energy_month_kwh:max"
)

// solar reads the solar production at at. The inverter sleeps at night and
// its power series is absent, which reads 0; today and month without a
// series are nil. A negative reading is 0, which the schema would refuse.
func solar(ctx context.Context, q Querier, at time.Time) (snapshot.Solar, error) {
	s := snapshot.Solar{AsOf: snapshot.FormatTime(at)}
	nonNegative := func(x float64) float64 { return max(0, x) }
	power, err := optional(ctx, q, "solar.power_watts", solarPowerQuery, at)
	if err != nil {
		return s, err
	}
	if power != nil {
		s.PowerWatts = nonNegative(*power)
	}
	today, err := optional(ctx, q, "solar.today_kwh", solarTodayQuery, at)
	if err != nil {
		return s, err
	}
	s.TodayKWh = mapped(today, nonNegative)
	month, err := optional(ctx, q, "solar.month_kwh", solarMonthQuery, at)
	if err != nil {
		return s, err
	}
	s.MonthKWh = mapped(month, nonNegative)
	return s, nil
}
