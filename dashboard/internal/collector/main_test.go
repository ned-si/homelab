package collector

import (
	"testing"

	"github.com/ned-si/homelab/dashboard/internal/telemetry/telemetrytest"
)

// TestMain fails the package when a span its tests produce carries a key
// outside the telemetry allow-list.
func TestMain(m *testing.M) {
	telemetrytest.Main(m)
}
