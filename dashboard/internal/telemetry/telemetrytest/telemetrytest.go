// Package telemetrytest records the spans of a package's tests in memory
// and fails the run when one carries a key outside the allow-list
// (.kiro/specs/observability-stack-choice/requirements.md, Requirement 3.3).
package telemetrytest

import (
	"fmt"
	"io"
	"os"

	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/propagation"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/sdk/trace/tracetest"

	"github.com/ned-si/homelab/dashboard/internal/telemetry"
)

// Exporter holds every span the package's tests end.
var Exporter = tracetest.NewInMemoryExporter()

// Runner is *testing.M.
type Runner interface {
	Run() int
}

// Main is a package's TestMain: it installs a synchronous global
// TracerProvider and the W3C propagator, runs the tests, then exits 1 when
// a recorded span is outside telemetry's allow-list.
func Main(m Runner) {
	os.Exit(Run(m, os.Stderr))
}

// Run is Main without the exit: it returns the exit code and writes the
// violations to w.
func Run(m Runner, w io.Writer) int {
	otel.SetTracerProvider(sdktrace.NewTracerProvider(sdktrace.WithSyncer(Exporter)))
	otel.SetTextMapPropagator(propagation.TraceContext{})
	code := m.Run()
	if v := telemetry.Violations(Exporter.GetSpans().Snapshots()); len(v) > 0 {
		_, _ = fmt.Fprintln(w, "spans outside dashboard/internal/telemetry/allowed-keys.json:")
		for _, line := range v {
			_, _ = fmt.Fprintln(w, "  "+line)
		}
		if code == 0 {
			code = 1
		}
	}
	return code
}
