# -*- coding: utf-8 -*-
"""Native, atomic placement/update of Pykhang multi-tier support assemblies."""
from __future__ import division, unicode_literals
import json
import math
import os
import uuid
from System import Guid, String
from System.Collections.Generic import List
from pyrevit import DB
from Autodesk.Revit.DB.ExtensibleStorage import Schema, SchemaBuilder, Entity, AccessLevel, ExtensibleStorageFilter
from unit_converter import mm_to_feet, feet_to_mm
from duct_joint_json import dumps_ascii
import multi_support as geometry

FRAME_FAMILY = 'REE_MultiSupport_U'
CLAMP_FAMILY = 'REE_Ubolt'
FRAME_CHILLER_V = 'REE_ChillerSupport_V'
FRAME_CHILLER_U = 'REE_ChillerSupport_U'
FOAM_ROUND_FAMILY = 'REE_ChillerFoam_Round'
FOAM_SQUARE_FAMILY = 'REE_ChillerFoam_Square'
LEGACY_FAMILIES = {
    'Pykhang_MultiSupport_U': FRAME_FAMILY,
    'Pykhang_ChillerSupport_V': FRAME_CHILLER_V,
    'Pykhang_ChillerSupport_U': FRAME_CHILLER_U,
    'Pykhang_ChillerFoam_Round': FOAM_ROUND_FAMILY,
    'Pykhang_ChillerFoam_Square': FOAM_SQUARE_FAMILY,
}
SCHEMA_ID = '667f84bf-dac6-49ef-8b70-2cd06fb2a6b5'
ASSET_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'Pykhang.tab', 'GEN.panel', 'Support.pushbutton'))
FRAME_PATH = os.path.join(ASSET_DIR, 'multi_family', FRAME_FAMILY + '.rfa')
FRAME_PATH_V = os.path.join(ASSET_DIR, 'multi_family', FRAME_CHILLER_V + '.rfa')
FRAME_PATH_U = os.path.join(ASSET_DIR, 'multi_family', FRAME_CHILLER_U + '.rfa')
CLAMP_PATH = os.path.join(ASSET_DIR, 'family', CLAMP_FAMILY + '.rfa')
FOAM_ROUND_PATH = os.path.join(ASSET_DIR, 'family', FOAM_ROUND_FAMILY + '.rfa')
FOAM_SQUARE_PATH = os.path.join(ASSET_DIR, 'family', FOAM_SQUARE_FAMILY + '.rfa')


def _schema(create=False):
    schema = Schema.Lookup(Guid(SCHEMA_ID))
    if schema is None and create:
        builder = SchemaBuilder(Guid(SCHEMA_ID))
        builder.SetSchemaName('PykhangMultiSupportV1')
        builder.SetReadAccessLevel(AccessLevel.Public)
        builder.SetWriteAccessLevel(AccessLevel.Public)
        builder.AddSimpleField('Payload', String)
        schema = builder.Finish()
    return schema


def read_record(element):
    if element is None:
        return None
    schema = _schema()
    if schema is None:
        return None
    entity = element.GetEntity(schema)
    if not entity.IsValid():
        return None
    data = json.loads(entity.Get[String]('Payload'))
    if data.get('owner_uid') != element.UniqueId:
        raise ValueError('Giá đỡ sao chép có định danh khác: {}. Chỉ cập nhật cụm gốc.'.format(element.Id.Value))
    if data.get('version') != 1:
        raise ValueError('Phiên bản dữ liệu cụm giá đỡ không được hỗ trợ.')
    return data


def _write(element, data):
    payload = dict(data, owner_uid=element.UniqueId, version=1)
    entity = Entity(_schema(True))
    entity.Set[String]('Payload', dumps_ascii(payload, sort_keys=True))
    element.SetEntity(entity)


def _length(element, bip):
    parameter = element.get_Parameter(bip)
    return feet_to_mm(parameter.AsDouble()) if parameter and parameter.HasValue else 0.0


