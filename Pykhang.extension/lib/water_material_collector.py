# -*- coding: utf-8 -*-
"""
water_material_collector.py — Trích xuất hình học/thuộc tính từ mô hình Revit,
ánh xạ theo ma trận quy cách, tổng hợp khối lượng và quản lý bản chụp/lịch sử phiếu vật tư.
Tương thích hoàn toàn cả IronPython 2.7 (Revit 2025) và CPython 3 (Kiểm thử mô phỏng).
"""
from __future__ import unicode_literals
import copy
import datetime
import fnmatch
import hashlib
import json
import math
import re
import sys

# Hỗ trợ chuỗi tương thích Python 2/3
if sys.version_info[0] < 3:
    text_type = unicode
    string_types = (str, unicode)
else:
    text_type = str
    string_types = (str,)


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


def _is_finite_num(val):
    if val is None:
        return False
    if isinstance(val, (int, float)):
        return not (math.isnan(val) or math.isinf(val))
    try:
        f = float(_clean_str(val).replace(",", "."))
        return not (math.isnan(f) or math.isinf(f))
    except (ValueError, TypeError):
        return False


def _clean_num(val, fallback=None):
    if val is None:
        return fallback
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            return fallback
        return int(val) if float(val).is_integer() else float(val)
    s = _clean_str(val).replace(",", ".")
    if not s:
        return fallback
    try:
        f = float(s)
        if math.isnan(f) or math.isinf(f):
            return fallback
        return int(f) if f.is_integer() else f
    except (ValueError, TypeError):
        return fallback


def validate_and_convert_numeric(val, field_name="Số lượng", allow_negative=False, allow_blank=True, default=None):
    """
    Xác thực và chuyển đổi giá trị số cho các trường cung ứng:
    - Nếu None hoặc chuỗi rỗng: nếu allow_blank trả về default (None), ngược lại ném ValueError.
    - Hỗ trợ cả dấu phẩy ',' và dấu chấm '.' thập phân (VD: '12,5' -> 12.5).
    - Bác bỏ chuỗi không hợp lệ, NaN, Infinity với ValueError rõ ràng để UI hiển thị thông báo.
    - Nếu không allow_negative và giá trị < 0: ném ValueError.
    - Trả về int nếu phần thập phân bằng 0 (VD: 12.0 -> 12), float nếu có số lẻ (12.5).
    """
    if val is None:
        if allow_blank:
            return default
        raise ValueError("Trường '{}' không được để trống.".format(field_name))

    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            raise ValueError("Trường '{}' có giá trị không hợp lệ (NaN/Infinity).".format(field_name))
        if not allow_negative and val < 0:
            raise ValueError("Trường '{}' phải là số không âm (giá trị hiện tại: '{}').".format(field_name, val))
        return int(val) if float(val).is_integer() else float(val)

    s = _clean_str(val)
    if not s:
        if allow_blank:
            return default
        raise ValueError("Trường '{}' không được để trống.".format(field_name))

    s_norm = s.replace(",", ".")
    try:
        f = float(s_norm)
        if math.isnan(f) or math.isinf(f):
            raise ValueError()
    except Exception:
        raise ValueError("Giá trị nhập '{}' cho trường '{}' không phải là số hợp lệ.".format(s, field_name))

    if not allow_negative and f < 0:
        raise ValueError("Trường '{}' phải là số không âm (giá trị hiện tại: '{}').".format(field_name, s))

    return int(f) if f.is_integer() else f


def _whole_dn(dn_val):
    """Làm tròn đường kính danh định DN về số nguyên gần nhất."""
    if dn_val is None:
        return None
    try:
        f = float(dn_val)
        return int(round(f))
    except Exception:
        return None


def _system_matches(elem_sys_name, filter_text, sys_type_name="", target_system_type=""):
    """
    Kiểm tra phần tử có thuộc hệ thống yêu cầu hay không.
    Ưu tiên so khớp chính xác theo PipingSystemType đã chọn trên UI (target_system_type).
    Nếu không chọn hoặc là fallback, so khớp theo danh sách từ khóa filter_text.
    """
    if target_system_type and not target_system_type.startswith("<"):
        t_clean = _clean_str(target_system_type).strip().lower()
        s_clean = _clean_str(sys_type_name).strip().lower()
        e_clean = _clean_str(elem_sys_name).strip().lower()
        if s_clean and (s_clean == t_clean or t_clean in s_clean):
            return True
        if e_clean and (e_clean == t_clean or t_clean in e_clean):
            return True
        if s_clean or e_clean:
            return False

    if not filter_text or not filter_text.strip():
        return True
    elem_str = (_clean_str(sys_type_name) + " " + _clean_str(elem_sys_name)).upper()
    tokens = [t.strip().upper() for t in filter_text.split(",") if t.strip()]
    if not tokens:
        return True
    for tok in tokens:
        if tok in elem_str:
            return True
    return False


