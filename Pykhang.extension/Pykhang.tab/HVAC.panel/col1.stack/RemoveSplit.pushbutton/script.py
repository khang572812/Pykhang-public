# -*- coding: utf-8 -*-
"""Remove a duct Union and merge its two connected straight ducts safely."""
__title__ = "Remove\nSplit"
__doc__ = "Gộp hai ống gió đồng trục nối qua Union; bỏ qua trường hợp không bảo toàn được."
__author__ = "Pykhang"
import os
import sys
_here = os.path.dirname(__file__)
_lib = os.path.abspath(os.path.join(_here, '..', '..', '..', '..', 'lib'))
if _lib not in sys.path:
    sys.path.insert(0, _lib)
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.DB.Mechanical import Duct, MechanicalFitting
from Autodesk.Revit.Exceptions import OperationCanceledException
import settings_manager
import clr
clr.AddReference('PresentationFramework')
from System.Windows.Input import Key

doc = revit.doc
uidoc = revit.uidoc
TOL = 1.0 / 304.8  # 1 mm in Revit internal feet


def idval(element_id):
    return element_id.Value


def is_union(e):
    if not isinstance(e, DB.FamilyInstance):
        return False
    try:
        return isinstance(e.MEPModel, MechanicalFitting) and e.MEPModel.PartType == DB.PartType.Union
    except Exception:
        return False


class UnionFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, e):
        return is_union(e)
    def AllowReference(self, ref, point):
        return False


class RemoveSplitWindow(forms.WPFWindow):
    def __init__(self):
        forms.WPFWindow.__init__(self, os.path.join(_here, 'RemoveSplit.xaml'))
        try:
            import pk_styles
            pk_styles.apply(self)
        except Exception:
            pass
        self.is_confirmed = False
        self.header_bar = self.FindName('HeaderBar')
        self.rbManual = self.FindName('rbManual')
        self.rbCurrentView = self.FindName('rbCurrentView')
        cfg = settings_manager.load_settings('RemoveSplit', {'scope': 'manual'})
        self.rbCurrentView.IsChecked = cfg.get('scope') == 'view'
        self.rbManual.IsChecked = not self.rbCurrentView.IsChecked
        self.header_bar.MouseLeftButtonDown += self.drag
        self.FindName('btnClose').Click += self.cancel
        self.FindName('btnCancel').Click += self.cancel
        self.FindName('btnRun').Click += self.run
        self.KeyDown += self.key
    def drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass
    def cancel(self, sender, args):
        self.Close()
    def key(self, sender, args):
        if args.Key == Key.Escape:
            self.cancel(sender, args)
        elif args.Key == Key.Enter:
            self.run(sender, args)
    def run(self, sender, args):
        self.scope = 'view' if self.rbCurrentView.IsChecked else 'manual'
        settings_manager.save_settings('RemoveSplit', {'scope': self.scope})
        self.is_confirmed = True
        self.Close()


def physical_refs(conn):
    return [r for r in conn.AllRefs if r.Owner.Id != conn.Owner.Id and r.ConnectorType == DB.ConnectorType.End and conn.IsConnectedTo(r)]


def duct_ends(duct):
    conns = list(duct.ConnectorManager.Connectors)
    if len(conns) != 2 or any(c.ConnectorType != DB.ConnectorType.End for c in conns):
        raise ValueError('Ống có nhánh hoặc Connector không hỗ trợ')
    return conns


def insulation(duct):
    ids = list(DB.InsulationLiningBase.GetInsulationIds(doc, duct.Id))
    lining = list(DB.InsulationLiningBase.GetLiningIds(doc, duct.Id))
    if lining or len(ids) > 1:
        raise ValueError('Ống có lining hoặc nhiều lớp insulation')
    if not ids:
        return None
    ins = doc.GetElement(ids[0])
    return (idval(ins.GetTypeId()), ins.Thickness)


def parameter_id(duct, bip):
    p = duct.get_Parameter(bip)
    if p is None or not p.HasValue:
        raise ValueError('Không đọc được loại hệ thống')
    return idval(p.AsElementId())


