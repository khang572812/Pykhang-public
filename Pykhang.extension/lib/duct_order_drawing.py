# -*- coding: utf-8 -*-
"""Pure rules for the duct order drawing (no Revit imports; CPython-testable).

The Revit adapter in DuctOrderDrawing.pushbutton reads geometry through the same
collector that feeds the Excel order, then calls these helpers for validation,
annotation text, scope resolution, layout checks, verified 2D detail generation,
measured bounding checks, paper-scale label placement, and overlap prevention (R9).
"""
from __future__ import unicode_literals
import math
import re

SCALES = (20, 25, 50, 75, 100, 150, 200)
AUTO_SCALE_LABEL = 'Tự động'
# Landscape paper in mm; sheet size is taken from the chosen title block, these
# are the usable print areas used for the fit check.
PAPER_MM = {'A1': (841.0, 594.0), 'A2': (594.0, 420.0), 'A3': (420.0, 297.0)}
MARGIN_MM = 40.0
FACE_TOLERANCE_MM = 0.5
DETAIL_CODES = ('CNC', 'CNG', 'CNL', 'CNVT')
# Reducers and rect-to-round transitions get two projections (plan + side) with dimensions.
TRANSITION_VIEW_CODES = ('CNG', 'CNVT')
TRANSITION_CAPTIONS = ('HÌNH CHIẾU BẰNG', 'HÌNH CHIẾU CẠNH')
DETAIL_SCALES = (20, 25, 30, 40, 50, 75, 100)
SEQUENCE_TAG_TEXT_MM = 2.0
# Plan STT is a real Revit tag reading a tool-owned shared parameter (Phase 2 decision 4).
STT_PARAM_NAME = '10_STT'
STT_PARAM_GUID = '74ae712e-4d92-5c14-86e2-3becdd010d1a'
STT_TAG_FAMILY = 'PK_Duct STT Tag'
STT_CATEGORIES = ('OST_DuctCurves', 'OST_DuctFitting')
REQUIRED_FIELDS = (
    ('order_code', 'Mã đơn'),
    ('route', 'Tên tuyến'),
    ('requester', 'Người đặt'),
    ('source_plan', 'Mặt bằng nguồn'),
)
DRAWING_FIELDS = tuple(field for field in REQUIRED_FIELDS if field[0] != 'requester')


def normalize_inputs(raw):
    """Validate compact drawing inputs while retaining the legacy complete form contract."""
    values = {}
    missing = []
    legacy_form = any(key in raw for key in ('requester', 'level', 'ffl_mm'))
    for key, label in (REQUIRED_FIELDS if legacy_form else DRAWING_FIELDS):
        value = (raw.get(key) or '').strip()
        if not value:
            missing.append(label)
        values[key] = value
    if missing:
        raise ValueError('Thiếu thông tin đầu đơn: ' + ', '.join(missing) + '.')
    scale_text = str(raw.get('scale') or '').strip()
    if scale_text.lower() in ('auto', AUTO_SCALE_LABEL.lower(), ''):
        scale = None  # chosen in build from the title block and route extent
    else:
        try:
            scale = int(scale_text)
        except (TypeError, ValueError):
            raise ValueError('Tỷ lệ in phải là một trong {}.'.format(', '.join('1:%d' % s for s in SCALES)))
    if scale is not None and scale not in SCALES:
        raise ValueError('Tỷ lệ in phải là một trong {}.'.format(', '.join('1:%d' % s for s in SCALES)))
    values.update(scale=scale, titleblock=(raw.get('titleblock') or '').strip(),
                  paper=(raw.get('paper') or 'A1'))
    if not legacy_form:
        # FFL = level of the source plan + this finish offset (Khang, 2026-11-18).
        offset_text = str(raw.get('ffl_offset_mm') or '0').strip().replace(',', '.')
        try:
            offset = float(offset_text)
        except (TypeError, ValueError):
            raise ValueError('Độ lệch FFL so với Level phải là số mm.')
        if math.isnan(offset) or math.isinf(offset):
            raise ValueError('Độ lệch FFL so với Level phải là số mm.')
        values['ffl_offset_mm'] = round(offset, 2)
    if legacy_form:
        try:
            ffl = float(str(raw.get('ffl_mm')).replace(',', '.'))
        except (TypeError, ValueError):
            raise ValueError('Mốc FFL phải là số mm hữu hạn.')
        if math.isnan(ffl) or math.isinf(ffl):
            raise ValueError('Mốc FFL phải là số mm hữu hạn.')
        values.update(ffl_mm=round(ffl, 2), level=(raw.get('level') or '').strip())
        if not values['level']:
            raise ValueError('Thiếu mặt bằng/level để tính BOD so với FFL.')
    if values['paper'] not in PAPER_MM:
        raise ValueError('Khổ giấy không được hỗ trợ: ' + values['paper'])
    if not values['titleblock']:
        raise ValueError('Thiếu title block của dự án.')
    return values


def sheet_number(order_code):
    """Sheet number derived from user-entered order/sheet code with validation (R9).

    Sanitizes forbidden characters and preserves the exact user code without inflating
    it with redundant prefixes, preventing title-block text overflow.
    """
    base = re.sub(r'[^A-Za-z0-9._-]+', '-', str(order_code or '')).strip('-')
    if not base:
        raise ValueError('Mã đơn không tạo được số sheet hợp lệ.')
    if len(base) > 25:
        raise ValueError('Số sheet quá dài (tối đa 25 ký tự): {}.'.format(base))
    return base


def sheet_title(route, max_len=40):
    """Compact sheet title that fits standard title blocks without overflowing (R9)."""
    prefix = 'Đặt hàng - '
    avail = max(10, max_len - len(prefix))
    r = (route or '').strip()
    if len(r) > avail:
        r = r[:avail].rstrip()
    return prefix + r


def check_unique_sheet_number(number, existing_numbers):
    """Block before writing; comparison is case-insensitive like Revit sheet numbers."""
    taken = set(n.upper() for n in existing_numbers)
    if number.upper() in taken:
        raise ValueError('Số sheet {} đã tồn tại. Đổi mã đơn hoặc xóa sheet cũ trước khi tạo.'.format(number))


def detail_sheet_numbers(main_number, page_count):
    """Create bounded, deterministic suffixes for fitting-detail sheets."""
    if page_count < 0:
        raise ValueError('Số trang chi tiết không được âm.')
    width = max(2, len(str(page_count)))
    result = []
    for page in range(1, page_count + 1):
        suffix = '-D{:0{width}d}'.format(page, width=width)
        prefix = str(main_number)[:25 - len(suffix)]
        if not prefix:
            raise ValueError('Không tạo được số sheet chi tiết trong giới hạn 25 ký tự.')
        result.append(prefix + suffix)
    return result


def face_length_check(record_mm, measured_mm, tolerance=FACE_TOLERANCE_MM):
    """Compare a recorded face-to-face length with the measured connector distance.

    Returns None when they agree, otherwise a message that blocks release.
    """
    if record_mm is None:
        return None
    if abs(float(record_mm) - float(measured_mm)) > tolerance:
        return 'Chiều dài mặt–mặt ghi {} mm khác đo {} mm; chưa phát hành mã, cần duyệt lại đốt.'.format(
            _mm(record_mm), _mm(measured_mm))
    return None


