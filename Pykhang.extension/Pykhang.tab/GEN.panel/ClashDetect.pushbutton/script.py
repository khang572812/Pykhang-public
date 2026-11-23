# -*- coding: utf-8 -*-
"""
Công cụ quét và phân tích va chạm mô hình MEP.
Pykhang Extension - Clash Detection & Resolution.
"""
__title__ = "Clash\nDetect"
__doc__ = "Quét và phân tích va chạm mô hình MEP, gợi ý giải pháp né va chạm thông minh."
__author__ = "Pykhang"

import csv
import io
import os
import clr

clr.AddReference("System")
from System.Collections.Generic import List
from System.Collections.ObjectModel import ObservableCollection
import System.Windows

from pyrevit import DB, revit, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe
from Autodesk.Revit.DB.Mechanical import Duct
from Autodesk.Revit.DB.Electrical import CableTray
from unit_converter import mm_to_feet

logger = script.get_logger()
uidoc = revit.uidoc
doc = revit.doc

XAML_FILE = os.path.join(os.path.dirname(__file__), "ClashDetect.xaml")

PRIORITY_STYLES = {
    "CRITICAL": ("#FDE8E8", "#F8B4B4", "#B91C1C"),
    "HIGH": ("#FEF3C7", "#FCD34D", "#B45309"),
    "MEDIUM": ("#DBEAFE", "#93C5FD", "#1D4ED8"),
    "LOW": ("#F3F4F6", "#D1D5DB", "#374151"),
}

STRUCT_CATEGORIES = set([
    int(DB.BuiltInCategory.OST_Floors),
    int(DB.BuiltInCategory.OST_StructuralFraming),
    int(DB.BuiltInCategory.OST_StructuralColumns),
    int(DB.BuiltInCategory.OST_StructuralFoundation),
    int(DB.BuiltInCategory.OST_Walls),
]) if hasattr(DB, "BuiltInCategory") else set()


class ClashItem(object):
    """Mô hình một dòng va chạm binding lên DataGrid ClashDetect.xaml."""

    def __init__(self, clash_id, priority, elem_a_desc, elem_b_desc, elem_a_level,
                 recommendation, elem_a_id=None, elem_b_id=None, bbox=None):
        self.clash_id = clash_id
        self.priority = priority
        bg, border, fg = PRIORITY_STYLES.get(priority, PRIORITY_STYLES["LOW"])
        self.priority_bg = bg
        self.priority_border = border
        self.priority_fg = fg
        self.elem_a_desc = elem_a_desc
        self.elem_b_desc = elem_b_desc
        self.elem_a_level = elem_a_level
        self.recommendation = recommendation
        self.elem_a_id = elem_a_id
        self.elem_b_id = elem_b_id
        self.bbox = bbox


def classify_clash_priority(kind_a, kind_b):
    """Phân loại mức độ ưu tiên & gợi ý xử lý cho cặp đối tượng va chạm."""
    kinds = sorted([kind_a, kind_b])
    if "STRUCT" in kinds:
        return "CRITICAL", u"Cần mở lỗ kỹ thuật (Opening) hoặc đổi cao độ tuyến MEP né kết cấu."
    if kinds == ["DUCT", "DUCT"] or ("DUCT" in kinds and ("PIPE" in kinds or "TRAY" in kinds)):
        return "HIGH", u"Ưu tiên ống gió; điều chỉnh cao độ tuyến ống nước/máng cáp tối thiểu D+50mm."
    if "PIPE" in kinds or "TRAY" in kinds:
        return "MEDIUM", u"Bố trí tránh tuyến (Offset / Rolling Offset 45°) tại điểm giao cắt."
    return "LOW", u"Kiểm tra lại dung sai phụ kiện hoặc khoảng hở thi công."


