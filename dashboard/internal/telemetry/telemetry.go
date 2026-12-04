// Package telemetry owns the OpenTelemetry set-up of both roles, the
// attribute allow-list and the request markers the spans read
// (.kiro/specs/observability-stack-choice/design.md#spans-and-attributes).
// Nothing else imports the SDK.
package telemetry

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net/url"
	"os"
	"strings"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	otelprom "go.opentelemetry.io/contrib/bridges/prometheus"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/exporters/otlp/otlplog/otlploghttp"
	"go.opentelemetry.io/otel/exporters/otlp/otlpmetric/otlpmetrichttp"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp"
	"go.opentelemetry.io/otel/log"
	lognoop "go.opentelemetry.io/otel/log/noop"
	"go.opentelemetry.io/otel/metric"
	metricnoop "go.opentelemetry.io/otel/metric/noop"
	"go.opentelemetry.io/otel/propagation"
	sdklog "go.opentelemetry.io/otel/sdk/log"
	sdkmetric "go.opentelemetry.io/otel/sdk/metric"
	"go.opentelemetry.io/otel/sdk/resource"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	"go.opentelemetry.io/otel/trace"
	tracenoop "go.opentelemetry.io/otel/trace/noop"
)

// The variables Setup reads; the exporters read the other OTEL_EXPORTER_OTLP_*
// themselves.
const (
	EnvEndpoint = "OTEL_EXPORTER_OTLP_ENDPOINT"
	// EnvDisabled is the kill switch, which the Go SDK does not implement.
	EnvDisabled = "OTEL_SDK_DISABLED"
)

// ScopeName is the instrumentation scope of every span and log record.
const ScopeName = "homelab-dashboard"

const (
	serviceNamespace = "homelab-dashboard"
	queueSize        = 2048
	batchSize        = 512
	exportEvery      = 5 * time.Second
	exportTimeout    = 10 * time.Second
	metricsEvery     = 30 * time.Second
	shutdownTimeout  = 5 * time.Second
	warnEvery        = time.Minute
)

// Config is a role's telemetry set-up.
type Config struct {
	// ServiceName is service.name: homelab-dashboard-collector or
	// homelab-dashboard-web.
	ServiceName string
	// Version is service.version, the build's git commit.
	Version string
	// Logger gets the set-up errors and the rate-limited export failures.
	Logger *slog.Logger
	// Registry is the role's client_golang registry, bridged to OTLP.
	Registry prometheus.Gatherer
}

// Providers are the role's providers, no-op when telemetry is off.
type Providers struct {
	TracerProvider trace.TracerProvider
	LoggerProvider log.LoggerProvider
	MeterProvider  metric.MeterProvider
	shutdown       []func(context.Context) error
}

// Enabled reports whether the providers export anything.
func (p *Providers) Enabled() bool {
	return len(p.shutdown) > 0
}

// Shutdown flushes and stops the providers, within 5 s at most.
func (p *Providers) Shutdown(ctx context.Context) error {
	ctx, cancel := context.WithTimeout(ctx, shutdownTimeout)
	defer cancel()
	var err error
	for _, f := range p.shutdown {
		err = errors.Join(err, f(ctx))
	}
	return err
}

func noop() *Providers {
	return &Providers{
		TracerProvider: tracenoop.NewTracerProvider(),
		LoggerProvider: lognoop.NewLoggerProvider(),
		MeterProvider:  metricnoop.NewMeterProvider(),
	}
}

