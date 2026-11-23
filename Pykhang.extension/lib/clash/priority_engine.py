# -*- coding: utf-8 -*-
"""
MEP Clash Priority & Rule Engine for Revit BIM Coordination
Module (b) - Pykhang Extension

Phân loại mức độ ưu tiên va chạm, xác định phần tử phải né (Yielding Element),
và đưa ra đề xuất giải pháp kỹ thuật MEP theo chuẩn thi công & BIM Coordination.

Tương thích hoàn toàn Python 2.7 (IronPython) và Python 3.12 (CPython pyRevit).
"""

from __future__ import print_function, division, absolute_import
import re
import sys
import os
import csv
import json
from datetime import datetime
from collections import OrderedDict

# Hỗ trợ chuỗi unicode tương thích Python 2 và 3
try:
    unicode_str = unicode
except NameError:
    unicode_str = str

# ==============================================================================
# HẰNG SỐ BỘ MÔN & THỨ TỰ ƯU TIÊN KỸ THUẬT (MEP HIERARCHY RULES)
# ==============================================================================
# Thứ tự ưu tiên kỹ thuật theo tiêu chuẩn BIM Coordination & Thi công MEP:
#   Rank 1: Kết cấu chính (Cột, Dầm, Sàn) -> Cố định tuyệt đối, không được cắt
#   Rank 2: Ống thoát nước trọng lực (Sanitary, Storm, Condensate) -> Có độ dốc rigid
#   Rank 3: Ống gió chính HVAC kích thước lớn (>= 400mm, hút khói sự cố)
#   Rank 4: Ống áp lực (Cấp nước sinh hoạt, Chiller, PCCC / Sprinkler)
#   Rank 5: Ống gió nhánh nhỏ (< 400mm), ống mềm (Flex duct)
#   Rank 6: Thang máng cáp điện, Busway (Cable Tray) -> Điều hướng linh hoạt
#   Rank 7: Ống luồn dây điện (Conduit), ống nước nhánh cực nhỏ (< 32mm)

DISCIPLINE_STRUCTURE = 'STRUCTURE'
DISCIPLINE_PLUMBING_GRAVITY = 'PLUMBING_GRAVITY'
DISCIPLINE_HVAC_MAIN = 'HVAC_MAIN'
DISCIPLINE_PLUMBING_PRESSURE = 'PLUMBING_PRESSURE'
DISCIPLINE_HVAC_BRANCH = 'HVAC_BRANCH'
DISCIPLINE_ELECTRICAL_TRAY = 'ELECTRICAL_TRAY'
DISCIPLINE_CONDUIT = 'CONDUIT'
DISCIPLINE_UNKNOWN = 'UNKNOWN'

# Rank 1 là cao nhất (cố định tuyệt đối), Rank 7 là thấp nhất (luôn phải nhường)
DISCIPLINE_RANKS = {
    DISCIPLINE_STRUCTURE: 1,
    DISCIPLINE_PLUMBING_GRAVITY: 2,
    DISCIPLINE_HVAC_MAIN: 3,
    DISCIPLINE_PLUMBING_PRESSURE: 4,
    DISCIPLINE_HVAC_BRANCH: 5,
    DISCIPLINE_ELECTRICAL_TRAY: 6,
    DISCIPLINE_CONDUIT: 7,
    DISCIPLINE_UNKNOWN: 8
}

DISCIPLINE_WEIGHTS = {
    DISCIPLINE_STRUCTURE: 100,
    DISCIPLINE_PLUMBING_GRAVITY: 85,
    DISCIPLINE_HVAC_MAIN: 70,
    DISCIPLINE_PLUMBING_PRESSURE: 55,
    DISCIPLINE_HVAC_BRANCH: 40,
    DISCIPLINE_ELECTRICAL_TRAY: 25,
    DISCIPLINE_CONDUIT: 10,
    DISCIPLINE_UNKNOWN: 5
}

DISCIPLINE_DISPLAY_NAMES = {
    DISCIPLINE_STRUCTURE: u"Kết cấu chính (Cột/Dầm/Sàn)",
    DISCIPLINE_PLUMBING_GRAVITY: u"Ống thoát nước dốc (Thoát sàn/Mưa/Ngưng)",
    DISCIPLINE_HVAC_MAIN: u"Ống gió chính HVAC (Kích thước lớn / Hút khói)",
    DISCIPLINE_PLUMBING_PRESSURE: u"Ống áp lực (Cấp nước/PCCC/Chiller)",
    DISCIPLINE_HVAC_BRANCH: u"Ống gió nhánh / Ống mềm",
    DISCIPLINE_ELECTRICAL_TRAY: u"Máng cáp / Thang cáp / Busway",
    DISCIPLINE_CONDUIT: u"Ống luồn Conduit / Ống nhánh nhỏ (< 32mm)",
    DISCIPLINE_UNKNOWN: u"Hệ thống khác"
}

DISCIPLINE_SHORT_CODES = {
    DISCIPLINE_STRUCTURE: "STRU",
    DISCIPLINE_PLUMBING_GRAVITY: "PL-GRAV",
    DISCIPLINE_HVAC_MAIN: "HVAC-MAIN",
    DISCIPLINE_PLUMBING_PRESSURE: "PL-PRES",
    DISCIPLINE_HVAC_BRANCH: "HVAC-BR",
    DISCIPLINE_ELECTRICAL_TRAY: "ELEC-TRAY",
    DISCIPLINE_CONDUIT: "CONDUIT",
    DISCIPLINE_UNKNOWN: "OTHER"
}

# Các cấp độ ưu tiên xử lý va chạm
PRIORITY_CRITICAL = 'CRITICAL'
PRIORITY_HIGH = 'HIGH'
PRIORITY_MEDIUM = 'MEDIUM'
PRIORITY_LOW = 'LOW'

# Ngưỡng kích thước phân định ống gió chính vs nhánh (mm)
HVAC_MAIN_SIZE_THRESHOLD = 400.0

# Ngưỡng kích thước ống áp lực nhỏ xếp vào nhóm Conduit (Rank 7) (mm)
SMALL_PIPE_CONDUIT_THRESHOLD = 32.0


# ==============================================================================
# LỚP ĐỐI TƯỢNG CLASH ITEM
# ==============================================================================
class ClashItem(object):
    """
    Đại diện cho một bản ghi va chạm giữa hai phần tử Revit.
    Hỗ trợ truy cập thuộc tính và dict-like indexing.
    """
    def __init__(self, clash_id="", elem_a_id=None, elem_b_id=None,
                 elem_a_name="", elem_b_name="",
                 category_a="", category_b="",
                 system_a="", system_b="",
                 size_a="", size_b="",
                 level="", location=None,
                 priority="", priority_score=0,
                 yielding_elem_id=None, recommendation="",
                 discipline_pair="", **kwargs):
        self.clash_id = clash_id or ""
        self.elem_a_id = elem_a_id
        self.elem_b_id = elem_b_id
        self.elem_a_name = elem_a_name or ""
        self.elem_b_name = elem_b_name or ""
        self.category_a = category_a or ""
        self.category_b = category_b or ""
        self.system_a = system_a or ""
        self.system_b = system_b or ""
        self.size_a = size_a or ""
        self.size_b = size_b or ""
        self.level = level or ""
        self.location = location
        self.priority = priority or ""
        self.priority_score = int(priority_score or 0)
        self.yielding_elem_id = yielding_elem_id
        self.recommendation = recommendation or ""
        self.discipline_pair = discipline_pair or ""
        self.discipline_a = kwargs.get("discipline_a", "")
        self.discipline_b = kwargs.get("discipline_b", "")
        self.yielding_discipline = kwargs.get("yielding_discipline", "")
        self.priority_discipline = kwargs.get("priority_discipline", "")
        for k, v in kwargs.items():
            if not hasattr(self, k):
                setattr(self, k, v)

    def to_dict(self):
        """Chuyển đổi thành dictionary chuẩn."""
        return {
            'clash_id': self.clash_id,
            'elem_a_id': self.elem_a_id,
            'elem_b_id': self.elem_b_id,
            'elem_a_name': self.elem_a_name,
            'elem_b_name': self.elem_b_name,
            'category_a': self.category_a,
            'category_b': self.category_b,
            'system_a': self.system_a,
            'system_b': self.system_b,
            'size_a': self.size_a,
            'size_b': self.size_b,
            'level': self.level,
            'location': str(self.location) if self.location is not None else "",
            'priority': self.priority,
            'priority_score': self.priority_score,
            'yielding_elem_id': self.yielding_elem_id,
            'recommendation': self.recommendation,
            'discipline_pair': self.discipline_pair,
            'discipline_a': self.discipline_a,
            'discipline_b': self.discipline_b,
            'yielding_discipline': self.yielding_discipline,
            'priority_discipline': self.priority_discipline
        }

    def __getitem__(self, item):
        return getattr(self, item, None)

    def __setitem__(self, key, value):
        setattr(self, key, value)

    def __repr__(self):
        return "<ClashItem id={} priority={} score={} yielding={}>".format(
            self.clash_id, self.priority, self.priority_score, self.yielding_elem_id
        )


# ==============================================================================
# HÀM BỔ TRỢ TRUY CẬP DỮ LIỆU ĐA HÌNH (OBJECT / DICT)
# ==============================================================================
def _get_field(item, field_names, default=""):
    """Lấy giá trị từ dict hoặc object theo danh sách tên trường khả dĩ."""
    if item is None:
        return default
    for name in field_names:
        if isinstance(item, dict):
            if name in item and item[name] is not None:
                return item[name]
        else:
            if hasattr(item, name):
                val = getattr(item, name)
                if val is not None:
                    return val
    return default


def _set_field(item, name, value):
    """Gán giá trị vào dict hoặc object an toàn."""
    if item is None:
        return
    if isinstance(item, dict):
        item[name] = value
    else:
        try:
            setattr(item, name, value)
        except Exception:
            pass
        if hasattr(item, '__dict__'):
            item.__dict__[name] = value


