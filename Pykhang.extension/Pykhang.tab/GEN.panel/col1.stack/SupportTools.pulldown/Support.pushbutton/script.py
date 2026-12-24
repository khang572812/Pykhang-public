# -*- coding: utf-8 -*-
__title__ = "Support (Hanger)"
__doc__ = "Bố trí ty treo, giá đỡ (Hanger/Support) tự động cho Ống nước (Pipe), Ống gió (Duct) và Máng cáp (Cable Tray) chuẩn BIM."
__author__ = "Pykhang"

import os
import math
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe, PipeInsulation
from Autodesk.Revit.DB.Mechanical import Duct, DuctInsulation
from Autodesk.Revit.DB.Electrical import CableTray
from unit_converter import mm_to_feet, feet_to_mm
import settings_manager
import mep_quantity_setup
import mep_setting_access
import support_family_library
import support_family_profile
import ree_support
import support_existing
import support_raycast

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


def collect_support_symbols(role=None, choices=None):
    return [(get_element_name(s), s) for s in support_family_library.collect_symbols(doc, role, choices)]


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
    return None  # không đoán DN: tra bảng sẽ báo lỗi và bỏ qua ống


def get_pipe_system(pipe):
    """(UniqueId, tên System Type, [viết tắt, tên hệ]) của ống; ống chưa có hệ trả chuỗi rỗng."""
    uid, name, labels = u"", u"", []
    parameter = pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM)
    system_type = doc.GetElement(parameter.AsElementId()) if parameter is not None and parameter.HasValue else None
    if system_type is not None:
        uid, name = system_type.UniqueId, DB.Element.Name.__get__(system_type)
        abbreviation = system_type.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_ABBREVIATION_PARAM)
        if abbreviation is not None and abbreviation.AsString():
            labels.append(abbreviation.AsString())
    system_name = pipe.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_NAME_PARAM)
    if system_name is not None and system_name.AsString():
        labels.append(system_name.AsString())
    return uid, name, labels


def pipe_support_rule(pipe, symbol_map, options, mep_cfg):
    """(rule, error) cho một ống: bảng giá đỡ của đúng hệ và dải DN trong MEP Setting.

    rule = None và error = None: ống thuộc System Type "Không thuộc", bỏ qua. Cảnh báo dồn vào options['_notes'].
    """
    uid, name, labels = get_pipe_system(pipe)
    key, note = mep_setting_access.support_system(mep_cfg, uid, name, labels)
    if note:
        options.setdefault('_notes', set()).add(note)
    if not key:
        return None, None
    rule, error = mep_setting_access.pipe_support(mep_cfg, key, get_pipe_dn_mm(pipe), is_plastic_pipe(pipe))
    if error:
        return None, error
    label = mep_setting_access.system_label(key)
    if options.get('pipe_symbol') is not None:
        rule['symbol'] = options['pipe_symbol']  # Family chọn tay trên hộp thoại
    elif rule['hanger']:
        wanted = rule['hanger'].lower()
        rule['symbol'] = next((s for n, s in options.get('_pipe_symbols', []) if n.lower() == wanted), None)
        if rule['symbol'] is None:
            return None, u"Giá đỡ {}: không thấy Family '{}' trong dự án".format(label, rule['hanger'])
    else:
        rule['symbol'] = symbol_map.get('pipe')
        if rule['symbol'] is None:
            return None, u"Giá đỡ {}: chưa chọn Family".format(label)
        options.setdefault('_notes', set()).add(u"Giá đỡ {}: chưa chọn Family trong MEP Setting, tạm dùng '{}'".format(
            label, get_element_name(rule['symbol'])))
    return rule, None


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


