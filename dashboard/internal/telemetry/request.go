package telemetry

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
)

// SyntheticHeader marks the load generator's requests; its value is never
// recorded.
const SyntheticHeader = "X-Homelab-Synthetic"

const syntheticValue = "o11y-loadgen"

// Synthetic reports whether r comes from the load generator: the header is
// exactly o11y-loadgen.
func Synthetic(r *http.Request) bool {
	return r.Header.Get(SyntheticHeader) == syntheticValue
}

// Theme maps the theme cookie to light, dark or default.
func Theme(r *http.Request) string {
	if c, err := r.Cookie("theme"); err == nil && (c.Value == "light" || c.Value == "dark") {
		return c.Value
	}
	return "default"
}

// Handler returns a handler that writes every record to both json, the
// role's stdout handler, whose lines stay as they are, and otel, the log
// bridge, which adds the trace and span ID of the context.
func Handler(json, otel slog.Handler) slog.Handler {
	return fanout{json, otel}
}

type fanout []slog.Handler

func (f fanout) Enabled(ctx context.Context, l slog.Level) bool {
	for _, h := range f {
		if h.Enabled(ctx, l) {
			return true
		}
	}
	return false
}

func (f fanout) Handle(ctx context.Context, r slog.Record) error {
	var err error
	for _, h := range f {
		if h.Enabled(ctx, r.Level) {
			err = errors.Join(err, h.Handle(ctx, r.Clone()))
		}
	}
	return err
}

func (f fanout) WithAttrs(attrs []slog.Attr) slog.Handler {
	out := make(fanout, len(f))
	for i, h := range f {
		out[i] = h.WithAttrs(attrs)
	}
	return out
}

func (f fanout) WithGroup(name string) slog.Handler {
	out := make(fanout, len(f))
	for i, h := range f {
		out[i] = h.WithGroup(name)
	}
	return out
}
