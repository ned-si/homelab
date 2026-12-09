package web

import (
	"os"
	"path"
	"slices"
	"strings"
	"testing"

	"github.com/google/go-cmp/cmp"

	"github.com/ned-si/homelab/portal/internal/library"
)

func TestRounded(t *testing.T) {
	for n, want := range map[int]string{
		0: "0", 1: "1", 99: "99", 100: "100", 542: "540+", 1000: "1,000", 2741: "2,700+",
		49375: "49,000+", 1234567: "1,200,000+",
	} {
		if got, _ := count(n, library.Films, english); got != want {
			t.Errorf("count(%d) = %q, want %q", n, got, want)
		}
	}
	if got, _ := count(2741, library.Episodes, french); got != "2\u202f700+" {
		t.Errorf("French count(2741) = %q", got)
	}
	for n, want := range map[int]string{1: "film", 2: "films"} {
		if _, got := count(n, library.Films, english); got != want {
			t.Errorf("label of %d: %q, want %q", n, got, want)
		}
	}
}

// TestStatsFollowTiles: a figure shows only to the groups of the tile of
// the app it counts.
func TestStatsFollowTiles(t *testing.T) {
	h := newHarness(t)
	all := []string{"540+ films", "91 series", "37 anime", "21 e-books", "14 audiobooks", "49,000+ photos"}
	for _, tc := range []struct {
		groups []string
		want   []string
	}{
		{nil, nil},
		{[]string{"household"}, all},
		{[]string{"household", "kids"}, []string{
			"540+ films 230+ available to you", "91 series 1 available to you", "37 anime 0 available to you",
			"21 e-books", "14 audiobooks", "49,000+ photos"}},
		// The label alone opens no tile.
		{[]string{"kids"}, nil},
		{[]string{"relatives"}, all},
		{[]string{"friends"}, all},
		{[]string{"HomeAssistantAdmins"}, nil},
		{[]string{"TheaterAdmins"}, nil},
	} {
		d := h.s.view(identity{groups: parseGroups(tc.groups)}, english)
		var got []string
		for _, s := range d.Stats {
			got = append(got, strings.TrimSpace(s.Num+" "+s.Label+" "+s.Avail))
		}
		if !slices.Equal(got, tc.want) {
			t.Errorf("groups %v: stats %v, want %v", tc.groups, got, tc.want)
		}
	}
	d := h.s.view(identity{groups: parseGroups([]string{"friends"})}, spanish)
	want := []statItem{
		{Num: "540+", Label: "películas"},
		{Num: "91", Label: "series", SubNum: "2\u202f700+", SubLabel: "episodios"},
		{Num: "37", Label: "animes", SubNum: "810+", SubLabel: "episodios"},
		{Num: "21", Label: "libros electrónicos"},
		{Num: "14", Label: "audiolibros", SubNum: "250+", SubLabel: "horas de escucha"},
		{Num: "49\u202f000+", Label: "fotos", SubNum: "1\u202f800+", SubLabel: "videos"},
	}
	if diff := cmp.Diff(want, d.Stats); diff != "" {
		t.Errorf("Spanish stats (-want +got):\n%s", diff)
	}
	d = h.s.view(identity{groups: parseGroups([]string{"household", "kids"})}, french)
	want = []statItem{
		{Num: "540+", Label: "films", Avail: "230+ disponibles pour toi"},
		{Num: "91", Label: "séries", SubNum: "2\u202f700+", SubLabel: "épisodes",
			Avail: "1 disponible pour toi", SubAvail: "400+ disponibles pour toi"},
		{Num: "37", Label: "animés", SubNum: "810+", SubLabel: "épisodes",
			Avail: "0 disponible pour toi", SubAvail: "0 disponible pour toi"},
	}
	if diff := cmp.Diff(want, d.Stats[:3]); diff != "" {
		t.Errorf("French filtered stats (-want +got):\n%s", diff)
	}
}

// TestFilteredGroupIsASubgroup: filteredGroup is a leaf of groups.conf, so
// the groups claim can carry it.
func TestFilteredGroupIsASubgroup(t *testing.T) {
	b, err := os.ReadFile(groupsConf)
	if err != nil {
		t.Fatal(err)
	}
	var leaves []string
	for line := range strings.Lines(string(b)) {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		leaves = append(leaves, path.Base(line))
	}
	if !slices.Contains(leaves, filteredGroup) {
		t.Errorf("filteredGroup %q is not a leaf of groups.conf %v", filteredGroup, leaves)
	}
}

// TestFilteredUnknown: without the filtered share's counts, or for a stat
// that has none, no "available to you".
func TestFilteredUnknown(t *testing.T) {
	shown := map[string]bool{"plex": true, "calibre-web": true}
	f := library.Figures{library.Films: 5, library.Series: 3, library.Episodes: 30, library.SeriesFiltered: 2,
		library.Ebooks: 4, library.Ebooks + library.Filtered: 4}
	got := statsFor(shown, f, english, true)
	want := []statItem{
		{Num: "5", Label: "films"},
		{Num: "3", Label: "series", SubNum: "30", SubLabel: "episodes", Avail: "2 available to you"},
		{Num: "4", Label: "e-books"},
	}
	if diff := cmp.Diff(want, got); diff != "" {
		t.Errorf("stats (-want +got):\n%s", diff)
	}
}

// TestStatsMissing: a missing or zero figure hides its stat, no figures
// hide the section.
func TestStatsMissing(t *testing.T) {
	shown := map[string]bool{"plex": true, "calibre-web": true}
	got := statsFor(shown, library.Figures{library.Films: 0, library.Series: 3}, english, false)
	if diff := cmp.Diff([]statItem{{Num: "3", Label: "series"}}, got); diff != "" {
		t.Errorf("stats (-want +got):\n%s", diff)
	}
	if got := statsFor(shown, nil, english, true); got != nil {
		t.Errorf("no figures: %v", got)
	}
	h := newHarness(t)
	h.s.figures = func() library.Figures { return nil }
	if body := h.do("GET", "/", groupsHeader, "household").Body.String(); strings.Contains(body, `class="stats"`) {
		t.Error("the section renders with no figures")
	}
}
