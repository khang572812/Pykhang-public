# -*- coding: utf-8 -*-
"""Project-local Takeoff discovery and atomic, rolled-back connection trials."""
from __future__ import unicode_literals

import json
from System import Guid, String
from Autodesk.Revit.DB.ExtensibleStorage import Schema, SchemaBuilder, Entity, AccessLevel
from pyrevit import revit, DB, forms, script
import conn_utils
from duct_joint_json import dumps_ascii
from unit_converter import mm_to_feet

logger = script.get_logger()
CHOICE_GUID = '05f83990-372c-4d83-9b88-d966327c952a'
GROUP = DB.RoutingPreferenceRuleGroupType.Junctions


class GeometryError(ValueError):
    """Bad branch/main geometry: no Tap family can fix it, so fail fast."""


class TapFailures(DB.IFailuresPreprocessor):
    """Never leave a failed candidate waiting in a modal failure dialog."""
    def __init__(self):
        self.messages = []

    def PreprocessFailures(self, accessor):
        errors = False
        for failure in accessor.GetFailureMessages():
            if failure.GetSeverity() == DB.FailureSeverity.Warning:
                accessor.DeleteWarning(failure)
            else:
                self.messages.append(failure.GetDescriptionText())
                errors = True
        return (DB.FailureProcessingResult.ProceedWithRollBack if errors
                else DB.FailureProcessingResult.Continue)


def is_tap(symbol, category_id):
    if not isinstance(symbol, DB.FamilySymbol):
        return False
    family = symbol.Family
    if family.FamilyCategoryId.Value != category_id:
        return False
    parameter = family.get_Parameter(DB.BuiltInParameter.FAMILY_CONTENT_PART_TYPE)
    if parameter is None or not parameter.HasValue:
        return False
    allowed = ((DB.PartType.SpudPerpendicular, DB.PartType.SpudAdjustable)
               if category_id == int(DB.BuiltInCategory.OST_PipeFitting)
               else (DB.PartType.TapPerpendicular, DB.PartType.TapAdjustable))
    return parameter.AsInteger() in [int(value) for value in allowed]


def category_for(curve):
    if isinstance(curve, DB.Plumbing.Pipe):
        return int(DB.BuiltInCategory.OST_PipeFitting)
    if isinstance(curve, DB.Mechanical.Duct):
        return int(DB.BuiltInCategory.OST_DuctFitting)
    raise ValueError('Chỉ hỗ trợ Pipe hoặc Duct.')


def collect_candidates(doc, main):
    category = category_for(main)
    return [s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol)
            if is_tap(s, category)]


def section(curve):
    values = []
    for bip in (DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM,
                DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM,
                DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM,
                DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM):
        parameter = curve.get_Parameter(bip)
        values.append(parameter.AsDouble() if parameter and parameter.HasValue else 0.0)
    return values


def choice_key(main, branch):
    # The Entity lives on this project's host Type; different sizes/shapes and
    # branch Types must not silently inherit one another's fallback choice.
    return '{}|{}|{}'.format(branch.GetTypeId().Value,
                            ','.join('{:.9f}'.format(v) for v in section(main)),
                            ','.join('{:.9f}'.format(v) for v in section(branch)))


def _schema(create=False):
    schema = Schema.Lookup(Guid(CHOICE_GUID))
    if schema is None and create:
        builder = SchemaBuilder(Guid(CHOICE_GUID))
        builder.SetSchemaName('PykhangTapChoiceV1')
        builder.SetReadAccessLevel(AccessLevel.Public)
        builder.SetWriteAccessLevel(AccessLevel.Public)
        builder.AddSimpleField('Payload', String)
        schema = builder.Finish()
    return schema


def _choices(owner):
    schema = _schema()
    if schema is None:
        return {}
    entity = owner.GetEntity(schema)
    if not entity.IsValid():
        return {}
    payload = json.loads(entity.Get[String]('Payload'))
    if not isinstance(payload, dict):
        raise ValueError('Dữ liệu lựa chọn Tap trong dự án bị sai cấu trúc.')
    return payload


def remember(owner, key, symbol):
    payload = _choices(owner)
    payload[key] = symbol.UniqueId
    entity = Entity(_schema(True))
    entity.Set[String]('Payload', dumps_ascii(payload, sort_keys=True))
    owner.SetEntity(entity)


