# -*- coding: utf-8 -*-
"""
Kiểu nối cho cửa sổ chọn kiểu: Nối nhánh, Nối ống lệch, Nối trục đứng, Ống thông hơi.
Tọa độ sơ đồ theo hình học của runner; x = ống chính, y = phía nhánh, z = cao độ.
"""

ROLE_COLORS = {
    "main": "#38BDF8",
    "branch": "#F8FAFC",
    "route": "#22C55E",
    "guide": "#64748B",
    "dim": "#F59E0B",
    "wye": "#F97316",
    "tee": "#F97316",
    "elbow": "#FACC15",
    "cap": "#F43F5E",
    "trap": "#A855F7",
    "flex": "#94A3B8",
    "nipple": "#14B8A6",
    "head": "#EF4444",
    "ghost": "#94A3B8",
    "unit": "#475569",
    "text": "#CBD5E1",
    "grid": "#262838",
    "shadow": "#2B2E40",
}
ROLE_WIDTH = {"main": 6.0, "branch": 5.0, "route": 5.0, "guide": 1.4}

_PICK_BRANCH = u"① Click ỐNG NHÁNH → ② Click ỐNG CHÍNH. Lặp liên tục, ESC để kết thúc."
_PICK_PAIR = (u"① Click ống thứ nhất → ② Click ống thứ hai (tool tự lấy 2 đầu gần nhau). "
              u"Lặp liên tục, ESC để kết thúc.")
_NEED_WYE = u"Dự án phải có family Wye 45° (lấy theo Routing Preferences của ống chính)."


def _option(key, tile, sub, title, when, pick, cond, paths, fittings, labels, clicks,
            radii=(0.25, 0.25), flow=False, dim=None, guides=(), view="oblique"):
    return {
        "key": key, "tile": tile, "sub": sub, "title": title, "when": when, "pick": pick,
        "cond": cond, "view": view, "paths": paths, "fittings": fittings, "dim": dim,
        "guides": list(guides), "labels": labels, "clicks": clicks, "radii": radii, "flow": flow,
    }


def _branch_option(key, tile, sub, title, when, cond, view, paths, fittings, dim=None, guides=()):
    return _option(key, tile, sub, title, when, _PICK_BRANCH, cond, paths, fittings,
                   {"main": u"ỐNG CHÍNH", "branch": u"ỐNG NHÁNH"}, (("branch", 0.35), ("main", 0.8)),
                   radii=(0.30, 0.22), flow=True, dim=dim, guides=guides, view=view)


