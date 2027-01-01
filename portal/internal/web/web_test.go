package web

import (
	"bytes"
	"context"
	"flag"
	"html"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/google/go-cmp/cmp"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/ned-si/homelab/portal/internal/library"
)

var update = flag.Bool("update", false, "rewrite the golden files in testdata/")

type harness struct {
	s    *Server
	logs bytes.Buffer
}

// figures are the library figures of every harness: the live ones of
// 2026-12-02, with anime and the filtered share's counts.
var figures = library.Figures{
	library.Films: 542, library.Series: 91, library.Episodes: 2741, library.Ebooks: 21,
	library.Audiobooks: 14, library.AudiobookHours: 254, library.Photos: 49375, library.Videos: 1847,
	library.Anime: 37, library.AnimeEpisodes: 812,
	library.FilmsFiltered: 231, library.SeriesFiltered: 1, library.EpisodesFiltered: 402,
	library.AnimeFiltered: 0, library.AnimeEpisodesFiltered: 0,
}

func newHarness(t *testing.T) *harness {
	t.Helper()
	h := &harness{}
	var err error
	h.s, err = New(Options{
		Logger: slog.New(slog.NewJSONHandler(&h.logs, nil)), Registry: prometheus.NewRegistry(),
		Figures: func() library.Figures { return figures },
	})
	if err != nil {
		t.Fatal(err)
	}
	return h
}

// do sends method path with the header pairs.
func (h *harness) do(method, path string, header ...string) *httptest.ResponseRecorder {
	r := httptest.NewRequestWithContext(context.Background(), method, path, nil)
	for i := 0; i+1 < len(header); i += 2 {
		r.Header.Add(header[i], header[i+1])
	}
	rec := httptest.NewRecorder()
	h.s.Handler().ServeHTTP(rec, r)
	return rec
}

func golden(t *testing.T, path string, got []byte) {
	t.Helper()
	if *update {
		if err := os.WriteFile(path, got, 0o600); err != nil {
			t.Fatal(err)
		}
		return
	}
	want, err := os.ReadFile(path) //nolint:gosec // G304: a golden file under testdata/.
	if err != nil {
		t.Fatalf("%v (run go test -update)", err)
	}
	if diff := cmp.Diff(string(want), string(got)); diff != "" {
		t.Errorf("%s mismatch (-want +got):\n%s", path, diff)
	}
}

func tileIDs(ts []tile) []string {
	var ids []string
	for _, t := range ts {
		ids = append(ids, t.ID)
	}
	return ids
}

func TestTilesPerGroup(t *testing.T) {
	household := []string{"immich", "mealie", "audiobookshelf", "calibre-web", "paperless", "home-assistant", "evcc", "plex", "seerr"}
	guests := []string{"immich", "mealie", "audiobookshelf", "calibre-web", "paperless", "plex", "seerr"}
	for _, tc := range []struct {
		groups []string
		want   []string
	}{
		{nil, nil},
		{[]string{"household"}, household},
		{[]string{"relatives"}, guests},
		{[]string{"friends"}, guests},
		{[]string{"admins"}, household},
		{[]string{"HomeAssistantAdmins"}, []string{"home-assistant"}},
		{[]string{"TheaterAdmins", "ArgoCDAdmins", "role:theater-sso:access"}, nil},
		{[]string{"nobody"}, nil},
	} {
		got := tileIDs(tilesFor(parseGroups(tc.groups), french))
		if !slices.Equal(got, tc.want) {
			t.Errorf("groups %v: tiles %v, want %v", tc.groups, got, tc.want)
		}
	}
}

func TestParseGroups(t *testing.T) {
	lines := parseGroups([]string{"household", "role:portal:access", "friends"})
	joined := parseGroups([]string{" household, role:portal:access ,, friends ", ""})
	if diff := cmp.Diff(lines, joined); diff != "" {
		t.Errorf("lines and a joined line differ (-lines +joined):\n%s", diff)
	}
	if len(lines) != 3 || !lines["household"] || !lines["friends"] {
		t.Errorf("parseGroups = %v", lines)
	}
	// Through the handler: two lines and one joined line give the same page.
	h := newHarness(t)
	a := h.do("GET", "/", groupsHeader, "household", groupsHeader, "friends").Body.String()
	b := h.do("GET", "/", groupsHeader, "household,friends").Body.String()
	if a != b {
		t.Error("two X-Forwarded-Groups lines and one joined line render differently")
	}
}