def set_hanger_rod_size(hanger, rod_size_str, measured=""):
    """Gán giá trị đường kính ty ren (M8, M10, M12, M16) vào family instance; ưu tiên tham số đã đo."""
    if not rod_size_str:
        return
    digits = "".join([c for c in str(rod_size_str) if c.isdigit() or c == "."])
    if measured and digits and support_family_profile.set_mm(hanger.LookupParameter(measured), float(digits)):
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
            combo.Items.Add("<Tự động theo MEP Setting của từng hệ>" if role == 'pipe'
                            else "<Tự động theo cấu hình MEP Config>")
            for name, _s in self.support_symbols_by_role.get(role, []):
                combo.Items.Add(name)
            combo.SelectedIndex = 0

        # Auto select defaults from mep_cfg or smart keyword match
        # Ống nước luôn mở ở "Tự động": mỗi hệ dùng Family riêng trong MEP Setting của dự án này.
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

        notes = mep_setting_access.source_notes(self.mep_cfg, water=True, duct_supports=True)
        notes += mep_setting_access.setup_notes(doc, self.mep_cfg, ("duct_support", "pipe_support"))
        if notes:
            from System.Windows import Visibility
            self.FindName("txtSourceNote").Text = u"\n".join(notes)
            self.FindName("txtSourceNote").Visibility = Visibility.Visible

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


def measured_family(symbol, options, mep_cfg):
    """(profile, errors, warnings) đo một lần cho mỗi Type trong lượt chạy."""
    cache = options.setdefault('_measured', {})
    if symbol.UniqueId not in cache:
        cache[symbol.UniqueId] = support_family_profile.resolve(
            doc, symbol, support_family_profile.choices_of(mep_cfg))
    return cache[symbol.UniqueId]


def outside_size(elem, options):
    """(rộng, cao) mặt ngoài của ống/ống gió/máng, feet, gồm bảo ôn khi tùy chọn đó bật."""
    width, height = 0.0, 0.0
    insulation = None
    if isinstance(elem, Pipe):
        p_od = elem.get_Parameter(DB.BuiltInParameter.RBS_PIPE_OUTER_DIAMETER)
        width = height = p_od.AsDouble() if p_od else mm_to_feet(60)
        insulation = PipeInsulation
    elif isinstance(elem, Duct):
        p_w = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
        p_h = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
        p_d = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
        if p_h and p_h.HasValue and p_h.AsDouble() > 0:
            width = p_w.AsDouble() if p_w and p_w.HasValue else mm_to_feet(300)
            height = p_h.AsDouble()
        elif p_d and p_d.HasValue and p_d.AsDouble() > 0:
            width = height = p_d.AsDouble()
        else:
            width = mm_to_feet(300)
        insulation = DuctInsulation
    elif isinstance(elem, CableTray):
        width = elem.Width if hasattr(elem, "Width") else mm_to_feet(300)
        height = elem.Height if hasattr(elem, "Height") else mm_to_feet(100)
    if insulation is not None and options.get("fit_insulation", True):
        ins_ids = insulation.GetInsulationIds(doc, elem.Id)
        ins_elem = doc.GetElement(ins_ids[0]) if ins_ids else None
        if ins_elem:
            # Thickness trả về feet trong Revit 2025.
            width += 2.0 * ins_elem.Thickness
            height += 2.0 * ins_elem.Thickness
    return width, height


def seat_drop(elem, prof, width_ft, height_ft, slope_z):
    """(gốc Family thấp hơn tâm tuyến bao nhiêu mm, cỡ vòng ôm mm)."""
    # Mặt tựa theo Family: thanh chạm đáy ngoài (gồm bảo ôn), vòng ôm đồng tâm, hoặc gốc tại đáy/tâm ống.
    outside_mm = feet_to_mm(width_ft)
    ring_mm = 0.0
    if prof["ring"]:
        ring_mm = support_family_profile.ring_size(
            prof, get_pipe_dn_mm(elem) if isinstance(elem, Pipe) else outside_mm, outside_mm)
    return support_family_profile.drop(prof, feet_to_mm(height_ft) / 2.0, ring_mm, slope_z), ring_mm


