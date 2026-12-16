# -*- coding: utf-8 -*-
__title__ = "Auto Insulation"
__doc__ = "Bọc bảo ôn tự động hàng loạt cho Ống nước (Nước lạnh Chilled & Nước ngưng Condensate), Ống gió và Phụ kiện theo ma trận MEP Config."
__author__ = "Pykhang"

import os
import System
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe, PipeInsulation, PipeInsulationType
from Autodesk.Revit.DB.Mechanical import Duct, DuctInsulation, DuctInsulationType
from unit_converter import mm_to_feet, feet_to_mm
import settings_manager
import duct_wrapping_rules
import duct_type_rules
import duct_type_revit
import duct_joint_project

logger = script.get_logger()
uidoc = revit.uidoc
doc = revit.doc

XAML_FILE = os.path.join(os.path.dirname(__file__), "AutoInsulation.xaml")


class WarningSwallower(DB.IFailuresPreprocessor):
    """Chặn popup modal warning (LESSONS.md 1.5)."""
    def PreprocessFailures(self, failuresAccessor):
        failuresAccessor.DeleteAllWarnings()
        return DB.FailureProcessingResult.Continue


class MepElementAndFittingFilter(UI.Selection.ISelectionFilter):
    """Cho phép chọn Pipe, Duct và các Fitting tương ứng."""
    def AllowElement(self, elem):
        if isinstance(elem, (Pipe, Duct)):
            return True
        if isinstance(elem, DB.FamilyInstance):
            cat = elem.Category
            if cat:
                c_id = cat.Id.Value if hasattr(cat.Id, "Value") else cat.Id.IntegerValue
                valid_cats = [
                    int(DB.BuiltInCategory.OST_PipeFitting),
                    int(DB.BuiltInCategory.OST_DuctFitting)
                ]
                return c_id in valid_cats
        return False

    def AllowReference(self, reference, position):
        return True


def get_type_name(elem):
    """Lấy tên Type an toàn trên Revit 2024/2025."""
    try:
        return DB.Element.Name.__get__(elem)
    except Exception:
        pass
    try:
        p = elem.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
        if p and p.AsString():
            return p.AsString()
    except Exception:
        pass
    return "ID: {}".format(elem.Id.Value if hasattr(elem.Id, "Value") else elem.Id.IntegerValue)


def collect_insulation_types(insul_class):
    """Thu thập danh sách InsulationType trong dự án."""
    col = (DB.FilteredElementCollector(doc)
           .OfClass(insul_class)
           .WhereElementIsElementType())
    types = [(get_type_name(t), t) for t in col]
    types.sort(key=lambda x: x[0])
    return types


def resolve_type_id(target_name, available_types):
    """Tìm ElementId của InsulationType theo tên cấu hình hoặc fallback type đầu tiên."""
    if not available_types:
        return None
    if target_name and str(target_name).strip():
        t_clean = str(target_name).strip().lower()
        if t_clean not in ["<không / mặc định>", "<chưa chọn / dùng symbol dự án>"]:
            for name, obj in available_types:
                if name.lower() == t_clean:
                    return obj.Id
            for name, obj in available_types:
                if t_clean in name.lower():
                    return obj.Id
    return available_types[0][1].Id


def get_system_info(elem):
    """Lấy (abbreviation, system_name, system_classification) của đối tượng MEP."""
    abbr = ""
    sys_name = ""
    sys_class = ""
    try:
        is_pipe = isinstance(elem, Pipe)
        bip_type = (DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM if is_pipe 
                    else DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM)
        p_sys = elem.get_Parameter(bip_type)
        if p_sys:
            sys_id = p_sys.AsElementId()
            if sys_id and sys_id != DB.ElementId.InvalidElementId:
                st = doc.GetElement(sys_id)
                if st:
                    p_ab = st.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_ABBREVIATION_PARAM)
                    if p_ab and p_ab.AsString():
                        abbr = p_ab.AsString().strip()
                    sys_name = DB.Element.Name.__get__(st) or ""
                    p_cl = st.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_CLASSIFICATION_PARAM)
                    if p_cl and p_cl.AsString():
                        sys_class = p_cl.AsString().strip()

        if not abbr and hasattr(elem, "MEPSystem") and elem.MEPSystem:
            mep_sys = elem.MEPSystem
            p_ab = mep_sys.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_ABBREVIATION_PARAM)
            if p_ab and p_ab.AsString():
                abbr = p_ab.AsString().strip()
            if not sys_name:
                sys_name = mep_sys.Name or ""

        if not sys_name:
            p_sn = elem.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_NAME_PARAM)
            if p_sn and p_sn.AsString():
                sys_name = p_sn.AsString().strip()
    except Exception:
        pass
    return abbr, sys_name, sys_class


def matches_filter(filter_str, abbr, sys_name):
    """Kiểm tra xem hệ thống có khớp với danh sách từ khóa trong filter_str không."""
    if not filter_str or not filter_str.strip():
        return True  # Để trống nghĩa là không giới hạn bộ lọc
    raw_keywords = filter_str.replace(";", ",").split(",")
    keywords = [k.strip().lower() for k in raw_keywords if k.strip()]
    if not keywords:
        return True
    combined = "{} {}".format(abbr or "", sys_name or "").lower()
    for kw in keywords:
        if kw in combined:
            return True
    return False


