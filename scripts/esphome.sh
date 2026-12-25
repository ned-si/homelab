#!/bin/bash
# esphome.sh <config|compile|upload|logs|key|factory> <solar-bridge|car-key>
#            [--device <port|address>] [--listen] [--out <file>]
# Validates, builds and flashes the boards' firmware from esphome/
# (docs/runbooks/esphome-devices.md, docs/home-automation.md#build-script).
#
#   config   validate the board's configuration and run the guards
#   compile  config, then build the firmware
#   upload   compile, then flash: USB with --device /dev/cu.<port>, else OTA
#   logs     stream the board's log over the native API
#   key      copy the board's API key to the clipboard
#   factory  compile, then copy the full flash image to --out <file> (mode
#            600, a new file outside the repository: it holds the secrets)
#
# --listen (car-key only) builds the listener package in place of the car
# package, before the car's Bluetooth address is known.
#
# The build secrets are decrypted into a private temporary directory that is
# always removed. ESPHOME_STUB=1 (CI, tests) uses generated secrets and the
# board's stub package from esphome/ci/, without sops; ESPHOME_STUB=secrets
# generates the secrets but decrypts the real package. Neither can upload,
# show logs or copy a key. The solar bridge's inverter component gets the
# sealed patch inverter.patch and esphome/lib/recovery.h, checked by
# `guard latch` and `guard recovery`.
#
# Exit codes: 0 ok, 1 failure, 2 usage or missing tool, 130 interrupted.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
caller=$(pwd)
cd "$root"
secrets_file=esphome/secrets/esphome.sops.yaml
stub=${ESPHOME_STUB:-}

usage() {
  echo "usage: scripts/esphome.sh <config|compile|upload|logs|key|factory> <solar-bridge|car-key> [--device <port|address>] [--listen] [--out <file>]" >&2
  exit 2
}
fail() { echo "esphome: $*" >&2; exit 1; }

[ $# -ge 2 ] || usage
cmd=$1 board=$2
shift 2
device="" listen="" out=""
while [ $# -gt 0 ]; do
  case $1 in
    --device) [ $# -ge 2 ] || usage; device=$2; shift 2 ;;
    --listen) listen=1; shift ;;
    --out) [ $# -ge 2 ] && [ -n "$2" ] || usage; out=$2; shift 2 ;;
    *) usage ;;
  esac
done
case $cmd in config | compile | upload | logs | key | factory) ;; *) usage ;; esac
case $board in solar-bridge | car-key) ;; *) usage ;; esac
[ -z "$listen" ] || [ "$board" = car-key ] || usage
if [ "$cmd" = factory ]; then [ -n "$out" ] || usage; elif [ -n "$out" ]; then usage; fi
case $stub in "" | 1 | secrets) ;; *) echo "ESPHOME_STUB must be 1 or secrets" >&2; exit 2 ;; esac
if [ -n "$stub" ]; then
  case $cmd in upload | logs | key) echo "$cmd refuses to run with ESPHOME_STUB=$stub" >&2; exit 2 ;; esac
