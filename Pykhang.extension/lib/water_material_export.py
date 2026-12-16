# -*- coding: utf-8 -*-
"""
water_material_export.py — Xuất phiếu yêu cầu cấp vật tư ra file Excel chuẩn theo đúng mẫu phôi gốc:
- Chiller: material_request_chiller.xlsx -> Sheet 'CH-01'
- Cấp thoát nước: material_request_plumbing.xlsx -> Sheet 'PYCCVT'
- Chữa cháy: material_request_fire_protection.xlsx -> Sheet 'PYCCVT - FP-023'

Tương thích hoàn toàn cả IronPython 2.7 (Revit) và CPython 3.
Không phụ thuộc Excel hay openpyxl runtime; bảo toàn 100% định dạng, merged cells, font chữ và thiết lập in ấn.
"""
from __future__ import unicode_literals
import copy
import hashlib
import json
import math
import os
import posixpath
import re
import shutil
import sys
import tempfile
import zipfile
import pk_resources
from xml.dom import minidom

# Hỗ trợ chuỗi tương thích Python 2/3
if sys.version_info[0] < 3:
    text_type = unicode
    string_types = (str, unicode)
else:
    text_type = str
    string_types = (str,)

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"

TEMPLATE_DIR = pk_resources.TEMPLATE_DIR

TEMPLATE_MAP = {
    "chiller": {
        "file": "material_request_chiller.xlsx",
        "sheet_name": "CH-01",
        "header_rows": 11,
        "first_item_row": 12,
        "default_footer_row": 59,
        "sign_row": 63,
        "sign_name_row": 68
    },
    "plumbing": {
        "file": "material_request_plumbing.xlsx",
        "sheet_name": "PYCCVT",
        "header_rows": 11,
        "first_item_row": 12,
        "default_footer_row": 29,
        "sign_row": 33,
        "sign_name_row": 38
    },
    "fire_protection": {
        "file": "material_request_fire_protection.xlsx",
        "sheet_name": "PYCCVT - FP-023",
        "header_rows": 11,
        "first_item_row": 12,
        "default_footer_row": 23,
        "sign_row": 27,
        "sign_name_row": 32
    }
}
# CTN is split into Cấp nước and Thoát nước; both use the CTN template, one phiếu per system.
TEMPLATE_MAP["water_supply"] = TEMPLATE_MAP["plumbing"]
TEMPLATE_MAP["drainage"] = TEMPLATE_MAP["plumbing"]


def _clean_str(val):
    if val is None:
        return ""
    if sys.version_info[0] < 3:
        if isinstance(val, unicode):
            return val.strip()
        elif isinstance(val, str):
            try:
                return val.decode("utf-8").strip()
            except Exception:
                return text_type(val).strip()
        return text_type(val).strip()
    return str(val).strip()


def children(node, name):
    return [n for n in node.childNodes if n.nodeType == n.ELEMENT_NODE
            and (n.localName or n.tagName) == name]


def first(node, name):
    found = children(node, name)
    return found[0] if found else None


def add_xml_node(node, name, attrs=None, value=None):
    doc = node if node.nodeType == node.DOCUMENT_NODE else node.ownerDocument
    result = doc.createElementNS(node.namespaceURI or NS, name)
    for key, item in (attrs or {}).items():
        result.setAttribute(key, text_type(item))
    if value is not None:
        result.appendChild(doc.createTextNode(text_type(value)))
    node.appendChild(result)
    return result


def column_letter(col_idx):
    """1 -> 'A', 2 -> 'B', 14 -> 'N', etc."""
    result = ""
    while col_idx > 0:
        col_idx, remainder = divmod(col_idx - 1, 26)
        result = chr(65 + remainder) + result
    return result


def column_index(address):
    """'A12' -> 1, 'N5' -> 14."""
    m = re.match(r"[A-Z]+", address.upper())
    if not m:
        return 0
    val = 0
    for ch in m.group(0):
        val = val * 26 + (ord(ch) - 64)
    return val


def shift_range_ref(ref_str, delta_rows, cutoff_row):
    """Dịch chuyển tọa độ dải ô (merge hoặc printArea) khi chèn thêm dòng."""
    if not ref_str or delta_rows == 0:
        return ref_str

    def _replace_row(match):
        col_part = match.group(1)
        row_num = int(match.group(2))
        if row_num >= cutoff_row:
            return col_part + text_type(row_num + delta_rows)
        return col_part + text_type(row_num)

    return re.sub(r"(\$?[A-Z]+\$?)(\d+)", _replace_row, ref_str)


