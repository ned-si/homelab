---
kind: change
status: done
created: 2026-12-03
closed: 2026-12-04
issue: 1618
---
# Requirements: canary-tokens

## Introduction

Runtime detection today watches what a process does (Tetragon, spec
[tetragon-enforcement](../tetragon-enforcement/)). It does not see an
intruder who reads credentials and uses them, inside the cluster or from
anywhere else. Canary tokens close that gap: decoy credentials that nothing
legitimate ever reads or uses, so the first touch means someone is inside
or has stolen something, and it pages (`action: human`).

Operator decisions (2026-12-03): canary tokens are the next detection step;
a public honeypot is rejected (it collects scanner noise and adds
exposure); no paid services; a touched canary pages; drills are marked so
the operator knows a page is a test. Issue #1618 adds: decoys watched by
Tetragon and the Kubernetes audit log, one alert per touch, a runbook, and
at most a count on the public dashboard (operator, 2026-11-24: not part of
the dashboard's Security card).

Operator decision (2026-12-03, after task 2): the `kube-token` canary and
the Kubernetes audit log as a detection source are dropped. On Talos the
audit log is readable only through a control-plane kubelet mount and a pod
that reads every API request, a bigger target than a decoy protects
([design, Rejected](design.md#rejected-decoys-and-paths)).

This spec builds two canaries, one deterministic detection path per
touch, one alert, a drill script and its marker, the checks that keep the
decoys powerless and out of git, and the runbooks. The decisions and their
reasons are in [design.md](design.md).

## Glossary

- **Canary**: one decoy credential and its detection, named by an id:
  `pod-token` or `aws-key`. The list and the decoy names live
  in `platform/canary-tokens/decoys.yaml`. Unrelated to the existing
  `nas-canary` and Paperless canary objects, which are synthetic checks.
- **Decoy**: the object that holds the credential: a ServiceAccount and its
  token Secret, or an IAM user and the Secret that holds its key.
- **Plant**: a decoy token mounted as a file in an app container.
- **Touch**: an event of a canary. A **read** (the decoy was returned or
  its file read), a **write** (the decoy Secret was changed or deleted), or
  a **use** (a request authenticated with the decoy credential).
- **Allowlist**: the identities and verbs that may read or write a decoy
  Secret without a touch, each with a reason, in `decoys.yaml`.
- **Drill**: `scripts/canary-drill.sh <canary>`, a real touch made on
  purpose to prove the canary pages.
- **Drill marker**: the ConfigMap `monitoring/canary-drill-<canary>`. A
  touch within 90 minutes of its creation is labelled `drill: "true"`.
- **Weekday window**: Monday to Friday, 08:00-21:00Z.

## Requirements

### Requirement 1: Two canaries on the realistic paths

**User story:** As the operator, I want a few decoys where an intruder
looks first, so that the likely paths are covered without decoys everywhere.

#### Acceptance criteria

1. THE cluster SHALL run exactly the canaries `pod-token` and `aws-key`,
   listed in `platform/canary-tokens/decoys.yaml`.
2. Dropped (2026-12-03): `kube-token`, a ServiceAccount token in
   `kube-system`. Its touches show only in the Kubernetes audit log, which
   Talos makes readable only through a control-plane kubelet mount and a
   pod that reads every API request.
3. `pod-token` SHALL be a ServiceAccount `ops-admin` and its token Secret
   `ops-admin-token` in each of the namespaces `immich`, `mealie`,
   `paperless`, `books`, `home`, `theater` and `seerr`, the token mounted
   read-only, file mode 0644, at `/var/run/secrets/kubernetes.io/serviceaccount` in the main
   container of `immich-server`, `mealie`, `paperless`, `calibre-web`,
   `audiobookshelf`, `home-assistant`, `jellyfin`, `plex` and `seerr`.
4. `aws-key` SHALL be the IAM user `ned-si-homelab-backups-admin` with one
   access key, held in the Secret `backup-verify/s3-backup-admin`
   (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION`).
5. THE decoys rejected in the design (a Keycloak user, an SSH key, a file
   on the NAS, an AWS key inside app pods, a public honeypot) SHALL NOT be
   built.

### Requirement 2: Deterministic detection of every touch

**User story:** As the operator, I want each touch detected by a rule, not
a model, so that a page is a fact I can check.

#### Acceptance criteria

1. Dropped (2026-12-03): named reads and writes of decoy Secrets, seen
   only in the Kubernetes audit log (1.2).
2. Dropped (2026-12-03): requests authenticated as a decoy ServiceAccount,
   for the same reason. The drills still check that a decoy token is
   refused (7.4).
3. WHEN a process in a planted container reads a file under
   `/var/run/secrets/kubernetes.io/serviceaccount/` or
   `/run/secrets/kubernetes.io/serviceaccount/`, THE system SHALL record a
   read touch of `pod-token` (Tetragon).
4. WHEN CloudTrail event history in any enabled AWS region holds an event
   made by the IAM user `ned-si-homelab-backups-admin`, THE system SHALL
   record a use touch of `aws-key`.
5. THE detection SHALL use no LLM, no third-party canary service, no paid
   service, and no AWS resource beyond the decoy user, its key and two
   read permissions: no EventBridge rule, SNS topic, Lambda function,
   CloudWatch Logs group, CloudTrail trail or data event.
6. EVERY touch SHALL reach Alertmanager through a Prometheus metric: the
   Tetragon events and the AWS exporter's gauge.
7. A Tetragon touch SHALL notify within 5 minutes; an AWS
   touch within 30 minutes.
8. Dropped (2026-12-03) with 2.1.

### Requirement 3: One page per touch, through quiet hours

**User story:** As the operator, I want one clear page when a canary is
touched, day or night, so that I can act while the intruder is still there.

#### Acceptance criteria

1. EACH touch SHALL fire `CanaryTokenTouched` with `severity: critical`,
   `category: security`, `action: human`, `mitre_technique: T1552`, the
   labels `canary`, `kind` and `drill`, and the detail labels of its path.
2. `CanaryTokenTouched` SHALL go to the receiver `ntfy-urgent`, with no
   mute time interval, grouped by `alertname`, `canary` and `drill`,
   `group_wait` 30s, `repeat_interval` 1h; no silence made by
   `scripts/maintenance-silence.sh` SHALL match it, whatever its target.
3. THE notification title SHALL name the canary and start with `DRILL`
   when `drill` is `"true"`.
4. THE alert SHALL have promtool cases for every path and both drill
   states, `tests/alertmanager/routes.txt` lines for both drill states, the
   runbook `docs/runbooks/alerts/CanaryTokenTouched.md` with its line in
   `docs/runbooks/alerts/README.md`, and its rows in the PAGE table and the
   quiet-hours exceptions of `docs/sre.md`.

### Requirement 4: Drills that prove each canary and are marked

**User story:** As the operator, I want each canary proven by a real
touch, and drill pages marked, so that I trust the canaries and never
mistake a test for an attack.

#### Acceptance criteria

1. `scripts/canary-drill.sh <canary>` SHALL make the canary's real read
   and use touches, as listed per canary in the design.
2. BEFORE the first touch, THE script SHALL recreate the drill marker and
   wait until Prometheus reports it active; IF it is not active within 3
   minutes, THEN the script SHALL exit without touching.
3. WHILE a canary's drill marker is younger than 90 minutes, ITS touches
   SHALL fire with `drill: "true"`; otherwise with `drill: "false"`.
4. THE script SHALL refuse to run outside the weekday window.
5. THE script SHALL exit 0 only if the drill alert fired for every
   expected touch kind, no `drill: "false"` alert of that canary fired
   during the run, and Alertmanager counted a sent notification and no
   failed one for the receiver `ntfy-urgent` during the run; IF the sent
   notification cannot be attributed to that receiver, THEN the drill
   SHALL fail.
6. THE script SHALL never print, log or write a decoy value, and SHALL
   have a bash test in `tests/bash/`.
7. `--marker-only` SHALL create the marker and wait for it without
   touching; `--dry-run` SHALL print the steps without changing anything.
8. IF a canary has no drill marker younger than 100 days, THEN
   `CanaryDetectionBlind` SHALL fire with `reason: drill-stale`.

### Requirement 5: Real-looking values, never in git

**User story:** As the operator, I want decoys that look and work like real
credentials while the repository stays public and clean.

#### Acceptance criteria

1. THE token Secrets SHALL be committed without data; Kubernetes SHALL
   generate the tokens in the cluster.
2. THE AWS key SHALL be generated by AWS on `tofu apply` and reach git only
   as SOPS ciphertext, sealed by `scripts/canary-aws-seal.sh`, which writes
   no plaintext to disk or to its output.
3. THERE SHALL be no gitleaks allowlist entry, `.gitleaksignore`
   fingerprint, Trivy ignore or push-protection bypass for any decoy.
4. `platform/secrets/s3-backup-admin.sops.yaml.example` SHALL hold
   placeholders only, and `ci/secret-rotation.tsv` SHALL list the sealed
   file with class `static`.
5. NO metric, log line, alert, PR or issue SHALL contain a decoy value.

### Requirement 6: No false positives from our own tools

**User story:** As the operator, I want backups, scanners, my tools and the
agents' scripts never to touch a decoy, so that every page is real.

#### Acceptance criteria

1. Dropped (2026-12-03) with 2.1: with no audit-log reader there is no
   read allowlist; task 3 removes it from `decoys.yaml`.
2. IF a manifest under `deploy/` or a script under `scripts/` names a
   decoy, outside the files listed in `decoys.yaml` `allowed_refs`, THEN CI
   SHALL fail.
3. EACH false-positive source in the design's table SHALL be excluded by
   the mechanism the table names.
4. THE Tetragon policy SHALL apply only to pods labelled
   `homelab.lilalala.com/canary: plant`.
5. IF a touch is found to be a false positive, THEN the fix SHALL be a pull
   request to `decoys.yaml` and the configuration it drives, with the
   reason; never a lasting silence or a manual cluster change.
6. THE internal pentest run SHALL start under a `pod-token` drill marker,
   renewed every 60 minutes while it lasts, and THE alert-triage route,
   when added, SHALL NOT take `CanaryTokenTouched`.

### Requirement 7: Decoys that grant nothing

**User story:** As the operator, I want a stolen decoy to be useless, so
that the canary never becomes the breach.

#### Acceptance criteria

1. IF any RoleBinding or ClusterRoleBinding under `deploy/` names a decoy
   ServiceAccount, THEN CI SHALL fail.
2. THE decoy ServiceAccounts SHALL set `automountServiceAccountToken:
   false`, and IF a pod template uses one as `serviceAccountName`, THEN CI
   SHALL fail.
3. THE IAM user SHALL have no inline or managed policy, no group, no login
   profile and no second key; IF `bootstrap/aws-backup` attaches any of
   these to it, THEN CI SHALL fail.
4. THE `pod-token` and `aws-key` drills SHALL show a denied action with the
   decoy credential.

### Requirement 8: A blind canary is visible

**User story:** As the operator, I want to know when a canary can no
longer fire, so that silence means no touch and not a broken pipeline.

#### Acceptance criteria

1. `CanaryDetectionBlind` (`severity: warning`, `action: review`) SHALL
   fire with `reason: aws` when the AWS exporter is not configured,
   not scraped at all, or has had no complete poll for 30 minutes;
   `reason: drill-stale` as in Requirement 4.8, naming the canary. A
   missing metric SHALL fire the alert, never silence it.
2. Tetragon's own blindness SHALL stay covered by `TetragonAgentMissing`.
3. `CanaryDetectionBlind` SHALL have its runbook page and README line.

### Requirement 9: Documentation

#### Acceptance criteria

1. `docs/runbooks/canary-tokens.md` SHALL list the decoys, the drill per
   canary, rotation after a touch, how to add a plant, and the never-touch
   list for the operator and the agents.
2. `docs/threat-model.md`, `docs/observability.md`, `docs/sre.md` and
   `docs/secrets.md` SHALL describe the canaries in the pull request that
   changes them.
3. THE public pages (dashboard, website, tech radar) SHALL not change.

### Requirement 10: Rollout, one canary per pull request

#### Acceptance criteria

1. EACH task SHALL be one pull request, merged with `scripts/pr-merge.sh`;
   a live task merges in the weekday window, `scripts/pr-merge.sh` started
   before 19:00Z (17:00Z for the task that restarts the planted app pods).
2. BEFORE a live task that creates or plants a decoy merges, ITS canary's
   drill marker SHALL be set with `--marker-only`, so that a touch during
   rollout pages as a drill; WHILE `scripts/pr-merge.sh` runs, the marker
   SHALL be renewed every 60 minutes, and once more when it returns
   merged, so that the rollout and its 30-minute check stay inside the
   marker window.
3. AFTER each live task syncs, ITS drill SHALL run and pass, and the
   script's output (no values) SHALL be a comment on the pull request;
   the next live task SHALL start only after it.
4. THE AWS key SHALL be sealed by the operator (an AWS login only he
   holds); every other step SHALL be done by the agent.

## Out of scope

- A touch count on the public dashboard (operator, 2026-11-24).
- A decoy Keycloak user, an SSH key, a decoy file on the NAS, a public
  honeypot ([design, Rejected](design.md#rejected-decoys-and-paths)).
- Detecting a bulk dump of Secrets (`get secrets -A -o yaml`) at read time
  ([design, Known gaps](design.md#known-gaps)).
- Changing the Talos audit policy or shipping the full audit log.
- `kube-token` and any reader of the Kubernetes audit log (2026-12-03).
  Either can come back if Talos exposes audit events without a node
  change or a privileged reader.
- Automated drills on a schedule: the drill pages the operator by design.
