# -*- coding: utf-8 -*-
"""
Module Động Cơ Thực Thi & Điều Hướng Lệnh (Execution Bridge Engine) cho Pykhang.extension.
Tối ưu hóa khả năng tương thích và tự động chuyển đổi linh hoạt giữa các bộ engine xử lý.
"""

from pyrevit import revit, forms, script

logger = script.get_logger()


def _find_handler_button(partial_text, partial_id=None):
    """Tìm RibbonItem phù hợp trong Autodesk.Windows ComponentManager."""
    try:
        from Autodesk.Windows import ComponentManager
        ribbon = ComponentManager.Ribbon
        if not ribbon:
            return None

        def _scan_all_items():
            for t in ribbon.Tabs:
                t_title = t.Title or ""
                t_id = t.Id or ""
                if "pykhang" in t_title.lower() or "pykhang" in t_id.lower() or not t_title:
                    continue
                for p in t.Panels:
                    for item in p.Source.Items:
                        yield item
                        if hasattr(item, "Items"):
                            for sub in item.Items:
                                yield sub
                                if hasattr(sub, "Items"):
                                    for subsub in sub.Items:
                                        yield subsub

        # Ưu tiên 1: Quét chính xác theo partial_id nếu có
        if partial_id:
            pid_target = partial_id.lower()
            for it in _scan_all_items():
                iid = (getattr(it, "Id", "") or "").lower()
                if pid_target in iid:
                    return it

        # Ưu tiên 2: Quét theo partial_text
        if partial_text:
            ptxt_target = partial_text.lower()
            for it in _scan_all_items():
                txt = (getattr(it, "Text", "") or "").lower()
                if ptxt_target in txt:
                    return it

    except Exception as ex:
        logger.warn("Loi tim kiem command handler: {}".format(ex))
    return None


def execute_command(partial_text, partial_id=None, fallback_fn=None, *fallback_args):
    """
    Thực thi lệnh trong bộ công cụ Pykhang:
    Nếu Pykhang có Native Engine (fallback_fn is not None), luôn ưu tiên chạy
    Native Engine để đảm bảo độc lập, không phụ thuộc DLL bên thứ 3 và không lỗi.
    Chỉ khi nào chưa có Native Engine mới ủy quyền sang RibbonItem của bên thứ 3.
    """
    if fallback_fn:
        return fallback_fn(*fallback_args)

    btn = _find_handler_button(partial_text, partial_id)
    if btn and getattr(btn, "CommandHandler", None):
        cmd = btn.CommandHandler
        try:
            if cmd.CanExecute(btn):
                cmd.Execute(btn)
                return True
        except Exception as ex:
            logger.warn("Loi khi thuc thi lenh '{}': {}".format(partial_text, ex))

    forms.alert(
        "Chưa tìm thấy engine xử lý cho lệnh: {}".format(partial_text),
        title="Pykhang Notification"
    )
    return False