func TestPickLocale(t *testing.T) {
	// The Keycloak locale alone.
	for v, want := range map[string]*locale{
		"es": spanish, "es-PE": spanish, "ES_419": spanish, "en": english, "EN": english, "en-GB": english,
		"fr": french, "fr-CH": french, "de": english, "": english, "e": english,
	} {
		if got := pickLocale("", v); got != want {
			t.Errorf("pickLocale(\"\", %q) = %s, want %s", v, got.Code, want.Code)
		}
	}
	// The cookie first; an unknown cookie value counts as none.
	for _, tc := range []struct {
		cookie, keycloak string
		want             *locale
	}{
		{"fr", "es", french}, {"es", "", spanish}, {"en", "fr", english}, {"de", "es", spanish}, {"FR", "", english},
	} {
		if got := pickLocale(tc.cookie, tc.keycloak); got != tc.want {
			t.Errorf("pickLocale(%q, %q) = %s, want %s", tc.cookie, tc.keycloak, got.Code, tc.want.Code)
		}
	}
}

// TestLanguagePaths: the path decides the language; only / arriving from
// outside the portal goes to the remembered one.
func TestLanguagePaths(t *testing.T) {
	h := newHarness(t)
	for _, tc := range []struct {
		path   string
		header []string
		code   int
		want   string // <html lang> or Location
	}{
		{"/", nil, http.StatusOK, "en-GB"},
		{"/fr/", nil, http.StatusOK, "fr-CH"},
		{"/es/", []string{"Cookie", "lang=fr", localeHeader, "fr"}, http.StatusOK, "es"},
		{"/fr/", []string{"Sec-Fetch-Site", "none", "Cookie", "lang=en"}, http.StatusOK, "fr-CH"},
		// / from elsewhere: the cookie, else the Keycloak locale.
		{"/", []string{"Sec-Fetch-Site", "none", "Cookie", "lang=es", localeHeader, "fr"}, http.StatusFound, "/es/"},
		{"/", []string{"Sec-Fetch-Site", "cross-site", localeHeader, "fr-CH"}, http.StatusFound, "/fr/"},
		{"/", []string{"Sec-Fetch-Site", "same-site", "Cookie", "lang=en", localeHeader, "fr"}, http.StatusOK, "en-GB"},
		{"/", []string{"Sec-Fetch-Site", "none", localeHeader, "de"}, http.StatusOK, "en-GB"},
		// / from the portal's own EN link, or without Fetch Metadata: English.
		{"/", []string{"Sec-Fetch-Site", "same-origin", "Cookie", "lang=fr"}, http.StatusOK, "en-GB"},
		{"/", []string{"Cookie", "lang=fr", localeHeader, "fr"}, http.StatusOK, "en-GB"},
		{"/fr", nil, http.StatusMovedPermanently, "/fr/"},
		{"/es", nil, http.StatusMovedPermanently, "/es/"},
	} {
		rec := h.do("GET", tc.path, tc.header...)
		if rec.Code != tc.code {
			t.Errorf("%s %v: status %d, want %d", tc.path, tc.header, rec.Code, tc.code)
			continue
		}
		if tc.code != http.StatusOK {
			if got := rec.Header().Get("Location"); got != tc.want || rec.Header().Get("Cache-Control") != "no-store" {
				t.Errorf("%s %v: Location %q, want %q", tc.path, tc.header, got, tc.want)
			}
		} else if !strings.Contains(rec.Body.String(), `<html lang="`+tc.want+`">`) {
			t.Errorf("%s %v: not in %s", tc.path, tc.header, tc.want)
		}
	}
	for _, p := range []string{"/fr/nope", "/es/theme.css", "/fr/set-lang/fr/", "/set-lang/fr/", "/en/", "/frog"} {
		if rec := h.do("GET", p); rec.Code != http.StatusNotFound {
			t.Errorf("%s: status %d, want 404", p, rec.Code)
		}
	}
	if body := h.do("GET", "/es/nope").Body.String(); !strings.Contains(body, `<html lang="es">`) || !strings.Contains(body, `<a href="/es/">`) {
		t.Error("/es/nope: the 404 is not in Spanish or does not link /es/")
	}
	page := h.do("GET", "/fr/").Body.String()
	for _, want := range []string{
		`<link rel="alternate" hreflang="en" href="https://lilalala.com/">`,
		`<link rel="alternate" hreflang="fr" href="https://lilalala.com/fr/">`,
		`<link rel="alternate" hreflang="es" href="https://lilalala.com/es/">`,
		`<link rel="alternate" hreflang="x-default" href="https://lilalala.com/">`,
		`<a href="/es/" hreflang="es"`,
		`<a href="/fr/" hreflang="fr" lang="fr" title="Français" aria-current="true">`,
		`href="/fr/set-theme/dark/"`,
	} {
		if !strings.Contains(page, want) {
			t.Errorf("/fr/ lacks %s", want)
		}
	}
}

