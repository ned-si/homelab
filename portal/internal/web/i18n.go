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
}

// faq is the fixed list under "How it works", the same for everyone
// (docs/portal.md#faq). What is particular to an app is in its how.<ID> lines.
var faq = []faqEntry{
	{key: "signin"},
	{key: "account", href: "https://auth.lilalala.com/realms/homelab/account/"},
	{key: "forgot"},
	{key: "denied"},
	{key: "ask"},
}

// howLinks are the apps whose how.<ID>.apps line ends with a link, its text
// how.<ID>.apps.link, then how.<ID>.apps.after.
var howLinks = map[string]string{"plex": "https://app.plex.tv"}

// householdGroup gets the how.<ID>.household line where an app shares
// differently with the household (Mealie's meal plans, Paperless's papers).
const householdGroup = "household"

// catalogues are the page's strings. English is the source. French: U+00A0
// before a colon and inside « », U+202F before ; ! ?, the typographic
// apostrophe, no em dash, as on the dashboard. The FAQ answers follow the
// realm: the "Forgot password?" link on the sign-in page, the lockout after
// 10 failures (docs/portal.md#faq).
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
		"faq.denied.q":                "“Access denied”",
		"faq.denied.a":                "You are signed in, but that app is not one of yours: only the apps on this page are open to you. Each such attempt counts as a wrong password for the lockout under Forgotten password.",
		"faq.ask.q":                   "Who to ask",
		"faq.ask.a":                   "The person who created your account.",
		"how.heading":                 "How it works",
		"how.intro":                   "App by app: what is yours, what is shared, and how to use it outside the browser.",
		"how.immich":                  "Your photos and videos are yours alone. You share an album, or your whole library with another person, only if you choose to.",
		"how.immich.apps":             "On a phone, install the Immich app (App Store or Google Play). For the server address, enter https://media.lilalala.com, then choose “Login with OAuth” and sign in with this account. The app backs up your phone’s photos only once you turn backup on.",
		"how.mealie":                  "The recipes are shared with everyone, the ones you add too, but nobody else can edit yours. Favourites and ratings are yours; a recipe’s stars show everyone’s average. You can create your own meal plans and shopping lists: nobody else sees them.",
		"how.mealie.household":        "The recipes are shared with everyone, the ones you add too, and only the household can edit its own. Favourites and ratings are yours; a recipe’s stars show everyone’s average. Meal plans and shopping lists are shared with the household.",
		"how.mealie.apps":             "On a phone, there is no app to install: open https://cook.lilalala.com in the browser and sign in. To keep it on the home screen, choose Share, then Add to Home Screen (iPhone), or the browser menu, then Add to Home screen (Android).",
		"how.audiobookshelf":          "The audiobooks are shared. Your listening progress, bookmarks and playlists are yours.",
		"how.audiobookshelf.apps":     "On Android, install Audiobookshelf from Google Play. For the server address, enter https://audiobooks.lilalala.com, then choose “Login with Keycloak”. On an iPhone, the official app is a closed beta that is full: listen in the browser at https://audiobooks.lilalala.com. Other iPhone apps cannot sign in with this account yet.",
		"how.calibre-web":             "One library for everyone, to read or download. Your read status, shelves and reading position are yours.",
		"how.calibre-web.apps":        "Reading apps that connect to a library (OPDS, KOReader, Kobo sync) do not work with this account. On a phone or e-reader, open https://read.lilalala.com in the browser: read the book there, or download it and open it in your reading app.",
		"how.paperless":               "What you upload is visible only to you. You can share a document with someone if you want.",
		"how.paperless.household":     "The household’s papers, filed by the person who keeps them, are read by the whole household, except those tagged “private”. Anything else is visible only to the person who uploaded it, unless they share it.",
		"how.paperless.apps":          "The Paperless apps cannot sign in with this account. On a phone, open https://archive.lilalala.com in the browser: you can search, read and upload documents there, photos too.",
		"how.home-assistant":          "Dashboards, devices and automations are shared by everyone at home; your profile settings are yours.",
		"how.home-assistant.apps":     "On a phone, install the Home Assistant app (App Store or Google Play) and enter https://home.lilalala.com as the server. The app shows a 6-digit code and an address ending in /auth/oidc/device: open that address in a browser, on a computer or on this phone with the app left open, sign in, check that the code matches and confirm. The app then signs in by itself.",
		"how.evcc":                    "One car and one charger for the whole household: what you choose here applies to everyone. By default, in Smart mode, the car charges from the solar panels only. Fast also uses power from the grid, until the car is unplugged. A Plan charges the car to a chosen level by a chosen time.",
		"how.plex":                    "Two versions exist: the original language with subtitles in English, French or Spanish, or a French version for children’s films. You can use the same Plex account on all your devices, for the whole family at home. Outside the house, one account plays on at most 2 screens at the same time. Separate Plex profiles each need their own invitation.",
		"how.plex.apps":               "To watch, create a free Plex account, then tell me so I can add you to my server (sorry, it doesn’t work with Keycloak, not my fault). Then sign in with that Plex account in the Plex app or on ",
		"how.plex.apps.link":          "app.plex.tv",
		"how.plex.apps.after":         ".",
		"how.seerr":                   "To ask for new films or series on Plex, request them here. You sign in with your Plex account, not Keycloak.",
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
		"stats.anime.one":             "anime",
		"stats.anime.other":           "anime",
		"stats.anime_episodes.one":    "episode",
		"stats.anime_episodes.other":  "episodes",
		"stats.available.one":         "available to you",
		"stats.available.other":       "available to you",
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
		"faq.denied.q":                "«\u00a0Accès refusé\u00a0»",
		"faq.denied.a":                "Ta connexion a réussi, mais cette application n’est pas l’une des tiennes\u00a0: seules les applications de cette page te sont ouvertes. Chaque tentative de ce genre compte comme un mot de passe erroné pour le blocage décrit sous Mot de passe oublié.",
		"faq.ask.q":                   "À qui demander",
		"faq.ask.a":                   "À la personne qui a créé ton compte.",
		"how.heading":                 "Comment ça marche",
		"how.intro":                   "Application par application\u00a0: ce qui est à toi, ce qui est partagé, et comment l’utiliser hors du navigateur.",
		"how.immich":                  "Tes photos et tes vidéos ne sont qu’à toi. Tu partages un album, ou toute ta photothèque avec une autre personne, seulement si tu le choisis.",
		"how.immich.apps":             "Sur un téléphone, installe l’application Immich (App Store ou Google Play). Comme adresse du serveur, saisis https://media.lilalala.com, puis choisis «\u00a0Login with OAuth\u00a0» et connecte-toi avec ce compte. L’application ne sauvegarde les photos du téléphone qu’une fois la sauvegarde activée.",
		"how.mealie":                  "Les recettes sont partagées avec tout le monde, celles que tu ajoutes aussi, mais personne d’autre ne peut modifier les tiennes. Tes favoris et tes notes sont à toi\u202f; les étoiles d’une recette montrent la moyenne des notes de tout le monde. Tu peux créer tes propres menus et listes de courses\u00a0: personne d’autre ne les voit.",
		"how.mealie.household":        "Les recettes sont partagées avec tout le monde, celles que tu ajoutes aussi, et seul le foyer peut modifier les siennes. Tes favoris et tes notes sont à toi\u202f; les étoiles d’une recette montrent la moyenne des notes de tout le monde. Les menus et les listes de courses sont partagés avec le foyer.",
		"how.mealie.apps":             "Sur un téléphone, il n’y a pas d’application à installer\u00a0: ouvre https://cook.lilalala.com dans le navigateur et connecte-toi. Pour le garder sur l’écran d’accueil, choisis Partager, puis Sur l’écran d’accueil (iPhone), ou le menu du navigateur, puis Ajouter à l’écran d’accueil (Android).",
		"how.audiobookshelf":          "Les livres audio sont partagés. Ta progression d’écoute, tes signets et tes listes de lecture sont à toi.",
		"how.audiobookshelf.apps":     "Sur Android, installe Audiobookshelf depuis Google Play. Comme adresse du serveur, saisis https://audiobooks.lilalala.com, puis choisis «\u00a0Login with Keycloak\u00a0». Sur iPhone, l’application officielle est une bêta fermée et complète\u00a0: écoute dans le navigateur, sur https://audiobooks.lilalala.com. Les autres applications iPhone ne peuvent pas encore se connecter avec ce compte.",
		"how.calibre-web":             "Une seule bibliothèque pour tout le monde, à lire ou à télécharger. Ce que tu as lu, tes étagères et ta page en cours sont à toi.",
		"how.calibre-web.apps":        "Les applications de lecture qui se connectent à une bibliothèque (OPDS, KOReader, synchronisation Kobo) ne fonctionnent pas avec ce compte. Sur un téléphone ou une liseuse, ouvre https://read.lilalala.com dans le navigateur\u00a0: lis-y le livre, ou télécharge-le et ouvre-le dans ton application de lecture.",
		"how.paperless":               "Ce que tu ajoutes n’est visible que par toi. Tu peux partager un document avec quelqu’un si tu le souhaites.",
		"how.paperless.household":     "Les papiers du foyer, classés par la personne qui s’en occupe, sont lisibles par tout le foyer, sauf ceux qui portent l’étiquette «\u00a0private\u00a0». Le reste n’est visible que par la personne qui l’a ajouté, sauf si elle le partage.",
		"how.paperless.apps":          "Les applications Paperless ne peuvent pas se connecter avec ce compte. Sur un téléphone, ouvre https://archive.lilalala.com dans le navigateur\u00a0: tu peux y chercher, lire et ajouter des documents, des photos aussi.",
		"how.home-assistant":          "Les tableaux de bord, les appareils et les automatisations sont communs à toute la maison\u202f; les réglages de ton profil sont à toi.",
		"how.home-assistant.apps":     "Sur un téléphone, installe l’application Home Assistant (App Store ou Google Play) et saisis https://home.lilalala.com comme serveur. L’application affiche un code à 6 chiffres et une adresse qui finit par /auth/oidc/device\u00a0: ouvre cette adresse dans un navigateur, sur un ordinateur ou sur ce téléphone en laissant l’application ouverte, connecte-toi, vérifie que le code correspond et confirme. L’application se connecte ensuite toute seule.",
		"how.evcc":                    "Une seule voiture et une seule borne pour tout le foyer\u00a0: ce que tu choisis ici vaut pour tout le monde. Par défaut, en mode Intelligent, la voiture se recharge uniquement avec les panneaux solaires. Rapide prend aussi le courant du réseau, jusqu’à ce que la voiture soit débranchée. Une Planification recharge la voiture à un niveau choisi pour une heure choisie.",
		"how.plex":                    "Il existe deux versions\u00a0: la langue originale avec des sous-titres en anglais, en français ou en espagnol, ou une version française pour les films pour enfants. Tu peux utiliser le même compte Plex sur tous tes appareils, pour toute la famille à la maison. Hors de la maison, un compte lit sur 2 écrans au plus en même temps. Des profils Plex séparés ont chacun besoin de leur propre invitation.",
		"how.plex.apps":               "Pour regarder, crée un compte Plex gratuit, puis dis-le-moi pour que je t’ajoute à mon serveur (désolé, ça ne marche pas avec Keycloak, ce n’est pas ma faute). Connecte-toi ensuite avec ce compte Plex dans l’application Plex ou sur ",
		"how.plex.apps.link":          "app.plex.tv",
		"how.plex.apps.after":         ".",
		"how.seerr":                   "Pour demander de nouveaux films ou séries sur Plex, demande-les ici. La connexion se fait avec ton compte Plex, pas avec Keycloak.",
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
		"stats.anime.one":             "animé",
		"stats.anime.other":           "animés",
		"stats.anime_episodes.one":    "épisode",
		"stats.anime_episodes.other":  "épisodes",
		"stats.available.one":         "disponible pour toi",
		"stats.available.other":       "disponibles pour toi",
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
		"faq.denied.q":                "“Acceso denegado”",
		"faq.denied.a":                "Iniciaste sesión, pero esa aplicación no es una de las tuyas: solo las aplicaciones de esta página están abiertas para ti. Cada intento así cuenta como una contraseña incorrecta para el bloqueo descrito en Contraseña olvidada.",
		"faq.ask.q":                   "A quién preguntar",
		"faq.ask.a":                   "A la persona que creó tu cuenta.",
		"how.heading":                 "Cómo funciona",
		"how.intro":                   "Aplicación por aplicación: lo que es tuyo, lo que es de todos y cómo usarla fuera del navegador.",
		"how.immich":                  "Tus fotos y videos son solo tuyos. Compartes un álbum, o toda tu biblioteca con otra persona, solo si tú lo decides.",
		"how.immich.apps":             "En el teléfono, instala la app Immich (App Store o Google Play). Como dirección del servidor, ingresa https://media.lilalala.com, luego elige “Login with OAuth” e inicia sesión con esta cuenta. La app solo hace copia de seguridad de las fotos del teléfono cuando la activas.",
		"how.mealie":                  "Las recetas se comparten con todos, también las que agregas, pero nadie más puede editar las tuyas. Tus favoritos y calificaciones son tuyos; las estrellas de una receta muestran el promedio de todos. Puedes crear tus propios menús y listas de compras: nadie más los ve.",
		"how.mealie.household":        "Las recetas se comparten con todos, también las que agregas, y solo el hogar puede editar las suyas. Tus favoritos y calificaciones son tuyos; las estrellas de una receta muestran el promedio de todos. Los menús y las listas de compras se comparten con el hogar.",
		"how.mealie.apps":             "En el teléfono no hay ninguna app que instalar: abre https://cook.lilalala.com en el navegador e inicia sesión. Para tenerla en la pantalla de inicio, elige Compartir y luego Agregar a pantalla de inicio (iPhone), o el menú del navegador y luego Agregar a la pantalla principal (Android).",
		"how.audiobookshelf":          "Los audiolibros se comparten. Tu progreso de escucha, tus marcadores y tus listas de reproducción son tuyos.",
		"how.audiobookshelf.apps":     "En Android, instala Audiobookshelf desde Google Play. Como dirección del servidor, ingresa https://audiobooks.lilalala.com y luego elige “Login with Keycloak”. En iPhone, la app oficial es una beta cerrada que ya está llena: escucha en el navegador, en https://audiobooks.lilalala.com. Las demás apps de iPhone todavía no pueden iniciar sesión con esta cuenta.",
		"how.calibre-web":             "Una sola biblioteca para todos, para leer o descargar. Lo que ya leíste, tus estantes y tu página actual son tuyos.",
		"how.calibre-web.apps":        "Las apps de lectura que se conectan a una biblioteca (OPDS, KOReader, sincronización con Kobo) no funcionan con esta cuenta. En el teléfono o un lector electrónico, abre https://read.lilalala.com en el navegador: lee el libro ahí, o descárgalo y ábrelo en tu app de lectura.",
		"how.paperless":               "Lo que subes solo lo ves tú. Puedes compartir un documento con alguien si quieres.",
		"how.paperless.household":     "Los papeles del hogar, archivados por la persona que se encarga de ellos, los puede leer todo el hogar, salvo los que llevan la etiqueta “private”. Lo demás solo lo ve quien lo subió, salvo que lo comparta.",
		"how.paperless.apps":          "Las apps de Paperless no pueden iniciar sesión con esta cuenta. En el teléfono, abre https://archive.lilalala.com en el navegador: ahí puedes buscar, leer y subir documentos, también fotos.",
		"how.home-assistant":          "Los paneles, los dispositivos y las automatizaciones son de toda la casa; los ajustes de tu perfil son tuyos.",
		"how.home-assistant.apps":     "En el teléfono, instala la app Home Assistant (App Store o Google Play) e ingresa https://home.lilalala.com como servidor. La app muestra un código de 6 dígitos y una dirección que termina en /auth/oidc/device: abre esa dirección en un navegador, en una computadora o en este teléfono dejando la app abierta, inicia sesión, comprueba que el código coincide y confirma. Luego la app inicia sesión sola.",
		"how.evcc":                    "Un solo auto y un solo cargador para todo el hogar: lo que elijas aquí vale para todos. Por defecto, en modo Inteligente, el auto se carga solo con los paneles solares. Rápido también usa la electricidad de la red, hasta que se desconecta el auto. Un Plan carga el auto a un nivel elegido para una hora elegida.",
		"how.plex":                    "Hay dos opciones: el idioma original con subtítulos en inglés, francés o español, o el francés para las películas infantiles. Puedes usar la misma cuenta de Plex en todos tus dispositivos, para toda la familia en casa. Fuera de casa, una cuenta reproduce en 2 pantallas a la vez como máximo. Los perfiles de Plex separados necesitan cada uno su propia invitación.",
		"how.plex.apps":               "Para ver, crea una cuenta gratuita de Plex y avísame para que te agregue a mi servidor (perdón, no funciona con Keycloak, no es mi culpa). Luego inicia sesión con esa cuenta de Plex en la app de Plex o en ",
		"how.plex.apps.link":          "app.plex.tv",
		"how.plex.apps.after":         ".",
		"how.seerr":                   "Para pedir nuevas películas o series en Plex, pídelas aquí. Inicias sesión con tu cuenta de Plex, no con Keycloak.",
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
		"stats.anime.one":             "anime",
		"stats.anime.other":           "animes",
		"stats.anime_episodes.one":    "episodio",
		"stats.anime_episodes.other":  "episodios",
		"stats.available.one":         "disponible para ti",
		"stats.available.other":       "disponibles para ti",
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