# ==============================================================================
# BÓC TÁCH KÍCH THƯỚC (SIZE EXTRACTION)
# ==============================================================================
def extract_size_value(size_str):
    """
    Bóc tách giá trị số đo danh định lớn nhất (đường kính hoặc cạnh lớn nhất) từ chuỗi kích thước.
    Hỗ trợ các định dạng phổ biến trong Revit:
        - 'DN100', 'DN 150' -> 100.0, 150.0
        - '500x300', '500 x 300 mm', '600*400' -> 500.0, 600.0 (lấy cạnh lớn nhất)
        - 'Ø114', 'ø114', 'D114', 'dia 90' -> 114.0, 90.0
        - '2"', '2 in' -> 50.8
        - '1 1/2"', '1-1/2 in' -> 38.1
        - '3/4"' -> 19.05 -> 19.1
        - '100 mm', '100' -> 100.0
        - Số int/float -> trả về float tương ứng.

    Args:
        size_str (str|int|float): Chuỗi hoặc số đo kích thước.

    Returns:
        float: Giá trị kích thước quy đổi ra mm (0.0 nếu không xác định).
    """
    if size_str is None:
        return 0.0
    if isinstance(size_str, (int, float)):
        return float(size_str)

    s = unicode_str(size_str).strip()
    if not s:
        return 0.0

    # 1. Định dạng inch phân số: 1 1/2", 1-1/2", 3/4", 1/2 in
    inch_frac = re.search(r'(\d+)?[\s\-]?(\d+)\/(\d+)\s*(?:\"|in|inch)?', s, re.IGNORECASE)
    if inch_frac and ('"' in s or 'in' in s.lower() or '/' in s):
        whole = float(inch_frac.group(1)) if inch_frac.group(1) else 0.0
        num = float(inch_frac.group(2))
        den = float(inch_frac.group(3))
        if den != 0:
            val_inch = whole + (num / den)
            return round(val_inch * 25.4, 1)

    # 2. Định dạng inch số nguyên/thập phân: 2", 2.5 in
    simple_inch = re.search(r'^(\d+(?:\.\d+)?)\s*(?:\"|in|inch)\b', s, re.IGNORECASE)
    if simple_inch:
        return round(float(simple_inch.group(1)) * 25.4, 1)

    # 3. Tiết diện chữ nhật: 500x300, 500 x 300, 500*300, 500×300 mm
    rect_match = re.findall(r'(\d+(?:\.\d+)?)\s*[xX*×/]\s*(\d+(?:\.\d+)?)', s)
    if rect_match:
        try:
            d1 = float(rect_match[0][0])
            d2 = float(rect_match[0][1])
            return max(d1, d2)
        except Exception:
            pass

    # 4. Định dạng đường kính tròn: DN100, Ø114, D114, dia 100, 100mm, v.v.
    numbers = re.findall(r'\d+(?:\.\d+)?', s)
    if numbers:
        float_numbers = [float(n) for n in numbers]
        return max(float_numbers)

    return 0.0


# ==============================================================================
# PHÂN LOẠI BỘ MÔN KỸ THUẬT (CATEGORY & DISCIPLINE CLASSIFICATION)
# ==============================================================================
def get_category_discipline(category_name, system_name="", size_str=""):
    """
    Phân tích tên Category và System để gán bộ môn kỹ thuật chuẩn MEP:
        'STRUCTURE'          : Kết cấu chính (Cột, Dầm, Sàn, Móng, Vách)
        'PLUMBING_GRAVITY'   : Thoát nước trọng lực (Thoát sàn, Mưa, Ngưng, Phân)
        'HVAC_MAIN'          : Ống gió chính HVAC (>= 400mm, Hút khói, Tăng áp)
        'PLUMBING_PRESSURE'  : Ống áp lực (Cấp nước, PCCC, Chiller)
        'HVAC_BRANCH'        : Ống gió nhánh (< 400mm, Ống gió mềm)
        'ELECTRICAL_TRAY'    : Thang máng cáp, Busway
        'CONDUIT'            : Ống luồn dây điện, ống nhánh cực nhỏ (< 32mm)

    Args:
        category_name (str): Tên Category Revit (tiếng Anh hoặc tiếng Việt).
        system_name (str, optional): Tên hệ thống (System Name / System Type).
        size_str (str, optional): Chuỗi kích thước phần tử.

    Returns:
        str: Mã bộ môn chuẩn.
    """
    cat = unicode_str(category_name or "").lower().strip()
    sys = unicode_str(system_name or "").lower().strip()
    size_val = extract_size_value(size_str)

    # 1. KẾT CẤU CHÍNH (STRUCTURE - Rank 1)
    struct_keywords = [
        'column', 'beam', 'framing', 'floor', 'slab', 'wall', 'foundation',
        'footing', 'ost_structuralcolumns', 'ost_structuralframing',
        'ost_structuralfoundation', 'ost_floors', 'ost_walls',
        'cột', 'cot', 'dầm', 'dam', 'sàn', 'san', 'móng', 'mong',
        'vách', 'vach', 'kết cấu', 'ket cau', 'khung kết cấu'
    ]
    if any(k in cat for k in struct_keywords):
        return DISCIPLINE_STRUCTURE

    # 2. ỐNG LUỒN DÂY ĐIỆN (CONDUIT - Rank 7)
    conduit_keywords = [
        'conduit', 'ost_conduit', 'ost_conduitfitting',
        'ống luồn', 'ong luon', 'ruột gà', 'ruot ga'
    ]
    if any(k in cat for k in conduit_keywords):
        return DISCIPLINE_CONDUIT

    # 3. THANG MÁNG CÁP & BUSWAY (ELECTRICAL_TRAY - Rank 6)
    tray_keywords = [
        'cable tray', 'cabletray', 'cable ladder', 'ost_cabletray',
        'ost_cabletrayfitting', 'máng cáp', 'mang cap', 'thang cáp', 'thang cap',
        'khay cáp', 'khay cap', 'busway', 'thanh dẫn', 'thanh cái', 'trunking'
    ]
    if any(k in cat for k in tray_keywords):
        return DISCIPLINE_ELECTRICAL_TRAY

    # 4. HỆ THỐNG THÔNG GIÓ & ĐIỀU HÒA (HVAC)
    duct_keywords = [
        'duct', 'ost_ductcurves', 'ost_ductfitting', 'ost_flexductcurves',
        'flex duct', 'ống gió', 'ong gio', 'gió mềm'
    ]
    is_duct = any(k in cat for k in duct_keywords) or any(k in sys for k in ['air', 'hvac', 'duct', 'gió', 'khoi', 'khói'])

    if is_duct:
        # Ống mềm luôn là nhánh
        if 'flex' in cat or 'mềm' in cat or 'mem' in cat:
            return DISCIPLINE_HVAC_BRANCH

        # Tuyến hút khói, tăng áp, sự cố luôn là tuyến chính ưu tiên cao
        smoke_keywords = [
            'smoke', 'pressur', 'exhaust', 'hút khói', 'hut khoi',
            'tăng áp', 'tang ap', 'sự cố', 'su co'
        ]
        if any(k in sys for k in smoke_keywords):
            return DISCIPLINE_HVAC_MAIN

        # Nhận diện theo từ khóa hệ thống hoặc tên
        if any(k in sys for k in ['main', 'trục chính', 'truc chinh', 'header', 'riser']):
            return DISCIPLINE_HVAC_MAIN
        if any(k in sys for k in ['branch', 'nhánh', 'nhanh', 'diffuser', 'runout']):
            return DISCIPLINE_HVAC_BRANCH

        # Nhận diện theo kích thước
        if size_val >= HVAC_MAIN_SIZE_THRESHOLD:
            return DISCIPLINE_HVAC_MAIN
        elif 0 < size_val < HVAC_MAIN_SIZE_THRESHOLD:
            return DISCIPLINE_HVAC_BRANCH

        # Mặc định ống gió nếu chưa rõ kích thước xếp vào HVAC_MAIN
        return DISCIPLINE_HVAC_MAIN

    # 5. HỆ THỐNG ĐƯỜNG ỐNG NƯỚC (PLUMBING)
    pipe_keywords = [
        'pipe', 'ost_pipecurves', 'ost_pipefitting',
        'ống nước', 'ong nuoc', 'đường ống', 'duong ong'
    ]
    is_pipe = any(k in cat for k in pipe_keywords) or any(k in sys for k in ['water', 'drain', 'plumbing', 'thoát', 'cấp'])

    if is_pipe:
        # A. Hệ thoát nước trọng lực (PLUMBING_GRAVITY - Rank 2)
        gravity_keywords = [
            'sanitary', 'storm', 'drain', 'drainage', 'vent', 'waste',
            'soil', 'sewer', 'condensate', 'rain', 'rainwater', 'gravity',
            'roof drain', 'overflow',
            'thoát nước', 'thoat nuoc', 'thoát sàn', 'thoat san',
            'thoát phân', 'thoat phan', 'thoát mưa', 'thoat mua',
            'nước mưa', 'nuoc mua', 'nước ngưng', 'nuoc ngung',
            'thoát ngưng', 'thoat ngung', 'thông hơi', 'thong hoi',
            'tự chảy', 'tu chay', 'xả tràn', 'xa tran', 'thoát thải', 'thoat thai'
        ]
        if any(k in sys for k in gravity_keywords):
            return DISCIPLINE_PLUMBING_GRAVITY

        # B. Kiểm tra ống áp lực cực nhỏ (< 32mm) -> Xếp vào Rank 7 (CONDUIT)
        if 0 < size_val <= SMALL_PIPE_CONDUIT_THRESHOLD:
            return DISCIPLINE_CONDUIT

        # C. Hệ ống áp lực (PLUMBING_PRESSURE - Rank 4)
        pressure_keywords = [
            'domestic', 'cold water', 'hot water', 'supply', 'water supply',
            'fire', 'sprinkler', 'hydrant', 'standpipe', 'pccc',
            'chữa cháy', 'chua chay', 'cứu hỏa', 'cuu hoa',
            'chiller', 'chilled', 'condenser water', 'cooling water',
            'cấp nước', 'cap nuoc', 'nước lạnh', 'nuoc lanh',
            'nước nóng', 'nuoc nong', 'gas', 'lpg', 'khí nén', 'khi nen',
            'compressed air', 'pressure', 'áp lực', 'ap luc'
        ]
        if any(k in sys for k in pressure_keywords):
            return DISCIPLINE_PLUMBING_PRESSURE

        # Nếu là ống nước mà không ghi rõ hệ thống, mặc định xếp vào ống áp lực
        return DISCIPLINE_PLUMBING_PRESSURE

    # 6. NHẬN DIỆN DỰ PHÒNG THEO TÊN HỆ THỐNG
    if any(k in sys for k in ['thoát', 'drain', 'sanitary', 'storm', 'ngưng']):
        return DISCIPLINE_PLUMBING_GRAVITY
    if any(k in sys for k in ['cấp', 'pccc', 'chiller', 'water', 'fire']):
        return DISCIPLINE_PLUMBING_PRESSURE
    if any(k in sys for k in ['gió', 'air', 'duct']):
        return DISCIPLINE_HVAC_MAIN
    if any(k in sys for k in ['điện', 'elec', 'cable', 'tray']):
        return DISCIPLINE_ELECTRICAL_TRAY

    return DISCIPLINE_UNKNOWN


