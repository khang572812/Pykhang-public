# -*- coding: utf-8 -*-
"""
Smart Connect (Tự động kết nối ống nhánh vào ống chính - Tạo Tap/Takeoff)
- Click chọn ống chính 1 lần.
- Click liên tục các ống nhánh để kết nối.
- Ống nhánh lệch cao độ: tự động tạo Co 90 độ quay lên/xuống rồi mới Tap.
- Nhấn phím ESC để thoát lệnh.
"""
__title__ = "Tap\nConnect"
__doc__ = ("Nối ống nhánh vào ống chính dạng Tap/Takeoff. Chọn ống chính 1 lần, "
           "sau đó click liên tục các ống nhánh. Ống nhánh lệch cao độ sẽ tự "
           "động tạo Co 90 do quay lên/xuống. Nhấn ESC để kết thúc.")
__author__ = "Pykhang"

from pyrevit import revit

import plb_bridge
import tap_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "Tap Connect",
        "tapconnect_Button",
        tap_runner.run_tap_connect,
        revit.uidoc
    )
