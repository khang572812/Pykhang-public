# -*- coding: utf-8 -*-
"""
chiller_support_rules.py — Quy tắc, quy cách dự án và kiểm tra hợp lệ
cho cụm giá đỡ đôi ống Chiller nằm ngang (Double-pipe Chiller Supports).
Tương thích hoàn toàn cả IronPython 2.7 (Revit 2025) và CPython 3.12.
"""
from __future__ import division, unicode_literals
import copy
import math
import re
import sys

if sys.version_info[0] < 3:
    text_type = unicode
    string_types = (str, unicode)
else:
    text_type = str
    string_types = (str,)


CHILLER_DOUBLE_PIPE_ROWS = [
    {"dn": 15, "max_spacing_mm": 2000, "kg_per_m": 1.46, "rod": "M10", "support_section": "V30x30x3", "drop_in": "M10", "u_channel": "-", "channel_bolt": "-", "foam": "Tr\xf2n"},
    {"dn": 20, "max_spacing_mm": 2000, "kg_per_m": 2.03, "rod": "M10", "support_section": "V30x30x3", "drop_in": "M10", "u_channel": "-", "channel_bolt": "-", "foam": "Tr\xf2n"},
    {"dn": 25, "max_spacing_mm": 2000, "kg_per_m": 3.06, "rod": "M10", "support_section": "V30x30x3", "drop_in": "M10", "u_channel": "-", "channel_bolt": "-", "foam": "Tr\xf2n"},
    {"dn": 32, "max_spacing_mm": 2000, "kg_per_m": 4.36, "rod": "M10", "support_section": "V30x30x3", "drop_in": "M10", "u_channel": "-", "channel_bolt": "-", "foam": "Tr\xf2n"},
    {"dn": 40, "max_spacing_mm": 2000, "kg_per_m": 5.37, "rod": "M10", "support_section": "V30x30x3", "drop_in": "M10", "u_channel": "-", "channel_bolt": "-", "foam": "Tr\xf2n"},
    {"dn": 50, "max_spacing_mm": 2000, "kg_per_m": 7.60, "rod": "M10", "support_section": "V40x40x4", "drop_in": "M10", "u_channel": "-", "channel_bolt": "-", "foam": "Tr\xf2n"},
    {"dn": 65, "max_spacing_mm": 2000, "kg_per_m": 11.71, "rod": "M10", "support_section": "V50x50x5", "drop_in": "M10", "u_channel": "-", "channel_bolt": "-", "foam": "Tr\xf2n"},
    {"dn": 80, "max_spacing_mm": 2000, "kg_per_m": 16.05, "rod": "M10", "support_section": "V50x50x5", "drop_in": "M10", "u_channel": "-", "channel_bolt": "-", "foam": "Tr\xf2n"},
    {"dn": 100, "max_spacing_mm": 2000, "kg_per_m": 24.28, "rod": "M10", "support_section": "V50x50x5", "drop_in": "M10", "u_channel": "-", "channel_bolt": "-", "foam": "Tr\xf2n"},
    {"dn": 125, "max_spacing_mm": 3000, "kg_per_m": 37.87, "rod": "M10", "support_section": "V50x50x5", "drop_in": "M10", "u_channel": "-", "channel_bolt": "-", "foam": "Vu\xf4ng"},
    {"dn": 150, "max_spacing_mm": 3000, "kg_per_m": 46.90, "rod": "M10", "support_section": "V50x50x5", "drop_in": "M10", "u_channel": "-", "channel_bolt": "-", "foam": "Vu\xf4ng"},
    {"dn": 200, "max_spacing_mm": 3000, "kg_per_m": 74.82, "rod": "M10", "support_section": "U100x46x4.5", "drop_in": "-", "u_channel": "U100x46x4.5", "channel_bolt": "M10", "foam": "Vu\xf4ng"},
    {"dn": 250, "max_spacing_mm": 3000, "kg_per_m": 111.12, "rod": "M12", "support_section": "U100x46x4.5", "drop_in": "-", "u_channel": "U100x46x4.5", "channel_bolt": "M10", "foam": "Vu\xf4ng"},
    {"dn": 300, "max_spacing_mm": 3000, "kg_per_m": 151.86, "rod": "M12", "support_section": "U150x75x6.5", "drop_in": "-", "u_channel": "U150x75x6.5", "channel_bolt": "M12", "foam": "Vu\xf4ng"},
    {"dn": 350, "max_spacing_mm": 3000, "kg_per_m": 181.81, "rod": "M12", "support_section": "U150x75x6.5", "drop_in": "-", "u_channel": "U150x75x6.5", "channel_bolt": "M12", "foam": "Vu\xf4ng"},
    {"dn": 400, "max_spacing_mm": 3000, "kg_per_m": 237.25, "rod": "M16", "support_section": "U150x75x6.5", "drop_in": "-", "u_channel": "U150x75x6.5", "channel_bolt": "M12", "foam": "Vu\xf4ng"},
]

