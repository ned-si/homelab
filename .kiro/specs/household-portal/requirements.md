---
kind: change
status: done
created: 2026-12-01
closed: 2026-12-03
issue: 2117
---
# Requirements: household-portal

## Introduction

The household reaches each app by typing its name
(`media.lilalala.com`, `cook.lilalala.com`, ...). There is no single page
that says which apps a person has and where to find them. The operator
wants one at the apex `https://lilalala.com`: a signed-in person sees one
tile per app they can actually open, plus a short FAQ for the everyday
questions (how to sign in, how to reset a password, the TV apps for Plex,
who to ask).

This spec adds a new app, `portal`, a small Go web page held to the
practices of the other first-party code: a hardened pod under Pod Security
`restricted`, its own CI-built and signed image, an enforced network
policy, strict response headers, no JavaScript, and a public name. The page
sits behind the shared Keycloak SSO proxy (`oauth2-proxy`), as the
Syncthing, Headlamp and SigNoz UIs do. It never handles a password: it
reads the identity the proxy forwards (the user's groups and locale) and
renders from it.

Who sees which tile follows the realm's access map
(`platform/keycloak/realm/access.conf`). The download apps (the theater
admin UIs) and the request app (Seerr) must never appear to a person who
does not have them: the download apps are left out of the portal's app list
entirely, and the request app (the Wishlist tile) shows to the groups that
have the Plex tile, since it signs in with the Plex account.

The language is in the address, so a link can be shared in one language:
`/` English, `/fr/` French, `/es/` Spanish, linked by the EN, FR, ES links
at the top (operator's second review, 2026-12-02). Under the tiles, a row
of library totals says what is available, from the usage exporter's
metrics in Prometheus. Light and dark themes, chosen by a cookie with no
JavaScript, as on the dashboard and the blog.

The operator's third review (2026-12-03) adds "How it works" before the
FAQ: one entry per app on what is personal and what is shared, then how to
use that app outside the browser (the phone or TV app, the server address
and the sign-in to use, as far as each app's login supports it). Each line
is true for the reader and describes no other group; the FAQ keeps the
general questions. The text runs the full width of the page, as the header
and the tiles do.

Non-goals are listed under [Out of scope](#out-of-scope).

## Glossary

- **Portal**: the web page at `https://lilalala.com`, served by the app
  `portal` in namespace `portal`.
- **Gate**: the `oauth2-proxy` `portal-sso` in front of the portal, Keycloak
  client `portal`. The only login in front of the page; the portal's HTTP
  port admits only the gate and the PostSync smoke Job.
- **Forwarded identity**: the request headers the gate injects from the
  Keycloak session after a successful login: the user's groups, locale and a
  display name. The portal trusts these and holds no session of its own.
- **Group**: a Keycloak realm group that grants access to apps
  (`household`, `relatives`, `friends`, `admins`, ...), as listed in
  `access.conf`.
- **Tile**: one entry on the portal: an app's name, a one-line description
  and a link to its public address.
- **App catalogue**: the portal's static table of apps, each with its
  `access.conf` client, its address, its descriptions per language and the
  groups that may see it.
- **FAQ**: the fixed list of questions and answers under the tiles
  (Requirement 8).
- **Own image**: `ghcr.io/ned-si/homelab-portal`, built by
  `.github/workflows/portal-publish.yaml`.
- **Apex**: the bare domain `lilalala.com`, with no host prefix.

## Requirement 1: The page behind the gate

**User story:** As a household member, I want one signed-in page that shows
my apps, so I do not have to remember each address.

1. THE portal SHALL be served at `https://lilalala.com` on the shared
   Gateway, behind the gate `portal-sso`; its HTTP port SHALL admit only the
   gate and the PostSync smoke Job.
2. WHEN a browser with no gate session opens `https://lilalala.com` THEN the
   gate SHALL send the user to Keycloak to sign in, and back to the portal
   afterwards, asking for no further login.
3. WHEN a signed-in user opens the portal THEN the page SHALL render on the
   server with no JavaScript and return the response headers of
   Requirement 5.
4. THE portal SHALL hold no credential and keep no session. Its only
   outbound connection SHALL be read-only instant queries to Prometheus
   for the library figures (Requirement 9); the page renders from the
   request and the last figures read, never waiting on Prometheus.
5. WHEN the request method is not GET or HEAD THEN the portal SHALL answer
   `405` with an `Allow: GET, HEAD` header; an unknown path SHALL answer
   `404`. Both SHALL carry the headers of Requirement 5.
6. THE portal SHALL accept request headers up to 32 KiB, so the gate's
   split session cookies and one header line per group never cause a `431`.

## Requirement 2: Tiles from the forwarded identity

**User story:** As a household member, I want to see only the apps I can
actually open, so the page is not a list of locked doors.

1. THE gate SHALL inject the signed-in user's groups, locale and display
   name as request headers, taken from the Keycloak session, and SHALL strip
   any copy of those headers that arrived from the client.
2. THE portal SHALL read every line of the forwarded groups header, each
   line possibly comma-separated, and SHALL show a tile for an app only when
   one of the user's groups is in that app's allowed groups in the
   catalogue. Group names in no catalogue entry (`role:*` entries included)
   SHALL be ignored.
3. FOR every catalogue app that has an `access.conf` client, the allowed
   groups SHALL equal that client's `access.conf` line exactly. Plex and
   Seerr, which have no `access.conf` line, SHALL have fixed groups
   (Requirement 7).
4. THE download apps (the theater admin UIs) SHALL NOT be in the catalogue
   at all. THE request app (Seerr) SHALL be the tile "Wishlist", shown to
   the Plex tile's groups (Requirement 7). Jellyfin, a backup of Plex,
   SHALL NOT be a tile.
5. WHEN the forwarded groups header is missing or empty THEN the portal SHALL
   show no tiles and still render the FAQ (fail closed).
6. THE portal's tile filter is a display convenience, not the authorization
   boundary: each linked app enforces its own access through its own gate or
   SSO.
7. EACH tile SHALL carry a background illustration served by the portal
   itself (CSP `img-src 'self'`), drawn for the portal rather than an app's
   logo, with the tile text clear of it, readable in both themes and at a
   390 px wide screen.
8. UNDER the tiles, a note SHALL say to choose the Keycloak button when an
   app offers its own sign-in too, because that gives one account
   everywhere, except for Plex and Wishlist, which use the Plex account.

## Requirement 3: Language

**User story:** As a member, I want the page in my language and a way to
change it on the page.

1. THE path SHALL decide the language: `/` English, `/fr/` French, `/es/`
   Spanish; `/fr` and `/es` answer `301` to `/fr/` and `/es/`. The page
   SHALL carry three plain links at the top, EN, FR and ES, to those paths,
   and `<link rel="alternate" hreflang>` links to the three, with
   `x-default` on `/`.
2. WHEN the user follows one of the portal's own links to a language's page
   (Fetch Metadata `Sec-Fetch-Site: same-origin` and `Sec-Fetch-User: ?1`,
   no `Sec-Purpose`) THEN the portal SHALL remember that language in a
   host-only `lang` cookie, with no JavaScript.
3. WHEN `/` is opened from outside the portal (`Sec-Fetch-Site` `none`,
   `same-site` or `cross-site`: a typed address, a bookmark, a shared link,
   the return from the sign-in) THEN the portal SHALL answer `302` to the
   remembered language's page: the `lang` cookie, else the user's locale
   from the forwarded header (lower cased, the part before the first `-`
   or `_`), when that is `fr` or `es`.
4. OTHERWISE `/` SHALL be English: a click on EN, no Fetch Metadata, or no
   remembered language (operator review, 2026-12-02). `/fr/` and `/es/`
   SHALL never redirect: the address wins over the cookie.
5. THE French and Spanish text is written by the implementer and published
   without waiting for review (operator rule, 2026-12-01); the French SHALL
   follow the operator's style rules: anglicised words (merge, pull
   request, release, logs) upright, italics only for English expressions,
   "le CI". No text SHALL say "family homelab".

## Requirement 4: Theme

**User story:** As a member, I want a light or dark page that matches my
device, without JavaScript.

1. THE portal SHALL offer a light and a dark theme.
2. WHEN no theme cookie is set THEN the page SHALL follow the browser's
   `prefers-color-scheme`.
3. THE theme SHALL be switchable with a plain link that sets a cookie on the
   user's own click, with no JavaScript, as on the dashboard. The cookie
   SHALL be host-only on `lilalala.com` (no `Domain`), so no household app
   receives it.

## Requirement 5: Response headers

**User story:** As the operator, I want the portal as locked down as the
dashboard.

1. Every response SHALL carry a strict `Content-Security-Policy` that allows
   only same-origin styles and images and no scripts, plus
   `Strict-Transport-Security`, `X-Content-Type-Options: nosniff`,
   `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy` and
   `Cross-Origin-Opener-Policy`.
2. THE portal SHALL set these headers itself, and the HTTPRoute SHALL set the
   same values, so a change to either still leaves them present.
3. THE portal SHALL NOT log the user's identity (name, email, groups) nor any
   client address, in line with the dashboard's access log.

## Requirement 6: The image and its pipeline

**User story:** As the operator, I want the portal built, signed and
verified like the dashboard and Jamulus images.

1. THE image SHALL be `ghcr.io/ned-si/homelab-portal`, built for
   `linux/arm64` and `linux/amd64` by
   `.github/workflows/portal-publish.yaml`, with an SBOM and provenance,
   signed keyless with cosign, the signed digest tagged `:main`.
2. A push that fails SHALL deploy nothing; the running image stays.
3. THE image SHALL be in the CI image-signer list and verified in the
   cluster by `verify-own-images`, as the dashboard and Jamulus images are.
4. Renovate SHALL open the pull request that bumps the deployed digest when
   `:main` moves, as for the other own images.
5. THE portal's CI job SHALL run when `portal/`, `access.conf`, its check
   script or its publish workflow change, so a new `access.conf` client
   fails CI until the catalogue lists it or names it as not a tile.

## Requirement 7: Off-SSO apps (Plex, Wishlist)

**User story:** As a member, I want the portal to point me at Plex, which
my friends use too, and at the Wishlist to ask for films and series.

1. THE portal SHALL show a Plex tile to `admins`, `household`, `relatives`
   and `friends`, linking to Plex, since Plex access is granted on plex.tv
   and not through a Keycloak group.
2. THE portal SHALL show a Wishlist tile (Seerr,
   `https://wishlist.lilalala.com`, "Request films and series") to the same
   groups: Seerr signs in with the Plex account (#1990, #2001).
3. THE FAQ and the note under the tiles SHALL say that Plex and Wishlist use
   the Plex account, not the homelab sign-in.

## Requirement 8: FAQ

**User story:** As a member, I want the everyday questions answered on the
same page, so I do not have to ask for each one.

1. THE portal SHALL render, after "How it works", a fixed FAQ in the
   page's language with these entries, in this order: signing in; changing
   your password or language; a forgotten password; "Access denied"; who
   to ask. Each entry SHALL be collapsed by default and open on its own
   (`<details>`, no JavaScript).
2. THE FAQ SHALL be the same for every user, also with no tiles: what is
   particular to an app is in its "How it works" entry (Requirement 10).
3. THE answers SHALL match the realm: the "Forgot Password?" link on the
   sign-in page (`resetPasswordAllowed`), the account console for a
   password or language change, both public without the tailnet, and the
   brute-force lockout after 10 failures.
4. THE "who to ask" entry SHALL say "the person who created your account"
   and SHALL name no person, e-mail address or phone number, in the page or
   in the repository.

## Requirement 9: What's available

**User story:** As a member, I want to see in numbers what the libraries
hold, so I know what is there before opening an app.

1. UNDER the tiles, the portal SHALL show a row of stat tiles with the
   library totals: films; series, with episodes; e-books; audiobooks, with
   hours of listening; photos, with videos. No music figure while there is
   no music library; no recipe figure while no metric counts Mealie's
   recipes (#2073).
2. EACH figure SHALL show only when the tile of the app it counts shows
   (films and series with Plex, e-books with Calibre-Web, audiobooks with
   Audiobookshelf, photos with Immich), so it follows that tile's group
   filter.
3. THE figures SHALL come from the usage exporter's gauges in Prometheus,
   the ones behind the dashboard's Libraries card plus Immich's library
   totals (`immich_assets`), read by read-only instant queries every 5
   minutes. The portal SHALL hold no credential of the apps and read no
   per-user series.
4. THE figures SHALL be counts only: no title, author, user or library
   name SHALL reach the page.
5. A figure of 100 or more SHALL be rounded down to two significant digits
   with a `+` when that dropped something (542 is "540+"); below 100 it is
   exact. Thousands are grouped by the page's language (`2,700+`,
   `2 700+`).
6. A missing or zero figure SHALL hide its stat; when no figure is
   available, or the last read is older than 24 h, the section SHALL not
   show. A failed read SHALL keep the last figures.

## Requirement 10: How it works

**User story:** As a member, I want to know, app by app, what only I see
and what I share, before I put something in.

1. BEFORE the FAQ, the portal SHALL show "How it works": one entry per
   tile shown, in tile order, saying what is personal and what is shared
   in that app. No entry SHALL show for an app whose tile does not show;
   with no tiles, the block SHALL not show.
2. WHERE an app shares differently with the household (Mealie's meal plans
   and shopping lists, Paperless's household papers), a member of
   `household` SHALL get the household line and everyone else the generic
   line. Each line SHALL be true for its reader and SHALL not describe
   another group.
3. THE lines SHALL match how the apps are set up live (checked on
   2026-12-03: the Paperless personal spaces of #2094, a Mealie household
   of their own for each guest, #2123), and SHALL claim no per-user limit
   that is not set.
4. UNDER its sharing line, EACH app entry SHALL say how to use the app
   outside the browser: which app to install, if any, the server address
   to enter and the sign-in to choose (the app's Keycloak button, the Home
   Assistant device code, or the Plex account), promising only what that
   app's login supports with a homelab account today, as recorded with its
   source in the design
   ([The apps outside the browser](design.md#the-apps-outside-the-browser)).
   Where no app can sign in with the account, the entry SHALL say so and
   point to the website in the browser.
5. THE Plex entry SHALL say that one Plex account can hold several
   profiles (Plex Home) for a shared TV or computer, and that a profile
   does not see what is shared with the account: each person needs their
   own plex.tv account and invitation.
6. NOTHING about Home Assistant SHALL reach a page without the Home
   Assistant tile.
7. THE intro, the "How it works" entries, the note under the tiles and the
   FAQ SHALL run the full width of the page, the width of the header and
   the tile grid, at every breakpoint.

## Non-Functional Requirements

- **Platform**: arm64 pod, single replica, Pod Security `restricted`,
  read-only root filesystem, non-root, no capabilities, distroless image.
- **No new secret in git**: the gate's cookie secret and client secret live
  in SOPS, as for the other `*-sso` proxies.
- **Go style**: Google Go Style Guide, the dashboard's `.golangci.yaml`
  checks (golangci-lint, vet, govulncheck, tests) applied to the new module.
- **Change window**: the tasks that change Keycloak, the shared Gateway or
  add the app merge only Monday to Friday, inside both 08:00-21:00Z and
  08:00-21:00 Zurich (in winter, 09:00-21:00 Zurich; in summer,
  10:00-21:00 Zurich).

## Acceptance Criteria

1. `https://lilalala.com` with no session redirects to Keycloak and back,
   and asks for no second login.
2. A `household` user sees tiles for Immich, Mealie, Audiobookshelf,
   Calibre-Web, Paperless, Home Assistant, Plex and Wishlist, each linking
   to its public address; no user sees a Jellyfin tile.
3. A `relatives` or `friends` user sees tiles for Immich, Mealie,
   Audiobookshelf, Calibre-Web, Paperless (since #2111), Plex and
   Wishlist, and does **not** see Home Assistant.
4. No user, in any group, sees a tile for a theater admin UI (the download
   apps); grepping the rendered pages for the theater hostname or the *arr
   names returns nothing.
5. `/`, `/fr/` and `/es/` render in English, French and Spanish whatever
   the cookie or locale. `/` opened from outside the portal answers `302`
   to `/es/` for a `lang=es` cookie, or with no cookie for a Keycloak
   locale `es` (or `es-PE`), and to `/fr/` likewise; a locale `de` or none
   stays on `/` in English. A click on EN, FR or ES sets `lang`; a
   prefetch, a cross-site link or a request with no Fetch Metadata does
   not. The page has the three `hreflang` alternates and `x-default`.
6. With no theme cookie, `/theme.css` carries both palettes under
   `prefers-color-scheme`; the no-JS toggle link answers `303` to `/` and
   sets a host-only `theme` cookie; the page carries no `<script>`.
7. `GET /` returns `200` with every header of Requirement 5; an unknown path
   returns `404` and `POST /` returns `405`, both with the headers.
8. The portal's access log for a request shows the method, path, status,
   size and duration, and no name, email, group or client address.
9. A unit test reads `access.conf` and the catalogue and fails when an SSO
   entry's groups differ from its `access.conf` line, or when an
   `access.conf` client is neither a tile nor in the not-a-tile list.
10. Two `X-Forwarded-Groups` header lines and one comma-joined line give the
    same tiles; a request with a 16 KiB `Cookie` header returns `200`.
11. The FAQ shows its fixed entries in the page's language, each a closed
    `<details>`, the same for every group set (a unit test); no page or
    repository file names who to ask beyond "the person who created your
    account".
12. `portal-publish` is green after merge: its log shows the cosign verify,
    `gh attestation verify oci://ghcr.io/ned-si/homelab-portal@<digest>
    --owner ned-si` passes, and the `:main` index lists `linux/amd64` and
    `linux/arm64`.
13. Application `portal` is Synced and Healthy; the pod is Running 1/1 with
    0 restarts; the PostSync smoke Job is Complete; `verify-own-images` is
    `pass` and the `portal` policy report has no `fail`.
14. `dig +short lilalala.com @1.1.1.1` equals `dig +short auth.lilalala.com
    @1.1.1.1` (a DNS-only CNAME, not a Cloudflare proxy address), and the
    apex MX records (`mail.protonmail.ch`, `mailsec.protonmail.ch`) and both
    TXT records (`protonmail-verification`, SPF) are unchanged.
15. `http://lilalala.com/` answers `301` to `https://lilalala.com/`.
16. A `household`, `relatives` or `friends` user sees the films, series,
    e-books, audiobooks and photos figures under the tiles, rounded as in
    Requirement 9.5; a user in no group, or only in `HomeAssistantAdmins`,
    sees none; the rendered page holds no title or name from a library.
17. A unit test holds that only `household`, `admins` and
    `HomeAssistantAdmins` see the Home Assistant tile, never `relatives` or
    `friends`, and the realm has no `relatives` or `friends` member in
    those three groups (checked read-only in the admin API).
18. "How it works" shows one entry per tile, in tile order, in the three
    languages, each with its line on using the app outside the browser; a
    `household` user gets the household lines for Mealie and Paperless and
    a `friends` user the others (a unit test); a user with no tiles sees no
    block; no page for no group, `relatives` or `friends` holds "Home
    Assistant", its address or its device-code path (a unit test). At 1920
    and 390 px the text blocks start and end where the header and the tile
    grid do.

## Out of scope

- Any change to how an app authenticates or authorizes a user. The portal
  only links to apps; each keeps its own gate.
- Plex and Jellyfin invitations and their account setup (spec
  friends-media-requests, #1949; #1817 for Jellyfin browser SSO).
- Admin and operator UIs as tiles (Argo CD, Grafana, Headlamp, Hubble,
  SigNoz, Syncthing, the theater admin UIs): the portal is household-facing
  and lists none of them.
- Editing a user's groups or locale: those stay in the Keycloak admin
  console and the account console.
- A public (signed-out) landing page at the apex: the portal is only for
  signed-in members.
- An SLO for the portal: it is a convenience page whose loss blocks no app.
  The exemption is recorded in `product.md` and `docs/sre.md`, next to Argo
  CD and Grafana (task 5).