def _material_matches(element_type_name, catalog_mat, catalog_pipe_types=None, pipe_type_id=None, bound_type_id=None, bound_type_uid=None, element_type_uid=None):
    """
    Kiểm tra tính tương thích loại đối tượng/vật liệu giữa phần tử Revit và mục catalog.
    1. So khớp định danh tường minh: nếu catalog có bound_type_id hoặc bound_type_uid,
       bắt buộc phải khớp đúng ElementId / UniqueId của loại đối tượng trong mô hình.
    2. Nếu catalog có pipe_types là danh sách tên loại đã xác nhận: so khớp chính xác tên loại.
       TUYỆT ĐỐI KHÔNG tách chữ số từ tên quy cách tùy ý để suy diễn ElementId.
    3. Ngăn chặn việc phân loại sai vật liệu (Đồng vs Thép vs Nhựa).
    4. Nếu chưa có liên kết loại tường minh và không khớp tên loại đã xác nhận: trả về False
       (để phần tử ở trạng thái PENDING thay vì tự tiện gán nhầm).
    """
    t_name = _clean_str(element_type_name).strip().lower()
    c_mat = _clean_str(catalog_mat).strip().lower()

    # Nhận diện kim loại màu / đồng
    is_copper_elem = ("copper" in t_name or "đồng" in t_name or "dong" in t_name)
    is_steel_cat = ("thép" in c_mat or "steel" in c_mat or "a53" in c_mat or "bs 1387" in c_mat)
    if is_copper_elem and is_steel_cat:
        return False

    is_plastic_elem = ("upvc" in t_name or "ppr" in t_name or "hdpe" in t_name or "nhựa" in t_name or "pvc" in t_name)
    if is_plastic_elem and is_steel_cat:
        return False

    # 1. So khớp liên kết tường minh theo ID hoặc UID (ưu tiên cao nhất)
    if bound_type_id is not None and pipe_type_id is not None:
        try:
            return int(bound_type_id) == int(pipe_type_id)
        except (ValueError, TypeError):
            pass

    if bound_type_uid and element_type_uid:
        return _clean_str(bound_type_uid).lower() == _clean_str(element_type_uid).lower()

    # 2. So khớp theo danh sách pipe_types đã được xác nhận
    if catalog_pipe_types and isinstance(catalog_pipe_types, (list, tuple)):
        for pattern in catalog_pipe_types:
            pat_str = _clean_str(pattern).strip().lower()
            if not pat_str:
                continue
            if pat_str == t_name or fnmatch.fnmatch(t_name, pat_str):
                return True
            # Nếu pattern là chuỗi số nguyên thuần túy do người dùng cấu hình ElementId
            if pat_str.isdigit() and pipe_type_id is not None:
                try:
                    if int(pat_str) == int(pipe_type_id):
                        return True
                except (ValueError, TypeError):
                    pass
        return False

    # 3. Nếu catalog không chỉ định ràng buộc loại nào (không có pipe_types lẫn bound_type_id):
    # Kiểm tra tính tương thích vật liệu cơ bản (ngăn chặn phân loại sai Đồng vs Thép vs Nhựa)
    if is_copper_elem and not ("copper" in c_mat or "đồng" in c_mat):
        return False
    if is_plastic_elem and not ("upvc" in c_mat or "ppr" in c_mat or "hdpe" in c_mat or "nhựa" in c_mat or "pvc" in c_mat):
        return False

    return True


class WaterElementItem(object):
    """Đại diện cho một phần tử MEP thu thập từ mô hình."""
    def __init__(self, element_id, category, system_name, pipe_type, dn, dn2=None, angle=None, length_m=0.0, family_type="", raw_element=None, unique_id="", system_type_name="", pipe_type_id=None, ports=None, type_uid=""):
        self.element_id = element_id
        self.unique_id = unique_id or str(element_id)
        self.category = category  # 'Pipe', 'Elbow', 'Tee', 'Transition', 'Coupling', 'Cap', 'Valve', 'Equipment'
        self.system_name = system_name
        self.system_type_name = system_type_name
        self.sys_type_name = system_type_name
        self.pipe_type = pipe_type
        self.pipe_type_name = pipe_type
        self.pipe_type_id = pipe_type_id
        self.type_uid = type_uid
        self.dn = _whole_dn(dn)
        self.dn2 = _whole_dn(dn2)
        self.angle = int(round(float(angle))) if angle is not None else None
        self.length_m = round(float(length_m), 3) if length_m else 0.0
        self.raw_length_m = self.length_m  # Bảo toàn chiều dài đo đạc thô riêng biệt
        self.family_type = family_type
        self.raw_element = raw_element
        self.ports = tuple(ports) if ports else ()

        # Trạng thái ánh xạ
        self.status = "PENDING"  # 'READY', 'PENDING', 'EXCLUDED'
        self.exclusion_reason = ""
        self.matched_catalog_item = None
        self.group_name = ""
        self.spec_name = ""
        self.brand_origin = ""
        self.unit = "Cái" if category != "Pipe" else "m"
        self.item_code = ""


