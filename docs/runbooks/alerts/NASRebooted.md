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
2. With the `nas` function from there, check that the CPU idle state C2 is
   still off (a mitigation for the machine-check resets; the 2026-12-14
   14:41Z reset came with it off, so it is not enough on its own):

   ```sh
   nas 'cat /sys/devices/system/cpu/cpu*/cpuidle/state2/disable | sort | uniq -c'
   ```

   Expected: `12 1`. TrueNAS turns it off at every boot with the Post Init
   command under **System → Advanced Settings → Init/Shutdown Scripts**.
3. Scrubs stay off until the BIOS work on #2544: two of the six resets
   came during a scrub. A reboot resumes a paused or running scrub, so
   check with `nas zpool status homelab` and pause it with
   `nas zpool scrub -p homelab`. The scrub task stays disabled (not
   deleted) under **Data Protection → Scrub Tasks**.

To undo the mitigation: delete that Init/Shutdown script, then
`nas 'for f in /sys/devices/system/cpu/cpu*/cpuidle/state2/disable; do echo 0 > "$f"; done'`.

## Resolved when

The alert clears a day after the reboot. Repeated resets: the hands-on
fixes on #2544 (BIOS update, Power Supply Idle Control, memory off XMP).

## Links

- [HomelabNASDown](HomelabNASDown.md)
