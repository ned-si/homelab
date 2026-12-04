package collector

import (
	"context"
	"slices"
	"sync/atomic"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/trace"

	"github.com/ned-si/homelab/dashboard/internal/metrics"
	"github.com/ned-si/homelab/dashboard/internal/telemetry"
)

// The span names and attributes are those of
// .kiro/specs/observability-stack-choice/design.md#spans-and-attributes.

// cycleBlocks are the blocks a cycle may run: metrics.Blocks and the supply
// chain, which has no runs series of its own.
var cycleBlocks = append(slices.Clone(metrics.Blocks), "supply_chain")

type ctxKey int

const (
	figureKey ctxKey = iota
	blockKey
	cycleKey
)

// withFigure names the figure the queries made with ctx are for.
func withFigure(ctx context.Context, figure string) context.Context {
	return context.WithValue(ctx, figureKey, figure)
}

func figureOf(ctx context.Context) string {
	if f, ok := ctx.Value(figureKey).(string); ok {
		return f
	}
	return "unknown"
}

// blockRun counts the reads (queries and API calls) of one block.
type blockRun struct {
	figures, failed atomic.Int64
}

// countFigure counts one read of the block in ctx.
func countFigure(ctx context.Context, err error) {
	b, ok := ctx.Value(blockKey).(*blockRun)
	if !ok {
		return
	}
	b.figures.Add(1)
	if err != nil {
		b.failed.Add(1)
	}
}

// cycleRun is what a cycle's span reports.
type cycleRun struct {
	blocksRun, blocksFailed int
	snapshotBytes           int
	snapshotValid           bool
	pushTargets, pushOK     int
}

func cycleOf(ctx context.Context) *cycleRun {
	cy, _ := ctx.Value(cycleKey).(*cycleRun)
	return cy
}

// startCycle starts the collect.cycle root span.
func (c *Collector) startCycle(ctx context.Context) (context.Context, func()) {
	begin := time.Now()
	c.cycles++
	n := c.cycles
	calls := c.GitHub.calls.Load()
	ctx, span := telemetry.Tracer().Start(ctx, "collect.cycle", trace.WithNewRoot())
	cy := &cycleRun{}
	ctx = context.WithValue(ctx, cycleKey, cy)
	return ctx, func() {
		made := c.GitHub.calls.Load() - calls
		span.SetAttributes(
			attribute.Int64("app.cycle", n),
			attribute.Int("app.blocks_run", cy.blocksRun),
			attribute.Int("app.blocks_failed", cy.blocksFailed),
			attribute.Int("app.blocks_skipped", len(cycleBlocks)-cy.blocksRun),
			attribute.Int("app.snapshot_bytes", cy.snapshotBytes),
			attribute.Bool("app.snapshot_valid", cy.snapshotValid),
			attribute.Int("app.push_targets", cy.pushTargets),
			attribute.Int("app.push_ok", cy.pushOK),
			attribute.Int64("app.github_calls", made),
			attribute.Float64("app.duration_ms", ms(time.Since(begin))),
		)
		if r := c.GitHub.remaining.Load(); made > 0 && r > 0 {
			span.SetAttributes(attribute.Int64("app.github_ratelimit_remaining", r-1))
		}
		if cy.blocksFailed > 0 {
			span.SetStatus(codes.Error, "a block failed")
		}
		span.End()
	}
}

// startBlock starts a collect.block span; observe ends it.
func startBlock(ctx context.Context, block string) context.Context {
	ctx, _ = telemetry.Tracer().Start(ctx, "collect.block",
		trace.WithAttributes(attribute.String("app.block", block)))
	return context.WithValue(ctx, blockKey, &blockRun{})
}

// endBlock ends the block span of ctx. cached is whether the last value
// is kept after a failure.
func endBlock(ctx context.Context, err error, source string, cached bool) {
	span := trace.SpanFromContext(ctx)
	defer span.End()
	var figures, failed int64
	if b, ok := ctx.Value(blockKey).(*blockRun); ok {
		figures, failed = b.figures.Load(), b.failed.Load()
	}
	span.SetAttributes(
		attribute.Int64("app.figures", figures),
		attribute.Int64("app.figures_failed", failed),
		attribute.String("app.source", source),
		attribute.Bool("app.cached", cached),
	)
	if cy := cycleOf(ctx); cy != nil {
		cy.blocksRun++
		if err != nil {
			cy.blocksFailed++
		}
	}
	if err != nil {
		span.SetAttributes(attribute.String("app.error", err.Error()))
		span.SetStatus(codes.Error, err.Error())
	}
}

// startQuery starts a prometheus.query client span.
func startQuery(ctx context.Context, expr, kind string) (context.Context, trace.Span) {
	return telemetry.Tracer().Start(ctx, "prometheus.query",
		trace.WithSpanKind(trace.SpanKindClient),
		trace.WithAttributes(
			attribute.String("app.figure", figureOf(ctx)),
			attribute.String("db.system.name", "prometheus"),
			attribute.String("db.query.text", expr),
			attribute.String("app.query_kind", kind),
		))
}

func endQuery(ctx context.Context, span trace.Span, series int, err error) {
	countFigure(ctx, err)
	span.SetAttributes(attribute.Int("app.result_series", series))
	if err != nil {
		span.SetAttributes(attribute.String("app.error", err.Error()))
		span.SetStatus(codes.Error, err.Error())
	}
	span.End()
}

func ms(d time.Duration) float64 {
	return float64(d.Microseconds()) / 1000
}
