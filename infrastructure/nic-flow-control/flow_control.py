"""Turn Ethernet flow control off on the node's uplink and keep it off, and
bounce the link when receive stalls (docs/networking.md, "Flow control" and
"RX-stall watchdog").

The same as `ethtool -A <iface> autoneg off rx off tx off`, through the
SIOCETHTOOL ioctl: Talos ships no ethtool and its EthernetConfig has no pause
setting. Setting it makes the link renegotiate once (about 4 s on the RK1).
A NIC reset (the TX watchdog) brings the pause advertisement back; the loop
clears it again, at most once per change, so a driver that refuses never
makes the link flap in a loop.

The RK1's stmmac stops receiving when an RX refill fails and never recovers
by itself; transmit keeps working, so its TX watchdog never fires. When
rx_packets stays flat for STALL_AFTER seconds while tx_packets rises and the
carrier is up, the loop logs the ethtool stats and the DMA zone, then takes
the link down and up: stmmac_open refills the ring with an allocation that
can wait. At most one bounce per BOUNCE_EVERY seconds; a node still cut off
is node-autorecover's. SIGUSR1 asks for one bounce under the same limit.

    flow_control.py           reconcile every INTERVAL seconds, watch RX, log changes
    flow_control.py --check   exit 0 when flow control is off (readiness)
"""
from __future__ import annotations

import ctypes
import fcntl
import json
import os
import signal
import socket
import struct
import sys
import time
from typing import Callable

SIOCETHTOOL = 0x8946
SIOCGIFFLAGS = 0x8913
SIOCSIFFLAGS = 0x8914
IFF_UP = 0x1
ETHTOOL_GSET = 0x01
ETHTOOL_GDRVINFO = 0x03
ETHTOOL_GPAUSEPARAM = 0x12
ETHTOOL_SPAUSEPARAM = 0x13
ETHTOOL_GSTRINGS = 0x1B
ETHTOOL_GSTATS = 0x1D
ETH_SS_STATS = 1
ETH_GSTRING_LEN = 32
ADVERTISED_PAUSE = 1 << 13
ADVERTISED_ASYM_PAUSE = 1 << 14
PAUSE_BITS = ADVERTISED_PAUSE | ADVERTISED_ASYM_PAUSE
# struct ethtool_pauseparam, ethtool_cmd and ethtool_drvinfo
# (include/uapi/linux/ethtool.h).
PAUSEPARAM = struct.Struct("=4I")
ETHTOOL_CMD = struct.Struct("=3IH6B2IH2BI2I")
DRVINFO = struct.Struct("=I32s32s32s32s32s12s5I")
CMD_ADVERTISING = 2
CMD_LP_ADVERTISING = 15
DRVINFO_N_STATS = 8
IFREQ_SIZE = 40

POLL = 5
STALL_AFTER = 30
BOUNCE_EVERY = 600
# Flow control is checked again this long after a bounce, once the link is up.
SETTLE = 10
SYS_NET = "/sys/class/net"
ZONEINFO = "/proc/zoneinfo"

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


def ethtool_stats(ioctl: Ioctl) -> dict[str, int]:
    """`ethtool -S`: the driver's statistics by name."""
    n = DRVINFO.unpack(ioctl(request(DRVINFO, ETHTOOL_GDRVINFO)))[DRVINFO_N_STATS]
    strings = ioctl(struct.pack("=3I", ETHTOOL_GSTRINGS, ETH_SS_STATS, n).ljust(12 + n * ETH_GSTRING_LEN, b"\0"))
    values = ioctl(struct.pack("=2I", ETHTOOL_GSTATS, n).ljust(8 + n * 8, b"\0"))
    names = [strings[12 + i * ETH_GSTRING_LEN:12 + (i + 1) * ETH_GSTRING_LEN].split(b"\0", 1)[0].decode()
             for i in range(n)]
    return dict(zip(names, struct.unpack_from(f"={n}Q", values, 8)))


def dma_zones(zoneinfo: str) -> dict[str, dict]:
    """The DMA zones of /proc/zoneinfo: free pages, watermarks, managed pages, protection."""
    zones: dict[str, dict] = {}
    zone = None
    for line in zoneinfo.splitlines():
        words = line.split()
        if line.startswith("Node "):
            zone = zones.setdefault(words[-1], {}) if words[-1].startswith("DMA") else None
        elif zone is None or not words:
            continue
        elif words[:2] == ["pages", "free"]:
            zone["free"] = int(words[2])
        elif words[0] in ("min", "low", "high", "managed") and len(words) == 2:
            zone[words[0]] = int(words[1])
        elif words[0] == "protection:":
            zone["protection"] = [int(w.strip("(),")) for w in words[1:]]
    return zones


def snapshot(ioctl: Ioctl) -> dict:
    """What the next freeze needs for its diagnosis: ethtool stats and the DMA zone."""
    out: dict = {}
    try:
        out["ethtool"] = ethtool_stats(ioctl)
    except (OSError, struct.error, UnicodeDecodeError) as e:
        out["ethtool_error"] = str(e)
    try:
        with open(ZONEINFO) as f:
            out["dma_zone"] = dma_zones(f.read())
    except (OSError, ValueError) as e:
        out["dma_zone_error"] = str(e)
    return out


