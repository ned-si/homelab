# ESPHome devices: the solar bridge and the car key board

Build, flash and debug the ESPHome boards:

| Board | Address | Home Assistant device | Does |
| --- | --- | --- | --- |
| `solar-bridge` | `192.168.1.21` | `Solaire` | Reads the solar inverter over classic Bluetooth |
| `car-key` | `192.168.1.23` | `Voiture` | Holds the car's Bluetooth key with the driver role ([The car key board](#the-car-key-board)) |

What the solar bridge publishes and why:
[home-automation.md](../home-automation.md#energy). The grid reader is a
ready-made device with its own firmware: [grid-reader.md](grid-reader.md).

Preconditions, on the Mac from the repository root:

- `yq`, `uv` (or `python3` 3.11 or later), `git`, `sops` and the age key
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
scripts/esphome.sh config <board>
scripts/esphome.sh compile <board>
```

Expected: `config ok: <board>`, then ESPHome's `Successfully compiled
program.` and exit 0. `secret <key>: still a placeholder` and exit 1 mean
the build secrets lack a value; fill it with
`task secrets:edit -- esphome/secrets/esphome.sops.yaml` (the key name is in
the message). `config` replaces a placeholder with a stub value and says so,
so the configuration can be checked before the values exist.

- `ESPHOME_STUB=secrets scripts/esphome.sh compile <board>` builds with
  generated secrets and the board's real package: a check that its
  component still compiles, without the Wi-Fi or device values.
- `ESPHOME_STUB=1` (CI) uses the board's stub package
  (`esphome/ci/inverter-stub.yaml`, `esphome/ci/car-stub.yaml`) and needs no
  age key. Neither stub mode can upload, show logs or copy a key (exit 2).
- `guard entities` (exit 1): the inverter package's entity names differ
  from the stub's, which the energy store and the alerts rely on. Fix the
  names in the package or, for a deliberate change, the stub, the energy
  store and `tests/test_home_energy.py` together.
- `guard latch` (exit 1): the patched inverter component, or a firmware
  image built from it, lacks the auth-failure latch, so nothing is
  uploaded. Fix the patch ([The inverter patch](#the-inverter-patch));
  never upload the solar bridge from a build without it: a logon loop
  with a wrong password locks the inverter.
- `guard recovery` (exit 1): the patched source does not include
  `recovery.h` or lacks the recovery reboot, or a firmware image lacks
  it. Fix the patch as for `guard latch`.
- `secret inverter.patch: does not apply at the pinned ref` (exit 1): the
  component's SHA changed without the patch. Rebase the patch
  ([below](#the-inverter-patch)).
- A solar bridge build prints `firmware <name> sha256 <hash>` per image,
  `guard latch: ok` and `guard recovery: ok`.

## First flash, over USB

The solar bridge; the car key board's first flash goes through a browser
([below](#first-flash-in-a-browser)).

1. Before the first flash of a board, check that its address is free:

   ```sh
   ping -c 3 192.168.1.21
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
scripts/esphome.sh upload <board>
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
- The inverter's Bluetooth connection state, also the `Connexion
  Bluetooth` entity in Home Assistant. `Night mode entered at <time>`
  30 minutes after sunset: no connection until sunrise (Home Assistant's
  time and home location). Without the time from Home Assistant, `Night
  mode waiting for valid system time` and the board keeps retrying.
- `recovery: <reason>, <n> s without data, <n>/2 reboots today, reset
  reason <n>` every 10 minutes: `data` while samples arrive, `armed`
  while a daylight stall counts towards 90 minutes, `night`, `no clock`,
  `latched`, `capped` after 2 reboots today.
  `recovery: rebooting the board after 90 min without inverter data in
  daylight` comes right before a recovery reboot
  ([home-automation.md](../home-automation.md#recovery)).
- `logon rejected (invalid password): latched, no retry until reboot`,
  or after a software reset `auth latch kept over a software reset: no
  logon until the board is powered off`: the inverter rejected the
  password. Fix the password in the build secrets before anything else;
  a power-off allows one more attempt.
- A protocol-init failure, `RC=<n> (writes ok <n>, failed <n>, congested
  <n>)`: the inverter did not answer the protocol init. `writes ok 0`
  means the board's requests never left; the recovery reboot handles a
  run of these in daylight.

## Adding a board to Home Assistant

Once a board answers `ping`:

1. Copy its API key: `scripts/esphome.sh key solar-bridge`. Expected:
   `copied the solar-bridge API key`.
2. In Home Assistant: Settings, Devices and services, Add integration,
   ESPHome. Host `192.168.1.21`, port `6053`, then paste the key.
3. Check: the device `Solaire` has its entities, and

   ```sh
   q 'hass_binary_sensor_state{entity="binary_sensor.solaire_statut"}'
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
`ci/secret-rotation.tsv` and commit both files. The car key board's
Bluetooth key is not a build secret: [Rotating or removing the car
key](#rotating-or-removing-the-car-key).

## Updating the inverter component

The solar bridge's classic-Bluetooth component is a community project
without releases, pinned by full commit SHA inside the encrypted inverter
package (key `inverter.yaml`); Renovate cannot see it.

1. `task secrets:edit -- esphome/secrets/esphome.sops.yaml`. In
   `inverter.yaml`, read the repository URL under `external_components`.
2. Get its current commit: `git ls-remote <that URL> HEAD`. Read its
   commits since the pinned SHA.
3. Put the new 40-hex SHA as `ref:` and save.
4. Rebase `inverter.patch` on the new SHA ([The inverter
   patch](#the-inverter-patch)), in the same change.
5. `ESPHOME_STUB=secrets scripts/esphome.sh compile solar-bridge`: exit 0
   with `guard latch: ok`.
6. `scripts/esphome.sh upload solar-bridge`, then watch
   `scripts/esphome.sh logs solar-bridge` until the inverter connects.
7. Commit the sealed file. Rollback: the previous sealed file (SHA and
   patch together), compile and upload.

## The inverter patch

`inverter.patch` in the build secrets is a `git diff` against the inverter
component at the SHA pinned in `inverter.yaml`. The build applies it to a
local copy (`scripts/esphome.sh`, [Build script](../home-automation.md#build-script)).
It holds:

- the auth-failure latch: after the inverter rejects the password the
  bridge disconnects, sets its state to `Error`, keeps a hash of the
  password in RTC memory and makes no further logon until it is powered
  off;
- the recovery: the ESPHome main loop calls `esphome/lib/recovery.h`
  ([Recovery](../home-automation.md#recovery)), which the build copies
  into the component; the inverter's clock is never written;
- the Bluetooth write counters on the protocol-init failure line.

The component's files mix CRLF and LF line endings; the patch keeps
them.

To change it, in a private directory outside the repository:

```sh
d=$(mktemp -d) && chmod 700 "$d"
sops -d --extract '["stringData"]["inverter.yaml"]' esphome/secrets/esphome.sops.yaml | yq '.external_components[0].source.url'
git clone --quiet <that URL> "$d/c" && git -C "$d/c" checkout --quiet <the pinned SHA>
sops -d --extract '["stringData"]["inverter.patch"]' esphome/secrets/esphome.sops.yaml > "$d/old.patch"
git -C "$d/c" apply "$d/old.patch"
```

Expected: no output. Edit the files under `$d/c` with an editor that keeps
CRLF, then `git -C "$d/c" diff > "$d/inverter.patch"`; `git -C "$d/c" diff
--stat` lists only the lines you meant to change. Seal it as the key
`inverter.patch` with `task secrets:edit -- esphome/secrets/esphome.sops.yaml`
(or an `EDITOR` script running `yq -i '.stringData["inverter.patch"] =
load_str("<path>")'`), then check:

```sh
sops -d --extract '["stringData"]["inverter.patch"]' esphome/secrets/esphome.sops.yaml | cmp - "$d/inverter.patch"
ESPHOME_STUB=secrets scripts/esphome.sh compile solar-bridge
```

Expected: no output from `cmp`, then `guard latch: ok`, `guard recovery:
ok` and `Successfully compiled program.` Remove `$d` (`rm -r "$d"`) and commit the sealed file.

## The inverter fallback

The solar bridge runs a 7-day trial (#2005): fewer than 10 Bluetooth
reconnects a day and no `EnergyReaderDown`. If it fails, the fallback is the
inverter vendor's network module, fitted inside the inverter by an
electrician, with an Ethernet cable to a switch and a community Home
Assistant integration over the vendor's UDP protocol: a new `type/spec`
issue with the cost
([home-automation.md](../home-automation.md#why-it-is-like-this)). That
spec covers the module and the electrician, the cable to a switch, the
integration installed by the `custom-components` init container, a fixed
address with a `toCIDR` rule on the vendor's UDP port, and the new entity
IDs in the energy store, the rules and `tests/test_home_energy.py`.
Until then, the solar bridge stays.

## The car key board

The board talks to the car over Bluetooth with a community component and
its protocol library, both pinned by full commit SHA in the encrypted car
package (build secrets, key `car.yaml`). The car only accepts the board once
it is paired as a key, with the driver role (the charging-only role did
not pair, [home-automation.md](../home-automation.md#why-it-is-like-this));
evcc commands only charging. `scripts/esphome.sh` fails the build
(`guard role`, exit 1) unless the validated configuration sets exactly
that role.

Build secrets of the board: `car_key_api_key`, `car_key_ota_password`,
`car_vin` (the car's VIN) and `car_ble_address` (the car's Bluetooth
address, logged by the listener). A second package, `car-listener.yaml`,
holds only the listener: `--listen` builds it in place of `car.yaml`, and
then `car_ble_address` may still be a placeholder.

### First flash, in a browser

The Mac cannot flash over USB, so the first image goes through a home PC.

1. Check that the address is free: `ping -c 3 192.168.1.23`. Expected:
   `100.0% packet loss`.
2. On the Mac, build the listener's full flash image:

   ```sh
   scripts/esphome.sh factory car-key --listen --out ~/car-key-listener.factory.bin
   ```

   Expected: `factory image: <path>` and `sha256: <64 hex>`. The image
   holds the Wi-Fi password and the board's keys: the script writes it with
   mode 600, refuses an existing file and any path inside the repository
   (exit 2).
3. Copy the file to the NAS share `bits_and_pieces` (the household
   machines sign in as `nedsi`).
4. On the home PC, in Chrome or Edge: open `https://web.esphome.io`,
   plug the board in by USB, Connect, pick its serial port, Install, choose
   the file. Expected: the install completes. If it cannot connect, hold
   the board's BOOT button while plugging it in.
5. Delete the file from the share and from the Mac:
   `rm ~/car-key-listener.factory.bin`.
6. Power the board where the car parks. It joins the Wi-Fi at `192.168.1.23`:
   `ping -c 3 192.168.1.23` answers. `LANNewDeviceSeen` fires once for it
   (review, expected).

### The listener

With the car parked near the board:

```sh
scripts/esphome.sh logs car-key --listen
```

Expected, within a minute: a line from the listener with the car's
Bluetooth address (`XX:XX:XX:XX:XX:XX`) next to the advertisement that
matches the VIN. `Ctrl-C` stops it. Nothing after a few minutes: move the
car closer, or wake it (open a door), and check that `car_vin` is right.

Write the address as `car_ble_address` (uppercase hex) with
`task secrets:edit -- esphome/secrets/esphome.sops.yaml`, then flash the
real firmware over the air:

```sh
scripts/esphome.sh upload car-key
```

Expected: `config ok: car-key` (the role guard passed), then `OTA
successful`. Commit the sealed file.

### Adding the board to Home Assistant

As in [Adding a board to Home Assistant](#adding-a-board-to-home-assistant),
with `scripts/esphome.sh key car-key`, host `192.168.1.23` and device
`Voiture`. Check: `binary_sensor.voiture_statut` is 1.

### Pairing

In the car, with the board powered and in range:

1. In Home Assistant, device `Voiture`: press the `Pair BLE Key` button
   once. The request stays open about 190 s; a second press meanwhile
   does nothing.
2. In the car, right away: put the key card on the console's card reader
   and leave it there. The prompt appears only then; accept it each time
   it asks (three times on this car).
3. In the car's key list: a new key appears, shown as a key card. Rename
   it `chargeur` and read its role: it must be the driver role. Any other
   role: remove the key at once (below) and check `guard role`.

Expected: the board's car entities (battery, charging current, charge
limit) fill in. The car never answering within the 190 s (`Max retries
exceeded for command: Whitelist Add Key` in the board's log) means the
prompt was not accepted in time: press again.

### Rotating or removing the car key

- Remove: delete the board's key in the car's key list. The car rejects
  the board at once. Do this first when the board is lost, stolen or
  misbehaves.
- Rotate: press the board's `Regenerate key` button in Home Assistant,
  remove the old key in the car's key list, then pair again
  ([Pairing](#pairing)).
- The board's API key and OTA password rotate as any board's
  ([Rotating a board's keys](#rotating-a-boards-keys)).

### Updating the car key component

The component publishes releases; Renovate cannot see the encrypted pin.

1. Read the component's latest release and its commit SHA, then the
   protocol library's tag that the release's `packages/board.yml` names and
   that tag's commit SHA.
2. `task secrets:edit -- esphome/secrets/esphome.sops.yaml`: put both
   40-hex SHAs as the `ref:` values in `car.yaml` and `car-listener.yaml`.
3. `ESPHOME_STUB=secrets scripts/esphome.sh compile car-key`: exit 0.
4. `scripts/esphome.sh upload car-key`, then watch
   `scripts/esphome.sh logs car-key` until the car's entities update.
5. Commit the sealed file. Rollback: the previous SHAs, compile and upload.