DEFAULT_VERTICAL_NOTE = "Tr\u1ee5c \u0111\u1ee9ng: 1 \u0111i\u1ec3m neo c\u1ed1 \u0111\u1ecbnh / t\u1ea7ng (ghi ch\xfa tham kh\u1ea3o)"
DEFAULT_SOURCE_NOTE = "Chi ti\u1ebft thi\u1ebft k\u1ebf gi\xe1 \u0111\u1ee1 \u0111\xf4i \u1ed1ng Chiller n\u1eb1m ngang"

# 5 Quy cách tiết diện thép duy nhất trong 16 cỡ DN của dự án
UNIQUE_PROFILES = {
    "V30x30x3": {
        "shape": "V",
        "description": "Th\xe9p g\xf3c \u0111\u1ec1u c\u1ea1nh V30x30x3",
        "height_mm": 30.0,
        "flange_width_mm": 30.0,
        "thickness_mm": 3.0,
        "dns": [15, 20, 25, 32, 40],
        "mandatory_params": ["Chi\u1ec1u cao", "B\u1ea3n r\u1ed9ng", "\u0110\u1ed9 d\xe0y"]
    },
    "V40x40x4": {
        "shape": "V",
        "description": "Th\xe9p g\xf3c \u0111\u1ec1u c\u1ea1nh V40x40x4",
        "height_mm": 40.0,
        "flange_width_mm": 40.0,
        "thickness_mm": 4.0,
        "dns": [50],
        "mandatory_params": ["Chi\u1ec1u cao", "B\u1ea3n r\u1ed9ng", "\u0110\u1ed9 d\xe0y"]
    },
    "V50x50x5": {
        "shape": "V",
        "description": "Th\xe9p g\xf3c \u0111\u1ec1u c\u1ea1nh V50x50x5",
        "height_mm": 50.0,
        "flange_width_mm": 50.0,
        "thickness_mm": 5.0,
        "dns": [65, 80, 100, 125, 150],
        "mandatory_params": ["Chi\u1ec1u cao", "B\u1ea3n r\u1ed9ng", "\u0110\u1ed9 d\xe0y"]
    },
    "U100x46x4.5": {
        "shape": "U",
        "description": "Th\xe9p h\xecnh ch\u1eef U100x46x4.5",
        "height_mm": 100.0,
        "flange_width_mm": 46.0,
        "thickness_mm": 4.5,
        "dns": [200, 250],
        "mandatory_params": ["Chi\u1ec1u cao", "B\u1ea3n r\u1ed9ng", "\u0110\u1ed9 d\xe0y", "U_Channel", "Channel_Bolt"]
    },
    "U150x75x6.5": {
        "shape": "U",
        "description": "Th\xe9p h\xecnh ch\u1eef U150x75x6.5",
        "height_mm": 150.0,
        "flange_width_mm": 75.0,
        "thickness_mm": 6.5,
        "dns": [300, 350, 400],
        "mandatory_params": ["Chi\u1ec1u cao", "B\u1ea3n r\u1ed9ng", "\u0110\u1ed9 d\xe0y", "U_Channel", "Channel_Bolt"]
    }
}


