# -*- coding: utf-8 -*-
__title__ = "Support (Hanger)"
__doc__ = "Bố trí ty treo, giá đỡ (Hanger/Support) tự động cho Ống nước (Pipe), Ống gió (Duct) và Máng cáp (Cable Tray) chuẩn BIM."
__author__ = "Pykhang"

import os
import math
import System
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe, PipeInsulation
from Autodesk.Revit.DB.Mechanical import Duct, DuctInsulation
from Autodesk.Revit.DB.Electrical import CableTray
from unit_converter import mm_to_feet, feet_to_mm
import settings_manager
import mep_quantity_setup
import support_family_library
import ree_support
import support_distribution

logger = script.get_logger()
uidoc = revit.uidoc
doc = revit.doc

XAML_FILE = os.path.join(os.path.dirname(__file__), "Support.xaml")


class WarningSwallower(DB.IFailuresPreprocessor):
    """Chặn popup warning modal theo LESSONS.md 1.5."""
    def PreprocessFailures(self, failuresAccessor):
        failuresAccessor.DeleteAllWarnings()
        return DB.FailureProcessingResult.Continue


class MepCurveFilter(UI.Selection.ISelectionFilter):
    """Cho phép chọn Pipe, Duct và CableTray."""
    def AllowElement(self, elem):
        return isinstance(elem, (Pipe, Duct, CableTray))

    def AllowReference(self, reference, position):
        return True


def get_element_name(elem):
    try:
        if hasattr(elem, "Family") and elem.Family:
            return "{} : {}".format(elem.Family.Name, DB.Element.Name.__get__(elem))
    except Exception:
        pass
    try:
        return DB.Element.Name.__get__(elem)
    except Exception:
        pass
    return "ID: {}".format(elem.Id.Value if hasattr(elem.Id, "Value") else elem.Id.IntegerValue)


def collect_support_symbols(role=None):
    return [(get_element_name(s), s) for s in support_family_library.collect_symbols(doc, role)]


def collect_structural_links():
    """Lấy danh sách các file Revit Link Kết cấu đang loaded trong dự án (Hybrid Target)."""
    col = DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance)
    links = []
    for link in col:
        try:
            l_type = doc.GetElement(link.GetTypeId())
            if l_type and hasattr(l_type, "GetLinkedFileStatus"):
                if l_type.GetLinkedFileStatus() != DB.LinkedFileStatus.Loaded:
                    continue
            name = link.Name
            links.append((name, link.Id))
        except Exception:
            pass
    links.sort(key=lambda x: x[0])
    return links


def get_3d_view_for_raycast():
    """Tìm 3D View phù hợp để bắn tia Ray (ReferenceIntersector)."""
    col = DB.FilteredElementCollector(doc).OfClass(DB.View3D)
    for v in col:
        if not v.IsTemplate and not v.IsPerspective:
            return v
    return None


def find_support_point_above(pt, view_3d, target_link_id=None):
    """
    Bắn tia Ray thẳng đứng (+Z) tìm đáy sàn/dầm kết cấu bên trên.
    Nếu target_link_id được chỉ định:
      Tia Raycast sẽ tự động XUYÊN THẤU qua trần thạch cao kiến trúc (Ceilings)
      và bắt chính xác vào đáy Sàn / Dầm của file Link Kết Cấu đó!
    """
    if not view_3d:
        return None, None

    try:
        cats = [
            DB.BuiltInCategory.OST_Floors,
            DB.BuiltInCategory.OST_StructuralFraming,
            DB.BuiltInCategory.OST_Roofs,
        ]
        cat_filter = DB.ElementMulticategoryFilter(System.Array[DB.BuiltInCategory](cats))
        intersector = DB.ReferenceIntersector(cat_filter, DB.FindReferenceTarget.Element, view_3d)
        intersector.FindReferencesInRevitLinks = True

        ray_dir = DB.XYZ(0, 0, 1)

        # Chế độ đích danh file Link Kết cấu: tuyệt đối không tự nhảy sang link/host khác
        if target_link_id and target_link_id != DB.ElementId.InvalidElementId:
            hits = intersector.Find(pt, ray_dir)
            matched_hits = []
            for ctx in hits:
                ref = ctx.GetReference()
                dist_ft = ctx.Proximity
                if ref and ref.ElementId == target_link_id and dist_ft > 0:
                    matched_hits.append((dist_ft, ref.GlobalPoint))
            if matched_hits:
                matched_hits.sort(key=lambda item: item[0])
                best_dist, best_pt = matched_hits[0]
                return best_pt, best_dist
            return None, None
        else:
            # Chế độ tự động: chỉ lấy kết cấu gần nhất (không gồm trần)
            nearest = intersector.FindNearest(pt, ray_dir)
            if nearest and nearest.Proximity > 0:
                ref = nearest.GetReference()
                return ref.GlobalPoint, nearest.Proximity
    except Exception as ex:
        logger.warn("Raycast warning: {}".format(ex))
    finally:
        if "intersector" in locals() and intersector is not None and hasattr(intersector, "Dispose"):
            try:
                intersector.Dispose()
            except Exception:
                pass

    return None, None


def is_plastic_pipe(pipe):
    """Nhận diện ống nhựa (uPVC, PPR, HDPE, PVC) để áp dụng ma trận bước treo riêng."""
    keywords = ["upvc", "ppr", "hdpe", "pvc", "nhua", "nhựa", "plastic", "c-pvc", "cpvc"]
    try:
        if pipe.PipeType:
            pt_name = pipe.PipeType.Name.lower()
            if any(k in pt_name for k in keywords):
                return True
    except Exception:
        pass
    try:
        p_mat = pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPE_MATERIAL_TYPE_PARAM)
        if p_mat and p_mat.AsValueString():
            mat_name = p_mat.AsValueString().lower()
            if any(k in mat_name for k in keywords):
                return True
    except Exception:
        pass
    try:
        p_sn = pipe.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_NAME_PARAM)
        if p_sn and p_sn.AsString():
            sys_name = p_sn.AsString().lower()
            if any(k in sys_name for k in ["thoat", "thoát", "san", "soil", "waste", "drain"]):
                return True
    except Exception:
        pass
    return False


def get_pipe_dn_mm(pipe):
    try:
        p_nom = pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
        if p_nom and p_nom.HasValue:
            return feet_to_mm(p_nom.AsDouble())
    except Exception:
        pass
    return 50.0


