# -*- coding: utf-8 -*-
"""
FAN - Đặt Quạt lên ống gió & Tự động gắn Canvas 2 đầu.
Pykhang Extension - HVAC Toolset.
"""
__title__ = "Đặt Fan lên ống"
__doc__ = "Đặt Quạt lên ống gió và tự động gắn Canvas 2 đầu (Tùy chọn: Đồng tâm / Bằng đỉnh / Bằng đáy)."
__author__ = "Pykhang"

import os
import sys

_current_dir = os.path.dirname(__file__)
_ext_dir = os.path.abspath(os.path.join(_current_dir, "..", "..", "..", "..", ".."))
_lib_dir = os.path.join(_ext_dir, "lib")
if _lib_dir not in sys.path:
    sys.path.insert(0, _lib_dir)

import fan_placement_runner

if __name__ == "__main__":
    fan_placement_runner.run_fan_command()
