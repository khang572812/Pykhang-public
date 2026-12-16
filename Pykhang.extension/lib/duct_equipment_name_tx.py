# -*- coding: utf-8 -*-
"""Revit transaction and connector adapter for 10_EQ Name propagation (IronPython 2.7 / CPython)."""
from __future__ import unicode_literals
import os
import tempfile
import uuid

from System import Guid
from System.Collections.Generic import List
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException

import conn_utils
import data_parameter
import duct_equipment_name as core
import shared_parameter

EQ_NAME_NAMESPACE_UUID = uuid.UUID('7f89b6d4-43c1-4a7a-9b30-2c87e65d9101')
SHARED_PARAM_GROUP = 'Pykhang HVAC'


def _elem_id(elem_or_id):
    if hasattr(elem_or_id, 'Id'):
        return int(conn_utils.get_id_val(elem_or_id.Id))
    return int(conn_utils.get_id_val(elem_or_id))


def _category_id(elem):
    if elem is None:
        return None
    cat = getattr(elem, 'Category', None)
    if cat is None or getattr(cat, 'Id', None) is None:
        return None
    return int(conn_utils.get_id_val(cat.Id))


def _duct_category_ids():
    result = set()
    for name in core.DUCT_CATEGORIES:
        if hasattr(DB.BuiltInCategory, name):
            result.add(int(getattr(DB.BuiltInCategory, name)))
    return result


def _equipment_category_id():
    return int(DB.BuiltInCategory.OST_MechanicalEquipment)


def _is_equipment(elem):
    if elem is None or isinstance(elem, DB.ElementType):
        return False
    return _category_id(elem) == _equipment_category_id()


def _is_duct_network_element(elem):
    if elem is None or isinstance(elem, DB.ElementType):
        return False
    if hasattr(DB, 'InsulationLiningBase') and isinstance(elem, DB.InsulationLiningBase):
        return False
    return _category_id(elem) in _duct_category_ids()


class MechanicalEquipmentFilter(UI.Selection.ISelectionFilter):
    """Selection filter allowing only Mechanical Equipment instances."""

    def AllowElement(self, elem):
        return _is_equipment(elem)

    def AllowReference(self, reference, position):
        return True


def _is_physical_hvac_connector(conn):
    if conn is None:
        return False
    ctype = getattr(conn, 'ConnectorType', None)
    if ctype is None or ctype == DB.ConnectorType.Logical:
        return False
    domain = getattr(conn, 'Domain', None)
    hvac_domain = getattr(getattr(DB, 'Domain', None), 'DomainHvac', None)
    if domain is not None and hvac_domain is not None and domain != hvac_domain:
        return False
    allowed = (
        getattr(DB.ConnectorType, 'End', None),
        getattr(DB.ConnectorType, 'Curve', None),
        getattr(DB.ConnectorType, 'Physical', None),
    )
    if ctype in allowed:
        return True
    try:
        mask = int(DB.ConnectorType.Physical) | int(DB.ConnectorType.End) | int(DB.ConnectorType.Curve)
        return bool(int(ctype) & mask)
    except Exception:
        return False


def _physical_hvac_connectors(elem):
    cm = conn_utils.get_manager(elem)
    if cm is None or getattr(cm, 'Connectors', None) is None:
        return []
    return [c for c in cm.Connectors if _is_physical_hvac_connector(c)]


def _valid_peer_refs(conn, owner_id):
    refs = []
    for ref in getattr(conn, 'AllRefs', None) or ():
        if not _is_physical_hvac_connector(ref):
            continue
        peer_owner = getattr(ref, 'Owner', None)
        if peer_owner is None:
            continue
        if _elem_id(peer_owner) == owner_id:
            continue
        refs.append(ref)
    return refs


def read_equipment_mark(elem):
    """Read Mark from a Mechanical Equipment instance without modifying any parameter."""
    if elem is None:
        return ''
    param = None
    if hasattr(elem, 'get_Parameter') and hasattr(DB, 'BuiltInParameter'):
        param = elem.get_Parameter(DB.BuiltInParameter.ALL_MODEL_MARK)
    if param is None and hasattr(elem, 'LookupParameter'):
        param = elem.LookupParameter('Mark')
    if param is None:
        return core.clean_mark(getattr(elem, 'Mark', ''))
    if hasattr(param, 'HasValue') and not param.HasValue:
        return ''
    return core.clean_mark(param.AsString() or '')