def get_pipe_dn_mm(pipe):
    """Lấy đường kính danh định DN (mm) của ống."""
    try:
        p_nom = pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
        if p_nom and p_nom.HasValue:
            return feet_to_mm(p_nom.AsDouble())
    except Exception:
        pass
    return 50.0


def get_duct_max_dim_mm(duct):
    """Lấy kích thước cạnh lớn nhất (mm) của ống gió."""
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


def get_insulation_map():
    """Map host Id.Value -> [Id cách nhiệt hiện có] (PipeInsulation + DuctInsulation)."""
    ins_map = {}
    for ins_class in (PipeInsulation, DuctInsulation):
        try:
            collector = (DB.FilteredElementCollector(doc)
                         .OfClass(ins_class)
                         .WhereElementIsNotElementType())
            for ins in collector:
                host_id = ins.HostElementId
                if host_id and host_id != DB.ElementId.InvalidElementId:
                    h_val = host_id.Value if hasattr(host_id, "Value") else host_id.IntegerValue
                    ins_map.setdefault(h_val, []).append(ins.Id)
        except Exception:
            pass
    return ins_map


def clear_existing_insulation(ins_map, host_id_val):
    """Xóa bỏ các lớp cách nhiệt cũ của host."""
    if host_id_val in ins_map:
        for ins_id in ins_map[host_id_val]:
            try:
                doc.Delete(ins_id)
            except Exception:
                pass
        ins_map[host_id_val] = []


def get_connected_fittings(elem):
    """Tìm tất cả phụ kiện (fitting) kết nối trực tiếp với đoạn ống hoặc ống gió."""
    fittings = {}
    is_pipe = isinstance(elem, Pipe)
    target_cat = int(DB.BuiltInCategory.OST_PipeFitting) if is_pipe else int(DB.BuiltInCategory.OST_DuctFitting)
    try:
        connectors = elem.ConnectorManager.Connectors
        for c in connectors:
            if not c.IsConnected:
                continue
            for ref in c.AllRefs:
                owner = ref.Owner
                if not owner or owner.Id == elem.Id or not isinstance(owner, DB.FamilyInstance):
                    continue
                cat = owner.Category
                if cat:
                    c_id_val = cat.Id.Value if hasattr(cat.Id, "Value") else cat.Id.IntegerValue
                    if c_id_val == target_cat:
                        f_id = owner.Id.Value if hasattr(owner.Id, "Value") else owner.Id.IntegerValue
                        fittings[f_id] = owner
    except Exception:
        pass
    return list(fittings.values())


def get_connected_pipes_or_ducts(fitting):
    """Tìm các đoạn Pipe hoặc Duct kết nối trực tiếp vào fitting."""
    curves = []
    try:
        conn_mgr = None
        if hasattr(fitting, "MEPModel") and fitting.MEPModel:
            conn_mgr = fitting.MEPModel.ConnectorManager
        elif hasattr(fitting, "ConnectorManager"):
            conn_mgr = fitting.ConnectorManager
            
        if conn_mgr and conn_mgr.Connectors:
            for c in conn_mgr.Connectors:
                if not c.IsConnected:
                    continue
                for ref in c.AllRefs:
                    owner = ref.Owner
                    if not owner or owner.Id == fitting.Id:
                        continue
                    if isinstance(owner, (Pipe, Duct)):
                        curves.append(owner)
    except Exception:
        pass
    return curves


