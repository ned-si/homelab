# Design: canary-tokens

## Overview

Three decoy credentials sit where an intruder looks first: a powerful-looking
ServiceAccount token in `kube-system` (`kube-token`), the token file every
container-escape tool reads, planted in the nine internet-facing app pods
(`pod-token`), and an AWS key next to the backup credentials (`aws-key`).
Nothing legitimate reads or uses them. Three existing or small sources
see every touch: the kube-apiserver audit log, read on each control plane by
a dedicated Vector DaemonSet (`canary-audit`); Tetragon, with one
observe-only TracingPolicy on the planted file path; and CloudTrail event
history, polled by the existing `aws-cost-exporter`. Each source exports a
Prometheus metric, one recording rule merges them, and `CanaryTokenTouched`
pages through `ntfy-urgent`, outside quiet hours and outside every
maintenance silence. A drill script makes each canary's
real touches under a drill marker, so the page arrives titled `DRILL`.

Technology, locked: Kubernetes audit log at Talos's default policy (level
`Metadata`); Vector, same image and digest as `platform/vector`; Tetragon
1.8 TracingPolicy; kube-prometheus-stack (Prometheus rules, Alertmanager);
the Python stdlib exporter in `platform/aws-exporter`; OpenTofu in
`bootstrap/aws-backup` applied by the `tofu` workflow; SOPS with the repo's
age key; kustomize; bash scripts. No new image, service or AWS feature.

```mermaid
flowchart LR
  subgraph cluster
    KT[kube-system/cluster-backup-token] -. read .-> API[kube-apiserver x3]
    PT[ops-admin-token files in 9 app pods] -. read .-> TG[Tetragon agent]
    AK[backup-verify/s3-backup-admin] -. read .-> API
    API -- audit log --> CA[canary-audit Vector, 3 control planes]
    CA -- canary_audit_touches_total --> P[Prometheus]
    TG -- tetragon_policy_events_total --> P
    EX[aws-cost-exporter] -- aws_canary_key_events --> P
    KSM[kube-state-metrics] -- drill marker age --> P
    P -- CanaryTokenTouched --> AM[Alertmanager: ntfy-urgent]
  end
  AWS[CloudTrail event history, every enabled region] -- LookupEvents --> EX
  X((intruder)) -- uses token --> API
  X -- uses key --> AWS
```

## The canary set

