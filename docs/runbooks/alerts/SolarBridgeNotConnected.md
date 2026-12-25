# SolarBridgeNotConnected

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/home-energy.yaml`](../../../platform/kube-prometheus-stack/routes/home-energy.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

The solar bridge (`192.168.1.21`) is online in Home Assistant, but it has
not reached the inverter for an hour of daylight. Its `Connexion
Bluetooth` entity (`sensor.solaire_connexion_bluetooth`) changed state more
than 20 times an hour for that hour: the board keeps cycling through
Retrying, Searching, Connecting and Initializing, about 45 changes an hour,
without reaching Connected. Connected, it changes a few times a day.

Daylight comes from Home Assistant's sun: the sun is up when its next
setting (`sensor.sun_next_setting`) comes before its next rising
(`sensor.sun_next_rising`). The rule needs the sun up for the whole hour
it counts, so the alert fires 2 hours after sunrise at the earliest, and
the retries of the night, before the inverter wakes, do not count. It
clears at sunset.

The board has already tried to fix itself: after 90 minutes of daylight
without inverter data it reboots, at most twice a day
([Recovery](../../home-automation.md#recovery)). The alert firing means
the reboots did not help, or have not happened yet.

While it lasts, solar production is not recorded and Home Assistant shows
the board's last values. The house runs the same.

## Confirm

```sh
q 'sum(increase(hass_state_change_total{entity="sensor.solaire_connexion_bluetooth"}[1h]))'
q 'hass_binary_sensor_state{entity="binary_sensor.solaire_statut"}'
scripts/esphome.sh logs solar-bridge   # Ctrl-C to stop
```

Expected while it fires: more than 20 changes in the last hour, the status
at 1 (the board answers Home Assistant), and a log that repeats the
connection cycle every few minutes without a logon line. Read the
`recovery:` lines first: `armed` (a reboot is coming), `capped` (both
reboots of the day are done), `latched` (the password was rejected), or
no `recovery:` line at all within 10 minutes (the firmware is not running
its supervisor).

## Fix

Work in daylight, with the sun on the panels:

1. The vendor's phone app holds the inverter's single Bluetooth link:
   close it.
2. Snow or a very dark day: the inverter's display is off and it does not
   answer. The alert clears at sunset; nothing to do.
3. `latched` or `logon rejected`: the inverter rejected the password.
   Stop there; do not power-cycle.
4. `armed`: wait for the reboot (the line says how long the stall has
   lasted, out of 90 minutes).
5. Power-cycle the board once, only if the log has no `recovery:` line
   (the supervisor is not running) or shows `capped` after two reboots
   that did not help: unplug its USB for 10 seconds, then plug it back
   in. A reboot uploads nothing. Within about a minute, `Connexion
   Bluetooth` goes Initializing, Authenticating, Connected, and
   `Puissance` goes above 0.
6. After the power cycle, read `Connexion Bluetooth`:
   - Connected: the board was stuck in a way a software reset does not
     clear. Open an issue with the log's protocol-init failure lines
     (`RC=<n> (writes ok <n>, ...)`).
   - Authenticating, then Error: the inverter rejected the password. Stop
     there and do not power-cycle again.
   - The same cycle again: the inverter's Bluetooth module is stuck.
     Restarting the inverter is the operator's decision; never open it.

Do not power-cycle the board repeatedly or at night: at night the inverter
sleeps and the connection fails anyway.

## Resolved when

The change count of the last hour drops to 20 or below once the board
stays Connected, or the sun sets; the alert clears at the next evaluation.

## Links

- [esphome-devices.md: Logs](../esphome-devices.md#logs): the solar bridge's log and its connection states
- [EnergyReaderDown](EnergyReaderDown.md): Home Assistant has no connection to the board itself
- [EnergyReadingsMissing](EnergyReadingsMissing.md): no solar power above 0 W for 2 days