class WorksheetWrapper(object):
    """Bọc đối tượng DOM của một Sheet trong OpenXML để thao tác an toàn."""
    def __init__(self, dom_doc):
        self.doc = dom_doc
        self.root = dom_doc.documentElement
        self.sheet_data = first(self.root, "sheetData")
        self.rows = {}
        if self.sheet_data:
            for r in children(self.sheet_data, "row"):
                r_num = int(r.getAttribute("r"))
                self.rows[r_num] = r

    def get_row(self, row_num, prototype=None):
        if row_num not in self.rows:
            if prototype is not None:
                new_row = prototype.cloneNode(True)
            else:
                new_row = self.doc.createElementNS(NS, "row")
            new_row.setAttribute("r", text_type(row_num))
            for cell in children(new_row, "c"):
                old_addr = cell.getAttribute("r")
                new_addr = re.sub(r"\d+$", text_type(row_num), old_addr)
                cell.setAttribute("r", new_addr)

            # Chèn theo đúng thứ tự số dòng
            before = next((self.rows[k] for k in sorted(self.rows) if k > row_num), None)
            if before is None:
                self.sheet_data.appendChild(new_row)
            else:
                self.sheet_data.insertBefore(new_row, before)
            self.rows[row_num] = new_row
        return self.rows[row_num]

    def get_cell(self, address):
        m = re.search(r"\d+$", address)
        if not m:
            return None
        row_num = int(m.group(0))
        row = self.get_row(row_num)
        for cell in children(row, "c"):
            if cell.getAttribute("r") == address:
                return cell

        new_cell = self.doc.createElementNS(NS, "c")
        new_cell.setAttribute("r", address)
        col_idx = column_index(address)
        before = next((c for c in children(row, "c") if column_index(c.getAttribute("r")) > col_idx), None)
        if before is None:
            row.appendChild(new_cell)
        else:
            row.insertBefore(new_cell, before)
        return new_cell

    def set_cell_value(self, address, value="", formula=None, style=None):
        cell = self.get_cell(address)
        if not cell:
            return None

        # Xóa các node con cũ
        while cell.firstChild:
            cell.removeChild(cell.firstChild)
        if cell.hasAttribute("t"):
            cell.removeAttribute("t")
        if style is not None:
            cell.setAttribute("s", text_type(style))

        # Ghi công thức (nếu có)
        if formula is not None and formula.strip():
            add_xml_node(cell, "f", value=formula.strip())
            if isinstance(value, (int, float)):
                if not (math.isnan(float(value)) or math.isinf(float(value))):
                    add_xml_node(cell, "v", value=text_type(value))
            elif value not in (None, ""):
                cell.setAttribute("t", "str")
                add_xml_node(cell, "v", value=text_type(value))
            return cell

        # Ghi giá trị số
        if isinstance(value, (int, float)):
            if math.isnan(float(value)) or math.isinf(float(value)):
                value = 0
            add_xml_node(cell, "v", value=text_type(value))
            return cell

        # Ghi giá trị chuỗi (inlineStr chống formula injection)
        s_val = _clean_str(value)
        if s_val:
            cell.setAttribute("t", "inlineStr")
            is_node = add_xml_node(cell, "is")
            add_xml_node(is_node, "t", {"xml:space": "preserve"}, s_val)

        return cell


