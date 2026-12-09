package web

import (
	"context"
	"crypto/ed25519"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"go.opentelemetry.io/otel/attribute"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/trace"

	"github.com/ned-si/homelab/dashboard/internal/snapshot"
	"github.com/ned-si/homelab/dashboard/internal/telemetry/telemetrytest"
)

const (
	incomingTrace = "4bf92f3577b34da6a3ce929d0e0e4736"
	incomingSpan  = "00f067aa0ba902b7"
	incoming      = "00-" + incomingTrace + "-" + incomingSpan + "-01"
)

// lastSpan is the last ended span called name.
func lastSpan(t *testing.T, name string) sdktrace.ReadOnlySpan {
	t.Helper()
	spans := telemetrytest.Exporter.GetSpans().Snapshots()
	for i := len(spans) - 1; i >= 0; i-- {
		if spans[i].Name() == name {
			return spans[i]
		}
	}
	t.Fatalf("no %s span recorded", name)
	return nil
}

func spanAttrs(s sdktrace.ReadOnlySpan) map[attribute.Key]attribute.Value {
	out := map[attribute.Key]attribute.Value{}
	for _, kv := range s.Attributes() {
		out[kv.Key] = kv.Value
	}
	return out
}

func TestRequestSpanIsANewRootWithNothingOfTheClient(t *testing.T) {
	h := newHarness(t)
	if code := h.pushDoc(t, fixture(t)); code != http.StatusNoContent {
		t.Fatalf("push = %d", code)
	}
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/?secret=1", nil)
	req.RemoteAddr = "203.0.113.7:4242"
	req.Header.Set("User-Agent", "curious-agent/1.0")
	req.Header.Set("Referer", "https://example.org/")
	req.Header.Set("traceparent", incoming)
	req.Header.Set("X-Homelab-Synthetic", "o11y-loadgen")
	req.Header.Set("Cookie", "theme=light")
	h.s.Public().ServeHTTP(httptest.NewRecorder(), req)

	s := lastSpan(t, "http.request")
	if s.SpanContext().TraceID().String() == incomingTrace || s.Parent().IsValid() {
		t.Errorf("http.request trace %s parent %v: the incoming traceparent was trusted", s.SpanContext().TraceID(), s.Parent())
	}
	if s.SpanKind() != trace.SpanKindServer {
		t.Errorf("kind %v, want server", s.SpanKind())
	}
	a := spanAttrs(s)
	if len(a) < 12 {
		t.Errorf("http.request has %d attributes, want at least 12", len(a))
	}
	for k, want := range map[attribute.Key]string{
		"http.request.method": "GET", "http.route": "/", "app.lang": "en", "app.theme": "light", "app.template": "page",
	} {
		if got := a[k].AsString(); got != want {
			t.Errorf("%s = %q, want %q", k, got, want)
		}
	}
	if !a["app.synthetic"].AsBool() || a["http.response.status_code"].AsInt64() != http.StatusOK || a["app.response_bytes"].AsInt64() == 0 {
		t.Errorf("synthetic %v, status %d, bytes %d", a["app.synthetic"].AsBool(),
			a["http.response.status_code"].AsInt64(), a["app.response_bytes"].AsInt64())
	}
	for k, v := range a {
		for _, leak := range []string{"203.0.113.7", "curious-agent", "example.org", "secret", "o11y-loadgen", incomingTrace} {
			if strings.Contains(v.String(), leak) {
				t.Errorf("%s = %q contains %q", k, v.String(), leak)
			}
		}
	}
}