def existing_finder(symbol_map, options, mep_cfg):
    """Finder nhận giá đã có trên tuyến; Family trong MEP Setting hoặc hộp thoại là giá đơn, được phép thay."""
    choices = support_family_profile.choices_of(mep_cfg)
    qs = mep_cfg.get("quantity_setup", {})
    duct_setup = qs.get("duct", {}) if isinstance(qs, dict) else {}
    names = set(symbol.Family.Name for symbol in symbol_map.values() if symbol is not None)
    names.update((band.get("support_family") or {}).get("family_name") for band in duct_setup.get("support_bands") or [])

    def size_of(elem):
        width, height = outside_size(elem, options)
        return feet_to_mm(width), feet_to_mm(height)

    def drop_of(elem, symbol):
        prof, errors, _warnings = measured_family(symbol, options, mep_cfg)
        if errors:
            return None
        curve = elem.Location.Curve
        slope = (curve.GetEndPoint(1).Z - curve.GetEndPoint(0).Z) / curve.Length
        width, height = outside_size(elem, options)
        return seat_drop(elem, prof, width, height, slope)[0]

    return support_existing.Finder(
        doc, (Pipe, Duct, CableTray), size_of, drop_of,
        lambda name: name in names or bool(support_family_library.roles_of(name, choices)),
        options.get("clearance_width_mm", 100.0))


def delete_hangers(ids):
    from System.Collections.Generic import List
    doc.Delete(List[DB.ElementId]([DB.ElementId(i) for i in ids]))


def support_profile(symbol, options, mep_cfg):
    """(profile, lỗi) của một Family giá đỡ: đo thật một lần cho mỗi Type trong lượt chạy, không đoán theo tên."""
    cache = options.setdefault('_profiles', {})
    if symbol.UniqueId not in cache:
        name = symbol.Family.Name
        prof, errors, warnings = measured_family(symbol, options, mep_cfg)
        where = u""
        if errors or prof["loose"]:
            where = u" (mở MEP Setting > Giá đỡ ống gió > Family giá đỡ{})".format(
                u", bấm 'Nạp lại từ thư viện'" if support_family_library.library_path(name) else u"")
        for text in warnings:
            options.setdefault('_notes', set()).add(u"Family {}: {}{}".format(name, text, where))
        error = u"Family {} không dùng được: {}{}".format(name, u"; ".join(errors), where) if errors else None
        cache[symbol.UniqueId] = (prof, error)
    return cache[symbol.UniqueId]


def stretch_rods(hanger, prof, origin, turned, span_mm, ray):
    """Kéo từng ty tới sàn/dầm ngay trên nó. Trả (mọi ty đều tới, [cao độ đỉnh ty mong muốn hoặc None])."""
    heights = []
    for rod in prof["rods"]:
        dx, dy = support_family_profile.rod_offset(prof, rod, turned, span_mm)
        foot = DB.XYZ(origin.X + mm_to_feet(dx), origin.Y + mm_to_feet(dy), origin.Z)
        height = ray.distance_up(foot)
        heights.append(feet_to_mm(height) if height else None)
    values, reached = support_family_profile.rod_values(prof, heights)
    for name in list(values):
        if not support_family_profile.set_mm(hanger.LookupParameter(name), values[name]):
            del values[name]
            reached = False
    base = feet_to_mm(origin.Z)
    return reached, [base + values[rod["param"]] + rod["offset"] if rod["param"] in values else None
                     for rod in prof["rods"]]


def check_placed(options):
    """Đo lại các giá vừa đặt (trước khi Commit): mặt tựa chạm ống, ty chạm sàn/dầm. Dồn lỗi vào '_misplaced'."""
    checks = options.pop('_checks', [])
    if not checks:
        return
    doc.Regenerate()
    for hanger, prof, seat_mm, tops in checks:
        try:
            solids = support_family_profile.read_shape(
                hanger, only=support_family_profile.solids_to_check(prof))
            problem = support_family_profile.misplaced(prof, solids, seat_mm, tops)
        except Exception as ex:
            problem = u"không đo lại được ({})".format(ex)
        if problem:
            options.setdefault('_misplaced', []).append((hanger.Id.Value, problem))