Realistic paths into this homelab, from [docs/threat-model.md](../../../docs/threat-model.md):
code execution in an internet-facing app (the Gateway apps, Plex and
Jellyfin off SSO); Kubernetes API access with a stolen identity (a
controller's token, the operator's kubeconfig, a Headlamp or Argo CD
session); stolen material used from outside (a backup, an etcd snapshot,
the operator's Mac, a leaked secret). Each canary covers one or more of
them, and each has a read signal and a use signal where both exist.

| Canary | Decoy | Path it covers | Read detected by | Use detected by |
| --- | --- | --- | --- | --- |
| `kube-token` | ServiceAccount `kube-system/cluster-backup`, Secret `kube-system/cluster-backup-token` (type `kubernetes.io/service-account-token`) | API access: `kube-system` is the first namespace searched for tokens | audit log: a named read by an identity off the allowlist | audit log: any request as `system:serviceaccount:kube-system:cluster-backup` |
| `pod-token` | ServiceAccount `ops-admin`, Secret `ops-admin-token`, in `immich`, `mealie`, `paperless`, `books`, `home`, `theater`, `seerr`; mounted in 9 app containers | code execution in an app pod: every escape and enumeration tool reads the token path first | Tetragon: a file read under the token path in a planted pod | audit log: any request as `system:serviceaccount:<ns>:ops-admin` |
| `aws-key` | IAM user `ned-si-homelab-backups-admin` (no permissions), key in Secret `backup-verify/s3-backup-admin` | API access, and stolen material used from anywhere: AWS keys are the first thing automated stealers test | audit log: a named read off the allowlist | CloudTrail event history: any event by that IAM user |

Why these names: `cluster-backup` and `s3-backup-admin` read like the
credentials an intruder wants (a cluster backup identity, a backup admin
key beside the real verifier key in `backup-verify`). `ops-admin` reads
like an operator token in each app namespace. The IAM user name matches
the apply role's ARN pattern `ned-si-homelab-backups-*`
(`bootstrap/github-oidc`), so the `tofu` workflow can create it without a
hand-applied change, and AWS error messages show it as a backup user.

The nine plants are the app containers reachable from the internet that
run their own code: `immich-server`, `mealie`, `paperless`, `calibre-web`,
`audiobookshelf`, `home-assistant`, `jellyfin`, `plex`, `seerr`. All of them
set `automountServiceAccountToken: false` today (checked in `deploy/`), so
the token path is free, and none uses the Kubernetes API. Left out: the
static website, the portal and the dashboard (no user input reaches a
shell), the oauth2-proxy sidecars, Syncthing (its own protocol port; a
later plant if wanted).

### Rejected decoys and paths

| Option | Why not |
| --- | --- |
| Decoy Keycloak user or admin login | The login form is public, so a guessable name pages on scanner noise, the reason the honeypot was rejected. A random name kept in SOPS is found only where the other decoys are, so it adds a second use signal for the same theft and no new path, at the cost of a real account in the identity provider |
| Fake kubeconfig file | It would carry the same decoy token as `pod-token` at a path tools read less often than the token path; no new signal |
| Fake SSH key | Talos nodes have no SSH. The only SSH server is the NAS; seeing a rejected key needs `LogLevel VERBOSE` on its sshd and NAS syslog shipped to the cluster, two changes on the NAS for a path the other canaries already cover |
| Decoy file on the NAS | NFS has no access audit. SMB auditing exists in TrueNAS SCALE, but the household's Windows and macOS machines browse the `bits_and_pieces` share and their previewers open files, so it would page on the family |
| AWS key inside the app pods (env or `~/.aws/credentials`) | AWS SDKs read both by default: an app that ships an SDK would use the key on its own and page. The token path has no such reader |
| Public honeypot | Operator decision: it collects scanner noise and adds exposure |
| canarytokens.org (free, Thinkst) | A third party learns of our tokens and alerts by email or webhook outside Alertmanager: no drill label, no grouping, one more dependency |
| EventBridge rule and SNS for the AWS key | Bypasses Alertmanager; needs a rule in every region (CloudTrail delivers to EventBridge in the region of the call); read-only events need the opt-in rule state; no drill label or grouping |
| A rule on every list or watch of Secrets | The allowlist would be every identity that can list Secrets (measured below: Argo CD, cert-manager, Kyverno, Grafana, kube-state-metrics, Cilium, the kubelets, the operator's admin identity), so it would catch nothing a compromised controller does and page on the operator's Headlamp. A dumped decoy is caught at use instead |

## Where the pieces live

| Path | Content | Task |
| --- | --- | --- |
| `platform/canary-tokens/decoys.yaml` | The canaries, decoy names, plants, the read allowlist, `allowed_refs`. Not a Kubernetes object; read by CI and the drill script | 1, then each canary's task |
| `platform/canary-tokens/kube-token.yaml` | ServiceAccount and token Secret in `kube-system` | 2 |
| `platform/canary-tokens/audit/` | `canary-audit` DaemonSet, ServiceAccount, ConfigMap `canary-audit-config` (`vector.yaml`), in `logging`; PodMonitor `canary-audit` in `monitoring` | 2 |
| `platform/canary-tokens/drill/aws-key-job.yaml` | The aws-key drill Job; not in the kustomization, created by the drill script | 5 |
| `platform/kube-prometheus-stack/routes/automation.yaml` | The restore-test event rules leave out `canary-drill-*` Jobs | 5 |
| `clusters/homelab/platform/canary-tokens.yaml` | The Argo CD Application (project `platform`, layer platform) | 2 |
| `components/canary-plant/` | Kustomize Component: ServiceAccount `ops-admin`, Secret `ops-admin-token` | 3 |
| `apps/<app>/kustomization.yaml`, `apps/immich/values.yaml` | The component and the plant patch per app | 3 |
| `platform/tetragon/canary/canary-files.yaml` | TracingPolicy `homelab-canary-files` | 3 |
| `platform/kube-prometheus-stack/routes/canary-alerts.yaml` | Recording rules, `CanaryTokenTouched`, `CanaryDetectionBlind` | 1 |
| `platform/kube-prometheus-stack/values.yaml` | The route and the `ntfy-urgent` template | 1 |
| `scripts/maintenance-silence.sh`, `tests/bash/test_maintenance_silence.sh` | Every target leaves `CanaryTokenTouched` out | 1 |
| `platform/aws-exporter/exporter.py`, `deployment.yaml` | The CloudTrail loop and its env | 5 |
| `bootstrap/aws-backup/main.tf`, `outputs.tf` | IAM user, key, outputs; CloudTrail read for the metrics user | 4 |
| `platform/secrets/s3-backup-admin.sops.yaml` (+ `.example`) | The sealed AWS decoy | 5 |
| `scripts/canary-drill.sh`, `scripts/canary-aws-seal.sh` | Drill and sealing | 1, 4 |
| `tests/test_canary_tokens.py`, `tests/prometheus/canary_test.yaml`, `tests/bash/test_canary_drill.sh`, `tests/bash/test_canary_aws_seal.sh`, `tests/test_aws_exporter.py` | Tests | per task |
| `policies/kyverno/exceptions/canary-audit.yaml` | hostPath exception for the tailer, as `vector.yaml` | 2 |

## Detection: the Kubernetes audit log

Facts, read-only on 2026-12-03: Talos runs kube-apiserver with its default
audit policy (nothing in `talos/` overrides it), level `Metadata` for every
request, so events carry the user, verb, `objectRef`, response code,
source IPs and user agent, and never a request or response body, so never a
Secret value. Each control plane writes `/var/log/audit/kube/kube-apiserver.log`,
owner 65534, mode 0600, SELinux type `kube_log_t`, rotated at 100 MB into
timestamped files, ten kept: on cp-1 one file per 20-40 minutes, about five
hours of history. SELinux is `enabled, permissive` (`talosctl get
securitystate`).

A sample (cp-1, 20 minutes, 79,498 events) shows who reads Secrets:
watches and lists from the kubelets, `argocd-server`,
`argocd-application-controller`, `argocd-notifications-controller`,
Grafana's sidecar, cert-manager (three components), kube-state-metrics,
Cilium and its operator, Kyverno (three controllers), `system:apiserver`,
`system:kube-controller-manager` and `talos:admin` (the operator's and the
agents' admin identity); named reads and writes from `trivy-operator`
(get), `argocd-application-controller` (patch, get), `talos:admin` (get,
update), `kyverno-admission-controller` (get), the CNPG instances (get
their own Secrets) and `cert-manager-cainjector` (get). None of them names
a decoy, which do not exist yet.

### Why a separate tailer

The `vector` DaemonSet runs as uid 0 with every capability dropped, so it
cannot open a 0600 file owned by 65534, and it runs on every node. A second
Vector, `canary-audit`, runs as uid and gid 65534 on the three control
planes only (node selector `node-role.kubernetes.io/control-plane`, its
toleration), reads `/var/log/audit/kube` through a read-only `hostPath`
(type `Directory`), and does one job. Changing the Talos audit policy or
adding an audit webhook was rejected: a webhook backend slows or blocks the
API server when its receiver is down, and the file already exists.

Pod spec: namespace `logging` (Pod Security `privileged`, like `vector`),
image `docker.io/timberio/vector` at the tag and digest of
`platform/vector/values.yaml` with its own `# renovate:` comment,
`runAsNonRoot`, `readOnlyRootFilesystem`, drop `ALL`, seccomp
`RuntimeDefault`, `automountServiceAccountToken: false`, an `emptyDir` at
`/vector-data-dir` for checkpoints (survives a container restart, not a pod
recreation), requests 20m CPU and 64Mi, limit 256Mi, metrics on port 9599
(named `prom-exporter`) in the pod network (no host network: the tailer
listens for nothing from Talos), pod label `app.kubernetes.io/name:
canary-audit` (not `vector`, so the existing `vector` PodMonitor ignores
it).

The PodMonitor follows `deploy/platform/vector/resources/podmonitor-vector.yaml`:
`canary-audit` in `monitoring`, label `release: kube-prometheus-stack`,
`namespaceSelector.matchNames: [logging]`, selector
`app.kubernetes.io/name: canary-audit`, endpoint port `prom-exporter`,
and two relabelings: `node` from `__meta_kubernetes_pod_node_name`
(`action: replace`), and `job` set to `canary-audit` (`action: replace`,
`replacement: canary-audit`, `targetLabel: job`). Without the second, the
operator labels the targets `job="logging/canary-audit"` and every
`job="canary-audit"` matcher below would match nothing. A PolicyException
`policies/kyverno/exceptions/canary-audit.yaml` allows the hostPath for this
DaemonSet only, as `vector.yaml` does. Network policy: the same treatment as
`vector` in `logging` (ingress from Prometheus on the metrics port, no
egress). The kind pre-production boot cannot provide the host directory:
`ci/kind-workloads.txt` lists what kind boots, so the DaemonSet is simply
not listed there.

### The filter

`vector.yaml` in the ConfigMap, sketched (VRL, the literal lists are
checked against `decoys.yaml` by CI):

```yaml
data_dir: /vector-data-dir
sources:
  audit:
    type: file
    include: ["/var/log/audit/kube/*.log"]
    read_from: end          # files present at start; later files from the beginning
    ignore_older_secs: 900
  internal:
    type: internal_metrics
transforms:
  # Routes, not filters, and no abort: a filter or an aborted remap counts
  # the other events in vector_component_discarded_events_total, which
  # LogPipelineDiscarding watches for every Vector.
  candidates:
    type: route
    inputs: [audit]
    route:
      decoy: 'm = string(.message) ?? ""; contains(m, "cluster-backup") || contains(m, "ops-admin") || contains(m, "s3-backup-admin")'
  touches:
    type: remap
    inputs: [candidates.decoy]
    # Every call below is infallible, so nothing is ever dropped here.
    source: |
      .canary = null
      parsed, err = parse_json(string(.message) ?? "")
      e = object(parsed) ?? {}
      if err != null || e == {} {
        .unparsed = true
      } else {
        stage = string(e.stage) ?? ""
        verb = string(e.verb) ?? ""
        complete = stage == "ResponseComplete" || (stage == "ResponseStarted" && verb == "watch")
        user = string(e.user.username) ?? ""
        code = int(e.responseStatus.code) ?? 0
        resource = string(e.objectRef.resource) ?? ""
        ref = (string(e.objectRef.namespace) ?? "") + "/" + (string(e.objectRef.name) ?? "")
        users = {"system:serviceaccount:kube-system:cluster-backup": "kube-token"}
        watched = {"kube-system/cluster-backup-token": "kube-token",
                   "backup-verify/s3-backup-admin": "aws-key"}
        allow = {"system:serviceaccount:argo:argocd-application-controller": ["create", "get", "patch", "update"],
                 "system:serviceaccount:argo:argocd-server": ["get"],
                 "system:kube-controller-manager": ["get", "update"],
                 "system:apiserver": ["patch", "update"]}
        user_canary = get(users, [user]) ?? null
        ref_canary = get(watched, [ref]) ?? null
        allowed = array(get(allow, [user]) ?? []) ?? []
        if !complete {
          .canary = null
        } else if user_canary != null {
          .canary = user_canary
          .kind = "use"
        } else if match(user, r'^system:serviceaccount:(immich|mealie|paperless|books|home|theater|seerr):ops-admin$') {
          .canary = "pod-token"
          .kind = "use"
        } else if resource == "secrets" && ref_canary != null && code >= 200 && code < 300 && !includes(allowed, verb) {
          .canary = ref_canary
          .kind = if includes(["get", "list", "watch"], verb) { "read" } else { "write" }
        }
        if .canary != null {
          .user = truncate(user, 128)
          .verb = verb
          .ref = ref
          .event = e
        }
      }
  matched:
    type: route
    inputs: [touches]
    # matched._unmatched (kubelet watches of ops-admin-token, allowlisted
    # reads, other stages) has no consumer: Vector drops it uncounted.
    route:
      touch: 'exists(.canary) && .canary != null'
      unparsed: '.unparsed == true'
  touches_metric:
    type: log_to_metric
    inputs: [matched.touch]
    metrics:
      - type: counter
        field: kind
        namespace: canary
        name: audit_touches_total
        tags: {canary: "{{ canary }}", kind: "{{ kind }}", user: "{{ user }}", verb: "{{ verb }}", ref: "{{ ref }}"}
  unparsed_metric:
    type: log_to_metric
    inputs: [matched.unparsed]
    metrics:
      - type: counter
        field: unparsed
        namespace: canary
        name: audit_unparsed_total
sinks:
  prometheus:
    type: prometheus_exporter
    inputs: [internal, touches_metric, unparsed_metric]
    address: 0.0.0.0:9599
    # The default (60 s) drops a series a minute after its last update;
    # a touch series must outlive the 5-minute rule windows.
    flush_period_secs: 86400
  # The matched event (Metadata only, no values) on stdout: the main Vector
  # ships pod logs to SigNoz, which outlives the five hours of audit files.
  evidence:
    type: console
    inputs: [matched.touch]
    encoding: {codec: json}
```

`vector.yaml` also carries Vector unit tests (`tests:`), run by
`scripts/ci/vector-validate.sh` in a second mode for this ConfigMap
(`vector validate` and `vector test` in the pinned image): a decoy
ServiceAccount request answered 403 (use), a 2xx `get` of a watched Secret
by `talos:admin` (read), the same `get` by `argocd-application-controller`
(`_unmatched`), a 403 `get` by `kube-system:agent-readonly` (`_unmatched`), a
`delete` of a watched Secret by `talos:admin` (write), a `RequestReceived`
stage (`_unmatched`), a list of Secrets in `kube-system` with no name
(`_unmatched`), another Secret whose name contains `ops-admin` as a
substring (`_unmatched`), a kubelet watch of `immich/ops-admin-token`
(`_unmatched`), a line that is not JSON (`unparsed`). Each `_unmatched`
case also asserts that `touches` emitted the event, so none is discarded.

Named reads cover `get`, and `list` or `watch` with
`fieldSelector=metadata.name=<decoy>`: the API server fills
`objectRef.name` from that field selector, which is how the kubelet watches
a mounted Secret. Writes (create, patch, update, delete by an identity off
the allowlist) are touches too: someone changing a decoy is inside.

The allowlist, with reasons (final set from task 2's measurement):

| Identity | Verbs | Reason |
| --- | --- | --- |
| `system:serviceaccount:argo:argocd-application-controller` | create, get, patch, update | Argo CD applies the decoy Secrets from git. A stolen controller token that reads a decoy is caught when the decoy is used |
| `system:serviceaccount:argo:argocd-server` | get | The Argo CD UI's live manifest; Argo CD masks Secret values in it |
| `system:kube-controller-manager` | get, update | The token controller writes the token into `cluster-backup-token` |
| `system:apiserver` | patch, update | The API server stamps `kubernetes.io/legacy-token-last-used` on a token Secret after a use, which is already a touch |

Not on the allowlist, on purpose: Headlamp's ServiceAccount (Headlamp
shows Secret values), `talos:admin` and every kubelet. Delete is not on
Argo CD's list: retiring a canary is done under a drill marker.

## Detection: Tetragon on the planted files

`platform/tetragon/canary/canary-files.yaml`, a homelab-written policy with
no action (observe only, so the CI rule that keeps enforcement in
`platform/tetragon/enforce/` holds), listed in the Tetragon kustomization:

```yaml
apiVersion: cilium.io/v1alpha1
kind: TracingPolicy
metadata:
  name: homelab-canary-files
  annotations:
    description: Reads of the decoy ServiceAccount token in planted pods
spec:
  podSelector:
    matchLabels:
      homelab.lilalala.com/canary: plant
  kprobes:
    - call: security_file_permission
      syscall: false
      args:
        - index: 0
          type: file
        - index: 1
          type: int # MAY_READ is 4
      selectors:
        - matchArgs:
            - index: 0
              operator: Prefix
              values:
                - /var/run/secrets/kubernetes.io/serviceaccount/
                - /run/secrets/kubernetes.io/serviceaccount/
            - index: 1
              operator: Equal
              values: ["4"]
```

The pod selector is required: every pod with an automounted token reads
that path all the time (client-go reloads it every minute). The second
prefix covers images where `/var/run` is a link to `/run`, since the
runtime mounts the volume at the resolved path; the file opened is
`..<timestamp>/token` under the mount, which the prefix covers. Events
land in `tetragon_policy_events_total{policy="homelab-canary-files"}` with
`namespace`, `workload`, `binary` and `node`, through the existing
recording rule `tetragon:policy_events:increase5m`. The existing Runtime*
alerts select other policies, so they ignore it. `controls.yaml` gets the
entry `homelab-canary-files: {file: ../canary/canary-files.yaml, mitre:
T1552.001, csf: ["DE.CM-09"]}`.

The plant, per container, from `components/canary-plant/` and a patch in
the app's kustomization: the pod label `homelab.lilalala.com/canary: plant`,
a volume `canary-token` of type `secret` (`secretName: ops-admin-token`,
`defaultMode: 0644`, the mode of a real automounted token: `mealie`,
`paperless` and `calibre-web` run as uid 1000 with no `fsGroup`, and a
denied open reaches no `security_file_permission` call, so a stricter mode
would blind Tetragon and fail the drill), and a `readOnly` mount at
`/var/run/secrets/kubernetes.io/serviceaccount` in the main container. The
component holds the ServiceAccount (`automountServiceAccountToken: false`,
sync wave `-1`) and the Secret (`type: kubernetes.io/service-account-token`,
annotation `kubernetes.io/service-account.name: ops-admin`, sync wave `0`;
the token controller deletes a token Secret whose ServiceAccount does not
exist). Immich is a Helm chart: its plant is the chart's `persistence`
entry of type `secret` with that mount on the server controller and the
label in the server's pod labels; if the chart cannot express it, Immich is
left out, recorded in the PR and in `decoys.yaml`, and the other eight
plants cover the path.

The kubelet reads `ops-admin-token` to mount it; that Secret is not in the
audit filter's `watched` list, so the kubelet needs no allowlist entry. The
Tetragon read and the audit use cover `pod-token`.

## Detection: CloudTrail for the AWS key

`aws-cost-exporter` already signs AWS requests by hand and runs one
replica in `monitoring`. A second thread polls every `CANARY_INTERVAL`
(300 s):

1. Regions: `account:ListRegions` with `RegionOptStatusContains` `ENABLED`
   and `ENABLED_BY_DEFAULT`, refreshed once a UTC day. On failure, the 17
   regions enabled by default, from a constant in the code.
2. Per region: CloudTrail `LookupEvents` (JSON API, target
   `com.amazonaws.cloudtrail.v20131101.CloudTrail_20131101.LookupEvents`,
   endpoint `cloudtrail.<region>.amazonaws.com`) with
   `LookupAttributes: [{AttributeKey: Username, AttributeValue: <CANARY_USER>}]`,
   `StartTime` now minus 60 minutes, `MaxResults` 50, following `NextToken`
   up to 20 pages.
3. Per event: parse `CloudTrailEvent`; keep it when `userIdentity.type` is
   `IAMUser` and `userIdentity.userName` is `CANARY_USER`. An event that
   does not parse is kept as `event_name="unparsed"`: the lookup already
   matched the name, so a parse failure errs towards paging.
4. Publish the gauge `aws_canary_key_events{canary="aws-key", region,
   event_name, source_ip}`, the count of kept events in the window, then
   `aws_canary_last_success_timestamp_seconds` when every region answered.

A gauge over a 60-minute window, not a counter: it is rebuilt from
CloudTrail on every poll, so a restart neither loses nor repeats a touch,
and the alert resolves by itself an hour after the last use. CloudTrail
event history is free, covers management events for 90 days, and needs no
trail. `GetCallerIdentity`, the first call of almost every tool, is a
management event; a call through the global STS endpoint lands in
`us-east-1`, a regional one in its region, so every enabled region is read.
AWS documents event history delivery within about 15 minutes; with the
5-minute poll a use pages within 30 minutes.

Permissions: the metrics user `homelab-metrics-reader` gains
`cloudtrail:LookupEvents` and `account:ListRegions` (neither supports
resource-level permissions, so `Resource: "*"`, read-only). The decoy user
has no policy at all: every call except `GetCallerIdentity` fails with an
implicit deny, and the error names a plain backup user. An explicit deny
was rejected because AWS error messages then say "explicit deny", which
hints at a trap.

Exporter environment: `CANARY_USER=ned-si-homelab-backups-admin` (public,
in `deployment.yaml`), `CANARY_INTERVAL=300`. The exporter never holds the
decoy key.

## The alert

In `platform/kube-prometheus-stack/routes/canary-alerts.yaml`:

```yaml
- record: canary:touches:active
  expr: |
    label_replace(label_replace(
      tetragon:policy_events:increase5m{policy="homelab-canary-files"},
      "canary", "pod-token", "", ""), "kind", "read", "", "")
    or
    sum by (canary, kind, user, verb, ref) (increase(canary_audit_touches_total[5m])) > 0
    or
    sum by (canary, kind, user, verb, ref) (canary_audit_touches_total unless canary_audit_touches_total offset 5m)
    or
    label_replace(max by (canary, region, event_name, source_ip) (aws_canary_key_events) > 0,
      "kind", "use", "", "")
- record: canary:drill_active
  expr: |
    label_replace(
      (time() - kube_configmap_created{namespace="monitoring", configmap=~"canary-drill-.+"}) < 5400,
      "canary", "$1", "configmap", "canary-drill-(.+)")
- alert: CanaryTokenTouched
  expr: canary:touches:active unless on (canary) canary:drill_active
  labels: {severity: critical, category: security, action: human, mitre_technique: T1552, drill: "false"}
  annotations:
    runbook_url: https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/CanaryTokenTouched.md
    summary: "Canary {{ $labels.canary }} touched ({{ $labels.kind }})"
    description: >-
      {{ with $labels.user }}{{ . }} {{ $labels.verb }} {{ $labels.ref }}{{ end }}{{ with $labels.binary }}{{ . }}
      in {{ $labels.namespace }}/{{ $labels.workload }} on {{ $labels.node }}{{ end }}{{ with $labels.event_name }}{{ . }}
      in {{ $labels.region }} from {{ $labels.source_ip }}{{ end }}
- alert: CanaryTokenTouched
  expr: canary:touches:active and on (canary) canary:drill_active
  labels: {severity: critical, category: security, action: human, mitre_technique: T1552, drill: "true"}
  annotations: # same, the description starting "DRILL (scripts/canary-drill.sh): "
```

The second `or` term counts a series on its first sample, as the Tetragon
recording rule does (`increase()` needs two samples). Both terms rely on
the tailer keeping a series once it exists: `flush_period_secs: 86400` on
its `prometheus_exporter` sink keeps a series for a day after its last
touch, so a later touch of the same series is an increment that
`increase()` sees, and the first-sample term does not fire again for it.
A tailer restart resets the counters, which `increase()` handles. The drill marker is
read through kube-state-metrics, which already exports
`kube_configmap_created` for `monitoring` (56 series on 2026-12-03).

Route, in `platform/kube-prometheus-stack/values.yaml`, placed right after
the `GatewayDown` route and before the `action = "human"` route (the first
match wins):

```yaml
- receiver: ntfy-urgent
  matchers:
    - alertname = "CanaryTokenTouched"
  group_by: [alertname, canary, drill]
  group_wait: 30s
  repeat_interval: 1h
```

Why `ntfy-urgent` and no quiet hours: a Kubernetes or Tetragon touch fires
for 5 to 10 minutes (the 5-minute windows, with the series kept as above), and [docs/sre.md](../../../docs/sre.md#quiet-hours)
says a group that fires and resolves overnight sends nothing. A muted canary
would lose a night touch for good. The signal has no false positives by
construction, and an intruder's hours matter. Drills never run at night
(Requirement 4.4). `RuntimeBlocked` follows quiet hours because Tetragon
already stopped the attempt; a canary stops nothing.

Maintenance silences would mute it too: `scripts/maintenance-silence.sh
cluster` silences `alertname!=Watchdog`, and its `<namespace>` and
`node/<node>` targets match the `pod-token` Tetragon series, which carry
`namespace` and `node`. Task 1 adds `alertname!="CanaryTokenTouched"` to
the `<namespace>` and `node/<node>` matchers and makes the `cluster`
matcher `alertname!~"Watchdog|CanaryTokenTouched"` (Alertmanager ANDs a
silence's matchers), with a case per target in
`tests/bash/test_maintenance_silence.sh`. A silence made by hand in the UI
is already against the run rules; one that covers the canary is the
intruder's move, not ours.

`ntfy-urgent` has no `http_config` today, so ntfy shows Alertmanager's raw
JSON. The receiver gets the same templated headers as `ntfy`: the anchor
`&ntfy-http` moves to `ntfy-urgent` (an anchor must precede its aliases),
and `ntfy` and `ntfy-guard` use `*ntfy-http`. `GatewayDown`'s page becomes
readable as a side effect, said in the PR. The title template gains two
optional parts, empty for every other alert:

```
{{if eq .commonLabels.drill "true"}}DRILL {{end}}{{if eq .status "resolved"}}Resolved...
{{.commonLabels.alertname}}{{with .commonLabels.canary}} [{{.}}]{{end}}{{if .commonLabels.namespace}} (...){{end}}
```

A drill page reads `DRILL CRITICAL: CanaryTokenTouched [kube-token]`.
Priority stays 5 for drills, so a drill proves the real page sounds.

`CanaryDetectionBlind` (`severity: warning`, `action: review`, `for:
15m`), one expression per reason, `reason` as a label:

Each term is written so that a missing metric fires it: a total outage
is the worst case and must not read as silence.

- `audit` (added in task 2 with the tailer): `(count(up{job="canary-audit"} == 1) or vector(0)) < 3` (no
  target at all counts as 0), or
  `sum by (node) (rate(vector_component_received_events_total{job="canary-audit", component_id="audit"}[10m])) == 0`
  (the API server always writes events, so zero means the tailer reads
  nothing). With the 10-minute window and `for: 15m`, a tailer that stops
  reading fires within 25 minutes; Requirement 8.1 states 30 as the bound.
- `aws` (added in task 5 with the canary): `aws_canary_configured == 0`,
  or `time() - aws_canary_last_success_timestamp_seconds > 1800`, or
  `absent(aws_canary_configured)` (the exporter down or not scraped). CI
  requires the `absent` term once `aws-key` is in `decoys.yaml`.
- `drill-stale`: `label_replace(time() - kube_configmap_created{namespace="monitoring", configmap=~"canary-drill-.+"} > 8640000, "canary", "$1", "configmap", "canary-drill-(.+)")`,
  and one `absent(kube_configmap_created{namespace="monitoring", configmap="canary-drill-<canary>"})`
  term per canary in `decoys.yaml`, each labelled with its `canary` (CI
  checks one term per canary).

## Drills

`scripts/canary-drill.sh <canary> [--marker-only] [--dry-run]`, with the
admin kubeconfig. The marker is a ConfigMap only an identity that can write
in `monitoring` can create; such an identity can also delete the alert
rules or silence Alertmanager, so the marker gives an intruder nothing new.
Markers are never deleted: each drill deletes and recreates its own, so the
creation time is both the drill window (90 minutes) and the last-drill date
for `drill-stale`.

Flow:

1. Check the arguments against `decoys.yaml` (exit 64 on an unknown
   canary) and the clock (exit 2 outside the weekday window).
2. Recreate `monitoring/canary-drill-<canary>` (data: `started` in UTC,
   `by` from `SILENCE_AUTHOR` or `$USER`).
3. Port-forward Prometheus (its PID kept, killed by a `trap`) and wait until
   `canary:drill_active{canary="<canary>"}` returns a series, up to 3
   minutes; else exit 3 without touching. `--marker-only` stops here.
4. Record `alertmanager_notifications_total` and
   `alertmanager_notifications_failed_total` for
   `receiver_name="ntfy-urgent"` (only this canary's route uses it besides
   `GatewayDown`; the heartbeat and every other page go to other
   receivers, so a webhook-wide count would always rise). If Prometheus
   has no series with that label, exit 6, "cannot attribute the
   notification", before touching.
5. Touch, per canary (values only in shell variables, never echoed; curl
   reads its auth header from stdin with `-H @-`, so it is not in `ps`):
   - `kube-token`: read the token with `kubectl -n kube-system get secret
     cluster-backup-token -o jsonpath='{.data.token}'` (a read touch by
     `talos:admin`); with it, `POST /apis/authentication.k8s.io/v1/selfsubjectreviews`
     (use) and `GET /api/v1/namespaces/kube-system/secrets` (use, expected
     403: the powerless check). Server and CA from the kubeconfig, never its
     client key. The SelfSubjectReview answer must name
     `system:serviceaccount:kube-system:cluster-backup` (for `pod-token`,
     `system:serviceaccount:<ns>:ops-admin` of the first plant); any other
     username exits 1, "request did not authenticate as the decoy" (a
     proxy in front of the API server that rewrites authentication would
     otherwise show only as exit 4).
   - `pod-token`: for every plant in `decoys.yaml`, `kubectl exec` into the
     container and `cat` the token to `/dev/null` (a Tetragon read per
     plant); from the first plant, capture the token and make the same two
     requests as `kube-token` (use).
   - `aws-key`: `kubectl -n backup-verify get secret s3-backup-admin -o name`
     (a named read; prints only the name); create the Job in
     `platform/canary-tokens/drill/aws-key-job.yaml`, then wait for it to
     complete (5 minutes), read its log, print the ARN with the account ID
     replaced by `<account>`, and delete the Job. The Job:
     `batch/v1` `canary-drill-aws-key` in `backup-verify`, `backoffLimit:
     0`, `activeDeadlineSeconds: 300`, `ttlSecondsAfterFinished: 600`,
     image `amazon/aws-cli` pinned by digest (arm64, already in
     `ci/image-signers.yaml`), restricted security context, env from the
     decoy Secret (so the kubelet's read is a touch too). A Job, not a bare
     Pod: `backup-verify` enforces egress default deny
     (`infrastructure/network-policies/90-enforcement.yaml`), and only
     `verify-jobs`, which selects pods with `batch.kubernetes.io/job-name`,
     opens port 443 to the world. The container runs `/bin/sh -c`:
     `aws sts get-caller-identity --query Arn --output text`, then `aws s3
     ls`, and exits 0 only when the first printed an ARN and the second
     failed with `AccessDenied` (the powerless check), 1 otherwise. A failed
     drill Job does not page: the `KubeJobFailed` page route matches
     `job_name=~".+-backup-.+"` and `namespace!="backup-verify"`. It would
     show as a restore-test event on the automation dashboard, so the two
     `kind="restore-test"` recording rules in
     `platform/kube-prometheus-stack/routes/automation.yaml` gain
     `job_name!~"canary-drill-.+"`, with a promtool case.
6. Wait for `ALERTS{alertname="CanaryTokenTouched", canary="<canary>",
   drill="true", alertstate="firing"}` with every expected `kind` (10
   minutes; 40 minutes for `aws-key`), checking at each poll that no
   `drill="false"` series of that canary exists.
7. Compare the `ntfy-urgent` counters: sent increased, failed did not.
   A `GatewayDown` page during the run would also count; the script
   checks `ALERTS{alertname="GatewayDown"}` was absent for the run and
   reports FAIL with exit 6 ("notification not attributable") when it was
   not.
8. Print the report: canary, kinds and detail labels seen, seconds from
   touch to firing, the notification counts, PASS or FAIL. Exit 0 on PASS.

Exit codes: 0 pass; 1 a touch step failed; 2 outside the window; 3 marker
not active; 4 alert not seen in time; 5 a `drill="false"` alert of the
canary fired; 6 notification not sent, failed or not attributable to
`ntfy-urgent`; 64 usage. The script never
deletes the marker, so an aborted run leaves a window that closes by itself
after 90 minutes. The operator's receipt of the `DRILL` page on the phone
is noted in the PR when he confirms; it does not gate anything.

## Keeping values out of git

| Canary | Where the value is made | What git holds |
| --- | --- | --- |
| `kube-token`, `pod-token` | The token controller writes the token into the Secret in the cluster | The Secret with type, annotation and no `data` |
| `aws-key` | AWS creates the key on `tofu apply`; it lives in the tofu state (S3, encrypted with `TOFU_STATE_PASSPHRASE`, as the other backup keys) and in the cluster Secret | `platform/secrets/s3-backup-admin.sops.yaml`: SOPS ciphertext, names readable |

`scripts/canary-aws-seal.sh` (operator, after `aws login --profile
homelab`): `scripts/tofu.sh bootstrap/aws-backup output -json
canary_access_key` piped into a Python step that builds the Secret
(`namespace: backup-verify`, `name: s3-backup-admin`, the three keys) and
into `sops --encrypt --filename-override
platform/secrets/s3-backup-admin.sops.yaml --input-type yaml --output-type
yaml /dev/stdin`, which uses the repo's `.sops.yaml` rule; then `sops
--decrypt` to `/dev/null` as `task secrets:seal` does. No plaintext file,
nothing on stdout but the path. The key never enters a plaintext working
copy of the secrets.

Scanners: gitleaks, trufflehog, GitHub push protection and secret scanning
and Trivy read only git, where they find empty Secrets and ciphertext. No
allowlist entry, no `.gitleaksignore` fingerprint and no Trivy ignore is
added: each would point at a decoy, and none is needed. The `.example` uses
`PUT_ACCESS_KEY_ID_HERE`-style placeholders, not an `AKIA`-shaped value.
If a scanner ever flags a canary value, plaintext has leaked: handle it as
a leak and rotate the decoy (`docs/runbooks/canary-tokens.md`, task 2).
`ci/secret-rotation.tsv` lists the sealed file as `static` (rotated on
compromise only).

The repository is public, so the names and places of the decoys are
public. Accepted: the canaries target the opportunistic intruder and the
automated stealer, who do not read this repository first. Someone who has
read it can avoid the decoys, and cannot touch them without the access
they guard.

## False-positive control

| Source | What it does | Why it never touches a decoy | Guard |
| --- | --- | --- | --- |
| restic CronJobs, CNPG Barman, `scripts/dump-databases.sh`, Grafana, SigNoz and Paperless exports | Read PVCs and databases, their own Secrets by `secretKeyRef` | No reference to a decoy | CI reference check (`allowed_refs`) |
| `backup-verify` Jobs (the namespace of `s3-backup-admin`) | Mount their own Secrets by name | Same | CI reference check |
| etcd snapshots (`talosctl etcd snapshot`) | Read etcd, not the API | No audit event; the snapshot holds the decoys encrypted at rest | none needed; a thief who uses them is caught at use |
| Trivy, kube-linter, kubeconform, Kyverno in CI | Read files in git | Only empty Secrets and ciphertext | none needed |
| trivy-operator | Only the vulnerability scanner is on; it gets image pull Secrets named by pods and ServiceAccounts | No decoy is a pull Secret and no pod runs as a decoy ServiceAccount | CI checks (Requirement 7.2) |
| Kyverno in the cluster | Admission sees writes through its webhook; reports and cleanup controllers list and watch | Not an API read by name | lists are not touches |
| gitleaks, trufflehog, push protection | Scan git | trufflehog would verify an AWS key with `GetCallerIdentity`, but never sees plaintext | the key never in a working file |
| Argo CD | Applies and caches; the UI shows live manifests | Allowlisted verbs; values masked in the UI | allowlist |
| kube-state-metrics, cert-manager, Cilium, Grafana sidecar, kubelets | List and watch Secrets | Not named reads; kubelets read `ops-admin-token`, which is not watched | lists are not touches |
| Token controller, API server legacy-token tracking | Write token data and the last-used label | Allowlisted verbs | allowlist |
| Operator: kubectl (`talos:admin`), Headlamp, Argo CD UI | `get secrets -A`, `scripts/status.sh` (lists), browsing | Lists are not touches. Opening a decoy by name in kubectl or Headlamp is a touch | never-touch list in the runbook |
| Agents: scripts | `scripts/smoke.sh`, `nas-maintenance.sh`, `verify-barman-restore.sh` get real Secrets by name | No decoy name in `scripts/` outside `canary-drill.sh` | CI reference check |
| Agents: read-only identity `kube-system/agent-readonly` (`view`) | Any read of a Secret is 403 | Only 2xx reads are touches | none needed |
| Agents: ad-hoc commands with the admin kubeconfig | Could name a decoy | | never-touch list; the operator copies it into the agents' standing rules (local, outside git) |
| Planted apps | Their processes and init scripts | None uses the Kubernetes API; startup reads would show at rollout, under the marker | rollout under the marker, 30-minute check before the drill |
| `tofu` plan and apply, the exporter | IAM calls about the decoy user, `LookupEvents` | Their `userIdentity` is the GitHub role or the metrics user | the exporter's `userIdentity` filter |
| Internal pentest run (`docs/pentest/runbooks/internal.md`, `pentest-setup` in `theater`) | Creates a test pod in `theater`, a planted namespace, to mount the namespace's Secrets and test its token; it could mount `ops-admin-token` or run as `ops-admin` (a use touch). CI never sees pods made at runtime | Not excluded: the run starts with `scripts/canary-drill.sh pod-token --marker-only`, renewed every 60 minutes while it lasts, so a touch pages as `DRILL`; the marker needs the weekday window, so the internal run keeps to it | the pentest runbook's first step; a decoy the pentest finds is reported as a finding, and its `DRILL` page is the proof that detection works |
| `platform/alert-triage` (receiver, not wired into Alertmanager yet) | Would fetch what an alert names | The route that wires it, when added, excludes `alertname="CanaryTokenTouched"`, so an automated triage never fetches the `ref` it is handed | the `routes.txt` lines for `CanaryTokenTouched` expect exactly `ntfy-urgent` (`--verify.receivers`), so a triage route that also catches it fails CI |

## Decoys stay powerless

- Kubernetes: no RoleBinding or ClusterRoleBinding names a decoy
  ServiceAccount, checked by CI over `deploy/`. The default bindings of
  `system:authenticated` (discovery, self reviews, public info) apply, as
  to every identity. A binding made by hand in the cluster is not seen by
  CI: the drills check `GET secrets` stays 403.
- AWS: CI parses `bootstrap/aws-backup/*.tf` and fails if any
  `aws_iam_user_policy`, `aws_iam_user_policy_attachment`,
  `aws_iam_user_group_membership`, `aws_iam_user_login_profile` or a second
  `aws_iam_access_key` refers to `aws_iam_user.canary`. The apply role
  cannot attach managed policies (`bootstrap/github-oidc`), so only a hand
  apply could. The drill checks `s3 ls` is denied.
- The decoy tokens are legacy Secret tokens made by hand, which the
  legacy-token clean-up controller leaves alone (it acts on auto-generated
  tokens only); the 100-day drill rule proves they still authenticate.

## Error handling

| Operation | Failure | Class | Result | Logged |
| --- | --- | --- | --- | --- |
| Tailer opens the audit files | Permission, SELinux enforcing, path gone | Recoverable by a fix | Vector retries; no events; `CanaryDetectionBlind{reason="audit"}` within 25 min | Vector error log, on stdout |
| Tailer parses a candidate line | Not JSON | Recoverable | Routed to `unparsed`, `canary_audit_unparsed_total` +1; nothing discarded | none (the counter is the record) |
| Tailer pod recreated | Checkpoints in `emptyDir` lost | Recoverable | Reads from the end; seconds of events skipped | Known gap |
| File rotation | Renamed file | Handled | Vector follows by fingerprint; new files read from the start | none |
| Exporter: `ListRegions` | Error or AccessDenied | Recoverable | Static region list | warning, JSON line |
| Exporter: `LookupEvents` in a region | Timeout (10 s), 5xx, `ThrottlingException` (one retry after 2 s), AccessDenied | Recoverable | That region keeps its last good result; `aws_canary_poll_errors_total{region, code}` +1; last-success not updated; blind alert after 30 min | warning, region and error code |
| Exporter: more than 20 pages | Volume | Recoverable | Gauge from what was read (still above 0, still fires) | warning |
| Exporter: credentials missing or `CANARY_USER` invalid | Config | Fatal for the loop only | Loop off, `aws_canary_configured 0`, blind alert; cost metrics unaffected | error, once |
| Drill script | Each step | Fatal for the run | Exit code as listed; marker left to expire | stderr, no values |
| Seal script | `tofu output` fails, target exists (no `--rotate`), `sops` fails, decrypt check fails | Fatal | Exit 1, partial file removed, nothing printed | stderr |
| Tetragon policy load | Hook not attachable | Fatal for `pod-token` reads | Task 3 checks `tetra tracingpolicy list` on all four agents; the use path still works | Tetragon agent log |

## Input validation

| Input | Rules | On failure |
| --- | --- | --- |
| `canary-drill.sh` arguments | One canary id present in `decoys.yaml`; flags `--marker-only`, `--dry-run` only | Exit 64, usage |
| `decoys.yaml` (CI) | Canary ids `^[a-z][a-z0-9-]+$`; namespaces exist in `infrastructure/namespaces/`; allowlist entries have `user`, `verbs` within get, list, watch, create, patch, update, delete, and a non-empty `reason`; every plant names a rendered workload and container | CI fails with the entry |
| Audit events (attacker-influenced) | Labels only from fixed fields; `user` cut to 128 characters; `ref` is always a decoy name or empty | Not JSON: counted in `canary_audit_unparsed_total`, no touch |
| CloudTrail events | `source_ip` and `event_name` cut to 64 characters | Kept as `unparsed` if the JSON fails |
| `CANARY_USER` | `^[A-Za-z0-9+=,.@_-]{1,64}$` | Loop off, configured 0 |
| `CANARY_INTERVAL` | Integer 60 to 3600 | Default 300, warning |

## Invariants and who enforces them

| Invariant | Owner | Why there |
| --- | --- | --- |
| No decoy value in git | The generation design (tokens in the cluster, key sealed), gitleaks and push protection as backstop | A value that never leaves the cluster or the state cannot be committed |
| Only listed files name a decoy | CI (`tests/test_canary_tokens.py`) | Deterministic, before merge |
| The filter, policy and rules match `decoys.yaml` | CI | One source; drift fails the PR |
| Decoys grant nothing | CI for git; the drills for the live cluster | Git is the only writer; the drill catches a hand change |
| Drill pages are labelled only within the marker window | Prometheus rule | The marker's age is a fact in Prometheus |
| A canary pages day and night | Alertmanager route and its CI test (quiet hours); `scripts/maintenance-silence.sh` and its bash test (silences) | The route decides mute time intervals; the script is the only sanctioned way to silence |

## Testing

Unit, in CI: promtool cases in `tests/prometheus/canary_test.yaml` (each
path fires with its labels; a new audit series fires on its first sample;
a series that appears, stays flat for 30 minutes (resolved), then
increments fires again;
a marker 10 minutes old gives `drill="true"` only, 100 minutes old
`drill="false"`; one canary's marker leaves the others real; Tetragon
events of other policies do not fire it; each blind reason); Alertmanager
route lines; Vector unit tests in the ConfigMap; pytest for the exporter
(the `LookupEvents` request and signature, a fixture page with a matching,
a foreign and an unparsable event, pagination cap, a failing region keeps
its last result, `aws_canary_configured`, the region fallback);
`tests/test_canary_tokens.py` (schema, references, plants, RBAC, the tofu
guard, filter and rules against `decoys.yaml`); bash tests for both scripts
with stubbed `kubectl`, `curl`, `tofu` and `sops` (window, arguments,
dry-run, exit codes, nothing secret on stdout or stderr).

Integration, live: the drill of each canary after its task, which is the
only proof that the tailer reads the real files, that Tetragon resolves the
real paths and that CloudTrail delivers.

## Known gaps

- A bulk dump (`kubectl get secrets -A -o yaml`) returns the decoys
  without a named read. The intruder is caught when he uses one.
- Once the app allow-lists enforce default deny (spec
  [netpol-default-deny](../netpol-default-deny/)), a planted pod cannot reach
  the API, so a `pod-token` use from it is dropped by the network; the
  Tetragon read still pages.
- CloudTrail event history has management events only: S3 object and
  listing calls are data events and are not seen. The decoy names no bucket.
  An intruder who checks the key with an API CloudTrail does not record, or
  learns its account with `sts:GetAccessKeyInfo` from his own account, is
  not seen until a recorded call.
- A real touch inside a 90-minute drill window is labelled `DRILL`. Drills
  are few and in daylight, and the runbook says a `DRILL` page with no
  drill running is real.
- A tailer pod recreation skips the seconds it is down; Tetragon can miss
  events under load (`tetragon_bpf_missed_events_total`).
- Talos moving SELinux to enforcing could deny the tailer; it then shows as
  `CanaryDetectionBlind{reason="audit"}`.
- The audit files keep about five hours; the matched events live longer in
  SigNoz through the tailer's stdout.

## Documentation

- `docs/runbooks/canary-tokens.md` (task 2, extended in 3 and 5):
  preconditions, the decoys table, the drill per canary with its expected
  output, what to do on a touch (who, from where, which decoy; isolate the
  pod or revoke the identity; rotate the decoy by deleting the token Secret
  for Kubernetes or a hand `tofu apply -replace` for the key, then reseal),
  adding a plant, the never-touch list.
- `docs/runbooks/alerts/CanaryTokenTouched.md`, `CanaryDetectionBlind.md`
  and their README lines (task 1).
- `docs/sre.md`: the PAGE Security row and the quiet-hours exceptions (task
  1); `CanaryDetectionBlind` in the review table.
- `docs/threat-model.md` controls table, `docs/observability.md` (the
  tailer, the policy), `docs/secrets.md` (the sealing step) in the task that
  adds each.

## Review responses

One review round (2026-12-03), every finding addressed in this revision:

| # | Change |
| --- | --- |
| 1 | Plant `defaultMode: 0644`; mode in the plant checks |
| 2 | `scripts/maintenance-silence.sh` leaves `CanaryTokenTouched` out on every target (task 1); Requirement 3.2 reworded |
| 3 | The `aws-key` drill is a Job, `aws-key-job.yaml`, under `verify-jobs` egress; restore-test event rules leave `canary-drill-*` out |
| 4 | `flush_period_secs: 86400`; promtool case for a series that stays and increments |
| 5 | VRL uses `get(...) ?? null`, `array(...) ?? []`, `truncate()`, no `exists()` on a variable, no `min()` |
| 6 | No abort, no drop: a second `route` feeds the metric and the evidence, `_unmatched` unconsumed; non-JSON lines counted in `canary_audit_unparsed_total`; unit test for the kubelet watch |
| 7 | PodMonitor `canary-audit` in `monitoring` with the `node` and `job` relabelings; blind term by `node` |
| 8 | `or vector(0)` and `absent(aws_canary_configured)`; each blind reason ships with its source (tasks 2 and 5) |
| 9 | Drill counts `receiver_name="ntfy-urgent"` only, exit 6 when not attributable |
| 10, 11 | Marker renewed during `pr-merge.sh` and after it returns; task 3 starts by 17:00Z, stops at 18:15Z |
| 12 | Pentest row; the internal runbook starts under a `pod-token` marker (task 3) |
| 13 | alert-triage row; `routes.txt` with `--verify.receivers` is the check |
| 14 | Billing clause dropped from the EventBridge row and Requirement 2.5 |
| 15 | Fake kubeconfig row |
| 16 | SelfSubjectReview username checked, exit 1 otherwise |
| 17 | 10-minute rate window, 25 minutes worst case, Requirement 8.1 states 30 |
| 18 | `label_replace` names the canary in the `drill-stale` term |
| 19 | The spec PR comments the spec path on #1618 |
| 20 | AVC records: record in the PR and open an issue, not a blocker while permissive |
| 21 | "Not listed in `ci/kind-workloads.txt`" |