def read_eq_name_param(elem):
    """Read current 10_EQ Name value from a duct element (returns '' if unbound or empty)."""
    if elem is None:
        return ''
    if hasattr(elem, 'GetParameters'):
        matches = list(elem.GetParameters(core.PARAM_NAME))
        if matches:
            p = matches[0]
            if p.StorageType == DB.StorageType.String:
                return core.clean_mark(p.AsString() or '')
    if hasattr(elem, 'LookupParameter'):
        p = elem.LookupParameter(core.PARAM_NAME)
        if p is not None and p.StorageType == DB.StorageType.String:
            return core.clean_mark(p.AsString() or '')
    return ''


def collect_network(doc, selected_equipment):
    """Traverse physical HVAC connectors from selected equipment and collect graph data."""
    selected_ids = []
    equipment_marks = {}
    adjacency = {}
    existing_values = {}
    visited_duct = set()
    queue = []

    for eq in selected_equipment or ():
        if not _is_equipment(eq):
            continue
        eq_id = _elem_id(eq)
        if eq_id not in selected_ids:
            selected_ids.append(eq_id)
        mark = read_equipment_mark(eq)
        equipment_marks[eq_id] = mark
        adjacency.setdefault(eq_id, set())

    for eq in selected_equipment or ():
        if not _is_equipment(eq):
            continue
        eq_id = _elem_id(eq)
        if not equipment_marks.get(eq_id):
            continue
        for conn in _physical_hvac_connectors(eq):
            for ref in _valid_peer_refs(conn, eq_id):
                peer = ref.Owner
                peer_id = _elem_id(peer)
                if _is_duct_network_element(peer):
                    adjacency.setdefault(eq_id, set()).add(peer_id)
                    adjacency.setdefault(peer_id, set()).add(eq_id)
                    if peer_id not in visited_duct:
                        visited_duct.add(peer_id)
                        existing_values[peer_id] = read_eq_name_param(peer)
                        queue.append(peer)

    while queue:
        curr = queue.pop(0)
        curr_id = _elem_id(curr)
        adjacency.setdefault(curr_id, set())
        for conn in _physical_hvac_connectors(curr):
            for ref in _valid_peer_refs(conn, curr_id):
                peer = ref.Owner
                peer_id = _elem_id(peer)
                if _is_equipment(peer):
                    adjacency[curr_id].add(peer_id)
                    adjacency.setdefault(peer_id, set()).add(curr_id)
                    if peer_id not in equipment_marks:
                        equipment_marks[peer_id] = read_equipment_mark(peer)
                elif _is_duct_network_element(peer):
                    adjacency[curr_id].add(peer_id)
                    adjacency.setdefault(peer_id, set()).add(curr_id)
                    if peer_id not in visited_duct:
                        visited_duct.add(peer_id)
                        existing_values[peer_id] = read_eq_name_param(peer)
                        queue.append(peer)

    serial_adj = dict((k, sorted(v)) for k, v in adjacency.items())
    return selected_ids, equipment_marks, serial_adj, existing_values


def target_categories(doc):
    cats = []
    settings_cats = doc.Settings.Categories
    for name in core.DUCT_CATEGORIES:
        bic = getattr(DB.BuiltInCategory, name, None)
        if bic is not None:
            cat = settings_cats.get_Item(bic)
            if cat is not None:
                cats.append(cat)
    return cats


def _find_binding(doc, param_name):
    iterator = doc.ParameterBindings.ForwardIterator()
    while iterator.MoveNext():
        defn = iterator.Key
        if defn is not None and defn.Name == param_name:
            return defn, iterator.Current
    return None, None


def _parameter_guid(doc, param_name):
    det_guid = Guid(str(uuid.uuid5(EQ_NAME_NAMESPACE_UUID, param_name)))
    if DB.SharedParameterElement.Lookup(doc, det_guid) is not None:
        return Guid.NewGuid()
    return det_guid


def _create_shared_definition(app, path, param_name, param_guid):
    previous = app.SharedParametersFilename
    try:
        with open(path, 'w') as stream:
            stream.write('# Pykhang temporary shared parameter definitions\n')
        app.SharedParametersFilename = path
        sp_file = app.OpenSharedParameterFile()
        if sp_file is None:
            raise ValueError('Không mở được file Shared Parameter tạm.')
        group = sp_file.Groups.get_Item(SHARED_PARAM_GROUP)
        if group is None:
            group = sp_file.Groups.Create(SHARED_PARAM_GROUP)
        options = DB.ExternalDefinitionCreationOptions(param_name, DB.SpecTypeId.String.Text)
        options.GUID = param_guid
        group.Definitions.Create(options)
    finally:
        app.SharedParametersFilename = previous

    for _group_name, defn in shared_parameter.definitions(app, path):
        if defn.Name == param_name:
            return defn
    raise ValueError('Không tạo được định nghĩa Shared Parameter {}.'.format(param_name))


