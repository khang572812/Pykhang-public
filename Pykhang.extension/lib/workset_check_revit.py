# -*- coding: utf-8 -*-
"""Workset Check - phần Revit: luật trong RVT, quét đối tượng MEP, chuyển workset."""
from __future__ import unicode_literals

from Autodesk.Revit import DB
from System.Collections.Generic import List

import mep_setting_access
import water_material_rules as wmr
import workset_check_core as core

TX_SAVE = u"[PYKHANG] Lưu luật workset"
TX_MOVE = u"[PYKHANG] Chuyển workset"

_B = DB.BuiltInCategory
# category -> nhóm luật theo category ("" = theo hệ nối vào)
CATEGORIES = (
    (_B.OST_DuctCurves, ""), (_B.OST_FlexDuctCurves, ""), (_B.OST_DuctFitting, ""),
    (_B.OST_DuctAccessory, ""), (_B.OST_DuctTerminal, ""),
    (_B.OST_PipeCurves, ""), (_B.OST_FlexPipeCurves, ""), (_B.OST_PipeFitting, ""),
    (_B.OST_PipeAccessory, ""), (_B.OST_Sprinklers, ""),
    (_B.OST_MechanicalEquipment, "mech_equipment"), (_B.OST_PlumbingFixtures, "plumbing_fixtures"),
    (_B.OST_CableTray, "cable_tray"), (_B.OST_CableTrayFitting, "cable_tray"),
    (_B.OST_Conduit, "conduit"), (_B.OST_ConduitFitting, "conduit"),
    (_B.OST_ElectricalEquipment, "elec_equipment"), (_B.OST_ElectricalFixtures, "elec_equipment"),
    (_B.OST_LightingFixtures, "lighting"), (_B.OST_LightingDevices, "lighting"),
)
INSULATION = (_B.OST_DuctInsulations, _B.OST_PipeInsulations, _B.OST_DuctLinings)
_DOMAINS = (DB.Domain.DomainHvac, DB.Domain.DomainPiping)


def _int(eid):
    return eid.Value if hasattr(eid, "Value") else eid.IntegerValue


def user_worksets(doc):
    """{id int: name} các User Workset."""
    return dict((_int(ws.Id), ws.Name)
                for ws in DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset))


# ---------------------------------------------------------------- luật

def load_rules(doc):
    return core.normalize(mep_setting_access.load_layer_map(doc, core.RULES_KEY))


def save_rules(doc, rules):
    """None, hoặc chuỗi lỗi."""
    return mep_setting_access.save_layer_map(doc, core.RULES_KEY, core.normalize(rules), TX_SAVE)


def system_types(doc):
    """[(uid, name, nhóm hiển thị)] các Mechanical/Piping System Type, nhóm theo MEP Setting nếu có."""
    try:
        water = (mep_setting_access.load(doc) or {}).get("water_systems") or {}
    except Exception:
        water = {}
    rows = []
    for st in DB.FilteredElementCollector(doc).OfClass(DB.Mechanical.MechanicalSystemType):
        rows.append((st.UniqueId, DB.Element.Name.GetValue(st), u"Ống gió"))
    for st in DB.FilteredElementCollector(doc).OfClass(DB.Plumbing.PipingSystemType):
        name = DB.Element.Name.GetValue(st)
        key = wmr.system_for_system_type(water, st.UniqueId, name)
        rows.append((st.UniqueId, name, u"Ống nước · {}".format(wmr.SYSTEM_DISPLAY_NAMES[key]) if key else u"Ống nước"))
    return sorted(rows, key=lambda r: (r[2], r[1]))


# ---------------------------------------------------------------- quét

class _Systems(object):
    """System Type (uid, name) nối vào 1 đối tượng; cache theo type id."""

    def __init__(self, doc):
        self.doc = doc
        self.cache = {}

    def _pair(self, type_id):
        if type_id is None or type_id == DB.ElementId.InvalidElementId:
            return None
        key = _int(type_id)
        if key not in self.cache:
            st = self.doc.GetElement(type_id)
            self.cache[key] = (st.UniqueId, DB.Element.Name.GetValue(st)) if st is not None else None
        return self.cache[key]

    def of(self, el):
        ids = []
        if isinstance(el, DB.MEPCurve):
            for bip in (DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM, DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM):
                p = el.get_Parameter(bip)
                if p is not None and p.AsElementId() != DB.ElementId.InvalidElementId:
                    ids.append(p.AsElementId())
                    break
        else:
            mgr = getattr(getattr(el, "MEPModel", None), "ConnectorManager", None)
            for c in (mgr.Connectors if mgr is not None else []):
                try:
                    if c.Domain in _DOMAINS and c.MEPSystem is not None:
                        ids.append(c.MEPSystem.GetTypeId())
                except Exception:
                    pass
        out = []
        for type_id in ids:
            pair = self._pair(type_id)
            if pair is not None and pair not in out:
                out.append(pair)
        return out