def scope_gate(groups, issues, record_problems):
    """Decide before writing. Returns (blocked, confirm_lines).

    blocked: a recorded physical duct is invalid, or nothing is eligible — never write.
    confirm_lines: pending/out-of-scope items the user must explicitly accept before writing.
    record_problems: messages from the adapter's check of every selected recorded duct,
    so an invalid piece is caught even when the exporter dropped it from groups.
    """
    if record_problems:
        return True, list(record_problems)
    if not groups:
        return True, ['Không có cấu kiện đủ dữ liệu để đưa vào bản vẽ (tất cả đang chờ hoặc ngoài phạm vi).']
    confirm = []
    pending = [i for i in issues if i.get('pending') and i.get('data')]
    if pending:
        confirm.append('Còn {} đối tượng chờ bổ sung; các đối tượng này không có mã trên bản vẽ.'.format(len(pending)))
    return False, confirm


def resolve_approved_scope(elements, groups):
    """R3: Separate selected elements into approved fabrication items and pending/excluded items.

    Only elements whose integer Id is in one of the approved groups are in the approved scope.
    """
    approved_ids = set()
    for g in groups:
        for member_id in g.get('ids', []):
            try:
                approved_ids.add(int(member_id))
            except (ValueError, TypeError):
                pass

    approved, pending = [], []
    for element in elements:
        eid = None
        if hasattr(element, 'Id'):
            eid = getattr(element.Id, 'Value', None) or getattr(element.Id, 'IntegerValue', None)
        elif isinstance(element, dict):
            eid = element.get('id') or element.get('Id')
        elif hasattr(element, 'id'):
            eid = getattr(element, 'id')

        try:
            eid_int = int(eid) if eid is not None else None
        except (ValueError, TypeError):
            eid_int = None

        if eid_int in approved_ids:
            approved.append(element)
        else:
            pending.append(element)
    return approved, pending


def virtual_block_message(host_ids):
    """Virtual Tap hosts cannot be flattened into physical pieces; list them for the user."""
    if not host_ids:
        return None
    return ('Phạm vi có {} host Tap chia ảo (không phải đốt vật lý): {}. '
            'Bản vẽ đặt hàng bị chặn; bỏ các host này khỏi lựa chọn hoặc xử lý riêng.').format(
            len(host_ids), ', '.join(str(i) for i in host_ids))


def bod_mm(bottom_z_mm, ffl_mm):
    """Bottom of duct relative to finished floor level, signed mm, one decimal."""
    return round(float(bottom_z_mm) - float(ffl_mm), 1)


def bod_text(bottom_z_mm, ffl_mm):
    value = bod_mm(bottom_z_mm, ffl_mm)
    sign = '+' if value > 0 else ''
    return 'BOD {}{} mm so với FFL'.format(sign, _mm(value))


def bod_short(bottom0_mm, bottom1_mm, ffl_mm, slope_tol_mm=1.0):
    """Plan BOD label: 'BOD=FFL+2850'; a sloped duct shows both ends 'BOD=FFL+2850/+2800'."""
    def signed(value):
        value = int(round(float(value) - float(ffl_mm)))
        return ('+' if value >= 0 else '-') + str(abs(value))
    first = signed(bottom0_mm)
    if abs(float(bottom0_mm) - float(bottom1_mm)) <= slope_tol_mm:
        return 'BOD=FFL' + first
    return 'BOD=FFL{}/{}'.format(first, signed(bottom1_mm))


def plan_run_notes(members, ffl_mm, gap_mm=300.0, line_tol_mm=5.0):
    """Size/system/BOD notes per straight run and a length note per duct piece.

    members: dict(id, p0, p1, size, length, system, bottom0, bottom1), points in plan mm.
    One run = pieces on the same axis line, same size/system/BOD, with gaps between
    consecutive pieces up to gap_mm (unions and joints). Returns
    dict(pieces=[dict(id, text)], runs=[dict(ids, text, p0, p1)]); runs keep input order.
    """
    infos, pieces = [], []
    for member in members:
        order_length = member.get('length', '')
        if isinstance(order_length, (int, float)):
            order_length = _mm(order_length)
        if str(order_length).strip():
            pieces.append(dict(id=str(member['id']), text='L=' + str(order_length).strip()))
        x0, y0 = float(member['p0'][0]), float(member['p0'][1])
        x1, y1 = float(member['p1'][0]), float(member['p1'][1])
        length = math.hypot(x1 - x0, y1 - y0)
        if length < 1e-6:
            continue  # vertical duct: length note only, no run in plan
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        parts = [part for part in (member.get('system', ''), member.get('size', '')) if part]
        parts.append(bod_short(member['bottom0'], member['bottom1'], ffl_mm))
        infos.append(dict(id=str(member['id']), p0=(x0, y0), p1=(x1, y1), axis=(ux, uy),
                          text=' '.join(parts)))

    def same_line(a, b):
        if abs(a['axis'][0] * b['axis'][0] + a['axis'][1] * b['axis'][1]) < 0.999:
            return False
        ux, uy = a['axis']
        for point in (b['p0'], b['p1']):
            dx, dy = point[0] - a['p0'][0], point[1] - a['p0'][1]
            if abs(dx * uy - dy * ux) > line_tol_mm:
                return False
        return True

    runs = []
    remaining = list(infos)
    while remaining:
        seed = remaining.pop(0)
        ux, uy = seed['axis']
        ox, oy = seed['p0']

        def span(info):
            ts = [(p[0] - ox) * ux + (p[1] - oy) * uy for p in (info['p0'], info['p1'])]
            return min(ts), max(ts)
        line = [seed] + [info for info in remaining
                         if info['text'] == seed['text'] and same_line(seed, info)]
        line.sort(key=lambda info: span(info)[0])
        # Split the line where consecutive pieces are further apart than gap_mm.
        chains, current, reach = [], [], None
        for info in line:
            lo, hi = span(info)
            if current and lo - reach > gap_mm:
                chains.append(current)
                current = []
            current.append(info)
            reach = hi if reach is None or not current[:-1] else max(reach, hi)
        chains.append(current)
        for chain in chains:
            if seed not in chain:
                continue  # other chains on this line are found from their own seed
            lo = min(span(info)[0] for info in chain)
            hi = max(span(info)[1] for info in chain)
            runs.append(dict(ids=[info['id'] for info in chain], text=seed['text'],
                             p0=(ox + ux * lo, oy + uy * lo), p1=(ox + ux * hi, oy + uy * hi)))
            for info in chain:
                if info in remaining:
                    remaining.remove(info)
    return dict(pieces=pieces, runs=runs)


def scale_fit(extent_mm, scale, paper, margin_mm=MARGIN_MM):
    """extent_mm is (width, height) of the model crop in mm. Returns (fits, paper_w, paper_h)."""
    paper_w, paper_h = PAPER_MM[paper]
    usable_w, usable_h = paper_w - 2 * margin_mm, paper_h - 2 * margin_mm
    need_w, need_h = extent_mm[0] / float(scale), extent_mm[1] / float(scale)
    return need_w <= usable_w and need_h <= usable_h, round(need_w, 1), round(need_h, 1)


def fit_message(extent_mm, scale, paper, clearance_mm=0.0):
    clearance = 2.0 * float(clearance_mm) * float(scale)
    crop_extent = (float(extent_mm[0]) + clearance, float(extent_mm[1]) + clearance)
    fits, need_w, need_h = scale_fit(crop_extent, scale, paper)
    if fits:
        return None
    return ('Tuyến không vừa khổ {} ở tỷ lệ 1:{} (cần khoảng {} × {} mm giấy). '
            'Chọn tỷ lệ nhỏ hơn, khổ lớn hơn hoặc chia phạm vi thành nhiều sheet.').format(paper, scale, need_w, need_h)


