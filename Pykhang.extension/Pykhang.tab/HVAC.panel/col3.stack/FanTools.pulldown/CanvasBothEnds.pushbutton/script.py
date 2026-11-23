# -*- coding: utf-8 -*-
"""Attach the selected Canvas family to both open ports of an existing Fan."""
__title__ = "Tạo Canvas 2 đầu"
__doc__ = "Chọn Canvas rồi gắn một cổ bạt vào mỗi cổng HVAC đang mở của Fan đã đặt."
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
    fan_placement_runner.run_dual_canvas_command()
