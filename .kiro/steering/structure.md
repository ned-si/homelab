---
inclusion: always
---
# Structure

## Repository map

| Path | Holds |
| --- | --- |
| `clusters/homelab/` | Argo CD objects only: `root.yaml`, the AppProjects, the three layers, one Application file per app (`<layer>/<app>.yaml`) |
| `infrastructure/` | Layer 1: namespaces, Cilium config, Gateway, network policies, cert-manager, external-dns, democratic-csi, Kyverno and its policies |
| `platform/` | Layer 2: CloudNativePG, Keycloak, monitoring, exporters, tuppr, backup-verify, Tailscale, Headlamp, Hubble, Tetragon, Vector, alert-triage |
| `apps/` | Layer 3: one directory per app (manifests and Helm values) |
| `dashboard/` | The Go module of `homelab-dashboard`, the public dashboard: both roles, tests and golden files, `Dockerfile` |
| `portal/` | The Go module of `homelab-portal`, the household portal at `lilalala.com`: tiles per group, the FAQ in French, Spanish and English, tests and golden files, `Dockerfile` |
| `techradar/` | The tech radar: `entries.yaml` and the Go generator that renders `apps/website/techradar/` |
| `drumcharts/` | The drum charts site: the pinned data image in `source.yaml` and the Go generator that `site-publish` runs into the `homelab-site` image |
| `jamulus/` | The Jamulus server image: `Dockerfile` on the upstream signed .deb, the upstream release key, `jamulus-ping` |
| `esphome/` | The ESPHome firmware of the solar bridge and the car key board, the hash-pinned ESPHome lock, the encrypted build secrets; built and flashed from the Mac by `scripts/esphome.sh` |
| `*/secrets/` | SOPS-encrypted Secrets for that layer, with a `.example` template each |
| `components/` | Kustomize Components shared by apps (`postsync-smoke`, `presync-backup`) |
| `deploy/` | Rendered manifests Argo CD reads. Build output |
| `bootstrap/` | The root Application, Argo CD values, OpenTofu modules (`aws-backup`, `github-oidc`, `tofu-state`), the tailnet policy |
| `talos/` | Versions and nodes (`talconfig.yaml`), the base machine config, node patches, patches and the sealed cluster secrets |
| `policies/kyverno/` | Kyverno policies and their tests, run in CI |
| `ci/` | Lists CI reads (Helm releases, active CronJobs, expected Ingresses, kind workloads), vendored CRD schemas |
| `scripts/` | Operator scripts; `scripts/ci/` holds the CI entry points |
| `tests/` | pytest and bash tests for the scripts, Prometheus and Alertmanager rule tests |
| `docs/` | One topic per file, runbooks in `docs/runbooks/`, postmortems in `docs/postmortems/` |
| `.github/` | Workflows, Renovate config, CODEOWNERS |
| `.kiro/specs/`, `.kiro/steering/` | Kiro specs (one directory per feature) and this steering |

Layout and reasons: [docs/architecture.md](../../docs/architecture.md).

## Specs

Two kinds, the index and the rules in [.kiro/specs/README.md](../specs/README.md)
(repo-policy `spec-lifecycle` checks them):

- Change specs: one bounded change, `active` with an issue on the board.
  Named by outcome. Temporary: closing one folds its requirements into the
  area spec and its decisions into `docs/decisions.md` (or the area's doc),
  deletes the directory and leaves a closed line in the index. No `done`
  spec is left, and repo-policy fails on any.
- Area specs, `living`: how an area works today and its history, no open
  tasks: `platform-talos`, `gitops-delivery`, `backups-dr`,
  `observability-alerting`, `access-identity`, `media-home`, `security`,
  `first-party-sites`.

New work starts as an issue (`area/*`, `type/*` labels) on the
[board](https://github.com/users/ned-si/projects/1); no issue yet, open one
first. Picking an issue up moves it to In progress. A `type/spec` issue gets
a change spec before its first PR; a `type/task` issue is one PR whose body
says `Closes #<n>`. Tasks are ticked with their PR numbers; after the last
tick the spec closes and so does its issue. Something found on the way that
is not the task at hand is a new issue, not scope creep. Deferred or blocked
work is an issue with that label, never an unticked task. How specs, steering, skills, hooks and
MCP servers fit together:
[docs/spec-driven-development.md](../../docs/spec-driven-development.md).

## Rendered manifests

- Never edit `deploy/` by hand. Change the source, run `task render`, commit
  both. CI (`task render:check`) fails when `deploy/` differs from its sources.
- One file per object: `deploy/<layer>/<app>/<kind>-<name>.yaml`.
- Not rendered: the `*/secrets/` directories (rendering would decrypt them)
  and upstream Helm charts, which stay versioned `chart:` sources.
- Every generated file (`deploy/`, the tech radar, CSS copies, vendored
  schemas and policies, lock files) is `linguist-generated` in
  `.gitattributes`, so GitHub folds it in pull request diffs. A new
  generator adds its output there.

## Secrets

- Only in `*.sops.yaml` files, encrypted to the age key in `.sops.yaml`;
  names and namespaces stay readable, values are encrypted.
- Plaintext sources (`secrets.local.env` and any `*.local.*` file) are
  git-ignored working copies on the operator's Mac. Never commit, quote or
  print them.
- PostgreSQL passwords are generated by CloudNativePG and never exist in git.
- Details: [docs/secrets.md](../../docs/secrets.md).

## Naming

- Each app under `apps/`: directory, Application and namespace share one
  name (`immich`, `mealie`, `theater`, ...).
- CNPG clusters: `<service>-postgresql` (`mealie-postgresql`,
  `sonarr-postgresql`, `home-assistant-postgresql`); `immich-db` and
  `keycloak-db` keep their historical names.
- Domains: `nedsi.io` is the public identity (the blog at the apex, its
  dashboard at `/homelab/`, anything public later); `lilalala.com` is the
  household's, for private and semi-private services and admin UIs.
- Household hostnames: `<prefix>.lilalala.com`, the prefix chosen per app
  (`media` for Immich, `cook` for Mealie).
- Hostname prefixes: household services get everyday words (`media`,
  `theater`, `cook`, `archive`, `wishlist`, ...); platform and operator tools keep their
  technical names (`argo`, `grafana`, `headlamp`, `hubble`, `auth`).
- Commits and pull request titles: Conventional Commits, titles under 70
  characters, every commit signed. Branches: `<type>/<topic>`.
- Kiro specs: `.kiro/specs/<name>/` with `requirements.md` (and its header),
  `design.md`, `tasks.md`. Everything else under `.kiro/` is local and git-ignored.

## Comments

Comments are useful but stay succinct:

- Say why, not what.
- A few lines per block at most.
- No history or narration: that belongs in the PR and the git log.
- Link the doc instead of repeating it.
- Delete comments that restate the code.