def detail_candidates(groups):
    """Only supported rectangular elbows and transitions get separate details.

    A concentric reducer (CNG without an eccentric signature) only carries a note in the order.
    """
    return [g for g in groups if g.get('code') in DETAIL_CODES and g.get('size')
            and not (g.get('code') == 'CNG' and not is_eccentric_reducer(g))]


def is_eccentric_reducer(group):
    return str(group.get('geometry_signature') or '').startswith('cng-ecc')


def source_plan_problem(view_type, is_template, is_sheet):
    """A source must be a real, non-template plan view; sheets and templates cannot be used."""
    if is_sheet:
        return 'Mặt bằng nguồn không được là Sheet; chọn View mặt bằng.'
    if is_template:
        return 'Mặt bằng nguồn là View Template; chọn View mặt bằng thực.'
    if view_type not in ('FloorPlan', 'EngineeringPlan', 'CeilingPlan'):
        return 'Mặt bằng nguồn phải là View mặt bằng (Floor/Engineering/Ceiling Plan), không phải {}.'.format(view_type)
    return None


def extract_transition_dims(group):
    """R5: Extract (w1, h1, w2, h2, length, offset) from group and size without invented defaults.

    Returns tuple of 6 floats or None if any required dimension is missing or invalid.
    For CNL: strictly requires verified horizontal orientation; does not assume or guess.
    """
    try:
        w1 = float(group.get('width'))
        h1 = float(group.get('height'))
    except (ValueError, TypeError):
        return None
    if w1 <= 0 or h1 <= 0:
        return None

    try:
        length = float(group.get('length'))
    except (ValueError, TypeError):
        return None
    if length <= 0:
        return None

    code = group.get('code')
    w2, h2 = None, None
    if group.get('width2') is not None and group.get('height2') is not None:
        try:
            w2 = float(group.get('width2'))
            h2 = float(group.get('height2'))
        except (ValueError, TypeError):
            pass

    if (w2 is None or h2 is None) and group.get('size'):
        m = re.match(r'^\s*[\d.]+\s*x\s*[\d.]+\s*/\s*([\d.]+)\s*x\s*([\d.]+)\s*$', str(group['size']))
        if m:
            try:
                w2 = float(m.group(1))
                h2 = float(m.group(2))
            except (ValueError, TypeError):
                pass

    if code == 'CNL':
        if w2 is None:
            w2 = w1
        if h2 is None:
            h2 = h1
        # R5: A scalar CNL offset is NOT sufficient to assume positive width-axis offset.
        # Do not guess CNL orientation. Require verified horizontal fabrication direction.
        direction = group.get('fabrication_direction') or group.get('offset_direction') or group.get('direction')
        sig = str(group.get('geometry_signature') or '')
        notes = str(group.get('notes') or '').lower()
        if not direction or 'chưa rõ hướng' in sig.lower() or 'chưa rõ hướng' in notes:
            return None
        side, rise = None, None
        if isinstance(direction, (tuple, list)) and len(direction) == 2:
            try:
                side, rise = float(direction[0]), float(direction[1])
            except (ValueError, TypeError):
                return None
        else:
            parts = str(direction).split('/')
            if len(parts) == 2:
                try:
                    side, rise = float(parts[0]), float(parts[1])
                except (ValueError, TypeError):
                    return None
        if side is None or rise is None:
            return None
        # Vertical offset (rise != 0) or compound (both != 0) cannot be drawn as width-axis plan 2D offset
        if abs(rise) > 0.1 or abs(side) < 0.1:
            return None
        offset = side
    elif code == 'CNG':
        if w2 is None or h2 is None or w2 <= 0 or h2 <= 0:
            return None
        try:
            offset = float(group.get('offset') or 0.0)
        except (ValueError, TypeError):
            return None
    else:
        return None

    if w2 <= 0 or h2 <= 0:
        return None
    return w1, h1, w2, h2, length, offset


def fitting_detail_ok(group, geometry=None):
    """R5: Supported fittings get a detail only from verified geometry: rectangular, all dims present.

    Rejects missing dimensions, incomplete collector data, mitered elbows, and unverified CNL orientation
    without invented values. Returns (ok, reason).
    """
    code = group.get('code')
    if code not in DETAIL_CODES:
        return False, 'Không phải loại có chi tiết riêng.'

    try:
        w1 = float(group.get('width'))
        h1 = float(group.get('height'))
        if w1 <= 0 or h1 <= 0:
            return False, 'Kích thước tiết diện width/height phải là số dương.'
    except (ValueError, TypeError):
        return False, 'Thiếu kích thước width/height trong dữ liệu đã xác minh.'

    if code == 'CNC':
        # Mitered elbows have no inner radius; must not become radius elbows (R5)
        sig = str(group.get('geometry_signature') or '')
        notes = str(group.get('notes') or '').lower()
        is_mitered = sig.startswith('mitered') or 'mitered' in notes or 'co vuông' in notes or not group.get('radius')
        if is_mitered:
            return False, 'Co vuông (mitered) chưa có chi tiết hình học xưởng đã xác minh.'
        try:
            r = float(group.get('radius'))
            if r <= 0:
                return False, 'Bán kính co phải là số dương.'
        except (ValueError, TypeError):
            return False, 'Thiếu bán kính co đã xác minh.'
        try:
            ang = float(group.get('angle') or 90.0)
            if ang <= 0 or ang >= 180:
                return False, 'Góc co phải nằm trong khoảng (0, 180).'
        except (ValueError, TypeError):
            return False, 'Góc co không hợp lệ.'
        if geometry is False:
            return False, 'Thiếu hình học co đã xác minh.'
        return True, ''

    if code in TRANSITION_VIEW_CODES and group.get('views') is not None:
        if transition_views_valid(group):
            return True, ''
        return False, 'Thiếu kích thước hai hình chiếu của côn (đầu vào/ra, chiều dài, độ lệch).'
    if code == 'CNVT':
        return False, 'Vuông tròn chưa có dữ liệu hai hình chiếu.'

    if code in ('CNG', 'CNL'):
        if code == 'CNL':
            direction = group.get('fabrication_direction') or group.get('offset_direction') or group.get('direction')
            sig = str(group.get('geometry_signature') or '')
            notes = str(group.get('notes') or '').lower()
            if not direction or 'chưa rõ hướng' in sig.lower() or 'chưa rõ hướng' in notes:
                return False, 'Lượn CNL chưa xác minh hướng lệch (fabrication_direction); không tự suy đoán hướng.'
            try:
                parts = str(direction).split('/') if not isinstance(direction, (tuple, list)) else direction
                side, rise = float(parts[0]), float(parts[1])
                if abs(rise) > 0.1 and abs(side) > 0.1:
                    return False, 'Lượn CNL lệch xiên cả hai phương ({}); chưa hỗ trợ chi tiết 2D phẳng.'.format(direction)
                if abs(rise) > 0.1:
                    return False, 'Lượn CNL lệch đứng theo cao độ ({}); chưa hỗ trợ chi tiết 2D trên mặt bằng.'.format(direction)
                if abs(side) < 0.1:
                    return False, 'Lượn CNL có độ lệch ngang quá nhỏ hoặc không xác định ({}); cần kiểm tra xưởng.'.format(direction)
            except Exception:
                return False, 'Hướng lệch lượn CNL không hợp lệ ({}).'.format(direction)

        if code == 'CNG' and str(group.get('geometry_signature') or '').startswith('cng-ecc'):
            return False, 'Côn giảm lệch tâm: chưa có sơ đồ 2D, dùng hình family thật.'
        dims = extract_transition_dims(group)
        if dims is None:
            return False, 'Thiếu kích thước đầu ra (width2/height2), chiều dài hoặc độ lệch của giảm/lượn.'
        if geometry is False:
            return False, 'Thiếu hình học giảm/lượn đã xác minh.'
        return True, ''

    return False, 'Loại phụ kiện không hỗ trợ chi tiết.'


