# -*- coding: utf-8 -*-
"""
Module (a): Element Collection & Clash Detection Engine (collector_engine.py)
Phân hệ thu thập phần tử MEP / Kết cấu và quét va chạm hình học (Boolean Solid Intersection).

Tương thích đa phiên bản:
- Revit 2025 (CPython 3.12 / pyRevit)
- Revit 2020-2024 (IronPython 2.7 / pyRevit)
Tuân thủ quy chuẩn không dùng wildcard import.
"""
from __future__ import division, print_function, absolute_import

import math
import sys

try:
    from pyrevit import revit, DB
    doc = revit.doc
except Exception:
    DB = None
    doc = None

try:
    range_fn = xrange
except NameError:
    range_fn = range


def get_id_val(elem_or_id):
    """
    Lấy giá trị số nguyên của ElementId an toàn qua các phiên bản Revit:
    - Revit 2024+: ElementId.Value (Int64)
    - Revit <=2023: ElementId.IntegerValue (Int32)
    """
    if elem_or_id is None:
        return -1
    if DB is not None and isinstance(elem_or_id, DB.ElementId):
        eid = elem_or_id
    elif hasattr(elem_or_id, "Id"):
        eid = elem_or_id.Id
    else:
        eid = elem_or_id

    if hasattr(eid, "Value"):
        try:
            return int(eid.Value)
        except Exception:
            pass
    if hasattr(eid, "IntegerValue"):
        try:
            return int(eid.IntegerValue)
        except Exception:
            pass
    try:
        return int(eid)
    except Exception:
        return -1


class SolidIntersectionResult(tuple):
    """
    Kết quả giao cắt Solid kế thừa tuple 3 phần tử: (is_intersecting, volume, centroid_pt).
    Hỗ trợ cả unpacking 3 phần tử:
        is_clash, vol, pt = check_solid_intersection(s1, s2)
    Và truy cập thuộc tính hướng đối tượng:
        res.is_intersecting, res.volume, res.centroid, res.clash_point, res.solid
    Đồng thời hỗ trợ kiểm tra chân trị boolean:
        if res: ...
    """
    def __new__(cls, is_intersecting, volume=0.0, centroid_pt=None, solid=None):
        instance = super(SolidIntersectionResult, cls).__new__(
            cls, (bool(is_intersecting), float(volume), centroid_pt)
        )
        instance._solid = solid
        return instance

    def __bool__(self):
        return bool(self[0])

    def __nonzero__(self):
        return bool(self[0])

    @property
    def is_intersecting(self):
        return self[0]

    @property
    def volume(self):
        return self[1]

    @property
    def centroid(self):
        return self[2]

    @property
    def clash_point(self):
        return self[2]

    @property
    def solid(self):
        return self._solid

    @property
    def intersection_solid(self):
        return self._solid


