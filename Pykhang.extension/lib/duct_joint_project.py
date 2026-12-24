# -*- coding: utf-8 -*-
"""Project-local fabrication rules and schedule-visible fabrication records."""
from __future__ import unicode_literals
import copy
import json
import os
import tempfile
import uuid
from System import Guid, String
from pyrevit import revit, DB
from unit_converter import mm_to_feet, feet_to_mm
from duct_joint_json import dumps_ascii
from Autodesk.Revit.DB.ExtensibleStorage import Schema, SchemaBuilder, Entity, AccessLevel

PROJECT_GUID = 'e80e53ca-c7a9-4db5-a77f-cbeaf133529d'
RECORD_GUID = '24b4c9e4-1a90-44cb-9d13-40d7049ca056'
PARAMETERS = [('PK_DuctPieceId', 'text'), ('PK_JointA', 'text'), ('PK_JointB', 'text'),
              ('PK_JointRuleVersion', 'text'), ('PK_FaceLength', 'length'),
              ('PK_SheetThickness', 'length'), ('PK_FabricationKind', 'text'),
              ('PK_FabricationStatus', 'text')]


# Optional project keys stored next to ordinary / fire / connection_matrix.
PROJECT_KEYS = ('type_classification_enabled', 'wrapping_rules', 'order_rules', 'system_types', 'setup_basis',
                'project_systems', 'support_families', 'spec_groups', 'duct_type_groups')


def _schema(identifier, name, create=False):
    result = Schema.Lookup(Guid(identifier))
    if result is None and create:
        builder = SchemaBuilder(Guid(identifier))
        builder.SetSchemaName(name)
        builder.SetReadAccessLevel(AccessLevel.Public)
        builder.SetWriteAccessLevel(AccessLevel.Public)
        builder.AddSimpleField('Payload', String)
        result = builder.Finish()
    return result


def _read(element, identifier, name):
    schema = _schema(identifier, name)
    if schema is None:
        return None
    entity = element.GetEntity(schema)
    if not entity.IsValid():
        return None
    result = json.loads(entity.Get[String]('Payload'))
    if not isinstance(result, dict):
        raise ValueError('Dữ liệu gia công trong dự án bị sai cấu trúc.')
    return result


def _write(element, identifier, name, payload):
    entity = Entity(_schema(identifier, name, True))
    entity.Set[String]('Payload', dumps_ascii(payload, sort_keys=True))
    element.SetEntity(entity)


def read_project(doc):
    return _read(doc.ProjectInformation, PROJECT_GUID, 'PykhangDuctJointRulesV1')


def has_support_bands(doc):
    """True when this project stores its own duct support bands (even an empty table)."""
    if doc is None or doc.IsFamilyDocument:
        return False
    return isinstance((read_project(doc) or {}).get('support_bands'), list)


def overlay(doc, cfg):
    cfg = copy.deepcopy(cfg)
    stored = read_project(doc) if doc is not None and not doc.IsFamilyDocument else None
    # Never import another project's matrix from the user's machine settings.
    quantity = cfg.get('quantity_setup')
    duct = quantity.get('duct') if isinstance(quantity, dict) else None
    if ('quantity_setup' in cfg and not isinstance(quantity, dict)) or (isinstance(quantity, dict) and 'duct' in quantity and not isinstance(duct, dict)):
        if stored is not None:
            raise ValueError('Cấu hình cũ bị sai cấu trúc; chưa thể ghép ma trận dự án an toàn.')
        return cfg
    duct = cfg.setdefault('quantity_setup', {}).setdefault('duct', {})
    specs = duct.get('fabrication_rules')
    if isinstance(specs, dict):
        specs.pop('connection_matrix', None)
        specs.pop('order_rules', None)
        specs.pop('system_types', None)
        specs.pop('setup_basis', None)
        specs.pop('project_systems', None)
        specs.pop('support_families', None)
        from duct_type_rules import strip_project_types
        strip_project_types(cfg)
    if stored is not None:
        specs = duct.setdefault('fabrication_rules', {})
        for key in ('ordinary', 'fire', 'connection_matrix'):
            specs[key] = copy.deepcopy(stored[key])
        for key in PROJECT_KEYS:
            if key in stored:
                specs[key] = copy.deepcopy(stored[key])
            elif key in ('spec_groups', 'duct_type_groups'):
                # The project's rows decide the groups: never keep groups from the machine
                # settings (or an earlier overlay) next to rows stored before groups existed.
                specs.pop(key, None)
        # Projects saved before support bands were stored keep the machine value as a seed.
        if isinstance(stored.get('support_bands'), list):
            duct['support_bands'] = copy.deepcopy(stored['support_bands'])
    specs = duct.get('fabrication_rules')
    if isinstance(specs, dict) and (specs.get('ordinary') or specs.get('fire')):
        # Projects saved before spec groups: rows that named a Duct Type become groups.
        import duct_spec_groups
        duct_spec_groups.migrate(specs)
    return cfg