def _routing_snapshot(manager):
    rules = []
    for index in range(manager.GetNumberOfRules(GROUP)):
        rule = manager.GetRule(GROUP, index)
        criteria = []
        for i in range(rule.NumberOfCriteria):
            criterion = rule.GetCriterion(i)
            if not isinstance(criterion, DB.PrimarySizeCriterion):
                raise ValueError('Routing có điều kiện chưa được hỗ trợ; giữ nguyên cấu hình.')
            criteria.append((criterion.MinimumSize, criterion.MaximumSize))
        rules.append((rule.MEPPartId, rule.Description, criteria))
    return rules


def _replace_rules(manager, rules):
    for index in range(manager.GetNumberOfRules(GROUP) - 1, -1, -1):
        manager.RemoveRule(GROUP, index)
    for identifier, description, criteria in rules:
        rule = DB.RoutingPreferenceRule(identifier, description)
        for minimum, maximum in criteria:
            rule.AddCriterion(DB.PrimarySizeCriterion(minimum, maximum))
        manager.AddRule(GROUP, rule)


def _snapshot_external_links(doc, main_id, branch_id):
    """Ghi nhận các kết nối vật lý đang có trên main/branch trước khi nối Tap."""
    links = []
    for eid in (main_id, branch_id):
        elem = doc.GetElement(eid)
        if elem is None:
            continue
        for c in conn_utils.get_all_connectors(elem, ends_only=False):
            if not c.IsConnected:
                continue
            for other in c.AllRefs:
                if other.Owner.Id != elem.Id and c.IsConnectedTo(other):
                    links.append((eid.Value, other.Owner.Id.Value))
    return sorted(links)


def _snapshot_coatings(doc, main_id, branch_id):
    """Ghi nhận lớp bảo ôn (Insulation) và lót trong (Lining) của main/branch."""
    state = {}
    for eid in (main_id, branch_id):
        ins = []
        for iid in DB.InsulationLiningBase.GetInsulationIds(doc, eid):
            el = doc.GetElement(iid)
            if el is not None:
                ins.append((el.GetTypeId().Value, round(el.Thickness, 6)))
        lin = []
        try:
            lining_ids = DB.InsulationLiningBase.GetLiningIds(doc, eid)
        except Exception:
            lining_ids = ()
        for lid in lining_ids:
            el = doc.GetElement(lid)
            if el is not None:
                lin.append((el.GetTypeId().Value, round(el.Thickness, 6)))
        state[eid.Value] = (sorted(ins), sorted(lin))
    return state


def _verify(doc, result, main_id, branch_id, expected=None, ext_links_before=None, coatings_before=None):
    fitting = doc.GetElement(result['fitting_id'])
    main = doc.GetElement(main_id)
    if fitting is None or not is_tap(fitting.Symbol, category_for(main)):
        raise ValueError('Revit không tạo đúng loại Tap/Takeoff.')
    if expected is not None and fitting.GetTypeId() != expected:
        raise ValueError('Revit đã chọn Family Tap khác ứng viên đang kiểm tra.')
    allowed = set([main_id.Value, branch_id.Value, fitting.Id.Value] +
                  [i.Value for i in result['chain_ids']])
    reached, pending = set(), [main_id.Value]
    while pending:
        current = pending.pop()
        if current in reached:
            continue
        reached.add(current)
        element = doc.GetElement(DB.ElementId(current))
        if element is None:
            raise ValueError('Thiếu phần tử trong chuỗi kết nối Tap.')
        for connector in conn_utils.get_all_connectors(element, ends_only=False):
            for other in connector.AllRefs:
                if (other.Owner.Id.Value in allowed and
                        other.Owner.Id != element.Id and
                        connector.IsConnectedTo(other)):
                    pending.append(other.Owner.Id.Value)
    if reached != allowed:
        raise ValueError('Chuỗi Co/Tap chưa nối kín giữa nhánh và ống chính.')
    if ext_links_before is not None:
        ext_links_after = set(_snapshot_external_links(doc, main_id, branch_id))
        for link in ext_links_before:
            if link not in ext_links_after:
                raise ValueError('Kết nối sẵn có trên ống chính/nhánh bị ngắt sau khi tạo Tap.')
    if coatings_before is not None:
        coatings_after = _snapshot_coatings(doc, main_id, branch_id)
        if coatings_after != coatings_before:
            raise ValueError('Lớp bảo ôn hoặc lót trong (Insulation/Lining) bị thay đổi ngoài ý muốn.')
    return fitting


