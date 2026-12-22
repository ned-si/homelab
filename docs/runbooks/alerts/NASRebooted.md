# NASRebooted

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard for a day. Rule: [`platform/kube-prometheus-stack/routes/nas-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/nas-alerts.yaml).
Shell: [Before you start](README.md#before-you-start). Needs the LAN.

## What it means

`truenas_uptime_seconds` went back to zero: the NAS rebooted. A reset that
is back within about a minute stays inside the iSCSI timeout and does not
fire [HomelabNASDown](HomelabNASDown.md). Since 2026-11 the NAS resets
itself after a CPU machine check, about once every few days (#2544).

## Confirm

```sh
q 'time() - truenas_uptime_seconds'
```

Expected while it fires: under a day.

## Fix

1. Read the previous boot's journal as in
   [HomelabNASDown: Find out why](HomelabNASDown.md#find-out-why) and note
   which kind of reset it was on #2544.
2. Scrubs stay off until the hands-on work on #2544: two of the first six
   resets came during a scrub. A reboot resumes a paused or running scrub,
   so check with `nas zpool status homelab` and pause it with
   `nas zpool scrub -p homelab`. The scrub task stays disabled (not
   deleted) under **Data Protection → Scrub Tasks**.

The CPU idle state C2 is on (the kernel default). Turning it off did not
help: 6 resets in 8 days with C2 off, against 5 in 17 days before, and the
idle CPU temperature rose to about 70 °C. Check it with
`nas 'cat /sys/devices/system/cpu/cpu*/cpuidle/state2/disable | sort | uniq -c'`,
expected `12 0`, and no Post Init script under
**System → Advanced Settings → Init/Shutdown Scripts**.

## Resolved when

The alert clears a day after the reboot. Repeated resets: the hands-on
fixes on #2544 (CPU fan and cooler, BIOS update, Power Supply Idle Control,
memory off XMP).

## Links

- [HomelabNASDown](HomelabNASDown.md)