class ClashItem(object):
    """
    Lớp dữ liệu biểu diễn một va chạm hình học giữa hai phần tử Revit.
    Hỗ trợ đầy đủ các trường thông tin cho UI, Rule Engine và xuất báo cáo.
    """
    def __init__(
        self,
        clash_id="",
        elem_a_id=0,
        elem_b_id=0,
        elem_a_cat="",
        elem_b_cat="",
        elem_a_name="",
        elem_b_name="",
        elem_a_system="",
        elem_b_system="",
        elem_a_size="",
        elem_b_size="",
        elem_a_level="",
        elem_b_level="",
        clash_point=(0.0, 0.0, 0.0),
        intersection_volume=0.0,
        is_hard_clash=True,
        bounding_box=None,
        priority="",
        priority_score=0,
        yielding_elem_id=None,
        recommendation="",
        discipline_pair="",
        **kwargs
    ):
        self.clash_id = str(clash_id) if clash_id else ""
        self.elem_a_id = get_id_val(elem_a_id)
        self.elem_b_id = get_id_val(elem_b_id)
        self.elem_a_cat = str(elem_a_cat or kwargs.get("category_a", ""))
        self.elem_b_cat = str(elem_b_cat or kwargs.get("category_b", ""))
        self.elem_a_name = str(elem_a_name or "")
        self.elem_b_name = str(elem_b_name or "")
        self.elem_a_system = str(elem_a_system or kwargs.get("system_a", ""))
        self.elem_b_system = str(elem_b_system or kwargs.get("system_b", ""))
        self.elem_a_size = str(elem_a_size or kwargs.get("size_a", ""))
        self.elem_b_size = str(elem_b_size or kwargs.get("size_b", ""))
        self.elem_a_level = str(elem_a_level or kwargs.get("level", ""))
        self.elem_b_level = str(elem_b_level or kwargs.get("level", ""))

        # Toạ độ điểm va chạm (đơn vị feet - Revit internal)
        loc = kwargs.get("location", clash_point)
        if loc is not None:
            if hasattr(loc, "X") and hasattr(loc, "Y") and hasattr(loc, "Z"):
                self.clash_point = (float(loc.X), float(loc.Y), float(loc.Z))
            elif hasattr(loc, "__len__") and len(loc) >= 3:
                self.clash_point = (float(loc[0]), float(loc[1]), float(loc[2]))
            else:
                self.clash_point = (0.0, 0.0, 0.0)
        else:
            self.clash_point = (0.0, 0.0, 0.0)

        # Toạ độ quy đổi sang mm (thuận tiện cho hiển thị UI & báo cáo)
        self.clash_point_mm = (
            round(self.clash_point[0] * 304.8, 1),
            round(self.clash_point[1] * 304.8, 1),
            round(self.clash_point[2] * 304.8, 1)
        )

        self.intersection_volume = float(intersection_volume or 0.0)
        self.is_hard_clash = bool(is_hard_clash)

        # BoundingBox phần giao nhau
        if isinstance(bounding_box, dict):
            self.bounding_box = bounding_box
        elif bounding_box is not None and len(bounding_box) == 2:
            self.bounding_box = {
                'min': tuple(bounding_box[0]),
                'max': tuple(bounding_box[1])
            }
        else:
            self.bounding_box = {
                'min': (0.0, 0.0, 0.0),
                'max': (0.0, 0.0, 0.0)
            }

        # Các trường thông tin phục vụ Rule Engine & xử lý
        self.priority = str(priority or "")
        self.priority_score = int(priority_score if priority_score is not None else 0)
        self.yielding_elem_id = get_id_val(yielding_elem_id) if yielding_elem_id is not None else None
        self.recommendation = str(recommendation or "")
        self.discipline_pair = str(discipline_pair or "")

    @property
    def category_a(self): return self.elem_a_cat
    @property
    def category_b(self): return self.elem_b_cat
    @property
    def size_a(self): return self.elem_a_size
    @property
    def size_b(self): return self.elem_b_size
    @property
    def system_a(self): return self.elem_a_system
    @property
    def system_b(self): return self.elem_b_system
    @property
    def level(self): return self.elem_a_level
    @property
    def location(self): return self.clash_point

    def to_dict(self):
        """Chuyển đổi đối tượng sang dictionary để serialize JSON / bind DataGrid WPF."""
        return {
            "clash_id": self.clash_id,
            "elem_a_id": self.elem_a_id,
            "elem_b_id": self.elem_b_id,
            "elem_a_cat": self.elem_a_cat,
            "elem_b_cat": self.elem_b_cat,
            "elem_a_name": self.elem_a_name,
            "elem_b_name": self.elem_b_name,
            "elem_a_system": self.elem_a_system,
            "elem_b_system": self.elem_b_system,
            "elem_a_size": self.elem_a_size,
            "elem_b_size": self.elem_b_size,
            "elem_a_level": self.elem_a_level,
            "elem_b_level": self.elem_b_level,
            "clash_point": self.clash_point,
            "clash_point_mm": self.clash_point_mm,
            "intersection_volume": self.intersection_volume,
            "is_hard_clash": self.is_hard_clash,
            "bounding_box": self.bounding_box,
            "priority": self.priority,
            "priority_score": self.priority_score,
            "yielding_elem_id": self.yielding_elem_id,
            "recommendation": self.recommendation,
            "discipline_pair": self.discipline_pair,
        }

    @classmethod
    def from_dict(cls, d):
        """Khởi tạo đối tượng ClashItem từ dictionary."""
        if not isinstance(d, dict):
            return None
        return cls(
            clash_id=d.get("clash_id", ""),
            elem_a_id=d.get("elem_a_id", 0),
            elem_b_id=d.get("elem_b_id", 0),
            elem_a_cat=d.get("elem_a_cat", ""),
            elem_b_cat=d.get("elem_b_cat", ""),
            elem_a_name=d.get("elem_a_name", ""),
            elem_b_name=d.get("elem_b_name", ""),
            elem_a_system=d.get("elem_a_system", ""),
            elem_b_system=d.get("elem_b_system", ""),
            elem_a_size=d.get("elem_a_size", ""),
            elem_b_size=d.get("elem_b_size", ""),
            elem_a_level=d.get("elem_a_level", ""),
            elem_b_level=d.get("elem_b_level", ""),
            clash_point=d.get("clash_point", (0.0, 0.0, 0.0)),
            intersection_volume=d.get("intersection_volume", 0.0),
            is_hard_clash=d.get("is_hard_clash", True),
            bounding_box=d.get("bounding_box", None),
            priority=d.get("priority", "MEDIUM"),
            priority_score=d.get("priority_score", 50),
            yielding_elem_id=d.get("yielding_elem_id", None),
            recommendation=d.get("recommendation", ""),
            discipline_pair=d.get("discipline_pair", "")
        )

    def __repr__(self):
        return "<ClashItem {} [{}] (A:{} [{}], B:{} [{}]) vol={:.5f}>".format(
            self.clash_id or "UNASSIGNED",
            self.discipline_pair or "DISCIPLINE",
            self.elem_a_id,
            self.elem_a_cat,
            self.elem_b_id,
            self.elem_b_cat,
            self.intersection_volume
        )


def get_mep_categories():
    """
    Trả về danh sách các BuiltInCategory thuộc hệ thống cơ điện MEP:
    Ống gió, ống nước, máng cáp, ống luồn dây, phụ kiện và van phụ trợ.
    """
    if DB is None:
        return []

    cat_names = [
        "OST_PipeCurves",
        "OST_DuctCurves",
        "OST_CableTray",
        "OST_Conduit",
        "OST_PipeFitting",
        "OST_DuctFitting",
        "OST_CableTrayFitting",
        "OST_ConduitFitting",
        "OST_PipeAccessory",
        "OST_DuctAccessory",
        "OST_MechanicalEquipment",
        "OST_PlumbingFixtures",
        "OST_Sprinklers",
        "OST_ElectricalEquipment",
        "OST_ElectricalFixtures",
        "OST_LightingFixtures",
    ]

    cats = []
    for name in cat_names:
        if hasattr(DB.BuiltInCategory, name):
            try:
                c = getattr(DB.BuiltInCategory, name)
                if c is not None:
                    cats.append(c)
            except Exception:
                pass
    return cats


