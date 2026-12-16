# -*- coding: utf-8 -*-
"""Revit adapter for planned, per-host atomic duct segmentation."""
from __future__ import unicode_literals

from pyrevit import revit, DB
from Autodesk.Revit.DB.Mechanical import Duct, MechanicalUtils, DuctInsulation, DuctLining
from unit_converter import mm_to_feet, feet_to_mm
import duct_segmentation as planning
import duct_joint_revit as joint_runner
import duct_joint_project as joint_project
import duct_stock_planner as stock_planning
import duct_split_taps as tap_guard
import duct_split_virtual as virtual_seams
import duct_split_batch as batch_guard
from duct_equipment_name import PARAM_NAME as EQ_NAME_PARAM


def _eq_name(element):
    """Host 10_EQ Name text, or '' when the parameter is missing or empty."""
    matches = list(element.GetParameters(EQ_NAME_PARAM))
    if len(matches) != 1 or matches[0].StorageType != DB.StorageType.String:
        return ''
    return (matches[0].AsString() or '').strip()


def _copy_eq_name(elements, value):
    """New segments and Unions inherit the host equipment name (skip where unbound)."""
    if not value:
        return
    for element in elements:
        matches = list(element.GetParameters(EQ_NAME_PARAM))
        if len(matches) != 1 or matches[0].StorageType != DB.StorageType.String:
            continue
        if (matches[0].AsString() or '') != value:
            if matches[0].IsReadOnly:
                raise ValueError('Không ghi được {} cho đốt/Union mới.'.format(EQ_NAME_PARAM))
            matches[0].Set(value)


