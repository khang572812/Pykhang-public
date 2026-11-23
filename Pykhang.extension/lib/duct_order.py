# -*- coding: utf-8 -*-
"""Pure selected-route traversal and fabrication-part grouping for draft orders."""
from __future__ import unicode_literals
import copy
import math

PART_FIELDS = ('code', 'size', 'length', 'radius', 'angle', 'offset', 'thickness',
               'joint_a', 'joint_b', 'ei', 'notes', 'family_type',
               'geometry_signature', 'fabrication_direction', 'neck_a', 'neck_b')


def dimension(value):
    value = float(value)
    if math.isnan(value) or math.isinf(value) or value <= 0:
        raise ValueError('Kích thước phải là số dương hữu hạn.')
    return round(value, 2)


def display(value):
    return ('%.2f' % value).rstrip('0').rstrip('.')


def traverse(nodes, adjacency, starts=None):
    """Number within selected connected components; flag arbitrary equal-size roots."""
    starts = starts or []
    unseen = set(nodes)
    result, issues, parents, route_of, known = [], [], {}, {}, {}
    route = 0
    while unseen:
        seed = min(unseen, key=lambda key: int(key))
        component, todo = set(), [seed]
        while todo:
            key = todo.pop()
            if key in component:
                continue
            component.add(key)
            todo.extend(n for n in adjacency.get(key, []) if n in nodes and n not in component)
        unseen -= component
        route += 1
        terminals = [k for k in component if len(set(adjacency.get(k, [])) & component) <= 1]
        candidates = terminals or list(component)
        chosen = [k for k in starts if k in component]
        largest = max(nodes[k]['area'] for k in candidates)
        roots = [k for k in candidates if abs(nodes[k]['area']-largest) < .01]
        explicit = bool(chosen)
        root = chosen[0] if explicit else min(roots, key=lambda key: int(key))
        directed = explicit or (len(roots) == 1 and len(component) > 1)
        if not directed:
            issues.append(dict(id=root, message='Tuyến {} chưa xác định duy nhất chiều lớn → nhỏ; thứ tự là tạm.'.format(route)))
        edge_count = sum(len(set(adjacency.get(k, [])) & component) for k in component)//2
        if edge_count >= len(component):
            directed = False
            issues.append(dict(id=root, message='Tuyến {} có vòng kín; cần kiểm tra hướng.'.format(route)))
        todo, visited = [(root, None)], set()
        while todo:
            key, parent = todo.pop()
            if key in visited:
                continue
            visited.add(key)
            result.append(key)
            parents[key], route_of[key] = parent, route
            known[key] = directed and known.get(parent, True)
            children = sorted(set(adjacency.get(key, [])) & component - visited,
                              key=lambda k: (-nodes[k]['area'], int(k)))
            if parent is not None and nodes[key]['area'] > nodes[parent]['area'] + .01:
                known[key] = False
                issues.append(dict(id=key, message='Tiết diện tăng theo hướng truy tuyến; cần kiểm tra chiều gió.'))
            todo.extend((child, key) for child in reversed(children))
    return result, parents, route_of, known, issues


def group_parts(parts):
    """First occurrence owns the number; compare exact emitted fabrication dimensions."""
    index, groups = {}, []
    for part in parts:
        key = tuple(part.get(field, '') for field in PART_FIELDS)
        if key not in index:
            row = copy.deepcopy(part)
            row.update(number=len(groups)+1, quantity=0, ids=[], routes=[])
            index[key] = row
            groups.append(row)
        row = index[key]
        if part.get('status') and part['status'] not in row['status']:
            row['status'] += '; ' + part['status']
        if part['id'] not in row['ids']:
            row['quantity'] += 1
            row['ids'].append(part['id'])
        if part['route'] not in row['routes']:
            row['routes'].append(part['route'])
    return groups


