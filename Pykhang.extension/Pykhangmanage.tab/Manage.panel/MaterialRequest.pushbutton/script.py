# -*- coding: utf-8 -*-
from __future__ import unicode_literals

__title__ = "Xuất phiếu\nvật tư"
__doc__ = "Xuất phiếu yêu cầu cung cấp vật tư MEP độc lập theo biểu mẫu chuẩn Excel, liên kết công thức từ sheet dữ liệu mô hình."
__author__ = "Pykhang"
__persistentengine__ = True

import datetime
import os
import re
import sys
import time

from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from System import Int64
from System.Windows import Visibility, SystemParameters
from Microsoft.Win32 import SaveFileDialog

import quick_takeoff as qto
import settings_manager
import material_request_export as mre
import material_request_config as mrc
import water_material_rules
import mep_setting_access
from unit_converter import feet_to_mm

XAML = os.path.join(os.path.dirname(__file__), "MaterialRequest.xaml")
logger = script.get_logger()

SYSTEM_KEYS = [
    ("chiller", "1. Hệ thống Chiller (Mẫu: material_request_chiller.xlsx)", "CHW"),
    ("water_supply", "2. Hệ thống Cấp nước (Mẫu: material_request_plumbing.xlsx)", "PW"),
    ("drainage", "3. Hệ thống Thoát nước (Mẫu: material_request_plumbing.xlsx)", "PD"),
    ("fire_protection", "4. Hệ thống Chữa cháy (Mẫu: material_request_fire_protection.xlsx)", "FP")
]