# ==============================================================================
# QUY TẮC PHỐI HỢP & ĐÁNH GIÁ MỨC ĐỘ ƯU TIÊN (PRIORITY EVALUATION)
# ==============================================================================
def evaluate_clash_priority(clash_item):
    """
    Đánh giá mức độ ưu tiên kỹ thuật và xác định phần tử phải né (Yielding Element)
    cho một va chạm (ClashItem hoặc dict).

    Thiết lập các thuộc tính:
        - priority: 'CRITICAL', 'HIGH', 'MEDIUM', hoặc 'LOW'
        - priority_score: Điểm số từ 0 đến 100
        - yielding_elem_id: ID của phần tử PHẢI NÉ / ĐIỀU CHỈNH
        - recommendation: Lời khuyên cụ thể bằng tiếng Việt kỹ thuật
        - discipline_pair: Cặp bộ môn va chạm (ví dụ: 'MEP vs STRU', 'PL vs HVAC')

    Args:
        clash_item (ClashItem|dict): Đối tượng va chạm cần phân tích.

    Returns:
        ClashItem|dict: Đối tượng va chạm đã được cập nhật đầy đủ thông tin.
    """
    # 1. Trích xuất thông tin phần tử A
    id_a = _get_field(clash_item, ['elem_a_id', 'element_a_id', 'elem1_id', 'id_a', 'elem_a'], default="A")
    name_a = unicode_str(_get_field(clash_item, ['elem_a_name', 'name_a', 'elem1_name'], default=u"Phần tử A"))
    cat_a = unicode_str(_get_field(clash_item, ['category_a', 'cat_a', 'elem1_cat'], default=""))
    sys_a = unicode_str(_get_field(clash_item, ['system_a', 'sys_a', 'elem1_system'], default=""))
    size_a_raw = _get_field(clash_item, ['size_a', 'elem1_size'], default="")
    size_a_str = unicode_str(size_a_raw) if size_a_raw else ""
    size_a_val = extract_size_value(size_a_str)

    # 2. Trích xuất thông tin phần tử B
    id_b = _get_field(clash_item, ['elem_b_id', 'element_b_id', 'elem2_id', 'id_b', 'elem_b'], default="B")
    name_b = unicode_str(_get_field(clash_item, ['elem_b_name', 'name_b', 'elem2_name'], default=u"Phần tử B"))
    cat_b = unicode_str(_get_field(clash_item, ['category_b', 'cat_b', 'elem2_cat'], default=""))
    sys_b = unicode_str(_get_field(clash_item, ['system_b', 'sys_b', 'elem2_system'], default=""))
    size_b_raw = _get_field(clash_item, ['size_b', 'elem2_size'], default="")
    size_b_str = unicode_str(size_b_raw) if size_b_raw else ""
    size_b_val = extract_size_value(size_b_str)

    # 3. Phân loại bộ môn và Rank
    disc_a = get_category_discipline(cat_a, sys_a, size_a_str)
    disc_b = get_category_discipline(cat_b, sys_b, size_b_str)
    rank_a = DISCIPLINE_RANKS.get(disc_a, 8)
    rank_b = DISCIPLINE_RANKS.get(disc_b, 8)

    # Nhãn hiển thị kích thước
    label_size_a = size_a_str if size_a_str else (u"%dmm" % int(size_a_val) if size_a_val > 0 else "")
    label_size_b = size_b_str if size_b_str else (u"%dmm" % int(size_b_val) if size_b_val > 0 else "")

    # 4. Xác định Cặp Bộ Môn (Discipline Pair)
    is_stru = (disc_a == DISCIPLINE_STRUCTURE or disc_b == DISCIPLINE_STRUCTURE)
    is_pl_a = disc_a in (DISCIPLINE_PLUMBING_GRAVITY, DISCIPLINE_PLUMBING_PRESSURE)
    is_pl_b = disc_b in (DISCIPLINE_PLUMBING_GRAVITY, DISCIPLINE_PLUMBING_PRESSURE)
    is_hvac_a = disc_a in (DISCIPLINE_HVAC_MAIN, DISCIPLINE_HVAC_BRANCH)
    is_hvac_b = disc_b in (DISCIPLINE_HVAC_MAIN, DISCIPLINE_HVAC_BRANCH)
    is_elec_a = disc_a in (DISCIPLINE_ELECTRICAL_TRAY, DISCIPLINE_CONDUIT)
    is_elec_b = disc_b in (DISCIPLINE_ELECTRICAL_TRAY, DISCIPLINE_CONDUIT)

    if is_stru:
        if disc_a == DISCIPLINE_STRUCTURE and disc_b == DISCIPLINE_STRUCTURE:
            discipline_pair = "STRU vs STRU"
        else:
            discipline_pair = "MEP vs STRU"
    elif (is_pl_a and is_hvac_b) or (is_hvac_a and is_pl_b):
        discipline_pair = "PL vs HVAC"
    elif (is_pl_a and is_elec_b) or (is_elec_a and is_pl_b):
        discipline_pair = "PL vs ELEC"
    elif (is_hvac_a and is_elec_b) or (is_elec_a and is_hvac_b):
        discipline_pair = "HVAC vs ELEC"
    elif is_pl_a and is_pl_b:
        if (disc_a == DISCIPLINE_PLUMBING_GRAVITY and disc_b == DISCIPLINE_PLUMBING_PRESSURE) or \
           (disc_b == DISCIPLINE_PLUMBING_GRAVITY and disc_a == DISCIPLINE_PLUMBING_PRESSURE):
            discipline_pair = "PL(G) vs PL(P)"
        else:
            discipline_pair = "PL vs PL"
    elif is_hvac_a and is_hvac_b:
        if (disc_a == DISCIPLINE_HVAC_MAIN and disc_b == DISCIPLINE_HVAC_BRANCH) or \
           (disc_b == DISCIPLINE_HVAC_MAIN and disc_a == DISCIPLINE_HVAC_BRANCH):
            discipline_pair = "HVAC(M) vs HVAC(B)"
        else:
            discipline_pair = "HVAC vs HVAC"
    elif is_elec_a and is_elec_b:
        discipline_pair = "ELEC vs ELEC"
    else:
        code_a = DISCIPLINE_SHORT_CODES.get(disc_a, "MEP")
        code_b = DISCIPLINE_SHORT_CODES.get(disc_b, "MEP")
        discipline_pair = "{} vs {}".format(code_a, code_b)

    # 5. Phân tích Main vs Branch
    branch_keywords = ['branch', 'nhánh', 'nhanh', 'runout', 'flex', 'mềm', 'mem', 'takeoff']
    main_keywords = ['main', 'trục chính', 'truc chinh', 'chính', 'chinh', 'riser', 'header', 'trục đứng']

    text_a = (sys_a + " " + name_a).lower()
    text_b = (sys_b + " " + name_b).lower()

    is_branch_a = any(k in text_a for k in branch_keywords)
    is_branch_b = any(k in text_b for k in branch_keywords)
    is_main_a = any(k in text_a for k in main_keywords)
    is_main_b = any(k in text_b for k in main_keywords)

    # 6. Xác định phần tử PHẢI NÉ (Yielding Element)
    # Nguyên tắc: Rank nhỏ hơn = Ưu tiên cao hơn; Rank lớn hơn = Phải né.
    yielding_elem_id = None
    yielding_is_b = True

    if rank_a < rank_b:
        # A ưu tiên hơn B -> B phải né
        yielding_elem_id = id_b
        yielding_is_b = True
    elif rank_b < rank_a:
        # B ưu tiên hơn A -> A phải né
        yielding_elem_id = id_a
        yielding_is_b = False
    else:
        # Cùng cấp độ ưu tiên (rank_a == rank_b)
        # Áp dụng Rule 1: Tuyến nhánh phải né tuyến trục chính
        if (is_main_a and not is_main_b) or (is_branch_b and not is_branch_a):
            yielding_elem_id = id_b
            yielding_is_b = True
        elif (is_main_b and not is_main_a) or (is_branch_a and not is_branch_b):
            yielding_elem_id = id_a
            yielding_is_b = False
        else:
            # Áp dụng Rule 2: Size Rule - Ống/máng nhỏ hơn phải né ống/máng lớn hơn
            if size_a_val > size_b_val and size_b_val > 0:
                yielding_elem_id = id_b
                yielding_is_b = True
            elif size_b_val > size_a_val and size_a_val > 0:
                yielding_elem_id = id_a
                yielding_is_b = False
            else:
                # Nếu kích thước và thứ hạng bằng nhau: mặc định B né A
                yielding_elem_id = id_b
                yielding_is_b = True

    # Định vị vai trò phần tử ưu tiên (Fixed) và phần tử né (Yielding)
    if yielding_is_b:
        y_id = id_b
        y_name = name_b
        y_cat = cat_b
        y_sys = sys_b
        y_size = label_size_b
        y_size_val = size_b_val
        y_disc = disc_b

        p_id = id_a
        p_name = name_a
        p_cat = cat_a
        p_sys = sys_a
        p_size = label_size_a
        p_size_val = size_a_val
        p_disc = disc_a
    else:
        y_id = id_a
        y_name = name_a
        y_cat = cat_a
        y_sys = sys_a
        y_size = label_size_a
        y_size_val = size_a_val
        y_disc = disc_a

        p_id = id_b
        p_name = name_b
        p_cat = cat_b
        p_sys = sys_b
        p_size = label_size_b
        p_size_val = size_b_val
        p_disc = disc_b

    # 7. Tính toán Điểm Ưu Tiên (Priority Score: 0 - 100)
    # Xác định mức độ nghiêm trọng dựa trên cặp phân cấp kỹ thuật
    r_high = min(rank_a, rank_b)
    r_low = max(rank_a, rank_b)

    cat_p_lower = p_cat.lower()
    name_p_lower = p_name.lower()

    if r_high == 1:
        # Va chạm KẾT CẤU CHÍNH (Rank 1)
        if any(k in cat_p_lower or k in name_p_lower for k in ['column', 'cột', 'cot', 'foundation', 'móng', 'mong']):
            base_score = 98  # Va chạm Cột/Móng là cực kỳ nguy cấp
        elif any(k in cat_p_lower or k in name_p_lower for k in ['beam', 'framing', 'dầm', 'dam']):
            if y_disc == DISCIPLINE_PLUMBING_GRAVITY:
                base_score = 96  # Va chạm Dầm vs Ống thoát dốc cực khó xử lý
            elif y_disc == DISCIPLINE_HVAC_MAIN:
                base_score = 93  # Va chạm Dầm vs Ống gió lớn
            elif y_disc == DISCIPLINE_PLUMBING_PRESSURE:
                base_score = 88  # Dầm vs Ống áp lực (có thể làm bypass)
            elif y_disc == DISCIPLINE_ELECTRICAL_TRAY:
                base_score = 85  # Dầm vs Máng cáp
            else:
                base_score = 82  # Dầm vs Conduit
        elif any(k in cat_p_lower or k in name_p_lower for k in ['floor', 'slab', 'sàn', 'san']):
            if y_disc == DISCIPLINE_PLUMBING_GRAVITY:
                base_score = 90
            elif y_disc == DISCIPLINE_HVAC_MAIN:
                base_score = 88
            else:
                base_score = 82
        else:
            base_score = 88

    elif r_high == 2:
        # Va chạm ỐNG THOÁT NƯỚC TRỌNG LỰC (Rank 2)
        if r_low == 3:  # Gravity vs HVAC Main
            base_score = 85
        elif r_low == 4:  # Gravity vs Pressure Pipe
            base_score = 78
        elif r_low == 5:  # Gravity vs HVAC Branch
            base_score = 75
        elif r_low == 6:  # Gravity vs Cable Tray
            base_score = 72
        elif r_low == 7:  # Gravity vs Conduit
            base_score = 58
        else:  # Gravity vs Gravity
            base_score = 82

    elif r_high == 3:
        # Va chạm ỐNG GIÓ CHÍNH HVAC (Rank 3)
        if r_low == 4:  # HVAC Main vs Pressure Pipe
            base_score = 74
        elif r_low == 5:  # HVAC Main vs HVAC Branch
            base_score = 66
        elif r_low == 6:  # HVAC Main vs Cable Tray
            base_score = 68
        elif r_low == 7:  # HVAC Main vs Conduit
            base_score = 48
        else:  # HVAC Main vs HVAC Main
            base_score = 76

    elif r_high == 4:
        # Va chạm ỐNG ÁP LỰC (Rank 4)
        if r_low == 5:  # Pressure Pipe vs HVAC Branch
            base_score = 58
        elif r_low == 6:  # Pressure Pipe vs Cable Tray
            base_score = 56
        elif r_low == 7:  # Pressure Pipe vs Conduit
            base_score = 38
        else:  # Pressure vs Pressure
            base_score = 58

    elif r_high == 5:
        # Va chạm ỐNG GIÓ NHÁNH (Rank 5)
        if r_low == 6:  # HVAC Branch vs Cable Tray
            base_score = 46
        elif r_low == 7:  # HVAC Branch vs Conduit
            base_score = 32
        else:  # HVAC Branch vs Branch
            base_score = 44

    elif r_high == 6:
        # Va chạm THANG MÁNG CÁP (Rank 6)
        if r_low == 7:  # Tray vs Conduit
            base_score = 28
        else:  # Tray vs Tray
            base_score = 48

    else:
        # CONDUIT vs CONDUIT (Rank 7)
        base_score = 20

    # Hiệu chỉnh điểm theo kích thước
    max_size = max(size_a_val, size_b_val)
    if max_size >= 600.0:
        base_score += 6
    elif max_size >= 400.0:
        base_score += 4
    elif max_size > 0 and max_size <= 32.0:
        base_score -= 5

    # Giới hạn điểm số chặt chẽ trong dải [5, 100]
    priority_score = int(max(5, min(100, round(base_score))))

    # Phân loại mức độ ưu tiên
    if priority_score >= 80:
        priority = PRIORITY_CRITICAL
    elif priority_score >= 60:
        priority = PRIORITY_HIGH
    elif priority_score >= 40:
        priority = PRIORITY_MEDIUM
    else:
        priority = PRIORITY_LOW

    # 8. Xây dựng Lời khuyên Kỹ thuật bằng Tiếng Việt (Recommendation)
    y_tag = u"[{}] (ID:{})".format(y_name, y_id)
    p_tag = u"[{}] (ID:{})".format(p_name, p_id)

    if p_disc == DISCIPLINE_STRUCTURE:
        if any(k in cat_p_lower or k in name_p_lower for k in ['column', 'cột', 'cot']):
            rec = u"CỐ ĐỊNH TUYỆT ĐỐI CỘT: {} bắt buộc uốn tuyến đi vòng tránh Cột kết cấu (Nghiêm cấm khoan đục/cắt cột).".format(y_tag)
        elif any(k in cat_p_lower or k in name_p_lower for k in ['beam', 'framing', 'dầm', 'dam']):
            if y_disc == DISCIPLINE_PLUMBING_GRAVITY:
                rec = u"Xung đột độ dốc thoát nước: {} đề xuất xin lỗ mở dầm (Beam Opening/Sleeve) có gia cường theo chỉ dẫn Kết cấu để bảo toàn độ dốc tuyến ống.".format(y_tag)
            elif y_disc == DISCIPLINE_HVAC_MAIN:
                rec = u"{} hạ cao độ đi dưới Dầm kết cấu hoặc xin lỗ mở xuyên dầm (Beam Sleeve) theo tiêu chuẩn kết cấu cho phép.".format(y_tag)
            elif y_disc == DISCIPLINE_PLUMBING_PRESSURE:
                rec = u"Ống áp lực {} né Dầm kết cấu bằng bộ 4 cút 45° (Bypass) hạ dưới dầm, hoặc xin cấp Sleeve xuyên dầm.".format(y_tag)
            elif y_disc == DISCIPLINE_ELECTRICAL_TRAY:
                rec = u"Máng cáp {} giật cấp lượn cao độ né Dầm kết cấu hoặc xin Sleeve kỹ thuật xuyên dầm.".format(y_tag)
            elif y_disc == DISCIPLINE_CONDUIT:
                rec = u"Ống luồn dây {} uốn cong né đáy Dầm kết cấu.".format(y_tag)
            else:
                rec = u"{} giật cấp né Dầm kết cấu hoặc xin cấp Sleeve/Opening theo phê duyệt của Kỹ sư Kết cấu.".format(y_tag)
        elif any(k in cat_p_lower or k in name_p_lower for k in ['floor', 'slab', 'sàn', 'san']):
            rec = u"Đề xuất tạo lỗ mở sàn (Slab Opening/Sleeve) có chống thấm hoặc bố trí hộp kỹ thuật (Shaft) cho tuyến {}.".format(y_tag)
        else:
            rec = u"Hệ MEP {} phải né Kết cấu chính; khảo sát vị trí tạo Sleeve/Opening hoặc điều chỉnh cao độ đi vòng.".format(y_tag)

    elif p_disc == DISCIPLINE_PLUMBING_GRAVITY:
        if y_disc == DISCIPLINE_HVAC_MAIN or y_disc == DISCIPLINE_HVAC_BRANCH:
            rec = u"Ống gió {} điều chỉnh cao độ né Tuyến thoát nước tự chảy {} (Bảo toàn tuyệt đối độ dốc thoát nước).".format(y_tag, p_tag)
        elif y_disc == DISCIPLINE_PLUMBING_PRESSURE:
            rec = u"Ống áp lực {} né Tuyến thoát nước nghiêng {} bằng cụm 4 cút 45° (Bypass).".format(y_tag, p_tag)
        elif y_disc == DISCIPLINE_ELECTRICAL_TRAY:
            rec = u"Máng cáp {} lượn cao độ né Tuyến thoát nước trọng lực {} (Ưu tiên cố định độ dốc thoát nước).".format(y_tag, p_tag)
        elif y_disc == DISCIPLINE_CONDUIT:
            rec = u"Ống Conduit {} uốn cục bộ né Tuyến thoát nước tự chảy {}.".format(y_tag, p_tag)
        elif y_disc == DISCIPLINE_PLUMBING_GRAVITY:
            rec = u"Tuyến thoát nước nhánh {} điều chỉnh điểm đấu nối hoặc cao độ vào Tuyến thoát nước chính {} bằng Y 45° / Tê cong.".format(y_tag, p_tag)
        else:
            rec = u"{} điều chỉnh lộ trình né Tuyến thoát nước trọng lực {}.".format(y_tag, p_tag)

    elif p_disc == DISCIPLINE_HVAC_MAIN:
        if y_disc == DISCIPLINE_PLUMBING_PRESSURE:
            rec = u"Ống áp lực {} uốn cụm 4 cút 45° đi vòng qua/dưới Tuyến ống gió chính HVAC {} (Bảo toàn lưu lượng khí).".format(y_tag, p_tag)
        elif y_disc == DISCIPLINE_ELECTRICAL_TRAY:
            rec = u"Thang máng cáp {} đổi cao độ đi dưới/trên Tuyến ống gió chính HVAC {} bằng cút lượn.".format(y_tag, p_tag)
        elif y_disc == DISCIPLINE_HVAC_BRANCH:
            rec = u"Ống gió nhánh {} điều chỉnh cao độ/hướng tuyến né Tuyến ống gió trục chính {}.".format(y_tag, p_tag)
        elif y_disc == DISCIPLINE_CONDUIT:
            rec = u"Ống Conduit {} đi lượn tránh Tuyến ống gió chính {}.".format(y_tag, p_tag)
        else:
            rec = u"{} né Tuyến ống gió chính HVAC {} (Không làm biến dạng tiết diện ống gió).".format(y_tag, p_tag)

    elif p_disc == DISCIPLINE_PLUMBING_PRESSURE:
        if y_disc == DISCIPLINE_ELECTRICAL_TRAY:
            rec = u"Máng cáp {} đổi cao độ né Tuyến ống áp lực {} (Đảm bảo khoảng cách an toàn điện - nước >= 100mm).".format(y_tag, p_tag)
        elif y_disc == DISCIPLINE_CONDUIT:
            rec = u"Ống Conduit {} uốn né Tuyến ống cấp nước / PCCC {}.".format(y_tag, p_tag)
        elif y_disc == DISCIPLINE_PLUMBING_PRESSURE:
            if y_size and p_size and y_size_val < p_size_val:
                rec = u"Ống nhỏ {} ({}) né Ống lớn {} ({}) bằng bộ 4 cút 45° (Bypass).".format(y_tag, y_size, p_tag, p_size)
            elif is_branch_a or is_branch_b:
                rec = u"Ống nhánh {} né Tuyến trục chính {} bằng cụm cút giật cấp 45°.".format(y_tag, p_tag)
            else:
                rec = u"Ống {} né Tuyến ống {} bằng bộ cút giật cấp 45° (Bypass).".format(y_tag, p_tag)
        else:
            rec = u"{} điều chỉnh cao độ né Tuyến ống áp lực {}.".format(y_tag, p_tag)

    elif p_disc == DISCIPLINE_ELECTRICAL_TRAY:
        if y_disc == DISCIPLINE_ELECTRICAL_TRAY:
            rec = u"Máng cáp nhánh/nhỏ {} giật cấp né Máng cáp chính {} bằng phụ kiện lượn cao độ.".format(y_tag, p_tag)
        elif y_disc == DISCIPLINE_CONDUIT:
            rec = u"Ống luồn Conduit {} uốn né Thang máng cáp {}.".format(y_tag, p_tag)
        else:
            rec = u"{} điều chỉnh cao độ né Thang máng cáp {}.".format(y_tag, p_tag)

    elif p_disc == DISCIPLINE_CONDUIT:
        rec = u"Ống nhánh/Conduit {} uốn lượn né phần tử {}.".format(y_tag, p_tag)

    else:
        # Fallback chung
        if y_size and p_size and y_size_val < p_size_val:
            rec = u"Tuyến nhỏ {} ({}) né Tuyến lớn {} ({}) bằng cút giật cấp chuyển hướng.".format(y_tag, y_size, p_tag, p_size)
        else:
            rec = u"Điều chỉnh cao độ hoặc hướng tuyến của {} để tránh va chạm với {}.".format(y_tag, p_tag)

    # 9. Gán kết quả vào đối tượng va chạm
    _set_field(clash_item, 'priority', priority)
    _set_field(clash_item, 'priority_score', priority_score)
    _set_field(clash_item, 'yielding_elem_id', yielding_elem_id)
    _set_field(clash_item, 'recommendation', rec)
    _set_field(clash_item, 'discipline_pair', discipline_pair)
    _set_field(clash_item, 'discipline_a', disc_a)
    _set_field(clash_item, 'discipline_b', disc_b)
    _set_field(clash_item, 'yielding_discipline', y_disc)
    _set_field(clash_item, 'priority_discipline', p_disc)

    return clash_item


