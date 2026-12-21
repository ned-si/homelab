package web

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"encoding/json"
	"log/slog"
	"net/http"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/ned-si/homelab/dashboard/internal/telemetry"
)

const (
	faultWindow = "fr-light@2026-12-24T10:00:00Z/2026-12-24T16:00:00Z"
	faultSynth  = "X-Homelab-Synthetic"
)

var faultNow = time.Date(2026, 12, 24, 12, 0, 0, 0, time.UTC)

type faultHarness struct {
	s      *Server
	logs   *bytes.Buffer
	sleeps *[]time.Duration
}

func newFaultHarness(t *testing.T, window string, now time.Time) faultHarness {
	t.Helper()
	f, err := telemetry.ParseFault(window)
	if err != nil {
		t.Fatal(err)
	}
	pub, _, err := ed25519.GenerateKey(nil)
	if err != nil {
		t.Fatal(err)
	}
	var logs bytes.Buffer
	var sleeps []time.Duration
	s, err := New(Options{
		Logger:   slog.New(slog.NewJSONHandler(&logs, nil)),
		Registry: prometheus.NewRegistry(),
		Now:      func() time.Time { return now },
		Keys:     []ed25519.PublicKey{pub},
		Fault:    f,
		Sleep:    func(_ context.Context, d time.Duration) { sleeps = append(sleeps, d) },
	})
	if err != nil {
		t.Fatal(err)
	}
	return faultHarness{s, &logs, &sleeps}
}

func (h faultHarness) get(t *testing.T, path string, header ...string) int {
	t.Helper()
	hh := &harness{s: h.s}
	return hh.get(t, http.MethodGet, path, header...).Code
}

func TestFaultSwitch(t *testing.T) {
	h := newFaultHarness(t, faultWindow, faultNow)
	light := []string{faultSynth, "o11y-loadgen", "Cookie", "theme=light"}
	var codes []int
	for range 10 {
		codes = append(codes, h.get(t, "/fr/", light...))
	}
	for k, c := range codes {
		want := http.StatusOK
		if k == 2 || k == 5 || k == 8 {
			want = http.StatusInternalServerError
		}
		if c != want {
			t.Errorf("request %d: status %d, want %d", k, c, want)
		}
	}
	if len(*h.sleeps) != 10 {
		t.Fatalf("%d sleeps, want 10", len(*h.sleeps))
	}
	for _, d := range *h.sleeps {
		if d != telemetry.FaultDelay {
			t.Errorf("slept %v, want %v", d, telemetry.FaultDelay)
		}
	}

	*h.sleeps = nil
	for name, req := range map[string][]string{
		"no header": {"Cookie", "theme=light"},
		"dark":      {faultSynth, "o11y-loadgen", "Cookie", "theme=dark"},
		"default":   {faultSynth, "o11y-loadgen"},
	} {
		for range 10 {
			if c := h.get(t, "/fr/", req...); c != http.StatusOK {
				t.Errorf("%s: status %d", name, c)
			}
		}
	}
	for range 10 {
		if c := h.get(t, "/", light...); c != http.StatusOK {
			t.Errorf("english page: status %d", c)
		}
	}
	if len(*h.sleeps) != 0 {
		t.Errorf("%d sleeps outside the fault", len(*h.sleeps))
	}
}

func TestFaultOutsideTheWindow(t *testing.T) {
	h := newFaultHarness(t, faultWindow, faultNow.Add(5*time.Hour))
	for range 10 {
		if c := h.get(t, "/fr/", faultSynth, "o11y-loadgen", "Cookie", "theme=light"); c != http.StatusOK {
			t.Errorf("status %d after the window", c)
		}
	}
	if len(*h.sleeps) != 0 {
		t.Errorf("%d sleeps after the window", len(*h.sleeps))
	}
}

func TestFaultLeavesNoMark(t *testing.T) {
	h := newFaultHarness(t, faultWindow, faultNow)
	light := []string{faultSynth, "o11y-loadgen", "Cookie", "theme=light"}
	for range 10 {
		h.get(t, "/fr/", light...)
	}
	// The spans stay inside the allow-list: TestMain fails the run otherwise.
	n := 0
	dec := json.NewDecoder(h.logs)
	for dec.More() {
		var rec map[string]any
		if err := dec.Decode(&rec); err != nil {
			t.Fatal(err)
		}
		if rec["msg"] != "request" {
			t.Errorf("record %v is not a request record", rec["msg"])
		}
		n++
	}
	if n != 10 {
		t.Errorf("%d log records for 10 requests", n)
	}
}

func TestSleepCtxReturnsOnCancel(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	start := time.Now()
	sleepCtx(ctx, time.Minute)
	if time.Since(start) > time.Second {
		t.Error("sleepCtx ignored the cancelled context")
	}
}
