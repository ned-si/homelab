package web

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/ned-si/homelab/portal/internal/metrics"
)

// headers are set on every response; the HTTPRoute sets the same values
// (apps/portal/httproute.yaml). No script source: the page has no
// JavaScript.
var headers = [][2]string{
	{"Content-Security-Policy", "default-src 'none'; style-src 'self'; img-src 'self'; font-src 'self'; " +
		"base-uri 'none'; form-action 'none'; frame-ancestors 'none'; upgrade-insecure-requests"},
	{"Strict-Transport-Security", "max-age=31536000; includeSubDomains"},
	{"X-Content-Type-Options", "nosniff"},
	{"X-Frame-Options", "DENY"},
	{"Referrer-Policy", "strict-origin-when-cross-origin"},
	{"Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()"},
	{"Cross-Origin-Opener-Policy", "same-origin"},
}

// recorder keeps the status and size for the access log and the metrics.
type recorder struct {
	http.ResponseWriter
	status int
	bytes  int
}

func (r *recorder) WriteHeader(code int) {
	if r.status == 0 {
		r.status = code
	}
	r.ResponseWriter.WriteHeader(code)
}

func (r *recorder) Write(b []byte) (int, error) {
	if r.status == 0 {
		r.status = http.StatusOK
	}
	n, err := r.ResponseWriter.Write(b)
	r.bytes += n
	return n, err
}

// Handler returns the handler of the page port.
func (s *Server) Handler() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		rec := &recorder{ResponseWriter: w}
		for _, h := range headers {
			w.Header().Set(h[0], h[1])
		}
		s.route(rec, r)
		d := time.Since(start)
		if rec.status == 0 {
			rec.status = http.StatusOK
		}
		s.metrics.Requests.WithLabelValues(strconv.Itoa(rec.status), metrics.Method(r.Method)).Inc()
		s.metrics.Duration.Observe(d.Seconds())
		// No identity, client address, user agent, referrer or query string, ever.
		s.logger.Info("request",
			"method", r.Method,
			"path", r.URL.Path,
			"status", rec.status,
			"bytes", rec.bytes,
			"duration_ms", float64(d.Microseconds())/1000)
	})
}

func (s *Server) route(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		w.Header().Set("Allow", "GET, HEAD")
		http.Error(w, http.StatusText(http.StatusMethodNotAllowed), http.StatusMethodNotAllowed)
		return
	}
	l, rest, prefixed := langPath(r.URL.Path)
	switch {
	case rest == "":
		redirect(w, l.Path, http.StatusMovedPermanently)
	case rest == "/":
		s.servePage(w, r, l, prefixed)
	case rest == "/set-theme/light/" || rest == "/set-theme/dark/":
		setTheme(w, r, strings.Split(rest, "/")[2], l.Path)
	case prefixed:
		s.serveNotFound(w, r, l)
	case rest == s.cssPath:
		w.Header().Set("Cache-Control", "public, max-age=31536000, immutable")
		serve(w, r, "text/css; charset=utf-8", css)
	case rest == "/theme.css":
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("Vary", "Cookie")
		serve(w, r, "text/css; charset=utf-8", themeCSS(r))
	default:
		if svg, ok := tileArt[rest]; ok {
			w.Header().Set("Cache-Control", "public, max-age=86400")
			serve(w, r, "image/svg+xml", svg)
			return
		}
		s.serveNotFound(w, r, english)
	}
}

// langPath splits path into its language, by the prefix /fr/ or /es/
// (none is English), and the rest, which is "" for a bare /fr or /es.
func langPath(path string) (l *locale, rest string, prefixed bool) {
	for _, l := range []*locale{french, spanish} {
		bare := strings.TrimSuffix(l.Path, "/")
		if path == bare || strings.HasPrefix(path, l.Path) {
			return l, path[len(bare):], true
		}
	}
	return english, path, false
}

// redirect answers code to location, never cached.
func redirect(w http.ResponseWriter, location string, code int) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Location", location)
	w.WriteHeader(code)
}

// themeCSS is the palette of the theme cookie, or both under
// prefers-color-scheme without a valid one.
func themeCSS(r *http.Request) []byte {
	if c, err := r.Cookie("theme"); err == nil {
		switch c.Value {
		case "light":
			return themeLight
		case "dark":
			return themeDark
		}
	}
	return themeAuto
}

// langCookie holds the language of the last EN, FR, ES link followed.
const langCookie = "lang"