def source_record(doc, element, insulation=True):
    supported = (DB.Plumbing.Pipe, DB.Mechanical.Duct, DB.Electrical.CableTray)
    if not isinstance(element, supported) or not isinstance(element.Location.Curve, DB.Line):
        raise ValueError('Chỉ nhận đoạn Pipe, Duct, Cable Tray thẳng trong model hiện hành.')
    curve = element.Location.Curve
    nominal_dn = None
    system_name = ""
    system_classification = ""
    pipe_type = ""
    material = ""
    if isinstance(element, DB.Plumbing.Pipe):
        kind = 'Pipe'
        width = _length(element, DB.BuiltInParameter.RBS_PIPE_OUTER_DIAMETER)
        if width <= 0:
            raise ValueError('Không đọc được đường kính ngoài Pipe {}.'.format(element.Id.Value))
        height = width
        nominal_dn = _length(element, DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
        sys_p = element.get_Parameter(DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM)
        if sys_p and sys_p.HasValue:
            system_name = sys_p.AsValueString() or ""
        mep_sys = element.MEPSystem
        if mep_sys:
            try:
                system_classification = str(getattr(mep_sys, 'SystemClassification', ''))
            except Exception:
                pass
            if not system_name:
                system_name = mep_sys.Name or ""
        ptype = element.PipeType
        if ptype:
            p_name = ptype.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
            pipe_type = p_name.AsString() if p_name else ""
        mat_bip = getattr(DB.BuiltInParameter, 'RBS_PIPE_MATERIAL_PARAM', None)
        mat_p = element.get_Parameter(mat_bip) if mat_bip else element.LookupParameter('Material')
        if mat_p and mat_p.HasValue:
            material = mat_p.AsValueString() or ""
    elif isinstance(element, DB.Mechanical.Duct):
        kind = 'Duct'
        width = _length(element, DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
        height = _length(element, DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
        if width <= 0 or height <= 0:
            width = height = _length(element, DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
    else:
        kind = 'CableTray'
        width, height = feet_to_mm(element.Width), feet_to_mm(element.Height)
    if kind != 'Pipe':
        ends = [c for c in element.ConnectorManager.Connectors if c.ConnectorType == DB.ConnectorType.End]
        if not ends:
            raise ValueError('Không xác minh được phương tiết diện tuyến {}.'.format(element.Id.Value))
        for connector in ends:
            if connector.Shape != DB.ConnectorProfileType.Round:
                frame = connector.CoordinateSystem
                if abs(abs(frame.BasisY.Z)-1) > 1e-6 or abs(frame.BasisX.Z) > 1e-6:
                    raise ValueError('Tuyến {} có tiết diện xoay nghiêng; cần tiết diện giữ phương đứng để tính đáy đặt xà.'.format(element.Id.Value))
    thickness = 0.0
    if insulation and kind != 'CableTray':
        ids = list(DB.InsulationLiningBase.GetInsulationIds(doc, element.Id))
        if len(ids) > 1:
            raise ValueError('Tuyến {} có nhiều lớp bảo ôn; cần xác minh trước khi bố trí.'.format(element.Id.Value))
        if ids:
            thickness = feet_to_mm(doc.GetElement(ids[0]).Thickness)
    return dict(uid=element.UniqueId, id=int(element.Id.Value), kind=kind,
                start=[feet_to_mm(v) for v in (curve.GetEndPoint(0).X, curve.GetEndPoint(0).Y, curve.GetEndPoint(0).Z)],
                end=[feet_to_mm(v) for v in (curve.GetEndPoint(1).X, curve.GetEndPoint(1).Y, curve.GetEndPoint(1).Z)],
                width_mm=width, height_mm=height, insulation_mm=thickness,
                nominal_dn=nominal_dn, system_name=system_name,
                system_classification=system_classification,
                pipe_type=pipe_type, material=material)


def collect_groups(doc):
    result = {}
    schema = _schema()
    if schema is None:
        return result
    collector = DB.FilteredElementCollector(doc).WherePasses(ExtensibleStorageFilter(Guid(SCHEMA_ID)))
    for element in collector:
        # Copied objects are never treated as owned by the original assembly.
        data = json.loads(element.GetEntity(schema).Get[String]('Payload'))
        if data.get('owner_uid') == element.UniqueId:
            result.setdefault(data['group_id'], []).append(element)
    return result


def _xyz(point):
    return DB.XYZ(*[mm_to_feet(v) for v in point])


def structural_hit(doc, view, point, link_uid=None):
    if view is None or view.IsTemplate or view.IsPerspective:
        raise ValueError('Chọn View 3D trực giao để dò ty; phạm vi/hiển thị của view ảnh hưởng kết quả.')
    cats = [DB.BuiltInCategory.OST_Floors, DB.BuiltInCategory.OST_StructuralFraming, DB.BuiltInCategory.OST_Roofs]
    accepted = set(int(c) for c in cats)
    selector = DB.ElementMulticategoryFilter(List[DB.BuiltInCategory](cats))
    intersector = DB.ReferenceIntersector(selector, DB.FindReferenceTarget.Face, view)
    intersector.FindReferencesInRevitLinks = True
    try:
        for hit in sorted(intersector.Find(_xyz(point), DB.XYZ.BasisZ), key=lambda h: h.Proximity):
            if hit.Proximity <= mm_to_feet(1):
                continue
            reference = hit.GetReference()
            owner = doc.GetElement(reference.ElementId)
            if isinstance(owner, DB.RevitLinkInstance):
                if link_uid and owner.UniqueId != link_uid:
                    continue
                linked = owner.GetLinkDocument()
                target = linked.GetElement(reference.LinkedElementId) if linked else None
            else:
                if link_uid:
                    continue
                target = owner
            if target and target.Category and int(target.Category.Id.Value) in accepted:
                return point[2]+feet_to_mm(hit.Proximity)
    finally:
        intersector.Dispose()
    raise ValueError('Không tìm thấy sàn/dầm/mái trên điểm neo ({:.0f}, {:.0f}); kiểm tra View 3D và Link đích.'.format(point[0],point[1]))


DEFAULT_OPTIONS = dict(spacing_mm=1500, end_mm=300, overhang_mm=100, tier_mm=5,
                       section_mm=100, rod_mm=12, rod_height_mm=1000,
                       insulation=True, clamps=False, raycast=False)


def _canonical_family_name(name):
    return LEGACY_FAMILIES.get(name, name)


def _family_path(family):
    family = _canonical_family_name(family)
    folder = 'family' if family.startswith('REE_ChillerFoam_') or family == CLAMP_FAMILY else 'multi_family'
    return os.path.join(ASSET_DIR, folder, family + '.rfa')


def prepare(doc, sources, options, group_id=None):
    has_explicit_spacing = ('spacing_mm' in options)
    merged_opts = dict(DEFAULT_OPTIONS)
    merged_opts.update(options)
    options = merged_opts
    old_frame_uid = options.get('frame_uid')
    old_frame = doc.GetElement(old_frame_uid) if old_frame_uid else None
    stored_frame = options.get('frame_family')
    if isinstance(old_frame, DB.FamilySymbol):
        stored_frame = old_frame.Family.Name
    if stored_frame:
        canonical_frame = _canonical_family_name(stored_frame)
        options['frame_family'] = canonical_frame
        options['frame_path'] = _family_path(canonical_frame)
        if isinstance(old_frame, DB.FamilySymbol) and old_frame.Family.Name != canonical_frame:
            options['frame_uid'] = None
    elif old_frame_uid and not isinstance(old_frame, DB.FamilySymbol):
        options['frame_uid'] = None
    selected_clamp = doc.GetElement(options.get('clamp_uid')) if options.get('clamp_uid') else None
    if options.get('clamp_uid') and (
            not isinstance(selected_clamp, DB.FamilySymbol) or
            selected_clamp.Family.Name != CLAMP_FAMILY):
        options['clamp_uid'] = None
    if options.get('chiller_mode') and not options.get('clamps'):
        options['clamps'] = True
    records = [source_record(doc, e, options.get('insulation', True)) for e in sources]
    if options.get('chiller_mode'):
        import chiller_support_rules
        preset_rows = None
        preset_enabled = True
        try:
            import water_material_rules
            stored = water_material_rules.read_project(doc)
            if stored and 'water_systems' in stored:
                chiller_sp = stored.get('water_systems', {}).get('chiller', {}).get('supports', {})
                dp = chiller_sp.get('double_pipe_preset', {})
                preset_enabled = dp.get('enabled', True)
                preset_rows = dp.get('rows')
        except Exception:
            pass
        if not preset_enabled:
            raise ValueError('Quy cách giá đỡ đôi Chiller đang bị tắt trong MEP Config.')

        # Resolve Chiller family based on nominal DN if not explicitly selected
        sel_elem = doc.GetElement(options.get('frame_uid')) if options.get('frame_uid') else None
        selected_name = _canonical_family_name(sel_elem.Family.Name) if isinstance(sel_elem, DB.FamilySymbol) else None
        if selected_name in (FRAME_CHILLER_V, FRAME_CHILLER_U):
            target_fam = selected_name
            target_path = _family_path(target_fam)
            if sel_elem.Family.Name != target_fam:
                options['frame_uid'] = None
        else:
            options['frame_uid'] = None
            dn = records[0].get('nominal_dn', 0) if records else 0
            default_fam = FRAME_CHILLER_U if dn > 150 else FRAME_CHILLER_V
            target_fam = _canonical_family_name(options.get('frame_family', default_fam))
            if target_fam not in (FRAME_CHILLER_V, FRAME_CHILLER_U):
                target_fam = default_fam
            target_path = _family_path(target_fam)
        options['frame_family'] = target_fam
        options['frame_path'] = target_path

        frame_symbol = _symbol(doc, target_fam, target_path, options.get('frame_uid'))
        family_info = inspect_family_profile_info(frame_symbol)

        validation = chiller_support_rules.validate_chiller_double_pipe_selection(
            records, options, preset_rows=preset_rows, family_info=family_info
        )
        options['section_mm'] = validation['section_mm']
        options['rod_mm'] = validation['rod_mm']
        if has_explicit_spacing:
            options['spacing_mm'] = min(float(options['spacing_mm']), validation['max_spacing_mm'])
        else:
            options['spacing_mm'] = validation['max_spacing_mm']
        options['chiller_info'] = validation
        foam_family = FOAM_ROUND_FAMILY if validation['foam'] == u'Tr\u00f2n' else FOAM_SQUARE_FAMILY
        _load_family_document(doc, _family_path(foam_family))
        if options.get('clamps'):
            _symbol(doc, CLAMP_FAMILY, CLAMP_PATH, options.get('clamp_uid'))
    else:
        target_fam = _canonical_family_name(options.get('frame_family', FRAME_FAMILY))
        options['frame_family'] = target_fam
        options['frame_path'] = _family_path(target_fam)
        if isinstance(old_frame, DB.FamilySymbol) and old_frame.Family.Name != target_fam:
            options['frame_uid'] = None
        _symbol(doc, target_fam, options['frame_path'], options.get('frame_uid'))
        if options.get('clamps'):
            _symbol(doc, CLAMP_FAMILY, CLAMP_PATH, options.get('clamp_uid'))

    plan = geometry.make_plan(records, options)
    if not options.get('chiller_mode') and not options.get('clamps'):
        for tier in plan['tiers']:
            bottoms = [lane['bottom'] for lane in tier['lanes']]
            if bottoms and max(bottoms) - min(bottoms) > 0.05:
                raise ValueError('Các tuyến lệch đáy chỉ được gom chung khi bật U-bolt để giữ riêng từng tuyến.')
    if options.get('chiller_mode'):
        max_sp = options['chiller_info']['max_spacing_mm']
        stations = plan['stations']
        for i in range(len(stations) - 1):
            adj_dist = stations[i+1] - stations[i]
            if adj_dist > max_sp + 0.1:
                raise ValueError('Khoảng cách giữa hai giá đỡ ({:.0f} mm) vượt quá bước tối đa cho phép của bảng quy cách ({:.0f} mm).'.format(
                    adj_dist, max_sp))

    group_id = group_id or str(uuid.uuid4())
    existing = collect_groups(doc)
    ids = set(r['uid'] for r in records)
    for key, elements in existing.items():
        if key != group_id and set(read_record(elements[0])['source_uids']) & ids:
            raise ValueError('Nhóm tuyến này đã có giá nhiều tuyến; chọn Cập nhật để tránh tạo trùng.')
    view_uid = options.get('view_uid')
    view = doc.GetElement(view_uid) if view_uid else None
    anchors = []
    bottom = plan['tiers'][0]['bottom']
    top = plan['tiers'][-1]['bottom']
    for station in plan['stations']:
        pair = []
        for lateral in plan['rod_lateral']:
            point = geometry.world_point(plan, station, lateral, bottom)
            anchor_z = structural_hit(doc, view, point, options.get('link_uid')) if options.get('raycast') else bottom+plan['options']['rod_height_mm']
            if anchor_z <= top+1:
                raise ValueError('Điểm neo phải nằm trên tầng xà cao nhất; tăng cao neo hoặc kiểm tra kết cấu.')
            pair.append(anchor_z-bottom)
        anchors.append(pair)
    return dict(group_id=group_id, records=records, source_uids=sorted(ids), plan=plan, anchors=anchors,
                options=dict(plan['options']))


def prepare_update(doc, managed, options):
    selected_groups = set()
    for element in managed:
        record = read_record(element)
        if record is None:
            raise ValueError('Chọn giá/U-bolt được tạo bởi chế độ Nhiều tuyến của Pykhang.')
        selected_groups.add(record['group_id'])
    if not selected_groups:
        raise ValueError('Chưa chọn cụm giá đỡ để cập nhật.')
    groups = collect_groups(doc)
    result = []
    for group_id in sorted(selected_groups):
        record = read_record(groups[group_id][0])
        sources = [doc.GetElement(uid) for uid in record['source_uids']]
        if any(e is None for e in sources):
            raise ValueError('Một tuyến nguồn đã bị xóa. Giữ nguyên cụm cũ; tạo lại nhóm từ các tuyến còn lại.')
        result.append(prepare(doc, sources, options, group_id))
    return result


class RollbackFailures(DB.IFailuresPreprocessor):
    def PreprocessFailures(self, accessor):
        if any(f.GetSeverity() == DB.FailureSeverity.Error for f in accessor.GetFailureMessages()):
            return DB.FailureProcessingResult.ProceedWithRollBack
        return DB.FailureProcessingResult.Continue


def _find_param(instance, name):
    if instance is None:
        return None
    p = instance.LookupParameter(name)
    if p is not None:
        return p
    try:
        name_u = name if isinstance(name, unicode) else name.decode('utf-8')
    except Exception:
        name_u = name
    p = instance.LookupParameter(name_u)
    if p is not None:
        return p
    if hasattr(instance, 'Parameters'):
        for item in instance.Parameters:
            if item.Definition:
                dname = item.Definition.Name
                try:
                    dname_u = dname if isinstance(dname, unicode) else dname.decode('utf-8')
                except Exception:
                    dname_u = dname
                if dname_u == name_u or (isinstance(name, (str, unicode)) and name_u in dname_u):
                    return item
    return None


def _set_mm(instance, name, value):
    parameter = _find_param(instance, name)
    if parameter is None or parameter.IsReadOnly or parameter.StorageType != DB.StorageType.Double:
        raise ValueError('Family thiếu tham số chiều dài instance ghi được: {}.'.format(name))
    units = DB.UnitUtils.GetValidUnits(parameter.Definition.GetDataType())
    if not any(u.Equals(DB.UnitTypeId.Millimeters) for u in units):
        raise ValueError('Tham số {} không phải kiểu chiều dài.'.format(name))
    parameter.Set(mm_to_feet(value))


def _verify_lengths(instance, expected):
    # Family constraints apply at Regenerate; immediate AsDouble can still be the old value.
    for name, wanted in expected.items():
        parameter = _find_param(instance, name)
        if parameter is None or abs(feet_to_mm(parameter.AsDouble())-wanted) > .1:
            raise ValueError('Không gán đúng giá trị {} sau Regenerate.'.format(name))


def _symbol(doc, family, path, selected_uid=None):
    family = _canonical_family_name(family)
    path = _family_path(family)
    if selected_uid:
        selected = doc.GetElement(selected_uid)
        if not isinstance(selected, DB.FamilySymbol) or selected.Family.Name != family:
            raise ValueError('Family/Type đã chọn không còn hợp lệ trong dự án.')
        return selected
    symbols = [s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol) if s.Family.Name == family]
    if not symbols:
        if not os.path.isfile(path):
            raise ValueError('Thiếu thư viện: {}.'.format(path))
        _load_family_document(doc, path)
        symbols = [s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol) if s.Family.Name == family]
        if not symbols:
            raise ValueError('Không nạp được Family {}.'.format(family))
    return sorted(symbols, key=lambda s: s.UniqueId)[0]


def _load_family_document(doc, path):
    """Load through FamilyDocument; the direct path overload may return false without loading."""
    family_doc = doc.Application.OpenDocumentFile(path)
    try:
        family_doc.LoadFamily(doc)
    finally:
        family_doc.Close(False)


def _get_matching_foam_symbol(doc, family, path, target_od_mm, target_dn=None):
    symbols = [s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol) if s.Family.Name == family]
    if not symbols:
        if not os.path.isfile(path):
            raise ValueError(u'Thiếu thư viện gối foam: {}.'.format(path))
        _load_family_document(doc, path)
        symbols = [s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol) if s.Family.Name == family]
        if not symbols:
            raise ValueError(u'Không nạp được Family gối foam {}.'.format(family))

    import chiller_support_rules as csr
    sym_map = {}
    for s in symbols:
        p_od = _find_param(s, 'OD')
        if p_od and p_od.HasValue:
            od_val = feet_to_mm(p_od.AsDouble())
            sym_map[od_val] = s

    best_od, gap = csr.match_foam_type_od(sym_map.keys(), target_od_mm)
    if best_od is not None:
        matched_sym = sym_map[best_od]
        if not matched_sym.IsActive:
            matched_sym.Activate()
        return matched_sym

    dn_str = str(int(round(target_dn))) if target_dn else "?"
    raise ValueError(u"Không tìm thấy Type gối foam chuẩn khớp với đường kính ngoài bảo ôn {:.1f} mm cho ống DN {}. (Yêu cầu tiết diện không được thiếu hụt và dung sai khe hở ≤ {:.2f} mm).".format(target_od_mm, dn_str, csr.FOAM_CLEARANCE_TOLERANCE_MM))


