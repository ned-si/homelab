package web

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/trace"

	"github.com/ned-si/homelab/dashboard/internal/metrics"
	"github.com/ned-si/homelab/dashboard/internal/snapshot"
	"github.com/ned-si/homelab/dashboard/internal/telemetry"
)

// headers are set on every response of the public port; the HTTPRoute sets
// the same values (apps/website/httproute.yaml).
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

// recorder keeps the status and size for the access log and the metrics,
// and the template and its render time for the span.
type recorder struct {
	http.ResponseWriter
	status   int
	bytes    int
	template string
	renderMS float64
}

// rendered notes on w, when it is the recorder, the template served and
// how long it took to execute.
func rendered(w http.ResponseWriter, template string, d time.Duration) {
	if rec, ok := w.(*recorder); ok {
		rec.template, rec.renderMS = template, float64(d.Microseconds())/1000
	}
}

// routeOf is the http.route of a path: the fixed paths, never the path itself.
func (s *Server) routeOf(path string) string {
	switch {
	case path == "/", path == "/fr/", path == "/snapshot.json", path == "/theme.css":
		return path
	case path == s.cssPath:
		return "/assets"
	case strings.HasPrefix(path, "/set-theme/"):
		return "/set-theme"
	}
	return "other"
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

// Public returns the handler of the public port.
func (s *Server) Public() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		// Always a new root: an incoming traceparent comes from the internet.
		ctx, span := telemetry.Tracer().Start(r.Context(), "http.request",
			trace.WithNewRoot(), trace.WithSpanKind(trace.SpanKindServer))
		defer span.End()
		r = r.WithContext(ctx)
		rec := &recorder{ResponseWriter: w, template: "none"}
		for _, h := range headers {
			w.Header().Set(h[0], h[1])
		}
		lang := langOf(r.URL.Path)
		if s.fault.Match(telemetry.Synthetic(r), lang, telemetry.Theme(r), s.now()) {
			s.sleep(ctx, telemetry.FaultDelay)
			if s.fault.Fail() {
				http.Error(rec, http.StatusText(http.StatusInternalServerError), http.StatusInternalServerError)
			} else {
				s.route(rec, r)
			}
		} else {
			s.route(rec, r)
		}
		d := time.Since(start)
		if rec.status == 0 {
			rec.status = http.StatusOK
		}
		s.metrics.Requests.WithLabelValues(strconv.Itoa(rec.status), metrics.Method(r.Method)).Inc()
		s.metrics.Duration.Observe(d.Seconds())
		// No client address, user agent, referrer or query string, ever.
		span.SetAttributes(
			attribute.String("http.request.method", metrics.Method(r.Method)),
			attribute.String("http.route", s.routeOf(r.URL.Path)),
			attribute.Int("http.response.status_code", rec.status),
			attribute.String("app.lang", lang),
			attribute.String("app.theme", telemetry.Theme(r)),
			attribute.Bool("app.synthetic", telemetry.Synthetic(r)),
			attribute.Int("app.response_bytes", rec.bytes),
			attribute.String("app.template", rec.template),
			attribute.Float64("app.render_ms", rec.renderMS),
			attribute.Float64("app.snapshot_age_s", s.SnapshotAge()),
			attribute.Int("app.blocks_stale", s.blocksStale()),
			attribute.Float64("app.duration_ms", float64(d.Microseconds())/1000),
		)
		if rec.status >= http.StatusInternalServerError {
			span.SetStatus(codes.Error, http.StatusText(rec.status))
		}
		s.logger.InfoContext(ctx, "request",
			"method", r.Method,
			"path", r.URL.Path,
			"status", rec.status,
			"bytes", rec.bytes,
			"duration_ms", float64(d.Microseconds())/1000)
	})
}

// langOf is the language of a path: fr for /fr and the french.Path prefix.
func langOf(path string) string {
	if path == "/fr" || strings.HasPrefix(path, french.Path) {
		return "fr"
	}
	return "en"
}

// sleepCtx waits d, or less when ctx is done.
func sleepCtx(ctx context.Context, d time.Duration) {
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-t.C:
	case <-ctx.Done():
	}
}

