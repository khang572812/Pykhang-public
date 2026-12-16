# -*- coding: utf-8 -*-
"""Gán Mark của thiết bị (Quạt/AHU) vào tham số 10_EQ Name trên tuyến ống gió kết nối."""
__title__ = "Gán tên thiết bị"
__doc__ = "Gán Mark của quạt hoặc AHU đã chọn vào tham số 10_EQ Name trên toàn bộ tuyến ống gió nối với thiết bị."
__author__ = "Pykhang"

import os
import sys

_current_dir = os.path.dirname(__file__)
_ext_dir = os.path.abspath(os.path.join(_current_dir, "..", "..", "..", "..", ".."))
_lib_dir = os.path.join(_ext_dir, "lib")
if _lib_dir not in sys.path:
    sys.path.insert(0, _lib_dir)

import duct_equipment_name_tx

if __name__ == "__main__":
    duct_equipment_name_tx.run_command()
