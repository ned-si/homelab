# Specs

Two kinds of spec live here, and the header of each `requirements.md` says
which (repo-policy `spec-lifecycle` checks it):

```yaml
---
kind: change        # or area
status: active      # change: active; area: living
created: 2026-10-24
issue: 750          # change specs: the issue on the board
---
```

- A **change spec** is one bounded change, and temporary: requirements,
  design, tasks. Named by outcome (`cilium-upgrades`, not a batch name).
  While `active` it has an issue on the [board](#the-board). When its last
  task is ticked it closes: its lasting content is folded into the area spec
  and the decisions, and the directory is deleted
  ([Closing a change spec](#closing-a-change-spec)).
- An **area spec** is `living`: how one area works today, each acceptance
  criterion naming its check, and the history of the area as ticked tasks
  with their PRs. It has no open tasks. New work in an area is an issue, and
  a change spec when it needs one; the area spec takes the change's
  requirements when the change spec closes.

No spec has `status: done`: a closed change spec is deleted, and
repo-policy fails on any `done` spec.

Not a spec: one-liners and single PRs (the PR description is the spec, the
issue labelled `type/task`), research (`type/research`) and hands-on work by
the owner (`type/operator`). Deferred work is an issue labelled `deferred`
with the reason, never an unticked task.

## From idea to done

| Step | Where | Board column |
| --- | --- | --- |
| 1. An idea, a deferred item, a postmortem action | An issue: `area/*`, `type/*`, `blocked` or `deferred` if it waits | Backlog |
| 2. Picked up, `type/task` | Straight to step 4: the PR description is the spec | In progress |
| 2. Picked up, `type/spec` | A change spec: `requirements.md` (header `active`, `issue: <n>`), `design.md`, `tasks.md` | Spec drafted |
| 3. The owner reviews requirements and design | Review comments, then the spec PR merges | Spec drafted |
| 4. One PR per task | `Spec: <name>#<task>` (or `No-spec: <reason>`), CI the gate, `scripts/pr-merge.sh` | In progress |
| 5. Each PR merged | The task ticked with its PR number | In progress |
| 6. The last task ticked | The spec closes: folded, deleted, a closed line in the [index](#index); the issue closes | Done |

Anything learned on the way that is not this spec's job becomes a new issue
(step 1), not a task here.

## Closing a change spec

The PR that ticks the last task, or the next one, closes the spec. Git
history and the PRs keep the full text; the tree keeps only what is still
true.

1. Fold the requirements and the behaviour that hold today into the
   matching area spec, each criterion naming its check. Check them against
   the code and the cluster; leave out what is no longer true.
2. Fold the design decisions, with their reasons and the rejected options,
   into [docs/decisions.md](../../docs/decisions.md) when they cut across
   areas, else into the "Why it is like this" section of the area's doc.
   No decision may exist only in history.
3. Copy no task: the ticked tasks and their PRs are the record.
4. Point every link to the spec (scripts, workflows, tests, docs) at the
   place its content moved to. Repo-policy fails on a path
   `.kiro/specs/<name>` whose spec is not in the tree, except in a link to
   the tree at a commit.
5. Delete the directory and replace its index line with a closed line,
   `| [<name>](https://github.com/ned-si/homelab/tree/<commit>/.kiro/specs/<name>/) | #<issue> | <closed> |`:
   `<commit>` is the full SHA of the last commit on `main` that has the spec
   (`git rev-parse origin/main` when the PR starts), `#<issue>` is `-` when
   the spec had none, and `<closed>` is `YYYY-MM-DD`, optionally followed by
   a short note (`2026-12-04, task 2 dropped`). The commit that removes the
   spec is a squash merge the PR cannot name, and its tree no longer has the
   spec.
6. The PR body says `Closes #<issue>`.

## The board

[github.com/users/ned-si/projects/1](https://github.com/users/ned-si/projects/1), linked to the repository.

Every idea starts as an issue ([open issues](https://github.com/ned-si/homelab/issues)),
labelled by area (`area/*`) and by kind (`type/spec`, `type/task`,
`type/research`, `type/operator`), plus `blocked` or `deferred` when it
waits. The project board orders them: Backlog, Spec drafted, In progress,
Done.

An issue labelled `type/spec` gets a change spec when it is picked up; the
spec's header links the issue, the issue links the spec. PRs carry
`Spec: <name>#<task>` (or `No-spec: <reason>`), and each task is ticked with
its PR number when it merges.

## Index

Change specs, active:

| Spec | Created | Issue | Open |
| --- | --- | --- | --- |
| [alert-triage](alert-triage/) | 2026-10-27 | #762 | task 5: the cluster objects and the route |
| [anime-manga-library](anime-manga-library/) | 2026-12-08 | #2312 | tasks 1-5: the anime profile, indexer, library, batch gate and manga ingest, then the confirmed series and volumes (tasks 6-7) |
| [api-keys-from-iac](api-keys-from-iac/) | 2026-12-23 | #715 | task 1: the seal script and the bootstrap prompt, then the Cloudflare tokens (tasks 2-3) |
| [autoscaling](autoscaling/) | 2026-11-03 | #917 | task 1: the HA inventory and its repo-policy rules |
| [chaos-experiments](chaos-experiments/) | 2026-12-23 | #733 | task 1: the runner in dry run, its rights and its admission policy, then the report, scheduled dry runs and docs, and live runs on a "yes" (tasks 2-4) |
| [cnpg-drain-on-upgrade](cnpg-drain-on-upgrade/) | 2026-12-23 | #741 | tasks 1-3: the maintenance script and its kind proof, then drained runs on homelab-w-1 and the control planes |
| [disaster-recovery-strategy](disaster-recovery-strategy/) | 2026-11-03 | #918 | task 1: the decision, the scenario table and the off-site inventory |
| [home-automation](home-automation/) | 2026-11-04 | #1072 | task 1: the label photos, the inventory and the feasibility table, then phase 1 (tasks 2-12) |
| [household-access-groups](household-access-groups/) | 2026-11-04 | #1062 | task 4: the app accounts and deleting `family` and `media` (operator) |
| [image-provenance](image-provenance/) | 2026-11-18 | #725 | task 1: the image inventory and its read-only workflow |
| [kubernetes-api-keycloak-login](kubernetes-api-keycloak-login/) | 2026-12-23 | #711 | task 1: the Keycloak client `kubernetes` and the `oidc:admins` binding, then the control-plane patch (task 2) |
| [lean-audit-policy](lean-audit-policy/) | 2026-12-23 | #736 | task 1: the lean policy on each control plane, then retention from a day's measurement and the volume alert (task 2) |
| [netpol-default-deny](netpol-default-deny/) | 2026-11-04 | #709 | task 1: the readiness rules every 2 minutes with the presence term, then the break-glass runbook and the flips |
| [observability-stack-choice](observability-stack-choice/) | 2026-12-04 | #801 | experiment B (tasks 12-18): the Grafana stack against Honeycomb |
| [openbao-cluster-secrets](openbao-cluster-secrets/) | 2026-12-23 | #713 | tasks 1-2: the `tofu` roles' rights, then the KMS key and unseal role, after #714's IAM OIDC provider; then ESO, the server and the Mealie proof of concept (tasks 3-10) |
| [pod-aws-web-identity](pod-aws-web-identity/) | 2026-12-23 | #714 | tasks 1-2: the workload role boundary and the public discovery bucket |
| [preprod-on-talos](preprod-on-talos/) | 2027-01-02 | #3159 | task 1: the Talos stage beside kind, on trial; then the list and docs, the v1.38 run, promotion after 30 green runs, kind's removal, the close (tasks 2-7) |
| [public-pastebin](public-pastebin/) | 2026-12-23 | #2405 | tasks 1-7: the app, its public route, probe and SLO, usage alert, canary, portal tile, docs |
| [public-website](public-website/) | 2026-11-13 | #971 | tasks 11-12: the Home and About text, one layout across the public pages |
| [read-only-root-filesystem](read-only-root-filesystem/) | 2026-12-23 | #1116 | tasks 1-2: the `ro-rootfs` check and the inventory script, then one namespace per task |
| [selinux-enforcing](selinux-enforcing/) | 2026-12-23 | #737 | tasks 1-3: the denial report, the readiness rules and alerts, the CI rehearsal in enforcing mode |
| [slo-unmeasured-time](slo-unmeasured-time/) | 2026-12-23 | #2260 | tasks 1-3: latency counts unmeasured time as slow, freshness counts a gap past 26 h, then the close |
| [solar-surplus-charging](solar-surplus-charging/) | 2026-12-09 | #2418 | stage 2 (tasks 9-12) once the grid reader and the solar bridge are in; stage 1's handoff: the first flash, the pairing and the supervised control test |
| [tech-radar](tech-radar/) | 2026-11-25 | #1671 | task 3: the nav link, the landing card and the layout check, after public-website task 12 |
| [weekly-agent-pass](weekly-agent-pass/) | 2026-12-23 | #727 | tasks 1-4: the docs-facts rule, the wrapper and its agents, a measured trial run, the `WeeklyPassStale` alert |

Change specs, closed: folded and deleted; the link opens the spec at the
last commit that had it.

| Spec | Issue | Closed |
| --- | --- | --- |
| [availability-counts-outages](https://github.com/ned-si/homelab/tree/7c65cd4c8b79d73aef330db3f1a75a0c031b28ab/.kiro/specs/availability-counts-outages/) | #2251 | 2026-12-08 |
| [canary-tokens](https://github.com/ned-si/homelab/tree/822df6d488f385737538d15a83b02f72c77f28e5/.kiro/specs/canary-tokens/) | #1618 | 2026-12-04, task 2 dropped |
| [ci-runs-affected-jobs](https://github.com/ned-si/homelab/tree/185bbd71c5510f8031dca1411c4c422273c3a1f0/.kiro/specs/ci-runs-affected-jobs/) | #2963 | 2026-12-25 |
| [cilium-upgrades](https://github.com/ned-si/homelab/tree/4b90d48388af0da52b950fb7196c88e8089fe09c/.kiro/specs/cilium-upgrades/) | - | 2026-11-02 |
| [dashboard-database-engines](https://github.com/ned-si/homelab/tree/274b902feee0674b45979673479dcb9aac184451/.kiro/specs/dashboard-database-engines/) | #1771 | 2026-11-26 |
| [drum-charts-per-song-releases](https://github.com/ned-si/homelab/tree/3e30ea9c7b9119c19ee0208a8e66048e2bb76834/.kiro/specs/drum-charts-per-song-releases/) | #1865 | 2026-11-30 |
| [drum-charts-site](https://github.com/ned-si/homelab/tree/3e30ea9c7b9119c19ee0208a8e66048e2bb76834/.kiro/specs/drum-charts-site/) | #1761 | 2026-11-27 |
| [drum-charts-site-audio](https://github.com/ned-si/homelab/tree/3e30ea9c7b9119c19ee0208a8e66048e2bb76834/.kiro/specs/drum-charts-site-audio/) | #1939 | 2026-11-30 |
| [drum-charts-song-cards](https://github.com/ned-si/homelab/tree/3e30ea9c7b9119c19ee0208a8e66048e2bb76834/.kiro/specs/drum-charts-song-cards/) | #1878 | 2026-11-27, French with drum-charts-site task 7 |
| [friends-media-requests](https://github.com/ned-si/homelab/tree/70b0436e6b40f154f5545ea30bca3e9a35492867/.kiro/specs/friends-media-requests/) | #1949 | 2026-12-22, no invitation sent by default |
| [grafana-energy-dashboard](https://github.com/ned-si/homelab/tree/eb21653b32ded8460548b0745df719cb38d161ed/.kiro/specs/grafana-energy-dashboard/) | #2872 | 2026-12-24, task 6 in #3004 |
| [ha-solar-energy](https://github.com/ned-si/homelab/tree/30be3b22c3c303072d3a09702aeb3a8ac1de3e01/.kiro/specs/ha-solar-energy/) | #1987 | 2026-12-03, hardware in #2005 and #2006 |
| [homelab-dashboard](https://github.com/ned-si/homelab/tree/274b902feee0674b45979673479dcb9aac184451/.kiro/specs/homelab-dashboard/) | #1950 | 2026-12-01 |
| [household-portal](https://github.com/ned-si/homelab/tree/5d206ddd538d2fdec7e3844ee2a0c8bfc360ec83/.kiro/specs/household-portal/) | #2117 | 2026-12-03 |
| [immich-v3-migration](https://github.com/ned-si/homelab/tree/4b90d48388af0da52b950fb7196c88e8089fe09c/.kiro/specs/immich-v3-migration/) | - | 2026-10-16 |
| [import-blocked-downloads](https://github.com/ned-si/homelab/tree/e413ffa8a54e30e17bbeb8e56380ad9e0cee21cf/.kiro/specs/import-blocked-downloads/) | #2337 | 2026-12-08 |
| [keycloak-subgroups](https://github.com/ned-si/homelab/tree/0d44060c64e0a4d6f20104ff68fa4fcdfd062937/.kiro/specs/keycloak-subgroups/) | #2133 | 2026-12-03 |
| [merge-through-github-queue](https://github.com/ned-si/homelab/tree/4b90d48388af0da52b950fb7196c88e8089fe09c/.kiro/specs/merge-through-github-queue/) | #1832 | 2026-11-27 |
| [nas-on-truenas-scale](https://github.com/ned-si/homelab/tree/a1f2fb705056a6d6ab51d40afdab99dfaaaa5dbb/.kiro/specs/nas-on-truenas-scale/) | - | 2026-11-18, snapshot destroy in #1497 |
| [own-code-vulnerability-scan](https://github.com/ned-si/homelab/tree/822df6d488f385737538d15a83b02f72c77f28e5/.kiro/specs/own-code-vulnerability-scan/) | #2272 | 2026-12-07 |
| [paperless-documents](https://github.com/ned-si/homelab/tree/0d44060c64e0a4d6f20104ff68fa4fcdfd062937/.kiro/specs/paperless-documents/) | - | 2026-11-04 |
| [paperless-personal-spaces](https://github.com/ned-si/homelab/tree/0d44060c64e0a4d6f20104ff68fa4fcdfd062937/.kiro/specs/paperless-personal-spaces/) | #2094 | 2026-12-03 |
| [pentest-programme](https://github.com/ned-si/homelab/tree/822df6d488f385737538d15a83b02f72c77f28e5/.kiro/specs/pentest-programme/) | #718 | 2026-11-16, task 6 deferred |
| [per-app-hardening](https://github.com/ned-si/homelab/tree/a3e3a8aba7ffb469814f02aa911d9653142cb0b3/.kiro/specs/per-app-hardening/) | #726 | 2026-11-13 |
| [pod-security-restricted](https://github.com/ned-si/homelab/tree/a3e3a8aba7ffb469814f02aa911d9653142cb0b3/.kiro/specs/pod-security-restricted/) | #724 | 2026-11-06 |
| [qbittorrent-config-and-cleanup](https://github.com/ned-si/homelab/tree/30be3b22c3c303072d3a09702aeb3a8ac1de3e01/.kiro/specs/qbittorrent-config-and-cleanup/) | #2263 | 2026-12-07 |
| [scorecard-hardening](https://github.com/ned-si/homelab/tree/a3e3a8aba7ffb469814f02aa911d9653142cb0b3/.kiro/specs/scorecard-hardening/) | - | 2026-10-26 |
| [self-hosted-jamulus](https://github.com/ned-si/homelab/tree/30be3b22c3c303072d3a09702aeb3a8ac1de3e01/.kiro/specs/self-hosted-jamulus/) | - | 2026-11-25, the DNS record in #1742 |
| [site-theme-language](https://github.com/ned-si/homelab/tree/5d206ddd538d2fdec7e3844ee2a0c8bfc360ec83/.kiro/specs/site-theme-language/) | #1662 | 2026-11-27 |
| [talos-generator-replacement](https://github.com/ned-si/homelab/tree/2e9264e2a1a1c1aa27d54e69cef9e9ad97a1f384/.kiro/specs/talos-generator-replacement/) | #2878 | 2026-12-25 |
| [tetragon-enforcement](https://github.com/ned-si/homelab/tree/a5b7257fe8c2cb716d0cb07460395e0f3cda3efe/.kiro/specs/tetragon-enforcement/) | #2022 | 2026-12-22 |
| [wave3-network-logs](https://github.com/ned-si/homelab/tree/a1f2fb705056a6d6ab51d40afdab99dfaaaa5dbb/.kiro/specs/wave3-network-logs/) | - | 2026-11-02 |
| [wave3-reliability](https://github.com/ned-si/homelab/tree/a1f2fb705056a6d6ab51d40afdab99dfaaaa5dbb/.kiro/specs/wave3-reliability/) | - | 2026-10-16 |
| [wave3-runtime-security](https://github.com/ned-si/homelab/tree/a1f2fb705056a6d6ab51d40afdab99dfaaaa5dbb/.kiro/specs/wave3-runtime-security/) | - | 2026-10-27 |

Area specs, living (six from the as-is retrofit of 2026-10-16, #506):

| Spec | Area |
| --- | --- |
| [access-identity](access-identity/) | Keycloak realm as code, per-app groups, sessions, Tailscale and Headlamp, secrets |
| [backups-dr](backups-dr/) | restic, CNPG Barman, the PreSync freshness rule, restore tests, bucket immutability |
| [first-party-sites](first-party-sites/) | the sites this repo builds: landing page, blog, dashboard, tech radar, drum charts, household portal |
| [gitops-delivery](gitops-delivery/) | Argo CD layers, render in PR, the CI gate, Renovate automerge, image pinning, auto-rollback |
| [media-home](media-home/) | the theater stack, books, Home Assistant |
| [observability-alerting](observability-alerting/) | SLOs and budgets, paging policy, quiet hours, dashboards, runbooks, logs |
| [platform-talos](platform-talos/) | nodes, Talos config as code, tuppr upgrades, the CI rehearsal, drift check, eMMC monitoring, volume labels, the NAS |
| [security](security/) | admission policy, workload hardening, runtime detection, network policies, canaries, pentests, vulnerability scanning, supply chain |