def collect_raw_elements_from_revit(doc, scope="selection", system_filter="", system_type="", pipe_type="", pipe_type_id=None):
    """
    Thu thập các phần tử ống và phụ kiện từ mô hình Revit đang mở.
    Không ghi hay thay đổi mô hình (Read-only).
    """
    collected = []
    if doc is None:
        return collected

    try:
        from pyrevit import DB, revit
        from unit_converter import feet_to_mm
    except ImportError:
        return collected

    target_cats = [
        DB.BuiltInCategory.OST_PipeCurves,
        DB.BuiltInCategory.OST_PipeFitting,
        DB.BuiltInCategory.OST_PipeAccessory,
        DB.BuiltInCategory.OST_MechanicalEquipment
    ]
    cat_filter = None
    try:
        from System.Collections.Generic import List
        net_cats = List[DB.BuiltInCategory]()
        for tc in target_cats:
            net_cats.Add(tc)
        cat_filter = DB.ElementMulticategoryFilter(net_cats)
    except Exception:
        cat_filter = None

    candidate_elements = []
    try:
        if scope == "selection":
            uidoc = revit.uidoc
            if uidoc:
                sel_ids = uidoc.Selection.GetElementIds()
                for eid in sel_ids:
                    elem = doc.GetElement(eid)
                    if elem is not None:
                        candidate_elements.append(elem)
        elif scope == "view":
            active_view = doc.ActiveView
            if active_view:
                col = DB.FilteredElementCollector(doc, active_view.Id)
                if cat_filter is not None:
                    col = col.WherePasses(cat_filter)
                candidate_elements = list(col.WhereElementIsNotElementType())
        else:  # project
            col = DB.FilteredElementCollector(doc)
            if cat_filter is not None:
                col = col.WherePasses(cat_filter)
            candidate_elements = list(col.WhereElementIsNotElementType())
    except Exception:
        return collected

    for elem in candidate_elements:
        try:
            cat_id = (int(elem.Category.Id.Value) if hasattr(elem.Category.Id, "Value") else int(elem.Category.Id.IntegerValue)) if (hasattr(elem, "Category") and elem.Category) else None
            elem_id = int(elem.Id.Value) if hasattr(elem.Id, "Value") else int(elem.Id.IntegerValue)
            unique_id = elem.UniqueId if hasattr(elem, "UniqueId") else str(elem_id)

            # Lấy thông tin System Name & System Type
            sys_name = ""
            sys_type_name = ""
            sys_type_id = None
            try:
                p_sys = elem.get_Parameter(DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM)
                if p_sys and p_sys.AsElementId() != DB.ElementId.InvalidElementId:
                    st_id = p_sys.AsElementId()
                    sys_type_id = int(st_id.Value) if hasattr(st_id, "Value") else int(st_id.IntegerValue)
                    st_elem = doc.GetElement(st_id)
                    if st_elem:
                        p_t = st_elem.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
                        sys_type_name = p_t.AsString() if p_t else ""
                        if not sys_type_name:
                            p2 = st_elem.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
                            sys_type_name = p2.AsString() if p2 else str(sys_type_id)
                        sys_name = sys_type_name
            except Exception:
                pass
            if not sys_name:
                try:
                    p_sn = elem.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_NAME_PARAM)
                    if p_sn:
                        sys_name = p_sn.AsString() or ""
                except Exception:
                    pass

            # Lấy Pipe Type Name & ID & UID
            pipe_type_name = ""
            pipe_type_id = None
            type_uid = ""
            try:
                type_id = elem.GetTypeId()
                if type_id != DB.ElementId.InvalidElementId:
                    pipe_type_id = int(type_id.Value) if hasattr(type_id, "Value") else int(type_id.IntegerValue)
                    t_elem = doc.GetElement(type_id)
                    if t_elem:
                        type_uid = t_elem.UniqueId if hasattr(t_elem, "UniqueId") else ""
                        p_pt = t_elem.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
                        pipe_type_name = p_pt.AsString() if p_pt else ""
                        if not pipe_type_name:
                            p2 = t_elem.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
                            pipe_type_name = p2.AsString() if p2 else ""
                        if not pipe_type_name:
                            pipe_type_name = DB.Element.Name.__get__(t_elem)
            except Exception:
                pass

            # Lấy Family/Type
            fam_type_name = ""
            try:
                if hasattr(elem, "Symbol") and elem.Symbol:
                    fam_name = elem.Symbol.Family.Name
                    t_name = DB.Element.Name.__get__(elem.Symbol)
                    fam_type_name = "{} : {}".format(fam_name, t_name)
                    if not type_uid and hasattr(elem.Symbol, "UniqueId"):
                        type_uid = elem.Symbol.UniqueId
                else:
                    fam_type_name = pipe_type_name
            except Exception:
                fam_type_name = pipe_type_name

            # 1. ỐNG NƯỚC (OST_PipeCurves)
            if cat_id == int(DB.BuiltInCategory.OST_PipeCurves):
                p_len = elem.get_Parameter(DB.BuiltInParameter.CURVE_ELEM_LENGTH)
                length_ft = p_len.AsDouble() if p_len else 0.0
                length_m = feet_to_mm(length_ft) / 1000.0 if length_ft > 0 else 0.0

                p_dia = elem.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
                dia_ft = p_dia.AsDouble() if p_dia else 0.0
                dn = _whole_dn(feet_to_mm(dia_ft)) if dia_ft > 0 else 0

                item = WaterElementItem(
                    element_id=elem_id,
                    unique_id=unique_id,
                    category="Pipe",
                    system_name=sys_name,
                    system_type_name=sys_type_name,
                    pipe_type=pipe_type_name,
                    pipe_type_id=pipe_type_id,
                    type_uid=type_uid,
                    dn=dn,
                    length_m=length_m,
                    family_type=fam_type_name,
                    raw_element=elem,
                    ports=(dn, dn)
                )
                collected.append(item)

            # 2. PHỤ KIỆN ỐNG (OST_PipeFitting)
            elif cat_id == int(DB.BuiltInCategory.OST_PipeFitting):
                part_type = "Fitting"
                try:
                    p_pt = elem.Symbol.Family.get_Parameter(DB.BuiltInParameter.FAMILY_CONTENT_PART_TYPE)
                    if p_pt:
                        pt_int = p_pt.AsInteger()
                        if hasattr(DB, "PartType"):
                            if pt_int == int(DB.PartType.Elbow):
                                part_type = "Elbow"
                            elif pt_int in (int(DB.PartType.Tee), int(DB.PartType.Wye)):
                                part_type = "Tee"
                            elif pt_int in (int(DB.PartType.Transition), int(DB.PartType.Offset)):
                                part_type = "Transition"
                            elif pt_int in (int(DB.PartType.Cap), int(DB.PartType.EndCap)):
                                part_type = "Cap"
                            elif pt_int in (int(DB.PartType.Union), int(DB.PartType.PipeMechanicalCoupling), int(DB.PartType.PipeFlange)):
                                part_type = "Coupling"
                            elif pt_int == int(DB.PartType.Cross):
                                part_type = "Cross"
                        else:
                            if pt_int == 5:
                                part_type = "Elbow"
                            elif pt_int in (6, 24):
                                part_type = "Tee"
                            elif pt_int in (7, 12):
                                part_type = "Transition"
                            elif pt_int in (9, 53):
                                part_type = "Cap"
                            elif pt_int in (13, 32, 60):
                                part_type = "Coupling"
                            elif pt_int == 8:
                                part_type = "Cross"
                except Exception:
                    pass

                # Nếu chưa xác định được rõ ràng, đối chiếu theo từ khóa tên Family
                if part_type == "Fitting":
                    fam_lower = fam_type_name.lower()
                    if "elbow" in fam_lower or "cút" in fam_lower or "co" in fam_lower or "lơi" in fam_lower:
                        part_type = "Elbow"
                    elif "tee" in fam_lower or "tê" in fam_lower or "y " in fam_lower or "wye" in fam_lower:
                        part_type = "Tee"
                    elif "transition" in fam_lower or "reducer" in fam_lower or "giảm" in fam_lower or "côn" in fam_lower:
                        part_type = "Transition"
                    elif "cap" in fam_lower or "bít" in fam_lower:
                        part_type = "Cap"
                    elif "coupling" in fam_lower or "măng xông" in fam_lower or "socket" in fam_lower or "nối" in fam_lower or "flange" in fam_lower or "bích" in fam_lower:
                        part_type = "Coupling"

                dns = []
                try:
                    c_set = elem.MEPModel.ConnectorManager.Connectors
                    for c in c_set:
                        if c.Shape == DB.ConnectorProfileType.Round:
                            dns.append(_whole_dn(feet_to_mm(c.Radius * 2.0)))
                except Exception:
                    pass
                dns.sort(reverse=True)

                dn_main = dns[0] if dns else 0
                dn_sub = dns[1] if len(dns) > 1 and dns[1] != dn_main else None

                angle_deg = None
                if part_type == "Elbow":
                    try:
                        p_ang = elem.get_Parameter(DB.BuiltInParameter.RBS_PIPE_BEND_ANGLE_PARAM)
                        if p_ang:
                            angle_deg = round(math.degrees(p_ang.AsDouble()))
                    except Exception:
                        pass

                item = WaterElementItem(
                    element_id=elem_id,
                    unique_id=unique_id,
                    category=part_type,
                    system_name=sys_name,
                    system_type_name=sys_type_name,
                    pipe_type=pipe_type_name,
                    pipe_type_id=pipe_type_id,
                    type_uid=type_uid,
                    dn=dn_main,
                    dn2=dn_sub,
                    angle=angle_deg,
                    family_type=fam_type_name,
                    raw_element=elem,
                    ports=tuple(dns)
                )
                collected.append(item)

            # 3. VAN VÀ THIẾT BỊ PHỤ (OST_PipeAccessory)
            elif cat_id == int(DB.BuiltInCategory.OST_PipeAccessory):
                dns = []
                try:
                    c_set = elem.MEPModel.ConnectorManager.Connectors
                    for c in c_set:
                        if c.Shape == DB.ConnectorProfileType.Round:
                            dns.append(_whole_dn(feet_to_mm(c.Radius * 2.0)))
                except Exception:
                    pass
                dn_val = dns[0] if dns else 0
                item = WaterElementItem(
                    element_id=elem_id,
                    unique_id=unique_id,
                    category="Valve",
                    system_name=sys_name,
                    system_type_name=sys_type_name,
                    pipe_type=pipe_type_name,
                    pipe_type_id=pipe_type_id,
                    type_uid=type_uid,
                    dn=dn_val,
                    family_type=fam_type_name,
                    raw_element=elem,
                    ports=tuple(dns)
                )
                collected.append(item)

            # 4. THIẾT BỊ CƠ ĐIỆN (OST_MechanicalEquipment)
            elif cat_id == int(DB.BuiltInCategory.OST_MechanicalEquipment):
                item = WaterElementItem(
                    element_id=elem_id,
                    unique_id=unique_id,
                    category="Equipment",
                    system_name=sys_name,
                    system_type_name=sys_type_name,
                    pipe_type=pipe_type_name,
                    pipe_type_id=pipe_type_id,
                    type_uid=type_uid,
                    dn=0,
                    family_type=fam_type_name,
                    raw_element=elem,
                    ports=()
                )
                collected.append(item)

        except Exception as ex:
            # Ghi nhận lỗi phần tử nguồn thay vì âm thầm nuốt lỗi
            try:
                err_eid = elem.Id.Value if hasattr(elem.Id, "Value") else elem.Id.IntegerValue
                err_uid = elem.UniqueId if hasattr(elem, "UniqueId") else str(err_eid)
            except Exception:
                err_eid = 0
                err_uid = "0"
            err_item = WaterElementItem(
                element_id=err_eid,
                unique_id=err_uid,
                category="Unresolved",
                system_name="",
                pipe_type="",
                dn=0,
                family_type=""
            )
            err_item.status = "EXCLUDED"
            err_item.exclusion_reason = "Lỗi trích xuất thuộc tính phần tử: {}".format(ex)
            collected.append(err_item)

    return collected


