# EnergyReaderDown

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/home-energy.yaml`](../../../platform/kube-prometheus-stack/routes/home-energy.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

Home Assistant has had no connection to an energy board for 1 hour: the
solar bridge (`reader="solar"`, `192.168.1.21`) or the grid reader
(`reader="grid"`, `192.168.1.22`). Each board's `Statut` binary sensor
(`binary_sensor.solaire_statut`, `binary_sensor.reseau_statut`) is the
state of that connection over the ESPHome native API (TCP 6053). While it
is off, the board's readings are not recorded; the house runs the same,
and nothing else is affected. The alert exists only once a board has been
added to Home Assistant.

## Confirm

```sh
q 'hass_binary_sensor_state{entity=~"binary_sensor.(solaire|reseau)_statut"}'
kubectl -n home logs deploy/home-assistant -c home-assistant --since=2h | grep -i esphome | tail -20
ping -c 3 192.168.1.21   # or 192.168.1.22 for the grid reader
```

Expected while it fires: the status is `0`, the log shows ESPHome
connection errors for the board's address, and `ping` either answers (the
board runs, the API does not connect) or not (the board is off the
network).

## Fix

1. No answer to `ping`: the board has no power or no Wi-Fi. Check its
   supply (the grid reader can brown out on the meter's interface; power
   it over USB instead) and that the 2.4 GHz network reaches it. A board
   reboots by itself after 15 minutes without Home Assistant.
2. `ping` answers, the log names a wrong key or a handshake error: the
   board was reflashed with a new API key. Re-enter the key in Home
   Assistant (Settings, Devices and services, ESPHome, the board,
   Reconfigure) with `scripts/esphome.sh key <board>`.
3. `ping` answers, the log shows a connection refused or timeout on 6053:
   read the board's own log with `scripts/esphome.sh logs <board>` from
   the Mac. A board stuck in a boot loop still accepts OTA in safe mode:
   `scripts/esphome.sh upload <board>`, else over USB with `--device`.
4. Dropped flows from Home Assistant to the address point at the
   `home-assistant` rule in `infrastructure/network-policies/70-home.yaml`
   (TCP 6053 to `192.168.1.21/32` and `.22/32`).

## Resolved when

`hass_binary_sensor_state` for the board's status entity is 1; the alert
clears at the next evaluation.

## Links

- [`esphome/`](../../../esphome/): the boards' firmware and `scripts/esphome.sh`
- [design: Reaching the boards](../../../.kiro/specs/ha-solar-energy/design.md#reaching-the-boards-from-the-cluster)
- [EnergyReadingsMissing](EnergyReadingsMissing.md): the board is online but its readings stopped
