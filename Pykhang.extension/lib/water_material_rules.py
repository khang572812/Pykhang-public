# -*- coding: utf-8 -*-
"""
water_material_rules.py — Quy tắc quy cách, lưu trữ ExtensibleStorage và quản lý yêu cầu cấp vật tư hệ nước.
Hỗ trợ 3 hệ thống: Chiller, Cấp thoát nước (Plumbing), Chữa cháy (Fire Protection).
Tương thích hoàn toàn cả IronPython 2.7 (Revit 2025) và CPython 3.
"""
from __future__ import unicode_literals
import copy
import json
import math
import os
import sys

# Hỗ trợ chuỗi tương thích Python 2/3
if sys.version_info[0] < 3:
    text_type = unicode
    string_types = (str, unicode)
else:
    text_type = str
    string_types = (str,)

SYSTEM_CHILLER = "chiller"
SYSTEM_PLUMBING = "plumbing"  # legacy key, split into water_supply + drainage
SYSTEM_WATER_SUPPLY = "water_supply"
SYSTEM_DRAINAGE = "drainage"
SYSTEM_FIRE = "fire_protection"

SYSTEM_KEYS = [SYSTEM_CHILLER, SYSTEM_WATER_SUPPLY, SYSTEM_DRAINAGE, SYSTEM_FIRE]

SYSTEM_DISPLAY_NAMES = {
    SYSTEM_CHILLER: "Chiller",
    SYSTEM_WATER_SUPPLY: "Cấp nước",
    SYSTEM_DRAINAGE: "Thoát nước",
    SYSTEM_FIRE: "Chữa cháy"
}

# Build conventions read by the Automation pipe tools (slope %, wye instead of tee).
DEFAULT_BUILD = {
    SYSTEM_CHILLER: {"slope_pct": 0.0, "use_wye": False},
    SYSTEM_WATER_SUPPLY: {"slope_pct": 0.0, "use_wye": False},
    SYSTEM_DRAINAGE: {"slope_pct": 1.0, "use_wye": True},
    SYSTEM_FIRE: {"slope_pct": 0.0, "use_wye": False},
}

# Catalog split of the legacy CTN list by material family.
_PLUMBING_MATERIALS = {
    SYSTEM_WATER_SUPPLY: ("PPR", "HDPE"),
    SYSTEM_DRAINAGE: ("UPVC", "U.PVC", "PVC"),
}

WATER_PROJECT_GUID = "7b4f5391-2365-4f18-a6d1-42289fce3b92"
WATER_SCHEMA_NAME = "PykhangWaterMaterialV1"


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


def get_default_support_matrix():
    return [
        {"min_dn": 15, "max_dn": 25, "spacing_steel_mm": 1500, "spacing_plastic_mm": 1000, "rod": "M8"},
        {"min_dn": 32, "max_dn": 50, "spacing_steel_mm": 2000, "spacing_plastic_mm": 1200, "rod": "M10"},
        {"min_dn": 65, "max_dn": 100, "spacing_steel_mm": 2500, "spacing_plastic_mm": 1500, "rod": "M10"},
        {"min_dn": 125, "max_dn": 150, "spacing_steel_mm": 3000, "spacing_plastic_mm": 1800, "rod": "M12"},
        {"min_dn": 200, "max_dn": None, "spacing_steel_mm": 3500, "spacing_plastic_mm": 2000, "rod": "M16"},
    ]


def get_default_insulation_matrix():
    return [
        {"min_dn": 15, "max_dn": 25, "indoor_mm": 19, "outdoor_mm": 25},
        {"min_dn": 32, "max_dn": 50, "indoor_mm": 25, "outdoor_mm": 32},
        {"min_dn": 65, "max_dn": 100, "indoor_mm": 32, "outdoor_mm": 38},
        {"min_dn": 125, "max_dn": 150, "indoor_mm": 38, "outdoor_mm": 50},
        {"min_dn": 200, "max_dn": None, "indoor_mm": 50, "outdoor_mm": 50},
    ]