def get_structural_categories():
    """
    Trả về danh sách các BuiltInCategory thuộc hệ kết cấu & kiến trúc chịu lực:
    Dầm (Structural Framing), Cột kết cấu, Tường, Sàn, Móng.
    """
    if DB is None:
        return []

    cat_names = [
        "OST_StructuralFraming",
        "OST_StructuralColumns",
        "OST_Walls",
        "OST_Floors",
        "OST_StructuralFoundation",
        "OST_Columns",
        "OST_Ceilings",
        "OST_Roofs",
    ]

    cats = []
    for name in cat_names:
        if hasattr(DB.BuiltInCategory, name):
            try:
                c = getattr(DB.BuiltInCategory, name)
                if c is not None:
                    cats.append(c)
            except Exception:
                pass
    return cats


_MEP_CAT_SET = None
_STRUCT_CAT_SET = None


def _init_category_sets():
    """Khởi tạo tập hợp mã định danh Category để tra cứu tốc độ cao O(1)."""
    global _MEP_CAT_SET, _STRUCT_CAT_SET
    if _MEP_CAT_SET is not None and _STRUCT_CAT_SET is not None:
        return

    _MEP_CAT_SET = set()
    _STRUCT_CAT_SET = set()

    for c in get_mep_categories():
        try:
            _MEP_CAT_SET.add(int(c))
        except Exception:
            pass

    for c in get_structural_categories():
        try:
            _STRUCT_CAT_SET.add(int(c))
        except Exception:
            pass


def is_mep_element(elem):
    """Kiểm tra phần tử có thuộc phân hệ MEP hay không."""
    _init_category_sets()
    if elem is None or elem.Category is None:
        return False
    try:
        cid = elem.Category.Id
        val = cid.Value if hasattr(cid, "Value") else cid.IntegerValue
        return int(val) in _MEP_CAT_SET
    except Exception:
        return False


def is_structural_element(elem):
    """Kiểm tra phần tử có thuộc phân hệ Kết cấu/Kiến trúc hay không."""
    _init_category_sets()
    if elem is None or elem.Category is None:
        return False
    try:
        cid = elem.Category.Id
        val = cid.Value if hasattr(cid, "Value") else cid.IntegerValue
        return int(val) in _STRUCT_CAT_SET
    except Exception:
        return False


def get_discipline_pair(elem_a, elem_b):
    """Xác định cặp phân hệ va chạm (MEP vs MEP, MEP vs STRUCT, STRUCT vs STRUCT)."""
    mep_a = is_mep_element(elem_a)
    mep_b = is_mep_element(elem_b)
    str_a = is_structural_element(elem_a)
    str_b = is_structural_element(elem_b)

    if mep_a and mep_b:
        return "MEP vs MEP"
    elif (mep_a and str_b) or (str_a and mep_b):
        return "MEP vs STRUCT"
    elif str_a and str_b:
        return "STRUCT vs STRUCT"
    return "MEP vs OTHER"


def _get_connector_manager(elem):
    """Trích xuất ConnectorManager từ MEPCurve hoặc FamilyInstance."""
    if elem is None or DB is None:
        return None
    try:
        if isinstance(elem, DB.MEPCurve):
            return elem.ConnectorManager
        if isinstance(elem, DB.FamilyInstance) and elem.MEPModel is not None:
            return elem.MEPModel.ConnectorManager
    except Exception:
        pass
    return None


def are_elements_connected(elem_a, elem_b):
    """
    Kiểm tra xem 2 phần tử có đang kết nối vật lý với nhau qua Connector hay không
    (loại trừ triệt để false-positive giữa ống chính và fitting/co cút nối vào nó).
    """
    if elem_a is None or elem_b is None:
        return False

    id_a = get_id_val(elem_a)
    id_b = get_id_val(elem_b)
    if id_a == id_b:
        return True

    cm_a = _get_connector_manager(elem_a)
    cm_b = _get_connector_manager(elem_b)

    # 1. Kiểm tra qua AllRefs từ Connector của phần tử A
    if cm_a is not None:
        try:
            for c in cm_a.Connectors:
                if not c.IsConnected:
                    continue
                try:
                    for ref_conn in c.AllRefs:
                        owner = getattr(ref_conn, "Owner", None)
                        if owner is not None and get_id_val(owner) == id_b:
                            return True
                except Exception:
                    continue
        except Exception:
            pass

    # 2. Kiểm tra qua AllRefs từ Connector của phần tử B
    if cm_b is not None:
        try:
            for c in cm_b.Connectors:
                if not c.IsConnected:
                    continue
                try:
                    for ref_conn in c.AllRefs:
                        owner = getattr(ref_conn, "Owner", None)
                        if owner is not None and get_id_val(owner) == id_a:
                            return True
                except Exception:
                    continue
        except Exception:
            pass

    # 3. Kiểm tra toạ độ vị trí Connector trùng nhau (sai số < 1.5mm / 0.005 ft)
    if cm_a is not None and cm_b is not None:
        try:
            for ca in cm_a.Connectors:
                orig_a = getattr(ca, "Origin", None)
                if orig_a is None:
                    continue
                for cb in cm_b.Connectors:
                    orig_b = getattr(cb, "Origin", None)
                    if orig_b is None:
                        continue
                    try:
                        if orig_a.DistanceTo(orig_b) < 0.005:
                            return True
                    except Exception:
                        pass
        except Exception:
            pass

    return False