def bboxes_intersect(box_a, box_b, tol_ft=0.0):
    """Kiểm tra hai BoundingBox có giao nhau trong không gian 3D hay không."""
    if box_a is None or box_b is None:
        return False
    return (
        box_a.Max.X > box_b.Min.X + tol_ft and box_a.Min.X < box_b.Max.X - tol_ft
        and box_a.Max.Y > box_b.Min.Y + tol_ft and box_a.Min.Y < box_b.Max.Y - tol_ft
        and box_a.Max.Z > box_b.Min.Z + tol_ft and box_a.Min.Z < box_b.Max.Z - tol_ft
    )


def filter_clash_items(items, priority_filter="Tất cả", search_text=""):
    """Lọc danh sách va chạm theo mức độ ưu tiên và từ khóa tìm kiếm."""
    prio = (priority_filter or "").strip().upper()
    if prio in ("", u"TẤT CẢ", "TAT CA", "ALL"):
        prio = ""
    query = (search_text or "").strip().lower()
    result = []
    for item in items:
        if prio and item.priority.upper() != prio:
            continue
        if query:
            haystack = u" ".join([
                item.clash_id,
                item.priority,
                item.elem_a_desc,
                item.elem_b_desc,
                item.elem_a_level,
                item.recommendation,
            ]).lower()
            if query not in haystack:
                continue
        result.append(item)
    return result


def compute_clash_kpis(items):
    """Tính các chỉ số KPI tổng quan từ danh sách va chạm."""
    crit = 0
    high = 0
    med_low = 0
    for item in items:
        p = item.priority.upper()
        if p == "CRITICAL":
            crit += 1
        elif p == "HIGH":
            high += 1
        else:
            med_low += 1
    return {
        "total": len(items),
        "critical": crit,
        "high": high,
        "med_low": med_low,
    }


def _elem_id_val(eid):
    if eid is None:
        return -1
    if hasattr(eid, "Value"):
        return int(eid.Value)
    return int(eid.IntegerValue)


def _are_connected(elem_a, elem_b):
    cm = getattr(elem_a, "ConnectorManager", None)
    if cm is None:
        return False
    id_b = _elem_id_val(elem_b.Id)
    for c in cm.Connectors:
        if not getattr(c, "IsConnected", False):
            continue
        for ref in c.AllRefs:
            owner = getattr(ref, "Owner", None)
            if owner is not None and _elem_id_val(owner.Id) == id_b:
                return True
    return False


def _element_kind(elem):
    if isinstance(elem, Pipe):
        return "PIPE"
    if isinstance(elem, Duct):
        return "DUCT"
    if isinstance(elem, CableTray):
        return "TRAY"
    cat = getattr(elem, "Category", None)
    if cat is not None and _elem_id_val(cat.Id) in STRUCT_CATEGORIES:
        return "STRUCT"
    return "MEP"


def _describe_element(elem):
    cat_name = elem.Category.Name if getattr(elem, "Category", None) else type(elem).__name__
    elem_name = getattr(elem, "Name", "") or ""
    if elem_name:
        return u"{} - {} (ID {})".format(cat_name, elem_name, _elem_id_val(elem.Id))
    return u"{} (ID {})".format(cat_name, _elem_id_val(elem.Id))


def _element_level_name(revit_doc, elem):
    lvl_id = getattr(elem, "ReferenceLevel", None)
    if lvl_id is not None:
        return lvl_id.Name
    lid = getattr(elem, "LevelId", None)
    if lid is not None and lid != DB.ElementId.InvalidElementId:
        lvl = revit_doc.GetElement(lid)
        if lvl is not None:
            return lvl.Name
    return u"Không rõ"


def _merge_boxes(box_a, box_b, pad_ft):
    min_pt = DB.XYZ(
        min(box_a.Min.X, box_b.Min.X) - pad_ft,
        min(box_a.Min.Y, box_b.Min.Y) - pad_ft,
        min(box_a.Min.Z, box_b.Min.Z) - pad_ft,
    )
    max_pt = DB.XYZ(
        max(box_a.Max.X, box_b.Max.X) + pad_ft,
        max(box_a.Max.Y, box_b.Max.Y) + pad_ft,
        max(box_a.Max.Z, box_b.Max.Z) + pad_ft,
    )
    merged = DB.BoundingBoxXYZ()
    merged.Min = min_pt
    merged.Max = max_pt
    return merged