def get_duct_max_dim_mm(duct):
    try:
        p_w = duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
        p_h = duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
        w_mm = feet_to_mm(p_w.AsDouble()) if p_w and p_w.HasValue else 0.0
        h_mm = feet_to_mm(p_h.AsDouble()) if p_h and p_h.HasValue else 0.0
        if w_mm > 0 or h_mm > 0:
            return max(w_mm, h_mm)
        p_d = duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
        if p_d and p_d.HasValue:
            return feet_to_mm(p_d.AsDouble())
    except Exception:
        pass
    return 300.0


def set_hanger_rod_size(hanger, rod_size_str):
    """Gán giá trị đường kính ty ren (M8, M10, M12, M16) vào family instance."""
    if not rod_size_str:
        return
    rod_param_names = [
        "Cỡ ty", "Cỡ ty ren", "Rod Size", "RodSize", "Đường kính ty",
        "Rod Diameter", "Ty ren", "D_Ty", "Ty_Size", "Bolt Size", "M(ty)", "M"
    ]
    for rp in rod_param_names:
        p = hanger.LookupParameter(rp)
        if p and not p.IsReadOnly:
            try:
                if p.StorageType == DB.StorageType.String:
                    p.Set(str(rod_size_str))
                    return
                elif p.StorageType == DB.StorageType.Double:
                    clean_num = "".join([c for c in str(rod_size_str) if c.isdigit() or c == "."])
                    if clean_num:
                        dia_mm = float(clean_num)
                        p.Set(mm_to_feet(dia_mm))
                        return
            except Exception:
                pass