def process_and_map_elements(elements, water_system_config):
    """
    Ánh xạ các phần tử đã thu thập với ma trận quy cách của hệ thống.
    Đảm bảo:
    - Loại trừ các phần tử trùng lặp (Deduplication).
    - Phân biệt rõ loại vật liệu / loại ống (không cho phép ống đồng khớp với catalog thép đen).
    - Phát hiện xung đột / đa nghĩa (Ambiguity detection).
    - Phân loại rõ ràng thành READY, PENDING, EXCLUDED với lý do chi tiết.
    """
    sys_filter = water_system_config.get("system_filter", "")
    target_system_type = water_system_config.get("system_type", "") or water_system_config.get("target_system_type", "")
    target_pipe_type = water_system_config.get("pipe_type", "") or water_system_config.get("target_pipe_type", "")
    target_pipe_type_id = water_system_config.get("target_pipe_type_id")
    catalog_items = water_system_config.get("catalog_items", [])
    sys_display = water_system_config.get("display_name", "Hệ thống")
    classified_types = set(
        _clean_str(row.get("system_type_name")).strip()
        for row in (water_system_config.get("system_types") or [])
        if isinstance(row, dict) and row.get("system_type_name")
    )

    ready_items = []
    pending_items = []
    excluded_items = []

    seen_ids = set()

    for item in elements:
        # 1. Deduplication
        if item.element_id in seen_ids:
            item.status = "EXCLUDED"
            item.exclusion_reason = "Phần tử bị trùng lặp trong phạm vi thu thập (ID: {})".format(item.element_id)
            excluded_items.append(item)
            continue
        seen_ids.add(item.element_id)

        # 2. Kiểm tra hệ: ưu tiên danh sách System Type đã phân loại trong MEP Setting,
        #    chỉ dùng bộ lọc chữ cũ khi hệ chưa được phân loại.
        if classified_types:
            in_system = _clean_str(getattr(item, "system_type_name", "")).strip() in classified_types
        else:
            in_system = _system_matches(item.system_name, sys_filter, sys_type_name=getattr(item, "system_type_name", ""), target_system_type=target_system_type)
        if not in_system:
            item.status = "EXCLUDED"
            item.exclusion_reason = "Hệ thống '{}' không nằm trong bộ lọc / loại hệ của {}".format(
                item.system_name or getattr(item, "system_type_name", "") or "Chưa đặt tên hệ", sys_display
            )
            excluded_items.append(item)
            continue

        # 2b. Kiểm tra loại ống nếu được chọn cụ thể trên giao diện
        if target_pipe_type and not target_pipe_type.startswith("<"):
            p_clean = _clean_str(target_pipe_type).strip().lower()
            if item.category == "Pipe":
                item_pt = _clean_str(item.pipe_type).strip().lower()
                id_matches = False
                if target_pipe_type_id not in (None, "") and getattr(item, "pipe_type_id", None) not in (None, ""):
                    try:
                        id_matches = (int(getattr(item, "pipe_type_id")) == int(target_pipe_type_id))
                    except (ValueError, TypeError):
                        id_matches = (str(getattr(item, "pipe_type_id")) == str(target_pipe_type_id))
                name_matches = (item_pt == p_clean)
                if not (id_matches or name_matches):
                    item.status = "EXCLUDED"
                    item.exclusion_reason = "Loại ống '{}' không thuộc loại ống được chọn ({}) của {}".format(
                        item.pipe_type or "Chưa rõ", target_pipe_type, sys_display
                    )
                    excluded_items.append(item)
                    continue

        # 3. Kiểm tra tính hợp lệ về chiều dài của ống
        if item.category == "Pipe" and item.length_m <= 0.001:
            item.status = "EXCLUDED"
            item.exclusion_reason = "Đoạn ống có chiều dài không hợp lệ (<= 0m)"
            excluded_items.append(item)
            continue

        # 4. Tìm kiếm các mục catalog khớp tiêu chí
        matching_candidates = []
        for cat_item in catalog_items:
            c_cat = cat_item.get("category")
            c_dn = _whole_dn(cat_item.get("dn"))
            c_dn2 = _whole_dn(cat_item.get("dn2"))
            c_angle = cat_item.get("angle")
            c_mat = cat_item.get("material", "")
            c_pts = cat_item.get("pipe_types", [])

            if c_cat != item.category:
                continue

            if c_dn != item.dn:
                continue

            # Kiểm tra dn2 (cho côn giảm / tê giảm)
            if item.category == "Transition":
                # Đối với côn thu, kiểm tra cặp connector tuple (dn, dn2)
                if c_dn is not None and c_dn2 is not None:
                    p_set = set([item.dn, item.dn2]) if item.dn2 is not None else set([item.dn])
                    c_set = set([c_dn, c_dn2])
                    if p_set != c_set:
                        continue
            elif item.dn2 is not None and c_dn2 is not None:
                if item.dn2 != c_dn2:
                    continue

            # Kiểm tra góc (cho co / lơi)
            if item.angle is not None and c_angle is not None:
                if abs(item.angle - c_angle) > 5:
                    continue

            # Kiểm tra tính tương thích vật liệu/loại ống và identity binding
            b_tid = cat_item.get("bound_type_id")
            b_uid = cat_item.get("bound_type_uid")
            e_tid = getattr(item, "pipe_type_id", None)
            e_uid = getattr(item, "type_uid", None)

            if not _material_matches(
                item.pipe_type or item.family_type,
                c_mat,
                c_pts,
                pipe_type_id=e_tid,
                bound_type_id=b_tid,
                bound_type_uid=b_uid,
                element_type_uid=e_uid
            ):
                continue

            matching_candidates.append(cat_item)

        if len(matching_candidates) == 1:
            matched = matching_candidates[0]
            item.status = "READY"
            item.matched_catalog_item = matched
            item.group_name = matched.get("group", "Vật tư quy cách")
            item.spec_name = matched.get("name", "")
            item.brand_origin = matched.get("brand", "")
            item.unit = matched.get("unit", "Cái" if item.category != "Pipe" else "m")
            item.item_code = matched.get("code", "")
            ready_items.append(item)
        elif len(matching_candidates) > 1:
            # Phát hiện xung đột / trùng lặp mẫu
            item.status = "PENDING"
            item.exclusion_reason = "Trùng lặp quy cách: có {} mẫu catalog cùng khớp (Cần phân biệt rõ mã hiệu/vật liệu)".format(
                len(matching_candidates)
            )
            item.group_name = "Cần giải quyết xung đột ({})".format(item.category)
            item.spec_name = "Xung đột quy cách: DN{} {}".format(item.dn, item.pipe_type or "")
            pending_items.append(item)
        else:
            # Không tìm thấy mục catalog nào khớp
            item.status = "PENDING"
            desc_parts = [item.category]
            if item.dn:
                desc_parts.append("DN{}".format(item.dn))
            if item.dn2:
                desc_parts.append("/DN{}".format(item.dn2))
            if item.angle:
                desc_parts.append("{}°".format(item.angle))
            if item.pipe_type:
                desc_parts.append("[{}]".format(item.pipe_type))
            elif item.family_type:
                desc_parts.append("({})".format(item.family_type))

            spec_desc = " ".join(desc_parts)
            item.spec_name = spec_desc
            item.group_name = "Chờ gán quy cách ({})".format(item.category)
            item.exclusion_reason = "Chưa có quy cách catalog phù hợp cho {}".format(spec_desc)
            pending_items.append(item)

    return ready_items, pending_items, excluded_items


