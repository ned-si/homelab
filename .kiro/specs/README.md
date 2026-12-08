# Specs

Two kinds of spec live here, and the header of each `requirements.md` says
which (repo-policy `spec-lifecycle` checks it):

```yaml
---
kind: change        # or area
status: active      # change: active or done; area: living
created: 2026-10-24
closed: 2026-10-30  # done only
issue: 750          # active change specs: the issue on the board
---
```

- A **change spec** is one bounded change: requirements, design, tasks, done
  when its tasks are. Named by outcome (`cilium-upgrades`, not a batch name).
  While `active` it has an issue on the [board](#the-board); when every task
  is ticked it becomes `done` with its `closed` date, and the issue closes.
- An **area spec** is `living`: how one area works today, each acceptance
  criterion naming its check, and the history of the area as ticked tasks
  with their PRs. It has no open tasks. New work in an area is an issue, and
  a change spec when it needs one; the area spec is updated when the change
  lands and alters how the area works.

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
| 6. The last task ticked | Header `status: done`, `closed: <date>`; the issue closes; the area spec updated if the area changed | Done |

Anything learned on the way that is not this spec's job becomes a new issue
(step 1), not a task here.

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
| [availability-counts-outages](availability-counts-outages/) | 2026-12-07 | #2251 | task 1: the fixtures; task 3.3: the 24-hour cadence gate, then the rules (task 4) and the dashboard (tasks 5-6) |
| [autoscaling](autoscaling/) | 2026-11-03 | #917 | task 1: the HA inventory and its repo-policy rules |
| [disaster-recovery-strategy](disaster-recovery-strategy/) | 2026-11-03 | #918 | task 1: the decision, the scenario table and the off-site inventory |
| [friends-media-requests](friends-media-requests/) | 2026-11-30 | #1949 | tasks 1-2: the invite script and the hidden names, then the Keycloak client and the app (tasks 3-5) |
| [home-automation](home-automation/) | 2026-11-04 | #1072 | task 1: the label photos, the inventory and the feasibility table, then phase 1 (tasks 2-12) |
| [household-access-groups](household-access-groups/) | 2026-11-04 | #1062 | task 4: the app accounts and deleting `family` and `media` (operator) |
| [image-provenance](image-provenance/) | 2026-11-18 | #725 | task 1: the image inventory and its read-only workflow |
| [import-blocked-downloads](import-blocked-downloads/) | 2026-12-08 | #2337 | task 1: the import pass with actions off, then the live dry run (task 2) and actions on (task 3) |
| [netpol-default-deny](netpol-default-deny/) | 2026-11-04 | #709 | task 1: the readiness rules every 2 minutes with the presence term, then the break-glass runbook and the flips |
| [observability-stack-choice](observability-stack-choice/) | 2026-12-04 | #801 | task 1: the open facts, then experiment A (tasks 2-10) and the operator's go on experiment B (task 11) |
| [public-website](public-website/) | 2026-11-13 | #971 | tasks 11-12: the Home and About text, one layout across the public pages |
| [tech-radar](tech-radar/) | 2026-11-25 | #1671 | task 3: the nav link, the landing card and the layout check, after public-website task 12 |
| [tetragon-enforcement](tetragon-enforcement/) | 2026-12-01 | #2022 | task 1: the open questions, then the alert, the rollback and the CI check before the first enforcing policy |

Change specs, done:

| Spec | Created | Closed |
| --- | --- | --- |
| [canary-tokens](canary-tokens/) | 2026-12-03 | 2026-12-04, task 2 dropped |
| [cilium-upgrades](cilium-upgrades/) | 2026-10-24 | 2026-11-02 |
| [dashboard-database-engines](dashboard-database-engines/) | 2026-11-26 | 2026-11-26 |
| [drum-charts-per-song-releases](drum-charts-per-song-releases/) | 2026-11-27 | 2026-11-30 |
| [drum-charts-site](drum-charts-site/) | 2026-11-26 | 2026-11-27 |
| [drum-charts-site-audio](drum-charts-site-audio/) | 2026-11-30 | 2026-11-30 |
| [drum-charts-song-cards](drum-charts-song-cards/) | 2026-11-27 | 2026-11-27, French with drum-charts-site task 7 |
| [ha-solar-energy](ha-solar-energy/) | 2026-12-01 | 2026-12-03, hardware in #2005 and #2006 |
| [homelab-dashboard](homelab-dashboard/) | 2026-11-20 | 2026-12-01 |
| [household-portal](household-portal/) | 2026-12-01 | 2026-12-03 |
| [immich-v3-migration](immich-v3-migration/) | 2026-10-16 | 2026-10-16 |
| [keycloak-subgroups](keycloak-subgroups/) | 2026-12-03 | 2026-12-03 |
| [merge-through-github-queue](merge-through-github-queue/) | 2026-11-27 | 2026-11-27 |
| [nas-on-truenas-scale](nas-on-truenas-scale/) | 2026-11-16 | 2026-11-18, snapshot destroy in #1497 |
| [own-code-vulnerability-scan](own-code-vulnerability-scan/) | 2026-12-07 | 2026-12-07 |
| [paperless-documents](paperless-documents/) | 2026-11-03 | 2026-11-04 |
| [paperless-personal-spaces](paperless-personal-spaces/) | 2026-12-03 | 2026-12-03 |
| [pentest-programme](pentest-programme/) | 2026-11-03 | 2026-11-16, task 6 deferred |
| [per-app-hardening](per-app-hardening/) | 2026-11-04 | 2026-11-13 |
| [pod-security-restricted](pod-security-restricted/) | 2026-11-04 | 2026-11-06 |
| [qbittorrent-config-and-cleanup](qbittorrent-config-and-cleanup/) | 2026-12-07 | 2026-12-07 |
| [scorecard-hardening](scorecard-hardening/) | 2026-10-16 | 2026-10-26 |
| [self-hosted-jamulus](self-hosted-jamulus/) | 2026-11-25 | 2026-11-25, the DNS record in #1742 |
| [site-theme-language](site-theme-language/) | 2026-11-25 | 2026-11-27 |
| [wave3-network-logs](wave3-network-logs/) | 2026-10-16 | 2026-11-02 |
| [wave3-reliability](wave3-reliability/) | 2026-10-16 | 2026-10-16 |
| [wave3-runtime-security](wave3-runtime-security/) | 2026-10-17 | 2026-10-27 |

Area specs, living (the as-is retrofit of 2026-10-16, #506):

| Spec | Area |
| --- | --- |
| [access-identity](access-identity/) | Keycloak realm as code, per-app groups, sessions, Tailscale and Headlamp, secrets |
| [backups-dr](backups-dr/) | restic, CNPG Barman, the PreSync freshness rule, restore tests, bucket immutability |
| [gitops-delivery](gitops-delivery/) | Argo CD layers, render in PR, the CI gate, Renovate automerge, image pinning, auto-rollback |
| [media-home](media-home/) | the theater stack, books, Home Assistant |
| [observability-alerting](observability-alerting/) | SLOs and budgets, paging policy, quiet hours, dashboards |
| [platform-talos](platform-talos/) | nodes, Talos config as code, tuppr upgrades, the CI rehearsal, drift check, eMMC monitoring |

The `wave3-*` names predate the naming rule; they stay, because PRs and
commits reference them.