class SupportWindow(forms.WPFWindow):
    def __init__(self, support_symbols_by_role, structural_links, mep_cfg):
        forms.WPFWindow.__init__(self, XAML_FILE)
        try:
            import pk_styles
            pk_styles.apply(self)
        except Exception:
            pass
        qs = mep_cfg.get("quantity_setup", {})
        duct_setup = qs.get("duct", {}) if isinstance(qs, dict) else {}
        self.FindName("chkDuctFamilyMatrix").IsChecked = mep_quantity_setup.has_support_family_mapping(duct_setup)
        self.support_symbols_by_role = support_symbols_by_role
        self.structural_links = structural_links
        self.mep_cfg = mep_cfg

        self.header_bar = self.FindName("HeaderBar")
        self.btn_close = self.FindName("btnClose")
        self.btn_ok = self.FindName("btnOk")
        self.btn_cancel = self.FindName("btnCancel")

        self.rb_auto = self.FindName("rbAutoDistribute")
        self.rb_manual = self.FindName("rbManualPick")
        self.cb_category = self.FindName("cbTargetCategory")

        self.cb_pipe_hanger = self.FindName("cbPipeHangerSymbol")
        self.cb_duct_hanger = self.FindName("cbDuctHangerSymbol")
        self.cb_round_duct_hanger = self.FindName("cbRoundDuctHangerSymbol")
        self.cb_tray_hanger = self.FindName("cbTrayHangerSymbol")
        self.cb_structural_link = self.FindName("cbStructuralLink")

        self.chk_raycast = self.FindName("chkRaycastFloor")
        self.chk_fit_insulation = self.FindName("chkFitInsulation")
        self.chk_perpendicular = self.FindName("chkAlignPerpendicular")
        self.chk_ignore_vertical = self.FindName("chkIgnoreVertical")
        self.chk_min_pipe_length = self.FindName("chkMinPipeLength")

        # Populate Combos
        role_symbol_combos = [
            ('pipe', self.cb_pipe_hanger),
            ('duct', self.cb_duct_hanger),
            ('round_duct', self.cb_round_duct_hanger),
            ('tray', self.cb_tray_hanger),
        ]
        for role, combo in role_symbol_combos:
            if not combo:
                continue
            combo.Items.Add("<Tự động theo cấu hình MEP Config>")
            for name, _s in self.support_symbols_by_role.get(role, []):
                combo.Items.Add(name)
            combo.SelectedIndex = 0

        # Auto select defaults from mep_cfg or smart keyword match
        self._select_smart(self.cb_pipe_hanger, self.mep_cfg.get("default_hanger", ""), ["pipe hanger", "cùm", "ty treo"])
        self._select_smart(self.cb_duct_hanger, self.mep_cfg.get("duct_hanger", ""), ["duct hanger", "unitrust", "trapeze"])
        self._select_smart(self.cb_round_duct_hanger, self.mep_cfg.get("round_duct_hanger", ""), ["round duct", "ring", "cùm tròn"])
        self._select_smart(self.cb_tray_hanger, self.mep_cfg.get("tray_hanger", ""), ["cable tray", "unitrust", "quang treo"])

        # Populate Structural Links
        if self.cb_structural_link:
            self.cb_structural_link.Items.Add("<Tự động dò tìm (Tất cả Link & Sàn hiện hành)>")
            for name, _id in self.structural_links:
                self.cb_structural_link.Items.Add(name)
            self.cb_structural_link.SelectedIndex = 0

            # Tự động ưu tiên chọn link có chữ "str", "struct", "ket cau", "kết cấu" nếu có
            for i, (name, _id) in enumerate(self.structural_links):
                low = name.lower()
                if any(k in low for k in ["str", "struct", "ket cau", "kết cấu", "kc"]):
                    self.cb_structural_link.SelectedIndex = i + 1
                    break

        # Checkbox states from MEP Config & saved UI state
        ui_state = settings_manager.load_settings("Support", {
            "mode_manual": False,
            "category_idx": 0,
            "pipe_hanger": "",
            "duct_hanger": "",
            "round_duct_hanger": "",
            "tray_hanger": "",
            "structural_link": "",
            "raycast_floor": bool(self.mep_cfg.get("raycast_floor", True)),
            "fit_insulation": bool(self.mep_cfg.get("fit_insulation", True)),
            "align_perpendicular": True,
            "ignore_vertical": bool(self.mep_cfg.get("ignore_vertical", True)),
            "check_min_len": True
        })

        if bool(ui_state.get("mode_manual", False)):
            if self.rb_manual:
                self.rb_manual.IsChecked = True
        else:
            if self.rb_auto:
                self.rb_auto.IsChecked = True

        if self.cb_category and 0 <= int(ui_state.get("category_idx", 0)) < self.cb_category.Items.Count:
            self.cb_category.SelectedIndex = int(ui_state.get("category_idx", 0))

        # Ưu tiên lựa chọn lần trước trên hộp thoại Support nếu có
        for combo, key in [
            (self.cb_pipe_hanger, "pipe_hanger"),
            (self.cb_duct_hanger, "duct_hanger"),
            (self.cb_round_duct_hanger, "round_duct_hanger"),
            (self.cb_tray_hanger, "tray_hanger"),
            (self.cb_structural_link, "structural_link")
        ]:
            saved_val = str(ui_state.get(key, "") or "").strip()
            if combo and saved_val:
                for i, item in enumerate(combo.Items):
                    if str(item) == saved_val:
                        combo.SelectedIndex = i
                        break

        self.chk_raycast.IsChecked = bool(ui_state.get("raycast_floor", True))
        self.chk_fit_insulation.IsChecked = bool(ui_state.get("fit_insulation", True))
        if self.chk_perpendicular:
            self.chk_perpendicular.IsChecked = bool(ui_state.get("align_perpendicular", True))
        self.chk_ignore_vertical.IsChecked = bool(ui_state.get("ignore_vertical", True))
        self.chk_min_pipe_length.IsChecked = bool(ui_state.get("check_min_len", True))

        # Events
        if self.header_bar:
            self.header_bar.MouseLeftButtonDown += self.on_drag_window
        if self.btn_close:
            self.btn_close.Click += self.on_cancel
        self.btn_ok.Click += self.on_ok
        self.btn_cancel.Click += self.on_cancel
        self.FindName('btnRepairRee').Click += self.on_repair
        self.KeyDown += self.on_key_down

        self.is_confirmed = False
        self.repair_requested = False

    def _select_smart(self, combo, target_name, keywords):
        if not combo:
            return
        if target_name and str(target_name).strip():
            for i, item in enumerate(combo.Items):
                if str(item) == str(target_name):
                    combo.SelectedIndex = i
                    return
        for i, item in enumerate(combo.Items):
            txt = str(item).lower()
            if any(k in txt for k in keywords):
                combo.SelectedIndex = i
                return

    def on_drag_window(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def on_key_down(self, sender, args):
        try:
            from System.Windows.Input import Key
            if args.Key == Key.Escape:
                self.on_cancel(sender, args)
            elif args.Key == Key.Return or args.Key == Key.Enter:
                self.on_ok(sender, args)
        except Exception:
            pass

    def on_cancel(self, sender, args):
        self.is_confirmed = False
        self.Close()

    def on_ok(self, sender, args):
        settings_manager.save_settings("Support", {
            "mode_manual": bool(self.rb_manual and self.rb_manual.IsChecked),
            "category_idx": int(self.cb_category.SelectedIndex) if self.cb_category else 0,
            "pipe_hanger": str(self.cb_pipe_hanger.SelectedItem or "") if self.cb_pipe_hanger else "",
            "duct_hanger": str(self.cb_duct_hanger.SelectedItem or "") if self.cb_duct_hanger else "",
            "round_duct_hanger": str(self.cb_round_duct_hanger.SelectedItem or "") if self.cb_round_duct_hanger else "",
            "tray_hanger": str(self.cb_tray_hanger.SelectedItem or "") if self.cb_tray_hanger else "",
            "structural_link": str(self.cb_structural_link.SelectedItem or "") if self.cb_structural_link else "",
            "raycast_floor": bool(self.chk_raycast and self.chk_raycast.IsChecked),
            "fit_insulation": bool(self.chk_fit_insulation and self.chk_fit_insulation.IsChecked),
            "align_perpendicular": bool(self.chk_perpendicular and self.chk_perpendicular.IsChecked),
            "ignore_vertical": bool(self.chk_ignore_vertical and self.chk_ignore_vertical.IsChecked),
            "check_min_len": bool(self.chk_min_pipe_length and self.chk_min_pipe_length.IsChecked)
        })
        self.is_confirmed = True
        self.Close()

    def on_repair(self, sender, args):
        self.repair_requested = True
        self.is_confirmed = True
        self.Close()


def set_support_dimension(parameter, value_ft):
    """Length/DuctSize dùng feet; chỉ tham số Number mới nhận số mm."""
    if parameter is None or parameter.IsReadOnly or parameter.StorageType != DB.StorageType.Double:
        return False
    spec = parameter.Definition.GetDataType()
    if spec.Equals(DB.SpecTypeId.Number):
        parameter.Set(feet_to_mm(value_ft))
    elif any(unit.Equals(DB.UnitTypeId.Millimeters) for unit in DB.UnitUtils.GetValidUnits(spec)):
        parameter.Set(value_ft)
    else:
        return False
    return True


def place_support_instance(elem, center_pt, symbol, view_3d, options, mep_cfg, rod_size=""):
    """REE V failures roll back the entire instance, including geometry checks."""
    if not ree_support.is_v(symbol):
        return _create_support_instance(elem, center_pt, symbol, view_3d, options, mep_cfg, rod_size)
    sub = DB.SubTransaction(doc)
    sub.Start()
    try:
        result = _create_support_instance(elem, center_pt, symbol, view_3d, options, mep_cfg, rod_size)
        if not result:
            raise ValueError('Không tạo được giá REE V.')
        if sub.Commit() != DB.TransactionStatus.Committed:
            raise ValueError('Không commit được giá REE V.')
        return True
    except Exception as ex:
        if sub.GetStatus() == DB.TransactionStatus.Started:
            sub.RollBack()
        message = '{}: {}'.format(elem.Id.Value, ex)
        options.setdefault('_placement_errors', []).append(message)
        logger.warn(message)
        return False


def _create_support_instance(elem, center_pt, symbol, view_3d, options, mep_cfg, rod_size=""):
    """
    Đặt giá đỡ (Hanger/Support) cho đối tượng MEPCurve (Pipe, Duct, CableTray).
    Đảm bảo:
    - Góc quay VUÔNG GÓC 100% với trục đối tượng (Universal Dynamic Algorithm).
    - Cao độ đặt chính xác (tâm với Pipe & Round Duct, đáy với Rectangular Duct & CableTray).
    - Nới kích thước thanh đỡ theo chiều rộng đối tượng (+ bảo ôn nếu có).
    - Gán cỡ ty ren M8/M10/M12/M16.
    - LESSONS.md 1.1: KHÔNG truyền Level khi pt là World XYZ!
    """
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()

    curve = elem.Location.Curve
    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    v = (p1 - p0).Normalize()

    pt_placement = center_pt
    elem_width_ft = 0.0
    elem_height_ft = 0.0
    is_pipe = isinstance(elem, Pipe)
    is_duct = isinstance(elem, Duct)
    is_tray = isinstance(elem, CableTray)
    # Adapter cho Family thực tế đã kiểm chứng trong Project1: gốc tại tâm ống.
    dsc_centered = is_duct and symbol.Family.Name == "DSC_SUP_Duct Hanger (REC)"
    ree_v = ree_support.is_v(symbol)
    ree_rule = None
    if ree_v:
        if not is_duct:
            raise ValueError('Family REE V chỉ dùng cho ống gió chữ nhật.')
        width = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
        if width is None or not width.HasValue or width.AsDouble() <= 0:
            raise ValueError('REE V cần ống gió chữ nhật có chiều rộng hợp lệ.')
        ree_rule = ree_support.matrix_rule(mep_cfg, feet_to_mm(width.AsDouble()))
        if ree_rule['reference']['symbol_unique_id'] != symbol.UniqueId:
            raise ValueError('Family/Type REE V phải khớp dòng ma trận theo chiều rộng ống.')

    if is_pipe:
        pt_placement = center_pt
        p_od = elem.get_Parameter(DB.BuiltInParameter.RBS_PIPE_OUTER_DIAMETER)
        elem_width_ft = p_od.AsDouble() if p_od else mm_to_feet(60)
        
        if options.get("fit_insulation", True):
            ins_ids = PipeInsulation.GetInsulationIds(doc, elem.Id)
            if ins_ids:
                ins_elem = doc.GetElement(ins_ids[0])
                if ins_elem:
                    p_th = ins_elem.get_Parameter(DB.BuiltInParameter.RBS_PIPE_INSULATION_THICKNESS)
                    if p_th:
                        elem_width_ft += 2.0 * p_th.AsDouble()

    elif is_duct:
        # Duct: Ống chữ nhật đặt tại đáy ống; Ống tròn đặt tại tâm
        p_w = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
        p_h = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
        p_d = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)

        if p_h and p_h.HasValue and p_h.AsDouble() > 0:
            elem_width_ft = p_w.AsDouble() if p_w and p_w.HasValue else mm_to_feet(300)
            elem_height_ft = p_h.AsDouble()
            pt_placement = center_pt if dsc_centered else DB.XYZ(center_pt.X, center_pt.Y, center_pt.Z - elem_height_ft / 2.0)
        elif p_d and p_d.HasValue and p_d.AsDouble() > 0:
            elem_width_ft = p_d.AsDouble()
            elem_height_ft = p_d.AsDouble()
            pt_placement = center_pt
        else:
            elem_width_ft = mm_to_feet(300)
            pt_placement = center_pt

        if options.get("fit_insulation", True):
            ins_ids = DuctInsulation.GetInsulationIds(doc, elem.Id)
            if ins_ids:
                ins_elem = doc.GetElement(ins_ids[0])
                if ins_elem:
                    # DuctInsulation.Thickness trả về feet trong Revit 2025.
                    elem_width_ft += 2.0 * ins_elem.Thickness
                    if dsc_centered:
                        elem_height_ft += 2.0 * ins_elem.Thickness
                    if ree_v:
                        pt_placement = DB.XYZ(pt_placement.X, pt_placement.Y, pt_placement.Z-ins_elem.Thickness)

    elif is_tray:
        # CableTray: đặt tại đáy máng cáp
        elem_width_ft = elem.Width if hasattr(elem, "Width") else mm_to_feet(300)
        elem_height_ft = elem.Height if hasattr(elem, "Height") else mm_to_feet(100)
        pt_placement = DB.XYZ(center_pt.X, center_pt.Y, center_pt.Z - elem_height_ft / 2.0)

    # 1. Đặt FamilyInstance (LESSONS.md 1.1: KHÔNG truyền Level!)
    hanger = doc.Create.NewFamilyInstance(pt_placement, symbol, DB.Structure.StructuralType.NonStructural)
    if not hanger:
        return False

    doc.Regenerate()

    # 2. Xoay Hanger VUÔNG GÓC 100% với trục đối tượng
    if options.get("align_perpendicular", True):
        try:
            bb0 = hanger.get_BoundingBox(None)
            dx0 = (bb0.Max.X - bb0.Min.X) if bb0 else 1.0
            dy0 = (bb0.Max.Y - bb0.Min.Y) if bb0 else 0.1

            alpha = math.atan2(v.Y, v.X)
            if dx0 >= dy0:
                rot_angle = alpha + (math.pi / 2.0)
            else:
                rot_angle = alpha

            if abs(rot_angle) > 1e-4:
                z_axis = DB.Line.CreateBound(pt_placement, pt_placement + DB.XYZ(0, 0, 1))
                DB.ElementTransformUtils.RotateElement(doc, hanger.Id, z_axis, rot_angle)
        except Exception as ex:
            logger.warn("Rotate hanger warning: {}".format(ex))

    # 3. Gán kích thước chiều rộng / chiều cao
    clearance_ft = mm_to_feet(options.get("clearance_width_mm", 100.0))
    required_length_ft = elem_width_ft + clearance_ft

    # The REE U/V families use Chiều rộng/Chiều cao for their steel section.
    # Only stretch parameters verified as support span; never resize a section
    # just because the routed element has a similar width.
    span_param_names = [] if ree_v else ["Length", "Lenght U"]
    for wp in span_param_names:
        p = hanger.LookupParameter(wp)
        if p and not p.IsReadOnly and p.StorageType == DB.StorageType.Double:
            try:
                if set_support_dimension(p, required_length_ft):
                    break
            except Exception:
                pass

    # Configure only verified size contracts. DN on the Omega and SKI
    # families is nominal diameter; it must not be populated from insulated OD.
    dn_mm = get_pipe_dn_mm(elem) if is_pipe else feet_to_mm(elem_width_ft)
    dn_param = hanger.LookupParameter("DN")
    if dn_param and not dn_param.IsReadOnly and dn_param.StorageType == DB.StorageType.Double:
        try:
            set_support_dimension(dn_param, mm_to_feet(dn_mm))
        except Exception:
            pass

    # Diameter-driven families use the routed outside diameter (including
    # insulation, where enabled) rather than an unqualified section width.
    diam_param_names = [
        "PipeOutsideDiameter", "ElementDiameter", "Diameter",
        "Đường kính ống", "D_Ống", "Pipe_OD", "Pipe Diameter"
    ]
    for dp in diam_param_names:
        p = hanger.LookupParameter(dp)
        if p and not p.IsReadOnly and p.StorageType == DB.StorageType.Double:
            try:
                p.Set(elem_width_ft)
                break
            except Exception:
                pass

    p_bop = hanger.LookupParameter("đáy ống")
    if p_bop and not p_bop.IsReadOnly and p_bop.StorageType == DB.StorageType.Double:
        try:
            p_bop.Set(pt_placement.Z)
        except Exception:
            pass

    # Gán cỡ ty ren M8/M10/M12/M16
    if ree_v:
        ree_support.apply_dimensions(hanger, ree_rule, required_length_ft)
        doc.Regenerate()
        measured = ree_support.verify_geometry(hanger, v, ree_rule, required_length_ft)
        if abs(measured['top_z_mm']-feet_to_mm(pt_placement.Z)) > 0.1:
            raise ValueError('Thanh REE V không tiếp xúc đúng đáy ngoài ống/cách nhiệt.')
    elif rod_size:
        set_hanger_rod_size(hanger, rod_size)

    # 4. Bắn tia Ray dò sàn/dầm bên trên (hỗ trợ Hybrid Target Structural Link)
    if options.get("raycast_floor", True) and view_3d:
        target_link_id = options.get("target_link_id", None)
        hit_pt, dist_ft = find_support_point_above(pt_placement, view_3d, target_link_id)
        if dist_ft and dist_ft > 0:
            rod_param_names = [
                "Nhập KC tâm ống tới trần", "PipeCenterToFloor", "ElementCenterToFloor",
                "Rod Length", "Chiều dài ty treo", "H_Ty", "RodLength", "Elevation from Floor", "DSC_DistanceToFloor"
            ]
            for rp in rod_param_names:
                p = hanger.LookupParameter(rp)
                if p and not p.IsReadOnly and p.StorageType == DB.StorageType.Double:
                    try:
                        if set_support_dimension(p, dist_ft):
                            break
                    except Exception:
                        pass

            p_slab = hanger.LookupParameter("chiều cao sàn")
            if p_slab and not p_slab.IsReadOnly and p_slab.StorageType == DB.StorageType.Double:
                try:
                    p_slab.Set(hit_pt.Z)
                except Exception:
                    pass

    return True