# ==============================================================================
# XỬ LÝ TOÀN BỘ DANH SÁCH VA CHẠM (BATCH PROCESSING & SORTING)
# ==============================================================================
def process_clashes(clash_items):
    """
    Đánh giá mức độ ưu tiên toàn bộ danh sách va chạm và sắp xếp theo thứ tự
    giảm dần của điểm ưu tiên (priority_score). Các va chạm nguy cấp nhất
    (CRITICAL) sẽ nằm ở đầu danh sách.

    Args:
        clash_items (list): Danh sách các đối tượng ClashItem hoặc dict.

    Returns:
        list: Danh sách va chạm đã được cập nhật thuộc tính và sắp xếp giảm dần theo điểm số.
    """
    if not clash_items:
        return []

    evaluated = []
    for item in clash_items:
        evaluated.append(evaluate_clash_priority(item))

    # Sắp xếp giảm dần theo priority_score
    def _extract_score(it):
        s = _get_field(it, ['priority_score'], default=0)
        try:
            return int(s)
        except Exception:
            return 0

    evaluated.sort(key=_extract_score, reverse=True)
    return evaluated


# ==============================================================================
# GOM NHÓM DANH SÁCH VA CHẠM (GROUPING)
# ==============================================================================
def group_clashes_by(clash_items, group_by='discipline'):
    """
    Gom nhóm danh sách va chạm theo tiêu chí chỉ định:
        - 'discipline' : Gom theo Cặp bộ môn (discipline_pair, vd: 'MEP vs STRU', 'PL vs HVAC')
        - 'level'      : Gom theo Tầng (level)
        - 'priority'   : Gom theo Mức độ ưu tiên ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')
        - 'system'     : Gom theo Hệ thống chính

    Args:
        clash_items (list): Danh sách va chạm (đã hoặc chưa evaluate).
        group_by (str): Tiêu chí gom nhóm ('discipline', 'level', 'priority', 'system').

    Returns:
        OrderedDict: Mapping { tên_nhóm: [danh sách clash_item] }
    """
    grouped = OrderedDict()
    gb = unicode_str(group_by or 'discipline').lower().strip()

    # Khởi tạo thứ tự ưu tiên nếu gom theo priority
    if gb == 'priority':
        grouped[PRIORITY_CRITICAL] = []
        grouped[PRIORITY_HIGH] = []
        grouped[PRIORITY_MEDIUM] = []
        grouped[PRIORITY_LOW] = []

    for item in clash_items:
        key = ""
        if gb == 'discipline':
            key = unicode_str(_get_field(item, ['discipline_pair'], default="Khác"))
        elif gb == 'level':
            key = unicode_str(_get_field(item, ['level'], default=u"Chưa xác định tầng"))
        elif gb == 'priority':
            key = unicode_str(_get_field(item, ['priority'], default=PRIORITY_MEDIUM))
        elif gb == 'system':
            sys_a = unicode_str(_get_field(item, ['system_a'], default=""))
            sys_b = unicode_str(_get_field(item, ['system_b'], default=""))
            if sys_a and sys_b:
                key = u"{} & {}".format(sys_a, sys_b)
            elif sys_a:
                key = sys_a
            elif sys_b:
                key = sys_b
            else:
                key = u"Không rõ hệ thống"
        else:
            key = unicode_str(_get_field(item, [group_by], default="Khác"))

        if not key:
            key = u"Chưa phân loại"

        if key not in grouped:
            grouped[key] = []
        grouped[key].append(item)

    # Loại bỏ nhóm rỗng nếu khởi tạo trước
    if gb == 'priority':
        for k in list(grouped.keys()):
            if not grouped[k]:
                del grouped[k]

    return grouped