BRANCH_OPTIONS = [
    _branch_option(
        "1y1e_type1", u"Song song", u"Y + 1 co 45°",
        u"Nhánh SONG SONG với ống chính",
        u"Ống nhánh chạy song song ống chính (nhìn mặt bằng). Tool đặt Y 45° trên ống chính "
        u"và 1 co 45° quay về ống nhánh.",
        u"Hai ống cách nhau ≥ 150 mm trên mặt bằng. " + _NEED_WYE,
        "plan",
        [("main", [(0, 0, 0), (10, 0, 0)]),
         ("branch", [(0.5, 1.6, 0), (4.4, 1.6, 0)]),
         ("route", [(6.0, 0, 0), (4.4, 1.6, 0)])],
        [("wye", (6.0, 0, 0)), ("elbow", (4.4, 1.6, 0))]),
    _branch_option(
        "1y1e_type2", u"Vuông góc", u"Y + 1 co 45°",
        u"Nhánh VUÔNG GÓC, cùng mặt bằng",
        u"Ống nhánh vuông góc với ống chính (nhìn mặt bằng). Tool đặt Y 45° trên ống chính "
        u"và 1 co 45° quay về ống nhánh.",
        _NEED_WYE,
        "plan",
        [("main", [(0, 0, 0), (10, 0, 0)]),
         ("branch", [(4.4, 5.0, 0), (4.4, 1.6, 0)]),
         ("route", [(6.0, 0, 0), (4.4, 1.6, 0)])],
        [("wye", (6.0, 0, 0)), ("elbow", (4.4, 1.6, 0))]),
    _branch_option(
        "1y2e_type1", u"Cao hơn · Y ngửa", u"Y + 2 co 45°",
        u"Nhánh vuông góc, CAO HƠN — Y ngửa đứng + 2 co 45°",
        u"Y đặt ngửa đứng trên ống chính, đoạn leo dốc 45°, rồi 2 co 45° cuốn 3D về ống nhánh.",
        u"Ống nhánh cao hơn ống chính ≥ 20 mm. " + _NEED_WYE,
        "oblique",
        [("main", [(0, 0, 0), (10, 0, 0)]),
         ("branch", [(6.0, 5.5, 2.5), (6.0, 1.41, 2.5)]),
         ("route", [(3.5, 0, 0), (5.0, 0, 1.5), (6.0, 1.41, 2.5)])],
        [("wye", (3.5, 0, 0)), ("elbow", (5.0, 0, 1.5)), ("elbow", (6.0, 1.41, 2.5))],
        dim=((6.0, 5.5, 0), (6.0, 5.5, 2.5), u"Δh ≥ 20 mm"),
        guides=[[(6.0, 5.5, 0), (6.0, 0, 0)]]),
    _branch_option(
        "1y2e_type2", u"Cao hơn · Y cuốn", u"Y + 2 co 45°",
        u"Nhánh vuông góc, CAO HƠN — Y cuốn 45° + 2 co 45°",
        u"Y xoay cuốn 45° quanh ống chính; co đầu đưa tuyến vào mặt phẳng đứng của nhánh, "
        u"dốc 45° rồi co cuối về ống nhánh.",
        u"Ống nhánh cao hơn ống chính ≥ 150 mm. " + _NEED_WYE,
        "oblique",
        [("main", [(0, 0, 0), (10, 0, 0)]),
         ("branch", [(6.0, 6.5, 3.0), (6.0, 3.0, 3.0)]),
         ("route", [(3.17, 0, 0), (6.0, 2.0, 2.0), (6.0, 3.0, 3.0)])],
        [("wye", (3.17, 0, 0)), ("elbow", (6.0, 2.0, 2.0)), ("elbow", (6.0, 3.0, 3.0))],
        dim=((6.0, 6.5, 0), (6.0, 6.5, 3.0), u"Δh ≥ 150 mm"),
        guides=[[(6.0, 6.5, 0), (6.0, 0, 0)]]),
    _branch_option(
        "1y3e_type1", u"Cao hơn · Leo dọc", u"Y + 3 co 45°",
        u"Nhánh vuông góc, CAO HƠN — Y ngửa, chạy dọc trên ống chính + 3 co",
        u"Y ngửa đứng, leo 45° rồi co thành đoạn ngang chạy dọc phía trên ống chính; "
        u"2 co 45° trên mặt bằng quay vào ống nhánh.",
        u"Ống nhánh cao hơn ống chính ≥ 20 mm (đủ cho đoạn leo của Y ngửa). " + _NEED_WYE,
        "oblique",
        [("main", [(0, 0, 0), (10, 0, 0)]),
         ("branch", [(6.0, 5.0, 1.5), (6.0, 1.0, 1.5)]),
         ("route", [(1.0, 0, 0), (2.5, 0, 1.5), (5.0, 0, 1.5), (6.0, 1.0, 1.5)])],
        [("wye", (1.0, 0, 0)), ("elbow", (2.5, 0, 1.5)), ("elbow", (5.0, 0, 1.5)),
         ("elbow", (6.0, 1.0, 1.5))],
        dim=((6.0, 5.0, 0), (6.0, 5.0, 1.5), u"Δh ≥ 20 mm"),
        guides=[[(6.0, 5.0, 0), (6.0, 0, 0)]]),
    _branch_option(
        "1y3e_type2", u"Cao hơn · S đứng", u"Y + 3 co 45°",
        u"Nhánh vuông góc, CAO HƠN — Y phẳng + co đáy + S-curve đứng",
        u"Y nằm phẳng, co 45° ở đáy quay theo phương nhánh, rồi S-curve 45° (2 co) "
        u"leo lên đúng cao độ ống nhánh.",
        u"Ống nhánh cao hơn ống chính ≥ 20 mm. " + _NEED_WYE,
        "oblique",
        [("main", [(0, 0, 0), (10, 0, 0)]),
         ("branch", [(4.2, 7.0, 2.0), (4.2, 4.4, 2.0)]),
         ("route", [(3.0, 0, 0), (4.2, 1.2, 0), (4.2, 2.4, 0), (4.2, 4.4, 2.0)])],
        [("wye", (3.0, 0, 0)), ("elbow", (4.2, 1.2, 0)), ("elbow", (4.2, 2.4, 0)),
         ("elbow", (4.2, 4.4, 2.0))],
        dim=((4.2, 7.0, 0), (4.2, 7.0, 2.0), u"Δh ≥ 20 mm"),
        guides=[[(4.2, 7.0, 0), (4.2, 2.4, 0)]]),
]


def _offset_option(key, tile, sub, title, when, route, elbow_pts, pipe2):
    return _option(
        key, tile, sub, title, when, _PICK_PAIR,
        u"Hai ống cách nhau ≥ 35 mm. Khác đường kính thì tool tự chèn côn thu.",
        [("main", [(0, 0, 0), (4.0, 0, 0)]), ("branch", pipe2), ("route", route)],
        [("elbow", p) for p in elbow_pts],
        {"main": u"ỐNG 1", "branch": u"ỐNG 2"}, (("main", 0.35), ("branch", 0.55)),
        dim=((pipe2[-1][0], 2.0, 0), (pipe2[-1][0], 2.0, 1.5), u"lệch cao"),
        guides=[[(pipe2[0][0], 2.0, 0), (pipe2[-1][0], 2.0, 0)]])


