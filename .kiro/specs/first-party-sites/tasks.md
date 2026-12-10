# Tasks: first-party-sites

Requirement numbers in brackets. A living area spec: the history of the area,
no open tasks. New work is an issue on the board, and a change spec when it
needs one ([README](../README.md)).

## Done

- [x] 1. The drum charts at `charts.nedsi.io`: the signed data image from
      drum-charts pinned and followed by Renovate, the generator with its
      validation and SVG allow-list, the pages in the `homelab-site` image,
      the host, the nav link on every public page, French under `/fr/`, the
      docs (change spec
      [drum-charts-site](https://github.com/ned-si/homelab/tree/3e30ea9c7b9119c19ee0208a8e66048e2bb76834/.kiro/specs/drum-charts-site/),
      ned-si/drum-charts#9, ned-si/drum-charts#10, #1791, #1820, #1863,
      #1886, #1900, #1901, #1875, ned-si/drum-charts#15). [1.1-1.5, 1.7,
      1.9-1.12, 1.14]
- [x] 2. The home page as a grid of cards with the first page as thumbnail
      (change spec
      [drum-charts-song-cards](https://github.com/ned-si/homelab/tree/3e30ea9c7b9119c19ee0208a8e66048e2bb76834/.kiro/specs/drum-charts-song-cards/),
      #1891, #1892). [1.6]
- [x] 3. One release per chart in drum-charts, manifest schema 2 here, the
      version on each chart page, the live check against each chart's
      current release (change spec
      [drum-charts-per-song-releases](https://github.com/ned-si/homelab/tree/3e30ea9c7b9119c19ee0208a8e66048e2bb76834/.kiro/specs/drum-charts-per-song-releases/),
      ned-si/drum-charts#16, ned-si/drum-charts#17, #1907, #1931, #1936,
      ned-si/drum-charts#18, ned-si/drum-charts#19, #1909, #1932, #1937).
      [1.4, 1.6, 1.7, 1.13]
- [x] 4. The player and the MP3 for songs audited complete, `media-src
      'self'` on the charts host only, the `site-publish` catch-up of
      `GITHUB_TOKEN` merges (change spec
      [drum-charts-site-audio](https://github.com/ned-si/homelab/tree/3e30ea9c7b9119c19ee0208a8e66048e2bb76834/.kiro/specs/drum-charts-site-audio/),
      #1947, ned-si/drum-charts#20, #1948, #1953, #1959, #1954). [1.3, 1.8,
      1.9, 1.10, 1.13]
- [x] 5. The public dashboard at `homelab.nedsi.io`: the Go app in two
      roles with a signed push, published and verified like production
      software, the switch-over from the nightly publisher, then the live
      redesign with the availability, cluster, project, Security, Supply
      chain and database cards (change spec
      [homelab-dashboard](https://github.com/ned-si/homelab/tree/274b902feee0674b45979673479dcb9aac184451/.kiro/specs/homelab-dashboard/),
      #1560, #1563, #1566, #1584, #1587, #1588, #1591, #1586, #1600,
      #1640, #1601, #1603, #1606, #1624, #1657, #1691, #1703, #1714, #1737,
      #1757, #1764, #1766, #1789, #1961, #1962, #1963). [2, 3]
- [x] 6. The SQLite, Valkey and Redis, and ClickHouse tiles in the
      dashboard's "Databases and backups" group (change spec
      [dashboard-database-engines](https://github.com/ned-si/homelab/tree/274b902feee0674b45979673479dcb9aac184451/.kiro/specs/dashboard-database-engines/),
      #1773, #1792, #1795). [3.3, 3.13]
- [x] 7. A light and a dark theme and French on every `nedsi.io` page, with
      no JavaScript and no consent banner: one palette, `/theme.css` and
      `/set-theme/` on nginx and the dashboard, the `theme=light` cookie,
      the contrast check, `/fr/` with `hreflang`, feeds, fallback stubs
      and the Go catalogues, the one-link language switch (change spec
      [site-theme-language](https://github.com/ned-si/homelab/tree/5d206ddd538d2fdec7e3844ee2a0c8bfc360ec83/.kiro/specs/site-theme-language/),
      #1715, #1725, #1728, #1716, #1730, #1717, #1735, #1743, #1744, #1796,
      #1763, #1838, #1747, #1860, #1859). [4]
- [x] 8. The household portal at `lilalala.com`: the module and its signed
      image, the Keycloak client, the apex listeners and certificate, the
      app behind `portal-sso`, then the operator's reviews: EN, FR, ES in
      the path, tile illustrations, Wishlist, "What's available", "How it
      works" (change spec
      [household-portal](https://github.com/ned-si/homelab/tree/5d206ddd538d2fdec7e3844ee2a0c8bfc360ec83/.kiro/specs/household-portal/),
      #1991, #1993, #1994, #2046, #2051, #2066, #2075, #2084, #2118,
      #2126, #2140). [5]