def calculate_procurement_quantities(row):
    """
    Tính toán số lượng mua cấp (Cột K) và Thành tiền (Cột M) theo công thức chuẩn MEP:
    - K (Mua thêm / Đề nghị mua) = I (Đề nghị đợt này) - J (Tồn kho tại công trường)
      CHỈ TÍNH KHI CẢ I VÀ J ĐÃ ĐƯỢC XÁC ĐỊNH.
      Nếu J chưa nhập / blank -> K là Unknown / None / blank.
    - Nếu J > I: bảo toàn giá trị âm của K (K = I - J < 0), không tự ý clamp về 0; thêm cảnh báo.
    - M (Thành tiền) = K * L (Đơn giá) CHỈ TÍNH KHI CẢ K VÀ L ĐÃ XÁC ĐỊNH.
    - Chuyển đổi và chuẩn hóa toàn bộ các trường số E:M sang int/float hoặc None (chống lưu chuỗi Text).
    - Cột G (variation) được phép là số âm.
    - Bác bỏ chuỗi không hợp lệ với ValueError để hiển thị cảnh báo trên UI.
    """
    row = copy.deepcopy(row) if isinstance(row, dict) else {}
    warnings = []

    # 1. Xác thực và chuyển đổi kiểu số cho toàn bộ các trường cung ứng E:M
    if "raw_quantity" in row and row.get("raw_quantity") not in (None, ""):
        row["raw_quantity"] = validate_and_convert_numeric(row.get("raw_quantity"), "Khối lượng thô", allow_negative=False, allow_blank=True, default=None)
    row["boq"] = validate_and_convert_numeric(row.get("boq"), "Khối lượng BOQ (Cột E)", allow_negative=False, allow_blank=True, default=None)
    row["approved"] = validate_and_convert_numeric(row.get("approved"), "Khối lượng phê duyệt (Cột F)", allow_negative=False, allow_blank=True, default=None)
    # G: variation (CHO PHÉP SỐ ÂM)
    row["variation"] = validate_and_convert_numeric(row.get("variation"), "Khối lượng phát sinh (Cột G)", allow_negative=True, allow_blank=True, default=None)
    row["supplied"] = validate_and_convert_numeric(row.get("supplied"), "Đã cấp đến hiện trường (Cột H)", allow_negative=False, allow_blank=True, default=None)
    row["requested"] = validate_and_convert_numeric(row.get("requested", row.get("current_request_qty")), "Đề nghị đợt này (Cột I)", allow_negative=False, allow_blank=True, default=None)
    row["stock"] = validate_and_convert_numeric(row.get("stock", row.get("stock_available_qty")), "Tồn kho công trường (Cột J)", allow_negative=False, allow_blank=True, default=None)
    row["unit_price"] = validate_and_convert_numeric(row.get("unit_price"), "Đơn giá (Cột L)", allow_negative=False, allow_blank=True, default=None)

    req_val = row["requested"]
    stock_val = row["stock"]
    price_val = row["unit_price"]
    approved_val = row["approved"]

    # Cảnh báo vượt baseline khối lượng phê duyệt
    if req_val is not None and approved_val is not None:
        if req_val > approved_val:
            warnings.append("Số lượng đề nghị ({}) vượt quá khối lượng phê duyệt ({}).".format(req_val, approved_val))

    # K = I - J
    if req_val is not None and stock_val is not None:
        buy_val = req_val - stock_val
        if stock_val > req_val:
            warnings.append("Tồn kho ({}) lớn hơn số lượng đề nghị ({}) [Chênh lệch: {}].".format(stock_val, req_val, buy_val))
        if row.get("category") == "Pipe":
            buy_val = round(buy_val, 2)
            if float(buy_val).is_integer():
                buy_val = int(buy_val)
        else:
            buy_val = int(round(buy_val))
        row["buy"] = buy_val
        row["procurement_qty"] = buy_val
    else:
        # Nếu J chưa biết hoặc I chưa biết, K là Unknown (None / blank)
        buy_val = None
        row["buy"] = None
        row["procurement_qty"] = None

    # M = K * L
    if buy_val is not None and price_val is not None:
        amt_val = round(buy_val * price_val, 2)
        if float(amt_val).is_integer():
            amt_val = int(amt_val)
        row["amount"] = amt_val
        row["total_amount"] = amt_val
    else:
        row["amount"] = None
        row["total_amount"] = None

    row["warnings"] = warnings
    return row


