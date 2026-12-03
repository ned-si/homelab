# Tasks: household-portal

One PR per task, in order. Each task merges after its review round; a task
that changes the cluster is checked live, read-only, after the merge. The
image is built and its `:main` digest published in task 1, before any
PostSync smoke (task 4) expects it. Tasks 2, 3 and 4 change Keycloak, the
shared Gateway or add an app: they merge only Monday to Friday, inside both
08:00-21:00Z and 08:00-21:00 Zurich (in winter 09:00-21:00 Zurich, in
summer 10:00-21:00 Zurich), with the operator reachable. "No new alerts"
means `ALERTS{alertstate="firing"}` holds the same alerts 15 minutes after
the sync as before the merge. Requirements:
[requirements.md](requirements.md); design: [design.md](design.md).

- [x] 1. The module, the image and its pipeline (**live**: the
      `verify-own-images` Audit policy only): the new module `portal/`
      (`go.mod`, `go.sum`, `.golangci.yaml`, `.dockerignore`, `Dockerfile`,
      `cmd/portal/main.go`, `internal/metrics/`, `internal/web/*` with the
      catalogue and `catalogue_test.go`, the `fr`/`es`/`en` catalogues and
      the FAQ, the identity parsing, the theme endpoint, the templates and
      the CSS, and the golden tests); `scripts/ci/portal-check.sh`; the
      `portal` job in `ci.yaml` (and in `ci`'s `needs` and loop);
      `.github/workflows/portal-publish.yaml`; the Renovate custom manager
      and deploy rule for `homelab-portal`; the `ci/image-signers.yaml`
      entry; the `portal` attestor and validation in
      `infrastructure/kyverno-policies/verify-own-images.yaml`;
      `task render`. Before the merge, the French and Spanish strings, the
      FAQ included, are shown to the operator as one table, English |
      French | Spanish, and corrected by him. The French follows his style
      rules (anglicised words such as merge, pull request, release and logs
      upright; italics only for English expressions; "le CI"); no string
      says "family homelab". If friends-media-requests task 3 has merged,
      `seerr` starts in `notTiles`; if its task 5 has merged, Seerr starts
      as a catalogue entry ([design, catalogue](design.md#the-app-catalogue-and-tile-filter)).
      Check: the `portal` job and the golden tests pass on the PR; after
      the merge the `portal-publish` run is green and its log shows
      the cosign verify; `gh attestation verify
      oci://ghcr.io/ned-si/homelab-portal@<digest> --owner ned-si` passes;
      the `:main` index lists `linux/amd64` and `linux/arm64`; the
      `verify-own-images` policy is Ready in the cluster. Then the
      operator's GHCR package-visibility step, checked with `curl -s -o
      /dev/null -w '%{http_code}\n'
      'https://ghcr.io/token?scope=repository:ned-si/homelab-portal:pull'`
      printing `200`. [1, 2, 3, 4, 5, 6, 7, 8] #1991.

- [x] 2. The Keycloak client, its secrets and the namespace (**live**, in
      the window: the realm settings Job): `portal:household` appended to
      `proxy_clients` in `platform/keycloak/realm/platform.conf`;
      `portal=admins household relatives friends` in `access.conf`;
      `portal.redirectUris` and `portal.webOrigins` in `clients.conf`;
      `platform/secrets/portal-sso.sops.yaml` and its `.example` (Secrets
      `portal-sso` in `portal` and `keycloak-portal-client` in `keycloak`,
      the client secret the same in both), generated with the template's
      commands and sealed with `task secrets:seal`, no value printed; the
      file in `platform/secrets/secret-generator.yaml`; the
      `PORTAL_CLIENT_SECRET` env entry in
      `platform/keycloak/realm-settings.yaml`; namespace `portal` in
      `infrastructure/namespaces/namespaces.yaml` (three `restricted` PSA
      labels, `Delete=false,Prune=false`); `task render`. Done before the
      app so the login works on the first sync.
      Check: on the PR, the `portal` job ran its checks (not "skipped",
      because `access.conf` changed) and passed (`portal` is in
      `notTiles`); after the merge, the realm Job log has the check `client
      portal secret (PORTAL_CLIENT_SECRET)` at `matches`, no `WARN client
      portal` line and no wildcard redirect warning; the
      `homelab` realm has a confidential `portal` client (standard flow,
      PKCE S256) with the `access` role mapped to the four groups;
      namespace `portal` exists with the three PSA labels `restricted` and
      Secret `portal/portal-sso` has the keys `client-secret` and
      `cookie-secret`; in the admin console, Clients, `portal`, Client
      scopes, Evaluate, for a user whose `locale` is `es`, the generated ID
      token has `"locale": "es"`; no new alerts. [2.1, 2.3] #1993.

- [x] 3. The apex on the shared Gateway (**live**, in the window): the
      `http-apex` and `https-apex` listeners for `lilalala.com` in
      `infrastructure/gateway/gateway.yaml` (`https-apex` terminating with
      `lilalala-apex-tls`); `certificate-lilalala-apex.yaml` and its
      `kustomization.yaml` line; only the apex comment changed in
      `certificate.yaml`; the `http-apex` parentRef and the `lilalala.com`
      hostname in `http-redirect.yaml`; `task render`.
      Check: Certificate `lilalala-apex` is Ready with SAN `lilalala.com`;
      `wildcard-lilalala` keeps the same `notAfter` as before the merge;
      the `shared` Gateway shows the two apex listeners Programmed;
      `https-redirect` is `Accepted` for both parents;
      `dig +short media.lilalala.com @1.1.1.1` is unchanged; no new alerts.
      Then the operator replaces the proxied apex A records with
      `lilalala.com CNAME auth.lilalala.com`, DNS only, in the Cloudflare
      dashboard ([design, DNS](design.md#dns-for-the-apex)); after that,
      `dig +short lilalala.com @1.1.1.1` equals `dig +short
      auth.lilalala.com @1.1.1.1`, `dig +short MX lilalala.com @1.1.1.1`
      lists `mail.protonmail.ch` and `mailsec.protonmail.ch`, and `curl -sI
      -m 10 http://lilalala.com/` returns `301` with `Location:
      https://lilalala.com/`. [1.1, AC 14, AC 15] #1994.

- [x] 4. The app (**live**, in the window). Starts only when the GHCR check
      of task 1 prints `200` and task 3 is live. Files: the `portal`
      destination in `clusters/homelab/bootstrap/project-apps.yaml`,
      `clusters/homelab/apps/portal.yaml`, `"portal"` in `APP_NAMESPACES`
      of `scripts/ci/repo_policy.py`, `apps/portal/` (ServiceAccount, the
      portal Deployment with the digest of task 1's run, Service,
      `portal-sso` Deployment and Service and its `sso-alpha-config.yaml`,
      HTTPRoute on the `https-apex` listener, `network-policy.yaml`,
      `podmonitor.yaml`, the PostSync smoke patch),
      `infrastructure/network-policies/57-portal.yaml` and its
      `kustomization.yaml` line, the `portal` switch in `90-enforcement.yaml`,
      the portal's ServiceAccount, Deployment and Service in
      `ci/kind-workloads.txt`, `task render`.
      Check: Application `portal` Synced and Healthy; the portal and
      `portal-sso` pods Running 1/1, 0 restarts; the PostSync smoke Job
      Complete, its log showing `ok` for both URLs and the 8 KB cookie
      line; the `portal` policy report has no `fail` and `verify-own-images`
      is `pass`; the PodMonitor target is up; no `DROPPED` flows for the
      gate's Keycloak egress or the probes in `hubble observe -n portal
      --verdict DROPPED` during the sync; `vector_log_events_total{namespace="portal"}`
      increases; a browser login to `https://lilalala.com` redirects
      through Keycloak and back, showing the signed-in user's tiles and FAQ
      in their language (one `household` user, one `relatives` or `friends`
      user, one `es` user); the theater hostname and the *arr names appear
      in no rendered page; no new alerts. [1, 2, 3, 4, 5, 7, 8] #2046.

- [x] 5. Docs and done (**not live**): `docs/networking.md` (the apex
      listeners and `lilalala-apex` certificate, the apex CNAME in the DNS
      section with its `dig` check, `portal` in the network-policy table
      and namespace list); `docs/runbooks/wan-ip-change.md` (`lilalala.com`
      in the post-change loop and in the "keeps the old address" bullet);
      `docs/sre.md` and `product.md` (the portal with no SLO, next to Argo
      CD and Grafana, and why); the README services and address rows;
      `structure.md` (the `portal/` first-party dir) and `product.md` (the
      portal in the services table); the `media-home` area spec updated if
      the portal changes how the area works. Then this spec's header
      `status: done`, `closed:`, its row moved to "Change specs, done" in
      `.kiro/specs/README.md`, and #1980 closed.
      Check: links resolve in `ci`; a newcomer can find and sign in to the
      portal from the docs alone. [all] #2051.

- [x] 6. Operator review, 2026-12-02 (**live** after the image digest
      bump): the EN, FR, ES links and the `lang` cookie (then the Keycloak
      locale, then English); one illustration per tile; no Jellyfin tile;
      the Wishlist tile (Seerr) for the Plex groups (#2001); the note on the
      Keycloak button; the FAQ in `<details>`; the forgotten-password answer
      on the public "Forgot Password?" link. Check: the `portal` job and
      the golden tests pass; the live pod renders the page in the three
      languages, both themes, at 1920 and 390 px; the Keycloak account
      console and "Forgot Password?" answer from outside the tailnet.
      [2.4, 2.7, 2.8, 3, 7, 8] #2066.

- [x] 7. Operator's second review, 2026-12-02 (**live** after the image
      digest bump, which also sets `--prometheus-url` in
      `apps/portal/deployment.yaml`): "What's available", the library
      figures under the tiles from usage-exporter's gauges in Prometheus
      (`portal/internal/library/`, `internal/web/stats.go`), each with its
      app's tile; `portal-egress` in `57-portal.yaml` and the portal in the
      `prometheus` policy of `88-monitoring.yaml`; the language in the
      path (`/`, `/fr/`, `/es/`, the `hreflang` alternates, the cookie set
      by a click, `/` from outside to the remembered language); the Home
      Assistant tile checked against the realm (AC 17). Check: the
      `portal` job and the golden tests pass; after the bump, `hubble
      observe -n portal --verdict DROPPED` shows no drop to Prometheus; the
      live page in the three languages, both themes, at 1920 and 390 px,
      as a `household` user, shows the figures; the friend view by the
      unit tests (the realm has no test user in `friends`). [1.4, 3, 9,
      AC 5, AC 16, AC 17] #2075, #2084.

- [x] 8. Operator's third review, 2026-12-03 (**live** after the image
      digest bump): "How it works" before the FAQ, one entry per tile with
      the household lines for Mealie and Paperless (`how.*` in `i18n.go`,
      `page.html`, `portal.css`), and the apps outside the browser
      (#2118). Then the operator's follow-up the same day: each app's
      outside-the-browser text moved from the FAQ under its entry
      (`how.<ID>.apps`), the FAQ left with the general questions; every
      line true for its reader, describing no other group, after checking
      each app (Mealie: a household of their own for each guest, #2123,
      #2125); the Plex Home profiles; nothing about Home Assistant without
      its tile; the text the full width of the header and the tiles
      (no `max-width` in `portal.css`). Written from the login-support
      table ([design](design.md#the-apps-outside-the-browser)).
      Check: the `portal` job and the golden tests pass; after the bump,
      the live pod renders the page in the three languages and both
      themes, at 1920 and 390 px, as a `household` and as a `friends`
      user (headers through a port-forward), the text aligned with the
      header and the tiles; the friend view also by the unit tests.
      [8, 10, AC 11, AC 18] #2118, #2126.

- [x] 9. Operator's fourth review, 2026-12-03 (**live** after the image
      digest bump, issue #2138): the Plex and Wishlist entries in the
      operator's own wording, without technical terms (`how.plex*`,
      `how.seerr` in `i18n.go`, `howLinks` to `app.plex.tv`): a free Plex
      account added by the operator, the two versions of films, one
      account for the whole family at home, at most 2 screens at once
      from outside the house, separate profiles each invited. Check: the
      `portal` job and the golden tests pass; after the bump, the live
      page shows the new texts in the three languages.
      [8, 10] PR_NUMBER.
The last task ticked sets `status: done`, `closed:`, and closes #2117.
