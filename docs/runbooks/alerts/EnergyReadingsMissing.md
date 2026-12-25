# EnergyReadingsMissing

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/home-energy.yaml`](../../../platform/kube-prometheus-stack/routes/home-energy.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

An energy reader is online in Home Assistant, but its main reading stopped:

- `reader="solar"`: the solar bridge reported no inverter power above 0 W
  (`sensor.solaire_puissance`) for 2 days. Either its Bluetooth link to the
  solar inverter is broken, or the inverter produces nothing (a fault, a
  tripped breaker). Night gaps do not count: the window spans days, and a
  board added less than 2 days ago is not checked yet.
- `reader="grid"`: the grid reader answers, but reported no grid power
  (`sensor.reseau_power`) for 1 hour. The utility smart meter sends a
  telegram every second, so the customer interface was switched off, the
  reader sits loose in the meter's socket, or the utility changed the
  format or encrypted it.

The house runs the same; only the Energy dashboard misses data.

## Confirm

```sh
q 'hass_sensor_power_w{entity=~"sensor.solaire_puissance|sensor.reseau_power"}'
q 'max by (entity) (max_over_time(hass_sensor_power_w{entity="sensor.solaire_puissance"}[2d]))'
scripts/esphome.sh logs solar-bridge   # Ctrl-C to stop
```

Expected while it fires: no power series for the reader, or a 2-day solar
maximum of 0. The solar bridge's log shows its Bluetooth connection state
(also the `Connexion Bluetooth` entity). For the grid reader, its readings
are `unknown` in Home Assistant, and the vendor's app shows whether it
receives the meter's data.

## Fix

1. Solar, Bluetooth: the inverter is out of range, or the vendor's phone
   app holds its single Bluetooth link. Close the app, move the board
   closer, check the inverter's display for the Bluetooth symbol.
2. Solar, inverter: the inverter's display shows a fault, or its AC
   breaker is off. That is for the operator; the alert clears with the
   first production.
3. Grid, nothing received: check that the reader sits in the meter's
   socket and that the interface's indicator is on. If the utility turned
   the interface off, ask it to turn it back on.
4. Grid, the utility encrypted the interface or changed its format: the
   reader cannot read it. Ask the utility, and open an issue with its
   answer.

## Resolved when

The reader's power series is back (grid), or a solar power reading above
0 W arrives (solar); the alert clears at the next evaluation.

## Links

- [`esphome/`](../../../esphome/): the solar bridge's firmware and `scripts/esphome.sh`
- [grid-reader.md](../grid-reader.md): the grid reader
- [home-automation.md: Alerts and recording rules](../../home-automation.md#alerts-and-recording-rules)
- [EnergyReaderDown](EnergyReaderDown.md): Home Assistant has no connection to the reader
