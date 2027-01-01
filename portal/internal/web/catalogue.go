package web

import (
	"net/url"
	"slices"
)

// app is one tile of the catalogue.
type app struct {
	ID       string            // stable id: the CSS class, the test key
	ClientID string            // access.conf client; "" only for plex and seerr
	URL      string            // the public address the tile links to
	Groups   []string          // exactly access.conf's groups when ClientID != ""
	Name     map[string]string // per language: "fr", "es", "en"
	Desc     map[string]string // one line per language
}

// apps are the tiles, in page order. The groups of an SSO app equal its
// access.conf line (catalogue_test.go). The download apps are left out on
// purpose, so they can never render; Jellyfin too, as only a backup of Plex.
var apps = []app{
	{
		ID: "immich", ClientID: "immich", URL: "https://media.lilalala.com",
		Groups: []string{"admins", "household", "relatives", "friends"},
		Name:   same("Immich"),
		Desc:   map[string]string{"en": "Photos and videos", "fr": "Photos et vidéos", "es": "Fotos y videos"},
	},
	{
		ID: "mealie", ClientID: "mealie", URL: "https://cook.lilalala.com",
		Groups: []string{"admins", "household", "relatives", "friends"},
		Name:   same("Mealie"),
		Desc:   map[string]string{"en": "Recipes and meal plans", "fr": "Recettes et menus", "es": "Recetas y menús"},
	},
	{
		ID: "audiobookshelf", ClientID: "audiobookshelf", URL: "https://audiobooks.lilalala.com",
		Groups: []string{"admins", "household", "relatives", "friends"},
		Name:   same("Audiobookshelf"),
		Desc:   map[string]string{"en": "Audiobooks", "fr": "Livres audio", "es": "Audiolibros"},
	},
	{
		ID: "calibre-web", ClientID: "calibre-web", URL: "https://read.lilalala.com",
		Groups: []string{"admins", "household", "relatives", "friends"},
		Name:   same("Calibre-Web"),
		Desc: map[string]string{"en": "E-books to read or download", "fr": "Livres numériques à lire ou à télécharger",
			"es": "Libros electrónicos para leer o descargar"},
	},
	{
		ID: "paperless", ClientID: "paperless", URL: "https://archive.lilalala.com",
		Groups: []string{"admins", "household", "relatives", "friends"},
		Name:   same("Paperless"),
		Desc:   map[string]string{"en": "Scanned documents", "fr": "Documents numérisés", "es": "Documentos escaneados"},
	},
	{
		ID: "home-assistant", ClientID: "home-assistant", URL: "https://home.lilalala.com",
		Groups: []string{"admins", "HomeAssistantAdmins", "household"},
		Name:   same("Home Assistant"),
		Desc:   map[string]string{"en": "Home automation", "fr": "Domotique", "es": "Domótica"},
	},
	{
		ID: "evcc", ClientID: "evcc", URL: "https://charge.lilalala.com",
		Groups: []string{"admins", "household"},
		Name:   same("evcc"),
		Desc: map[string]string{"en": "Car charging: solar, plan or fast", "fr": "Recharge de la voiture\u00a0: solaire, planifiée ou rapide",
			"es": "Carga del auto: solar, programada o rápida"},
	},
	{
		// Plex access is granted on plex.tv, not by a Keycloak group.
		ID: "plex", URL: "https://app.plex.tv",
		Groups: []string{"admins", "household", "relatives", "friends"},
		Name:   same("Plex"),
		Desc: map[string]string{"en": "Films and series, on the TV too", "fr": "Films et séries, aussi sur la télévision",
			"es": "Películas y series, también en el televisor"},
	},
	{
		// Seerr signs in with the Plex account, not Keycloak: the Plex tile's
		// groups.
		ID: "seerr", URL: "https://wishlist.lilalala.com",
		Groups: []string{"admins", "household", "relatives", "friends"},
		Name:   same("Wishlist"),
		Desc: map[string]string{"en": "Request films and series", "fr": "Demander des films et des séries",
			"es": "Pedir películas y series"},
	},
}

// notTiles are the access.conf clients that are deliberately not tiles: the
// operator tools, the download apps and the portal itself. A new client fails
// catalogue_test.go until it is a tile or listed here.
var notTiles = []string{"argocd", "grafana-oauth", "theater-sso", "headlamp", "hubble", "syncthing", "portal"}

func same(name string) map[string]string {
	return map[string]string{"en": name, "fr": name, "es": name}
}

// tile is one rendered entry.
type tile struct {
	ID, Name, Desc, URL, Host string
}

// tilesFor returns the apps one of groups may open, in catalogue order.
func tilesFor(groups map[string]bool, l *locale) []tile {
	var out []tile
	for _, a := range apps {
		if !slices.ContainsFunc(a.Groups, func(g string) bool { return groups[g] }) {
			continue
		}
		host := a.URL
		if u, err := url.Parse(a.URL); err == nil {
			host = u.Host
		}
		out = append(out, tile{ID: a.ID, Name: a.Name[l.Code], Desc: a.Desc[l.Code], URL: a.URL, Host: host})
	}
	return out
}
