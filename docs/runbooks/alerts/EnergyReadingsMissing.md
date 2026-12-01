# EnergyReadingsMissing

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/home-energy.yaml`](../../../platform/kube-prometheus-stack/routes/home-energy.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

An energy board is online in Home Assistant, but its main reading stopped:

- `reader="solar"`: the solar bridge reported no inverter power above 0 W
  (`sensor.solaire_puissance`) for 2 days. Either its Bluetooth link to the
  solar inverter is broken, or the inverter produces nothing (a fault, a
  tripped breaker). Night gaps do not count: the window spans days, and a
  board added less than 2 days ago is not checked yet.
- `reader="grid"`: the grid reader reported no grid power
  (`sensor.reseau_puissance`) for 1 hour. The utility smart meter sends a
  telegram every second, so the customer interface was switched off, the
  cable is loose, or the telegrams no longer parse (a format or key change
  by the utility).

The house runs the same; only the Energy dashboard misses data.

## Confirm

```sh
q 'hass_sensor_power_w{entity=~"sensor.(solaire|reseau)_puissance"}'
q 'max_over_time(hass_sensor_power_w{entity="sensor.solaire_puissance"}[2d])'
scripts/esphome.sh logs solar-bridge   # or grid-reader; Ctrl-C to stop
```

Expected while it fires: no power series for the board, or a 2-day solar
maximum of 0. The board's log names the cause: the solar bridge logs its
Bluetooth connection state (also the `Connexion Bluetooth` entity), the
grid reader logs `dsmr` warnings (CRC errors, an encrypted or binary
telegram, nothing received).

## Fix

1. Solar, Bluetooth: the inverter is out of range, or the vendor's phone
   app holds its single Bluetooth link. Close the app, move the board
   closer, check the inverter's display for the Bluetooth symbol.
2. Solar, inverter: the inverter's display shows a fault, or its AC
   breaker is off. That is for the operator; the alert clears with the
   first production.
3. Grid, nothing received: check that the cable sits in the meter's
   socket and that the interface's indicator is on. If the utility turned
   the interface off, ask it to turn it back on.
4. Grid, telegrams that do not parse: the utility changed the format or
   its key. A new key goes into the build secrets
   (`task secrets:edit -- esphome/secrets/esphome.sops.yaml`, key
   `grid_reader_decryption_key`), then `scripts/esphome.sh upload
   grid-reader`. A binary format needs another component: open an issue.

## Resolved when

The board's power series is back (grid), or a solar power reading above
0 W arrives (solar); the alert clears at the next evaluation.

## Links

- [`esphome/`](../../../esphome/): the boards' firmware and `scripts/esphome.sh`
- [design: Alerts and recording rules](../../../.kiro/specs/ha-solar-energy/design.md#alerts-and-recording-rules)
- [EnergyReaderDown](EnergyReaderDown.md): Home Assistant has no connection to the board