def near_connector(duct, point):
    conns = duct_ends(duct)
    matches = [c for c in conns if c.Origin.DistanceTo(point) <= TOL]
    if len(matches) != 1:
        raise ValueError('Không tìm được Connector tại đầu ống')
    return matches[0]


def checked_pair(union):
    if union.Pinned or union.GroupId != DB.ElementId.InvalidElementId:
        raise ValueError('Union bị pin hoặc thuộc group')
    uc = list(union.MEPModel.ConnectorManager.Connectors)
    if len(uc) != 2 or any(c.ConnectorType != DB.ConnectorType.End for c in uc):
        raise ValueError('Union không có đúng hai đầu')
    ducts = []
    for c in uc:
        refs = physical_refs(c)
        if len(refs) != 1 or not isinstance(refs[0].Owner, Duct):
            raise ValueError('Union không nối đúng hai ống gió')
        ducts.append(refs[0].Owner)
    a, b = ducts
    if a.Id == b.Id:
        raise ValueError('Hai đầu nối cùng một ống')
    for d in ducts:
        if d.Pinned or d.GroupId != DB.ElementId.InvalidElementId:
            raise ValueError('Ống bị pin hoặc thuộc group')
        if not isinstance(d.Location.Curve, DB.Line):
            raise ValueError('Ống không thẳng')
    if a.GetTypeId() != b.GetTypeId():
        raise ValueError('Duct Type khác nhau')
    if parameter_id(a, DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM) != parameter_id(b, DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM):
        raise ValueError('System Type khác nhau')
    ia, ib = insulation(a), insulation(b)
    if (ia is None) != (ib is None) or (ia is not None and (ia[0] != ib[0] or abs(ia[1] - ib[1]) > TOL)):
        raise ValueError('Cách nhiệt hai ống khác nhau')
    ends = []
    for d in ducts:
        conns = duct_ends(d)
        joint = [c for c in conns if any(r.Owner.Id == union.Id for r in physical_refs(c))]
        if len(joint) != 1:
            raise ValueError('Không xác định được đầu nối Union')
        other = [c for c in conns if c.Id != joint[0].Id][0]
        if joint[0].Shape != other.Shape:
            raise ValueError('Tiết diện không đồng nhất')
        ends.append((joint[0], other))
    x, y = ends[0][0], ends[1][0]
    if x.Shape != y.Shape:
        raise ValueError('Tiết diện khác nhau')
    if x.Shape == DB.ConnectorProfileType.Round:
        same = abs(x.Radius - y.Radius) <= TOL
    else:
        same = abs(x.Width - y.Width) <= TOL and abs(x.Height - y.Height) <= TOL
    if not same:
        raise ValueError('Kích thước ống khác nhau')
    p, q = ends[0][1].Origin, ends[1][1].Origin
    v = (q - p).Normalize()
    for d in ducts:
        curve = d.Location.Curve
        direction = (curve.GetEndPoint(1) - curve.GetEndPoint(0)).Normalize()
        if abs(direction.DotProduct(v)) < 0.999999:
            raise ValueError('Ống không cùng hướng')
        for k in (0, 1):
            delta = curve.GetEndPoint(k) - p
            if (delta - v.Multiply(delta.DotProduct(v))).GetLength() > TOL:
                raise ValueError('Ống không cùng tim')
    # Reject reversed or overlapping segments, and Union locations outside their ends.
    coords = [(ends[i][j].Origin - p).DotProduct(v) for i in (0, 1) for j in (0, 1)]
    if coords[0] < -TOL or coords[2] > coords[3] + TOL or coords[0] > coords[2] + TOL:
        raise ValueError('Hình học Union không hợp lệ')
    for pair in ends:
        if len(physical_refs(pair[1])) > 1:
            raise ValueError('Đầu xa có nhiều kết nối')
    return a, b, ends, ia