def aggregate_requisition_rows(ready_items, pending_items=None, manual_items=None, allowance_percent=None, stock_rounding_mm=None):
    """
    Gom các đối tượng trùng quy cách thành các dòng đề nghị cấp vật tư (Requisition Rows).
    Đảm bảo:
    - Lưu giữ riêng biệt khối lượng đo đạc thô (raw_quantity) với khối lượng đề nghị (requested).
    - Áp dụng dự phòng % và làm tròn chẵn cây nếu người dùng thiết lập (mặc định để trống/None).
    - Phân biệt rành mạch các chủng loại / vật liệu khác nhau (không gộp nhầm Đồng với Thép đen).
    - Lưu giữ toàn bộ danh sách element_id và unique_id để phục vụ truy xuất nguồn gốc (traceability).
    - Không gán mặc định số lượng đã cấp = 0 (để trống nếu chưa biết).
    """
    rows_by_key = {}
    row_order = []

    all_items = list(ready_items)
    if pending_items:
        all_items.extend(pending_items)

    for item in all_items:
        # Khóa gom nhóm: bao gồm mã code, tên quy cách, nhãn hiệu, đơn vị tính, loại ống, trạng thái
        code_str = item.item_code or item.spec_name
        key = (code_str, item.spec_name, item.brand_origin, item.unit, item.pipe_type, item.status)
        if key not in rows_by_key:
            row = {
                "group": item.group_name,
                "name": item.spec_name,
                "brand": item.brand_origin,
                "unit": item.unit,
                "code": item.item_code,
                "status": item.status,
                "category": item.category,
                "pipe_type": item.pipe_type,
                "raw_quantity": 0.0,
                "boq": "",
                "approved": "",
                "variation": "",
                "supplied": "",       # Không khẳng định là 0 nếu chưa kiểm đếm
                "requested": 0.0,
                "stock": "",          # Unknown để trống
                "buy": None,
                "unit_price": "",
                "amount": None,
                "notes": "",
                "element_ids": [],
                "unique_ids": []
            }
            rows_by_key[key] = row
            row_order.append(key)

        r = rows_by_key[key]
        raw_val = getattr(item, "raw_length_m", item.length_m) if item.category == "Pipe" else 1
        if item.category == "Pipe":
            r["raw_quantity"] += raw_val
        else:
            r["raw_quantity"] += 1
        r["element_ids"].append(item.element_id)
        if hasattr(item, "unique_id") and item.unique_id:
            r["unique_ids"].append(item.unique_id)

    # Thêm các dòng nhập thủ công (nếu có)
    if manual_items:
        for m in manual_items:
            m_key = ("MANUAL", m.get("name", "Vật tư thủ công"), m.get("brand", ""), m.get("unit", "Cái"), "", "READY")
            m_req = _clean_num(m.get("requested"), 1.0)
            m_row = {
                "group": "IV. Vật tư thủ công / bổ sung",
                "name": m.get("name", ""),
                "brand": m.get("brand", ""),
                "unit": m.get("unit", "Cái"),
                "code": m.get("code", "MANUAL"),
                "status": "READY",
                "category": "Manual",
                "pipe_type": "Manual",
                "raw_quantity": m_req,
                "boq": m.get("boq", ""),
                "approved": m.get("approved", ""),
                "variation": m.get("variation", ""),
                "supplied": m.get("supplied", ""),
                "requested": m_req,
                "stock": m.get("stock", ""),
                "buy": None,
                "unit_price": m.get("unit_price", ""),
                "amount": None,
                "notes": m.get("notes", "Nhập bổ sung thủ công"),
                "element_ids": ["MANUAL"],
                "unique_ids": ["MANUAL"]
            }
            row_order.append(m_key)
            rows_by_key[m_key] = m_row

    allow_val = _clean_num(allowance_percent, None)
    round_mm = _clean_num(stock_rounding_mm, None)

    # Hoàn thiện các phép tính K = I - J, M = K * L
    result_rows = []
    for key in row_order:
        r = rows_by_key[key]
        if r["category"] == "Pipe":
            raw_q = round(r["raw_quantity"], 2)
            r["raw_quantity"] = raw_q
            req_q = raw_q
            if allow_val is not None and allow_val > 0:
                req_q = req_q * (1.0 + float(allow_val) / 100.0)
            if round_mm is not None and round_mm > 0:
                step_m = float(round_mm) / 1000.0
                if step_m > 0:
                    req_q = math.ceil(req_q / step_m) * step_m
            r["requested"] = round(req_q, 2)
        else:
            raw_q = int(round(r["raw_quantity"]))
            r["raw_quantity"] = raw_q
            req_q = raw_q
            if allow_val is not None and allow_val > 0:
                req_q = int(math.ceil(req_q * (1.0 + float(allow_val) / 100.0)))
            r["requested"] = int(req_q)

        # Tính toán cung ứng chuẩn xác
        r = calculate_procurement_quantities(r)
        result_rows.append(r)

    return result_rows