class AutoInsulationWindow(forms.WPFWindow):
    def __init__(self, pipe_types, duct_types, mep_cfg):
        forms.WPFWindow.__init__(self, XAML_FILE)
        try:
            import pk_styles
            pk_styles.apply(self)
        except Exception:
            pass
        self.pipe_types = pipe_types
        self.duct_types = duct_types
        self.mep_cfg = mep_cfg

        # Controls mapping
        self.header_bar = self.FindName("HeaderBar")
        self.btn_close = self.FindName("btnClose")
        self.btn_ok = self.FindName("btnOk")
        self.btn_cancel = self.FindName("btnCancel")

        # Chilled Water
        self.lbl_pipe_filter = self.FindName("lblPipeFilter")
        self.lbl_pipe_type = self.FindName("lblPipeType")
        self.lbl_thick_dn25 = self.FindName("lblThickDN25")
        self.lbl_thick_dn50 = self.FindName("lblThickDN50")
        self.lbl_thick_dn100 = self.FindName("lblThickDN100")
        self.lbl_thick_dn150 = self.FindName("lblThickDN150")
        self.lbl_thick_dn200 = self.FindName("lblThickDN200")

        # Condensate
        self.lbl_cond_filter = self.FindName("lblCondFilter")
        self.lbl_cond_type = self.FindName("lblCondType")
        self.lbl_cond_thick = self.FindName("lblCondThick")

        # Duct
        self.lbl_duct_filter = self.FindName("lblDuctFilter")
        self.lbl_duct_type = self.FindName("lblDuctType")
        self.lbl_duct_small = self.FindName("lblDuctSmall")
        self.lbl_duct_med = self.FindName("lblDuctMed")
        self.lbl_duct_large = self.FindName("lblDuctLarge")

        # Options
        self.rb_indoor = self.FindName("rbIndoor")
        self.rb_outdoor = self.FindName("rbOutdoor")
        self.chk_include_fittings = self.FindName("chkIncludeFittings")
        self.chk_replace_existing = self.FindName("chkReplaceExisting")
        self.chk_skip_unmatched = self.FindName("chkSkipUnmatched")

        # Populate UI values
        self._populate_ui()

        # Events
        if self.header_bar:
            self.header_bar.MouseLeftButtonDown += self.on_drag_window
        if self.btn_close:
            self.btn_close.Click += self.on_cancel
        if self.rb_indoor:
            self.rb_indoor.Checked += self.on_area_changed
        if self.rb_outdoor:
            self.rb_outdoor.Checked += self.on_area_changed

        self.btn_ok.Click += self.on_ok
        self.btn_cancel.Click += self.on_cancel
        self.KeyDown += self.on_key_down

        self.is_confirmed = False

    def _populate_ui(self):
        # 1. Chilled Water Summary
        p_filter = self.mep_cfg.get("pipe_sys_filter", "CHWS, CHWR")
        self.lbl_pipe_filter.Text = p_filter or "<Tất cả hệ ống nước>"

        p_type = self.mep_cfg.get("default_insul_type", "")
        if not p_type and self.pipe_types:
            p_type = self.pipe_types[0][0]
        self.lbl_pipe_type.Text = p_type or "<Mặc định hệ thống>"

        # Update thickness values based on initial radio state
        self._update_thickness_display()

        # 2. Condensate Summary
        c_filter = self.mep_cfg.get("cond_sys_filter", "CD, CDP")
        self.lbl_cond_filter.Text = c_filter or "<Không lọc / Dùng chung>"
        c_type = self.mep_cfg.get("condensate_insul_type", "")
        if not c_type and self.pipe_types:
            c_type = self.pipe_types[0][0]
        self.lbl_cond_type.Text = c_type or p_type or "<Mặc định>"
        self.lbl_cond_thick.Text = "{} mm".format(self.mep_cfg.get("condensate_thickness_mm", 19.0))

        # 3. Duct Summary
        d_filter = self.mep_cfg.get("duct_sys_filter", "SAD, RAD, FAD, OAD")
        self.lbl_duct_filter.Text = d_filter or "<Tất cả hệ ống gió>"
        d_type = self.mep_cfg.get("duct_insul_type", "")
        if not d_type and self.duct_types:
            d_type = self.duct_types[0][0]
        self.lbl_duct_type.Text = d_type or "<Mặc định ống gió>"

        self.lbl_duct_small.Text = "{} mm".format(self.mep_cfg.get("duct_thick_small_mm", 25.0))
        self.lbl_duct_med.Text = "{} mm".format(self.mep_cfg.get("duct_thick_med_mm", 25.0))
        self.lbl_duct_large.Text = "{} mm".format(self.mep_cfg.get("duct_thick_large_mm", 38.0))
        rows = duct_wrapping_rules.configured_rows(self.mep_cfg)
        if rows is not None:
            from System.Windows import Visibility, TextWrapping
            self.lbl_duct_small.Parent.Parent.Parent.Visibility = Visibility.Collapsed
            active = [row for row in rows if any(row.get(key) not in (None, "")
                      for key in ("material", "thickness_mm", "system_filter"))]
            self.lbl_duct_filter.Text = u"; ".join(duct_wrapping_rules.text_type(row.get("system_filter") or u"Tất cả hệ") for row in active) or u"Chưa có dòng bọc hoạt động"
            self.lbl_duct_type.Text = u"\n".join(u"{} | {} → {} | {} mm/lớp {}".format(
                row.get('duct_type_name') or (u'Nhóm Type trong quy cách' if duct_type_rules.enabled(duct_type_rules.fabrication(self.mep_cfg)) else u'Tất cả Type'),
                row.get("system_filter") or u"Tất cả hệ",
                (u'Type EI theo bảng quy cách' if row.get('kind') == 'fire' and duct_type_rules.enabled(duct_type_rules.fabrication(self.mep_cfg)) else row.get("material") or u"Chưa chọn vật liệu"),
                row.get("thickness_mm") or u"Chưa nhập",
                (u'EI lấy từ Duct Type' if duct_type_rules.enabled(duct_type_rules.fabrication(self.mep_cfg)) else row.get("ei")) if row.get("kind") == "fire" else "") for row in active)
            self.lbl_duct_filter.TextWrapping = TextWrapping.Wrap
            self.lbl_duct_type.TextWrapping = TextWrapping.Wrap

        # 4. Khôi phục tùy chọn lần chạy trước từ AutoInsulation (fallback về MEP Config)
        ui_state = settings_manager.load_settings("AutoInsulation", {
            "is_outdoor": False,
            "include_fittings": bool(self.mep_cfg.get("include_fittings", True)),
            "replace_existing": bool(self.mep_cfg.get("replace_existing", True)),
            "skip_unmatched": False
        })
        if bool(ui_state.get("is_outdoor", False)):
            if self.rb_outdoor:
                self.rb_outdoor.IsChecked = True
        else:
            if self.rb_indoor:
                self.rb_indoor.IsChecked = True
        self._update_thickness_display()

        self.chk_include_fittings.IsChecked = bool(ui_state.get("include_fittings", True))
        self.chk_replace_existing.IsChecked = bool(ui_state.get("replace_existing", True))
        if self.chk_skip_unmatched:
            self.chk_skip_unmatched.IsChecked = bool(ui_state.get("skip_unmatched", False))

    def _update_thickness_display(self):
        is_outdoor = bool(self.rb_outdoor and self.rb_outdoor.IsChecked)
        if is_outdoor:
            self.lbl_thick_dn25.Text = "{} mm".format(self.mep_cfg.get("thick_out_dn25", 25.0))
            self.lbl_thick_dn50.Text = "{} mm".format(self.mep_cfg.get("thick_out_dn50", 32.0))
            self.lbl_thick_dn100.Text = "{} mm".format(self.mep_cfg.get("thick_out_dn100", 38.0))
            self.lbl_thick_dn150.Text = "{} mm".format(self.mep_cfg.get("thick_out_dn150", 50.0))
            self.lbl_thick_dn200.Text = "{} mm".format(self.mep_cfg.get("thick_out_dn200", 50.0))
        else:
            self.lbl_thick_dn25.Text = "{} mm".format(self.mep_cfg.get("thick_dn25", 19.0))
            self.lbl_thick_dn50.Text = "{} mm".format(self.mep_cfg.get("thick_dn50", 25.0))
            self.lbl_thick_dn100.Text = "{} mm".format(self.mep_cfg.get("thick_dn100", 32.0))
            th_dn150 = self.mep_cfg.get("thick_dn150", self.mep_cfg.get("thick_dn125", 38.0))
            self.lbl_thick_dn150.Text = "{} mm".format(th_dn150)
            self.lbl_thick_dn200.Text = "{} mm".format(self.mep_cfg.get("thick_dn200", 50.0))

    def on_area_changed(self, sender, args):
        self._update_thickness_display()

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
        settings_manager.save_settings("AutoInsulation", {
            "is_outdoor": bool(self.rb_outdoor and self.rb_outdoor.IsChecked),
            "include_fittings": bool(self.chk_include_fittings and self.chk_include_fittings.IsChecked),
            "replace_existing": bool(self.chk_replace_existing and self.chk_replace_existing.IsChecked),
            "skip_unmatched": bool(self.chk_skip_unmatched and self.chk_skip_unmatched.IsChecked)
        })
        self.is_confirmed = True
        self.Close()


