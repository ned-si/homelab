package web

// catalogue holds every string of the page in one language, keyed by name.
type catalogue map[string]string

// locale is one language of the page, chosen by the path.
type locale struct {
	Code string // the catalogue: "fr", "es", "en"
	Tag  string // <html lang>
	Path string // the page: "/", "/fr/", "/es/"
	Sep  string // the thousands separator
	T    catalogue
}

var (
	french  = &locale{Code: "fr", Tag: "fr-CH", Path: "/fr/", Sep: "\u202f", T: catalogues["fr"]}
	spanish = &locale{Code: "es", Tag: "es", Path: "/es/", Sep: "\u202f", T: catalogues["es"]}
	english = &locale{Code: "en", Tag: "en-GB", Path: "/", Sep: ",", T: catalogues["en"]}
)

// locales are the languages by code, for the lang cookie and the Keycloak
// locale.
var locales = map[string]*locale{"en": english, "fr": french, "es": spanish}

// origin is the portal's address, for the alternate links.
const origin = "https://lilalala.com"

// langLink is one of the EN, FR, ES links at the top, named in its own
// language.
type langLink struct {
	Code, Tag, Label, Name, Path string
	Current                      bool
}

// URL is the page's absolute address, for the alternate links.
func (l langLink) URL() string { return origin + l.Path }

// langLinks are the language links in page order.
var langLinks = []langLink{
	{Code: "en", Tag: "en", Label: "EN", Name: "English", Path: "/"},
	{Code: "fr", Tag: "fr", Label: "FR", Name: "Français", Path: "/fr/"},
	{Code: "es", Tag: "es", Label: "ES", Name: "Español", Path: "/es/"},
}

// faqEntry is one question. Its answer is faq.<key>.a, then, with href, a
// link with the text faq.<key>.link and faq.<key>.after.
type faqEntry struct {
	key  string
	href string
	show string // the app ID whose tile it follows; "" for always
}

// faq is the fixed list under the tiles (design, "FAQ").
var faq = []faqEntry{
	{key: "signin"},
	{key: "account", href: "https://auth.lilalala.com/realms/homelab/account/"},
	{key: "forgot"},
	{key: "plex", href: "https://plex.tv/link", show: "plex"},
	{key: "denied"},
	{key: "ask"},
}