class _TrialComplete(Exception):
    def __init__(self, symbol_id):
        self.symbol_id = symbol_id


def _attempt(doc, main_id, branch_id, build, candidate_id=None, keep=False):
    try:
        return _execute_attempt(doc, main_id, branch_id, build, candidate_id, keep)
    except _TrialComplete as completed:
        return completed.symbol_id


def _execute_attempt(doc, main_id, branch_id, build, candidate_id, keep):
    """Commit and verify each trial, then roll back its whole private group.

    In the real operation temporary Junction overrides are restored before
    commit. Existing routing order, criteria and preferred junction stay intact.
    """
    with revit.TransactionGroup('[PYKHANG] Kiểm tra Tap', doc=doc, log_errors=False):
        transaction = DB.Transaction(doc, 'Connect MEP Branch' if keep else 'Probe Tap')
        transaction.Start()
        failures = TapFailures()
        options = transaction.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(failures)
        options.SetClearAfterRollback(True)
        transaction.SetFailureHandlingOptions(options)
        sub = DB.SubTransaction(doc)
        sub.Start()
        try:
            main, branch = doc.GetElement(main_id), doc.GetElement(branch_id)
            before = [section(main), section(branch)]
            ext_links_before = _snapshot_external_links(doc, main_id, branch_id)
            coatings_before = _snapshot_coatings(doc, main_id, branch_id)
            routing = []
            if candidate_id is not None:
                symbol = doc.GetElement(candidate_id)
                if not is_tap(symbol, category_for(main)):
                    raise ValueError('Ứng viên Tap không còn hợp lệ trong dự án.')
                if not symbol.IsActive:
                    symbol.Activate()
                type_ids = set([main.GetTypeId().Value, branch.GetTypeId().Value])
                for identifier in type_ids:
                    manager = doc.GetElement(DB.ElementId(identifier)).RoutingPreferenceManager
                    snapshot = _routing_snapshot(manager)
                    routing.append((manager, snapshot))
                    _replace_rules(manager, [(candidate_id, 'Pykhang temporary Tap', [])])
                doc.Regenerate()
            result = build()
            doc.Regenerate()
            probed = _verify(doc, result, main_id, branch_id, candidate_id,
                             ext_links_before=ext_links_before, coatings_before=coatings_before)
            if not keep:
                # Probe only: skip the costly Commit (full-model regenerate); the
                # real keep=True run still commits and verifies again.
                raise _TrialComplete(probed.GetTypeId())
            for manager, snapshot in routing:
                _replace_rules(manager, snapshot)
            if keep and candidate_id is not None:
                main, branch = doc.GetElement(main_id), doc.GetElement(branch_id)
                remember(doc.GetElement(main.GetTypeId()), choice_key(main, branch),
                         doc.GetElement(candidate_id))
            if sub.Commit() != DB.TransactionStatus.Committed:
                raise ValueError('Không hoàn tất được kết nối Tap.')
            status = transaction.Commit()
            if status != DB.TransactionStatus.Committed:
                raise ValueError('; '.join(failures.messages) or 'Revit đã hoàn tác mối nối Tap.')
            fitting = _verify(doc, result, main_id, branch_id, candidate_id,
                              ext_links_before=ext_links_before, coatings_before=coatings_before)
            after = [section(doc.GetElement(main_id)), section(doc.GetElement(branch_id))]
            if any(abs(a - b) > mm_to_feet(0.1)
                   for old, new in zip(before, after) for a, b in zip(old, new)):
                raise ValueError('Revit đã đổi tiết diện ống trong khi nối Tap.')
            symbol_id = fitting.GetTypeId()
            if not keep:
                # Raising through the pyRevit context performs the full group
                # rollback, including geometry failures deferred to Commit.
                raise _TrialComplete(symbol_id)
            return symbol_id
        except Exception:
            if sub.GetStatus() == DB.TransactionStatus.Started:
                sub.RollBack()
            if transaction.GetStatus() == DB.TransactionStatus.Started:
                transaction.RollBack()
            raise


def _try_builders(doc, main_id, branch_id, builders, candidate_id=None, keep=False):
    """Run builders in order; return (symbol_id, builder) on first success."""
    last_error = None
    for builder in builders:
        try:
            symbol_id = _attempt(doc, main_id, branch_id, builder, candidate_id, keep=keep)
            return symbol_id, builder
        except Exception as ex:
            last_error = ex
            logger.debug('Tap attempt failed (candidate={}, keep={}): {}'.format(
                candidate_id, keep, ex))
    raise last_error


