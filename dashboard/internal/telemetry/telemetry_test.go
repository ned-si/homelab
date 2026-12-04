package telemetry

import (
	"bytes"
	"context"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"go.opentelemetry.io/contrib/bridges/otelslog"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	sdklog "go.opentelemetry.io/otel/sdk/log"
	"go.opentelemetry.io/otel/sdk/resource"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/sdk/trace/tracetest"
	"go.opentelemetry.io/otel/trace"
	tracenoop "go.opentelemetry.io/otel/trace/noop"
	collogs "go.opentelemetry.io/proto/otlp/collector/logs/v1"
	coltrace "go.opentelemetry.io/proto/otlp/collector/trace/v1"
	"google.golang.org/protobuf/proto"
)

func newLogger() (*slog.Logger, *bytes.Buffer) {
	var b bytes.Buffer
	return slog.New(slog.NewJSONHandler(&b, nil)), &b
}

func setup(t *testing.T, logger *slog.Logger) *Providers {
	t.Helper()
	p, err := Setup(t.Context(), Config{ServiceName: "homelab-dashboard-web", Version: "abc1234", Logger: logger})
	if err != nil {
		t.Fatal(err)
	}
	return p
}

func TestSetupOff(t *testing.T) {
	for _, tc := range []struct {
		name, endpoint, disabled string
		errors                   int
	}{
		{name: "unset", endpoint: ""},
		{name: "not a URL", endpoint: "localhost:4318", errors: 1},
		{name: "relative", endpoint: "/v1/traces", errors: 1},
		{name: "other scheme", endpoint: "grpc://otel-fanout:4317", errors: 1},
		{name: "kill switch", endpoint: "http://otel-fanout:4318", disabled: "true"},
		{name: "kill switch upper case", endpoint: "http://otel-fanout:4318", disabled: "TRUE"},
		{name: "bad kill switch, unset endpoint", endpoint: "", disabled: "yes", errors: 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Setenv(EnvEndpoint, tc.endpoint)
			t.Setenv(EnvDisabled, tc.disabled)
			logger, logs := newLogger()
			p := setup(t, logger)
			if p.Enabled() {
				t.Error("Enabled() = true, want no-op providers")
			}
			if got := strings.Count(logs.String(), `"level":"ERROR"`); got != tc.errors {
				t.Errorf("%d ERROR lines, want %d: %s", got, tc.errors, logs)
			}
			if tc.errors > 0 && !strings.Contains(logs.String(), "OTEL_") {
				t.Errorf("ERROR does not name the variable: %s", logs)
			}
			if err := p.Shutdown(t.Context()); err != nil {
				t.Errorf("Shutdown() = %v", err)
			}
		})
	}
}

func TestSetupBadResource(t *testing.T) {
	t.Setenv(EnvEndpoint, "http://otel-fanout:4318")
	t.Setenv("OTEL_RESOURCE_ATTRIBUTES", "k8s.pod.name")
	logger, logs := newLogger()
	if p := setup(t, logger); p.Enabled() {
		t.Error("Enabled() = true with a bad OTEL_RESOURCE_ATTRIBUTES")
	}
	if !strings.Contains(logs.String(), "telemetry disabled") {
		t.Errorf("no ERROR: %s", logs)
	}
}

// otlpServer records what the exporters post.
type otlpServer struct {
	mu     sync.Mutex
	bodies map[string][]byte
	types  map[string]string
}

func (o *otlpServer) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	b, _ := io.ReadAll(r.Body)
	o.mu.Lock()
	defer o.mu.Unlock()
	o.bodies[r.URL.Path] = append(o.bodies[r.URL.Path], b...)
	o.types[r.URL.Path] = r.Header.Get("Content-Type")
	w.Header().Set("Content-Type", "application/x-protobuf")
	w.WriteHeader(http.StatusOK)
}