def apply_duct_wrapping_rules(targets, duct_types, options, rows, ins_map, stats, specs=None):
    """Plan each host from explicit rules, then replace atomically per host."""
    hosts = {}
    for element in targets:
        if isinstance(element, Duct):
            hosts[element.Id.Value] = element
            if options.get("include_fittings", True):
                for fitting in get_connected_fittings(element):
                    hosts[fitting.Id.Value] = fitting
        elif options.get("include_fittings", True) and isinstance(element, DB.FamilyInstance):
            if element.Category and element.Category.Id.Value == int(DB.BuiltInCategory.OST_DuctFitting):
                hosts[element.Id.Value] = element
    plans = []
    for host_id, element in hosts.items():
        try:
            abbr, name, unused = get_system_info(element)
            typed = duct_type_rules.enabled(specs)
            context = duct_type_revit.context(doc, element, specs) if isinstance(element, Duct) else None
            # get_system_info returns the System Type name: rules chosen per System Type match it exactly.
            rule = duct_wrapping_rules.resolve(rows, abbr, name, context, name) if isinstance(element, Duct) or not typed else None
            if not isinstance(element, Duct):
                adjacent = [curve for curve in get_connected_pipes_or_ducts(element) if isinstance(curve, Duct)]
                adjacent_rules = []
                for curve in adjacent:
                    a, n, unused = get_system_info(curve)
                    candidate = duct_wrapping_rules.resolve(rows, a, n, duct_type_revit.context(doc, curve, specs), n)
                    if candidate not in adjacent_rules:
                        adjacent_rules.append(candidate)
                if len(adjacent_rules) > 1:
                    raise ValueError(u"Phụ kiện nối các ống có điều kiện bọc khác nhau.")
                if adjacent_rules:
                    if rule is not None and rule != adjacent_rules[0]:
                        raise ValueError(u"Điều kiện của phụ kiện khác ống kết nối.")
                    rule = adjacent_rules[0]
                elif typed:
                    raise ValueError(u'Phụ kiện chưa nối Duct; không thể suy Duct Type từ Family co.')
            if rule is None:
                stats["skipped_unmatched"] += 1
                continue
            type_id = duct_wrapping_rules.insulation_type_id(rule, duct_types, typed_fire=typed)
            plans.append((host_id, element, type_id, rule["thickness_mm"]))
        except Exception as ex:
            stats["errors"].append(u"Duct/ fitting {}: {}".format(host_id, ex))
    for host_id, element, type_id, thickness in plans:
        existing = list(ins_map.get(host_id, []))
        if existing and not options.get("replace_existing", True):
            stats["skipped_existing"] += 1
            continue
        sub = DB.SubTransaction(doc)
        sub.Start()
        try:
            for old_id in existing:
                doc.Delete(old_id)
            new_insulation = DuctInsulation.Create(doc, element.Id, type_id, mm_to_feet(thickness))
            doc.Regenerate()
            if sub.Commit() != DB.TransactionStatus.Committed:
                raise ValueError(u"Không thể hoàn tất bọc đối tượng.")
            ins_map[host_id] = [new_insulation.Id]
            stats["ducts" if isinstance(element, Duct) else "fittings"] += 1
            if existing:
                stats["replaced"] += 1
        except Exception as ex:
            if sub.GetStatus() == DB.TransactionStatus.Started:
                sub.RollBack()
            stats["errors"].append(u"Duct/ fitting {}: {}".format(host_id, ex))


