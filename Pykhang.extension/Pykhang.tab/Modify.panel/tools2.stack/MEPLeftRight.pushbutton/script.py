# -*- coding: utf-8 -*-
"""MEP Left-Right: bypass/giật cấp theo phương ngang (trái/phải trên mặt bằng).

Dùng chung engine và hộp thoại với MEP Bypass (DuctBypass.pushbutton/script.py),
chỉ đổi hướng offset từ trục Z sang phương ngang vuông góc với ống.
"""
import imp
import os

from Autodesk.Revit.Exceptions import OperationCanceledException
from pyrevit import forms, script

_ENGINE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "DuctBypass.pushbutton", "script.py")
bypass = imp.load_source("pykhang_mep_bypass_engine", _ENGINE)

if __name__ == "__main__":
    try:
        bypass.main(plane="horizontal")
    except OperationCanceledException:
        pass  # Người dùng bấm Esc khi chọn ống/máng
    except bypass.BypassError as ex:
        forms.alert(str(ex), title="MEP Left-Right")
    except Exception as ex:
        script.get_logger().error("MEP Left-Right lỗi: {}".format(ex))
