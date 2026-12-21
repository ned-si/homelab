"""Unit tests for infrastructure/nic-flow-control/flow_control.py: the ethtool
structs, the reconcile rule and the RX-stall watchdog. A fake NIC replaces
the ioctl, a fake clock the time."""
from __future__ import annotations

import ctypes
import importlib.util
import json
import struct
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "flow_control", REPO / "infrastructure" / "nic-flow-control" / "flow_control.py")
fc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fc)

BOTH = fc.ADVERTISED_PAUSE | fc.ADVERTISED_ASYM_PAUSE


STATS = {"rx_pkt_n": 1000, "mmc_rx_fifo_overflow": 7, "mmc_rx_framecount_gb": 2000}


class FakeNic:
    """The kernel side of the ethtool commands, as phylink and stmmac answer them."""

    def __init__(self, autoneg=1, rx=1, tx=1, advertising=BOTH, partner=BOTH, refuse=False, stats=None):
        self.pause = [autoneg, rx, tx]
        self.advertising = advertising
        self.partner = partner
        self.refuse = refuse
        self.sets = 0
        self.stats = dict(STATS if stats is None else stats)

    def __call__(self, data: bytes) -> bytes:
        cmd = struct.unpack_from("=I", data)[0]
        if cmd == fc.ETHTOOL_GPAUSEPARAM:
            assert len(data) == fc.PAUSEPARAM.size
            return fc.PAUSEPARAM.pack(cmd, *self.pause)
        if cmd == fc.ETHTOOL_SPAUSEPARAM:
            self.sets += 1
            if not self.refuse:
                _, *self.pause = fc.PAUSEPARAM.unpack(data)
                self.advertising &= ~BOTH
            return data
        if cmd == fc.ETHTOOL_GSET:
            assert len(data) == 44
            fields = [0] * 18
            fields[0] = cmd
            fields[fc.CMD_ADVERTISING] = self.advertising | 0x20  # 1000baseT/Full
            fields[fc.CMD_LP_ADVERTISING] = self.partner
            return fc.ETHTOOL_CMD.pack(*fields)
        n = len(self.stats)
        if cmd == fc.ETHTOOL_GDRVINFO:
            assert len(data) == fc.DRVINFO.size == 196
            return fc.DRVINFO.pack(cmd, b"rk_gmac-dwmac", b"", b"", b"fe1c0000.ethernet", b"", b"", 0, n, 0, 0, 0)
        if cmd == fc.ETHTOOL_GSTRINGS:
            assert struct.unpack_from("=3I", data) == (cmd, fc.ETH_SS_STATS, n) and len(data) == 12 + 32 * n
            return struct.pack("=3I", cmd, fc.ETH_SS_STATS, n) + b"".join(k.encode().ljust(32, b"\0") for k in self.stats)
        if cmd == fc.ETHTOOL_GSTATS:
            assert len(data) == 8 + 8 * n
            return struct.pack(f"=2I{n}Q", cmd, n, *self.stats.values())
        raise AssertionError(f"unexpected ethtool command {cmd:#x}")


def test_struct_sizes():
    # include/uapi/linux/ethtool.h: ethtool_pauseparam 16 bytes, ethtool_cmd 44.
    assert fc.PAUSEPARAM.size == 16
    assert fc.ETHTOOL_CMD.size == 44
    req = fc.request(fc.ETHTOOL_CMD, fc.ETHTOOL_GSET)
    assert len(req) == 44 and struct.unpack_from("=I", req)[0] == fc.ETHTOOL_GSET and not any(req[4:])


def test_read_state_default_link():
    state = fc.read_state(FakeNic())
    assert state == {"autoneg": True, "rx": True, "tx": True, "advertised": True, "partner": True}
    assert not fc.is_off(state)


def test_reconcile_turns_off_once():
    nic = FakeNic()
    state, changed, tried = fc.reconcile(nic, False)
    assert changed and tried and nic.sets == 1
    assert fc.is_off(state) and state["partner"]
    # Already off: nothing to do, and the next drift may be set again.
    state, changed, tried = fc.reconcile(nic, tried)
    assert (changed, tried, nic.sets) == (False, False, 1)


def test_reconcile_after_nic_reset_clears_advertisement():
    # A TX watchdog reset re-attaches the PHY: pause is advertised again while
    # the manual settings stay off.
    nic = FakeNic(autoneg=0, rx=0, tx=0, advertising=BOTH)
    state, changed, _ = fc.reconcile(nic, False)
    assert changed and fc.is_off(state) and nic.sets == 1


