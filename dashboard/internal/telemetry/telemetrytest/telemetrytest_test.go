package telemetrytest

import (
	"bytes"
	"context"
	"strings"
	"testing"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/trace"

	"github.com/ned-si/homelab/dashboard/internal/telemetry"
)

type runner func() int

func (r runner) Run() int { return r() }

func TestRunFailsOnAForbiddenKey(t *testing.T) {
	t.Cleanup(Exporter.Reset)
	var out bytes.Buffer
	code := Run(runner(func() int {
		_, span := telemetry.Tracer().Start(context.Background(), "push.send",
			trace.WithAttributes(attribute.String("user_agent.original", "curl/8")))
		span.End()
		return 0
	}), &out)
	if code != 1 {
		t.Errorf("Run() = %d with a forbidden key, want 1", code)
	}
	if !strings.Contains(out.String(), `span "push.send": attribute "user_agent.original"`) {
		t.Errorf("report does not name the key: %s", out.String())
	}
}

func TestRunKeepsTheTestsCode(t *testing.T) {
	t.Cleanup(Exporter.Reset)
	var out bytes.Buffer
	if code := Run(runner(func() int {
		_, span := telemetry.Tracer().Start(context.Background(), "push.send",
			trace.WithAttributes(attribute.String("app.result", "accepted")))
		span.End()
		return 3
	}), &out); code != 3 {
		t.Errorf("Run() = %d, want the tests' 3", code)
	}
	if out.Len() != 0 {
		t.Errorf("report with allowed keys only: %s", out.String())
	}
}
