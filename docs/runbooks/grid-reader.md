# Grid reader: the utility smart meter in Home Assistant

The grid reader is a ready-made P1 reader with a local API. It plugs into
the utility smart meter's DSMR P1 customer interface (RJ12, behind the
meter's flap), which also powers it, and joins the 2.4 GHz Wi-Fi. Home
Assistant reads it through the reader's core integration, by address,
every 5 seconds; the Home Assistant device is `Réseau`. The reader's
product and the integration's name are in the operator's local inventory,
not in git. What it feeds and why:
[home-automation.md](../home-automation.md#energy).

Preconditions:

- The utility has enabled the customer interface (done 2026-12-03: plain
  DSMR text, no key).
- The reader is onboarded in the vendor's phone app (Wi-Fi), and `Local
  API` is on for it in the app's settings. The app is used for nothing
  else.
- A Home Assistant admin account; on the Mac, the shell of
  [Before you start](alerts/README.md#before-you-start) for `q`.

## Give it a fixed address

The reader has no static address setting, and the router cannot reserve
outside its DHCP pool (`.50`-`.199`, [networking.md](../networking.md)).
The access points have no DHCP.

1. In the router's web UI (`http://192.168.1.1`), DHCP settings: reserve
   the address the reader holds now for its MAC address (both are in the
   router's list of connected devices).
2. If the router offers no reservation: keep the lease. The reader keeps
   its address while it stays powered; a change shows as
   `EnergyReaderDown{reader="grid"}` ([Address change](#address-change)).
3. Check from the Mac, with the address in place of `<reader>`:

   ```sh
   curl -s -m 5 http://192.168.1.<reader>/api; echo
   ```

   Expected: a short JSON with `product_type` and `api_version` (the
   local API v1, on while `Local API` is on in the app). No answer: the
   address is wrong or the reader is off the Wi-Fi.

## Let Home Assistant reach it

The `home` namespace enforces egress, so Home Assistant needs a rule to
the reader's address: v2 of the local API is HTTPS on 443, v1 plain HTTP
on 80. In `infrastructure/network-policies/70-home.yaml`, `home-assistant`'s
`egress`, after the solar bridge's rule:

```yaml
    # The grid reader's local API (docs/runbooks/grid-reader.md): v2 on 443,
    # v1 on 80, at the address the router reserves for it.
    - toCIDR:
        - 192.168.1.<reader>/32
      toPorts:
        - ports:
            - port: "80"
              protocol: TCP
            - port: "443"
              protocol: TCP
```

Then `task render` and a PR; `tests/test_home_energy.py` accepts exactly
one such rule. After the merge, Argo CD syncs the network-policies
Application within a few minutes:

```sh
kubectl -n home get cnp home-assistant -o yaml | grep -A1 toCIDR
```

Expected: `192.168.1.21/32` and the reader's `/32`.

## Add it to Home Assistant

1. Settings, Devices and services, Add integration, the reader's
   integration; the address `192.168.1.<reader>`.
2. If Home Assistant asks to press the reader's button (local API v2):
   someone at the meter presses it for 2 seconds within 5 minutes. Setup
   continues by itself. Without that prompt the reader offers only v1.
3. On the new device's page, rename it `Réseau` (the pencil) and accept
   the offer to rename its entity IDs: `sensor.p1_meter_power` becomes
   `sensor.reseau_power`. The energy store, the alerts and the recorder
   exclusion use the renamed IDs.
4. Entities: enable `Energy export tariff 1` or `2` if one is disabled (the
   integration disables an export counter that reads 0 at setup).
5. Switch off `Cloud connection` on the same page: the readings then stay
   in the house.

## Check

```sh
q 'hass_entity_available{entity="sensor.reseau_wi_fi_ssid"}'
q 'hass_sensor_power_w{entity="sensor.reseau_power"}'
q 'hass_entity_available{entity=~"sensor.reseau_energy_(im|ex)port_tariff_[12]"}'
```

Expected: `1`; the net power in W (negative while the house exports); `1`
for all four counters. Then:

- Each import counter matches the meter's display for its register to
  0.01 kWh.
- `sensor.reseau_power` changes on every telegram the meter sends (about
  every 15 s on this meter). Home Assistant polls every 5 s, so the meter
  sets the pace. The reader's own interval, one read a second for a
  minute:

  ```sh
  for i in $(seq 60); do
    curl -s -m 2 http://192.168.1.<reader>/api/v1/data |
      python3 -c 'import json,sys; print(json.load(sys.stdin)["active_power_w"])'
    sleep 1
  done | uniq -c
  ```

  Expected: each value repeats for about as many seconds as the meter's
  telegram interval. In Home Assistant's History view, `sensor.reseau_power`
  changes at the same interval, give or take one 5-second poll.
- Settings, Dashboards, Energy: the sources `Tarif HT` and `Tarif BT` show
  no warning once statistics exist (an hour or so).
- The import counter that grows on a weekday at noon is the HT register,
  the other the BT one. The integration has no tariff sensor, so compare
  the counters' growth from 11:00 to 13:00 (Zurich) on a weekday:

  ```sh
  q 'delta(hass_sensor_energy_kwh{entity=~"sensor.reseau_energy_import_tariff_[12]"}[2h])'
  ```

  Run at 13:00 on a weekday. Read on 2026-12-21 and 12-22 (#2634):
  register 1 grew (HT, weekdays 06:00-22:00), register 2 stayed at 0 (BT,
  nights and weekends). If a new meter swaps them, swap the two `name`
  values in `apps/home/config/energy-store.json` (a PR).
- No per-tariff counters at all (a meter with one register): one grid
  source on `sensor.reseau_energy_import` and `sensor.reseau_energy_export`
  instead, and both out of the recorder exclusion in
  `apps/home/config/configuration.yaml` (a PR that also updates
  `tests/test_home_energy.py`).

## Address change

The reader got a new address (no reservation, or the router was reset):

1. Find it in the router's list of connected devices.
2. A PR that changes the `/32` in `70-home.yaml`; after the sync, in Home
   Assistant: the integration, the reader, Reconfigure, the new address.
3. Reserve it on the router if possible.

## Local API off, or the token revoked

Home Assistant shows a repair for the reader:

- "The local API is disabled": turn on `Local API` for the reader in the
  vendor's app (with the cloud connection off, turn it on first).
- Re-authenticate (v2 token revoked, for example after a factory reset of
  the reader): follow the repair, and press the reader's button for 2
  seconds when it asks.

## Firmware updates

The reader updates its firmware through the vendor's cloud. To update:
switch `Cloud connection` on, update in the vendor's app, switch it off
again. A release that changes entity names shows as missing entities in
the [Check](#check) queries; follow the new IDs in a PR (energy store,
`home-energy.yaml`, the recorder exclusion, `tests/test_home_energy.py`).

## A meter swap

When the utility replaces the meter, the counters restart lower. Nothing
needs doing: Home Assistant counts a new cycle (`total_increasing`). Check
the next day that the Energy dashboard shows no spike for the day of the
swap. If the new meter's interface is off, ask the utility to enable it;
if it is encrypted or binary, the reader cannot read it: open an issue.

## Rollback

Remove the reader: delete its integration entry in Home Assistant, then a
PR that removes its `toCIDR` rule. The Energy dashboard keeps the
statistics already recorded; its grid sources show a warning until
another reader provides the same entity IDs.