// catalogues are the page's strings. English is the source. French: U+00A0
// before a colon and inside « », U+202F before ; ! ?, the typographic
// apostrophe, no em dash, as on the dashboard. The FAQ answers follow the
// realm: the "Forgot password?" link on the sign-in page, the lockout after
// 10 failures (design, "FAQ").
var catalogues = map[string]catalogue{
	"en": {
		"title":                       "Your apps",
		"title.notfound":              "Page not found",
		"nav.label":                   "Portal",
		"hello.before":                "Hello, ",
		"hello.after":                 ".",
		"hello.anon":                  "Hello.",
		"tiles.none":                  "No app is open to you yet. Ask the person who created your account.",
		"tiles.note":                  "When an app offers both its own sign-in and a Keycloak button, choose Keycloak: it is the account you used here, so one account opens every app. Plex and Wishlist are the exceptions: they use your Plex account.",
		"lang.label":                  "Language",
		"faq.heading":                 "Questions",
		"faq.signin.q":                "Signing in",
		"faq.signin.a":                "One account opens every app on this page except Plex and Wishlist, which use your Plex account. At your first sign-in, use the temporary password you were given; you then choose your own. The sign-in page has a language selector.",
		"faq.account.q":               "Changing your password or language",
		"faq.account.a":               "In ",
		"faq.account.link":            "your account",
		"faq.account.after":           ": Account security, then Signing in, for the password; Personal info for the language of the sign-in page and the e-mails. This page has its own choice: EN, FR, ES at the top.",
		"faq.forgot.q":                "Forgotten password",
		"faq.forgot.a":                "On the sign-in page, choose “Forgot Password?” and enter your e-mail address: you receive a link to choose a new password. Use it soon, it is valid for a short time only. After 10 wrong passwords the account waits a minute before the next try, then longer.",
		"faq.plex.q":                  "Plex on a TV",
		"faq.plex.a":                  "Plex uses your own free plex.tv account, not this one: accept the invitation e-mail. On the TV, install Plex and choose Sign in; it shows a code to enter at ",
		"faq.plex.link":               "plex.tv/link",
		"faq.plex.after":              ", signed in to your plex.tv account.",
		"faq.denied.q":                "“Access denied”",
		"faq.denied.a":                "You are signed in, but that app is not one of yours: only the apps on this page are open to you. Each such attempt counts as a wrong password for the lockout under Forgotten password.",
		"faq.ask.q":                   "Who to ask",
		"faq.ask.a":                   "The person who created your account.",
		"theme.light":                 "Light theme",
		"theme.light.title":           "Light theme, remembered with a cookie",
		"theme.dark":                  "Dark theme",
		"theme.dark.title":            "Dark theme, remembered with a cookie",
		"notfound.before":             "This page does not exist. ",
		"notfound.link":               "Back to your apps",
		"notfound.after":              ".",
		"stats.heading":               "What’s available",
		"stats.films.one":             "film",
		"stats.films.other":           "films",
		"stats.series.one":            "series",
		"stats.series.other":          "series",
		"stats.episodes.one":          "episode",
		"stats.episodes.other":        "episodes",
		"stats.ebooks.one":            "e-book",
		"stats.ebooks.other":          "e-books",
		"stats.audiobooks.one":        "audiobook",
		"stats.audiobooks.other":      "audiobooks",
		"stats.audiobook_hours.one":   "hour of listening",
		"stats.audiobook_hours.other": "hours of listening",
		"stats.photos.one":            "photo",
		"stats.photos.other":          "photos",
		"stats.videos.one":            "video",
		"stats.videos.other":          "videos",
	},
	"fr": {
		"title":                       "Tes applications",
		"title.notfound":              "Page introuvable",
		"nav.label":                   "Portail",
		"hello.before":                "Bonjour, ",
		"hello.after":                 ".",
		"hello.anon":                  "Bonjour.",
		"tiles.none":                  "Aucune application ne t’est encore ouverte. Demande à la personne qui a créé ton compte.",
		"tiles.note":                  "Quand une application propose sa propre connexion et un bouton Keycloak, choisis Keycloak\u00a0: c’est le compte utilisé ici, et un seul compte ouvre ainsi toutes les applications. Plex et Wishlist font exception\u00a0: ils utilisent ton compte Plex.",
		"lang.label":                  "Langue",
		"faq.heading":                 "Questions",
		"faq.signin.q":                "Se connecter",
		"faq.signin.a":                "Un seul compte ouvre toutes les applications de cette page, sauf Plex et Wishlist, qui utilisent ton compte Plex. À ta première connexion, utilise le mot de passe temporaire reçu\u202f; tu choisis ensuite le tien. La page de connexion propose un choix de langue.",
		"faq.account.q":               "Changer de mot de passe ou de langue",
		"faq.account.a":               "Dans ",
		"faq.account.link":            "ton compte",
		"faq.account.after":           "\u00a0: Sécurité du compte, puis Connexion, pour le mot de passe\u202f; Informations personnelles pour la langue de la page de connexion et des e-mails. Cette page a son propre choix\u00a0: EN, FR, ES en haut.",
		"faq.forgot.q":                "Mot de passe oublié",
		"faq.forgot.a":                "Sur la page de connexion, choisis «\u00a0Mot de passe oublié\u202f?\u00a0» et saisis ton adresse e-mail\u00a0: tu reçois un lien pour choisir un nouveau mot de passe. Utilise-le vite, il n’est valable que peu de temps. Après 10 mots de passe erronés, le compte attend une minute avant l’essai suivant, puis plus longtemps.",
		"faq.plex.q":                  "Plex sur une télévision",
		"faq.plex.a":                  "Plex utilise ton propre compte plex.tv gratuit, pas celui-ci\u00a0: accepte l’e-mail d’invitation. Sur la télévision, installe Plex et choisis Se connecter\u202f; un code s’affiche, à saisir sur ",
		"faq.plex.link":               "plex.tv/link",
		"faq.plex.after":              " depuis ton compte plex.tv.",
		"faq.denied.q":                "«\u00a0Accès refusé\u00a0»",
		"faq.denied.a":                "Ta connexion a réussi, mais cette application n’est pas l’une des tiennes\u00a0: seules les applications de cette page te sont ouvertes. Chaque tentative de ce genre compte comme un mot de passe erroné pour le blocage décrit sous Mot de passe oublié.",
		"faq.ask.q":                   "À qui demander",
		"faq.ask.a":                   "À la personne qui a créé ton compte.",
		"theme.light":                 "Thème clair",
		"theme.light.title":           "Thème clair, mémorisé dans un cookie",
		"theme.dark":                  "Thème sombre",
		"theme.dark.title":            "Thème sombre, mémorisé dans un cookie",
		"notfound.before":             "Cette page n’existe pas. ",
		"notfound.link":               "Retour à tes applications",
		"notfound.after":              ".",
		"stats.heading":               "Ce qui est disponible",
		"stats.films.one":             "film",
		"stats.films.other":           "films",
		"stats.series.one":            "série",
		"stats.series.other":          "séries",
		"stats.episodes.one":          "épisode",
		"stats.episodes.other":        "épisodes",
		"stats.ebooks.one":            "livre numérique",
		"stats.ebooks.other":          "livres numériques",
		"stats.audiobooks.one":        "livre audio",
		"stats.audiobooks.other":      "livres audio",
		"stats.audiobook_hours.one":   "heure d’écoute",
		"stats.audiobook_hours.other": "heures d’écoute",
		"stats.photos.one":            "photo",
		"stats.photos.other":          "photos",
		"stats.videos.one":            "vidéo",
		"stats.videos.other":          "vidéos",
	},
	"es": {
		"title":                       "Tus aplicaciones",
		"title.notfound":              "Página no encontrada",
		"nav.label":                   "Portal",
		"hello.before":                "Hola, ",
		"hello.after":                 ".",
		"hello.anon":                  "Hola.",
		"tiles.none":                  "Todavía no tienes ninguna aplicación abierta. Pregunta a la persona que creó tu cuenta.",
		"tiles.note":                  "Cuando una aplicación ofrece su propio inicio de sesión y un botón de Keycloak, elige Keycloak: es la cuenta que usaste aquí, así una sola cuenta abre todas las aplicaciones. Plex y Wishlist son la excepción: usan tu cuenta de Plex.",
		"lang.label":                  "Idioma",
		"faq.heading":                 "Preguntas",
		"faq.signin.q":                "Iniciar sesión",
		"faq.signin.a":                "Una sola cuenta abre todas las aplicaciones de esta página, excepto Plex y Wishlist, que usan tu cuenta de Plex. La primera vez, usa la contraseña temporal que te dieron; luego eliges la tuya. La página de inicio de sesión tiene un selector de idioma.",
		"faq.account.q":               "Cambiar tu contraseña o idioma",
		"faq.account.a":               "En ",
		"faq.account.link":            "tu cuenta",
		"faq.account.after":           ": Seguridad de la cuenta y luego Inicio de sesión, para la contraseña; Información personal para el idioma de la página de inicio de sesión y de los correos. Esta página tiene su propia elección: EN, FR, ES arriba.",
		"faq.forgot.q":                "Contraseña olvidada",
		"faq.forgot.a":                "En la página de inicio de sesión, elige “¿Has olvidado tu contraseña?” y escribe tu correo electrónico: recibes un enlace para elegir una contraseña nueva. Úsalo pronto, solo vale por poco tiempo. Después de 10 contraseñas incorrectas, la cuenta espera un minuto antes del siguiente intento, y luego más tiempo.",
		"faq.plex.q":                  "Plex en el televisor",
		"faq.plex.a":                  "Plex usa tu propia cuenta gratuita de plex.tv, no esta: acepta el correo de invitación. En el televisor, instala Plex y elige Iniciar sesión; aparece un código que debes ingresar en ",
		"faq.plex.link":               "plex.tv/link",
		"faq.plex.after":              " con tu cuenta de plex.tv.",
		"faq.denied.q":                "“Acceso denegado”",
		"faq.denied.a":                "Iniciaste sesión, pero esa aplicación no es una de las tuyas: solo las aplicaciones de esta página están abiertas para ti. Cada intento así cuenta como una contraseña incorrecta para el bloqueo descrito en Contraseña olvidada.",
		"faq.ask.q":                   "A quién preguntar",
		"faq.ask.a":                   "A la persona que creó tu cuenta.",
		"theme.light":                 "Tema claro",
		"theme.light.title":           "Tema claro, guardado en una cookie",
		"theme.dark":                  "Tema oscuro",
		"theme.dark.title":            "Tema oscuro, guardado en una cookie",
		"notfound.before":             "Esta página no existe. ",
		"notfound.link":               "Volver a tus aplicaciones",
		"notfound.after":              ".",
		"stats.heading":               "Lo que hay disponible",
		"stats.films.one":             "película",
		"stats.films.other":           "películas",
		"stats.series.one":            "serie",
		"stats.series.other":          "series",
		"stats.episodes.one":          "episodio",
		"stats.episodes.other":        "episodios",
		"stats.ebooks.one":            "libro electrónico",
		"stats.ebooks.other":          "libros electrónicos",
		"stats.audiobooks.one":        "audiolibro",
		"stats.audiobooks.other":      "audiolibros",
		"stats.audiobook_hours.one":   "hora de escucha",
		"stats.audiobook_hours.other": "horas de escucha",
		"stats.photos.one":            "foto",
		"stats.photos.other":          "fotos",
		"stats.videos.one":            "video",
		"stats.videos.other":          "videos",
	},
}