def duct_matrix_symbol(elem, fallback, options, mep_cfg):
    """Đọc Family người dùng chọn theo CHIỀU RỘNG; không thay bằng Family đoán tên."""
    qs = mep_cfg.get("quantity_setup", {})
    duct_setup = qs.get("duct", {}) if isinstance(qs, dict) else {}
    if not options.get("use_duct_family_matrix", mep_quantity_setup.has_support_family_mapping(duct_setup)):
        return fallback, None
    width_param = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
    if width_param is None or not width_param.HasValue or width_param.AsDouble() <= 0:
        return fallback, None  # Ống tròn giữ lựa chọn riêng hiện có.
    reference, error = mep_quantity_setup.select_support_family(duct_setup, feet_to_mm(width_param.AsDouble()))
    if error:
        return None, error
    try:
        symbol = doc.GetElement(reference["symbol_unique_id"])
    except Exception:
        symbol = None
    if symbol is None or not isinstance(symbol, DB.FamilySymbol):
        return None, "Family không còn trong model: {}".format(reference.get("display_name", ""))
    return symbol, None


def run_auto_distribute(elements, symbol_map, view_3d, options, mep_cfg):
    """Rải tự động giá đỡ theo quy chuẩn khoảng cách cho từng loại phần tử chuẩn BIM."""
    count = 0
    skipped_vertical = 0
    skipped_short = 0
    family_errors = []
    matrix_symbols = {}
    for elem in elements:
        if isinstance(elem, Duct):
            chosen, error = duct_matrix_symbol(elem, None, options, mep_cfg)
            matrix_symbols[elem.Id.Value] = (chosen, error)

    with revit.TransactionGroup("[PYKHANG] MEP Support Placement"):
        t = DB.Transaction(doc, "Auto Distribute Support Hangers")
        t_opt = t.GetFailureHandlingOptions()
        t_opt.SetFailuresPreprocessor(WarningSwallower())
        t.SetFailureHandlingOptions(t_opt)
        t.Start()

        try:
            min_pipe_len_mm = float(mep_cfg.get("min_pipe_length_mm", 400.0))
            min_pipe_len_ft = mm_to_feet(min_pipe_len_mm)

            for elem in elements:
                curve = elem.Location.Curve
                length_ft = curve.Length
                p0 = curve.GetEndPoint(0)
                p1 = curve.GetEndPoint(1)
                unit_v = (p1 - p0).Normalize()

                # 1. Kiểm tra ống trục đứng (Riser Pipe - dốc > 45°)
                if options.get("ignore_vertical", True) and abs(unit_v.Z) > 0.7071:
                    skipped_vertical += 1
                    continue

                # 2. Kiểm tra chiều dài tối thiểu
                if options.get("check_min_len", True) and length_ft < min_pipe_len_ft:
                    skipped_short += 1
                    continue

                symbol = None
                spacing_mm = 2000.0
                fitting_offset_mm = 300.0
                rod_size = ""
                matrix_spacing = False

                # A. ỐNG NƯỚC (PIPE)
                if isinstance(elem, Pipe):
                    symbol = symbol_map.get("pipe")
                    fitting_offset_mm = float(mep_cfg.get("fitting_offset_mm", 300.0))
                    dn_mm = get_pipe_dn_mm(elem)
                    plastic = is_plastic_pipe(elem)

                    # Phân biệt ma trận khoảng cách Thép vs Nhựa
                    if plastic:
                        if dn_mm <= 25: spacing_mm = float(mep_cfg.get("spacing_plastic_dn25", 1000.0))
                        elif dn_mm <= 50: spacing_mm = float(mep_cfg.get("spacing_plastic_dn50", 1200.0))
                        elif dn_mm <= 100: spacing_mm = float(mep_cfg.get("spacing_plastic_dn100", 1500.0))
                        elif dn_mm <= 150: spacing_mm = float(mep_cfg.get("spacing_plastic_dn150", 1800.0))
                        else: spacing_mm = float(mep_cfg.get("spacing_plastic_dn200", 2000.0))
                    else:
                        if dn_mm <= 25: spacing_mm = float(mep_cfg.get("spacing_dn25", 1500.0))
                        elif dn_mm <= 50: spacing_mm = float(mep_cfg.get("spacing_dn50", 2000.0))
                        elif dn_mm <= 100: spacing_mm = float(mep_cfg.get("spacing_dn100", 2500.0))
                        elif dn_mm <= 150: spacing_mm = float(mep_cfg.get("spacing_dn150", mep_cfg.get("spacing_dn125", 3000.0)))
                        else: spacing_mm = float(mep_cfg.get("spacing_dn200", 3500.0))

                    # Cỡ ty ren theo dải DN
                    if dn_mm <= 25: rod_size = str(mep_cfg.get("rod_dn25", "M8"))
                    elif dn_mm <= 50: rod_size = str(mep_cfg.get("rod_dn50", "M10"))
                    elif dn_mm <= 100: rod_size = str(mep_cfg.get("rod_dn100", "M10"))
                    elif dn_mm <= 150: rod_size = str(mep_cfg.get("rod_dn150", "M12"))
                    else: rod_size = str(mep_cfg.get("rod_dn200", "M16"))

                # B. ỐNG GIÓ (DUCT)
                elif isinstance(elem, Duct):
                    max_dim = get_duct_max_dim_mm(elem)
                    is_round = hasattr(elem, "Diameter") and elem.Diameter > 0
                    
                    if is_round and symbol_map.get("round_duct"):
                        symbol = symbol_map.get("round_duct")
                    else:
                        symbol = symbol_map.get("duct")

                    fitting_offset_mm = float(mep_cfg.get("duct_fitting_offset_mm", 300.0))

                    # Bước treo theo chuẩn SMACNA (<1000, 1000-1500, >1500)
                    if max_dim <= 1000:
                        spacing_mm = float(mep_cfg.get("duct_spacing_small_mm", mep_cfg.get("duct_spacing_mm", 2000.0)))
                        rod_size = str(mep_cfg.get("duct_rod_small", "M8"))
                    elif max_dim <= 1500:
                        spacing_mm = float(mep_cfg.get("duct_spacing_med_mm", 1500.0))
                        rod_size = str(mep_cfg.get("duct_rod_med", "M10"))
                    else:
                        spacing_mm = float(mep_cfg.get("duct_spacing_large_mm", 1200.0))
                        rod_size = str(mep_cfg.get("duct_rod_large", "M12"))

                # C. MÁNG CÁP (CABLE TRAY)
                elif isinstance(elem, CableTray):
                    symbol = symbol_map.get("tray")
                    spacing_mm = float(mep_cfg.get("tray_spacing_mm", 1500.0))
                    fitting_offset_mm = float(mep_cfg.get("tray_fitting_offset_mm", 300.0))
                    rod_size = str(mep_cfg.get("tray_rod", "M10"))

                if isinstance(elem, Duct):
                    chosen, error = matrix_symbols.get(elem.Id.Value, (None, None))
                    if error:
                        family_errors.append("{}: {}".format(elem.Id.Value, error))
                        continue
                    if chosen is not None:
                        symbol = chosen
                        qs = mep_cfg.get("quantity_setup", {})
                        duct_setup = qs.get("duct", {}) if isinstance(qs, dict) else {}
                        width_param = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
                        spacing_mm, error = mep_quantity_setup.select_support_spacing(
                            duct_setup, feet_to_mm(width_param.AsDouble()))
                        if error:
                            family_errors.append("{}: {}".format(elem.Id.Value, error))
                            continue
                        matrix_spacing = True

                if not symbol:
                    continue

                fitting_offset_ft = mm_to_feet(fitting_offset_mm)
                spacing_ft = mm_to_feet(spacing_mm)

                if matrix_spacing:
                    for distance in support_distribution.fixed_stations(length_ft, fitting_offset_ft, spacing_ft):
                        pt = p0 + (unit_v * distance)
                        if place_support_instance(elem, pt, symbol, view_3d, options, mep_cfg, rod_size):
                            count += 1
                    continue

                # Tuyến ống quá ngắn chỉ đặt 1 giá đỡ ở giữa
                if length_ft <= 2.0 * fitting_offset_ft:
                    mid_pt = curve.Evaluate(0.5, True)
                    if place_support_instance(elem, mid_pt, symbol, view_3d, options, mep_cfg, rod_size):
                        count += 1
                    continue

                # Rải đều theo bước treo quy chuẩn
                usable_length = length_ft - 2.0 * fitting_offset_ft
                num_spans = int(math.ceil(usable_length / spacing_ft))
                actual_step = usable_length / float(num_spans) if num_spans > 0 else usable_length

                for i in range(num_spans + 1):
                    dist_from_start = fitting_offset_ft + (i * actual_step)
                    pt = p0 + (unit_v * dist_from_start)
                    if place_support_instance(elem, pt, symbol, view_3d, options, mep_cfg, rod_size):
                        count += 1

            t.Commit()

            msg = (
                "KẾT QUẢ BỐ TRÍ GIÁ ĐỠ (CHUẨN BIM SPEC):\n"
                "=========================================\n"
                "• Đã bố trí thành công: {} giá đỡ (Hangers)\n"
                "• Trên tổng số: {} tuyến MEP\n"
                "• Bỏ qua ống trục đứng (Riser Pipe): {} tuyến\n"
                "• Bỏ qua ống ngắn (< {}mm): {} tuyến\n"
                "=========================================\n"
                "Đã cập nhật mô hình chuẩn xác!"
            ).format(count, len(elements), skipped_vertical, int(min_pipe_len_mm), skipped_short)

            family_errors.extend(options.get('_placement_errors', []))
            family_errors = sorted(set(family_errors))
            if family_errors:
                msg += "\nBỏ qua {} ống do cấu hình Family:\n{}".format(len(family_errors), "\n".join(family_errors[:10]))
            forms.alert(msg, title="Pykhang Support")
        except Exception as ex:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
            forms.alert("Lỗi khi bố trí giá đỡ: {}".format(ex), title="Pykhang Support", warn_icon=True)