def inspect_parameter_binding(doc):
    """Inspect whether 10_EQ Name is bound on all 5 duct categories."""
    categories = target_categories(doc)
    defn, binding = _find_binding(doc, core.PARAM_NAME)
    if defn is None:
        return {'status': 'missing', 'categories': categories, 'definition': None, 'binding': None, 'missing_categories': categories}
    if not isinstance(binding, DB.InstanceBinding):
        raise ValueError('Tham số {} đã tồn tại nhưng không phải Instance Parameter.'.format(core.PARAM_NAME))
    missing = [c for c in categories if not binding.Categories.Contains(c)]
    if missing:
        return {'status': 'partial', 'categories': categories, 'definition': defn, 'binding': binding, 'missing_categories': missing}
    return {'status': 'complete', 'categories': categories, 'definition': defn, 'binding': binding, 'missing_categories': []}


def ensure_parameter(doc):
    """Ensure 10_EQ Name exists and is bound to all 5 duct categories using lib/shared_parameter.py."""
    state = inspect_parameter_binding(doc)
    if state['status'] == 'complete':
        return False
    if state['status'] == 'missing':
        folder = tempfile.mkdtemp(prefix='pykhang-eqname-')
        path = os.path.join(folder, 'parameters.txt')
        try:
            guid = _parameter_guid(doc, core.PARAM_NAME)
            definition = _create_shared_definition(doc.Application, path, core.PARAM_NAME, guid)
            shared_parameter.bind_model(doc, definition, state['categories'], instance=True)
            return True
        finally:
            if os.path.exists(path):
                try:
                    os.remove(path)
                except Exception:
                    pass
            if os.path.exists(folder):
                try:
                    os.rmdir(folder)
                except Exception:
                    pass
    return False


class _RollbackErrors(DB.IFailuresPreprocessor):
    def PreprocessFailures(self, accessor):
        if any(m.GetSeverity() == DB.FailureSeverity.Error for m in accessor.GetFailureMessages()):
            return DB.FailureProcessingResult.ProceedWithRollBack
        return DB.FailureProcessingResult.Continue


def _is_status(actual, expected_name):
    expected = getattr(DB.TransactionStatus, expected_name, None)
    if expected is not None and actual == expected:
        return True
    name = getattr(actual, 'name', None) or str(actual)
    return name == expected_name


def _verify_started(handle, start_ret, label):
    status = handle.GetStatus() if hasattr(handle, 'GetStatus') else start_ret
    if not (_is_status(start_ret, 'Started') and _is_status(status, 'Started')):
        raise RuntimeError('Không mở được {} (Start={}, Status={}).'.format(label, start_ret, status))


def _verify_committed(handle, commit_ret, label):
    status = handle.GetStatus() if hasattr(handle, 'GetStatus') else commit_ret
    if not (_is_status(commit_ret, 'Committed') and _is_status(status, 'Committed')):
        raise RuntimeError('Không xác nhận được {} (Commit={}, Status={}).'.format(label, commit_ret, status))