def place_support_instance(elem, center_pt, symbol, ray, options, mep_cfg, rod_size=""):
    """REE V failures roll back the entire instance, including geometry checks."""
    if not ree_support.is_v(symbol):
        return _create_support_instance(elem, center_pt, symbol, ray, options, mep_cfg, rod_size)
    unanchored = options.setdefault('_unanchored', [])
    unanchored_before = len(unanchored)
    checks = options.setdefault('_checks', [])
    checks_before = len(checks)
    doc.Regenerate()  # RollBack cuốn theo tham số vừa gán cho giá trước nếu chưa dựng hình
    sub = DB.SubTransaction(doc)
    sub.Start()
    try:
        result = _create_support_instance(elem, center_pt, symbol, ray, options, mep_cfg, rod_size)
        if not result:
            raise ValueError('Không tạo được giá REE V.')
        if sub.Commit() != DB.TransactionStatus.Committed:
            raise ValueError('Không commit được giá REE V.')
        return True
    except Exception as ex:
        if sub.GetStatus() == DB.TransactionStatus.Started:
            sub.RollBack()
        del unanchored[unanchored_before:]
        del checks[checks_before:]
        message = '{}: {}'.format(elem.Id.Value, ex)
        options.setdefault('_placement_errors', []).append(message)
        logger.warn(message)
        return False


def _create_support_instance(elem, center_pt, symbol, ray, options, mep_cfg, rod_size=""):
    """
    Đặt giá đỡ (Hanger/Support) cho đối tượng MEPCurve (Pipe, Duct, CableTray).
    Đảm bảo:
    - Góc quay VUÔNG GÓC 100% với trục đối tượng (Universal Dynamic Algorithm).
    - Mặt tựa, hướng thanh, ty và cỡ vòng lấy từ kết quả đo Family (support_family_profile), không theo tên.
    - Nới kích thước thanh đỡ theo chiều rộng đối tượng (+ bảo ôn nếu có).
    - Gán cỡ ty ren M8/M10/M12/M16.
    - LESSONS.md 1.1: KHÔNG truyền Level khi pt là World XYZ!
    """
    prof, error = support_profile(symbol, options, mep_cfg)
    if error:
        raise ValueError(error)
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()

    curve = elem.Location.Curve
    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    v = (p1 - p0).Normalize()

    is_duct = isinstance(elem, Duct)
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

    elem_width_ft, elem_height_ft = outside_size(elem, options)
    drop_mm, ring_mm = seat_drop(elem, prof, elem_width_ft, elem_height_ft, v.Z)
    pt_placement = center_pt - DB.XYZ.BasisZ * mm_to_feet(drop_mm)

    # 1. Đặt FamilyInstance (LESSONS.md 1.1: KHÔNG truyền Level!)
    hanger = doc.Create.NewFamilyInstance(pt_placement, symbol, DB.Structure.StructuralType.NonStructural)
    if not hanger:
        return False

    # 2. Xoay Hanger VUÔNG GÓC với trục đối tượng, theo hướng thanh đã đo.
    rot_angle = 0.0
    if options.get("align_perpendicular", True):
        rot_angle = support_family_profile.rotation(prof, math.atan2(v.Y, v.X))
        if abs(rot_angle) > 1e-4:
            z_axis = DB.Line.CreateBound(pt_placement, pt_placement + DB.XYZ(0, 0, 1))
            DB.ElementTransformUtils.RotateElement(doc, hanger.Id, z_axis, rot_angle)

    # 3. Gán kích thước chiều rộng / chiều cao
    clearance_ft = mm_to_feet(options.get("clearance_width_mm", 100.0))
    required_length_ft = elem_width_ft + clearance_ft

    # Chỉ kéo đúng tham số đã đo là chiều dài thanh; cạnh thép (Chiều rộng/Chiều cao) giữ nguyên.
    if prof["span"] and not ree_v:
        support_family_profile.set_mm(hanger.LookupParameter(prof["span"]["param"]), feet_to_mm(required_length_ft))
    if prof["ring"]:
        support_family_profile.set_mm(hanger.LookupParameter(prof["ring"]["param"]), ring_mm)

    # Gán cỡ ty ren M8/M10/M12/M16
    if ree_v:
        ree_support.apply_dimensions(hanger, ree_rule, required_length_ft)
        doc.Regenerate()
        measured = ree_support.verify_geometry(hanger, v, ree_rule, required_length_ft)
        if abs(measured['top_z_mm']-feet_to_mm(pt_placement.Z)) > 0.1:
            raise ValueError('Thanh REE V không tiếp xúc đúng đáy ngoài ống/cách nhiệt.')
    elif rod_size:
        set_hanger_rod_size(hanger, rod_size, prof["size"])

    # 4. Bắn tia dò sàn/dầm ngay trên từng ty rồi kéo ty tới đó.
    tops = [None] * len(prof["rods"])
    if options.get("raycast_floor", True) and ray:
        # Tia trượt hoặc Family không có tham số ty: giá vẫn đặt nhưng phải báo riêng.
        reached, tops = stretch_rods(hanger, prof, pt_placement, rot_angle, feet_to_mm(required_length_ft), ray)
        if not reached:
            options.setdefault('_unanchored', []).append(hanger.Id.Value)

    # 5. Ghi lại mặt cần chạm để đo kiểm sau khi đặt xong (check_placed).
    seat_mm = None
    if abs(v.Z) <= support_family_profile.RISER:
        seat_mm = feet_to_mm(center_pt.Z)
        if prof["seat"] == "bar":
            seat_mm = feet_to_mm(pt_placement.Z) + prof["bar"]["top"]
    options.setdefault('_checks', []).append((hanger, prof, seat_mm, tops))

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


