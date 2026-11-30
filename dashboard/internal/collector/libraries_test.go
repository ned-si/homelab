package collector

import (
	"bytes"
	"encoding/json"
	"log/slog"
	"net/http"
	"strings"
	"testing"

	"github.com/google/go-cmp/cmp"
	"github.com/prometheus/client_golang/prometheus/testutil"

	"github.com/ned-si/homelab/dashboard/internal/snapshot"
)

// Acceptance criterion 36: every query of design.md, "Collector and page
// (task 31)", with its look-back, once per cycle at the cycle's time.
func TestLibraryQueries(t *testing.T) {
	e := newEnv(t, zurich(2026, 11, 30, 17, 0), http.StatusNoContent)
	s := e.push(t)
	want := snapshot.Libraries{
		AsOf: s.GeneratedAt,
		Plex: snapshot.PlexLibrary{Streams: i(2), Films: i(564), Series: i(91), Episodes: i(2739)},
		Books: snapshot.BookLibraries{Ebooks: i(1234), EbookAuthors: i(412), Audiobooks: i(87),
			AudiobookHours: i(1045)},
	}
	if diff := cmp.Diff(want, s.Libraries); diff != "" {
		t.Errorf("libraries mismatch (-want +got):\n%s", diff)
	}
	queries := []string{
		`max(last_over_time(plex_streams[10m]))`,
		`max(last_over_time(plex_library_items{type="movie"}[1h]))`,
		`max(last_over_time(plex_library_items{type="show"}[1h]))`,
		`max(last_over_time(plex_library_items{type="episode"}[1h]))`,
		`max(last_over_time(calibre_web_books[1h]))`,
		`max(last_over_time(calibre_web_authors[1h]))`,
		`max(last_over_time(audiobookshelf_items[1h]))`,
		`floor(max(last_over_time(audiobookshelf_duration_seconds[1h])) / 3600)`,
	}
	if len(queries) != len(libraryFigures) {
		t.Errorf("%d library queries, want %d", len(libraryFigures), len(queries))
	}
	e.fake.mu.Lock()
	defer e.fake.mu.Unlock()
	for _, q := range queries {
		if diff := cmp.Diff([]int64{e.now.Unix()}, unix(e.fake.queryTimes[q])); diff != "" {
			t.Errorf("times of %s mismatch (-want +got):\n%s", q, diff)
		}
	}
	// The queries name metrics only.
	for _, q := range queries {
		for _, leak := range []string{"namespace", "pod", "instance", "title", "user", "library"} {
			if strings.Contains(q, leak+"=") || strings.Contains(q, "by ("+leak) {
				t.Errorf("query %s selects or groups by %s", q, leak)
			}
		}
	}
}

// Requirement 15.8: no series in the look-back is no error, every figure
// null and the block this cycle's; fractions are rounded down.
func TestLibrariesWithoutSeries(t *testing.T) {
	e := newEnv(t, zurich(2026, 11, 30, 17, 0), http.StatusNoContent)
	e.fake.libs = map[string]float64{`max(last_over_time(plex_streams[10m]))`: 1.9}
	s := e.push(t)
	if diff := cmp.Diff(snapshot.Libraries{AsOf: s.GeneratedAt, Plex: snapshot.PlexLibrary{Streams: i(1)}}, s.Libraries); diff != "" {
		t.Errorf("libraries without series mismatch (-want +got):\n%s", diff)
	}
}

// A value above the schema's bound is clamped, counted and logged with the
// figure's key, and the snapshot still validates.
func TestLibrariesClamp(t *testing.T) {
	e := newEnv(t, zurich(2026, 11, 30, 17, 0), http.StatusNoContent)
	var logs bytes.Buffer
	e.c.Logger = slog.New(slog.NewTextHandler(&logs, nil))
	e.fake.libs[`max(last_over_time(plex_streams[10m]))`] = 5000
	e.fake.libs[`max(last_over_time(plex_library_items{type="movie"}[1h]))`] = 1e30
	e.fake.libs[`max(last_over_time(calibre_web_books[1h]))`] = 10_000_000
	s := e.push(t)
	if got := [3]int{*s.Libraries.Plex.Streams, *s.Libraries.Plex.Films, *s.Libraries.Books.Ebooks}; got != [3]int{1000, 10_000_000, 10_000_000} {
		t.Errorf("streams, films, ebooks = %v, want the bounds", got)
	}
	if got := testutil.ToFloat64(e.m.Errors.WithLabelValues("libraries")); got != 2 {
		t.Errorf("collect_errors_total{libraries} = %v, want 2", got)
	}
	for _, figure := range []string{"libraries.plex.streams", "libraries.plex.films"} {
		if !strings.Contains(logs.String(), "figure="+figure) {
			t.Errorf("no log line names %s:\n%s", figure, logs.String())
		}
	}
	if strings.Contains(logs.String(), "libraries.books.ebooks") {
		t.Error("a value at the bound was logged as clamped")
	}
}

// Acceptance criterion 37: the dry run's libraries block holds numbers
// only, but its as_of.
func TestLibrariesNumbersOnly(t *testing.T) {
	e := newEnv(t, zurich(2026, 11, 30, 17, 0))
	_, dry, err := e.c.Collect(t.Context(), e.now)
	if err != nil {
		t.Fatal(err)
	}
	var doc struct {
		Libraries map[string]any `json:"libraries"`
	}
	if err := json.Unmarshal(dry, &doc); err != nil {
		t.Fatal(err)
	}
	n := 0
	for k, v := range doc.Libraries {
		if k == "as_of" {
			continue
		}
		group, ok := v.(map[string]any)
		if !ok {
			t.Fatalf("libraries.%s = %#v, want an object", k, v)
		}
		for gk, gv := range group {
			n++
			if _, ok := gv.(float64); !ok {
				t.Errorf("libraries.%s.%s = %#v, want a number", k, gk, gv)
			}
		}
	}
	if n != 8 {
		t.Errorf("libraries has %d figures, want 8", n)
	}
}