def run_manual_pick(symbol_map, view_3d, options, mep_cfg):
    """Đặt từng giá treo tại vị trí click chuột (Manual Pick Point - CHC Mode)."""
    forms.alert(
        "Nhấp chọn các điểm trên Ống nước, Ống gió hoặc Máng cáp để đặt Giá đỡ.\nNhấn phím ESC để hoàn tất lệnh.",
        title="Pykhang Manual Place Support"
    )

    count = 0
    while True:
        try:
            ref = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.PointOnElement,
                "Chọn điểm trên Ống/Ống gió/Máng cáp (ESC để kết thúc):"
            )
            elem = doc.GetElement(ref.ElementId)
            if not isinstance(elem, (Pipe, Duct, CableTray)):
                continue

            symbol = None
            rod_size = ""
            if isinstance(elem, Pipe):
                symbol = symbol_map.get("pipe")
                dn_mm = get_pipe_dn_mm(elem)
                if dn_mm <= 25: rod_size = str(mep_cfg.get("rod_dn25", "M8"))
                elif dn_mm <= 50: rod_size = str(mep_cfg.get("rod_dn50", "M10"))
                elif dn_mm <= 100: rod_size = str(mep_cfg.get("rod_dn100", "M10"))
                elif dn_mm <= 150: rod_size = str(mep_cfg.get("rod_dn150", "M12"))
                else: rod_size = str(mep_cfg.get("rod_dn200", "M16"))
            elif isinstance(elem, Duct):
                is_round = hasattr(elem, "Diameter") and elem.Diameter > 0
                if is_round and symbol_map.get("round_duct"):
                    symbol = symbol_map.get("round_duct")
                else:
                    symbol = symbol_map.get("duct")
                max_dim = get_duct_max_dim_mm(elem)
                if max_dim <= 1000: rod_size = str(mep_cfg.get("duct_rod_small", "M8"))
                elif max_dim <= 1500: rod_size = str(mep_cfg.get("duct_rod_med", "M10"))
                else: rod_size = str(mep_cfg.get("duct_rod_large", "M12"))
            elif isinstance(elem, CableTray):
                symbol = symbol_map.get("tray")
                rod_size = str(mep_cfg.get("tray_rod", "M10"))

            if not symbol:
                forms.alert("Chưa chọn được Family Giá đỡ tương ứng cho đối tượng này.", title="Pykhang Support")
                continue

            if isinstance(elem, Duct):
                symbol, family_error = duct_matrix_symbol(elem, symbol, options, mep_cfg)
                if family_error:
                    forms.alert(family_error, title="Pykhang Support")
                    continue

            pt = ref.GlobalPoint
            curve = elem.Location.Curve
            proj = curve.Project(pt)
            center_pt = proj.XYZPoint if proj else pt

            t = DB.Transaction(doc, "Pykhang Manual Place Support")
            t_opt = t.GetFailureHandlingOptions()
            t_opt.SetFailuresPreprocessor(WarningSwallower())
            t.SetFailureHandlingOptions(t_opt)
            t.Start()

            if place_support_instance(elem, center_pt, symbol, view_3d, options, mep_cfg, rod_size):
                count += 1
                t.Commit()
            else:
                if t.HasStarted() and not t.HasEnded():
                    t.RollBack()
                if options.get('_placement_errors'):
                    forms.alert(options['_placement_errors'][-1], title='Pykhang REE V')

        except OperationCanceledException:
            break
        except Exception as ex:
            logger.warn("Manual pick exception: {}".format(ex))
            break

    if count > 0:
        forms.alert("Đã đặt hoàn tất {} giá đỡ!".format(count), title="Pykhang Support")


class ReeVSelectionFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, elem):
        return isinstance(elem, DB.FamilyInstance) and ree_support.is_v(elem.Symbol)

    def AllowReference(self, reference, position):
        return True


def run_repair_ree(options, mep_cfg):
    selected = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
    hangers = [e for e in selected if isinstance(e, DB.FamilyInstance) and ree_support.is_v(e.Symbol)]
    if not hangers:
        try:
            refs = uidoc.Selection.PickObjects(UI.Selection.ObjectType.Element, ReeVSelectionFilter(),
                'Chọn các giá REE V cần sửa theo ma trận rồi nhấn Finish.')
            hangers = [doc.GetElement(r.ElementId) for r in refs]
        except OperationCanceledException:
            return
    plans, errors = [], []
    ducts = list(DB.FilteredElementCollector(doc).OfClass(Duct))
    for hanger in {e.Id.Value: e for e in hangers}.values():
        try:
            plans.append(ree_support.repair_plan(doc, hanger, mep_cfg,
                options.get('fit_insulation', True), options.get('clearance_width_mm', 100), ducts))
        except Exception as ex:
            errors.append('{}: {}'.format(hanger.Id.Value, ex))
    if not plans:
        forms.alert('Không có giá nào sửa được.\n' + '\n'.join(errors[:15]), title='Pykhang REE V')
        return
    summary = ['Sửa {} giá REE V đang chọn, không tạo thêm giá:'.format(len(plans))]
    for plan in plans[:15]:
        rule = plan['rule']
        summary.append('{} → V{}×{}×{}, ty Ø{}, ống {}'.format(plan['instance_id'], rule['a_mm'],
            rule['b_mm'], rule['thickness_mm'], rule['rod_mm'], plan['host_id']))
    if len(plans) > 15:
        summary.append('... và {} giá khác.'.format(len(plans)-15))
    if errors:
        summary.append('{} giá không đủ điều kiện sẽ bỏ qua.'.format(len(errors)))
    summary.append('Tiếp tục sửa? Có thể Undo cả lượt.')
    if not forms.alert('\n'.join(summary), title='Xem trước sửa REE V', yes=True, no=True):
        return
    updated = 0
    with revit.TransactionGroup('[PYKHANG] Sửa REE V theo ma trận', doc=doc):
        transaction = DB.Transaction(doc, 'Cập nhật các giá REE V đã chọn')
        transaction.Start()
        try:
            handling = transaction.GetFailureHandlingOptions()
            handling.SetFailuresPreprocessor(WarningSwallower())
            transaction.SetFailureHandlingOptions(handling)
            for plan in plans:
                sub = DB.SubTransaction(doc)
                sub.Start()
                try:
                    ree_support.apply_repair(doc, plan)
                    if sub.Commit() != DB.TransactionStatus.Committed:
                        raise ValueError('Không commit được giá đã sửa.')
                    updated += 1
                except Exception as ex:
                    if sub.GetStatus() == DB.TransactionStatus.Started:
                        sub.RollBack()
                    errors.append('{}: {}'.format(plan['instance_id'], ex))
            if transaction.Commit() != DB.TransactionStatus.Committed:
                raise ValueError('Revit không commit được lượt sửa; không ghi nhận giá nào thành công.')
        except Exception:
            if transaction.GetStatus() == DB.TransactionStatus.Started:
                transaction.RollBack()
            raise
    message = 'Đã sửa {} giá REE V; bỏ qua {} giá.'.format(updated, len(errors))
    if errors:
        message += '\n' + '\n'.join(errors[:15])
    forms.alert(message, title='Pykhang REE V')


