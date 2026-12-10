"""Unit tests for infrastructure/nic-flow-control/flow_control.py: the ethtool
structs and the reconcile rule. A fake NIC replaces the ioctl."""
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


class FakeNic:
    """The kernel side of the three ethtool commands, as phylink answers them."""

    def __init__(self, autoneg=1, rx=1, tx=1, advertising=BOTH, partner=BOTH, refuse=False):
        self.pause = [autoneg, rx, tx]
        self.advertising = advertising
        self.partner = partner
        self.refuse = refuse
        self.sets = 0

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


def run_loop(monkeypatch, nic, rounds):
    monkeypatch.setattr(fc, "kernel_ioctl", lambda iface: nic)
    calls = iter(range(rounds - 1))

    def sleep(_):
        if next(calls, None) is None:
            raise Stop

    monkeypatch.setattr(fc.time, "sleep", sleep)
    with pytest.raises(Stop):
        fc.main([])


def test_loop_logs_only_changes(monkeypatch, capsys):
    run_loop(monkeypatch, FakeNic(), rounds=3)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(lines) == 1
    assert lines[0]["iface"] == "end0" and lines[0]["off"] and lines[0]["set"] and lines[0]["partner"]


def test_loop_logs_errors_and_keeps_going(monkeypatch, capsys):
    def broken(_):
        raise OSError(95, "Operation not supported")

    run_loop(monkeypatch, broken, rounds=2)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(lines) == 2 and all("not supported" in line["error"] for line in lines)


def test_check_mode(monkeypatch):
    nic = FakeNic()
    monkeypatch.setattr(fc, "kernel_ioctl", lambda iface: nic)
    assert fc.main(["--check"]) == 1
    fc.turn_off(nic)
    assert fc.main(["--check"]) == 0