def fill_run(elem, old, layout, place, options):
    """Đặt giá còn thiếu trên một tuyến; khi thay thì xóa giá cũ sau khi giá mới đã đặt đủ. Trả số giá đã đặt.

    old: giá đã có (support_existing); layout = (dài, lùi đầu, bước) feet; place(khoảng cách feet) -> bool.
    """
    replace = options.get("replace_existing")
    stays = [row for row in old if not (replace and row["own"])]
    stations, widest = support_existing.missing_stations(
        layout[0], layout[1], layout[2], [mm_to_feet(row["s"]) for row in stays],
        mm_to_feet(support_existing.NEAR_MM))
    report = options.setdefault('_existing', {"kept": 0, "runs": 0, "filled": 0, "removed": 0, "stacked": [],
                                              "wide": [], "failed": []})
    if stays:
        report["kept"] += len(stays)
        report["runs"] += 1
        if widest > 1.05 * layout[2]:
            report["wide"].append(elem.Id.Value)
        if not replace:
            report["stacked"] += support_existing.stacked(old)
    checks = options.setdefault('_checks', [])
    unanchored = options.setdefault('_unanchored', [])
    before = len(checks), len(unanchored)
    placed = sum(1 for distance in stations if place(distance))
    gone = [row["id"] for row in old if replace and row["own"]]
    if gone and stations:
        problem = u"" if placed == len(stations) else u"không đặt đủ giá mới"
        if not problem:
            try:
                delete_hangers(gone)
            except Exception as ex:
                problem = u"không xóa được giá cũ ({})".format(ex)
        if problem:
            # Không để hai lớp giá: bỏ giá mới của tuyến này, giá cũ còn nguyên.
            delete_hangers([row[0].Id.Value for row in checks[before[0]:]])
            del checks[before[0]:]
            del unanchored[before[1]:]
            report["failed"].append(u"{}: {}".format(elem.Id.Value, problem))
            return 0
        report["removed"] += len(gone)
    elif stays and placed:
        report["filled"] += 1
    return placed


def _existing_message(options):
    report = options.get('_existing')
    if not report:
        return u""

    def ids(values):
        return u", ".join(u"{}".format(v) for v in values[:15]) + (u" ..." if len(values) > 15 else u"")

    msg = u""
    if report["removed"]:
        msg += u"\n• Đã xóa {} giá cũ".format(report["removed"])
    if report["kept"]:
        msg += u"\n• Giữ {} giá đã có trên {} tuyến{}".format(
            report["kept"], report["runs"],
            u"; đặt bù chỗ thiếu trên {} tuyến".format(report["filled"]) if report["filled"] else u"")
    if report["wide"]:
        msg += u"\n• {} tuyến có giá cũ thưa hơn khoảng cách quy định: ID {}".format(
            len(report["wide"]), ids(report["wide"]))
    if report["stacked"]:
        msg += u"\n• {} giá cũ đang chồng lên giá khác, nên xóa: ID {}".format(
            len(report["stacked"]), ids(report["stacked"]))
    if report["failed"]:
        msg += u"\n• {} tuyến giữ nguyên giá cũ vì chưa thay được:\n{}".format(
            len(report["failed"]), u"\n".join(u"   " + text for text in report["failed"][:10]))
    return msg


