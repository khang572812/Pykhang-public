# -*- coding: utf-8 -*-
__title__ = "MEP\nBypass"
__doc__ = "Bắc cầu tránh dầm & giật cấp cao độ cho Ống gió, Ống nước, Thang máng cáp.\n" \
          "- Chế độ 1: Cut Down / Cut Up (Uốn cầu tránh vật cản - 4 cút)\n" \
          "- Chế độ 2: Move Down / Move Up (Giật cấp cả nhánh, giữ kết nối - 2 cút)\n" \
          "Hỗ trợ: Ống gió (Duct), Ống nước (Pipe), Thang máng cáp (Cable Tray / Conduit)."
__author__ = "Pykhang"

import math
import os

from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Mechanical import Duct, MechanicalUtils
from Autodesk.Revit.DB.Plumbing import Pipe, PlumbingUtils
from Autodesk.Revit.DB.Electrical import CableTray, Conduit
import conn_utils
import settings_manager
from unit_converter import mm_to_feet
import hvac_connection_rules as rules
import hvac_connection_revit as revit_utils
import mep_graph
import elbow_probe
import turn_runner
from System.Collections.Generic import List

logger = script.get_logger()
uidoc = revit.uidoc
doc = revit.doc

XAML_FILE = os.path.join(os.path.dirname(__file__), "DuctBypass.xaml")
ANGLES = [30.0, 45.0, 60.0, 90.0]

# Hai mặt phẳng dùng chung engine:
#   "vertical"   = MEP Bypass (lên/xuống, offset theo trục Z)
#   "horizontal" = MEP Left-Right (trái/phải trên mặt bằng, offset vuông góc ống theo phương ngang)
# Dấu offset: + = lên / trái, - = xuống / phải. Trái/phải tính khi nhìn từ trên xuống,
# đi theo chiều Click 1 -> Click 2.
PLANE_TEXT = {
    "vertical": {
        "title": u"MEP Bypass",
        "header": u"MEP Bypass & Up-Down",
        "settings": "DuctBypass",
        "modes": [u"Tránh xuống", u"Tránh lên", u"Giật xuống", u"Giật lên", u"Nối 2 ống"],
        "tips": [u"Tránh dầm xuống (Cut Down) - phím 1", u"Tránh vật cản lên (Cut Up) - phím 2",
                 u"Giật cấp xuống (Move Down) - phím 3", u"Giật cấp lên (Move Up) - phím 4",
                 u"Nối 2 ống hở sẵn (song song, lệch cao độ) - phím 5"],
        "obstacles": [u"DẦM", u"VẬT CẢN", u"DẦM", u"VẬT CẢN"],
        "captions": [
            u"Cut Down: Cắt ống/máng, uốn cầu hạ xuống tránh dầm (4 cút).",
            u"Cut Up: Cắt ống/máng, uốn cầu nâng lên vượt vật cản (4 cút).",
            u"Move Down: Cắt 1 điểm, hạ cả nhánh phía Click 2 một khoảng Offset, giữ kết nối (2 cút).",
            u"Move Up: Cắt 1 điểm, nâng cả nhánh phía Click 2 một khoảng Offset, giữ kết nối (2 cút).",
            u"Nối 2 ống hở: click gần 2 đầu hở, tự kéo dài/cắt và thêm đoạn chếch (2 cút).",
        ],
        "tx": [u"MEP Cut Bypass", u"MEP Move Up-Down", u"MEP Join Open Ends"],
    },
    "horizontal": {
        "title": u"MEP Left-Right",
        "header": u"MEP Left-Right (mặt bằng)",
        "settings": "MEPLeftRight",
        "modes": [u"Tránh phải", u"Tránh trái", u"Giật phải", u"Giật trái", u"Nối 2 ống"],
        "tips": [u"Uốn cầu sang PHẢI tránh cột/vật cản (4 cút) - phím 1",
                 u"Uốn cầu sang TRÁI tránh cột/vật cản (4 cút) - phím 2",
                 u"Dời đoạn sau sang PHẢI (2 cút) - phím 3", u"Dời đoạn sau sang TRÁI (2 cút) - phím 4",
                 u"Nối 2 ống hở sẵn (song song, lệch trái/phải) - phím 5"],
        "obstacles": [u"CỘT", u"VẬT CẢN", u"CỘT", u"VẬT CẢN"],
        "captions": [
            u"Nhìn từ trên, đi Click 1 → 2: uốn cầu sang PHẢI (4 cút).",
            u"Nhìn từ trên, đi Click 1 → 2: uốn cầu sang TRÁI (4 cút).",
            u"Cắt tại Click 1, dời cả nhánh phía Click 2 sang PHẢI (2 cút).",
            u"Cắt tại Click 1, dời cả nhánh phía Click 2 sang TRÁI (2 cút).",
            u"Nối 2 ống hở: click gần 2 đầu hở, tự kéo dài/cắt và thêm đoạn chếch (2 cút).",
        ],
        "tx": [u"MEP Cut Left-Right", u"MEP Move Left-Right", u"MEP Join Open Ends"],
    },
}
APP_TITLE = PLANE_TEXT["vertical"]["title"]


def offset_direction(plane, p1, p2):
    """Vector đơn vị của chiều offset dương (lên / trái). None nếu không xác định được."""
    if plane != "horizontal":
        return DB.XYZ.BasisZ
    walk = DB.XYZ(p2.X - p1.X, p2.Y - p1.Y, 0.0)
    if walk.GetLength() < 1e-6:
        return None  # ống đứng: không có phương ngang theo chiều đi
    # Nhìn từ trên xuống, đi theo walk: bên trái = Z x walk
    return DB.XYZ.BasisZ.CrossProduct(walk.Normalize())


def get_id_val(eid):
    """Lấy giá trị số nguyên của ElementId, tương thích mọi phiên bản Revit 2019-2026+."""
    if eid is None:
        return -1
    if hasattr(eid, "Id"):
        eid = eid.Id
    if hasattr(eid, "Value"):
        return int(eid.Value)
    return int(eid.IntegerValue)


class BypassError(Exception):
    """Lỗi do điều kiện đầu vào, hiển thị thông báo thân thiện cho người dùng."""
    pass