def fitting_detail_2d_geometry(group, cell_mm=None):
    """R5: Generate 2D schematic detail curve coordinates (in mm) for supported rectangular fittings.

    Never invents missing dimensions, does not clamp small radii, and does not guess CNL orientation.
    Returns None if incomplete.
    Returns dict with 'kind' and list of curve primitives:
    - lines: (x1, y1, x2, y2)
    - arcs: (center_x, center_y, radius, start_angle_rad, end_angle_rad)
    """
    ok, _ = fitting_detail_ok(group)
    if not ok:
        return None

    code = group.get('code')
    if code in TRANSITION_VIEW_CODES and group.get('views') is not None:
        return transition_detail(group, cell_mm) if cell_mm else transition_two_views(group)
    if code == 'CNC':
        w1 = float(group['width'])
        h1 = float(group['height'])
        r_inner = float(group['radius'])  # Keep actual small radius; do not clamp to 50!
        ang = float(group.get('angle') or 90.0)
        ang_rad = math.radians(ang)
        r_outer = r_inner + w1
        return {
            'kind': 'CNC',
            'code': code,
            'w1': w1,
            'h1': h1,
            'radius': r_inner,
            'angle': ang,
            'lines': [
                (r_inner, 0.0, r_outer, 0.0),
                (r_inner * math.cos(ang_rad), r_inner * math.sin(ang_rad),
                 r_outer * math.cos(ang_rad), r_outer * math.sin(ang_rad))
            ],
            'arcs': [
                (0.0, 0.0, r_inner, 0.0, ang_rad),
                (0.0, 0.0, r_outer, 0.0, ang_rad)
            ]
        }
    elif code in ('CNG', 'CNL'):
        dims = extract_transition_dims(group)
        if dims is None:
            return None
        w1, h1, w2, h2, length, offset = dims
        # 4 corners in 2D plan view:
        # Inlet centered at y=0, x=0 -> (-w1/2 to +w1/2)
        # Outlet centered at y=offset, x=length -> (offset - w2/2 to offset + w2/2)
        # offset can be positive (right) or negative (left), preserving verified direction (R5)
        p1 = (0.0, -w1 / 2.0)
        p2 = (length, -w2 / 2.0 + offset)
        p3 = (length, w2 / 2.0 + offset)
        p4 = (0.0, w1 / 2.0)
        return {
            'kind': code,
            'code': code,
            'w1': w1,
            'h1': h1,
            'w2': w2,
            'h2': h2,
            'length': length,
            'offset': offset,
            'lines': [
                (p1[0], p1[1], p2[0], p2[1]),
                (p2[0], p2[1], p3[0], p3[1]),
                (p3[0], p3[1], p4[0], p4[1]),
                (p4[0], p4[1], p1[0], p1[1])
            ],
            'arcs': []
        }
    return None


def plan_area_mm(sheet_w_mm, sheet_h_mm):
    """Usable paper area for the main plan on a sheet measured from its title block."""
    return sheet_w_mm - 2 * MARGIN_MM, sheet_h_mm - 2 * MARGIN_MM


def choose_plan_scale(model_w_mm, model_h_mm, area_mm, clearance_mm, scales=SCALES):
    """Largest drawing (smallest 1:n) whose crop, model extent / n plus paper clearance on
    each side, fits the usable area. Raises when even the smallest drawing does not fit."""
    avail_w, avail_h = area_mm
    for scale in sorted(scales):
        need_w = float(model_w_mm) / scale + 2.0 * clearance_mm
        need_h = float(model_h_mm) / scale + 2.0 * clearance_mm
        if need_w <= avail_w and need_h <= avail_h:
            return scale
    largest = max(scales)
    raise ValueError('Tuyến {:.0f} × {:.0f} mm không vừa title block ({:.0f} × {:.0f} mm) kể cả ở 1:{}. '
                     'Chọn title block khổ lớn hơn hoặc chia tuyến.'.format(
                         model_w_mm, model_h_mm, avail_w, avail_h, largest))


def crop_box_in_view_frame(points_2d, clearance_mm):
    """R2/R6: Compute (min_x, min_y, max_x, max_y) in the view's 2D coordinate frame including clearance.

    points_2d must contain all projected bounding corners and connector vertices in the view frame.
    """
    if not points_2d:
        raise ValueError('Không có toạ độ hình học để tính crop box trong hệ toạ độ view.')
    xs = [p[0] for p in points_2d]
    ys = [p[1] for p in points_2d]
    return min(xs) - clearance_mm, min(ys) - clearance_mm, max(xs) + clearance_mm, max(ys) + clearance_mm


def boxes_overlap(b1, b2):
    """R6: True if bounding box (min_x, min_y, max_x, max_y) b1 overlaps b2."""
    return not (b1[2] <= b2[0] or b1[0] >= b2[2] or b1[3] <= b2[1] or b1[1] >= b2[3])


def box_within(box, container, tolerance=0.0):
    """R6: True if bounding box (min_x, min_y, max_x, max_y) is contained within container with tolerance."""
    return (box[0] >= container[0] - tolerance and
            box[1] >= container[1] - tolerance and
            box[2] <= container[2] + tolerance and
            box[3] <= container[3] + tolerance)


def verify_layout_fit(plan_box, detail_boxes, summary_box, sheet_box, tolerance=0.5):
    """R6: Verify that plan, details, and summary fit within sheet and do not overlap."""
    if not box_within(plan_box, sheet_box, tolerance):
        raise ValueError('Mặt bằng chính vượt ra ngoài giới hạn sheet.')
    for idx, d_box in enumerate(detail_boxes):
        if not box_within(d_box, sheet_box, tolerance):
            raise ValueError('Chi tiết {} vượt ra ngoài giới hạn sheet.'.format(idx + 1))
        if boxes_overlap(plan_box, d_box):
            raise ValueError('Mặt bằng chính chồng lấn chi tiết {}.'.format(idx + 1))
    if summary_box is not None:
        if not box_within(summary_box, sheet_box, tolerance):
            raise ValueError('Bảng tổng hợp vượt ra ngoài giới hạn sheet.')
        if boxes_overlap(plan_box, summary_box):
            raise ValueError('Bảng tổng hợp chồng lấn mặt bằng chính.')
    return True