def get_default_chiller_double_support_preset():
    """Tạo dict cấu hình chuẩn dự án cho giá đỡ đôi ống Chiller (16 dòng)."""
    return {
        "enabled": True,
        "source": DEFAULT_SOURCE_NOTE,
        "revision": "",
        "vertical_note": DEFAULT_VERTICAL_NOTE,
        "rows": copy.deepcopy(CHILLER_DOUBLE_PIPE_ROWS)
    }


def project_preset(stored):
    """
    Đọc bảng giá đỡ đôi Chiller từ dữ liệu hệ nước lưu trong dự án -> (enabled, rows).
    MEP Setting lưu thẳng các hệ; bản cũ có thể bọc trong 'water_systems'.
    Chưa có dữ liệu -> (True, None): dùng bảng chuẩn.
    """
    node = stored if isinstance(stored, dict) else {}
    if isinstance(node.get("water_systems"), dict):
        node = node["water_systems"]
    for key in ("chiller", "supports", "double_pipe_preset"):
        node = node.get(key)
        if not isinstance(node, dict):
            return True, None
    rows = node.get("rows")
    return bool(node.get("enabled", True)), (copy.deepcopy(rows) if isinstance(rows, list) else None)


def parse_section_height_mm(section_str):
    """
    Trích xuất chiều cao tiết diện thép (mm) từ chuỗi quy cách:
    V30x30x3 -> 30, V40x40x4 -> 40, V50x50x5 -> 50,
    U100x46x4.5 -> 100, U150x75x6.5 -> 150.
    """
    s = text_type(section_str).strip().upper()
    m = re.match(r'^[VU](\d+)', s)
    if m:
        return float(m.group(1))
    return 100.0


def parse_rod_diameter_mm(rod_str):
    """Trích xuất đường kính ty ren (mm) từ chuỗi 'M10' -> 10.0, 'M12' -> 12.0, 'M16' -> 16.0."""
    s = text_type(rod_str).strip().upper()
    m = re.match(r'^M?(\d+)', s)
    if m:
        return float(m.group(1))
    return 10.0


def find_preset_row(dn, preset_rows=None):
    """Tìm dòng quy cách theo nominal DN."""
    rows = preset_rows if preset_rows is not None else CHILLER_DOUBLE_PIPE_ROWS
    try:
        target_dn = int(round(float(dn)))
    except (ValueError, TypeError):
        return None
    for r in rows:
        try:
            if int(round(float(r.get("dn", 0)))) == target_dn:
                return dict(r)
        except (ValueError, TypeError):
            continue
    return None


