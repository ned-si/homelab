package library

import (
	"bytes"
	"context"
	"errors"
	"log/slog"
	"math"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/google/go-cmp/cmp"
	"github.com/prometheus/common/model"
)

// fakeQuerier answers each query from values; a missing query has no series.
type fakeQuerier struct {
	values map[string]float64
	err    error
}

func (f *fakeQuerier) Query(_ context.Context, q string) (model.Vector, error) {
	if f.err != nil {
		return nil, f.err
	}
	v, ok := f.values[q]
	if !ok {
		return model.Vector{}, nil
	}
	return model.Vector{{Value: model.SampleValue(v)}}, nil
}

func newReader(q Querier) (*Reader, *bytes.Buffer) {
	var logs bytes.Buffer
	return NewReader(q, slog.New(slog.NewJSONHandler(&logs, nil))), &logs
}

func TestRefresh(t *testing.T) {
	now := time.Date(2026, 12, 2, 16, 0, 0, 0, time.UTC)
	q := &fakeQuerier{values: map[string]float64{
		queries[Films]:         542.9,
		queries[Series]:        91,
		queries[Anime]:         37,
		queries[FilmsFiltered]: 231,
		queries[AnimeFiltered]: 0,
		queries[Ebooks]:        -1,
		queries[Audiobooks]:    math.NaN(),
		queries[Photos]:        maxValue + 1,
		queries[Videos]:        0,
	}}
	r, _ := newReader(q)
	if got := r.Figures(now); got != nil {
		t.Fatalf("figures before a refresh: %v", got)
	}
	r.Refresh(context.Background(), now)
	want := Figures{Films: 542, Series: 91, Anime: 37, FilmsFiltered: 231, AnimeFiltered: 0, Videos: 0}
	if diff := cmp.Diff(want, r.Figures(now)); diff != "" {
		t.Errorf("figures (-want +got):\n%s", diff)
	}

	// A failed refresh keeps the last figures, until they are a day old.
	q.err = errors.New("connection refused")
	r.Refresh(context.Background(), now.Add(time.Hour))
	if diff := cmp.Diff(want, r.Figures(now.Add(time.Hour))); diff != "" {
		t.Errorf("after a failure (-want +got):\n%s", diff)
	}
	if got := r.Figures(now.Add(MaxAge + time.Second)); got != nil {
		t.Errorf("figures older than MaxAge: %v", got)
	}
}

// TestPlexQueries: each Plex figure reads its share, kind and type, so the
// series of the filtered share never add to the full counts.
func TestPlexQueries(t *testing.T) {
	for figure, want := range map[string]string{
		Films:                 `max(last_over_time(plex_library_items{share="full",kind="films",type="movie"}[1h]))`,
		Episodes:              `max(last_over_time(plex_library_items{share="full",kind="series",type="episode"}[1h]))`,
		AnimeEpisodes:         `max(last_over_time(plex_library_items{share="full",kind="anime",type="episode"}[1h]))`,
		SeriesFiltered:        `max(last_over_time(plex_library_items{share="filtered",kind="series",type="show"}[1h]))`,
		AnimeEpisodesFiltered: `max(last_over_time(plex_library_items{share="filtered",kind="anime",type="episode"}[1h]))`,
	} {
		if got := queries[figure]; got != want {
			t.Errorf("query of %s = %s, want %s", figure, got, want)
		}
	}
	for _, f := range []string{Films, Series, Episodes, Anime, AnimeEpisodes} {
		if queries[f+Filtered] == "" {
			t.Errorf("%s has no filtered query", f)
		}
	}
}

// TestPrometheus runs one query against a fake Prometheus HTTP API.
func TestPrometheus(t *testing.T) {
	var got string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if err := r.ParseForm(); err != nil {
			t.Error(err)
		}
		got = r.Form.Get("query")
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"status":"success","data":{"resultType":"vector","result":[{"metric":{},"value":[1796226633,"49375"]}]}}`))
	}))
	defer srv.Close()
	q, err := NewPrometheus(srv.URL)
	if err != nil {
		t.Fatal(err)
	}
	r, logs := newReader(q)
	now := time.Now()
	r.Refresh(context.Background(), now)
	if got == "" {
		t.Error("no query sent")
	}
	if n := r.Figures(now)[Photos]; n != 49375 {
		t.Errorf("photos = %d, want 49375 (logs: %s)", n, logs)
	}
}