OFFSET_OPTIONS = [
    _offset_option(
        "rolling_45", u"Bẻ 45°", u"2 co 45°",
        u"Nối 2 ống lệch nhau bằng 2 CO 45°",
        u"Hai ống song song lệch tim và/hoặc lệch cao độ, hoặc hai ống chéo nhau trên mặt bằng "
        u"ở hai cao độ khác nhau. Tuyến nối đi xiên 45° trong không gian.",
        [(4.0, 0, 0), (6.5, 2.0, 1.5)], [(4.0, 0, 0), (6.5, 2.0, 1.5)],
        [(6.5, 2.0, 1.5), (10.5, 2.0, 1.5)]),
    _offset_option(
        "rolling_90", u"Bẻ 90°", u"2 co 90°",
        u"Nối 2 ống lệch nhau bằng 2 CO 90°",
        u"Hai ống song song lệch tim và/hoặc lệch cao độ, hoặc hai ống chéo nhau trên mặt bằng "
        u"ở hai cao độ khác nhau. Đoạn nối đi vuông góc với ống.",
        [(4.0, 0, 0), (4.0, 2.0, 1.5)], [(4.0, 0, 0), (4.0, 2.0, 1.5)],
        [(4.0, 2.0, 1.5), (10.5, 2.0, 1.5)]),
]


_STACK_LABELS = {"main": u"ỐNG ĐỨNG", "branch": u"ỐNG NHÁNH"}
_PICK_AXIS_BRANCH = u"① Click ỐNG NHÁNH NGANG → ② Click ỐNG ĐỨNG. Lặp liên tục, ESC để kết thúc."
_PICK_AXIS_MAIN = u"① Click ỐNG ĐỨNG → ② Click ỐNG CHÍNH ngang/dốc. Lặp liên tục, ESC để kết thúc."
_AXIS_MAIN_COND = (u"Ống đứng lệch khỏi tim ống chính trên mặt bằng, đủ chỗ cho Y và các co "
                   u"(quá gần thì tool báo). Y hướng theo chiều dốc của ống chính. " + _NEED_WYE)
_STACK = [(0, 0, 4.5), (0, 0, -2.5)]
_RISER = [(3.0, 4.0, 5.5), (3.0, 4.0, 1.2)]


def _axis_main(key, tile, sub, title, when, main_len, route, elbows):
    return _option(
        key, tile, sub, title, when, _PICK_AXIS_MAIN, _AXIS_MAIN_COND,
        [("main", [(0, 0, 0), (main_len, 0, 0)]), ("branch", _RISER), ("route", route)],
        [("wye", route[0])] + [("elbow", p) for p in elbows],
        {"main": u"ỐNG CHÍNH", "branch": u"ỐNG ĐỨNG"}, (("branch", 0.3), ("main", 0.12)),
        radii=(0.30, 0.22), flow=True)