def calculate_viewport_layout(sheet_w_mm, sheet_h_mm, origin_x_mm=0.0, origin_y_mm=0.0, detail_count=0,
                              plan_w_mm=None, plan_h_mm=None, paper='A1'):
    """R6: Calculate measured paper placements with actual bounds and overlap checks.

    Places plan/detail viewports and validates their fit within the usable sheet area.
    Enforces that all items have strictly positive coordinates inside sheet margins, and fails clearly
    when content will not fit.
    """
    margin = MARGIN_MM
    usable_min_x = origin_x_mm + margin
    usable_max_x = origin_x_mm + sheet_w_mm - margin
    usable_min_y = origin_y_mm + margin
    usable_max_y = origin_y_mm + sheet_h_mm - margin
    usable_w = usable_max_x - usable_min_x
    usable_h = usable_max_y - usable_min_y

    if usable_w <= 100.0 or usable_h <= 100.0:
        raise ValueError('Khổ giấy {} quá nhỏ cho bản vẽ đặt hàng.'.format(paper))

    det_w = 90.0
    det_h = 70.0
    gap_x = 15.0
    gap_y = 15.0

    detail_centers = []
    detail_boxes = []

    if detail_count > 0:
        max_per_col = max(1, int((usable_h + gap_y) / (det_h + gap_y)))
        cols_needed = int(math.ceil(detail_count / float(max_per_col)))
        total_det_w = cols_needed * det_w + (cols_needed - 1) * gap_x

        if total_det_w > usable_w * 0.65:
            raise ValueError(
                'Số lượng chi tiết ({}) quá lớn, không đủ chỗ bố trí trên khổ {}. '
                'Chọn khổ lớn hơn hoặc chia bớt chi tiết.'.format(detail_count, paper)
            )

        for i in range(detail_count):
            col_idx = i // max_per_col
            row_idx = i % max_per_col
            cx = usable_max_x - det_w / 2.0 - col_idx * (det_w + gap_x)
            cy = usable_max_y - det_h / 2.0 - row_idx * (det_h + gap_y)
            box = (cx - det_w / 2.0, cy - det_h / 2.0, cx + det_w / 2.0, cy + det_h / 2.0)

            if box[1] < usable_min_y or box[3] > usable_max_y or box[0] < usable_min_x:
                raise ValueError(
                    'Chi tiết {} vượt ra ngoài khổ giấy {} (Y={:.1f} mm). Cần chọn khổ lớn hơn.'.format(
                        i + 1, paper, cy)
                )
            detail_centers.append((cx, cy))
            detail_boxes.append(box)

        detail_region_w = total_det_w + gap_x
    else:
        detail_region_w = 0.0

    plan_avail_w = usable_max_x - detail_region_w - usable_min_x
    if plan_avail_w <= 80.0:
        raise ValueError('Không đủ diện tích bố trí mặt bằng chính trên khổ {}.'.format(paper))

    actual_plan_w = float(plan_w_mm) if plan_w_mm is not None else min(plan_avail_w, usable_w * 0.5)
    actual_plan_h = float(plan_h_mm) if plan_h_mm is not None else min(usable_h, usable_h * 0.7)

    if actual_plan_w > plan_avail_w or actual_plan_h > usable_h:
        raise ValueError(
            'Mặt bằng chính ({} × {} mm) vượt diện tích khả dụng ({} × {} mm) trên khổ {}.'.format(
                round(actual_plan_w, 1), round(actual_plan_h, 1), round(plan_avail_w, 1), round(usable_h, 1), paper)
        )

    plan_center_x = usable_min_x + plan_avail_w / 2.0
    plan_center_y = origin_y_mm + sheet_h_mm * 0.5
    plan_box = (plan_center_x - actual_plan_w / 2.0, plan_center_y - actual_plan_h / 2.0,
                plan_center_x + actual_plan_w / 2.0, plan_center_y + actual_plan_h / 2.0)

    for idx, d_box in enumerate(detail_boxes):
        if boxes_overlap(plan_box, d_box):
            raise ValueError('Mặt bằng chính chồng lấn chi tiết {} trên khổ {}.'.format(idx + 1, paper))

    return {
        'plan_center': (plan_center_x, plan_center_y),
        'plan_box': plan_box,
        'details': detail_centers,
        'detail_boxes': detail_boxes
    }


def calculate_detail_sheet_pages(sheet_w_mm, sheet_h_mm, detail_count,
                                 origin_x_mm=0.0, origin_y_mm=0.0, cell_mm=(90.0, 70.0)):
    """Paginate fitting viewports into centered cells (default 90 × 70 mm) on detail-only sheets."""
    if detail_count < 0:
        raise ValueError('Số lượng chi tiết không được âm.')
    if detail_count == 0:
        return []

    usable_min_x = origin_x_mm + MARGIN_MM
    usable_max_x = origin_x_mm + sheet_w_mm - MARGIN_MM
    usable_min_y = origin_y_mm + MARGIN_MM
    usable_max_y = origin_y_mm + sheet_h_mm - MARGIN_MM
    usable_w = usable_max_x - usable_min_x
    usable_h = usable_max_y - usable_min_y
    det_w, det_h = float(cell_mm[0]), float(cell_mm[1])
    gap_x, gap_y = 15.0, 15.0
    if usable_w < det_w or usable_h < det_h:
        raise ValueError('Khổ giấy quá nhỏ để bố trí chi tiết phụ kiện.')
    cols = max(1, int((usable_w + gap_x) / (det_w + gap_x)))
    rows = max(1, int((usable_h + gap_y) / (det_h + gap_y)))
    capacity = cols * rows
    grid_w = cols * det_w + (cols - 1) * gap_x
    grid_h = rows * det_h + (rows - 1) * gap_y
    left = usable_min_x + (usable_w - grid_w) / 2.0
    top = usable_max_y - (usable_h - grid_h) / 2.0

    pages = []
    for start in range(0, detail_count, capacity):
        centers = []
        boxes = []
        for index in range(start, min(start + capacity, detail_count)):
            local = index - start
            col = local // rows
            row = local % rows
            cx = left + det_w / 2.0 + col * (det_w + gap_x)
            cy = top - det_h / 2.0 - row * (det_h + gap_y)
            box = (cx - det_w / 2.0, cy - det_h / 2.0,
                   cx + det_w / 2.0, cy + det_h / 2.0)
            if not box_within(box, (usable_min_x, usable_min_y, usable_max_x, usable_max_y)):
                raise ValueError('Viewport chi tiết {} vượt vùng in khả dụng.'.format(index + 1))
            centers.append((cx, cy))
            boxes.append(box)
        pages.append({'centers': centers, 'boxes': boxes})
    return pages


def order_code(group):
    """Printed order identifier: the same string DHCT column H builds from EI, code and group number."""
    return '-'.join(v for v in (group.get('ei', ''), group.get('code', ''), str(group.get('number', ''))) if v)


def compact_piece_code(group):
    """Compact per-piece fabrication code for plan view tags (R9). E.g. 'CN-1', 'EI60-CN-2'."""
    return order_code(group)


def combined_excel_code(g_val, h_val):
    """R1: Combine Excel column H (prefix, e.g. 'CN-' or 'EI60-CN-') and column G (group number '1') into the order code.

    In the corporate Excel template, column H contains the EI/type prefix (e.g. 'CN-') and column G
    contains the group number ('1'). Their concatenation forms the complete fabrication order code ('CN-1').
    """
    h_str = str(h_val or '').strip()
    g_str = str(g_val or '').strip()
    if h_str.endswith('-'):
        return h_str + g_str
    return '{}-{}'.format(h_str, g_str) if h_str and g_str else (h_str or g_str)