def _size(duct):
    profile = next(c.Shape for c in duct.ConnectorManager.Connectors if c.ConnectorType == DB.ConnectorType.End)
    if profile not in (DB.ConnectorProfileType.Rectangular, DB.ConnectorProfileType.Round):
        raise ValueError('Tiết diện oval hoặc không được hỗ trợ.')
    def value(key):
        p = duct.get_Parameter(key)
        return p.AsDouble() if p and p.HasValue else 0.0
    w = value(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
    h = value(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
    d = value(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
    if profile == DB.ConnectorProfileType.Rectangular and w > 0 and h > 0:
        return 'rect', feet_to_mm(max(w, h)), (w, h, 0.0)
    if profile == DB.ConnectorProfileType.Round and d > 0:
        return 'round', feet_to_mm(d), (0.0, 0.0, d)
    raise ValueError('Tiết diện oval hoặc không được hỗ trợ.')


def build_plan(doc, duct, options, mep_config):
    item = dict(element_id=duct.Id.Value, error='', lengths_mm=[], cuts=0,
                source='', joint_type='', total_mm=0.0, size_mm=0.0)
    try:
        if not isinstance(duct, Duct) or not isinstance(duct.Location.Curve, DB.Line):
            raise ValueError('Chỉ chia ống gió cứng có trục thẳng.')
        if duct.Pinned or duct.GroupId != DB.ElementId.InvalidElementId:
            raise ValueError('Ống đang khóa (Pinned) hoặc thuộc Group.')
        curve = duct.Location.Curve
        ends = [curve.GetEndPoint(0), curve.GetEndPoint(1)]
        ends.sort(key=lambda p: (round(p.X, 8), round(p.Y, 8), round(p.Z, 8)))
        if options.get('reverse', False):
            ends.reverse()
        item.update(start=ends[0], end=ends[1])
        taps = tap_guard.collect(doc, duct, ends[0], ends[1])
        if taps and not options.get('stock', True):
            raise ValueError('Ống có Tap: hãy bật chia đủ khổ và né chân Tap.')
        item['tap_zones'] = taps
        shape, size, dimensions = _size(duct)
        method = options.get('method', 'matrix')
        specs = mep_config.get('quantity_setup', {}).get('duct', {}).get('fabrication_rules', {})
        # Rectangular ducts always follow the project joint matrix; round ducts keep the
        # older band table until round fabrication rules exist.
        if method == 'matrix' and shape == 'rect':
            if not isinstance(specs.get('connection_matrix'), dict):
                raise ValueError('Dự án chưa có Ma trận nối: thiết lập ở MEP Setting → Ống gió → Ma trận nối.')
            item.update(shape=shape, size_mm=size, dimensions=dimensions,
                        total_mm=feet_to_mm(curve.Length), start=ends[0], end=ends[1],
                        type_id=duct.GetTypeId(), system_type_id=duct.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM).AsElementId())
            return _virtual_mode(duct, joint_runner.build(doc, duct, item, options, specs))
        if method == 'matrix':
            rule = planning.resolve_rule(mep_config, shape, size)
        else:
            distance = planning.legacy_rule(options.get('rules'), size) if method == 'auto' else planning.number(options.get('manual_dist'), 'L cố định')
            rule = dict(standard_length_mm=distance,
                        min_remainder_mm=planning.number(options.get('min_remainder_mm', 100), 'Đốt min'),
                        source='Bảng riêng' if method == 'auto' else 'Nhập riêng lần chạy', joint_type='')
        total = feet_to_mm(curve.Length)
        if options.get('stock', True):
            mapping = joint_runner.routing_mapping(doc, duct) if options.get('keep_coupling', True) else dict(span_mm=0)
            code = 'ROUTING' if options.get('keep_coupling', True) else 'DIRECT'
            matrix = dict(enabled=True, minimum_mm=max(.1, rule['min_remainder_mm']), symmetric=True,
                          pair_rules=[dict(a=code,b=code,min_mm=max(.1,rule['min_remainder_mm']),max_mm=rule['standard_length_mm'])], mappings=[])
            stock = stock_planning.plan(total, matrix, code, code, code, {code: mapping}, taps)
            item.update(stock_plan=True, joint_sequence=stock['joints'], pieces=stock['pieces'],
                        tap_zones=stock['tap_zones'], full_count=stock['full_count'], partial_count=stock['partial_count'])
            lengths = [piece['length_mm'] for piece in stock['pieces']]
        else:
            lengths = planning.plan_lengths(total, rule['standard_length_mm'], rule['min_remainder_mm'], options.get('equal', False))
        # Stable world-coordinate ordering, independent of how the duct was drawn.
        item.update(rule)
        item.update(shape=shape, size_mm=size, dimensions=dimensions, total_mm=total,
                    lengths_mm=lengths, cuts=len(lengths)-1, start=ends[0], end=ends[1],
                    type_id=duct.GetTypeId(), system_type_id=duct.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM).AsElementId())
    except Exception as ex:
        item['error'] = str(ex)
        import traceback
        item['traceback'] = traceback.format_exc()
    return _virtual_mode(duct, item)


def _virtual_mode(duct, item):
    if not item['error'] and item.get('cuts') and any(t.get('long_tap') for t in item.get('tap_zones', [])):
        item['virtual_split'] = True
        item['virtual_snapshot'] = joint_runner.snapshot(duct)
    return item


def _coatings(doc, host_id, cls):
    identifiers = (cls.GetLiningIds(doc, host_id) if cls == DuctLining
                   else cls.GetInsulationIds(doc, host_id))
    return sorted([(doc.GetElement(i).GetTypeId(), doc.GetElement(i).Thickness) for i in identifiers],
                  key=lambda value: (value[0].Value, value[1]))


def _ensure_coatings(doc, hosts, expected, cls):
    for host in hosts:
        actual = _coatings(doc, host.Id, cls)
        if len(actual) == 0 and expected:
            for type_id, thickness in expected:
                cls.Create(doc, host.Id, type_id, thickness)
            actual = _coatings(doc, host.Id, cls)
        if len(actual) != len(expected) or any(a[0] != b[0] or abs(a[1]-b[1]) > 1e-7 for a, b in zip(actual, expected)):
            raise ValueError('Không bảo toàn được lớp cách nhiệt/lót trong.')


def _end_connections(duct):
    result = []
    curve = duct.Location.Curve
    for c in duct.ConnectorManager.Connectors:
        if min(c.Origin.DistanceTo(curve.GetEndPoint(i)) for i in (0, 1)) < mm_to_feet(1):
            for ref in c.AllRefs:
                if ref.Owner.Id != duct.Id and ref.ConnectorType == DB.ConnectorType.End:
                    result.append((c.Origin, ref.Owner.Id.Value))
    return result


def _connector_at(duct, point):
    candidates = [c for c in duct.ConnectorManager.Connectors
                  if c.ConnectorType == DB.ConnectorType.End and c.Origin.DistanceTo(point) < mm_to_feet(0.5)]
    if len(candidates) != 1:
        raise ValueError('Không tìm thấy duy nhất connector tại vết chia.')
    return candidates[0]


def _validate_stock(doc, item, result):
    direction = (item['end']-item['start']).Normalize()
    hosts = [doc.GetElement(DB.ElementId(i)) for i in result['segment_ids']]
    hosts.sort(key=lambda e: min((e.Location.Curve.GetEndPoint(i)-item['start']).DotProduct(direction) for i in (0,1)))
    if len(hosts) != len(item['pieces']):
        raise ValueError('Số đốt thực không khớp phương án đủ khổ.')
    for host, piece in zip(hosts, item['pieces']):
        positions = sorted(feet_to_mm((host.Location.Curve.GetEndPoint(i)-item['start']).DotProduct(direction)) for i in (0,1))
        if abs(positions[0]-piece['start_mm'])>.1 or abs(positions[1]-piece['end_mm'])>.1:
            raise ValueError('Đốt thực tế không đúng chiều dài/vị trí khổ tôn đã xem; hoàn tác host.')
    tap_guard.validate(doc, item, result['segment_ids'])


def apply_plan(doc, item, keep_coupling=True):
    """Caller owns a Transaction/SubTransaction. Any failure must roll back host."""
    duct = doc.GetElement(DB.ElementId(item['element_id']))
    if not duct or item['error']:
        raise ValueError('Ống không còn hợp lệ hoặc kế hoạch có lỗi.')
    matrix_mode = item.get('joint_matrix', False)
    tap_guard.unchanged(doc, item)
    if matrix_mode:
        if not keep_coupling and not item.get('virtual_split'):
            raise ValueError('Ma trận hai đầu yêu cầu chèn đúng Family mối nối; hãy bật Chèn Union.')
        joint_runner.validate_snapshot(doc, item)
        if not item.get('virtual_split'):
            joint_project.ensure_parameters(doc)
        mapped_symbol = joint_runner.mapped_symbol(doc, item) if item['cuts'] and not item.get('stock_plan') else None
    curve = duct.Location.Curve
    if abs(feet_to_mm(curve.Length)-item['total_mm']) > 0.01 or duct.GetTypeId() != item['type_id']:
        raise ValueError('Ống đã thay đổi từ lúc xem trước; hãy chạy lại.')
    if min(curve.GetEndPoint(i).DistanceTo(item['start']) for i in (0, 1)) > mm_to_feet(0.01):
        raise ValueError('Vị trí ống đã thay đổi từ lúc xem trước.')
    if item.get('virtual_split'):
        if joint_runner.snapshot(duct) != item['virtual_snapshot']:
            raise ValueError('Host/kết nối đã đổi sau xem trước chia ảo; hãy lập lại kế hoạch.')
        return virtual_seams.apply(doc, item)
    virtual_seams.clear(doc, duct)
    insulation = _coatings(doc, duct.Id, DuctInsulation)
    lining = _coatings(doc, duct.Id, DuctLining)
    external = _end_connections(duct)
    eq_name = _eq_name(duct)
    direction = (item['end']-item['start']).Normalize()
    distances, current = [], 0.0
    span = item['mapping']['span_mm'] if matrix_mode else 0.0
    if item.get('stock_plan'):
        distances = [joint['station_mm'] for joint in item['joint_sequence']]
        for joint in item['joint_sequence']:
            mapping = joint['mapping']
            if keep_coupling and joint_runner.symbol_for(doc, mapping['family_type']).UniqueId != mapping.get('symbol_uid'):
                raise ValueError('Family bích đã thay đổi sau khi xem phương án.')
    else:
        for length in item['lengths_mm'][:-1]:
            current += length
            distances.append(current + span/2)
            current += span
    ids = [duct.Id]
    pairs = []
    for index in reversed(range(len(distances))):
        distance = distances[index]
        point = item['start'] + direction.Multiply(mm_to_feet(distance))
        owner = None
        for element_id in ids:
            e = doc.GetElement(element_id)
            c = e.Location.Curve
            projection = c.Project(point)
            if projection and projection.Distance < mm_to_feet(0.01) and min(point.DistanceTo(c.GetEndPoint(i)) for i in (0, 1)) > mm_to_feet(0.01):
                owner = e
                break
        if owner is None:
            raise ValueError('Không tìm được đoạn chứa vết chia.')
        new_id = MechanicalUtils.BreakCurve(doc, owner.Id, point)
        if new_id == DB.ElementId.InvalidElementId:
            raise ValueError('Revit từ chối chia ống.')
        # BreakCurve can leave intermediate pieces with system type -1 until
        # commit. Copy the host type explicitly before connecting new pieces.
        system_param = doc.GetElement(new_id).get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM)
        if system_param.AsElementId() != item['system_type_id']:
            if system_param.IsReadOnly or item['system_type_id'] == DB.ElementId.InvalidElementId:
                raise ValueError('Không sao chép được System Type cho đốt mới.')
            system_param.Set(item['system_type_id'])
        ids.append(new_id)
        pairs.append((point, item['joint_sequence'][index] if item.get('stock_plan') else None))
        doc.Regenerate()
    union_ids = []
    for point, stock_joint in pairs:
        adjacent = [i for i in ids if min(doc.GetElement(i).Location.Curve.GetEndPoint(j).DistanceTo(point) for j in (0, 1)) < mm_to_feet(0.5)]
        if len(adjacent) != 2:
            raise ValueError('Vết chia không có đúng hai đoạn kề nhau.')
        left_id, right_id = adjacent
        a, b = _connector_at(doc.GetElement(left_id), point), _connector_at(doc.GetElement(right_id), point)
        if keep_coupling:
            if stock_joint is not None:
                mapped_symbol = joint_runner.mapped_symbol(doc, dict(mapping=stock_joint['mapping']))
            fitting = (joint_runner.create_union(doc,item['type_id'],a,b,mapped_symbol)
                       if matrix_mode or stock_joint is not None else doc.Create.NewUnionFitting(a, b))
            if fitting is None:
                raise ValueError('Không tạo được Union từ Routing Preferences.')
            if matrix_mode or stock_joint is not None:
                fitting = joint_runner.convert_union(doc, fitting, mapped_symbol, point, direction,
                    stock_joint['mapping']['span_mm'] if stock_joint is not None else span)
            union_ids.append(fitting.Id.Value)
        else:
            a.ConnectTo(b)
        doc.Regenerate()
        # Re-query after solver updates; require an actual route between both hosts.
        left, right = doc.GetElement(left_id), doc.GetElement(right_id)
        expected_owner = union_ids[-1] if keep_coupling else right_id.Value
        if not any(ref.Owner.Id.Value == expected_owner for c in left.ConnectorManager.Connectors for ref in c.AllRefs):
            raise ValueError('Vết chia chưa được kết nối đúng.')
    hosts = [doc.GetElement(i) for i in ids]
    _ensure_coatings(doc, hosts, insulation, DuctInsulation)
    _ensure_coatings(doc, hosts, lining, DuctLining)
    doc.Regenerate()
    # Later splits may invalidate the system assignment on earlier fragments.
    # Restore only unassigned new pieces after the full connector graph exists.
    for e in hosts:
        p_system = e.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM)
        if p_system.AsElementId() == DB.ElementId.InvalidElementId and item['system_type_id'] != DB.ElementId.InvalidElementId:
            if p_system.IsReadOnly:
                raise ValueError('System Type của đốt mới không ghi được.')
            p_system.Set(item['system_type_id'])
    _copy_eq_name(hosts + [doc.GetElement(DB.ElementId(i)) for i in union_ids], eq_name)
    doc.Regenerate()
    for e in hosts:
        c = e.Location.Curve
        length = feet_to_mm(c.Length)
        if length > item['standard_length_mm'] + 0.5 or length < max(0.1, item['min_remainder_mm']) - 0.5:
            raise ValueError('Chiều dài thực sau nối không đạt L chuẩn/đốt min; hoàn tác ống này.')
        if e.GetTypeId() != item['type_id'] or _size(e)[2] != item['dimensions']:
            raise ValueError('Type hoặc kích thước tiết diện đã thay đổi.')
        # System membership is finalized by Revit on Transaction.Commit;
        # execute_plans verifies it after commit within a rollback-able host group.
        for index in (0, 1):
            p = c.GetEndPoint(index)
            if (p-item['start']).CrossProduct(direction).GetLength() > mm_to_feet(0.5):
                raise ValueError('Trục hoặc độ dốc ống đã thay đổi.')
    for point, owner_id in external:
        if not any(c.Origin.DistanceTo(point) < mm_to_feet(0.5) and any(r.Owner.Id.Value == owner_id for r in c.AllRefs)
                   for e in hosts for c in e.ConnectorManager.Connectors):
            raise ValueError('Không bảo toàn được kết nối đầu ống.')
    for point in (item['start'], item['end']):
        if not any(e.Location.Curve.GetEndPoint(i).DistanceTo(point) < mm_to_feet(0.5) for e in hosts for i in (0, 1)):
            raise ValueError('Đầu tuyến bị dịch chuyển; hoàn tác ống này.')
    result = dict(element_id=item['element_id'], segment_ids=[i.Value for i in ids], union_ids=union_ids, cuts=len(distances))
    result['expected_coatings'] = (insulation, lining)
    if item.get('stock_plan'):
        _validate_stock(doc, item, result)
    if matrix_mode:
        joint_runner.finish(doc, item, result)
    return result


