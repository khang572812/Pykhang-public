# -*- coding: utf-8 -*-
__title__ = "Elbow 90 Left"
__doc__ = "Tạo đoạn ống 300 mm rẽ trái (90 độ) từ Connector đã chọn và nối Elbow. Trái/phải: nhìn từ trên xuống, đi theo chiều ra khỏi đầu hở."
__author__ = "Pykhang"

from pyrevit import revit, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
import turn_runner

logger = script.get_logger()

try:
    turn_runner.run_turn(revit.uidoc, "left", 90.0, "Elbow 90 Left")
except OperationCanceledException:
    pass  # người dùng bấm Esc
except Exception as ex:
    logger.error("Elbow 90 Left lỗi: {}".format(ex))
    forms.alert(str(ex), title="Elbow 90 Left")