def _extract_solids_recursive(geom_obj, solids_list):
    """Đệ quy trích xuất tất cả các Solid hợp lệ (Volume > 1e-6) từ GeometryElement/GeometryInstance."""
    if geom_obj is None or DB is None:
        return

    # Trường hợp 1: Trực tiếp là Solid
    if isinstance(geom_obj, DB.Solid):
        try:
            if geom_obj.Volume > 1e-6 and geom_obj.Faces.Size > 0:
                solids_list.append(geom_obj)
        except Exception:
            pass
        return

    # Trường hợp 2: FamilyInstance chứa GeometryInstance
    if isinstance(geom_obj, DB.GeometryInstance):
        try:
            # Lấy Geometry đã biến đổi sang toạ độ dự án (World Coordinates)
            inst_geom = geom_obj.GetInstanceGeometry()
            if inst_geom is not None:
                for sub in inst_geom:
                    _extract_solids_recursive(sub, solids_list)
                return
        except Exception:
            pass

        # Fallback: Lấy SymbolGeometry và biến đổi theo Transform
        try:
            sym_geom = geom_obj.GetSymbolGeometry()
            trf = geom_obj.Transform
            if sym_geom is not None and trf is not None:
                for sub in sym_geom:
                    if isinstance(sub, DB.Solid) and sub.Volume > 1e-6:
                        try:
                            transformed_solid = DB.SolidUtils.CreateTransformed(sub, trf)
                            if transformed_solid.Volume > 1e-6 and transformed_solid.Faces.Size > 0:
                                solids_list.append(transformed_solid)
                        except Exception:
                            pass
        except Exception:
            pass
        return

    # Trường hợp 3: GeometryElement hoặc danh sách phần tử hình học
    try:
        for sub in geom_obj:
            _extract_solids_recursive(sub, solids_list)
    except Exception:
        pass


def get_element_solids(element, detail_level=None):
    """
    Trích xuất danh sách Solid có Volume > 1e-6 từ element geometry.
    Mặc định sử dụng ViewDetailLevel.Medium để tối ưu tốc độ và độ chính xác hình học.
    """
    if element is None or DB is None:
        return []

    try:
        options = DB.Options()
        if detail_level is not None:
            options.DetailLevel = detail_level
        else:
            options.DetailLevel = DB.ViewDetailLevel.Medium
        options.ComputeReferences = False
        options.IncludeNonVisibleObjects = False

        geom_elem = element.get_Geometry(options)
        if geom_elem is None:
            return []

        solids = []
        _extract_solids_recursive(geom_elem, solids)
        return solids
    except Exception:
        return []


def check_solid_intersection(solid_a, solid_b, return_solid=False):
    """
    Tính giao cắt Boolean giữa 2 solid bằng DB.BooleanOperationsUtils.ExecuteBooleanOperation.
    Bọc toàn bộ trong try/except để phòng ngừa crash do Solid non-manifold hoặc mặt giao tiếp tuyến.

    Nếu giao nhau và volume > 1e-6:
        - Mặc định trả về: SolidIntersectionResult(True, volume, centroid_pt)
          (hỗ trợ unpack 3 phần tử (is_hit, vol, pt) và truy cập thuộc tính .is_intersecting, .volume, .centroid, .solid)
        - Nếu return_solid=True: trả về (True, intersection_solid, volume, centroid_pt)
    Nếu không giao nhau hoặc lỗi API:
        - Trả về SolidIntersectionResult(False, 0.0, None) hoặc (False, None, 0.0, None)
    """
    if solid_a is None or solid_b is None or DB is None:
        if return_solid:
            return (False, None, 0.0, None)
        return SolidIntersectionResult(False, 0.0, None, solid=None)

    try:
        inter_solid = DB.BooleanOperationsUtils.ExecuteBooleanOperation(
            solid_a, solid_b, DB.BooleanOperationsType.Intersect
        )
        if inter_solid is not None and inter_solid.Volume > 1e-6:
            vol = float(inter_solid.Volume)
            centroid = None
            try:
                centroid = inter_solid.ComputeCentroid()
            except Exception:
                pass

            if centroid is None:
                try:
                    bbox = inter_solid.GetBoundingBox()
                    if bbox is not None:
                        centroid = (bbox.Min + bbox.Max).Multiply(0.5)
                except Exception:
                    pass

            centroid_pt = (centroid.X, centroid.Y, centroid.Z) if centroid is not None else None

            if return_solid:
                return (True, inter_solid, vol, centroid_pt)
            return SolidIntersectionResult(True, vol, centroid_pt, solid=inter_solid)
    except Exception:
        pass

    if return_solid:
        return (False, None, 0.0, None)
    return SolidIntersectionResult(False, 0.0, None, solid=None)


def get_element_name(elem):
    """Trích xuất tên đầy đủ hoặc Type Name dễ đọc của phần tử."""
    if elem is None:
        return "Unknown"
    try:
        if isinstance(elem, DB.FamilyInstance) and elem.Symbol is not None:
            fam_name = ""
            try:
                fam_name = elem.Symbol.Family.Name
            except Exception:
                pass
            type_name = ""
            try:
                type_name = elem.Symbol.Name
            except Exception:
                pass
            if fam_name and type_name:
                return "{}: {}".format(fam_name, type_name)
            elif type_name:
                return type_name

        if hasattr(elem, "Name") and elem.Name:
            return elem.Name

        if elem.Category is not None and elem.Category.Name:
            return elem.Category.Name
    except Exception:
        pass
    return "Element #{}".format(get_id_val(elem))


def get_element_category_name(elem):
    """Lấy tên Category của phần tử."""
    if elem is None:
        return "Unknown"
    try:
        if elem.Category is not None and elem.Category.Name:
            return elem.Category.Name
    except Exception:
        pass
    return "Unknown"