def save_project(doc, specs, support_bands=None):
    """support_bands=None keeps the bands the project already stores."""
    from duct_joint_rules import validate, revision
    matrix = validate(specs['connection_matrix'])
    payload = dict(ordinary=copy.deepcopy(specs['ordinary']), fire=copy.deepcopy(specs['fire']),
                   connection_matrix=matrix, version=revision(specs, matrix), schema_version=1)
    for key in PROJECT_KEYS:
        if key in specs:
            payload[key] = copy.deepcopy(specs[key])
    if support_bands is None:
        support_bands = (read_project(doc) or {}).get('support_bands')
    if support_bands is not None:
        payload['support_bands'] = copy.deepcopy(support_bands)
    with revit.TransactionGroup('[PYKHANG] Quy cách gia công dự án', doc=doc):
        with revit.Transaction('Lưu ma trận mối nối', doc=doc):
            _write(doc.ProjectInformation, PROJECT_GUID, 'PykhangDuctJointRulesV1', payload)
            if read_project(doc) != payload:
                raise ValueError('Không đọc lại được ma trận dự án sau khi ghi.')
            for host in DB.FilteredElementCollector(doc).OfClass(DB.Mechanical.Duct):
                record = read_record(host)
                if record is not None:
                    parameter = host.get_Parameter(_parameter_guid('PK_FabricationStatus'))
                    if parameter is not None:
                        if parameter.IsReadOnly:
                            raise ValueError('Không cập nhật được trạng thái gia công đốt {}.'.format(host.Id.Value))
                        parameter.Set(record_status(host,payload))
    return payload


def saved_element_ei(doc):
    """{fitting UniqueId: EI} chosen for single fittings and stored in this project."""
    return dict(((read_project(doc) or {}).get('order_rules') or {}).get('element_ei_overrides') or {})


def save_element_ei(doc, changes):
    """Store the EI chosen for single fittings (order command); '' removes a stored one."""
    import duct_order_rules
    payload = read_project(doc)
    if payload is None:
        raise ValueError('Dự án chưa lưu MEP Setting; mở MEP Setting và bấm Lưu trước.')
    payload['order_rules'] = duct_order_rules.with_element_ei(payload.get('order_rules'), changes)
    with revit.Transaction('[PYKHANG] Lưu EI riêng của phụ kiện', doc=doc):
        _write(doc.ProjectInformation, PROJECT_GUID, 'PykhangDuctJointRulesV1', payload)
        if read_project(doc) != payload:
            raise ValueError('Không đọc lại được EI riêng sau khi ghi.')


def _parameter_guid(name):
    return Guid(str(uuid.uuid5(uuid.UUID(RECORD_GUID), name)))