def _apply_insulation_subtx(
    ins_map,
    host_val,
    elem_id,
    type_id,
    thickness_ft,
    create_fn,
    replace_existing,
    stats,
    count_key,
    warn_label="Insulation",
    count_skipped=True,
    count_replaced=True,
    record_error=True,
):
    """Xóa lớp bảo ôn cũ và bọc lớp mới trong một SubTransaction để bảo toàn dữ liệu nếu Create lỗi."""
    existing = list(ins_map.get(host_val, []))
    if existing and not replace_existing:
        if count_skipped:
            stats["skipped_existing"] += 1
        return False

    sub = DB.SubTransaction(doc)
    start_status = sub.Start()
    if hasattr(DB, "TransactionStatus") and start_status is not None and start_status != DB.TransactionStatus.Started:
        msg = "{}: không thể khởi tạo SubTransaction ({}).".format(warn_label, start_status)
        if record_error:
            stats["errors"].append(msg)
        else:
            logger.warn(msg)
        return False
    try:
        if existing:
            clear_existing_insulation(ins_map, host_val)
        new_ins = create_fn(doc, elem_id, type_id, thickness_ft)
        doc.Regenerate()
        commit_status = sub.Commit()
        if hasattr(DB, "TransactionStatus") and commit_status is not None and commit_status != DB.TransactionStatus.Committed:
            raise ValueError("SubTransaction không được xác nhận ({}).".format(commit_status))
        ins_map[host_val] = [new_ins.Id]
        stats[count_key] += 1
        if existing and count_replaced:
            stats["replaced"] += 1
        return True
    except Exception as ex:
        if hasattr(sub, "GetStatus") and hasattr(DB, "TransactionStatus"):
            if sub.GetStatus() == DB.TransactionStatus.Started:
                sub.RollBack()
        elif hasattr(sub, "HasStarted") and sub.HasStarted():
            sub.RollBack()
        if existing:
            ins_map[host_val] = existing
        msg = "{}: {}".format(warn_label, ex)
        if record_error:
            stats["errors"].append(msg)
        else:
            logger.warn(msg)
        return False


def run_auto_insulation(targets, pipe_types, duct_types, options, mep_cfg):
    # Validate the new container before opening a model transaction.
    duct_wrapping_rules.configured_rows(mep_cfg)
    try:
        with revit.TransactionGroup("Pykhang Auto MEP Insulation"):
            return _run_auto_insulation(targets, pipe_types, duct_types, options, mep_cfg)
    except Exception as ex:
        forms.alert(u"Lỗi khi bọc bảo ôn: {}".format(ex), title="Pykhang Auto MEP Insulation", warn_icon=True)


