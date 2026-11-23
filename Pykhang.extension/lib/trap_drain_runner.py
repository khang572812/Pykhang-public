# -*- coding: utf-8 -*-
"""
[PYKHANG] Trap Drain Runner Engine.
Bộ tạo bẫy nước ngưng FCU / AHU chuyên nghiệp chuẩn MEP Revit 2025.
Hỗ trợ 3 kiểu bẫy: Inverted U-Trap (Kiểu 1), P-Trap chuẩn (Kiểu 2), Running Trap (Kiểu 3).
"""
import math
import os
import sys

from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe, PipeType, PipingSystemType, PlumbingUtils
from unit_converter import mm_to_feet, feet_to_mm
import conn_utils
import settings_manager

import clr
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")
import System
from System.Windows import Visibility
from System.Windows.Input import Key, Cursors

logger = script.get_logger()
uidoc = revit.uidoc
doc = revit.doc

DEFAULT_SETTINGS = {
    "trap_type": 1,
    "pipe_type_name": "",
    "pipe_system_name": "",
    "diameter": "27",
    "slope": "1",
    "length_a": "150",
    "length_b": "200",
    "length_c": "150",
    "length_d": "200"
}


class WarningSwallower(DB.IFailuresPreprocessor):
    """Thu hẹp phạm vi xử lý cảnh báo: không xóa mù quáng toàn bộ cảnh báo (DeleteAllWarnings).
    Các cảnh báo liên quan đến mất kết nối, hình học hoặc fitting không hợp lệ sẽ kích hoạt rollback."""
    def __init__(self):
        self.warnings_logged = []

    def PreprocessFailures(self, failuresAccessor):
        msgs = failuresAccessor.GetFailureMessages()
        has_error = False
        has_critical_conn_warning = False

        for m in msgs:
            sev = m.GetSeverity()
            desc = (m.GetDescriptionText() or "").lower()
            if sev == DB.FailureSeverity.Error:
                has_error = True
                break
            critical_keywords = ("connect", "kết nối", "fitting", "phụ kiện", "hở", "open end", "disconnect", "slope", "dốc")
            if any(k in desc for k in critical_keywords):
                has_critical_conn_warning = True
                self.warnings_logged.append(desc)
                break
            else:
                self.warnings_logged.append(desc)

        if has_error or has_critical_conn_warning:
            return DB.FailureProcessingResult.ProceedWithRollBack

        for m in msgs:
            try:
                failuresAccessor.DeleteWarning(m)
            except Exception:
                pass
        return DB.FailureProcessingResult.Continue


class UnitSelectionFilter(UI.Selection.ISelectionFilter):
    """Lọc thiết bị có Connector (FCU, AHU, PAU...)."""
    def AllowElement(self, elem):
        if isinstance(elem, DB.FamilyInstance) and elem.MEPModel is not None:
            return conn_utils.get_manager(elem) is not None
        return False

    def AllowReference(self, ref, pos):
        return True


def get_safe_type_name(elem_type):
    """Lấy tên Type an toàn."""
    if elem_type is None:
        return ""
    try:
        return DB.Element.Name.__get__(elem_type)
    except Exception:
        pass
    try:
        p = elem_type.Parameter[DB.BuiltInParameter.ALL_MODEL_TYPE_NAME]
        if p and p.AsString():
            return p.AsString()
    except Exception:
        pass
    return ""


def find_condensate_connector(unit):
    """Tìm cổng thoát nước ngưng của thiết bị.
    Xử lý rõ ràng trường hợp mơ hồ (nhiều cổng có cùng điểm ưu tiên): không tự ý chọn cổng đầu tiên."""
    cm = conn_utils.get_manager(unit)
    if cm is None:
        return None
    candidates = []
    for c in cm.Connectors:
        try:
            if c.Domain != DB.Domain.DomainPiping:
                continue
            if c.Shape != DB.ConnectorProfileType.Round:
                continue
        except Exception:
            continue
        score = 0.0
        if not c.IsConnected:
            score += 20
        # Điểm ưu tiên theo tên hệ thống
        try:
            sys_id = conn_utils.get_system_type_id_strict(c)
            sys_elem = doc.GetElement(sys_id) if sys_id != DB.ElementId.InvalidElementId else None
            tname = get_safe_type_name(sys_elem).lower()
            if any(k in tname for k in ("sanitar", "drain", "condens", "ngung", "thoat", "waste")):
                score += 100
        except Exception:
            pass
        # Ưu tiên cổng ở cao độ thấp nhất
        score -= (c.Origin.Z * 10.0)
        candidates.append((score, c))

    if not candidates:
        return None

    candidates.sort(key=lambda x: x[0], reverse=True)
    if len(candidates) > 1:
        score0, c0 = candidates[0]
        score1, c1 = candidates[1]
        if abs(score0 - score1) < 1e-3:
            logger.warn(
                "Thiết bị %s có nhiều cổng thoát nước ngưng mơ hồ cùng điểm số (ID %s, ID %s); không tự ý chọn.",
                getattr(unit, "Id", ""), getattr(c0, "Id", ""), getattr(c1, "Id", "")
            )
            return None
    return candidates[0][1]