def apply_plan(doc, plan):
    """Bind 10_EQ Name if missing, write values in one Undo group, and read back after Commit."""
    writes = (plan or {}).get('writes') or {}
    has_scope = bool((plan or {}).get('valid_selected_ids') or (plan or {}).get('components'))
    state = inspect_parameter_binding(doc)
    needs_binding = state['status'] in ('missing', 'partial') and (bool(writes) or has_scope)

    if not writes and not needs_binding:
        return {'written': 0, 'bound': False}

    group = DB.TransactionGroup(doc, core.TX_NAME)
    tx = None
    bound = False
    try:
        _verify_started(group, group.Start(), 'TransactionGroup')

        if state['status'] == 'missing':
            bound = ensure_parameter(doc)
            state = inspect_parameter_binding(doc)

        if writes or state['status'] == 'partial':
            tx = DB.Transaction(doc, core.TX_NAME)
            _verify_started(tx, tx.Start(), 'Transaction')
            if hasattr(tx, 'GetFailureHandlingOptions') and hasattr(tx, 'SetFailureHandlingOptions'):
                options = tx.GetFailureHandlingOptions()
                if options is not None:
                    options.SetFailuresPreprocessor(_RollbackErrors())
                    options.SetClearAfterRollback(True)
                    tx.SetFailureHandlingOptions(options)

            if state['status'] == 'partial':
                binding = state['binding']
                for cat in state['missing_categories']:
                    binding.Categories.Insert(cat)
                if not doc.ParameterBindings.ReInsert(state['definition'], binding, DB.GroupTypeId.Data):
                    raise RuntimeError('Revit từ chối cập nhật Category cho {}.'.format(core.PARAM_NAME))
                doc.Regenerate()
                bound = True

            for elem_id, mark in sorted(writes.items()):
                elem = doc.GetElement(DB.ElementId(int(elem_id)))
                if elem is None:
                    raise ValueError('Không tìm thấy phần tử ID {}.'.format(elem_id))
                param = data_parameter.parameter(elem, core.PARAM_NAME, writable=True)
                if param.StorageType != DB.StorageType.String:
                    raise ValueError('Tham số {} trên ID {} không phải kiểu Text.'.format(core.PARAM_NAME, elem_id))
                param.Set(mark)

            doc.Regenerate()
            _verify_committed(tx, tx.Commit(), 'Transaction')

        # Post-Commit read-back verification before Assimilate
        for elem_id, expected_mark in sorted(writes.items()):
            elem = doc.GetElement(DB.ElementId(int(elem_id)))
            if elem is None:
                raise RuntimeError('Hậu kiểm sau Commit: không tìm thấy phần tử ID {}.'.format(elem_id))
            param = data_parameter.parameter(elem, core.PARAM_NAME, writable=False)
            actual = core.clean_mark(data_parameter.value(param))
            if actual != core.clean_mark(expected_mark):
                raise RuntimeError(
                    'Hậu kiểm sau Commit thất bại tại ID {}: giá trị {!r} khác {!r}.'.format(
                        elem_id, actual, expected_mark))

        _verify_committed(group, group.Assimilate(), 'TransactionGroup')
        return {'written': len(writes), 'bound': bound}
    except Exception:
        conn_utils.finish_tx_handles(tx, group, db_mod=DB)
        raise
    finally:
        for handle in (tx, group):
            if handle is not None and hasattr(handle, 'Dispose'):
                try:
                    st = handle.GetStatus() if hasattr(handle, 'GetStatus') else None
                    if st is None or not _is_status(st, 'Started'):
                        handle.Dispose()
                except Exception:
                    pass


def get_selected_equipment(uidoc):
    """Get Mechanical Equipment from current selection or prompt PickObjects."""
    doc = uidoc.Document
    current_ids = list(uidoc.Selection.GetElementIds() or ())
    selected = []
    seen = set()
    for eid in current_ids:
        elem = doc.GetElement(eid)
        if _is_equipment(elem):
            val = _elem_id(elem)
            if val not in seen:
                seen.add(val)
                selected.append(elem)
    if selected:
        return selected

    refs = uidoc.Selection.PickObjects(
        UI.Selection.ObjectType.Element,
        MechanicalEquipmentFilter(),
        'Pykhang: chọn thiết bị (Quạt / AHU) cần gán tên tuyến ống gió, nhấn Finish.'
    )
    for ref in refs or ():
        elem = doc.GetElement(ref.ElementId)
        if _is_equipment(elem):
            val = _elem_id(elem)
            if val not in seen:
                seen.add(val)
                selected.append(elem)
    return selected


def select_elements_in_ui(uidoc, element_ids):
    """Select conflicting elements in the Revit UI."""
    if uidoc is None or not element_ids:
        return
    ids = List[DB.ElementId]([DB.ElementId(int(eid)) for eid in element_ids])
    uidoc.Selection.SetElementIds(ids)


def run_command(uidoc=None):
    """Main pyRevit command workflow for Equipment Name propagation."""
    active_uidoc = uidoc or revit.uidoc
    if active_uidoc is None or active_uidoc.Document is None:
        forms.alert('Không tìm thấy tài liệu Revit đang mở.', title=core.TX_NAME)
        return None
    doc = active_uidoc.Document
    if doc.IsReadOnly or doc.IsFamilyDocument:
        forms.alert('Cần tài liệu Project Revit có thể chỉnh sửa.', title=core.TX_NAME)
        return None

    try:
        equipment = get_selected_equipment(active_uidoc)
    except OperationCanceledException:
        return None

    if not equipment:
        forms.alert('Chưa chọn thiết bị (Mechanical Equipment) nào.', title=core.TX_NAME)
        return None

    try:
        selected_ids, equipment_marks, adjacency, existing_values = collect_network(doc, equipment)
        plan = core.plan_propagation(selected_ids, equipment_marks, adjacency, existing_values)
        apply_plan(doc, plan)
        if plan.get('conflict_ids'):
            select_elements_in_ui(active_uidoc, plan['conflict_ids'])
        forms.alert(core.format_summary(plan), title=core.TX_NAME)
        return plan
    except OperationCanceledException:
        return None
    except Exception as ex:
        script.get_logger().exception('Equipment Name propagation failed')
        forms.alert('Không hoàn tất: {}'.format(ex), title=core.TX_NAME)
        return None