AXIS_OPTIONS = [
    _option(
        "axis_wye", u"Nhánh · Y 45°", u"Y + 1 co 45°",
        u"Ống nhánh ngang vào ống đứng bằng Y 45° + 1 co 45°",
        u"Ống nhánh ngang cần đổ vào trục đứng. Tool kéo ống nhánh tới gần trục, co 45° hướng xuống "
        u"rồi cắm Y 45° vào ống đứng thấp hơn cao độ nhánh.",
        _PICK_AXIS_BRANCH, u"Ống nhánh nằm ngang, ống đứng thẳng đứng. " + _NEED_WYE,
        [("main", _STACK), ("branch", [(6.0, 0, 2.0), (1.5, 0, 2.0)]),
         ("route", [(0, 0, 0.5), (1.5, 0, 2.0)])],
        [("wye", (0, 0, 0.5)), ("elbow", (1.5, 0, 2.0))],
        _STACK_LABELS, (("branch", 0.35), ("main", 0.15)), radii=(0.30, 0.22), flow=True),
    _option(
        "axis_tee", u"Nhánh · Tê 90°", u"1 Tê 90°",
        u"Ống nhánh ngang vào ống đứng bằng 1 Tê 90°",
        u"Kéo dài ống nhánh tới tim ống đứng và đặt Tê 90° (Sanitary Tee) ngay cao độ ống nhánh.",
        _PICK_AXIS_BRANCH, u"Ống nhánh nằm ngang, ống đứng thẳng đứng. Dự án có Tê 90° trong Routing "
        u"Preferences của ống đứng.",
        [("main", _STACK), ("branch", [(6.0, 0, 2.0), (1.5, 0, 2.0)]),
         ("route", [(0, 0, 2.0), (1.5, 0, 2.0)])],
        [("tee", (0, 0, 2.0))],
        _STACK_LABELS, (("branch", 0.35), ("main", 0.15)), radii=(0.30, 0.22), flow=True),
    _axis_main(
        "axis_main45", u"Gom · Y xiên", u"Y + 2 co 45°",
        u"Gom ống đứng vào ống chính: Y + đoạn xiên 45° + 2 co 45°",
        u"Đáy ống đứng nối vào ống chính ngang/dốc. Y trên ống chính, đoạn xiên 45° trên mặt bằng tới "
        u"gần trục, rồi 2 co 45° lên ống đứng.",
        11.0, [(7.0, 0, 0), (3.8485, 3.1515, 0), (3.0, 4.0, 1.2)],
        [(3.8485, 3.1515, 0), (3.0, 4.0, 1.2)]),
    _axis_main(
        "axis_main90", u"Gom · vuông góc", u"Y + 3 co 45°",
        u"Gom ống đứng vào ống chính: Y + đoạn vuông góc + 3 co 45°",
        u"Như Gom · Y xiên nhưng đoạn ngang đi vuông góc với ống chính: Y, co 45° quay vuông góc, "
        u"rồi 2 co 45° lên ống đứng.",
        10.0, [(4.2, 0, 0), (3.0, 1.2, 0), (3.0, 2.8, 0), (3.0, 4.0, 1.2)],
        [(3.0, 1.2, 0), (3.0, 2.8, 0), (3.0, 4.0, 1.2)]),
    _axis_main(
        "axis_main180", u"Gom · hồi song song", u"Y + 3 co 45°",
        u"Gom ống đứng vào ống chính: Y + đoạn hồi song song + 3 co 45°",
        u"Y đặt xa về hạ lưu, đoạn xiên 45° rồi co hồi chạy song song ngược về dưới ống đứng, "
        u"2 co 45° lên ống đứng.",
        12.0, [(9.9, 0, 0), (5.9, 4.0, 0), (4.2, 4.0, 0), (3.0, 4.0, 1.2)],
        [(5.9, 4.0, 0), (4.2, 4.0, 0), (3.0, 4.0, 1.2)]),
]


_VENT_LABELS = {"main": u"ỐNG THOÁT", "branch": u"ỐNG THÔNG HƠI"}
_PICK_VENT = (u"① Click ỐNG THÔNG HƠI → ② Click ỐNG THOÁT đúng chỗ muốn đặt Tê. "
              u"Lặp liên tục, ESC để kết thúc.")
_VENT_HIGHER = u"Ống thông hơi cao hơn ống thoát ≥ 20 mm. Tool tự bổ sung rule Tê 90° nếu loại ống thiếu."
_DRAIN = [(0, 0, 0), (10.0, 0, 0)]


def _vent(key, tile, sub, title, when, cond, vent, route, fittings, through, dim=True):
    h = route[-1][2]
    y = route[-1][1]
    option = _option(
        key, tile, sub, title, when, _PICK_VENT, cond,
        [("main", _DRAIN), ("branch", vent), ("route", route)], fittings, _VENT_LABELS,
        (("branch", 0.75 if through else 0.4), ("main", 0.3)), radii=(0.30, 0.22),
        dim=((8.5, y, 0), (8.5, y, h), u"Δh ≥ 20 mm") if dim else None,
        guides=[[(8.5, y, 0), (8.5, 0, 0)]] if dim else ())
    option["dim_side"] = "right"
    return option