// TestLangCookie: a click on an EN, FR or ES link remembers the language;
// any other arrival does not.
func TestLangCookie(t *testing.T) {
	h := newHarness(t)
	click := []string{"Sec-Fetch-Site", "same-origin", "Sec-Fetch-User", "?1"}
	for path, code := range map[string]string{"/": "en", "/fr/": "fr", "/es/": "es"} {
		rec := h.do("GET", path, click...)
		want := "lang=" + code + "; Path=/; Max-Age=31536000; HttpOnly; Secure; SameSite=Lax"
		if got := rec.Header().Get("Set-Cookie"); got != want {
			t.Errorf("%s: Set-Cookie %q, want %q", path, got, want)
		}
		if got := h.do("GET", path, append(click, "Cookie", "lang="+code)...).Header().Get("Set-Cookie"); got != "" {
			t.Errorf("%s with the cookie already: Set-Cookie %q", path, got)
		}
	}
	for _, hdr := range [][]string{
		nil,
		{"Sec-Fetch-Site", "same-origin"},
		{"Sec-Fetch-Site", "none", "Sec-Fetch-User", "?1"},
		{"Sec-Fetch-Site", "cross-site", "Sec-Fetch-User", "?1"},
		append([]string{"Sec-Purpose", "prefetch"}, click...),
	} {
		if got := h.do("GET", "/fr/", hdr...).Header().Get("Set-Cookie"); got != "" {
			t.Errorf("/fr/ %v: Set-Cookie %q", hdr, got)
		}
	}
}

func TestDisplayName(t *testing.T) {
	long := strings.Repeat("a", 63) + "éé"
	if got := displayName(long); got != strings.Repeat("a", 63) {
		t.Errorf("displayName cut %q, want 63 a", got)
	}
	if got := displayName(strings.Repeat("b", 64)); len(got) != 64 {
		t.Errorf("64 bytes cut to %d", len(got))
	}
	if got := displayName("  nina "); got != "nina" {
		t.Errorf("displayName = %q", got)
	}
	h := newHarness(t)
	body := h.do("GET", "/", nameHeader, "<b>x</b>").Body.String()
	if strings.Contains(body, "<b>x</b>") || !strings.Contains(body, "&lt;b&gt;x&lt;/b&gt;") {
		t.Error("the name is not escaped")
	}
}

func TestPages(t *testing.T) {
	h := newHarness(t)
	for _, g := range []string{"none", "household", "kids", "friends", "admins"} {
		for _, l := range []*locale{french, spanish, english} {
			lang := l.Code
			hdr := []string{nameHeader, "nina"}
			switch g {
			case "none":
			case "kids":
				hdr = append(hdr, groupsHeader, "household,kids")
			default:
				hdr = append(hdr, groupsHeader, g)
			}
			rec := h.do("GET", l.Path, hdr...)
			if rec.Code != http.StatusOK {
				t.Fatalf("%s %s: status %d", g, lang, rec.Code)
			}
			body := rec.Body.String()
			if strings.Contains(strings.ToLower(body), "<script") {
				t.Errorf("%s %s: the page has a script", g, lang)
			}
			if strings.Contains(body, "theater") || downloadNames.MatchString(body) {
				t.Errorf("%s %s: the page names a download app", g, lang)
			}
			golden(t, filepath.Join("testdata", "page-"+g+"-"+lang+".golden.html"), rec.Body.Bytes())
		}
	}
	rec := h.do("GET", "/nope")
	if rec.Code != http.StatusNotFound {
		t.Fatalf("/nope: status %d", rec.Code)
	}
	golden(t, "testdata/notfound.golden.html", rec.Body.Bytes())
}

