"""The solar bridge's recovery rules hold (#3037).

esphome/lib/recovery.h decides when the board reboots itself; the build
copies it into the patched inverter component. Its C++ test runs here on
the host compiler.
"""
from __future__ import annotations

import shutil
import subprocess

from conftest import REPO

LIB = REPO / "esphome" / "lib"


def test_recovery_rules(tmp_path):
    cxx = shutil.which("c++")
    assert cxx, "c++ is missing"
    binary = tmp_path / "recovery_test"
    subprocess.run([cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-I", str(LIB),
                    str(LIB / "recovery_test.cpp"), "-o", str(binary)], check=True)
    r = subprocess.run([str(binary)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout == "ok\n"
