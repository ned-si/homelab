# ESPHome devices: the energy boards

Build, flash and debug the two energy boards: the solar bridge
(`solar-bridge`, `192.168.1.21`, Home Assistant device `Solaire`) reads the
solar inverter over classic Bluetooth; the grid reader (`grid-reader`,
`192.168.1.22`, device `Réseau`) reads the utility smart meter's DSMR P1
customer interface. What they publish and why:
[home-automation.md](../home-automation.md#energy).

Preconditions, on the Mac from the repository root:

- `yq`, `uv` (or `python3` 3.11 or later), `sops` and the age key
  ([secrets.md](../secrets.md)).
- The board on the same subnet as the Mac (`192.168.1.0/24`) for OTA and logs,
  or plugged in by USB for the first flash.

`scripts/esphome.sh` decrypts the build secrets
(`esphome/secrets/esphome.sops.yaml`) into a private temporary directory and
removes it on exit. It never prints a secret. Its first run installs the
pinned ESPHome (`esphome/requirements.txt`) into
`~/.cache/homelab-esphome/`; its first `compile` downloads the ESP-IDF
toolchain into `~/.platformio` (several minutes, once).

## Build

```sh
scripts/esphome.sh config solar-bridge
scripts/esphome.sh compile solar-bridge
```

Expected: `config ok: solar-bridge`, then ESPHome's `Successfully compiled
program.` and exit 0. `secret <key>: still a placeholder` and exit 1 mean
the build secrets lack a value; fill it with
`task secrets:edit -- esphome/secrets/esphome.sops.yaml` (the key name is in
the message). `config` replaces a placeholder with a stub value and says so,
so the configuration can be checked before the values exist.

- `ESPHOME_STUB=secrets scripts/esphome.sh compile solar-bridge` builds with
  generated secrets and the real inverter package: a check that the
  inverter component still compiles, without the Wi-Fi or inverter values.
- `ESPHOME_STUB=1` (CI) uses `esphome/ci/inverter-stub.yaml` and needs no
  age key. Neither stub mode can upload, show logs or copy a key (exit 2).
- `guard entities` (exit 1): the inverter package's entity names differ
  from the stub's, which the energy store and the alerts rely on. Fix the
  names in the package or, for a deliberate change, the stub, the energy
  store and `tests/test_home_energy.py` together.

## First flash, over USB

1. Before the first flash of a board, check that its address is free:

   ```sh
   ping -c 3 192.168.1.21   # 192.168.1.22 for the grid reader
   ```

   Expected: `100.0% packet loss`. An answer means the address is taken:
   pick the next free one in `192.168.1.23`-`.49` in a PR that changes the
   board's `address`, the `home-assistant` rule in
   `infrastructure/network-policies/70-home.yaml` and the tests together.
2. Plug the board into the Mac and find its port:

   ```sh
   ls /dev/cu.*
   ```

   Expected: a `/dev/cu.usbserial-<id>` or `/dev/cu.SLAB_USBtoUART` that
   appears only with the board plugged in.
3. Flash it:

   ```sh
   scripts/esphome.sh upload solar-bridge --device /dev/cu.usbserial-<id>
   ```

   Expected: `Successfully uploaded program.` If the upload cannot connect,
   hold the board's BOOT button while it starts.
4. Unplug it, place it on its own power supply (below), then check that it
   joined the Wi-Fi: `ping -c 3 192.168.1.21` answers. `LANNewDeviceSeen`
   fires once for it (review, expected).

## Updates over the air (OTA)

After the first flash, every change goes over Wi-Fi:

```sh
scripts/esphome.sh upload grid-reader
```

Expected: `OTA successful`. A board runs the firmware of its last flash:
an ESPHome update merged by Renovate changes nothing until this runs. A
failed or cut upload leaves the old firmware running; after repeated boot
failures ESPHome starts in safe mode, which still accepts OTA. If OTA keeps
failing, flash over USB as above.

## Logs

```sh
scripts/esphome.sh logs solar-bridge
```

Streams the board's log over the native API (it needs the API key from the
build secrets); `Ctrl-C` stops it. Look for:

- Wi-Fi: `Signal strength` above -75 dBm. Weaker: move the board or the
  access point.
- Solar bridge: the inverter's Bluetooth connection state, also the
  `Connexion Bluetooth` entity in Home Assistant. It disconnects after
  sunset and reconnects at sunrise (Home Assistant's home location).
- Grid reader: `dsmr` warnings (CRC errors, nothing received, an encrypted
  or binary telegram) and `Brownout detector was triggered`.

## Adding a board to Home Assistant

Once a board answers `ping`:

1. Copy its API key: `scripts/esphome.sh key solar-bridge`. Expected:
   `copied the solar-bridge API key`.
2. In Home Assistant: Settings, Devices and services, Add integration,
   ESPHome. Host `192.168.1.21` (or `.22`), port `6053`, then paste the key.
3. Check: the device `Solaire` (or `Réseau`) has its entities, and

   ```sh
   q 'hass_binary_sensor_state{entity=~"binary_sensor.(solaire|reseau)_statut"}'
   ```

   ([Before you start](alerts/README.md#before-you-start)) shows 1 for the
   board. The Energy dashboard reads the entities by ID; its warnings clear
   once statistics exist (an hour or so).

## Rotating a board's keys

Each board has its own API encryption key and OTA password in the build
secrets (`<board>_api_key`, `<board>_ota_password`).

API key:

1. `openssl rand -base64 32 | pbcopy`, then
   `task secrets:edit -- esphome/secrets/esphome.sops.yaml` and paste it as
   the board's `_api_key`.
2. `scripts/esphome.sh upload <board>` over OTA (the OTA password is
   unchanged). Home Assistant loses the connection.
3. In Home Assistant, the board's ESPHome entry asks for the new key:
   `scripts/esphome.sh key <board>`, paste.

OTA password: an OTA upload authenticates with the password of the
configuration it uploads, so a new one goes on over USB. Set it with
`openssl rand -hex 16` in the build secrets, then flash as in
[First flash](#first-flash-over-usb).

Then set the date of the `esphome/secrets/esphome.sops.yaml` row in
`ci/secret-rotation.tsv` and commit both files.

## Updating the inverter component

The solar bridge's classic-Bluetooth component is a community project
without releases, pinned by full commit SHA inside the encrypted inverter
package (key `inverter.yaml`); Renovate cannot see it.

1. `task secrets:edit -- esphome/secrets/esphome.sops.yaml`. In
   `inverter.yaml`, read the repository URL under `external_components`.
2. Get its current commit: `git ls-remote <that URL> HEAD`. Read its
   commits since the pinned SHA.
3. Put the new 40-hex SHA as `ref:` and save.
4. `ESPHOME_STUB=secrets scripts/esphome.sh compile solar-bridge`: exit 0.
5. `scripts/esphome.sh upload solar-bridge`, then watch
   `scripts/esphome.sh logs solar-bridge` until the inverter connects.
6. Commit the sealed file. Rollback: the previous SHA, compile and upload.

## Wiring the grid reader

The meter's customer interface is an RJ12 (6P6C) socket, off until the
utility enables it. Pins of the DSMR P1 plug:

| Pin | Signal | To the board |
| --- | --- | --- |
| 1 | +5 V (at most 250 mA) | `5V` (or `VIN`) |
| 2 | Data request | pin 1 (+5 V): the meter sends while it is high |
| 3 | Data GND | `GND` |
| 4 | Not connected | |
| 5 | Data (open collector) | `GPIO25`, with a 1 kOhm resistor from `GPIO25` to `3V3` |
| 6 | Power GND | `GND` |

- A 470-1000 µF capacitor across `5V` and `GND` (long leg, `+`, on `5V`)
  carries the ESP32's Wi-Fi peaks, which the interface's 250 mA cannot.
- The data line is inverted and needs the pull-up; `grid-reader.yaml` sets
  `inverted: true` on `GPIO25`.
- The board only listens: nothing is wired to the meter's data line from a
  board output.

Use screw terminals or an RJ12 breakout; no soldering is needed. Flash the
board over USB first, then plug it into the meter.

**Brownout fallback.** If the log shows `Brownout detector was triggered`
or the board keeps restarting, power it over USB from a 5 V supply instead:
disconnect pin 1 from `5V` and keep pin 1 wired to pin 2 (the data request),
and the grounds connected.

Check: within a minute, `sensor.reseau_puissance` updates every 10 seconds,
and the import total matches the meter's display to 0.01 kWh.

## A meter swap

When the utility replaces the meter, the grid totals restart lower. Nothing
needs doing: Home Assistant counts a new cycle (`total_increasing`). Check
the next day that the Energy dashboard shows no spike for the day of the
swap. If the new meter's interface is off, ask the utility to enable it; if
it sends a different format or needs a key, follow
[EnergyReadingsMissing](alerts/EnergyReadingsMissing.md), step 4.

## The inverter fallback

The solar bridge runs a 7-day trial (#2005): fewer than 10 Bluetooth
reconnects a day and no `EnergyReaderDown`. If it fails, the fallback is the
inverter vendor's network module, fitted inside the inverter by an
electrician, with an Ethernet cable to a switch and a community Home
Assistant integration over the vendor's UDP protocol: a new `type/spec`
issue with the cost
([design, Fallback](../../.kiro/specs/ha-solar-energy/design.md#fallback-for-the-inverter)).
Until then, the solar bridge stays.
