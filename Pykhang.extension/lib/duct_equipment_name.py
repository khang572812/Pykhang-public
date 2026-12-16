# -*- coding: utf-8 -*-
"""Pure graph, connected-component, ambiguity and decision logic for 10_EQ Name propagation.

No Revit API imports at module level; compatible with CPython 3 and IronPython 2.7.
"""
from __future__ import unicode_literals
import sys

if sys.version_info[0] < 3:
    text_type = unicode
    string_types = (str, unicode)
else:
    text_type = str
    string_types = (str,)

PARAM_NAME = '10_EQ Name'
TX_NAME = '[PYKHANG] Gán tên thiết bị'

DUCT_CATEGORIES = (
    'OST_DuctCurves',
    'OST_DuctFitting',
    'OST_DuctAccessory',
    'OST_FlexDuctCurves',
    'OST_DuctTerminal',
)
EQUIPMENT_CATEGORY = 'OST_MechanicalEquipment'

CONFLICT_MULTI_MARK = 'multi_mark'
CONFLICT_EMPTY_MARK = 'empty_mark_equipment'
CONFLICT_EXISTING_VALUE = 'existing_value'


def clean_mark(value):
    """Normalize a parameter string/Mark to stripped unicode text (empty string if None/blank)."""
    if value is None:
        return ''
    if isinstance(value, string_types):
        if sys.version_info[0] < 3 and isinstance(value, str):
            try:
                return value.decode('utf-8').strip()
            except Exception:
                return text_type(value).strip()
        return value.strip()
    return text_type(value).strip()


def _unique_list(items):
    seen = set()
    result = []
    for item in items or ():
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _build_undirected_adjacency(adjacency):
    graph = {}
    for node, neighbors in (adjacency or {}).items():
        bucket = graph.setdefault(node, set())
        for peer in neighbors or ():
            if peer == node:
                continue
            bucket.add(peer)
            graph.setdefault(peer, set()).add(node)
    return graph


def decide_element(current_value, target_mark):
    """Per-element decision in a non-conflict component: 'write', 'unchanged', or 'conflict'."""
    current = clean_mark(current_value)
    target = clean_mark(target_mark)
    if not current:
        return 'write'
    if current == target:
        return 'unchanged'
    return 'conflict'


def build_components(selected_ids, equipment_marks, adjacency):
    """Build connected duct components reachable from selected equipment with non-empty Marks.

    Mechanical Equipment are boundary nodes: traversal enters from selected equipment connectors
    and never walks through any equipment (selected or not).
    """
    unique_selected = _unique_list(selected_ids)
    marks_map = equipment_marks or {}
    equipment_ids = set(marks_map.keys()) | set(unique_selected)
    marks_by_eq = {}
    for eq_id in equipment_ids:
        marks_by_eq[eq_id] = clean_mark(marks_map.get(eq_id, ''))

    valid_selected = [eq_id for eq_id in unique_selected if marks_by_eq.get(eq_id, '')]
    graph = _build_undirected_adjacency(adjacency)

    visited_duct_nodes = set()
    components = []

    for eq_id in valid_selected:
        for seed in sorted(graph.get(eq_id, ())):
            if seed in equipment_ids or seed in visited_duct_nodes:
                continue
            comp_elements = set([seed])
            visited_duct_nodes.add(seed)
            touched_eq = set()
            queue = [seed]
            while queue:
                curr = queue.pop(0)
                for peer in sorted(graph.get(curr, ())):
                    if peer in equipment_ids:
                        touched_eq.add(peer)
                    elif peer not in comp_elements:
                        comp_elements.add(peer)
                        visited_duct_nodes.add(peer)
                        queue.append(peer)

            touched_eq_list = sorted(touched_eq)
            distinct_marks = sorted(set(marks_by_eq[e] for e in touched_eq_list if marks_by_eq.get(e)))
            empty_eq_ids = sorted(e for e in touched_eq_list if not marks_by_eq.get(e))

            if len(distinct_marks) >= 2:
                conflict_reason = CONFLICT_MULTI_MARK
                target_mark = None
            elif empty_eq_ids:
                conflict_reason = CONFLICT_EMPTY_MARK
                target_mark = None
            else:
                conflict_reason = None
                target_mark = distinct_marks[0] if distinct_marks else marks_by_eq[eq_id]

            components.append({
                'elements': sorted(comp_elements),
                'equipment_ids': touched_eq_list,
                'marks': distinct_marks,
                'empty_equipment_ids': empty_eq_ids,
                'target_mark': target_mark,
                'conflict_reason': conflict_reason,
            })

    return components