class WarningSwallower(DB.IFailuresPreprocessor):
    def __init__(self):
        self.errors = []

    def PreprocessFailures(self, accessor):
        self.errors = [m.GetDescriptionText() for m in accessor.GetFailureMessages() if m.GetSeverity() == DB.FailureSeverity.Error]
        if self.errors:
            return DB.FailureProcessingResult.ProceedWithRollBack
        return DB.FailureProcessingResult.Continue


def _validate_result(doc, item, result):
    if result.get('virtual'):
        virtual_seams.validate(doc, item, result)
        return
    for element_id in result['segment_ids']:
        e = doc.GetElement(DB.ElementId(element_id))
        if e is None:
            raise ValueError('Đốt {} không còn tồn tại sau đóng giao dịch.'.format(element_id))
        if e.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM).AsElementId() != item['system_type_id']:
            raise ValueError('System Type sau commit không bảo toàn.')
        for cls, expected in zip((DuctInsulation, DuctLining), result['expected_coatings']):
            actual = _coatings(doc, e.Id, cls)
            if len(actual) != len(expected) or any(a[0] != b[0] or abs(a[1]-b[1]) > 1e-7
                                                 for a, b in zip(actual, expected)):
                raise ValueError('Lớp cách nhiệt/lót trong thay đổi sau Commit.')
    if any(doc.GetElement(DB.ElementId(i)) is None for i in result['union_ids']):
        raise ValueError('Union không còn tồn tại sau đóng giao dịch.')
    if item.get('joint_matrix'):
        joint_runner.postcommit(doc, item, result)
    if item.get('stock_plan'):
        _validate_stock(doc, item, result)