// pageData is what the templates render.
type pageData struct {
	Lang         string // <html lang>
	Title        string
	T            catalogue
	CSS          string
	CSSIntegrity string
	NotFound     bool
	Home         string // this language's page

	Langs []langLink

	Name  string
	Tiles []tile
	Stats []statItem
	FAQ   []faqItem
}

// faqItem is one rendered question.
type faqItem struct {
	Q, A, Href, Link, After string
}

// frame is the page frame in l, titled by the catalogue's key.
func (s *Server) frame(l *locale, title string) pageData {
	d := pageData{Lang: l.Tag, Title: l.T[title], T: l.T, CSS: s.cssPath, CSSIntegrity: s.cssIntegrity, Home: l.Path}
	for _, ll := range langLinks {
		ll.Current = ll.Code == l.Code
		d.Langs = append(d.Langs, ll)
	}
	return d
}

// view is the portal page for id in l: its tiles, the library figures and
// the FAQ entries that apply to them.
func (s *Server) view(id identity, l *locale) pageData {
	d := s.frame(l, "title")
	d.Name = id.name
	d.Tiles = tilesFor(id.groups, l)
	shown := map[string]bool{}
	for _, t := range d.Tiles {
		shown[t.ID] = true
	}
	if s.figures != nil {
		d.Stats = statsFor(shown, s.figures(), l)
	}
	for _, e := range faq {
		if e.show != "" && !shown[e.show] {
			continue
		}
		p := "faq." + e.key
		it := faqItem{Q: l.T[p+".q"], A: l.T[p+".a"]}
		if e.href != "" {
			it.Href, it.Link, it.After = e.href, l.T[p+".link"], l.T[p+".after"]
		}
		d.FAQ = append(d.FAQ, it)
	}
	return d
}