def create_requisition_record(system_key, req_meta, rows, status="DRAFT"):
    """Tạo một bản ghi phiếu yêu cầu cấp vật tư hoàn chỉnh có lịch sử và snapshot bất biến."""
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    req_no = _clean_str(req_meta.get("request_no", "PYCCVT-001"))
    rev = _clean_str(req_meta.get("revision", "00"))

    # Mapping revision and source digest for audit traceability
    all_elem_ids = []
    for r in rows:
        if isinstance(r, dict):
            all_elem_ids.extend([text_type(x) for x in r.get("element_ids", [])])
            all_elem_ids.extend([text_type(x) for x in r.get("unique_ids", [])])
    all_elem_ids.sort()
    source_digest = hashlib.sha256(",".join(all_elem_ids).encode("utf-8")).hexdigest()[:16] if all_elem_ids else ""
    mapping_rev = _clean_str(req_meta.get("mapping_revision", "1.0"))

    # Tạo mã nhận diện duy nhất
    raw_sig = "{}:{}:{}:{}".format(system_key, req_no, rev, now_str)
    rec_id = hashlib.sha256(raw_sig.encode("utf-8")).hexdigest()[:16]

    return {
        "id": rec_id,
        "system_key": system_key,
        "request_no": req_no,
        "revision": rev,
        "status": status,  # 'DRAFT' hoặc 'ISSUED'
        "created_at": now_str,
        "updated_at": now_str,
        "contract": _clean_str(req_meta.get("contract", "")),
        "project_name": _clean_str(req_meta.get("project_name", "")),
        "package": _clean_str(req_meta.get("package", "")),
        "system_code": _clean_str(req_meta.get("system_code", "")),
        "floor": _clean_str(req_meta.get("floor", "")),
        "request_date": _clean_str(req_meta.get("request_date", "")),
        "lead_time": _clean_str(req_meta.get("lead_time", "")),
        "delivery_date": _clean_str(req_meta.get("delivery_date", "")),
        "sm_name": _clean_str(req_meta.get("sm_name", "")),
        "pm_name": _clean_str(req_meta.get("pm_name", "")),
        "allowance_percent": _clean_str(req_meta.get("allowance_percent", "")),
        "stock_rounding_mm": _clean_str(req_meta.get("stock_rounding_mm", "")),
        "mapping_revision": mapping_rev,
        "source_digest": source_digest,
        "scope_filter": _clean_str(req_meta.get("scope_filter", "selection")),
        "items": copy.deepcopy(rows),
        "history": [
            {
                "timestamp": now_str,
                "action": "CREATE" if status == "DRAFT" else "ISSUE",
                "status": status,
                "note": "Khởi tạo phiếu {}".format(status)
            }
        ]
    }