func TestFAQSameForAll(t *testing.T) {
	h := newHarness(t)
	want := []string{"signin", "account", "forgot", "denied", "ask"}
	for _, groups := range [][]string{nil, {"friends"}, {"relatives"}, {"household"}, {"HomeAssistantAdmins"}} {
		d := h.s.view(identity{groups: parseGroups(groups)}, english)
		var qs []string
		for _, f := range d.FAQ {
			qs = append(qs, f.Q)
		}
		var wq []string
		for _, k := range want {
			wq = append(wq, english.T["faq."+k+".q"])
		}
		if !slices.Equal(qs, wq) {
			t.Errorf("%v: questions %q, want %q", groups, qs, wq)
		}
	}
}

// TestNoHomeAssistantText: nothing about Home Assistant reaches a
// page whose groups have no Home Assistant tile.
func TestNoHomeAssistantText(t *testing.T) {
	h := newHarness(t)
	for _, g := range []string{"", "friends", "relatives"} {
		for _, l := range []*locale{english, french, spanish} {
			hdr := []string{nameHeader, "nina"}
			if g != "" {
				hdr = append(hdr, groupsHeader, g)
			}
			body := h.do("GET", l.Path, hdr...).Body.String()
			for _, no := range []string{"Home Assistant", "home.lilalala.com", "/auth/oidc/device", "home-assistant"} {
				if strings.Contains(body, no) {
					t.Errorf("%q %s: the page has %q", g, l.Code, no)
				}
			}
		}
	}
}

func TestHowFollowsTiles(t *testing.T) {
	h := newHarness(t)
	for _, tc := range []struct {
		groups    []string
		household bool
	}{
		{nil, false},
		{[]string{"friends"}, false},
		{[]string{"relatives"}, false},
		{[]string{"household"}, true},
		{[]string{"HomeAssistantAdmins"}, false},
	} {
		for _, l := range []*locale{english, french, spanish} {
			d := h.s.view(identity{groups: parseGroups(tc.groups)}, l)
			if len(d.How) != len(d.Tiles) {
				t.Fatalf("%v %s: %d lines for %d tiles", tc.groups, l.Code, len(d.How), len(d.Tiles))
			}
			for i, tl := range d.Tiles {
				want := l.T["how."+tl.ID]
				if v := l.T["how."+tl.ID+".household"]; tc.household && v != "" {
					want = v
				}
				if d.How[i].Name != tl.Name || d.How[i].Text != want || want == "" {
					t.Errorf("%v %s: line %d = %+v, want %s: %q", tc.groups, l.Code, i, d.How[i], tl.Name, want)
				}
				if got := d.How[i].Apps; got != l.T["how."+tl.ID+".apps"] {
					t.Errorf("%v %s: %s apps line %q", tc.groups, l.Code, tl.ID, got)
				}
				if d.How[i].Href != howLinks[tl.ID] {
					t.Errorf("%v %s: %s link %q, want %q", tc.groups, l.Code, tl.ID, d.How[i].Href, howLinks[tl.ID])
				}
			}
		}
	}
}

func TestCatalogues(t *testing.T) {
	for _, code := range []string{"fr", "es"} {
		for k := range catalogues["en"] {
			if catalogues[code][k] == "" {
				t.Errorf("%s: no %s", code, k)
			}
		}
		for k := range catalogues[code] {
			if _, ok := catalogues["en"][k]; !ok {
				t.Errorf("%s: %s is not in English", code, k)
			}
		}
	}
	for _, e := range faq {
		for _, suffix := range []string{".q", ".a"} {
			if catalogues["en"]["faq."+e.key+suffix] == "" {
				t.Errorf("faq %s: no %s", e.key, suffix)
			}
		}
		if e.href != "" && catalogues["en"]["faq."+e.key+".link"] == "" {
			t.Errorf("faq %s: a link with no text", e.key)
		}
	}
	for _, a := range apps {
		if catalogues["en"]["how."+a.ID] == "" {
			t.Errorf("app %s: no how line", a.ID)
		}
	}
	for id := range howLinks {
		if catalogues["en"]["how."+id+".apps"] == "" || catalogues["en"]["how."+id+".apps.link"] == "" {
			t.Errorf("app %s: a link with no apps line or no text", id)
		}
	}
	for code, c := range catalogues {
		for k, v := range c {
			if strings.Contains(strings.ToLower(v), "family homelab") || strings.Contains(v, "—") {
				t.Errorf("%s %s: %q", code, k, v)
			}
		}
	}
}

