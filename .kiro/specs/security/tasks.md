# Tasks: security

Requirement numbers in brackets. A living area spec: the history of the area,
no open tasks. New work is an issue on the board, and a change spec when it
needs one ([README](../README.md)).

## Done

- [x] 1. Kyverno in the cluster with the vendored upstream policies, reports
      on the Security dashboard, controls mapped to frameworks, Tetragon in
      observe mode and pages on critical runtime detections (change spec
      [wave3-runtime-security](https://github.com/ned-si/homelab/tree/a1f2fb705056a6d6ab51d40afdab99dfaaaa5dbb/.kiro/specs/wave3-runtime-security/),
      #563, #569, #573, #674, #675, #679, #702, #703, #787, #790). [1-4]
- [x] 2. Hubble relay and UI behind Keycloak, the Cilium allow-lists synced
      without enforcing, would-be drops from policy verdicts, the
      netpol-observe script (change spec
      [wave3-network-logs](https://github.com/ned-si/homelab/tree/a1f2fb705056a6d6ab51d40afdab99dfaaaa5dbb/.kiro/specs/wave3-network-logs/),
      #515, #519, #521, #525, #530, #533, #539, #544, #551, #772). [5]
- [x] 3. Pod Security levels explicit for every namespace, the readiness gate,
      CI blocking what `restricted` would reject, a page on enforce denials,
      operator releases on weekdays, the tested break-glass, `home` and
      `system-upgrade` moved to `restricted` (change spec
      [pod-security-restricted](https://github.com/ned-si/homelab/tree/a3e3a8aba7ffb469814f02aa911d9653142cb0b3/.kiro/specs/pod-security-restricted/),
      #1032, #1058, #1082, #1084, #1085, #1086, #1087, #1096, #1098, #1190). [6]
- [x] 4. Every app container on the non-root or the root profile with probes
      and no unused token, the `pod-hardening` ratchet, requests and limits
      on operator-built Pods and the platform charts, `require-probes` in
      Deny, `KyvernoDenied` (change spec
      [per-app-hardening](https://github.com/ned-si/homelab/tree/a3e3a8aba7ffb469814f02aa911d9653142cb0b3/.kiro/specs/per-app-hardening/),
      #1131, #1136, #1141, #1156, #1161, #1166, #1170, #1183, #1186, #1189,
      #1216, #1217, #1219, #1220, #1222, #1224, #1225, #1254, #1255, #1256,
      #1257, #1258, #1259, #1260, #1261, #1262, #1263, #1264, #1265, #1266,
      #1267, #1268, #1269, #1270, #1272, #1273, #1274, #1275, #1404, #1408).
      [7, 8]
- [x] 5. Scorecard reads branch protection, the repo-policy parsers fuzzed,
      the accepted gaps written down (change spec
      [scorecard-hardening](https://github.com/ned-si/homelab/tree/a3e3a8aba7ffb469814f02aa911d9653142cb0b3/.kiro/specs/scorecard-hardening/),
      #511, #512, #517). [9]
- [x] 6. Canary tokens: decoy tokens in the exposed app pods watched by
      Tetragon, an AWS decoy key watched through CloudTrail, drills under a
      marker, the decoys powerless and out of git; the kube-system decoy and
      its audit-log reader dropped (change spec
      [canary-tokens](https://github.com/ned-si/homelab/tree/822df6d488f385737538d15a83b02f72c77f28e5/.kiro/specs/canary-tokens/),
      #2119, #2122, #2124, #2129, #2134, #2137, #2142, #2164, #2180). [10]
- [x] 7. The pentest programme: rules of engagement, the scope file, the
      setup credentials, the external, internal and stolen-session runbooks,
      the report flow and the schedule; the first full run deferred to
      #2373 (change spec
      [pentest-programme](https://github.com/ned-si/homelab/tree/822df6d488f385737538d15a83b02f72c77f28e5/.kiro/specs/pentest-programme/),
      #964, #1174, #1178, #1228, #1231, #1234, #1236, #1237, #1238, #1241,
      #1243). [11]
- [x] 8. Own code and its pinned dependencies scanned four times a day,
      classed by KEV, exposure and Renovate tracking, the step conclusions in
      github-exporter, the alerts, forwarded ports as exposure and the page
      for a first-party image (change spec
      [own-code-vulnerability-scan](https://github.com/ned-si/homelab/tree/822df6d488f385737538d15a83b02f72c77f28e5/.kiro/specs/own-code-vulnerability-scan/),
      #2284, #2289, #2292, #2294, #2296). [12]
- [x] 9. Tetragon enforcement: kernel module loads from a file refused and
      unprivileged user namespaces killed in pods outside the baseline
      exceptions, `RuntimeBlocked`, the one-command rollback to monitor,
      the CI check of every enforcing policy, monitor first then one gated
      flip per policy, the blocks on the dashboard and the radar (change
      spec
      [tetragon-enforcement](https://github.com/ned-si/homelab/tree/a5b7257fe8c2cb716d0cb07460395e0f3cda3efe/.kiro/specs/tetragon-enforcement/),
      #2025, #2028, #2029, #2030, #2031, #2034, #2045, #2056, #2059). [13]