def get_run_direction(conn):
    """Lấy vector hướng phẳng XY thoát ra từ cổng."""
    bz = conn.CoordinateSystem.BasisZ
    v = DB.XYZ(bz.X, bz.Y, 0)
    if v.GetLength() < 1e-5:
        bx = conn.CoordinateSystem.BasisX
        v = DB.XYZ(bx.X, bx.Y, 0)
    if v.GetLength() < 1e-5:
        by = conn.CoordinateSystem.BasisY
        v = DB.XYZ(by.X, by.Y, 0)
    if v.GetLength() < 1e-5:
        v = DB.XYZ.BasisX
    return v.Normalize()


def nearest_open_connector(pipe_elem, target_pt):
    """Tìm connector hở của pipe gần điểm target_pt nhất."""
    cm = pipe_elem.ConnectorManager
    if not cm:
        return None
    best_c = None
    min_dist = 999999.0
    for c in cm.Connectors:
        if c.IsConnected:
            continue
        d = c.Origin.DistanceTo(target_pt)
        if d < min_dist:
            min_dist = d
            best_c = c
    return best_c


def connect_two_pipes_elbow(doc, p1, p2, corner_pt):
    """Nối 2 đoạn ống kề nhau bằng cút 90 độ tại góc."""
    c1 = nearest_open_connector(p1, corner_pt)
    c2 = nearest_open_connector(p2, corner_pt)
    if c1 and c2:
        try:
            return doc.Create.NewElbowFitting(c1, c2)
        except Exception as ex:
            logger.warn("Lỗi tạo cút tại {}: {}".format(corner_pt, ex))
    return None


def connect_three_pipes_tee(doc, p_run1, p_run2, p_branch, pt_intersection):
    """Nối 3 đoạn ống thành phụ kiện Tê (Tee fitting) tại giao điểm (chuẩn KEY-MEP)."""
    c_run1 = nearest_open_connector(p_run1, pt_intersection)
    c_run2 = nearest_open_connector(p_run2, pt_intersection)
    c_br = nearest_open_connector(p_branch, pt_intersection)
    if not (c_run1 and c_run2 and c_br):
        return None

    candidate_orders = [
        (c_run1, c_run2, c_br),
        (c_run2, c_run1, c_br),
        (c_br, c_run1, c_run2),
        (c_br, c_run2, c_run1),
        (c_run1, c_br, c_run2),
        (c_run2, c_br, c_run1)
    ]
    for o in candidate_orders:
        st = DB.SubTransaction(doc)
        st.Start()
        try:
            tee = doc.Create.NewTeeFitting(o[0], o[1], o[2])
            if tee:
                st.Commit()
                return tee
        except Exception:
            st.RollBack()
    return None


def place_cap_safe(doc, pipe_elem):
    """Gắn Nắp bịt xả cặn (Cleanout Cap) vào đầu hở của ống."""
    try:
        PlumbingUtils.PlaceCapOnOpenEnds(doc, pipe_elem.Id, DB.ElementId.InvalidElementId)
        return True
    except Exception as ex:
        logger.warn("Không thể gắn nắp bịt cap: {}".format(ex))
        return False


def _require(result, what):
    """Fail closed: a missing connection raises so the unit's SubTransaction rolls back."""
    if not result:
        raise RuntimeError("Không {} được".format(what))
    return result


def _eid(e):
    return getattr(e.Id, "Value", None) if getattr(e.Id, "Value", None) is not None else e.Id.IntegerValue


def _owner_conns(elem):
    cm = conn_utils.get_manager(elem)
    return list(cm.Connectors) if cm is not None else []