def _build_traceability_xml(diagnostics):
    """
    Tạo nội dung XML cho sheet 'Nhat_Ky_Doi_Chieu' phục vụ kiểm tra đối chiếu nguồn phần tử Revit.
    """
    rows = []
    # diagnostics có thể là dict {'ready': [...], 'pending': [...], 'excluded': [...]}
    # hoặc một danh sách các records
    idx = 1
    if isinstance(diagnostics, dict):
        for status, el_list in [("READY", diagnostics.get("ready", [])),
                                ("PENDING", diagnostics.get("pending", [])),
                                ("EXCLUDED", diagnostics.get("excluded", []))]:
            for item in el_list:
                rows.append((idx, status, item))
                idx += 1
    elif isinstance(diagnostics, (list, tuple)):
        for item in diagnostics:
            st = item.get("status", "READY") if isinstance(item, dict) else getattr(item, "status", "READY")
            rows.append((idx, st, item))
            idx += 1

    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        '  <sheetData>',
        '    <row r="1">',
        '      <c r="A1" t="inlineStr"><is><t>PYKHANG MEP — BẢNG NHẬT KÝ ĐỐI CHIẾU &amp; TRUY XUẤT PHẦN TỬ REVIT</t></is></c>',
        '    </row>',
        '    <row r="2">',
        '      <c r="A2" t="inlineStr"><is><t>STT</t></is></c>',
        '      <c r="B2" t="inlineStr"><is><t>Element ID</t></is></c>',
        '      <c r="C2" t="inlineStr"><is><t>Unique ID</t></is></c>',
        '      <c r="D2" t="inlineStr"><is><t>Phân loại</t></is></c>',
        '      <c r="E2" t="inlineStr"><is><t>Hệ thống</t></is></c>',
        '      <c r="F2" t="inlineStr"><is><t>Pipe Type / Family</t></is></c>',
        '      <c r="G2" t="inlineStr"><is><t>DN (mm)</t></is></c>',
        '      <c r="H2" t="inlineStr"><is><t>Chiều dài (m)</t></is></c>',
        '      <c r="I2" t="inlineStr"><is><t>Mã Quy Cách Ánh Xạ</t></is></c>',
        '      <c r="J2" t="inlineStr"><is><t>Trạng Thái</t></is></c>',
        '      <c r="K2" t="inlineStr"><is><t>Ghi Chú / Nguyên Nhân</t></is></c>',
        '    </row>'
    ]

    r_num = 3
    for stt, status, it in rows:
        def _get(attr, dflt=""):
            if isinstance(it, dict):
                return it.get(attr, dflt)
            return getattr(it, attr, dflt)

        el_id = _clean_str(_get("element_id"))
        uid = _clean_str(_get("unique_id"))
        cat = _clean_str(_get("category"))
        sys_name = _clean_str(_get("system_name"))
        ptype = _clean_str(_get("pipe_type"))
        dn = _clean_str(_get("dn"))
        l_m = _clean_str(_get("length_m"))
        code = _clean_str(_get("item_code") or _get("code"))
        note = _clean_str(_get("status_note") or _get("notes"))

        def _escape(s):
            return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")

        r_str = text_type(r_num)
        lines.append('    <row r="{}">'.format(r_str))
        lines.append('      <c r="A{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, stt))
        lines.append('      <c r="B{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _escape(el_id)))
        lines.append('      <c r="C{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _escape(uid)))
        lines.append('      <c r="D{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _escape(cat)))
        lines.append('      <c r="E{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _escape(sys_name)))
        lines.append('      <c r="F{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _escape(ptype)))
        lines.append('      <c r="G{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _escape(dn)))
        lines.append('      <c r="H{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _escape(l_m)))
        lines.append('      <c r="I{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _escape(code)))
        lines.append('      <c r="J{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _escape(status)))
        lines.append('      <c r="K{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _escape(note)))
        lines.append('    </row>')
        r_num += 1

    lines.append('  </sheetData>')
    lines.append('</worksheet>')
    return "\n".join(lines).encode("utf-8")


def _to_num_or_empty(v, allow_negative=False):
    if v is None or v == "":
        return ""
    if isinstance(v, (int, float)):
        if math.isnan(float(v)) or math.isinf(float(v)):
            return ""
        if not allow_negative and v < 0:
            return ""
        return int(v) if float(v).is_integer() else float(v)
    try:
        s = _clean_str(v).replace(",", ".")
        if not s:
            return ""
        f = float(s)
        if math.isnan(f) or math.isinf(f):
            return ""
        if not allow_negative and f < 0:
            return ""
        return int(f) if f.is_integer() else f
    except Exception:
        return ""


def export_water_requisition_to_excel(system_key, req_record, output_path=None, diagnostics=None, include_pending=False):
    """
    Tạo tệp tin Excel hoàn chỉnh từ template tương ứng cho hệ thống.
    - Chiller -> 'CH-01'
    - Plumbing -> 'PYCCVT'
    - Fire Protection -> 'PYCCVT - FP-023'

    Bảo toàn:
    - activeTab = 0 trên workbookView để openpyxl/Excel mở đúng sheet đơn hàng chính.
    - localSheetId = 0 và dải print_area tương ứng của target sheet (loại bỏ print_area của các sheet rác).
    - Công thức K = IF(OR(ISBLANK(I),ISBLANK(J)),"",I-J)
    - Công thức M = IF(OR(ISBLANK(K),ISBLANK(L)),"",K*L)
    - Ghi file tạm an toàn trong cùng thư mục (atomic replace), bảo vệ tuyệt đối không ghi đè lên template gốc.
    """
    if system_key not in TEMPLATE_MAP:
        raise ValueError("Hệ thống không hợp lệ: '{}'. Chỉ hỗ trợ: {}".format(
            system_key, list(TEMPLATE_MAP.keys())
        ))

    tpl_info = TEMPLATE_MAP[system_key]
    tpl_file = os.path.join(TEMPLATE_DIR, tpl_info["file"])
    if not os.path.exists(tpl_file):
        raise ValueError("Không tìm thấy file mẫu template tại: {}".format(tpl_file))

    # Chuẩn bị đường dẫn đầu ra an toàn
    if not output_path:
        out_dir = os.path.abspath("outputs/water-material-review")
        if not os.path.exists(out_dir):
            os.makedirs(out_dir)
        safe_no = re.sub(r"[^\w\-.]", "_", _clean_str(req_record.get("request_no", "REQ")))
        safe_rev = re.sub(r"[^\w\-.]", "_", _clean_str(req_record.get("revision", "Rev00")))
        filename = "Phieu_Yeu_Cau_Vat_Tu_{}_{}_{}.xlsx".format(system_key, safe_no, safe_rev)
        output_path = os.path.join(out_dir, filename)

    output_path = os.path.abspath(output_path)

    # Bảo vệ file template gốc
    norm_out = os.path.normcase(output_path)
    norm_tpl_dir = os.path.normcase(os.path.abspath(TEMPLATE_DIR))
    norm_tpl_file = os.path.normcase(os.path.abspath(tpl_file))
    if norm_out == norm_tpl_file or norm_out.startswith(norm_tpl_dir):
        raise ValueError("Không được phép xuất hoặc ghi đè trực tiếp lên tệp tin mẫu gốc: {}".format(output_path))

    parent_dir = os.path.dirname(output_path)
    if parent_dir and not os.path.exists(parent_dir):
        os.makedirs(parent_dir)

    target_sheet_name = tpl_info["sheet_name"]
    all_items = req_record.get("items", [])

    # Phân loại items: READY và PENDING
    ready_items = [it for it in all_items if it.get("status", "READY") == "READY"]
    pending_items = [it for it in all_items if it.get("status") == "PENDING"]

    if include_pending or not ready_items:
        order_items = all_items
    else:
        order_items = ready_items

    # Chuẩn bị chẩn đoán nguồn nếu chưa được truyền vào
    if diagnostics is None and (req_record.get("diagnostics") or pending_items):
        diagnostics = req_record.get("diagnostics") or {
            "ready": ready_items,
            "pending": pending_items,
            "excluded": req_record.get("excluded_elements", [])
        }

    # Phân nhóm các items theo thứ tự hiển thị chuẩn
    grouped_sections = []
    current_group = None
    group_items = []
    for it in order_items:
        g = it.get("group", "Vật tư quy cách")
        if g != current_group:
            if current_group is not None:
                grouped_sections.append((current_group, group_items))
            current_group = g
            group_items = [it]
        else:
            group_items.append(it)
    if current_group is not None:
        grouped_sections.append((current_group, group_items))

    # Tính toán tổng số dòng dữ liệu mới cần hiển thị
    total_data_rows = 0
    for g_title, g_list in grouped_sections:
        total_data_rows += 1 + len(g_list)
    total_data_rows = max(1, total_data_rows)

    # Đọc template và lọc các sheet
    # Tạo tệp tin zip tạm trong CÙNG thư mục đích để bảo đảm atomic move/replace
    handle, temp_zip_path = tempfile.mkstemp(prefix=".pykhang-water-", suffix=".xlsx", dir=parent_dir)
    os.close(handle)

    try:
        with zipfile.ZipFile(tpl_file, "r") as src_zip:
            # 1. Đọc và phân tích workbook.xml và workbook.xml.rels
            wb_dom = minidom.parseString(src_zip.read("xl/workbook.xml"))
            rels_dom = minidom.parseString(src_zip.read("xl/_rels/workbook.xml.rels"))

            # Xác định r:id, index ban đầu và tên file XML của target sheet
            sheets_node = first(wb_dom.documentElement, "sheets")
            target_r_id = None
            target_sheet_file = None
            target_orig_index = None
            unwanted_r_ids = set()
            unwanted_sheet_files = set()
            calc_chain_files = set()

            sheet_children = list(children(sheets_node, "sheet"))
            for s_idx, s in enumerate(sheet_children):
                s_name = s.getAttribute("name")
                s_rid = s.getAttributeNS(REL, "id") or s.getAttribute("r:id")
                if s_name == target_sheet_name:
                    target_r_id = s_rid
                    target_orig_index = s_idx
                    if s.hasAttribute("state"):
                        s.removeAttribute("state")
                else:
                    unwanted_r_ids.add(s_rid)
                    sheets_node.removeChild(s)

            # Tìm tên file tương ứng trong rels và loại bỏ calcChain
            for rel in list(children(rels_dom.documentElement, "Relationship")):
                r_id = rel.getAttribute("Id")
                rel_type = rel.getAttribute("Type")
                target_path = rel.getAttribute("Target")
                norm_path = posixpath.normpath(posixpath.join("xl", target_path))
                if rel_type.endswith("/calcChain"):
                    calc_chain_files.add(norm_path)
                    rels_dom.documentElement.removeChild(rel)
                elif r_id == target_r_id:
                    target_sheet_file = norm_path
                elif r_id in unwanted_r_ids:
                    unwanted_sheet_files.add(norm_path)
                    rels_dom.documentElement.removeChild(rel)

            if not target_sheet_file:
                raise ValueError("Không tìm thấy sheet '{}' trong template.".format(target_sheet_name))

            # Thiết lập calcPr để Excel tự động tính toán lại đầy đủ khi mở mà không cần calcChain cũ
            calc_node = first(wb_dom.documentElement, "calcPr")
            if calc_node is None:
                calc_node = add_xml_node(wb_dom.documentElement, "calcPr")
            for attr, val in [("calcMode", "auto"), ("fullCalcOnLoad", "1"), ("forceFullCalc", "1")]:
                calc_node.setAttribute(attr, val)

            # Remap workbookView để activeTab="0" và firstSheet="0"
            for view in wb_dom.getElementsByTagName("workbookView"):
                view.setAttribute("activeTab", "0")
                if view.hasAttribute("firstSheet"):
                    view.setAttribute("firstSheet", "0")

            # 2. Đọc và chỉnh sửa target worksheet
            sheet_dom = minidom.parseString(src_zip.read(target_sheet_file))
            sheet_wrap = WorksheetWrapper(sheet_dom)

            # Thông tin header
            sheet_wrap.set_cell_value("M1", req_record.get("request_no", ""))
            sheet_wrap.set_cell_value("M2", req_record.get("request_date", ""))
            sheet_wrap.set_cell_value("A4", "  HỢP ĐỒNG: " + req_record.get("contract", ""))
            sheet_wrap.set_cell_value("K4", "SM : " + req_record.get("sm_name", ""))
            sheet_wrap.set_cell_value("A5", "  CÔNG TRÌNH: " + req_record.get("project_name", ""))
            sheet_wrap.set_cell_value("K5", "PM : " + req_record.get("pm_name", ""))
            sheet_wrap.set_cell_value("A6", "  HẠNG MỤC: " + req_record.get("package", ""))
            sheet_wrap.set_cell_value("F6", "HỆ : " + req_record.get("system_code", ""))
            sheet_wrap.set_cell_value("K6", "Thời gian sản xuất và giao hàng (Lead Time): " + req_record.get("lead_time", ""))
            sheet_wrap.set_cell_value("M7", req_record.get("delivery_date", ""))

            first_data_row = tpl_info["first_item_row"]
            orig_footer_start = tpl_info["default_footer_row"]
            orig_available_rows = orig_footer_start - first_data_row
            delta_rows = max(0, total_data_rows - orig_available_rows)

            # Lấy dòng mẫu prototype (dòng 13)
            prototype_row = sheet_wrap.get_row(first_data_row + 1)
            if prototype_row is not None:
                prototype_row = prototype_row.cloneNode(True)

            # Dịch chuyển các dòng footer xuống nếu dữ liệu dài hơn số dòng mẫu ban đầu
            if delta_rows > 0:
                for r_num in sorted(list(sheet_wrap.rows.keys()), reverse=True):
                    if r_num >= orig_footer_start:
                        r_elem = sheet_wrap.rows.pop(r_num)
                        new_r_num = r_num + delta_rows
                        r_elem.setAttribute("r", text_type(new_r_num))
                        for c_elem in children(r_elem, "c"):
                            old_addr = c_elem.getAttribute("r")
                            new_addr = re.sub(r"\d+$", text_type(new_r_num), old_addr)
                            c_elem.setAttribute("r", new_addr)
                        sheet_wrap.rows[new_r_num] = r_elem

                # Cập nhật merges cho footer
                merges_node = first(sheet_wrap.root, "mergeCells")
                if merges_node:
                    for m_elem in list(children(merges_node, "mergeCell")):
                        old_ref = m_elem.getAttribute("ref")
                        new_ref = shift_range_ref(old_ref, delta_rows, orig_footer_start)
                        m_elem.setAttribute("ref", new_ref)

            # Xóa các dòng mẫu cũ trong vùng dữ liệu (từ first_data_row đến footer mới)
            new_footer_start = orig_footer_start + delta_rows
            for r_num in list(sheet_wrap.rows.keys()):
                if first_data_row <= r_num < new_footer_start:
                    r_elem = sheet_wrap.rows.pop(r_num)
                    if r_elem.parentNode == sheet_wrap.sheet_data:
                        sheet_wrap.sheet_data.removeChild(r_elem)

            # Ghi các dòng nhóm và phần tử thực tế
            current_write_row = first_data_row
            roman_numerals = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X",
                              "XI", "XII", "XIII", "XIV", "XV", "XVI", "XVII", "XVIII", "XIX", "XX"]
            group_idx = 0

            for g_title, g_list in grouped_sections:
                # 1. Dòng tiêu đề nhóm
                g_label = roman_numerals[group_idx % len(roman_numerals)]
                group_idx += 1
                sheet_wrap.set_cell_value("A" + text_type(current_write_row), g_label, style=1)
                sheet_wrap.set_cell_value("B" + text_type(current_write_row), g_title, style=1)
                for c_idx in range(3, 15):
                    sheet_wrap.set_cell_value(column_letter(c_idx) + text_type(current_write_row), "")
                current_write_row += 1

                # 2. Các dòng vật tư trong nhóm
                for item_idx, itm in enumerate(g_list, 1):
                    r_str = text_type(current_write_row)
                    sheet_wrap.set_cell_value("A" + r_str, item_idx)
                    sheet_wrap.set_cell_value("B" + r_str, itm.get("name", ""))
                    sheet_wrap.set_cell_value("C" + r_str, itm.get("brand", ""))
                    sheet_wrap.set_cell_value("D" + r_str, itm.get("unit", ""))

                    # BOQ, Approved, Variation, Supplied (G variation cho phép số âm)
                    sheet_wrap.set_cell_value("E" + r_str, _to_num_or_empty(itm.get("boq")))
                    sheet_wrap.set_cell_value("F" + r_str, _to_num_or_empty(itm.get("approved")))
                    sheet_wrap.set_cell_value("G" + r_str, _to_num_or_empty(itm.get("variation"), allow_negative=True))
                    sheet_wrap.set_cell_value("H" + r_str, _to_num_or_empty(itm.get("supplied")))

                    # Requested (I)
                    req_val = _to_num_or_empty(itm.get("requested"))
                    sheet_wrap.set_cell_value("I" + r_str, req_val)

                    # Stock (J)
                    stock_val = _to_num_or_empty(itm.get("stock"))
                    sheet_wrap.set_cell_value("J" + r_str, stock_val)

                    # Buy (K) = IF(OR(ISBLANK(I..),I..="",ISBLANK(J..),J..=""),"",I..-J..) (K cho phép số âm)
                    k_val = _to_num_or_empty(itm.get("buy"), allow_negative=True)
                    k_formula = "IF(OR(ISBLANK(I{0}),I{0}=\"\",ISBLANK(J{0}),J{0}=\"\"),\"\",I{0}-J{0})".format(r_str)
                    sheet_wrap.set_cell_value("K" + r_str, k_val, formula=k_formula)

                    # Unit Price (L)
                    sheet_wrap.set_cell_value("L" + r_str, _to_num_or_empty(itm.get("unit_price")))

                    # Amount (M) = IF(OR(ISBLANK(K..),K..="",ISBLANK(L..),L..=""),"",K..*L..)
                    m_val = _to_num_or_empty(itm.get("amount"), allow_negative=True)
                    m_formula = "IF(OR(ISBLANK(K{0}),K{0}=\"\",ISBLANK(L{0}),L{0}=\"\"),\"\",K{0}*L{0})".format(r_str)
                    sheet_wrap.set_cell_value("M" + r_str, m_val, formula=m_formula)

                    # Notes (N)
                    sheet_wrap.set_cell_value("N" + r_str, itm.get("notes", ""))

                    current_write_row += 1

            # Cập nhật công thức tổng tiền ở footer: =SUM(M{first_data_row}:M{last_data_row})
            last_data_row = current_write_row - 1
            sum_row = new_footer_start
            sum_formula = "SUM(M{}:M{})".format(first_data_row, last_data_row)
            total_amount = sum(float(it.get("amount") or 0.0) for it in order_items if it.get("amount") not in (None, ""))
            sheet_wrap.set_cell_value("M" + text_type(sum_row), total_amount if total_amount > 0 else "", formula=sum_formula)

            # Bảng ký tên
            new_sign_name_row = tpl_info["sign_name_row"] + delta_rows
            sheet_wrap.set_cell_value("B" + text_type(new_sign_name_row), req_record.get("sm_name", ""))
            sheet_wrap.set_cell_value("C" + text_type(new_sign_name_row), req_record.get("pm_name", ""))

            # Cập nhật dimension và printArea
            dim_node = first(sheet_wrap.root, "dimension")
            if dim_node:
                total_rows_count = new_footer_start + 15
                dim_node.setAttribute("ref", "A1:N" + text_type(total_rows_count))

            # 3. Quản lý DefinedNames:
            # - Giữ lại DefinedNames thuộc về target sheet (dựa vào target_orig_index hoặc tên sheet).
            # - Remap localSheetId về "0".
            # - Dịch chuyển print_area theo delta_rows.
            # - Loại bỏ các definedNames của các sheet rác bị xóa.
            orig_target_str = text_type(target_orig_index)
            for def_names_node in list(children(wb_dom.documentElement, "definedNames")):
                for d in list(children(def_names_node, "definedName")):
                    d_text = d.firstChild.nodeValue if d.firstChild else ""
                    d_sheet_id = d.getAttribute("localSheetId")

                    # Kiểm tra xem definedName này có thuộc về target_sheet hay không
                    belongs_to_target = False
                    if target_sheet_name in d_text:
                        belongs_to_target = True
                    elif d_sheet_id == orig_target_str:
                        belongs_to_target = True

                    # Kiểm tra xem có chứa tên sheet rác không
                    is_unwanted = False
                    for u_name in ["Kangatang", "Bill 10_TBVS"]:
                        if u_name in d_text:
                            is_unwanted = True
                            break

                    if is_unwanted or not belongs_to_target:
                        def_names_node.removeChild(d)
                    else:
                        # Remap localSheetId về 0
                        d.setAttribute("localSheetId", "0")
                        if d.getAttribute("name") == "_xlnm.Print_Area":
                            new_text = shift_range_ref(d_text, delta_rows, orig_footer_start)
                            if d.firstChild:
                                d.firstChild.nodeValue = new_text

            # 4. Thêm Sheet Traceability nếu có dữ liệu kiểm tra chẩn đoán
            trace_bytes = None
            if diagnostics:
                trace_bytes = _build_traceability_xml(diagnostics)
                trace_rid = "rIdTraceability"
                trace_file = "xl/worksheets/traceability.xml"

                # Thêm relationship vào rels_dom
                rel = rels_dom.createElement("Relationship")
                rel.setAttribute("Id", trace_rid)
                rel.setAttribute("Type", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet")
                rel.setAttribute("Target", "worksheets/traceability.xml")
                rels_dom.documentElement.appendChild(rel)

                # Thêm sheet vào wb_dom
                new_sheet = wb_dom.createElement("sheet")
                new_sheet.setAttribute("name", "Nhat_Ky_Doi_Chieu")
                new_sheet.setAttribute("sheetId", "99")
                new_sheet.setAttribute("r:id", trace_rid)
                sheets_node.appendChild(new_sheet)

            # 5. Ghi ra tệp tin zip tạm hoàn chỉnh
            ct_dom = minidom.parseString(src_zip.read("[Content_Types].xml"))
            # Xóa các override của unwanted sheets và calcChain trong Content_Types
            for ov in list(children(ct_dom.documentElement, "Override")):
                pn = ov.getAttribute("PartName")
                clean_pn = pn.lstrip("/")
                if ("/" + clean_pn) in unwanted_sheet_files or clean_pn in unwanted_sheet_files:
                    ct_dom.documentElement.removeChild(ov)
                elif clean_pn in calc_chain_files or "calcChain.xml" in clean_pn:
                    ct_dom.documentElement.removeChild(ov)

            if trace_bytes is not None:
                # Thêm override cho traceability.xml
                ov_trace = ct_dom.createElement("Override")
                ov_trace.setAttribute("PartName", "/xl/worksheets/traceability.xml")
                ov_trace.setAttribute("ContentType", "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml")
                ct_dom.documentElement.appendChild(ov_trace)

            with zipfile.ZipFile(temp_zip_path, "w", zipfile.ZIP_DEFLATED) as dst_zip:
                for item_info in src_zip.infolist():
                    fname = item_info.filename
                    if fname in unwanted_sheet_files or fname in calc_chain_files or fname == "xl/calcChain.xml":
                        continue

                    if fname == "xl/workbook.xml":
                        dst_zip.writestr(fname, wb_dom.toxml(encoding="utf-8"))
                    elif fname == "xl/_rels/workbook.xml.rels":
                        dst_zip.writestr(fname, rels_dom.toxml(encoding="utf-8"))
                    elif fname == target_sheet_file:
                        dst_zip.writestr(fname, sheet_dom.toxml(encoding="utf-8"))
                    elif fname == "[Content_Types].xml":
                        dst_zip.writestr(fname, ct_dom.toxml(encoding="utf-8"))
                    else:
                        dst_zip.writestr(item_info, src_zip.read(fname))

                if trace_bytes is not None:
                    dst_zip.writestr("xl/worksheets/traceability.xml", trace_bytes)

        # 6. Kiểm tra tính toàn vẹn của file zip vừa tạo
        with zipfile.ZipFile(temp_zip_path, "r") as check_zip:
            if check_zip.testzip() is not None:
                raise ValueError("Tệp tin xuất Excel bị lỗi cấu trúc nén.")

        # 7. Di chuyển an toàn theo nguyên tắc Atomic Replace
        if os.path.exists(output_path):
            if hasattr(os, "replace"):
                try:
                    os.replace(temp_zip_path, output_path)
                except (OSError, IOError):
                    import time
                    time.sleep(0.05)
                    os.replace(temp_zip_path, output_path)
            else:
                try:
                    from System.IO import File
                    File.Replace(temp_zip_path, output_path, None)
                except Exception:
                    os.remove(output_path)
                    os.rename(temp_zip_path, output_path)
        else:
            os.rename(temp_zip_path, output_path)

    finally:
        # Dọn dẹp tệp tin tạm nếu vẫn còn tồn tại
        if os.path.exists(temp_zip_path):
            try:
                os.remove(temp_zip_path)
            except Exception:
                pass

    # Tính toán SHA256 và kích thước
    with open(output_path, "rb") as f:
        content = f.read()
        file_sha256 = hashlib.sha256(content).hexdigest()
        file_size = len(content)

    return {
        "output_path": output_path,
        "size_bytes": file_size,
        "sha256": file_sha256,
        "items_count": len(order_items),
        "ready_count": len(ready_items),
        "pending_count": len(pending_items),
        "has_traceability_sheet": bool(diagnostics)
    }
