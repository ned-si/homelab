# Design: household-portal

## Overview

The portal is a new first-party app, `portal`, that serves one page at
`https://lilalala.com`: a signed-in household member sees a tile per app
they can open and a short FAQ. It is a small Go web server behind the shared
Keycloak SSO proxy (`oauth2-proxy`), the same pattern the Syncthing,
Headlamp, Hubble and SigNoz UIs already use. The proxy handles the login and
forwards the user's groups, locale and display name as request headers; the
portal reads those, picks the language, filters the app catalogue by the
user's groups and renders server-side with no JavaScript and a strict CSP.
It holds no credential and keeps no session; its one outbound connection
is a read-only Prometheus query for the library figures under the tiles
([What's available](#whats-available)).

The work is: a new Go module and image (`ghcr.io/ned-si/homelab-portal`)
with its publish, sign and verify pipeline, mirroring the dashboard; a
Keycloak client `portal`, its access entry, its secrets and the namespace;
two apex listeners on the shared Gateway with their own certificate; the app
manifests under `apps/portal/` with the `portal-sso` gate and an enforced
network policy; an operator step that points the apex at
`auth.lilalala.com` with a DNS-only CNAME; and the docs.

## Technology stack (locked once approved)

- **Language**: Go, same toolchain as `dashboard/` (`go 1.27.x`, the Google
  Go Style Guide, the same `.golangci.yaml` checks). A new top-level module
  `portal/`, module path `github.com/ned-si/homelab/portal`.
- **HTTP**: the standard library `net/http` with `html/template` for
  rendering and `embed` for templates and CSS, as `dashboard/internal/web`.
  No third-party HTTP or template library.
- **Image**: multi-stage `Dockerfile` on `golang:1.27-trixie` cross-compiling
  to `gcr.io/distroless/static-debian13:nonroot`, built for `linux/arm64`
  and `linux/amd64`, a copy of `dashboard/Dockerfile`.
- **Gate**: `quay.io/oauth2-proxy/oauth2-proxy` v7.15.6 (the digest the other
  `*-sso` apps pin), provider `keycloak-oidc`, alpha config.
- **Identity**: Keycloak realm `homelab`, a new confidential client `portal`
  created through `proxy_clients`.
- **Platform**: Kubernetes layer-3 app, Argo CD Application `portal`,
  namespace `portal` under Pod Security `restricted`, served on the shared
  Cilium Gateway; Cilium network policies enforced from the start.

### Why a separate module and image, not a role of the dashboard binary

Three shapes were on the table: (a) a new, separate Go app; (b) a third role
(`portal`) inside the `homelab-dashboard` binary; (c) a static Hugo page in
`homelab-site` with client-side logic.

Choose (a). The dashboard is anonymous-public at `homelab.nedsi.io`, holds a
signed snapshot and is designed to hold no credential and make no outbound
connection; it is a documented security property. The portal is per-user,
sits behind SSO and renders from a forwarded identity. Folding per-user
request handling into the dashboard binary widens that binary's blast radius
and muddies its "no credential, no session" guarantee for no gain, since the
two share no runtime data. (c) cannot work: a static page cannot read the
user's groups or localize per user, and it would need JavaScript, which the
operator rules out. (a) keeps each image small and single-purpose. Reuse is
by copying the proven patterns (the layout CSS, the i18n approach, the
theme endpoint, the CSP and header set, the HTTP metrics), the same
deliberate duplication already in place between `site/` and `dashboard/`,
not a shared library.

## The gate and the forwarded identity

The gate is an `oauth2-proxy` Deployment `portal-sso` in the `portal`
namespace (`apps/portal/sso.yaml`). It takes the Deployment and Service
shape of `apps/syncthing/sso.yaml` (labels `app.kubernetes.io/name:
portal-sso`, `component: sso-proxy`, the pinned image, non-root 65532,
read-only root, no capabilities, `automountServiceAccountToken: false`,
probes on `/ping`, the cookie secret from env and the client secret as a
file), but not its Syncthing-specific arguments. Its arguments are exactly:

```
--alpha-config=/config/alpha-config.yaml
--email-domain=*
--reverse-proxy=true
--redirect-url=https://lilalala.com/oauth2/callback
--whitelist-domain=lilalala.com
--cookie-secure=true
--cookie-samesite=lax
--cookie-expire=8760h
--cookie-refresh=1h
--skip-provider-button=true
```

`--cookie-expire=8760h` and `--cookie-refresh=1h` are the user-app session
of `theater-sso` and `seerr-sso`: the portal is not a platform client, so it
does not take Syncthing's 12 h. The hourly refresh against Keycloak ends the
gate session within an hour of the Keycloak session ending. There is no
`--skip-auth-route` (no path is open without a login) and no
`--cookie-domain` (the session cookie stays host-only on `lilalala.com`).

The alpha config (`apps/portal/sso-alpha-config.yaml`, a ConfigMap
`portal-sso` through `configMapGenerator`):

```yaml
upstreamConfig:
  upstreams:
    - id: portal
      path: /
      uri: http://portal.portal.svc.cluster.local:8080
server:
  bindAddress: 0.0.0.0:4180
providers:
  - id: keycloak
    provider: keycloak-oidc
    clientID: portal
    clientSecretFile: /secrets/client-secret
    scope: openid email profile groups
    allowedGroups: [admins, household, relatives, friends]
    code_challenge_method: S256
    additionalClaims: [locale]
    oidcConfig:
      issuerURL: https://auth.lilalala.com/realms/homelab
      emailClaim: email
      groupsClaim: groups
      userIDClaim: email
      audienceClaims: [aud]
      insecureSkipNonce: false
      insecureAllowUnverifiedEmail: true
injectRequestHeaders:
  - name: X-Forwarded-Groups
    values: [{ claimSource: { claim: groups } }]
  - name: X-Forwarded-Locale
    values: [{ claimSource: { claim: locale } }]
  - name: X-Forwarded-Preferred-Username
    values: [{ claimSource: { claim: preferred_username } }]
```

The upstream has the default timeout: the portal answers in milliseconds.
`additionalClaims: [locale]` keeps the `locale` claim in the session;
Keycloak's default `profile` client scope maps the user attribute `locale`
to that claim, so no new mapper is needed, and task 2 checks it in this
realm. The gate injects exactly these three headers and no token: there is
no `injectRequestHeaders` entry for an access or ID token and no
`Authorization` header.

`allowedGroups` are the groups that may reach the portal at all. A signed-in
user in none of them is stopped first by Keycloak (the `portal.access`
role of `access.conf`, "Access denied") and then by the proxy, so the portal
never renders for a user with no household group.

Anti-spoofing: `oauth2-proxy`'s header injection strips any inbound copy of
each injected header before setting it from the session (its strip-headers
middleware runs because `preserveRequestValue` defaults to false). A client
cannot set `X-Forwarded-Groups` and have it reach the portal. The portal
trusts these headers because its HTTP port admits only the gate and the
PostSync smoke Job (network policy below). The smoke Job sends no identity
header, so it sees the no-tile page.

`oauth2-proxy` adds the groups claim with `header.Add` once per value, so
the portal receives one `X-Forwarded-Groups` line per group; the
`keycloak-oidc` provider also puts client roles into the groups as
`role:<client>:<role>`. The parsing rule is in [External input
validation](#external-input-validation).

The portal never sees a password or a token: the Keycloak login and the
OIDC code exchange happen entirely inside Keycloak and the proxy.

## The app catalogue and tile filter

The catalogue is a static table in the Go code (`internal/web/catalogue.go`):

```go
type app struct {
	ID       string            // stable id: the CSS class, the test key
	ClientID string            // access.conf client; "" only for plex and seerr
	URL      string            // the public address the tile links to
	Groups   []string          // exactly access.conf's groups when ClientID != ""
	Name     map[string]string // per language: "fr", "es", "en"
	Desc     map[string]string // one line per language
}
```

Rendering shows a tile when the user's forwarded groups and the entry's
`Groups` intersect, in the table's order. The entries:

| ID | ClientID | URL | Groups |
| --- | --- | --- | --- |
| `immich` | `immich` | `https://media.lilalala.com` | `admins household relatives friends` |
| `mealie` | `mealie` | `https://cook.lilalala.com` | `admins household relatives friends` |
| `audiobookshelf` | `audiobookshelf` | `https://audiobooks.lilalala.com` | `admins household relatives friends` |
| `calibre-web` | `calibre-web` | `https://ebooks.lilalala.com` | `admins household relatives friends` |
| `paperless` | `paperless` | `https://archive.lilalala.com` | `admins household relatives friends` (#2111) |
| `home-assistant` | `home-assistant` | `https://home.lilalala.com` | `admins HomeAssistantAdmins household` |
| `plex` | (none) | `https://app.plex.tv` | `admins household relatives friends` |
| `seerr` | (none) | `https://wishlist.lilalala.com` | `admins household relatives friends` |

The SSO entries copy their `access.conf` lines exactly, per-app admin groups
included. The theater admin UIs (`theater.lilalala.com` and the *arr apps)
are deliberately **absent**, so they can never render.

Plex links to plex.tv rather than a `lilalala.com` name because Plex access
is granted on plex.tv, not by a Keycloak group; its tile shows to the media
groups and the FAQ explains the plex.tv account.

Seerr is the tile "Wishlist" ("Request films and series"). Since #1990 it
signs in with the Plex account and has no Keycloak client or `access.conf`
line, so its tile takes the Plex tile's groups (operator review,
2026-12-02, #2001). Jellyfin is not a tile: it is only a backup of Plex
(same review).

Each tile carries an illustration, `internal/web/assets/tiles/<ID>.svg`,
served at `/assets/tiles/<ID>.svg` from the binary (CSP `img-src 'self'`)
and set as the tile's CSS background, cut by its right edge. They are drawn
for the portal (a gradient disc and a white pictogram per app) rather than
the apps' logos, so no trademark guideline applies and the repository's
licence covers them. The tile text keeps a right padding clear of the
picture, so it never sits on it, in either theme or at 390 px.

Under the tiles a note says to choose the Keycloak button when an app also
offers its own sign-in, since that is the one account for every app, and
that Plex and Wishlist use the Plex account instead.

The tile filter is a display convenience, not the authorization boundary:
even if the portal showed a tile in error, the target app's own gate denies
a user without access. The operator's "never show" rule for the download
apps is enforced structurally, by their absence from the catalogue, which a
unit test asserts; for Seerr, by its fixed groups being the Plex tile's.

### Invariant: catalogue groups match the realm

The portal owns the tile-visibility invariant (which apps a user sees),
because only it knows the catalogue and the localized text. It must not
drift from `access.conf`. `internal/web/catalogue_test.go` reads
`platform/keycloak/realm/access.conf` (path relative to the package,
`../../../platform/keycloak/realm/access.conf`; a missing file fails the
test, never skips it) and asserts:

1. For each entry with `ClientID != ""`, `access.conf` has that client and
   `Groups` equals its line exactly, as a set.
2. `ClientID == ""` only for `plex` and `seerr`, with `Groups` equal to
   the fixed sets in the table above.
3. Every `access.conf` client is either an entry's `ClientID` or in
   `notTiles = {argocd, grafana-oauth, theater-sso, headlamp, hubble,
   signoz, syncthing, portal}`. A new client fails until it is a tile or
   added to `notTiles` on purpose.
4. No entry's URL host is `theater.lilalala.com`, and no name or description
   in any language matches
   `(?i)sonarr|radarr|lidarr|prowlarr|bazarr|lazylibrarian|qbittorrent`.

The authorization invariant (who may reach the portal, and each app) is
owned by Keycloak and the per-app gates, not by the portal.

The test only guards if it runs when `access.conf` changes.
`scripts/ci/portal-check.sh`, a copy of `scripts/ci/dashboard-check.sh` for
`portal/` (without the screenshot output), runs its checks when
`PORTAL_BASE..HEAD` touches
`^(portal/|platform/keycloak/realm/access\.conf$|scripts/ci/portal-check\.sh$|\.github/workflows/portal-publish\.yaml$)`,
and skips otherwise.

## FAQ

The FAQ is a fixed list after "How it works", the same for everyone
(`internal/web/templates/page.html`, strings in `i18n.go`). English is the source; French and Spanish are
translations of it. Each entry is a `<details>` element, closed by
default, its question the `<summary>`, so each opens on its own without
JavaScript; links are plain `<a>` elements.

| # | Question | Answer (English source) | Shown |
| --- | --- | --- | --- |
| 1 | Signing in | One account opens every app on this page except Plex and Wishlist, which use your Plex account. At your first sign-in, use the temporary password you were given; you then choose your own. The sign-in page has a language selector. | always |
| 2 | Changing your password or language | In your account, `https://auth.lilalala.com/realms/homelab/account/`: Account security, Signing in, for the password; Personal info for the language of the sign-in page and the e-mails. This page has its own choice: EN, FR, ES at the top. | always |
| 3 | Forgotten password | On the sign-in page, choose "Forgot Password?" and enter your e-mail address: you receive a link to choose a new password. Use it soon, it is valid for a short time only. After 10 wrong passwords the account waits a minute before the next try, then longer. | always |
| 4 | "Access denied" | You are signed in, but that app is not one of yours: only the apps on this page are open to you. Each such attempt counts as a wrong password for the lockout of entry 3. | always |
| 5 | Who to ask | The person who created your account. | always |

The full strings are in `i18n.go`; the table gives their substance.

The facts behind the answers: the realm has `resetPasswordAllowed` on, so
the sign-in page shows "Forgot Password?" and Keycloak mails the link
itself (the operator can still send a reset e-mail,
`docs/runbooks/add-a-person.md`, step 1.2); the sign-in page, the reset
page and the account console are on the public `auth.lilalala.com` route,
only the admin console and `/realms/master` are tailnet-only
(`platform/keycloak/httproute.yaml`, checked from outside on 2026-12-02); the
lockout is `failureFactor=10` with a temporary wait
(`platform/keycloak/realm/sessions.conf`); "Access denied" counts as a
failure (`docs/runbooks/add-a-person.md`). Entry 5 names no person, e-mail
or phone number, in the page or the repository: the repository is public.

### The apps outside the browser

The second paragraph of each "How it works" entry, `how.<ID>.apps`
(operator's third review, 2026-12-03; FAQ entries until the follow-up the
same day moved them under each app). Each says only what the app's login
supports for an account created by a Keycloak login, which has no local
password in any app. Checked on 2026-12-03:

| App | Login outside the browser | Source |
| --- | --- | --- |
| Immich | The mobile app does the OAuth login: `app.immich:///oauth-callback` is in the `immich` client's redirect URIs (`clients.conf`); the server's button text is "Login with OAuth" (`/api/server/config`, live) | [Immich OAuth docs](https://docs.immich.app/administration/oauth/) |
| Mealie | No official app; the web app installs to the home screen (`/manifest.webmanifest` answers `200`, live) | Mealie's site and repository list no mobile app |
| Audiobookshelf | The official app does OpenID through `/auth/openid/mobile-redirect` (in `clients.conf`); the server allows only `audiobookshelf://oauth` (`authOpenIDMobileRedirectURIs`, read-only from its database), so third-party apps cannot do OpenID. The official app is on Google Play; on iOS it is a TestFlight beta that is full | [ABS OIDC docs](https://audiobookshelf.org/docs/documentation/server-management/oidc-authentication/), [audiobookshelf-app README](https://github.com/advplyr/audiobookshelf-app) |
| Calibre-Web | OPDS and KOReader sync use HTTP Basic against the local password, which OAuth accounts lack and cannot set (role 258 has no "Allow Changing Password"); Kobo sync and remote login are off (`config_kobo_sync=0`, `config_remote_login=0`, read-only from `app.db`) | [CWA #1269](https://github.com/crocodilestick/Calibre-Web-Automated/issues/1269) |
| Paperless | Paperless-ngx has no app login flow for SSO accounts; apps such as Swift Paperless need a password or a hand-copied API token | [swift-paperless #50](https://github.com/paulgessinger/swift-paperless/issues/50), [paperless-ngx discussion #11669](https://github.com/paperless-ngx/paperless-ngx/discussions/11669) |
| Home Assistant | hass-oidc-auth v1.4.0 (pinned in `apps/home/home-assistant.yaml`) signs the companion app in with a device code at `/auth/oidc/device` (answers `200`, live) | [hass-oidc-auth FAQ](https://github.com/christiaangoossens/hass-oidc-auth/blob/main/docs/faq.md), [v1.4.0 release](https://github.com/christiaangoossens/hass-oidc-auth/releases/tag/v1.4.0) |
| Plex | A free Plex account, added to the server by the operator, in the Plex app or on `app.plex.tv` | `docs/runbooks/add-a-person.md`, Plex |

Re-check this table when an app's login changes (a new major, a new
redirect URI, Kobo sync turned on): the lines follow it. Wishlist has no
such line: Seerr is used in the browser.

## How it works

Before the FAQ, the block "How it works" (`how.heading`, an intro line and
a `<dl>`) holds one entry per tile shown, in tile order: the app's name,
then a paragraph on what is personal and what is shared (`how.<ID>`), then
one on using the app outside the browser (`how.<ID>.apps`, from the table
above; Plex ends with the `app.plex.tv` link, `howLinks` in `i18n.go`).
Where the household shares differently, `how.<ID>.household` replaces the
sharing line for a member of `household`. Every line is written for its
reader and describes no other group (operator, 2026-12-03). Since the
entries are built from the tiles, nothing about Home Assistant reaches a
page without its tile.

| App | Line (English source) | Household line |
| --- | --- | --- |
| Immich | Your photos and videos are yours alone; you share an album, or your whole library with another person, only if you choose to. | |
| Mealie | Recipes shared with everyone, the ones you add too, but nobody else edits yours; favourites and ratings yours, a recipe's stars everyone's average; your own meal plans and shopping lists, seen by nobody else. | Recipes shared, only the household edits its own; favourites and ratings as above; meal plans and shopping lists shared with the household. |
| Audiobookshelf | The audiobooks are shared; progress, bookmarks and playlists are yours. | |
| Calibre-Web | One library to read or download; read status, shelves and reading position are yours. | |
| Paperless | What you upload is visible only to you; you can share a document. | The household's papers, filed by the person who keeps them, are read by the household except those tagged `private`; anything else only by whoever uploaded it, unless shared. |
| Home Assistant | Dashboards, devices and automations shared at home; profile settings yours. | |
| Plex | Two versions: the original language with English, French or Spanish subtitles, or French for children's films; one account on every device, for the whole family at home; at most 2 screens at once from outside the house; separate profiles each need their own invitation. | |
| Wishlist | Request new films or series for Plex here; sign in with the Plex account, not Keycloak. | |

The facts, checked on 2026-12-03:

- Mealie: the one group `Home` holds every recipe; a recipe belongs to its
  creator's household, and other households cannot edit it
  (`lock_recipe_edits_from_other_households`, on for every household). A
  recipe's rating is the average of the users' ratings
  (`users_to_recipes`), favourites are per user. Meal plans and shopping
  lists belong to their creator's household (an association through the
  user in Mealie's models). New SSO users land in `Guests`, and the hourly
  `mealie-households` CronJob moves each into a household of their own
  (#2123), so a relative's or friend's plans and lists are theirs alone;
  the household's members are moved to `Family` by hand
  (`docs/runbooks/add-a-person.md`).
- Paperless: every account is in `members` with its own documents, and
  `readers` read the `editors`' documents unless tagged `private` (spec
  `paperless-personal-spaces`).
- Calibre-Web keeps read status, shelves (private ones; public shelves
  need a per-user right) and reading position per user in `app.db`.
  Audiobookshelf keeps progress, bookmarks and playlists per user; every
  account sees every library (no per-user limit is set). Home Assistant is
  gated to `household`.
- Plex: a share goes to one plex.tv account; members of that account's
  Plex Home do not inherit it, as Plex does not re-share
  ([Consequences of Being in a Plex Home](https://support.plex.tv/articles/203960236-consequences-of-being-in-a-plex-home/),
  [Plex forum](https://forums.plex.tv/t/plex-home/934354/2)); inviting an
  existing account into a Plex Home needs Plex Pass
  ([Example Plex Home Setup](https://support.plex.tv/articles/204234313-example-plex-home-setup/)).
  The two versions are the quality profiles `HD-Original` and `HD-Kids-FR`
  ([docs/theater.md](../../../docs/theater.md#quality-profiles)); the 2
  remote screens are `WanPerUserStreamCount`
  ([docs/theater.md](../../../docs/theater.md#plex-remote-streams)). The Plex texts are the
  operator's own wording, without technical terms (2026-12-03).
- Seerr: the default permissions are request and auto-approve, without
  viewing other users' requests (`apps/seerr/settings.yaml`).

The lines use the household group alone: an `admins` member outside
`household` gets the other line.

The intro, the entries, the note under the tiles and the FAQ have no
`max-width` of their own: they run the width of `main`, which the header
and the tile grid use (`layout.css`, `body { max-width: 72rem }`), at
every breakpoint.

## Language

Language selection mirrors the dashboard's i18n (`internal/web/i18n.go`): a
`locale` struct per language with a string catalogue. The portal adds a
Spanish catalogue to the dashboard's French and English. Since the second
review (2026-12-02) the language is in the path, as on the blog and the
dashboard, so a link can be shared in one language:

- `/` is English, `/fr/` French, `/es/` Spanish; `/fr` and `/es` answer
  `301` to the slash form. The EN, FR, ES links at the top point to those
  paths, each named in its own language (`lang`, `hreflang`, `title`), the
  current one with `aria-current="true"`. The head carries
  `<link rel="alternate" hreflang>` for the three, absolute on
  `https://lilalala.com`, and `x-default` on `/`, as the dashboard does.
- **Remembering**: a page view that is a click on one of the portal's own
  links (`Sec-Fetch-Site: same-origin`, `Sec-Fetch-User: ?1`, no
  `Sec-Purpose`) sets `lang=<code>; Path=/; Max-Age=31536000; Secure;
  HttpOnly; SameSite=Lax`, host-only, when it differs. The cookie keeps its
  name from the first review, so a choice made then still counts.
- **The bare `/`**: opened from outside the portal (`Sec-Fetch-Site`
  `none`, `same-site` or `cross-site`: typed, a bookmark, a shared link,
  the return from Keycloak), it answers `302` with `Cache-Control:
  no-store` to the remembered language: the `lang` cookie, else
  `X-Forwarded-Locale` (rule in the validation table), when that is `fr`
  or `es`. A click on EN arrives `same-origin` and stays in English, and a
  browser without Fetch Metadata never redirects, so `/` can always be
  English. `/fr/` and `/es/` never redirect: the address wins.
- Otherwise English, the portal's default, overriding the household's
  French default for this page.

The `<html lang>` attribute carries the page's language. The theme links
and the 404 page keep the language of their path: `/fr/set-theme/dark/`
answers `303` to `/fr/`, and `/fr/nope` is a French `404` linking `/fr/`.
The former `/set-lang/<code>/` paths answer `404`.

Rejected: the cookie or locale choosing the language of `/` itself. A
shared `/` would then render in the reader's language rather than the
sender's, which is what the path prefixes are for.

The French and Spanish strings, the FAQ included, are written by the
implementer and published without waiting for review (operator rule,
2026-12-01). The French follows the operator's style
rules: anglicised words (merge, pull request, release, logs) stay upright,
italics only for English expressions, "le CI". No string says "family
homelab".

## Theme

The theme copies the dashboard's endpoint (`dashboard/internal/web/public.go`,
`setTheme` and `themeClick`), with two differences: the default with no
cookie follows the device instead of dark, and the cookie is host-only.

- **Toggle**: two plain links in the page, `/set-theme/light/` and
  `/set-theme/dark/` under the page's language prefix. Each answers `303`
  with `Location:` that language's page (`/`, `/fr/`, `/es/`) and
  `Cache-Control: no-store`. The cookie is written only when the
  dashboard's `themeClick` guard passes (no `Sec-Purpose` header;
  `Sec-Fetch-Site` is `same-origin`, `same-site`, `none` or absent), so a
  prefetch or a cross-site link never changes it. Any other path under
  `/set-theme/` answers `404`.
- **Cookie**: `theme=light` or `theme=dark`; `Path=/; Max-Age=31536000;
  Secure; HttpOnly; SameSite=Lax`; no `Domain`, so it stays on
  `lilalala.com` and no household app receives it.
- **`/theme.css`**: chosen by the cookie, with `Vary: Cookie` and
  `Cache-Control: no-store`. Cookie `light` or `dark`: that palette only.
  No cookie or any other value: both palettes, under
  `@media (prefers-color-scheme: light)` and
  `@media (prefers-color-scheme: dark)` (Requirement 4.2).
- **Static CSS**: `layout.css` and `portal.css` are embedded, concatenated
  at startup and served at a content-hashed path with an `integrity`
  attribute, as the dashboard serves its CSS. `/theme.css` has no
  integrity attribute because its content depends on the cookie.

The gate forwards the browser's `Cookie` header and the portal's
`Set-Cookie` unchanged, so the theme works through it.

## Routes

The web server (`--addr`, default `:8080`):

| Route | Answer |
| --- | --- |
| `GET`/`HEAD /`, `/fr/`, `/es/` | `200`, the page in that language; `/` from outside the portal: `302` to the remembered language |
| `GET`/`HEAD /fr`, `/es` | `301` to `/fr/`, `/es/` |
| `GET`/`HEAD /theme.css` | `200`, the palette by cookie |
| `GET`/`HEAD` the hashed CSS path | `200`, `Cache-Control: public, max-age=31536000, immutable` |
| `GET`/`HEAD` `/`, `/fr/` or `/es/` + `set-theme/light/`, `set-theme/dark/` | `303` to that language's page |
| `GET`/`HEAD /assets/tiles/<ID>.svg` | `200`, `image/svg+xml`, `Cache-Control: public, max-age=86400` |
| any other path | `404`, `notfound.html`, in the language of its prefix |
| any other method | `405`, `Allow: GET, HEAD` |

The metrics server (`--metrics-addr`, default `:9464`, as the dashboard)
serves `/metrics`, `/healthz` and `/readyz`; the probes and the PodMonitor
use it, and the gate cannot reach it.

## Files

New module `portal/` (mirrors `dashboard/`):

| Path | Holds |
| --- | --- |
| `portal/go.mod`, `go.sum` | module `github.com/ned-si/homelab/portal`, `go 1.27.x`, `govulncheck` as a tool |
| `portal/.golangci.yaml` | a copy of `dashboard/.golangci.yaml` |
| `portal/Dockerfile`, `.dockerignore` | a copy of `dashboard/Dockerfile` building `cmd/portal` |
| `portal/cmd/portal/main.go` | `portal web` and `portal version`, flags `--addr`, `--metrics-addr`, `--prometheus-url`; the `http.Server` limits |
| `portal/internal/library/` | the library figures: the Prometheus queries, the 5-minute refresh, the last figures kept |
| `portal/internal/web/stats.go`, `stats_test.go` | the stat tiles, their app, the rounding and grouping |
| `portal/internal/metrics/` | the dashboard web role's HTTP request counter and duration histogram, copied |
| `portal/internal/web/web.go` | the `Server`, template parse at start, CSS embed and hash |
| `portal/internal/web/public.go` | routing, the theme endpoint, the header set, the access log |
| `portal/internal/web/catalogue.go`, `catalogue_test.go` | the app catalogue and its cross-check |
| `portal/internal/web/i18n.go` | the `fr`, `es`, `en` catalogues, FAQ included |
| `portal/internal/web/identity.go` | parse the forwarded groups, locale and name headers |
| `portal/internal/web/templates/*.html` | `layout.html`, `page.html` (tiles and FAQ), `notfound.html` |
| `portal/internal/web/assets/tiles/*.svg` | one illustration per tile, drawn for the portal |
| `portal/internal/web/assets/*.css` | `layout.css` (copy), `portal.css`, `theme-light.css`, `theme-dark.css` |
| `portal/internal/web/testdata/` | golden pages and `headers.golden` |

Pipeline and policy:

| Path | Change |
| --- | --- |
| `.github/workflows/portal-publish.yaml` | a copy of `dashboard-publish.yaml` for `portal/`, image `ghcr.io/ned-si/homelab-portal`, image smoke, SBOM and provenance, cosign sign and verify, `:main` tag, ntfy on failure |
| `.github/workflows/ci.yaml` | a `portal` job running `scripts/ci/portal-check.sh` next to `dashboard`, added to `ci`'s `needs` and loop |
| `scripts/ci/portal-check.sh` | the job's checks: go mod verify and tidy, golangci-lint, go vet, govulncheck, `go test -race`, go build, the builder image's Go version; trigger paths in the invariant section |
| `ci/image-signers.yaml` | the `portal` image entry |
| `infrastructure/kyverno-policies/verify-own-images.yaml` | the `portal` attestor and validation (in-cluster, Audit) |
| `.github/renovate.json5` | the custom manager and deploy rule for `homelab-portal`, as for `homelab-dashboard` |

Keycloak and secrets (task 2):

| File | Change |
| --- | --- |
| `platform/keycloak/realm/platform.conf` | `portal:household` appended to `proxy_clients` (creates the confidential client; the group exists) |
| `platform/keycloak/realm/access.conf` | `portal=admins household relatives friends` |
| `platform/keycloak/realm/clients.conf` | `portal.redirectUris=https://lilalala.com/oauth2/callback`, `portal.webOrigins=https://lilalala.com` |
| `platform/secrets/portal-sso.sops.yaml`, `.example` | two Secrets, as `syncthing-sso.sops.yaml`: `portal-sso` in `portal` (`client-secret`, `cookie-secret`) and `keycloak-portal-client` in `keycloak` (`PORTAL_CLIENT_SECRET`, the same value as `client-secret`) |
| `platform/secrets/secret-generator.yaml` | `./portal-sso.sops.yaml`, with a comment as for Syncthing |
| `platform/keycloak/realm-settings.yaml` | env `PORTAL_CLIENT_SECRET` from `secretKeyRef` `keycloak-portal-client`, key `PORTAL_CLIENT_SECRET`, `optional: true` |
| `infrastructure/namespaces/namespaces.yaml` | namespace `portal`: the three `restricted` PSA labels and `Delete=false,Prune=false`, as `jamulus` |

The secrets live in `platform/secrets/` because the realm Job's copy is in
namespace `keycloak`, and the platform `secrets` Application may write to
any namespace; `apps/secrets/` (project `apps`) would fail to sync before
task 4 adds `portal` to the project. The values are generated with the
commands in the `.example` and sealed with `task secrets:seal`; no value is
printed or logged.

Gateway (`infrastructure/gateway/`, task 3):

| File | Change |
| --- | --- |
| `gateway.yaml` | listeners `http-apex` (HTTP, 80, hostname `lilalala.com`) and `https-apex` (HTTPS, 443, `Terminate`, `certificateRefs: lilalala-apex-tls`), `allowedRoutes` as the nedsi.io listeners |
| `certificate-lilalala-apex.yaml` | `Certificate` `lilalala-apex`, Secret `lilalala-apex-tls`, `dnsNames: [lilalala.com]`, issuer, key and durations as `wildcard-lilalala` |
| `certificate.yaml` | only the comment: "no listener serves the apex" becomes "the apex has its own certificate (`certificate-lilalala-apex.yaml`)" |
| `http-redirect.yaml` | a second parentRef `{group: gateway.networking.k8s.io, kind: Gateway, name: shared, namespace: gateway, sectionName: http-apex}` and the hostname `lilalala.com`; the `controller: none` annotation stays |
| `kustomization.yaml` | `certificate-lilalala-apex.yaml` |

App (`apps/portal/`, task 4):

| File | Holds |
| --- | --- |
| `kustomization.yaml` | namespace `portal`; the resources below; `configMapGenerator` `portal-sso` from `sso-alpha-config.yaml`; the `postsync-smoke` component and its patch |
| `serviceaccount.yaml` | ServiceAccount `portal`, `automountServiceAccountToken: false` |
| `deployment.yaml` | the portal Deployment (the task-1 digest), labels `app.kubernetes.io/name: portal`, ports `http` 8080 and `metrics` 9464, probes on `/healthz` and `/readyz`, read-only root, non-root 65532, no capabilities, seccomp `RuntimeDefault` |
| `service.yaml` | Service `portal`, port 8080 |
| `sso.yaml`, `sso-alpha-config.yaml` | `portal-sso` Deployment and Service on 4180, as in the gate section |
| `httproute.yaml` | `lilalala.com` on `https-apex`, `/` to `portal-sso:4180`, a `ResponseHeaderModifier` with the portal's header set |
| `network-policy.yaml` | the ingress policies `portal` and `portal-sso` (sync wave `-1`) |
| `podmonitor.yaml` | a copy of `apps/homelab-dashboard/podmonitor.yaml` for `app.kubernetes.io/name: portal`, port `metrics` |
| `clusters/homelab/apps/portal.yaml` | the Argo CD Application, project `apps` |

The HTTPRoute carries no external-dns annotation, as the website's
`nedsi.io` apex route: external-dns cannot own an apex record and leaves the
hand-made CNAME alone (`docs/networking.md`, DNS).

Other:

| Path | Change | Task |
| --- | --- | --- |
| `clusters/homelab/bootstrap/project-apps.yaml` | destination namespace `portal` | 4 |
| `scripts/ci/repo_policy.py` | `"portal"` in `APP_NAMESPACES` | 4 |
| `infrastructure/network-policies/57-portal.yaml`, `kustomization.yaml` | the egress allow-lists | 4 |
| `infrastructure/network-policies/90-enforcement.yaml` | `enforce-default-deny` in `portal`, both directions `true` | 4 |
| `ci/kind-workloads.txt` | `deploy/apps/portal/serviceaccount-portal.yaml`, `deployment-portal.yaml`, `service-portal.yaml`; not `portal-sso`, which needs a Secret and Keycloak | 4 |
| `.kiro/specs/friends-media-requests/tasks.md` | task 3: `seerr` in the portal's `notTiles`; task 5: `seerr` moved to a portal catalogue entry | this spec |
| `.kiro/steering/structure.md`, `product.md` | the `portal/` first-party dir; the portal in the services table; "Argo CD, Grafana and the portal carry no SLO" | 5 |
| `docs/sre.md` | the portal next to Argo CD and Grafana with no SLO, and why | 5 |
| `docs/networking.md` | the apex listeners and certificate, the apex CNAME, `portal` in the network-policy table | 5 |
| `docs/runbooks/wan-ip-change.md` | `lilalala.com` in the post-change checks and in the "keeps the old address" bullet | 5 |

## DNS for the apex

`lilalala.com` today has proxied Cloudflare A records, the ProtonMail MX
records and two TXT records (`protonmail-verification`, SPF); nothing is
served over HTTPS there. external-dns cannot own an apex record here: its
TXT registry name would be `a-lilalala.com`, outside the zone, the same
limitation documented for the `nedsi.io` apex.

The operator replaces the proxied apex A records with one record,
`lilalala.com CNAME auth.lilalala.com`, DNS only (grey cloud), in the
Cloudflare dashboard, after task 3 is live. Cloudflare flattens it, so the
apex answers with the address of `auth.lilalala.com`, which external-dns
keeps current at every WAN change. This follows the `nedsi.io` apex CNAME
and keeps the WAN address at its single copy in git (repo-policy
`wan-ip-single-source`); a hand-made A record would go stale at the next
WAN change, the failure `docs/runbooks/wan-ip-change.md` already names.
`auth.lilalala.com` is the target because the portal cannot work without
Keycloak, so that name exists as long as the portal does. MX and TXT stay
untouched; Cloudflare allows a flattened apex CNAME next to them.

Check: `dig +short lilalala.com @1.1.1.1` equals `dig +short
auth.lilalala.com @1.1.1.1`, and `dig +short MX lilalala.com @1.1.1.1`
still lists `mail.protonmail.ch` and `mailsec.protonmail.ch`.

## Certificate for the apex

The apex gets its own `Certificate`, `lilalala-apex`, rather than a SAN on
`wildcard-lilalala`. `*.lilalala.com` and `lilalala.com` are two ACME
authorizations, each with its own TXT value at
`_acme-challenge.lilalala.com`; cert-manager v1.21.3 is past the
cert-manager#7540 fix, so the Cloudflare solver keeps two values on that
name. Adding the SAN would still reissue, with `rotationPolicy: Always`, the
certificate every household app uses, for a page that needs none of it. One
certificate per extra host is the repo's pattern
(`certificate-homelab-nedsi.yaml`, `certificate-techradar-nedsi.yaml`,
`certificate-charts-nedsi.yaml`).

## Network policy

The Syncthing model: the ingress rules that the header trust depends on
ship with the app, and the namespace's egress allow-lists and enforcement
switch live in `infrastructure/network-policies/`.

`apps/portal/network-policy.yaml`, sync wave `-1`, so the rules exist
before the first portal pod:

- `portal` (selector `app.kubernetes.io/name: portal`),
  `enableDefaultDeny: {ingress: true, egress: false}`: port 8080 from
  `app.kubernetes.io/name In [portal-sso, postsync-smoke]`; port 9464 from
  `io.kubernetes.pod.namespace: monitoring, app.kubernetes.io/name:
  prometheus`; `fromEntities: host` for the kubelet probes.
- `portal-sso`, `enableDefaultDeny: {ingress: true, egress: false}`: port
  4180 from `ingress` and `remote-node` (the Gateway's traffic can arrive
  SNATed, as for `syncthing-sso`) and from `app.kubernetes.io/name:
  postsync-smoke` (its `/ping` check); `fromEntities: host` for the probes.

`infrastructure/network-policies/57-portal.yaml`, allow-lists with
`enableDefaultDeny: {ingress: false, egress: false}`:

- `portal-sso-egress`: DNS to `kube-dns` on 53 UDP and TCP; `portal` on
  8080; `world` and `ingress` on 443 for Keycloak (`auth.lilalala.com` is
  the WAN address, or the Gateway if DNS answers with it). A copy of
  `syncthing-sso-egress`.
- `postsync-smoke`: DNS; `portal` on 8080; `portal-sso` on 4180.
- `portal-egress` (task 7): Prometheus
  (`io.kubernetes.pod.namespace: monitoring`, `app.kubernetes.io/name:
  prometheus`) on 9090, for the library figures. The `prometheus` policy in
  `88-monitoring.yaml` admits the portal on 9090, next to the dashboard
  collector.

`90-enforcement.yaml` gets `enforce-default-deny` in `portal` with both
directions `true`, as `website`: kubelet probes in from `host` and
`remote-node`, DNS out. Beyond the switch's DNS rule, the portal pod's
only egress is `portal-egress` (Requirement 1.4).

Edge case: the switch admits `host` and `remote-node` to every port, as in
every enforced namespace, so a host-network process on a node could reach
port 8080 and send forged identity headers. That can only change which
tiles render; it grants no access (Requirement 2.6), and the same holds for
the Syncthing GUI today.

## What's available

The second review (2026-12-02) asks for the library in numbers under the
tiles, without giving the portal any app credential. The figures are
already measured: usage-exporter (`platform/usage-exporter/`) reads Plex,
Calibre-Web, Audiobookshelf and Immich with its own credentials and
publishes counts with no title, user or library label; the dashboard's
Libraries card reads them from Prometheus. The portal runs the same
queries (`portal/internal/library/`):

| Figure | Query | Stat, shown with the tile of |
| --- | --- | --- |
| films | `max(last_over_time(plex_library_items{type="movie"}[1h]))` | films, Plex |
| series, episodes | the same, `type="show"` and `type="episode"` | series with episodes, Plex |
| e-books | `max(last_over_time(calibre_web_books[1h]))` | e-books, Calibre-Web |
| audiobooks, hours | `audiobookshelf_items`; `floor(audiobookshelf_duration_seconds / 3600)` | audiobooks with hours of listening, Audiobookshelf |
| photos, videos | `immich_assets{type="photo"}`, `{type="video"}` | photos with videos, Immich |

`max`, not `sum`, as on the dashboard: a new exporter pod is a new series
while the old one stays in the look-back. `immich_assets` is the server's
library total; the per-user `immich_user_*` series are never queried.
There is no music figure, because there is no music library (Lidarr and
Jellyfin count 0 albums), and no recipe figure, because no metric counts
Mealie's recipes (#2073).

- **Refresh**: `--prometheus-url` (the deployment sets
  `http://kube-prometheus-stack-prometheus.monitoring.svc:9090`) starts a
  goroutine that reads every figure at start and every 5 minutes, the
  exporter's interval, with a 10 s timeout per query. The page renders from
  the last figures in memory and never waits on Prometheus. A failed read
  logs `library query failed` with the figure's name and keeps the last
  figures; figures older than 24 h are dropped. Empty flag: no section, as
  in the tests and the smoke Job's view.
- **Values**: the first sample, rounded down; NaN, negative or above
  10,000,000 (the dashboard schema's bound) counts as no value.
- **Display**: one stat tile per figure, in the order of the table, the
  second figure as a muted line under the first. A stat shows only when its
  app's tile shows, so it inherits the tile's group filter, and only when
  its figure is above 0. From 100 on a figure is rounded down to two
  significant digits, with `+` when that dropped something (542 is
  "540+", 49,375 is "49,000+"); thousands are grouped with `,` in
  English and a narrow no-break space in French and Spanish. Plurals: the
  singular for 1 only.
- **Layout**: `<h2 id="library">` "What's available" after the note under
  the tiles, then `<ul class="stats">`, a grid of small panels in the
  tiles' style; at 390 px they fall to two columns.

## Error handling

- **Template parse at startup** (`web.New`): fatal. A parse error returns a
  non-nil error from `New`; `main` logs it at error on stderr and exits
  non-zero, so the pod crash-loops rather than serving broken pages, as the
  dashboard does. The templates are compiled once, so a request-time render
  cannot hit a parse error. Argo CD then shows the app Degraded and the
  automatic rollback reverts the merge.
- **Request-time render** (`template.Execute` into a buffer): if execution
  fails (a template-logic bug), the portal discards the partial buffer,
  answers `500` with the header set, and logs at error with the path only
  (no identity). Recoverable per request; the pod stays up.
- **Missing or empty forwarded headers**: not an error. Missing groups →
  no tiles, the FAQ only (fail closed). Missing or unknown locale, and no `lang` cookie → English.
  Missing name → a greeting without a name. Logged at most at debug, never
  at warn, since the gate normally always sets them (the smoke Job never
  does).
- **Unsupported method / unknown path**: `405` with `Allow: GET, HEAD`, or
  `404`, both with the header set; logged at info as an ordinary request.
- **Request headers over 32 KiB**: `net/http` answers `431` before the
  handler; nothing is logged by the portal. Recoverable by the user
  clearing the site's cookies; the 16 KiB test and the 8 KB smoke keep the
  normal case well under the limit.
- **Theme**: an invalid `/set-theme/` path → `404`; a `theme` cookie with
  any value other than `light` or `dark` is treated as no cookie.
- **Keycloak unreachable**: the gate answers its own `5xx` before the portal
  is reached; the portal is unaffected and its `/healthz` stays `200`. The
  portal has no dependency on Keycloak at request time.
- **Gate misconfigured** (bad alpha config): `oauth2-proxy` exits at start
  and crash-loops; the app is Degraded and the automatic rollback reverts
  the merge. **Client secret mismatch**: the callback fails with a `500`
  from the gate, logged by `oauth2-proxy` at error; task 2's check (the
  `apply.sh` secret line) catches it before the app exists.
- **Gate down**: the HTTPRoute backend (`portal-sso`) is unavailable; the
  Gateway answers `503`. The portal Service is not exposed, so this is the
  only failure mode a browser sees.
- **Gate pages**: the HTTPRoute's CSP (`default-src 'none'`) also applies to
  `oauth2-proxy`'s own pages, such as its `403` for a user in no allowed
  group, so those render unstyled. Accepted: they are rare, and Keycloak's
  "Access denied" normally comes first.

## External input validation

The portal's only external inputs are the forwarded headers, the `theme`
cookie and the request line. `cmd/portal/main.go` sets on the
`http.Server`: `ReadHeaderTimeout: 5s`, `WriteTimeout: 10s`,
`IdleTimeout: 60s` (the dashboard's), and `MaxHeaderBytes: 32 << 10`,
larger than the dashboard's `8 << 10` because, behind the gate, requests
carry the split `_oauth2_proxy_*` session cookies and one header line per
group.

| Input | Required | Type / rule | On failure |
| --- | --- | --- | --- |
| `X-Forwarded-Groups` | optional | every line from `r.Header.Values`, each split on `,`, each part trimmed, empty parts dropped; names in no catalogue entry (`role:*` included) ignored | no matching name: no tiles |
| `X-Forwarded-Locale` | optional | lower-cased, cut at the first `-` or `_`, then one of `fr`, `es`, `en`; used only without a valid `lang` cookie | English |
| `X-Forwarded-Preferred-Username` | optional | display only, at most 64 bytes shown (longer is cut at a rune boundary), escaped by `html/template`, never used for authz, never logged | greeting without a name |
| `theme` cookie | optional | `light` or `dark` | treated as absent: both palettes |
| `/set-theme/<t>/` | - | `t` is `light` or `dark`, nothing after the final `/` | `404` |
| method | - | `GET` or `HEAD` | `405` with `Allow` |
| path | - | the routes table | `404` |

`r.Header.Get` is not used for the groups: it returns only the first line,
which would hide most tiles. Every rendered value passes through
`html/template`'s contextual escaping; the CSS path and integrity are
computed at startup, not from input.

## Security headers and CSP

The portal sets the dashboard's header set on every response, with a CSP
tightened to the portal's needs:

```
Content-Security-Policy: default-src 'none'; style-src 'self'; img-src 'self';
  font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none';
  upgrade-insecure-requests
```

No `script-src` is allowed (no JavaScript). The same values are set on the
HTTPRoute (`apps/portal/httproute.yaml`), so a regression in either layer
still leaves the headers present (Requirement 5.2). `Strict-Transport-Security`
is the dashboard's `max-age=31536000; includeSubDomains`: served from the
apex, it makes browsers use HTTPS for every `*.lilalala.com` name for a
year, which matches today's state (every household name is HTTPS-only on the
shared Gateway). No `preload`. The access log records method, path, status,
size and duration only, never a name, email, group or client address
(Requirement 5.3), matching `dashboard/internal/web`.

## Observability

The portal carries **no SLO**: it is a convenience page, and its loss blocks
no app, since every app stays reachable at its own name. `product.md` gives
an SLO to every user-facing app and names Argo CD and Grafana as the
exceptions, so task 5 adds the portal to that exception in `product.md` and
`docs/sre.md`, with the reason. The portal exposes the dashboard web role's
request and duration metrics on `--metrics-addr`, scraped by
`apps/portal/podmonitor.yaml`, and `/healthz` and `/readyz` for the probes.
No public blackbox probe and no paging alert; a failure surfaces as the app
degrading in Argo CD, which the automatic rollback handles. Pod logs flow to
SigNoz through Vector like every namespace.

## Testability

- **Unit (Go)**: the group → tiles filter, table-driven per group set; the
  groups parser with two header lines, one comma-joined line, `role:*`
  entries and blanks; locale normalisation (`es-PE` → Spanish, `EN` →
  English, `de` → English, absent → English, a `lang` cookie before the
  locale); name escaping and the 64-byte
  cut; the theme and language routes (`303`, the `themeClick` cases, the cookie
  attributes with no `Domain`, `404` for other paths) and `/theme.css` per
  cookie with `Vary: Cookie`; the `404`/`405` routing; every header and the
  exact CSP; a request with a 16 KiB `Cookie` header answers `200` through a
  real `http.Server` with the production limits; the same FAQ for every
  group set; the "How it works" entries per group set and language (one per
  tile with its outside-the-browser line, the household lines only for
  `household`); no Home Assistant text without its tile; one illustration per tile,
  linked by the stylesheet and served as `image/svg+xml`; and
  `catalogue_test.go` (the four rules). Golden files for `page.html` per
  group set (none, `household`, `friends`, `admins`) × language (`fr`,
  `es`, `en`), for `notfound.html`, and for `/theme.css` with no cookie,
  `light` and `dark`, as the dashboard golden tests do.
- **Image smoke (CI, in `portal-publish.yaml`)**: run the built image as the
  cluster will (read-only root, non-root), check `version` prints the
  commit, `GET /` is `200` with every header from `headers.golden`,
  `POST /` is `405`, a missing path is `404`, and `/healthz` is `200`.
- **Integration (PostSync smoke Job)**: the `postsync-smoke` component
  checks only for `2xx` or `3xx` with GET, so it checks reachability; the
  header, `404` and `405` checks stay in the image smoke and the Go tests.
  The patch in `apps/portal/kustomization.yaml`:

  ```yaml
  patches:
    - target: { kind: Job, name: postsync-smoke }
      patch: |-
        - op: replace
          path: /spec/template/spec/containers/0/args
          value:
            - http://portal:8080/
            - http://portal-sso:4180/ping
        - op: add
          path: /spec/template/spec/containers/0/env
          value:
            - name: SMOKE_COOKIE_URLS
              value: http://portal:8080/
  ```

  The Job reaches the portal port directly (the network policy admits it)
  with no identity headers, so it gets the no-tile page; the cookie URL
  proves the header limit in the cluster.
- **Manual (operator)**: the real end-to-end SSO login and the per-group,
  per-locale tiles, checked once in task 4's window; a full browser login
  against live Keycloak is not automatable in CI.

## Review responses

Responses to the spec review (one round, 5 HIGH, 11 MEDIUM, 6 LOW). All
applied unless stated.

1. Secrets: moved to `platform/secrets/portal-sso.sops.yaml` with the two
   Secrets, the generator entry, the realm Job env and the namespace in
   task 2; task 2 checks the secret line.
2. Apex DNS: a DNS-only CNAME to `auth.lilalala.com`; AC 14 compares the two
   names and checks MX and TXT; task 5 updates `docs/networking.md` and the
   `wan-ip-change` runbook.
3. FAQ: Requirement 8 and the FAQ section, with the seven entries, the show
   rules and golden tests per group set. Entry 2 also covers the language,
   since the page follows it.
4. Seerr: Requirement 2.4 and AC 2, 3, 9 changed; the two-way test and the
   `access.conf` trigger enforce it. One correction: friends-media-requests
   adds the `seerr=` line in its task 3, before the app exists, so the
   review's "tile when the line appears" would be a dead link for two
   tasks. Its task 3 now puts `seerr` in `notTiles` and its task 5 (gate
   open to the four groups) turns it into the tile.
5. PostSync smoke: the patch above, the network policy admits the smoke Job,
   Requirement 1.1 reworded, the Seerr-smoke reference removed.
6. Catalogue test: `ClientID`, exact groups, the fixed off-SSO sets,
   `notTiles`, the theater check, and `portal-check.sh` triggered by
   `access.conf`.
7. Groups parsing: `r.Header.Values`, comma split, trim, unknown names
   ignored; tests for both forms (AC 10).
8. Theme: the `/set-theme/` endpoint with `themeClick`, the host-only
   cookie, `/theme.css` by cookie with both palettes by default; the
   `?theme=` row dropped.
9. Gate: the exact arguments and the alpha config with the three injected
   headers.
10. Network policy: the Syncthing model as listed, with one correction: the
    portal pod's egress is closed by the namespace switch (DNS only),
    because a default-deny with no rule in that direction does not take
    effect. PodMonitor added; `docs/networking.md` in task 5.
11. Redirect: the `http-apex` parentRef and a `301` check in task 3.
12. Certificate: `certificate-lilalala-apex.yaml`; the wildcard is
    untouched except its comment.
13. Window: tasks 2, 3 and 4. The review's "09:00-21:00 Zurich fits both"
    holds only in winter; in summer (CEST) 09:00 Zurich is 07:00Z. The spec
    states the window as the intersection of both clocks.
14. SLO: no SLO, recorded in `product.md` and `docs/sre.md` in task 5.
15. Paths: the real `verify-own-images` path and task 1 marked live (Audit
    policy only); `kind-workloads.txt` without `portal-sso`; the namespace
    and project files listed; `portal-check.sh` unconditional.
16. Header limit: `MaxHeaderBytes: 32 << 10`, the 16 KiB test and the 8 KB
    smoke.
17. Locale normalisation: specified and tested.
18. Translation rules: in Requirement 3.4, the Language section and task 1.
19. Locale claim: checked in task 2.
20. HSTS: stated in the headers section.
21. "Found on the way": deleted. With the apex a CNAME, the pattern is the
    one `docs/networking.md` documents for `nedsi.io`; there is nothing left
    to track.
22. MX and gate pages: MX in AC 14; the unstyled gate pages in Error
    handling.