def inspect_family_profile_info(symbol_or_instance):
    """
    Trích xuất thông tin hình học tiết diện thực và thuộc tính của FamilySymbol hoặc FamilyInstance
    để xác minh tính tương thích với quy cách giá đỡ đôi Chiller (Fail-closed nếu thiếu).
    """
    if symbol_or_instance is None:
        return None
    elem = symbol_or_instance if isinstance(symbol_or_instance, DB.FamilyInstance) else None
    sym = elem.Symbol if elem else symbol_or_instance
    fam_name = sym.Family.Name if sym and hasattr(sym, 'Family') and sym.Family else ''
    info = {
        'family_name': fam_name,
        'shape': None,
        'flange_width_mm': None,
        'thickness_mm': None,
        'foam': None,
        'drop_in': None,
        'u_channel': None,
        'channel_bolt': None
    }
    targets = [t for t in (elem, sym) if t and hasattr(t, 'Parameters')]

    def _get_p(names):
        for target in targets:
            for n in names:
                p = target.LookupParameter(n)
                if p and p.HasValue:
                    return p
                # Exact case-insensitive match on Definition.Name
                nl = n.lower()
                for item in target.Parameters:
                    if item.Definition and item.Definition.Name.lower() == nl:
                        if item.HasValue:
                            return item
        return None

    # 1. Hình dạng tiết diện
    p_shape = _get_p(['PK_ProfileShape', 'Shape', u'Loại tiết diện'])
    if p_shape:
        info['shape'] = p_shape.AsString()
    elif 'Support_V' in fam_name or 'Hanger-V' in fam_name or fam_name.endswith('_V') or 'Steel V' in fam_name:
        info['shape'] = 'V'
    elif 'MultiSupport_U' in fam_name or 'Support_U' in fam_name or 'Hanger-U' in fam_name or fam_name.endswith('_U') or 'Steel U' in fam_name:
        info['shape'] = 'U'
        info['is_u_family'] = True

    # 2. Bề rộng cánh (Flange width)
    p_w = _get_p(['PK_FlangeWidth', u'Bản rộng', 'FlangeWidth', 'B'])
    if p_w:
        info['flange_width_mm'] = feet_to_mm(p_w.AsDouble())
    else:
        p_cr = _get_p([u'Chiều rộng'])
        if p_cr:
            info['flange_width_mm'] = feet_to_mm(p_cr.AsDouble())

    # 3. Chiều dày (Thickness)
    p_t = _get_p(['PK_Thickness', u'Độ dày', 'Thickness', 't'])
    if p_t:
        info['thickness_mm'] = feet_to_mm(p_t.AsDouble())

    # 4. Thuộc tính Gối Foam
    p_foam = _get_p(['PK_Foam', u'Gối foam'])
    if p_foam:
        info['foam'] = p_foam.AsString()

    # 5. Bu lông neo (Drop-in)
    p_anc = _get_p(['PK_Anchor', u'Bu lông neo'])
    if p_anc:
        info['drop_in'] = p_anc.AsString()

    # 6. Thép U phụ & Bu lông kẹp U
    p_uc = _get_p(['PK_UChannel', u'Thép U phụ'])
    if p_uc:
        info['u_channel'] = p_uc.AsString()

    p_cb = _get_p(['PK_ChannelBolt', u'Bu lông kẹp U'])
    if p_cb:
        info['channel_bolt'] = p_cb.AsString()

    # If instance parameters were not attached to symbol, inspect family definition if editable
    if elem is None and sym and hasattr(sym, 'Family') and sym.Family and getattr(sym.Family, 'IsEditable', False):
        if info['shape'] is None or not info['thickness_mm'] or not info['flange_width_mm'] or info['foam'] is None:
            doc = getattr(sym, 'Document', None)
            if doc:
                try:
                    fdoc = doc.EditFamily(sym.Family)
                    try:
                        fm = fdoc.FamilyManager
                        cur = fm.CurrentType
                        for p in fm.Parameters:
                            pname = p.Definition.Name
                            pval = None
                            if cur:
                                if p.StorageType == DB.StorageType.String:
                                    pval = cur.AsString(p)
                                elif p.StorageType == DB.StorageType.Double:
                                    pval = feet_to_mm(cur.AsDouble(p)) if cur.AsDouble(p) is not None else None
                                elif p.StorageType == DB.StorageType.Integer:
                                    pval = cur.AsInteger(p)
                            if pname == 'PK_ProfileShape' and info['shape'] is None:
                                info['shape'] = pval
                            elif pname in ('PK_FlangeWidth', 'B'):
                                if info['flange_width_mm'] is None:
                                    info['flange_width_mm'] = pval
                                if p.IsInstance:
                                    info['flange_width_is_instance'] = True
                            elif pname in ('PK_Thickness', 't'):
                                if info['thickness_mm'] is None:
                                    info['thickness_mm'] = pval
                                if p.IsInstance:
                                    info['thickness_is_instance'] = True
                            elif pname == 'PK_Foam':
                                if info['foam'] is None:
                                    info['foam'] = pval
                                info['supports_foam_property'] = True
                                if p.IsInstance:
                                    info['foam_is_instance'] = True
                            elif pname == 'PK_Anchor':
                                if info['drop_in'] is None:
                                    info['drop_in'] = pval
                                info['supports_anchor_property'] = True
                                if p.IsInstance:
                                    info['anchor_is_instance'] = True
                            elif pname == 'PK_UChannel':
                                if info['u_channel'] is None:
                                    info['u_channel'] = pval
                                info['supports_uchannel_property'] = True
                                if p.IsInstance:
                                    info['uchannel_is_instance'] = True
                            elif pname == 'PK_ChannelBolt':
                                if info['channel_bolt'] is None:
                                    info['channel_bolt'] = pval
                                info['supports_channel_bolt_property'] = True
                                if p.IsInstance:
                                    info['channel_bolt_is_instance'] = True
                    finally:
                        fdoc.Close(False)
                except Exception:
                    pass

    return info


