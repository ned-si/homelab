// Package library reads the library totals the portal shows under the tiles
// from Prometheus: usage-exporter's gauges, the ones behind the dashboard's
// Libraries card. They are counts with no title, user or library label, so
// the portal never sees a name and holds no credential of the apps
// (.kiro/specs/household-portal/design.md#whats-available).
package library

import (
	"context"
	"fmt"
	"log/slog"
	"math"
	"sync"
	"time"

	"github.com/prometheus/client_golang/api"
	promv1 "github.com/prometheus/client_golang/api/prometheus/v1"
	"github.com/prometheus/common/model"
)

// The figures, by name.
const (
	Films          = "films"
	Series         = "series"
	Episodes       = "episodes"
	Ebooks         = "ebooks"
	Audiobooks     = "audiobooks"
	AudiobookHours = "audiobook_hours"
	Photos         = "photos"
	Videos         = "videos"
)

// queries are the dashboard's library queries (dashboard/internal/collector/
// libraries.go) plus Immich's library totals: max, not sum, as a new
// exporter pod is a new series and the old one stays in the look-back.
var queries = map[string]string{
	Films:          `max(last_over_time(plex_library_items{type="movie"}[1h]))`,
	Series:         `max(last_over_time(plex_library_items{type="show"}[1h]))`,
	Episodes:       `max(last_over_time(plex_library_items{type="episode"}[1h]))`,
	Ebooks:         `max(last_over_time(calibre_web_books[1h]))`,
	Audiobooks:     `max(last_over_time(audiobookshelf_items[1h]))`,
	AudiobookHours: `floor(max(last_over_time(audiobookshelf_duration_seconds[1h])) / 3600)`,
	Photos:         `max(last_over_time(immich_assets{type="photo"}[1h]))`,
	Videos:         `max(last_over_time(immich_assets{type="video"}[1h]))`,
}

const (
	// Interval is the refresh period: the exporter reads every 5 minutes.
	Interval = 5 * time.Minute
	// MaxAge hides figures no refresh has confirmed for a day.
	MaxAge = 24 * time.Hour
	// maxValue bounds a figure, as the dashboard's snapshot schema does.
	maxValue = 10_000_000
	timeout  = 10 * time.Second
)

// Figures are the totals by name; a missing name has no value.
type Figures map[string]int

// Querier runs one instant PromQL query.
type Querier interface {
	Query(ctx context.Context, query string) (model.Vector, error)
}

type promClient struct{ api promv1.API }

// NewPrometheus returns a Querier for the Prometheus HTTP API at url.
func NewPrometheus(url string) (Querier, error) {
	c, err := api.NewClient(api.Config{Address: url})
	if err != nil {
		return nil, fmt.Errorf("prometheus client: %w", err)
	}
	return &promClient{api: promv1.NewAPI(c)}, nil
}

func (p *promClient) Query(ctx context.Context, query string) (model.Vector, error) {
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	v, _, _, err := p.api.Query(ctx, query, time.Now())
	if err != nil {
		return nil, err
	}
	vec, ok := v.(model.Vector)
	if !ok {
		return nil, fmt.Errorf("result type %s, want vector", v.Type())
	}
	return vec, nil
}

// Reader keeps the last figures read.
type Reader struct {
	q      Querier
	logger *slog.Logger

	mu      sync.Mutex
	figures Figures
	at      time.Time
}

// NewReader returns a Reader on q; it has no figures until Refresh.
func NewReader(q Querier, logger *slog.Logger) *Reader {
	return &Reader{q: q, logger: logger}
}

// Run refreshes now, then every Interval until ctx is done.
func (r *Reader) Run(ctx context.Context) {
	t := time.NewTicker(Interval)
	defer t.Stop()
	for {
		r.Refresh(ctx, time.Now())
		select {
		case <-ctx.Done():
			return
		case <-t.C:
		}
	}
}

// Refresh reads every figure. On an error it keeps the figures it had, so a
// Prometheus restart does not blank the section.
func (r *Reader) Refresh(ctx context.Context, now time.Time) {
	f := Figures{}
	for name, expr := range queries {
		v, err := r.q.Query(ctx, expr)
		if err != nil {
			r.logger.Warn("library query failed", "figure", name, "error", err.Error())
			return
		}
		if n, ok := value(v); ok {
			f[name] = n
		}
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	r.figures, r.at = f, now
}

// Figures returns the last figures, or nil when they are older than MaxAge.
func (r *Reader) Figures(now time.Time) Figures {
	r.mu.Lock()
	defer r.mu.Unlock()
	if r.figures == nil || now.Sub(r.at) > MaxAge {
		return nil
	}
	return r.figures
}

// value is the first sample rounded down, when it is a number within
// 0..maxValue.
func value(v model.Vector) (int, bool) {
	if len(v) == 0 {
		return 0, false
	}
	x := float64(v[0].Value)
	if math.IsNaN(x) || x < 0 || x > maxValue {
		return 0, false
	}
	return int(x), true
}
