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

// faq is the fixed list under the tiles (design, "FAQ"). The app entries
// say only what each app's login supports today (design, "The apps outside
// the browser").
var faq = []faqEntry{
	{key: "signin"},
	{key: "account", href: "https://auth.lilalala.com/realms/homelab/account/"},
	{key: "forgot"},
	{key: "immich", show: "immich"},
	{key: "mealie", show: "mealie"},
	{key: "audiobookshelf", show: "audiobookshelf"},
	{key: "calibre-web", show: "calibre-web"},
	{key: "paperless", show: "paperless"},
	{key: "home-assistant", show: "home-assistant"},
	{key: "plex", href: "https://plex.tv/link", show: "plex"},
	{key: "denied"},
	{key: "ask"},
}

// householdGroup gets the how.<ID>.household line where an app shares
// differently with the household (Mealie's meal plans, Paperless's papers).
const householdGroup = "household"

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
		"faq.immich.q":                "Immich on a phone",
		"faq.immich.a":                "Install the Immich app (App Store or Google Play). For the server address, enter https://media.lilalala.com, then choose “Login with OAuth” and sign in with this account. The app backs up your phone’s photos only once you turn backup on.",
		"faq.mealie.q":                "Mealie on a phone",
		"faq.mealie.a":                "There is no app to install: open https://cook.lilalala.com in the phone’s browser and sign in. To keep it on the home screen, choose Share, then Add to Home Screen (iPhone), or the browser menu, then Add to Home screen (Android).",
		"faq.audiobookshelf.q":        "Audiobookshelf on a phone",
		"faq.audiobookshelf.a":        "On Android, install Audiobookshelf from Google Play. For the server address, enter https://audiobooks.lilalala.com, then choose “Login with Keycloak”. On an iPhone, the official app is a closed beta that is full: listen in the browser at https://audiobooks.lilalala.com. Other iPhone apps cannot sign in with this account yet.",
		"faq.calibre-web.q":           "Calibre-Web on a phone or e-reader",
		"faq.calibre-web.a":           "Reading apps that connect to a library (OPDS, KOReader, Kobo sync) do not work with this account. Open https://ebooks.lilalala.com in the device’s browser: read the book there, or download it and open it in your reading app.",
		"faq.paperless.q":             "Paperless on a phone",
		"faq.paperless.a":             "The Paperless apps cannot sign in with this account. Open https://archive.lilalala.com in the phone’s browser: you can search, read and upload documents there, photos too.",
		"faq.home-assistant.q":        "Home Assistant on a phone",
		"faq.home-assistant.a":        "Install the Home Assistant app (App Store or Google Play) and enter https://home.lilalala.com as the server. The app shows a 6-digit code and an address ending in /auth/oidc/device: open that address in a browser, on a computer or on this phone with the app left open, sign in, check that the code matches and confirm. The app then signs in by itself.",
		"faq.plex.q":                  "Plex on a TV or phone",
		"faq.plex.a":                  "Plex uses your own free plex.tv account, not this one: accept the invitation e-mail. On a phone or tablet, install Plex and sign in with that account. On the TV, install Plex and choose Sign in; it shows a code to enter at ",
		"faq.plex.link":               "plex.tv/link",
		"faq.plex.after":              ", signed in to your plex.tv account.",
		"faq.denied.q":                "“Access denied”",
		"faq.denied.a":                "You are signed in, but that app is not one of yours: only the apps on this page are open to you. Each such attempt counts as a wrong password for the lockout under Forgotten password.",
		"faq.ask.q":                   "Who to ask",
		"faq.ask.a":                   "The person who created your account.",
		"how.heading":                 "How it works",
		"how.intro":                   "What is yours and what is shared, app by app.",
		"how.immich":                  "Your photos and videos are yours alone. You share an album, or your whole library with another person, only if you choose to.",
		"how.mealie":                  "The recipes are shared with everyone, and you can add your own. Favourites and ratings are yours. Meal plans and shopping lists are shared with the other relatives and friends, not with the household.",
		"how.mealie.household":        "The recipes are shared with everyone. Favourites and ratings are yours. Meal plans and shopping lists belong to the household: relatives and friends do not see them.",
		"how.audiobookshelf":          "The audiobooks are shared. Your listening progress, bookmarks and playlists are yours.",
		"how.calibre-web":             "One library for everyone, to read or download. Your read status, shelves and reading position are yours.",
		"how.paperless":               "What you upload is visible only to you. You can share a document with someone if you want.",
		"how.paperless.household":     "What you upload is visible only to you unless you share it. The household’s shared papers can be read by the household, except those tagged “private”.",
		"how.home-assistant":          "For the household only. Dashboards, devices and automations are shared by everyone at home; your profile settings are yours.",
		"how.plex":                    "The films and series are shared with everyone invited. Your watch history and watchlist are yours.",
		"how.seerr":                   "What you request is added to Plex for everyone once it arrives.",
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
		"faq.immich.q":                "Immich sur un téléphone",
		"faq.immich.a":                "Installe l’application Immich (App Store ou Google Play). Comme adresse du serveur, saisis https://media.lilalala.com, puis choisis «\u00a0Login with OAuth\u00a0» et connecte-toi avec ce compte. L’application ne sauvegarde les photos du téléphone qu’une fois la sauvegarde activée.",
		"faq.mealie.q":                "Mealie sur un téléphone",
		"faq.mealie.a":                "Il n’y a pas d’application à installer\u00a0: ouvre https://cook.lilalala.com dans le navigateur du téléphone et connecte-toi. Pour le garder sur l’écran d’accueil, choisis Partager, puis Sur l’écran d’accueil (iPhone), ou le menu du navigateur, puis Ajouter à l’écran d’accueil (Android).",
		"faq.audiobookshelf.q":        "Audiobookshelf sur un téléphone",
		"faq.audiobookshelf.a":        "Sur Android, installe Audiobookshelf depuis Google Play. Comme adresse du serveur, saisis https://audiobooks.lilalala.com, puis choisis «\u00a0Login with Keycloak\u00a0». Sur iPhone, l’application officielle est une bêta fermée et complète\u00a0: écoute dans le navigateur, sur https://audiobooks.lilalala.com. Les autres applications iPhone ne peuvent pas encore se connecter avec ce compte.",
		"faq.calibre-web.q":           "Calibre-Web sur un téléphone ou une liseuse",
		"faq.calibre-web.a":           "Les applications de lecture qui se connectent à une bibliothèque (OPDS, KOReader, synchronisation Kobo) ne fonctionnent pas avec ce compte. Ouvre https://ebooks.lilalala.com dans le navigateur du téléphone ou de la liseuse\u00a0: lis-y le livre, ou télécharge-le et ouvre-le dans ton application de lecture.",
		"faq.paperless.q":             "Paperless sur un téléphone",
		"faq.paperless.a":             "Les applications Paperless ne peuvent pas se connecter avec ce compte. Ouvre https://archive.lilalala.com dans le navigateur du téléphone\u00a0: tu peux y chercher, lire et ajouter des documents, des photos aussi.",
		"faq.home-assistant.q":        "Home Assistant sur un téléphone",
		"faq.home-assistant.a":        "Installe l’application Home Assistant (App Store ou Google Play) et saisis https://home.lilalala.com comme serveur. L’application affiche un code à 6 chiffres et une adresse qui finit par /auth/oidc/device\u00a0: ouvre cette adresse dans un navigateur, sur un ordinateur ou sur ce téléphone en laissant l’application ouverte, connecte-toi, vérifie que le code correspond et confirme. L’application se connecte ensuite toute seule.",
		"faq.plex.q":                  "Plex sur une télévision ou un téléphone",
		"faq.plex.a":                  "Plex utilise ton propre compte plex.tv gratuit, pas celui-ci\u00a0: accepte l’e-mail d’invitation. Sur un téléphone ou une tablette, installe Plex et connecte-toi avec ce compte. Sur la télévision, installe Plex et choisis Se connecter\u202f; un code s’affiche, à saisir sur ",
		"faq.plex.link":               "plex.tv/link",
		"faq.plex.after":              " depuis ton compte plex.tv.",
		"faq.denied.q":                "«\u00a0Accès refusé\u00a0»",
		"faq.denied.a":                "Ta connexion a réussi, mais cette application n’est pas l’une des tiennes\u00a0: seules les applications de cette page te sont ouvertes. Chaque tentative de ce genre compte comme un mot de passe erroné pour le blocage décrit sous Mot de passe oublié.",
		"faq.ask.q":                   "À qui demander",
		"faq.ask.a":                   "À la personne qui a créé ton compte.",
		"how.heading":                 "Comment ça marche",
		"how.intro":                   "Ce qui est à toi et ce qui est partagé, application par application.",
		"how.immich":                  "Tes photos et tes vidéos ne sont qu’à toi. Tu partages un album, ou toute ta photothèque avec une autre personne, seulement si tu le choisis.",
		"how.mealie":                  "Les recettes sont partagées avec tout le monde, et tu peux ajouter les tiennes. Tes favoris et tes notes sont à toi. Les menus et les listes de courses sont partagés avec les autres proches et amis, pas avec le foyer.",
		"how.mealie.household":        "Les recettes sont partagées avec tout le monde. Tes favoris et tes notes sont à toi. Les menus et les listes de courses appartiennent au foyer\u00a0: les proches et les amis ne les voient pas.",
		"how.audiobookshelf":          "Les livres audio sont partagés. Ta progression d’écoute, tes signets et tes listes de lecture sont à toi.",
		"how.calibre-web":             "Une seule bibliothèque pour tout le monde, à lire ou à télécharger. Ce que tu as lu, tes étagères et ta page en cours sont à toi.",
		"how.paperless":               "Ce que tu ajoutes n’est visible que par toi. Tu peux partager un document avec quelqu’un si tu le souhaites.",
		"how.paperless.household":     "Ce que tu ajoutes n’est visible que par toi, sauf si tu le partages. Les papiers partagés du foyer sont lisibles par le foyer, sauf ceux qui portent l’étiquette «\u00a0private\u00a0».",
		"how.home-assistant":          "Pour le foyer uniquement. Les tableaux de bord, les appareils et les automatisations sont communs à toute la maison\u202f; les réglages de ton profil sont à toi.",
		"how.plex":                    "Les films et les séries sont partagés avec toutes les personnes invitées. Ce que tu as regardé et ta liste à regarder sont à toi.",
		"how.seerr":                   "Les films et les séries que tu souhaites sont ajoutés à Plex pour tout le monde dès leur arrivée.",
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
		"faq.immich.q":                "Immich en el teléfono",
		"faq.immich.a":                "Instala la app Immich (App Store o Google Play). Como dirección del servidor, ingresa https://media.lilalala.com, luego elige “Login with OAuth” e inicia sesión con esta cuenta. La app solo hace copia de seguridad de las fotos del teléfono cuando la activas.",
		"faq.mealie.q":                "Mealie en el teléfono",
		"faq.mealie.a":                "No hay ninguna app que instalar: abre https://cook.lilalala.com en el navegador del teléfono e inicia sesión. Para tenerla en la pantalla de inicio, elige Compartir y luego Agregar a pantalla de inicio (iPhone), o el menú del navegador y luego Agregar a la pantalla principal (Android).",
		"faq.audiobookshelf.q":        "Audiobookshelf en el teléfono",
		"faq.audiobookshelf.a":        "En Android, instala Audiobookshelf desde Google Play. Como dirección del servidor, ingresa https://audiobooks.lilalala.com y luego elige “Login with Keycloak”. En iPhone, la app oficial es una beta cerrada que ya está llena: escucha en el navegador, en https://audiobooks.lilalala.com. Las demás apps de iPhone todavía no pueden iniciar sesión con esta cuenta.",
		"faq.calibre-web.q":           "Calibre-Web en el teléfono o un lector electrónico",
		"faq.calibre-web.a":           "Las apps de lectura que se conectan a una biblioteca (OPDS, KOReader, sincronización con Kobo) no funcionan con esta cuenta. Abre https://ebooks.lilalala.com en el navegador del dispositivo: lee el libro ahí, o descárgalo y ábrelo en tu app de lectura.",
		"faq.paperless.q":             "Paperless en el teléfono",
		"faq.paperless.a":             "Las apps de Paperless no pueden iniciar sesión con esta cuenta. Abre https://archive.lilalala.com en el navegador del teléfono: ahí puedes buscar, leer y subir documentos, también fotos.",
		"faq.home-assistant.q":        "Home Assistant en el teléfono",
		"faq.home-assistant.a":        "Instala la app Home Assistant (App Store o Google Play) e ingresa https://home.lilalala.com como servidor. La app muestra un código de 6 dígitos y una dirección que termina en /auth/oidc/device: abre esa dirección en un navegador, en una computadora o en este teléfono dejando la app abierta, inicia sesión, comprueba que el código coincide y confirma. Luego la app inicia sesión sola.",
		"faq.plex.q":                  "Plex en el televisor o el teléfono",
		"faq.plex.a":                  "Plex usa tu propia cuenta gratuita de plex.tv, no esta: acepta el correo de invitación. En un teléfono o una tableta, instala Plex e inicia sesión con esa cuenta. En el televisor, instala Plex y elige Iniciar sesión; aparece un código que debes ingresar en ",
		"faq.plex.link":               "plex.tv/link",
		"faq.plex.after":              " con tu cuenta de plex.tv.",
		"faq.denied.q":                "“Acceso denegado”",
		"faq.denied.a":                "Iniciaste sesión, pero esa aplicación no es una de las tuyas: solo las aplicaciones de esta página están abiertas para ti. Cada intento así cuenta como una contraseña incorrecta para el bloqueo descrito en Contraseña olvidada.",
		"faq.ask.q":                   "A quién preguntar",
		"faq.ask.a":                   "A la persona que creó tu cuenta.",
		"how.heading":                 "Cómo funciona",
		"how.intro":                   "Lo que es tuyo y lo que es de todos, aplicación por aplicación.",
		"how.immich":                  "Tus fotos y videos son solo tuyos. Compartes un álbum, o toda tu biblioteca con otra persona, solo si tú lo decides.",
		"how.mealie":                  "Las recetas se comparten con todos y puedes agregar las tuyas. Tus favoritos y calificaciones son tuyos. Los menús y las listas de compras se comparten con los demás familiares y amigos, no con el hogar.",
		"how.mealie.household":        "Las recetas se comparten con todos. Tus favoritos y calificaciones son tuyos. Los menús y las listas de compras son del hogar: los familiares y amigos no los ven.",
		"how.audiobookshelf":          "Los audiolibros se comparten. Tu progreso de escucha, tus marcadores y tus listas de reproducción son tuyos.",
		"how.calibre-web":             "Una sola biblioteca para todos, para leer o descargar. Lo que ya leíste, tus estantes y tu página actual son tuyos.",
		"how.paperless":               "Lo que subes solo lo ves tú. Puedes compartir un documento con alguien si quieres.",
		"how.paperless.household":     "Lo que subes solo lo ves tú, salvo que lo compartas. Los papeles compartidos del hogar los puede leer el hogar, salvo los que llevan la etiqueta “private”.",
		"how.home-assistant":          "Solo para el hogar. Los paneles, los dispositivos y las automatizaciones son de toda la casa; los ajustes de tu perfil son tuyos.",
		"how.plex":                    "Las películas y series se comparten con todas las personas invitadas. Lo que ya viste y tu lista para ver son tuyos.",
		"how.seerr":                   "Lo que pides se agrega a Plex para todos en cuanto llega.",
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
	How   []howItem
	FAQ   []faqItem
}

// howItem is one app's line of "How it works": what is personal and what
// is shared.
type howItem struct {
	Name, Text string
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
	for _, t := range d.Tiles {
		k := "how." + t.ID
		if id.groups[householdGroup] && l.T[k+"."+householdGroup] != "" {
			k += "." + householdGroup
		}
		d.How = append(d.How, howItem{Name: t.Name, Text: l.T[k]})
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
