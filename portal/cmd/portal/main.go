// Command portal serves the household portal at https://lilalala.com:
//
//	portal web [--addr :8080] [--metrics-addr :9464] [--prometheus-url URL]
//	portal version
//
// Design: .kiro/specs/household-portal/design.md.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"runtime"
	"syscall"
	"time"

	"github.com/ned-si/homelab/portal/internal/library"
	"github.com/ned-si/homelab/portal/internal/metrics"
	"github.com/ned-si/homelab/portal/internal/web"
)

// version is the git commit, set at build time with -ldflags "-X main.version=...".
var version = "dev"

const shutdownTimeout = 10 * time.Second

func main() {
	os.Exit(run(os.Args[1:], os.Stdout, os.Stderr))
}

func run(args []string, stdout, stderr io.Writer) int {
	if len(args) == 0 {
		_, _ = fmt.Fprintln(stderr, "usage: portal web|version [flags]")
		return 2
	}
	logger := slog.New(slog.NewJSONHandler(stdout, nil))
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	defer stop()
	var err error
	switch args[0] {
	case "version":
		_, _ = fmt.Fprintln(stdout, version)
		return 0
	case "web":
		err = serveWeb(ctx, args[1:], stderr, logger)
	default:
		_, _ = fmt.Fprintf(stderr, "portal: unknown command %q\n", args[0])
		return 2
	}
	if errors.Is(err, flag.ErrHelp) {
		return 0
	}
	if err != nil {
		slog.New(slog.NewJSONHandler(stderr, nil)).Error("exit", "error", err.Error())
		return 1
	}
	return 0
}

// newServer has the dashboard's timeouts and a 32 KiB header limit: behind
// the gate, a request carries the split session cookies and one header line
// per group (design, "External input validation").
func newServer(addr string, h http.Handler) *http.Server {
	return &http.Server{
		Addr:              addr,
		Handler:           h,
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       10 * time.Second,
		WriteTimeout:      10 * time.Second,
		IdleTimeout:       60 * time.Second,
		MaxHeaderBytes:    32 << 10,
	}
}

// serve runs the servers until ctx is done or one fails, then shuts them
// all down within shutdownTimeout.
func serve(ctx context.Context, servers ...*http.Server) error {
	errs := make(chan error, len(servers))
	for _, s := range servers {
		go func() {
			if err := s.ListenAndServe(); !errors.Is(err, http.ErrServerClosed) {
				errs <- fmt.Errorf("%s: %w", s.Addr, err)
			}
		}()
	}
	var err error
	select {
	case <-ctx.Done():
	case err = <-errs:
	}
	sctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), shutdownTimeout)
	defer cancel()
	for _, s := range servers {
		err = errors.Join(err, s.Shutdown(sctx))
	}
	return err
}

func serveWeb(ctx context.Context, args []string, stderr io.Writer, logger *slog.Logger) error {
	fs := flag.NewFlagSet("web", flag.ContinueOnError)
	fs.SetOutput(stderr)
	addr := fs.String("addr", ":8080", "the page, reached only through the gate")
	metricsAddr := fs.String("metrics-addr", ":9464", "metrics, health and readiness")
	promURL := fs.String("prometheus-url", "", "Prometheus, for the library figures; empty shows none")
	if err := fs.Parse(args); err != nil {
		return err
	}
	logger.Info("starting", "version", version, "goversion", runtime.Version())
	reg := metrics.NewRegistry(version)
	o := web.Options{Logger: logger, Registry: reg}
	if *promURL != "" {
		q, err := library.NewPrometheus(*promURL)
		if err != nil {
			return err
		}
		lib := library.NewReader(q, logger)
		go lib.Run(ctx)
		o.Figures = func() library.Figures { return lib.Figures(time.Now()) }
	}
	s, err := web.New(o)
	if err != nil {
		return err
	}
	// Templates parse in web.New, so a running process is ready.
	ready := func() bool { return true }
	return serve(ctx,
		newServer(*addr, s.Handler()),
		newServer(*metricsAddr, metrics.Handler(reg, ready)),
	)
}