def _new(doc, symbol, point, angle):
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()
    origin = _xyz(point)
    instance = doc.Create.NewFamilyInstance(origin, symbol, DB.Structure.StructuralType.NonStructural)
    if abs(angle) > 1e-10:
        DB.ElementTransformUtils.RotateElement(doc, instance.Id, DB.Line.CreateBound(origin, origin+DB.XYZ.BasisZ), angle)
    return instance


def _solids(instance):
    options = DB.Options()
    options.DetailLevel = DB.ViewDetailLevel.Fine
    def walk(items):
        for item in items:
            if isinstance(item, DB.GeometryInstance):
                for child in walk(item.GetInstanceGeometry()):
                    yield child
            elif isinstance(item, DB.Solid) and item.Volume > 1e-12:
                yield item
    return list(walk(instance.get_Geometry(options)))


def _verify_frame(instance, plan, point, shared_rods):
    across = DB.XYZ(*plan['across'])
    bar_found = False
    points = []
    for solid in _solids(instance):
        vertices = [p for face in solid.Faces for p in face.Triangulate().Vertices]
        points.extend(vertices)
        if not vertices:
            continue
        lateral = [feet_to_mm(p.DotProduct(across)) for p in vertices]
        span = max(lateral)-min(lateral)
        if abs(span-plan['span_mm']) < .5:
            actual_top = max(feet_to_mm(p.Z) for p in vertices)
            if abs(actual_top-point[2]) > .2:
                raise ValueError('Xà không tiếp xúc đúng đáy tầng.')
            bar_found = True
    if not bar_found:
        raise ValueError('Hình học thanh ngang không đạt nhịp yêu cầu.')
    if not shared_rods and any(feet_to_mm(p.Z) > point[2]+1 for p in points):
        raise ValueError('Family tầng trên chưa ẩn ty; không tạo ty trùng nhau.')


