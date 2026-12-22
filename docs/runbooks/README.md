# Runbooks

Task-oriented pages: preconditions, numbered steps with the commands and the
expected output, rollback. Pages for paging alerts are in
[alerts/](alerts/README.md).

| Runbook | When |
| --- | --- |
| [add-a-person.md](add-a-person.md) | Give someone access to the household's services, or take it away |
| [keycloak-otp.md](keycloak-otp.md) | Enroll or reset a Keycloak authenticator; break-glass into Keycloak |
| [grafana-break-glass.md](grafana-break-glass.md) | Log in to Grafana without Keycloak |
| [syncthing-hub.md](syncthing-hub.md) | Keep the cluster Syncthing as the only peer of every device |
| [cold-start.md](cold-start.md) | Bring everything back after a power loss or a move |
| [nas-scale-migration.md](nas-scale-migration.md) | Move the NAS from TrueNAS CORE to SCALE and flash the BMC, or roll back to CORE |
| [node-power-cycle.md](node-power-cycle.md) | Hard-reset a node from the Turing Pi 2 BMC |
| [node-autorecover.md](node-autorecover.md) | The automatic power-cycle of a node whose network froze: what it checks, what pages, how to switch it off |
| [iscsi-autorecover.md](iscsi-autorecover.md) | The automatic recreate of pods whose iSCSI mount died with the NAS: what it checks, what pages, how to switch it off |
| [node-replacement.md](node-replacement.md) | Reflash a node and join it back |
| [wan-ip-change.md](wan-ip-change.md) | The ISP changed the public address |
| [netpol-enforcement.md](netpol-enforcement.md) | Switch default-deny on for a namespace, or break-glass out of it |
| [pod-security.md](pod-security.md) | Move a namespace to Pod Security `restricted`, or break-glass out of it |
| [tetragon-enforcement.md](tetragon-enforcement.md) | Roll the enforcing Tetragon policies back to monitor mode, or gate, flip and watch one |
| [o11y-compare.md](o11y-compare.md) | Measure the observability stack comparison: soak check, disk, query time, works checklist; switch the experiment off |
| [canary-tokens.md](canary-tokens.md) | Drill a canary token, respond to a touch, rotate or add a decoy; what never to touch |
| [pv-selinux-label.md](pv-selinux-label.md) | Label an existing iSCSI volume for SELinux |
| [immich-upgrade.md](immich-upgrade.md) | Immich server and database upgrades |
| [arr-qbittorrent.md](arr-qbittorrent.md) | The *arr apps cannot reach qBittorrent |
| [subtitles.md](subtitles.md) | Subtitles keep switching themselves off |
| [auto-rollback-review.md](auto-rollback-review.md) | An automatic revert opened a review issue for a Renovate version: find the cause, merge it by hand or skip it |
| [jamulus.md](jamulus.md) | Open Jamulus to remote players and close it; check, restart, upgrade; abuse |
| [esphome-devices.md](esphome-devices.md) | Build, flash and debug the solar bridge and the car key board; add them to Home Assistant; rotate their keys; pair the car key |
| [car-charging.md](car-charging.md) | evcc: change its config, its settings in `evcc.db`, fast mode and evcc restarts, evcc down for long, the supervised control test, the wall charger's address change, the MQTT password rotation |
| [grid-reader.md](grid-reader.md) | The grid reader: its address, the egress rule, adding it to Home Assistant, its cloud switch, an address change, a meter swap |
| [nfs-hardening.md](nfs-hardening.md) | The open gap on the media NFS export |
| [paperless-postgres.md](paperless-postgres.md) | Moving Paperless from SQLite to PostgreSQL (an option, not done) |