// setCookie sets a preference cookie, host-only, so no other lilalala.com
// app receives it.
func setCookie(w http.ResponseWriter, name, value string) {
	http.SetCookie(w, &http.Cookie{
		Name: name, Value: value, Path: "/", MaxAge: 31536000,
		Secure: true, HttpOnly: true, SameSite: http.SameSiteLaxMode,
	})
}

// setTheme answers 303 to home, the page of the link's language, and, on a
// click, sets the theme cookie.
func setTheme(w http.ResponseWriter, r *http.Request, value, home string) {
	if themeClick(r) {
		setCookie(w, "theme", value)
	}
	redirect(w, home, http.StatusSeeOther)
}

// themeClick reports whether the request is the user's own click or typed
// address: not a cross-site navigation, not a prefetch or prerender. A
// browser without Fetch Metadata counts as a click.
func themeClick(r *http.Request) bool {
	if _, ok := r.Header["Sec-Purpose"]; ok {
		return false
	}
	switch r.Header.Get("Sec-Fetch-Site") {
	case "", "same-origin", "same-site", "none":
		return true
	}
	return false
}

// fromPortal reports whether the request is a click on one of the portal's
// own links: same origin, user-activated, not a prefetch. Without Fetch
// Metadata it is false.
func fromPortal(r *http.Request) bool {
	_, purpose := r.Header["Sec-Purpose"]
	return !purpose && r.Header.Get("Sec-Fetch-Site") == "same-origin" && r.Header.Get("Sec-Fetch-User") == "?1"
}

// fromElsewhere reports whether a navigation arrived from outside the
// portal: a typed address, a bookmark, a shared link or the sign-in. Without
// Fetch Metadata it is false, so / stays English.
func fromElsewhere(r *http.Request) bool {
	switch r.Header.Get("Sec-Fetch-Site") {
	case "none", "same-site", "cross-site":
		return true
	}
	return false
}

// servePage renders the page in l for the forwarded identity. The path
// decides the language. Only / arriving from elsewhere goes to the
// remembered language; a click on an EN, FR or ES link remembers it.
func (s *Server) servePage(w http.ResponseWriter, r *http.Request, l *locale, prefixed bool) {
	id := parseIdentity(r)
	if !prefixed && id.remembered != english && fromElsewhere(r) {
		redirect(w, id.remembered.Path, http.StatusFound)
		return
	}
	if fromPortal(r) {
		if c, err := r.Cookie(langCookie); err != nil || c.Value != l.Code {
			setCookie(w, langCookie, l.Code)
		}
	}
	d := s.view(id, l)
	var b bytes.Buffer
	if err := s.page.Execute(&b, d); err != nil {
		// The path only: the error could quote the identity.
		s.logger.Error("render failed", "path", r.URL.Path)
		http.Error(w, http.StatusText(http.StatusInternalServerError), http.StatusInternalServerError)
		return
	}
	// One user's page: never stored by a cache.
	w.Header().Set("Cache-Control", "no-store")
	serve(w, r, "text/html; charset=utf-8", b.Bytes())
}

// serveNotFound answers 404 in l, the language of the path.
func (s *Server) serveNotFound(w http.ResponseWriter, r *http.Request, l *locale) {
	d := s.frame(l, "title.notfound")
	d.NotFound = true
	var b bytes.Buffer
	if err := s.notFound.Execute(&b, d); err != nil {
		s.logger.Error("render failed", "path", r.URL.Path)
		http.Error(w, http.StatusText(http.StatusNotFound), http.StatusNotFound)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Content-Length", strconv.Itoa(b.Len()))
	w.WriteHeader(http.StatusNotFound)
	if r.Method != http.MethodHead {
		_, _ = w.Write(b.Bytes())
	}
}

// serve writes body with an ETag, or 304 when If-None-Match has it.
func serve(w http.ResponseWriter, r *http.Request, contentType string, body []byte) {
	sum := sha256.Sum256(body)
	etag := `"` + hex.EncodeToString(sum[:16]) + `"`
	w.Header().Set("ETag", etag)
	if matches(r.Header.Get("If-None-Match"), etag) {
		w.WriteHeader(http.StatusNotModified)
		return
	}
	w.Header().Set("Content-Type", contentType)
	w.Header().Set("Content-Length", strconv.Itoa(len(body)))
	w.WriteHeader(http.StatusOK)
	if r.Method != http.MethodHead {
		_, _ = w.Write(body)
	}
}

func matches(ifNoneMatch, etag string) bool {
	for _, t := range strings.Split(ifNoneMatch, ",") {
		t = strings.TrimPrefix(strings.TrimSpace(t), "W/")
		if t == etag || t == "*" {
			return true
		}
	}
	return false
}