def _run_auto_insulation(targets, pipe_types, duct_types, options, mep_cfg):
    """Thực thi bọc bảo ôn tự động theo ma trận BIM Spec trong MEP Config."""
    t = DB.Transaction(doc, "Pykhang Auto MEP Insulation")
    t_opt = t.GetFailureHandlingOptions()
    t_opt.SetFailuresPreprocessor(WarningSwallower())
    t.SetFailureHandlingOptions(t_opt)
    t.Start()

    stats = {
        "chilled_pipes": 0,
        "condensate_pipes": 0,
        "ducts": 0,
        "fittings": 0,
        "replaced": 0,
        "skipped_unmatched": 0,
        "skipped_existing": 0,
        "errors": []
    }

    is_outdoor = options.get("is_outdoor", False)
    replace_existing = options.get("replace_existing", True)
    include_fittings = options.get("include_fittings", True)
    skip_unmatched = options.get("skip_unmatched", True)

    # Lấy thông số cấu hình MEP Config
    p_filter = mep_cfg.get("pipe_sys_filter", "CHWS, CHWR")
    c_filter = mep_cfg.get("cond_sys_filter", "CD, CDP")
    d_filter = mep_cfg.get("duct_sys_filter", "SAD, RAD, FAD, OAD")

    # Giải mã Type ID tương ứng
    chilled_type_id = resolve_type_id(mep_cfg.get("default_insul_type", ""), pipe_types)
    cond_type_id = resolve_type_id(mep_cfg.get("condensate_insul_type", ""), pipe_types) or chilled_type_id
    duct_type_id = resolve_type_id(mep_cfg.get("duct_insul_type", ""), duct_types)

    cond_thick_mm = float(mep_cfg.get("condensate_thickness_mm", 19.0))
    default_th_mm = float(mep_cfg.get("default_thickness_mm", 25.0))
    use_fallback = bool(mep_cfg.get("use_fallback", True))

    # Bản đồ cách nhiệt hiện hữu
    ins_map = get_insulation_map()

    # Danh sách gom fitting kề cận để bọc đồng bộ: {fitting_id: (fitting, type_id, create_fn, th_ft)}
    pending_fittings = {}
    wrapping_rows = duct_wrapping_rules.configured_rows(mep_cfg)

    try:
        # ==================== 1. XỬ LÝ ĐOẠN ỐNG NƯỚC (PIPE) ====================
        for elem in [e for e in targets if isinstance(e, Pipe)]:
            host_val = elem.Id.Value if hasattr(elem.Id, "Value") else elem.Id.IntegerValue
            abbr, sys_name, _ = get_system_info(elem)

            is_condensate = False
            is_chilled = False

            # Kiểm tra hệ thống nước ngưng trước
            if c_filter and matches_filter(c_filter, abbr, sys_name):
                is_condensate = True
            elif matches_filter(p_filter, abbr, sys_name):
                is_chilled = True
            elif not skip_unmatched and use_fallback:
                is_chilled = True  # Áp dụng fallback nếu người dùng cho phép bọc ngoài hệ

            if not is_condensate and not is_chilled:
                stats["skipped_unmatched"] += 1
                continue

            # Xác định Type ID và Độ dày (mm)
            if is_condensate:
                type_id = cond_type_id
                thick_mm = cond_thick_mm
            else:
                type_id = chilled_type_id
                dn_mm = get_pipe_dn_mm(elem)
                if is_outdoor:
                    if dn_mm <= 25:
                        thick_mm = float(mep_cfg.get("thick_out_dn25", 25.0))
                    elif dn_mm <= 50:
                        thick_mm = float(mep_cfg.get("thick_out_dn50", 32.0))
                    elif dn_mm <= 100:
                        thick_mm = float(mep_cfg.get("thick_out_dn100", 38.0))
                    elif dn_mm <= 150:
                        thick_mm = float(mep_cfg.get("thick_out_dn150", 50.0))
                    else:
                        thick_mm = float(mep_cfg.get("thick_out_dn200", 50.0))
                else:
                    if dn_mm <= 25:
                        thick_mm = float(mep_cfg.get("thick_dn25", 19.0))
                    elif dn_mm <= 50:
                        thick_mm = float(mep_cfg.get("thick_dn50", 25.0))
                    elif dn_mm <= 100:
                        thick_mm = float(mep_cfg.get("thick_dn100", 32.0))
                    elif dn_mm <= 150:
                        thick_mm = float(mep_cfg.get("thick_dn150", mep_cfg.get("thick_dn125", 38.0)))
                    else:
                        thick_mm = float(mep_cfg.get("thick_dn200", 50.0))

            if thick_mm <= 0 or not type_id:
                continue

            # Xử lý cách nhiệt cũ và bọc mới trong SubTransaction
            th_ft = mm_to_feet(thick_mm)
            pipe_key = "condensate_pipes" if is_condensate else "chilled_pipes"
            if not _apply_insulation_subtx(
                ins_map,
                host_val,
                elem.Id,
                type_id,
                th_ft,
                PipeInsulation.Create,
                replace_existing,
                stats,
                pipe_key,
                warn_label="Pipe Id {}".format(host_val),
            ):
                continue

            # Gom fitting liên kết
            if include_fittings:
                for f in get_connected_fittings(elem):
                    f_val = f.Id.Value if hasattr(f.Id, "Value") else f.Id.IntegerValue
                    if f_val in pending_fittings:
                        prev_th = pending_fittings[f_val][3]
                        if th_ft > prev_th:
                            pending_fittings[f_val] = (f, type_id, PipeInsulation.Create, th_ft)
                    else:
                        pending_fittings[f_val] = (f, type_id, PipeInsulation.Create, th_ft)

        # ==================== 2. XỬ LÝ ĐOẠN ỐNG GIÓ (DUCT) ====================
        if wrapping_rows is not None:
            apply_duct_wrapping_rules(targets, duct_types, options, wrapping_rows, ins_map, stats, duct_type_rules.fabrication(mep_cfg))
        for elem in [e for e in targets if isinstance(e, Duct) and wrapping_rows is None]:
            host_val = elem.Id.Value if hasattr(elem.Id, "Value") else elem.Id.IntegerValue
            abbr, sys_name, _ = get_system_info(elem)

            if not matches_filter(d_filter, abbr, sys_name):
                if skip_unmatched:
                    stats["skipped_unmatched"] += 1
                    continue

            max_dim = get_duct_max_dim_mm(elem)
            if max_dim <= 400:
                thick_mm = float(mep_cfg.get("duct_thick_small_mm", 25.0))
            elif max_dim <= 800:
                thick_mm = float(mep_cfg.get("duct_thick_med_mm", 25.0))
            else:
                thick_mm = float(mep_cfg.get("duct_thick_large_mm", 38.0))

            if thick_mm <= 0 or not duct_type_id:
                continue

            # Xử lý cách nhiệt cũ và bọc mới trong SubTransaction
            th_ft = mm_to_feet(thick_mm)
            if not _apply_insulation_subtx(
                ins_map,
                host_val,
                elem.Id,
                duct_type_id,
                th_ft,
                DuctInsulation.Create,
                replace_existing,
                stats,
                "ducts",
                warn_label="Duct Id {}".format(host_val),
            ):
                continue

            # Gom fitting ống gió liên kết
            if include_fittings:
                for f in get_connected_fittings(elem):
                    f_val = f.Id.Value if hasattr(f.Id, "Value") else f.Id.IntegerValue
                    if f_val in pending_fittings:
                        prev_th = pending_fittings[f_val][3]
                        if th_ft > prev_th:
                            pending_fittings[f_val] = (f, duct_type_id, DuctInsulation.Create, th_ft)
                    else:
                        pending_fittings[f_val] = (f, duct_type_id, DuctInsulation.Create, th_ft)

        # ==================== 3. XỬ LÝ PHỤ KIỆN (FITTINGS) ====================
        if include_fittings:
            # A. Fittings liên kết kề cận từ các ống/ống gió hợp lệ đã bọc
            for f_val, (f_elem, type_id, create_fn, th_ft) in pending_fittings.items():
                _apply_insulation_subtx(
                    ins_map,
                    f_val,
                    f_elem.Id,
                    type_id,
                    th_ft,
                    create_fn,
                    replace_existing,
                    stats,
                    "fittings",
                    warn_label="Fitting insulation note",
                    count_skipped=False,
                    count_replaced=False,
                    record_error=False,
                )

            # B. Fittings được người dùng quét chọn trực tiếp mà chưa nằm trong pending_fittings
            for f_elem in [e for e in targets if isinstance(e, DB.FamilyInstance)]:
                f_val = f_elem.Id.Value if hasattr(f_elem.Id, "Value") else f_elem.Id.IntegerValue
                if f_val in pending_fittings:
                    continue

                cat = f_elem.Category
                if not cat:
                    continue
                c_val = cat.Id.Value if hasattr(cat.Id, "Value") else cat.Id.IntegerValue
                is_pipe_fit = (c_val == int(DB.BuiltInCategory.OST_PipeFitting))
                is_duct_fit = (c_val == int(DB.BuiltInCategory.OST_DuctFitting))
                if is_duct_fit and wrapping_rows is not None:
                    continue  # Already planned against the new per-row wrapping rules.

                if not is_pipe_fit and not is_duct_fit:
                    continue

                # Tìm các đoạn ống hoặc ống gió kết nối trực tiếp với fitting này
                connected_curves = get_connected_pipes_or_ducts(f_elem)

                target_type_id = None
                target_thick_mm = 0.0
                create_fn = PipeInsulation.Create if is_pipe_fit else DuctInsulation.Create

                if connected_curves:
                    # Kiểm tra xem có đoạn ống/ống gió kết nối nào thuộc hệ thống được phép bọc không
                    eligible_curve = None
                    for curve in connected_curves:
                        abbr_c, sys_name_c, _ = get_system_info(curve)
                        if isinstance(curve, Pipe):
                            if c_filter and matches_filter(c_filter, abbr_c, sys_name_c):
                                eligible_curve = curve
                                target_type_id = cond_type_id
                                target_thick_mm = cond_thick_mm
                                break
                            elif matches_filter(p_filter, abbr_c, sys_name_c):
                                eligible_curve = curve
                                target_type_id = chilled_type_id
                                dn_mm = get_pipe_dn_mm(curve)
                                if is_outdoor:
                                    if dn_mm <= 25:
                                        target_thick_mm = float(mep_cfg.get("thick_out_dn25", 25.0))
                                    elif dn_mm <= 50:
                                        target_thick_mm = float(mep_cfg.get("thick_out_dn50", 32.0))
                                    elif dn_mm <= 100:
                                        target_thick_mm = float(mep_cfg.get("thick_out_dn100", 38.0))
                                    elif dn_mm <= 150:
                                        target_thick_mm = float(mep_cfg.get("thick_out_dn150", 50.0))
                                    else:
                                        target_thick_mm = float(mep_cfg.get("thick_out_dn200", 50.0))
                                else:
                                    if dn_mm <= 25:
                                        target_thick_mm = float(mep_cfg.get("thick_dn25", 19.0))
                                    elif dn_mm <= 50:
                                        target_thick_mm = float(mep_cfg.get("thick_dn50", 25.0))
                                    elif dn_mm <= 100:
                                        target_thick_mm = float(mep_cfg.get("thick_dn100", 32.0))
                                    elif dn_mm <= 150:
                                        target_thick_mm = float(mep_cfg.get("thick_dn150", mep_cfg.get("thick_dn125", 38.0)))
                                    else:
                                        target_thick_mm = float(mep_cfg.get("thick_dn200", 50.0))
                                break
                        elif isinstance(curve, Duct):
                            if matches_filter(d_filter, abbr_c, sys_name_c):
                                eligible_curve = curve
                                target_type_id = duct_type_id
                                max_dim = get_duct_max_dim_mm(curve)
                                if max_dim <= 400:
                                    target_thick_mm = float(mep_cfg.get("duct_thick_small_mm", 25.0))
                                elif max_dim <= 800:
                                    target_thick_mm = float(mep_cfg.get("duct_thick_med_mm", 25.0))
                                else:
                                    target_thick_mm = float(mep_cfg.get("duct_thick_large_mm", 38.0))
                                break

                    # NẾU TẤT CẢ ỐNG KẾT NỐI KHÔNG KHỚP HỆ THỐNG (VÍ DỤ ỐNG PCCC, CẤP THOÁT NƯỚC) -> BỎ QUA FITTING!
                    if not eligible_curve:
                        stats["skipped_unmatched"] += 1
                        continue
                else:
                    # Fitting rời rạc không nối ống: kiểm tra system info của chính fitting
                    abbr_f, sys_name_f, _ = get_system_info(f_elem)
                    is_match = False
                    if is_pipe_fit:
                        if c_filter and matches_filter(c_filter, abbr_f, sys_name_f):
                            target_type_id = cond_type_id
                            target_thick_mm = cond_thick_mm
                            is_match = True
                        elif matches_filter(p_filter, abbr_f, sys_name_f):
                            target_type_id = chilled_type_id
                            target_thick_mm = default_th_mm
                            is_match = True
                    elif is_duct_fit:
                        if matches_filter(d_filter, abbr_f, sys_name_f):
                            target_type_id = duct_type_id
                            target_thick_mm = float(mep_cfg.get("duct_thick_med_mm", 25.0))
                            is_match = True

                    if not is_match:
                        stats["skipped_unmatched"] += 1
                        continue

                if target_thick_mm <= 0 or not target_type_id:
                    continue

                th_ft = mm_to_feet(target_thick_mm)
                _apply_insulation_subtx(
                    ins_map,
                    f_val,
                    f_elem.Id,
                    target_type_id,
                    th_ft,
                    create_fn,
                    replace_existing,
                    stats,
                    "fittings",
                    warn_label="Direct fitting insulation note",
                    record_error=False,
                )

        if t.Commit() != DB.TransactionStatus.Committed:
            raise ValueError(u"Transaction bọc bảo ôn không hoàn tất; đã hủy thay đổi.")

        # ==================== BÁO CÁO THỐNG KÊ CHI TIẾT ====================
        total_created = stats["chilled_pipes"] + stats["condensate_pipes"] + stats["ducts"] + stats["fittings"]
        area_txt = "Ngoài trời / Trục kỹ thuật" if is_outdoor else "Trong nhà / Điều hòa"

        msg = (
            "KẾT QUẢ BỌC BẢO ÔN TỰ ĐỘNG (CHUẨN MEP CONFIG):\n"
            "=========================================\n"
            "• Chế độ khu vực thi công: {}\n"
            "• Tổng số đối tượng được bọc: {}\n"
            "  - Ống Nước Lạnh (Chilled Water): {} đoạn ống\n"
            "  - Ống Nước Ngưng (Condensate): {} đoạn ống\n"
            "  - Ống Gió (Ducts): {} đoạn ống gió\n"
            "  - Phụ kiện liên kết (Fittings): {} cái\n"
            "• Thay thế lớp bảo ôn cũ: {} đối tượng\n"
            "• Bỏ qua (Không khớp bộ lọc hệ thống): {} đối tượng\n"
            "• Bỏ qua (Đã có bảo ôn hiện hữu): {} đối tượng\n"
            "=========================================\n"
            "Mô hình Revit đã được cập nhật chuẩn xác!"
        ).format(
            area_txt,
            total_created,
            stats["chilled_pipes"],
            stats["condensate_pipes"],
            stats["ducts"],
            stats["fittings"],
            stats["replaced"],
            stats["skipped_unmatched"],
            stats["skipped_existing"]
        )

        if stats["errors"]:
            msg += u"\n\nCác đối tượng không bọc được:\n" + u"\n".join(stats["errors"][:15])
            if len(stats["errors"]) > 15:
                msg += u"\nCòn {} lỗi khác.".format(len(stats["errors"]) - 15)
        forms.alert(msg, title="Pykhang Auto MEP Insulation")

    except Exception as ex:
        if t.GetStatus() == DB.TransactionStatus.Started:
            t.RollBack()
        raise