def _meaningful_requisition_snapshot(rec):
    if not isinstance(rec, dict):
        return {}
    keys = [
        "contract", "project_name", "package", "system_code", "floor",
        "request_date", "lead_time", "delivery_date", "sm_name", "pm_name",
        "allowance_percent", "stock_rounding_mm", "mapping_revision", "source_digest",
        "scope_filter", "items", "status"
    ]
    return {k: rec.get(k) for k in keys}


def save_requisition_to_system(system_config, req_record):
    """
    Lưu hoặc cập nhật phiếu yêu cầu vào danh sách requisitions của cấu hình hệ thống.
    Bảo đảm:
    - Phiếu đã ISSUED là BẤT BIẾN: Không được phép ghi đè hay thay đổi bất kỳ trường nào (kể cả metadata dự án/nhân sự).
    - Mọi sửa đổi trên DRAFT (bao gồm cả sửa metadata như tên dự án) đều được cập nhật bền vững.
    - Lưu lặp lại không làm thay đổi lịch sử (Idempotent saves).
    - Mọi sửa đổi trên phiếu đã phát hành phải tạo Revision mới.
    """
    if "requisitions" not in system_config or not isinstance(system_config["requisitions"], list):
        system_config["requisitions"] = []

    reqs = system_config["requisitions"]
    req_no = _clean_str(req_record.get("request_no"))
    rev = _clean_str(req_record.get("revision"))

    existing_idx = None
    for i, r in enumerate(reqs):
        if (r.get("id") == req_record.get("id")) or (r.get("request_no") == req_no and r.get("revision") == rev):
            existing_idx = i
            break

    if existing_idx is not None:
        old_rec = reqs[existing_idx]
        old_snap = _meaningful_requisition_snapshot(old_rec)
        new_snap = _meaningful_requisition_snapshot(req_record)
        from duct_joint_json import dumps_ascii
        def _json_safe(obj):
            if hasattr(obj, "ToInt64") or hasattr(obj, "ToInt32"):
                return int(obj)
            return text_type(obj)
        old_json = dumps_ascii(old_snap, sort_keys=True, default=_json_safe)
        new_json = dumps_ascii(new_snap, sort_keys=True, default=_json_safe)
        has_changed = (old_json != new_json)

        # Kiểm tra tính bất biến của ISSUED
        if old_rec.get("status") == "ISSUED":
            if has_changed:
                raise ValueError("Phiếu '{}' bản sửa đổi '{}' đã được PHÁT HÀNH (ISSUED) và là bất biến. Mọi thay đổi về nội dung vật tư, trạng thái hoặc thông tin dự án/hạng mục/nhân sự đều yêu cầu tạo Revision mới.".format(req_no, rev))
            # Nếu hoàn toàn không đổi nội dung: idempotent re-save
            return system_config

        # Bản ghi cũ là DRAFT
        if has_changed:
            now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            req_record["updated_at"] = now_str
            new_action = "ISSUE" if req_record.get("status") == "ISSUED" else "UPDATE"
            req_record["history"] = old_rec.get("history", []) + [
                {
                    "timestamp": now_str,
                    "action": new_action,
                    "status": req_record.get("status"),
                    "note": "Phát hành phiếu" if new_action == "ISSUE" else "Cập nhật dữ liệu phiếu"
                }
            ]
            reqs[existing_idx] = req_record
        else:
            # Idempotent re-save: không thay đổi gì
            pass
    else:
        # Bản ghi mới hoàn toàn
        reqs.append(req_record)

    return system_config