def get_element_system_name(elem):
    """Trích xuất tên hệ thống (MEP System Name / System Type) của phần tử."""
    if elem is None or DB is None:
        return "N/A"
    try:
        # 1. Thuộc tính MEPSystem trực tiếp
        if hasattr(elem, "MEPSystem") and elem.MEPSystem is not None:
            name = elem.MEPSystem.Name
            if name:
                return str(name)

        # 2. Tham số BuiltInParameter RBS_SYSTEM_NAME_PARAM
        p = elem.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_NAME_PARAM)
        if p is not None and p.AsString():
            return str(p.AsString().strip())

        # 3. Hệ thống ống nước Piping System Type
        p = elem.get_Parameter(DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM)
        if p is not None:
            val = p.AsValueString()
            if val:
                return str(val.strip())

        # 4. Hệ thống ống gió Duct System Type
        p = elem.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM)
        if p is not None:
            val = p.AsValueString()
            if val:
                return str(val.strip())

        # 5. Lấy từ Connector
        cm = _get_connector_manager(elem)
        if cm is not None:
            for c in cm.Connectors:
                try:
                    if c.MEPSystem is not None and c.MEPSystem.Name:
                        return str(c.MEPSystem.Name)
                except Exception:
                    pass
    except Exception:
        pass
    return "N/A"


def get_element_size_str(elem):
    """
    Trích xuất kích thước chuẩn kỹ thuật của phần tử:
    - Ống nước: DN100 (đường kính danh định mm)
    - Ống gió: 500x300 hoặc D350
    - Máng cáp: 300x100
    - Kết cấu: Tên tiết diện dầm/cột hoặc chiều dày tường/sàn.
    """
    if elem is None or DB is None:
        return "N/A"

    try:
        # 1. Kích thước tính toán mặc định của Revit MEP
        p_calc = elem.get_Parameter(DB.BuiltInParameter.RBS_CALCULATED_SIZE)
        if p_calc is not None:
            val = p_calc.AsString()
            if val and val.strip():
                return str(val.strip())

        # 2. Đường kính ống nước (Pipe Diameter)
        p_dia = elem.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
        if p_dia is not None and p_dia.HasValue:
            d_mm = int(round(p_dia.AsDouble() * 304.8))
            return "DN{}".format(d_mm)

        # 3. Kích thước ống gió chữ nhật (Duct Width x Height)
        p_w = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
        p_h = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
        if p_w is not None and p_h is not None and p_w.HasValue and p_h.HasValue:
            w_mm = int(round(p_w.AsDouble() * 304.8))
            h_mm = int(round(p_h.AsDouble() * 304.8))
            return "{}x{}".format(w_mm, h_mm)

        # 4. Kích thước ống gió tròn (Duct Diameter)
        p_duct_dia = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
        if p_duct_dia is not None and p_duct_dia.HasValue:
            d_mm = int(round(p_duct_dia.AsDouble() * 304.8))
            return "D{}".format(d_mm)

        # 5. Máng cáp (Cable Tray Width x Height)
        p_ct_w = elem.get_Parameter(DB.BuiltInParameter.RBS_CABLETRAY_WIDTH_PARAM)
        p_ct_h = elem.get_Parameter(DB.BuiltInParameter.RBS_CABLETRAY_HEIGHT_PARAM)
        if p_ct_w is not None and p_ct_h is not None and p_ct_w.HasValue and p_ct_h.HasValue:
            w_mm = int(round(p_ct_w.AsDouble() * 304.8))
            h_mm = int(round(p_ct_h.AsDouble() * 304.8))
            return "{}x{}".format(w_mm, h_mm)

        # 6. Ống luồn dây (Conduit Diameter)
        p_c_dia = elem.get_Parameter(DB.BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM)
        if p_c_dia is not None and p_c_dia.HasValue:
            d_mm = int(round(p_c_dia.AsDouble() * 304.8))
            return "D{}".format(d_mm)

        # 7. Tường (Wall Thickness)
        if isinstance(elem, DB.Wall):
            try:
                thickness = elem.Width * 304.8
                return "t={}mm".format(int(round(thickness)))
            except Exception:
                pass

        # 8. Sàn (Floor)
        if isinstance(elem, DB.Floor):
            try:
                floor_type = elem.FloorType
                if floor_type is not None:
                    p_thick = floor_type.get_Parameter(DB.BuiltInParameter.FLOOR_ATTR_DEFAULT_THICKNESS_PARAM)
                    if p_thick is not None and p_thick.HasValue:
                        return "t={}mm".format(int(round(p_thick.AsDouble() * 304.8)))
            except Exception:
                pass

        # 9. Type Name của Family kết cấu (Dầm, Cột)
        elem_type_id = elem.GetTypeId()
        if elem_type_id is not None and elem_type_id != DB.ElementId.InvalidElementId:
            doc_elem = elem.Document
            elem_type = doc_elem.GetElement(elem_type_id)
            if elem_type is not None:
                p_tname = elem_type.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
                if p_tname is not None and p_tname.AsString():
                    return str(p_tname.AsString().strip())
                if hasattr(elem_type, "Name") and elem_type.Name:
                    return str(elem_type.Name)

        # 10. Tra cứu kích thước từ Connector
        cm = _get_connector_manager(elem)
        if cm is not None:
            for c in cm.Connectors:
                try:
                    if hasattr(c, "Shape"):
                        if c.Shape == DB.ConnectorProfileType.Round:
                            d_mm = int(round(c.Radius * 2.0 * 304.8))
                            return "DN{}".format(d_mm)
                        elif c.Shape in (DB.ConnectorProfileType.Rectangular, DB.ConnectorProfileType.Oval):
                            w_mm = int(round(c.Width * 304.8))
                            h_mm = int(round(c.Height * 304.8))
                            return "{}x{}".format(w_mm, h_mm)
                except Exception:
                    pass
    except Exception:
        pass

    return "N/A"