def test_reconcile_never_loops_on_a_refusing_driver():
    nic = FakeNic(refuse=True)
    tried = False
    for _ in range(5):
        state, _, tried = fc.reconcile(nic, tried)
    assert nic.sets == 1 and tried and not fc.is_off(state)


@pytest.mark.parametrize("field", ["autoneg", "rx", "tx", "advertised"])
def test_is_off_needs_every_field_off(field):
    state = {"autoneg": False, "rx": False, "tx": False, "advertised": False, "partner": True}
    assert fc.is_off(state)
    assert not fc.is_off({**state, field: True})


def test_kernel_ioctl_passes_the_struct_by_pointer(monkeypatch):
    seen = {}

    def fake_ioctl(fd, req, ifr):
        name, addr = struct.unpack_from("16sP", ifr)
        seen.update(req=req, name=name.rstrip(b"\0"), size=len(ifr))
        ctypes.memmove(addr + 4, struct.pack("=I", 7), 4)  # the kernel writes in place
        return ifr

    monkeypatch.setattr(fc.fcntl, "ioctl", fake_ioctl)
    out = fc.kernel_ioctl("end0")(fc.request(fc.PAUSEPARAM, fc.ETHTOOL_GPAUSEPARAM))
    assert seen == {"req": fc.SIOCETHTOOL, "name": b"end0", "size": fc.IFREQ_SIZE}
    assert fc.PAUSEPARAM.unpack(out) == (fc.ETHTOOL_GPAUSEPARAM, 7, 0, 0)


class Stop(Exception):
    pass


class Counters:
    """/sys/class/net/end0: rx_packets, tx_packets and the carrier, per tick."""

    def __init__(self, rx_step=10, tx_step=10, carrier=True):
        self.rx = self.tx = 0
        self.rx_step, self.tx_step, self.carrier = rx_step, tx_step, carrier

    def __call__(self, iface):
        assert iface == "end0"
        self.rx += self.rx_step
        self.tx += self.tx_step
        return self.rx, self.tx, self.carrier


def run_loop(monkeypatch, nic, rounds, counters=None, on_tick=None, set_up=None):
    """main() for `rounds` ticks of POLL seconds; returns the bounces, by tick.
    With `set_up`, the real bounce runs on it."""
    clock = [1000.0]
    ticks = iter(range(rounds - 1))
    bounces, handler = [], {}
    real_bounce = fc.bounce

    def bounce(iface, ioctl):
        bounces.append(round((clock[0] - 1000) / fc.POLL))
        if set_up:
            real_bounce(iface, ioctl)

    monkeypatch.setattr(fc, "kernel_ioctl", lambda iface: nic)
    monkeypatch.setattr(fc, "read_counters", counters or Counters())
    monkeypatch.setattr(fc, "bounce", bounce)
    if set_up:
        monkeypatch.setattr(fc, "set_up", set_up)
    monkeypatch.setattr(fc.signal, "signal", lambda sig, fn: handler.update({sig: fn}))
    monkeypatch.setattr(fc.time, "monotonic", lambda: clock[0])

    def sleep(seconds):
        assert seconds == fc.POLL
        tick = next(ticks, None)
        if tick is None:
            raise Stop
        clock[0] += seconds
        if on_tick:
            on_tick(tick + 1, handler)

    monkeypatch.setattr(fc.time, "sleep", sleep)
    with pytest.raises(Stop):
        fc.main([])
    return bounces


