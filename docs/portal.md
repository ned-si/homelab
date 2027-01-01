# Household portal

`https://lilalala.com` is the household's start page: a signed-in person
sees one tile per app they can open, what the libraries hold, how each app
works for them, and a short FAQ, in English, French or Spanish. It is
first-party Go code in [`portal/`](../portal/), image
`ghcr.io/ned-si/homelab-portal`, deployed by the Application `portal` from
[`apps/portal/`](../apps/portal/) into namespace `portal`. Its requirements
are Requirement 5 of the area spec
[first-party-sites](../.kiro/specs/first-party-sites/requirements.md#requirement-5-the-household-portal);
the decisions are under [Why it is like this](#why-it-is-like-this).

The portal only links to apps. Each app keeps its own gate or SSO, and the
portal carries no SLO: every app stays reachable at its own name without it
([sre.md](sre.md)).

## How it works

```text
browser ──> Gateway https-apex ──> portal-sso :4180 ──> portal :8080 ──> page
            (lilalala.com)         (oauth2-proxy,        (no credential,
                                    Keycloak client       no session)
                                    portal)                    │
                                                               └──> Prometheus :9090
                                                                    (library counts)
```

| Pod | Image | Listens | Reaches |
| --- | --- | --- | --- |
| `portal-sso` | `quay.io/oauth2-proxy/oauth2-proxy`, pinned by digest | 4180 | DNS, `portal` on 8080, Keycloak (`auth.lilalala.com`) on 443 |
| `portal` | `ghcr.io/ned-si/homelab-portal` | 8080 (page), 9464 (`/metrics`, `/healthz`, `/readyz`) | DNS, Prometheus on 9090 |

`portal web` takes `--addr` (default `:8080`), `--metrics-addr` (default
`:9464`) and `--prometheus-url` (the Deployment sets
`http://kube-prometheus-stack-prometheus.monitoring.svc:9090`); `portal
version` prints the commit.

### The gate and the forwarded identity

The gate is the Deployment `portal-sso` (`apps/portal/sso.yaml`), the
Deployment and Service shape of `apps/syncthing/sso.yaml` with its own
arguments: `--redirect-url=https://lilalala.com/oauth2/callback`,
`--whitelist-domain=lilalala.com`, `--cookie-secure=true`,
`--cookie-samesite=lax`, `--cookie-expire=8760h`, `--cookie-refresh=1h`,
`--skip-provider-button=true`. The session is the user-app one of
`theater-sso` and `seerr-sso`; the hourly refresh ends it within an hour of
the Keycloak session. No path is open without a login (no
`--skip-auth-route`), and the session cookie stays host-only (no
`--cookie-domain`).

Its alpha config, `apps/portal/sso-alpha-config.yaml` (ConfigMap
`portal-sso`, name-hashed so a change rolls the Deployment):

- the upstream `http://portal.portal.svc.cluster.local:8080`;
- provider `keycloak-oidc`, client `portal`, PKCE `S256`, scope
  `openid email profile groups`, `allowedGroups` `admins`, `household`,
  `relatives`, `friends`, and `additionalClaims: [locale]` (Keycloak's
  default `profile` scope maps the user attribute `locale`);
- `injectRequestHeaders`: exactly `X-Forwarded-Groups` (claim `groups`),
  `X-Forwarded-Locale` (`locale`) and `X-Forwarded-Preferred-Username`
  (`preferred_username`), and no token or `Authorization` header.

oauth2-proxy strips any inbound copy of an injected header before setting
it from the session (`preserveRequestValue` defaults to false), so a client
cannot forge the groups. It adds the groups claim once per value, so the
portal gets one `X-Forwarded-Groups` line per group; the `keycloak-oidc`
provider also adds client roles as `role:<client>:<role>`.

A signed-in user in none of the four groups is stopped by Keycloak first
(the `portal` line of `platform/keycloak/realm/access.conf`, "Access
denied"), then by the proxy, so the page never renders for them. The
Keycloak client comes from `portal:household` in `proxy_clients`
(`platform/keycloak/realm/platform.conf`) and its redirect URI and web
origin in `clients.conf`. The secrets are in
`platform/secrets/portal-sso.sops.yaml`: Secret `portal-sso` in `portal`
(`client-secret`, `cookie-secret`) and `keycloak-portal-client` in
`keycloak` (`PORTAL_CLIENT_SECRET`, the same client secret, read by the
realm settings Job).

The portal never sees a password or a token. It trusts the forwarded
headers only because its port admits nothing but the gate and the smoke
Job ([Network policy](#network-policy)).

### Inputs

`cmd/portal/main.go` sets on the `http.Server` the dashboard's timeouts
(`ReadHeaderTimeout` 5 s, `ReadTimeout` and `WriteTimeout` 10 s,
`IdleTimeout` 60 s) and `MaxHeaderBytes: 32 << 10`, four times the
dashboard's, because a request behind the gate carries the split
`_oauth2_proxy_*` session cookies and one header line per group.

| Input | Rule | On failure |
| --- | --- | --- |
| `X-Forwarded-Groups` | every line (`r.Header.Values`, never `Get`, which returns only the first), each split on `,`, trimmed, empty parts dropped; names no app lists, `role:*` included, match nothing | no tiles, the FAQ only (fail closed) |
| `X-Forwarded-Locale` | lower-cased, cut at the first `-` or `_`; used only without a valid `lang` cookie | English |
| `X-Forwarded-Preferred-Username` | the greeting only, cut at 64 bytes on a rune boundary, escaped by `html/template`, never logged | a greeting without a name |
| `theme` cookie | `light` or `dark` | both palettes |
| `lang` cookie | `en`, `fr` or `es` | the locale, then English |
| method | `GET` or `HEAD` | `405`, `Allow: GET, HEAD` |
| path | the [routes](#routes) | `404` in the path's language |

### Routes

| Route | Answer |
| --- | --- |
| `/`, `/fr/`, `/es/` | `200`, the page in English, French or Spanish, `Cache-Control: no-store`; `/` arriving from outside the portal: `302` to the remembered language |
| `/fr`, `/es` | `301` to `/fr/`, `/es/` |
| `/`, `/fr/` or `/es/` + `set-theme/light/` or `set-theme/dark/` | `303` to that language's page |
| `/theme.css` | `200`, the palette by cookie, `Cache-Control: no-store`, `Vary: Cookie` |
| the hashed stylesheet path | `200`, `layout.css` and `portal.css` concatenated at start, with an `integrity` attribute, `Cache-Control: public, max-age=31536000, immutable` |
| `/assets/tiles/<ID>.svg` | `200`, `image/svg+xml`, `Cache-Control: public, max-age=86400` |
| anything else | `404`, in the language of its prefix |

Every response carries the headers of [Response headers](#response-headers)
and an ETag; `If-None-Match` gets `304`.

### Tiles

The catalogue is the table `apps` in `portal/internal/web/catalogue.go`, in
page order. A tile shows when one of the user's groups is in the entry's
groups:

| ID | Tile | Links to | Groups |
| --- | --- | --- | --- |
| `immich` | Immich | `https://media.lilalala.com` | `admins household relatives friends` |
| `mealie` | Mealie | `https://cook.lilalala.com` | `admins household relatives friends` |
| `audiobookshelf` | Audiobookshelf | `https://audiobooks.lilalala.com` | `admins household relatives friends` |
| `calibre-web` | Calibre-Web | `https://read.lilalala.com` | `admins household relatives friends` |
| `paperless` | Paperless | `https://archive.lilalala.com` | `admins household relatives friends` |
| `home-assistant` | Home Assistant | `https://home.lilalala.com` | `admins HomeAssistantAdmins household` |
| `evcc` | evcc | `https://charge.lilalala.com` | `admins household` |
| `plex` | Plex | `https://app.plex.tv` | `admins household relatives friends` |
| `seerr` | Wishlist | `https://wishlist.lilalala.com` | `admins household relatives friends` |

- The groups of an app with a Keycloak client equal its `access.conf`
  line exactly, per-app admin groups included.
- Plex links to plex.tv, because Plex access is granted there, not by a
  Keycloak group. Wishlist (Seerr) signs in with the Plex account, so it
  takes the Plex tile's groups.
- The download apps (`theater.lilalala.com`, the *arr apps, qBittorrent,
  LazyLibrarian) are not in the table, so they can never render. Jellyfin,
  a backup of Plex, is not a tile.
- The tile filter is a display convenience, not the authorization
  boundary: a tile shown in error still leads to the app's own gate.

`portal/internal/web/catalogue_test.go` (`TestCatalogueMatchesAccessConf`)
reads `platform/keycloak/realm/access.conf` (a missing file fails it) and
fails when:

1. an entry with a client differs from that client's `access.conf` line;
2. an entry without a client is not `plex` or `seerr` with the fixed groups
   above;
3. an `access.conf` client is neither an entry nor in `notTiles` (`argocd`,
   `grafana-oauth`, `theater-sso`, `headlamp`, `hubble`, `syncthing`,
   `portal`), so a new client fails CI
   until it is a tile or listed on purpose;
4. an entry links `theater.lilalala.com` or any name or description matches
   `sonarr|radarr|lidarr|prowlarr|bazarr|lazylibrarian|qbittorrent`.

`TestHomeAssistantHouseholdOnly` holds that only `household`, `admins` and
`HomeAssistantAdmins` see Home Assistant, and `TestNoHomeAssistantText` that
nothing about it reaches a page without its tile.

Each tile has an illustration, `portal/internal/web/assets/tiles/<ID>.svg`,
drawn for the portal (a gradient disc and a white pictogram), not the app's
logo, so no trademark guideline applies and the repository's licence covers
it. It is the tile's CSS background, cut by the right edge; the text keeps
a right padding clear of it in both themes and at 390 px (`TestTileArt`
checks one per tile, linked by the stylesheet and served as
`image/svg+xml`). A note under the tiles says to choose the Keycloak button
when an app also offers its own sign-in, except Plex and Wishlist, which use
the Plex account.

### What's available

Under the tiles, a row of stat tiles gives the library totals. The portal
reads them from Prometheus with read-only instant queries
(`portal/internal/library/`), the gauges of `platform/usage-exporter/`,
which counts with its own credentials and publishes no title, user or
library label. The portal holds no credential of the apps and never queries
a per-user series.

| Stat | Shown with the tile of | Query |
| --- | --- | --- |
| films | Plex | `plex_library_items{share="full",kind="films",type="movie"}` |
| series, with episodes | Plex | `kind="series"`, `type="show"` and `type="episode"` |
| anime, with episodes | Plex | `kind="anime"`, `type="show"` and `type="episode"` |
| e-books | Calibre-Web | `calibre_web_books` |
| audiobooks, with hours of listening | Audiobookshelf | `audiobookshelf_items`; `floor(audiobookshelf_duration_seconds / 3600)` |
| photos, with videos | Immich | `immich_assets{type="photo"}`, `{type="video"}` |

- Each query is `max(last_over_time(<metric>[1h]))`: `max`, not `sum`,
  because a new exporter pod is a new series while the old one stays in the
  look-back. `immich_assets` is the server's library total.
- A goroutine reads every figure at start and every 5 minutes (the
  exporter's interval), 10 s per query. The page renders from the last
  figures in memory and never waits on Prometheus. A failed read logs
  `library query failed` with the figure's name and keeps the last figures;
  figures older than 24 h are dropped. Without `--prometheus-url` there is
  no section.
- A value that is NaN, negative or above 10,000,000 counts as none. A stat
  shows only when its app's tile shows and its figure is above 0.
- From 100 on, a figure is rounded down to two significant digits, with `+`
  when that dropped something (542 is "540+"); below 100 it is exact.
  Thousands are grouped with `,` in English and a narrow no-break space in
  French and Spanish.
- Members of `kids` (`household/kids` in `groups.conf`) also see how many of
  each the label-filtered Plex share holds (`share="filtered"`,
  [theater.md](theater.md#french-libraries)); display only, Plex enforces
  the share.
- There is no music figure while there is no music library, and no recipe
  figure while no metric counts Mealie's recipes (#2073).

### How each app works

Before the FAQ, "How it works" has one entry per tile shown, in tile
order: what is personal and what is shared in that app (`how.<ID>` in
`portal/internal/web/i18n.go`), then how to use it outside the browser
(`how.<ID>.apps`). Where the household shares differently (Mealie's meal
plans and shopping lists, Paperless's household papers), a member of
`household` gets `how.<ID>.household` instead; an `admins` member outside
`household` gets the other line. Every line is true for its reader and
describes no other group. With no tiles there is no block
(`TestHowFollowsTiles`). The intro, these entries, the note under the
tiles and the FAQ have no `max-width` of their own: they run the full
width of `main`, as the header and the tile grid do, at every breakpoint
(`portal/internal/web/assets/portal.css`; checked by hand at 1920 and
390 px).

The facts behind the sharing lines:

- **Mealie**: the one group `Home` holds every recipe; a recipe belongs to
  its creator's household and other households cannot edit it
  (`lock_recipe_edits_from_other_households`). Ratings are averaged over
  the users, favourites are per user, and meal plans and shopping lists
  belong to their creator's household. New SSO users land in `Guests`, and
  the hourly `mealie-households` CronJob moves each into a household of
  their own, so a guest's plans and lists are theirs alone; household
  members are moved to `Family` by hand
  ([add-a-person](runbooks/add-a-person.md)).
- **Paperless**: every account has its own documents; the household's
  readers read the editors' documents unless tagged `private`
  ([paperless.md](paperless.md)).
- **Calibre-Web** keeps read status, shelves and reading position per user;
  **Audiobookshelf** keeps progress, bookmarks and playlists per user, and
  every account sees every library. **Home Assistant** is gated to the
  household.
- **Plex**: the two versions of a film are the quality profiles
  `HD-Original` and `HD-Kids-FR` ([theater.md](theater.md#quality-profiles)),
  the 2 remote screens are `WanPerUserStreamCount`
  ([theater.md](theater.md#plex-remote-streams)). A share goes to one
  plex.tv account; profiles in that account's Plex Home do not inherit it,
  so each person needs their own account and invitation. The Plex and
  Wishlist texts are in the operator's own wording, without technical
  terms.
- **Seerr**: users may request, with auto-approve, and do not see other
  users' requests (`apps/seerr/settings.yaml`).

The outside-the-browser lines promise only what each app's login supports
for an account created by a Keycloak login, which has no local password in
any app. Re-check this table when an app's login changes (a new major, a new
redirect URI, Kobo sync turned on):

| App | Outside the browser | Source |
| --- | --- | --- |
| Immich | The mobile app does the OAuth login ("Login with OAuth"): `app.immich:///oauth-callback` is in the `immich` client's redirect URIs | `platform/keycloak/realm/clients.conf`, [Immich OAuth docs](https://docs.immich.app/administration/oauth/) |
| Mealie | No official app; the web app installs to the home screen | Mealie's site and repository |
| Audiobookshelf | The official app does OpenID through `/auth/openid/mobile-redirect`; the server allows only `audiobookshelf://oauth`, so third-party apps cannot. On Google Play; on iOS a TestFlight beta that is full | `clients.conf`, [ABS OIDC docs](https://audiobookshelf.org/docs/documentation/server-management/oidc-authentication/) |
| Calibre-Web | OPDS and KOReader sync need the local password, which OAuth accounts lack; Kobo sync and remote login are off | [CWA #1269](https://github.com/crocodilestick/Calibre-Web-Automated/issues/1269) |
| Paperless | No app login flow for SSO accounts; apps need a password or a hand-copied API token | [swift-paperless #50](https://github.com/paulgessinger/swift-paperless/issues/50) |
| Home Assistant | hass-oidc-auth (pinned in `apps/home/home-assistant.yaml`) signs the companion app in with a device code at `/auth/oidc/device` | [hass-oidc-auth FAQ](https://github.com/christiaangoossens/hass-oidc-auth/blob/main/docs/faq.md) |
| Plex | A free Plex account added to the server by the operator, in the Plex app or on `app.plex.tv` | [add-a-person](runbooks/add-a-person.md) |

evcc and Wishlist have no such line: both are used in the browser.

### FAQ

After "How it works", a fixed FAQ, the same for everyone, also with no
tiles (`TestFAQSameForAll`). Each entry is a closed `<details>` whose
question is the `<summary>`, so each opens on its own without JavaScript.
The strings are `faq.*` in `i18n.go`; English is the source.

| Entry | Substance | Fact behind it |
| --- | --- | --- |
| Signing in | One account opens every app on the page except Plex and Wishlist; the temporary password at the first sign-in; the language selector | |
| Changing your password or language | The account console, `https://auth.lilalala.com/realms/homelab/account/` | Public on `auth.lilalala.com`; only the admin console and `/realms/master` are tailnet-only (`platform/keycloak/httproute.yaml`) |
| Forgotten password | "Forgot Password?" on the sign-in page; the lockout after 10 wrong passwords | `resetPasswordAllowed`; `failureFactor=10` in `platform/keycloak/realm/sessions.conf` |
| "Access denied" | That app is not one of yours; it counts towards the lockout | [add-a-person](runbooks/add-a-person.md) |
| Who to ask | The person who created your account | |

The last entry names no person, e-mail address or phone number, on the page
or in the repository, which is public.

### Language

The path decides the language: `/` English, `/fr/` French, `/es/` Spanish.

- The EN, FR and ES links at the top point to those paths, each named in its
  own language, the current one with `aria-current="true"`; the head has the
  three `hreflang` alternates on `https://lilalala.com` and `x-default` on
  `/` (`TestLanguagePaths`).
- A click on one of the portal's own links (`Sec-Fetch-Site: same-origin`,
  `Sec-Fetch-User: ?1`, no `Sec-Purpose`) remembers the language in a
  host-only cookie `lang=<code>; Path=/; Max-Age=31536000; Secure; HttpOnly;
  SameSite=Lax` (`TestLangCookie`).
- `/` opened from outside the portal (`Sec-Fetch-Site` `none`, `same-site` or
  `cross-site`: typed, a bookmark, a shared link, the return from Keycloak)
  answers `302` with `Cache-Control: no-store` to the remembered language:
  the `lang` cookie, else the Keycloak locale, when that is `fr` or `es`
  (`TestPickLocale`). A click on EN arrives `same-origin` and stays English,
  and a browser without Fetch Metadata never redirects. `/fr/` and `/es/`
  never redirect: the address wins.
- The theme links and the 404 page keep the path's language:
  `/fr/set-theme/dark/` answers `303` to `/fr/`, and `/fr/nope` is a French
  `404` linking `/fr/`.

The French and Spanish strings are written by the implementer and
published without waiting for review. The French follows the
[translation conventions](website.md#translation-conventions), with
anglicised words (merge, pull request, release, logs) upright and "le CI";
no string says "family homelab". `TestCatalogues` fails on a key missing in
French or Spanish, a key not in English, an FAQ entry or app without its
strings, an em dash or "family homelab".

### Theme

The dashboard's endpoint ([website.md](website.md#theme)), with two
differences: without a cookie the page follows the device, and the cookie is
host-only.

- `/set-theme/light/` and `/set-theme/dark/` under the page's language
  prefix answer `303` to that language's page with `Cache-Control:
  no-store`. The cookie is written only on a click, by the dashboard's
  `themeClick` rule (no `Sec-Purpose`; `Sec-Fetch-Site` `same-origin`,
  `same-site`, `none` or absent). Any other path under `/set-theme/` is
  `404` (`TestSetTheme`).
- The cookie is `theme=light` or `theme=dark`, `Path=/; Max-Age=31536000;
  Secure; HttpOnly; SameSite=Lax`, with no `Domain`, so no household app
  receives it.
- `/theme.css` with `light` or `dark` is that palette; with no cookie or
  any other value it holds both, under `@media (prefers-color-scheme:
  light)` and `(prefers-color-scheme: dark)` (`TestThemeStylesheet`, the
  golden `theme-*.golden.css`).

The palette and layout are the site's copies
([website.md](website.md#palette)); the gate forwards `Cookie` and
`Set-Cookie` unchanged.

### Response headers

The portal sets on every response, and the HTTPRoute `portal`
(`apps/portal/httproute.yaml`) sets the same values, so a regression in
one layer still leaves them in place (`TestHeaders`,
`portal/internal/web/testdata/headers.golden`):

| Header | Value |
| --- | --- |
| `Content-Security-Policy` | `default-src 'none'; style-src 'self'; img-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; upgrade-insecure-requests` |
| `Strict-Transport-Security` | `max-age=31536000; includeSubDomains`, no `preload` |
| `X-Content-Type-Options` | `nosniff` |
| `X-Frame-Options` | `DENY` |
| `Referrer-Policy` | `strict-origin-when-cross-origin` |
| `Permissions-Policy` | `camera=(), microphone=(), geolocation=(), payment=(), usb=()` |
| `Cross-Origin-Opener-Policy` | `same-origin` |

There is no script source: the page has no JavaScript. HSTS served from the
apex makes browsers use HTTPS for every `*.lilalala.com` name for a year,
which matches the Gateway, where every household name is HTTPS only. The
route's CSP also applies to oauth2-proxy's own pages, such as its `403`,
which therefore render unstyled; they are rare, as Keycloak's "Access
denied" normally comes first.

The access log line holds method, path, status, bytes and duration only:
no name, e-mail, group, client address, user agent, referrer or query
string (`TestAccessLog`). A render error logs the path only.

## Files

| Path | Holds |
| --- | --- |
| `portal/cmd/portal/` | `portal web` and `portal version`, the flags, the `http.Server` limits (`TestHeaderLimit`: 16 KiB of cookie is `200`, 40 KiB `431`) |
| `portal/internal/web/` | `web.go` (the `Server`, templates parsed and CSS hashed at start), `public.go` (routes, theme, headers, access log), `catalogue.go`, `identity.go`, `stats.go`, `i18n.go` (the `en`, `fr`, `es` catalogues, FAQ included), `templates/`, `assets/` (the layout and palette copies, `portal.css`, `tiles/`), `testdata/` (golden pages per group set and language, `notfound`, `/theme.css` per cookie, `headers.golden`) |
| `portal/internal/library/` | The Prometheus queries, the 5-minute refresh, the last figures |
| `portal/internal/metrics/` | The dashboard web role's request counter and duration histogram |
| `portal/.golangci.yaml`, `portal/Dockerfile` | Copies of the dashboard's: the Google Go Style Guide checks; `golang:1.27-trixie` cross-compiling to `gcr.io/distroless/static-debian13:nonroot` |
| `scripts/ci/portal-check.sh` | The `portal` job |
| `.github/workflows/portal-publish.yaml` | Build, smoke, attest, sign, tag `:main` |
| `apps/portal/` | ServiceAccount, the two Deployments and Services, the alpha config, the HTTPRoute, `network-policy.yaml`, `podmonitor.yaml`, the PostSync smoke patch |
| `clusters/homelab/apps/portal.yaml` | The Argo CD Application, project `apps` |
| `infrastructure/network-policies/57-portal.yaml` | The egress allow-lists |
| `infrastructure/gateway/certificate-lilalala-apex.yaml`, `gateway.yaml` (`http-apex`, `https-apex`), `http-redirect.yaml` | The apex |
| `platform/keycloak/realm/{platform,access,clients}.conf`, `platform/secrets/portal-sso.sops.yaml` | The Keycloak client and its secrets |

## Build, release and verify

- **CI.** `scripts/ci/portal-check.sh`, a copy of `dashboard-check.sh`:
  `go mod verify` and tidy, golangci-lint, `go vet`, govulncheck,
  `go test -race`, `go build` and the builder image's Go version. It runs
  when a change touches `portal/`, `platform/keycloak/realm/access.conf`,
  `groups.conf`, the script or `portal-publish.yaml`, so a new
  `access.conf` client fails CI until the catalogue handles it; otherwise it
  prints `portal: nothing the portal reads changed; skipped`.
- **Publish.** On a merge that touches `portal/` or the workflow,
  `portal-publish.yaml` builds `linux/arm64` and `linux/amd64` with an SBOM
  and provenance, runs the image as the cluster does (read-only root,
  non-root: `version`, `GET /` with every header of `headers.golden`,
  `POST /` `405`, a missing path `404`, `/healthz` `200`), signs it keyless
  with cosign, verifies the signature and only then tags the digest
  `:main`. A failure deploys nothing; the running image stays.
- **Deploy.** Renovate's rule "Deploy each new portal image at once"
  (`.github/renovate.json5`) opens the digest pull request for
  `apps/portal/deployment.yaml`.
- **Verify.** The image is in `ci/image-signers.yaml`, and Kyverno's
  `verify-own-images` checks its signature and provenance in the cluster
  ([homelab-dashboard.md](homelab-dashboard.md#signature-verification-in-the-cluster)).

```sh
gh attestation verify oci://ghcr.io/ned-si/homelab-portal@<digest> --owner ned-si
```

Expected: `Verification succeeded!` for the digest in
`apps/portal/deployment.yaml`.

## Kubernetes

Namespace `portal` runs under Pod Security `restricted`: both pods are
non-root (65532), with a read-only root filesystem, no capabilities,
seccomp `RuntimeDefault` and no ServiceAccount token. `portal` has
`GOMEMLIMIT` at 80% of its memory limit. Its metrics and probes use port
9464, which the gate cannot reach; `apps/portal/podmonitor.yaml` scrapes
it. There is no public probe and no paging alert: a failure shows as the
app degrading in Argo CD, which the automatic rollback handles. Pod logs
are read with `kubectl -n portal logs`.

After every sync, the PostSync smoke Job fetches `http://portal:8080/`
(with no identity headers, so the no-tile page) with and without an 8 KB
cookie, and `http://portal-sso:4180/ping`. A full browser login against
Keycloak is checked by hand.

### Network policy

The ingress rules that the header trust depends on ship with the app;
the namespace's egress allow-lists and enforcement switch are in
`infrastructure/network-policies/`, as for Syncthing
([networking.md](networking.md#network-policy)).

| Policy | File | Allows |
| --- | --- | --- |
| `portal` (sync wave `-1`) | `apps/portal/network-policy.yaml` | In: 8080 from `portal-sso` and `postsync-smoke`; 9464 from Prometheus; `host` for the probes |
| `portal-sso` (sync wave `-1`) | the same | In: 4180 from `ingress` and `remote-node` (the Gateway's traffic can arrive SNATed) and from `postsync-smoke`; `host` |
| `portal-egress` | `57-portal.yaml` | Out: Prometheus on 9090 (admitted by the `prometheus` policy of `88-monitoring.yaml`) |
| `portal-sso-egress` | the same | Out: DNS, `portal` on 8080, `world` and `ingress` on 443 (Keycloak at `auth.lilalala.com`, the WAN address or the Gateway) |
| `postsync-smoke` | the same | Out: DNS, `portal` on 8080, `portal-sso` on 4180 |
| `enforce-default-deny` | `90-enforcement.yaml` | Both directions enforced; probes in from `host` and `remote-node`, DNS out |

The switch admits `host` and `remote-node` to every port, as in every
enforced namespace, so a host-network process on a node could reach 8080
and send forged identity headers. That changes only which tiles render; it
grants no access, the same as for the Syncthing GUI.

### The apex

`lilalala.com` has its own Gateway listeners, `http-apex` and `https-apex`,
and its own Certificate `lilalala-apex` (Secret `lilalala-apex-tls`);
`http-apex` is a parent of `gateway/https-redirect`, so plain HTTP answers
`301` to HTTPS ([networking.md](networking.md#lilalalacom-apex)). The DNS
record is a hand-made `lilalala.com CNAME auth.lilalala.com`, DNS only,
next to the ProtonMail MX, SPF and verification records; the HTTPRoute has
no external-dns annotation ([networking.md](networking.md#dns)).

```sh
dig +short lilalala.com @1.1.1.1; dig +short auth.lilalala.com @1.1.1.1
dig +short MX lilalala.com @1.1.1.1
curl -sI -m 10 http://lilalala.com/ | grep -iE '^HTTP|^location'
```

Expected: the same address twice; `mail.protonmail.ch` and
`mailsec.protonmail.ch`; `301` with `location: https://lilalala.com:443/`.

## Error handling

| Failure | What happens |
| --- | --- |
| A template fails to parse at start | `web.New` returns the error, `main` logs it and exits non-zero; the pod crash-loops, Argo CD shows the app Degraded and the automatic rollback reverts the merge |
| A render fails on a request | The partial page is discarded, `500` with the header set, the path logged (no identity); the pod stays up |
| No identity headers | Not an error: no tiles, English, no name; the smoke Job always sees this page |
| Request headers over 32 KiB | `net/http` answers `431` before the handler; clearing the site's cookies fixes it |
| Prometheus unreachable | The last figures stay, `library query failed` in the log; after 24 h the section hides |
| Keycloak unreachable | The gate answers its own `5xx`; the portal's `/healthz` stays `200` |
| Bad alpha config | oauth2-proxy exits at start and crash-loops; Degraded, rolled back |
| Client secret mismatch | The callback fails with `500` from the gate; the realm settings Job's `client portal secret` check reports it |
| Gate down | The Gateway answers `503`; the portal Service is not exposed |

## Why it is like this

- **A separate module and image, not a dashboard role.** The dashboard is
  anonymous and public, holds a signed snapshot and is built to hold no
  credential and keep no session. The portal is per user, behind SSO, and
  renders from a forwarded identity. A third role in the dashboard binary
  would widen its blast radius and blur that guarantee for no gain, since
  the two share no runtime data. A static Hugo page in `homelab-site`
  cannot read the user's groups or language without JavaScript, which is
  ruled out. Reuse is by copying the proven patterns (the layout CSS, the
  i18n approach, the theme endpoint, the header set, the HTTP metrics), as
  between `site/` and `dashboard/`, not by a shared library.
- **Behind oauth2-proxy, trusting forwarded headers.** The same pattern as
  the Syncthing, Headlamp and Hubble UIs: the login and the OIDC
  code exchange stay in Keycloak and the proxy, and the portal never
  handles a password or a token. The trust rests on the network policy,
  which ships with the app.
- **The download apps left out of the catalogue.** "Never show" is
  enforced structurally and asserted by a test, not by a group filter that
  a realm change could widen. Seerr's tile takes the Plex tile's groups,
  because it signs in with the Plex account.
- **Catalogue groups copied from `access.conf`, cross-checked.** The portal
  owns which tiles show; Keycloak and each app's gate own who gets in. The
  test and the `access.conf` trigger stop the two from drifting.
- **Library counts from Prometheus.** usage-exporter already reads the apps
  with its own credentials and publishes counts only, so the portal needs
  no app credential and can show no title or name.
- **The language in the path, remembered by a click.** A shared link opens
  in the sender's language. Rejected: the cookie or the locale choosing the
  language of `/` itself, which would show a shared `/` in the reader's
  language. Without a remembered language the page is English, also for
  a user with no `locale` attribute, for whom the realm's sign-in pages
  use `default_locale=fr` (`platform/keycloak/realm/platform.conf`).
- **A host-only theme cookie.** A `Domain=lilalala.com` cookie would reach
  every household app. Until a reader picks a theme, the page follows the
  device.
- **Its own apex certificate**, not a SAN on `wildcard-lilalala`: adding the
  SAN would reissue, with `rotationPolicy: Always`, the certificate every
  household app serves. One certificate per extra host is the repository's
  pattern.
- **A DNS-only CNAME to `auth.lilalala.com`**: external-dns cannot own an
  apex record (its TXT registry name would be outside the zone), a hand-made
  A record would go stale at the next WAN change, and the portal cannot
  work without Keycloak, so `auth` exists as long as the portal does. The
  same as the `nedsi.io` apex.
- **No SLO.** A convenience page whose loss blocks no app, next to Argo CD
  and Grafana ([sre.md](sre.md)).