def get_element_level_name(elem):
    """Trích xuất tên Level (cao trình tầng) chứa phần tử."""
    if elem is None or DB is None:
        return "N/A"
    try:
        doc_elem = elem.Document
        lvl_id = getattr(elem, "LevelId", None)
        if lvl_id is not None and lvl_id != DB.ElementId.InvalidElementId:
            lvl = doc_elem.GetElement(lvl_id)
            if lvl is not None and hasattr(lvl, "Name") and lvl.Name:
                return str(lvl.Name)

        level_params = [
            DB.BuiltInParameter.SCHEDULE_LEVEL_PARAM,
            DB.BuiltInParameter.RBS_START_LEVEL_PARAM,
            DB.BuiltInParameter.INSTANCE_REFERENCE_LEVEL_PARAM,
            DB.BuiltInParameter.WALL_BASE_CONSTRAINT,
            DB.BuiltInParameter.LEVEL_PARAM,
            DB.BuiltInParameter.FAMILY_LEVEL_PARAM,
        ]
        for bp in level_params:
            p = elem.get_Parameter(bp)
            if p is not None:
                val = p.AsValueString()
                if val:
                    return str(val.strip())
                val_str = p.AsString()
                if val_str:
                    return str(val_str.strip())
                if p.StorageType == DB.StorageType.ElementId:
                    eid = p.AsElementId()
                    if eid is not None and eid != DB.ElementId.InvalidElementId:
                        lvl_elem = doc_elem.GetElement(eid)
                        if lvl_elem is not None and hasattr(lvl_elem, "Name"):
                            return str(lvl_elem.Name)
    except Exception:
        pass
    return "N/A"


def collect_elements(doc, view=None, selected_ids=None, include_mep=True, include_structural=True):
    """
    Thu thập các phần tử hợp lệ từ view hiện tại hoặc toàn bộ model hoặc selection.
    Loại bỏ ElementType, element vô hình hoặc không có Geometry thực tế.
    """
    if doc is None or DB is None:
        return []

    # Xác định danh sách Category ID được phép
    mep_cats = get_mep_categories() if include_mep else []
    struct_cats = get_structural_categories() if include_structural else []
    all_cats = list(set(mep_cats + struct_cats))

    if not all_cats and not selected_ids:
        return []

    cat_int_ids = set()
    for c in all_cats:
        try:
            cat_int_ids.add(int(c))
        except Exception:
            pass

    collected = []

    # 1. Nếu có selected_ids: lọc các phần tử được chọn
    if selected_ids:
        for sid in selected_ids:
            try:
                eid = sid if isinstance(sid, DB.ElementId) else DB.ElementId(int(sid))
                elem = doc.GetElement(eid)
                if elem is None or elem.IsElementType:
                    continue
                if elem.Category is None:
                    continue
                cid = elem.Category.Id
                cval = cid.Value if hasattr(cid, "Value") else cid.IntegerValue
                if cat_int_ids and int(cval) not in cat_int_ids:
                    continue
                if view is not None:
                    try:
                        if elem.IsHidden(view):
                            continue
                    except Exception:
                        pass
                bbox = None
                try:
                    bbox = elem.get_BoundingBox(view) if view is not None else None
                    if bbox is None:
                        bbox = elem.get_BoundingBox(None)
                except Exception:
                    pass
                if bbox is None or bbox.Min.DistanceTo(bbox.Max) < 1e-4:
                    continue
                collected.append(elem)
            except Exception:
                continue
        return collected

    # 2. Quét qua FilteredElementCollector
    try:
        if view is not None:
            collector = DB.FilteredElementCollector(doc, view.Id)
        else:
            collector = DB.FilteredElementCollector(doc)

        collector.WhereElementIsNotElementType()

        # Áp dụng ElementMulticategoryFilter nếu .NET hỗ trợ
        try:
            import clr
            clr.AddReference('System')
            from System.Collections.Generic import List
            cat_collection = List[DB.BuiltInCategory]()
            for c in all_cats:
                cat_collection.Add(c)
            if cat_collection.Count > 0:
                multi_filter = DB.ElementMulticategoryFilter(cat_collection)
                collector.WherePasses(multi_filter)
        except Exception:
            pass

        for elem in collector:
            if elem is None:
                continue
            if elem.Category is None:
                continue

            if cat_int_ids:
                try:
                    cid = elem.Category.Id
                    cval = cid.Value if hasattr(cid, "Value") else cid.IntegerValue
                    if int(cval) not in cat_int_ids:
                        continue
                except Exception:
                    continue

            if view is not None:
                try:
                    if elem.IsHidden(view):
                        continue
                except Exception:
                    pass

            bbox = None
            try:
                bbox = elem.get_BoundingBox(view) if view is not None else None
                if bbox is None:
                    bbox = elem.get_BoundingBox(None)
            except Exception:
                pass

            if bbox is None:
                continue
            try:
                if bbox.Min.DistanceTo(bbox.Max) < 1e-4:
                    continue
            except Exception:
                pass

            collected.append(elem)
    except Exception:
        pass

    return collected