class MaterialRequestWindow(forms.WPFWindow):
    def __init__(self, doc, levels, boxes, selected_count):
        forms.WPFWindow.__init__(self, XAML)
        try:
            import pk_styles
            pk_styles.apply(self)
        except Exception:
            pass
        self.doc = doc
        self.project_config = water_material_rules.read_project(doc)
        self._system_inputs = {}
        self._active_system = None
        self.levels = levels
        self.boxes = boxes
        self.selected_count = selected_count
        self.model_key = doc.ProjectInformation.UniqueId if hasattr(doc, "ProjectInformation") and doc.ProjectInformation else "PykhangModel"
        self.options = None
        self.header_info = None
        self.system_key = "chiller"

        self.MaxHeight = max(500, SystemParameters.WorkArea.Height - 30)
        self.MaxWidth = max(680, SystemParameters.WorkArea.Width - 30)

        # Control references
        self.header_bar = self.FindName("HeaderBar")
        self.btn_close = self.FindName("btnClose")
        self.cb_system_tpl = self.FindName("cbSystemTemplate")
        self.cb_scope = self.FindName("cbScope")
        self.pnl_levels = self.FindName("pnlLevels")
        self.lst_levels = self.FindName("lstLevels")
        self.pnl_scope_box = self.FindName("pnlScopeBox")
        self.cb_scope_box = self.FindName("cbScopeBox")
        self.txt_selection_info = self.FindName("txtSelectionInfo")
        self.cb_system_mode = self.FindName("cbSystemMode")
        self.txt_keywords = self.FindName("txtKeywords")

        # Header fields
        self.txt_req_no = self.FindName("txtReqNo")
        self.txt_contract = self.FindName("txtContract")
        self.txt_project_name = self.FindName("txtProjectName")
        self.txt_package = self.FindName("txtPackage")
        self.txt_system_code = self.FindName("txtSystemCode")
        self.txt_lead_time = self.FindName("txtLeadTime")
        self.txt_sm = self.FindName("txtSM")
        self.txt_pm = self.FindName("txtPM")
        self.txt_req_date = self.FindName("txtReqDate")
        self.txt_delivery_date = self.FindName("txtDeliveryDate")
        self.txt_config_status = self.FindName("txtConfigStatus")

        self.btn_export = self.FindName("btnExport")
        self.btn_cancel = self.FindName("btnCancel")
        self.btn_all_levels = self.FindName("btnAllLevels")
        self.btn_clear_levels = self.FindName("btnClearLevels")

        # Event hooks
        if self.header_bar:
            self.header_bar.MouseLeftButtonDown += self.drag_header
        if self.btn_close:
            self.btn_close.Click += self.close_window
        if self.btn_cancel:
            self.btn_cancel.Click += self.close_window
        if self.btn_all_levels:
            self.btn_all_levels.Click += self.all_levels
        if self.btn_clear_levels:
            self.btn_clear_levels.Click += self.clear_levels
        if self.cb_scope:
            self.cb_scope.SelectionChanged += self.on_scope_changed
        if self.cb_system_tpl:
            self.cb_system_tpl.SelectionChanged += self.on_system_template_changed
        if self.btn_export:
            self.btn_export.Click += self.on_export_click
        self.KeyDown += self.on_key_down

        self._populate_ui()

    def drag_header(self, sender, args):
        self.DragMove()

    def close_window(self, sender, args):
        self.Close()

    def on_key_down(self, sender, args):
        from System.Windows.Input import Key
        if args.Key == Key.Escape:
            self.close_window(sender, args)

    def _populate_ui(self):
        saved = settings_manager.load_settings("MaterialRequest", {
            "system_key": "chiller",
            "scope": 0,
            "system_mode": 0,
        })

        # 1. System Template combo
        for sys_k, label, default_code in SYSTEM_KEYS:
            self.cb_system_tpl.Items.Add(label)
        saved_k = saved.get("system_key", "chiller")
        matched_idx = 0
        for i, (sys_k, label, code) in enumerate(SYSTEM_KEYS):
            if sys_k == saved_k:
                matched_idx = i
                break
        self.cb_system_tpl.SelectedIndex = matched_idx

        # 2. Scope combo
        for label in ("Theo tầng / Toàn bộ model", "Vùng chọn sẵn / Quét chọn", "Scope Box"):
            self.cb_scope.Items.Add(label)
        self.cb_scope.SelectedIndex = max(0, min(2, int(saved.get("scope", 0))))

        # Levels list
        for level in self.levels:
            elev = round(feet_to_mm(qto.level_elevation(level)), 1)
            self.lst_levels.Items.Add("{} ({:g} mm)".format(qto.element_name(level), elev))
        saved_levels = saved.get("levels", [])
        for i, level in enumerate(self.levels):
            if qto.text_type(level.Id.Value) in saved_levels:
                self.lst_levels.SelectedItems.Add(self.lst_levels.Items[i])
        if self.lst_levels.SelectedItems.Count == 0:
            self.lst_levels.SelectAll()

        # Scope Box combo
        for box in self.boxes:
            self.cb_scope_box.Items.Add(qto.element_name(box))
        if self.boxes:
            self.cb_scope_box.SelectedIndex = 0

        # Selection hint
        if self.selected_count > 0:
            self.txt_selection_info.Text = "● Đang có {} phần tử chọn sẵn. Chế độ Vùng chọn sẽ dùng vùng này.".format(self.selected_count)
        else:
            self.txt_selection_info.Text = "● Chế độ Quét chọn sẽ cho phép quét chọn trên mặt bằng Revit."

        # 3. System Mode & Keywords
        self.cb_system_mode.Items.Add("System Type - Loại hệ")
        self.cb_system_mode.Items.Add("System Name - Tên hệ")
        self.cb_system_mode.SelectedIndex = max(0, min(1, int(saved.get("system_mode", 0))))
        self.txt_keywords.Text = ""

        # 4. Header fields
        now = datetime.datetime.now()
        now_str = now.strftime("%d.%m.%Y")
        deliv_str = (now + datetime.timedelta(days=15)).strftime("%d.%m.%Y")

        proj_name = ""
        if hasattr(self.doc, "ProjectInformation") and self.doc.ProjectInformation:
            proj_name = self.doc.ProjectInformation.Name or ""
        if not proj_name:
            proj_name = getattr(self.doc, "Title", "Dự án MEP")

        self.txt_project_name.Text = proj_name
        self.txt_contract.Text = ""
        self.txt_package.Text = ""
        self.txt_lead_time.Text = ""
        self.txt_sm.Text = ""
        self.txt_pm.Text = ""
        self.txt_req_date.Text = now_str
        self.txt_delivery_date.Text = deliv_str

        # Update initial code
        self._initial_dates = (now_str, deliv_str)
        self._ready = True
        self.on_system_template_changed(None, None)
        self.on_scope_changed(None, None)

    def on_system_template_changed(self, sender, args):
        if not getattr(self, '_ready', False):
            return
        sel_idx = self.cb_system_tpl.SelectedIndex
        if 0 <= sel_idx < len(SYSTEM_KEYS):
            fields = {'request_no': self.txt_req_no, 'contract': self.txt_contract,
                      'package': self.txt_package, 'lead_time': self.txt_lead_time,
                      'sm_name': self.txt_sm, 'pm_name': self.txt_pm,
                      'request_date': self.txt_req_date, 'delivery_date': self.txt_delivery_date}
            if self._active_system:
                previous = dict((key, control.Text) for key, control in fields.items())
                previous.update(keywords=self.txt_keywords.Text, system_mode=self.cb_system_mode.SelectedIndex,
                                system_code=self.txt_system_code.Text)
                self._system_inputs[self._active_system] = previous
            sys_k, label, code = SYSTEM_KEYS[sel_idx]
            self.system_key = sys_k
            config = mrc.system_config(self.project_config, sys_k)
            values = mrc.header_defaults(config)
            values['request_no'] = values.get('request_no') or 'REQ-{}-01'.format(code)
            values['request_date'] = values.get('request_date') or self._initial_dates[0]
            values['delivery_date'] = values.get('delivery_date') or self._initial_dates[1]
            values.update(keywords=(config or {}).get('system_filter', ''), system_mode=1, system_code=code)
            values.update(self._system_inputs.get(sys_k, {}))
            for key, control in fields.items():
                control.Text = mrc.clean(values.get(key))
            self.txt_keywords.Text = mrc.clean(values['keywords'])
            self.cb_system_mode.SelectedIndex = values['system_mode']
            self.txt_system_code.Text = values['system_code']
            if config is None:
                status = ['Chưa có MEP Setting đã lưu cho hệ này. Phiếu dùng dữ liệu model.']
            else:
                status = ['Đã đọc MEP Setting của dự án. Dùng thiết lập đã lưu; hãng trong danh mục là hãng chỉ định.']
                status += mep_setting_access.setup_notes(self.doc, None, ('material_request',), [sys_k])
            self.txt_config_status.Text = '\n'.join(status)
            self._active_system = sys_k

    def on_scope_changed(self, sender, args):
        idx = self.cb_scope.SelectedIndex
        if self.pnl_levels:
            self.pnl_levels.Visibility = Visibility.Visible if idx == 0 else Visibility.Collapsed
        if self.pnl_scope_box:
            self.pnl_scope_box.Visibility = Visibility.Visible if idx == 2 else Visibility.Collapsed

    def all_levels(self, sender, args):
        self.lst_levels.SelectAll()

    def clear_levels(self, sender, args):
        self.lst_levels.UnselectAll()

    def on_export_click(self, sender, args):
        if self.cb_scope.SelectedIndex == 2 and self.cb_scope_box.SelectedIndex < 0:
            forms.alert("Mô hình chưa có Scope Box hợp lệ. Vui lòng chọn phạm vi khác.", title="Pykhang")
            return

        sel_idx = self.cb_system_tpl.SelectedIndex
        sys_k = SYSTEM_KEYS[sel_idx][0] if 0 <= sel_idx < len(SYSTEM_KEYS) else "chiller"

        # Thu thập cấu hình bóc tách QTO
        options = {
            "scope": self.cb_scope.SelectedIndex,
            "levels": [qto.text_type(level.Id.Value) for i, level in enumerate(self.levels)
                       if self.lst_levels.SelectedItems.Contains(self.lst_levels.Items[i])],
            "scope_box": qto.text_type(self.boxes[self.cb_scope_box.SelectedIndex].Id.Value)
            if self.cb_scope_box.SelectedIndex >= 0 and self.boxes else "",
            "pipe": True,
            "duct": False,
            "tray": False,
            "equip": True,  # Thu thập thiết bị cơ / vệ sinh / sprinkler cho tất cả hệ thống nước
            "metal": False,
            "insulation": False,
            "real_level": True,
            "system_mode": self.cb_system_mode.SelectedIndex,
            "keywords": self.txt_keywords.Text.strip(),
            "model_key": self.model_key,
            "elbow_formula": False,
            "straight_formula": False,
            "fitting_formula": False
        }

        header_info = {
            "request_no": self.txt_req_no.Text.strip() or "REQ-01",
            "contract": self.txt_contract.Text.strip(),
            "project_name": self.txt_project_name.Text.strip(),
            "package": self.txt_package.Text.strip(),
            "system_code": self.txt_system_code.Text.strip() or SYSTEM_KEYS[sel_idx][2],
            "lead_time": self.txt_lead_time.Text.strip(),
            "sm_name": self.txt_sm.Text.strip(),
            "pm_name": self.txt_pm.Text.strip(),
            "request_date": self.txt_req_date.Text.strip(),
            "delivery_date": self.txt_delivery_date.Text.strip()
        }

        # Lưu thiết lập người dùng
        settings_manager.save_settings("MaterialRequest", {
            "system_key": sys_k,
            "scope": options["scope"],
            "system_mode": options["system_mode"],
        })

        self.options = options
        self.header_info = header_info
        self.system_key = sys_k
        self.Close()


