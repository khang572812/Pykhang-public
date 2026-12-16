# -*- coding: utf-8 -*-
"""Saved project specifications for the read-only material request workflow."""
from __future__ import unicode_literals

import copy
import hashlib
import math
from duct_joint_json import dumps_ascii

import water_material_collector as collector

text_type = collector.text_type
clean = collector._clean_str
HEADER_FIELDS = ('request_no', 'contract', 'package', 'lead_time', 'sm_name',
                 'pm_name', 'request_date', 'delivery_date')
MATCH_COLUMNS = (
    ('model_brand', 'Model_Manufacturer'),
    ('model_unit', 'Model_Unit'),
    ('config_code', 'Configured_Item_Code'),
    ('config_name', 'Configured_Name'),
    ('config_spec', 'Configured_Specification'),
    ('config_brand', 'Specified_Brand'),
    ('config_unit', 'Configured_Unit'),
    ('config_status', 'Config_Match_Status'),
    ('config_note', 'Config_Match_Note'),
    ('config_source', 'Config_Source'),
    ('config_revision', 'Config_SHA256'),
)


def system_config(payload, system_key):
    if payload is None:
        return None
    if not isinstance(payload, dict):
        raise ValueError('MEP Config: dữ liệu dự án không hợp lệ.')
    systems = payload.get('water_systems', payload)
    if not isinstance(systems, dict):
        raise ValueError('MEP Config: water_systems không hợp lệ.')
    if system_key not in systems and 'plumbing' in systems:
        # Project saved before the CTN split: serve Cấp nước / Thoát nước from the old CTN block.
        legacy = systems.get('plumbing')
        if system_key in ('water_supply', 'drainage') and isinstance(legacy, dict):
            return copy.deepcopy(legacy)
    config = systems.get(system_key)
    if config is not None and not isinstance(config, dict):
        raise ValueError('MEP Config: cấu hình hệ không hợp lệ.')
    return copy.deepcopy(config)


def header_defaults(config):
    defaults = (config or {}).get('requisition_defaults', {})
    if not isinstance(defaults, dict):
        return {}
    return dict((key, clean(defaults.get(key))) for key in HEADER_FIELDS)


def _number(value):
    if value is None or value == '':
        return None
    try:
        result = float(value)
        return result if not math.isnan(result) and not math.isinf(result) else None
    except (ValueError, TypeError):
        return None


def _unit(value):
    value = clean(value).lower()
    return 'count' if value in ('cái', 'cai', 'chiếc', 'chiec', 'pcs', 'pc', 'ea', 'each', 'count') else value


def _matches(row, item):
    if clean(item.get('category')).lower() != clean(row.get('config_category')).lower():
        return False
    if clean(item.get('bound_type_id')) and clean(item.get('bound_type_id')) != clean(row.get('type_id')):
        return False
    if clean(item.get('bound_type_uid')) and clean(item.get('bound_type_uid')) != clean(row.get('type_uid')):
        return False
    for field in ('dn', 'dn2', 'angle'):
        if clean(item.get(field)) and _number(item.get(field)) is None:
            return False
    if row.get('config_category') in ('Pipe', 'Elbow', 'Tee', 'Transition', 'Valve', 'Coupling', 'Cap', 'Cross'):
        if _number(item.get('dn')) is None or _number(row.get('dn')) is None:
            return False
    # Explicit type binding or a confirmed type-name pattern is required. Material alone is not identity.
    if not (clean(item.get('bound_type_id')) or clean(item.get('bound_type_uid')) or item.get('pipe_types')):
        return False
    # Fitting Type is often generic ("Standard"); the material/joint is in the Family name.
    type_name, family = clean(row.get('type')), clean(row.get('family'))
    full_ident = (type_name + ' ' + family).lower()
    c_mat = clean(item.get('material', '')).lower()
    is_steel_cat = any(x in c_mat for x in ('thép', 'steel', 'a53', 'bs 1387'))
    if is_steel_cat and any(x in full_ident for x in ('copper', 'đồng', 'dong', 'upvc', 'ppr', 'hdpe', 'nhựa', 'pvc')):
        return False
    names = [type_name] + ([family, family + ' ' + type_name] if family else [])
    names += [clean(row.get('material_key'))] if clean(row.get('material_key')) else []
    if not any(collector._material_matches(
            name, item.get('material', ''), item.get('pipe_types'),
            pipe_type_id=row.get('type_id'), bound_type_id=item.get('bound_type_id'),
            bound_type_uid=item.get('bound_type_uid'), element_type_uid=row.get('type_uid')) for name in names):
        return False
    if clean(row.get('config_category')) == 'Transition':
        actual = sorted([_number(row.get('dn')), _number(row.get('dn2'))], key=lambda x: -1 if x is None else x)
        expected = sorted([_number(item.get('dn')), _number(item.get('dn2'))], key=lambda x: -1 if x is None else x)
        if None in actual or None in expected or any(abs(a-b) > 0.5 for a, b in zip(actual, expected)):
            return False
    else:
        for field in ('dn', 'dn2'):
            expected = _number(item.get(field))
            actual = _number(row.get(field))
            if expected is not None and (actual is None or abs(actual-expected) > 0.5):
                return False
            equal_tee = row.get('config_category') == 'Tee' and actual is not None and abs(actual - (_number(row.get('dn')) or 0)) <= 0.5
            if field == 'dn2' and actual is not None and expected is None and row.get('config_category') != 'Equipment' and not equal_tee:
                return False
    expected = _number(item.get('angle'))
    actual = _number(row.get('angle'))
    if expected is not None and (actual is None or abs(actual-expected) > 1.0):
        return False
    if row.get('config_category') == 'Elbow' and expected is None:
        return False
    return True


