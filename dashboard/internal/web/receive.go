package web

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net/http"
	"time"

	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/trace"

	"github.com/ned-si/homelab/dashboard/internal/snapshot"
	"github.com/ned-si/homelab/dashboard/internal/telemetry"
)

const (
	// maxAge and maxAhead bound generated_at of an accepted push, so a
	// replayed or rolled-back snapshot is refused.
	maxAge   = 5 * time.Minute
	maxAhead = 1 * time.Minute
)

// Push returns the handler of the internal push port: POST /v1/snapshot
// only, anything else 404.
func (s *Server) Push() http.Handler {
	return http.HandlerFunc(s.receive)
}

func (s *Server) refuse(ctx context.Context, w http.ResponseWriter, code int, reason string) string {
	s.metrics.PushRejected.WithLabelValues(reason).Inc()
	s.logger.WarnContext(ctx, "push refused", "reason", reason)
	http.Error(w, http.StatusText(code), code)
	return reason
}

func (s *Server) receive(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost || r.URL.Path != "/v1/snapshot" {
		http.NotFound(w, r)
		return
	}
	// The collector's traceparent: push.send and push.receive are one trace.
	ctx := otel.GetTextMapPropagator().Extract(r.Context(), propagation.HeaderCarrier(r.Header))
	ctx, span := telemetry.Tracer().Start(ctx, "push.receive", trace.WithSpanKind(trace.SpanKindServer))
	defer span.End()
	result, key := s.accept(ctx, w, r)
	span.SetAttributes(
		attribute.String("app.verify_result", result),
		attribute.Int("app.key_index", key),
		attribute.Float64("app.snapshot_age_s", s.SnapshotAge()),
		attribute.Int("app.blocks_stale", s.blocksStale()),
	)
	if result != "accepted" {
		span.SetStatus(codes.Error, result)
	}
}

// accept stores a valid push and returns accepted, or the refuse reason,
// and the index of the key that verified it (-1 before or without one).
func (s *Server) accept(ctx context.Context, w http.ResponseWriter, r *http.Request) (string, int) {
	if r.ContentLength > snapshot.MaxSize {
		return s.refuse(ctx, w, http.StatusRequestEntityTooLarge, "size"), -1
	}
	if mt, _, err := mime.ParseMediaType(r.Header.Get("Content-Type")); err != nil || mt != "application/json" {
		return s.refuse(ctx, w, http.StatusBadRequest, "content_type"), -1
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, snapshot.MaxSize))
	if err != nil {
		var tooLarge *http.MaxBytesError
		if errors.As(err, &tooLarge) {
			return s.refuse(ctx, w, http.StatusRequestEntityTooLarge, "size"), -1
		}
		http.Error(w, "read error", http.StatusBadRequest)
		return "read", -1
	}
	// The signature first: an unsigned request costs one check and nothing
	// else, and the body is not parsed.
	key := snapshot.VerifyIndex(*s.keys.Load(), r.Header.Get(snapshot.SignatureHeader), body)
	if key < 0 {
		return s.refuse(ctx, w, http.StatusUnauthorized, "signature"), key
	}
	var head struct {
		GeneratedAt string `json:"generated_at"`
	}
	if err := json.Unmarshal(body, &head); err != nil {
		return s.refuse(ctx, w, http.StatusBadRequest, "schema"), key
	}
	generated, err := snapshot.ParseTime(head.GeneratedAt)
	if err != nil {
		return s.refuse(ctx, w, http.StatusBadRequest, "schema"), key
	}
	now := s.now()
	if now.Sub(generated) > maxAge || generated.Sub(now) > maxAhead {
		return s.refuse(ctx, w, http.StatusConflict, "replay"), key
	}
	snap, err := snapshot.Validate(body)
	if err != nil {
		reason := "schema"
		if errors.Is(err, snapshot.ErrNotShown) {
			reason = "allowlist"
		}
		return s.refuse(ctx, w, http.StatusBadRequest, reason), key
	}
	next := &held{snap: snap, body: body, generated: generated}
	for {
		cur := s.current.Load()
		if cur != nil && !generated.After(cur.generated) {
			return s.refuse(ctx, w, http.StatusConflict, "replay"), key
		}
		if s.current.CompareAndSwap(cur, next) {
			break
		}
	}
	w.WriteHeader(http.StatusNoContent)
	return "accepted", key
}
