# Tasks: public-pastebin

One PR per task, in order, each `Spec: public-pastebin#<n>`, merged with
`scripts/pr-merge.sh`; CI is the gate. Tasks marked **live** change the
cluster and merge only on weekdays 08:00-21:00Z; tasks 1 and 2 (a new app,
then its public exposure on the shared Gateway) only in that window with
the operator reachable. No task writes to the cluster outside Argo CD; the
live checks are read-only, except the pastes the round-trip script creates
(each expires within 5 minutes). "No new alerts" means
`ALERTS{alertstate="firing"}` holds the same alerts 15 minutes after the
sync as before the merge. Defaults:
[requirements.md](requirements.md#decided-defaults). Model and effort per
[agent-models.md](../../steering/agent-models.md): each task names its
areas and the model that writes it.

- [ ] 1. The app, not public (**live**, new app). Areas: `apps/`,
      `clusters/`, `infrastructure/`, `ci/`, `scripts/ci/`, `scripts/`,
      `tests/`, `docs/`. Model: claude-opus-5.5 high.
      Files: the `privatebin` Namespace in
      `infrastructure/namespaces/namespaces.yaml`, the destination in
      `clusters/homelab/bootstrap/project-apps.yaml`,
      `clusters/homelab/apps/privatebin.yaml` and its kustomization line,
      `apps/privatebin/` without `httproute.yaml` and without the canary
      ([design, The app](design.md#the-app),
      [Configuration](design.md#configuration)),
      `infrastructure/network-policies/58-privatebin.yaml`, its
      kustomization line and the `90-enforcement.yaml` switch at `true`
      ([design, Network](design.md#network)), `privatebin/privatebin` in
      `stateful-on-control-planes.yaml` and `docs/architecture.md`,
      `"privatebin"` in `APP_NAMESPACES`, the `ci/image-signers.yaml`
      entry ([design, Image](design.md#image)), the enforcement table and
      policy count in `docs/networking.md`,
      `scripts/paste-roundtrip.mjs` ([design, Round-trip
      script](design.md#round-trip-script)), `tests/test_privatebin.py`
      without the route tests (including `fileupload = false`,
      `sizelimit = 2097152`, the memory-backed `emptyDir`s, their sizes
      and the 256Mi limit), `task render`. Before writing the probes,
      read PrivateBin's `lib/Controller.php` and `lib/Model.php` at the
      pinned release: if `GET /` touches the store, liveness uses
      `tcpSocket` instead ([design, The app](design.md#the-app)).
      Check: Application `privatebin` Synced and Healthy; pod Running 1/1,
      0 restarts, on a control plane; PostSync smoke Complete; PVC
      `privatebin-data` Bound, 5Gi, `iscsi-retain`; the three PSA labels
      `restricted`; the `privatebin` policy report has no `fail`;
      with `kubectl -n privatebin port-forward svc/privatebin 8080:8080`,
      `node scripts/paste-roundtrip.mjs http://127.0.0.1:8080/` exits 0,
      and after it the container's `container_memory_working_set_bytes`
      is recorded in the PR (above 200 MiB under normal use: raise the
      limit to 384Mi with that measurement; nothing is sized for abusive
      input); `curl -sI http://127.0.0.1:8080/` shows the
      `Content-Security-Policy`, `X-Frame-Options` and `Referrer-Policy`
      the route will leave to the app (copied into the PR body for task
      2); no HTTPRoute in `privatebin`; no new alerts.
      [1, 3, 4.1, 4.3, 6.1-6.4, 7.2; acceptance 2, 3, 5, 8]
- [ ] 2. Public at `paste.nedsi.io` (**live**, exposure, shared Gateway).
      Areas: `infrastructure/`, `apps/`, `tests/`, `docs/`. Model:
      claude-opus-5.5 high.
      Files: `infrastructure/gateway/certificate-paste-nedsi.yaml` and its
      line in `infrastructure/gateway/kustomization.yaml`, the listeners
      `http-nedsi-paste` and `https-nedsi-paste` in
      `infrastructure/gateway/gateway.yaml`, `apps/privatebin/httproute.yaml`
      with the routes `privatebin` and `privatebin-redirect` and its
      resource line ([design, Route](design.md#route)), the route tests in
      `tests/test_privatebin.py` (hostname `paste.nedsi.io`, `sectionName:
      https-nedsi-paste`, the four `set` headers including
      `Access-Control-Allow-Origin`, the redirect route on
      `http-nedsi-paste` with `scheme: https` and `statusCode: 301`),
      `paste.nedsi.io` in `docs/pentest/scope.yaml`, the `paste.nedsi.io`
      rows, the redirect sentence and the listener and certificate counts
      in `docs/networking.md`, the boundary "Internet to the pastebin" in
      `docs/threat-model.md` and "PrivateBin: public without SSO, on
      nedsi.io" in `docs/decisions.md`, with the accepted OOM restart
      under abusive input ([design, Docs](design.md#docs)),
      `task render`.
      The change touches the shared Gateway, which serves every host:
      before merging, the rendered diff of `gateway.yaml` adds the two
      listeners and changes nothing else, and `kubectl diff --server-side`
      of the Gateway shows only them.
      Check, bounded at 10 minutes for the Certificate:
      `kubectl -n gateway get certificate paste-nedsi-io` is `Ready=True`;
      the Gateway's listeners `http-nedsi-paste` and `https-nedsi-paste`
      are `Programmed=True` and every other listener still is;
      `dig +short paste.nedsi.io @1.1.1.1` is the `--default-targets`
      address; acceptance criteria 1 and 4;
      `node scripts/paste-roundtrip.mjs https://paste.nedsi.io/` exits 0;
      `scripts/pentest-scope-check.sh` passes; `tls-check.sh` shows no
      new failure on the other hosts; no new alerts.
      [2, 6.6, 6.7, 6.8; acceptance 1, 2, 4, 10]
- [ ] 3. Probe and SLO (**live**). Areas: `platform/`, `tests/`, `docs/`.
      Model: claude-opus-5.5 high.
      Files: the probe target `https://paste.nedsi.io/`, `slo.yaml`,
      `tests/prometheus/slo_test.yaml`, the `docs/sre.md` Service level
      row, RTO tier 2 row and outside-probe sentence ([design, Probe and
      SLO](design.md#probe-and-slo)), `task render`.
      Check: `probe_success{job="blackbox-public", app="paste"}` is 1;
      `slo:availability:ratio_rate30d{app="paste"}` and
      `slo:app:info{app="paste"}` exist; `SLOTargetProbeAbsent` for
      `paste` is inactive; no new alerts. [5.1; acceptance 6]
- [ ] 4. Usage signal and alert (**live**). Areas: `platform/`, `tests/`,
      `docs/`. Model: claude-opus-5.5 high.
      Files: `platform/kube-prometheus-stack/routes/privatebin-alerts.yaml`
      and its kustomization line, `tests/prometheus/privatebin_test.yaml`,
      the `tests/alertmanager/routes.txt` line, the "Pastebin
      (PrivateBin)" row of `homelab-usage.json`,
      `docs/runbooks/alerts/PastebinCreatesHigh.md` and its index row,
      the review row in `docs/sre.md`, the dashboard row in
      `docs/observability.md` ([design, Usage signal and
      alert](design.md#usage-signal-and-alert)), `task render`.
      Check: `PastebinCreatesHigh` is in Prometheus's rules and inactive;
      after one run of the round-trip script against the public name,
      the usage query ([requirements, Glossary](requirements.md#glossary))
      is above 0; the promtool cases (51 `POST`, 51 `PUT`, 50, another
      destination) pass; and the Usage dashboard's two
      panels show data; no new alerts. [5.2, 5.3, 5.5; acceptance 7]
- [ ] 5. The canary plant (**live**, security). Areas: `apps/`,
      `platform/`, `tests/`, `docs/`. Model: claude-opus-5.5 high.
      Files: the `canary-plant` component and patch in
      `apps/privatebin/kustomization.yaml`, the `privatebin` entries of
      `platform/canary-tokens/decoys.yaml`, the planted pods and
      namespaces in `docs/runbooks/canary-tokens.md`, `task render`
      ([design, Canary](design.md#canary)).
      Merge under `scripts/canary-drill.sh pod-token --marker-only`; then
      30 minutes with no `homelab-canary-files` event; then the drill.
      Check: `python3 -m pytest tests/test_canary_tokens.py` passes; the
      drill's output lists the `privatebin` plant and pages with `DRILL`
      in the title; the round trip still exits 0; no new alerts outside
      the drill. [6.5; acceptance 9]
- [ ] 6. Portal tile (**live** after the portal image's digest bump).
      Areas: `portal/` only (CI-strong, Go). Model: claude-sonnet-5.5
      medium, from a PR-sized handoff written by claude-opus-5.5 that
      carries the French and Spanish strings.
      Files: `portal/internal/web/catalogue.go` (`Groups:
      []string{"admins"}`, URL `https://paste.nedsi.io`) and
      `catalogue_test.go` (`"privatebin": {"admins"}` in `fixed`),
      `i18n.go` (`how.privatebin` only; `faq.signin.a` unchanged), the
      regenerated golden files ([design, Portal](design.md#portal)).
      Check: `ci` green (portal tests and golden files); after the digest
      bump, `https://lilalala.com/` signed in as a member of `admins`
      shows the PrivateBin tile, and the golden pages of `household`,
      `friends` and `relatives` do not. [7.1; acceptance 11]
- [ ] 7. Docs, radar and close (**live** for the radar and the alert
      text). Areas: `docs/`, `platform/`, `techradar/`, `.kiro/steering/`,
      `.kiro/specs/`, `README.md`. Model: claude-opus-5.5 high (it
      touches `platform/`).
      Files: `docs/privatebin.md`, `docs/runbooks/privatebin.md` with the
      sections of [design, Docs](design.md#docs) (including "A full
      volume", "An abuse report" and "The fallback gate") and its index
      row, the `privatebin-data` line in
      `docs/runbooks/alerts/PersistentVolumeNearlyFull.md` and
      `PersistentVolumeCriticallyFull.md`, the sentence appended to the
      `PersistentVolumeNearlyFull` description in
      `platform/kube-prometheus-stack/routes/alerts.yaml` ([design, Usage
      signal and alert](design.md#usage-signal-and-alert)), "Pastes" in
      `docs/backups.md` ("What is not backed up")
      and the RPO row in `docs/sre.md` ([design, No backup](design.md#no-backup)),
      the README services row and docs index link, `product.md`, the
      PrivateBin radar entry and its rendered page ([design,
      Docs](design.md#docs)), `task render`. Then close this spec per
      [README](../README.md#closing-a-change-spec): Requirement 12
      "A public pastebin" in the `media-home` area spec, each criterion
      naming its check; the decisions are already in `docs/decisions.md`
      (task 2) and `docs/privatebin.md` ("Why it is like this"); every
      `.kiro/specs/public-pastebin` link repointed; the directory deleted;
      the closed line in the index; `Closes #2405`.
      Check: links resolve in `ci` (repo policy `spec-lifecycle` green);
      the promtool and Alertmanager tests pass with the new description;
      `curl -s https://techradar.nedsi.io/ | grep -c PrivateBin` is at
      least 1; `docs/runbooks/privatebin.md` alone lets the operator take
      a report from its channel to a deleted paste and the gate issue,
      and describes the gate for all three create methods; the two volume
      runbooks and the alert description name
      `privatebin.md#a-full-volume`; no new alerts.
      [2.5, 2.6, 4.2, 5.4, 7.3; acceptance 12, 13; all]

The last task closes the spec and #2405.