def _verify_foam_seat_geometry(instance, plan, lane, station, support_z, tolerance_mm=0.05):
    """
    Kiem tra hinh hoc 3D thuc cua goi foam sau khi dat / truoc khi commit:
    - Zero-overlap: khong dinh solid nao xam pham vao tiet dien bao on ong (ban kinh < R_target - tolerance_mm).
    - Cradle fit: ban kinh cung do tiep xuc voi vo bao on trong dung sai vat ly (|r_bore - R_target| <= tolerance_mm).
    - Can giua: tam hinh hoc goi foam nam can xung tren truc ong ngang (|center_offset| <= 0.5 mm).
    - Datum đáy của foam trùng đáy ống; chênh tầng được bù bằng tấm căn riêng.
    Fail-closed neu du an ton tai Family/Type cung ten nhung sai hinh hoc.
    """
    if instance is None:
        raise ValueError('Phan tu goi foam khong ton tai trong mo hinh.')
    solids = _solids(instance)
    if not solids:
        raise ValueError('Goi foam {} khong co khoi hinh hoc (Solid) 3D hop le.'.format(instance.Id.Value))

    R_target = lane['diameter'] / 2.0
    pipe_center_z = lane['bottom'] + R_target
    pipe_center = geometry.world_point(plan, station, lane['lateral'], pipe_center_z)
    center_x, center_y, center_z = pipe_center

    across = plan['across']

    all_verts = []
    for s in solids:
        for f in s.Faces:
            all_verts.extend(f.Triangulate().Vertices)

    if not all_verts:
        raise ValueError('Goi foam {} khong co dinh hinh hoc.'.format(instance.Id.Value))

    local_along = []
    local_across = []
    radii = []
    bottom_z_vals = []

    for v in all_verts:
        vx = feet_to_mm(v.X)
        vy = feet_to_mm(v.Y)
        vz = feet_to_mm(v.Z)

        dx = vx - center_x
        dy = vy - center_y
        dz = vz - center_z

        local_along.append(vx * plan['axis'][0] + vy * plan['axis'][1])
        d_across = dx * across[0] + dy * across[1]
        r = math.sqrt(d_across * d_across + dz * dz)

        local_across.append(d_across)
        radii.append(r)
        bottom_z_vals.append(vz)

    measured_bore_radius = min(radii)
    cradle_gap = abs(measured_bore_radius - R_target)
    penetration = R_target - measured_bore_radius

    # 1. Zero penetration / Zero overlap check
    if penetration > tolerance_mm:
        raise ValueError('Goi foam {} xam pham tiet dien bao on: do lan {:.2f} mm (yeu cau zero-overlap).'.format(
            instance.Id.Value, penetration))

    # 2. Cradle contact fit check
    if cradle_gap > tolerance_mm:
        raise ValueError('Hinh hoc goi foam {} khong khop ban kinh ngoai bao on: chenh lech {:.2f} mm (yeu cau R={:.2f} mm, thuc te R={:.2f} mm).'.format(
            instance.Id.Value, cradle_gap, R_target, measured_bore_radius))

    # 3. Transverse center alignment check
    center_offset = abs((max(local_across) + min(local_across)) / 2.0)
    if center_offset > 0.5:
        raise ValueError('Tam goi foam {} bi lech tam so voi truc ong ({:.2f} mm).'.format(
            instance.Id.Value, center_offset))

    # 4. Beam contact check
    foam_bottom_z = min(bottom_z_vals)
    beam_gap = abs(foam_bottom_z - support_z)
    if beam_gap > tolerance_mm:
        raise ValueError('Day goi foam {} lech datum ho tro {:.2f} mm.'.format(
            instance.Id.Value, beam_gap))
    center_lateral = center_x * across[0] + center_y * across[1]
    return dict(bottom_z=foam_bottom_z,
                along_bounds=(min(local_along), max(local_along)),
                across_bounds=(center_lateral + min(local_across), center_lateral + max(local_across)))