def apply_config(rows, config, system_key):
    """Resolve specifications without changing any measured field or excluding sources."""
    catalog = (config or {}).get('catalog_items', [])
    if not isinstance(catalog, list) or any(not isinstance(item, dict) for item in catalog):
        raise ValueError('MEP Config: catalog_items không hợp lệ.')
    revision = hashlib.sha256(dumps_ascii(config, sort_keys=True).encode('utf-8')).hexdigest() if config is not None else ''
    result = []
    for original in rows:
        row = copy.deepcopy(original)
        row['model_brand'] = row.get('brand', '')
        row['model_unit'] = row.get('unit', '')
        row.update(config_source='MEP Config / ' + system_key if config is not None else '',
                   config_revision=revision, config_status='NO_CONFIG',
                   config_note='Chưa có MEP Config đã lưu cho hệ này; dùng dữ liệu model.')
        if config is not None:
            matches = [item for item in catalog if _matches(row, item)]
            row['config_status'] = 'UNMATCHED' if not matches else 'AMBIGUOUS'
            row['config_note'] = 'Chưa khớp catalog; dùng dữ liệu model.' if not matches else 'Nhiều dòng catalog cùng khớp; dùng dữ liệu model.'
            if len(matches) == 1:
                item = matches[0]
                row.update(config_code=clean(item.get('code')), config_name=clean(item.get('name')),
                           config_brand=clean(item.get('brand')), config_unit=clean(item.get('unit')),
                           config_spec='; '.join(clean(item.get(key)) for key in ('material', 'standard', 'joint_type') if clean(item.get(key))))
                if row.get('config_category') == 'Pipe':
                    row['config_spec'] = '; '.join(clean(item.get(key) or config.get(key)) for key in ('material', 'standard', 'joint_type') if clean(item.get(key) or config.get(key)))
                if not row['config_name'] or not row['config_code']:
                    row.update(config_status='INCOMPLETE', config_note='Catalog thiếu mã/tên; dùng dữ liệu model.')
                elif _unit(row['config_unit']) != _unit(row.get('unit')):
                    row.update(config_status='UNIT_CONFLICT', config_note='Đơn vị catalog khác đơn vị đo; giữ lượng và đơn vị model.')
                else:
                    row.update(config_status='MATCHED', config_note='Đã khớp MEP Config; hãng là chỉ định, không xác nhận xuất xứ thực tế.')
        result.append(row)
    return result


def enrich_model_rows(rows, doc):
    """Read typed dimensions and PartType; never infer DN/angle from display-name digits."""
    from pyrevit import DB
    from System import Int64
    import quick_takeoff as qto
    from unit_converter import feet_to_mm
    categories = {'OST_PipeCurves': 'Pipe', 'OST_FlexPipeCurves': 'Pipe',
                  'OST_PipeAccessory': 'Valve', 'OST_MechanicalEquipment': 'Equipment',
                  'OST_PlumbingFixtures': 'Equipment', 'OST_PlumbingEquipment': 'Equipment',
                  'OST_Sprinklers': 'Sprinkler'}
    parts = {'Elbow': 'Elbow', 'Tee': 'Tee', 'Wye': 'Tee', 'Transition': 'Transition',
             'Cap': 'Cap', 'EndCap': 'Cap', 'Union': 'Coupling',
             'PipeMechanicalCoupling': 'Coupling', 'PipeFlange': 'Coupling', 'Cross': 'Cross'}
    result = []
    for original in rows:
        row = copy.deepcopy(original)
        elem = doc.GetElement(DB.ElementId(Int64(row['id'])))
        if elem is None:
            result.append(row)
            continue
        etype = doc.GetElement(elem.GetTypeId())
        row['type_uid'] = etype.UniqueId if etype else ''
        p = etype.LookupParameter('PK_MaterialKey') if etype else None
        row['material_key'] = p.AsString() if p and p.HasValue else ''
        category = categories.get(row.get('built_in_category'), '')
        if row.get('built_in_category') == 'OST_PipeFitting':
            try:
                category = parts.get(elem.MEPModel.PartType.ToString(), 'Fitting')
            except Exception:
                category = 'Fitting'
        row['config_category'] = category
        if category == 'Pipe':
            parameter = elem.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
            if parameter and parameter.HasValue:
                row['dn'] = feet_to_mm(parameter.AsDouble())
        else:
            dns = []
            directions = []
            for connector in qto.connectors(elem):
                try:
                    if connector.Domain == DB.Domain.DomainPiping and connector.Shape == DB.ConnectorProfileType.Round:
                        dns.append(feet_to_mm(connector.Radius * 2.0))
                        directions.append(connector.CoordinateSystem.BasisZ.Normalize())
                except Exception:
                    continue
            if dns:
                row['dn'] = max(dns)
                if max(dns) - min(dns) > 0.5 or (category == 'Tee' and len(dns) >= 3):
                    row['dn2'] = min(dns)
            if category == 'Elbow':
                if len(directions) == 2:
                    dot = -directions[0].DotProduct(directions[1])
                    row['angle'] = math.degrees(math.acos(max(-1.0, min(1.0, dot))))
        result.append(row)
    return result
