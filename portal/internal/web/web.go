// Package web serves the household portal at https://lilalala.com: one tile
// per app the signed-in user may open, the library figures of those apps
// and the FAQ, rendered from the identity the SSO gate forwards. It holds no
// credential and keeps no session (.kiro/specs/household-portal/design.md).
package web

import (
	"crypto/sha256"
	"embed"
	"encoding/base64"
	"encoding/hex"
	"fmt"
	"html/template"
	"log/slog"
	"slices"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/ned-si/homelab/portal/internal/library"
	"github.com/ned-si/homelab/portal/internal/metrics"
)

//go:embed templates/*.html
var templateFS embed.FS

//go:embed assets/layout.css
var layoutCSS []byte

//go:embed assets/portal.css
var portalCSS []byte

// The palette copies (site/assets/css/theme-*.css), served as /theme.css by
// the cookie.
var (
	//go:embed assets/theme-dark.css
	themeDark []byte
	//go:embed assets/theme-light.css
	themeLight []byte
)

// tileFS holds one illustration per tile, assets/tiles/<app ID>.svg: drawn
// for the portal, not the apps' logos, so no trademark terms apply. Served
// from the portal itself (img-src 'self').
//
//go:embed assets/tiles/*.svg
var tileFS embed.FS

// tileArt is each illustration by its path, /assets/tiles/<app ID>.svg.
var tileArt = func() map[string][]byte {
	entries, err := tileFS.ReadDir("assets/tiles")
	if err != nil {
		panic(err)
	}
	out := map[string][]byte{}
	for _, e := range entries {
		b, err := tileFS.ReadFile("assets/tiles/" + e.Name())
		if err != nil {
			panic(err)
		}
		out["/assets/tiles/"+e.Name()] = b
	}
	return out
}()

// themeAuto is /theme.css without a theme cookie: each palette under its
// prefers-color-scheme, so the page follows the device.
var themeAuto = slices.Concat(
	[]byte("@media (prefers-color-scheme: light) {\n"), themeLight,
	[]byte("}\n@media (prefers-color-scheme: dark) {\n"), themeDark, []byte("}\n"))

// css is the one stylesheet: the shared layout (a copy of
// site/assets/css/layout.css), then the portal's own rules.
var css = slices.Concat(layoutCSS, portalCSS)

// Server renders the portal.
type Server struct {
	logger  *slog.Logger
	metrics *metrics.Web
	figures func() library.Figures

	page         *template.Template
	notFound     *template.Template
	cssPath      string
	cssIntegrity string
}

// Options configures a Server.
type Options struct {
	Logger *slog.Logger
	// Registry gets the request metrics.
	Registry prometheus.Registerer
	// Figures returns the library figures; nil shows none.
	Figures func() library.Figures
}

// New parses the templates; an error means the process must not serve.
func New(o Options) (*Server, error) {
	s := &Server{logger: o.Logger, figures: o.Figures}
	var err error
	if s.page, err = template.ParseFS(templateFS, "templates/page.html", "templates/layout.html"); err != nil {
		return nil, fmt.Errorf("page template: %w", err)
	}
	if s.notFound, err = template.ParseFS(templateFS, "templates/notfound.html", "templates/layout.html"); err != nil {
		return nil, fmt.Errorf("not found template: %w", err)
	}
	sum := sha256.Sum256(css)
	s.cssPath = "/assets/portal." + hex.EncodeToString(sum[:])[:8] + ".css"
	s.cssIntegrity = "sha256-" + base64.StdEncoding.EncodeToString(sum[:])
	s.metrics = metrics.NewWeb(o.Registry)
	return s, nil
}
