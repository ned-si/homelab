# Tetragon enforcement: rollback, gate and flip

The enforcing TracingPolicies live in
[`platform/tetragon/enforce/`](../../platform/tetragon/enforce/), one file
each, with their exceptions in `enforce/exceptions.yaml`. Each one is in
`policy-mode: monitor` (events, no block) or `enforce` (blocks). The vendored
policies in `platform/tetragon/policies/` never block. Rules: area spec
[security, Requirement 13](../../.kiro/specs/security/requirements.md#requirement-13-tetragon-blocks-the-high-confidence-techniques-in-pods);
reasons: [threat-model.md](../threat-model.md#why-it-is-like-this).
A block pages as [RuntimeBlocked](alerts/RuntimeBlocked.md).

## Preconditions

The operator kubeconfig over the tailnet, a clone of the repository, `gh`,
yq v4, jq, and the signing key in the SSH agent (for the git step).

```sh
export KUBECONFIG=<operator-kubeconfig>
scripts/tetragon-observe.sh --status
```

Expected: a header, then one line per node and enforcing policy, `node`,
`policy`, `mode` (`enforce` or `monitor`), `state` (`enabled`). With no
enforcing policy: one line per node, `no enforcing policy`. Fewer than four
nodes: an agent is down ([TetragonAgentMissing](alerts/TetragonAgentMissing.md)).

## Rollback: a block broke a workload

Any time of day. It removes risk.

```sh
scripts/tetragon-observe.sh            # every enforcing policy
scripts/tetragon-observe.sh <policy>   # one, e.g. homelab-block-userns
```

1. Runtime, within a minute: `tetra tracingpolicy set-mode --domain k8s
   <policy> monitor` in all four agents at once. Blocks stop; events
   continue. Argo CD does not see a runtime mode, so self-heal does not undo
   it; an agent restart does.
2. The modes per node, as `--status` prints them. Expected: `monitor`
   everywhere. Exit 1 and `a node still enforces`: run it again; if a node
   still says `enforce`, restart its agent after step 3 has merged
   (`kubectl -n tetragon delete pod <agent pod>`, the DaemonSet recreates it
   with the mode of git).
3. Git, so it stays: a worktree from `origin/main`, `policy-mode: monitor`
   in the policy files, `task render`, a signed commit
   `fix(security): Tetragon enforcement back to monitor mode`, a pull request,
   `scripts/pr-merge.sh`. Expected: the PR URL, then pr-merge's
   `merged`. `git already says monitor`: nothing to commit, no PR.
   `signing failed (Bitwarden locked?)`: step 1 has taken effect; unlock the
   key and run the script again.

`--dry-run` prints the commands of step 1 and the diff of step 3 and changes
nothing.

Then write the cause in the flip's PR, and handle it as an exception (a PR
that changes `exceptions.yaml`, the policy's `podSelector` and the tests) or
as an issue. The policy waits for a new gate.

## Revert of a flip

A flip's diff is one `policy-mode` line and its `deploy/` copy, so the
rollback of that one policy is its revert:
`scripts/tetragon-observe.sh <policy>`. Do not `git revert` and wait for CI
alone: a wrong kill repeats in the meantime.

## The gate, before a flip

Read just before the merge, in Grafana Explore (Prometheus); each query must
return no result. Paste the queries and their results in the flip PR's body.
`<h>` is the whole hours since the staging merge, rounded up. `<vendored>` and
`<hook>` are `privileges-raise` and `create_user_ns` for
`homelab-block-userns`, `monitor-kernel-modules` and
`security_kernel_read_file` for `homelab-block-module-load`. For a block of
`init_module` (#2024) they are `homelab-observe-module-load-data` and
`security_kernel_load_data`, observed since its staging merge.

```promql
# Since staging: no event of the enforcing policy.
count(max_over_time(tetragon_policy_events_total{policy="<enforcing>"}[<h>h]))
```

```promql
# 30 days: no event of the hook from a pod outside the exceptions. One
# `unless` line per `metric` matcher of the policy in exceptions.yaml.
count by (namespace, workload, binary) (max_over_time(tetragon_policy_events_total{policy="<vendored>", hook="kprobe:<hook>", namespace!=""}[30d]))
unless count by (namespace, workload, binary) (max_over_time(tetragon_policy_events_total{policy="<vendored>", hook="kprobe:<hook>", <matcher>}[30d]))
```

Then the same 30-day query with `[<hours since 00:00Z, rounded up>h]`
instead of `[30d]`: nothing today either.

A result in any of them stops the flip; the gate is not waived.

## The flip

One PR per policy: its `policy-mode` from `monitor` to `enforce` and its
`deploy/` file (`task render`). Before the merge, record in the PR:

- the firing alerts: `ALERTS{alertstate="firing"}`;
- the restarting containers:
  `increase(kube_pod_container_status_restarts_total[30m]) > 0`;
- the Argo CD applications: `argocd app list`;
- each agent lists the policy `enabled`: `scripts/tetragon-observe.sh --status`.

Timing: weekdays only, and merge, sync and watch all end by 21:00Z.
`scripts/pr-merge.sh <n>` starts before 19:00Z. If GitHub has not merged by
20:15Z, stop pr-merge by its PID and run
`gh pr merge <n> --repo ned-si/homelab --disable-auto`; the flip waits for
the next weekday.

After Argo CD syncs `tetragon`: `scripts/tetragon-observe.sh --status` shows
the policy `enforce` on all four nodes.

## The watch, 30 minutes after the sync

| Check | Pass |
| --- | --- |
| Blocks | no series in `max_over_time(tetragon_policy_events_total{policy="<enforcing>"}[30m])` |
| Restarts | no container in `increase(kube_pod_container_status_restarts_total[30m]) > 0` that was not in the pre-merge list |
| Argo CD | every Application Synced and Healthy (`argocd app list`), or not for a reason other than this flip (another run's deploy, named in the PR) |
| Probes | every public blackbox probe has `probe_success` 1 |
| Alerts | no alert firing at the end that was not in the pre-merge list (the Watchdog excluded); one that resolved during the watch is fine |

The result goes in a PR comment. A failure caused by the flip: the
[rollback](#rollback-a-block-broke-a-workload) of that policy at once, the
cause in the PR. A failure with another cause: report it; the next flip
waits until it is resolved, and starts only after a passed watch.