def read_counters(iface: str) -> tuple[int, int, bool]:
    """rx_packets, tx_packets and the carrier; the host's, as the pod has the host network."""
    def read(name: str) -> str:
        with open(f"{SYS_NET}/{iface}/{name}") as f:
            return f.read().strip()

    try:
        carrier = read("carrier") == "1"
    except OSError:  # EINVAL while the link is down
        carrier = False
    return int(read("statistics/rx_packets")), int(read("statistics/tx_packets")), carrier


def set_up(iface: str, up: bool) -> None:
    """`ip link set <iface> up|down`, keeping the other flags."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        ifr = struct.pack("16sH", iface.encode(), 0).ljust(IFREQ_SIZE, b"\0")
        _, flags = struct.unpack_from("16sH", fcntl.ioctl(sock.fileno(), SIOCGIFFLAGS, ifr))
        flags = flags | IFF_UP if up else flags & ~IFF_UP
        fcntl.ioctl(sock.fileno(), SIOCSIFFLAGS, struct.pack("16sH", iface.encode(), flags).ljust(IFREQ_SIZE, b"\0"))


def bounce(iface: str, ioctl: Ioctl) -> None:
    """Link down and up: stmmac_release frees the RX ring, stmmac_open refills it.
    stmmac_open turns pause back on; turning it off before the link has
    negotiated keeps it to one drop instead of a second one SETTLE s later
    (#2578). Talos re-adds the routes the kernel drops with the link."""
    try:
        set_up(iface, False)
    finally:
        set_up(iface, True)
    if not is_off(read_state(ioctl)):
        turn_off(ioctl)


class RxStall:
    """When to bounce: rx_packets flat for STALL_AFTER s while tx_packets rises
    with the carrier up, at most once per BOUNCE_EVERY s."""

    def __init__(self) -> None:
        self.rx = self.tx = self.since = None
        self.last_bounce: float | None = None
        self.held = False

    def allowed(self, now: float) -> bool:
        return self.last_bounce is None or now - self.last_bounce >= BOUNCE_EVERY

    def flat_for(self, now: float) -> int | None:
        return None if self.since is None else round(now - self.since)

    def observe(self, now: float, rx: int | None, tx: int | None, carrier: bool) -> str | None:
        """The decision: bounce, held (stalled within the limit, said once per stall) or None."""
        if not carrier or rx is None or rx != self.rx:
            self.rx, self.tx, self.since, self.held = rx, tx, now, False
            return None
        if now - self.since < STALL_AFTER or tx is None or tx <= self.tx:
            return None
        if self.allowed(now):
            return "bounce"
        if self.held:
            return None
        self.held = True
        return "held"

    def bounced(self, now: float) -> None:
        self.last_bounce = now
        self.rx = None


def watch(iface: str, ioctl: Ioctl, stall: RxStall, now: float, manual: bool) -> bool:
    """One RX check; logs a stall or a manual request with a snapshot. True when it bounced."""
    try:
        rx, tx, carrier = read_counters(iface)
    except (OSError, ValueError):
        rx, tx, carrier = None, None, False
    flat = stall.flat_for(now)
    if manual:
        decision = "bounce" if stall.allowed(now) else "held"
    else:
        decision = stall.observe(now, rx, tx, carrier)
    if decision is None:
        return False
    print(json.dumps({
        "iface": iface, "event": "manual" if manual else "rx-stall", "bounce": decision == "bounce",
        "rx_packets": rx, "tx_packets": tx, "flat_s": flat, **snapshot(ioctl),
    }), flush=True)
    if decision != "bounce":
        return False
    result: dict = {"iface": iface, "event": "bounced", "ok": True}
    try:
        bounce(iface, ioctl)
    except OSError as e:
        result.update(ok=False, error=str(e))
    stall.bounced(now)
    print(json.dumps(result), flush=True)
    return True


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    iface = os.environ.get("IFACE", "end0")
    ioctl = kernel_ioctl(iface)
    if argv == ["--check"]:
        return 0 if is_off(read_state(ioctl)) else 1
    interval = int(os.environ.get("INTERVAL", "60"))
    requests: list[int] = []
    signal.signal(signal.SIGUSR1, lambda signum, _: requests.append(signum))
    stall = RxStall()
    last, tried, next_reconcile = None, False, 0.0
    while True:
        now = time.monotonic()
        if now >= next_reconcile:
            next_reconcile = now + interval
            try:
                state, changed, tried = reconcile(ioctl, tried)
                if state != last or changed:
                    print(json.dumps({"iface": iface, "off": is_off(state), "set": changed, **state}), flush=True)
                last = state
            except OSError as e:
                print(json.dumps({"iface": iface, "error": str(e)}), flush=True)
                last = None
        manual = bool(requests)
        requests.clear()
        if watch(iface, ioctl, stall, now, manual):
            next_reconcile = now + SETTLE
        time.sleep(POLL)


if __name__ == "__main__":
    sys.exit(main())