def connection_snapshot(conn):
    """Keep port identity: zero-span unions can have coincident opposite ports."""
    refs = physical_refs(conn)
    if len(refs) > 1:
        raise ValueError('Đầu ống có nhiều kết nối')
    if not refs:
        return None
    peer = refs[0]
    return (peer.Owner.Id, peer.Id, peer.Origin, peer.CoordinateSystem.BasisZ)


def resolve_peer(record):
    owner_id, port_id, point, direction = record
    owner = doc.GetElement(owner_id)
    if owner is None:
        raise ValueError('Mất đối tượng kết nối ngoài')
    cm = owner.ConnectorManager if hasattr(owner, 'ConnectorManager') else owner.MEPModel.ConnectorManager
    matches = [c for c in cm.Connectors if c.Id == port_id and c.ConnectorType == DB.ConnectorType.End]
    if len(matches) != 1:
        raise ValueError('Không tìm được đúng ID Connector đã lưu')
    peer = matches[0]
    if peer.Origin.DistanceTo(point) > TOL or peer.CoordinateSystem.BasisZ.DotProduct(direction) < 0.999999:
        raise ValueError('Vị trí hoặc hướng Connector ngoài thay đổi')
    return peer


def verify_connection(duct, point, record, reconnect=False):
    conn = near_connector(duct, point)
    refs = physical_refs(conn)
    if record is None:
        if refs:
            raise ValueError('Xuất hiện kết nối ngoài dự kiến')
        return
    peer = resolve_peer(record)
    if conn.Origin.DistanceTo(peer.Origin) > TOL or conn.CoordinateSystem.BasisZ.DotProduct(peer.CoordinateSystem.BasisZ) > -0.999999:
        raise ValueError('Connector không trùng vị trí hoặc ngược hướng')
    if reconnect and not refs:
        # Do not detach another run that may have claimed this port.
        if physical_refs(peer):
            raise ValueError('Connector ngoài đang nối với đối tượng khác')
        conn.ConnectTo(peer)
        doc.Regenerate()
        conn = near_connector(duct, point)
        peer = resolve_peer(record)
        refs = physical_refs(conn)
    if len(refs) != 1 or refs[0].Owner.Id != record[0] or refs[0].Id != record[1] or not conn.IsConnectedTo(peer):
        raise ValueError('Không bảo toàn được đúng Connector đã kết nối')


def merge(union):
    a, b, ends, ins = checked_pair(union)
    p, q = ends[0][1].Origin, ends[1][1].Origin
    preserved = connection_snapshot(ends[0][1])
    remote = connection_snapshot(ends[1][1])
    keep_forward = a.Location.Curve.GetEndPoint(0).DistanceTo(p) <= TOL
    allowed = set([idval(union.Id), idval(b.Id)])
    allowed.update(idval(i) for i in DB.InsulationLiningBase.GetInsulationIds(doc, b.Id))
    union_ins = list(DB.InsulationLiningBase.GetInsulationIds(doc, union.Id))
    if len(union_ins) > 1 or list(DB.InsulationLiningBase.GetLiningIds(doc, union.Id)):
        raise ValueError('Union có lining hoặc nhiều lớp insulation')
    if union_ins:
        ui = doc.GetElement(union_ins[0])
        if ins is None or idval(ui.GetTypeId()) != ins[0] or abs(ui.Thickness - ins[1]) > TOL:
            raise ValueError('Cách nhiệt Union khác với ống')
        allowed.add(idval(ui.Id))
    # Revit may attach an anonymous internal Element to a duct fitting.
    # Admit only direct dependents with no category, type, or children.
    for dep_id in union.GetDependentElements(None):
        dep = doc.GetElement(dep_id)
        if dep is None or dep.Id == union.Id or idval(dep.Id) in allowed:
            continue
        if (dep.GetType() == clr.GetClrType(DB.Element) and dep.Category is None
                and dep.GetTypeId() == DB.ElementId.InvalidElementId
                and all(x == dep.Id for x in dep.GetDependentElements(None))):
            allowed.add(idval(dep.Id))
    deleted = doc.Delete(union.Id)
    if any(idval(i) not in allowed for i in deleted):
        raise ValueError('Xóa Union ảnh hưởng đối tượng phụ thuộc')
    deleted = doc.Delete(b.Id)
    if any(idval(i) not in allowed for i in deleted):
        raise ValueError('Xóa ống ảnh hưởng đối tượng phụ thuộc')
    a.Location.Curve = DB.Line.CreateBound(p, q) if keep_forward else DB.Line.CreateBound(q, p)
    doc.Regenerate()
    verify_connection(a, p, preserved, reconnect=True)
    verify_connection(a, q, remote, reconnect=True)
    actual = insulation(a)
    if (ins is None) != (actual is None) or (ins is not None and (ins[0] != actual[0] or abs(ins[1]-actual[1]) > TOL)):
        raise ValueError('Không bảo toàn được cách nhiệt')
    curve = a.Location.Curve
    if min(curve.GetEndPoint(0).DistanceTo(p) + curve.GetEndPoint(1).DistanceTo(q), curve.GetEndPoint(1).DistanceTo(p) + curve.GetEndPoint(0).DistanceTo(q)) > 2*TOL:
        raise ValueError('Hình học sau gộp bị thay đổi')
    return (a.Id, p, q, ins, preserved, remote)