def check_clash_pair(elem_a, elem_b, solids_a=None, solids_b=None):
    """
    Kiểm tra va chạm giữa 2 phần tử:
    - Bỏ qua nếu là cùng 1 phần tử hoặc kết nối qua connector.
    - Broad-phase: kiểm tra BoundingBoxXYZ overlap. Nếu không overlap -> return None.
    - Narrow-phase: trích xuất solids và kiểm tra Boolean intersection.
      Nếu không có solid (ví dụ family rỗng), kiểm tra fallback bằng bounding box.
    - Trả về đối tượng ClashItem hoặc None.
    """
    if elem_a is None or elem_b is None:
        return None

    id_a = get_id_val(elem_a)
    id_b = get_id_val(elem_b)
    if id_a == id_b:
        return None

    # Bỏ qua nếu kết nối trực tiếp với nhau
    if are_elements_connected(elem_a, elem_b):
        return None

    # Broad-phase: BoundingBoxXYZ overlap
    bbox_a = None
    bbox_b = None
    try:
        bbox_a = elem_a.get_BoundingBox(None)
        bbox_b = elem_b.get_BoundingBox(None)
    except Exception:
        pass

    if bbox_a is None or bbox_b is None:
        return None

    tol = 1e-5
    min_x = max(bbox_a.Min.X, bbox_b.Min.X)
    max_x = min(bbox_a.Max.X, bbox_b.Max.X)
    if (max_x - min_x) < tol:
        return None

    min_y = max(bbox_a.Min.Y, bbox_b.Min.Y)
    max_y = min(bbox_a.Max.Y, bbox_b.Max.Y)
    if (max_y - min_y) < tol:
        return None

    min_z = max(bbox_a.Min.Z, bbox_b.Min.Z)
    max_z = min(bbox_a.Max.Z, bbox_b.Max.Z)
    if (max_z - min_z) < tol:
        return None

    # Narrow-phase: Boolean Solid Intersection
    if solids_a is None:
        solids_a = get_element_solids(elem_a)
    if solids_b is None:
        solids_b = get_element_solids(elem_b)

    has_solids = (len(solids_a) > 0 and len(solids_b) > 0)
    is_hard_clash = False
    total_volume = 0.0
    clash_point_xyz = None

    if has_solids:
        max_vol = 0.0
        best_pt = None
        for sa in solids_a:
            for sb in solids_b:
                res = check_solid_intersection(sa, sb)
                if res.is_intersecting:
                    is_hard_clash = True
                    total_volume += res.volume
                    if res.volume > max_vol:
                        max_vol = res.volume
                        best_pt = res.centroid

        if is_hard_clash:
            clash_point_xyz = best_pt
        else:
            # Hai đối tượng có bounding box giao nhau nhưng hình học thực tế không chạm nhau
            return None
    else:
        # Fallback: Phần tử không tạo ra Solid 3D (ví dụ family rỗng/chỉ có 2D symbol)
        is_hard_clash = False
        total_volume = (max_x - min_x) * (max_y - min_y) * (max_z - min_z)
        clash_point_xyz = (
            (min_x + max_x) * 0.5,
            (min_y + max_y) * 0.5,
            (min_z + max_z) * 0.5
        )

    if clash_point_xyz is not None:
        if isinstance(clash_point_xyz, (tuple, list)):
            clash_pt_tuple = (float(clash_point_xyz[0]), float(clash_point_xyz[1]), float(clash_point_xyz[2]))
        elif hasattr(clash_point_xyz, "X"):
            clash_pt_tuple = (float(clash_point_xyz.X), float(clash_point_xyz.Y), float(clash_point_xyz.Z))
        else:
            clash_pt_tuple = ((min_x + max_x) * 0.5, (min_y + max_y) * 0.5, (min_z + max_z) * 0.5)
    else:
        clash_pt_tuple = ((min_x + max_x) * 0.5, (min_y + max_y) * 0.5, (min_z + max_z) * 0.5)

    overlap_bbox = {
        'min': (round(min_x, 4), round(min_y, 4), round(min_z, 4)),
        'max': (round(max_x, 4), round(max_y, 4), round(max_z, 4))
    }

    discipline = get_discipline_pair(elem_a, elem_b)

    return ClashItem(
        clash_id="",
        elem_a_id=id_a,
        elem_b_id=id_b,
        elem_a_cat=get_element_category_name(elem_a),
        elem_b_cat=get_element_category_name(elem_b),
        elem_a_name=get_element_name(elem_a),
        elem_b_name=get_element_name(elem_b),
        elem_a_system=get_element_system_name(elem_a),
        elem_b_system=get_element_system_name(elem_b),
        elem_a_size=get_element_size_str(elem_a),
        elem_b_size=get_element_size_str(elem_b),
        elem_a_level=get_element_level_name(elem_a),
        elem_b_level=get_element_level_name(elem_b),
        clash_point=clash_pt_tuple,
        intersection_volume=total_volume,
        is_hard_clash=is_hard_clash,
        bounding_box=overlap_bbox,
        discipline_pair=discipline
    )


class _SpatialItem(object):
    """Cấu trúc dữ liệu nhẹ phục vụ thuật toán phân tách không gian Sweep & Prune."""
    __slots__ = ('elem', 'id_val', 'is_mep', 'is_struct', 'min_x', 'min_y', 'min_z', 'max_x', 'max_y', 'max_z')

    def __init__(self, elem, id_val, is_mep, is_struct, min_x, min_y, min_z, max_x, max_y, max_z):
        self.elem = elem
        self.id_val = id_val
        self.is_mep = is_mep
        self.is_struct = is_struct
        self.min_x = min_x
        self.min_y = min_y
        self.min_z = min_z
        self.max_x = max_x
        self.max_y = max_y
        self.max_z = max_z