def main():
    if not doc or not uidoc:
        forms.alert("Vui lòng mở một dự án Revit trước khi chạy lệnh.", title="Pykhang Support")
        return

    library_result = support_family_library.ensure_loaded(doc)
    if library_result['errors']:
        forms.alert('Một số Family REE chưa nạp được:\n' + '\n'.join('{}: {}'.format(*e) for e in library_result['errors']), title='Pykhang — Thư viện REE')
    try:
        ree_support.upgrade_loaded_family(doc)
    except Exception as ex:
        forms.alert('Không bổ sung được tham số chiều dày REE V: {}'.format(ex), title='Pykhang Support')
        return
    roles = ('pipe', 'duct', 'round_duct', 'tray')
    support_symbols_by_role = {role: collect_support_symbols(role) for role in roles}
    if not any(support_symbols_by_role.values()):
        forms.alert(
            "Không có Family mang tên REE trong dự án.\n"
            "Kiểm tra thư viện Support.pushbutton/family và các lỗi nạp Family.",
            title="Pykhang Support",
            warn_icon=True
        )
        return

    structural_links = collect_structural_links()
    mep_cfg = settings_manager.load_settings("MepConfig", {})

    win = SupportWindow(support_symbols_by_role, structural_links, mep_cfg)
    win.ShowDialog()

    if not win.is_confirmed:
        return

    # Giải quyết symbol cho từng hệ thống
    def _resolve_symbol(role, combo, cfg_key, keywords):
        candidates = win.support_symbols_by_role.get(role, [])
        if combo and combo.SelectedIndex > 0:
            index = combo.SelectedIndex - 1
            return candidates[index][1] if index < len(candidates) else None
        target_name = mep_cfg.get(cfg_key, "")
        if target_name and str(target_name).strip():
            t_low = str(target_name).strip().lower()
            for s_name, s_obj in candidates:
                if s_name.lower() == t_low:
                    return s_obj
        for s_name, s_obj in candidates:
            txt = s_name.lower()
            if any(k in txt for k in keywords):
                return s_obj
        return candidates[0][1] if candidates else None

    symbol_map = {
        "pipe": _resolve_symbol("pipe", win.cb_pipe_hanger, "default_hanger", ["pipe hanger", "cùm", "ty treo"]),
        "duct": _resolve_symbol("duct", win.cb_duct_hanger, "duct_hanger", ["duct hanger", "unitrust", "trapeze"]),
        "round_duct": _resolve_symbol("round_duct", win.cb_round_duct_hanger, "round_duct_hanger", ["round duct", "ring", "cùm tròn"]),
        "tray": _resolve_symbol("tray", win.cb_tray_hanger, "tray_hanger", ["cable tray", "unitrust", "quang treo"])
    }

    missing_roles = [role for role, symbol in symbol_map.items() if symbol is None]
    if missing_roles:
        forms.alert('Thiếu Family REE đúng vai trò: {}.'.format(', '.join(missing_roles)),
                    title='Pykhang Support', warn_icon=True)
        return

    view_3d = get_3d_view_for_raycast()

    # Xác định target structural link ID
    target_link_id = None
    if win.cb_structural_link and win.cb_structural_link.SelectedIndex > 0:
        target_link_id = win.structural_links[win.cb_structural_link.SelectedIndex - 1][1]

    options = {
        "use_duct_family_matrix": bool(win.FindName("chkDuctFamilyMatrix").IsChecked),
        "raycast_floor": bool(win.chk_raycast.IsChecked),
        "target_link_id": target_link_id,
        "fit_insulation": bool(win.chk_fit_insulation.IsChecked),
        "align_perpendicular": bool(win.chk_perpendicular.IsChecked),
        "ignore_vertical": bool(win.chk_ignore_vertical.IsChecked),
        "check_min_len": bool(win.chk_min_pipe_length.IsChecked),
        "clearance_width_mm": float(mep_cfg.get("clearance_width_mm", 100.0))
    }

    if win.repair_requested:
        run_repair_ree(options, mep_cfg)
        return

    cat_idx = win.cb_category.SelectedIndex # 0: All, 1: Pipe, 2: Duct, 3: Tray

    if win.rb_manual.IsChecked:
        run_manual_pick(symbol_map, view_3d, options, mep_cfg)
    else:
        # Lấy elements từ selection hiện hành hoặc quét chọn
        selected_elements = []
        for eid in uidoc.Selection.GetElementIds():
            elem = doc.GetElement(eid)
            if isinstance(elem, (Pipe, Duct, CableTray)):
                selected_elements.append(elem)

        if not selected_elements:
            try:
                refs = uidoc.Selection.PickObjects(
                    UI.Selection.ObjectType.Element,
                    MepCurveFilter(),
                    "Quét chọn các tuyến Ống nước, Ống gió, Máng cáp cần bố trí Giá đỡ (Nhấn Finish):"
                )
                selected_elements = [doc.GetElement(r.ElementId) for r in refs]
            except OperationCanceledException:
                return

        # Lọc theo combobox category nếu người dùng chỉ định
        if cat_idx == 1:
            selected_elements = [e for e in selected_elements if isinstance(e, Pipe)]
        elif cat_idx == 2:
            selected_elements = [e for e in selected_elements if isinstance(e, Duct)]
        elif cat_idx == 3:
            selected_elements = [e for e in selected_elements if isinstance(e, CableTray)]

        if not selected_elements:
            forms.alert("Không có tuyến ống, ống gió hoặc máng cáp nào phù hợp với bộ lọc đã chọn.", title="Pykhang Support")
            return

        run_auto_distribute(selected_elements, symbol_map, view_3d, options, mep_cfg)


if __name__ == "__main__":
    main()