def _create_height_shim(doc, plan, bottom_z, top_z, along_bounds, across_bounds):
    """Create a tracked Generic Model plate between an offset foam seat and its beam."""
    height_mm = top_z - bottom_z
    if height_mm <= 0.05:
        return None
    axis, across = plan['axis'], plan['across']
    corners = []
    for along, lateral in ((along_bounds[0], across_bounds[0]),
                           (along_bounds[1], across_bounds[0]),
                           (along_bounds[1], across_bounds[1]),
                           (along_bounds[0], across_bounds[1])):
        x = axis[0] * along + across[0] * lateral
        y = axis[1] * along + across[1] * lateral
        corners.append(DB.XYZ(mm_to_feet(x), mm_to_feet(y), mm_to_feet(bottom_z)))
    loop = DB.CurveLoop()
    for index in range(4):
        loop.Append(DB.Line.CreateBound(corners[index], corners[(index + 1) % 4]))
    loops = List[DB.CurveLoop]()
    loops.Add(loop)
    solid = DB.GeometryCreationUtilities.CreateExtrusionGeometry(
        loops, DB.XYZ.BasisZ, mm_to_feet(height_mm))
    shape = DB.DirectShape.CreateElement(
        doc, DB.ElementId(DB.BuiltInCategory.OST_GenericModel))
    geometry = List[DB.GeometryObject]()
    geometry.Add(solid)
    shape.SetShape(geometry)
    shape.ApplicationId = 'Pykhang.MultiSupport'
    shape.ApplicationDataId = str(uuid.uuid4())
    return shape


def _verify_height_shim(instance, bottom_z, top_z, tolerance_mm=0.05):
    if instance is None:
        raise ValueError('Không tạo được tấm căn cao độ REE cho gối foam.')
    solids = _solids(instance)
    vertices = [v for solid in solids for face in solid.Faces for v in face.Triangulate().Vertices]
    if not vertices:
        raise ValueError('Tấm căn cao độ REE không có hình học 3D hợp lệ.')
    actual_bottom = min(feet_to_mm(v.Z) for v in vertices)
    actual_top = max(feet_to_mm(v.Z) for v in vertices)
    if abs(actual_bottom - bottom_z) > tolerance_mm or abs(actual_top - top_z) > tolerance_mm:
        raise ValueError('Tấm căn cao độ REE không tiếp xúc đồng thời với xà và gối foam.')


def _verify_clamp_geometry(instance, plan, lane, station, tier_bottom, tolerance_mm=0.05):
    """
    Kiem tra hinh hoc 3D thuc cua cum kep (U-bolt) sau khi dat / truoc khi commit:
    - Tam cum kep can giua tren truc ong ngang (|center_offset| <= 1.0 mm).
    - Be rong uon om duoc tiet dien ong (span >= lane['diameter'] - 1.0 mm).
    """
    if instance is None:
        raise ValueError('Phan tu cum kep khong ton tai trong mo hinh.')
    solids = _solids(instance)
    if not solids:
        raise ValueError('Cum kep {} khong co khoi hinh hoc (Solid) 3D hop le.'.format(instance.Id.Value))

    R_target = lane['diameter'] / 2.0
    pipe_center_z = lane['bottom'] + R_target
    location = instance.Location
    if not isinstance(location, DB.LocationPoint) or abs(feet_to_mm(location.Point.Z) - pipe_center_z) > tolerance_mm:
        raise ValueError('Tâm đặt REE_Ubolt không trùng tâm tuyến ống ({:.2f} mm).'.format(
            abs(feet_to_mm(location.Point.Z) - pipe_center_z) if isinstance(location, DB.LocationPoint) else -1.0))
    pipe_center = geometry.world_point(plan, station, lane['lateral'], pipe_center_z)
    center_x, center_y, center_z = pipe_center

    across = plan['across']

    all_verts = []
    for s in solids:
        for f in s.Faces:
            all_verts.extend(f.Triangulate().Vertices)

    if not all_verts:
        raise ValueError('Cum kep {} khong co dinh hinh hoc.'.format(instance.Id.Value))

    local_across = []
    for v in all_verts:
        vx = feet_to_mm(v.X)
        vy = feet_to_mm(v.Y)
        dx = vx - center_x
        dy = vy - center_y
        d_across = dx * across[0] + dy * across[1]
        local_across.append(d_across)

    center_offset = abs((max(local_across) + min(local_across)) / 2.0)
    if center_offset > 1.0:
        raise ValueError('Tam cum kep {} bi lech tam so voi truc ong ({:.2f} mm).'.format(
            instance.Id.Value, center_offset))

    span = max(local_across) - min(local_across)
    if span < lane['diameter'] - 1.0:
        raise ValueError('Be rong cum kep {} ({:.1f} mm) nho hon duong kinh ngoai bao on ({:.1f} mm).'.format(
            instance.Id.Value, span, lane['diameter']))