def _blocked(doc, el):
    gid = el.GroupId
    if gid is not None and gid != DB.ElementId.InvalidElementId:
        return u"Nằm trong Group - sửa trong Group"
    try:
        owned = DB.WorksharingUtils.GetCheckoutStatus(doc, el.Id) == DB.CheckoutStatus.OwnedByOtherUser
    except Exception:
        return u""
    if not owned:
        return u""
    try:
        return u"Đang do {} giữ".format(DB.WorksharingUtils.GetWorksharingTooltipInfo(doc, el.Id).Owner)
    except Exception:
        return u"Đang do người khác giữ"


def _row(el, cat_name, info, res, worksets):
    return {
        "id": _int(el.Id),
        "name": u"{} · {}".format(cat_name, el.Name),
        "system": u", ".join(n for _u, n in info["systems"]) or core.GROUP_LABELS.get(info["group"], u""),
        "current": worksets.get(info["current"], u"?"),
        "expected_id": res["expected"],
        "expected": worksets.get(res["expected"], u"") if res["expected"] is not None else u"",
        "status": res["status"],
        "reason": res["reason"],
    }


SCOPES = (("all", u"Cả model"), ("view", u"View đang mở"), ("mine", u"Đang giữ quyền (đã mượn)"))


def _elements(doc, bic, scope, view):
    col = DB.FilteredElementCollector(doc, view.Id) if scope == "view" else DB.FilteredElementCollector(doc)
    for el in col.OfCategory(bic).WhereElementIsNotElementType():
        if scope == "mine":
            try:
                if DB.WorksharingUtils.GetCheckoutStatus(doc, el.Id) != DB.CheckoutStatus.OwnedByCurrentUser:
                    continue
            except Exception:
                continue
        yield el


def scan(doc, rules=None, scope="all", view=None):
    """(rows sai/cần xem, đếm theo trạng thái). Không sửa model.

    scope: "all" | "view" (đối tượng thấy trong ``view``) | "mine" (đang do mình giữ quyền).
    """
    rules = rules if rules is not None else load_rules(doc)
    worksets = user_worksets(doc)
    systems = _Systems(doc)
    rows, results, infos = [], [], {}
    for bic, group in CATEGORIES:
        for el in _elements(doc, bic, scope, view):
            if getattr(el, "SuperComponent", None) is not None:
                continue  # family lồng: theo family cha
            p = el.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM)
            info = {"current": _int(el.WorksetId), "group": group,
                    "systems": [] if group in ("cable_tray", "conduit") else systems.of(el), "blocked": u""}
            if p is None or p.IsReadOnly:
                info["blocked"] = _blocked(doc, el) or u"Revit khoá workset của đối tượng này"
            res = core.classify(info, rules, worksets)
            if res["status"] == core.WRONG and not info["blocked"]:
                info["blocked"] = _blocked(doc, el)
                if info["blocked"]:
                    res = core.classify(info, rules, worksets)
            infos[_int(el.Id)] = info
            results.append(res)
            if res["status"] in (core.WRONG, core.REVIEW):
                rows.append(_row(el, el.Category.Name, info, res, worksets))
    for bic in INSULATION:  # bảo ôn / lót: theo đối tượng chủ; Revit khoá thì bỏ qua
        for el in _elements(doc, bic, scope, view):
            p = el.get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM)
            host = infos.get(_int(el.HostElementId))
            if p is None or p.IsReadOnly or host is None:
                continue
            info = dict(host, current=_int(el.WorksetId), blocked=u"")
            res = core.classify(info, rules, worksets)
            if res["status"] == core.WRONG:
                info["blocked"] = _blocked(doc, el)
                if info["blocked"]:
                    res = core.classify(info, rules, worksets)
            results.append(res)
            if res["status"] in (core.WRONG, core.REVIEW):
                rows.append(_row(el, el.Category.Name, info, res, worksets))
    return rows, core.summary(results)