VENT_OPTIONS = [
    _vent("vent_1tee_1e90", u"Vuông góc", u"Tê + 1 co 90°",
          u"Ống thông hơi VUÔNG GÓC đi qua phía trên ống thoát",
          u"Ống thông hơi nằm cao hơn, vuông góc (hoặc song song ngay trên) ống thoát. Tê ngửa trên ống "
          u"thoát, ống đứng lên, 1 co 90° vào ống thông hơi; ống thông hơi được cắt/kéo tới điểm nối.",
          u"Ống thông hơi nằm cao hơn ống thoát. Tool tự bổ sung rule Tê 90° nếu loại ống thiếu.",
          [(4.0, 5.0, 2.5), (4.0, 0, 2.5)], [(4.0, 0, 0), (4.0, 0, 2.5)],
          [("tee", (4.0, 0, 0)), ("elbow", (4.0, 0, 2.5))], False, dim=False),
    _vent("vent_1tee_2e90", u"Song song · dừng", u"Tê + 2 co 90°",
          u"Ống thông hơi SONG SONG lệch tim, kết thúc tại điểm nối",
          u"Hai ống song song, ống thông hơi cao hơn và lệch sang bên. Tê ngửa, ống đứng, co 90° chạy "
          u"ngang, co 90° vào đầu ống thông hơi.",
          _VENT_HIGHER, [(9.0, 2.5, 2.5), (4.0, 2.5, 2.5)],
          [(4.0, 0, 0), (4.0, 0, 2.5), (4.0, 2.5, 2.5)],
          [("tee", (4.0, 0, 0)), ("elbow", (4.0, 0, 2.5)), ("elbow", (4.0, 2.5, 2.5))], False),
    _vent("vent_1tee_e90_e45", u"Dừng · xiên 45°", u"Tê + co 45° + co 90°",
          u"Ống thông hơi SONG SONG lệch tim: Tê xoay 45° + co 45° + co 90°",
          u"Như Song song · dừng nhưng đoạn từ ống thoát đi xiên 45° (Tê xoay 45°), co 45° thành ngang, "
          u"co 90° vào đầu ống thông hơi.",
          _VENT_HIGHER + u" Khoảng lệch ngang phải lớn hơn chênh cao.",
          [(9.0, 4.0, 2.0), (4.0, 4.0, 2.0)], [(4.0, 0, 0), (4.0, 2.0, 2.0), (4.0, 4.0, 2.0)],
          [("tee", (4.0, 0, 0)), ("elbow", (4.0, 2.0, 2.0)), ("elbow", (4.0, 4.0, 2.0))], False),
    _vent("vent_2tee", u"Thẳng tim", u"2 Tê",
          u"Ống thông hơi chạy NGAY TRÊN ống thoát, nối bằng 2 Tê",
          u"Hai ống song song thẳng tim (lệch < 20 mm), ống thông hơi chạy tiếp. Tê trên ống thoát, ống "
          u"đứng, Tê trên ống thông hơi.",
          u"Ống thông hơi nằm ngay trên ống thoát. Tool tự bổ sung rule Tê 90° nếu loại ống thiếu.",
          [(0, 0, 2.5), (10.0, 0, 2.5)], [(4.0, 0, 0), (4.0, 0, 2.5)],
          [("tee", (4.0, 0, 0)), ("tee", (4.0, 0, 2.5))], True, dim=False),
    _vent("vent_2tee_e90", u"Song song · chạy tiếp", u"2 Tê + 1 co 90°",
          u"Ống thông hơi SONG SONG lệch tim, chạy tiếp: 2 Tê + 1 co 90°",
          u"Hai ống song song, ống thông hơi cao hơn, lệch sang bên và chạy tiếp. Tê ngửa, ống đứng, "
          u"co 90° chạy ngang, Tê trên ống thông hơi.",
          _VENT_HIGHER, [(0, 2.5, 2.5), (10.0, 2.5, 2.5)],
          [(4.0, 0, 0), (4.0, 0, 2.5), (4.0, 2.5, 2.5)],
          [("tee", (4.0, 0, 0)), ("elbow", (4.0, 0, 2.5)), ("tee", (4.0, 2.5, 2.5))], True),
    _vent("vent_2tee_e45", u"Chạy tiếp · xiên 45°", u"2 Tê + 1 co 45°",
          u"Ống thông hơi SONG SONG lệch tim, chạy tiếp: 2 Tê + 1 co 45°",
          u"Như Song song · chạy tiếp nhưng đoạn từ ống thoát đi xiên 45° (Tê xoay 45°), co 45° thành ngang "
          u"vào Tê trên ống thông hơi.",
          _VENT_HIGHER + u" Khoảng lệch ngang phải lớn hơn chênh cao.",
          [(0, 4.0, 2.0), (10.0, 4.0, 2.0)], [(4.0, 0, 0), (4.0, 2.0, 2.0), (4.0, 4.0, 2.0)],
          [("tee", (4.0, 0, 0)), ("elbow", (4.0, 2.0, 2.0)), ("tee", (4.0, 4.0, 2.0))], True),
]


def project(pt, view):
    """Chiếu điểm 3D sơ đồ ra 2D (y màn hình hướng xuống)."""
    x, y, z = float(pt[0]), float(pt[1]), float(pt[2])
    if view == "plan":
        return (x, -y)
    # Nhánh (y) lùi ra sau, chéo lên-phải; cao độ (z) thẳng đứng: nhánh cao hơn không đè lên ống chính.
    return (x + 0.5 * y, -0.3 * y - z)


def build_mini(option, width, height, margin=5.0):
    """Hình nhỏ trên ô chọn: chỉ các đường tim ống, đã ở tọa độ màn hình (px).
    Trả về list {"kind": "path", "role", "pts", "width", "dash"}."""
    view = option["view"]
    raw_paths = [(role, [project(p, view) for p in pts]) for role, pts in option["paths"]]
    pts_all = [p for _, pts in raw_paths for p in pts]
    min_x = min(p[0] for p in pts_all)
    min_y = min(p[1] for p in pts_all)
    span_x = max(max(p[0] for p in pts_all) - min_x, 1e-6)
    span_y = max(max(p[1] for p in pts_all) - min_y, 1e-6)
    scale = min((width - 2 * margin) / span_x, (height - 2 * margin) / span_y)
    off_x = (width - span_x * scale) / 2.0 - min_x * scale
    off_y = (height - span_y * scale) / 2.0 - min_y * scale
    return [{"kind": "path", "role": role, "dash": False, "width": ROLE_WIDTH[role] * 0.45,
             "pts": [(round(p[0] * scale + off_x, 2), round(p[1] * scale + off_y, 2)) for p in pts]}
            for role, pts in raw_paths]