def _verify_unit_topology(doc, unit, conn_id, pipe_ids):
    """Physical postcondition, re-read by Id: the FCU drain port is linked into the pipe chain, every pipe is
    reachable from it through connected pipes/fittings (no detached closed branch), and the only open end
    is the outlet of the last pipe. Raises RuntimeError otherwise."""
    pipes = [doc.GetElement(i) for i in pipe_ids]
    if unit is None or any(p is None for p in pipes):
        raise RuntimeError("Thiếu thiết bị/ống sau khi tạo; không xác nhận được topology")
    pipe_keys = {_eid(p) for p in pipes}
    port = next((c for c in _owner_conns(unit) if c.Id == conn_id), None)
    if port is None or not port.IsConnected:
        raise RuntimeError("Cổng thoát nước ngưng của thiết bị chưa được nối")
    # Walk: unit port -> peer owners; pipes/fittings are traversed, other elements (the unit) are not.
    seen, frontier = set(), [r.Owner for r in port.AllRefs if r.Owner is not None and _eid(r.Owner) != _eid(unit)]
    reached = set()
    while frontier:
        el = frontier.pop()
        k = _eid(el)
        if k in seen:
            continue
        seen.add(k)
        if k in pipe_keys:
            reached.add(k)
        elif not isinstance(el, DB.FamilyInstance):  # unrelated pipe/other element: not part of this assembly
            continue
        for c in _owner_conns(el):
            for r in c.AllRefs:
                if r.Owner is not None and _eid(r.Owner) != _eid(unit):
                    frontier.append(r.Owner)
    if reached != pipe_keys:
        raise RuntimeError("Cụm bẫy không liên thông với cổng thiết bị ({}/{} đoạn ống)".format(len(reached), len(pipe_keys)))
    open_ends = [(i, c) for i, p in enumerate(pipes) for c in p.ConnectorManager.Connectors if not c.IsConnected]
    if len(open_ends) != 1 or open_ends[0][0] != len(pipes) - 1:
        raise RuntimeError("Cụm bẫy chưa kín: còn {} đầu hở ngoài cửa xả".format(len(open_ends)))


def _apply_trap_failure_options(txn):
    """Start resets FailureHandlingOptions (Autodesk): apply after a verified Start; read back, fail closed."""
    opts = txn.GetFailureHandlingOptions()
    opts.SetClearAfterRollback(True)
    opts.SetForcedModalHandling(True)  # synchronous Commit/RollBack; Pending only for modeless handling
    opts.SetFailuresPreprocessor(WarningSwallower())
    txn.SetFailureHandlingOptions(opts)
    got = txn.GetFailureHandlingOptions()
    if not (got.GetClearAfterRollback() and got.GetForcedModalHandling() and got.GetFailuresPreprocessor() is not None):
        raise RuntimeError("Không kích hoạt được FailureHandlingOptions sau Start")


def _safe_status(obj):
    try:
        return obj.GetStatus()
    except Exception:
        return None


def _finish_trap_handle(obj, label, notes):
    """RollBack only from Started (Autodesk contract); Pending/unreadable is never retried. True if terminal."""
    TS = DB.TransactionStatus
    terminal = (TS.RolledBack, TS.Committed, TS.Uninitialized)
    status = _safe_status(obj)
    if status == TS.Started:
        try:
            notes.append("{} RollBack returned {}".format(label, obj.RollBack()))
        except Exception as ex:
            notes.append("{} RollBack raised: {}".format(label, ex))
        status = _safe_status(obj)
    if status in terminal:
        return True
    notes.append("{} unresolved, status {}".format(label, status))
    return False


def connect_to_fcu(doc, pipe_stub, conn, p0):
    """Đấu nối ống stub vào cổng FCU (tự chèn Côn thu Transition nếu khác đường kính)."""
    c_stub = nearest_open_connector(pipe_stub, p0)
    if not c_stub or not conn:
        return False
    if abs(c_stub.Radius - conn.Radius) > 1e-4:
        try:
            doc.Create.NewTransitionFitting(c_stub, conn)
            return True
        except Exception:
            pass
    try:
        c_stub.ConnectTo(conn)
        return True
    except Exception:
        try:
            conn.ConnectTo(c_stub)
            return True
        except Exception:
            pass
    return False