def find_clashes(
    doc,
    scope="VIEW",
    selected_ids=None,
    check_mep_vs_mep=True,
    check_mep_vs_struct=True,
    progress_callback=None
):
    """
    Hàm entry point quét va chạm tổng thể.
    Áp dụng thuật toán Sweep and Prune (AABB Broad-phase spatial indexing)
    để loại bỏ O(N^2), đảm bảo xử lý mượt mà trên mô hình lớn không gây treo Revit.

    Tham số:
    - doc: Revit Document
    - scope: "VIEW" (view hiện hành), "ALL" (toàn bộ mô hình), "SELECTION" (đang chọn)
    - selected_ids: Danh sách ID phần tử được chọn (tuỳ chọn)
    - check_mep_vs_mep: Quét giữa các hệ MEP với nhau (True/False)
    - check_mep_vs_struct: Quét giữa hệ MEP và Kết cấu/Kiến trúc (True/False)
    - progress_callback: Hàm callback nhận (percent: int, message: str)

    Trả về:
    - List các đối tượng ClashItem
    """
    def _notify(pct, msg):
        if progress_callback is not None and callable(progress_callback):
            try:
                progress_callback(pct, msg)
            except Exception:
                pass

    if doc is None or DB is None:
        _notify(100, "Tài liệu Revit rỗng hoặc môi trường chưa khởi tạo.")
        return []

    _notify(5, "Đang thu thập các phần tử trong mô hình...")

    view = None
    scope_upper = str(scope or "VIEW").upper()
    if scope_upper == "VIEW":
        try:
            view = doc.ActiveView
        except Exception:
            view = None

    elements = collect_elements(
        doc,
        view=view,
        selected_ids=selected_ids,
        include_mep=True,
        include_structural=check_mep_vs_struct
    )

    if not elements:
        _notify(100, "Không tìm thấy phần tử nào phù hợp để kiểm tra va chạm.")
        return []

    _notify(15, "Đang khởi tạo cấu trúc không gian và tính toán BoundingBox...")

    items = []
    for elem in elements:
        try:
            eid_val = get_id_val(elem)
            mep_flag = is_mep_element(elem)
            struct_flag = is_structural_element(elem)
            if not mep_flag and not struct_flag:
                continue

            bbox = elem.get_BoundingBox(view) if view is not None else None
            if bbox is None:
                bbox = elem.get_BoundingBox(None)
            if bbox is None:
                continue

            items.append(_SpatialItem(
                elem,
                eid_val,
                mep_flag,
                struct_flag,
                bbox.Min.X,
                bbox.Min.Y,
                bbox.Min.Z,
                bbox.Max.X,
                bbox.Max.Y,
                bbox.Max.Z
            ))
        except Exception:
            continue

    if len(items) < 2:
        _notify(100, "Không đủ số lượng phần tử để so sánh va chạm.")
        return []

    # Sắp xếp các phần tử theo toạ độ Min X để duyệt Sweep & Prune
    items.sort(key=lambda it: it.min_x)

    _notify(25, "Đang quét không gian nhanh (Broad-phase AABB Culling)...")

    tol = 1e-5
    candidate_pairs = []
    num_items = len(items)

    for i in range_fn(num_items):
        item_i = items[i]
        for j in range_fn(i + 1, num_items):
            item_j = items[j]

            # Khi Min X của đối tượng sau lớn hơn Max X của đối tượng trước, dừng duyệt các đối tượng còn lại
            if item_j.min_x > item_i.max_x + tol:
                break

            # Kiểm tra khoảng giao nhau trên trục Y
            if item_j.min_y > item_i.max_y - tol or item_j.max_y < item_i.min_y + tol:
                continue

            # Kiểm tra khoảng giao nhau trên trục Z
            if item_j.min_z > item_i.max_z - tol or item_j.max_z < item_i.min_z + tol:
                continue

            # Lọc phân hệ va chạm theo tuỳ chọn
            is_mep_i = item_i.is_mep
            is_mep_j = item_j.is_mep
            is_str_i = item_i.is_struct
            is_str_j = item_j.is_struct

            if is_mep_i and is_mep_j:
                if not check_mep_vs_mep:
                    continue
            elif (is_mep_i and is_str_j) or (is_str_i and is_mep_j):
                if not check_mep_vs_struct:
                    continue
            else:
                # Bỏ qua Kết cấu vs Kết cấu
                continue

            candidate_pairs.append((item_i.elem, item_j.elem))

    total_candidates = len(candidate_pairs)
    if total_candidates == 0:
        _notify(100, "Không phát hiện cặp đối tượng nào giao nhau sơ bộ.")
        return []

    _notify(35, "Tìm thấy {} cặp khả nghi. Bắt đầu phân tích hình học chi tiết...".format(total_candidates))

    # Narrow-phase: Phân tích Boolean Solid với bộ nhớ đệm hình học
    solids_cache = {}
    clashes = []
    clash_idx = 1
    report_step = max(1, total_candidates // 20)

    for idx in range_fn(total_candidates):
        elem_a, elem_b = candidate_pairs[idx]

        if idx % report_step == 0:
            pct = 35 + int(60.0 * (idx + 1) / total_candidates)
            _notify(pct, "Đang phân tích hình học {}/{} (Phát hiện: {} va chạm)...".format(
                idx + 1, total_candidates, len(clashes)
            ))

        id_a = get_id_val(elem_a)
        id_b = get_id_val(elem_b)

        # Tránh trích xuất hình học nếu 2 đối tượng kết nối qua connector
        if are_elements_connected(elem_a, elem_b):
            continue

        if id_a not in solids_cache:
            solids_cache[id_a] = get_element_solids(elem_a)
        solids_a = solids_cache[id_a]

        if id_b not in solids_cache:
            solids_cache[id_b] = get_element_solids(elem_b)
        solids_b = solids_cache[id_b]

        clash = check_clash_pair(elem_a, elem_b, solids_a=solids_a, solids_b=solids_b)
        if clash is not None:
            clash.clash_id = "CLASH-{:04d}".format(clash_idx)
            clash_idx += 1
            clashes.append(clash)

    _notify(100, "Hoàn tất! Tổng cộng phát hiện {} điểm va chạm.".format(len(clashes)))
    return clashes