# ==============================================================================
# THỐNG KÊ TỔNG QUAN VA CHẠM (STATISTICS)
# ==============================================================================
def get_clash_statistics(clash_items):
    """
    Tổng hợp các chỉ số thống kê va chạm kỹ thuật:
        - Tổng số va chạm
        - Số lượng và tỷ lệ phần trăm theo từng mức độ (CRITICAL, HIGH, MEDIUM, LOW)
        - Phân bố theo từng cặp bộ môn
        - Phân bố theo tầng
        - Thống kê bộ môn phải né (Yielding Discipline)

    Args:
        clash_items (list): Danh sách va chạm đã qua xử lý.

    Returns:
        dict: Chứa các trường thống kê tổng hợp.
    """
    total = len(clash_items)
    stats = {
        'total': total,
        'critical': 0,
        'high': 0,
        'medium': 0,
        'low': 0,
        'by_priority': {
            PRIORITY_CRITICAL: 0,
            PRIORITY_HIGH: 0,
            PRIORITY_MEDIUM: 0,
            PRIORITY_LOW: 0
        },
        'by_discipline_pair': OrderedDict(),
        'by_level': OrderedDict(),
        'yielding_counts': OrderedDict()
    }

    if total == 0:
        return stats

    for item in clash_items:
        p = _get_field(item, ['priority'], default=PRIORITY_MEDIUM)
        if p == PRIORITY_CRITICAL:
            stats['critical'] += 1
            stats['by_priority'][PRIORITY_CRITICAL] += 1
        elif p == PRIORITY_HIGH:
            stats['high'] += 1
            stats['by_priority'][PRIORITY_HIGH] += 1
        elif p == PRIORITY_LOW:
            stats['low'] += 1
            stats['by_priority'][PRIORITY_LOW] += 1
        else:
            stats['medium'] += 1
            stats['by_priority'][PRIORITY_MEDIUM] += 1

        dp = unicode_str(_get_field(item, ['discipline_pair'], default="Khác"))
        stats['by_discipline_pair'][dp] = stats['by_discipline_pair'].get(dp, 0) + 1

        lvl = unicode_str(_get_field(item, ['level'], default=u"Không rõ tầng"))
        stats['by_level'][lvl] = stats['by_level'].get(lvl, 0) + 1

        yd = unicode_str(_get_field(item, ['yielding_discipline'], default="UNKNOWN"))
        stats['yielding_counts'][yd] = stats['yielding_counts'].get(yd, 0) + 1

    return stats