def validate_family_profile_mapping(family_info, preset_row):
    """
    Xác minh Family có đầy đủ thông số hình học tiết diện thực (shape, flange width,
    thickness) và các thuộc tính bắt buộc (foam, anchor, u_channel, channel_bolt)
    theo bảng quy cách dự án.
    Nếu Family thiếu bất kỳ thuộc tính bắt buộc nào -> FAIL CLOSED (raise ValueError),
    không cho phép tự ý suy đoán hoặc gán sai hình học.
    """
    section_name = preset_row.get("support_section")
    profile = UNIQUE_PROFILES.get(section_name)
    if not profile:
        raise ValueError("Quy c\xe1ch th\xe9p '{}' kh\xf4ng n\u1eb1m trong 5 quy c\xe1ch chu\u1ea9n c\u1ee7a d\u1ef1 \xe1n.".format(section_name))

    missing = []
    
    # 1. Kiểm tra hình dạng hình học tiết diện (V-angle vs U-channel)
    fam_shape = text_type(family_info.get("shape") or family_info.get("PK_ProfileShape") or "").upper()
    req_shape = profile["shape"].upper()
    if fam_shape and fam_shape != req_shape:
        missing.append("H\xecnh d\u1ea1ng ti\u1ebft di\u1ec7n kh\xf4ng kh\u1edbp: y\xeau c\u1ea7u th\xe9p '{}' ({}) nh\u01b0ng Family l\xe0 '{}'".format(
            req_shape, profile["description"], fam_shape))
    elif not fam_shape and req_shape == "V":
        is_u_family = bool(family_info.get("is_u_family", False)) or "U" in text_type(family_info.get("family_name", ""))
        if is_u_family:
            missing.append("Family '{}' l\xe0 th\xe9p h\xecnh U, kh\xf4ng th\u1ec3 thay th\u1ebf cho th\xe9p g\xf3c V ({})".format(
                family_info.get("family_name", "Unknown"), profile["description"]))

    # 2. Kiểm tra bề rộng cánh (Flange width)
    fam_width = family_info.get("flange_width_mm") or family_info.get("width_mm")
    req_width = profile["flange_width_mm"]
    if fam_width is None:
        missing.append("Thi\u1ebfu tham s\u1ed1 b\u1ec1 r\u1ed9ng c\xe1nh (B\u1ea3n r\u1ed9ng / FlangeWidth: y\xeau c\u1ea7u {:.1f} mm)".format(req_width))
    elif abs(float(fam_width) - req_width) > 0.5 and not family_info.get("flange_width_is_instance"):
        missing.append("B\u1ec1 r\u1ed9ng c\xe1nh kh\xf4ng \u0111\xfang ({:.1f} mm vs y\xeau c\u1ea7u {:.1f} mm)".format(float(fam_width), req_width))

    # 3. Kiểm tra chiều dày (Thickness)
    fam_thick = family_info.get("thickness_mm") or family_info.get("web_thickness_mm")
    req_thick = profile["thickness_mm"]
    if fam_thick is None:
        missing.append("Thi\u1ebfu tham s\u1ed1 chi\u1ec1u d\xe0y (\u0110\u1ed9 d\xe0y / Thickness: y\xeau c\u1ea7u {:.1f} mm)".format(req_thick))
    elif abs(float(fam_thick) - req_thick) > 0.5 and not family_info.get("thickness_is_instance"):
        missing.append("Chi\u1ec1u d\xe0y kh\xf4ng \u0111\xfang ({:.1f} mm vs y\xeau c\u1ea7u {:.1f} mm)".format(float(fam_thick), req_thick))

    # 4. Kiểm tra thuộc tính Foam
    req_foam = preset_row.get("foam")
    fam_foam = family_info.get("foam") or family_info.get("PK_Foam")
    if fam_foam is None and not family_info.get("supports_foam_property"):
        missing.append("Thi\u1ebfu thu\u1ed9c t\xednh g\u1ed1i foam (y\xeau c\u1ea7u foam {})".format(req_foam))
    elif fam_foam is not None and not family_info.get("foam_is_instance"):
        ff = text_type(fam_foam).lower()
        rf = text_type(req_foam).lower()
        is_round_req = ("tr" in rf) or ("round" in rf)
        is_square_req = ("vu" in rf) or ("square" in rf)
        is_round_fam = ("tr" in ff) or ("round" in ff)
        is_square_fam = ("vu" in ff) or ("square" in ff)
        if is_round_req and not is_round_fam:
            missing.append("Lo\u1ea1i g\u1ed1i foam kh\xf4ng kh\u1edbp: y\xeau c\u1ea7u foam Tr\xf2n nh\u01b0ng Family khai b\xe1o '{}'".format(fam_foam))
        elif is_square_req and not is_square_fam:
            missing.append("Lo\u1ea1i g\u1ed1i foam kh\xf4ng kh\u1edbp: y\xeau c\u1ea7u foam Vu\xf4ng nh\u01b0ng Family khai b\xe1o '{}'".format(fam_foam))

    # 5. Kiểm tra thuộc tính Neo (Drop-in anchor)
    req_anchor = preset_row.get("drop_in")
    if req_anchor and req_anchor != "-":
        fam_anchor = family_info.get("drop_in") or family_info.get("PK_Anchor")
        if fam_anchor is None and not family_info.get("supports_anchor_property"):
            missing.append("Thi\u1ebfu thu\u1ed9c t\xednh bu l\xf4ng neo (Drop-in: y\xeau c\u1ea7u {})".format(req_anchor))
        elif fam_anchor is not None and not family_info.get("anchor_is_instance") and text_type(req_anchor).upper() not in text_type(fam_anchor).upper():
            missing.append("C\u1ee1 bu l\xf4ng neo kh\xf4ng kh\u1edbp: y\xeau c\u1ea7u {} nh\u01b0ng Family khai b\xe1o '{}'".format(req_anchor, fam_anchor))

    # 6. Kiểm tra Thép U phụ và Bu lông kẹp U (cho DN 200..400)
    req_uchan = preset_row.get("u_channel")
    if req_uchan and req_uchan != "-":
        fam_uchan = family_info.get("u_channel") or family_info.get("PK_UChannel")
        if fam_uchan is None and not family_info.get("supports_uchannel_property"):
            missing.append("Thi\u1ebfu thu\u1ed9c t\xednh th\xe9p U ph\u1ee5 ({})".format(req_uchan))

    req_bolt = preset_row.get("channel_bolt")
    if req_bolt and req_bolt != "-":
        fam_bolt = family_info.get("channel_bolt") or family_info.get("PK_ChannelBolt")
        if fam_bolt is None and not family_info.get("supports_channel_bolt_property"):
            missing.append("Thi\u1ebfu thu\u1ed9c t\xednh bu l\xf4ng k\u1eb9p U ({})".format(req_bolt))
        elif fam_bolt is not None and not family_info.get("channel_bolt_is_instance") and text_type(req_bolt).upper() not in text_type(fam_bolt).upper():
            missing.append("C\u1ee1 bu l\xf4ng k\u1eb9p U kh\xf4ng kh\u1edbp: y\xeau c\u1ea7u {} nh\u01b0ng Family khai b\xe1o '{}'".format(req_bolt, fam_bolt))

    if missing:
        dn = preset_row.get("dn", "?")
        fam_name = family_info.get("family_name", "Family")
        raise ValueError("B\u1ed1 tr\xed gi\xe1 \u0111\xf4i Chiller DN{} b\u1ecb ch\u1eb7n (fail-closed): Family '{}' thi\u1ebfu c\xe1c th\xf4ng s\u1ed1/h\xecnh h\u1ecdc b\u1eaft bu\u1ed9c cho quy c\xe1ch {}:\n  - {}".format(
            dn, fam_name, section_name, "\n  - ".join(missing)))

    return True


