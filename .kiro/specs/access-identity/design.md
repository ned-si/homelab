# Design: access-identity (as-is)

## Overview

```mermaid
flowchart LR
  U[browser / phone app] -->|443 on .254| GW[Gateway: security headers]
  GW --> APP[app] -->|OIDC| KC[Keycloak realm homelab]
  GW --> P[oauth2-proxy theater-sso] -->|OIDC| KC
  KC -->|access-<client> flow: role access or deny| APP
  OP[operator device] -->|tailnet| TS[Tailscale operator: API proxy, auth mode] --> API[kube-apiserver]
  GW --> HS[headlamp-sso] --> HL[Headlamp, read-only SA]
  HS -->|OIDC, group admins| KC
  G[git: *.sops.yaml] -->|KSOPS on repo-server, age key| S[Secrets]
```

Identity has one source (Keycloak); web UIs are public behind it, and the
cluster APIs have one path (the tailnet); secrets have one store (SOPS in git, age key off-cluster
plus the `sops-age` Secret).

## Components

| Path | Role |
| --- | --- |
| `platform/keycloak/realm/` | `sessions.conf`, `platform.conf`, `clients.conf`, `access.conf`, `apply.sh` |
| `platform/keycloak/realm/groups.conf` | Subgroups of the audience groups (`friends`, `relatives`, `household`), one path per line: labels, no role mapping, members also in the top-level group |
| `platform/keycloak/realm-settings.yaml` | PostSync Job `keycloak-realm-settings`: apply and read back |
| `apps/theater/sso.yaml`, `platform/headlamp/resources/sso.yaml` | oauth2-proxy in front of apps without OIDC |
| `apps/seerr/settings.yaml`, `scripts/plex-invite.py` | Seerr's Plex-only sign-in and its owner as code; Plex shares from the operator's local list |
| `platform/tailscale-operator/` | Operator chart, API proxy RBAC, ProxyClass `restricted`, Connector `home-exit` |
| `bootstrap/tailscale/policy.hujson`, `.github/workflows/tailscale-policy.yaml` | Tailnet policy in git, tested on PR, applied on merge |
| `platform/headlamp/` | Headlamp chart values, HTTPRoute, RBAC, network policy |
| `platform/agent-access/rbac.yaml` | Read-only ServiceAccount for agents |
| `.sops.yaml`, `*/secrets/*.sops.yaml` | SOPS rules and sealed Secrets, one `.example` template each |
| `ci/secret-rotation.tsv`, `scripts/ci/secret_rotation.py`, `.github/workflows/secret-age.yaml` | Rotation classes, coverage and age checks |
| `scripts/leak-check.sh`, `secrets-check.sh`, `placeholder-check.sh` | Pre-commit and CI secret checks |
| `infrastructure/gateway/`, `.zap/rules.tsv`, `.github/workflows/dast.yaml` | Header filters, ZAP waivers, weekly DAST |
| `infrastructure/namespaces/namespaces.yaml` | Pod Security labels per namespace |

## Decisions

| Decision | Where |
| --- | --- |
| Long sessions for user apps, 12 h for platform tools | [architecture.md](../../../docs/architecture.md#sessions) |
| OTP for `admins` and the Keycloak admin; the realm Job on client credentials | [decisions.md](../../../docs/decisions.md#otp-for-admins-client-credentials-for-automation) |
| Access enforced at Keycloak, per client, by group; users stay out of git | [architecture.md](../../../docs/architecture.md#per-app-access) |
| Subgroups are labels: members stay in the top-level group, no role, `full.path=false` | [decisions.md](../../../docs/decisions.md#keycloak-subgroups-are-labels) |
| One oauth2-proxy routing by path; app form logins kept as break-glass | [theater.md](../../../docs/theater.md#why-it-is-like-this) |
| Tailscale operator in auth mode, no inbound port | [remote-access.md](../../../docs/remote-access.md#why-it-is-like-this) |
| UIs public behind SSO and group gating, cluster APIs on the tailnet | [decisions.md](../../../docs/decisions.md#uis-public-behind-sso-cluster-apis-on-the-tailnet) |
| SOPS with one age key; no secret store in the boot path | [secrets.md](../../../docs/secrets.md#why-it-is-like-this) |
| Seerr public with its own Plex sign-in, no Keycloak gate: an accepted risk | [decisions.md](../../../docs/decisions.md#seerr-one-plex-login-an-accepted-risk) |
| LAN addressing is public | [decisions.md](../../../docs/decisions.md#lan-addressing-is-public) |
| Trust boundaries and accepted risks | [threat-model.md](../../../docs/threat-model.md#why-it-is-like-this) |

## Error handling

| Failure | What happens |
| --- | --- |
| Realm value drifts or `apply.sh` fails | the PostSync Job fails, the `keycloak` sync fails |
| Keycloak down | new SSO logins fail; each app's local admin is the break-glass; Headlamp is unavailable, `kubectl` over the tailnet still works |
| Lost phone | sign the user out in Keycloak and in the app; remove the device from the tailnet ([remote-access.md](../../../docs/remote-access.md#revoke-a-device)); delete its OTP credential ([keycloak-otp.md](../../../docs/runbooks/keycloak-otp.md#reset-a-lost-authenticator)) |
| Admin OTP lost and no admin console | the master client `realm-settings` deletes the OTP credential ([keycloak-otp.md](../../../docs/runbooks/keycloak-otp.md#break-glass)) |
| Tailnet policy rejected | the workflow fails and posts to ntfy; the tailnet keeps the old policy |
| A credential leaks | rotate per [secrets.md](../../../docs/secrets.md#rotating-a-credential); postmortem required ([sre.md](../../../docs/sre.md#postmortems)) |