class TrapDrainWindow(forms.WPFWindow):
    """Giao diện Dark Mode chuẩn Pykhang cho Trap Drain."""
    def __init__(self, xaml_path, initial_type=1):
        forms.WPFWindow.__init__(self, xaml_path)
        self.initial_type = initial_type
        self.is_confirmed = False

        self.header_bar = self.FindName("HeaderBar")
        self.btn_close = self.FindName("btnClose")
        self.rbType1 = self.FindName("rbType1")
        self.rbType2 = self.FindName("rbType2")
        self.rbType3 = self.FindName("rbType3")

        self.lineB = self.FindName("lineB")
        self.lineC = self.FindName("lineC")
        self.lineD = self.FindName("lineD")
        self.lineOut = self.FindName("lineOut")
        self.lblB = self.FindName("lblB")
        self.lblC = self.FindName("lblC")
        self.lblD = self.FindName("lblD")
        self.lineCap = self.FindName("lineCap")
        self.lblCap = self.FindName("lblCap")

        self.cbbPipeType = self.FindName("cbbPipeType")
        self.cbbPipeSystem = self.FindName("cbbPipeSystem")
        self.txtDiameter = self.FindName("txtDiameter")
        self.txtSlope = self.FindName("txtSlope")
        self.txtLengthA = self.FindName("txtLengthA")
        self.txtLengthB = self.FindName("txtLengthB")
        self.txtLengthC = self.FindName("txtLengthC")
        self.txtLengthD = self.FindName("txtLengthD")

        self.btnRun = self.FindName("btnRun")
        self.btnCancel = self.FindName("btnCancel")

        self.load_combobox_data()
        self.saved_settings = settings_manager.load_settings("TrapDrain", DEFAULT_SETTINGS)
        self.apply_settings(self.saved_settings)

        # Sự kiện UI
        if self.header_bar:
            self.header_bar.MouseLeftButtonDown += self.on_drag_window
        if self.btn_close:
            self.btn_close.Click += self.on_cancel
        if self.btnCancel:
            self.btnCancel.Click += self.on_cancel
        if self.btnRun:
            self.btnRun.Click += self.on_run

        self.rbType1.Checked += self.on_type_changed
        self.rbType2.Checked += self.on_type_changed
        self.rbType3.Checked += self.on_type_changed
        self.KeyDown += self.on_key_down

    def load_combobox_data(self):
        # 1. Pipe Types
        pipe_types = list(DB.FilteredElementCollector(doc).OfClass(PipeType).WhereElementIsElementType())
        pipe_types.sort(key=lambda x: get_safe_type_name(x))
        self.pipe_type_dict = {}
        self.cbbPipeType.Items.Clear()
        for pt in pipe_types:
            name = get_safe_type_name(pt)
            if name:
                self.pipe_type_dict[name] = pt.Id
                self.cbbPipeType.Items.Add(name)

        # 2. Pipe System Types
        sys_types = list(DB.FilteredElementCollector(doc).OfClass(PipingSystemType).WhereElementIsElementType())
        sys_types.sort(key=lambda x: get_safe_type_name(x))
        self.pipe_sys_dict = {}
        self.cbbPipeSystem.Items.Clear()
        for st in sys_types:
            name = get_safe_type_name(st)
            if name:
                self.pipe_sys_dict[name] = st.Id
                self.cbbPipeSystem.Items.Add(name)

    def apply_settings(self, s):
        # Chọn loại bẫy theo initial_type hoặc cấu hình
        ttype = self.initial_type if self.initial_type in (1, 2, 3) else int(s.get("trap_type", 1))
        if ttype == 2:
            self.rbType2.IsChecked = True
        elif ttype == 3:
            self.rbType3.IsChecked = True
        else:
            self.rbType1.IsChecked = True

        # Chọn Pipe Type
        p_name = s.get("pipe_type_name", "")
        if p_name and p_name in self.pipe_type_dict:
            self.cbbPipeType.SelectedItem = p_name
        elif self.cbbPipeType.Items.Count > 0:
            self.cbbPipeType.SelectedIndex = 0

        # Chọn Pipe System
        sys_name = s.get("pipe_system_name", "")
        matched_sys = False
        if sys_name and sys_name in self.pipe_sys_dict:
            self.cbbPipeSystem.SelectedItem = sys_name
            matched_sys = True
        else:
            # Tìm hệ condensate / sanitary
            for i in range(self.cbbPipeSystem.Items.Count):
                it = str(self.cbbPipeSystem.Items[i]).lower()
                if any(k in it for k in ("condens", "drain", "ngung", "sanitar")):
                    self.cbbPipeSystem.SelectedIndex = i
                    matched_sys = True
                    break
        if not matched_sys and self.cbbPipeSystem.Items.Count > 0:
            self.cbbPipeSystem.SelectedIndex = 0

        self.txtDiameter.Text = str(s.get("diameter", "27"))
        self.txtSlope.Text = str(s.get("slope", "1"))
        self.txtLengthA.Text = str(s.get("length_a", "150"))
        self.txtLengthB.Text = str(s.get("length_b", "200"))
        self.txtLengthC.Text = str(s.get("length_c", "150"))
        self.txtLengthD.Text = str(s.get("length_d", "200"))

        self.update_diagram()

    def update_diagram(self):
        try:
            if self.rbType2.IsChecked:
                # Type 2: P-Trap xả cặn đáy sau (Rear Cleanout)
                self.lineB.Y2 = 105
                self.lineC.Y1 = 105
                self.lineC.Y2 = 105
                self.lineD.Y1 = 105
                self.lineD.Y2 = 55
                self.lineOut.Y1 = 55
                self.lineOut.Y2 = 62
                if self.lineCap:
                    self.lineCap.X1 = 200
                    self.lineCap.Y1 = 105
                    self.lineCap.X2 = 235
                    self.lineCap.Y2 = 105
                    self.lineCap.Visibility = Visibility.Visible
                if self.lblCap:
                    self.lblCap.SetValue(System.Windows.Controls.Canvas.LeftProperty, float(205))
                    self.lblCap.SetValue(System.Windows.Controls.Canvas.TopProperty, float(110))
                    self.lblCap.Visibility = Visibility.Visible
            elif self.rbType3.IsChecked:
                # Type 3: P-Trap xả cặn đáy trước (Front Cleanout)
                self.lineB.Y2 = 105
                self.lineC.Y1 = 105
                self.lineC.Y2 = 105
                self.lineD.Y1 = 105
                self.lineD.Y2 = 55
                self.lineOut.Y1 = 55
                self.lineOut.Y2 = 62
                if self.lineCap:
                    self.lineCap.X1 = 120
                    self.lineCap.Y1 = 105
                    self.lineCap.X2 = 85
                    self.lineCap.Y2 = 105
                    self.lineCap.Visibility = Visibility.Visible
                if self.lblCap:
                    self.lblCap.SetValue(System.Windows.Controls.Canvas.LeftProperty, float(75))
                    self.lblCap.SetValue(System.Windows.Controls.Canvas.TopProperty, float(110))
                    self.lblCap.Visibility = Visibility.Visible
            else:
                # Type 1: Inverted U-Trap (lên B, qua C, xuống D)
                self.lineB.Y2 = 25
                self.lineC.Y1 = 25
                self.lineC.Y2 = 25
                self.lineD.Y1 = 25
                self.lineD.Y2 = 75
                self.lineOut.Y1 = 75
                self.lineOut.Y2 = 82
                if self.lineCap:
                    self.lineCap.Visibility = Visibility.Collapsed
                if self.lblCap:
                    self.lblCap.Visibility = Visibility.Collapsed
        except Exception:
            pass

    def on_type_changed(self, sender, args):
        self.update_diagram()

    def on_drag_window(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def on_cancel(self, sender, args):
        self.is_confirmed = False
        self.Close()

    def on_key_down(self, sender, args):
        if args.Key == Key.Escape:
            self.on_cancel(sender, args)
        elif args.Key == Key.Enter:
            self.on_run(sender, args)

    def on_run(self, sender, args):
        try:
            dia = float(self.txtDiameter.Text.strip())
            slope = float(self.txtSlope.Text.strip())
            la = float(self.txtLengthA.Text.strip())
            lb = float(self.txtLengthB.Text.strip())
            lc = float(self.txtLengthC.Text.strip())
            ld = float(self.txtLengthD.Text.strip())
        except ValueError:
            forms.alert("Vui lòng nhập đúng định dạng số cho tất cả kích thước.", title="[PYKHANG] Trap Drain")
            return

        if dia < 10 or dia > 200:
            forms.alert("Đường kính ống không hợp lệ (10 - 200 mm).", title="[PYKHANG] Trap Drain")
            return
        if la < 30 or lb < 30 or lc < 30 or ld < 30:
            forms.alert("Kích thước các đoạn A, B, C, D tối thiểu phải từ 30mm.", title="[PYKHANG] Trap Drain")
            return

        selected_pipe_name = str(self.cbbPipeType.SelectedItem or "")
        selected_sys_name = str(self.cbbPipeSystem.SelectedItem or "")

        if selected_pipe_name not in self.pipe_type_dict:
            forms.alert("Vui lòng chọn Loại ống (Pipe Type).", title="[PYKHANG] Trap Drain")
            return
        if selected_sys_name not in self.pipe_sys_dict:
            forms.alert("Vui lòng chọn Hệ thống (Pipe System).", title="[PYKHANG] Trap Drain")
            return

        ttype = 1
        if self.rbType2.IsChecked: ttype = 2
        elif self.rbType3.IsChecked: ttype = 3

        save_dict = {
            "trap_type": ttype,
            "pipe_type_name": selected_pipe_name,
            "pipe_system_name": selected_sys_name,
            "diameter": str(dia),
            "slope": str(slope),
            "length_a": str(la),
            "length_b": str(lb),
            "length_c": str(lc),
            "length_d": str(ld)
        }
        settings_manager.save_settings("TrapDrain", save_dict)

        self.validated_settings = {
            "trap_type": ttype,
            "pipe_type_id": self.pipe_type_dict[selected_pipe_name],
            "sys_type_id": self.pipe_sys_dict[selected_sys_name],
            "diameter_mm": dia,
            "slope_pct": slope,
            "length_a_mm": la,
            "length_b_mm": lb,
            "length_c_mm": lc,
            "length_d_mm": ld
        }
        self.is_confirmed = True
        self.Close()


def run_trap_drain(initial_type=1):
    """Hàm chạy chính của Trap Drain (dùng chung cho cả 3 nút Type 1, 2, 3)."""
    # 1. Chọn thiết bị FCU / AHU
    units = []
    sel_ids = uidoc.Selection.GetElementIds()
    for eid in sel_ids:
        elem = doc.GetElement(eid)
        if isinstance(elem, DB.FamilyInstance) and elem.MEPModel is not None:
            units.append(elem)

    if not units:
        try:
            refs = uidoc.Selection.PickObjects(
                UI.Selection.ObjectType.Element,
                UnitSelectionFilter(),
                "Pykhang: Chọn các thiết bị FCU / AHU cần tạo bẫy nước ngưng (Nhấn Finish để xác nhận)"
            )
            for r in refs:
                e = doc.GetElement(r.ElementId)
                if isinstance(e, DB.FamilyInstance):
                    units.append(e)
        except OperationCanceledException:
            return

    if not units:
        forms.alert("Chưa chọn thiết bị FCU/AHU nào.", title="[PYKHANG] Trap Drain")
        return

    # 2. Mở giao diện cấu hình
    candidates = [
        os.path.join(os.path.dirname(__file__), "..", "Pykhang.tab", "HVAC.panel", "col3.stack", "FCU.pulldown", "TrapDrain.xaml"),
        os.path.join(os.path.dirname(__file__), "..", "Pykhang.tab", "HVAC.panel", "col3.stack", "TrapDrain.pulldown", "TrapDrain.xaml"),
        os.path.join(os.path.dirname(__file__), "..", "Pykhang.tab", "HVAC.panel", "col2.stack", "TrapDrain.pulldown", "TrapDrain.xaml"),
    ]
    xaml_path = None
    for cp in candidates:
        if os.path.exists(cp):
            xaml_path = os.path.abspath(cp)
            break
    if not xaml_path:
        xaml_path = os.path.abspath(candidates[0])
    win = TrapDrainWindow(xaml_path, initial_type=initial_type)
    win.ShowDialog()

    if not win.is_confirmed:
        return

    cfg = win.validated_settings
    ttype = cfg["trap_type"]
    pipe_type_id = cfg["pipe_type_id"]
    sys_type_id = cfg["sys_type_id"]
    dia_ft = mm_to_feet(cfg["diameter_mm"])
    slope = cfg["slope_pct"] / 100.0

    a_ft = mm_to_feet(cfg["length_a_mm"])
    b_ft = mm_to_feet(cfg["length_b_mm"])
    c_ft = mm_to_feet(cfg["length_c_mm"])
    d_ft = mm_to_feet(cfg["length_d_mm"])

    v_up = DB.XYZ(0, 0, 1)
    v_down = DB.XYZ(0, 0, -1)

    committed_units = []
    unit_rollback_unverified = []

    TS = DB.TransactionStatus
    # Native group owned here (not revit.TransactionGroup): that wrapper's __exit__ calls group.RollBack on
    # any exception without checking the child, so child/outer completion must be proven before the group.
    tg = DB.TransactionGroup(doc, "[PYKHANG] Trap Drain")
    t = DB.Transaction(doc, "Vẽ cụm bẫy nước ngưng")
    tentative_units = []
    unit_records = []
    run_error = None
    if tg.Start() != TS.Started:
        raise RuntimeError("TransactionGroup.Start không thành công; chưa thay đổi mô hình.")
    else:
        try:
            if t.Start() != TS.Started:
                raise RuntimeError("Transaction.Start không thành công")
            _apply_trap_failure_options(t)  # Start resets options: apply AFTER it

            for unit in units:
                conn = find_condensate_connector(unit)
                if not conn:
                    continue

                level_id = conn_utils.get_level_id(doc, conn)
                p0 = conn.Origin
                v_out = get_run_direction(conn)

                stub_cleanout_ft = mm_to_feet(80)
                run_len = mm_to_feet(300)
                p1 = p0 + v_out.Multiply(a_ft)

                # Per-unit SubTransaction: a failed unit rolls back only its own pipes.
                st = DB.SubTransaction(doc)
                if st.Start() != DB.TransactionStatus.Started:
                    logger.warn("Không mở được SubTransaction cho thiết bị {}".format(unit.Id.Value))
                    continue
                try:
                    if ttype == 1:
                        # Type 1: Inverted U-Trap (lên B, qua C, xuống D, xả dốc)
                        p2 = p1 + v_up.Multiply(b_ft)
                        p3 = p2 + v_out.Multiply(c_ft)
                        p4 = p3 + v_down.Multiply(d_ft)
                        p5 = p4 + v_out.Multiply(run_len) + v_down.Multiply(run_len * slope)

                        pipe1 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p0, p1)
                        pipe2 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p1, p2)
                        pipe3 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p2, p3)
                        pipe4 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p3, p4)
                        pipe5 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p4, p5)

                        unit_pipes = [pipe1, pipe2, pipe3, pipe4, pipe5]
                        for p in unit_pipes:
                            param_dia = p.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
                            if param_dia and not param_dia.IsReadOnly:
                                param_dia.Set(dia_ft)
                        doc.Regenerate()

                        _require(connect_to_fcu(doc, pipe1, conn, p0), "nối FCU")
                        _require(connect_two_pipes_elbow(doc, pipe1, pipe2, p1), "cút 1-2")
                        _require(connect_two_pipes_elbow(doc, pipe2, pipe3, p2), "cút 2-3")
                        _require(connect_two_pipes_elbow(doc, pipe3, pipe4, p3), "cút 3-4")
                        _require(connect_two_pipes_elbow(doc, pipe4, pipe5, p4), "cút 4-5")

                    elif ttype == 2:
                        # Type 2: P-Trap đáy có Nút bịt xả cặn sau (Rear Cleanout)
                        p2 = p1 + v_down.Multiply(b_ft)
                        p3 = p2 + v_out.Multiply(c_ft)
                        p4 = p3 + v_up.Multiply(d_ft)
                        p5 = p4 + v_out.Multiply(run_len) + v_down.Multiply(run_len * slope)
                        p_stub = p2 - v_out.Multiply(stub_cleanout_ft)

                        pipe1 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p0, p1)
                        pipe2 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p1, p2)
                        pipe3 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p2, p3)
                        pipe_stub = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p2, p_stub)
                        pipe4 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p3, p4)
                        pipe5 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p4, p5)

                        unit_pipes = [pipe1, pipe2, pipe3, pipe_stub, pipe4, pipe5]
                        for p in unit_pipes:
                            param_dia = p.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
                            if param_dia and not param_dia.IsReadOnly:
                                param_dia.Set(dia_ft)
                        doc.Regenerate()

                        _require(connect_to_fcu(doc, pipe1, conn, p0), "nối FCU")
                        _require(connect_two_pipes_elbow(doc, pipe1, pipe2, p1), "cút 1-2")
                        _require(connect_three_pipes_tee(doc, pipe3, pipe_stub, pipe2, p2), "tê nhánh")
                        doc.Regenerate()
                        _require(place_cap_safe(doc, pipe_stub), "gắn nắp bịt cleanout cap")
                        _require(connect_two_pipes_elbow(doc, pipe3, pipe4, p3), "cút 3-4")
                        _require(connect_two_pipes_elbow(doc, pipe4, pipe5, p4), "cút 4-5")

                    else:
                        # Type 3: P-Trap đáy có Nút bịt xả cặn trước (Front Cleanout)
                        p2 = p1 + v_down.Multiply(b_ft)
                        p3 = p2 + v_out.Multiply(c_ft)
                        p4 = p3 + v_up.Multiply(d_ft)
                        p5 = p4 + v_out.Multiply(run_len) + v_down.Multiply(run_len * slope)
                        p_stub = p3 + v_out.Multiply(stub_cleanout_ft)

                        pipe1 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p0, p1)
                        pipe2 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p1, p2)
                        pipe3 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p2, p3)
                        pipe4 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p3, p4)
                        pipe_stub = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p3, p_stub)
                        pipe5 = Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, p4, p5)

                        unit_pipes = [pipe1, pipe2, pipe3, pipe4, pipe_stub, pipe5]
                        for p in unit_pipes:
                            param_dia = p.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
                            if param_dia and not param_dia.IsReadOnly:
                                param_dia.Set(dia_ft)
                        doc.Regenerate()

                        _require(connect_to_fcu(doc, pipe1, conn, p0), "nối FCU")
                        _require(connect_two_pipes_elbow(doc, pipe1, pipe2, p1), "cút 1-2")
                        _require(connect_two_pipes_elbow(doc, pipe2, pipe3, p2), "cút 2-3")
                        _require(connect_three_pipes_tee(doc, pipe3, pipe_stub, pipe4, p3), "tê nhánh")
                        doc.Regenerate()
                        _require(place_cap_safe(doc, pipe_stub), "gắn nắp bịt cleanout cap")
                        _require(connect_two_pipes_elbow(doc, pipe4, pipe5, p4), "cút 4-5")

                    doc.Regenerate()
                    _verify_unit_topology(doc, unit, conn.Id, [p.Id for p in unit_pipes])
                    # Tentative: counted as final only after the OUTER Commit + post-Commit topology check.
                    if st.Commit() != DB.TransactionStatus.Committed:
                        raise RuntimeError("SubTransaction không commit")
                    tentative_units.append(unit)
                    unit_records.append((unit.Id, conn.Id, [p.Id for p in unit_pipes]))
                except Exception as ex:
                    st_status = st.GetStatus()
                    if st_status == DB.TransactionStatus.Started:  # RollBack contract: Started only
                        try:
                            st.RollBack()
                        except Exception as rb_ex:
                            logger.error("RollBack SubTransaction thiết bị %s gặp lỗi: %s", unit.Id.Value, rb_ex)
                        st_status = st.GetStatus()

                    if st_status != DB.TransactionStatus.RolledBack:
                        logger.error("Không xác nhận được hoàn tác SubTransaction thiết bị %s (status %s)", unit.Id.Value, st_status)
                        unit_rollback_unverified.append(unit)
                        # Dừng toàn bộ batch ngay lập tức! Tuyệt đối không gọi outer.Commit khi child chưa terminal!
                        raise RuntimeError(
                            "SubTransaction thiết bị {} không ở trạng thái RolledBack (status={}); dừng toàn bộ batch để bảo vệ giao dịch ngoài.".format(
                                unit.Id.Value, st_status
                            )
                        )
                    logger.warn("Bỏ qua thiết bị %s (đã hoàn tác): %s", unit.Id.Value, ex)

            if unit_rollback_unverified:
                raise RuntimeError("Có thiết bị không hoàn tác được SubTransaction; hủy toàn bộ giao dịch ngoài.")

            outer_status = t.Commit()
            if outer_status != DB.TransactionStatus.Committed:
                raise RuntimeError("Transaction ngoài không commit: {}".format(outer_status))
            # Post-Commit: re-read by Id and verify the committed assembly while the group can still roll back.
            for u_id, c_id, p_ids in unit_records:
                _verify_unit_topology(doc, doc.GetElement(u_id), c_id, p_ids)
            if tg.Assimilate() != TS.Committed:
                raise RuntimeError("TransactionGroup không thể Assimilate")
            committed_units = list(tentative_units)
        except Exception as ex:
            run_error = ex
            committed_units = []

    if run_error is not None:
        # Nothing from this run is reported as saved. Child/outer must be terminal BEFORE the group is touched.
        try:
            logger.error("Lỗi vẽ bẫy nước ngưng (không lưu thiết bị nào): %s", run_error)
        except Exception:
            pass
        notes = []
        if not _finish_trap_handle(t, "outer", notes):
            outcome = "unresolved"
        elif _safe_status(tg) == TS.Committed:
            outcome = "unresolved"
            notes.append("group already committed; model changes persist")
        else:
            outcome = "reverted" if _finish_trap_handle(tg, "group", notes) else "unresolved"
        if outcome == "unresolved":
            logger.error("[PYKHANG] Trap UNRESOLVED: %s", "; ".join(notes))
            raise RuntimeError("Giao dịch bẫy nước ngưng không thể đưa về trạng thái terminal an toàn ({}).".format("; ".join(notes)))
    for label, h in (("outer", t), ("group", tg)):
        try:
            h.Dispose()
        except Exception as ex_d:
            logger.error("%s Dispose raised: %s", label, ex_d)

    success_units = len(committed_units)
    if unit_rollback_unverified:
        forms.alert(
            "Có {} thiết bị không xác nhận được hoàn tác phần lỗi. Kiểm tra/Undo thủ công và xem log.".format(
                len(unit_rollback_unverified)),
            title="[PYKHANG] Trap Drain"
        )
    elif success_units > 0:
        forms.alert(
            "Đã vẽ bẫy nước ngưng cho {} thiết bị (đã lưu).".format(success_units),
            title="[PYKHANG] Trap Drain"
        )
    else:
        forms.alert(
            "Không lưu được bẫy nước ngưng nào. Kiểm tra cổng kết nối/thông số; xem log.",
            title="[PYKHANG] Trap Drain"
        )