def validate_chiller_double_pipe_selection(records, options=None, preset_rows=None, family_info=None):
    """
    Kiểm tra chặt chẽ điều kiện tiên quyết cho cụm 2 ống Chiller nằm ngang:
    - Đúng 2 ống thẳng, song song, cùng cao độ, có đoạn chồng lấn (overlap).
    - Cùng đường kính danh định DN (reject mixed DN).
    - DN phải nằm trong 16 cỡ DN quy cách chuẩn (15..400) (reject unsupported DN).
    - Phải có bảo ôn (reject uninsulated).
    - Thuộc hệ Chiller / ống thép (reject non-Chiller).
    - Nếu có family_info, xác minh đầy đủ hình dạng tiết diện thực, bề rộng, chiều dày, foam, anchor (fail-closed).
    Trả về dict thông tin đã xác thực và thông số giá đỡ từ bảng quy cách.
    """
    if len(records) != 2:
        raise ValueError("Ch\u1ebf \u0111\u1ed9 gi\xe1 \u0111\u1ee1 \u0111\xf4i Chiller y\xeau c\u1ea7u ch\u1ecdn \u0111\xfang 2 tuy\u1ebfn \u1ed1ng (hi\u1ec7n ch\u1ecdn {} tuy\u1ebfn).".format(len(records)))

    for r in records:
        if r.get('kind') != 'Pipe':
            raise ValueError("ID {}: Ch\u1ec9 \xe1p d\u1ee5ng cho \u1ed1ng n\u01b0\u1edbc (Pipe), kh\xf4ng nh\u1eadn Duct hay CableTray.".format(r.get('id')))

    r0, r1 = records[0], records[1]

    # Kiểm tra phương nằm ngang
    for r in (r0, r1):
        p, q = r['start'], r['end']
        if abs(p[2] - q[2]) > 0.1:
            raise ValueError("ID {}: \u1ed0ng ph\u1ea3i th\u1eb3ng n\u1eb1m ngang. Tr\u1ee5c \u0111\u1ee9ng (Riser) v\xe0 \u1ed1ng nghi\xeang kh\xf4ng thu\u1ed9c ph\u1ea1m vi n\xe0y.".format(r.get('id')))

    # Tính toán khoảng cách tâm và kiểm tra khoảng hở giữa hai tuyến bảo ôn (Fail-closed)
    p0 = r0['start']
    q0 = r0['end']
    p1 = r1['start']
    q1 = r1['end']
    dx = q0[0] - p0[0]
    dy = q0[1] - p0[1]
    seg_len = math.hypot(dx, dy)
    if seg_len < 1.0:
        raise ValueError("Tuyến ống quá ngắn hoặc không xác định được phương.")
    axis = [dx / seg_len, dy / seg_len, 0.0]
    across = [-axis[1], axis[0], 0.0]
    lat0 = (p0[0] * across[0] + p0[1] * across[1] + q0[0] * across[0] + q0[1] * across[1]) * 0.5
    lat1 = (p1[0] * across[0] + p1[1] * across[1] + q1[0] * across[0] + q1[1] * across[1]) * 0.5
    center_sep = abs(lat1 - lat0)
    od0 = float(r0.get('width_mm', 0.0)) + 2.0 * float(r0.get('insulation_mm', 0.0))
    od1 = float(r1.get('width_mm', 0.0)) + 2.0 * float(r1.get('insulation_mm', 0.0))
    clearance = center_sep - (od0 * 0.5 + od1 * 0.5)

    if center_sep <= 1.0:
        raise ValueError("Hai tuyến ống trùng tâm; không thể bố trí giá đỡ đôi.")
    if clearance < -0.1:
        raise ValueError("Bao ngoài hai tuyến đang chồng nhau ({:.1f} mm); xử lý va chạm trước khi gom giá.".format(abs(clearance)))
    if clearance < 20.0:
        raise ValueError("Khoảng hở giữa hai vỏ bọc bảo ôn ({:.1f} mm) nhỏ hơn 20 mm; không đủ chỗ lắp gối foam và cùm kẹp riêng biệt.".format(clearance))

    # Kiểm tra hệ thống Chiller
    for r in (r0, r1):
        sys_name = text_type(r.get('system_name', '')).upper()
        sys_class = text_type(r.get('system_classification', '')).upper()
        pipe_type = text_type(r.get('pipe_type', '')).upper()
        if sys_name or sys_class:
            is_chiller = ('CHW' in sys_name or 'CHILLER' in sys_name or
                          'CHW' in sys_class or 'CHILLER' in sys_class)
            if not is_chiller and sys_name:
                raise ValueError("ID {}: H\u1ec7 th\u1ed1ng '{}' kh\xf4ng ph\u1ea3i h\u1ec7 Chiller. B\u1ea3ng quy c\xe1ch n\xe0y ch\u1ec9 \xe1p d\u1ee5ng cho \u1ed1ng Chiller.".format(r.get('id'), r.get('system_name')))

    # Kiểm tra bảo ôn
    for r in (r0, r1):
        insul = float(r.get('insulation_mm', 0.0) or 0.0)
        if insul <= 0.0:
            raise ValueError("ID {}: \u1ed0ng ch\u01b0a c\xf3 l\u1edbp b\u1ea3o \xf4n. Quy c\xe1ch gi\xe1 \u0111\u1ee1 \u0111\xf4i Chiller y\xeau c\u1ea7u \u1ed1ng c\xf3 b\u1ea3o \xf4n.".format(r.get('id')))

    # Kiểm tra nominal DN riêng biệt với insulated outside geometry
    dn0 = r0.get('nominal_dn')
    dn1 = r1.get('nominal_dn')
    if dn0 is None or dn1 is None:
        raise ValueError("Kh\xf4ng x\xe1c \u0111\u1ecbnh \u0111\u01b0\u1ee3c \u0111\u01b0\u1eddng k\xednh danh \u0111\u1ecbnh DN c\u1ee7a \u1ed1ng.")

    try:
        dn0_val = int(round(float(dn0)))
        dn1_val = int(round(float(dn1)))
    except (ValueError, TypeError):
        raise ValueError("Gi\xe1 tr\u1ecb DN kh\xf4ng h\u1ee3p l\u1ec7 ({} / {}).".format(dn0, dn1))

    if dn0_val != dn1_val:
        raise ValueError("Hai \u1ed1ng c\xf3 c\xe1c c\u1ee1 DN kh\xe1c nhau (DN {} v\xe0 DN {}). B\u1ea3ng quy c\xe1ch gi\xe1 \u0111\u1ee1 \u0111\xf4i ch\u1ec9 \xe1p d\u1ee5ng cho 2 \u1ed1ng c\xf9ng DN.".format(dn0_val, dn1_val))

    # Gom theo đáy thực sau khi tính OD và bảo ôn, cùng hợp đồng với
    # multi_support.make_plan. Dung sai được người dùng cấu hình ở tier_mm.
    center_z0 = (r0['start'][2] + r0['end'][2]) * 0.5
    center_z1 = (r1['start'][2] + r1['end'][2]) * 0.5
    bottom0 = center_z0 - float(r0.get('width_mm', 0.0)) * 0.5 - float(r0.get('insulation_mm', 0.0) or 0.0)
    bottom1 = center_z1 - float(r1.get('width_mm', 0.0)) * 0.5 - float(r1.get('insulation_mm', 0.0) or 0.0)
    tier_tolerance = float((options or {}).get('tier_mm', 5.0))
    bottom_gap = abs(bottom0 - bottom1)
    if bottom_gap > tier_tolerance + 0.001:
        raise ValueError("Hai đáy ống lệch {:.1f} mm, vượt dung sai chia tầng {:.1f} mm; không thể dùng chung một tầng xà.".format(
            bottom_gap, tier_tolerance))

    row = find_preset_row(dn0_val, preset_rows)
    if row is None:
        if preset_rows is None:
            raise ValueError("DN {} kh\xf4ng thu\u1ed9c 16 c\u1ee1 DN chu\u1ea9n c\u1ee7a d\u1ef1 \xe1n: {}.".format(
                dn0_val, ", ".join(text_type(r['dn']) for r in CHILLER_DOUBLE_PIPE_ROWS)))
        valid_dns = [text_type(r.get('dn')) for r in preset_rows if r.get("dn") not in (None, "")]
        raise ValueError("DN {} kh\xf4ng c\xf3 trong b\u1ea3ng gi\xe1 \u0111\u1ee1 \u0111\xf4i Chiller c\u1ee7a d\u1ef1 \xe1n: {}.".format(
            dn0_val, ", ".join(valid_dns) or "(tr\u1ed1ng)"))

    # Dòng do người dùng sửa có thể còn ô trống: không tự đoán ty, thép hay gối foam.
    blank = [label for key, label in (('max_spacing_mm', "b\u01b0\u1edbc t\u1ed1i \u0111a"), ('rod', "ty"),
                                      ('support_section', "th\xe9p \u0111\u1ee1"), ('foam', "foam"))
             if not text_type(row.get(key) if row.get(key) is not None else "").strip()]
    if blank:
        raise ValueError("B\u1ea3ng gi\xe1 \u0111\u1ee1 \u0111\xf4i Chiller, d\xf2ng DN {}: ch\u01b0a nh\u1eadp {}. B\u1ed5 sung trong MEP Setting.".format(
            dn0_val, ", ".join(blank)))
    try:
        max_spacing = float(row['max_spacing_mm'])
    except (ValueError, TypeError):
        max_spacing = 0.0
    if not 0.0 < max_spacing < float('inf'):
        raise ValueError("B\u1ea3ng gi\xe1 \u0111\u1ee1 \u0111\xf4i Chiller, d\xf2ng DN {}: b\u01b0\u1edbc t\u1ed1i \u0111a '{}' kh\xf4ng h\u1ee3p l\u1ec7.".format(
            dn0_val, row['max_spacing_mm']))
    for key in ('rod', 'support_section', 'foam'):
        row[key] = text_type(row[key]).strip()
    # Foam quyết định Family gối: gõ sai chính tả không được âm thầm thành gối vuông.
    foam = {"tr\xf2n": "Tr\xf2n", "vu\xf4ng": "Vu\xf4ng"}.get(row['foam'].lower())
    if foam is None:
        raise ValueError("B\u1ea3ng gi\xe1 \u0111\u1ee1 \u0111\xf4i Chiller, d\xf2ng DN {}: foam '{}' ph\u1ea3i l\xe0 Tr\xf2n ho\u1eb7c Vu\xf4ng.".format(
            dn0_val, row['foam']))
    row['foam'] = foam

    section_str = row['support_section']
    profile = UNIQUE_PROFILES.get(section_str, {})
    row_with_profile = dict(row)
    if 'flange_width_mm' not in row_with_profile and 'flange_width_mm' in profile:
        row_with_profile['flange_width_mm'] = profile['flange_width_mm']
    if 'thickness_mm' not in row_with_profile and 'thickness_mm' in profile:
        row_with_profile['thickness_mm'] = profile['thickness_mm']

    section_h = parse_section_height_mm(section_str)
    rod_d = parse_rod_diameter_mm(row['rod'])

    # Kiểm tra bước rải không được vượt quá max_spacing của preset
    requested_spacing = max_spacing
    if options and options.get('spacing_mm'):
        requested_spacing = min(float(options['spacing_mm']), max_spacing)

    # Nếu có thông tin Family, kiểm tra tính đầy đủ của các thuộc tính bắt buộc (Fail closed)
    if family_info is not None:
        validate_family_profile_mapping(family_info, row_with_profile)

    return {
        "nominal_dn": dn0_val,
        "preset_row": row_with_profile,
        "section_name": section_str,
        "section_mm": section_h,
        "rod_name": row['rod'],
        "rod_mm": rod_d,
        "max_spacing_mm": max_spacing,
        "effective_spacing_mm": requested_spacing,
        "foam": row['foam'],
        "kg_per_m": row.get('kg_per_m'),
        "drop_in": row.get('drop_in'),
        "u_channel": row.get('u_channel'),
        "channel_bolt": row.get('channel_bolt'),
        "center_separation_mm": center_sep,
        "clearance_mm": clearance,
        "pipe0_od_mm": od0,
        "pipe1_od_mm": od1
    }