func TestSetupExports(t *testing.T) {
	o := &otlpServer{bodies: map[string][]byte{}, types: map[string]string{}}
	srv := httptest.NewServer(o)
	t.Cleanup(srv.Close)
	t.Setenv(EnvEndpoint, srv.URL)
	t.Setenv(EnvDisabled, "false")
	t.Setenv("OTEL_RESOURCE_ATTRIBUTES", "k8s.pod.name=web-0,deployment.environment.name=production")
	t.Cleanup(func() {
		otel.SetTracerProvider(tracenoop.NewTracerProvider())
	})
	reg := prometheus.NewRegistry()
	c := prometheus.NewCounter(prometheus.CounterOpts{Name: "homelab_dashboard_test_total", Help: "A test counter."})
	reg.MustRegister(c)
	c.Inc()
	logger, _ := newLogger()
	p, err := Setup(t.Context(), Config{ServiceName: "homelab-dashboard-web", Version: "abc1234", Logger: logger, Registry: reg})
	if err != nil {
		t.Fatal(err)
	}
	if !p.Enabled() {
		t.Fatal("Enabled() = false with a valid endpoint")
	}
	ctx, span := Tracer().Start(t.Context(), "http.request")
	slog.New(otelslog.NewHandler(ScopeName, otelslog.WithLoggerProvider(p.LoggerProvider))).InfoContext(ctx, "request")
	span.End()
	if err := p.Shutdown(t.Context()); err != nil {
		t.Fatalf("Shutdown() = %v", err)
	}

	o.mu.Lock()
	defer o.mu.Unlock()
	for _, path := range []string{"/v1/traces", "/v1/logs", "/v1/metrics"} {
		if len(o.bodies[path]) == 0 {
			t.Errorf("nothing posted to %s", path)
		}
		if got := o.types[path]; got != "application/x-protobuf" {
			t.Errorf("%s Content-Type = %q, want application/x-protobuf", path, got)
		}
	}
	var traces coltrace.ExportTraceServiceRequest
	if err := proto.Unmarshal(o.bodies["/v1/traces"], &traces); err != nil {
		t.Fatal(err)
	}
	res := map[string]string{}
	for _, rs := range traces.GetResourceSpans() {
		for _, kv := range rs.GetResource().GetAttributes() {
			res[kv.GetKey()] = kv.GetValue().GetStringValue()
		}
	}
	for k, want := range map[string]string{
		"service.name": "homelab-dashboard-web", "service.namespace": "homelab-dashboard",
		"service.version": "abc1234", "k8s.pod.name": "web-0", "deployment.environment.name": "production",
	} {
		if res[k] != want {
			t.Errorf("resource %s = %q, want %q", k, res[k], want)
		}
	}
	for k := range res {
		if !slices.Contains(ResourceKeys(), k) {
			t.Errorf("resource attribute %q is not on the allow-list", k)
		}
	}
	var logs collogs.ExportLogsServiceRequest
	if err := proto.Unmarshal(o.bodies["/v1/logs"], &logs); err != nil {
		t.Fatal(err)
	}
	rec := logs.GetResourceLogs()[0].GetScopeLogs()[0].GetLogRecords()[0]
	if got, want := trace.TraceID(rec.GetTraceId()), span.SpanContext().TraceID(); got != want {
		t.Errorf("log record trace ID %s, want the span's %s", got, want)
	}
}

func TestSyntheticAndTheme(t *testing.T) {
	for _, tc := range []struct {
		header []string
		want   bool
	}{
		{nil, false},
		{[]string{"o11y-loadgen"}, true},
		{[]string{"O11Y-LOADGEN"}, false},
		{[]string{"o11y-loadgen "}, false},
		{[]string{"yes"}, false},
	} {
		r := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/", nil)
		for _, h := range tc.header {
			r.Header.Add(SyntheticHeader, h)
		}
		if got := Synthetic(r); got != tc.want {
			t.Errorf("Synthetic(%q) = %v, want %v", tc.header, got, tc.want)
		}
	}
	for cookie, want := range map[string]string{"": "default", "light": "light", "dark": "dark", "blue": "default", "Light": "default"} {
		r := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/", nil)
		if cookie != "" {
			r.Header.Set("Cookie", "theme="+cookie)
		}
		if got := Theme(r); got != want {
			t.Errorf("Theme(cookie %q) = %q, want %q", cookie, got, want)
		}
	}
}

// memLogs is an in-memory log exporter.
type memLogs struct {
	mu   sync.Mutex
	recs []sdklog.Record
}

func (m *memLogs) Export(_ context.Context, recs []sdklog.Record) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	for _, r := range recs {
		m.recs = append(m.recs, r.Clone())
	}
	return nil
}

func (*memLogs) Shutdown(context.Context) error   { return nil }
func (*memLogs) ForceFlush(context.Context) error { return nil }