def execute(doc, prepared, update=False):
    """Atomic across all selected assemblies; one Undo. Caller obtained picks before calling."""
    if not prepared:
        raise ValueError('Không có phương án đặt giá.')
    all_groups = collect_groups(doc)
    old = []
    for job in prepared:
        current = [source_record(doc, doc.GetElement(uid), job['options'].get('insulation', True)) for uid in job['source_uids']]
        if sorted(current,key=lambda r:r['uid']) != sorted(job['records'],key=lambda r:r['uid']):
            raise ValueError('Tuyến nguồn đã thay đổi sau khi xem trước; chọn và tính lại.')
        members = all_groups.get(job['group_id'], [])
        if update and not members:
            raise ValueError('Cụm giá không còn tồn tại.')
        if not update and members:
            raise ValueError('Cụm giá đã tồn tại.')
        for member in members:
            if member.Pinned or member.GroupId != DB.ElementId.InvalidElementId:
                raise ValueError('Cụm có phần tử khóa/thuộc Group. Giữ nguyên, chưa cập nhật.')
        old.extend(members)
    group = DB.TransactionGroup(doc, '[PYKHANG] Giá đỡ nhiều tuyến')
    transaction = None
    created, checks, dimensions = [], [], []
    foam_checks, clamp_checks, shim_checks = [], [], []
    group.Start()
    try:
        transaction = DB.Transaction(doc, 'Bố trí/cập nhật cụm giá')
        transaction.Start()
        failure = transaction.GetFailureHandlingOptions()
        failure.SetFailuresPreprocessor(RollbackFailures())
        failure.SetClearAfterRollback(True)
        transaction.SetFailureHandlingOptions(failure)
        if old:
            owned = set(int(e.Id.Value) for e in old)
            deleted = doc.Delete(List[DB.ElementId]([e.Id for e in old]))
            if any(int(i.Value) not in owned for i in deleted):
                raise ValueError('Xóa cụm ảnh hưởng phần tử phụ thuộc khác; giữ nguyên để bảo toàn dữ liệu.')
        for job in prepared:
            plan, options = job['plan'], job['options']
            frame_fam = options.get('frame_family', FRAME_FAMILY)
            frame_path = options.get('frame_path', os.path.join(ASSET_DIR, 'multi_family', frame_fam + '.rfa'))
            frame = _symbol(doc, frame_fam, frame_path, options.get('frame_uid'))
            clamp = _symbol(doc, CLAMP_FAMILY, os.path.join(ASSET_DIR,'family',CLAMP_FAMILY+'.rfa'), options.get('clamp_uid')) if options.get('clamps') else None
            foam_fam = None
            foam_path = None
            if options.get('chiller_mode'):
                is_round = (options.get('chiller_info', {}).get('foam') == u'Tr\u00f2n')
                foam_fam = FOAM_ROUND_FAMILY if is_round else FOAM_SQUARE_FAMILY
                foam_path = FOAM_ROUND_PATH if is_round else FOAM_SQUARE_PATH
            angle = math.atan2(plan['across'][1], plan['across'][0])
            common = dict(group_id=job['group_id'], source_uids=job['source_uids'], options=options)
            for station_index, station in enumerate(plan['stations']):
                for tier_index, tier in enumerate(plan['tiers']):
                    point = geometry.world_point(plan, station, plan['center'], tier['bottom'])
                    instance = _new(doc, frame, point, angle)
                    _set_mm(instance, 'Length', plan['span_mm'])
                    _set_mm(instance, 'Chiều cao', options['section_mm'])
                    _set_mm(instance, 'M(ty)', options['rod_mm'])
                    visible = instance.LookupParameter('PK_RodsVisible')
                    if visible is None or visible.IsReadOnly:
                        raise ValueError('Family thiếu công tắc ty nhiều tầng.')
                    visible.Set(1 if tier_index == 0 else 0)
                    for key, height in zip(('H1','H2'), job['anchors'][station_index]):
                        _set_mm(instance, key, height if tier_index == 0 else 0)
                    if options.get('chiller_mode') and options.get('chiller_info'):
                        p_row = options['chiller_info'].get('preset_row', {})
                        if p_row:
                            p_fw = _find_param(instance, 'PK_FlangeWidth')
                            if p_fw and not p_fw.IsReadOnly and p_row.get('flange_width_mm'):
                                p_fw.Set(mm_to_feet(p_row['flange_width_mm']))
                            p_th = _find_param(instance, 'PK_Thickness')
                            if p_th and not p_th.IsReadOnly and p_row.get('thickness_mm'):
                                p_th.Set(mm_to_feet(p_row['thickness_mm']))
                            p_fm = _find_param(instance, 'PK_Foam')
                            if p_fm and not p_fm.IsReadOnly and p_row.get('foam'):
                                p_fm.Set(p_row['foam'])
                            p_an = _find_param(instance, 'PK_Anchor')
                            if p_an and not p_an.IsReadOnly and p_row.get('drop_in'):
                                p_an.Set(p_row['drop_in'])
                            p_uc = _find_param(instance, 'PK_UChannel')
                            if p_uc and not p_uc.IsReadOnly and p_row.get('u_channel'):
                                p_uc.Set(p_row['u_channel'])
                            p_cb = _find_param(instance, 'PK_ChannelBolt')
                            if p_cb and not p_cb.IsReadOnly and p_row.get('channel_bolt'):
                                p_cb.Set(p_row['channel_bolt'])
                            p_v_anc = _find_param(instance, 'PK_AnchorVisible')
                            if p_v_anc and not p_v_anc.IsReadOnly:
                                p_v_anc.Set(1 if tier_index == 0 else 0)
                            
                            # U100 vs U150 physical geometry switches
                            is_u100 = (options['section_mm'] <= 100.0 + 0.1)
                            is_u150 = (options['section_mm'] >= 150.0 - 0.1)
                            p_v_uc100 = _find_param(instance, 'PK_UChannel_U100_Visible')
                            if p_v_uc100 and not p_v_uc100.IsReadOnly:
                                p_v_uc100.Set(1 if is_u100 else 0)
                            p_v_uc150 = _find_param(instance, 'PK_UChannel_U150_Visible')
                            if p_v_uc150 and not p_v_uc150.IsReadOnly:
                                p_v_uc150.Set(1 if is_u150 else 0)
                            p_v_cb10 = _find_param(instance, 'PK_ChannelBolt_M10_Visible')
                            if p_v_cb10 and not p_v_cb10.IsReadOnly:
                                p_v_cb10.Set(1 if is_u100 else 0)
                            p_v_cb12 = _find_param(instance, 'PK_ChannelBolt_M12_Visible')
                            if p_v_cb12 and not p_v_cb12.IsReadOnly:
                                p_v_cb12.Set(1 if is_u150 else 0)
                    dimensions.append((instance.Id, dict(Length=plan['span_mm'],
                        H1=job['anchors'][station_index][0] if tier_index == 0 else 0,
                        H2=job['anchors'][station_index][1] if tier_index == 0 else 0,
                        **{'Chiều cao':options['section_mm'], 'M(ty)':options['rod_mm']})))
                    _write(instance, dict(common, role='bar', tier=tier_index, station=station_index))
                    created.append(instance.Id)
                    checks.append((instance.Id, plan, point, tier_index == 0))
                    for lane in tier['lanes']:
                        if lane['kind'] != 'Pipe':
                            continue
                        pos = geometry.world_point(plan, station, lane['lateral'], lane['bottom'])
                        
                        # Independently positioned matching Foam Seat component (measured matching fixed type, fail-closed)
                        if foam_fam:
                            matching_symbol = _get_matching_foam_symbol(doc, foam_fam, foam_path, lane['diameter'], lane.get('nominal_dn', lane['diameter']))
                            foam_inst = _new(doc, matching_symbol, pos, angle)
                            _write(foam_inst, dict(common, role='foam_seat', host_uid=lane['uid'], tier=tier_index, station=station_index))
                            created.append(foam_inst.Id)
                            foam_checks.append((foam_inst.Id, plan, lane, station, lane['bottom']))
                            if lane['bottom'] - tier['bottom'] > 0.05:
                                doc.Regenerate()
                                foam_info = _verify_foam_seat_geometry(
                                    foam_inst, plan, lane, station, lane['bottom'])
                                shim = _create_height_shim(
                                    doc, plan, tier['bottom'], foam_info['bottom_z'],
                                    foam_info['along_bounds'], foam_info['across_bounds'])
                                if shim is None:
                                    raise ValueError('Không thể căn cao độ gối foam lệch tầng.')
                                _write(shim, dict(common, role='height_shim', host_uid=lane['uid'],
                                                  tier=tier_index, station=station_index))
                                created.append(shim.Id)
                                shim_checks.append((shim.Id, tier['bottom'], foam_info['bottom_z']))
                        
                        # Independently positioned matching Clamp component
                        if clamp:
                            clamp_pos = geometry.world_point(
                                plan, station, lane['lateral'], lane['bottom'] + lane['diameter'] * 0.5)
                            ubolt = _new(doc, clamp, clamp_pos, angle)
                            _set_mm(ubolt, 'DN', lane['diameter'])
                            _set_mm(ubolt, 'M', options['rod_mm'])
                            dimensions.append((ubolt.Id,dict(DN=lane['diameter'],M=options['rod_mm'])))
                            _write(ubolt, dict(common, role='clamp', host_uid=lane['uid'], tier=tier_index, station=station_index))
                            created.append(ubolt.Id)
                            clamp_checks.append((ubolt.Id, plan, lane, station, tier['bottom']))
        doc.Regenerate()
        for identifier, expected in dimensions:
            _verify_lengths(doc.GetElement(identifier),expected)
        for identifier, plan, point, rods in checks:
            _verify_frame(doc.GetElement(identifier),plan,point,rods)
        for identifier, plan, lane, station, tier_bottom in foam_checks:
            _verify_foam_seat_geometry(doc.GetElement(identifier), plan, lane, station, tier_bottom)
        for identifier, plan, lane, station, tier_bottom in clamp_checks:
            _verify_clamp_geometry(doc.GetElement(identifier), plan, lane, station, tier_bottom)
        for identifier, bottom_z, top_z in shim_checks:
            _verify_height_shim(doc.GetElement(identifier), bottom_z, top_z)
        if transaction.Commit() != DB.TransactionStatus.Committed:
            raise ValueError('Revit không commit được cụm giá; đã hủy thao tác.')
        transaction.Dispose()
        transaction = None
        for identifier, expected in dimensions:
            _verify_lengths(doc.GetElement(identifier),expected)
        for identifier, plan, point, rods in checks:
            element = doc.GetElement(identifier)
            if element is None or read_record(element) is None:
                raise ValueError('Không đọc lại được giá đỡ sau Commit.')
            _verify_frame(element,plan,point,rods)
        for identifier, plan, lane, station, tier_bottom in foam_checks:
            element = doc.GetElement(identifier)
            if element is None or read_record(element) is None:
                raise ValueError('Không đọc lại được gối foam sau Commit.')
            _verify_foam_seat_geometry(element, plan, lane, station, tier_bottom)
        for identifier, plan, lane, station, tier_bottom in clamp_checks:
            element = doc.GetElement(identifier)
            if element is None or read_record(element) is None:
                raise ValueError('Không đọc lại được cùm kẹp sau Commit.')
            _verify_clamp_geometry(element, plan, lane, station, tier_bottom)
        for identifier, bottom_z, top_z in shim_checks:
            element = doc.GetElement(identifier)
            if element is None or read_record(element) is None:
                raise ValueError('Không đọc lại được tấm căn REE sau Commit.')
            _verify_height_shim(element, bottom_z, top_z)
        if group.Assimilate() != DB.TransactionStatus.Committed:
            raise ValueError('Không hoàn tất nhóm Undo.')
        bar_count = len(checks)
        foam_count = 0
        clamp_count = 0
        shim_count = 0
        for cid in created:
            elem = doc.GetElement(cid)
            rec = read_record(elem) if elem else None
            role = rec.get('role') if rec else ''
            if role == 'clamp':
                clamp_count += 1
            elif role == 'foam_seat':
                foam_count += 1
            elif role == 'height_shim':
                shim_count += 1
        return dict(created_ids=created, groups=len(prepared), bars=bar_count, clamps=clamp_count,
                    foam_seats=foam_count, height_shims=shim_count)
    except Exception:
        if transaction is not None and transaction.GetStatus() == DB.TransactionStatus.Started:
            transaction.RollBack()
        if group.GetStatus() == DB.TransactionStatus.Started:
            group.RollBack()
        raise
    finally:
        if transaction is not None:
            transaction.Dispose()
        group.Dispose()
