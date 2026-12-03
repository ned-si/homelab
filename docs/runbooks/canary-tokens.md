# Canary tokens: drills, rotation and the never-touch list

Canary tokens are decoy credentials that nothing legitimate reads or uses.
They are listed in
[`platform/canary-tokens/decoys.yaml`](../../platform/canary-tokens/decoys.yaml)
with the read allowlist, and a touch pages
[CanaryTokenTouched](alerts/CanaryTokenTouched.md) day and night. Design and
rollout: the spec [canary-tokens](../../.kiro/specs/canary-tokens/).

## Decoys

| Canary | Decoy | Read detected by | Use detected by | Drill kinds |
| --- | --- | --- | --- | --- |
| `kube-token` | ServiceAccount `kube-system/cluster-backup` and its legacy token Secret `kube-system/cluster-backup-token` ([`kube-token.yaml`](../../platform/canary-tokens/kube-token.yaml)) | audit log: a 2xx `get` (or a `list` or `watch` by name) by an identity off the allowlist; any other verb is a `write` | audit log: any request as `system:serviceaccount:kube-system:cluster-backup`, refused or not | `read`, `use` |

The tokens are written by the token controller in the cluster: git holds
the Secret with its type and annotation and no data. No role binding names
a decoy ServiceAccount (CI), so a stolen token can authenticate and do
nothing else.

The audit log is read by `canary-audit`, a Vector DaemonSet in `logging` on
the three control planes ([`audit/`](../../platform/canary-tokens/audit/),
[observability.md](../observability.md#canary-tokens)). If it stops reading,
[CanaryDetectionBlind](alerts/CanaryDetectionBlind.md) fires with
`reason="audit"`.

## Preconditions

- The operator kubeconfig over the tailnet (the drill writes in
  `monitoring` and reads a decoy), a clone of the repository at
  `origin/main`, yq v4, jq and curl.
- Monday to Friday, 08:00-21:00 UTC: the script refuses other times
  (exit 2), so no drill pages at night.

```sh
export KUBECONFIG=<operator-kubeconfig>
scripts/canary-drill.sh kube-token --dry-run
```

Expected: `dry-run: canary kube-token (token), kinds: read use`, then the
five steps. `unknown canary` (exit 64): the clone is older than the canary.

## Drill: kube-token

```sh
scripts/canary-drill.sh kube-token
```

The script recreates the marker `monitoring/canary-drill-kube-token`, waits
for Prometheus to see it, reads the token from the decoy Secret (a `read`
by `talos:admin`), then uses it for a SelfSubjectReview and a list of
Secrets in `kube-system` (two `use` touches; the list must be refused).
Expected, within about two minutes:

```text
  read: kube-system/cluster-backup-token
  use: system:serviceaccount:kube-system:cluster-backup, SelfSubjectReview ok, list Secrets in kube-system refused (403)
canary-drill: kube-token PASS
  kinds: read use
  read: user=talos:admin verb=get ref=kube-system/cluster-backup-token
  use: user=system:serviceaccount:kube-system:cluster-backup verb=create ref=/
  use: user=system:serviceaccount:kube-system:cluster-backup verb=list ref=kube-system/
  firing <n> s after the first touch
  ntfy-urgent: sent +1, failed +0
```

The phone shows `DRILL CRITICAL: CanaryTokenTouched [kube-token]` at
priority 5, and the resolved message about ten minutes later. Any other
exit code: the canary is broken; the codes are in the script's header. Fix
it with a PR and run the drill again.

## A touch outside a drill

Follow [CanaryTokenTouched](alerts/CanaryTokenTouched.md): who, from where,
which decoy, then revoke the identity and rotate the decoy. A `DRILL` page
while nobody runs a drill is real.

## Rotation

After a real touch, or when a decoy value may have left the cluster (a
scanner flagged it, a backup or an etcd snapshot was lost).

`kube-token`: delete the token Secret under a drill marker, so the delete
pages as a drill; Argo CD recreates it and the token controller writes a
new token.

```sh
scripts/canary-drill.sh kube-token --marker-only
kubectl -n kube-system delete secret cluster-backup-token
sleep 180
kubectl -n kube-system get secrets | grep cluster-backup
```

Expected: `canary-drill: kube-token marker active`, `secret
"cluster-backup-token" deleted`, a `DRILL` page of kind `write`, then
`cluster-backup-token   kubernetes.io/service-account-token   3` (a list
shows the decoy without reading it). Then run the drill: it proves the new
token pages.

## Never touch

For the operator and for every agent. Each line is a page otherwise.

- Never name a decoy in a command: no `kubectl get`, `describe`, `edit` or
  `delete` of `cluster-backup` or `cluster-backup-token`, and do not open
  them in Headlamp. Lists are fine (`kubectl get secrets -A`,
  `scripts/status.sh`): a list is not a touch. Argo CD's UI is on the
  allowlist and masks the values.
- Never use a decoy token, copy it, or put it in a kubeconfig.
- The drill script is the only sanctioned toucher, and only on weekdays in
  daylight.
- Never bind a role to a decoy ServiceAccount or run a pod as one; CI
  refuses both in git.
- No file under `deploy/` or `scripts/` names a decoy except those in
  `allowed_refs` of `decoys.yaml` (CI).
- Never silence `CanaryTokenTouched`; `scripts/maintenance-silence.sh`
  leaves it out on every target. A false positive is a PR to `decoys.yaml`
  and the configuration it drives, with the reason.