def ensure_parameters(doc):
    """Caller owns Transaction. Restore the application's shared-parameter file."""
    app = doc.Application
    previous = app.SharedParametersFilename
    folder = tempfile.mkdtemp(prefix='pykhang-duct-')
    path = os.path.join(folder, 'parameters.txt')
    try:
        with open(path, 'w') as stream:
            stream.write('# Pykhang temporary shared parameter definitions\n')
        app.SharedParametersFilename = path
        definitions = app.OpenSharedParameterFile().Groups.Create('Pykhang Duct Fabrication').Definitions
        categories = app.Create.NewCategorySet()
        categories.Insert(doc.Settings.Categories.get_Item(DB.BuiltInCategory.OST_DuctCurves))
        for name, kind in PARAMETERS:
            identifier = _parameter_guid(name)
            existing = DB.SharedParameterElement.Lookup(doc, identifier)
            if existing is None:
                # A same-name, different-GUID parameter must not be overwritten.
                iterator = doc.ParameterBindings.ForwardIterator()
                while iterator.MoveNext():
                    if iterator.Key.Name == name:
                        raise ValueError('Parameter {} đã tồn tại với định danh khác.'.format(name))
                options = DB.ExternalDefinitionCreationOptions(name, DB.SpecTypeId.Length if kind == 'length' else DB.SpecTypeId.String.Text)
                options.GUID = identifier
                definition = definitions.Create(options)
                if not doc.ParameterBindings.Insert(definition, app.Create.NewInstanceBinding(categories), DB.GroupTypeId.Data):
                    raise ValueError('Không tạo được Parameter {}.'.format(name))
            else:
                definition = existing.GetDefinition()
                binding = doc.ParameterBindings.get_Item(definition)
                if not isinstance(binding, DB.InstanceBinding) or not binding.Categories.Contains(doc.Settings.Categories.get_Item(DB.BuiltInCategory.OST_DuctCurves)):
                    raise ValueError('Binding của {} không đúng Duct instance.'.format(name))
    finally:
        app.SharedParametersFilename = previous
        if os.path.exists(path):
            os.remove(path)
        os.rmdir(folder)


def write_record(element, record):
    values = dict(PK_DuctPieceId=record['piece_id'], PK_JointA=record['a'], PK_JointB=record['b'],
                  PK_JointRuleVersion=record['revision'], PK_FaceLength=mm_to_feet(record['length_mm']),
                  PK_SheetThickness=mm_to_feet(record['sheet_mm']), PK_FabricationKind=record['kind'],
                  PK_FabricationStatus='Đã kiểm tra mặt–mặt')
    for name, kind in PARAMETERS:
        p = element.get_Parameter(_parameter_guid(name))
        if p is None or p.IsReadOnly:
            raise ValueError('Không ghi được {} trên đốt {}.'.format(name, element.Id.Value))
        p.Set(values[name])
    _write(element, RECORD_GUID, 'PykhangDuctPieceV1', record)


def read_record(element):
    return _read(element, RECORD_GUID, 'PykhangDuctPieceV1')


def record_status(element, payload=None, check_revision=True):
    record = read_record(element)
    if record is None:
        return 'Chưa có hồ sơ gia công'
    if element.UniqueId != record['host_unique_id']:
        return 'Cần kiểm tra: đốt sao chép'
    payload = read_project(element.Document) if payload is None else payload
    if check_revision and (payload is None or payload['version'] != record['revision']):
        return 'Cần kiểm tra: ma trận đã đổi'
    points = sorted([[feet_to_mm(element.Location.Curve.GetEndPoint(i).X),
                      feet_to_mm(element.Location.Curve.GetEndPoint(i).Y),
                      feet_to_mm(element.Location.Curve.GetEndPoint(i).Z)] for i in (0,1)])
    recorded_points = record['world_endpoints_mm']
    current_vector = [points[1][i] - points[0][i] for i in range(3)]
    recorded_vector = [recorded_points[1][i] - recorded_points[0][i] for i in range(3)]
    if any(abs(a-b)>.1 for a,b in zip(current_vector, recorded_vector)):
        return 'Cần kiểm tra: hình học đã đổi'
    for key,expected in zip((DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM,DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM),record['section_mm']):
        if abs(feet_to_mm(element.get_Parameter(key).AsDouble())-expected)>.1:
            return 'Cần kiểm tra: tiết diện đã đổi'
    return 'Đã kiểm tra mặt–mặt'