def report_sheets(groups, issues, model, selected_count):
    # Reuse the same typed/cached-formula OpenXML writer as QuickTakeoff.
    from quick_takeoff import ExcelFormula as F
    detail = [['STT', 'Số lượng', 'TYPE', 'SIZE', 'L/R (mm)', 'THK (mm)', 'Bích A', 'Bích B',
               'EI', 'Ghi chú chế tạo', 'Tuyến', 'ElementId', 'Family / Type', 'Trạng thái', 'Góc (độ)']]
    header = ['STT', 'Mã chi tiết', 'Sản phẩm / Kích thước', 'Chiều dài / Bán kính', 'Nhãn hiệu',
              'Đơn vị', 'KL đã cấp', 'KL đợt này', 'Tôn (mm)', 'Đầu A', 'Đầu B', 'EI', 'Ghi chú']
    order = [['PHIẾU ĐẶT HÀNG CHẾ TẠO — BẢN THỬ'],
             ['Công trình:', '', '', 'Mã đơn:', ''], ['Hợp đồng:', '', '', 'Ngày đặt:', ''],
             ['Hạng mục / tuyến:', '', '', 'Ngày giao:', ''], ['Xưởng:', '', '', 'Người lập:', ''],
             ['Phạm vi:', '{} phần tử được chọn trong Revit'.format(selected_count)],
             ['Model:', model], ['Điền thông tin đầu đơn và duyệt sheet Kiểm tra trước khi sử dụng.'], [], header]
    for i, group in enumerate(groups, 2):
        value = 'R'+display(group['radius']) if group.get('radius') else group.get('length', '')
        detail.append([group['number'], group['quantity'], group['code'], group['size'], value,
                       group['thickness'], group['joint_a'], group['joint_b'], group['ei'], group['notes'],
                       ', '.join(str(v) for v in group['routes']), ', '.join(group['ids']), group['family_type'],
                       group['status'], group.get('angle', '')])
        # Formula cells contain cached numeric values; text is written as literal inline strings.
        order.append([F("'Detail'!A{}".format(i), group['number']),
                      '-'.join(v for v in (group['ei'], group['code'], str(group['number'])) if v),
                      group['size'], value, '', 'Cái', '',
                      F("'Detail'!B{}".format(i), group['quantity']),
                      F("'Detail'!F{}".format(i), group['thickness']),
                      group['joint_a'], group['joint_b'], group['ei'], '; '.join(v for v in (group['notes'],group['status']) if v)])
    total = sum(g['quantity'] for g in groups)
    order.append(['TỔNG', '', '', '', '', '', '', F('SUM(H11:H{})'.format(10+len(groups)), total) if groups else 0])
    checks = [['ElementId', 'Nội dung cần kiểm tra']]
    checks.extend([[issue.get('id', ''), issue['message']] for issue in issues])
    if not issues:
        checks.append(['', 'Không có cảnh báo trong phạm vi kiểm tra của bản thử.'])
    notes = [['Thông tin', 'Nội dung'], ['Model', model], ['Phạm vi', 'Chỉ phần tử đã chọn; không tự mở rộng cả hệ.'],
             ['Thứ tự', 'Truy theo kết nối; ưu tiên đầu tuyến lớn → nhỏ. Hướng không duy nhất được đánh dấu thứ tự tạm.'],
             ['Gom dòng', 'Cùng hình học, chiều dài/bán kính, tôn, đầu nối, EI, Family/Type và ghi chú dùng cùng STT.'],
             ['Nguồn tôn', 'MEP Config, gồm ma trận dự án nếu đã lưu.'],
             ['Độ chính xác', 'Kích thước hiển thị mm, làm tròn 0.01 mm; ID giữ dạng text.'],
             ['Phạm vi bản đầu', 'Ống thẳng chữ nhật, co có bán kính trong rõ ràng, giảm đồng tâm. Các loại khác ghi ở Kiểm tra.'],
             ['Loại trừ', 'Cửa thăm, ống quần, rẽ nhánh chữ nhật; cách âm/cách nhiệt trong và H-xx phát triển sau.'],
             ['Bản thử', 'Không cập nhật model, không gán mã quạt, chưa có lịch sử chống đặt trùng.']]
    return [('DHCT', order), ('Detail', detail), ('Kiểm tra', checks), ('Ghi chú', notes)]
