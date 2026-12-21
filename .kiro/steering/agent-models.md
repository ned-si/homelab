---
inclusion: always
---
# Agent models

Every workflow step sets `modelId` and `effortLevel`. Every step that is not on Opus sets `onModelNotOffered: "inherit"`.

| Step | Model | Effort |
| --- | --- | --- |
| Orchestrator, planning, design, specs, research | claude-opus-5.5 | high; xhigh for one-way changes |
| Every review, including the convergence reviewer | claude-opus-5.5 | high |
| Coding outside the CI-strong areas | claude-opus-5.5 | high |
| Coding inside the CI-strong areas (trial: Go modules only) | claude-sonnet-5.5 | medium |
| Docs, runbooks, blog, translations; closing a spec | claude-opus-5.5 | medium |
| Media API tasks without deletes or moves; check and status reports | claude-sonnet-5.5 | medium |
| Setup, log exports, merge and CI wait, PR submit, bookkeeping | claude-haiku-5.5 | low |

CI-strong areas: `dashboard/`, `portal/`, `techradar/`, `drumcharts/`; later `tests/` with the scripts they cover, `policies/kyverno/`,
`tests/prometheus/`, `tests/alertmanager/`. A PR that also touches anything else is not CI-strong.
Always Opus: `talos/`, `esphome/`, `bootstrap/`, `infrastructure/`, `platform/`, `components/`, `.github/`, `scripts/ci/`, `ci/`, `*/secrets/`,
specs, scripts that act on the cluster, and any live change other than the media API tasks above.

- A cheaper coder works only from a PR-sized handoff written by an Opus planner: a prompt for a highly capable trusted agent with files,
  acceptance criteria and verify commands.
- A merge or setup step on Haiku stops and reports on red CI or anything unexpected; it fixes nothing.
- A fixer escalates to claude-opus-5.5 high on its second round, or on a security or spec finding.
- A revert or a security finding on a cheaper-model PR puts that area back on Opus until the operator decides.
- Each run report lists every PR with the model and effort that wrote it.
