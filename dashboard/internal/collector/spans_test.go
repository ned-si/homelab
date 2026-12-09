package collector

import (
	"net/http"
	"strings"
	"testing"

	"go.opentelemetry.io/otel/attribute"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/trace"

	"github.com/ned-si/homelab/dashboard/internal/telemetry/telemetrytest"
)

// traceSpans returns the recorded spans of the trace whose traceparent
// header is parent.
func traceSpans(t *testing.T, parent string) (trace.SpanID, []sdktrace.ReadOnlySpan) {
	t.Helper()
	parts := strings.Split(parent, "-")
	if len(parts) != 4 || parts[0] != "00" || parts[3] != "01" {
		t.Fatalf("traceparent %q is not a sampled W3C header", parent)
	}
	tid, err := trace.TraceIDFromHex(parts[1])
	if err != nil {
		t.Fatal(err)
	}
	sid, err := trace.SpanIDFromHex(parts[2])
	if err != nil {
		t.Fatal(err)
	}
	var out []sdktrace.ReadOnlySpan
	for _, s := range telemetrytest.Exporter.GetSpans().Snapshots() {
		if s.SpanContext().TraceID() == tid {
			out = append(out, s)
		}
	}
	return sid, out
}

func attrs(s sdktrace.ReadOnlySpan) map[attribute.Key]attribute.Value {
	out := map[attribute.Key]attribute.Value{}
	for _, kv := range s.Attributes() {
		out[kv.Key] = kv.Value
	}
	return out
}

func TestCycleTrace(t *testing.T) {
	e := newEnv(t, zurich(2026, 11, 20, 17, 0), http.StatusNoContent, http.StatusUnauthorized)
	e.withToken(t)
	e.c.Cycle(t.Context())
	if len(e.pods[0].parents) != 1 {
		t.Fatalf("pod got %d pushes, want 1", len(e.pods[0].parents))
	}
	parentID, spans := traceSpans(t, e.pods[0].parents[0])
	byName := map[string][]sdktrace.ReadOnlySpan{}
	for _, s := range spans {
		byName[s.Name()] = append(byName[s.Name()], s)
	}
	if len(byName["collect.cycle"]) != 1 {
		t.Fatalf("%d collect.cycle spans in the trace, want 1", len(byName["collect.cycle"]))
	}
	cycle := byName["collect.cycle"][0]
	if cycle.Parent().IsValid() {
		t.Error("collect.cycle has a parent, want a root")
	}
	a := attrs(cycle)
	if len(a) < 10 {
		t.Errorf("collect.cycle has %d attributes, want at least 10", len(a))
	}
	for k, want := range map[attribute.Key]int64{
		"app.blocks_run": 6, "app.blocks_failed": 0, "app.blocks_skipped": 1, "app.push_targets": 2,
		"app.push_ok": 1, "app.github_calls": int64(e.fake.githubCalls()), "app.github_ratelimit_remaining": 42,
	} {
		if got := a[k].AsInt64(); got != want {
			t.Errorf("collect.cycle %s = %d, want %d", k, got, want)
		}
	}
	if !a["app.snapshot_valid"].AsBool() || a["app.snapshot_bytes"].AsInt64() == 0 {
		t.Errorf("collect.cycle snapshot valid %v, bytes %d", a["app.snapshot_valid"].AsBool(), a["app.snapshot_bytes"].AsInt64())
	}
	if got := len(byName["collect.block"]); got != 6 {
		t.Errorf("%d collect.block spans, want 6 (no Scorecard source)", got)
	}
	for _, b := range byName["collect.block"] {
		if b.Parent().SpanID() != cycle.SpanContext().SpanID() {
			t.Errorf("block %s is not a child of the cycle", attrs(b)["app.block"].AsString())
		}
		if attrs(b)["app.figures"].AsInt64() == 0 {
			t.Errorf("block %s counts no figure", attrs(b)["app.block"].AsString())
		}
	}
	if len(byName["prometheus.query"]) == 0 || len(byName["github.request"]) == 0 {
		t.Fatalf("%d prometheus.query and %d github.request spans, want some of each",
			len(byName["prometheus.query"]), len(byName["github.request"]))
	}
	for _, q := range byName["prometheus.query"] {
		qa := attrs(q)
		if qa["app.figure"].AsString() == "unknown" || qa["db.query.text"].AsString() == "" {
			t.Errorf("prometheus.query figure %q, query %q", qa["app.figure"].AsString(), qa["db.query.text"].AsString())
		}
		if q.SpanKind() != trace.SpanKindClient {
			t.Errorf("prometheus.query kind %v, want client", q.SpanKind())
		}
	}
	for _, g := range byName["github.request"] {
		if tmpl := attrs(g)["url.template"].AsString(); tmpl == "" || strings.Contains(tmpl, "?") {
			t.Errorf("github.request url.template %q", tmpl)
		}
	}
	results := map[string]bool{}
	for _, p := range byName["push.send"] {
		pa := attrs(p)
		results[pa["app.result"].AsString()] = true
		if pa["server.address"].AsString() != "127.0.0.1" {
			t.Errorf("push.send server.address %q, want the pod host", pa["server.address"].AsString())
		}
		if p.SpanContext().SpanID() == parentID && pa["http.response.status_code"].AsInt64() != http.StatusNoContent {
			t.Errorf("the accepting pod's push.send has status %d", pa["http.response.status_code"].AsInt64())
		}
	}
	if !results["accepted"] || !results["rejected"] {
		t.Errorf("push.send results %v, want accepted and rejected", results)
	}
	found := false
	for _, p := range byName["push.send"] {
		found = found || p.SpanContext().SpanID() == parentID
	}
	if !found {
		t.Error("the traceparent sent is not a push.send span")
	}
}

func TestFigureOf(t *testing.T) {
	if got := figureOf(t.Context()); got != "unknown" {
		t.Errorf("figureOf(no figure) = %q, want unknown", got)
	}
	if got := figureOf(withFigure(t.Context(), "nodes")); got != "nodes" {
		t.Errorf("figureOf = %q, want nodes", got)
	}
	countFigure(t.Context(), nil) // no block: nothing to count
	ctx := startBlock(t.Context(), "cluster")
	endBlock(ctx, nil, "prometheus", false)
	if trace.SpanFromContext(ctx).IsRecording() {
		t.Error("endBlock left the span open")
	}
}