def _finish_group(group):
    status = group.Assimilate()
    if status != DB.TransactionStatus.Committed or group.GetStatus() != DB.TransactionStatus.Committed:
        raise ValueError('Revit không giữ được nhóm giao dịch: {} / {}.'.format(status, group.GetStatus()))


def execute_plans(doc, items, keep_coupling=True):
    results, failures, accepted = [], [], []
    eligible, sources, lineage = [], {}, {}
    # All original snapshots must pass before our first model write. Work on
    # copies so reconciliation cannot mutate the user's reviewed Preview data.
    for original in items:
        if original['error'] or (not original['cuts'] and not original.get('joint_matrix')):
            continue
        try:
            item = dict(original)
            tap_guard.unchanged(doc, item)
            if item.get('joint_matrix'):
                joint_runner.validate_snapshot(doc, item)
            sources[item['element_id']] = batch_guard.source(doc, item)
            eligible.append(item)
        except Exception as ex:
            failures.append((original['element_id'], '{}'.format(ex)))
    if not eligible:
        return results, failures
    batch = DB.TransactionGroup(doc, '[PYKHANG] Split Duct')
    try:
        if batch.Start() != DB.TransactionStatus.Started:
            raise ValueError('Không mở được nhóm giao dịch Split Duct.')
        for item in eligible:
            host_group = DB.TransactionGroup(doc, 'Chia ống {}'.format(item['element_id']))
            try:
                batch_guard.rebase(doc, item, lineage)
                if host_group.Start() != DB.TransactionStatus.Started:
                    raise ValueError('Không mở được nhóm giao dịch của host.')
                transaction = DB.Transaction(doc, 'Chia đốt theo kế hoạch đã xem')
                try:
                    if transaction.Start() != DB.TransactionStatus.Started:
                        raise ValueError('Không mở được giao dịch chia ống.')
                    opts = transaction.GetFailureHandlingOptions()
                    failure_log = WarningSwallower()
                    opts.SetFailuresPreprocessor(failure_log)
                    opts.SetClearAfterRollback(True)
                    transaction.SetFailureHandlingOptions(opts)
                    result = apply_plan(doc, item, keep_coupling)
                    if transaction.Commit() != DB.TransactionStatus.Committed:
                        raise ValueError('Revit không commit được ống này: ' + '; '.join(failure_log.errors))
                except Exception:
                    if transaction.GetStatus() == DB.TransactionStatus.Started:
                        transaction.RollBack()
                    raise
                finally:
                    transaction.Dispose()
                _validate_result(doc, item, result)
                _finish_group(host_group)
                # The group can roll back after Transaction.Commit succeeded.
                _validate_result(doc, item, result)
                results.append(result)
                accepted.append(item)
                origin = sources[item['element_id']]
                lineage[origin['uid']] = dict(origin, descendants=[doc.GetElement(DB.ElementId(i)).UniqueId for i in result['segment_ids']])
            except Exception as ex:
                status = host_group.GetStatus()
                if status == DB.TransactionStatus.Started:
                    host_group.RollBack()
                elif status == DB.TransactionStatus.Committed:
                    # This host cannot be independently rolled back anymore.
                    # Keep the batch open until all such validation has passed.
                    raise
                failures.append((item['element_id'], '{}'.format(ex)))
            finally:
                host_group.Dispose()
        # Later selected branches may legitimately change earlier Tap peers.
        # Reconcile everyone while the batch can still be rolled back, then
        # validate the complete descendant geometry/coatings/connection graph.
        for item, result in zip(accepted, results):
            batch_guard.rebase(doc, item, lineage, result['segment_ids'])
        virtual_results = [(i,r) for i,r in zip(accepted,results) if r.get('virtual')]
        if virtual_results:
            update = DB.Transaction(doc, 'Cập nhật nhánh trong hồ sơ chia ảo')
            update.Start()
            try:
                import copy
                for item, result in virtual_results:
                    record = dict(result['virtual_record'], tap_zones=copy.deepcopy(item['tap_zones']))
                    virtual_seams._write(doc.GetElement(DB.ElementId(item['element_id'])), record)
                    result['virtual_record'] = record
                if update.Commit() != DB.TransactionStatus.Committed:
                    raise ValueError('Không cập nhật được hồ sơ chia ảo theo batch.')
            except Exception:
                if update.GetStatus() == DB.TransactionStatus.Started:
                    update.RollBack()
                raise
            finally:
                update.Dispose()
        for item, result in zip(accepted, results):
            _validate_result(doc, item, result)
        _finish_group(batch)
        for item, result in zip(accepted, results):
            _validate_result(doc, item, result)
    except Exception as ex:
        status = batch.GetStatus()
        if status == DB.TransactionStatus.Started:
            batch.RollBack()
            status = batch.GetStatus()
        prefix = ('Đã hoàn tác toàn bộ lượt chia' if status == DB.TransactionStatus.RolledBack
                  else 'Không xác nhận được kết quả sau đóng nhóm giao dịch')
        results = []
        failures = [(i['element_id'], '{}: {}'.format(prefix, ex)) for i in eligible]
    finally:
        batch.Dispose()
    return results, failures