TRAP_RUN_MM = 300.0
TRAP_STUB_MM = 80.0
_TRAP_TYPES = {
    1: (u"Chữ U ngược", u"4 co 90°", u"Bẫy chữ U ngược (Inverted U)",
        u"Từ cổng xả đi ngang A, lên B, ngang C, xuống D rồi xả dốc. Dùng khi dàn hút âm cần cột nước "
        u"chặn khí."),
    2: (u"P-trap · xả cặn sau", u"Tê + 3 co 90° + nắp", u"P-trap, Tê và nắp xả cặn quay RA SAU",
        u"Từ cổng xả đi ngang A, xuống B, ngang C, lên D rồi xả dốc. Tê ở đáy góc dưới phía thiết bị, "
        u"nắp xả cặn hướng về phía FCU."),
    3: (u"P-trap · xả cặn trước", u"Tê + 3 co 90° + nắp", u"P-trap, Tê và nắp xả cặn quay RA TRƯỚC",
        u"Như P-trap xả cặn sau nhưng Tê nằm ở góc đáy phía xa, nắp xả cặn hướng ra ngoài để thông "
        u"tắc từ phía trước."),
}


def trap_option(trap_type, a=150.0, b=200.0, c=150.0, d=200.0, slope=1.0, dia=27.0):
    def k(mm):
        return max(1.2, min(8.0, float(mm) / 50.0))

    tile, sub, title, when = _TRAP_TYPES[trap_type]
    up = 1.0 if trap_type == 1 else -1.0
    A, B, C, D, run = k(a), k(b), k(c), k(d), 3.5
    p1 = (A, 0.0, 0.0)
    p2 = (A, 0.0, up * B)
    p3 = (A + C, 0.0, up * B)
    p4 = (A + C, 0.0, up * (B - D))
    p5 = (A + C + run, 0.0, p4[2] - run * float(slope) / 100.0)
    chain = [(0.0, 0.0, 0.0), p1, p2, p3, p4, p5]
    stub = None
    if trap_type == 2:
        stub = (p2, (A - TRAP_STUB_MM / 50.0, 0.0, p2[2]))
    elif trap_type == 3:
        stub = (p3, (A + C + TRAP_STUB_MM / 50.0, 0.0, p3[2]))
    tee_at = stub[0] if stub else None
    paths = [("route", chain)] + ([("route", list(stub))] if stub else [])
    return {
        "kind": "trap", "key": "trap%d" % trap_type, "trap_type": trap_type,
        "tile": tile, "sub": sub, "title": title, "when": when,
        "pick": u"Chọn FCU/AHU (chọn nhiều được) trước khi mở hộp thoại, rồi bấm Vẽ bẫy.",
        "cond": u"Thiết bị có cổng xả nước ngưng đang mở. Nắp xả cặn lấy theo Routing Preferences.",
        "view": "oblique", "camera": (-0.45, -1.0, 0.45), "paths": paths, "chain": chain, "stub": stub,
        "fittings": [("tee" if p == tee_at else "elbow", p) for p in chain[1:5]],
        "dims": [("A", chain[0], p1, a), ("B", p1, p2, b), ("C", p2, p3, c), ("D", p3, p4, d)],
        "slope": slope, "radius": max(0.15, min(0.6, float(dia) / 100.0)), "radii": (0.3, 0.3),
    }


TRAP_OPTIONS = [trap_option(t) for t in (1, 2, 3)]


def ptrap_points(p1, outdir):
    """P-trap dưới chân ống đứng: cổng vào hướng lên, cổng ra ngang theo outdir, cùng cao độ p1."""
    x, y, z = float(p1[0]), float(p1[1]), float(p1[2])
    dx, dy = outdir

    def at(d, dz):
        return (round(x + dx * d, 4), round(y + dy * d, 4), round(z + dz, 4))

    return [at(0, 0.6), at(0, -0.9), at(0.9, -0.9), at(0.9, 0), at(1.6, 0)]


_SIPHON_LABELS = {"main": u"ỐNG NGANG", "branch": u"ỐNG ĐỨNG"}
_NEED_TRAP = u"Dự án phải có family Siphon / P-Trap."
_VERT = [(0, 0, 5.0), (0, 0, 0.6)]
_HORIZ = [(1.6, 0, 0), (8.0, 0, 0)]


