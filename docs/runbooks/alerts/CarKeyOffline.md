# CarKeyOffline

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/home-energy.yaml`](../../../platform/kube-prometheus-stack/routes/home-energy.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

Home Assistant has had no connection to the car key board (`car-key`,
`192.168.1.23`, device `Voiture`) for 1 hour. Its `Statut` binary sensor
(`binary_sensor.voiture_statut`) is the state of the connection over the
ESPHome native API (TCP 6053).

While it lasts, charging commands do not reach the car: solar charging can
neither start, stop nor follow the surplus. The car keeps its last
charging state and current. The alert exists only once the board has been
added to Home Assistant.

## Confirm

```sh
q 'hass_binary_sensor_state{entity="binary_sensor.voiture_statut"}'
kubectl -n home logs deploy/home-assistant -c home-assistant --since=2h | grep -i -E 'esphome|192\.168\.1\.23' | tail -20
ping -c 3 192.168.1.23
```

Expected while it fires: the value is `0`, the log shows connection
errors for `192.168.1.23`, and `ping` either answers (the board runs, Home
Assistant does not connect) or not (the board is off the network).

## Fix

1. No answer to `ping`: the board has no power or no Wi-Fi. Check its USB
   supply and that the 2.4 GHz network reaches where the car parks. The
   board reboots by itself after 15 minutes without Home Assistant.
2. `ping` answers, the log names a wrong key or a handshake error: the
   board was reflashed with a new API key. Re-enter the key in Home
   Assistant (Settings, Devices and services, ESPHome, `Voiture`,
   Reconfigure) with `scripts/esphome.sh key car-key`.
3. `ping` answers, the log shows a connection refused or timeout on 6053:
   read the board's own log with `scripts/esphome.sh logs car-key` from
   the Mac. A board stuck in a boot loop still accepts OTA in safe mode:
   `scripts/esphome.sh upload car-key`; else flash it again in a browser
   ([esphome-devices.md](../esphome-devices.md#first-flash-in-a-browser)).
4. Dropped flows from Home Assistant to the address point at the
   `home-assistant` rule in `infrastructure/network-policies/70-home.yaml`
   (TCP 6053 to `192.168.1.23/32`).

A board that answers but cannot reach the car (out of Bluetooth range, or
its key removed in the car) does not fire this alert: its car entities go
stale instead ([esphome-devices.md](../esphome-devices.md#pairing)).

## Resolved when

The status query above returns 1; the alert clears at the next
evaluation.

## Links

- [esphome-devices.md: The car key board](../esphome-devices.md#the-car-key-board)
- [EnergyReaderDown](EnergyReaderDown.md): the same check for the energy readers