class OffsetWindow(forms.WPFWindow):
    def __init__(self, plane="vertical"):
        forms.WPFWindow.__init__(self, XAML_FILE)
        self.plane = plane if plane in PLANE_TEXT else "vertical"
        self.text = PLANE_TEXT[self.plane]
        try:
            import pk_styles
            pk_styles.apply(self)
        except Exception:
            pass

        self.header_bar = self.FindName("HeaderBar")
        self.btn_close = self.FindName("btnClose")
        # Nút chọn trải phẳng (thay ComboBox): thứ tự = chỉ số lưu trong settings
        self.mode_buttons = [self.FindName(n) for n in ("rbCutDown", "rbCutUp", "rbMoveDown", "rbMoveUp", "rbJoin")]
        self.angle_buttons = [self.FindName(n) for n in ("rbA30", "rbA45", "rbA60", "rbA90", "rbAOther")]
        self.txtOtherAngle = self.FindName("txtOtherAngle")
        self.txtOffset = self.FindName("txtOffset")
        self.btnOk = self.FindName("btnOk")
        self.btnCancel = self.FindName("btnCancel")

        # Vector Canvases & Caption
        self.cvCutDown = self.FindName("cvCutDown")
        self.cvCutUp = self.FindName("cvCutUp")
        self.cvMoveDown = self.FindName("cvMoveDown")
        self.cvMoveUp = self.FindName("cvMoveUp")
        self.cvJoin = self.FindName("cvJoin")
        self.txtCaption = self.FindName("txtCaption")

        # Khôi phục cấu hình người dùng lần trước (Erik Frits Pattern)
        self._apply_plane_text()
        self.settings = settings_manager.load_settings(self.text["settings"], {
            "cbOption": 0,          # 0: Cut Down, 1: Cut Up, 2: Move Down, 3: Move Up, 4: Join
            "cbAngle": 1,           # 45°
            "txtOtherAngle": "20",
            "txtOffset": "300"
        })
        self._check(self.mode_buttons, self.settings.get("cbOption", 0), 0)
        self._check(self.angle_buttons, self.settings.get("cbAngle", 1), 1)
        self.txtOtherAngle.Text = str(self.settings.get("txtOtherAngle", "20"))
        self.txtOffset.Text = str(self.settings.get("txtOffset", "300"))
        self.txtOtherAngle.IsEnabled = (self.angle_index() == 4)

        # Cập nhật hiển thị sơ đồ ban đầu
        self.update_scheme_preview(self.mode_index())

        # Đăng ký sự kiện tương tác giao diện
        if self.header_bar:
            self.header_bar.MouseLeftButtonDown += self.on_drag_window
        if self.btn_close:
            self.btn_close.Click += self.on_cancel
        for rb in self.mode_buttons:
            rb.Checked += self.on_option_changed
        for rb in self.angle_buttons:
            rb.Checked += self.on_angle_changed
        self.btnOk.Click += self.on_ok
        self.btnCancel.Click += self.on_cancel
        self.KeyDown += self.on_key_down

        # Tự động chọn bôi đen text khi click vào ô nhập
        self.txtOffset.GotFocus += self.on_got_focus
        self.txtOtherAngle.GotFocus += self.on_got_focus

        self.is_confirmed = False
        self.offset_mm = 0.0
        self.angle_deg = 45.0
        self.mode = "cut"  # "cut", "move" hoặc "join"

    def _apply_plane_text(self):
        t = self.text
        self.Title = t["header"]
        title_block = self.FindName("txtTitle")
        if title_block is not None:
            title_block.Text = t["header"]
        for i in range(len(self.mode_buttons)):
            lbl = self.FindName("lblMode{}".format(i))
            if lbl is not None:
                lbl.Text = t["modes"][i]
            self.mode_buttons[i].ToolTip = t["tips"][i]
            obs = self.FindName("lblObs{}".format(i))
            if obs is not None and i < len(t["obstacles"]):
                obs.Text = t["obstacles"][i]

    @staticmethod
    def _check(buttons, idx, default):
        try:
            idx = int(idx)
        except (TypeError, ValueError):
            idx = default
        if not 0 <= idx < len(buttons):
            idx = default
        buttons[idx].IsChecked = True

    @staticmethod
    def _checked_index(buttons):
        for i, rb in enumerate(buttons):
            if rb.IsChecked:
                return i
        return 0

    def mode_index(self):
        return self._checked_index(self.mode_buttons)

    def angle_index(self):
        return self._checked_index(self.angle_buttons)

    def update_scheme_preview(self, idx):
        try:
            from System.Windows import Visibility
            canvases = [self.cvCutDown, self.cvCutUp, self.cvMoveDown, self.cvMoveUp, self.cvJoin]
            # Nối 2 ống: Offset lấy từ hình học thực tế, không cần nhập
            self.txtOffset.IsEnabled = (idx != 4)
            for i, cv in enumerate(canvases):
                if cv:
                    cv.Visibility = Visibility.Visible if i == idx else Visibility.Collapsed

            captions = self.text["captions"]
            if self.txtCaption and 0 <= idx < len(captions):
                self.txtCaption.Text = captions[idx]
        except Exception:
            pass

    def on_drag_window(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def on_key_down(self, sender, args):
        try:
            from System.Windows.Input import Key
            from System.Windows.Controls import TextBox
            if args.Key == Key.Escape:
                self.on_cancel(sender, args)
            elif not isinstance(args.OriginalSource, TextBox) and args.Key in (Key.D1, Key.D2, Key.D3, Key.D4, Key.D5,
                                                                               Key.NumPad1, Key.NumPad2, Key.NumPad3, Key.NumPad4, Key.NumPad5):
                # Phím 1-5 chọn nhanh thao tác (khi không gõ trong ô nhập)
                order = (Key.D1, Key.D2, Key.D3, Key.D4, Key.D5,
                         Key.NumPad1, Key.NumPad2, Key.NumPad3, Key.NumPad4, Key.NumPad5)
                self.mode_buttons[order.index(args.Key) % 5].IsChecked = True
                args.Handled = True
            elif args.Key == Key.Return or args.Key == Key.Enter:
                self.on_ok(sender, args)
        except Exception:
            pass

    def on_got_focus(self, sender, args):
        try:
            sender.SelectAll()
        except Exception:
            pass

    def on_option_changed(self, sender, args):
        self.update_scheme_preview(self.mode_index())

    def on_angle_changed(self, sender, args):
        is_other = (self.angle_index() == 4)
        self.txtOtherAngle.IsEnabled = is_other
        if is_other:
            self.txtOtherAngle.Focus()

    def on_ok(self, sender, args):
        is_join = (self.mode_index() == 4)
        try:
            if is_join:
                raise StopIteration()  # Nối 2 ống không dùng Offset nhập tay
            raw_offset = float(self.txtOffset.Text.replace(",", "."))
            if not rules.is_finite_number(raw_offset):
                raise ValueError()
            offset = abs(raw_offset)
        except StopIteration:
            offset = 0.0
        except ValueError:
            forms.alert("Khoảng cách Offset phải là số hữu hạn.", title=APP_TITLE)
            return
        if not is_join and (offset < 10.0 or offset > 20000.0):
            forms.alert("Khoảng cách Offset phải nằm trong khoảng từ 10 đến 20000 mm.", title=APP_TITLE)
            return

        opt_idx = self.mode_index()
        # 0: Cut Down, 1: Cut Up, 2: Move Down, 3: Move Up
        if opt_idx == 0:
            self.offset_mm = -offset
            self.mode = "cut"
        elif opt_idx == 1:
            self.offset_mm = offset
            self.mode = "cut"
        elif opt_idx == 2:
            self.offset_mm = -offset
            self.mode = "move"
        elif opt_idx == 4:
            self.offset_mm = 0.0
            self.mode = "join"
        else:
            self.offset_mm = offset
            self.mode = "move"

        idx = self.angle_index()
        if 0 <= idx < 4:
            self.angle_deg = ANGLES[idx]
        else:
            try:
                custom = float(self.txtOtherAngle.Text.replace(",", "."))
                if not rules.is_finite_number(custom):
                    raise ValueError()
            except ValueError:
                forms.alert("Góc tùy chỉnh phải là số hữu hạn.", title=APP_TITLE)
                return
            if custom < 5.0 or custom > 90.0:
                forms.alert("Góc tùy chỉnh phải nằm trong khoảng [5°, 90°].", title=APP_TITLE)
                return
            self.angle_deg = custom

        # Lưu cấu hình
        settings_manager.save_settings(self.text["settings"], {
            "cbOption": self.mode_index(),
            "cbAngle": self.angle_index(),
            "txtOtherAngle": self.txtOtherAngle.Text,
            "txtOffset": self.txtOffset.Text
        })

        self.is_confirmed = True
        self.Close()

    def on_cancel(self, sender, args):
        self.is_confirmed = False
        self.Close()


class UniversalMepFilter(UI.Selection.ISelectionFilter):
    """Cho phép chọn Duct, Pipe, CableTray, Conduit thẳng."""
    def AllowElement(self, elem):
        return isinstance(elem, (Duct, Pipe, CableTray, Conduit))

    def AllowReference(self, reference, position):
        return True


def get_closest_connector(elem, pt):
    conns = conn_utils.get_all_connectors(elem)
    if not conns:
        return None
    return min(conns, key=lambda c: c.Origin.DistanceTo(pt))


def read_size(elem):
    """
    Trả về cấu trúc tiết diện:
    - ('round', diameter_ft)
    - ('rect', width_ft, height_ft)
    """
    if isinstance(elem, Pipe):
        p = elem.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
        dia = p.AsDouble() if (p and p.HasValue) else 0.0
        return ("round", dia)
    elif isinstance(elem, Conduit):
        p = elem.get_Parameter(DB.BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM)
        dia = p.AsDouble() if (p and p.HasValue) else 0.0
        return ("round", dia)
    elif isinstance(elem, CableTray):
        pw = elem.get_Parameter(DB.BuiltInParameter.RBS_CABLETRAY_WIDTH_PARAM)
        ph = elem.get_Parameter(DB.BuiltInParameter.RBS_CABLETRAY_HEIGHT_PARAM)
        w = pw.AsDouble() if (pw and pw.HasValue) else 0.0
        h = ph.AsDouble() if (ph and ph.HasValue) else 0.0
        return ("rect", w, h)
    elif isinstance(elem, Duct):
        c0 = elem.Location.Curve.GetEndPoint(0)
        conn = get_closest_connector(elem, c0)
        if conn and conn.Shape == DB.ConnectorProfileType.Round:
            return ("round", conn.Radius * 2.0)
        elif conn and conn.Shape in (DB.ConnectorProfileType.Rectangular, DB.ConnectorProfileType.Oval):
            return ("rect", conn.Width, conn.Height)
        else:
            pw = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
            ph = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
            if pw and pw.HasValue:
                return ("rect", pw.AsDouble(), ph.AsDouble() if ph else pw.AsDouble())
            pd = elem.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
            if pd and pd.HasValue:
                return ("round", pd.AsDouble())
            return ("rect", 1.0, 1.0)
    raise BypassError("Không xác định được tiết diện của phần tử MEP.")


def set_param(elem, bip, value):
    p = elem.get_Parameter(bip)
    if p is not None and not p.IsReadOnly:
        p.Set(value)


def apply_size(elem, size):
    if not size:
        return
    if isinstance(elem, Pipe):
        if size[0] == "round":
            set_param(elem, DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM, size[1])
    elif isinstance(elem, Conduit):
        if size[0] == "round":
            set_param(elem, DB.BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM, size[1])
    elif isinstance(elem, CableTray):
        if size[0] == "rect":
            set_param(elem, DB.BuiltInParameter.RBS_CABLETRAY_WIDTH_PARAM, size[1])
            set_param(elem, DB.BuiltInParameter.RBS_CABLETRAY_HEIGHT_PARAM, size[2])
    elif isinstance(elem, Duct):
        if size[0] == "round":
            set_param(elem, DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM, size[1])
        else:
            set_param(elem, DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM, size[1])
            set_param(elem, DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM, size[2])


def copy_insulation_and_lining_strict(doc, elem_orig, new_elem, ins_lining_info=None):
    """Sao chép nghiêm ngặt lớp cách nhiệt (Insulation) và tiêu âm (Lining) cho Duct hoặc Pipe."""
    if doc is None or new_elem is None:
        return
    info = ins_lining_info or revit_utils.capture_duct_insulation_and_lining(doc, elem_orig)
    ins_type_id = info.get("insulation_type_id")
    ins_thick = info.get("insulation_thickness_ft", 0.0)
    if ins_type_id is not None and ins_type_id != DB.ElementId.InvalidElementId and ins_thick > 1e-6:
        try:
            if isinstance(new_elem, Duct):
                from Autodesk.Revit.DB.Mechanical import DuctInsulation
                existing = DuctInsulation.GetInsulationIds(doc, new_elem.Id)
                if not existing or len(existing) == 0:
                    DuctInsulation.Create(doc, new_elem.Id, ins_type_id, ins_thick)
            elif isinstance(new_elem, Pipe):
                from Autodesk.Revit.DB.Plumbing import PipeInsulation
                existing = PipeInsulation.GetInsulationIds(doc, new_elem.Id)
                if not existing or len(existing) == 0:
                    PipeInsulation.Create(doc, new_elem.Id, ins_type_id, ins_thick)
        except Exception as ex:
            raise BypassError("Không thể bảo toàn lớp cách nhiệt: {}".format(ex))

    lin_type_id = info.get("lining_type_id")
    lin_thick = info.get("lining_thickness_ft", 0.0)
    if lin_type_id is not None and lin_type_id != DB.ElementId.InvalidElementId and lin_thick > 1e-6:
        try:
            if isinstance(new_elem, Duct):
                from Autodesk.Revit.DB.Mechanical import DuctLining
                existing_lin = DuctLining.GetLiningIds(doc, new_elem.Id)
                if not existing_lin or len(existing_lin) == 0:
                    DuctLining.Create(doc, new_elem.Id, lin_type_id, lin_thick)
        except Exception as ex:
            raise BypassError("Không thể bảo toàn lớp tiêu âm ống gió: {}".format(ex))


def create_mep_segment(doc, elem_orig, start_pt, end_pt, level_id, sys_type_id, type_id, size, ins_lining_info=None):
    """Tạo đoạn MEP mới (Duct, Pipe, CableTray, Conduit) đồng bộ hệ thống, kích thước, cách nhiệt và tiêu âm."""
    if isinstance(elem_orig, Duct):
        new_elem = Duct.Create(doc, sys_type_id, type_id, level_id, start_pt, end_pt)
    elif isinstance(elem_orig, Pipe):
        new_elem = Pipe.Create(doc, sys_type_id, type_id, level_id, start_pt, end_pt)
    elif isinstance(elem_orig, CableTray):
        new_elem = CableTray.Create(doc, type_id, start_pt, end_pt, level_id)
        svc = elem_orig.get_Parameter(DB.BuiltInParameter.RBS_CTC_SERVICE_TYPE)
        if svc and svc.HasValue:
            set_param(new_elem, DB.BuiltInParameter.RBS_CTC_SERVICE_TYPE, svc.AsString())
    elif isinstance(elem_orig, Conduit):
        new_elem = Conduit.Create(doc, type_id, start_pt, end_pt, level_id)
    else:
        raise BypassError("Loại phần tử không được hỗ trợ để tạo mới.")

    apply_size(new_elem, size)
    copy_insulation_and_lining_strict(doc, elem_orig, new_elem, ins_lining_info=ins_lining_info)
    return new_elem


def section_side(elem):
    """Vector định hướng tiết diện chữ nhật: mặt ngửa của máng, cạnh rộng của ống gió. None nếu tròn."""
    if isinstance(elem, CableTray):
        return elem.CurveNormal
    if isinstance(elem, Duct):
        conn = get_closest_connector(elem, elem.Location.Curve.GetEndPoint(0))
        if conn is not None and conn.Shape != DB.ConnectorProfileType.Round:
            return conn.CoordinateSystem.BasisX
    return None


def match_sections(doc, segs, side, walk):
    """Khớp tiết diện chữ nhật của các đoạn với đoạn gốc (side từ section_side, đi theo hướng walk).

    Revit đặt cạnh rộng của đoạn gần thẳng đứng theo trục X của dự án nên phải tự khớp trước khi gắn cút.
    Với máng phải gọi lại sau khi gắn cút, vì NewElbowFitting có thể lật ngược máng.
    """
    if side is None:
        return
    for seg in segs:
        line = seg.Location.Curve
        start = line.GetEndPoint(0)
        seg_dir = (line.GetEndPoint(1) - start).Normalize()
        if seg_dir.DotProduct(walk) < -0.5:
            seg_dir = seg_dir.Negate()  # đoạn gốc vẽ ngược chiều walk; đoạn 90° giữ nguyên chiều
        rise = conn_utils.perp_component(seg_dir, walk)
        if rise.GetLength() < 1e-6:
            want = side
        else:
            want = turn_runner.bend_vector(side, walk, rise.Normalize(), walk.AngleTo(seg_dir))
        if isinstance(seg, CableTray):
            if seg.CurveNormal.DotProduct(want) < 1.0 - 1e-9:
                seg.CurveNormal = want
        else:
            angle = turn_runner.calc_roll_angle(seg_dir, section_side(seg), want)
            if abs(angle) > 1e-4:
                DB.ElementTransformUtils.RotateElement(
                    doc, seg.Id, DB.Line.CreateBound(start, start + seg_dir), angle)
    doc.Regenerate()


def safe_create_elbow(doc, c1, c2, desc=""):
    """Tạo cút nối (Elbow) an toàn với thông báo lỗi rõ ràng nếu routing preferences thiếu fitting."""
    if c1 is None or c2 is None:
        raise BypassError("Không tìm thấy Connector để kết nối cút {}.".format(desc))
    try:
        eb = doc.Create.NewElbowFitting(c1, c2)
    except Exception as ex:
        raise BypassError(
            "Không thể tạo cút nối (Elbow) {}: {}.\n"
            "Vui lòng kiểm tra Routing Preferences (Thiết lập phụ kiện) của loại ống/máng này "
            "đã có Elbow phù hợp cho góc bẻ chưa.".format(desc, ex)
        )
    if eb is None:
        raise BypassError("Revit trả về None khi tạo cút nối (Elbow) {}.".format(desc))
    return eb


def new_items(before_ids, after_ids):
    old = set([get_id_val(i) for i in before_ids])
    return [i for i in after_ids if get_id_val(i) not in old]


def shorten_near(curve_elem, pt, length):
    """Cắt bớt đầu ống/máng gần pt một đoạn length (feet). Trả về điểm đầu mới của đoạn."""
    curve = curve_elem.Location.Curve
    e0 = curve.GetEndPoint(0)
    e1 = curve.GetEndPoint(1)
    near_start = e0.DistanceTo(pt) <= e1.DistanceTo(pt)

    if length <= 1e-9:
        return e0 if near_start else e1

    if near_start:
        d = (e1 - e0).Normalize()
        new0 = e0 + d.Multiply(length)
        curve_elem.Location.Curve = DB.Line.CreateBound(new0, e1)
        return new0

    d = (e0 - e1).Normalize()
    new1 = e1 + d.Multiply(length)
    curve_elem.Location.Curve = DB.Line.CreateBound(e0, new1)
    return new1


def _is_physical_ref(ref):
    """Cùng tiêu chí với hậu kiểm: chỉ End/Curve/Physical, chủ là ống/phụ kiện (không phải System)."""
    try:
        if ref.ConnectorType not in (DB.ConnectorType.End, DB.ConnectorType.Curve, DB.ConnectorType.Physical):
            return False
    except Exception:
        return False
    return isinstance(ref.Owner, (DB.MEPCurve, DB.FamilyInstance))


def _capture_far_peer_info(elem, pt):
    """Ghi nhận (peer_owner_id, pt_xyz) của đối tượng đang nối ở đầu mút pt (nếu có)."""
    conn = get_closest_connector(elem, pt)
    if conn is None or not conn.IsConnected:
        return None
    for ref in conn.AllRefs:
        if get_id_val(ref.Owner) != get_id_val(elem) and _is_physical_ref(ref):
            return {
                "owner_id": get_id_val(ref.Owner),
                "origin": (float(pt.X), float(pt.Y), float(pt.Z)),
            }
    return None


def _disconnect_far_peer(elem, pt):
    """Ngắt kết nối đầu mút pt trước khi rút ngắn elem để tránh Revit tự động di chuyển phụ kiện đầu xa."""
    conn = get_closest_connector(elem, pt)
    if conn is None or not conn.IsConnected:
        return
    owner_id = get_id_val(elem)
    for ref in list(conn.AllRefs):
        try:
            if get_id_val(ref.Owner) != owner_id and _is_physical_ref(ref):
                conn.DisconnectFrom(ref)
        except Exception:
            pass


def _reconnect_far_peer(doc, seg_elem, peer_info):
    """Kết nối lại đầu xa của seg_elem với peer_info (tìm lại Connector tươi từ Owner.Id)."""
    if not peer_info or seg_elem is None:
        return
    peer_el = doc.GetElement(DB.ElementId(int(peer_info["owner_id"])))
    if peer_el is None:
        return
    if revit_utils.verify_elements_connected(seg_elem, peer_el):
        return
    pt = DB.XYZ(*peer_info["origin"])
    c_seg = get_closest_connector(seg_elem, pt)
    c_peer = get_closest_connector(peer_el, pt)
    if c_seg is not None and c_peer is not None:
        try:
            if c_peer.IsConnected:
                for ref in list(c_peer.AllRefs):
                    if get_id_val(ref.Owner) != get_id_val(peer_el) and _is_physical_ref(ref):
                        c_peer.DisconnectFrom(ref)
            if not c_seg.IsConnected and not c_peer.IsConnected:
                c_seg.ConnectTo(c_peer)
        except Exception:
            pass


def split_mep_curve(doc, elem, pt, size, sys_type_id, type_id, level_id, ins_lining_info=None):
    """
    Tách MEPCurve thành 2 phần tại pt.
    - Duct: dùng MechanicalUtils.BreakCurve và xóa union fitting sinh ra.
    - Pipe: dùng PlumbingUtils.BreakCurve và xóa union fitting sinh ra.
    - CableTray / Conduit: cắt ngắn elem và tạo đoạn thứ hai.
    Trả về element đoạn mới.
    """
    active_doc = getattr(elem, "Document", None) or doc
    if isinstance(elem, (Duct, Pipe)):
        is_duct = isinstance(elem, Duct)
        utils = MechanicalUtils if is_duct else PlumbingUtils
        new_id = utils.BreakCurve(active_doc, elem.Id, pt)
        if new_id is None or new_id == DB.ElementId.InvalidElementId:
            if is_duct:
                raise BypassError("Không thể tách ống gió tại vị trí đã chọn.")
            raise BypassError("Không thể tách ống nước tại vị trí đã chọn.")
        active_doc.Regenerate()
        new_seg = active_doc.GetElement(new_id)
        fittings = {}
        for piece in (elem, new_seg):
            conn = get_closest_connector(piece, pt)
            if conn is not None and conn.IsConnected:
                for ref in conn.AllRefs:
                    # Chỉ xóa măng sông (Union) Revit có thể chèn ở điểm cắt, không xóa phụ kiện thật.
                    model = getattr(ref.Owner, "MEPModel", None)
                    if (isinstance(ref.Owner, DB.FamilyInstance) and _is_physical_ref(ref)
                            and getattr(model, "PartType", None) == DB.PartType.Union):
                        fittings[ref.Owner.Id.Value] = ref.Owner.Id
        for fid in fittings.values():
            active_doc.Delete(fid)
        active_doc.Regenerate()
        copy_insulation_and_lining_strict(active_doc, elem, elem, ins_lining_info=ins_lining_info)
        copy_insulation_and_lining_strict(active_doc, elem, new_seg, ins_lining_info=ins_lining_info)
        return new_seg

    elif isinstance(elem, (CableTray, Conduit)):
        curve = elem.Location.Curve
        p0 = curve.GetEndPoint(0)
        p1 = curve.GetEndPoint(1)
        peer_1 = _capture_far_peer_info(elem, p1)

        elem.Location.Curve = DB.Line.CreateBound(p0, pt)
        new_elem = create_mep_segment(active_doc, elem, pt, p1, level_id, sys_type_id, type_id, size)
        _reconnect_far_peer(active_doc, new_elem, peer_1)
        return new_elem
    else:
        raise BypassError("Không hỗ trợ tách đối tượng: {}".format(elem.GetType().Name))


def _check_real_elbows(active_doc, elem, ui, offset_ft, side_a=None, side_b=None, mid=None):
    """Đo cút thật (đặt thử trong SubTransaction rồi hoàn tác) và báo trước khi dựng nếu thiếu chỗ."""
    take = elbow_probe.takeoff(active_doc, elem, ui.angle_deg, getattr(ui, "offset_dir", None))
    problems = elbow_probe.two_elbow_problems(offset_ft, ui.angle_deg, take,
                                              side_a=side_a, side_b=side_b, mid=mid)
    if problems:
        raise BypassError(u"\n".join(problems))


def run_cut_bypass(ui, elem_orig, p1, p2, size, sys_type_id, type_id, level_id):
    """
    Bắc cầu vượt vật cản (Cut Up / Cut Down - 4 cút).
    p1 và p2 là 2 điểm mép vật cản (dầm / chướng ngại vật).
    Đoạn giữa được dịch chuyển offset_ft theo Z.
    Hai đầu được nối bằng 2 đoạn chếch góc angle_deg và 4 cút chếch (elbows).
    """
    active_doc = getattr(elem_orig, "Document", None) or doc
    ok_edit, msg_edit = revit_utils.is_element_editable(elem_orig)
    if not ok_edit:
        raise BypassError(msg_edit)

    curve = elem_orig.Location.Curve
    e0 = curve.GetEndPoint(0)
    e1 = curve.GetEndPoint(1)
    axis = (e1 - e0).Normalize()

    # Kiểm tra ống gió chữ nhật không bị nghiêng mặt cắt (Roll != 0)
    if isinstance(elem_orig, Duct) and size and size[0] == "rect":
        c0_check = get_closest_connector(elem_orig, e0)
        if c0_check is not None and hasattr(c0_check, "CoordinateSystem"):
            cs = c0_check.CoordinateSystem
            if abs(cs.BasisY.Z) < 0.99 and abs(cs.BasisX.Z) < 0.99:
                raise BypassError("Ống gió chữ nhật đang bị xoay nghiêng mặt cắt (Roll != 0); không tự động bắc cầu.")

    tA = (p1 - e0).DotProduct(axis)
    tB = (p2 - e0).DotProduct(axis)
    if tA <= tB:
        p_obs1, p_obs2 = p1, p2
        t1, t2 = tA, tB
    else:
        p_obs1, p_obs2 = p2, p1
        t1, t2 = tB, tA

    offset_ft = mm_to_feet(ui.offset_mm)
    if abs(ui.angle_deg - 90.0) < 1e-6:
        run_ft = 0.0
    else:
        run_ft = abs(offset_ft) / math.tan(math.radians(ui.angle_deg))

    # Tọa độ các điểm mốc hình học
    p_left = p_obs1 - axis.Multiply(run_ft)
    offset_vec = getattr(ui, "offset_dir", DB.XYZ.BasisZ).Multiply(offset_ft)
    p_mid_start = p_obs1 + offset_vec
    p_mid_end = p_obs2 + offset_vec
    p_right = p_obs2 + axis.Multiply(run_ft)

    # Kiểm tra chiều dài hợp lệ
    dist_left = (p_left - e0).DotProduct(axis)
    dist_right = (e1 - p_right).DotProduct(axis)
    dist_mid = p_mid_start.DistanceTo(p_mid_end)

    if dist_left <= 0.05:
        raise BypassError(
            "Điểm bắt đầu tránh quá gần đầu ống/máng bên trái ({:.0f} mm). "
            "Cần tối thiểu {:.0f} mm để tạo cút chếch {}°.".format(
                t1 * 304.8, run_ft * 304.8, ui.angle_deg)
        )
    if dist_right <= 0.05:
        raise BypassError(
            "Điểm kết thúc tránh quá gần đầu ống/máng bên phải ({:.0f} mm). "
            "Cần tối thiểu {:.0f} mm để tạo cút chếch {}°.".format(
                (e1.DistanceTo(e0) - t2) * 304.8, run_ft * 304.8, ui.angle_deg)
        )
    if dist_mid <= 0.01:
        raise BypassError("Khoảng cách giữa hai điểm click quá nhỏ để đặt đoạn nằm ngang.")
    _check_real_elbows(active_doc, elem_orig, ui, offset_ft,
                       side_a=dist_left, side_b=dist_right, mid=dist_mid)

    ins_lining_info = revit_utils.capture_duct_insulation_and_lining(active_doc, elem_orig)
    peer_info_0 = _capture_far_peer_info(elem_orig, e0)
    peer_info_1 = _capture_far_peer_info(elem_orig, e1)

    # 1-2. Tạo 2 đoạn ngoài [e0, p_left] và [p_right, e1]:
    # Duct/Pipe dùng BreakCurve để giữ nguyên phụ kiện đầu xa và nhánh Tap trên 2 đoạn ngoài.
    if isinstance(elem_orig, (Duct, Pipe)):
        seg_b = split_mep_curve(active_doc, elem_orig, p_left, size, sys_type_id, type_id, level_id, ins_lining_info=ins_lining_info)
        segs_ab = [elem_orig, seg_b]
        elem_left = min(segs_ab, key=lambda s: s.Location.Curve.Project(e0).Distance)
        seg_mid_right = elem_orig if elem_left is seg_b else seg_b

        seg_c = split_mep_curve(active_doc, seg_mid_right, p_right, size, sys_type_id, type_id, level_id, ins_lining_info=ins_lining_info)
        segs_mr = [seg_mid_right, seg_c]
        elem_right = min(segs_mr, key=lambda s: s.Location.Curve.Project(e1).Distance)
        elem_gap = seg_mid_right if elem_right is seg_c else seg_c
        active_doc.Delete(elem_gap.Id)
        active_doc.Regenerate()
    else:
        # CableTray / Conduit: ngắt đầu phải e1 rồi rút ngắn elem_orig và tạo đoạn phải
        _disconnect_far_peer(elem_orig, e1)
        elem_orig.Location.Curve = DB.Line.CreateBound(e0, p_left)
        elem_left = elem_orig
        copy_insulation_and_lining_strict(active_doc, elem_orig, elem_left, ins_lining_info=ins_lining_info)
        elem_right = create_mep_segment(active_doc, elem_orig, p_right, e1, level_id, sys_type_id, type_id, size, ins_lining_info=ins_lining_info)

    # 3. Tạo đoạn chếch 1 [p_left, p_mid_start]
    elem_sl1 = create_mep_segment(active_doc, elem_orig, p_left, p_mid_start, level_id, sys_type_id, type_id, size, ins_lining_info=ins_lining_info)

    # 4. Tạo đoạn giữa [p_mid_start, p_mid_end]
    elem_mid = create_mep_segment(active_doc, elem_orig, p_mid_start, p_mid_end, level_id, sys_type_id, type_id, size, ins_lining_info=ins_lining_info)

    # 5. Tạo đoạn chếch 2 [p_mid_end, p_right]
    elem_sl2 = create_mep_segment(active_doc, elem_orig, p_mid_end, p_right, level_id, sys_type_id, type_id, size, ins_lining_info=ins_lining_info)

    active_doc.Regenerate()
    side = section_side(elem_left)
    new_segs = [elem_sl1, elem_mid, elem_sl2] + ([elem_right] if isinstance(elem_right, CableTray) else [])
    match_sections(active_doc, new_segs, side, axis)

    # 6. Gắn 4 cút chếch (Elbows)
    c_left = get_closest_connector(elem_left, p_left)
    c_sl1_start = get_closest_connector(elem_sl1, p_left)
    eb1 = safe_create_elbow(active_doc, c_left, c_sl1_start, "số 1 (Đầu vào chếch)")

    c_sl1_end = get_closest_connector(elem_sl1, p_mid_start)
    c_mid_start = get_closest_connector(elem_mid, p_mid_start)
    eb2 = safe_create_elbow(active_doc, c_sl1_end, c_mid_start, "số 2 (Đoạn tránh bắt đầu)")

    c_mid_end = get_closest_connector(elem_mid, p_mid_end)
    c_sl2_start = get_closest_connector(elem_sl2, p_mid_end)
    eb3 = safe_create_elbow(active_doc, c_mid_end, c_sl2_start, "số 3 (Đoạn tránh kết thúc)")

    c_sl2_end = get_closest_connector(elem_sl2, p_right)
    c_right = get_closest_connector(elem_right, p_right)
    eb4 = safe_create_elbow(active_doc, c_sl2_end, c_right, "số 4 (Đầu ra chếch)")

    active_doc.Regenerate()
    if isinstance(elem_left, CableTray):
        match_sections(active_doc, [elem_left] + new_segs, side, axis)

    # 7. Khôi phục kết nối hai đầu xa e0 và e1 (nếu có) và bảo toàn cách nhiệt / tiêu âm sau khi tạo cút
    _reconnect_far_peer(active_doc, elem_left, peer_info_0)
    _reconnect_far_peer(active_doc, elem_right, peer_info_1)
    for seg_el in (elem_left, elem_sl1, elem_mid, elem_sl2, elem_right):
        copy_insulation_and_lining_strict(active_doc, elem_orig, seg_el, ins_lining_info=ins_lining_info)
    active_doc.Regenerate()

    return {
        "mode": "cut",
        "segment_ids": [
            get_id_val(elem_left),
            get_id_val(elem_sl1),
            get_id_val(elem_mid),
            get_id_val(elem_sl2),
            get_id_val(elem_right),
        ],
        "elbow_ids": [
            get_id_val(eb1),
            get_id_val(eb2),
            get_id_val(eb3),
            get_id_val(eb4),
        ],
        "peer_info_0": peer_info_0,
        "peer_info_1": peer_info_1,
        "size": size,
        "ins_lining_info": ins_lining_info,
        "offset_mm": ui.offset_mm,
        "angle_deg": ui.angle_deg,
    }


def _branch_to_move(active_doc, elem_move, elem_stay, move_vec):
    """Id cần dời: đoạn ống elem_move + các Tap gắn trên thân nó (cách KeyBIM Duct Up-Down).

    Không đi tiếp sang ống nhánh / miệng gió: đầu ống nhánh nối vào Tap để Revit tự kéo giãn,
    các phần tử khác giữ nguyên vị trí.
    """
    ids = [get_id_val(elem_move)] + mep_graph.body_tap_ids(elem_move)
    vertical = abs(move_vec.Normalize().Z) > 1e-6
    for eid in ids:
        el = active_doc.GetElement(DB.ElementId(eid))
        if el.Pinned:
            raise BypassError(u"Phần tử ID={} trong nhánh đang bị ghim (Pin) - hãy bỏ ghim trước.".format(eid))
        if vertical and isinstance(el, DB.FamilyInstance) and el.HostFace is not None:
            raise BypassError(u"Phần tử ID={} ({}) trong nhánh gắn trên mặt vật chủ - không nâng/hạ được "
                              u"cùng nhánh.".format(eid, el.Category.Name if el.Category else u"?"))
    return ids


def run_move_step(ui, elem_orig, p1, p2, size, sys_type_id, type_id, level_id):
    """
    Giật cấp cao độ 1 đầu (Move Down / Move Up - 2 cút).
    p1: vị trí bẻ góc
    p2: điểm trên cùng ống để xác định đoạn bị nâng/hạ
    """
    active_doc = getattr(elem_orig, "Document", None) or doc
    ok_edit, msg_edit = revit_utils.is_element_editable(elem_orig)
    if not ok_edit:
        raise BypassError(msg_edit)

    curve0 = elem_orig.Location.Curve
    e0 = curve0.GetEndPoint(0)
    e1 = curve0.GetEndPoint(1)
    peer_info_0 = _capture_far_peer_info(elem_orig, e0)
    peer_info_1 = _capture_far_peer_info(elem_orig, e1)
    ins_lining_info = revit_utils.capture_duct_insulation_and_lining(active_doc, elem_orig)

    offset_ft = mm_to_feet(ui.offset_mm)
    if abs(ui.angle_deg - 90.0) < 1e-6:
        run_ft = 0.0
    else:
        run_ft = abs(offset_ft) / math.tan(math.radians(ui.angle_deg))

    # 1. Tách ống/máng tại p1
    elem_new = split_mep_curve(active_doc, elem_orig, p1, size, sys_type_id, type_id, level_id, ins_lining_info=ins_lining_info)
    active_doc.Regenerate()

    # 2. Đoạn chứa click 2 là đoạn di chuyển; đoạn còn lại đứng yên
    dist_orig = elem_orig.Location.Curve.Project(p2).Distance
    dist_new = elem_new.Location.Curve.Project(p2).Distance
    if dist_orig < dist_new:
        elem_move, elem_stay = elem_orig, elem_new
    else:
        elem_move, elem_stay = elem_new, elem_orig

    # Xác định đầu xa của elem_move và elem_stay để hậu kiểm bảo toàn kết nối sau MoveElement
    move_crv = elem_move.Location.Curve
    move_far_pt = move_crv.GetEndPoint(0) if move_crv.GetEndPoint(1).DistanceTo(p1) < move_crv.GetEndPoint(0).DistanceTo(p1) else move_crv.GetEndPoint(1)
    move_peer_info = peer_info_0 if move_far_pt.DistanceTo(e0) <= move_far_pt.DistanceTo(e1) else peer_info_1

    stay_crv = elem_stay.Location.Curve
    stay_far_pt = stay_crv.GetEndPoint(0) if stay_crv.GetEndPoint(1).DistanceTo(p1) < stay_crv.GetEndPoint(0).DistanceTo(p1) else stay_crv.GetEndPoint(1)
    stay_peer_info = peer_info_0 if stay_far_pt.DistanceTo(e0) <= stay_far_pt.DistanceTo(e1) else peer_info_1

    move_length = elem_move.Location.Curve.Length
    if move_length <= run_ft + 1e-4:
        raise BypassError("Đoạn ống/máng quá ngắn ({:.0f} mm) để tạo góc {}° với Offset {} mm (cần tối thiểu {:.0f} mm).".format(
            move_length * 304.8, ui.angle_deg, abs(ui.offset_mm), run_ft * 304.8))

    _check_real_elbows(active_doc, elem_move, ui, offset_ft,
                       side_a=move_length - run_ft, side_b=elem_stay.Location.Curve.Length)

    # 3. Cắt bỏ khoảng chuyển tiếp run_ft ở đầu gần p1 rồi nâng/hạ theo Z (Duct/Pipe dùng BreakCurve)
    if isinstance(elem_move, (Duct, Pipe)) and run_ft > 1e-4:
        move_axis = (move_far_pt - p1).Normalize()
        p_move_end = p1 + move_axis.Multiply(run_ft)
        seg_extra = split_mep_curve(active_doc, elem_move, p_move_end, size, sys_type_id, type_id, level_id, ins_lining_info=ins_lining_info)
        segs_mv = [elem_move, seg_extra]
        gap_seg = min(segs_mv, key=lambda s: s.Location.Curve.Project(p1).Distance)
        elem_move = seg_extra if gap_seg is elem_move else elem_move
        active_doc.Delete(gap_seg.Id)
        active_doc.Regenerate()
    else:
        p_move_end = shorten_near(elem_move, p1, run_ft)

    move_vec = getattr(ui, "offset_dir", DB.XYZ.BasisZ).Multiply(offset_ft)
    branch_ids = _branch_to_move(active_doc, elem_move, elem_stay, move_vec)
    neighbors = mep_graph.neighbors_fn(active_doc)
    # Hậu kiểm: ống <-> Tap và Tap <-> ống nhánh (ống nhánh không dời, chỉ phải còn nối vào Tap)
    branch_pairs = []
    for tap_id in branch_ids[1:]:
        for nb in set(neighbors(tap_id)):
            pair = (min(tap_id, nb), max(tap_id, nb))
            if pair not in branch_pairs:
                branch_pairs.append(pair)
    if len(branch_ids) > 1:
        DB.ElementTransformUtils.MoveElements(
            active_doc, List[DB.ElementId]([DB.ElementId(i) for i in branch_ids]), move_vec)
    else:
        DB.ElementTransformUtils.MoveElement(active_doc, elem_move.Id, move_vec)

    p_sloped_start = p1
    p_sloped_end = p_move_end + move_vec

    # 4. Tạo đoạn chếch nối p1 -> p_sloped_end
    elem_sloped = create_mep_segment(active_doc, elem_orig, p_sloped_start, p_sloped_end, level_id, sys_type_id, type_id, size, ins_lining_info=ins_lining_info)
    active_doc.Regenerate()
    side = section_side(elem_stay)
    walk = (p1 - stay_far_pt).Normalize()
    match_sections(active_doc, [elem_sloped], side, walk)

    # 5. Gắn 2 cút chếch (Elbows) tại hai đầu đoạn chếch
    conn_stay = get_closest_connector(elem_stay, p_sloped_start)
    conn_sloped_1 = get_closest_connector(elem_sloped, p_sloped_start)
    conn_move = get_closest_connector(elem_move, p_sloped_end)
    conn_sloped_2 = get_closest_connector(elem_sloped, p_sloped_end)

    eb1 = safe_create_elbow(active_doc, conn_stay, conn_sloped_1, "cút 1")
    eb2 = safe_create_elbow(active_doc, conn_sloped_2, conn_move, "cút 2")
    active_doc.Regenerate()
    if isinstance(elem_stay, CableTray):
        match_sections(active_doc, [elem_stay, elem_sloped, elem_move], side, walk)

    _reconnect_far_peer(active_doc, elem_stay, stay_peer_info)
    for seg_el in (elem_stay, elem_sloped, elem_move):
        copy_insulation_and_lining_strict(active_doc, elem_orig, seg_el, ins_lining_info=ins_lining_info)
    active_doc.Regenerate()

    return {
        "mode": "move",
        "segment_ids": [
            get_id_val(elem_stay),
            get_id_val(elem_sloped),
            get_id_val(elem_move),
        ],
        "elbow_ids": [
            get_id_val(eb1),
            get_id_val(eb2),
        ],
        "peer_info_0": stay_peer_info,
        "peer_info_1": move_peer_info,
        "branch_pairs": branch_pairs,
        "branch_count": len(branch_ids),
        "size": size,
        "ins_lining_info": ins_lining_info,
        "offset_mm": ui.offset_mm,
        "angle_deg": ui.angle_deg,
    }


def _open_end(elem, click_pt):
    """(đầu gần click, đầu xa, index đầu gần) của đoạn thẳng elem."""
    crv = elem.Location.Curve
    a = crv.GetEndPoint(0)
    b = crv.GetEndPoint(1)
    if a.DistanceTo(click_pt) <= b.DistanceTo(click_pt):
        return a, b, 0
    return b, a, 1


def _set_end(elem, far_pt, new_end, end_idx):
    """Đặt lại đầu end_idx của elem về new_end, giữ chiều curve gốc."""
    if end_idx == 0:
        elem.Location.Curve = DB.Line.CreateBound(new_end, far_pt)
    else:
        elem.Location.Curve = DB.Line.CreateBound(far_pt, new_end)


def _same_size(s1, s2, tol=1e-3):
    if not s1 or not s2 or s1[0] != s2[0] or len(s1) != len(s2):
        return False
    return all(abs(a - b) <= tol for a, b in zip(s1[1:], s2[1:]))


def run_join_open_ends(ui, elem_a, elem_b, click_a, click_b, size, sys_type_id, type_id, level_id):
    """
    Nối 2 ống/máng hở sẵn, song song và lệch nhau (cao độ hoặc trái/phải).
    Click gần đầu hở của mỗi ống. Đoạn chếch góc angle_deg nằm giữa khoảng hở;
    hai ống được kéo dài (hoặc cắt bớt) tới đoạn chếch, nối bằng 2 cút.
    """
    active_doc = getattr(elem_a, "Document", None) or doc
    for el in (elem_a, elem_b):
        ok_edit, msg_edit = revit_utils.is_element_editable(el)
        if not ok_edit:
            raise BypassError(msg_edit)
    if get_id_val(elem_a) == get_id_val(elem_b):
        raise BypassError("Hãy click vào 2 ống/máng KHÁC nhau.")
    if type(elem_a) is not type(elem_b):
        raise BypassError("Hai đối tượng phải cùng loại (Duct với Duct, Pipe với Pipe...).")
    if not _same_size(size, read_size(elem_b)):
        raise BypassError("Hai ống/máng khác kích thước. Lệnh chỉ nối 2 đoạn cùng cỡ (không tự thêm côn thu).")

    end_a, far_a, idx_a = _open_end(elem_a, click_a)
    end_b, far_b, idx_b = _open_end(elem_b, click_b)
    for el, end_pt in ((elem_a, end_a), (elem_b, end_b)):
        c = get_closest_connector(el, end_pt)
        if c is not None and c.IsConnected:
            raise BypassError("Đầu ống/máng (ID {}) gần điểm click đã nối với phần tử khác. "
                              "Hãy click gần đầu đang HỞ.".format(get_id_val(el)))

    axis = (end_a - far_a).Normalize()        # hướng từ ống A ra khoảng hở
    dir_b = (end_b - far_b).Normalize()       # hướng từ ống B ra khoảng hở
    if axis.DotProduct(dir_b) > -0.9995:
        raise BypassError("Hai ống phải song song và hai đầu hở hướng vào nhau.")

    gap_vec = end_b - end_a
    gap_along = gap_vec.DotProduct(axis)
    perp = gap_vec - axis.Multiply(gap_along)
    h = perp.GetLength()
    if h < mm_to_feet(1.0):
        raise BypassError("Hai ống thẳng hàng (không lệch), không cần cút. Hãy kéo dài ống để nối thẳng.")

    if abs(ui.angle_deg - 90.0) < 1e-6:
        run_ft = 0.0
    else:
        run_ft = h / math.tan(math.radians(ui.angle_deg))

    # Đặt đoạn chếch vào giữa khoảng hở: mỗi ống kéo dài (hoặc cắt bớt nếu âm) một nửa phần dư
    half = (gap_along - run_ft) / 2.0
    p_start = end_a + axis.Multiply(half)
    p_end = end_b - axis.Multiply(half)
    min_left = mm_to_feet(20.0)
    if (p_start - far_a).DotProduct(axis) < min_left or (far_b - p_end).DotProduct(axis) < min_left:
        raise BypassError(
            "Khoảng hở quá ngắn để tạo đoạn chếch {}° (cần dài hơn khoảng {:.0f} mm dọc ống); "
            "hai ống không đủ dài để cắt bớt. Thử góc lớn hơn.".format(ui.angle_deg, run_ft * 304.8))

    _check_real_elbows(active_doc, elem_a, ui, h,
                       side_a=(p_start - far_a).DotProduct(axis), side_b=(far_b - p_end).DotProduct(axis))

    ins_lining_info = revit_utils.capture_duct_insulation_and_lining(active_doc, elem_a)

    _set_end(elem_a, far_a, p_start, idx_a)
    _set_end(elem_b, far_b, p_end, idx_b)
    active_doc.Regenerate()

    elem_slope = create_mep_segment(active_doc, elem_a, p_start, p_end, level_id, sys_type_id, type_id, size,
                                    ins_lining_info=ins_lining_info)
    active_doc.Regenerate()
    side = section_side(elem_a)
    match_sections(active_doc, [elem_slope], side, axis)

    eb1 = safe_create_elbow(active_doc, get_closest_connector(elem_a, p_start),
                            get_closest_connector(elem_slope, p_start), "số 1 (ống thứ nhất)")
    eb2 = safe_create_elbow(active_doc, get_closest_connector(elem_slope, p_end),
                            get_closest_connector(elem_b, p_end), "số 2 (ống thứ hai)")
    active_doc.Regenerate()
    if isinstance(elem_a, CableTray):
        match_sections(active_doc, [elem_a, elem_slope], side, axis)

    return {
        "mode": "join",
        "segment_ids": [get_id_val(elem_a), get_id_val(elem_slope), get_id_val(elem_b)],
        "elbow_ids": [get_id_val(eb1), get_id_val(eb2)],
        "peer_info_0": None,
        "peer_info_1": None,
        "size": size,
        "ins_lining_info": ins_lining_info,
        "ins_check_idx": [1],  # 2 ống gốc giữ cách nhiệt riêng; chỉ kiểm đoạn mới
        "offset_mm": h * 304.8,
        "angle_deg": ui.angle_deg,
    }


def run_selected_mode(ui, elem_orig, elem_other, p1, p2, size, sys_type_id, type_id, level_id):
    if ui.mode == "cut":
        return run_cut_bypass(ui, elem_orig, p1, p2, size, sys_type_id, type_id, level_id)
    if ui.mode == "join":
        return run_join_open_ends(ui, elem_orig, elem_other, p1, p2, size, sys_type_id, type_id, level_id)
    return run_move_step(ui, elem_orig, p1, p2, size, sys_type_id, type_id, level_id)


def verify_bypass_post_commit(target_doc, res):
    """
    Hậu kiểm sau khi Transaction.Commit() (trong khi TransactionGroup vẫn đang mở):
    - Đọc lại toàn bộ các phân đoạn (5 đoạn với 'cut', 3 đoạn với 'move') và các Elbow từ target_doc.
    - Kiểm tra kết nối vật lý liên tiếp qua AllRefs và IsConnectedTo.
    - Kiểm tra bảo toàn kết nối hai đầu xa (peer_info_0, peer_info_1).
    - Kiểm tra bảo toàn kích thước tiết diện, lớp cách nhiệt (Insulation) và tiêu âm (Lining) trên mọi phân đoạn.
    """
    if not isinstance(res, dict):
        raise BypassError("Kết quả Bypass không hợp lệ để hậu kiểm.")

    seg_ids = res.get("segment_ids") or []
    eb_ids = res.get("elbow_ids") or []
    segs = [target_doc.GetElement(DB.ElementId(int(sid))) for sid in seg_ids]
    ebs = [target_doc.GetElement(DB.ElementId(int(eid))) for eid in eb_ids]

    if not segs or any(s is None for s in segs):
        raise BypassError("Hậu kiểm sau Commit thất bại: Một hoặc nhiều phân đoạn ống/máng không tồn tại.")
    if not ebs or any(e is None for e in ebs) or len(ebs) != len(segs) - 1:
        raise BypassError("Hậu kiểm sau Commit thất bại: Số lượng cút nối (Elbow) không đầy đủ.")

    for i in range(len(ebs)):
        if not revit_utils.verify_elements_connected(segs[i], ebs[i]):
            raise BypassError("Hậu kiểm sau Commit thất bại: Phân đoạn {} không kết nối vật lý với Elbow {}.".format(i + 1, i + 1))
        if not revit_utils.verify_elements_connected(ebs[i], segs[i + 1]):
            raise BypassError("Hậu kiểm sau Commit thất bại: Elbow {} không kết nối vật lý với phân đoạn {}.".format(i + 1, i + 2))

    # Kiểm tra bảo toàn hai đầu xa
    p0_info = res.get("peer_info_0")
    if p0_info is not None and p0_info.get("owner_id") is not None:
        peer0 = target_doc.GetElement(DB.ElementId(int(p0_info["owner_id"])))
        if peer0 is not None and not revit_utils.verify_elements_connected(segs[0], peer0):
            raise BypassError("Hậu kiểm sau Commit thất bại: Đầu xa bên trái bị mất kết nối với phần tử ID={} ({}).".format(p0_info["owner_id"], peer0.Category.Name if peer0.Category else peer0.GetType().Name))

    p1_info = res.get("peer_info_1")
    if p1_info is not None and p1_info.get("owner_id") is not None:
        peer1 = target_doc.GetElement(DB.ElementId(int(p1_info["owner_id"])))
        if peer1 is not None and not revit_utils.verify_elements_connected(segs[-1], peer1):
            raise BypassError("Hậu kiểm sau Commit thất bại: Đầu xa bên phải bị mất kết nối với phần tử ID={} ({}).".format(p1_info["owner_id"], peer1.Category.Name if peer1.Category else peer1.GetType().Name))

    # Dời cả nhánh: mọi cặp đang nối trong nhánh phải còn nối
    for a, b in res.get("branch_pairs") or []:
        ea = target_doc.GetElement(DB.ElementId(int(a)))
        eb = target_doc.GetElement(DB.ElementId(int(b)))
        if ea is None or eb is None or not revit_utils.verify_elements_connected(ea, eb):
            raise BypassError("Hậu kiểm sau Commit thất bại: nhánh bị đứt kết nối giữa ID={} và ID={}.".format(a, b))

    # Kiểm tra bảo toàn kích thước tiết diện và lớp cách nhiệt / tiêu âm trên từng đoạn
    exp_size = res.get("size")
    ins_info = res.get("ins_lining_info")
    ins_check_idx = res.get("ins_check_idx")
    for idx, seg in enumerate(segs):
        act_size = read_size(seg)
        if exp_size and act_size:
            if exp_size[0] != act_size[0] or abs(exp_size[1] - act_size[1]) > 1e-3:
                raise BypassError("Phân đoạn {} bị sai lệch kích thước tiết diện sau khi Commit.".format(idx + 1))
            if exp_size[0] == "rect" and len(exp_size) > 2 and abs(exp_size[2] - act_size[2]) > 1e-3:
                raise BypassError("Phân đoạn {} bị sai lệch chiều cao tiết diện sau khi Commit.".format(idx + 1))
        if ins_check_idx is not None and idx not in ins_check_idx:
            continue
        try:
            revit_utils.verify_duct_insulation_and_lining(target_doc, seg, ins_info)
        except Exception as ex:
            raise BypassError(str(ex))

    return True


def main(plane="vertical"):
    global APP_TITLE
    ui = OffsetWindow(plane)
    APP_TITLE = ui.text["title"]
    ui.ShowDialog()
    if not ui.is_confirmed:
        return

    # Xác định câu nhắc lệnh dựa trên chế độ đã chọn
    if ui.mode == "cut":
        prompt1 = "Click 1: Chọn điểm BẮT ĐẦU đoạn tránh trên ống/máng (hoặc mép dầm thứ nhất):"
        prompt2 = "Click 2: Chọn điểm KẾT THÚC đoạn tránh trên CÙNG ống/máng (hoặc mép dầm thứ hai):"
    else:
        prompt1 = "Click 1: Chọn vị trí BẮT ĐẦU bẻ góc trên ống/máng:"
        prompt2 = "Click 2: Click điểm thứ 2 trên CÙNG ống/máng để xác định hướng nâng/hạ:"
    if ui.plane == "horizontal":
        prompt2 = prompt2.replace(u"nâng/hạ", u"dời") + u" (trái/phải tính theo chiều Click 1 → 2)"
    if ui.mode == "join":
        prompt1 = u"Click 1: Click gần ĐẦU HỞ của ống/máng thứ nhất:"
        prompt2 = u"Click 2: Click gần ĐẦU HỞ của ống/máng thứ hai (song song, cùng cỡ):"

    # Thực hiện trong vòng lặp liên tục cho đến khi người dùng bấm ESC
    while True:
        try:
            ref1 = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.PointOnElement,
                UniversalMepFilter(),
                prompt1 + " (Bấm ESC để hoàn tất)"
            )
            ref2 = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.PointOnElement,
                UniversalMepFilter(),
                prompt2 + " (Bấm ESC để hoàn tất)"
            )
        except OperationCanceledException:
            break

        is_join = (ui.mode == "join")
        same_elem = get_id_val(ref1.ElementId) == get_id_val(ref2.ElementId)
        if is_join and same_elem:
            forms.alert("Nối 2 ống: hãy click vào 2 ống/máng KHÁC nhau.", title=APP_TITLE)
            continue
        if not is_join and not same_elem:
            forms.alert("Hai lần click phải nằm trên cùng một đoạn ống hoặc máng.", title=APP_TITLE)
            continue

        elem_orig = doc.GetElement(ref1.ElementId)
        elem_other = doc.GetElement(ref2.ElementId)
        if not all(isinstance(el, (Duct, Pipe, CableTray, Conduit)) for el in (elem_orig, elem_other)):
            forms.alert("Chỉ hỗ trợ Ống gió (Duct), Ống nước (Pipe) và Máng điện (Cable Tray / Conduit).", title=APP_TITLE)
            continue

        curve = elem_orig.Location.Curve
        curve_other = elem_other.Location.Curve
        if not isinstance(curve, DB.Line) or not isinstance(curve_other, DB.Line):
            forms.alert("Chỉ hỗ trợ đoạn ống/máng thẳng.", title=APP_TITLE)
            continue

        p1 = curve.Project(ref1.GlobalPoint).XYZPoint
        p2 = curve_other.Project(ref2.GlobalPoint).XYZPoint

        if not is_join:
            if p1.DistanceTo(p2) < 1e-4:
                forms.alert("Hai điểm click trùng nhau. Vui lòng chọn hai điểm phân biệt.", title=APP_TITLE)
                continue

            ui.offset_dir = offset_direction(ui.plane, p1, p2)
            if ui.offset_dir is None:
                forms.alert("Ống/máng đứng: không xác định được trái/phải. Dùng MEP Bypass cho ống đứng.", title=APP_TITLE)
                continue

        size = read_size(elem_orig)

        # Hệ thống MEP System Type (chỉ cần cho Duct và Pipe)
        if isinstance(elem_orig, (Duct, Pipe)):
            tmpl_conn = get_closest_connector(elem_orig, p1)
            sys_type_id = conn_utils.get_system_type_id_strict(tmpl_conn) if tmpl_conn else DB.ElementId.InvalidElementId
            if sys_type_id == DB.ElementId.InvalidElementId:
                if hasattr(elem_orig, "MEPSystem") and elem_orig.MEPSystem:
                    sys_type_id = elem_orig.MEPSystem.GetTypeId()
            if sys_type_id == DB.ElementId.InvalidElementId:
                forms.alert("Không xác định được Hệ thống (MEP System Type) của ống này.", title=APP_TITLE)
                continue
        else:
            sys_type_id = DB.ElementId.InvalidElementId

        type_id = elem_orig.GetTypeId()
        level_id = elem_orig.LevelId
        if level_id == DB.ElementId.InvalidElementId or level_id is None:
            level_id = conn_utils.get_nearest_level_id(doc, p1.Z)

        # Thực hiện mỗi ống trong 1 TransactionGroup riêng biệt, kiểm tra Commit + Hậu kiểm trước khi Assimilate
        tx_name = ui.text["tx"][{"cut": 0, "move": 1}.get(ui.mode, 2)]
        tg = None
        tx = None
        try:
            if hasattr(DB, "TransactionGroup") and hasattr(DB, "Transaction"):
                tg = DB.TransactionGroup(doc, "[PYKHANG] {}".format(tx_name))
                tg.Start()
                tx = DB.Transaction(doc, tx_name)
                tx.Start()
                res = run_selected_mode(ui, elem_orig, elem_other, p1, p2, size, sys_type_id, type_id, level_id)
                commit_status = tx.Commit()
                committed_val = getattr(getattr(DB, "TransactionStatus", None), "Committed", "Committed")
                if commit_status != committed_val and str(commit_status) not in ("Committed", "TransactionStatus.Committed"):
                    raise BypassError("Transaction không thể Commit (trạng thái: {}).".format(commit_status))
                if isinstance(res, dict):
                    verify_bypass_post_commit(doc, res)
                assim_status = tg.Assimilate()
                if assim_status != committed_val and str(assim_status) not in ("Committed", "TransactionStatus.Committed"):
                    raise BypassError("TransactionGroup không thể Assimilate (trạng thái: {}).".format(assim_status))
            else:
                tg = revit.TransactionGroup("[PYKHANG] {}".format(tx_name))
                tg.__enter__()
                tx_ctx = revit.Transaction(tx_name)
                tx = getattr(tx_ctx, "_rvtxn", tx_ctx)
                if hasattr(tx, "Start"):
                    tx.Start()
                else:
                    tx_ctx.__enter__()
                res = run_selected_mode(ui, elem_orig, elem_other, p1, p2, size, sys_type_id, type_id, level_id)
                if hasattr(tx, "Commit"):
                    commit_status = tx.Commit()
                    if str(commit_status) not in ("Committed", "TransactionStatus.Committed"):
                        raise BypassError("Transaction không thể Commit (trạng thái: {}).".format(commit_status))
                else:
                    tx_ctx.__exit__(None, None, None)
                if isinstance(res, dict):
                    verify_bypass_post_commit(doc, res)
                if hasattr(tg, "Assimilate"):
                    tg.Assimilate()
                else:
                    tg.__exit__(None, None, None)

            logger.info("MEP Bypass: Đã tạo bypass cho {}, offset={} mm, góc={}°.".format(
                elem_orig.GetType().Name, ui.offset_mm, ui.angle_deg))
        except BypassError as ex:
            try:
                if tx is not None and hasattr(tx, "RollBack"):
                    tx.RollBack()
            except Exception:
                pass
            try:
                if tg is not None and hasattr(tg, "RollBack"):
                    tg.RollBack()
                elif tg is not None and hasattr(tg, "__exit__"):
                    tg.__exit__(BypassError, ex, None)
            except Exception:
                pass
            forms.alert(str(ex), title=APP_TITLE)
        except Exception as ex:
            try:
                if tx is not None and hasattr(tx, "RollBack"):
                    tx.RollBack()
            except Exception:
                pass
            try:
                if tg is not None and hasattr(tg, "RollBack"):
                    tg.RollBack()
                elif tg is not None and hasattr(tg, "__exit__"):
                    tg.__exit__(Exception, ex, None)
            except Exception:
                pass
            logger.error("MEP Bypass lỗi: {}".format(ex))
            forms.alert("Lỗi: {}".format(ex), title=APP_TITLE)
        finally:
            try:
                if tx is not None and hasattr(tx, "Dispose"):
                    tx.Dispose()
            except Exception:
                pass
            try:
                if tg is not None and hasattr(tg, "Dispose"):
                    tg.Dispose()
            except Exception:
                pass


if __name__ == '__main__':
    try:
        main()
    except OperationCanceledException:
        pass  # Người dùng bấm Esc khi chọn ống/máng
    except BypassError as ex:
        forms.alert(str(ex), title=APP_TITLE)
    except Exception as ex:
        logger.error("MEP Bypass lỗi: {}".format(ex))