# ---------------------------------------------------------------- sửa

BATCH = 300
STOP_AFTER = 2  # số lô liên tiếp hỏng hoàn toàn thì dừng (lỗi hệ thống, chia nhỏ tiếp chỉ tốn thời gian)


class _Failures(DB.IFailuresPreprocessor):
    """Xoá cảnh báo; có lỗi thì ghi lại nội dung Revit và rollback lô (không hiện hộp thoại)."""

    def __init__(self):
        self.errors = []

    def PreprocessFailures(self, accessor):
        for msg in accessor.GetFailureMessages():
            if msg.GetSeverity() == DB.FailureSeverity.Warning:
                accessor.DeleteWarning(msg)
            else:
                self.errors.append(msg.GetDescriptionText())
        return DB.FailureProcessingResult.ProceedWithRollBack if self.errors else DB.FailureProcessingResult.Continue


def _attempt(doc, batch):
    """Chuyển 1 lô trong 1 Transaction. None nếu xong, ngược lại lý do Revit báo."""
    handler = _Failures()
    t = DB.Transaction(doc, TX_MOVE)
    t.Start()
    opts = t.GetFailureHandlingOptions()
    opts.SetFailuresPreprocessor(handler)
    opts.SetClearAfterRollback(True)
    t.SetFailureHandlingOptions(opts)
    try:
        for eid, ws_id in batch:
            if not doc.GetElement(eid).get_Parameter(DB.BuiltInParameter.ELEM_PARTITION_PARAM).Set(int(ws_id)):
                raise Exception(u"Revit không nhận workset mới (ID {})".format(_int(eid)))
    except Exception as ex:
        t.RollBack()
        return u"{}".format(ex)
    if t.Commit() == DB.TransactionStatus.Committed:
        return None
    return u"; ".join(sorted(set(handler.errors))) or u"Revit huỷ giao dịch (không rõ lý do)"


def _run(doc, batch, failed):
    """Chuyển lô; hỏng thì chia đôi để tách đúng phần tử lỗi. -> số đã chuyển."""
    reason = _attempt(doc, batch)
    if reason is None:
        return len(batch)
    if len(batch) == 1:
        failed.append((_int(batch[0][0]), reason))
        return 0
    mid = len(batch) // 2
    return _run(doc, batch[:mid], failed) + _run(doc, batch[mid:], failed)


def move(doc, rows, progress=None):
    """Chuyển workset cho rows [{"id", "expected_id"}] theo lô, gộp thành 1 lần Ctrl+Z.

    progress(done, total) -> True để dừng. -> (done, [(id, lý do)]).
    """
    wanted, failed = [], []
    for r in rows:
        el = doc.GetElement(DB.ElementId(r["id"])) if r.get("expected_id") is not None else None
        if el is None:
            failed.append((r["id"], u"Không còn trong model"))
        elif _int(el.WorksetId) != r["expected_id"]:
            wanted.append((el.Id, r["expected_id"]))
    done, dead = 0, 0
    group = DB.TransactionGroup(doc, TX_MOVE)
    group.Start()
    try:
        for start in range(0, len(wanted), BATCH):
            batch = wanted[start:start + BATCH]
            if (progress and progress(start, len(wanted))) or dead >= STOP_AFTER:
                failed.extend((_int(e), u"Đã dừng, chưa xử lý") for e, _w in batch)
                continue
            ids = List[DB.ElementId]([e for e, _w in batch])
            try:  # mượn trước; phần tử người khác giữ hoặc chưa Reload Latest sẽ không mượn được
                got = set(_int(i) for i in DB.WorksharingUtils.CheckoutElements(doc, ids))
            except Exception as ex:
                failed.extend((_int(e), u"Không mượn được: {}".format(ex)) for e, _w in batch)
                dead += 1
                continue
            ready = [b for b in batch if _int(b[0]) in got]
            failed.extend((_int(e), _blocked(doc, doc.GetElement(e)) or u"Không mượn được (cần Reload Latest?)")
                          for e, _w in batch if _int(e) not in got)
            n = _run(doc, ready, failed) if ready else 0
            done += n
            dead = dead + 1 if n == 0 else 0
        group.Assimilate()
    except Exception:
        if group.HasStarted() and not group.HasEnded():
            group.RollBack()
        raise
    return done, failed