func (s *Server) route(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		w.Header().Set("Allow", "GET, HEAD")
		http.Error(w, http.StatusText(http.StatusMethodNotAllowed), http.StatusMethodNotAllowed)
		return
	}
	switch r.URL.Path {
	case "/":
		s.servePage(w, r, english)
	case "/fr/":
		s.servePage(w, r, french)
	case "/fr":
		w.Header().Set("Location", "/fr/")
		w.WriteHeader(http.StatusMovedPermanently)
	case "/snapshot.json":
		h := s.current.Load()
		if h == nil {
			s.serveNotFound(w, r)
			return
		}
		w.Header().Set("Cache-Control", "no-cache")
		serve(w, r, "application/json", h.body)
	case s.cssPath:
		w.Header().Set("Cache-Control", "public, max-age=31536000, immutable")
		serve(w, r, "text/css; charset=utf-8", css)
	case "/theme.css":
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("Vary", "Cookie")
		body := themeDark
		if c, err := r.Cookie("theme"); err == nil && c.Value == "light" {
			body = themeLight
		}
		serve(w, r, "text/css; charset=utf-8", body)
	default:
		if strings.HasPrefix(r.URL.Path, "/set-theme/") {
			s.setTheme(w, r)
			return
		}
		s.serveNotFound(w, r)
	}
}

// backPath is a path the theme endpoint may redirect to: the characters of
// every path the four hosts serve, nothing that could add a header or read
// as another host.
var backPath = regexp.MustCompile(`^/[A-Za-z0-9._~/-]*$`)

// setTheme answers /set-theme/<light|dark><path> with a 303 to <path> and,
// on a click, sets or deletes the theme cookie, as nginx does
// (docs/website.md#how-the-theme-is-served).
func (s *Server) setTheme(w http.ResponseWriter, r *http.Request) {
	theme, back, ok := strings.Cut(strings.TrimPrefix(r.URL.Path, "/set-theme/"), "/")
	back = "/" + back
	if !ok || (theme != "light" && theme != "dark") || !backPath.MatchString(back) || strings.HasPrefix(back, "//") {
		s.serveNotFound(w, r)
		return
	}
	if themeClick(r) {
		c := &http.Cookie{
			Name: "theme", Domain: "nedsi.io", Path: "/",
			Secure: true, HttpOnly: true, SameSite: http.SameSiteLaxMode,
		}
		if theme == "light" {
			c.Value, c.MaxAge = "light", 31536000
		} else {
			c.MaxAge = -1 // Max-Age=0: delete it
		}
		http.SetCookie(w, c)
	}
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Location", back)
	w.WriteHeader(http.StatusSeeOther)
}

// themeClick reports whether the request is the reader's own click or typed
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

// servePage renders the page in l: English at /, French at /fr/
// (docs/website.md#dashboard).
func (s *Server) servePage(w http.ResponseWriter, r *http.Request, l *locale) {
	var snap *snapshot.Snapshot
	if h := s.current.Load(); h != nil {
		snap = h.snap
	}
	d, err := view(l, snap, s.now())
	if err == nil {
		d.CSS, d.CSSIntegrity = s.cssPath, s.cssIntegrity
		var b bytes.Buffer
		start := time.Now()
		err = s.page.Execute(&b, d)
		rendered(w, "page", time.Since(start))
		if err == nil {
			w.Header().Set("Cache-Control", "no-cache")
			serve(w, r, "text/html; charset=utf-8", b.Bytes())
			return
		}
	}
	s.logger.ErrorContext(r.Context(), "render failed", "error", err.Error())
	http.Error(w, http.StatusText(http.StatusInternalServerError), http.StatusInternalServerError)
}

// serveNotFound answers 404 in French under /fr/, in English elsewhere.
func (s *Server) serveNotFound(w http.ResponseWriter, r *http.Request) {
	l := english
	if strings.HasPrefix(r.URL.Path, french.Path) {
		l = french
	}
	var b bytes.Buffer
	d := newPage(l, "title.notfound")
	d.CSS, d.CSSIntegrity, d.NotFound = s.cssPath, s.cssIntegrity, true
	start := time.Now()
	err := s.notFound.Execute(&b, d)
	rendered(w, "notfound", time.Since(start))
	if err != nil {
		s.logger.ErrorContext(r.Context(), "render failed", "error", err.Error())
		http.Error(w, http.StatusText(http.StatusNotFound), http.StatusNotFound)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Content-Length", strconv.Itoa(b.Len()))
	w.WriteHeader(http.StatusNotFound)
	_, _ = w.Write(b.Bytes())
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