func TestHeaders(t *testing.T) {
	h := newHarness(t)
	rec := h.do("GET", "/")
	var lines []string
	for k, vs := range rec.Header() {
		if k == "Etag" || k == "Content-Length" {
			continue
		}
		for _, v := range vs {
			lines = append(lines, k+": "+v)
		}
	}
	slices.Sort(lines)
	golden(t, "testdata/headers.golden", []byte(strings.Join(lines, "\n")+"\n"))
	for _, tc := range []struct {
		method, path string
		code         int
	}{
		{"GET", "/nope", http.StatusNotFound},
		{"POST", "/", http.StatusMethodNotAllowed},
		{"GET", "/theme.css", http.StatusOK},
		{"GET", "/set-theme/dark/", http.StatusSeeOther},
		{"GET", "/fr/", http.StatusOK},
		{"GET", "/es/set-theme/dark/", http.StatusSeeOther},
		{"GET", "/fr", http.StatusMovedPermanently},
		{"GET", "/", http.StatusFound}, // Sec-Fetch-Site none and lang=es below
		{"GET", "/assets/tiles/immich.svg", http.StatusOK},
	} {
		var hdr []string
		if tc.code == http.StatusFound {
			hdr = []string{"Sec-Fetch-Site", "none", "Cookie", "lang=es"}
		}
		rec := h.do(tc.method, tc.path, hdr...)
		if rec.Code != tc.code {
			t.Errorf("%s %s: status %d, want %d", tc.method, tc.path, rec.Code, tc.code)
		}
		for _, hd := range headers {
			if got := rec.Header().Get(hd[0]); got != hd[1] {
				t.Errorf("%s %s: %s = %q", tc.method, tc.path, hd[0], got)
			}
		}
	}
	if got := h.do("POST", "/").Header().Get("Allow"); got != "GET, HEAD" {
		t.Errorf("405 Allow = %q", got)
	}
	if rec := h.do("HEAD", "/"); rec.Code != http.StatusOK || rec.Body.Len() != 0 {
		t.Errorf("HEAD /: %d with %d bytes", rec.Code, rec.Body.Len())
	}
}

func TestStylesheet(t *testing.T) {
	h := newHarness(t)
	rec := h.do("GET", h.s.cssPath)
	if rec.Code != http.StatusOK || !bytes.Equal(rec.Body.Bytes(), css) {
		t.Fatalf("%s: status %d", h.s.cssPath, rec.Code)
	}
	if got := rec.Header().Get("Cache-Control"); got != "public, max-age=31536000, immutable" {
		t.Errorf("Cache-Control = %q", got)
	}
	etag := rec.Header().Get("ETag")
	if rec := h.do("GET", h.s.cssPath, "If-None-Match", etag); rec.Code != http.StatusNotModified {
		t.Errorf("If-None-Match: status %d", rec.Code)
	}
	page := html.UnescapeString(h.do("GET", "/").Body.String())
	if !strings.Contains(page, `href="`+h.s.cssPath+`" integrity="`+h.s.cssIntegrity+`"`) {
		t.Error("the page does not link the hashed stylesheet with its integrity")
	}
}

func TestThemeStylesheet(t *testing.T) {
	h := newHarness(t)
	for _, tc := range []struct {
		name   string
		header []string
		golden string
	}{
		{"no cookie", nil, "theme-auto"},
		{"other value", []string{"Cookie", "theme=blue"}, "theme-auto"},
		{"light", []string{"Cookie", "theme=light"}, "theme-light"},
		{"dark", []string{"Cookie", "theme=dark"}, "theme-dark"},
	} {
		rec := h.do("GET", "/theme.css", tc.header...)
		if rec.Header().Get("Vary") != "Cookie" || rec.Header().Get("Cache-Control") != "no-store" {
			t.Errorf("%s: Vary %q, Cache-Control %q", tc.name, rec.Header().Get("Vary"), rec.Header().Get("Cache-Control"))
		}
		golden(t, filepath.Join("testdata", tc.golden+".golden.css"), rec.Body.Bytes())
	}
	auto := string(themeAuto)
	if !strings.Contains(auto, "@media (prefers-color-scheme: light)") || !strings.Contains(auto, "@media (prefers-color-scheme: dark)") {
		t.Error("the default stylesheet does not follow prefers-color-scheme")
	}
}