FOAM_CLEARANCE_TOLERANCE_MM = 0.05  # mm (Dung sai khe ho tiep xuc ban kinh toi da 0.05 mm)


def match_foam_type_od(available_ods, target_od_mm, tolerance_radius_mm=FOAM_CLEARANCE_TOLERANCE_MM):
    """
    Tim OD goi foam phu hop nhat tu danh sach OD co san (available_ods):
    - Chan hoan toan Type thieu hut kich thuoc (undersized: od < target_od_mm - 1e-4)
      de bao dam zero-overlap (khong xam pham hay cat vao bao on).
    - Chan hoan toan Type long leo vuot qua dung sai khe ho tiep xuc vat ly:
      (od - target_od_mm) / 2.0 > tolerance_radius_mm.
    - Tra ve tuple (best_od, cradle_contact_gap_mm) hoac (None, None) neu khong co Type dat chuan.
    """
    best_od = None
    min_gap = float('inf')
    tol_dia = tolerance_radius_mm * 2.0
    for od in available_ods:
        diff = od - target_od_mm
        if diff < -1e-4:
            # Undersized: bore nho hon OD bao on -> xam pham/lan bao on
            continue
        if diff > tol_dia + 1e-4:
            # Oversized beyond tolerance -> long leo
            continue
        gap = diff / 2.0
        if gap < min_gap:
            min_gap = gap
            best_od = od
    return best_od, (min_gap if best_od is not None else None)