// Setup builds the role's providers from the standard OTEL_* variables and
// sets them global. With OTEL_EXPORTER_OTLP_ENDPOINT unset, or
// OTEL_SDK_DISABLED=true, it returns no-op providers and changes nothing;
// a bad value does the same and logs one ERROR. The error is a failure to
// build an exporter, also with no-op providers: the role runs on without
// telemetry.
func Setup(ctx context.Context, cfg Config) (*Providers, error) {
	if disabled(cfg.Logger) {
		return noop(), nil
	}
	endpoint := os.Getenv(EnvEndpoint)
	if endpoint == "" {
		return noop(), nil
	}
	if u, err := url.Parse(endpoint); err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" {
		cfg.Logger.Error("telemetry disabled", "variable", EnvEndpoint, "error", "not an absolute http or https URL")
		return noop(), nil
	}
	// Later options win: the Downward API values override the built-in ones.
	res, err := resource.New(ctx,
		resource.WithTelemetrySDK(),
		resource.WithAttributes(
			attribute.String("service.name", cfg.ServiceName),
			attribute.String("service.namespace", serviceNamespace),
			attribute.String("service.version", cfg.Version),
		),
		resource.WithFromEnv(),
	)
	if err != nil {
		cfg.Logger.Error("telemetry disabled", "variable", "OTEL_RESOURCE_ATTRIBUTES", "error", err.Error())
		return noop(), nil
	}
	spans, err1 := otlptracehttp.New(ctx)
	logs, err2 := otlploghttp.New(ctx)
	metrics, err3 := otlpmetrichttp.New(ctx)
	if err := errors.Join(err1, err2, err3); err != nil {
		return noop(), fmt.Errorf("telemetry exporters: %w", err)
	}

	tp := sdktrace.NewTracerProvider(
		sdktrace.WithResource(res),
		sdktrace.WithSampler(sdktrace.ParentBased(sdktrace.AlwaysSample())),
		sdktrace.WithBatcher(spans,
			sdktrace.WithMaxQueueSize(queueSize),
			sdktrace.WithMaxExportBatchSize(batchSize),
			sdktrace.WithBatchTimeout(exportEvery),
			sdktrace.WithExportTimeout(exportTimeout)),
	)
	lp := sdklog.NewLoggerProvider(
		sdklog.WithResource(res),
		sdklog.WithProcessor(sdklog.NewBatchProcessor(logs,
			sdklog.WithMaxQueueSize(queueSize),
			sdklog.WithExportMaxBatchSize(batchSize),
			sdklog.WithExportInterval(exportEvery),
			sdklog.WithExportTimeout(exportTimeout))),
	)
	readerOpts := []sdkmetric.PeriodicReaderOption{sdkmetric.WithInterval(metricsEvery)}
	if cfg.Registry != nil {
		readerOpts = append(readerOpts,
			sdkmetric.WithProducer(otelprom.NewMetricProducer(otelprom.WithGatherer(cfg.Registry))))
	}
	mp := sdkmetric.NewMeterProvider(
		sdkmetric.WithResource(res),
		sdkmetric.WithReader(sdkmetric.NewPeriodicReader(metrics, readerOpts...)),
	)

	otel.SetTracerProvider(tp)
	otel.SetLoggerProvider(lp)
	otel.SetMeterProvider(mp)
	otel.SetTextMapPropagator(propagation.TraceContext{})
	otel.SetErrorHandler(newErrorHandler(cfg.Logger, time.Now))
	return &Providers{
		TracerProvider: tp,
		LoggerProvider: lp,
		MeterProvider:  mp,
		shutdown:       []func(context.Context) error{tp.Shutdown, lp.Shutdown, mp.Shutdown},
	}, nil
}

// disabled reads OTEL_SDK_DISABLED: true or false, anything else is false
// and one ERROR.
func disabled(logger *slog.Logger) bool {
	switch v := os.Getenv(EnvDisabled); {
	case v == "", strings.EqualFold(v, "false"):
		return false
	case strings.EqualFold(v, "true"):
		return true
	}
	logger.Error("telemetry setting ignored, read as false", "variable", EnvDisabled, "error", "not true or false")
	return false
}

// errorHandler logs the SDK's export errors at most once a minute, so a
// collector outage does not flood the role's own logs.
type errorHandler struct {
	logger *slog.Logger
	now    func() time.Time

	mu   sync.Mutex
	last time.Time
}

func newErrorHandler(logger *slog.Logger, now func() time.Time) *errorHandler {
	return &errorHandler{logger: logger, now: now}
}

// Handle implements otel.ErrorHandler.
func (h *errorHandler) Handle(err error) {
	h.mu.Lock()
	defer h.mu.Unlock()
	now := h.now()
	if !h.last.IsZero() && now.Sub(h.last) < warnEvery {
		return
	}
	h.last = now
	h.logger.Warn("telemetry export failed", "error", err.Error())
}

// Tracer is the tracer of both roles, from the global provider.
func Tracer() trace.Tracer {
	return otel.Tracer(ScopeName)
}