def reconcile_order_code_with_excel(group, g_val, h_val):
    """R1: Reconcile the sheet order code against the combined Excel G and H pair."""
    sheet_code = order_code(group)
    excel_code = combined_excel_code(g_val, h_val)
    return sheet_code == excel_code


def detailed_annotation_text(group, extras=None):
    """Separate detailed annotation (R9): size, system, BOD (does not repeat length)."""
    lines = []
    size = group.get('size', '')
    if size:
        lines.append(size)
    if group.get('radius'):
        lines.append('R{} mm'.format(group['radius']))
    if group.get('angle'):
        lines.append('{}°'.format(group['angle']))
    if group.get('offset'):
        lines.append('Độ lệch {} mm'.format(group['offset']))
    if extras:
        if extras.get('system'):
            lines.append('Hệ: ' + extras['system'])
        if extras.get('bod'):
            lines.append(extras['bod'])
    return '\n'.join(lines)


def label_text(group, extras=None):
    """Combined two-to-five line annotation: order code, section, notation, joints/system/BOD."""
    lines = [order_code(group)]
    size = group.get('size', '')
    if size:
        lines.append(size)
    if group.get('radius'):
        lines.append('R{} mm'.format(group['radius']))
    elif group.get('length'):
        lines.append('L {} mm'.format(group['length']))
    if group.get('angle'):
        lines.append('{}°'.format(group['angle']))
    if group.get('offset'):
        lines.append('Độ lệch {} mm'.format(group['offset']))
    if extras:
        if extras.get('system'):
            lines.append('Hệ: ' + extras['system'])
        if extras.get('bod'):
            lines.append(extras['bod'])
    return '\n'.join(lines)


def member_labels(groups, extras):
    """One label per physical member id: group code and length, plus per-member system/BOD.

    extras maps member id -> dict(system=..., bod=...), read by the Revit adapter.
    """
    labels = []
    for group in groups:
        for member in group.get('ids', []):
            info = extras.get(member, {})
            labels.append(dict(id=member, code=group.get('code', ''), number=group.get('number'),
                               length=group.get('length', ''), radius=group.get('radius', ''),
                               angle=group.get('angle', ''), offset=group.get('offset', ''),
                               size=group.get('size', ''), system=info.get('system', ''),
                               bod=info.get('bod', '')))
    return labels


def fabrication_order_labels(groups):
    """Return number-only labels using the same group STT written to the Excel order."""
    labels, seen, used_numbers = [], set(), set()
    for group in groups:
        raw_number = group.get('number')
        try:
            number = int(raw_number)
        except (TypeError, ValueError):
            raise ValueError('Thiếu STT chế tạo hợp lệ cho nhóm {}.'.format(group.get('code', '?')))
        if isinstance(raw_number, bool) or number <= 0 or str(raw_number).strip() != str(number):
            raise ValueError('STT chế tạo của nhóm {} phải là số nguyên dương.'.format(group.get('code', '?')))
        if number in used_numbers:
            raise ValueError('STT chế tạo {} bị trùng giữa các nhóm.'.format(number))
        used_numbers.add(number)
        for member_id in group.get('ids', []):
            key = str(member_id).strip()
            if not key or key == 'None':
                raise ValueError('Thiếu ElementId trong nhóm STT {}.'.format(number))
            try:
                if int(key) <= 0:
                    raise ValueError('ElementId {} không hợp lệ.'.format(key))
            except (TypeError, ValueError):
                raise ValueError('ElementId {} trong nhóm STT {} không hợp lệ.'.format(key, number))
            if key in seen:
                raise ValueError('Cấu kiện {} xuất hiện trong nhiều nhóm STT.'.format(key))
            seen.add(key)
            labels.append(dict(id=key, number=number, text=str(number), code=group.get('code', '')))
    return labels


def _seg_cross(p1, p2, q1, q2, eps=1e-6):
    """True when segments p1-p2 and q1-q2 cross at an interior point of both."""
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    d1, d2 = cross(q1, q2, p1), cross(q1, q2, p2)
    d3, d4 = cross(p1, p2, q1), cross(p1, p2, q2)
    return d1 * d2 < -eps and d3 * d4 < -eps


def _ray_meet(p, d, q, e):
    """Parameters (t, s) with p - d*t == q - e*s, or None when parallel."""
    det = -d[0] * e[1] + d[1] * e[0]
    if abs(det) < 1e-9:
        return None
    rx, ry = q[0] - p[0], q[1] - p[1]
    t = (rx * e[1] - ry * e[0]) / det
    s = (d[1] * rx - d[0] * ry) / det
    return t, s


def elbow_plan_dimensions(end_a, end_b, offset_mm=150.0):
    """Plan fabrication dimensions of a 2-port rectangular elbow from its two end faces.

    end = (origin_xy_mm, outward_dir_xy, plan_width_mm). Returns a list of segments
    dict(kind, p0, p1, normal) - kind 'end' (end face width) or 'edge' (side edge from
    end face to the corner where the two side lines meet). normal is a unit vector
    pointing away from the fitting for the dimension line offset. Returns [] for a
    straight piece or when the two sides do not meet in front of both ends.
    """
    def unit(v):
        n = math.hypot(v[0], v[1])
        if n < 1e-9:
            raise ValueError('Hướng đầu nối không nằm trong mặt bằng.')
        return (v[0] / n, v[1] / n)

    ends = []
    for origin, direction, width in (end_a, end_b):
        d = unit(direction)
        u = (-d[1], d[0])
        half = float(width) / 2.0
        ends.append(dict(o=tuple(origin), d=d, pts=[(origin[0] + u[0] * half, origin[1] + u[1] * half),
                                                    (origin[0] - u[0] * half, origin[1] - u[1] * half)]))
    a, b = ends
    best = None
    for pairing in (((0, 0), (1, 1)), ((0, 1), (1, 0))):
        sides = []
        for i, j in pairing:
            meet = _ray_meet(a['pts'][i], a['d'], b['pts'][j], b['d'])
            if meet is None or meet[0] < -1e-6 or meet[1] < -1e-6:
                break
            corner = (a['pts'][i][0] - a['d'][0] * meet[0], a['pts'][i][1] - a['d'][1] * meet[0])
            sides.append((a['pts'][i], b['pts'][j], corner))
        if len(sides) != 2:
            continue
        (a1, b1, c1), (a2, b2, c2) = sides
        segs1, segs2 = ((a1, c1), (b1, c1)), ((a2, c2), (b2, c2))
        if any(_seg_cross(p[0], p[1], q[0], q[1]) for p in segs1 for q in segs2):
            continue
        best = sides
        break
    if best is None:
        return []
    points = [p for side in best for p in side]
    cx = sum(p[0] for p in points) / len(points)
    cy = sum(p[1] for p in points) / len(points)

    def outward(p0, p1):
        n = unit((-(p1[1] - p0[1]), p1[0] - p0[0]))
        mx, my = (p0[0] + p1[0]) / 2.0 - cx, (p0[1] + p1[1]) / 2.0 - cy
        return n if n[0] * mx + n[1] * my >= 0 else (-n[0], -n[1])

    dims = []
    for end in (a, b):
        dims.append(dict(kind='end', p0=end['pts'][0], p1=end['pts'][1], normal=end['d']))
    for a_pt, b_pt, corner in best:
        for p0 in (a_pt, b_pt):
            if math.hypot(corner[0] - p0[0], corner[1] - p0[1]) > 1.0:
                dims.append(dict(kind='edge', p0=p0, p1=corner, normal=outward(p0, corner)))
    for dim in dims:
        dim['offset_mm'] = float(offset_mm)
        dim['length_mm'] = round(math.hypot(dim['p1'][0] - dim['p0'][0], dim['p1'][1] - dim['p0'][1]), 1)
    return dims