def _siphon_convert(key, tile, sub, title, when, pick, clicks, ghosts):
    opt = _option(key, tile, sub, title, when, pick,
                  u"Ống đứng thẳng đứng, ống ngang nằm ngang. Phụ kiện ở đầu xa ống ngang được nối lại. "
                  + _NEED_TRAP,
                  [("main", _HORIZ), ("branch", _VERT)], [("trap", (0, 0, 0))],
                  _SIPHON_LABELS, clicks, radii=(0.25, 0.25))
    opt["ptrap"] = ((0, 0, 0), (1.0, 0.0))
    opt["ghosts"] = ghosts
    opt["camera"] = (-0.6, -1.0, 0.5)
    return opt


_PICK_SIPHON_MAIN = u"① Click ỐNG ĐỨNG chờ thoát → ② Click ỐNG CHÍNH ngang. Lặp liên tục, ESC để kết thúc."
_SIPHON_MAIN_COND = (u"Ống đứng lệch khỏi tim ống chính trên mặt bằng. Y hướng theo chiều dốc ống chính. "
                     + _NEED_TRAP + u" " + _NEED_WYE)
_SIPHON_RISER = [(0, 0, 5.0), (0, 0, 0.6)]


def _siphon_main(key, tile, sub, title, when, p1, outdir, route, elbows, main_len):
    x, y = p1
    opt = _option(key, tile, sub, title, when, _PICK_SIPHON_MAIN, _SIPHON_MAIN_COND,
                  [("main", [(0, 0, 0), (main_len, 0, 0)]),
                   ("branch", [(x, y, 5.0), (x, y, 0.6)]), ("route", route)],
                  [("wye", route[0])] + [("elbow", p) for p in elbows] + [("trap", (x, y, 0))],
                  {"main": u"ỐNG CHÍNH", "branch": u"ỐNG ĐỨNG"}, (("branch", 0.35), ("main", 0.1)),
                  radii=(0.30, 0.22), flow=True)
    opt["ptrap"] = ((x, y, 0), outdir)
    return opt


_S = 0.7071
SIPHON_OPTIONS = [
    _siphon_convert(
        "siphon_e90", u"Thay co 90°", u"Co 90° → Siphon",
        u"Thay co 90° giữa ống đứng và ống ngang bằng Siphon (P-trap)",
        u"Đã có ống đứng xuống, co 90°, ống ngang. Tool xóa co, đặt Siphon dưới chân ống đứng, dựng lại "
        u"ống ngang từ cổng ra Siphon.",
        u"① Click vào CO 90° cần thay. Lặp liên tục, ESC để kết thúc.",
        (("pt", (0, 0, 0)),), [[(0, 0, 1.2), (0, 0, 0), (1.6, 0, 0)]]),
    _siphon_convert(
        "siphon_e45", u"Thay 2 co 45°", u"2 co 45° → Siphon",
        u"Thay cặp 2 co 45° + đoạn xiên bằng Siphon (P-trap)",
        u"Đã có ống đứng, 2 co 45° nối qua đoạn xiên, ống ngang. Tool xóa 2 co và đoạn xiên, đặt Siphon "
        u"dưới chân ống đứng.",
        u"① Click CO 45° thứ nhất → ② Click CO 45° thứ hai. Lặp liên tục, ESC để kết thúc.",
        (("pt", (0, 0, 1.4)), ("pt", (1.4, 0, 0))), [[(0, 0, 2.2), (0, 0, 1.4), (1.4, 0, 0), (2.4, 0, 0)]]),
    _siphon_convert(
        "siphon_2pipes", u"Nối 2 ống", u"Ống đứng + ống ngang",
        u"Nối ống đứng với ống ngang bằng Siphon (P-trap)",
        u"Ống đứng và ống ngang chưa nối (hoặc đang nối bằng co). Tool đặt Siphon tại giao điểm, kéo ống "
        u"đứng xuống cổng vào và dựng lại ống ngang từ cổng ra.",
        u"① Click ống thứ nhất → ② Click ống thứ hai (đứng hay ngang trước đều được). ESC để kết thúc.",
        (("branch", 0.3), ("main", 0.6)), []),
    _siphon_main(
        "siphon_main45", u"Vào ống chính · 45°", u"Y + Siphon",
        u"Nối Siphon dưới ống đứng vào ống chính: Y 45° đi thẳng tới Siphon",
        u"Ống đứng chờ thoát lệch khỏi ống chính. Y 45° trên ống chính, đoạn xiên 45° thẳng vào cổng ra "
        u"Siphon dưới chân ống đứng.",
        (3.0, 3.0), (_S, -_S), [(6.0, 0, 0), (4.1314, 1.8686, 0)], [], 10.0),
    _siphon_main(
        "siphon_main90", u"Vào ống chính · 90°", u"Y + co 45° + Siphon",
        u"Nối Siphon vào ống chính: Y 45° + co 45° quay vuông góc",
        u"Y 45° gần chân ống đứng, đoạn xiên ngắn, co 45° quay vuông góc ống chính rồi vào cổng ra Siphon.",
        (3.0, 4.0), (0.0, -1.0), [(4.2, 0, 0), (3.0, 1.2, 0), (3.0, 2.4, 0)], [(3.0, 1.2, 0)], 9.0),
    _siphon_main(
        "siphon_main180", u"Vào ống chính · 180°", u"Y + co 45° + Siphon",
        u"Nối Siphon vào ống chính: Y 45° + co 45° hồi song song",
        u"Y đặt xa về hạ lưu, đoạn xiên 45° rồi co 45° chạy song song ngược về cổng ra Siphon.",
        (2.0, 3.0), (1.0, 0.0), [(8.34, 0, 0), (5.34, 3.0, 0), (3.6, 3.0, 0)], [(5.34, 3.0, 0)], 10.0),
]


