# EnergyReaderDown

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/home-energy.yaml`](../../../platform/kube-prometheus-stack/routes/home-energy.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

Home Assistant has had no connection to an energy reader for 1 hour:

- `reader="solar"`: the solar bridge (`192.168.1.21`). Its `Statut`
  binary sensor (`binary_sensor.solaire_statut`) is the state of the
  connection over the ESPHome native API (TCP 6053).
- `reader="grid"`: the grid reader, at its reserved address. Its `Wi-Fi
  SSID` entity (`sensor.reseau_wi_fi_ssid`) comes from the reader itself,
  so it is unavailable only while Home Assistant cannot reach its local
  API ([grid-reader.md](../grid-reader.md)).

While it lasts, the reader's readings are not recorded; the house runs the
same, and nothing else is affected. The alert exists only once a reader
has been added to Home Assistant.

## Confirm

```sh
q 'hass_binary_sensor_state{entity="binary_sensor.solaire_statut"}'
q 'hass_entity_available{entity="sensor.reseau_wi_fi_ssid"}'
kubectl -n home logs deploy/home-assistant -c home-assistant --since=2h | grep -i -E 'esphome|192\.168\.1\.' | tail -20
ping -c 3 192.168.1.21   # or the grid reader's address
```

Expected while it fires: the reader's value is `0`, the log shows
connection errors for its address, and `ping` either answers (the reader
runs, Home Assistant does not connect) or not (the reader is off the
network or has a new address).

## Fix

1. No answer to `ping`: the reader has no power or no Wi-Fi. Check the
   solar bridge's supply, or that the grid reader sits in the meter's
   socket, and that the 2.4 GHz network reaches it. The solar bridge
   reboots by itself after 15 minutes without Home Assistant. The grid
   reader may have a new address: look in the router's list of connected
   devices and follow [grid-reader.md, Address change](../grid-reader.md#address-change).
2. Grid reader, `ping` answers, Home Assistant shows a repair (local API
   off, or re-authenticate): [grid-reader.md](../grid-reader.md#local-api-off-or-the-token-revoked).
3. Solar bridge, `ping` answers, the log names a wrong key or a handshake
   error: the board was reflashed with a new API key. Re-enter the key in Home
   Assistant (Settings, Devices and services, ESPHome, the board,
   Reconfigure) with `scripts/esphome.sh key <board>`.
4. Solar bridge, `ping` answers, the log shows a connection refused or
   timeout on 6053:
   read the board's own log with `scripts/esphome.sh logs <board>` from
   the Mac. A board stuck in a boot loop still accepts OTA in safe mode:
   `scripts/esphome.sh upload <board>`, else over USB with `--device`.
5. Dropped flows from Home Assistant to the address point at the
   `home-assistant` rules in `infrastructure/network-policies/70-home.yaml`
   (TCP 6053 to `192.168.1.21/32`; TCP 80 and 443 to the grid reader's
   `/32`).

## Resolved when

The reader's status query above returns 1; the alert clears at the next
evaluation.

## Links

- [`esphome/`](../../../esphome/): the solar bridge's firmware and `scripts/esphome.sh`
- [grid-reader.md](../grid-reader.md): the grid reader
- [design: Reaching the boards](../../../.kiro/specs/ha-solar-energy/design.md#reaching-the-boards-from-the-cluster)
- [EnergyReadingsMissing](EnergyReadingsMissing.md): the reader is online but its readings stopped