def verify_committed(state):
    aid, p, q, ins, preserved, remote = state
    a = doc.GetElement(aid)
    if a is None:
        raise ValueError('Mất ống sau commit')
    curve = a.Location.Curve
    if min(curve.GetEndPoint(0).DistanceTo(p) + curve.GetEndPoint(1).DistanceTo(q), curve.GetEndPoint(1).DistanceTo(p) + curve.GetEndPoint(0).DistanceTo(q)) > 2*TOL:
        raise ValueError('Hình học thay đổi sau commit')
    actual = insulation(a)
    if (ins is None) != (actual is None) or (ins is not None and (ins[0] != actual[0] or abs(ins[1] - actual[1]) > TOL)):
        raise ValueError('Cách nhiệt thay đổi sau commit')
    verify_connection(a, p, preserved)
    verify_connection(a, q, remote)


def main():
    win = RemoveSplitWindow()
    win.ShowDialog()
    if not win.is_confirmed:
        return
    if win.scope == 'manual':
        try:
            refs = uidoc.Selection.PickObjects(UI.Selection.ObjectType.Element, UnionFilter(), 'Chọn các Union ống gió, sau đó Finish')
            ids = [r.ElementId for r in refs]
        except OperationCanceledException:
            return
    else:
        ids = [e.Id for e in DB.FilteredElementCollector(doc, doc.ActiveView.Id).OfCategory(DB.BuiltInCategory.OST_DuctFitting).WhereElementIsNotElementType() if is_union(e)]
    if not ids:
        forms.alert('Không tìm thấy Union ống gió.', title='Remove Split')
        return
    ok, failed = 0, []
    for eid in ids:
        e = doc.GetElement(eid)
        if e is None or not is_union(e):
            continue
        try:
            with revit.TransactionGroup('[PYKHANG] Remove Split {}'.format(idval(eid))):
                t = DB.Transaction(doc, 'Gộp Union {}'.format(idval(eid)))
                try:
                    t.Start()
                    state = merge(e)
                    status = t.Commit()
                    if status != DB.TransactionStatus.Committed:
                        raise ValueError('Revit không commit thay đổi')
                except Exception:
                    if t.GetStatus() == DB.TransactionStatus.Started:
                        t.RollBack()
                    raise
                verify_committed(state)
            ok += 1
        except Exception as ex:
            failed.append((idval(eid), str(ex)))
    output = script.get_output()
    if failed:
        output.print_md('### Union bỏ qua hoặc không thể gộp')
        for eid, reason in failed:
            output.print_md('- {}: {}'.format(eid, reason))
    forms.alert('Đã gộp: {} Union.\nBỏ qua/lỗi: {}.{}'.format(ok, len(failed), '\nXem cửa sổ Output để biết lý do.' if failed else ''), title='Remove Split')


if __name__ == '__main__':
    main()