def _routing_taps(doc, main):
    """Tap families named in the main Type's Junction routing, in routing order."""
    manager = doc.GetElement(main.GetTypeId()).RoutingPreferenceManager
    category = category_for(main)
    result = []
    for index in range(manager.GetNumberOfRules(GROUP)):
        symbol = doc.GetElement(manager.GetRule(GROUP, index).MEPPartId)
        if is_tap(symbol, category) and symbol.Id not in [t.Id for t in result]:
            result.append(symbol)
    return result


def connect(doc, main_id, branch_id, build, direct_build=None):
    """Prefer direct fitting, then geometry fallback; keep working routing/saved choice in one pass."""
    main, branch = doc.GetElement(main_id), doc.GetElement(branch_id)
    if category_for(main) != category_for(branch):
        raise ValueError('Ống chính và nhánh phải cùng loại Pipe hoặc Duct.')
    builders = [b for b in (direct_build, build) if b is not None]

    # Single-pass commit for active routing (rolls back via TransactionGroup on failure).
    try:
        symbol_id, _ = _try_builders(doc, main_id, branch_id, builders, keep=True)
        return symbol_id
    except GeometryError:
        # Geometry is wrong for every family; skip the slow per-family probes.
        raise
    except Exception as existing_error:
        logger.debug('Existing Tap routing: {}'.format(existing_error))
        routing_taps = _routing_taps(doc, main)
        if routing_taps:
            # Routing already names a Tap: retry only those (Tap-only routing,
            # no size limits, Co rebuilt) instead of probing every loaded family.
            last = existing_error
            for symbol in routing_taps:
                try:
                    symbol_id, _ = _try_builders(doc, main_id, branch_id, builders,
                                                 symbol.Id, keep=True)
                    return symbol_id
                except GeometryError:
                    raise
                except Exception as ex:
                    last = ex
            raise ValueError('Không nối được bằng Tap trong Routing Preferences.\n{}'.format(last))

    main, branch = doc.GetElement(main_id), doc.GetElement(branch_id)
    owner = doc.GetElement(main.GetTypeId())
    key = choice_key(main, branch)
    saved = _choices(owner).get(key)
    candidates = collect_candidates(doc, main)
    if not candidates:
        raise ValueError('Chưa có Family Tap/Takeoff phù hợp được load trong dự án. '
                         'Hãy load Family rồi chạy lại; tên Family không cần chứa Olet.')

    # Single-pass commit for saved project choice.
    for candidate in candidates:
        if candidate.UniqueId == saved:
            try:
                symbol_id, _ = _try_builders(doc, main_id, branch_id, builders,
                                             candidate.Id, keep=True)
                return symbol_id
            except Exception as ex:
                logger.debug('Saved Tap is incompatible: {}'.format(ex))
            break

    if len(candidates) == 1:
        # Nothing to choose between: skip probing, go straight to the real run.
        symbol_id, _ = _try_builders(doc, main_id, branch_id, builders, candidates[0].Id, keep=True)
        return symbol_id

    # Probe candidates: prefer direct_build across all candidates before fallback build.
    valid, active_builder, errors = [], builders[0], []
    for builder in builders:
        valid, errors = [], []
        for candidate in candidates:
            try:
                _attempt(doc, main_id, branch_id, builder, candidate.Id, keep=False)
                valid.append(candidate)
            except Exception as ex:
                errors.append('{}: {}'.format(candidate.Family.Name, ex))
        if valid:
            active_builder = builder
            break
    if not valid:
        raise ValueError('Không Family Tap nào tạo được mối nối với tiết diện/vị trí này.\n' +
                         '\n'.join(errors))
    if len(valid) == 1:
        chosen = valid[0]
    else:
        labels = {}
        for symbol in valid:
            name = symbol.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString()
            label = '{} : {} [#{}]'.format(symbol.Family.Name, name, symbol.Id.Value)
            labels[label] = symbol.Id
        selected = forms.SelectFromList.show(sorted(labels), multiselect=False,
                    title='Chọn Family Tap — ghi nhớ trong dự án', button_name='Dùng Family này')
        if not selected:
            return None
        chosen = doc.GetElement(labels[selected])
    return _attempt(doc, main_id, branch_id, active_builder, chosen.Id, keep=True)