def run_auto_distribute(elements, symbol_map, ray, options, mep_cfg):
    """Rải tự động giá đỡ theo quy chuẩn khoảng cách cho từng loại phần tử chuẩn BIM."""
    finder = existing_finder(symbol_map, options, mep_cfg)
    existing = dict((elem.Id.Value, finder.of(elem)) for elem in elements)
    if options.get("replace_existing"):
        old = set(row["id"] for rows in existing.values() for row in rows if row["own"])
        runs = sum(1 for rows in existing.values() if any(row["own"] for row in rows))
        if old and not forms.alert(
                u"Thay {} giá cũ trên {} tuyến đang chọn?\n\nGiá cũ bị xóa sau khi giá mới đặt xong; Tag và kích thước "
                u"gắn với giá cũ cũng mất. Giá đỡ chung nhiều ống được giữ lại. Có thể Undo cả lượt.".format(
                    len(old), runs), title="Pykhang Support", yes=True, no=True):
            return
    count = 0
    skipped_vertical = 0
    skipped_short = 0
    skipped_excluded = 0
    family_errors = []
    pipe_errors = {}  # nội dung lỗi -> [ElementId]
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

                pipe_rule = None
                if isinstance(elem, Pipe):
                    pipe_rule, error = pipe_support_rule(elem, symbol_map, options, mep_cfg)
                    if error:
                        pipe_errors.setdefault(error, []).append(elem.Id.Value)
                        continue
                    if pipe_rule is None:
                        skipped_excluded += 1
                        continue

                # 2. Kiểm tra chiều dài tối thiểu (ống nước theo từng hệ)
                shortest_ft = mm_to_feet(pipe_rule["min_length_mm"]) if pipe_rule else min_pipe_len_ft
                if options.get("check_min_len", True) and length_ft < shortest_ft:
                    skipped_short += 1
                    continue

                symbol = None
                spacing_mm = 2000.0
                fitting_offset_mm = 300.0
                rod_size = ""

                # A. ỐNG NƯỚC (PIPE)
                if pipe_rule:
                    symbol = pipe_rule["symbol"]
                    spacing_mm = pipe_rule["spacing_mm"]
                    fitting_offset_mm = pipe_rule["fitting_offset_mm"]
                    rod_size = pipe_rule["rod"]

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
                if not symbol:
                    continue
                _prof, error = support_profile(symbol, options, mep_cfg)
                if error:
                    family_errors.append(error)
                    continue

                # Một cách chia duy nhất: bước cố định từ hai đầu, đoạn cuối ngắn hơn.
                try:
                    count += fill_run(
                        elem, existing[elem.Id.Value],
                        (length_ft, mm_to_feet(fitting_offset_mm), mm_to_feet(spacing_mm)),
                        lambda distance: place_support_instance(
                            elem, p0 + (unit_v * distance), symbol, ray, options, mep_cfg, rod_size),
                        options)
                except ValueError as ex:
                    family_errors.append("{}: {}".format(elem.Id.Value, ex))
                    continue

            check_placed(options)
            if t.Commit() != DB.TransactionStatus.Committed:
                raise ValueError("Revit không commit được lượt rải; không giá nào được giữ lại.")
        except Exception as ex:
            if t.GetStatus() == DB.TransactionStatus.Started:
                t.RollBack()
            forms.alert("Lỗi khi bố trí giá đỡ: {}".format(ex), title="Pykhang Support", warn_icon=True)
            return

    family_errors.extend(options.get('_placement_errors', []))
    family_errors = sorted(set(family_errors))
    msg = _result_message(count, options) + (
        "\n• Trên tổng số: {} tuyến MEP"
        "\n• Bỏ qua ống trục đứng: {} tuyến"
        "\n• Bỏ qua đoạn ngắn hơn mức tối thiểu: {} tuyến"
    ).format(len(elements), skipped_vertical, skipped_short)
    if skipped_excluded:
        msg += "\n• Bỏ qua ống thuộc hệ \"Không thuộc\": {} tuyến".format(skipped_excluded)
    for error in sorted(pipe_errors):
        ids = pipe_errors[error]
        family_errors.append(u"{} ({} ống, ID {}{})".format(
            error, len(ids), u", ".join(u"{}".format(i) for i in ids[:5]), u", ..." if len(ids) > 5 else u""))
    if family_errors:
        msg += u"\n\nKhông đặt được, {} lỗi:\n{}".format(len(family_errors), u"\n".join(family_errors[:10]))
    msg += _notes_message(options)
    forms.alert(msg, title="Pykhang Support")