def log(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_loop_logs_only_changes(monkeypatch, capsys):
    run_loop(monkeypatch, FakeNic(), rounds=30)
    lines = log(capsys)
    assert len(lines) == 1
    assert lines[0]["iface"] == "end0" and lines[0]["off"] and lines[0]["set"] and lines[0]["partner"]


def test_loop_reconciles_every_interval(monkeypatch, capsys):
    def broken(_):
        raise OSError(95, "Operation not supported")
    # Ticks 0, 12 and 24 of 5 s: every 60 s.
    run_loop(monkeypatch, broken, rounds=25, counters=Counters(rx_step=0, tx_step=0))
    lines = log(capsys)
    assert len(lines) == 3 and all("not supported" in line["error"] for line in lines)


def test_loop_bounces_a_stalled_link_once_with_a_snapshot(monkeypatch, capsys, tmp_path):
    zoneinfo = tmp_path / "zoneinfo"
    zoneinfo.write_text(ZONEINFO)
    monkeypatch.setattr(fc, "ZONEINFO", str(zoneinfo))
    nic = FakeNic(autoneg=0, rx=0, tx=0, advertising=0)
    # RX flat from the start, TX rising: the stall is 30 s old at tick 6.
    bounces = run_loop(monkeypatch, nic, rounds=40, counters=Counters(rx_step=0))
    assert bounces == [6]
    lines = log(capsys)
    stall, done = lines[1], lines[2]
    assert stall["event"] == "rx-stall" and stall["bounce"] and stall["flat_s"] == 30
    assert stall["ethtool"] == STATS
    assert stall["dma_zone"]["DMA"]["free"] == 29211
    assert done == {"iface": "end0", "event": "bounced", "ok": True}
    # Still stalled after the bounce: said once, 30 s later, without a bounce.
    held = lines[3]
    assert held["event"] == "rx-stall" and not held["bounce"] and held["flat_s"] == 30
    assert len(lines) == 4
    # Flow control was read again SETTLE s after the bounce (no change, no line).
    assert nic.sets == 0


def test_loop_sets_pause_once_per_bounce(monkeypatch, capsys):
    # #2578: stmmac_open turns pause back on. The bounce sets it off before the
    # link negotiates; the SETTLE recheck finds it off and does not set it
    # again, which renegotiated the link a second time.
    nic = FakeNic(autoneg=0, rx=0, tx=0, advertising=0)

    def set_up(iface, up):
        if up:
            nic.pause, nic.advertising = [1, 1, 1], BOTH

    assert run_loop(monkeypatch, nic, rounds=40, counters=Counters(rx_step=0), set_up=set_up) == [6]
    assert nic.sets == 1 and fc.is_off(fc.read_state(nic))
    assert not any(line.get("set") for line in log(capsys))


def test_loop_bounces_again_after_the_limit(monkeypatch, capsys):
    bounces = run_loop(monkeypatch, FakeNic(autoneg=0, rx=0, tx=0, advertising=0), rounds=200,
                       counters=Counters(rx_step=0))
    assert bounces == [6, 6 + fc.BOUNCE_EVERY // fc.POLL]


def test_loop_leaves_a_busy_or_idle_link_alone(monkeypatch, capsys):
    nic = FakeNic(autoneg=0, rx=0, tx=0, advertising=0)
    assert run_loop(monkeypatch, nic, rounds=40) == []
    assert run_loop(monkeypatch, nic, rounds=40, counters=Counters(rx_step=0, tx_step=0)) == []
    assert run_loop(monkeypatch, nic, rounds=40, counters=Counters(rx_step=0, carrier=False)) == []
    assert not any("event" in line for line in log(capsys))


def test_loop_manual_bounce_under_the_same_limit(monkeypatch, capsys):
    def on_tick(tick, handler):
        if tick in (2, 4):
            handler[fc.signal.SIGUSR1](fc.signal.SIGUSR1, None)
    bounces = run_loop(monkeypatch, FakeNic(autoneg=0, rx=0, tx=0, advertising=0), rounds=10, on_tick=on_tick)
    assert bounces == [2]
    lines = log(capsys)
    assert [(line["event"], line.get("bounce", line.get("ok"))) for line in lines[1:]] == [
        ("manual", True), ("bounced", True), ("manual", False)]


def test_loop_logs_a_failed_bounce(monkeypatch, capsys):
    def fail(iface, ioctl):
        raise OSError(1, "Operation not permitted")
    monkeypatch.setattr(fc, "read_counters", Counters())
    monkeypatch.setattr(fc, "bounce", fail)
    stall = fc.RxStall()
    assert fc.watch("end0", FakeNic(), stall, 0.0, True)
    assert log(capsys)[-1] == {"iface": "end0", "event": "bounced", "ok": False,
                               "error": "[Errno 1] Operation not permitted"}
    assert not stall.allowed(fc.BOUNCE_EVERY - 1) and stall.allowed(fc.BOUNCE_EVERY)


ZONEINFO = """Node 0, zone      DMA
  per-node stats
      nr_inactive_anon 1200
      nr_free_pages 1
  pages free     29211
        boost    0
        min      1272
        low      2186
        high     3100
        spanned  1048576
        present  1048576
        managed  948691
        cma      16384
        protection: (0, 0, 28040, 28040)
      nr_free_pages 29211
  pagesets
    cpu: 0
              count: 12
              high:  42
Node 0, zone   Normal
  pages free     5000000
        min      6000
        low      9000
        high     12000
        managed  7000000
        protection: (0, 0, 0, 0)
Node 0, zone  Movable
  pages free     0
"""


def test_dma_zones_reads_only_the_dma_zones():
    assert fc.dma_zones(ZONEINFO) == {"DMA": {
        "free": 29211, "min": 1272, "low": 2186, "high": 3100, "managed": 948691, "protection": [0, 0, 28040, 28040],
    }}


def test_ethtool_stats_by_name():
    assert fc.ethtool_stats(FakeNic()) == STATS
    assert fc.ethtool_stats(FakeNic(stats={})) == {}


def test_snapshot_keeps_going_without_zoneinfo(monkeypatch, tmp_path):
    monkeypatch.setattr(fc, "ZONEINFO", str(tmp_path / "missing"))
    out = fc.snapshot(FakeNic())
    assert out["ethtool"] == STATS and "No such file" in out["dma_zone_error"]


def test_read_counters(monkeypatch, tmp_path):
    dev = tmp_path / "end0"
    (dev / "statistics").mkdir(parents=True)
    (dev / "statistics" / "rx_packets").write_text("12\n")
    (dev / "statistics" / "tx_packets").write_text("34\n")
    monkeypatch.setattr(fc, "SYS_NET", str(tmp_path))
    # No readable carrier: the link is down.
    assert fc.read_counters("end0") == (12, 34, False)
    (dev / "carrier").write_text("1\n")
    assert fc.read_counters("end0") == (12, 34, True)


def test_set_up_keeps_the_other_flags(monkeypatch):
    flags = {"end0": 0x1043}  # UP, BROADCAST, RUNNING, MULTICAST
    calls = []

    def fake_ioctl(fd, req, ifr):
        assert len(ifr) == fc.IFREQ_SIZE
        name, value = struct.unpack_from("16sH", ifr)
        name = name.rstrip(b"\0").decode()
        calls.append(req)
        if req == fc.SIOCSIFFLAGS:
            flags[name] = value
        return struct.pack("16sH", name.encode(), flags[name]).ljust(fc.IFREQ_SIZE, b"\0")

    monkeypatch.setattr(fc.fcntl, "ioctl", fake_ioctl)
    fc.set_up("end0", False)
    assert flags["end0"] == 0x1042
    fc.set_up("end0", True)
    assert flags["end0"] == 0x1043
    assert calls == [fc.SIOCGIFFLAGS, fc.SIOCSIFFLAGS] * 2


def test_bounce_brings_the_link_up_even_when_down_fails(monkeypatch):
    calls = []

    def set_up(iface, up):
        calls.append(up)
        if not up:
            raise OSError(1, "Operation not permitted")

    monkeypatch.setattr(fc, "set_up", set_up)
    nic = FakeNic()
    with pytest.raises(OSError):
        fc.bounce("end0", nic)
    assert calls == [False, True] and nic.sets == 0


def test_bounce_turns_pause_off_after_up_before_the_link_negotiates(monkeypatch):
    # #2578: set while down, stmmac_open would turn it back on.
    calls = []
    nic = FakeNic(autoneg=0, rx=0, tx=0, advertising=0)

    def set_up(iface, up):
        calls.append("up" if up else "down")
        if up:
            nic.pause, nic.advertising = [1, 1, 1], BOTH

    def ioctl(data):
        if struct.unpack_from("=I", data)[0] == fc.ETHTOOL_SPAUSEPARAM:
            calls.append("pause off")
        return nic(data)

    monkeypatch.setattr(fc, "set_up", set_up)
    fc.bounce("end0", ioctl)
    assert calls == ["down", "up", "pause off"]
    assert fc.is_off(fc.read_state(nic))


def test_bounce_leaves_pause_alone_when_it_stays_off(monkeypatch):
    monkeypatch.setattr(fc, "set_up", lambda iface, up: None)
    nic = FakeNic(autoneg=0, rx=0, tx=0, advertising=0)
    fc.bounce("end0", nic)
    assert nic.sets == 0


def test_check_mode(monkeypatch):
    nic = FakeNic()
    monkeypatch.setattr(fc, "kernel_ioctl", lambda iface: nic)
    assert fc.main(["--check"]) == 1
    fc.turn_off(nic)
    assert fc.main(["--check"]) == 0
