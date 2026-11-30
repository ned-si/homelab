package web

import (
	"strings"
	"testing"

	"github.com/google/go-cmp/cmp"

	"github.com/ned-si/homelab/dashboard/internal/snapshot"
)

func libs(streams, films, series, episodes, ebooks, authors, audiobooks, hours *int) snapshot.Libraries {
	return snapshot.Libraries{
		Plex:  snapshot.PlexLibrary{Streams: streams, Films: films, Series: series, Episodes: episodes},
		Books: snapshot.BookLibraries{Ebooks: ebooks, EbookAuthors: authors, Audiobooks: audiobooks, AudiobookHours: hours},
	}
}

// Requirement 15.2, 15.3 and 15.8: the tiles in order, no status, "No
// data" without a value, a detail line left out without its figure, and
// French counting 0 and 1 as one.
func TestLibraryTiles(t *testing.T) {
	plex, books := libraryTiles(english, libs(new(2), new(564), new(91), new(2739), new(1234), new(412), new(87), new(1045)))
	want := []tile{
		{Label: "Streaming now", Value: english.one("2", "unit.streams"), Details: []string{"Now, read every 5 minutes"}},
		{Label: "Films", Value: english.one("564", "unit.films")},
		{Label: "Series", Value: english.one("91", "unit.series"), Details: []string{"2,739 episodes"}},
	}
	if diff := cmp.Diff(want, plex); diff != "" {
		t.Errorf("plex tiles mismatch (-want +got):\n%s", diff)
	}
	want = []tile{
		{Label: "Ebooks", Value: english.one("1,234", "unit.books"), Details: []string{"412 authors, in Calibre-Web"}},
		{Label: "Audiobooks", Value: english.one("87", "unit.books"), Details: []string{"1,045 hours of listening, in Audiobookshelf"}},
	}
	if diff := cmp.Diff(want, books); diff != "" {
		t.Errorf("books tiles mismatch (-want +got):\n%s", diff)
	}

	// Without a value: No data, and no detail even with its figure.
	plex, books = libraryTiles(french, libs(nil, nil, nil, new(3), nil, nil, nil, nil))
	none := []tile{noDataTile(french, "lib.streams"), noDataTile(french, "lib.films"), noDataTile(french, "lib.series"),
		noDataTile(french, "lib.ebooks"), noDataTile(french, "lib.audiobooks")}
	if diff := cmp.Diff(none, append(plex, books...)); diff != "" {
		t.Errorf("null tiles mismatch (-want +got):\n%s", diff)
	}
	if none[0].Word != "Pas de données" {
		t.Errorf("French no data = %q", none[0].Word)
	}

	// A null detail figure leaves its line out.
	plex, books = libraryTiles(english, libs(new(0), new(1), new(1), nil, new(1), nil, new(1), nil))
	for _, tl := range append(plex[1:], books...) {
		if len(tl.Details) != 0 {
			t.Errorf("%s: details %q, want none", tl.Label, tl.Details)
		}
	}

	// Singular and plural in both languages.
	for _, tc := range []struct {
		l    *locale
		n    int
		want [5]string
	}{
		{english, 0, [5]string{"streams", "films", "0 episodes", "0 authors, in Calibre-Web", "0 hours of listening, in Audiobookshelf"}},
		{english, 1, [5]string{"stream", "film", "1 episode", "1 author, in Calibre-Web", "1 hour of listening, in Audiobookshelf"}},
		{english, 2, [5]string{"streams", "films", "2 episodes", "2 authors, in Calibre-Web", "2 hours of listening, in Audiobookshelf"}},
		{french, 0, [5]string{"flux", "film", "0 épisode", "0 auteur, dans Calibre-Web", "0 heure d’écoute, dans Audiobookshelf"}},
		{french, 1, [5]string{"flux", "film", "1 épisode", "1 auteur, dans Calibre-Web", "1 heure d’écoute, dans Audiobookshelf"}},
		{french, 2, [5]string{"flux", "films", "2 épisodes", "2 auteurs, dans Calibre-Web", "2 heures d’écoute, dans Audiobookshelf"}},
	} {
		n := tc.n
		plex, books := libraryTiles(tc.l, libs(&n, &n, &n, &n, &n, &n, &n, &n))
		got := [5]string{
			strings.TrimPrefix(plex[0].Value[0].Unit, tc.l.tight), strings.TrimPrefix(plex[1].Value[0].Unit, tc.l.tight),
			plex[2].Details[0], books[0].Details[0], books[1].Details[0],
		}
		if got != tc.want {
			t.Errorf("%s %d: %q, want %q", tc.l.Code, n, got, tc.want)
		}
	}
}

// Requirement 15.4 and 15.9: the section names no title, user, library or
// download app, and its tiles carry no status but "No data".
func TestLibrariesNameNothing(t *testing.T) {
	for name, doc := range map[string]map[string]any{"full": fullDaily(t), "alarms": alarms(t), "since": since(t)} {
		body := page(t, doc)
		start := strings.Index(body, `<section class="panel stats" aria-labelledby="libraries">`)
		end := strings.Index(body[max(start, 0):], "</section>")
		if start < 0 || end < 0 {
			t.Fatalf("%s: no Libraries section", name)
		}
		section := body[start : start+end]
		lower := strings.ToLower(section)
		for _, leak := range []string{"sonarr", "radarr", "lidarr", "prowlarr", "bazarr", "qbittorrent", "lazylibrarian",
			"recyclarr", "seerr", "jellyfin", "theater", "namespace", "pod", "user", "local", "remote", "transcod"} {
			if strings.Contains(lower, leak) {
				t.Errorf("%s: the libraries section contains %q", name, leak)
			}
		}
		for _, status := range []string{" ok", " warn", " bad"} {
			if strings.Contains(section, `class="tile-value`+status) || strings.Contains(section, `class="status`+status) {
				t.Errorf("%s: a library tile carries the status%s", name, status)
			}
		}
		if name == "since" {
			if got := strings.Count(section, `<span class="status none">No data</span>`); got != 5 {
				t.Errorf("since: %d No data tiles, want 5", got)
			}
			continue
		}
		contains(t, section, "<h3>Plex</h3>", "<h3>Books</h3>", "Counts only: never a title, a name or who is watching.",
			`<p class="tile-value">2<span class="unit">streams</span></p>`, "2,739 episodes",
			"412 authors, in Calibre-Web", "1,045 hours of listening, in Audiobookshelf")
		if strings.Contains(section, `class="status`) {
			t.Errorf("%s: a library tile has a status word", name)
		}
	}
}