func TestSetTheme(t *testing.T) {
	h := newHarness(t)
	for _, home := range []string{"/", "/fr/", "/es/"} {
		for _, value := range []string{"light", "dark"} {
			path := home + "set-theme/" + value + "/"
			rec := h.do("GET", path)
			if rec.Code != http.StatusSeeOther || rec.Header().Get("Location") != home || rec.Header().Get("Cache-Control") != "no-store" {
				t.Errorf("%s: %d to %q", path, rec.Code, rec.Header().Get("Location"))
			}
			want := "theme=" + value + "; Path=/; Max-Age=31536000; HttpOnly; Secure; SameSite=Lax"
			if got := rec.Header().Get("Set-Cookie"); got != want {
				t.Errorf("%s: Set-Cookie %q, want %q", path, got, want)
			}
		}
	}
	for _, hdr := range [][]string{
		{"Sec-Purpose", "prefetch"},
		{"Sec-Fetch-Site", "cross-site"},
	} {
		for _, p := range []string{"/set-theme/light/", "/es/set-theme/dark/"} {
			rec := h.do("GET", p, hdr...)
			if rec.Code != http.StatusSeeOther || rec.Header().Get("Set-Cookie") != "" {
				t.Errorf("%s %v: %d, Set-Cookie %q", p, hdr, rec.Code, rec.Header().Get("Set-Cookie"))
			}
		}
	}
	for _, p := range []string{
		"/set-theme/", "/set-theme/blue/", "/set-theme/light", "/set-theme/light/x", "/set-theme/dark//",
		"/fr/set-theme/", "/es/set-theme/blue/",
	} {
		if rec := h.do("GET", p); rec.Code != http.StatusNotFound {
			t.Errorf("%s: status %d, want 404", p, rec.Code)
		}
	}
}

func TestAccessLog(t *testing.T) {
	h := newHarness(t)
	r := httptest.NewRequestWithContext(context.Background(), "GET", "/?q=secret", nil)
	r.RemoteAddr = "192.0.2.7:4321"
	r.Header.Set(groupsHeader, "household")
	r.Header.Set(nameHeader, "nina")
	r.Header.Set("User-Agent", "agent-x")
	h.s.Handler().ServeHTTP(httptest.NewRecorder(), r)
	log := h.logs.String()
	for _, want := range []string{`"method":"GET"`, `"path":"/"`, `"status":200`, `"bytes":`, `"duration_ms":`} {
		if !strings.Contains(log, want) {
			t.Errorf("the log lacks %s: %s", want, log)
		}
	}
	for _, no := range []string{"nina", "household", "192.0.2.7", "agent-x", "secret"} {
		if strings.Contains(log, no) {
			t.Errorf("the log holds %q: %s", no, log)
		}
	}
}

// TestTileArt holds one illustration per tile, each linked by the
// stylesheet and served as SVG; no other file under /assets/tiles/.
func TestTileArt(t *testing.T) {
	h := newHarness(t)
	if len(tileArt) != len(apps) {
		t.Errorf("%d illustrations for %d tiles", len(tileArt), len(apps))
	}
	for _, a := range apps {
		p := "/assets/tiles/" + a.ID + ".svg"
		if !strings.Contains(string(css), "."+a.ID+" a { background-image: url("+p+"); }") {
			t.Errorf("%s: the stylesheet does not link %s", a.ID, p)
		}
		rec := h.do("GET", p)
		if rec.Code != http.StatusOK || rec.Header().Get("Content-Type") != "image/svg+xml" {
			t.Errorf("%s: status %d, Content-Type %q", p, rec.Code, rec.Header().Get("Content-Type"))
		}
		if body := strings.ToLower(rec.Body.String()); strings.Contains(body, "<script") || strings.Contains(body, "href") {
			t.Errorf("%s: a script or an external reference", p)
		}
	}
	if rec := h.do("GET", "/assets/tiles/jellyfin.svg"); rec.Code != http.StatusNotFound {
		t.Errorf("/assets/tiles/jellyfin.svg: status %d", rec.Code)
	}
}
