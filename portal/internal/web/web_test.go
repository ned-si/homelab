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
)

var update = flag.Bool("update", false, "rewrite the golden files in testdata/")

type harness struct {
	s    *Server
	logs bytes.Buffer
}

func newHarness(t *testing.T) *harness {
	t.Helper()
	h := &harness{}
	var err error
	h.s, err = New(Options{Logger: slog.New(slog.NewJSONHandler(&h.logs, nil)), Registry: prometheus.NewRegistry()})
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
	household := []string{"immich", "mealie", "audiobookshelf", "calibre-web", "paperless", "home-assistant", "plex", "seerr"}
	guests := []string{"immich", "mealie", "audiobookshelf", "calibre-web", "plex", "seerr"}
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
	h := newHarness(t)
	if body := h.do("GET", "/", "Cookie", "lang=es", localeHeader, "fr").Body.String(); !strings.Contains(body, `<html lang="es">`) {
		t.Error("the lang cookie does not choose the page language")
	}
	if body := h.do("GET", "/").Body.String(); !strings.Contains(body, `<html lang="en-GB">`) {
		t.Error("without a cookie or locale the page is not in English")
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
	for _, g := range []string{"none", "household", "friends", "admins"} {
		for _, lang := range []string{"fr", "es", "en"} {
			hdr := []string{localeHeader, lang, nameHeader, "nina"}
			if g != "none" {
				hdr = append(hdr, groupsHeader, g)
			}
			rec := h.do("GET", "/", hdr...)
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

func TestFAQFollowsTiles(t *testing.T) {
	h := newHarness(t)
	always := []string{"signin", "account", "forgot", "denied", "ask"}
	for _, tc := range []struct {
		groups []string
		plex   bool
	}{
		{nil, false},
		{[]string{"friends"}, true},
		{[]string{"household"}, true},
		{[]string{"HomeAssistantAdmins"}, false},
	} {
		d := h.s.view(identity{groups: parseGroups(tc.groups), locale: english})
		var qs []string
		for _, f := range d.FAQ {
			qs = append(qs, f.Q)
		}
		for _, k := range always {
			if !slices.Contains(qs, english.T["faq."+k+".q"]) {
				t.Errorf("%v: no %s entry", tc.groups, k)
			}
		}
		if got := slices.Contains(qs, english.T["faq.plex.q"]); got != tc.plex {
			t.Errorf("%v: Plex entry %v, want %v", tc.groups, got, tc.plex)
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
		{"GET", "/set-lang/es/", http.StatusSeeOther},
		{"GET", "/assets/tiles/immich.svg", http.StatusOK},
	} {
		rec := h.do(tc.method, tc.path)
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
	for _, c := range []string{"theme=light", "theme=dark", "lang=en", "lang=fr", "lang=es"} {
		name, value, _ := strings.Cut(c, "=")
		path := "/set-" + name + "/" + value + "/"
		rec := h.do("GET", path)
		if rec.Code != http.StatusSeeOther || rec.Header().Get("Location") != "/" || rec.Header().Get("Cache-Control") != "no-store" {
			t.Errorf("%s: %d to %q", path, rec.Code, rec.Header().Get("Location"))
		}
		want := c + "; Path=/; Max-Age=31536000; HttpOnly; Secure; SameSite=Lax"
		if got := rec.Header().Get("Set-Cookie"); got != want {
			t.Errorf("%s: Set-Cookie %q, want %q", path, got, want)
		}
	}
	for _, hdr := range [][]string{
		{"Sec-Purpose", "prefetch"},
		{"Sec-Fetch-Site", "cross-site"},
	} {
		for _, p := range []string{"/set-theme/light/", "/set-lang/es/"} {
			rec := h.do("GET", p, hdr...)
			if rec.Code != http.StatusSeeOther || rec.Header().Get("Set-Cookie") != "" {
				t.Errorf("%s %v: %d, Set-Cookie %q", p, hdr, rec.Code, rec.Header().Get("Set-Cookie"))
			}
		}
	}
	for _, p := range []string{
		"/set-theme/", "/set-theme/blue/", "/set-theme/light", "/set-theme/light/x", "/set-theme/dark//",
		"/set-lang/", "/set-lang/de/", "/set-lang/en", "/set-lang/EN/",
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