func TestHandler(t *testing.T) {
	exp := &memLogs{}
	lp := sdklog.NewLoggerProvider(sdklog.WithProcessor(sdklog.NewSimpleProcessor(exp)))
	var plain, fanned bytes.Buffer
	plainH := slog.NewJSONHandler(&plain, nil)
	h := Handler(slog.NewJSONHandler(&fanned, nil), otelslog.NewHandler(ScopeName, otelslog.WithLoggerProvider(lp)))

	sc := trace.NewSpanContext(trace.SpanContextConfig{
		TraceID: trace.TraceID{1, 2, 3}, SpanID: trace.SpanID{4, 5, 6}, TraceFlags: trace.FlagsSampled,
	})
	ctx := trace.ContextWithSpanContext(t.Context(), sc)
	r := slog.NewRecord(time.Date(2026, 12, 4, 10, 0, 0, 0, time.UTC), slog.LevelInfo, "request", 0)
	r.AddAttrs(slog.String("method", "GET"), slog.Int("status", 200))
	for _, hh := range []slog.Handler{plainH, h} {
		if err := hh.WithAttrs([]slog.Attr{slog.String("role", "web")}).WithGroup("g").Handle(ctx, r); err != nil {
			t.Fatal(err)
		}
	}
	if plain.String() != fanned.String() {
		t.Errorf("stdout line changed:\n got %s\nwant %s", fanned.String(), plain.String())
	}
	if !h.Enabled(ctx, slog.LevelInfo) {
		t.Error("Enabled(INFO) = false")
	}
	// DEBUG is off on stdout: the line stays out of it.
	before := fanned.Len()
	if err := h.Handle(ctx, slog.NewRecord(r.Time, slog.LevelDebug, "debug", 0)); err != nil {
		t.Fatal(err)
	}
	if fanned.Len() != before {
		t.Errorf("a DEBUG record reached stdout: %s", fanned.String()[before:])
	}
	if len(exp.recs) != 2 {
		t.Fatalf("%d records on the otel side, want 2", len(exp.recs))
	}
	if got := exp.recs[0]; got.TraceID() != sc.TraceID() || got.SpanID() != sc.SpanID() {
		t.Errorf("otel record trace %s span %s, want %s %s", got.TraceID(), got.SpanID(), sc.TraceID(), sc.SpanID())
	}
	if got := exp.recs[0].Body().AsString(); got != "request" {
		t.Errorf("otel record body %q, want request", got)
	}
}

func TestErrorHandlerRateLimit(t *testing.T) {
	logger, logs := newLogger()
	now := time.Date(2026, 12, 4, 10, 0, 0, 0, time.UTC)
	h := newErrorHandler(logger, func() time.Time { return now })
	for _, step := range []time.Duration{0, 30 * time.Second, 29 * time.Second, 2 * time.Second, 10 * time.Second} {
		now = now.Add(step)
		h.Handle(errors.New("traces export: connection refused"))
	}
	// At 0 and at 61 s; not at 30, 59 or 71 s.
	if got := strings.Count(logs.String(), "telemetry export failed"); got != 2 {
		t.Errorf("%d WARN lines, want 2: %s", got, logs)
	}
	if !strings.Contains(logs.String(), "connection refused") || !strings.Contains(logs.String(), `"level":"WARN"`) {
		t.Errorf("WARN line without the error: %s", logs)
	}
}

func TestAllowList(t *testing.T) {
	if got := len(SpanKeys("http.request")); got < 12 {
		t.Errorf("http.request has %d keys, want at least 12", got)
	}
	if got := len(SpanKeys("collect.cycle")); got < 10 {
		t.Errorf("collect.cycle has %d keys, want at least 10", got)
	}
	for _, name := range []string{"collect.block", "prometheus.query", "github.request", "push.send", "push.receive"} {
		if len(SpanKeys(name)) == 0 {
			t.Errorf("no keys for %s", name)
		}
	}
	if SpanKeys("fault") != nil {
		t.Error("SpanKeys(fault) is not nil")
	}
	all := AllowedKeys()
	if !slices.IsSorted(all) || len(slices.Compact(slices.Clone(all))) != len(all) {
		t.Errorf("AllowedKeys() is not sorted and unique: %v", all)
	}
	for _, forbidden := range []string{"client.address", "user_agent.original", "url.full", "url.query", "http.request.header.referer"} {
		if slices.Contains(all, forbidden) || slices.Contains(ResourceKeys(), forbidden) {
			t.Errorf("%s is on the allow-list", forbidden)
		}
	}
	if !slices.Contains(ResourceKeys(), "service.name") {
		t.Error("service.name is not a resource key")
	}
	defer func() {
		if recover() == nil {
			t.Error("mustParse accepted a bad file")
		}
	}()
	mustParse([]byte("{"))
}

func TestViolations(t *testing.T) {
	exp := tracetest.NewInMemoryExporter()
	res := resource.NewSchemaless(attribute.String("service.name", "x"), attribute.String("host.ip", "10.0.0.1"))
	tp := sdktrace.NewTracerProvider(sdktrace.WithSyncer(exp), sdktrace.WithResource(res))
	tr := tp.Tracer("test")
	_, ok := tr.Start(t.Context(), "http.request", trace.WithAttributes(attribute.String("http.route", "/")))
	ok.End()
	_, bad := tr.Start(t.Context(), "http.request", trace.WithAttributes(attribute.String("client.address", "203.0.113.7")))
	bad.AddEvent("e", trace.WithAttributes(attribute.String("k", "v")))
	bad.End()
	_, unknown := tr.Start(t.Context(), "fault")
	unknown.End()

	got := Violations(exp.GetSpans().Snapshots())
	want := []string{
		`span "fault" is not on the list`,
		`span "http.request": attribute "client.address"`,
		`span "http.request": event "e" attribute "k"`,
		`span "http.request": resource attribute "host.ip"`,
	}
	if !slices.Equal(got, want) {
		t.Errorf("Violations() =\n%q\nwant\n%q", got, want)
	}
}
