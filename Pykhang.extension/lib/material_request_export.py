# -*- coding: utf-8 -*-
"""
material_request_export.py — Xuất phiếu yêu cầu cung cấp vật tư MEP độc lập:
- Chiller: material_request_chiller.xlsx -> Sheet 'CH-01'
- Cấp thoát nước: material_request_plumbing.xlsx -> Sheet 'PYCCVT'
- Chữa cháy: material_request_fire_protection.xlsx -> Sheet 'PYCCVT - FP-023'

Tạo sheet dữ liệu nguồn 'Data_Revit' và liên kết các trường tên hàng, quy cách,
đơn vị tính và khối lượng đề nghị trên sheet phiếu yêu cầu bằng công thức Excel thật
(INDEX, MATCH, SUMIF, IF, ISBLANK) dựa trên mã vật tư ổn định (stable keys).

Tương thích hoàn toàn cả IronPython 2.7 (Revit) và CPython 3.
Không phụ thuộc Excel hay thư viện ngoài (dùng thuần OpenXML qua zipfile + minidom).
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
from material_request_config import MATCH_COLUMNS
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
        "system_code": "CHW",
        "title": "Hệ thống nước Chiller"
    },
    "plumbing": {
        "file": "material_request_plumbing.xlsx",
        "sheet_name": "PYCCVT",
        "header_rows": 11,
        "first_item_row": 12,
        "default_footer_row": 29,
        "system_code": "PL",
        "title": "Hệ thống Cấp thoát nước"
    },
    "fire_protection": {
        "file": "material_request_fire_protection.xlsx",
        "sheet_name": "PYCCVT - FP-023",
        "header_rows": 11,
        "first_item_row": 12,
        "default_footer_row": 23,
        "system_code": "FP",
        "title": "Hệ thống Chữa cháy"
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


def _format_roundtrip_float(val):
    """
    Định dạng số thực bảo toàn độ chính xác nguồn đo đạc (roundtrip float representation).
    Không dùng {:g} mặc định vì {:g} cắt bớt còn 6 chữ số có nghĩa (1.23456789 -> 1.23457).
    """
    if val is None:
        return ""
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return ""
        if f.is_integer():
            return text_type(int(f))
        return repr(f)
    except Exception:
        return text_type(val)


def _xml_escape(val):
    s = _clean_str(val)
    return (s.replace("&", "&amp;")
             .replace("<", "&lt;")
             .replace(">", "&gt;")
             .replace('"', "&quot;")
             .replace("'", "&apos;"))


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
                    add_xml_node(cell, "v", value=_format_roundtrip_float(value))
            elif value not in (None, ""):
                cell.setAttribute("t", "str")
                add_xml_node(cell, "v", value=text_type(value))
            return cell

        # Ghi giá trị số
        if isinstance(value, (int, float)):
            if math.isnan(float(value)) or math.isinf(float(value)):
                value = 0
            add_xml_node(cell, "v", value=_format_roundtrip_float(value))
            return cell

        # Ghi giá trị chuỗi (inlineStr)
        s_val = _clean_str(value)
        if s_val:
            cell.setAttribute("t", "inlineStr")
            is_node = add_xml_node(cell, "is")
            add_xml_node(is_node, "t", {"xml:space": "preserve"}, s_val)

        return cell


WATER_ALLOWED_BICS = {
    "chiller": {
        "OST_PipeCurves",
        "OST_FlexPipeCurves",
        "OST_PipeFitting",
        "OST_PipeAccessory",
        "OST_MechanicalEquipment"
    },
    "plumbing": {
        "OST_PipeCurves",
        "OST_FlexPipeCurves",
        "OST_PipeFitting",
        "OST_PipeAccessory",
        "OST_PlumbingFixtures",
        "OST_PlumbingEquipment",
        "OST_MechanicalEquipment"
    },
    "fire_protection": {
        "OST_PipeCurves",
        "OST_FlexPipeCurves",
        "OST_PipeFitting",
        "OST_PipeAccessory",
        "OST_Sprinklers",
        "OST_FireProtectionEquipment",
        "OST_MechanicalEquipment"
    }
}
# CTN is split into Cấp nước and Thoát nước; both use the CTN template, one phiếu per system.
WATER_ALLOWED_BICS["water_supply"] = WATER_ALLOWED_BICS["plumbing"]
WATER_ALLOWED_BICS["drainage"] = WATER_ALLOWED_BICS["plumbing"]

EXCLUDED_CATEGORIES = {
    "OST_ElectricalEquipment",
    "OST_ElectricalFixtures",
    "OST_LightingFixtures",
    "OST_CableTray",
    "OST_CableTrayFitting",
    "OST_Conduit",
    "OST_ConduitFitting",
    "OST_DuctCurves",
    "OST_FlexDuctCurves",
    "OST_DuctFitting",
    "OST_DuctAccessory",
    "OST_DuctTerminal"
}


def _lookup_element_brand(elem, elem_type=None):
    """Đọc nhãn hiệu / nhà sản xuất từ instance parameter trước, nếu không có đọc type parameter."""
    if elem is None:
        return ""
    brand_params = ("Manufacturer", "Nhà sản xuất", "Brand", "Nhãn hiệu", "Hãng sản xuất", "Xuất xứ")
    for p_name in brand_params:
        try:
            p = elem.LookupParameter(p_name)
            if p and p.AsString() and p.AsString().strip():
                return p.AsString().strip()
        except Exception:
            pass
    if elem_type is not None:
        for p_name in brand_params:
            try:
                p = elem_type.LookupParameter(p_name)
                if p and p.AsString() and p.AsString().strip():
                    return p.AsString().strip()
            except Exception:
                pass
    return ""


def adapt_qto_measured_rows(qto_rows, doc=None, system_key="chiller"):
    """
    Adapter function chuyển đổi các hàng đo đạc từ QTO thành danh sách phần tử chuẩn hóa cho Material Request.
    Hỗ trợ cả môi trường Revit API (với doc) và môi trường kiểm thử độc lập (với dictionary).
    - Bảo toàn độ chính xác nguồn đo đạc (không làm tròn trước).
    - Khử trùng lặp phần tử nguồn theo (unique_id / element_id).
    - Phân tách rành mạch type_id giữa các loại khác nhau.
    - Bao hàm đầy đủ thiết bị cơ / vệ sinh / sprinkler cho hệ thống nước tương ứng.
    - Loại bỏ triệt để các thiết bị điện không liên quan.
    - Đọc Manufacturer/Brand thực tế từ metadata instance và type, tuyệt đối không tự bịa xuất xứ.
    - Phát hiện và gắn cờ lỗi cho khối lượng không hợp lệ.
    """
    if not qto_rows:
        return []

    system_key = (system_key or "chiller").lower()
    allowed_bics = WATER_ALLOWED_BICS.get(system_key, WATER_ALLOWED_BICS["chiller"])

    adapted_elements = []
    seen_ids = set()

    for r in qto_rows:
        eid_val = r.get("id") or r.get("element_id")
        eid_str = text_type(eid_val) if eid_val is not None else ""

        elem = None
        elem_type = None
        uid_val = r.get("unique_id", "")
        type_id_val = r.get("type_id", "")
        cat_name = r.get("category", "")
        bic_name = r.get("built_in_category", "")
        brand_val = r.get("brand", "")

        if doc is not None and eid_val is not None:
            try:
                from System import Int64
                from pyrevit import DB
                elem_id_obj = DB.ElementId(Int64(eid_val)) if hasattr(DB, "ElementId") else None
                if elem_id_obj is not None:
                    elem = doc.GetElement(elem_id_obj)
            except Exception:
                elem = None

            if elem is not None:
                if not uid_val and hasattr(elem, "UniqueId"):
                    uid_val = elem.UniqueId
                if not type_id_val and hasattr(elem, "GetTypeId"):
                    type_id_val = text_type(elem.GetTypeId().Value)
                    try:
                        elem_type = doc.GetElement(elem.GetTypeId())
                    except Exception:
                        elem_type = None
                if not cat_name and elem.Category:
                    cat_name = elem.Category.Name
                if not bic_name and elem.Category:
                    try:
                        bic_name = elem.Category.BuiltInCategory.ToString()
                    except Exception:
                        try:
                            import System
                            bic_name = System.Enum.GetName(DB.BuiltInCategory, elem.Category.Id.Value) or ""
                        except Exception:
                            bic_name = ""
                if not brand_val:
                    brand_val = _lookup_element_brand(elem, elem_type)

        if not uid_val:
            uid_val = "uid-{}".format(eid_str) if eid_str else ""

        # 1. Kiểm tra loại trừ category điện
        if bic_name in EXCLUDED_CATEGORIES:
            continue
        cat_lower = (cat_name or "").lower()
        if any(ex_word in cat_lower for ex_word in ("electrical", "lighting", "cable tray", "conduit", "tủ điện", "công tắc", "ổ cắm", "đèn", "máng cáp")):
            continue

        # 2. Kiểm tra bộ môn hệ thống nước hợp lệ
        if bic_name and allowed_bics and bic_name not in allowed_bics:
            continue

        # 3. Khử trùng lặp nguồn
        dedup_key = uid_val or eid_str
        if dedup_key and dedup_key in seen_ids:
            continue
        if dedup_key:
            seen_ids.add(dedup_key)

        # 4. Xác định đơn vị và khối lượng
        kind_str = r.get("kind", "")
        cat_str_l = (cat_name or "").lower()
        kind_str_l = (kind_str or "").lower()
        bic_str_l = (bic_name or "").lower()

        is_curve_bic = bic_name in ("OST_PipeCurves", "OST_FlexPipeCurves")
        is_discrete_bic = bic_name in (
            "OST_PipeFitting", "OST_PipeAccessory", "OST_MechanicalEquipment",
            "OST_PlumbingFixtures", "OST_PlumbingEquipment", "OST_Sprinklers",
            "OST_FireProtectionEquipment"
        )

        is_pipe_elem = is_curve_bic or (
            ("pipe" in cat_str_l or "ống" in kind_str_l or "pipe" in bic_str_l) and not (
                is_discrete_bic or
                "fitting" in cat_str_l or "phụ kiện" in kind_str_l or "fitting" in bic_str_l or
                "accessory" in cat_str_l or "van" in kind_str_l or "accessory" in bic_str_l or
                "equipment" in cat_str_l or "thiết bị" in kind_str_l or "equipment" in bic_str_l or
                "fixture" in cat_str_l or "vệ sinh" in kind_str_l or "fixture" in bic_str_l or
                "sprinkler" in cat_str_l or "đầu phun" in kind_str_l or "sprinkler" in bic_str_l
            )
        )
        unit_val = r.get("unit") or ("m" if is_pipe_elem else "Cái")

        raw_q = r.get("quantity")
        is_valid = True
        num_q = 0.0
        err_msg = ""

        if raw_q is not None:
            # 1. Có truyền quantity tường minh -> kiểm tra xác thực nghiêm ngặt
            try:
                num_q = float(raw_q)
                if math.isnan(num_q) or math.isinf(num_q) or num_q < 0:
                    is_valid = False
                    err_msg = "[LỖI: Khối lượng không hợp lệ (< 0 hoặc NaN)]"
            except (ValueError, TypeError):
                is_valid = False
                err_msg = "[LỖI: Khối lượng không thể chuyển số: '{}']".format(raw_q)
        else:
            # 2. Không truyền quantity (đặc thù thực tế của qto.measure cho phụ kiện/thiết bị)
            if is_pipe_elem or unit_val == "m":
                raw_len = r.get("length")
                if raw_len is None:
                    is_valid = False
                    err_msg = "[LỖI: Thiếu chiều dài ống]"
                else:
                    try:
                        num_q = float(raw_len)
                        if math.isnan(num_q) or math.isinf(num_q) or num_q < 0:
                            is_valid = False
                            err_msg = "[LỖI: Chiều dài ống không hợp lệ (< 0 hoặc NaN)]"
                        elif num_q == 0.0:
                            is_valid = False
                            err_msg = "[LỖI: Chiều dài ống bằng 0]"
                    except (ValueError, TypeError):
                        is_valid = False
                        err_msg = "[LỖI: Chiều dài ống không thể chuyển số: '{}']".format(raw_len)
            else:
                # Cấu kiện rời rạc hợp lệ đại diện cho số lượng 1 cái
                num_q = 1.0
                is_valid = True

        adapted_elements.append({
            "id": eid_str,
            "unique_id": uid_val,
            "type_id": type_id_val,
            "category": cat_name or r.get("category", ""),
            "built_in_category": bic_name,
            "kind": kind_str,
            "family": r.get("family", ""),
            "type": r.get("type", ""),
            "system": r.get("system", ""),
            "level": r.get("level", ""),
            "size": r.get("size", ""),
            "unit": unit_val,
            "quantity": num_q if is_valid else None,
            "length": float(r.get("length", 0.0)) if r.get("length") is not None else None,
            "is_valid_qty": is_valid,
            "error_message": err_msg,
            "brand": brand_val,
            "notes": (r.get("note", "") + (" " + err_msg if not is_valid else "")).strip()
        })

    return adapted_elements


def _atomic_replace_file(src_temp, dest_path):
    """
    Thay thế dest_path bằng src_temp một cách nguyên tử mà không xóa/đổi tên trước:
    - CPython: dùng os.replace (gọi MoveFileExW với MOVEFILE_REPLACE_EXISTING).
    - IronPython/.NET: dùng System.IO.File.Replace(src, dest, None) nếu dest đã tồn tại,
      hoặc System.IO.File.Move(src, dest) nếu dest chưa tồn tại.
    Tuyệt đối không xóa hay đổi tên file đích trước khi thay thế.
    """
    dest_path = os.path.abspath(dest_path)
    src_temp = os.path.abspath(src_temp)

    # Nếu đang chạy trên IronPython / .NET
    if "ironpython" in sys.version.lower() or (hasattr(sys, "platform") and sys.platform == "cli"):
        try:
            import System.IO
            if System.IO.File.Exists(dest_path):
                System.IO.File.Replace(src_temp, dest_path, None)
            else:
                System.IO.File.Move(src_temp, dest_path)
            return
        except ImportError:
            pass

    # Trên CPython (Python 3.3+)
    if hasattr(os, "replace"):
        os.replace(src_temp, dest_path)
        return

    # Fallback cho môi trường Python cũ hơn mà không có os.replace
    if not os.path.exists(dest_path):
        shutil.move(src_temp, dest_path)
    else:
        try:
            import ctypes
            MOVEFILE_REPLACE_EXISTING = 0x1
            MOVEFILE_WRITE_THROUGH = 0x8
            if not ctypes.windll.kernel32.MoveFileExW(text_type(src_temp), text_type(dest_path), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH):
                raise ctypes.WinError()
        except Exception:
            shutil.move(src_temp, dest_path)


def group_raw_elements_for_request(raw_elements):
    """
    Gom nhóm danh sách các phần tử mô hình Revit theo bản chất vật tư:
    (Nhóm hệ thống, Category, Type ID, Family, Type, Size, Unit, Brand).
    Đảm bảo:
    - Các loại khác nhau (distinct type_ids) không bao giờ bị gộp chung (dissimilar types never merge).
    - Giữ provenance nguồn và không tính trùng lặp phần tử nguồn (dedup source IDs).
    - Ống đo theo mét (m), phụ kiện / van / thiết bị đo theo cái.
    - Cấp mã tra cứu ổn định 'MAT_0001', 'MAT_0002'...
    - Giữ nguyên độ chính xác khối lượng nguồn (precision).
    - Khối lượng lỗi/không hợp lệ được biểu thị rõ ràng (visible error diagnostic), không âm thầm biến thành 0 hoặc 1.
    """
    groups_dict = {}
    ordered_groups = []
    seen_sources = set()

    for idx, el in enumerate(raw_elements):
        # 1. Khử trùng lặp phần tử nguồn (deduplication)
        source_key = _clean_str(el.get("unique_id") or el.get("id") or el.get("element_id") or "")
        if source_key and source_key in seen_sources:
            continue
        if source_key:
            seen_sources.add(source_key)

        # 2. Phân loại danh mục chính xác (Fitting / Accessory / Sprinkler / Equipment trước Pipe)
        cat_str = _clean_str(el.get("category", "")).lower()
        kind_str = _clean_str(el.get("kind", "")).lower()
        bic_str = _clean_str(el.get("built_in_category", "")).lower()

        is_fitting = ("fitting" in cat_str or "phụ kiện" in kind_str or "fitting" in bic_str) and not ("accessory" in cat_str or "van" in kind_str)
        is_accessory = ("accessory" in cat_str or "van" in kind_str or "phụ kiện đặc biệt" in kind_str or "accessory" in bic_str)
        is_sprinkler = ("sprinkler" in cat_str or "đầu phun" in kind_str or "chữa cháy" in kind_str or "sprinkler" in bic_str)
        is_equipment = ("equipment" in cat_str or "fixture" in cat_str or "thiết bị" in kind_str or
                        "mechanicalequipment" in bic_str or "plumbingfixture" in bic_str or "plumbingequipment" in bic_str or
                        "bơm" in kind_str or "chiller" in kind_str)
        is_pipe = ("pipe" in cat_str or "ống" in kind_str or "pipe" in bic_str) and not (is_fitting or is_accessory or is_sprinkler or is_equipment)

        if is_pipe:
            grp_name = "I. ỐNG NƯỚC (PIPES)"
            cat_short = "Pipe"
            default_unit = "m"
        elif is_fitting:
            grp_name = "II. PHỤ KIỆN ĐƯỜNG ỐNG (FITTINGS)"
            cat_short = "Fitting"
            default_unit = "Cái"
        elif is_accessory:
            grp_name = "III. VAN VÀ THIẾT BỊ ĐO KIỂM (VALVES & ACCESSORIES)"
            cat_short = "Accessory"
            default_unit = "Cái"
        elif is_sprinkler:
            grp_name = "IV. ĐẦU PHUN & THIẾT BỊ PCCC (SPRINKLERS & EQUIPMENT)"
            cat_short = "Sprinkler"
            default_unit = "Cái"
        else:
            grp_name = "V. THIẾT BỊ VÀ VẬT TƯ KHÁC (OTHER EQUIPMENT)"
            cat_short = "Equipment"
            default_unit = "Cái"

        unit = _clean_str(el.get("unit")) or default_unit
        size = _clean_str(el.get("size", ""))
        family = _clean_str(el.get("family", ""))
        type_name = _clean_str(el.get("type", ""))
        type_id = _clean_str(el.get("type_id", ""))
        # Không tự bịa xuất xứ: nếu không có thông số, để chuỗi rỗng
        brand = _clean_str(el.get("brand", ""))

        # Tính toán tên hiển thị chuẩn
        if family and type_name and family.lower() not in type_name.lower():
            display_name = "{} - {}".format(family, type_name)
        else:
            display_name = type_name or family or "Vật tư quy cách"

        if size and size.lower() not in display_name.lower():
            display_name = "{} [{}]".format(display_name, size)
        if el.get('config_status') == 'MATCHED':
            display_name = el['config_name']
            brand = el.get('config_brand', '')
            unit = el.get('config_unit', unit)

        # 3. Đánh giá và kiểm tra khối lượng (không làm tròn thô thiển, phát hiện lỗi)
        is_valid_qty = True
        f_q = 0.0
        qty_err_msg = ""

        if el.get("is_valid_qty") is False:
            is_valid_qty = False
            qty_err_msg = el.get("error_message") or "[LỖI: Khối lượng không hợp lệ]"
        else:
            raw_q = el.get("quantity")
            if raw_q is not None:
                try:
                    f_q = float(raw_q)
                    if math.isnan(f_q) or math.isinf(f_q) or f_q < 0:
                        is_valid_qty = False
                        qty_err_msg = "[LỖI: Khối lượng không hợp lệ (< 0 hoặc NaN)]"
                except (ValueError, TypeError):
                    is_valid_qty = False
                    qty_err_msg = "[LỖI: Khối lượng không thể chuyển đổi số: '{}']".format(raw_q)
            else:
                if is_pipe or unit == "m":
                    len_q = el.get("length")
                    if len_q is None:
                        is_valid_qty = False
                        qty_err_msg = "[LỖI: Thiếu số liệu chiều dài]"
                    else:
                        try:
                            f_q = float(len_q)
                            if math.isnan(f_q) or math.isinf(f_q) or f_q <= 0:
                                is_valid_qty = False
                                qty_err_msg = "[LỖI: Chiều dài không hợp lệ]"
                        except (ValueError, TypeError):
                            is_valid_qty = False
                            qty_err_msg = "[LỖI: Chiều dài không thể chuyển số: '{}']".format(len_q)
                else:
                    # Cấu kiện rời rạc không truyền quantity -> count = 1.0
                    f_q = 1.0
                    is_valid_qty = True

        # 4. Chìa khóa phân nhóm ổn định (chứa cả type_id để phân biệt các type khác nhau)
        group_key_tuple = (grp_name, cat_short, type_id, family, type_name, size, unit, brand,
                           el.get('config_status', ''), el.get('config_code', ''), display_name)
        if group_key_tuple not in groups_dict:
            k_id = "MAT_{:04d}".format(len(ordered_groups) + 1)
            grp_record = {
                "key": k_id,
                "group_title": grp_name,
                "cat_short": cat_short,
                "type_id": type_id,
                "family": family,
                "type": type_name,
                "size": size,
                "name": display_name,
                "brand": brand,
                "unit": unit,
                "total_qty": 0.0,
                "element_count": 0,
                "has_invalid_qty": False,
                "error_diagnostics": [],
                "elements": []
            }
            groups_dict[group_key_tuple] = grp_record
            ordered_groups.append(grp_record)

        target_grp = groups_dict[group_key_tuple]
        config_note = el.get('config_note', '')
        if config_note and config_note not in target_grp['error_diagnostics']:
            target_grp['error_diagnostics'].append(config_note)
        target_grp["element_count"] += 1
        if not is_valid_qty:
            target_grp["has_invalid_qty"] = True
            target_grp["error_diagnostics"].append(qty_err_msg)
        else:
            if not target_grp["has_invalid_qty"]:
                target_grp["total_qty"] += f_q

        # Ghi nhận thông tin phần tử đã được gán mã
        el_copy = copy.deepcopy(el)
        el_copy["material_key"] = target_grp["key"]
        el_copy["material_name"] = target_grp["name"]
        el_copy["brand"] = target_grp["brand"]
        el_copy["unit"] = target_grp["unit"]
        el_copy["is_valid_qty"] = is_valid_qty
        if is_valid_qty:
            el_copy["quantity"] = f_q
        else:
            el_copy["quantity"] = None
            el_copy["error_message"] = qty_err_msg
            el_copy["notes"] = (el_copy.get("notes", "") + " " + qty_err_msg).strip()

        target_grp["elements"].append(el_copy)

    # 5. Tổng kết khối lượng cho từng nhóm
    for g in ordered_groups:
        if g["has_invalid_qty"]:
            g["total_qty"] = "[LỖI: Khối lượng không hợp lệ]"
        else:
            if isinstance(g["total_qty"], float):
                g["total_qty"] = round(g["total_qty"], 4)

    return ordered_groups


def build_data_revit_worksheet_xml(ordered_groups):
    """
    Tạo nội dung XML OpenXML cho sheet chuyên biệt 'Data_Revit' chứa 100% dữ liệu gốc:
    Cột A: STT
    Cột B: Element_ID (dưới dạng văn bản)
    Cột C: Unique_ID
    Cột D: Phân loại (Category)
    Cột E: Family
    Cột F: Type
    Cột G: Hệ thống (System)
    Cột H: Tầng (Level)
    Cột I: Kích cỡ / Quy cách (Size_Spec)
    Cột J: Đơn vị tính (Unit)
    Cột K: Khối lượng số học (Quantity)
    Cột L: Mã tra cứu ổn định (Material_Key)
    Cột M: Tên hàng - Quy cách (Material_Name)
    Cột N: Nhãn hiệu / Xuất xứ (Brand)
    Cột O: Ghi chú / Thuộc tính đo (Notes)
    Cột P: Type_ID
    Cột Q: Measured_Length_m
    """
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        '  <sheetData>',
        '    <row r="1">',
        '      <c r="A1" t="inlineStr"><is><t>STT</t></is></c>',
        '      <c r="B1" t="inlineStr"><is><t>Element_ID</t></is></c>',
        '      <c r="C1" t="inlineStr"><is><t>Unique_ID</t></is></c>',
        '      <c r="D1" t="inlineStr"><is><t>Category</t></is></c>',
        '      <c r="E1" t="inlineStr"><is><t>Family</t></is></c>',
        '      <c r="F1" t="inlineStr"><is><t>Type</t></is></c>',
        '      <c r="G1" t="inlineStr"><is><t>System</t></is></c>',
        '      <c r="H1" t="inlineStr"><is><t>Level</t></is></c>',
        '      <c r="I1" t="inlineStr"><is><t>Size_Spec</t></is></c>',
        '      <c r="J1" t="inlineStr"><is><t>Unit</t></is></c>',
        '      <c r="K1" t="inlineStr"><is><t>Quantity</t></is></c>',
        '      <c r="L1" t="inlineStr"><is><t>Material_Key</t></is></c>',
        '      <c r="M1" t="inlineStr"><is><t>Material_Name</t></is></c>',
        '      <c r="N1" t="inlineStr"><is><t>Brand</t></is></c>',
        '      <c r="O1" t="inlineStr"><is><t>Notes</t></is></c>',
        '      <c r="P1" t="inlineStr"><is><t>Type_ID</t></is></c>',
        '      <c r="Q1" t="inlineStr"><is><t>Measured_Length_m</t></is></c>',
    ]
    for index, (key, title) in enumerate(MATCH_COLUMNS, 18):
        lines.append('      <c r="{}1" t="inlineStr"><is><t>{}</t></is></c>'.format(column_letter(index), _xml_escape(title)))
    lines.append('    </row>')

    r_num = 2
    stt = 1
    for g in ordered_groups:
        for el in g["elements"]:
            r_str = text_type(r_num)
            el_id = _clean_str(el.get("element_id") or el.get("id"))
            uid = _clean_str(el.get("unique_id"))
            cat = _clean_str(el.get("category") or el.get("kind"))
            fam = _clean_str(el.get("family"))
            t_name = _clean_str(el.get("type"))
            sys_name = _clean_str(el.get("system"))
            level_name = _clean_str(el.get("level"))
            size_spec = _clean_str(el.get("size"))
            unit_val = _clean_str(el.get("unit"))
            qty_val = el.get("quantity")
            mat_key = _clean_str(el.get("material_key"))
            mat_name = _clean_str(el.get("material_name"))
            brand_val = _clean_str(el.get("brand"))
            note_val = _clean_str(el.get("notes") or el.get("note"))
            type_id_val = _clean_str(el.get("type_id"))
            orig_len_val = el.get("length")

            lines.append('    <row r="{}">'.format(r_str))
            lines.append('      <c r="A{}"><v>{}</v></c>'.format(r_str, stt))
            # Source ID lưu dạng chuỗi text để tránh làm tròn ID lớn
            lines.append('      <c r="B{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(el_id)))
            lines.append('      <c r="C{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(uid)))
            lines.append('      <c r="D{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(cat)))
            lines.append('      <c r="E{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(fam)))
            lines.append('      <c r="F{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(t_name)))
            lines.append('      <c r="G{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(sys_name)))
            lines.append('      <c r="H{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(level_name)))
            lines.append('      <c r="I{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(size_spec)))
            lines.append('      <c r="J{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(unit_val)))

            # Khối lượng: bảo toàn độ chính xác nguồn đo đạc, nếu lỗi hiển thị rõ ràng, không ghi số 0/1 giả mạo
            if el.get("is_valid_qty") is False or qty_val is None:
                err_text = el.get("error_message") or "[LỖI: Khối lượng không hợp lệ]"
                lines.append('      <c r="K{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(err_text)))
            else:
                try:
                    f_q = float(qty_val)
                    if math.isnan(f_q) or math.isinf(f_q):
                        lines.append('      <c r="K{}" t="inlineStr"><is><t>[LỖI: Khối lượng NaN]</t></is></c>'.format(r_str))
                    else:
                        lines.append('      <c r="K{}"><v>{}</v></c>'.format(r_str, _format_roundtrip_float(f_q)))
                except (ValueError, TypeError):
                    lines.append('      <c r="K{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(text_type(qty_val))))

            lines.append('      <c r="L{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(mat_key)))
            lines.append('      <c r="M{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(mat_name)))
            lines.append('      <c r="N{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(brand_val)))
            lines.append('      <c r="O{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(note_val)))
            lines.append('      <c r="P{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(type_id_val)))
            if orig_len_val is not None:
                try:
                    f_len = float(orig_len_val)
                    if math.isnan(f_len) or math.isinf(f_len):
                        lines.append('      <c r="Q{}" t="inlineStr"><is><t>[LỖI: NaN]</t></is></c>'.format(r_str))
                    else:
                        lines.append('      <c r="Q{}"><v>{}</v></c>'.format(r_str, _format_roundtrip_float(f_len)))
                except Exception:
                    lines.append('      <c r="Q{}" t="inlineStr"><is><t>{}</t></is></c>'.format(r_str, _xml_escape(text_type(orig_len_val))))
            else:
                lines.append('      <c r="Q{}" t="inlineStr"><is><t></t></is></c>'.format(r_str))
            for index, (key, title) in enumerate(MATCH_COLUMNS, 18):
                lines.append('      <c r="{}{}" t="inlineStr"><is><t>{}</t></is></c>'.format(
                    column_letter(index), r_str, _xml_escape(_clean_str(el.get(key)))))
            lines.append('    </row>')

            r_num += 1
            stt += 1

    lines.append('  </sheetData>')
    lines.append('</worksheet>')
    return "\n".join(lines).encode("utf-8"), r_num - 1


def export_material_request_workbook(system_key, header_info, raw_elements, output_path=None):
    """
    Xuất phiếu yêu cầu cung cấp vật tư độc lập theo chuẩn TASK-011:
    - Sử dụng phôi template nguyên bản (không sửa phôi).
    - Tạo sheet 'Data_Revit' chứa toàn bộ thông tin phần tử mô hình.
    - Điền sheet chính bằng các công thức Excel thật tham chiếu tới 'Data_Revit'.
    - Đánh dấu tự động tính toán lại khi mở (calcPr fullCalcOnLoad="1").
    """
    if system_key not in TEMPLATE_MAP:
        raise ValueError("Hệ thống không hợp lệ: '{}'. Chỉ hỗ trợ: {}".format(
            system_key, list(TEMPLATE_MAP.keys())
        ))

    tpl_info = TEMPLATE_MAP[system_key]
    tpl_file = os.path.join(TEMPLATE_DIR, tpl_info["file"])
    if not os.path.exists(tpl_file):
        raise ValueError("Không tìm thấy tệp tin mẫu gốc tại: {}".format(tpl_file))

    # Chuẩn bị đường dẫn đầu ra an toàn
    if not output_path:
        out_dir = os.path.abspath("outputs/material-requests")
        if not os.path.exists(out_dir):
            os.makedirs(out_dir)
        safe_no = re.sub(r"[^\w\-.]", "_", _clean_str(header_info.get("request_no", "REQ")))
        safe_sys = re.sub(r"[^\w\-.]", "_", system_key)
        filename = "Phieu_Yeu_Cau_Vat_Tu_{}_{}.xlsx".format(safe_sys, safe_no)
        output_path = os.path.join(out_dir, filename)

    output_path = os.path.abspath(output_path)

    # Bảo vệ tuyệt đối file template gốc
    norm_out = os.path.normcase(output_path)
    norm_tpl_dir = os.path.normcase(os.path.abspath(TEMPLATE_DIR))
    norm_tpl_file = os.path.normcase(os.path.abspath(tpl_file))
    if norm_out == norm_tpl_file or norm_out.startswith(norm_tpl_dir):
        raise ValueError("Không được phép xuất hoặc ghi đè trực tiếp lên tệp tin mẫu gốc: {}".format(output_path))

    parent_dir = os.path.dirname(output_path)
    if parent_dir and not os.path.exists(parent_dir):
        os.makedirs(parent_dir)

    target_sheet_name = tpl_info["sheet_name"]

    # 1. Gom nhóm danh mục vật tư
    ordered_groups = group_raw_elements_for_request(raw_elements)

    # Phân bổ nhóm theo cấu trúc section
    sections = []
    current_sec_title = None
    sec_groups = []
    for g in ordered_groups:
        title = g["group_title"]
        if title != current_sec_title:
            if current_sec_title is not None:
                sections.append((current_sec_title, sec_groups))
            current_sec_title = title
            sec_groups = [g]
        else:
            sec_groups.append(g)
    if current_sec_title is not None:
        sections.append((current_sec_title, sec_groups))

    # Tính tổng số dòng dữ liệu cần thiết trên sheet chính
    total_needed_rows = 0
    for sec_title, g_list in sections:
        total_needed_rows += 1 + len(g_list)  # 1 dòng tiêu đề nhóm + các dòng vật tư
    total_needed_rows = max(1, total_needed_rows)

    # 2. Xây dựng nội dung XML sheet 'Data_Revit'
    data_revit_xml, data_revit_last_row = build_data_revit_worksheet_xml(ordered_groups)
    data_revit_max_row = max(2, data_revit_last_row)

    # 3. Tạo file Zip tạm trong cùng thư mục (atomic replace)
    handle, temp_zip_path = tempfile.mkstemp(prefix=".pykhang-matreq-", suffix=".xlsx", dir=parent_dir)
    os.close(handle)

    try:
        with zipfile.ZipFile(tpl_file, "r") as src_zip:
            # A. Đọc và phân tích workbook.xml và workbook.xml.rels
            wb_dom = minidom.parseString(src_zip.read("xl/workbook.xml"))
            rels_dom = minidom.parseString(src_zip.read("xl/_rels/workbook.xml.rels"))

            # Xác định r:id và file của target sheet, loại bỏ các sheet mẫu rác
            sheets_node = first(wb_dom.documentElement, "sheets")
            target_r_id = None
            target_sheet_file = None
            unwanted_r_ids = set()
            unwanted_sheet_files = set()
            calc_chain_files = set()

            sheet_children = list(children(sheets_node, "sheet"))
            target_orig_index = 0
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

            # B. Thêm sheet 'Data_Revit' vào workbook.xml và rels
            # Tìm max rId hiện có để tạo rId mới không xung đột
            max_rid_num = 1
            for rel in children(rels_dom.documentElement, "Relationship"):
                r_id_str = rel.getAttribute("Id")
                m = re.search(r"\d+", r_id_str)
                if m:
                    max_rid_num = max(max_rid_num, int(m.group(0)))
            new_data_rid = "rId{}".format(max_rid_num + 1)

            # Thêm Relationship cho Data_Revit
            rel_ws_type = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
            data_ws_target = "worksheets/sheet_data_revit.xml"
            add_xml_node(rels_dom.documentElement, "Relationship", {
                "Id": new_data_rid,
                "Type": rel_ws_type,
                "Target": data_ws_target
            })

            # Thêm <sheet> trong workbook.xml
            add_xml_node(sheets_node, "sheet", {
                "name": "Data_Revit",
                "sheetId": "2",
                "r:id": new_data_rid
            })

            # Thiết lập calcPr để Excel tự động tính toán lại đầy đủ khi mở
            calc_node = first(wb_dom.documentElement, "calcPr")
            if calc_node is None:
                calc_node = add_xml_node(wb_dom.documentElement, "calcPr")
            for attr, val in [("calcMode", "auto"), ("fullCalcOnLoad", "1"), ("forceFullCalc", "1")]:
                calc_node.setAttribute(attr, val)

            # Đảm bảo activeTab="0" và firstSheet="0" để mở đúng sheet phiếu yêu cầu
            for view in wb_dom.getElementsByTagName("workbookView"):
                view.setAttribute("activeTab", "0")
                if view.hasAttribute("firstSheet"):
                    view.setAttribute("firstSheet", "0")

            # C. Đọc và cập nhật target worksheet
            sheet_dom = minidom.parseString(src_zip.read(target_sheet_file))
            sheet_wrap = WorksheetWrapper(sheet_dom)

            # Cập nhật thông tin header trên phiếu
            now_date = header_info.get("request_date") or ""
            sheet_wrap.set_cell_value("M1", header_info.get("request_no", "REQ-01"))
            sheet_wrap.set_cell_value("M2", now_date)
            sheet_wrap.set_cell_value("A4", "  HỢP ĐỒNG: " + header_info.get("contract", ""))
            sheet_wrap.set_cell_value("K4", "SM : " + header_info.get("sm_name", ""))
            sheet_wrap.set_cell_value("A5", "  CÔNG TRÌNH: " + header_info.get("project_name", ""))
            sheet_wrap.set_cell_value("K5", "PM : " + header_info.get("pm_name", ""))
            sheet_wrap.set_cell_value("A6", "  HẠNG MỤC: " + header_info.get("package", ""))
            sheet_wrap.set_cell_value("F6", "HỆ : " + header_info.get("system_code", tpl_info["system_code"]))
            sheet_wrap.set_cell_value("K6", "Thời gian sản xuất và giao hàng (Lead Time): " + header_info.get("lead_time", ""))
            sheet_wrap.set_cell_value("M7", header_info.get("delivery_date", now_date))

            first_data_row = tpl_info["first_item_row"]
            orig_footer_start = tpl_info["default_footer_row"]
            orig_available_rows = orig_footer_start - first_data_row
            delta_rows = max(0, total_needed_rows - orig_available_rows)

            # Dịch chuyển các dòng footer xuống nếu số dòng cần thiết vượt quá vùng mẫu ban đầu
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

                # Cập nhật mergeCells cho footer
                merges_node = first(sheet_wrap.root, "mergeCells")
                if merges_node:
                    for m_elem in list(children(merges_node, "mergeCell")):
                        old_ref = m_elem.getAttribute("ref")
                        new_ref = shift_range_ref(old_ref, delta_rows, orig_footer_start)
                        m_elem.setAttribute("ref", new_ref)

            # Xóa sạch toàn bộ các dòng mẫu cũ trong vùng dữ liệu (loại bỏ triệt để số liệu mẫu rác)
            new_footer_start = orig_footer_start + delta_rows
            for r_num in list(sheet_wrap.rows.keys()):
                if first_data_row <= r_num < new_footer_start:
                    r_elem = sheet_wrap.rows.pop(r_num)
                    if r_elem.parentNode == sheet_wrap.sheet_data:
                        sheet_wrap.sheet_data.removeChild(r_elem)

            # Ghi các dòng nhóm và phần tử thực tế với CÔNG THỨC THẬT tham chiếu Data_Revit
            current_write_row = first_data_row
            roman_numerals = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"]
            sec_idx = 0

            for sec_title, g_list in sections:
                # 1. Dòng tiêu đề nhóm (Roman numeral)
                sec_label = roman_numerals[sec_idx % len(roman_numerals)]
                sec_idx += 1
                sheet_wrap.set_cell_value("A" + text_type(current_write_row), sec_label, style=1)
                sheet_wrap.set_cell_value("B" + text_type(current_write_row), sec_title, style=1)
                for c_idx in range(3, 16):
                    sheet_wrap.set_cell_value(column_letter(c_idx) + text_type(current_write_row), "")
                current_write_row += 1

                # 2. Các dòng vật tư trong nhóm
                for item_idx, itm in enumerate(g_list, 1):
                    r_str = text_type(current_write_row)
                    mat_key = itm["key"]

                    # Cột A: STT
                    sheet_wrap.set_cell_value("A" + r_str, item_idx)

                    # Cột O: Mã tra cứu ổn định (Key) - nằm ngoài print area
                    sheet_wrap.set_cell_value("O" + r_str, mat_key)

                    # Cột B: Tên hàng - Quy cách - Model bằng công thức INDEX/MATCH có bảo vệ missing key & ""
                    # =IF(OR(O..="",COUNTIF(Data_Revit!$L$2:$L$N,O..)=0),"",INDEX(Data_Revit!$M$2:$M$N,MATCH(O..,Data_Revit!$L$2:$L$N,0))&"")
                    f_name = 'IF(OR(O{0}="",COUNTIF(Data_Revit!$L$2:$L${1},O{0})=0),"",INDEX(Data_Revit!$M$2:$M${1},MATCH(O{0},Data_Revit!$L$2:$L${1},0))&"")'.format(
                        r_str, data_revit_max_row
                    )
                    sheet_wrap.set_cell_value("B" + r_str, itm["name"], formula=f_name)

                    # Cột C: Nhãn hiệu / Xuất xứ bằng công thức INDEX/MATCH có bảo vệ missing key & "" (ngăn trống thành 0)
                    # =IF(OR(O..="",COUNTIF(Data_Revit!$L$2:$L$N,O..)=0),"",INDEX(Data_Revit!$N$2:$N$N,MATCH(O..,Data_Revit!$L$2:$L$N,0))&"")
                    f_brand = 'IF(OR(O{0}="",COUNTIF(Data_Revit!$L$2:$L${1},O{0})=0),"",INDEX(Data_Revit!$N$2:$N${1},MATCH(O{0},Data_Revit!$L$2:$L${1},0))&"")'.format(
                        r_str, data_revit_max_row
                    )
                    sheet_wrap.set_cell_value("C" + r_str, itm["brand"], formula=f_brand)

                    # Cột D: ĐVT bằng công thức INDEX/MATCH có bảo vệ missing key & ""
                    # =IF(OR(O..="",COUNTIF(Data_Revit!$L$2:$L$N,O..)=0),"",INDEX(Data_Revit!$J$2:$J$N,MATCH(O..,Data_Revit!$L$2:$L$N,0))&"")
                    f_unit = 'IF(OR(O{0}="",COUNTIF(Data_Revit!$L$2:$L${1},O{0})=0),"",INDEX(Data_Revit!$J$2:$J${1},MATCH(O{0},Data_Revit!$L$2:$L${1},0))&"")'.format(
                        r_str, data_revit_max_row
                    )
                    sheet_wrap.set_cell_value("D" + r_str, itm["unit"], formula=f_unit)

                    # Cột E: BOQ [5], F: BV Duyệt [6], G: Phát sinh [7], H: Đã cấp [8] (để trống)
                    sheet_wrap.set_cell_value("E" + r_str, "")
                    sheet_wrap.set_cell_value("F" + r_str, "")
                    sheet_wrap.set_cell_value("G" + r_str, "")
                    sheet_wrap.set_cell_value("H" + r_str, "")

                    # Cột I: Đề nghị đợt này (I) [9] bằng CÔNG THỨC SUMIF có bảo vệ recalculation (R6):
                    # Nếu nhóm chứa bất kỳ phần tử nào có khối lượng lỗi/text (COUNTIFS >=0 < COUNTIF),
                    # công thức trả về "[LỖI: Khối lượng không hợp lệ]", tuyệt đối không trả về 0 hay partial sum!
                    f_qty = (
                        'IF(OR(O{0}="",COUNTIF(Data_Revit!$L$2:$L${1},O{0})=0),"",'
                        'IF(COUNTIFS(Data_Revit!$L$2:$L${1},O{0},Data_Revit!$K$2:$K${1},">=0")<COUNTIF(Data_Revit!$L$2:$L${1},O{0}),'
                        '"[LỖI: Khối lượng không hợp lệ]",'
                        'SUMIF(Data_Revit!$L$2:$L${1},O{0},Data_Revit!$K$2:$K${1})))'
                    ).format(r_str, data_revit_max_row)
                    sheet_wrap.set_cell_value("I" + r_str, itm["total_qty"], formula=f_qty)

                    # Cột J: Tồn kho thực tế (J) [10] (để trống cho người dùng nhập thực tế)
                    sheet_wrap.set_cell_value("J" + r_str, "")

                    # Cột K: Khối lượng phải mua (K) [11] = IF(OR(ISBLANK(I),I=""),"",IF(ISNUMBER(I),IF(OR(ISBLANK(J),J=""),I,I-J),I))
                    f_buy = 'IF(OR(ISBLANK(I{0}),I{0}=""),"",IF(ISNUMBER(I{0}),IF(OR(ISBLANK(J{0}),J{0}=""),I{0},I{0}-J{0}),I{0}))'.format(r_str)
                    sheet_wrap.set_cell_value("K" + r_str, itm["total_qty"], formula=f_buy)

                    # Cột L: Đơn giá dự toán (L) [12] (để trống)
                    sheet_wrap.set_cell_value("L" + r_str, "")

                    # Cột M: Thành tiền (M) [13] = IF(OR(ISBLANK(K),K="",ISBLANK(L),L=""),"",IF(ISNUMBER(K),K*L,""))
                    f_amount = 'IF(OR(ISBLANK(K{0}),K{0}="",ISBLANK(L{0}),L{0}=""),"",IF(ISNUMBER(K{0}),K{0}*L{0},""))'.format(r_str)
                    sheet_wrap.set_cell_value("M" + r_str, "", formula=f_amount)

                    # Cột N: Ghi chú [14] - hiển thị chẩn đoán lỗi nếu có
                    notes_str = "; ".join(itm.get("error_diagnostics", []))
                    sheet_wrap.set_cell_value("N" + r_str, notes_str)

                    current_write_row += 1

            # D. Quản lý DefinedNames:
            # - Giữ lại DefinedNames thuộc về target sheet, remap localSheetId về "0"
            # - Dịch chuyển print_area theo delta_rows
            # - Loại bỏ các definedNames của các sheet rác bị xóa
            orig_target_str = text_type(target_orig_index)
            for def_names_node in list(children(wb_dom.documentElement, "definedNames")):
                for d in list(children(def_names_node, "definedName")):
                    d_text = d.firstChild.nodeValue if d.firstChild else ""
                    d_sheet_id = d.getAttribute("localSheetId")

                    belongs_to_target = False
                    if target_sheet_name in d_text:
                        belongs_to_target = True
                    elif d_sheet_id == orig_target_str:
                        belongs_to_target = True

                    is_unwanted = False
                    for u_name in ["Kangatang", "Bill 10_TBVS"]:
                        if u_name in d_text:
                            is_unwanted = True
                            break

                    if is_unwanted or not belongs_to_target:
                        def_names_node.removeChild(d)
                    else:
                        d.setAttribute("localSheetId", "0")
                        if d.getAttribute("name") == "_xlnm.Print_Area":
                            new_text = shift_range_ref(d_text, delta_rows, orig_footer_start)
                            if d.firstChild:
                                d.firstChild.nodeValue = new_text

            # E. Ghi file zip hoàn chỉnh
            with zipfile.ZipFile(temp_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as dst_zip:
                # Ghi các file nguyên bản ngoại trừ những file được thay thế/loại bỏ
                for item in src_zip.infolist():
                    name = item.filename
                    if name in unwanted_sheet_files or name in calc_chain_files:
                        continue
                    if name == "xl/workbook.xml":
                        dst_zip.writestr(name, wb_dom.toxml(encoding="utf-8"))
                    elif name == "xl/_rels/workbook.xml.rels":
                        dst_zip.writestr(name, rels_dom.toxml(encoding="utf-8"))
                    elif name == target_sheet_file:
                        dst_zip.writestr(name, sheet_dom.toxml(encoding="utf-8"))
                    elif name == "[Content_Types].xml":
                        ct_dom = minidom.parseString(src_zip.read(name))
                        # Thêm Override cho sheet_data_revit.xml nếu chưa có
                        data_part_name = "/xl/worksheets/sheet_data_revit.xml"
                        has_part = False
                        for ov in ct_dom.getElementsByTagName("Override"):
                            if ov.getAttribute("PartName") == data_part_name:
                                has_part = True
                                break
                        if not has_part:
                            add_xml_node(ct_dom.documentElement, "Override", {
                                "PartName": data_part_name,
                                "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
                            })
                        dst_zip.writestr(name, ct_dom.toxml(encoding="utf-8"))
                    else:
                        dst_zip.writestr(item, src_zip.read(name))

                # Ghi nội dung mới cho sheet Data_Revit
                dst_zip.writestr("xl/worksheets/sheet_data_revit.xml", data_revit_xml)

        # Di chuyển tệp tin tạm sang đích đến cuối cùng bằng atomic replace (bảo toàn file cũ nếu lỗi)
        _atomic_replace_file(temp_zip_path, output_path)

    finally:
        if os.path.exists(temp_zip_path):
            try:
                os.remove(temp_zip_path)
            except Exception:
                pass

    # Thu thập kết quả và tính SHA256
    with open(output_path, "rb") as f_out:
        out_bytes = f_out.read()
        out_sha = hashlib.sha256(out_bytes).hexdigest()

    return {
        "output_path": output_path,
        "items_count": len(ordered_groups),
        "elements_count": sum(len(g["elements"]) for g in ordered_groups),
        "size_bytes": len(out_bytes),
        "sha256": out_sha,
        "system_key": system_key,
        "sheet_name": target_sheet_name,
        "data_sheet_name": "Data_Revit"
    }