def main():
    if not doc or not uidoc:
        forms.alert("Vui lòng mở một dự án Revit trước khi chạy lệnh.", title="Pykhang Auto MEP Insulation")
        return

    pipe_types = collect_insulation_types(PipeInsulationType)
    duct_types = collect_insulation_types(DuctInsulationType)

    if not pipe_types and not duct_types:
        forms.alert(
            "Không tìm thấy bất kỳ Type bảo ôn nào (Pipe / Duct Insulation Type) trong dự án.\n"
            "Vui lòng nạp hoặc tạo ít nhất một Type bảo ôn trong Revit trước khi chạy lệnh.",
            title="Pykhang Auto MEP Insulation",
            warn_icon=True
        )
        return

    mep_cfg = settings_manager.load_settings("MepConfig", {})
    mep_cfg = duct_joint_project.overlay(doc, mep_cfg)

    win = AutoInsulationWindow(pipe_types, duct_types, mep_cfg)
    win.ShowDialog()

    if not win.is_confirmed:
        return

    options = {
        "is_outdoor": bool(win.rb_outdoor and win.rb_outdoor.IsChecked),
        "replace_existing": bool(win.chk_replace_existing.IsChecked),
        "include_fittings": bool(win.chk_include_fittings.IsChecked),
        "skip_unmatched": bool(win.chk_skip_unmatched.IsChecked)
    }

    # Lấy đối tượng đang chọn hoặc nhắc quét chọn
    targets = []
    for eid in uidoc.Selection.GetElementIds():
        elem = doc.GetElement(eid)
        if isinstance(elem, (Pipe, Duct)):
            targets.append(elem)
        elif isinstance(elem, DB.FamilyInstance):
            cat = elem.Category
            if cat:
                c_val = cat.Id.Value if hasattr(cat.Id, "Value") else cat.Id.IntegerValue
                if c_val in [int(DB.BuiltInCategory.OST_PipeFitting), int(DB.BuiltInCategory.OST_DuctFitting)]:
                    targets.append(elem)

    if not targets:
        try:
            refs = uidoc.Selection.PickObjects(
                UI.Selection.ObjectType.Element,
                MepElementAndFittingFilter(),
                "Quét chọn toàn bộ các tuyến ống, ống gió và phụ kiện cần bọc bảo ôn (Nhấn Finish):"
            )
            targets = [doc.GetElement(r.ElementId) for r in refs]
        except OperationCanceledException:
            return

    if not targets:
        forms.alert("Chưa chọn tuyến ống, ống gió hoặc phụ kiện nào.", title="Pykhang Auto MEP Insulation")
        return

    run_auto_insulation(targets, pipe_types, duct_types, options, mep_cfg)


if __name__ == "__main__":
    main()