func TestRequestSpanRoutes(t *testing.T) {
	h := newHarness(t)
	for _, tc := range []struct {
		path, synthetic, route, lang, template string
	}{
		{"/fr/", "", "/fr/", "fr", "page"},
		{"/fr", "", "other", "fr", "none"},
		{"/snapshot.json", "", "/snapshot.json", "en", "notfound"},
		{"/theme.css", "o11y-loadgen-x", "/theme.css", "en", "none"},
		{"/set-theme/light/fr/", "", "/set-theme", "en", "none"},
		{h.s.cssPath, "", "/assets", "en", "none"},
		{"/wp-admin/", "", "other", "en", "notfound"},
		{"/fr/wp-admin/", "", "other", "fr", "notfound"},
	} {
		h.get(t, http.MethodGet, tc.path, "X-Homelab-Synthetic", tc.synthetic)
		a := spanAttrs(lastSpan(t, "http.request"))
		got := [3]string{a["http.route"].AsString(), a["app.lang"].AsString(), a["app.template"].AsString()}
		if want := [3]string{tc.route, tc.lang, tc.template}; got != want {
			t.Errorf("%s: route, lang, template = %v, want %v", tc.path, got, want)
		}
		if a["app.synthetic"].AsBool() {
			t.Errorf("%s: app.synthetic true for %q", tc.path, tc.synthetic)
		}
		if a["app.theme"].AsString() != "default" {
			t.Errorf("%s: app.theme %q without a cookie", tc.path, a["app.theme"].AsString())
		}
	}
	// Without a snapshot every live block is stale.
	h.now = h.now.Add(2 * projectStaleAfter)
	h.get(t, http.MethodGet, "/")
	if got := spanAttrs(lastSpan(t, "http.request"))["app.blocks_stale"].AsInt64(); got != 5 {
		t.Errorf("app.blocks_stale = %d without a snapshot, want 5", got)
	}
}

// traceLog records the trace ID of the context of every record.
type traceLog struct {
	mu  sync.Mutex
	ids map[string]trace.TraceID
}

func (l *traceLog) Enabled(context.Context, slog.Level) bool { return true }

func (l *traceLog) Handle(ctx context.Context, r slog.Record) error {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.ids[r.Message] = trace.SpanContextFromContext(ctx).TraceID()
	return nil
}

func (l *traceLog) WithAttrs([]slog.Attr) slog.Handler { return l }
func (l *traceLog) WithGroup(string) slog.Handler      { return l }

func TestRequestLogCarriesTheSpan(t *testing.T) {
	logs := &traceLog{ids: map[string]trace.TraceID{}}
	s, err := New(Options{Logger: slog.New(logs), Registry: prometheus.NewRegistry(), Now: func() time.Time { return fixtureNow }})
	if err != nil {
		t.Fatal(err)
	}
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/", nil)
	s.Public().ServeHTTP(httptest.NewRecorder(), req)
	want := lastSpan(t, "http.request").SpanContext().TraceID()
	if got := logs.ids["request"]; !got.IsValid() || got != want {
		t.Errorf("request record trace ID %s, want the span's %s", got, want)
	}
}

func TestPushReceiveJoinsTheCollectorTrace(t *testing.T) {
	h := newHarness(t)
	body := encode(t, fixture(t))
	parent := func(r *http.Request) { r.Header.Set("traceparent", incoming) }
	if code := h.push(t, body, snapshot.Sign(h.key, body), parent); code != http.StatusNoContent {
		t.Fatalf("push = %d", code)
	}
	s := lastSpan(t, "push.receive")
	if s.SpanContext().TraceID().String() != incomingTrace || s.Parent().SpanID().String() != incomingSpan {
		t.Errorf("push.receive trace %s parent %s, want %s %s",
			s.SpanContext().TraceID(), s.Parent().SpanID(), incomingTrace, incomingSpan)
	}
	if s.SpanKind() != trace.SpanKindServer {
		t.Errorf("kind %v, want server", s.SpanKind())
	}
	a := spanAttrs(s)
	if a["app.verify_result"].AsString() != "accepted" || a["app.key_index"].AsInt64() != 0 {
		t.Errorf("verify_result %q, key_index %d", a["app.verify_result"].AsString(), a["app.key_index"].AsInt64())
	}

	_, other, err := ed25519.GenerateKey(nil)
	if err != nil {
		t.Fatal(err)
	}
	h.push(t, body, snapshot.Sign(other, body))
	a = spanAttrs(lastSpan(t, "push.receive"))
	if a["app.verify_result"].AsString() != "signature" || a["app.key_index"].AsInt64() != -1 {
		t.Errorf("unsigned push: verify_result %q, key_index %d", a["app.verify_result"].AsString(), a["app.key_index"].AsInt64())
	}
	if lastSpan(t, "push.receive").Parent().IsValid() {
		t.Error("a push without traceparent has a parent")
	}
}
