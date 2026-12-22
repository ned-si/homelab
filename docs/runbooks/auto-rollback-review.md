# Review a reverted Renovate version

The auto-rollback reverted a Renovate update and opened an issue titled
`Review the reverted update: <subject>`. Until that issue is closed, the
reverted version has a review gate in `.github/renovate.json5`: Renovate
opens its pull request again, without automerge and labelled `no-automerge`,
and the Renovate train skips it. Why it works this way:
[decisions.md](../decisions.md#automatic-rollback).

An agent or the operator can do this review. Do not edit the gate by hand:
closing the issue lifts it.

## Preconditions

- `gh` signed in for `ned-si/homelab`; `kubectl` on the tailnet for step 2.
- The issue number `<issue>`, the Application `<app>` and the reverted
  commit `<sha>`, all in the issue body.

## Steps

1. Read what the revert recorded:

   ```sh
   gh issue view <issue> --repo ned-si/homelab
   gh pr list --repo ned-si/homelab --label no-automerge --state open
   ```

   Expected: the issue lists the gated version (`<depName>` `<version>`) and
   the evidence links; the second list shows Renovate's pull request of that
   version, `<pr>`, with the note `Held for review after an automatic
   revert: #<issue>`. No pull request yet: Renovate opens it on its next run.

2. Find why `<app>` failed. Start with the workflow run and the Argo CD
   Application linked in the issue, then the events and logs of that version:

   ```sh
   kubectl -n <namespace> get events --sort-by=.lastTimestamp | tail -n 30
   kubectl -n <namespace> logs <pod> --previous --tail=100
   ```

   Read the release notes of `<version>`. Write the cause in the issue as a
   comment.

3. Decide:

   - The version is fine with a fix: merge the fix first, then Renovate's
     pull request by hand: `scripts/pr-merge.sh <pr>`. Expected: it merges
     on green `ci`, and the app stays Healthy in Argo CD.
   - The version is broken: close Renovate's pull request, so Renovate
     skips that version (it says so in a comment):
     `gh pr close <pr> --repo ned-si/homelab`.

4. Close the issue with the reason:

   ```sh
   gh issue close <issue> --repo ned-si/homelab --comment "<cause and decision>"
   ```

   Expected: within a few minutes `auto-rollback-lift` opens
   `chore(renovate): lift auto-rollback review gates`, which merges on green
   `ci`:

   ```sh
   gh run list --repo ned-si/homelab --workflow auto-rollback-lift.yaml --limit 1
   ```

When a later version of the package merges first, the lift closes the issue
itself with a comment that names the commit, and removes the gate.

## If it differs

- The lift run failed or made no pull request: read its summary
  (`gh run view <run> --log`). It warns when it cannot read the issue, or
  when the reverted commit is not on `main`. Run it again with
  `gh workflow run auto-rollback-lift.yaml --repo ned-si/homelab`.
- Close the issue only after step 3: once the gate is gone, an open pull
  request of that version automerges again.

## Rollback

Reopening the issue does not bring the gate back. To hold the version again,
close Renovate's pull request (step 3).
