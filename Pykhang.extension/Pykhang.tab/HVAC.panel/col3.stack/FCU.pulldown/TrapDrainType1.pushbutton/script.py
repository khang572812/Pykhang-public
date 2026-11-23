# -*- coding: utf-8 -*-
"""
[PYKHANG] Trap Drain Type 1 - Bẫy nước ngưng kiểu Inverted U.
Pykhang Extension - HVAC Toolset.
"""
__title__ = "Trap Drain\nType 1"
__doc__ = "Tự động tạo bẫy nước ngưng kiểu 1 (Inverted U-Trap) cho FCU / AHU."
__author__ = "Pykhang"

import os
import sys

_current_dir = os.path.dirname(__file__)
_ext_dir = os.path.abspath(os.path.join(_current_dir, "..", "..", "..", "..", ".."))
_lib_dir = os.path.join(_ext_dir, "lib")
if _lib_dir not in sys.path:
    sys.path.insert(0, _lib_dir)

import trap_drain_runner

if __name__ == "__main__":
    trap_drain_runner.run_trap_drain(initial_type=1)