def plan_propagation(selected_ids, equipment_marks, adjacency, existing_values=None):
    """Compute write/unchanged/conflict decisions and per-Mark counts for 10_EQ Name propagation."""
    unique_selected = _unique_list(selected_ids)
    marks_map = equipment_marks or {}
    existing = existing_values or {}

    valid_selected_ids = []
    skipped_equipment = []
    counts_by_mark = {}
    mark_order = []

    for eq_id in unique_selected:
        mark = clean_mark(marks_map.get(eq_id, ''))
        if not mark:
            skipped_equipment.append(eq_id)
        else:
            valid_selected_ids.append(eq_id)
            if mark not in counts_by_mark:
                counts_by_mark[mark] = {'written': 0, 'unchanged': 0, 'conflicts': 0}
                mark_order.append(mark)

    components = build_components(unique_selected, marks_map, adjacency)
    writes = {}
    unchanged = {}
    conflicts = []

    for comp in components:
        reason = comp['conflict_reason']
        if reason is not None:
            for elem_id in comp['elements']:
                conflicts.append({
                    'element_id': elem_id,
                    'reason': reason,
                    'marks': list(comp['marks']),
                    'equipment_ids': list(comp['equipment_ids']),
                    'empty_equipment_ids': list(comp['empty_equipment_ids']),
                    'existing_value': clean_mark(existing.get(elem_id, '')),
                    'target_mark': None,
                })
            continue

        mark = comp['target_mark']
        if mark not in counts_by_mark:
            counts_by_mark[mark] = {'written': 0, 'unchanged': 0, 'conflicts': 0}
            mark_order.append(mark)

        for elem_id in comp['elements']:
            current_val = clean_mark(existing.get(elem_id, ''))
            decision = decide_element(current_val, mark)
            if decision == 'write':
                writes[elem_id] = mark
                counts_by_mark[mark]['written'] += 1
            elif decision == 'unchanged':
                unchanged[elem_id] = mark
                counts_by_mark[mark]['unchanged'] += 1
            else:
                counts_by_mark[mark]['conflicts'] += 1
                conflicts.append({
                    'element_id': elem_id,
                    'reason': CONFLICT_EXISTING_VALUE,
                    'marks': list(comp['marks']),
                    'equipment_ids': list(comp['equipment_ids']),
                    'empty_equipment_ids': [],
                    'existing_value': current_val,
                    'target_mark': mark,
                })

    conflicts.sort(key=lambda item: item['element_id'])

    return {
        'selected_ids': unique_selected,
        'valid_selected_ids': valid_selected_ids,
        'skipped_equipment': skipped_equipment,
        'components': components,
        'writes': writes,
        'unchanged': unchanged,
        'conflicts': conflicts,
        'conflict_ids': [item['element_id'] for item in conflicts],
        'counts_by_mark': counts_by_mark,
        'mark_order': mark_order,
    }


def format_summary(plan):
    """Build compact Vietnamese alert text summarizing written/unchanged counts, skips and conflicts."""
    lines = []
    counts_by_mark = plan.get('counts_by_mark') or {}
    mark_order = plan.get('mark_order') or sorted(counts_by_mark.keys())

    for mark in mark_order:
        counts = counts_by_mark[mark]
        if counts.get('conflicts'):
            lines.append('{}: đã gán {}, giữ nguyên {}, xung đột {}.'.format(
                mark, counts['written'], counts['unchanged'], counts['conflicts']))
        else:
            lines.append('{}: đã gán {}, giữ nguyên {}.'.format(
                mark, counts['written'], counts['unchanged']))

    skipped = plan.get('skipped_equipment') or []
    if skipped:
        lines.append('Bỏ qua {} thiết bị có Mark rỗng (ID: {}).'.format(
            len(skipped), ', '.join(text_type(i) for i in skipped)))

    conflicts = plan.get('conflicts') or []
    if conflicts:
        multi_groups = {}
        empty_groups = {}
        existing_groups = {}
        for item in conflicts:
            reason = item.get('reason')
            if reason == CONFLICT_MULTI_MARK:
                key = tuple(item.get('marks') or ())
                multi_groups[key] = multi_groups.get(key, 0) + 1
            elif reason == CONFLICT_EMPTY_MARK:
                key = (tuple(item.get('marks') or ()), tuple(item.get('empty_equipment_ids') or ()))
                empty_groups[key] = empty_groups.get(key, 0) + 1
            elif reason == CONFLICT_EXISTING_VALUE:
                key = (item.get('target_mark') or '', item.get('existing_value') or '')
                existing_groups[key] = existing_groups.get(key, 0) + 1

        for marks, count in sorted(multi_groups.items()):
            lines.append('Xung đột tuyến nối nhiều thiết bị ({}): {} phần tử (không ghi).'.format(
                ', '.join(marks), count))
        for (marks, empty_ids), count in sorted(empty_groups.items()):
            lines.append('Xung đột tuyến chạm thiết bị có Mark rỗng (ID {}) cùng {}: {} phần tử (không ghi).'.format(
                ', '.join(text_type(i) for i in empty_ids), ', '.join(marks), count))
        for (target_mark, existing_val), count in sorted(existing_groups.items()):
            lines.append("Xung đột giá trị {} sẵn có ('{}' != '{}'): {} phần tử (không ghi đè).".format(
                PARAM_NAME, existing_val, target_mark, count))
        lines.append('Đã chọn {} phần tử xung đột trên màn hình.'.format(len(conflicts)))

    if not lines:
        return 'Không có thiết bị hợp lệ để gán tên.'
    return '\n'.join(lines)
