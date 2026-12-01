#!/bin/bash
# esphome.sh <config|compile|upload|logs|key> <solar-bridge|grid-reader> [--device <port|address>]
# Validates, builds and flashes the energy boards' firmware from esphome/
# (docs/runbooks/esphome-devices.md, .kiro/specs/ha-solar-energy/design.md#build-script).
#
#   config   validate the board's configuration and run the guards
#   compile  config, then build the firmware
#   upload   compile, then flash: USB with --device /dev/cu.<port>, else OTA
#   logs     stream the board's log over the native API
#   key      copy the board's API key to the clipboard
#
# The build secrets are decrypted into a private temporary directory that is
# always removed. ESPHOME_STUB=1 (CI, tests) uses generated secrets and
# esphome/ci/inverter-stub.yaml, without sops; ESPHOME_STUB=secrets generates
# the secrets but decrypts the real inverter package. Neither can upload,
# show logs or copy a key.
#
# Exit codes: 0 ok, 1 failure, 2 usage or missing tool, 130 interrupted.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"
secrets_file=esphome/secrets/esphome.sops.yaml
stub=${ESPHOME_STUB:-}

usage() {
  echo "usage: scripts/esphome.sh <config|compile|upload|logs|key> <solar-bridge|grid-reader> [--device <port|address>]" >&2
  exit 2
}
fail() { echo "esphome: $*" >&2; exit 1; }

[ $# -ge 2 ] || usage
cmd=$1 board=$2
shift 2
device=""
while [ $# -gt 0 ]; do
  case $1 in
    --device) [ $# -ge 2 ] || usage; device=$2; shift 2 ;;
    *) usage ;;
  esac
done
case $cmd in config | compile | upload | logs | key) ;; *) usage ;; esac
case $board in solar-bridge | grid-reader) ;; *) usage ;; esac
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
    if command -v uv >/dev/null 2>&1; then
      uv venv --quiet --clear --python 3.13 "$venv"
      uv pip install --quiet --python "$venv/bin/python" --require-hashes -r esphome/requirements.txt
    else
      python3 -m venv --clear "$venv"
      "$venv/bin/pip" install --quiet --disable-pip-version-check --require-hashes -r esphome/requirements.txt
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
if [ "$stub" = 1 ]; then
  cp esphome/ci/inverter-stub.yaml "$work/inverter.yaml"
else
  # shellcheck source=scripts/lib/sops-age.sh
  [ -n "${SOPS_AGE_KEY_FILE:-}${SOPS_AGE_KEY:-}" ] || { . scripts/lib/sops-age.sh && sops_age_env || exit 1; }
  decrypt inverter.yaml "$work/inverter.yaml"
fi

# 5. Validation (design.md#validation). Prints key names, never values.
yq -o=json '.' "$work/secrets.yaml" >"$work/secrets.json"
"${py[@]}" - "$work/secrets.json" "$board" "$cmd" "${stub:+stub}" <<'PY' || exit 1
import base64, binascii, json, re, secrets, sys

path, board, cmd, mode = sys.argv[1:5]
data = json.load(open(path))
placeholder = re.compile(r"^<.*>$", re.S)


def b64_32(v):
    try:
        return len(base64.b64decode(v, validate=True)) == 32
    except (binascii.Error, ValueError):
        return False


def hex32(v):
    return re.fullmatch(r"[0-9a-fA-F]{32}", v) is not None


rules = {
    "wifi_ssid": (lambda v: 1 <= len(v.encode()) <= 32, "1-32 bytes"),
    "wifi_password": (lambda v: 8 <= len(v) <= 63, "8-63 characters"),
    "solar_bridge_api_key": (b64_32, "base64 of exactly 32 bytes"),
    "grid_reader_api_key": (b64_32, "base64 of exactly 32 bytes"),
    "solar_bridge_ota_password": (hex32, "32 hex characters"),
    "grid_reader_ota_password": (hex32, "32 hex characters"),
    "inverter_bluetooth_address": (
        lambda v: re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", v) is not None,
        "XX:XX:XX:XX:XX:XX in uppercase hex"),
    "inverter_password": (lambda v: 1 <= len(v) <= 12, "1-12 characters"),
    "grid_reader_decryption_key": (hex32, "32 hex characters"),
}
generate = {
    "wifi_ssid": lambda: "stub-" + secrets.token_hex(4),
    "wifi_password": lambda: secrets.token_hex(16),
    "solar_bridge_api_key": lambda: base64.b64encode(secrets.token_bytes(32)).decode(),
    "grid_reader_api_key": lambda: base64.b64encode(secrets.token_bytes(32)).decode(),
    "solar_bridge_ota_password": lambda: secrets.token_hex(16),
    "grid_reader_ota_password": lambda: secrets.token_hex(16),
    "inverter_bluetooth_address": lambda: ":".join(f"{b:02X}" for b in secrets.token_bytes(6)),
    "inverter_password": lambda: secrets.token_hex(4),
    "grid_reader_decryption_key": lambda: secrets.token_hex(16),
}

keys = ["wifi_ssid", "wifi_password", "solar_bridge_api_key", "solar_bridge_ota_password",
        "grid_reader_api_key", "grid_reader_ota_password"]
if board == "solar-bridge":
    keys += ["inverter_bluetooth_address", "inverter_password"]
if board == "grid-reader" and "grid_reader_decryption_key" in data:
    keys.append("grid_reader_decryption_key")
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

if [ "$board" = solar-bridge ] && [ "$stub" != 1 ]; then
  refs=$(yq '[.external_components[] | .source.ref // ""] | .[]' "$work/inverter.yaml" 2>/dev/null || true)
  if [ -z "$refs" ] || grep -qvE '^[0-9a-f]{40}$' <<<"$refs"; then
    fail "secret inverter.yaml: external_components needs a 40-hex ref"
  fi
fi

if [ "$cmd" = key ]; then
  yq -r ".${board//-/_}_api_key" "$work/secrets.yaml" | tr -d '\n' | pbcopy
  echo "copied the $board API key"
  exit 0
fi

# 6. Validate the configuration. ESPHome masks !secret values in its output.
config() { # <dir> <out>
  cp esphome/common.yaml esphome/solar-bridge.yaml esphome/grid-reader.yaml "$1/"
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
echo "config ok: $board"

# 8. The command.
address=$(yq '.substitutions.address' "esphome/$board.yaml")
case $cmd in
  config) ;;
  compile) "$esphome" compile "$work/$board.yaml" ;;
  upload)
    "$esphome" compile "$work/$board.yaml"
    "$esphome" upload "$work/$board.yaml" --device "${device:-$address}"
    ;;
  logs) "$esphome" logs "$work/$board.yaml" --device "${device:-$address}" ;;
esac
