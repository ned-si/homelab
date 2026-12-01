package web

// catalogue holds every string of the page in one language, keyed by name.
type catalogue map[string]string

// locale is one language of the page, chosen by the Keycloak locale.
type locale struct {
	Code string // the catalogue: "fr", "es", "en"
	Tag  string // <html lang>
	T    catalogue
}

var (
	french  = &locale{Code: "fr", Tag: "fr-CH", T: catalogues["fr"]}
	spanish = &locale{Code: "es", Tag: "es", T: catalogues["es"]}
	english = &locale{Code: "en", Tag: "en-GB", T: catalogues["en"]}
)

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
	{key: "jellyfin", show: "jellyfin"},
	{key: "denied"},
	{key: "ask"},
}

// catalogues are the page's strings. English is the source. French: U+00A0
// before a colon and inside « », U+202F before ; ! ?, the typographic
// apostrophe, no em dash, as on the dashboard. The FAQ answers follow the
// realm: no reset link on the sign-in page, a 72-hour reset e-mail, the
// lockout after 10 failures (design, "FAQ").
var catalogues = map[string]catalogue{
	"en": {
		"title":             "Your apps",
		"title.notfound":    "Page not found",
		"nav.label":         "Portal",
		"hello.before":      "Hello, ",
		"hello.after":       ".",
		"hello.anon":        "Hello.",
		"tiles.none":        "No app is open to you yet. Ask the person who created your account.",
		"faq.heading":       "Questions",
		"faq.signin.q":      "Signing in",
		"faq.signin.a":      "One account opens every app on this page except Plex and Jellyfin. At your first sign-in, use the temporary password you were given; you then choose your own. The sign-in page has a language selector.",
		"faq.account.q":     "Changing your password or language",
		"faq.account.a":     "In ",
		"faq.account.link":  "your account",
		"faq.account.after": ": Account security, then Signing in, for the password; Personal info for the language. This page follows the language of your account.",
		"faq.forgot.q":      "Forgotten password",
		"faq.forgot.a":      "There is no reset link on the sign-in page. Ask for a reset e-mail; its link is valid for 72 hours. After 10 wrong passwords the account waits a minute before the next try, then longer.",
		"faq.plex.q":        "Plex on a TV",
		"faq.plex.a":        "Plex uses your own free plex.tv account, not this one: accept the invitation e-mail. On the TV, install Plex and choose Sign in; it shows a code to enter at ",
		"faq.plex.link":     "plex.tv/link",
		"faq.plex.after":    ", signed in to your plex.tv account.",
		"faq.jellyfin.q":    "Jellyfin",
		"faq.jellyfin.a":    "Jellyfin uses its own account, not this one, given to you by the person who created your account.",
		"faq.denied.q":      "“Access denied”",
		"faq.denied.a":      "You are signed in, but that app is not one of yours: only the apps on this page are open to you. Each such attempt counts as a wrong password for the lockout under Forgotten password.",
		"faq.ask.q":         "Who to ask",
		"faq.ask.a":         "The person who created your account.",
		"theme.light":       "Light theme",
		"theme.light.title": "Light theme, remembered with a cookie",
		"theme.dark":        "Dark theme",
		"theme.dark.title":  "Dark theme, remembered with a cookie",
		"notfound.before":   "This page does not exist. ",
		"notfound.link":     "Back to your apps",
		"notfound.after":    ".",
	},
	"fr": {
		"title":             "Tes applications",
		"title.notfound":    "Page introuvable",
		"nav.label":         "Portail",
		"hello.before":      "Bonjour, ",
		"hello.after":       ".",
		"hello.anon":        "Bonjour.",
		"tiles.none":        "Aucune application ne t’est encore ouverte. Demande à la personne qui a créé ton compte.",
		"faq.heading":       "Questions",
		"faq.signin.q":      "Se connecter",
		"faq.signin.a":      "Un seul compte ouvre toutes les applications de cette page, sauf Plex et Jellyfin. À ta première connexion, utilise le mot de passe temporaire reçu\u202f; tu choisis ensuite le tien. La page de connexion propose un choix de langue.",
		"faq.account.q":     "Changer de mot de passe ou de langue",
		"faq.account.a":     "Dans ",
		"faq.account.link":  "ton compte",
		"faq.account.after": "\u00a0: Sécurité du compte, puis Connexion, pour le mot de passe\u202f; Informations personnelles pour la langue. Cette page suit la langue de ton compte.",
		"faq.forgot.q":      "Mot de passe oublié",
		"faq.forgot.a":      "La page de connexion n’a pas de lien de réinitialisation. Demande un e-mail de réinitialisation\u202f; son lien est valable 72 heures. Après 10 mots de passe erronés, le compte attend une minute avant l’essai suivant, puis plus longtemps.",
		"faq.plex.q":        "Plex sur une télévision",
		"faq.plex.a":        "Plex utilise ton propre compte plex.tv gratuit, pas celui-ci\u00a0: accepte l’e-mail d’invitation. Sur la télévision, installe Plex et choisis Se connecter\u202f; un code s’affiche, à saisir sur ",
		"faq.plex.link":     "plex.tv/link",
		"faq.plex.after":    " depuis ton compte plex.tv.",
		"faq.jellyfin.q":    "Jellyfin",
		"faq.jellyfin.a":    "Jellyfin utilise son propre compte, pas celui-ci, que t’a donné la personne qui a créé ton compte.",
		"faq.denied.q":      "«\u00a0Accès refusé\u00a0»",
		"faq.denied.a":      "Ta connexion a réussi, mais cette application n’est pas l’une des tiennes\u00a0: seules les applications de cette page te sont ouvertes. Chaque tentative de ce genre compte comme un mot de passe erroné pour le blocage décrit sous Mot de passe oublié.",
		"faq.ask.q":         "À qui demander",
		"faq.ask.a":         "À la personne qui a créé ton compte.",
		"theme.light":       "Thème clair",
		"theme.light.title": "Thème clair, mémorisé dans un cookie",
		"theme.dark":        "Thème sombre",
		"theme.dark.title":  "Thème sombre, mémorisé dans un cookie",
		"notfound.before":   "Cette page n’existe pas. ",
		"notfound.link":     "Retour à tes applications",
		"notfound.after":    ".",
	},
	"es": {
		"title":             "Tus aplicaciones",
		"title.notfound":    "Página no encontrada",
		"nav.label":         "Portal",
		"hello.before":      "Hola, ",
		"hello.after":       ".",
		"hello.anon":        "Hola.",
		"tiles.none":        "Todavía no tienes ninguna aplicación abierta. Pregunta a la persona que creó tu cuenta.",
		"faq.heading":       "Preguntas",
		"faq.signin.q":      "Iniciar sesión",
		"faq.signin.a":      "Una sola cuenta abre todas las aplicaciones de esta página, excepto Plex y Jellyfin. La primera vez, usa la contraseña temporal que te dieron; luego eliges la tuya. La página de inicio de sesión tiene un selector de idioma.",
		"faq.account.q":     "Cambiar tu contraseña o idioma",
		"faq.account.a":     "En ",
		"faq.account.link":  "tu cuenta",
		"faq.account.after": ": Seguridad de la cuenta y luego Inicio de sesión, para la contraseña; Información personal para el idioma. Esta página sigue el idioma de tu cuenta.",
		"faq.forgot.q":      "Contraseña olvidada",
		"faq.forgot.a":      "La página de inicio de sesión no tiene un enlace para restablecer la contraseña. Pide un correo de restablecimiento; su enlace vale durante 72 horas. Después de 10 contraseñas incorrectas, la cuenta espera un minuto antes del siguiente intento, y luego más tiempo.",
		"faq.plex.q":        "Plex en el televisor",
		"faq.plex.a":        "Plex usa tu propia cuenta gratuita de plex.tv, no esta: acepta el correo de invitación. En el televisor, instala Plex y elige Iniciar sesión; aparece un código que debes ingresar en ",
		"faq.plex.link":     "plex.tv/link",
		"faq.plex.after":    " con tu cuenta de plex.tv.",
		"faq.jellyfin.q":    "Jellyfin",
		"faq.jellyfin.a":    "Jellyfin usa su propia cuenta, no esta, que te dio la persona que creó tu cuenta.",
		"faq.denied.q":      "“Acceso denegado”",
		"faq.denied.a":      "Iniciaste sesión, pero esa aplicación no es una de las tuyas: solo las aplicaciones de esta página están abiertas para ti. Cada intento así cuenta como una contraseña incorrecta para el bloqueo descrito en Contraseña olvidada.",
		"faq.ask.q":         "A quién preguntar",
		"faq.ask.a":         "A la persona que creó tu cuenta.",
		"theme.light":       "Tema claro",
		"theme.light.title": "Tema claro, guardado en una cookie",
		"theme.dark":        "Tema oscuro",
		"theme.dark.title":  "Tema oscuro, guardado en una cookie",
		"notfound.before":   "Esta página no existe. ",
		"notfound.link":     "Volver a tus aplicaciones",
		"notfound.after":    ".",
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

	Name  string
	Tiles []tile
	FAQ   []faqItem
}

// faqItem is one rendered question.
type faqItem struct {
	Q, A, Href, Link, After string
}

// frame is the page frame in l, titled by the catalogue's key.
func (s *Server) frame(l *locale, title string) pageData {
	return pageData{Lang: l.Tag, Title: l.T[title], T: l.T, CSS: s.cssPath, CSSIntegrity: s.cssIntegrity}
}

// view is the portal page for id: its tiles, then the FAQ entries that
// apply to them.
func (s *Server) view(id identity) pageData {
	l := id.locale
	d := s.frame(l, "title")
	d.Name = id.name
	d.Tiles = tilesFor(id.groups, l)
	shown := map[string]bool{}
	for _, t := range d.Tiles {
		shown[t.ID] = true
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
