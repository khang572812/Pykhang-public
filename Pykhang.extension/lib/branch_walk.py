# -*- coding: utf-8 -*-
"""Duyệt nhánh MEP qua kết nối (thuần, không import Revit).

Dùng cho "dời cả nhánh": từ một phần tử, gom mọi phần tử nối liền về một phía.
"""

OK = "ok"
TOO_BIG = "too_big"
LOOP = "loop"


def collect_branch(start_id, neighbors, blocked_ids=(), limit=200):
    """BFS từ start_id theo neighbors(id) -> iterable id.

    Trả (status, ids):
    - OK: ids = mọi phần tử nối liền (gồm start_id), thứ tự duyệt.
    - LOOP: nhánh chạm phần tử trong blocked_ids (vòng kín về phía đứng yên); ids = đường đã duyệt.
    - TOO_BIG: vượt limit phần tử (thường là đang chọn phía ống chính).
    """
    blocked = set(blocked_ids)
    if start_id in blocked:
        return LOOP, [start_id]
    seen = set([start_id])
    order = [start_id]
    queue = [start_id]
    while queue:
        cur = queue.pop(0)
        for nxt in neighbors(cur):
            if nxt in seen:
                continue
            if nxt in blocked:
                return LOOP, order
            seen.add(nxt)
            order.append(nxt)
            if len(order) > limit:
                return TOO_BIG, order
            queue.append(nxt)
    return OK, order


def find_joint_chain(a_id, b_id, neighbors, is_passable, max_len=5):
    """Chuỗi phần tử nối a với b (để thay kiểu nối cũ).

    Chỉ đi qua phần tử is_passable(id) (phụ kiện 2 đầu, đoạn ống ngắn) và mỗi phần tử
    trung gian chỉ được nối đúng 2 phía. Trả list id trung gian ([] = a, b nối thẳng),
    None nếu a, b không nối với nhau theo cách đó (vd qua tê có nhánh thứ ba).
    """
    if a_id == b_id:
        return None
    prev = {a_id: None}
    queue = [a_id]
    while queue:
        cur = queue.pop(0)
        for nxt in neighbors(cur):
            if nxt in prev:
                continue
            if nxt == b_id:
                chain = []
                node = cur
                while node != a_id:
                    chain.append(node)
                    node = prev[node]
                return list(reversed(chain))
            if nxt == a_id or not is_passable(nxt) or len(set(neighbors(nxt))) > 2:
                continue
            depth, node = 1, cur
            while node != a_id:
                depth, node = depth + 1, prev[node]
            if depth > max_len:
                continue
            prev[nxt] = cur
            queue.append(nxt)
    return None


def connected_pairs(ids, neighbors):
    """Các cặp (a, b) với a < b đang nối nhau bên trong tập ids (để hậu kiểm sau khi dời)."""
    inside = set(ids)
    pairs = set()
    for a in ids:
        for b in neighbors(a):
            if b in inside and a != b:
                pairs.add((min(a, b), max(a, b)))
    return sorted(pairs)