# ==============================================================================
# XUẤT BÁO CÁO HTML CHUYÊN NGHIỆP (OFFLINE DASHBOARD REPORT)
# ==============================================================================
def export_clash_report_html(clash_items, file_path, project_name=""):
    """
    Xuất báo cáo va chạm ra file HTML độc lập (standalone), giao diện Dashboard
    hiện đại, trực quan, hỗ trợ bộ lọc tương tác, badge màu theo mức độ ưu tiên
    và bảng đề xuất giải pháp thi công MEP chuẩn xác.

    Hoàn toàn offline (không phụ thuộc CDN bên ngoài), hỗ trợ in/xuất PDF trực tiếp.

    Args:
        clash_items (list): Danh sách các va chạm cần báo cáo.
        file_path (str): Đường dẫn lưu file .html.
        project_name (str, optional): Tên dự án Revit.
    """
    if not project_name:
        project_name = u"Dự án Pykhang MEP Coordination"

    # Đảm bảo danh sách va chạm đã được đánh giá và sắp xếp
    processed = process_clashes(clash_items)
    stats = get_clash_statistics(processed)
    total = stats['total']

    # Tính toán tỷ lệ phần trăm
    pct_crit = (float(stats['critical']) / total * 100.0) if total > 0 else 0.0
    pct_high = (float(stats['high']) / total * 100.0) if total > 0 else 0.0
    pct_med = (float(stats['medium']) / total * 100.0) if total > 0 else 0.0
    pct_low = (float(stats['low']) / total * 100.0) if total > 0 else 0.0

    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    # Tạo các hàng bảng (Table rows)
    rows_html = []
    for idx, item in enumerate(processed, 1):
        cid = unicode_str(_get_field(item, ['clash_id'], default="CL-{}".format(idx)))
        prio = unicode_str(_get_field(item, ['priority'], default=PRIORITY_MEDIUM))
        score = int(_get_field(item, ['priority_score'], default=50))
        dpair = unicode_str(_get_field(item, ['discipline_pair'], default="MEP"))

        id_a = unicode_str(_get_field(item, ['elem_a_id', 'element_a_id', 'id_a'], default="-"))
        name_a = unicode_str(_get_field(item, ['elem_a_name', 'name_a'], default=u"Phần tử A"))
        cat_a = unicode_str(_get_field(item, ['category_a', 'cat_a'], default=""))
        sys_a = unicode_str(_get_field(item, ['system_a', 'sys_a'], default=""))
        size_a = unicode_str(_get_field(item, ['size_a'], default=""))

        id_b = unicode_str(_get_field(item, ['elem_b_id', 'element_b_id', 'id_b'], default="-"))
        name_b = unicode_str(_get_field(item, ['elem_b_name', 'name_b'], default=u"Phần tử B"))
        cat_b = unicode_str(_get_field(item, ['category_b', 'cat_b'], default=""))
        sys_b = unicode_str(_get_field(item, ['system_b', 'sys_b'], default=""))
        size_b = unicode_str(_get_field(item, ['size_b'], default=""))

        y_id = unicode_str(_get_field(item, ['yielding_elem_id'], default="-"))
        rec = unicode_str(_get_field(item, ['recommendation'], default=""))
        lvl = unicode_str(_get_field(item, ['level'], default=u"Tầng chuẩn"))

        badge_class = "badge-crit" if prio == PRIORITY_CRITICAL else \
                      ("badge-high" if prio == PRIORITY_HIGH else \
                      ("badge-med" if prio == PRIORITY_MEDIUM else "badge-low"))

        # Đánh dấu phần tử nào là phần tử phải né
        tag_a = '<span class="tag-yield">PHẢI NÉ</span>' if id_a == y_id else '<span class="tag-fixed">CỐ ĐỊNH</span>'
        tag_b = '<span class="tag-yield">PHẢI NÉ</span>' if id_b == y_id else '<span class="tag-fixed">CỐ ĐỊNH</span>'

        row = u"""
        <tr class="clash-row" data-priority="{prio}" data-pair="{dpair}" data-level="{lvl}">
            <td class="text-center bold">{idx}</td>
            <td class="text-center font-mono"><strong>{cid}</strong></td>
            <td class="text-center">
                <span class="badge {badge_class}">{prio}</span>
                <div class="score-bar-bg" title="Điểm: {score}/100">
                    <div class="score-bar-fill {badge_class}" style="width: {score}%;"></div>
                </div>
                <small class="score-num">{score}/100</small>
            </td>
            <td class="text-center"><span class="badge-pair">{dpair}</span></td>
            <td>
                <div class="elem-box">
                    <div class="elem-title">{name_a} {tag_a}</div>
                    <div class="elem-meta">ID: <code>{id_a}</code> | Cat: {cat_a}</div>
                    <div class="elem-meta">Sys: <strong>{sys_a}</strong> {size_tag_a}</div>
                </div>
            </td>
            <td>
                <div class="elem-box">
                    <div class="elem-title">{name_b} {tag_b}</div>
                    <div class="elem-meta">ID: <code>{id_b}</code> | Cat: {cat_b}</div>
                    <div class="elem-meta">Sys: <strong>{sys_b}</strong> {size_tag_b}</div>
                </div>
            </td>
            <td>
                <div class="yield-box">
                    <span class="yield-icon">&#10148;</span>
                    <strong>Phần tử ID: {y_id}</strong>
                </div>
            </td>
            <td class="rec-cell">
                <div class="rec-text">{rec}</div>
            </td>
            <td class="text-center"><span class="level-pill">{lvl}</span></td>
        </tr>
        """.format(
            idx=idx,
            cid=cid,
            prio=prio,
            score=score,
            badge_class=badge_class,
            dpair=dpair,
            name_a=name_a,
            id_a=id_a,
            cat_a=cat_a or "-",
            sys_a=sys_a or "-",
            size_tag_a=u"| Size: <strong>{}</strong>".format(size_a) if size_a else "",
            tag_a=tag_a,
            name_b=name_b,
            id_b=id_b,
            cat_b=cat_b or "-",
            sys_b=sys_b or "-",
            size_tag_b=u"| Size: <strong>{}</strong>".format(size_b) if size_b else "",
            tag_b=tag_b,
            y_id=y_id,
            rec=rec,
            lvl=lvl or "-"
        )
        rows_html.append(row)

    rows_joined = u"\n".join(rows_html)

    # Thống kê Cặp bộ môn cho Dashboard
    pair_badges = []
    for pair_name, count in stats['by_discipline_pair'].items():
        pair_badges.append(u"""
        <div class="summary-pill">
            <span class="pill-title">{}</span>
            <span class="pill-count">{}</span>
        </div>
        """.format(pair_name, count))
    pair_badges_html = u"".join(pair_badges)

    # Mẫu HTML đầy đủ với CSS tinh tế và JavaScript lọc tức thì
    html_template = u"""<!DOCTYPE html>
<html lang="vi">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Báo Cáo Va Chạm Kỹ Thuật MEP - {project_name}</title>
    <style>
        :root {{
            --bg-color: #f8fafc;
            --card-bg: #ffffff;
            --text-main: #0f172a;
            --text-muted: #64748b;
            --border-color: #e2e8f0;
            --crit-color: #dc2626;
            --crit-bg: #fee2e2;
            --high-color: #ea580c;
            --high-bg: #ffedd5;
            --med-color: #d97706;
            --med-bg: #fef3c7;
            --low-color: #16a34a;
            --low-bg: #dcfce7;
            --accent-blue: #2563eb;
            --accent-blue-bg: #eff6ff;
        }}
        * {{
            box-sizing: border-box;
            margin: 0;
            padding: 0;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
        }}
        body {{
            background-color: var(--bg-color);
            color: var(--text-main);
            padding: 24px;
            font-size: 13px;
            line-height: 1.5;
        }}
        .header {{
            background: linear-gradient(135deg, #1e293b 0%, #0f172a 100%);
            color: #ffffff;
            padding: 24px 32px;
            border-radius: 12px;
            margin-bottom: 24px;
            box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.1);
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 16px;
        }}
        .header h1 {{
            font-size: 22px;
            font-weight: 700;
            letter-spacing: -0.5px;
            margin-bottom: 6px;
        }}
        .header p {{
            color: #94a3b8;
            font-size: 13px;
        }}
        .header-actions {{
            display: flex;
            gap: 10px;
        }}
        .btn {{
            background-color: #3b82f6;
            color: #ffffff;
            border: none;
            padding: 8px 16px;
            border-radius: 6px;
            font-weight: 600;
            cursor: pointer;
            font-size: 13px;
            transition: all 0.2s;
        }}
        .btn:hover {{
            background-color: #2563eb;
        }}
        .btn-outline {{
            background-color: transparent;
            border: 1px solid #475569;
            color: #e2e8f0;
        }}
        .btn-outline:hover {{
            background-color: #334155;
        }}

        /* KPI STATS CARDS */
        .stats-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 16px;
            margin-bottom: 24px;
        }}
        .stat-card {{
            background: var(--card-bg);
            border-radius: 10px;
            padding: 16px 20px;
            border: 1px solid var(--border-color);
            box-shadow: 0 1px 3px rgba(0,0,0,0.05);
            display: flex;
            flex-direction: column;
        }}
        .stat-title {{
            font-size: 12px;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.5px;
            color: var(--text-muted);
            margin-bottom: 8px;
        }}
        .stat-num {{
            font-size: 28px;
            font-weight: 800;
            line-height: 1;
            margin-bottom: 4px;
        }}
        .stat-desc {{
            font-size: 11px;
            color: var(--text-muted);
        }}
        .card-total {{ border-top: 4px solid #3b82f6; }}
        .card-total .stat-num {{ color: #1e293b; }}
        .card-crit {{ border-top: 4px solid var(--crit-color); }}
        .card-crit .stat-num {{ color: var(--crit-color); }}
        .card-high {{ border-top: 4px solid var(--high-color); }}
        .card-high .stat-num {{ color: var(--high-color); }}
        .card-med {{ border-top: 4px solid var(--med-color); }}
        .card-med .stat-num {{ color: var(--med-color); }}
        .card-low {{ border-top: 4px solid var(--low-color); }}
        .card-low .stat-num {{ color: var(--low-color); }}

        /* PROGRESS DISTRIBUTION BAR */
        .progress-box {{
            background: var(--card-bg);
            border-radius: 10px;
            padding: 16px 20px;
            border: 1px solid var(--border-color);
            margin-bottom: 24px;
        }}
        .progress-bar-container {{
            display: flex;
            height: 12px;
            border-radius: 6px;
            overflow: hidden;
            background-color: #e2e8f0;
            margin-bottom: 12px;
        }}
        .pb-crit {{ background-color: var(--crit-color); }}
        .pb-high {{ background-color: var(--high-color); }}
        .pb-med {{ background-color: var(--med-color); }}
        .pb-low {{ background-color: var(--low-color); }}
        .pill-group {{
            display: flex;
            flex-wrap: wrap;
            gap: 10px;
        }}
        .summary-pill {{
            background-color: #f1f5f9;
            border: 1px solid var(--border-color);
            border-radius: 20px;
            padding: 4px 12px;
            font-size: 12px;
            display: flex;
            align-items: center;
            gap: 6px;
        }}
        .pill-title {{ font-weight: 500; color: #475569; }}
        .pill-count {{
            background: #0f172a;
            color: #fff;
            padding: 2px 6px;
            border-radius: 10px;
            font-size: 10px;
            font-weight: 700;
        }}

        /* FILTER CONTROLS */
        .filter-section {{
            background: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 10px;
            padding: 14px 20px;
            margin-bottom: 16px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 12px;
        }}
        .filter-buttons {{
            display: flex;
            gap: 6px;
            flex-wrap: wrap;
        }}
        .filter-btn {{
            background: #f1f5f9;
            border: 1px solid var(--border-color);
            padding: 6px 14px;
            border-radius: 6px;
            font-size: 12px;
            font-weight: 600;
            color: #475569;
            cursor: pointer;
            transition: all 0.15s;
        }}
        .filter-btn.active, .filter-btn:hover {{
            background: #0f172a;
            color: #ffffff;
            border-color: #0f172a;
        }}
        .search-box {{
            flex-grow: 1;
            max-width: 320px;
            position: relative;
        }}
        .search-input {{
            width: 100%;
            padding: 7px 12px;
            border: 1px solid var(--border-color);
            border-radius: 6px;
            font-size: 12px;
            outline: none;
        }}
        .search-input:focus {{
            border-color: var(--accent-blue);
            box-shadow: 0 0 0 2px var(--accent-blue-bg);
        }}
        .counter-label {{
            font-size: 12px;
            color: var(--text-muted);
            font-weight: 500;
        }}

        /* DATA TABLE */
        .table-container {{
            background: var(--card-bg);
            border: 1px solid var(--border-color);
            border-radius: 10px;
            overflow-x: auto;
            box-shadow: 0 1px 3px rgba(0,0,0,0.05);
        }}
        table {{
            width: 100%;
            border-collapse: collapse;
            font-size: 12px;
            text-align: left;
        }}
        thead {{
            background-color: #f8fafc;
            border-bottom: 2px solid var(--border-color);
        }}
        th {{
            padding: 10px 12px;
            font-weight: 700;
            color: #334155;
            text-transform: uppercase;
            font-size: 11px;
            letter-spacing: 0.5px;
            white-space: nowrap;
        }}
        td {{
            padding: 10px 12px;
            border-bottom: 1px solid var(--border-color);
            vertical-align: middle;
        }}
        tr:hover td {{
            background-color: #f8fafc;
        }}

        /* BADGES & TAGS */
        .badge {{
            display: inline-block;
            padding: 3px 8px;
            border-radius: 4px;
            font-size: 11px;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: 0.3px;
        }}
        .badge-crit {{ background-color: var(--crit-bg); color: var(--crit-color); border: 1px solid #fca5a5; }}
        .badge-high {{ background-color: var(--high-bg); color: var(--high-color); border: 1px solid #fdba74; }}
        .badge-med {{ background-color: var(--med-bg); color: var(--med-color); border: 1px solid #fcd34d; }}
        .badge-low {{ background-color: var(--low-bg); color: var(--low-color); border: 1px solid #86efac; }}

        .badge-pair {{
            background-color: #f1f5f9;
            color: #334155;
            padding: 3px 8px;
            border-radius: 4px;
            font-size: 11px;
            font-weight: 600;
            border: 1px solid #cbd5e1;
            white-space: nowrap;
        }}

        .score-bar-bg {{
            width: 60px;
            height: 4px;
            background: #e2e8f0;
            border-radius: 2px;
            margin: 4px auto 2px auto;
            overflow: hidden;
        }}
        .score-bar-fill {{
            height: 100%;
        }}
        .score-num {{
            font-size: 10px;
            color: var(--text-muted);
            font-weight: 600;
        }}

        .elem-box {{
            max-width: 260px;
        }}
        .elem-title {{
            font-weight: 700;
            color: #0f172a;
            margin-bottom: 2px;
            display: flex;
            align-items: center;
            gap: 6px;
        }}
        .elem-meta {{
            font-size: 11px;
            color: var(--text-muted);
            line-height: 1.3;
        }}
        .tag-yield {{
            background-color: #fee2e2;
            color: #b91c1c;
            border: 1px solid #f87171;
            font-size: 9px;
            font-weight: 800;
            padding: 1px 4px;
            border-radius: 3px;
        }}
        .tag-fixed {{
            background-color: #f1f5f9;
            color: #475569;
            border: 1px solid #cbd5e1;
            font-size: 9px;
            font-weight: 600;
            padding: 1px 4px;
            border-radius: 3px;
        }}

        .yield-box {{
            background-color: #fff1f2;
            border: 1px dashed #fda4af;
            padding: 6px 10px;
            border-radius: 6px;
            color: #9f1239;
            font-size: 11px;
            white-space: nowrap;
            display: inline-flex;
            align-items: center;
            gap: 4px;
        }}
        .yield-icon {{ font-size: 13px; color: #e11d48; }}

        .rec-cell {{
            min-width: 280px;
            max-width: 420px;
        }}
        .rec-text {{
            background-color: #f0fdf4;
            border-left: 3px solid #22c55e;
            padding: 8px 10px;
            border-radius: 0 4px 4px 0;
            color: #15803d;
            font-size: 12px;
            font-weight: 500;
            line-height: 1.4;
        }}

        .level-pill {{
            background-color: #f8fafc;
            border: 1px solid #cbd5e1;
            padding: 3px 8px;
            border-radius: 12px;
            font-size: 11px;
            font-weight: 600;
            color: #475569;
            white-space: nowrap;
        }}

        .text-center {{ text-align: center; }}
        .bold {{ font-weight: 700; }}
        .font-mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; }}
        code {{
            background: #f1f5f9;
            padding: 1px 4px;
            border-radius: 3px;
            font-size: 11px;
            font-family: inherit;
        }}

        /* PRINT STYLES */
        @media print {{
            body {{
                background-color: #fff;
                padding: 0;
            }}
            .header-actions, .filter-section, .btn {{
                display: none !important;
            }}
            .header {{
                background: #0f172a;
                color: #fff;
                box-shadow: none;
                margin-bottom: 16px;
            }}
            .table-container {{
                border: none;
                box-shadow: none;
            }}
            th, td {{
                padding: 6px 8px;
            }}
            tr {{
                page-break-inside: avoid;
            }}
        }}
    </style>
</head>
<body>

    <!-- HEADER SECTION -->
    <div class="header">
        <div>
            <h1>BÁO CÁO PHÂN TÍCH & ĐỀ XUẤT PHỐI HỢP VA CHẠM MEP</h1>
            <p>Dự án: <strong>{project_name}</strong> | Xuất lúc: <strong>{now_str}</strong> | pyRevit Engine v3.12</p>
        </div>
        <div class="header-actions">
            <button class="btn btn-outline" onclick="window.print()">&#128438; In / Xuất PDF</button>
        </div>
    </div>

    <!-- STATS CARDS -->
    <div class="stats-grid">
        <div class="stat-card card-total">
            <span class="stat-title">Tổng số va chạm</span>
            <span class="stat-num">{total}</span>
            <span class="stat-desc">Đã xử lý & phân loại</span>
        </div>
        <div class="stat-card card-crit">
            <span class="stat-title">Nguy cấp (Critical)</span>
            <span class="stat-num">{stats[critical]}</span>
            <span class="stat-desc">{pct_crit:.1f}% tổng số (Xử lý ngay)</span>
        </div>
        <div class="stat-card card-high">
            <span class="stat-title">Mức độ cao (High)</span>
            <span class="stat-num">{stats[high]}</span>
            <span class="stat-desc">{pct_high:.1f}% tổng số (Ưu tiên phối hợp)</span>
        </div>
        <div class="stat-card card-med">
            <span class="stat-title">Trung bình (Medium)</span>
            <span class="stat-num">{stats[medium]}</span>
            <span class="stat-desc">{pct_med:.1f}% tổng số (Bẻ cút bypass)</span>
        </div>
        <div class="stat-card card-low">
            <span class="stat-title">Mức độ thấp (Low)</span>
            <span class="stat-num">{stats[low]}</span>
            <span class="stat-desc">{pct_low:.1f}% tổng số (Ống nhánh/Conduit)</span>
        </div>
    </div>

    <!-- VISUAL DISTRIBUTION & PAIR BREAKDOWN -->
    <div class="progress-box">
        <div class="stat-title" style="margin-bottom: 8px;">Phân bố mức độ ưu tiên</div>
        <div class="progress-bar-container">
            <div class="pb-crit" style="width: {pct_crit}%;" title="Critical: {stats[critical]}"></div>
            <div class="pb-high" style="width: {pct_high}%;" title="High: {stats[high]}"></div>
            <div class="pb-med" style="width: {pct_med}%;" title="Medium: {stats[medium]}"></div>
            <div class="pb-low" style="width: {pct_low}%;" title="Low: {stats[low]}"></div>
        </div>
        <div class="stat-title" style="margin-bottom: 8px; margin-top: 14px;">Cặp bộ môn xung đột chính:</div>
        <div class="pill-group">
            {pair_badges_html}
        </div>
    </div>

    <!-- FILTER SECTION -->
    <div class="filter-section">
        <div class="filter-buttons">
            <button class="filter-btn active" onclick="filterPriority('ALL', this)">Tất cả ({total})</button>
            <button class="filter-btn" onclick="filterPriority('CRITICAL', this)">Nguy cấp ({stats[critical]})</button>
            <button class="filter-btn" onclick="filterPriority('HIGH', this)">Cao ({stats[high]})</button>
            <button class="filter-btn" onclick="filterPriority('MEDIUM', this)">Trung bình ({stats[medium]})</button>
            <button class="filter-btn" onclick="filterPriority('LOW', this)">Thấp ({stats[low]})</button>
        </div>
        <div class="search-box">
            <input type="text" id="searchInput" class="search-input" placeholder="Tìm ID, Tên, Bộ môn, Đề xuất..." onkeyup="filterTable()">
        </div>
        <div class="counter-label" id="counterLabel">
            Đang hiển thị: <strong>{total}</strong> / {total} va chạm
        </div>
    </div>

    <!-- DATA TABLE -->
    <div class="table-container">
        <table id="clashTable">
            <thead>
                <tr>
                    <th class="text-center" style="width: 40px;">#</th>
                    <th class="text-center" style="width: 80px;">ID Va Chạm</th>
                    <th class="text-center" style="width: 90px;">Mức Độ</th>
                    <th class="text-center" style="width: 95px;">Bộ Môn</th>
                    <th>Phần tử A</th>
                    <th>Phần tử B</th>
                    <th style="width: 130px;">Phần tử phải né</th>
                    <th>Đề xuất giải pháp phối hợp MEP</th>
                    <th class="text-center" style="width: 90px;">Tầng</th>
                </tr>
            </thead>
            <tbody>
                {rows_joined}
            </tbody>
        </table>
    </div>

    <!-- JAVASCRIPT LỌC & TÌM KIẾM OFFLINE -->
    <script>
        let currentPriority = 'ALL';

        function filterPriority(priority, btn) {{
            currentPriority = priority;
            document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
            if (btn) btn.classList.add('active');
            filterTable();
        }}

        function filterTable() {{
            const searchVal = document.getElementById('searchInput').value.toLowerCase().trim();
            const rows = document.querySelectorAll('.clash-row');
            let visibleCount = 0;

            rows.forEach(row => {{
                const rowPriority = row.getAttribute('data-priority');
                const rowText = row.innerText.toLowerCase();

                const matchPriority = (currentPriority === 'ALL' || rowPriority === currentPriority);
                const matchSearch = (!searchVal || rowText.includes(searchVal));

                if (matchPriority && matchSearch) {{
                    row.style.display = '';
                    visibleCount++;
                }} else {{
                    row.style.display = 'none';
                }}
            }});

            const total = {total};
            document.getElementById('counterLabel').innerHTML =
                'Đang hiển thị: <strong>' + visibleCount + '</strong> / ' + total + ' va chạm';
        }}
    </script>
</body>
</html>
""".format(
        project_name=project_name,
        now_str=now_str,
        total=total,
        stats=stats,
        pct_crit=pct_crit,
        pct_high=pct_high,
        pct_med=pct_med,
        pct_low=pct_low,
        pair_badges_html=pair_badges_html,
        rows_joined=rows_joined
    )

    # Đảm bảo thư mục cha tồn tại
    parent_dir = os.path.dirname(os.path.abspath(file_path))
    if parent_dir and not os.path.exists(parent_dir):
        os.makedirs(parent_dir)

    # Ghi file chuẩn UTF-8 tương thích Python 2/3
    if sys.version_info[0] >= 3:
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(html_template)
    else:
        import codecs
        with codecs.open(file_path, 'w', encoding='utf-8') as f:
            f.write(html_template)


