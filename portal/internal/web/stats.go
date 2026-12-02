package web

import (
	"strconv"

	"github.com/ned-si/homelab/portal/internal/library"
)

// stat is one tile of "What's available": a library figure, and maybe a
// second one under it. It shows only with the tile of app, so a figure
// follows the same group filter as the app it counts.
type stat struct {
	app  string // the app ID whose tile it follows
	main string // a library figure
	sub  string // a second figure, or ""
}

// stats are in page order (design, "What's available"). No music: there is
// no music library.
var stats = []stat{
	{app: "plex", main: library.Films},
	{app: "plex", main: library.Series, sub: library.Episodes},
	{app: "calibre-web", main: library.Ebooks},
	{app: "audiobookshelf", main: library.Audiobooks, sub: library.AudiobookHours},
	{app: "immich", main: library.Photos, sub: library.Videos},
}

// statItem is one rendered stat tile.
type statItem struct {
	Num, Label, SubNum, SubLabel string
}

// statsFor returns the stats of the shown tiles that have a value above 0.
func statsFor(shown map[string]bool, f library.Figures, l *locale) []statItem {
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
		out = append(out, it)
	}
	return out
}

// count is n rounded and its label in l.
func count(n int, figure string, l *locale) (num, label string) {
	r := rounded(n)
	num = grouped(r, l.Sep)
	if r != n {
		num += "+"
	}
	// Only 0 differs between the languages' plural rules, and 0 never shows.
	form := "other"
	if r == 1 {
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