def _export_initial_dir():
    """Last export folder from settings key ExportDir, or None if unset/missing/corrupt."""
    try:
        folder = settings_manager.load_settings('ExportDir', {}).get('dir')
    except Exception:
        return None
    if folder and hasattr(folder, 'lower') and os.path.isdir(folder):
        return folder
    return None


def _export_remember_dir(path):
    folder = os.path.dirname(path or '')
    if folder:
        settings_manager.save_settings('ExportDir', {'dir': folder})


def main():
    doc, uidoc = revit.doc, revit.uidoc
    if doc is None or uidoc is None or doc.IsFamilyDocument:
        forms.alert("Vui lòng mở một dự án Revit MEP để xuất phiếu yêu cầu vật tư.", title="Pykhang")
        return

    levels = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=qto.level_elevation)
    boxes = sorted(DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_VolumeOfInterest)
                   .WhereElementIsNotElementType(), key=qto.element_name)
    preselected = list(uidoc.Selection.GetElementIds())

    window = MaterialRequestWindow(doc, levels, boxes, len(preselected))
    window.ShowDialog()

    if window.options is None:
        return

    options = window.options
    header_info = window.header_info
    system_key = window.system_key

    # 1. Thu thập phần tử theo đúng quy trình chuẩn của QuickTakeoff
    elements, mapping, scope_desc = qto.collect(doc, uidoc, levels, boxes, options, preselected)
    if not elements:
        forms.alert("Không tìm thấy cấu kiện ống hoặc phụ kiện MEP nào trong phạm vi đã chọn.", title="Pykhang")
        return

    # Loại bỏ các category điện không liên quan (Tủ điện, ổ cắm, công tắc, đèn, máng cáp)
    excluded_bics = {
        "OST_ElectricalEquipment", "OST_ElectricalFixtures", "OST_LightingFixtures",
        "OST_CableTray", "OST_CableTrayFitting", "OST_Conduit", "OST_ConduitFitting"
    }
    filtered_elements = []
    for e in elements:
        if not e or not e.Category:
            continue
        spec = mapping.get(e.Category.Id.Value)
        if spec and spec[0] in excluded_bics:
            continue
        filtered_elements.append(e)
    elements = filtered_elements
    if not elements:
        forms.alert("Không tìm thấy cấu kiện cơ, cấp thoát nước hoặc chữa cháy nào trong phạm vi đã chọn.", title="Pykhang")
        return

    # 2. Đo đạc khối lượng bằng QTO measurement engine chuẩn
    with forms.ProgressBar(title="Đang bóc tách khối lượng vật tư ({value}/{max_value})",
                           cancellable=True, step=max(1, len(elements) // 100)) as progress:
        rows, warnings = qto.measure(doc, elements, levels, options, mapping, progress)

    if rows is None:
        return
    if not rows:
        forms.alert("Không có phần tử nào khớp bộ lọc hệ thống đã chọn.\n" + "\n".join(warnings[:5]), title="Pykhang")
        return

    # 3. Chuẩn bị dữ liệu phần tử nguồn đầy đủ cho Data_Revit qua adapter chuẩn
    raw_elements = mre.adapt_qto_measured_rows(rows, doc=doc, system_key=system_key)
    raw_elements = mrc.enrich_model_rows(raw_elements, doc)
    raw_elements = mrc.apply_config(raw_elements, mrc.system_config(window.project_config, system_key), system_key)
    if not raw_elements:
        forms.alert("Không có phần tử hợp lệ nào thuộc hệ thống để xuất vật tư.", title="Pykhang")
        return

    # 4. Hộp thoại lưu file Excel
    dialog = SaveFileDialog()
    dialog.Title = "Chọn vị trí lưu Phiếu Yêu Cầu Cung Cấp Vật Tư (.xlsx)"
    dialog.Filter = "Excel workbook (*.xlsx)|*.xlsx"
    dialog.DefaultExt = ".xlsx"
    dialog.AddExtension = True
    dialog.OverwritePrompt = True

    safe_title = re.sub(r'[<>:"/\\|?*]', "_", doc.Title or "DuAn")
    safe_req = re.sub(r'[<>:"/\\|?*]', "_", header_info.get("request_no", "REQ"))
    dialog.FileName = "Phieu_Yeu_Cau_Vat_Tu_{}_{}_{}.xlsx".format(system_key, safe_title, safe_req)

    initial_dir = _export_initial_dir()
    if initial_dir:
        dialog.InitialDirectory = initial_dir
    if dialog.ShowDialog() != True:
        return

    output_path = dialog.FileName
    _export_remember_dir(output_path)

    # 5. Xuất Excel với công thức thật và sheet Data_Revit
    try:
        res = mre.export_material_request_workbook(
            system_key, header_info, raw_elements, output_path=output_path
        )

        msg = "Đã xuất Phiếu yêu cầu cung cấp vật tư thành công!\n\n" \
              "• Tệp tin: {}\n" \
              "• Hệ thống: {}\n" \
              "• Số dòng quy cách: {}\n" \
              "• Số phần tử mô hình: {}\n" \
              "• Kích thước: {:,} bytes\n" \
              "• SHA256: {}\n\n" \
              "Sheet '{}' đã liên kết công thức Excel (SUMIF, INDEX, MATCH) với 'Data_Revit'.".format(
                  os.path.basename(res["output_path"]),
                  system_key,
                  res["items_count"],
                  res["elements_count"],
                  res["size_bytes"],
                  res["sha256"][:16] + "...",
                  res["sheet_name"]
              )
        forms.alert(msg, title="Pykhang — Xuất phiếu vật tư")
    except Exception as ex:
        logger.exception("MaterialRequest export failed")
        forms.alert("Không thể xuất file Excel:\n{}\nNếu tệp tin đang mở trong Excel, hãy đóng file rồi thử lại.".format(ex), title="Pykhang")


try:
    main()
except OperationCanceledException:
    pass
except Exception as error:
    logger.exception("MaterialRequest failed")
    forms.alert("Lỗi xuất phiếu yêu cầu vật tư:\n{}\nXem chi tiết tại bảng Output.".format(error), title="Pykhang")
