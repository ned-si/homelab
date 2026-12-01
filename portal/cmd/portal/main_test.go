package main

import (
	"bytes"
	"context"
	"io"
	"log/slog"
	"net"
	"net/http"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/ned-si/homelab/portal/internal/web"
)

func TestVersion(t *testing.T) {
	var out bytes.Buffer
	if rc := run([]string{"version"}, &out, io.Discard); rc != 0 || out.String() != "dev\n" {
		t.Errorf("version: rc %d, %q", rc, out.String())
	}
	if rc := run(nil, io.Discard, io.Discard); rc != 2 {
		t.Errorf("no command: rc %d", rc)
	}
	if rc := run([]string{"nope"}, io.Discard, io.Discard); rc != 2 {
		t.Errorf("unknown command: rc %d", rc)
	}
}

// TestHeaderLimit sends the gate's large cookies through a real server with
// the production limits.
func TestHeaderLimit(t *testing.T) {
	s, err := web.New(web.Options{Logger: slog.New(slog.DiscardHandler), Registry: prometheus.NewRegistry()})
	if err != nil {
		t.Fatal(err)
	}
	srv := newServer("", s.Handler())
	ln, err := (&net.ListenConfig{}).Listen(context.Background(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	go func() { _ = srv.Serve(ln) }()
	t.Cleanup(func() { _ = srv.Shutdown(context.Background()) })
	for _, tc := range []struct {
		size int
		want int
	}{
		{16 << 10, http.StatusOK},
		{40 << 10, http.StatusRequestHeaderFieldsTooLarge},
	} {
		req, err := http.NewRequestWithContext(context.Background(), http.MethodGet, "http://"+ln.Addr().String()+"/", nil)
		if err != nil {
			t.Fatal(err)
		}
		req.Header.Set("Cookie", "_oauth2_proxy="+strings.Repeat("a", tc.size))
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		_ = resp.Body.Close()
		if resp.StatusCode != tc.want {
			t.Errorf("a %d-byte cookie: status %d, want %d", tc.size, resp.StatusCode, tc.want)
		}
	}
}