class ClashDetectWindow(forms.WPFWindow):
    def __init__(self):
        forms.WPFWindow.__init__(self, XAML_FILE)
        self._all_clashes = []

        self.header_bar = self.FindName("HeaderBar")
        self.btn_min = self.FindName("btnMin")
        self.btn_close = self.FindName("btnClose")
        self.btn_cancel = self.FindName("btnCancel")
        self.btn_scan = self.FindName("btnScan")
        self.btn_zoom = self.FindName("btnZoom")
        self.btn_box = self.FindName("btnSectionBox")
        self.btn_export = self.FindName("btnExport")

        self.chk_pipes = self.FindName("chkPipes")
        self.chk_ducts = self.FindName("chkDucts")
        self.chk_tray = self.FindName("chkTray")
        self.chk_struct = self.FindName("chkStruct")

        self.dg_clashes = self.FindName("dgClashes")
        self.cb_scope = self.FindName("cbScope")
        self.cb_priority = self.FindName("cbFilterPriority")
        self.txt_search = self.FindName("txtSearch")
        self.txt_status = self.FindName("txtStatus")

        self.txt_total = self.FindName("txtTotalCount")
        self.txt_crit = self.FindName("txtCritCount")
        self.txt_high = self.FindName("txtHighCount")
        self.txt_med_low = self.FindName("txtMedLowCount")

        if self.header_bar:
            self.header_bar.MouseLeftButtonDown += self.on_drag_window
        if self.btn_min:
            self.btn_min.Click += self.on_minimize
        if self.btn_close:
            self.btn_close.Click += self.on_close
        if self.btn_cancel:
            self.btn_cancel.Click += self.on_close
        if self.btn_scan:
            self.btn_scan.Click += self.on_scan
        if self.btn_zoom:
            self.btn_zoom.Click += self.on_zoom
        if self.btn_box:
            self.btn_box.Click += self.on_section_box
        if self.btn_export:
            self.btn_export.Click += self.on_export
        if self.cb_priority:
            self.cb_priority.SelectionChanged += self.on_filter_changed
        if self.txt_search:
            self.txt_search.TextChanged += self.on_filter_changed

    def on_drag_window(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def on_minimize(self, sender, args):
        try:
            self.WindowState = System.Windows.WindowState.Minimized
        except Exception:
            pass

    def on_close(self, sender, args):
        self.Close()

    def _selected_priority_text(self):
        if not self.cb_priority or self.cb_priority.SelectedItem is None:
            return u"Tất cả"
        item = self.cb_priority.SelectedItem
        return getattr(item, "Content", str(item)) or u"Tất cả"

    def _refresh_view(self):
        search = self.txt_search.Text if self.txt_search else ""
        filtered = filter_clash_items(self._all_clashes, self._selected_priority_text(), search)
        if self.dg_clashes:
            col = ObservableCollection[object]()
            for row in filtered:
                col.Add(row)
            self.dg_clashes.ItemsSource = col

        kpis = compute_clash_kpis(filtered)
        if self.txt_total:
            self.txt_total.Text = str(kpis["total"])
        if self.txt_crit:
            self.txt_crit.Text = str(kpis["critical"])
        if self.txt_high:
            self.txt_high.Text = str(kpis["high"])
        if self.txt_med_low:
            self.txt_med_low.Text = str(kpis["med_low"])

    def on_filter_changed(self, sender, args):
        self._refresh_view()

    def _collect_scope_elements(self):
        scope_idx = self.cb_scope.SelectedIndex if self.cb_scope else 0
        if scope_idx == 2:
            sel_ids = list(uidoc.Selection.GetElementIds())
            elems = [doc.GetElement(eid) for eid in sel_ids]
            elems = [e for e in elems if e is not None]
        elif scope_idx == 1:
            elems = list(DB.FilteredElementCollector(doc).WhereElementIsNotElementType().ToElements())
        else:
            view_id = doc.ActiveView.Id if doc.ActiveView else DB.ElementId.InvalidElementId
            if view_id != DB.ElementId.InvalidElementId:
                elems = list(DB.FilteredElementCollector(doc, view_id).WhereElementIsNotElementType().ToElements())
            else:
                elems = list(DB.FilteredElementCollector(doc).WhereElementIsNotElementType().ToElements())

        use_pipes = bool(self.chk_pipes and self.chk_pipes.IsChecked)
        use_ducts = bool(self.chk_ducts and self.chk_ducts.IsChecked)
        use_tray = bool(self.chk_tray and self.chk_tray.IsChecked)
        use_struct = bool(self.chk_struct and self.chk_struct.IsChecked)

        mep_elems = []
        struct_elems = []
        for elem in elems:
            kind = _element_kind(elem)
            if kind == "PIPE" and use_pipes:
                mep_elems.append((elem, kind))
            elif kind == "DUCT" and use_ducts:
                mep_elems.append((elem, kind))
            elif kind == "TRAY" and use_tray:
                mep_elems.append((elem, kind))
            elif kind == "STRUCT" and use_struct:
                struct_elems.append((elem, kind))
        return mep_elems, struct_elems

    def on_scan(self, sender, args):
        if self.txt_status:
            self.txt_status.Text = u"Đang quét va chạm..."
        mep_elems, struct_elems = self._collect_scope_elements()
        if not mep_elems:
            self._all_clashes = []
            self._refresh_view()
            if self.txt_status:
                self.txt_status.Text = u"Không có đối tượng MEP nào trong phạm vi đã chọn."
            return

        mep_entries = []
        for elem, kind in mep_elems:
            box = elem.get_BoundingBox(None)
            if box is not None:
                mep_entries.append((elem, kind, box))

        struct_entries = []
        for elem, kind in struct_elems:
            box = elem.get_BoundingBox(None)
            if box is not None:
                struct_entries.append((elem, kind, box))

        clashes = []
        seen_pairs = set()
        tol_ft = mm_to_feet(1.0)
        pad_ft = mm_to_feet(500.0)

        def _try_pair(e_a, k_a, b_a, e_b, k_b, b_b):
            id_a = _elem_id_val(e_a.Id)
            id_b = _elem_id_val(e_b.Id)
            if id_a == id_b:
                return
            key = (min(id_a, id_b), max(id_a, id_b))
            if key in seen_pairs:
                return
            if not bboxes_intersect(b_a, b_b, tol_ft=tol_ft):
                return
            if k_b != "STRUCT" and _are_connected(e_a, e_b):
                return
            try:
                exact_filter = DB.ElementIntersectsElementFilter(e_a)
                if not exact_filter.PassesFilter(e_b):
                    return
            except Exception:
                pass
            seen_pairs.add(key)
            prio, rec = classify_clash_priority(k_a, k_b)
            cid = "CL-{:03d}".format(len(clashes) + 1)
            clashes.append(ClashItem(
                clash_id=cid,
                priority=prio,
                elem_a_desc=_describe_element(e_a),
                elem_b_desc=_describe_element(e_b),
                elem_a_level=_element_level_name(doc, e_a),
                recommendation=rec,
                elem_a_id=e_a.Id,
                elem_b_id=e_b.Id,
                bbox=_merge_boxes(b_a, b_b, pad_ft),
            ))

        n_mep = len(mep_entries)
        for i in range(n_mep):
            e_a, k_a, b_a = mep_entries[i]
            for j in range(i + 1, n_mep):
                e_b, k_b, b_b = mep_entries[j]
                _try_pair(e_a, k_a, b_a, e_b, k_b, b_b)
            for e_s, k_s, b_s in struct_entries:
                _try_pair(e_a, k_a, b_a, e_s, k_s, b_s)

        self._all_clashes = clashes
        self._refresh_view()
        if self.txt_status:
            self.txt_status.Text = u"Quét hoàn tất: phát hiện {} va chạm.".format(len(clashes))

    def _selected_clash(self):
        if not self.dg_clashes:
            return None
        return self.dg_clashes.SelectedItem

    def on_zoom(self, sender, args):
        item = self._selected_clash()
        if item is None or item.elem_a_id is None or item.elem_b_id is None:
            forms.alert(u"Vui lòng chọn một dòng va chạm trong bảng.", title="Clash Detect")
            return
        ids = List[DB.ElementId]([item.elem_a_id, item.elem_b_id])
        uidoc.Selection.SetElementIds(ids)
        uidoc.ShowElements(ids)

    def _get_or_activate_3d_view(self):
        if isinstance(doc.ActiveView, DB.View3D) and not doc.ActiveView.IsTemplate:
            return doc.ActiveView
        views = [
            v for v in DB.FilteredElementCollector(doc).OfClass(DB.View3D).ToElements()
            if not v.IsTemplate
        ]
        if views:
            views.sort(key=lambda v: 0 if "{3D}" in v.Name else 1)
            return views[0]
        return None

    def on_section_box(self, sender, args):
        item = self._selected_clash()
        if item is None or item.bbox is None:
            forms.alert(u"Vui lòng chọn một dòng va chạm trong bảng.", title="Clash Detect")
            return
        view3d = self._get_or_activate_3d_view()
        if view3d is None:
            forms.alert(u"Không tìm thấy View 3D hợp lệ để cô lập va chạm.", title="Clash Detect")
            return
        tx = DB.Transaction(doc, "[GEN] Clash 3D Section Box")
        try:
            if hasattr(DB, "TransactionStatus"):
                if tx.Start() != DB.TransactionStatus.Started:
                    raise Exception(u"Không thể bắt đầu giao dịch Section Box.")
            else:
                tx.Start()
            view3d.IsSectionBoxActive = True
            view3d.SetSectionBox(item.bbox)
            commit_status = tx.Commit()
            if hasattr(DB, "TransactionStatus") and commit_status is not None and commit_status != DB.TransactionStatus.Committed:
                raise Exception(u"Giao dịch Section Box không được xác nhận ({}).".format(commit_status))
        except Exception as ex:
            if hasattr(tx, "GetStatus") and hasattr(DB, "TransactionStatus") and tx.GetStatus() == DB.TransactionStatus.Started:
                tx.RollBack()
            forms.alert(u"Lỗi đặt Section Box 3D: {}".format(ex), title="Clash Detect")
            return
        uidoc.ActiveView = view3d
        ids = List[DB.ElementId]([item.elem_a_id, item.elem_b_id])
        uidoc.Selection.SetElementIds(ids)
        uidoc.ShowElements(ids)

    def on_export(self, sender, args):
        if not self._all_clashes:
            forms.alert(u"Chưa có dữ liệu va chạm để xuất CSV.", title="Clash Detect")
            return
        out_path = forms.save_file(file_ext="csv", default_name="pykhang_clash_report.csv")
        if not out_path:
            return
        search = self.txt_search.Text if self.txt_search else ""
        rows = filter_clash_items(self._all_clashes, self._selected_priority_text(), search)
        with io.open(out_path, "w", encoding="utf-8-sig", newline="") as fp:
            writer = csv.writer(fp)
            writer.writerow(["ID", "Priority", "Element A", "Element B", "Level", "Recommendation"])
            for item in rows:
                writer.writerow([
                    item.clash_id,
                    item.priority,
                    item.elem_a_desc,
                    item.elem_b_desc,
                    item.elem_a_level,
                    item.recommendation,
                ])
        if self.txt_status:
            self.txt_status.Text = u"Đã xuất {} dòng ra {}".format(len(rows), out_path)


def main():
    try:
        win = ClashDetectWindow()
        win.ShowDialog()
    except OperationCanceledException:
        pass
    except Exception as ex:
        logger.error("Lỗi khởi tạo ClashDetect: {}".format(ex))
        forms.alert(str(ex), title="Clash Detect")


if __name__ == "__main__":
    main()