def default_water_system_config(system_key):
    """Tạo cấu hình mặc định tham khảo chuẩn kỹ thuật cho từng hệ thống nước."""
    base_supports = {
        "hanger_symbol": "",
        "fitting_offset_mm": 300.0,
        "max_slope_percent": 2.5,
        "min_pipe_length_mm": 400.0,
        "raycast_floor": True,
        "fit_insulation": True,
        "ignore_vertical": True,
        "spacing_matrix": get_default_support_matrix(),
        "consumer_note": "Quy cách giá đỡ chuẩn hệ thống; công cụ rải giá đỡ hiện tại tuân theo thiết lập dùng chung của mô hình."
    }

    if system_key == SYSTEM_CHILLER:
        chiller_supports = copy.deepcopy(base_supports)
        try:
            import chiller_support_rules
            chiller_supports["double_pipe_preset"] = chiller_support_rules.get_default_chiller_double_support_preset()
        except Exception:
            pass

        return {
            "system_key": SYSTEM_CHILLER,
            "display_name": "Chiller",
            "system_filter": "CHWS, CHWR",
            "pipe_type": "Ống thép đen",
            "material": "Thép đen ASTM A53",
            "standard": "ASTM A53 Schedule 40",
            "joint_type": "Hàn (Welded)",
            "standard_length_mm": 6000,
            "min_remainder_mm": 400,
            "brand": "SeAH / Việt Nam",
            "unit": "m",
            "item_code": "CH-PIPE",
            "basis_note": "Ống và phụ kiện thép đen hệ Chiller",
            "catalog_items": [
                # Pipes (có chỉ định rõ vật liệu Thép đen để không nhận nhầm Copper hay Plastic)
                {"group": "Ống thép đen", "category": "Pipe", "dn": 20, "dn2": None, "angle": None, "name": "Ống thép đen DN20 - ASTM A53", "brand": "SeAH / Việt Nam", "unit": "m", "code": "CH-P-020", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*CHW*", "*Steel*"]},
                {"group": "Ống thép đen", "category": "Pipe", "dn": 25, "dn2": None, "angle": None, "name": "Ống thép đen DN25 - ASTM A53", "brand": "SeAH / Việt Nam", "unit": "m", "code": "CH-P-025", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*CHW*", "*Steel*"]},
                {"group": "Ống thép đen", "category": "Pipe", "dn": 32, "dn2": None, "angle": None, "name": "Ống thép đen DN32 - ASTM A53", "brand": "SeAH / Việt Nam", "unit": "m", "code": "CH-P-032", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*CHW*", "*Steel*"]},
                {"group": "Ống thép đen", "category": "Pipe", "dn": 40, "dn2": None, "angle": None, "name": "Ống thép đen DN40 - ASTM A53", "brand": "SeAH / Việt Nam", "unit": "m", "code": "CH-P-040", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*CHW*", "*Steel*"]},
                {"group": "Ống thép đen", "category": "Pipe", "dn": 50, "dn2": None, "angle": None, "name": "Ống thép đen DN50 - ASTM A53", "brand": "SeAH / Việt Nam", "unit": "m", "code": "CH-P-050", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*CHW*", "*Steel*"]},
                {"group": "Ống thép đen", "category": "Pipe", "dn": 65, "dn2": None, "angle": None, "name": "Ống thép đen DN65 - ASTM A53", "brand": "SeAH / Việt Nam", "unit": "m", "code": "CH-P-065", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*CHW*", "*Steel*"]},
                {"group": "Ống thép đen", "category": "Pipe", "dn": 80, "dn2": None, "angle": None, "name": "Ống thép đen DN80 - ASTM A53", "brand": "SeAH / Việt Nam", "unit": "m", "code": "CH-P-080", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*CHW*", "*Steel*"]},
                {"group": "Ống thép đen", "category": "Pipe", "dn": 100, "dn2": None, "angle": None, "name": "Ống thép đen DN100 - ASTM A53", "brand": "SeAH / Việt Nam", "unit": "m", "code": "CH-P-100", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*CHW*", "*Steel*"]},
                {"group": "Ống thép đen", "category": "Pipe", "dn": 125, "dn2": None, "angle": None, "name": "Ống thép đen DN125 - ASTM A53", "brand": "SeAH / Việt Nam", "unit": "m", "code": "CH-P-125", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*CHW*", "*Steel*"]},
                # Fittings
                {"group": "Phụ kiện ống thép đen", "category": "Elbow", "dn": 25, "dn2": None, "angle": 90, "name": "Co ren 90° DN25 - ISO 7/1", "brand": "Mech / China", "unit": "Cái", "code": "CH-F-E90-025", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Elbow", "dn": 32, "dn2": None, "angle": 90, "name": "Co ren 90° DN32 - ISO 7/1", "brand": "Mech / China", "unit": "Cái", "code": "CH-F-E90-032", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Elbow", "dn": 40, "dn2": None, "angle": 90, "name": "Co ren 90° DN40 - ISO 7/1", "brand": "Mech / China", "unit": "Cái", "code": "CH-F-E90-040", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Elbow", "dn": 65, "dn2": None, "angle": 45, "name": "Co hàn 45° DN65 - A234", "brand": "Cangzhou / China", "unit": "Cái", "code": "CH-F-E45-065", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Elbow", "dn": 65, "dn2": None, "angle": 90, "name": "Co hàn 90° DN65 - A234", "brand": "Cangzhou / China", "unit": "Cái", "code": "CH-F-E90-065", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Elbow", "dn": 80, "dn2": None, "angle": 45, "name": "Co hàn 45° DN80 - A234", "brand": "Cangzhou / China", "unit": "Cái", "code": "CH-F-E45-080", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Elbow", "dn": 80, "dn2": None, "angle": 90, "name": "Co hàn 90° DN80 - A234", "brand": "Cangzhou / China", "unit": "Cái", "code": "CH-F-E90-080", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Elbow", "dn": 100, "dn2": None, "angle": 45, "name": "Co hàn 45° DN100 - A234", "brand": "Cangzhou / China", "unit": "Cái", "code": "CH-F-E45-100", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Elbow", "dn": 100, "dn2": None, "angle": 90, "name": "Co hàn 90° DN100 - A234", "brand": "Cangzhou / China", "unit": "Cái", "code": "CH-F-E90-100", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Elbow", "dn": 125, "dn2": None, "angle": 90, "name": "Co hàn 90° DN125 - A234", "brand": "Cangzhou / China", "unit": "Cái", "code": "CH-F-E90-125", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Transition", "dn": 25, "dn2": 20, "angle": None, "name": "Giảm ren DN25/DN20 - ISO 7/1", "brand": "Mech / China", "unit": "Cái", "code": "CH-F-R-025-020", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Transition", "dn": 32, "dn2": 20, "angle": None, "name": "Giảm ren DN32/DN20 - ISO 7/1", "brand": "Mech / China", "unit": "Cái", "code": "CH-F-R-032-020", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Transition", "dn": 32, "dn2": 25, "angle": None, "name": "Giảm ren DN32/DN25 - ISO 7/1", "brand": "Mech / China", "unit": "Cái", "code": "CH-F-R-032-025", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Transition", "dn": 65, "dn2": 32, "angle": None, "name": "Giảm hàn DN65/DN32 - ISO 7/1", "brand": "Cangzhou / China", "unit": "Cái", "code": "CH-F-R-065-032", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Transition", "dn": 65, "dn2": 40, "angle": None, "name": "Giảm hàn DN65/DN40 - ISO 7/1", "brand": "Cangzhou / China", "unit": "Cái", "code": "CH-F-R-065-040", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Transition", "dn": 80, "dn2": 65, "angle": None, "name": "Giảm hàn DN80/DN65 - A234", "brand": "Cangzhou / China", "unit": "Cái", "code": "CH-F-R-080-065", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Transition", "dn": 100, "dn2": 65, "angle": None, "name": "Giảm hàn DN100/DN65 - A234", "brand": "Cangzhou / China", "unit": "Cái", "code": "CH-F-R-100-065", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Transition", "dn": 125, "dn2": 100, "angle": None, "name": "Giảm hàn DN125/DN100 - A234", "brand": "Cangzhou / China", "unit": "Cái", "code": "CH-F-R-125-100", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Tee", "dn": 32, "dn2": 20, "angle": None, "name": "Tee giảm ren DN32/DN20 - ISO 7/1", "brand": "Mech / China", "unit": "Cái", "code": "CH-F-T-032-020", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Tee", "dn": 65, "dn2": 65, "angle": None, "name": "Tee đều hàn DN65/DN65 - A234", "brand": "Cangzhou / China", "unit": "Cái", "code": "CH-F-T-065-065", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Tee", "dn": 80, "dn2": 80, "angle": None, "name": "Tee đều hàn DN80/DN80 - A234", "brand": "Cangzhou / China", "unit": "Cái", "code": "CH-F-T-080-080", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Coupling", "dn": 20, "dn2": None, "angle": None, "name": "Socket DN 20", "brand": "Mech / China", "unit": "Cái", "code": "CH-F-S-020", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Coupling", "dn": 25, "dn2": None, "angle": None, "name": "Socket DN 25", "brand": "Mech / China", "unit": "Cái", "code": "CH-F-S-025", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]},
                {"group": "Phụ kiện ống thép đen", "category": "Coupling", "dn": 32, "dn2": None, "angle": None, "name": "Socket DN 32", "brand": "Mech / China", "unit": "Cái", "code": "CH-F-S-032", "material": "Thép đen", "pipe_types": ["*Thép đen*", "*Black Steel*", "*ASTM A53*", "*Steel*"]}
            ],
            "supports": chiller_supports,
            "insulation": {
                "enabled": True,
                "insulation_type": "",
                "system_filter": "CHWS, CHWR",
                "condensate_type": "",
                "cond_sys_filter": "CD, CDP",
                "condensate_thickness_mm": 19.0,
                "default_thickness_mm": 25.0,
                "use_fallback": True,
                "thickness_matrix": get_default_insulation_matrix(),
                "calc_method": "workbook",
                "material_description": "Cao su lưu hóa Aeroflex / Armaflex",
                "unit": "m2",
                "basis_note": "TCVN 5687:2010; độ dày bảo ôn theo đường kính ống",
                "consumer_note": "Thiết lập bảo ôn Chiller; công cụ bọc bảo ôn hiện tại tuân theo cấu hình dùng chung của dự án."
            },
            "requisition_defaults": {
                "system_code": "",
                "request_no": "",
                "revision": "00",
                "contract": "",
                "project_name": "",
                "floor": "",
                "package": "",
                "request_date": "",
                "delivery_date": "",
                "sm_name": "",
                "pm_name": "",
                "lead_time": "",
                "scope_filter": "selection"
            },
            "requisitions": []
        }

    elif system_key in (SYSTEM_WATER_SUPPLY, SYSTEM_DRAINAGE):
        return _split_plumbing_system(default_water_system_config(SYSTEM_PLUMBING), system_key,
                                      filter_catalog=True)

    elif system_key == SYSTEM_PLUMBING:
        return {
            "system_key": SYSTEM_PLUMBING,
            "display_name": "Cấp thoát nước",
            "system_filter": "CTN, DCW, DHW, SAN, VENT, STORM",
            "pipe_type": "Ống uPVC / PPR",
            "material": "u.PVC / PPR",
            "standard": "ISO 4422 / DIN 8077",
            "joint_type": "Dán keo / Hàn nhiệt",
            "standard_length_mm": 4000,
            "min_remainder_mm": 300,
            "brand": "Đệ Nhất / Việt Nam",
            "unit": "m",
            "item_code": "PL-PIPE",
            "basis_note": "Phụ kiện cấp thoát nước uPVC & PPR",
            "catalog_items": [
                # uPVC
                {"group": "Phụ kiện u.PVC", "category": "Elbow", "dn": 34, "dn2": None, "angle": 45, "name": "Lơi 45° - D34", "brand": "Đệ Nhất / Việt Nam", "unit": "Cái", "code": "PL-U-L45-034", "material": "uPVC", "pipe_types": ["*uPVC*", "*u.PVC*", "*PVC*"]},
                {"group": "Phụ kiện u.PVC", "category": "Elbow", "dn": 42, "dn2": None, "angle": 45, "name": "Lơi 45° - D42", "brand": "Đệ Nhất / Việt Nam", "unit": "Cái", "code": "PL-U-L45-042", "material": "uPVC", "pipe_types": ["*uPVC*", "*u.PVC*", "*PVC*"]},
                {"group": "Phụ kiện u.PVC", "category": "Elbow", "dn": 42, "dn2": None, "angle": 90, "name": "Co 90° - D42", "brand": "Đệ Nhất / Việt Nam", "unit": "Cái", "code": "PL-U-E90-042", "material": "uPVC", "pipe_types": ["*uPVC*", "*u.PVC*", "*PVC*"]},
                {"group": "Phụ kiện u.PVC", "category": "Cap", "dn": 42, "dn2": None, "angle": None, "name": "Nút bít trơn D42", "brand": "Đệ Nhất / Việt Nam", "unit": "Cái", "code": "PL-U-CAP-042", "material": "uPVC", "pipe_types": ["*uPVC*", "*u.PVC*", "*PVC*"]},
                {"group": "Phụ kiện u.PVC", "category": "Tee", "dn": 114, "dn2": 90, "angle": None, "name": "Y giảm D114 - 90", "brand": "Đệ Nhất / Việt Nam", "unit": "Cái", "code": "PL-U-Y-114-090", "material": "uPVC", "pipe_types": ["*uPVC*", "*u.PVC*", "*PVC*"]},
                {"group": "Phụ kiện u.PVC", "category": "Tee", "dn": 168, "dn2": 114, "angle": None, "name": "Y giảm D168 - 114", "brand": "Đệ Nhất / Việt Nam", "unit": "Cái", "code": "PL-U-Y-168-114", "material": "uPVC", "pipe_types": ["*uPVC*", "*u.PVC*", "*PVC*"]},
                {"group": "Phụ kiện u.PVC", "category": "Tee", "dn": 114, "dn2": 60, "angle": None, "name": "Tê cong giảm D114 - 60", "brand": "Đệ Nhất / Việt Nam", "unit": "Cái", "code": "PL-U-TY-114-060", "material": "uPVC", "pipe_types": ["*uPVC*", "*u.PVC*", "*PVC*"]},
                {"group": "Phụ kiện u.PVC", "category": "Coupling", "dn": 114, "dn2": None, "angle": None, "name": "Măng xông D114", "brand": "Đệ Nhất / Việt Nam", "unit": "Cái", "code": "PL-U-S-114", "material": "uPVC", "pipe_types": ["*uPVC*", "*u.PVC*", "*PVC*"]},
                {"group": "Phụ kiện u.PVC", "category": "Coupling", "dn": 168, "dn2": None, "angle": None, "name": "Măng xông D168", "brand": "Đệ Nhất / Việt Nam", "unit": "Cái", "code": "PL-U-S-168", "material": "uPVC", "pipe_types": ["*uPVC*", "*u.PVC*", "*PVC*"]},
                {"group": "Phụ kiện u.PVC", "category": "Tee", "dn": 90, "dn2": 34, "angle": None, "name": "Tê giảm D90-34", "brand": "Đệ Nhất / Việt Nam", "unit": "Cái", "code": "PL-U-T-090-034", "material": "uPVC", "pipe_types": ["*uPVC*", "*u.PVC*", "*PVC*"]},
                {"group": "Phụ kiện u.PVC", "category": "Cap", "dn": 20, "dn2": None, "angle": None, "name": "Nút bít ren ngoài D20 - 1/2''", "brand": "Đệ Nhất / Việt Nam", "unit": "Cái", "code": "PL-U-CAPR-020", "material": "uPVC", "pipe_types": ["*uPVC*", "*u.PVC*", "*PVC*"]},
                # PPR
                {"group": "Phụ kiện PPR", "category": "Coupling", "dn": 20, "dn2": None, "angle": None, "name": "Nối thẳng ren trong D20 - 1/2''", "brand": "Đệ Nhất / Việt Nam", "unit": "Cái", "code": "PL-P-STR-020", "material": "PPR", "pipe_types": ["*PPR*"]},
                {"group": "Phụ kiện PPR", "category": "Transition", "dn": 25, "dn2": 20, "angle": None, "name": "Giảm cấp D25 - 20", "brand": "Đệ Nhất / Việt Nam", "unit": "Cái", "code": "PL-P-R-025-020", "material": "PPR", "pipe_types": ["*PPR*"]},
                {"group": "Phụ kiện PPR", "category": "Tee", "dn": 25, "dn2": 25, "angle": None, "name": "Tê đều D25", "brand": "Đệ Nhất / Việt Nam", "unit": "Cái", "code": "PL-P-T-025-025", "material": "PPR", "pipe_types": ["*PPR*"]}
            ],
            "supports": copy.deepcopy(base_supports),
            "insulation": {
                "enabled": False,
                "insulation_type": "",
                "system_filter": "HWS, HWR",
                "condensate_type": "",
                "cond_sys_filter": "",
                "condensate_thickness_mm": 19.0,
                "default_thickness_mm": 19.0,
                "use_fallback": False,
                "thickness_matrix": get_default_insulation_matrix(),
                "calc_method": "",
                "material_description": "",
                "unit": "m2",
                "basis_note": "Ống cấp nước nóng (nếu có yêu cầu bảo ôn)",
                "consumer_note": "Mặc định hệ cấp thoát nước không yêu cầu bảo ôn trừ tuyến nước nóng."
            },
            "requisition_defaults": {
                "system_code": "",
                "request_no": "",
                "revision": "00",
                "contract": "",
                "project_name": "",
                "floor": "",
                "package": "",
                "request_date": "",
                "delivery_date": "",
                "sm_name": "",
                "pm_name": "",
                "lead_time": "",
                "scope_filter": "selection"
            },
            "requisitions": []
        }

    elif system_key == SYSTEM_FIRE:
        return {
            "system_key": SYSTEM_FIRE,
            "display_name": "Chữa cháy",
            "system_filter": "PCCC, FP, FIRE",
            "pipe_type": "Ống thép tráng kẽm",
            "material": "Thép tráng kẽm - BS 1387 - M",
            "standard": "BS 1387:1985 Class Medium",
            "joint_type": "Hàn / Ren / Rãnh",
            "standard_length_mm": 6000,
            "min_remainder_mm": 400,
            "brand": "SeAH / Việt Nam",
            "unit": "m",
            "item_code": "FP-PIPE",
            "basis_note": "Ống thép và phụ kiện chữa cháy",
            "catalog_items": [
                {"group": "Ống thép tráng kẽm - BS 1387 - M", "category": "Pipe", "dn": 25, "dn2": None, "angle": None, "name": "Ống thép tráng kẽm DN25", "brand": "SeAH / Việt Nam", "unit": "m", "code": "FP-P-025", "material": "Thép tráng kẽm", "pipe_types": ["*Kẽm*", "*Tráng kẽm*", "*Mạ kẽm*", "*Galvanized*"]},
                {"group": "Ống thép tráng kẽm - BS 1387 - M", "category": "Pipe", "dn": 32, "dn2": None, "angle": None, "name": "Ống thép tráng kẽm DN32", "brand": "SeAH / Việt Nam", "unit": "m", "code": "FP-P-032", "material": "Thép tráng kẽm", "pipe_types": ["*Kẽm*", "*Tráng kẽm*", "*Mạ kẽm*", "*Galvanized*"]},
                {"group": "Ống thép tráng kẽm - BS 1387 - M", "category": "Pipe", "dn": 50, "dn2": None, "angle": None, "name": "Ống thép tráng kẽm DN50", "brand": "SeAH / Việt Nam", "unit": "m", "code": "FP-P-050", "material": "Thép tráng kẽm", "pipe_types": ["*Kẽm*", "*Tráng kẽm*", "*Mạ kẽm*", "*Galvanized*"]},
                {"group": "Ống thép tráng kẽm - BS 1387 - M", "category": "Pipe", "dn": 65, "dn2": None, "angle": None, "name": "Ống thép tráng kẽm DN65", "brand": "SeAH / Việt Nam", "unit": "m", "code": "FP-P-065", "material": "Thép tráng kẽm", "pipe_types": ["*Kẽm*", "*Tráng kẽm*", "*Mạ kẽm*", "*Galvanized*"]},
                {"group": "Ống thép tráng kẽm - BS 1387 - M", "category": "Pipe", "dn": 80, "dn2": None, "angle": None, "name": "Ống thép tráng kẽm DN80", "brand": "SeAH / Việt Nam", "unit": "m", "code": "FP-P-080", "material": "Thép tráng kẽm", "pipe_types": ["*Kẽm*", "*Tráng kẽm*", "*Mạ kẽm*", "*Galvanized*"]},
                {"group": "Ống thép tráng kẽm - BS 1387 - M", "category": "Pipe", "dn": 100, "dn2": None, "angle": None, "name": "Ống thép tráng kẽm DN100", "brand": "SeAH / Việt Nam", "unit": "m", "code": "FP-P-100", "material": "Thép tráng kẽm", "pipe_types": ["*Kẽm*", "*Tráng kẽm*", "*Mạ kẽm*", "*Galvanized*"]},
                {"group": "Ống thép tráng kẽm - BS 1387 - M", "category": "Pipe", "dn": 150, "dn2": None, "angle": None, "name": "Ống thép tráng kẽm DN150", "brand": "SeAH / Việt Nam", "unit": "m", "code": "FP-P-150", "material": "Thép tráng kẽm", "pipe_types": ["*Kẽm*", "*Tráng kẽm*", "*Mạ kẽm*", "*Galvanized*"]},
                {"group": "Phụ kiện hàn tráng kẽm - BS 1387 - M", "category": "Elbow", "dn": 150, "dn2": None, "angle": 90, "name": "Co hàn 90° - DN150", "brand": "Cangzhou / China", "unit": "Cái", "code": "FP-F-E90-150", "material": "Thép tráng kẽm", "pipe_types": ["*Kẽm*", "*Tráng kẽm*", "*Mạ kẽm*", "*Galvanized*"]}
            ],
            "supports": copy.deepcopy(base_supports),
            "insulation": {
                "enabled": False,
                "insulation_type": "",
                "system_filter": "",
                "condensate_type": "",
                "cond_sys_filter": "",
                "condensate_thickness_mm": 0,
                "default_thickness_mm": 0,
                "use_fallback": False,
                "thickness_matrix": [],
                "calc_method": "",
                "material_description": "",
                "unit": "",
                "basis_note": "Hệ thống PCCC không bọc cách nhiệt theo TCVN 3890 / Spec chuẩn.",
                "consumer_note": "Hệ thống Chữa cháy không yêu cầu bảo ôn."
            },
            "requisition_defaults": {
                "system_code": "",
                "request_no": "",
                "revision": "00",
                "contract": "",
                "project_name": "",
                "floor": "",
                "package": "",
                "request_date": "",
                "delivery_date": "",
                "sm_name": "",
                "pm_name": "",
                "lead_time": "",
                "scope_filter": "selection"
            },
            "requisitions": []
        }

    return {}


def _split_plumbing_system(plumbing, system_key, filter_catalog=False):
    """Copy a legacy CTN config into the Cấp nước or Thoát nước system."""
    result = copy.deepcopy(plumbing) if isinstance(plumbing, dict) else {}
    result["system_key"] = system_key
    result["display_name"] = SYSTEM_DISPLAY_NAMES[system_key]
    if filter_catalog and isinstance(result.get("catalog_items"), list):
        wanted = _PLUMBING_MATERIALS[system_key]
        result["catalog_items"] = [
            item for item in result["catalog_items"]
            if isinstance(item, dict) and _clean_str(item.get("material")).upper() in wanted
        ]
    return result


def split_legacy_plumbing(water_systems):
    """Replace a legacy 'plumbing' system by water_supply + drainage (in place)."""
    if not isinstance(water_systems, dict) or SYSTEM_PLUMBING not in water_systems:
        return water_systems
    legacy = water_systems.pop(SYSTEM_PLUMBING)
    if isinstance(legacy, dict):
        for key in (SYSTEM_WATER_SUPPLY, SYSTEM_DRAINAGE):
            if not isinstance(water_systems.get(key), dict):
                water_systems[key] = _split_plumbing_system(legacy, key)
    return water_systems


def build_conventions(system_config, system_key):
    """slope_pct / use_wye of a water system, falling back to DEFAULT_BUILD."""
    result = dict(DEFAULT_BUILD.get(system_key, {"slope_pct": 0.0, "use_wye": False}))
    stored = system_config.get("build") if isinstance(system_config, dict) else None
    if isinstance(stored, dict):
        slope = _clean_num(stored.get("slope_pct"))
        if slope is not None:
            result["slope_pct"] = slope
        if "use_wye" in stored:
            result["use_wye"] = bool(stored.get("use_wye"))
    return result


def system_type_names(system_config):
    """Piping System Type names assigned to this water system (classification step)."""
    rows = system_config.get("system_types") if isinstance(system_config, dict) else None
    return [_clean_str(r.get("system_type_name")) for r in rows or [] if isinstance(r, dict) and r.get("system_type_name")]


def system_for_system_type(water_systems, unique_id="", name=""):
    """Water system key that the leader assigned this Piping System Type to, or None."""
    for key in SYSTEM_KEYS:
        system = water_systems.get(key) if isinstance(water_systems, dict) else None
        for row in (system or {}).get("system_types") or []:
            if not isinstance(row, dict):
                continue
            uid = _clean_str(row.get("system_type_unique_id"))
            if (uid and uid == unique_id) or (not uid and name and _clean_str(row.get("system_type_name")) == name):
                return key
    return None


def default_water_config():
    """Tạo dict cấu hình đầy đủ cho cả 3 hệ thống nước."""
    return {
        "schema_version": 1,
        SYSTEM_CHILLER: default_water_system_config(SYSTEM_CHILLER),
        SYSTEM_WATER_SUPPLY: default_water_system_config(SYSTEM_WATER_SUPPLY),
        SYSTEM_DRAINAGE: default_water_system_config(SYSTEM_DRAINAGE),
        SYSTEM_FIRE: default_water_system_config(SYSTEM_FIRE),
    }


def migrate_legacy_settings(cfg):
    """
    Chuyển đổi cấu hình cũ (nếu có) sang cấu trúc water_systems mới,
    đồng thời bảo tồn nguyên vẹn các key cũ để không ảnh hưởng đến
    AutoInsulation, Support và các script bên ngoài.
    Bảo toàn cấu trúc malformed (nếu có) mà không ghi đè hủy hoại dữ liệu lạ.
    """
    cfg = copy.deepcopy(cfg) if isinstance(cfg, dict) else {}

    if "water_systems" in cfg and not isinstance(cfg["water_systems"], dict):
        # Bảo toàn nguyên vẹn định dạng malformed theo yêu cầu kiểm thử R3
        return cfg

    water_systems = cfg.get("water_systems")
    if not isinstance(water_systems, dict):
        water_systems = default_water_config()

        # Di chuyển giá trị giá đỡ từ cfg cũ vào water_systems
        sp_defaults = base_support_from_legacy(cfg)
        for sys_k in SYSTEM_KEYS:
            if sys_k in water_systems and isinstance(water_systems[sys_k], dict):
                water_systems[sys_k]["supports"] = copy.deepcopy(sp_defaults)

        # Di chuyển giá trị bảo ôn Chiller từ cfg cũ
        chiller_insul = water_systems.get(SYSTEM_CHILLER, {}).get("insulation", {})
        if "pipe_sys_filter" in cfg:
            water_systems.get(SYSTEM_CHILLER, {})["system_filter"] = _clean_str(cfg.get("pipe_sys_filter"))
        if isinstance(chiller_insul, dict):
            if "default_insul_type" in cfg:
                chiller_insul["insulation_type"] = _clean_str(cfg.get("default_insul_type"))
            if "pipe_sys_filter" in cfg:
                chiller_insul["system_filter"] = _clean_str(cfg.get("pipe_sys_filter"))
            if "condensate_insul_type" in cfg:
                chiller_insul["condensate_type"] = _clean_str(cfg.get("condensate_insul_type"))
            if "cond_sys_filter" in cfg:
                chiller_insul["cond_sys_filter"] = _clean_str(cfg.get("cond_sys_filter"))
            if "condensate_thickness_mm" in cfg:
                chiller_insul["condensate_thickness_mm"] = _clean_num(cfg.get("condensate_thickness_mm"))
            if "default_thickness_mm" in cfg:
                chiller_insul["default_thickness_mm"] = _clean_num(cfg.get("default_thickness_mm"))

            # Ma trận độ dày
            th_matrix = [
                {"min_dn": 15, "max_dn": 25, "indoor_mm": _clean_num(cfg.get("thick_dn25", 19)), "outdoor_mm": _clean_num(cfg.get("thick_out_dn25", 25))},
                {"min_dn": 32, "max_dn": 50, "indoor_mm": _clean_num(cfg.get("thick_dn50", 25)), "outdoor_mm": _clean_num(cfg.get("thick_out_dn50", 32))},
                {"min_dn": 65, "max_dn": 100, "indoor_mm": _clean_num(cfg.get("thick_dn100", 32)), "outdoor_mm": _clean_num(cfg.get("thick_out_dn100", 38))},
                {"min_dn": 125, "max_dn": 150, "indoor_mm": _clean_num(cfg.get("thick_dn150", 38)), "outdoor_mm": _clean_num(cfg.get("thick_out_dn150", 50))},
                {"min_dn": 200, "max_dn": None, "indoor_mm": _clean_num(cfg.get("thick_dn200", 50)), "outdoor_mm": _clean_num(cfg.get("thick_out_dn200", 50))},
            ]
            chiller_insul["thickness_matrix"] = th_matrix

        cfg["water_systems"] = water_systems
    else:
        split_legacy_plumbing(water_systems)
        # Đảm bảo đủ các hệ thống
        for sys_k in SYSTEM_KEYS:
            if sys_k not in water_systems or not isinstance(water_systems[sys_k], dict):
                water_systems[sys_k] = default_water_system_config(sys_k)
        cfg["water_systems"] = water_systems

    return cfg


def base_support_from_legacy(cfg):
    """Trích xuất thiết lập giá đỡ từ dict cũ."""
    sp_matrix = [
        {"min_dn": 15, "max_dn": 25, "spacing_steel_mm": _clean_num(cfg.get("spacing_dn25", 1500)), "spacing_plastic_mm": _clean_num(cfg.get("spacing_plastic_dn25", 1000)), "rod": _clean_str(cfg.get("rod_dn25", "M8"))},
        {"min_dn": 32, "max_dn": 50, "spacing_steel_mm": _clean_num(cfg.get("spacing_dn50", 2000)), "spacing_plastic_mm": _clean_num(cfg.get("spacing_plastic_dn50", 1200)), "rod": _clean_str(cfg.get("rod_dn50", "M10"))},
        {"min_dn": 65, "max_dn": 100, "spacing_steel_mm": _clean_num(cfg.get("spacing_dn100", 2500)), "spacing_plastic_mm": _clean_num(cfg.get("spacing_plastic_dn100", 1500)), "rod": _clean_str(cfg.get("rod_dn100", "M10"))},
        {"min_dn": 125, "max_dn": 150, "spacing_steel_mm": _clean_num(cfg.get("spacing_dn150", 3000)), "spacing_plastic_mm": _clean_num(cfg.get("spacing_plastic_dn150", 1800)), "rod": _clean_str(cfg.get("rod_dn150", "M12"))},
        {"min_dn": 200, "max_dn": None, "spacing_steel_mm": _clean_num(cfg.get("spacing_dn200", 3500)), "spacing_plastic_mm": _clean_num(cfg.get("spacing_plastic_dn200", 2000)), "rod": _clean_str(cfg.get("rod_dn200", "M16"))},
    ]
    return {
        "hanger_symbol": _clean_str(cfg.get("default_hanger", "")),
        "fitting_offset_mm": _clean_num(cfg.get("fitting_offset_mm", 300.0)),
        "max_slope_percent": _clean_num(cfg.get("max_slope_percent", 2.5)),
        "min_pipe_length_mm": _clean_num(cfg.get("min_pipe_length_mm", 400.0)),
        "raycast_floor": bool(cfg.get("raycast_floor", True)),
        "fit_insulation": bool(cfg.get("fit_insulation", True)),
        "ignore_vertical": bool(cfg.get("ignore_vertical", True)),
        "spacing_matrix": sp_matrix,
        "consumer_note": "Quy cách giá đỡ chuẩn hệ thống; công cụ rải giá đỡ hiện tại tuân theo thiết lập dùng chung của mô hình."
    }


def populate_legacy_keys_from_water(cfg):
    """
    Cập nhật các key legacy ở cấp gốc (root) từ cấu hình water_systems (ưu tiên Chiller/Plumbing)
    để các công cụ như AutoInsulation, Support vẫn chạy đúng mà không cần sửa code các công cụ đó.
    """
    if not isinstance(cfg, dict):
        return cfg
    ws = cfg.get("water_systems")
    if not isinstance(ws, dict):
        return cfg

    # Lấy thông số từ Chiller
    chiller = ws.get(SYSTEM_CHILLER, {})
    if isinstance(chiller, dict):
        # Support
        sp = chiller.get("supports", {})
        if isinstance(sp, dict):
            if "hanger_symbol" in sp:
                cfg["default_hanger"] = sp.get("hanger_symbol", "")
            if "fitting_offset_mm" in sp:
                cfg["fitting_offset_mm"] = sp.get("fitting_offset_mm", 300.0)
            if "max_slope_percent" in sp:
                cfg["max_slope_percent"] = sp.get("max_slope_percent", 2.5)
            if "min_pipe_length_mm" in sp:
                cfg["min_pipe_length_mm"] = sp.get("min_pipe_length_mm", 400.0)
            if "raycast_floor" in sp:
                cfg["raycast_floor"] = sp.get("raycast_floor", True)
            if "fit_insulation" in sp:
                cfg["fit_insulation"] = sp.get("fit_insulation", True)
            if "ignore_vertical" in sp:
                cfg["ignore_vertical"] = sp.get("ignore_vertical", True)

            for row in sp.get("spacing_matrix", []):
                if isinstance(row, dict):
                    dn_min = row.get("min_dn")
                    if dn_min == 15:
                        cfg["spacing_dn25"] = row.get("spacing_steel_mm", 1500)
                        cfg["spacing_plastic_dn25"] = row.get("spacing_plastic_mm", 1000)
                        cfg["rod_dn25"] = row.get("rod", "M8")
                    elif dn_min == 32:
                        cfg["spacing_dn50"] = row.get("spacing_steel_mm", 2000)
                        cfg["spacing_plastic_dn50"] = row.get("spacing_plastic_mm", 1200)
                        cfg["rod_dn50"] = row.get("rod", "M10")
                    elif dn_min == 65:
                        cfg["spacing_dn100"] = row.get("spacing_steel_mm", 2500)
                        cfg["spacing_plastic_dn100"] = row.get("spacing_plastic_mm", 1500)
                        cfg["rod_dn100"] = row.get("rod", "M10")
                    elif dn_min == 125:
                        s_150 = row.get("spacing_steel_mm", 3000)
                        cfg["spacing_dn125"] = s_150
                        cfg["spacing_dn150"] = s_150
                        cfg["spacing_plastic_dn150"] = row.get("spacing_plastic_mm", 1800)
                        cfg["rod_dn150"] = row.get("rod", "M12")
                    elif dn_min == 200:
                        cfg["spacing_dn200"] = row.get("spacing_steel_mm", 3500)
                        cfg["spacing_plastic_dn200"] = row.get("spacing_plastic_mm", 2000)
                        cfg["rod_dn200"] = row.get("rod", "M16")

        # Insulation
        insul = chiller.get("insulation", {})
        if isinstance(insul, dict):
            if "insulation_type" in insul:
                cfg["default_insul_type"] = insul.get("insulation_type", "")
            if "system_filter" in insul:
                cfg["pipe_sys_filter"] = insul.get("system_filter", "CHWS, CHWR")
            if "condensate_type" in insul:
                cfg["condensate_insul_type"] = insul.get("condensate_type", "")
            if "cond_sys_filter" in insul:
                cfg["cond_sys_filter"] = insul.get("cond_sys_filter", "CD, CDP")
            if "condensate_thickness_mm" in insul:
                cfg["condensate_thickness_mm"] = insul.get("condensate_thickness_mm", 19.0)
            if "default_thickness_mm" in insul:
                cfg["default_thickness_mm"] = insul.get("default_thickness_mm", 25.0)
            if "use_fallback" in insul:
                cfg["use_fallback"] = insul.get("use_fallback", True)

            for row in insul.get("thickness_matrix", []):
                if isinstance(row, dict):
                    dn_min = row.get("min_dn")
                    if dn_min == 15:
                        cfg["thick_dn25"] = row.get("indoor_mm", 19)
                        cfg["thick_out_dn25"] = row.get("outdoor_mm", 25)
                    elif dn_min == 32:
                        cfg["thick_dn50"] = row.get("indoor_mm", 25)
                        cfg["thick_out_dn50"] = row.get("outdoor_mm", 32)
                    elif dn_min == 65:
                        cfg["thick_dn100"] = row.get("indoor_mm", 32)
                        cfg["thick_out_dn100"] = row.get("outdoor_mm", 38)
                    elif dn_min == 125:
                        th_150 = row.get("indoor_mm", 38)
                        cfg["thick_dn125"] = th_150
                        cfg["thick_dn150"] = th_150
                        cfg["thick_out_dn150"] = row.get("outdoor_mm", 50)
                    elif dn_min == 200:
                        cfg["thick_dn200"] = row.get("indoor_mm", 50)
                        cfg["thick_out_dn200"] = row.get("outdoor_mm", 50)

    return cfg


# ==================== EXTENSIBLE STORAGE DỰ ÁN ====================

def _extensible_schema(create=False):
    """Tìm hoặc tạo Schema ExtensibleStorage cho Water Materials."""
    try:
        from System import Guid
        from Autodesk.Revit.DB.ExtensibleStorage import Schema, SchemaBuilder, AccessLevel
        from System import String
        schema_guid = Guid(WATER_PROJECT_GUID)
        s = Schema.Lookup(schema_guid)
        if s is None and create:
            builder = SchemaBuilder(schema_guid)
            builder.SetSchemaName(WATER_SCHEMA_NAME)
            builder.SetReadAccessLevel(AccessLevel.Public)
            builder.SetWriteAccessLevel(AccessLevel.Public)
            builder.AddSimpleField("Payload", String)
            s = builder.Finish()
        return s
    except Exception:
        return None


def repair_text(value):
    """Undo UTF-8 text once stored as Latin-1 ("á»\x90ng" -> "Ống"), at any depth; good text is unchanged."""
    if isinstance(value, dict):
        return dict((repair_text(key), repair_text(item)) for key, item in value.items())
    if isinstance(value, list):
        return [repair_text(item) for item in value]
    if isinstance(value, text_type) and any(u"\x80" <= char <= u"\xff" for char in value):
        try:
            return value.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return value


def read_project(doc):
    """
    Đọc cấu hình vật tư hệ nước lưu trong ProjectInformation của tài liệu Revit.
    Phân biệt rõ ràng giữa trường hợp chưa có lưu trữ (trả về None) và dữ liệu bị hỏng (báo lỗi).
    """
    if doc is None or getattr(doc, "IsFamilyDocument", False):
        return None
    try:
        proj_info = doc.ProjectInformation
        if proj_info is None:
            return None
        schema = _extensible_schema(create=False)
        if schema is None:
            return None
        entity = proj_info.GetEntity(schema)
        if not entity.IsValid():
            return None
        from System import String
        raw_json = entity.Get[String]("Payload")
        if not raw_json or not raw_json.strip():
            return None
    except Exception as ex:
        # Lỗi truy cập API hoặc Schema
        return None

    try:
        res = json.loads(raw_json)
        if isinstance(res, dict):
            return repair_text(res)
        raise ValueError("Dữ liệu ExtensibleStorage không phải là đối tượng JSON (dictionary).")
    except Exception as ex:
        raise ValueError("Lỗi cấu trúc dữ liệu ExtensibleStorage hỏng: {}".format(ex))


def save_project(doc, water_payload):
    """
    Ghi cấu hình vật tư hệ nước vào ProjectInformation của tài liệu Revit.
    Hỗ trợ cả trường hợp đã có Transaction hoặc tự mở Transaction nếu trong TransactionGroup.
    """
    if doc is None or getattr(doc, "IsFamilyDocument", False):
        return False
    try:
        from System import String
        from Autodesk.Revit.DB.ExtensibleStorage import Entity
        from duct_joint_json import dumps_ascii
        schema = _extensible_schema(create=True)
        if schema is None:
            raise ValueError("Không thể tạo Schema ExtensibleStorage cho PykhangWaterMaterialV1.")

        water_payload = repair_text(water_payload)
        entity = Entity(schema)
        json_str = dumps_ascii(water_payload, indent=2, sort_keys=True)
        entity.Set[String]("Payload", json_str)

        is_modifiable = getattr(doc, "IsModifiable", False)
        if not is_modifiable:
            from Autodesk.Revit.DB import Transaction
            t = Transaction(doc, "Lưu quy cách vật tư hệ nước")
            t.Start()
            try:
                doc.ProjectInformation.SetEntity(entity)
                t.Commit()
            except Exception:
                t.RollBack()
                raise
        else:
            doc.ProjectInformation.SetEntity(entity)

        # Kiểm tra đọc lại ngay lập tức để xác minh tính toàn vẹn
        read_back = read_project(doc)
        if dumps_ascii(read_back, sort_keys=True) != dumps_ascii(water_payload, sort_keys=True):
            raise ValueError("Xác minh ghi ExtensibleStorage thất bại: dữ liệu đọc lại không khớp với dữ liệu vừa ghi.")
        return True
    except Exception as ex:
        ex_msg = getattr(ex, "message", None) or str(ex)
        if isinstance(ex_msg, str):
            try:
                ex_msg = ex_msg.decode("utf-8")
            except Exception:
                pass
        raise ValueError(u"Lỗi lưu cấu hình ExtensibleStorage: {}".format(ex_msg))


load_project = read_project


def overlay(doc, cfg):
    """
    Đọc cấu hình từ dự án Revit (nếu có) và hòa trộn (overlay) vào cấu hình hoạt động.
    Bảo đảm A/B isolation: Catalog, Requisitions, Staff của Dự án A KHÔNG BAO GIỜ bị rò rỉ sang Dự án B!
    Nếu tài liệu chưa có lưu trữ dự án, khởi tạo fresh default catalog, empty staff và empty requisitions.
    """
    cfg = copy.deepcopy(cfg) if isinstance(cfg, dict) else {}
    cfg = migrate_legacy_settings(cfg)

    ws = cfg.setdefault("water_systems", {})
    if not isinstance(ws, dict):
        return cfg

    stored = None
    if doc is not None and not getattr(doc, "IsFamilyDocument", False):
        stored = read_project(doc)

    if stored is not None and isinstance(stored, dict):
        stored_ws = stored.get("water_systems") if "water_systems" in stored else stored
        if isinstance(stored_ws, dict):
            split_legacy_plumbing(stored_ws)
            for k in SYSTEM_KEYS:
                if k in stored_ws and isinstance(stored_ws[k], dict):
                    # Overlay cấu hình quy cách và danh sách requisitions riêng của model này
                    ws[k] = copy.deepcopy(stored_ws[k])
            # Piping System Types the leader marked "Không thuộc" (MEP Setting classification step)
            ws["excluded_system_types"] = copy.deepcopy(stored_ws.get("excluded_system_types") or [])
            cfg["water_systems"] = ws
            cfg = populate_legacy_keys_from_water(cfg)
    else:
        # Dự án chưa có ExtensibleStorage: khởi tạo fresh default catalog và rỗng requisitions / staff
        for k in SYSTEM_KEYS:
            if k in ws and isinstance(ws[k], dict):
                default_sys = default_water_system_config(k)
                ws[k]["catalog_items"] = copy.deepcopy(default_sys.get("catalog_items", []))
                ws[k]["requisition_defaults"] = copy.deepcopy(default_sys.get("requisition_defaults", {}))
                ws[k]["requisitions"] = []
                ws[k].pop("staff", None)
        ws.pop("excluded_system_types", None)
        cfg["water_systems"] = ws
        cfg = populate_legacy_keys_from_water(cfg)

    return cfg


def sanitize_water_for_machine_settings(cfg):
    """
    Loại bỏ toàn bộ dữ liệu mang tính định danh và cấu hình riêng của dự án
    (catalog_items, requisition_defaults, staff, requisitions, lịch sử phiếu, thông tin hợp đồng / nhân sự)
    trước khi lưu vào settings_manager trên máy người dùng, ngăn ngừa rò rỉ A/B sang project khác.
    Store NO water project payload in machine settings.
    """
    cleaned = copy.deepcopy(cfg) if isinstance(cfg, dict) else {}
    target_dicts = []
    if "water_systems" in cleaned and isinstance(cleaned["water_systems"], dict):
        target_dicts.append(cleaned["water_systems"])
    target_dicts.append(cleaned)

    for d in target_dicts:
        d.pop("excluded_system_types", None)
        for k in SYSTEM_KEYS:
            if k in d and isinstance(d[k], dict):
                sys_dict = d[k]
                sys_dict.pop("catalog_items", None)
                sys_dict.pop("system_types", None)
                sys_dict.pop("requisitions", None)
                sys_dict.pop("requisition_defaults", None)
                sys_dict.pop("staff", None)
                sys_dict.pop("project_name", None)
                sys_dict.pop("contract", None)
                sys_dict.pop("sm_name", None)
                sys_dict.pop("pm_name", None)
    return cleaned


def validate_water_config(water_systems):
    """Kiểm tra tính hợp lệ của cấu hình 3 hệ thống nước."""
    errors = []
    if not isinstance(water_systems, dict):
        errors.append("Cấu hình water_systems phải là một dictionary.")
        return False, errors

    if "water_systems" in water_systems and isinstance(water_systems["water_systems"], dict):
        water_systems = water_systems["water_systems"]

    for k in SYSTEM_KEYS:
        if k not in water_systems:
            errors.append("Thiếu cấu hình cho hệ thống: '{}'.".format(k))
            continue
        sys_cfg = water_systems[k]
        if not isinstance(sys_cfg, dict):
            errors.append("Cấu hình hệ thống '{}' không hợp lệ (phải là dict).".format(k))
            continue

        # Kiểm tra standard length & min remainder
        std_len = sys_cfg.get("standard_length_mm")
        min_rem = sys_cfg.get("min_remainder_mm")
        if std_len is not None and std_len != "":
            if not _is_finite_num(std_len) or _clean_num(std_len, -1) <= 0:
                errors.append("Chiều dài ống chuẩn của hệ '{}' phải là số hữu hạn dương (nhận: {}).".format(k, std_len))
        if min_rem is not None and min_rem != "":
            if not _is_finite_num(min_rem) or _clean_num(min_rem, -1) < 0:
                errors.append("Đoạn ống ngắn tối thiểu của hệ '{}' phải là số hữu hạn không âm (nhận: {}).".format(k, min_rem))

        num_std = _clean_num(std_len)
        num_rem = _clean_num(min_rem)
        if num_std is not None and num_rem is not None:
            if num_rem >= num_std:
                errors.append("Đoạn ngắn tối thiểu ({}) phải nhỏ hơn chiều dài chuẩn ({}) ở hệ '{}' (không được lớn hơn hoặc bằng chiều dài chuẩn).".format(num_rem, num_std, k))

        # Kiểm tra supports
        sp = sys_cfg.get("supports")
        if sp is not None and not isinstance(sp, dict):
            errors.append("Mục supports của hệ '{}' phải là dict.".format(k))
        elif isinstance(sp, dict):
            dp_preset = sp.get("double_pipe_preset")
            if dp_preset is not None:
                if not isinstance(dp_preset, dict):
                    errors.append("Mục double_pipe_preset của hệ '{}' phải là dict.".format(k))
                elif "rows" in dp_preset and not isinstance(dp_preset["rows"], list):
                    errors.append("Mục rows trong double_pipe_preset của hệ '{}' phải là list.".format(k))

        # Kiểm tra catalog_items
        cat = sys_cfg.get("catalog_items")
        if cat is not None and not isinstance(cat, list):
            errors.append("Danh mục catalog_items của hệ '{}' phải là danh sách (list).".format(k))

        # Kiểm tra insulation
        insul = sys_cfg.get("insulation")
        if isinstance(insul, dict):
            c_method = insul.get("calc_method", "")
            if c_method and c_method not in ("workbook", "geometry"):
                errors.append("Phương pháp tính bảo ôn '{}' không nằm trong danh mục hỗ trợ ('workbook', 'geometry') ở hệ '{}'.".format(c_method, k))

    return (len(errors) == 0), errors
