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
	switch r.URL.Path {
	case "/":
		s.servePage(w, r)
	case s.cssPath:
		w.Header().Set("Cache-Control", "public, max-age=31536000, immutable")
		serve(w, r, "text/css; charset=utf-8", css)
	case "/theme.css":
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("Vary", "Cookie")
		serve(w, r, "text/css; charset=utf-8", themeCSS(r))
	case "/set-theme/light/", "/set-theme/dark/":
		setPref(w, r, "theme", strings.Split(r.URL.Path, "/")[2])
	case "/set-lang/en/", "/set-lang/fr/", "/set-lang/es/":
		setPref(w, r, langCookie, strings.Split(r.URL.Path, "/")[2])
	default:
		if svg, ok := tileArt[r.URL.Path]; ok {
			w.Header().Set("Cache-Control", "public, max-age=86400")
			serve(w, r, "image/svg+xml", svg)
			return
		}
		s.serveNotFound(w, r)
	}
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

// langCookie holds the language chosen with the EN, FR, ES links.
const langCookie = "lang"

// setPref answers 303 to / and, on a click, sets the theme or lang cookie.
// The cookie is host-only, so no other lilalala.com app receives it.
func setPref(w http.ResponseWriter, r *http.Request, name, value string) {
	if themeClick(r) {
		http.SetCookie(w, &http.Cookie{
			Name: name, Value: value, Path: "/", MaxAge: 31536000,
			Secure: true, HttpOnly: true, SameSite: http.SameSiteLaxMode,
		})
	}
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Location", "/")
	w.WriteHeader(http.StatusSeeOther)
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

// servePage renders the tiles and the FAQ for the forwarded identity.
func (s *Server) servePage(w http.ResponseWriter, r *http.Request) {
	d := s.view(parseIdentity(r))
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

// serveNotFound answers 404 in the user's language.
func (s *Server) serveNotFound(w http.ResponseWriter, r *http.Request) {
	d := s.frame(parseIdentity(r).locale, "title.notfound")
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
