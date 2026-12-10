package web

import (
	"strconv"

	"github.com/ned-si/homelab/portal/internal/library"
)

// filteredGroup is the groups.conf leaf (household/kids) whose members also
// see the figures of the label-filtered Plex share, next to the full ones
// (docs/theater.md, "French libraries"). Display only: Plex enforces the
// share itself.
const filteredGroup = "kids"

// stat is one tile of "What's available": a library figure, and maybe a
// second one under it. It shows only with the tile of app, so a figure
// follows the same group filter as the app it counts.
type stat struct {
	app      string // the app ID whose tile it follows
	main     string // a library figure
	sub      string // a second figure, or ""
	filtered bool   // the figures have a filtered-share count
}

// stats are in page order (docs/portal.md#whats-available). No music: there is
// no music library.
var stats = []stat{
	{app: "plex", main: library.Films, filtered: true},
	{app: "plex", main: library.Series, sub: library.Episodes, filtered: true},
	{app: "plex", main: library.Anime, sub: library.AnimeEpisodes, filtered: true},
	{app: "calibre-web", main: library.Ebooks},
	{app: "audiobookshelf", main: library.Audiobooks, sub: library.AudiobookHours},
	{app: "immich", main: library.Photos, sub: library.Videos},
}

// statItem is one rendered stat tile. Avail and SubAvail are what the
// filtered share holds, with their words, or "".
type statItem struct {
	Num, Label, SubNum, SubLabel, Avail, SubAvail string
}

// statsFor returns the stats of the shown tiles that have a value above 0.
// With filtered, a stat also gets the filtered share's counts that are
// known, 0 included.
func statsFor(shown map[string]bool, f library.Figures, l *locale, filtered bool) []statItem {
	var out []statItem
	for _, s := range stats {
		n, ok := f[s.main]
		if !shown[s.app] || !ok || n <= 0 {
			continue
		}
		it := statItem{}
		it.Num, it.Label = count(n, s.main, l)
		if m, ok := f[s.sub]; ok && m > 0 {
			it.SubNum, it.SubLabel = count(m, s.sub, l)
		}
		if filtered && s.filtered {
			it.Avail = available(f, s.main, l)
			if it.SubNum != "" {
				it.SubAvail = available(f, s.sub, l)
			}
		}
		out = append(out, it)
	}
	return out
}

// available is the filtered share's count of figure with its words, or ""
// when it is not known.
func available(f library.Figures, figure string, l *locale) string {
	n, ok := f[figure+library.Filtered]
	if !ok {
		return ""
	}
	num, label := count(n, "available", l)
	return num + " " + label
}

// count is n rounded and its label in l.
func count(n int, figure string, l *locale) (num, label string) {
	r := rounded(n)
	num = grouped(r, l.Sep)
	if r != n {
		num += "+"
	}
	// Only 0 differs between the languages' plural rules: singular in
	// French. It shows in the filtered counts only.
	form := "other"
	if r == 1 || (r == 0 && l.Code == "fr") {
		form = "one"
	}
	return num, l.T["stats."+figure+"."+form]
}

// rounded is n rounded down to two significant digits from 100 on: 542 is
// 540, 2741 is 2700, 49375 is 49000. Below 100 it is exact.
func rounded(n int) int {
	p := 1
	for v := n; v >= 100; v /= 10 {
		p *= 10
	}
	return n / p * p
}

// grouped writes n with sep between groups of three digits.
func grouped(n int, sep string) string {
	s := strconv.Itoa(n)
	for i := len(s) - 3; i > 0; i -= 3 {
		s = s[:i] + sep + s[i:]
	}
	return s
}
