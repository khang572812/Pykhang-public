# -*- coding: utf-8 -*-
"""
TransitionFitting - Kết nối Côn Thu / Măng Sông trực tiếp
=========================================================
Chọn liên tiếp 2 đối tượng MEP (MEPCurve hoặc FamilyInstance có MEPModel)
để nối Côn thu / Măng xông trực tiếp tại vị trí hiện tại, không mở hộp thoại UI.
Nhấn ESC ở bất kỳ bước chọn nào để kết thúc lệnh.
"""
__title__ = 'Transition\nFitting'
__author__ = 'PyKhang'

import traceback
from pyrevit import revit, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ObjectType

import conn_utils
import pick_loop
import hvac_connection_revit
from hvac_connection_revit import ConnectionError, get_closest_connector
import hvac_transition_runner

logger = script.get_logger()
uidoc = revit.uidoc
doc = revit.doc

MepSelectionFilter = MEPElementFilter = conn_utils.MepSelectionFilter


def pick_mep_element(prompt_msg, sel_filter):
    ref = uidoc.Selection.PickObject(ObjectType.PointOnElement, sel_filter, prompt_msg)
    return doc.GetElement(ref.ElementId), getattr(ref, "GlobalPoint", None)


def _pick_open_end(prompt_msg, sel_filter):
    elem, pt = pick_mep_element(prompt_msg, sel_filter)
    if elem is None:
        return None, None
    conn = get_closest_connector(elem, pt, open_only=True) if pt is not None else None
    if pt is not None and conn is None:
        return elem, False
    return elem, conn


def pick_transition_pair(sel_filter):
    while True:
        elem1, conn1 = _pick_open_end(
            "Bước 1: Chọn ống hoặc phụ kiện/thiết bị thứ 1 (Nhấn ESC để thoát)",
            sel_filter,
        )
        if elem1 is None:
            return None
        if conn1 is False:
            forms.alert("Đối tượng thứ 1 không còn đầu hở (Open Connector) để kết nối.", title="Cảnh báo")
            continue

        elem2, conn2 = _pick_open_end(
            "Bước 2: Chọn ống hoặc phụ kiện/thiết bị thứ 2 (Nhấn ESC để thoát)",
            sel_filter,
        )
        if elem2 is None:
            return None
        if hvac_connection_revit.get_id_val(elem1) == hvac_connection_revit.get_id_val(elem2):
            forms.alert("Vui lòng chọn 2 đối tượng khác nhau.", title="Cảnh báo")
            continue
        if conn2 is False:
            forms.alert("Đối tượng thứ 2 không còn đầu hở (Open Connector) để kết nối.", title="Cảnh báo")
            continue

        return elem1, elem2, conn1, conn2


def connect_pair(picked):
    elem1, elem2, conn1, conn2 = picked
    try:
        hvac_connection_revit.run_verified_transaction_group(
            doc,
            "PyKhang: Transition Fitting",
            "Create Transition / Union",
            lambda: hvac_transition_runner.execute_transition_connection(
                doc,
                elem1,
                elem2,
                conn1=conn1,
                conn2=conn2,
                use_union_for_same_size=True,
            ),
            verify_fn=lambda res: hvac_transition_runner.verify_transition_connection(doc, res),
        )
    except ConnectionError as ce:
        forms.alert("Không thể kết nối Transition:\n{}".format(ce), title="Cảnh báo")
    except Exception as ex:
        logger.error("TransitionFitting unexpected error: {}\n{}".format(ex, traceback.format_exc()))
        forms.alert("Lỗi không mong đợi khi tạo Transition:\n{}".format(ex), title="Lỗi hệ thống")


def main():
    if uidoc is None or doc is None:
        return
    sel_filter = MepSelectionFilter()
    pick_loop.run_until_cancel(
        lambda: pick_transition_pair(sel_filter),
        connect_pair,
        OperationCanceledException,
    )


if __name__ == '__main__':
    main()