// howItem is one app's entry of "How it works": what is personal and what
// is shared, then how to use it outside the browser
// (docs/portal.md#how-each-app-works).
type howItem struct {
	Name, Text              string
	Apps, Href, Link, After string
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

// view is the portal page for id in l: its tiles, the library figures, one
// "How it works" entry per tile and the FAQ.
func (s *Server) view(id identity, l *locale) pageData {
	d := s.frame(l, "title")
	d.Name = id.name
	d.Tiles = tilesFor(id.groups, l)
	shown := map[string]bool{}
	for _, t := range d.Tiles {
		shown[t.ID] = true
	}
	if s.figures != nil {
		d.Stats = statsFor(shown, s.figures(), l, id.groups[filteredGroup])
	}
	for _, t := range d.Tiles {
		k := "how." + t.ID
		if id.groups[householdGroup] && l.T[k+"."+householdGroup] != "" {
			k += "." + householdGroup
		}
		it := howItem{Name: t.Name, Text: l.T[k], Apps: l.T["how."+t.ID+".apps"]}
		if href := howLinks[t.ID]; href != "" {
			p := "how." + t.ID + ".apps"
			it.Href, it.Link, it.After = href, l.T[p+".link"], l.T[p+".after"]
		}
		d.How = append(d.How, it)
	}
	for _, e := range faq {
		p := "faq." + e.key
		it := faqItem{Q: l.T[p+".q"], A: l.T[p+".a"]}
		if e.href != "" {
			it.Href, it.Link, it.After = e.href, l.T[p+".link"], l.T[p+".after"]
		}
		d.FAQ = append(d.FAQ, it)
	}
	return d
}
