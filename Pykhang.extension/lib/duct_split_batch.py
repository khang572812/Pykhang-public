# -*- coding: utf-8 -*-
"""Reconcile Tap snapshots only against verified splits in this same batch."""
from __future__ import unicode_literals
import copy
from pyrevit import DB
import duct_split_taps as taps


def source(doc, item):
    host = doc.GetElement(DB.ElementId(item['element_id']))
    line = host.Location.Curve
    endpoints = [[round(v,8) for v in (line.GetEndPoint(i).X,line.GetEndPoint(i).Y,line.GetEndPoint(i).Z)] for i in (0,1)]
    return dict(uid=host.UniqueId, endpoints=endpoints, coatings=taps._coatings(doc,host))


def _raw(zone):
    zone = copy.deepcopy(zone)
    zone.pop('long_tap', None)
    zone['start_mm'] = zone.pop('raw_start_mm', zone['start_mm'])
    zone['end_mm'] = zone.pop('raw_end_mm', zone['end_mm'])
    return zone


def _coating_types(coatings):
    return sorted([c[0],c[2],c[3]] for c in coatings)


def rebase(doc, item, lineage, segment_ids=None):
    current = {}
    for identifier in segment_ids or [item['element_id']]:
        for zone in taps.collect(doc,doc.GetElement(DB.ElementId(identifier)),item['start'],item['end']):
            current[zone['uid']] = zone
    expected = copy.deepcopy(item.get('tap_zones', []))
    if set(current) != set(z['uid'] for z in expected):
        raise ValueError('Tap trong batch bị mất/thêm ngoài phương án; chưa thể tiếp tục.')
    for zone in expected:
        actual = current[zone['uid']]
        old_branches, new_branches = zone['branches'], actual['branches']
        if len(old_branches) != len(new_branches):
            raise ValueError('Số cổng nhánh Tap đã thay đổi ngoài phương án batch.')
        for index, old in enumerate(old_branches):
            if old in new_branches:
                continue
            provenance = lineage.get(old['owner_uid'])
            if not provenance or old['endpoints'] != provenance['endpoints'] or old['coatings'] != provenance['coatings']:
                raise ValueError('Chân Tap/ống nhánh thay đổi ngoài các đốt đã chia trong batch.')
            matches = [new for new in new_branches
                       if new['tap_port_id'] == old['tap_port_id']
                       and new['owner_uid'] in provenance['descendants']
                       and new['peer_port'][1:] == old['peer_port'][1:]
                       and _coating_types(new['coatings']) == _coating_types(old['coatings'])]
            if len(matches) != 1:
                raise ValueError('Đốt nhánh mới không giữ đúng cổng/vị trí/tiết diện/lớp bọc Tap.')
            old_branches[index] = copy.deepcopy(matches[0])
        raw = _raw(zone)
        axial = ('start_mm', 'end_mm', 'station_mm')
        if (any(raw[k] != actual[k] for k in raw if k not in axial)
                or any(abs(raw[k]-actual[k]) > .01 for k in axial)):
            raise ValueError('Hình học/Type/cổng Tap đã đổi ngoài thay đổi nhánh được batch xác nhận.')
        # Regeneration can perturb an axial station by floating-point noise.
        # Keep the same 0.01 mm bounded geometry, then use its current snapshot.
        zone.update(raw_start_mm=actual['start_mm'], raw_end_mm=actual['end_mm'],
                    start_mm=max(0.0,actual['start_mm']), end_mm=min(item['total_mm'],actual['end_mm']),
                    station_mm=actual['station_mm'])
    item['tap_zones'] = expected
