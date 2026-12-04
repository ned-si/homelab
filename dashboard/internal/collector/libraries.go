package collector

import (
	"context"
	"time"

	"github.com/ned-si/homelab/dashboard/internal/snapshot"
)

// The library queries of version 12 (design.md, "Collector and page (task
// 31)"): usage-exporter's gauges, which name metrics only. max, not sum: a
// new exporter pod is a new series, and the old one stays in the look-back
// for up to an hour. Without a series a figure is null.
var libraryFigures = []struct {
	figure, expr string
	bound        int
	set          func(*snapshot.Libraries) **int
}{
	{"libraries.plex.streams", `max(last_over_time(plex_streams[10m]))`, snapshot.MaxStreams,
		func(l *snapshot.Libraries) **int { return &l.Plex.Streams }},
	{"libraries.plex.films", `max(last_over_time(plex_library_items{type="movie"}[1h]))`, snapshot.MaxLibraryItems,
		func(l *snapshot.Libraries) **int { return &l.Plex.Films }},
	{"libraries.plex.series", `max(last_over_time(plex_library_items{type="show"}[1h]))`, snapshot.MaxLibraryItems,
		func(l *snapshot.Libraries) **int { return &l.Plex.Series }},
	{"libraries.plex.episodes", `max(last_over_time(plex_library_items{type="episode"}[1h]))`, snapshot.MaxLibraryItems,
		func(l *snapshot.Libraries) **int { return &l.Plex.Episodes }},
	{"libraries.books.ebooks", `max(last_over_time(calibre_web_books[1h]))`, snapshot.MaxLibraryItems,
		func(l *snapshot.Libraries) **int { return &l.Books.Ebooks }},
	{"libraries.books.ebook_authors", `max(last_over_time(calibre_web_authors[1h]))`, snapshot.MaxLibraryItems,
		func(l *snapshot.Libraries) **int { return &l.Books.EbookAuthors }},
	{"libraries.books.audiobooks", `max(last_over_time(audiobookshelf_items[1h]))`, snapshot.MaxLibraryItems,
		func(l *snapshot.Libraries) **int { return &l.Books.Audiobooks }},
	{"libraries.books.audiobook_hours", `floor(max(last_over_time(audiobookshelf_duration_seconds[1h])) / 3600)`, snapshot.MaxLibraryItems,
		func(l *snapshot.Libraries) **int { return &l.Books.AudiobookHours }},
}

// libraries reads the Libraries block at at, each figure rounded down; it
// does not clamp (clampLibraries).
func libraries(ctx context.Context, q Querier, at time.Time) (snapshot.Libraries, error) {
	l := snapshot.Libraries{AsOf: snapshot.FormatTime(at)}
	for _, f := range libraryFigures {
		v, err := optional(ctx, q, f.figure, f.expr, at)
		if err != nil {
			return l, err
		}
		// Capped one above the bound before the int conversion, which
		// overflows on a huge value; clampLibraries then sees it as above.
		*f.set(&l) = integer(mapped(v, func(x float64) float64 { return min(x, float64(f.bound+1)) }))
	}
	return l, nil
}

// clampLibraries keeps every figure within the schema's bound and returns
// the figures it clamped: an exporter bug, not something to refuse the
// snapshot for.
func clampLibraries(l *snapshot.Libraries) []string {
	var clamped []string
	for _, f := range libraryFigures {
		if v := *f.set(l); v != nil && *v > f.bound {
			*v = f.bound
			clamped = append(clamped, f.figure)
		}
	}
	return clamped
}

// readLibraries is libraries and the clamp, each clamped figure counted in
// collect_errors_total{source="libraries"} and logged.
func (c *Collector) readLibraries(ctx context.Context, at time.Time) (snapshot.Libraries, error) {
	l, err := libraries(ctx, c.Prometheus, at)
	if err != nil {
		return l, err
	}
	for _, figure := range clampLibraries(&l) {
		c.Metrics.Errors.WithLabelValues("libraries").Inc()
		c.Logger.WarnContext(ctx, "library figure above its bound, clamped", "figure", figure)
	}
	return l, nil
}

func (c *Collector) refreshLibraries(ctx context.Context, now time.Time) {
	ctx = startBlock(ctx, "libraries")
	start := time.Now()
	l, err := c.readLibraries(ctx, now)
	c.observe(ctx, "libraries", start, err, "prometheus", c.libraries != nil)
	if err == nil {
		c.libraries = &l
	}
}