def straight_edge_dimension(end_a, end_b, offset_mm=150.0):
    """Face-to-face length of a straight piece drawn along one side edge in a 2D frame.

    end = (origin_xy_mm, outward_dir_xy, width_mm) as for elbow_plan_dimensions.
    """
    (a, _da, width), (b, _db, _wb) = end_a, end_b
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    if length < 1.0:
        return []
    axis = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
    side = (-axis[1], axis[0])
    half = float(width) / 2.0
    p0 = (a[0] + side[0] * half, a[1] + side[1] * half)
    p1 = (b[0] + side[0] * half, b[1] + side[1] * half)
    return [dict(kind='length', p0=p0, p1=p1, normal=side, offset_mm=float(offset_mm),
                 length_mm=round(length, 1))]


def offset_detail_title(index, numbers):
    """'CHI TIẾT LƯỢN 1 - STT 12 + 7 + 12' from the member STT in route order."""
    return 'CHI TIẾT LƯỢN {} - STT {}'.format(index, ' + '.join(str(n) for n in numbers))


def stt_write_plan(labels, existing):
    """Decide 10_STT writes for tagged members.

    existing maps member id (str) -> current 10_STT text ('' when empty or unbound).
    A different non-empty value means the member already belongs to another order:
    a Revit tag always shows the current value, so overwriting renumbers older sheets.
    """
    writes, unchanged, conflicts = {}, [], []
    for label in labels:
        key = str(label['id'])
        new = str(label['text']).strip()
        old = (existing.get(key) or '').strip()
        if old == new:
            unchanged.append(key)
            continue
        if old:
            conflicts.append((key, old, new))
        writes[key] = new
    return dict(writes=writes, unchanged=unchanged, conflicts=conflicts)


def stt_conflict_message(conflicts, limit=10):
    lines = ['{} cấu kiện đã có {} của đơn khác; ghi đè sẽ đổi số trên các sheet cũ:'.format(
        len(conflicts), STT_PARAM_NAME)]
    for key, old, new in conflicts[:limit]:
        lines.append('- {}: {} → {}'.format(key, old, new))
    if len(conflicts) > limit:
        lines.append('- … và {} cấu kiện khác'.format(len(conflicts) - limit))
    return '\n'.join(lines)


def transition_views_valid(group):
    try:
        length = float(group.get('length'))
        views = list(group.get('views') or [])
        if length <= 0 or len(views) != 2:
            return False
        for view in views:
            if float(view['a0']) <= 0 or float(view['a1']) <= 0:
                return False
            float(view['off'])
    except (KeyError, TypeError, ValueError):
        return False
    return True


def _dim(kind, p0, p1, normal, offset_mm, length_mm):
    return dict(kind=kind, p0=p0, p1=p1, normal=normal, offset_mm=float(offset_mm), length_mm=round(length_mm, 1))


# Paper distances (mm on the sheet) of the reducer detail, scaled by the detail scale.
TRANSITION_PAPER_MM = dict(dim=6.0, step=12.0, gap=5.0, caption=13.0)


def transition_detail(group, cell_mm, scales=DETAIL_SCALES):
    """Two-view reducer detail at the largest scale that fits the cell, with dimension
    offsets constant on paper. Returns the geometry with 'scale' added, or None."""
    geometry = None
    for scale in scales:
        paper = dict((key, value * scale) for key, value in TRANSITION_PAPER_MM.items())
        geometry = transition_two_views(group, paper['dim'], paper['step'], paper['gap'], paper['caption'])
        if geometry is None:
            return None
        geometry['scale'] = scale
        width, height = geometry['extent']
        if width / scale <= cell_mm[0] * 0.9 and height / scale <= cell_mm[1] * 0.9:
            return geometry
    return geometry


def transition_two_views(group, dim_offset_mm=150.0, step_offset_mm=420.0, gap_mm=500.0, caption_mm=260.0):
    """Plan (HÌNH CHIẾU BẰNG) and side (HÌNH CHIẾU CẠNH) of a reducer / rect-to-round piece.

    group['views'] = two dicts (plan first): a0 inlet size and a1 outlet size across that
    view (mm), off = signed centre offset of the outlet from the inlet in that view.
    Each view is the trapezoid inlet face → outlet face over the length L, stacked plan over
    side. Dimensions: inlet, outlet, L and, when the piece is not flush, the step of each
    side edge at the outlet (0 on a flush "bằng một mặt" side, so it is left out).
    Returns dict(kind, code, lines, arcs, dims, captions, stt, extent) in drawing mm.
    """
    if not transition_views_valid(group):
        return None
    length = float(group['length'])
    lines, dims, captions = [], [], []
    stt = None
    cursor, top_all, bottom_all = 0.0, None, None
    for index, view in enumerate(group['views']):
        a0, a1, off = float(view['a0']), float(view['a1']), float(view['off'])
        top = max(a0 / 2.0, off + a1 / 2.0)
        bottom = min(-a0 / 2.0, off - a1 / 2.0)
        oy = cursor - top
        in_lo, in_hi = (0.0, oy - a0 / 2.0), (0.0, oy + a0 / 2.0)
        out_lo, out_hi = (length, oy + off - a1 / 2.0), (length, oy + off + a1 / 2.0)
        # Lines of this view: 0 inlet face, 1 outlet face, 2 low side, 3 high side. Dimensions
        # reference these drawn lines (their ends or the whole face), so no helper lines show.
        base = len(lines)
        for p, q in ((in_lo, in_hi), (out_lo, out_hi), (in_lo, out_lo), (in_hi, out_hi)):
            lines.append((p[0], p[1], q[0], q[1]))
        inlet, outlet = base, base + 1
        dims.append(dict(_dim('inlet', in_lo, in_hi, (-1.0, 0.0), dim_offset_mm, a0),
                         refs=((inlet, 0), (inlet, 1))))
        dims.append(dict(_dim('outlet', out_lo, out_hi, (1.0, 0.0), dim_offset_mm, a1),
                         refs=((outlet, 0), (outlet, 1))))
        # Length above the view (under its caption): the sheet puts the viewport title right
        # under the drawn lines, and a dimension below them would be covered.
        dims.append(dict(_dim('length', (0.0, oy + top), (length, oy + top), (0.0, 1.0), dim_offset_mm, length),
                         refs=((inlet, None), (outlet, None))))
        low_step = (off - a1 / 2.0) + a0 / 2.0
        high_step = a0 / 2.0 - (off + a1 / 2.0)
        # Concentric in this view: inlet and outlet sizes already say it. Off-centre: dimension
        # each side edge's step at the outlet (a flush side has none).
        if abs(low_step - high_step) > 0.5:
            # Two short horizontal extension lines past the outlet face (inlet edge level and
            # outlet edge level): Revit measures two parallel lines square, but two loose
            # points diagonally.
            reach = length + step_offset_mm * 1.25
            for step, inlet_y, outlet_y in ((low_step, oy - a0 / 2.0, out_lo[1]), (high_step, oy + a0 / 2.0, out_hi[1])):
                if abs(step) <= 0.5:
                    continue
                first = len(lines)
                lines.append((length, inlet_y, reach, inlet_y))
                lines.append((length, outlet_y, reach, outlet_y))
                dims.append(dict(_dim('step', (length, inlet_y), (length, outlet_y), (1.0, 0.0), step_offset_mm,
                                      abs(step)), refs=((first, None), (first + 1, None))))
        captions.append((length / 2.0, oy + top + caption_mm, TRANSITION_CAPTIONS[index]))
        if stt is None:
            stt = (length / 2.0, oy + off / 2.0)
        top_all = oy + top + caption_mm * 1.3 if top_all is None else top_all
        bottom_all = oy + bottom - dim_offset_mm * 0.3
        # The next view's caption and length dimension sit above its top: keep them clear.
        cursor = bottom_all - gap_mm - caption_mm * 1.3
    left, right = -dim_offset_mm * 1.6, length + step_offset_mm * 1.3
    return dict(kind=group.get('code'), code=group.get('code'), lines=lines, arcs=[], dims=dims,
                captions=captions, stt=stt, extent=(right - left, top_all - bottom_all))