fi
if [ -n "$device" ]; then
  case $cmd in upload | logs) ;; *) usage ;; esac
  if [[ $device == /dev/cu.* ]]; then
    [ -e "$device" ] || { echo "no such port: $device" >&2; exit 2; }
  elif ! [[ $device =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
    echo "--device takes /dev/cu.<port> or an IPv4 address" >&2
    exit 2
  fi
fi
# The factory image holds the Wi-Fi password and the board's keys: never a
# path git could pick up, in this checkout or the main one of a worktree.
if [ -n "$out" ]; then
  # Relative to where the operator ran the script, not the repository.
  case $out in /*) ;; *) out=$caller/$out ;; esac
  if [ -e "$out" ] || [ -L "$out" ]; then echo "--out: $out exists" >&2; exit 2; fi
  out_dir=$(cd "$(dirname "$out")" 2>/dev/null && pwd -P) || { echo "--out: no such directory: $(dirname "$out")" >&2; exit 2; }
  out=$out_dir/$(basename "$out")
  inside() { case $out in "$1"/*) echo "--out must be outside the repository ($1)" >&2; exit 2 ;; esac; }
  inside "$(pwd -P)"
  if command -v git >/dev/null 2>&1 && common=$(git rev-parse --git-common-dir 2>/dev/null); then
    inside "$(cd "$common/.." && pwd -P)"
  fi
fi

# 1. Tools.
need() { command -v "$1" >/dev/null 2>&1 || { echo "missing: $1" >&2; exit 2; }; }
need yq
py=()
if command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
  py=(python3)
elif command -v uv >/dev/null 2>&1; then
  py=(uv run --no-project --python 3.13 python)
else
  echo "missing: uv or python3 (3.11 or later)" >&2
  exit 2
fi
[ "$stub" = 1 ] || need sops
[ "$cmd" != key ] || need pbcopy

# 2. ESPHome, in a virtualenv keyed by the lock's hash.
if [ "$cmd" != key ]; then
  if command -v sha256sum >/dev/null 2>&1; then
    lock_sum=$(sha256sum esphome/requirements.txt | cut -d' ' -f1)
  else
    lock_sum=$(shasum -a 256 esphome/requirements.txt | cut -d' ' -f1)
  fi
  venv="${XDG_CACHE_HOME:-$HOME/.cache}/homelab-esphome/$lock_sum"
  if [ ! -x "$venv/bin/esphome" ]; then
    mkdir -p "$(dirname "$venv")"
    # --no-deps: the lock lists every package, and the pins of
    # esphome/overrides.txt contradict ESPHome's own.
    if command -v uv >/dev/null 2>&1; then
      uv venv --quiet --clear --python 3.13 "$venv"
      uv pip install --quiet --python "$venv/bin/python" --require-hashes --no-deps -r esphome/requirements.txt
    else
      python3 -m venv --clear "$venv"
      "$venv/bin/pip" install --quiet --disable-pip-version-check --require-hashes --no-deps -r esphome/requirements.txt
    fi
  fi
  esphome=$venv/bin/esphome
fi

# 3. A private working directory, removed on every exit.
work=$(mktemp -d "${TMPDIR:-/tmp}/tmp.XXXXXXXXXX")
chmod 700 "$work"
trap 'rm -rf "$work"' EXIT
trap 'exit 130' INT TERM

# 4. Secrets.
decrypt() {
  sops -d --extract "[\"stringData\"][\"$1\"]" "$secrets_file" >"$2" 2>/dev/null ||
    fail "cannot decrypt $secrets_file"
}
if [ -n "$stub" ]; then
  yq '.stringData["secrets.yaml"]' "$secrets_file.example" >"$work/secrets.yaml"
else
  # shellcheck source=scripts/lib/sops-age.sh
  . scripts/lib/sops-age.sh && sops_age_env || exit 1
  decrypt secrets.yaml "$work/secrets.yaml"
fi
# The board's package: always written as $work/<package>, the name its board
# file includes.
case $board in
  solar-bridge) package=inverter.yaml sealed=inverter.yaml stub_package=esphome/ci/inverter-stub.yaml ;;
  car-key) package=car.yaml sealed=car${listen:+-listener}.yaml stub_package=esphome/ci/car-stub.yaml ;;
esac
if [ "$stub" = 1 ]; then
  cp "$stub_package" "$work/$package"
else
  # shellcheck source=scripts/lib/sops-age.sh
  [ -n "${SOPS_AGE_KEY_FILE:-}${SOPS_AGE_KEY:-}" ] || { . scripts/lib/sops-age.sh && sops_age_env || exit 1; }
  decrypt "$sealed" "$work/$package"
fi

# 5. Validation (docs/home-automation.md#build-script). Prints key names, never values.
yq -o=json '.' "$work/secrets.yaml" >"$work/secrets.json"
"${py[@]}" - "$work/secrets.json" "$board" "$cmd" "${stub:+stub}" "${listen:+listen}" <<'PY' || exit 1
import base64, binascii, json, re, secrets, sys

path, board, cmd, mode, listen = sys.argv[1:6]
data = json.load(open(path))
placeholder = re.compile(r"^<.*>$", re.S)


def b64_32(v):
    try:
        return len(base64.b64decode(v, validate=True)) == 32
    except (binascii.Error, ValueError):
        return False


def hex32(v):
    return re.fullmatch(r"[0-9a-fA-F]{32}", v) is not None


def mac(v):
    return re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", v) is not None


VIN = "ABCDEFGHJKLMNPRSTUVWXYZ0123456789"
rules = {
    "wifi_ssid": (lambda v: 1 <= len(v.encode()) <= 32, "1-32 bytes"),
    "wifi_password": (lambda v: 8 <= len(v) <= 63, "8-63 characters"),
    "solar_bridge_api_key": (b64_32, "base64 of exactly 32 bytes"),
    "solar_bridge_ota_password": (hex32, "32 hex characters"),
    "inverter_bluetooth_address": (mac, "XX:XX:XX:XX:XX:XX in uppercase hex"),
    "inverter_password": (lambda v: 1 <= len(v) <= 12, "1-12 characters"),
    "car_key_api_key": (b64_32, "base64 of exactly 32 bytes"),
    "car_key_ota_password": (hex32, "32 hex characters"),
    "car_vin": (lambda v: re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", v) is not None,
                "17 characters A-H J-N P R-Z 0-9"),
    "car_ble_address": (mac, "XX:XX:XX:XX:XX:XX in uppercase hex"),
}
mac_gen = lambda: ":".join(f"{b:02X}" for b in secrets.token_bytes(6))
generate = {
    "wifi_ssid": lambda: "stub-" + secrets.token_hex(4),
    "wifi_password": lambda: secrets.token_hex(16),
    "solar_bridge_api_key": lambda: base64.b64encode(secrets.token_bytes(32)).decode(),
    "solar_bridge_ota_password": lambda: secrets.token_hex(16),
    "inverter_bluetooth_address": mac_gen,
    "inverter_password": lambda: secrets.token_hex(4),
    "car_key_api_key": lambda: base64.b64encode(secrets.token_bytes(32)).decode(),
    "car_key_ota_password": lambda: secrets.token_hex(16),
    "car_vin": lambda: "".join(secrets.choice(VIN) for _ in range(17)),
    "car_ble_address": mac_gen,
}

# Each board validates only its own keys plus the Wi-Fi.
keys = ["wifi_ssid", "wifi_password"] + {
    "solar-bridge": ["solar_bridge_api_key", "solar_bridge_ota_password",
                     "inverter_bluetooth_address", "inverter_password"],
    "car-key": ["car_key_api_key", "car_key_ota_password", "car_vin", "car_ble_address"],
}[board]
if cmd == "key":
    keys = [board.replace("-", "_") + "_api_key"]

errors = 0
for k in keys:
    if k not in data:
        print(f"secret {k}: missing", file=sys.stderr)
        errors += 1
        continue
    v = "" if data[k] is None else str(data[k])
    if placeholder.match(v):
        # The listener runs before the car's address is known.
        if k == "car_ble_address" and listen:
            data[k] = generate[k]()
            continue
        if mode == "stub" or cmd == "config":
            data[k] = generate[k]()
            if mode != "stub":
                print(f"placeholder {k}: stub value used", file=sys.stderr)
            continue
        print(f"secret {k}: still a placeholder", file=sys.stderr)
        errors += 1
        continue
    ok, rule = rules[k]
    if not ok(v):
        print(f"secret {k}: {rule}", file=sys.stderr)
        errors += 1
    data[k] = v
if errors:
    sys.exit(1)
with open(path, "w") as f:
    json.dump(data, f)
PY
# JSON is YAML: ESPHome reads it as its secrets.yaml.
mv "$work/secrets.json" "$work/secrets.yaml"

# Code from outside the repository only by full commit SHA.
hex40() { [ -n "$1" ] && ! grep -qvE '^[0-9a-f]{40}$' <<<"$1"; }
if [ "$board" = solar-bridge ] && [ "$stub" != 1 ]; then
  refs=$(yq '[.external_components[] | .source.ref // ""] | .[]' "$work/inverter.yaml" 2>/dev/null || true)
  hex40 "$refs" || fail "secret inverter.yaml: external_components needs a 40-hex ref"
fi
if [ "$board" = car-key ] && [ "$stub" != 1 ]; then
  refs=$(yq '[(.external_components // [])[] | .source.ref // ""] | .[]' "$work/car.yaml" 2>/dev/null || true)
  hex40 "$refs" || fail "secret $sealed: external_components needs a 40-hex ref"
  refs=$(yq '[(.esp32.framework.components // [])[] | .ref // ""] | .[]' "$work/car.yaml" 2>/dev/null || true)
  hex40 "$refs" || fail "secret $sealed: esp32.framework.components needs a 40-hex ref"
fi

if [ "$cmd" = key ]; then
  yq -r ".${board//-/_}_api_key" "$work/secrets.yaml" | tr -d '\n' | pbcopy
  echo "copied the $board API key"
  exit 0
fi

# The inverter component is built from a local copy at its pinned SHA with
# the sealed patch applied; the source and every firmware image must carry
# each marker (docs/home-automation.md#build-script). The URL names the
# vendor: never printed.
guards=(latch recovery)
markers=("latched, no retry until reboot" "recovery: rebooting the board")
if [ "$board" = solar-bridge ] && [ "$stub" != 1 ]; then
  need git
  url=""
  if [ "$(yq '.external_components | length' "$work/inverter.yaml")" = 1 ]; then
    url=$(yq '.external_components[0].source.url // ""' "$work/inverter.yaml")
  fi
  [ -n "$url" ] || fail "secret inverter.yaml: needs exactly one external_components entry with a source.url"
  ref=$(yq '.external_components[0].source.ref' "$work/inverter.yaml")
  decrypt inverter.patch "$work/inverter.patch"
  { git clone --quiet "$url" "$work/component" &&
    git -C "$work/component" -c advice.detachedHead=false checkout --quiet "$ref"; } >/dev/null 2>&1 &&
    [ "$(git -C "$work/component" rev-parse HEAD 2>/dev/null)" = "$ref" ] ||
    fail "secret inverter.yaml: cannot check out the inverter component at its ref"
  { git -C "$work/component" apply --check "$work/inverter.patch" &&
    git -C "$work/component" apply "$work/inverter.patch"; } >/dev/null 2>&1 ||
    fail "secret inverter.patch: does not apply at the pinned ref"
  src=$work/component/esphome/components
  [ -d "$src" ] || fail "secret inverter.yaml: the inverter component has no esphome/components"
  for i in "${!guards[@]}"; do
    grep -rqF -- "${markers[$i]}" "$src" || fail "guard ${guards[$i]}: the patched inverter component lacks it"
  done
  grep -rqF -- '#include "recovery.h"' "$src" || fail "guard recovery: the patched inverter component does not use recovery.h"
  # The recovery rules in git (esphome/lib/recovery.h) go next to the code that includes them.
  comps=$(find "$src" -mindepth 2 -maxdepth 2 -name __init__.py -exec dirname {} \;)
  [ -n "$comps" ] || fail "guard recovery: no component under the inverter component's esphome/components"
  while IFS= read -r d; do cp esphome/lib/recovery.h "$d/"; done <<<"$comps"
  SRC=$src yq -i '.external_components[0].source = {"type": "local", "path": strenv(SRC)} |
    del(.external_components[0].refresh)' "$work/inverter.yaml"
fi
# Every firmware image of the build carries every marker; prints their SHA-256.
firmware_guard() {
  [ "$board" = solar-bridge ] && [ "$stub" != 1 ] || return 0
  local images f i sum
  images=$(find "$work/.esphome/build/$board" -name 'firmware*.bin' -type f 2>/dev/null)
  [ -n "$images" ] || fail "guard ${guards[0]}: no firmware image in the build"
  while IFS= read -r f; do
    for i in "${!guards[@]}"; do
      LC_ALL=C grep -qaF -- "${markers[$i]}" "$f" || fail "guard ${guards[$i]}: firmware $(basename "$f") lacks it"
    done
    if command -v sha256sum >/dev/null 2>&1; then
      sum=$(sha256sum "$f" | cut -d' ' -f1)
    else
      sum=$(shasum -a 256 "$f" | cut -d' ' -f1)
    fi
    echo "firmware $(basename "$f") sha256 $sum"
  done <<<"$images"
  for i in "${!guards[@]}"; do echo "guard ${guards[$i]}: ok"; done
}

# 6. Validate the configuration. ESPHome masks !secret values in its output.
config() { # <dir> <out>
  cp esphome/common.yaml "esphome/$board.yaml" "$1/"
  if ! "$esphome" config "$1/$board.yaml" >"$2" 2>"$2.err"; then
    cat "$2" "$2.err" >&2
    fail "esphome config failed for $board"
  fi
}
config "$work" "$work/config.out"

# 7. Guards.
# Entity names, also those nested under a platform entry (the inverter's).
entities() {
  yq '[(.sensor, .text_sensor, .binary_sensor) | select(. != null) | .. | select(tag == "!!map" and has("name")) | .name] | sort | .[]' "$1"
}
if [ "$board" = solar-bridge ]; then
  writes=$(yq '[keys[] | select(. == "button" or . == "switch" or . == "number" or . == "select")] | .[]' "$work/config.out")
  [ -z "$writes" ] || fail "guard read-only: the solar bridge defines $(echo "$writes" | tr '\n' ' ')"
  if [ "$stub" != 1 ]; then
    mkdir "$work/stub"
    cp "$work/secrets.yaml" "$work/stub/secrets.yaml"
    cp esphome/ci/inverter-stub.yaml "$work/stub/inverter.yaml"
    config "$work/stub" "$work/stub/config.out"
    if ! diff <(entities "$work/stub/config.out") <(entities "$work/config.out") >&2; then
      fail "guard entities: the inverter package's entity names differ from esphome/ci/inverter-stub.yaml"
    fi
  fi
fi
# The key's role is fixed when the car accepts it: the driver role, the only
# one this car pairs with (.kiro/specs/solar-surplus-charging/design.md#the-key-role-driver).
# The listener must hold no key at all.
car_role=DRIVER
if [ "$board" = car-key ] && [ "$stub" != 1 ]; then
  roles=$(yq '[.. | select(tag == "!!map" and has("role")) | .role] | .[]' "$work/config.out")
  if [ -n "$listen" ]; then
    [ -z "$roles" ] || fail "guard role: the listener package defines a key ($(tr '\n' ' ' <<<"$roles"))"
  else
    [ -n "$roles" ] || fail "guard role: no role in the validated configuration"
    if grep -qvx "$car_role" <<<"$roles"; then
      fail "guard role: $(tr '\n' ' ' <<<"$roles")is not $car_role"
    fi
  fi
fi
echo "config ok: $board"

# 8. The command.
address=$(yq '.substitutions.address' "esphome/$board.yaml")
case $cmd in
  config) ;;
  compile) "$esphome" compile "$work/$board.yaml"; firmware_guard ;;
  upload)
    "$esphome" compile "$work/$board.yaml"
    firmware_guard
    "$esphome" upload "$work/$board.yaml" --device "${device:-$address}"
    ;;
  logs) "$esphome" logs "$work/$board.yaml" --device "${device:-$address}" ;;
  factory)
    "$esphome" compile "$work/$board.yaml"
    firmware_guard
    image=$(find "$work/.esphome/build/$board" -name firmware.factory.bin -type f 2>/dev/null)
    [ -n "$image" ] && [[ $image != *$'\n'* ]] || fail "factory: no single firmware.factory.bin in the build"
    (umask 077 && set -o noclobber && cat "$image" >"$out") || fail "factory: cannot write $out"
    chmod 600 "$out"
    if command -v sha256sum >/dev/null 2>&1; then
      sum=$(sha256sum "$out" | cut -d' ' -f1)
    else
      sum=$(shasum -a 256 "$out" | cut -d' ' -f1)
    fi
    echo "factory image: $out"
    echo "sha256: $sum"
    ;;
esac
