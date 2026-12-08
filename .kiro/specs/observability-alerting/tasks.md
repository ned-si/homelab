# Tasks: observability-alerting

Requirement numbers in brackets. A living area spec: the history of the area,
no open tasks. New work is an issue on the board, and a change spec when it
needs one ([README](../README.md)).

## Done

- [x] 1. Probe public hostnames with blackbox-exporter. [1.1] (#258)
- [x] 2. Availability SLOs with burn-rate alerts; alert when one target stops
      reporting; show the share of the window with data. [1.1-1.3] (#259, #300, #452)
- [x] 3. Overview and Security dashboards; Overview as the start page. [5.2] (#260, #431)
- [x] 4. Watchdog heartbeat to a dead-man's switch, then healthchecks.io. [3.3] (#261, #283)
- [x] 5. Prometheus at 25Gi for 30 days of SLO data. [1.1] (#305)
- [x] 6. Warning and critical alerts to ntfy.sh; Argo CD alerts; general
      cluster alerts. [2.2] (#325, #330, #351)
- [x] 7. Scheduled workflow failures to ntfy. [3.2] (#343)
- [x] 8. SRE policy, error budgets and postmortems. [1.4] (#352)
- [x] 9. Node, Storage, Network, CI-CD, Usage, AWS, Data protection
      dashboards. [5.1] (#381, #392, #395, #386, #405, #429, #448)
- [x] 10. NAS exporter and alerts; LAN pings and inventory. (#383, #387, #397)
- [x] 11. CVE reports and their KEV/EPSS ranking. (#380, #453)
- [x] 12. Notify on symptoms only, one per root cause; scenario tests. [2.3] (#449, #454)
- [x] 13. Maintenance silence script. [4] (#450)
- [x] 14. Quiet hours 23:00-08:00 Europe/Zurich, Actions posts held until 08:00. [3.1, 3.2]
      (#460, #463)
- [x] 15. Page on read-only disks, Talos upgrades and delivery failures. [2.2] (#472)
- [x] 16. Keep `grafana.db` on a volume. [5.4] (#473, #475)
- [x] 17. Page only when a person has to act (`action` label). [2.1, 2.2] (#484)
- [x] 18. Homelab / Automation dashboard and its event feed. [5.3] (#486, #490, #493)
- [x] 19. Page only urgent and actionable alerts: `action: review` for the rest,
      the Homelab / Alerts dashboard. [2.1, 2.2, 5.1] (#1651, #1654)

- [x] 22. metrics-server with verified kubelet TLS: kubelet serving
      certificates by CSR and kubelet-serving-cert-approver, applied one node
      at a time after the approver runs. [6.1-6.3] (#522)
- [x] 23. Canary tokens (change spec [canary-tokens](https://github.com/ned-si/homelab/tree/822df6d488f385737538d15a83b02f72c77f28e5/.kiro/specs/canary-tokens/)):
      `CanaryTokenTouched` through `ntfy-urgent` with drill marking, decoy
      tokens in the exposed app pods watched by Tetragon, an AWS decoy key
      watched through CloudTrail, `CanaryDetectionBlind`; the kube-system
      decoy and its audit-log reader dropped. [3.1, 4.2, 7] (#2119, #2122,
      #2124, #2129, #2134, #2137, #2142, #2164)
- [x] 24. A runbook and a promtool test for every alert, the runbook link in
      every notification, latency and backup-freshness SLOs (change spec
      [wave3-reliability](https://github.com/ned-si/homelab/tree/a1f2fb705056a6d6ab51d40afdab99dfaaaa5dbb/.kiro/specs/wave3-reliability/),
      #509, #514, #520, #524, #531). [8, 9]
- [x] 25. Logs: Vector to SigNoz over OTLP, SigNoz behind Keycloak and its
      login, the metadata backup, the trial rules and the blind-pipeline
      alerts (change spec
      [wave3-network-logs](https://github.com/ned-si/homelab/tree/a1f2fb705056a6d6ab51d40afdab99dfaaaa5dbb/.kiro/specs/wave3-network-logs/),
      #535, #540, #548, #549, #560, #561, #564, #566, #570, #571, #572,
      #574). [10]

- [x] 26. Availability counts outages: unmeasured time counts as down, the
      platform figure from the outside probe, `OutsideProbeBlind`, the
      platform on Grafana and the public dashboard (change spec
      [availability-counts-outages](https://github.com/ned-si/homelab/tree/7c65cd4c8b79d73aef330db3f1a75a0c031b28ab/.kiro/specs/availability-counts-outages/),
      #2262, #2270, #2281, #2282, #2359, #2375, #2376). [1.5-1.8]
## Moved to the backlog (2026-10-26)

Wave 3 (tasks 24 and 25, and the security spec) took a runbook for every
alert, latency and backup-freshness SLOs, Hubble relay and UI, Tetragon in
observe mode and a log store trial.

- 19. Moved to the backlog: #733 (Chaos experiments tied to SLOs).
- 20. Moved to the backlog: #734 (Wide-event observability trial).
- [x] 21. (#703, the Security dashboard row; the export reaches the log store through Vector's `kubernetes_logs` source) Tetragon events on the Security dashboard and in the log store,
      once both exist.