def detail_scale(extent_mm, cell_mm, fill=0.85, scales=DETAIL_SCALES):
    """Smallest detail scale (largest drawing) at which the content fits the paper cell."""
    width, height = float(extent_mm[0]), float(extent_mm[1])
    for scale in scales:
        if width / scale <= cell_mm[0] * fill and height / scale <= cell_mm[1] * fill:
            return scale
    return scales[-1]


def detail_geometry_center(geometry):
    """Return a centered tag point for generated fitting-detail line/arc geometry."""
    if (geometry or {}).get('stt'):
        return tuple(geometry['stt'])
    points = []
    for line in (geometry or {}).get('lines', []):
        if len(line) == 4:
            points.extend(((float(line[0]), float(line[1])), (float(line[2]), float(line[3]))))
    for arc in (geometry or {}).get('arcs', []):
        if len(arc) == 5:
            cx, cy, radius = float(arc[0]), float(arc[1]), abs(float(arc[2]))
            points.extend(((cx - radius, cy - radius), (cx + radius, cy + radius)))
    if not points:
        return 0.0, 0.0
    xs, ys = [point[0] for point in points], [point[1] for point in points]
    return (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0


def tentative_sequence_warnings(issues):
    """Return traversal issues that mean numeric order is not verified large-to-small."""
    markers = ('thứ tự là tạm', 'tiết diện tăng theo hướng truy tuyến', 'vòng kín')
    return [item.get('message', '') for item in issues
            if any(marker in (item.get('message', '').lower()) for marker in markers)]


def group_summary(groups):
    """Legacy formatter retained for callers; the Duct Order Drawing no longer emits it."""
    lines = []
    for group in groups:
        code = order_code(group)
        length = group.get('length', '') or ('R' + str(group.get('radius')) if group.get('radius') else '')
        lines.append('{} | {} | {} mm | SL {} | EI {}'.format(
            code, group.get('size', ''), length,
            group.get('quantity', 0), group.get('ei', '') or '-'))
    return lines


def text_box_in_view(center_pt, text, scale, text_height_mm=2.5, char_width_ratio=0.65, line_spacing_ratio=1.4):
    """R9: Compute bounding box (min_x, min_y, max_x, max_y) of TextNote in view coords (model mm).

    scale: view scale factor S (e.g. 50 for 1:50).
    Uses paper font size (default 2.5 mm), line spacing, and character widths.
    """
    lines = str(text or '').splitlines() or ['']
    max_chars = max(len(line) for line in lines) if lines else 0
    w_paper = max(6.0, max_chars * (text_height_mm * char_width_ratio) + 2.0)
    h_paper = max(3.0, len(lines) * (text_height_mm * line_spacing_ratio))
    w_model = w_paper * float(scale)
    h_model = h_paper * float(scale)
    cx, cy = float(center_pt[0]), float(center_pt[1])
    return (cx - w_model / 2.0, cy - h_model / 2.0, cx + w_model / 2.0, cy + h_model / 2.0)


def stagger_label_position(center_pt, normal_vec, text, existing_boxes, scale,
                           step_mm=120.0, max_steps=3, text_height_mm=2.5):
    """R9: Stagger label position along normal axis to avoid overlap on short neighboring segments.

    center_pt: (x, y) initial center in view coords (model mm).
    normal_vec: (nx, ny) unit normal vector perpendicular to duct axis.
    existing_boxes: list of (min_x, min_y, max_x, max_y) bounding boxes already placed in view coords.
    Returns: (chosen_pt, chosen_box)
    """
    base_box = text_box_in_view(center_pt, text, scale, text_height_mm=text_height_mm)
    if not any([boxes_overlap(base_box, eb) for eb in existing_boxes]):
        return center_pt, base_box

    nx, ny = normal_vec[0], normal_vec[1]
    best_pt = center_pt
    best_box = base_box
    for step in range(1, max_steps + 1):
        for sign in (+1, -1):
            shift = step * step_mm * sign
            trial_pt = (center_pt[0] + nx * shift, center_pt[1] + ny * shift)
            trial_box = text_box_in_view(trial_pt, text, scale, text_height_mm=text_height_mm)
            if not any([boxes_overlap(trial_box, eb) for eb in existing_boxes]):
                return trial_pt, trial_box

    return best_pt, best_box


def check_view_text_overlaps(boxes, tolerance=0.5):
    """R9: Verify that no two bounding boxes overlap in view coordinates."""
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            if boxes_overlap(boxes[i], boxes[j]):
                return False
    return True


def deduplicate_run_annotations(member_infos, scale):
    """R9: Group collinear straight pieces sharing same size/system/BOD to place stable detailed annotations.

    member_infos: list of dict(id=..., p0=..., p1=..., axis=..., normal=..., width_mm=..., group=..., extras=...)
    Returns list of dict(members=..., point=..., text=..., box=...)
    """
    runs = []
    used = set()
    for i, m1 in enumerate(member_infos):
        if i in used:
            continue
        used.add(i)
        group_m = [m1]
        text1 = detailed_annotation_text(m1['group'], m1.get('extras'))
        if not text1.strip():
            continue
        for j, m2 in enumerate(member_infos):
            if j in used:
                continue
            text2 = detailed_annotation_text(m2['group'], m2.get('extras'))
            if text1 != text2:
                continue
            ax1, ax2 = m1['axis'], m2['axis']
            dot = abs(ax1[0] * ax2[0] + ax1[1] * ax2[1])
            if dot > 0.98:
                group_m.append(m2)
                used.add(j)

        all_pts = []
        for m in group_m:
            all_pts.extend([m['p0'], m['p1']])
        avg_x = sum(p[0] for p in all_pts) / float(len(all_pts))
        avg_y = sum(p[1] for p in all_pts) / float(len(all_pts))
        norm = group_m[0]['normal']
        avg_w = sum(m.get('width_mm', 300.0) for m in group_m) / float(len(group_m))
        offset_mm = avg_w / 2.0 + 120.0 + (float(scale) * 2.0)
        pos = (avg_x - norm[0] * offset_mm, avg_y - norm[1] * offset_mm)
        box = text_box_in_view(pos, text1, scale)
        runs.append({
            'members': [m['id'] for m in group_m],
            'point': pos,
            'text': text1,
            'box': box,
            'normal': norm
        })
    return runs


def _mm(value):
    return ('%.2f' % float(value)).rstrip('0').rstrip('.')
