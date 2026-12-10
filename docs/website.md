# Website

The public pages: the landing page at `https://nedsi.io/`
(`apps/website/landing/`, a ConfigMap), the blog at `https://blog.nedsi.io/`
(`site/`, Hugo, in the `homelab-site` image), the dashboard at
`https://homelab.nedsi.io/` (`dashboard/`, [homelab-dashboard.md](homelab-dashboard.md)),
the tech radar at `https://techradar.nedsi.io/` ([techradar.md](techradar.md))
and the drum charts at `https://charts.nedsi.io/` (rendered by the Go
generator in `drumcharts/` into the `homelab-site` image,
[drum-charts.md](drum-charts.md)).
Every page comes in a dark and a light theme and in English and French.
The theme and the languages are Requirement 4 of the area spec
[first-party-sites](../.kiro/specs/first-party-sites/requirements.md#requirement-4-one-theme-and-two-languages-on-every-public-page);
the rest is in the change spec [.kiro/specs/public-website/](../.kiro/specs/public-website/).

## Shared layout

Every public page uses one container, header, navigation bar and footer
geometry, so switching pages never moves the nav or the content edge.

| What | Value |
| --- | --- |
| Container | `body`: `max-width: 72rem`, padding `1.5rem 1.25rem 3rem`, centred |
| Font | `1.0625rem/1.6 system-ui, -apple-system, "Segoe UI", sans-serif` |
| Header | `<header class="site">`: `<nav class="site" aria-label="Site">` with Home, Blog, Homelab, Tech radar, Charts, About, then `<p class="prefs">` at the top right with the language and theme toggles |
| Blog text | `main > .prose`, `max-width: 44rem`, from the container's left edge |

Rules:

- The layout is defined once, in `site/assets/css/layout.css`. Edit only
  that file, then run `task site:layout-sync`: it copies it to
  `apps/website/landing/layout.css`,
  `dashboard/internal/web/assets/layout.css`,
  `techradar/internal/radar/assets/layout.css`,
  `apps/website/techradar/layout.css`,
  `drumcharts/internal/site/assets/layout.css` and
  `portal/internal/web/assets/layout.css`. `scripts/ci/site-check.sh`
  fails when a copy differs, except the portal's, which it does not
  list yet (#2444).
- A page's own stylesheet (`main.css`, `syntax.css`, `landing.css`,
  `dashboard.css`, `techradar.css`) holds its own components, never a
  rule of `layout.css` and never a colour ([Palette](#palette)).
- The nav links are `NAV` in `scripts/ci/site_markup.py`, one list per
  language ([Navigation](#navigation)); the check fails when a page's nav
  differs from the list of its language (only `aria-current` may differ).
- `scripts/ci/layout-check.sh <built blog>`, a step of the `site` job,
  renders the landing page, the blog home, About, privacy, the newest
  article, the dashboard's fixture page and the tech radar in the pinned
  `chrome-headless-shell` at 1920x1080 and 390x844, and fails when the
  container, the nav or the preferences differ by more than 1 px from the
  landing page. The French landing page, blog home, About and privacy
  pages are compared with the French landing page, because the French
  link texts are longer. Switching the theme moves nothing, because the
  palette holds no layout.
  Locally: `CHROME=<a Chrome binary> scripts/ci/layout-check.sh <dir>` after
  `SITE_OUT=<dir> scripts/ci/site-check.sh --all`.

A layout change reaches the blog, the drum charts and the dashboard with
their next image deploys (digest bumps of `homelab-site` and
`homelab-dashboard`); the landing page and the tech radar are live with
the merge.

### Markup

The preferences sit in `header.site`, after `nav.site`, at the top right.
`layout.css` makes `header.site` a flex row with
`justify-content: space-between` and `.prefs` a flex row with a `0.75rem`
gap, colours `.prefs a` with `var(--fg)` and no underline, sizes the
icons, gives them the focus ring of `nav.site a`, and defines the
visually hidden class `.vh`.

```html
<header class="site">
<nav class="site" aria-label="Site">...</nav>
<p class="prefs">
<a class="lang" href="https://blog.nedsi.io/fr/about/" hreflang="fr" lang="fr-CH" aria-label="Français">FR</a>
<a class="to-light" href="/set-theme/light/about/" rel="nofollow" title="Light theme, remembered with a cookie"><svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">...</svg><span class="vh">Light theme</span></a>
<a class="to-dark" href="/set-theme/dark/about/" rel="nofollow" title="Dark theme"><svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">...</svg><span class="vh">Dark theme</span></a>
</p>
</header>
```

- The icons are inline SVG paths (a sun, a crescent moon) coloured with
  `currentColor`. They use no `style` attribute and load no file, so the
  CSP holds.
- The palette hides the link to the theme already shown with
  `display: none`, which also removes it from the accessibility tree: a
  screen reader hears one link, "Light theme" or "Dark theme". Without
  CSS both links show and both work.
- The theme links carry the page's own path; a 404 page uses its
  language's home (`/` or `/fr/`).
- The language switch shows only the other language. Its `aria-label` is
  that language's name in that language, which the visible "FR" or "EN"
  starts (WCAG 2.5.3).
- French: "Thème clair, mémorisé dans un cookie", "Thème sombre", and
  `<a class="lang" href=".../about/" hreflang="en" lang="en-GB" aria-label="English">EN</a>`.

`site_markup.py` checks this markup on every rendered page: one
`<p class="prefs">` after the nav, the sun then the moon, their targets,
`rel="nofollow"`, titles, hidden names, one `a.lang` and no
`aria-current` in `.prefs`.

## Theme

Dark is the default for everyone, whatever the reader's system setting.
The sun and moon icons in the preferences are plain links; there is no
JavaScript. Every page links `/theme.css` after its own stylesheet, and
its theme links carry the page's own path (`/set-theme/light/fr/about/`).
The HTML is the same in both themes, so only `/theme.css` varies by
cookie and the pages keep their caching and ETags.

### How the theme is served

| Request | Response |
| --- | --- |
| `GET /theme.css`, no cookie or any value other than `light` | `200`, the dark palette, `Cache-Control: no-store`, `Vary: Cookie` |
| `GET /theme.css`, `Cookie: theme=light` | `200`, the light palette, the same headers |
| `GET /set-theme/light<path>` | `303`, `Location: <path>`, `Cache-Control: no-store`, sets the [cookie](#cookie) |
| `GET /set-theme/dark<path>` | `303`, `Location: <path>`, `Cache-Control: no-store`, deletes the cookie (`Max-Age=0`) |
| Either, with `Sec-Fetch-Site` other than `same-origin`, `same-site` or `none`, or with any `Sec-Purpose` | `303`, no `Set-Cookie`: a cross-site navigation or a prefetch changes nothing |
| `/set-theme/` with another theme, or a `<path>` outside `^/[A-Za-z0-9._~/-]*$` | `404`, the host's not-found page, no `Set-Cookie` |

`<path>` is built into the HTML at render time. The allowed characters
cover every path the hosts serve, because French pages keep the English
slugs. A `%0d%0a` decodes outside the set, so it cannot add a header; a
`%5c` decodes to `\`, which browsers read like `/`, and is outside the set
too. The `Location` always starts with exactly one `/` on the same host:
nginx merges slashes before matching, and Go refuses a path that starts
with `//`.

A `GET` that sets a cookie is acceptable here: it changes only how the
reader's own next page looks, and only a click sets it. Browsers send
`Sec-Fetch-Site: same-site` or `same-origin` on a click from a `nedsi.io`
page and `none` on a typed address; a browser that sends no Fetch
Metadata counts as a click. Every theme link carries `rel="nofollow"`,
and the blog's `robots.txt` (`site/layouts/robots.txt`) has
`Disallow: /set-theme/`.

| Host | `/theme.css` and `/set-theme/` |
| --- | --- |
| `nedsi.io`, `blog.nedsi.io`, `techradar.nedsi.io`, `charts.nedsi.io` | nginx: the maps `$theme`, `$theme_click` and `$theme_cookie` in `apps/website/nginx.conf`, the locations in `apps/website/theme.conf` (a key of ConfigMap `website-nginx`), included by each server block ([nginx](#nginx)) |
| `homelab.nedsi.io` | Go: `route` and `setTheme` in `dashboard/internal/web/public.go`, over the embedded palette copies ([Go web role](#go-web-role)) |

The household portal at `lilalala.com` uses the same endpoint with a
host-only cookie and the device's theme as the default
([portal.md](portal.md#theme)).

Known limits, accepted:

- A browser that refuses cookies stays dark, and the sun reloads the
  page unchanged.
- `task site:serve` (`hugo server`) has no nginx. Hugo also publishes
  `/theme.css` as a copy of the dark palette, so the preview and the
  layout check's static copies are styled; the toggle answers `404`
  locally.
- A page restored from the back/forward cache keeps the old theme until
  it reloads.

Check it live:

```sh
curl -sI https://blog.nedsi.io/theme.css | grep -iE 'cache-control|vary'
curl -s -H 'Cookie: theme=light' https://blog.nedsi.io/theme.css | grep color-scheme
curl -sI https://blog.nedsi.io/set-theme/light/about/ | grep -iE '^location|^set-cookie'
```

Expected: `cache-control: no-store` and `vary: Cookie`; `color-scheme:
light;`; `location: /about/` and the `set-cookie` line of [Cookie](#cookie).
The same works on the other hosts. CI runs these cases against the real
nginx config (`scripts/ci/site-serve-check.sh`) and the dashboard's
handler tests (`TestThemeStylesheet`, `TestSetTheme`); the website's
PostSync smoke runs them through the Gateway after every sync, on each
nginx host: `/theme.css` with and without the cookie, both endpoints,
`Sec-Fetch-Site: cross-site` and `Sec-Purpose: prefetch`, another theme,
`%5c`, `%0d%0a` and `//example.com/`. A smoke case for pages that come
from the `homelab-site` image merges with or after the digest bump that
deploys them ([testing](testing.md#4-deploy-time-smoke-tests)).

### nginx

The maps in the `http` block of `apps/website/nginx.conf`:

- `$theme` is `light` for `$cookie_theme` `light`, else `dark`.
- `$theme_click` is `1` when `Sec-Fetch-Site` is empty, `same-origin`,
  `same-site` or `none` and `Sec-Purpose` is empty.
- `$theme_cookie` is the `Set-Cookie` value for a click on
  `/set-theme/light/` (set) or any other `/set-theme/` path (delete), and
  empty otherwise. `add_header` with an empty value sends no header, so a
  request that is not a click gets the `303` without `Set-Cookie`.
- `$not_found` is `/fr/404.html` under `/fr/`, else `/404.html`: the
  blog's `error_page 404 $not_found;` gives a missing French path the
  French 404 page.

`apps/website/theme.conf`, included by every nginx server block:

- `location = /theme.css` sets `Cache-Control: no-store` and
  `Vary: Cookie`, then `try_files /theme-$theme.css =404`.
- `location ~ "^/set-theme/(?:light|dark)(?<back>/[A-Za-z0-9._~/-]*)$"`
  adds `Set-Cookie: $theme_cookie` and `Cache-Control: no-store` and
  returns `303 $back`. `absolute_redirect off` keeps the `Location`
  relative.
- `location /set-theme/` returns `404`: the regex location wins over the
  prefix, which catches everything the regex refuses.
- `add_header` in a location replaces the inherited ones on purpose: the
  Gateway's `ResponseHeaderModifier` adds the security headers on every
  response.

The access log format holds no header, so no cookie. The French landing
page and radar live in flat ConfigMaps (keys cannot hold `/`), so
`index-fr.html` sits next to `index.html`: `location = /fr/` serves it
with the `Cache-Control: public, max-age=300` of `location /`, `/fr`
answers `301` to `/fr/`, and `/index-fr.html` is `internal`. The blog's
French tree stays in its `location /`.

### Go web role

In `dashboard/internal/web/public.go`, `route` serves:

- `/theme.css`: `Cache-Control: no-store`, `Vary: Cookie`, and the
  embedded `assets/theme-light.css` when the `theme` cookie is `light`,
  else `assets/theme-dark.css`. Neither gets a fingerprinted path or an
  `integrity` attribute, because the body varies.
- `/set-theme/<theme><path>`: the theme must be `light` or `dark`, the
  path must match `^/[A-Za-z0-9._~/-]*$` and must not start with `//`;
  anything else gets the not-found page. Otherwise `303` to `<path>`,
  with the cookie only on a click by the same rule as nginx, written
  with `http.SetCookie` (`MaxAge: -1` writes `Max-Age=0`).

The page's HTML, its ETag and `Cache-Control: no-cache` do not depend on
the theme, and the page has no `<meta name="color-scheme">`: the palette
sets `color-scheme`.

### Cookie

`theme=light; Domain=nedsi.io; Path=/; Max-Age=31536000; Secure; HttpOnly; SameSite=Lax`,
the only cookie on any public page.

| Attribute | Value | Why |
| --- | --- | --- |
| Name | `theme` | nginx reads `$cookie_theme`; a `__Secure-` prefix would need a hyphen, which nginx variable names cannot hold |
| Value | `light` only; picking dark deletes the cookie | Only readers who chose light hold one, all with the same value, so it tells no one apart |
| `Domain` | `nedsi.io` | One choice for every host, all the operator's own; still first-party |
| `Path` | `/` | Every page |
| `Max-Age` | `31536000` (one year) | A preference outlasts the session; a year bounds it |
| `Secure` | set | HTTPS only; plain HTTP is a redirect anyway |
| `HttpOnly` | set | No script reads it; there is no script |
| `SameSite` | `Lax` | Sent when a reader follows a link from another site, so the first page is already in their theme; not sent on cross-site subresource requests |

It is set only on the reader's click on the sun, holds nothing but
`light`, and is read only to pick the palette. No log line, metric or
snapshot records it or the `Cookie` header. The shared Gateway terminates
TLS and sees the header first; its access log is off, but Hubble's L7
flows can carry request headers and `hubble.redact` is not set in
`infrastructure/cilium/values.yaml`, so the privacy page says that no
access log records it rather than that it is not logged.

The privacy page (`site/content/privacy.md` and `privacy.fr.md`)
describes it: name, value, when it is set, where it is sent, how long it
lasts, what it is for, why there is no banner and how to refuse or
delete it, and its legal basis. Keep the privacy page true when anything
about the cookie changes. The landing page says "No newsletter, no
tracking.", not "no cookies" (`test_landing_no_cookies_line`).

### Why no banner

- **EU.** Article 5(3) of the ePrivacy Directive
  ([2002/58/EC](https://eur-lex.europa.eu/eli/dir/2002/58/oj)) requires
  consent for storing information on the reader's device, except where
  it is strictly necessary for a service the reader explicitly asked for.
  The Article 29 Working Party's
  [Opinion 04/2012 on Cookie Consent Exemption](https://ec.europa.eu/justice/article-29/documentation/opinion-recommendation/files/2012/wp194_en.pdf)
  (WP194, section 3.6) names user-interface customisation cookies, such
  as a display preference set by the user's explicit action, as exempt,
  and treats a visible mention at the control as enough for one kept
  beyond the session. The sun's `title` and the privacy page give that
  mention.
- **Switzerland.** Article 45c of the Telecommunications Act
  ([TCA, SR 784.10](https://www.fedlex.admin.ch/eli/cc/1997/2187_2187_2187/en))
  asks that users are told about the processing and its purpose and can
  refuse it. The privacy page does both. The FDPIC's
  [guidelines on cookies](https://www.edoeb.admin.ch/dam/en/sd-web/brLL9rM3ny9d/Leitfaden)
  follow the same line.
- **GDPR and nFADP.** The value is the same for every reader who chose
  light. It identifies no one and is used for nothing but the stylesheet.

What would need a banner, and is therefore not done: setting the cookie
without the click, an identifier or timestamp in it, reading it for
statistics or anything but the palette, or a third party seeing it.

## Palette

`site/assets/css/theme-dark.css` and `site/assets/css/theme-light.css`
are the only place a colour is written. Both hold the same custom
properties in `:root`, their `color-scheme`, and one rule that hides the
link to the theme already shown (`.prefs .to-dark` or `.prefs .to-light`).
Layout therefore never depends on the theme. Each file stays under 4 KiB,
as every page fetches it.

| Property | Used by |
| --- | --- |
| `--bg`, `--fg`, `--muted` | every page |
| `--link` | every page, the focus ring |
| `--rule` | borders, the `.hl` line background |
| `--code-bg` | blog code blocks |
| `--panel`, `--tile` | dashboard and portal cards and stat tiles |
| `--ok`, `--warn`, `--bad`, `--none` | dashboard status |
| `--ring-adopt`, `--ring-trial`, `--ring-assess`, `--ring-hold` | tech radar: ring names, blips |
| `--radar-line` | tech radar: ring lines and axes (`--line` in `techradar.css`) |
| `--blip-text` | tech radar: the number on a blip |
| `--syn-*` | blog code ([Syntax colours](#syntax-colours)) |

| Host | Copies, written by `task site:layout-sync` |
| --- | --- |
| Blog | none: Hugo publishes both files, and the dark one also as `/theme.css` for `task site:serve` |
| Landing page | `apps/website/landing/theme-dark.css`, `theme-light.css`, keys of ConfigMap `website-landing` |
| Tech radar | `techradar/internal/radar/assets/`, embedded; the generator writes them into `apps/website/techradar/` |
| Dashboard | `dashboard/internal/web/assets/`, embedded |
| Drum charts | `drumcharts/internal/site/assets/`, embedded |
| Portal | `portal/internal/web/assets/`, embedded |

`scripts/ci/site-check.sh` fails when a copy differs from its source
(not yet the portal's, #2444), and `site_markup.py --css` fails on a colour literal (`#hex`, `rgb(`,
`hsl(`, a named colour) in any other stylesheet.

### Syntax colours

`hugo gen chromastyles` writes literal colours only, so
`site/assets/css/syntax.css` is a hand-kept file of `var(--syn-…)` rules
on chroma's class list. The dark values start from
`hugo gen chromastyles --style=github-dark`, the light ones from
`--style=github` (the comment at the top of each palette file names the
command); where a style gives two classes of one property different
colours, the property takes the first class's. Some values differ from
chroma's to reach 4.5:1 on `--rule` (`.hl`) or because the class lost
its coloured block: dark `--syn-comment` and `--syn-error`, light
`--syn-keyword` and `--syn-error`.

| Property | Classes |
| --- | --- |
| `--syn-comment` | `.c .ch .cm .c1 .cs .cp .cpf .bp` |
| `--syn-keyword` | `.k .kc .kd .kn .kp .kr .kt` |
| `--syn-string` | `.s .sa .sb .sc .dl .sd .s2 .se .sh .si .sx .sr .s1 .ss` |
| `--syn-number` | `.m .mb .mf .mh .mi .il .mo` |
| `--syn-operator` | `.o .ow .or` |
| `--syn-constant` | `.no .nd .nt` |
| `--syn-function` | `.nf .fm .nb .ni` |
| `--syn-variable` | `.nv .vc .vg .vi .vm` |
| `--syn-label` | `.nl` (bold) |
| `--syn-deleted` | `.gd` |
| `--syn-inserted` | `.gi` |
| `--syn-error` | `.err` |

- Plain text (`.na .nc .nn .nx .p .ge .go`) uses `--fg`, line numbers
  (`.lnt .ln`) `--muted`, and `.w` inherits.
- `.bg`, `.chroma`, `.err`, `.gd` and `.gi` use `--code-bg` as their
  background, which drops chroma's coloured blocks behind errors and
  diffs. `.hl` uses `--rule`.

### Contrast

`scripts/ci/site_contrast.py`, a step of the `site` job, with
`tests/test_site_contrast.py`, checks WCAG 2.2 AA in both themes: the
ratio `(L1 + 0.05) / (L2 + 0.05)` of every pair in `PAIRS`. It fails on a
pair under its minimum, on a property used in a pair but missing from a
file, on a property in a file but in no pair, when the two files define
different properties, and when a file holds anything but custom
properties, its `color-scheme` and the hiding rule.

| Foreground | Backgrounds | Minimum | WCAG |
| --- | --- | --- | --- |
| `--fg`, `--muted`, `--link` | `--bg`, `--panel`, `--tile`, `--code-bg` | 4.5 | 1.4.3 |
| `--ok`, `--warn`, `--bad`, `--none` (as text) | `--bg`, `--panel`, `--tile` | 4.5 | 1.4.3 |
| `--fg`, `--muted`, `--syn-*` | `--code-bg`, `--rule` (`.hl`) | 4.5 | 1.4.3 |
| `--blip-text` | each `--ring-*` | 4.5 | 1.4.3 |
| `--ring-*` (ring names, blips) | `--bg` | 4.5 | 1.4.3 |
| `--radar-line` (ring lines, axes) | `--bg` | 3 | 1.4.11 |
| `--ok`, `--warn`, `--bad`, `--none` (accents, bars) | `--panel`, `--tile` | 3 | 1.4.11 |
| `--link` (focus ring) | `--bg`, `--panel`, `--tile` | 3 | 1.4.11 |
| `--fg` (theme icons, `.prefs a`) | `--bg` | 3 | 1.4.11 |

The dashboard's and the radar's `TestContrast` run their pairs on their
own copies in both themes; the copies are byte-identical, so the checks
agree and each module's tests stay self-contained.

### Add a colour

1. Add the property to both palette files, for example
   `--accent: #6cb6ff;` in `theme-dark.css` and `--accent: #0a58a8;` in
   `theme-light.css`.
2. Add it to a row of `PAIRS` in `scripts/ci/site_contrast.py`: as a
   foreground with the backgrounds it is used on, or as a background.
   Text needs 4.5:1 (WCAG 1.4.3), a colour that carries meaning without
   text 3:1 (1.4.11). A property in no pair fails the check.
3. Check the contrast and copy the files:

   ```sh
   python3 scripts/ci/site_contrast.py site/assets/css
   task site:layout-sync
   ```

   Expected: `site_contrast: <n> pairs pass in each theme`, exit 0. A
   failing pair prints `site_contrast: FAIL` with both colours and the
   ratio; change the value until it passes.
4. Use it as `var(--accent)` in the page's stylesheet, then run
   `task site:build`. Expected: exit 0 with no `FAIL`.

The Go golden files embed the copies or their hash, so they change with
any edit of the palette or `layout.css`, comments included: after the
sync, run `go test ./... -update` in `drumcharts/` and
`go test ./internal/web -update` in `dashboard/` and `portal/`. A palette change reaches the
blog, the drum charts, the dashboard and the portal with their next image
deploys.

## Languages

English stays at the existing URLs. French is the same path under
`/fr/`:

| Host | English | French |
| --- | --- | --- |
| `nedsi.io` | `/` | `/fr/` |
| `blog.nedsi.io` | `/`, `/about/`, `/privacy/`, `/posts/<slug>/`, `/tags/`, `/tags/<tag>/`, `/index.xml` | the same under `/fr/` |
| `homelab.nedsi.io` | `/` | `/fr/` |
| `techradar.nedsi.io` | `/` | `/fr/` |
| `charts.nedsi.io` | `/`, `/<slug>/`, `/legend/` | the same under `/fr/` |

The language switch shows only the other language ("FR" on English
pages, "EN" on French ones, named "Français" or "English" for screen
readers) and links the same page in it, so the language needs no cookie
and nothing redirects by `Accept-Language`.

| Host | English | French | Strings |
| --- | --- | --- | --- |
| `nedsi.io` | `apps/website/landing/index.html` | `apps/website/landing/index-fr.html`, served at `/fr/` by `location = /fr/` | in the page |
| `blog.nedsi.io` | `site/content/<page>.md`, `<bundle>/index.md` | `<page>.fr.md`, `<bundle>/index.fr.md` next to it | `site/i18n/en.yaml`, `fr.yaml` |
| `homelab.nedsi.io` | `/` | `/fr/` | the catalogue in `dashboard/internal/web/i18n.go` ([Dashboard](#dashboard)) |
| `techradar.nedsi.io` | `index.html` | `index-fr.html` | the catalogue in `techradar/internal/radar/i18n.go`, `reason_fr` per entry ([Tech radar](#tech-radar)) |
| `charts.nedsi.io` | `/`, `/<slug>/`, `/legend/` | the same under `/fr/`; the page images and PDFs are shared | the catalogue in `drumcharts/internal/site/i18n.go` ([drum-charts.md](drum-charts.md)) |

### Head and feeds

On a page with a translation, for example the About page:

```html
<html lang="en-GB">
<link rel="canonical" href="https://blog.nedsi.io/about/">
<link rel="alternate" hreflang="en" href="https://blog.nedsi.io/about/">
<link rel="alternate" hreflang="fr" href="https://blog.nedsi.io/fr/about/">
<link rel="alternate" hreflang="x-default" href="https://blog.nedsi.io/about/">
<link rel="alternate" type="application/rss+xml" href="/index.xml" title="nedsi">
```

- The French page has `lang="fr-CH"`, a canonical to itself, the same
  three `hreflang` links and `/fr/index.xml`.
- A republished article keeps its canonical to the original; its French
  translation is canonical to itself.
- A fallback page ([A new article](#a-new-article)) has a canonical to
  the English article, no `hreflang`, and is left out of the sitemap.
- The blog has one feed per language: `/index.xml`
  (`<language>en-gb</language>`, the English articles) and
  `/fr/index.xml` (`<language>fr-ch</language>`, the French translations
  only, no fallback). The dashboard and the radar link the blog's feed
  in their language.

`scripts/ci/site_markup.py` checks `lang`, the canonical and the
`hreflang` links on every rendered page; `site-serve-check.sh` and the
PostSync smoke check both feeds' `<language>`.

### Navigation

`NAV` in `scripts/ci/site_markup.py` is one list per language:

| English | French | French target |
| --- | --- | --- |
| Home | Accueil | `https://nedsi.io/fr/` |
| Blog | Blog | `https://blog.nedsi.io/fr/` |
| Homelab | Homelab | `https://homelab.nedsi.io/fr/` |
| Tech radar | Tech radar | `https://techradar.nedsi.io/fr/` |
| Charts | Partitions | `https://charts.nedsi.io/fr/` |
| About | À propos | `https://blog.nedsi.io/fr/about/` |

### Blog

`site/hugo.toml` sets `defaultContentLanguage = "en"` and
`defaultContentLanguageInSubdir = false`, so English keeps its URLs, and
`[languages.en]` and `[languages.fr]` with their locale (`en-GB`,
`fr-CH`), name, weight, title and description. Translations go by file
name. `site/i18n/en.yaml` and `fr.yaml` hold every string the layouts
print: nav, footer, the preferences, "Tags", dates (`time.Format
":date_long"` in the language's locale), the fallback note and the 404
text. The layouts take the toggle target from `.Translations`, and print
the `hreflang` links only when neither side is a fallback.

### Add a French page to the blog

1. Next to the English file, write its translation:
   `site/content/<page>.fr.md` for a single file,
   `site/content/<bundle>/index.fr.md` for a bundle. Keep the English
   tags, so the tag pages match.
2. A string that a layout prints goes in both `site/i18n/en.yaml` and
   `site/i18n/fr.yaml` under the same key, used as `{{ T "<key>" }}`.
3. Build and check:

   ```sh
   task site:build
   ```

   Expected: exit 0 with no `FAIL`. It fails on a missing i18n key
   (`--printI18nWarnings`, warnings are errors), an English page without
   its French file, a French file without its English original, and a
   wrong `lang`, canonical, `hreflang` or toggle link.

Hugo links the two files as translations, so the toggles, the
`hreflang` links and the French home list need no other change.

### A new article

An article ships with its translation or with a fallback stub. Without
a translation, write the stub:

```sh
task site:fallback -- site/content/posts/<slug>
```

Expected: `site.sh: wrote site/content/posts/<slug>/index.fr.md`. The
stub holds the English `title`, `date` and `summary`, `fallback: true`
and `sitemap: {disable: true}`. Its page at `/fr/posts/<slug>/` shows the
French navigation, a note in French that the article is only in English
for now with a link to it, then the English text in `lang="en-GB"`. It
has no `hreflang` links, its canonical is the English article, and it is
not in the French feed. The French blog home lists it with the same
note. `task site:build` fails when an article has neither file or a
stub's fields differ from the English ones
(`site_markup.py --content`).

A real translation replaces the stub: delete `fallback` and `sitemap`
and write the French text. Article translations open as draft pull
requests, which only the operator marks ready (public-website
Requirement 2.5).

### Dashboard

`/` renders the page in English and `/fr/` in French from the catalogue
in `dashboard/internal/web/i18n.go`; `/fr` answers `301` to `/fr/`, and
`/snapshot.json` is the same for both. French numbers and dates follow
`fr-CH` (`99,96 %`, `25 novembre 2026, 14:05`). `TestCatalogue` fails on
a key missing in one language, an empty value, an em dash or the word
"bot". How to add a string: [homelab-dashboard.md](homelab-dashboard.md#languages).

### Tech radar

Each entry of `techradar/entries.yaml` has a required `reason_fr`,
validated like `reason`. `techradar/internal/radar/i18n.go` holds the
page strings, the quadrant names (Techniques, Outils et langages,
Plateforme, Infrastructure) and the ring names (Adopter, Essayer,
Évaluer, Suspendre), with the same catalogue test. The generator renders
`index.html` and `index-fr.html` from one placement, so the blips sit in
the same place in both languages ([techradar.md](techradar.md#add-or-move-an-entry)).

### Translation conventions

- Swiss French (`fr-CH`), "vous" for the reader, "septante" and
  "nonante" where a number is spelled out.
- The operator's voice: a translation of the validated English text,
  with the same asides and length, not a rewrite. Agents draft the
  French; the review checks fidelity, voice and these rules.
- French typography: a no-break space (U+00A0) before `:` and inside
  `« »`, a narrow no-break space (U+202F) before `;`, `!`, `?` and `%`.
- No em dash (U+2014). "Agents", never "bots" or "robots".
- Terms French-speaking engineers use in English stay in English
  (cluster, pull request, GitOps, SLO). An English expression set apart
  in the French text, such as *pull request* or *platform engineering*,
  is in italics: `<em>` in the landing page, `*pull request*` in
  Markdown, the Go catalogues and `reason_fr` (the generators turn it
  into `<em>`); everyday loanwords such as cluster stay upright.
  Product names, commands, code and paths do not change.

## Security headers

The Gateway sets the headers of
[public-website](../.kiro/specs/public-website/requirements.md)
Requirement 3.2 on every HTTPS response, from the HTTPRoutes in
[`apps/website/httproute.yaml`](../apps/website/httproute.yaml):

| Route | Hosts | CSP |
| --- | --- | --- |
| `website` | `nedsi.io`, `www.nedsi.io`, `blog.nedsi.io`, `techradar.nedsi.io` | `default-src 'none'; style-src 'self'; img-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; upgrade-insecure-requests` |
| `website-charts` | `charts.nedsi.io` | The same plus `media-src 'self'`, for the drum charts' player ([drum-charts.md](drum-charts.md#audio)) |

Both routes send the same six other headers to the same Service.
`test_charts_route_headers_match_website` in
`tests/test_security_controls.py` fails when they differ, or when the
charts CSP differs from the website CSP by more than `media-src 'self'`.
The PostSync smoke checks live that only `charts.nedsi.io` has a
`media-src`. A header change goes into both routes.

## Publishing
`site-publish.yaml` builds the `homelab-site` image on every push to
`main` that touches `site/`, `drumcharts/`, `scripts/ci/drumcharts-data.sh`
or the workflow, and Renovate's digest pull request deploys it. A merge
made with the workflow `GITHUB_TOKEN` (the `renovate-next` train's
auto-merge, so the drum-charts pin pull requests) fires no `push`. Two
triggers catch it up: the end of every `renovate-next` run
(`workflow_run`), and a schedule at :20 and :50. Both run
`scripts/ci/publish-due.sh`, which publishes only when `main` has a
commit on those paths newer than the last run that succeeded or failed
in its publish job, so a failed publish is not retried on every trigger
(rerun it by hand).

The bound is the next `renovate-next` run, which follows every push to
`main` made by a person or by Renovate itself, every finished `ci` run, or
its own schedule. A `GITHUB_TOKEN` merge follows its pull request's `ci`
run within seconds; when the `renovate-next` run of that `ci` starts
before the merge lands, the next `ci` run to finish catches up.
GitHub may delay or drop scheduled runs under load
([docs](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)),
and on this repository it drops most of them: `renovate-next`'s
`*/30` schedule ran 4 times in the 24 h to 2026-11-30T17:00Z, and daily
schedules start 7 to 12 hours late (#1964). Between 2026-11-12 and
2026-12-01 the longest gap between two `renovate-next` runs was 16 hours.
When that is too slow, `gh workflow run site-publish.yaml` publishes at
once.
## Why it is like this

- One copied file with a byte check: Hugo, the landing page's ConfigMap
  generator and Go `embed` cannot read one shared file outside their own
  tree, and a stylesheet served from one origin to the others would break
  the `'self'`-only CSP. Rejected: hand-kept copies (how the widths drifted
  apart) and a pixel diff (breaks on every browser update; geometry is what
  has to match).
- `72rem`: the dashboard's three `17rem` columns need it; the blog keeps
  its reading measure inside the same container.
- One palette for every host: the sites already shared the blog's dark
  values, and one pair of files, one contrast check and byte-checked
  copies keep them from drifting.
- A stylesheet that varies by cookie, not HTML: the pages stay static,
  cacheable and identical for every reader. A class on `<html>` set per
  request (nginx SSI or `sub_filter`, a Go template) would make every
  page vary by cookie, cost the blog its `max-age=300` caching and ETags,
  and make nginx parse every page. The same endpoint on every host, so no
  host falls back to `prefers-color-scheme`, and one header markup and
  one set of serve checks. Rejected: `prefers-color-scheme` alone (no
  toggle, and dark is the chosen default for everyone, one first paint),
  `<link rel="alternate stylesheet">` (only Firefox offers a menu, and
  nothing persists), a CSS checkbox with `:has(:checked)` (forgets the
  choice on the next page), a `?theme=` parameter on every link (breaks
  canonical URLs and every inbound link) and a flip endpoint
  (`/toggle-theme`), which a repeated request or a prefetch would undo,
  while an explicit target is idempotent.
- One cookie, `light` only, on `Domain=nedsi.io`, set on the click:
  one choice for every host, only readers who chose light hold one, and
  nothing identifies a reader, so no consent banner is needed
  ([Why no banner](#why-no-banner)).
- The language in the path, not in a cookie: one URL shows the same page
  to everyone, so feeds, `hreflang`, crawlers and caches work, and there
  is no second cookie to explain. The `/fr/` prefix is Hugo's standard,
  one prefix for nginx and the Go router, and puts list pages and feeds
  at natural paths (`/fr/tags/`, `/fr/index.xml`). Rejected: a suffix
  (`/about/fr/`), which needs per-page rewrites and paths such as
  `/tags/k8s/fr/`; redirects by `Accept-Language` or IP country.
- Fallback stubs, not Hugo's sites matrix and its automatic fill-in of
  missing translations (0.153): those are new and reported to have open
  problems; the stub is explicit, works on the pinned Hugo and is checked
  by CI. The language toggle always has a target.
- The French feed holds French translations only: a French feed holds
  French text, and English readers have `/index.xml`.
- Go strings in a message catalogue per module, standard library only,
  with a test that keeps both languages complete.