# ==============================================================================
# XUẤT BÁO CÁO CSV (UTF-8 SIG CHO EXCEL TIẾNG VIỆT)
# ==============================================================================
def export_clash_report_csv(clash_items, file_path):
    """
    Xuất danh sách va chạm ra file CSV với UTF-8 BOM (utf-8-sig)
    để mở trực tiếp bằng Microsoft Excel trên Windows mà không bị lỗi font tiếng Việt.

    Args:
        clash_items (list): Danh sách các va chạm cần xuất.
        file_path (str): Đường dẫn lưu file .csv.
    """
    processed = process_clashes(clash_items)

    headers = [
        u"STT",
        u"ID Va Chạm",
        u"Mức Độ",
        u"Điểm Ưu Tiên",
        u"Cặp Bộ Môn",
        u"ID Phần Tử A",
        u"Tên Phần Tử A",
        u"Category A",
        u"Hệ Thống A",
        u"Kích Thước A",
        u"ID Phần Tử B",
        u"Tên Phần Tử B",
        u"Category B",
        u"Hệ Thống B",
        u"Kích Thước B",
        u"ID Phần Tử Phải Né",
        u"Bộ Môn Phần Tử Né",
        u"Đề Xuất Phối Hợp Kỹ Thuật",
        u"Tầng",
        u"Tọa Độ Va Chạm"
    ]

    rows = []
    for idx, item in enumerate(processed, 1):
        cid = unicode_str(_get_field(item, ['clash_id'], default="CL-{}".format(idx)))
        prio = unicode_str(_get_field(item, ['priority'], default=PRIORITY_MEDIUM))
        score = unicode_str(_get_field(item, ['priority_score'], default=0))
        dpair = unicode_str(_get_field(item, ['discipline_pair'], default=""))

        id_a = unicode_str(_get_field(item, ['elem_a_id', 'element_a_id', 'id_a'], default=""))
        name_a = unicode_str(_get_field(item, ['elem_a_name', 'name_a'], default=""))
        cat_a = unicode_str(_get_field(item, ['category_a', 'cat_a'], default=""))
        sys_a = unicode_str(_get_field(item, ['system_a', 'sys_a'], default=""))
        size_a = unicode_str(_get_field(item, ['size_a'], default=""))

        id_b = unicode_str(_get_field(item, ['elem_b_id', 'element_b_id', 'id_b'], default=""))
        name_b = unicode_str(_get_field(item, ['elem_b_name', 'name_b'], default=""))
        cat_b = unicode_str(_get_field(item, ['category_b', 'cat_b'], default=""))
        sys_b = unicode_str(_get_field(item, ['system_b', 'sys_b'], default=""))
        size_b = unicode_str(_get_field(item, ['size_b'], default=""))

        y_id = unicode_str(_get_field(item, ['yielding_elem_id'], default=""))
        y_disc = unicode_str(_get_field(item, ['yielding_discipline'], default=""))
        rec = unicode_str(_get_field(item, ['recommendation'], default=""))
        lvl = unicode_str(_get_field(item, ['level'], default=""))
        loc = unicode_str(_get_field(item, ['location', 'point'], default=""))

        rows.append([
            unicode_str(idx),
            cid,
            prio,
            score,
            dpair,
            id_a,
            name_a,
            cat_a,
            sys_a,
            size_a,
            id_b,
            name_b,
            cat_b,
            sys_b,
            size_b,
            y_id,
            y_disc,
            rec,
            lvl,
            loc
        ])

    parent_dir = os.path.dirname(os.path.abspath(file_path))
    if parent_dir and not os.path.exists(parent_dir):
        os.makedirs(parent_dir)

    if sys.version_info[0] >= 3:
        with open(file_path, 'w', encoding='utf-8-sig', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(headers)
            for row in rows:
                writer.writerow(row)
    else:
        with open(file_path, 'wb') as f:
            f.write(b'\xef\xbb\xbf')  # UTF-8 BOM
            writer = csv.writer(f)
            writer.writerow([c.encode('utf-8') if isinstance(c, unicode_str) else str(c) for c in headers])
            for row in rows:
                writer.writerow([c.encode('utf-8') if isinstance(c, unicode_str) else str(c) for c in row])