SPRINKLER_TITLES = {1: u"Kép đứng trên ống", 2: u"Nhánh cứng + kép đứng", 3: u"Đoạn đứng + kép ngang"}
_SPRINKLER_SUB = {1: u"Tê + kép + ống mềm", 2: u"Tê + 2 co + kép", 3: u"Tê + 1 co + kép ngang"}
_SPRINKLER_WHEN = {
    1: u"Ống chính → tê lên → kép đứng → ống mềm → đầu phun. Click gần đầu hở ống chính thì dùng co lên.",
    2: u"Ống chính → tê lên → đứng H → co → ngang A → co lên → kép → ống mềm → đầu phun.",
    3: u"Ống chính → tê lên → đứng H → co ra ngang → kép ngang → ống mềm → đầu phun.",
}


def sprinkler_option(mode, rise=300.0, branch=300.0, arch=200.0, dia=25.0):
    def k(mm):
        return max(1.0, min(6.0, float(mm) / 100.0))

    H, A, V = k(rise), k(branch), k(arch)
    q = (3.0, 0.0, 0.0)
    up = (0.0, 0.0, 1.0)
    if mode == 1:
        rigid = [q, (3.0, 0.0, 0.9)]
        nipple = ((3.0, 0.0, 0.9), (3.0, 0.0, 1.6))
        side = 3.5
    elif mode == 2:
        rigid = [q, (3.0, 0.0, H), (3.0, A, H), (3.0, A, H + 0.8)]
        nipple = ((3.0, A, H + 0.8), (3.0, A, H + 1.5))
        side = A + 2.5
    else:
        rigid = [q, (3.0, 0.0, H), (3.0, 0.9, H)]
        nipple = ((3.0, 0.9, H), (3.0, 1.6, H))
        side = 3.5
    head = (3.0, side, -1.2)
    start = nipple[1]
    direction = (0.0, 1.0, 0.0) if mode == 3 else up
    p1 = tuple(s + d for s, d in zip(start, direction))
    p3 = (head[0], head[1], head[2] + 1.0)
    if mode == 3:
        flex = [start, p1, p3, head]
    else:
        crown = ((p1[0] + p3[0]) / 2.0, (p1[1] + p3[1]) / 2.0, max(p1[2], p3[2]) + V)
        flex = [start, p1, crown, p3, head]
    dims = []
    if mode != 1:
        dims.append(("H", rigid[0], rigid[1], rise))
    if mode == 2:
        dims.append(("A", rigid[1], rigid[2], branch))
    return {
        "kind": "sprinkler", "key": "flex%d" % mode, "mode": mode,
        "tile": SPRINKLER_TITLES[mode], "sub": _SPRINKLER_SUB[mode],
        "title": u"Ống mềm PCCC · " + SPRINKLER_TITLES[mode], "when": _SPRINKLER_WHEN[mode],
        "pick": u"① Click ĐẦU PHUN → ② Click vị trí lấy nhánh trên ỐNG CHÍNH. Lặp liên tục, ESC để kết thúc.",
        "cond": u"Ống chính thẳng, nằm ngang. Đầu phun có connector tròn hướng lên. H, A, độ vồng ≥ 100 mm.",
        "view": "oblique", "paths": [("main", [(0.0, 0.0, 0.0), (8.0, 0.0, 0.0)]),
                                     ("route", rigid + [nipple[1]]), ("branch", flex)],
        "rigid": rigid, "nipple": nipple, "flex": flex, "head": head, "tee": q, "dims": dims,
        "arch": arch, "fittings": [("tee", q)] + [("elbow", p) for p in rigid[1:-1]],
        "radii": (0.25, 0.25), "radius": max(0.12, min(0.25, float(dia) / 100.0)),
    }


SPRINKLER_OPTIONS = [sprinkler_option(m) for m in (1, 2, 3)]


def find_option(options, key):
    for opt in options:
        if opt["key"] == key:
            return opt
    return None