def _notes_message(options):
    notes = sorted(options.get('_notes', []))
    return u"\n\nCần kiểm tra trong MEP Setting:\n• " + u"\n• ".join(notes[:10]) if notes else u""


def _result_message(count, options):
    """Chỉ đếm giá đã commit; tách riêng giá chưa neo được vào sàn/dầm."""
    unanchored = options.get('_unanchored', [])
    msg = "• Đã đặt: {} giá đỡ".format(count)
    if unanchored:
        msg += ("\n• Trong đó {} giá CHƯA neo được vào sàn/dầm (ty giữ chiều dài mặc định),"
                " cần kiểm tra: ID {}").format(len(unanchored), ", ".join(str(i) for i in unanchored[:15]))
        if len(unanchored) > 15:
            msg += " ..."
    misplaced = options.get('_misplaced', [])
    if misplaced:
        msg += u"\n• Đo lại sau khi đặt: {} giá LỆCH, cần sửa:\n{}".format(
            len(misplaced), u"\n".join(u"   ID {}: {}".format(*row) for row in misplaced[:10]))
        if len(misplaced) > 10:
            msg += u"\n   ..."
    return msg + _existing_message(options)


def run_manual_pick(symbol_map, ray, options, mep_cfg):
    """Đặt từng giá treo tại vị trí click chuột (Manual Pick Point - CHC Mode)."""
    forms.alert(
        "Nhấp chọn các điểm trên Ống nước, Ống gió hoặc Máng cáp để đặt Giá đỡ.\nNhấn phím ESC để hoàn tất lệnh.",
        title="Pykhang Manual Place Support"
    )

    count = 0
    finder = existing_finder(symbol_map, options, mep_cfg)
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
                pipe_rule, error = pipe_support_rule(elem, symbol_map, options, mep_cfg)
                if pipe_rule is None:
                    forms.alert(error or u"Ống này thuộc hệ \"Không thuộc\" trong MEP Setting.", title="Pykhang Support")
                    continue
                symbol, rod_size = pipe_rule["symbol"], pipe_rule["rod"]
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

            clicked = feet_to_mm(center_pt.DistanceTo(curve.GetEndPoint(0)))
            old = [row for row in finder.of(elem) if abs(row["s"] - clicked) < support_existing.CLICK_MM]
            stays = [row for row in old if not (options.get("replace_existing") and row["own"])]
            if stays:
                forms.alert(u"Chỗ này đã có giá đỡ (ID {}), không đặt thêm.{}".format(
                    u", ".join(u"{}".format(row["id"]) for row in stays),
                    u"" if options.get("replace_existing") else u"\nMuốn thay thì chọn 'Thay giá cũ' trong hộp thoại."),
                    title="Pykhang Support")
                continue

            t = DB.Transaction(doc, "Pykhang Manual Place Support")
            t_opt = t.GetFailureHandlingOptions()
            t_opt.SetFailuresPreprocessor(WarningSwallower())
            t.SetFailureHandlingOptions(t_opt)
            unanchored = options.setdefault('_unanchored', [])
            unanchored_before = len(unanchored)
            misplaced = options.setdefault('_misplaced', [])
            misplaced_before = len(misplaced)
            t.Start()
            try:
                placed = place_support_instance(elem, center_pt, symbol, ray, options, mep_cfg, rod_size)
                if placed and old:
                    delete_hangers([row["id"] for row in old])
                check_placed(options)
                if placed and t.Commit() == DB.TransactionStatus.Committed:
                    count += 1
                else:
                    placed = False
            except Exception as ex:
                placed = False
                options.setdefault('_placement_errors', []).append('{}: {}'.format(elem.Id.Value, ex))
            if not placed:
                if t.GetStatus() == DB.TransactionStatus.Started:
                    t.RollBack()
                del unanchored[unanchored_before:]
                del misplaced[misplaced_before:]
                options.pop('_checks', None)
                errors = options.get('_placement_errors')
                forms.alert(errors[-1] if errors else 'Không đặt được giá tại điểm này.', title='Pykhang Support')

        except OperationCanceledException:
            break
        except Exception as ex:
            logger.warn("Manual pick exception: {}".format(ex))
            break

    if count > 0:
        forms.alert(_result_message(count, options) + _notes_message(options), title="Pykhang Support")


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
    mep_cfg = mep_setting_access.load(doc)
    family_choices = support_family_profile.choices_of(mep_cfg)
    roles = ('pipe', 'duct', 'round_duct', 'tray')
    support_symbols_by_role = {role: collect_support_symbols(role, family_choices) for role in roles}
    if not any(support_symbols_by_role.values()):
        forms.alert(
            "Không có Family giá đỡ nào trong dự án.\n"
            "Kiểm tra các lỗi nạp Family, hoặc thêm Family trong MEP Setting > Giá đỡ ống gió > Family giá đỡ.",
            title="Pykhang Support",
            warn_icon=True
        )
        return

    structural_links = collect_structural_links()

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
        forms.alert('Thiếu Family giá đỡ đúng vai trò: {}.'.format(', '.join(missing_roles)),
                    title='Pykhang Support', warn_icon=True)
        return

    # Xác định target structural link ID
    target_link_id = None
    if win.cb_structural_link and win.cb_structural_link.SelectedIndex > 0:
        target_link_id = win.structural_links[win.cb_structural_link.SelectedIndex - 1][1]

    options = {
        "use_duct_family_matrix": bool(win.FindName("chkDuctFamilyMatrix").IsChecked),
        "raycast_floor": bool(win.chk_raycast.IsChecked),
        "fit_insulation": bool(win.chk_fit_insulation.IsChecked),
        "align_perpendicular": bool(win.chk_perpendicular.IsChecked),
        "ignore_vertical": bool(win.chk_ignore_vertical.IsChecked),
        "check_min_len": bool(win.chk_min_pipe_length.IsChecked),
        "replace_existing": bool(win.FindName("rbReplaceExisting").IsChecked),
        "clearance_width_mm": float(mep_cfg.get("clearance_width_mm", 100.0)),
        "pipe_symbol": symbol_map["pipe"] if win.cb_pipe_hanger and win.cb_pipe_hanger.SelectedIndex > 0 else None,
        "_pipe_symbols": support_symbols_by_role.get("pipe", [])
    }

    if win.repair_requested:
        run_repair_ree(options, mep_cfg)
        return

    ray = None
    if options["raycast_floor"]:
        try:
            with revit.Transaction("[PYKHANG] Chuẩn bị 3D view dò sàn"):
                raycast_view = support_raycast.ensure_view(doc)
            ray = support_raycast.StructuralRay(doc, raycast_view, target_link_id)
        except Exception as ex:
            forms.alert('Không chuẩn bị được 3D view dò sàn/dầm: {}\n'
                        'Tắt tùy chọn dò sàn nếu muốn đặt giá không neo.'.format(ex),
                        title='Pykhang Support', warn_icon=True)
            return
    try:
        _run_placement(win, symbol_map, ray, options, mep_cfg)
    finally:
        if ray is not None:
            ray.dispose()


def _run_placement(win, symbol_map, ray, options, mep_cfg):
    cat_idx = win.cb_category.SelectedIndex  # 0: All, 1: Pipe, 2: Duct, 3: Tray

    if win.rb_manual.IsChecked:
        run_manual_pick(symbol_map, ray, options, mep_cfg)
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

        run_auto_distribute(selected_elements, symbol_map, ray, options, mep_cfg)


if __name__ == "__main__":
    main()
