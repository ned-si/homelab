"""Turn Ethernet flow control off on the node's uplink and keep it off
(docs/networking.md, "Flow control").

The same as `ethtool -A <iface> autoneg off rx off tx off`, through the
SIOCETHTOOL ioctl: Talos ships no ethtool and its EthernetConfig has no pause
setting. Setting it makes the link renegotiate once (about 4 s on the RK1).
A NIC reset (the TX watchdog) brings the pause advertisement back; the loop
clears it again, at most once per change, so a driver that refuses never
makes the link flap in a loop.

    flow_control.py           reconcile every INTERVAL seconds, log changes
    flow_control.py --check   exit 0 when flow control is off (readiness)
"""
from __future__ import annotations

import ctypes
import fcntl
import json
import os
import socket
import struct
import sys
import time
from typing import Callable

SIOCETHTOOL = 0x8946
ETHTOOL_GSET = 0x01
ETHTOOL_GPAUSEPARAM = 0x12
ETHTOOL_SPAUSEPARAM = 0x13
ADVERTISED_PAUSE = 1 << 13
ADVERTISED_ASYM_PAUSE = 1 << 14
PAUSE_BITS = ADVERTISED_PAUSE | ADVERTISED_ASYM_PAUSE
# struct ethtool_pauseparam and struct ethtool_cmd (include/uapi/linux/ethtool.h).
PAUSEPARAM = struct.Struct("=4I")
ETHTOOL_CMD = struct.Struct("=3IH6B2IH2BI2I")
CMD_ADVERTISING = 2
CMD_LP_ADVERTISING = 15
IFREQ_SIZE = 40

Ioctl = Callable[[bytes], bytes]


def kernel_ioctl(iface: str) -> Ioctl:
    """An ioctl on `iface`: the kernel reads and writes the ethtool struct in place."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def call(data: bytes) -> bytes:
        buf = ctypes.create_string_buffer(data, len(data))
        ifr = struct.pack("16sP", iface.encode(), ctypes.addressof(buf)).ljust(IFREQ_SIZE, b"\0")
        fcntl.ioctl(sock.fileno(), SIOCETHTOOL, ifr)
        return buf.raw

    return call


def request(layout: struct.Struct, cmd: int) -> bytes:
    """A zeroed ethtool struct carrying only its command."""
    return struct.pack("=I", cmd).ljust(layout.size, b"\0")


def read_state(ioctl: Ioctl) -> dict:
    """Pause settings, our pause advertisement and the link partner's."""
    _, autoneg, rx, tx = PAUSEPARAM.unpack(ioctl(request(PAUSEPARAM, ETHTOOL_GPAUSEPARAM)))
    cmd = ETHTOOL_CMD.unpack(ioctl(request(ETHTOOL_CMD, ETHTOOL_GSET)))
    return {
        "autoneg": bool(autoneg),
        "rx": bool(rx),
        "tx": bool(tx),
        "advertised": bool(cmd[CMD_ADVERTISING] & PAUSE_BITS),
        "partner": bool(cmd[CMD_LP_ADVERTISING] & PAUSE_BITS),
    }


def is_off(state: dict) -> bool:
    """Off: no pause negotiation, neither direction, nothing advertised. The partner's side is its own."""
    return not (state["autoneg"] or state["rx"] or state["tx"] or state["advertised"])


def turn_off(ioctl: Ioctl) -> None:
    ioctl(PAUSEPARAM.pack(ETHTOOL_SPAUSEPARAM, 0, 0, 0))


def reconcile(ioctl: Ioctl, tried: bool) -> tuple[dict, bool, bool]:
    """(state, set it now, tried): sets at most once until the state reads off again."""
    state = read_state(ioctl)
    if is_off(state):
        return state, False, False
    if tried:
        return state, False, True
    turn_off(ioctl)
    return read_state(ioctl), True, True


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    iface = os.environ.get("IFACE", "end0")
    ioctl = kernel_ioctl(iface)
    if argv == ["--check"]:
        return 0 if is_off(read_state(ioctl)) else 1
    interval = int(os.environ.get("INTERVAL", "60"))
    last, tried = None, False
    while True:
        try:
            state, changed, tried = reconcile(ioctl, tried)
            if state != last or changed:
                print(json.dumps({"iface": iface, "off": is_off(state), "set": changed, **state}), flush=True)
            last = state
        except OSError as e:
            print(json.dumps({"iface": iface, "error": str(e)}), flush=True)
            last = None
        time.sleep(interval)


if __name__ == "__main__":
    sys.exit(main())
