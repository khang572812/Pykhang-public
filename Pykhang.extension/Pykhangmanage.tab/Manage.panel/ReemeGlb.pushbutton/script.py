# -*- coding: utf-8 -*-
"""Xuất view 3D đang mở sang GLB nén cho REEME BIM VIEW (màu theo view, UniqueId, tầng, hệ)."""
__title__ = u"Xuất\nREEME"
__author__ = "Pykhang"

import os
import shutil
import tempfile
import time

from pyrevit import DB, EXEC_PARAMS, forms, revit

import reeme_connections
import reeme_glb
import reeme_glb_revit
import settings_manager

TITLE = u"Xuất sang REEME"
TOOL = os.path.join(os.environ.get("APPDATA", ""), "Pykhang", "tools", "gltf-transform",
                    "node_modules", ".bin", "gltf-transform.cmd")


def _folder(saved):
    """Saved output folder; Shift+Click (or first run) asks again."""
    folder = saved.get("folder")
    if EXEC_PARAMS.config_mode or not folder or not os.path.isdir(folder):
        folder = forms.pick_folder(title=u"Chọn thư mục lưu GLB cho REEME")
    return folder or None


def _quality(saved):
    """Ask for the export quality label; None when the user closes the window."""
    labels = [label for label, _ in reeme_glb.QUALITY]
    message = u"Chất lượng hình khi xuất (Thấp: ống tròn, bu lông, U-bolt ít cạnh hơn, xuất nhanh hơn)"
    message += u"\n" + (u"Xuất lại toàn bộ" if EXEC_PARAMS.config_mode else
                        u"Tự cập nhật khi có dữ liệu cũ. Shift+Click để xuất lại toàn bộ.")
    if saved.get("quality") in labels:
        message += u"\nLần trước: {}".format(saved["quality"])
    return forms.CommandSwitchWindow.show(labels, message=message)


def _connections(doc, target, sources, stats):
    """Write <glb name>.connections.json beside the GLB; never fails the export. Returns a note."""
    try:
        try:
            path, count, skipped = reeme_connections.export_update(
                target, doc.Title, sources, stats["checkpoint"], stats)
        except Exception:
            path, count, skipped = reeme_connections.export(target, doc.Title, sources)
    except Exception as error:
        return u"\nKhông ghi được connections.json: {}".format(error)
    note = u"\nĐầu nối: {:,} cấu kiện MEP → {}".format(count, os.path.basename(path))
    if "conn_reused" in stats:
        note += u"\nKiểm tra đầu nối: đọc {:,} · dùng lại {:,} cấu kiện".format(
            stats["conn_read"], stats["conn_reused"])
        if not stats["conn_cached"]:
            note += u" · không lưu được bộ nhớ đệm"
    else:
        note += u"\nĐã đọc lại toàn bộ đầu nối."
    if skipped:
        note += u" (bỏ qua {:,} cấu kiện không đọc được đầu nối)".format(skipped)
    return note


def _export(doc, view, raw, target, quality, sources, stats):
    """Read geometry then compress, under a progress bar with Cancel.

    Returns (elements, triangles, compress error or None); raises reeme_glb_revit.Cancelled.
    sources receives the exported elements for the connections file.
    """
    with forms.ProgressBar(title=u"Đang đọc hình học từ Revit: {value}/{max_value} cấu kiện",
                           cancellable=True) as bar:
        def geometry(done, total):
            bar.update_progress(done, max(total, 1))
            return bar.cancelled

        elements, triangles = reeme_glb_revit.export_view(
            doc, view, raw, reeme_glb.quality_level(quality), progress=geometry, sources=sources, stats=stats)
        if not elements:
            return elements, triangles, None
        if not os.path.isfile(TOOL):
            return elements, triangles, u"chưa cài gltf-transform"
        bar.title = u"Đang nén GLB bằng Meshopt…"
        bar.indeterminate = True

        def compressing():
            bar.update_progress(1, 1)  # repaints and lets the Cancel click through
            return bar.cancelled

        return elements, triangles, reeme_glb_revit.compress_update(TOOL, raw, target, stats, cancelled=compressing)


def main():
    doc, view = revit.doc, revit.active_view
    if doc is None or not isinstance(view, DB.View3D) or view.IsTemplate:
        forms.alert(u"Mở một view 3D rồi bấm lại.", title=TITLE)
        return
    saved = settings_manager.load_settings("reeme_glb", {})
    folder = _folder(saved)
    if not folder:
        return
    quality = _quality(saved)
    if not quality:
        return
    saved.update(folder=folder, quality=quality)
    settings_manager.save_settings("reeme_glb", saved)
    target = os.path.join(folder, reeme_glb.output_name(doc.Title, view.Name, time.strftime("%Y%m%d-%H%M%S")))
    base, number = target[:-4], 1
    while os.path.exists(target):
        target = u"{}_{}.glb".format(base, number)
        number += 1
    raw = os.path.join(tempfile.gettempdir(), "pykhang_reeme_{}.glb".format(os.getpid()))
    started = time.time()
    sources, stats = [], {"incremental": True, "force_full": EXEC_PARAMS.config_mode}
    try:
        elements, triangles, error = _export(doc, view, raw, target, quality, sources, stats)
    except reeme_glb_revit.Cancelled:
        for path in (raw, target):
            if os.path.exists(path):
                os.remove(path)
        forms.alert(u"Đã hủy xuất GLB sau {:.0f} s. Không có file nào được tạo.".format(time.time() - started),
                    title=TITLE)
        return
    if not elements:
        os.remove(raw)
        forms.alert(u"View không có cấu kiện 3D nào để xuất.", title=TITLE)
        return
    note = u""
    if error:
        shutil.move(raw, target)
        note = u"\nChưa nén ({}). File vẫn mở được trong REEME, chỉ nặng hơn.".format(error)
    checkpoint = stats.get("checkpoint")
    if checkpoint is not None:
        try:
            checkpoint.Commit(target if error else raw, elements)
        except Exception as cache_error:
            stats["cache_error"] = unicode(cache_error)
        reason = {"first": u"lần đầu", "forced": u"theo yêu cầu", "view": u"view hoặc chất lượng thay đổi",
                  "session": u"thiếu lịch sử thay đổi", "dependencies": u"thay đổi thiết lập hoặc dữ liệu liên quan",
                  "invalid": u"không xác minh được dữ liệu cũ"}.get(checkpoint.Status)
        if reason:
            note += u"\nXuất toàn bộ ({})".format(reason)
        note += u"\nDùng lại: {:,} · Đọc mới: {:,}".format(checkpoint.Reused, elements - checkpoint.Reused)
    if stats.get("cache_error"):
        note += u"\nKhông lưu cập nhật: " + stats["cache_error"][:150]
    if not error:
        os.remove(raw)
    note += u"\nRevit {:.2f} s (lưới {:.2f} s, Properties {:.2f} s) · C# + Rust: {:,} lưới".format(
        stats["export"], stats["mesh"], stats["parameters"], stats["native"])
    note += u"\nLưới lớn chia nhỏ: {:,} · Lưới nhỏ: {:,} trong {:,} lô".format(
        stats["parallel"], stats["batched"], stats["batches"])
    note += u"\nProperties C#: {:,} cấu kiện · Dùng lại {:,} giá trị đã định dạng".format(
        stats["property_count"], stats["format_hits"])
    note += u"\nDùng lại mesh: {:,} cấu kiện · Giảm {:.2f} MB trước nén".format(
        stats["shared_meshes"], stats["saved_bytes"] / 1e6)
    if stats["pool_error"] is not None:
        note += u"\nKhông dùng chung hình học: " + stats["pool_error"][:160]
    if stats["property_fallback"] is not None:
        note += u"\nProperties dùng Python dự phòng: " + stats["property_fallback"][:160]
    if stats["fallback"] is not None:
        note += u"\nDùng Python dự phòng: " + stats["fallback"][:180]
    if "pack" in stats:
        pack = stats["pack"]
        note += u"\nMeshopt: nén mới {:,} khối · dùng lại {:,}".format(pack["encoded"], pack["reused"])
        triangles -= pack["removed"]
        note += u"\nV9.6: bỏ {:,} tam giác diện tích 0 · gộp {:,} đỉnh trùng".format(
            pack["removed"], pack["welded"])
        if not pack["cached"]:
            note += u" · không lưu được bộ nhớ đệm"
    elif "pack_error" in stats:
        note += u"\nNén lại toàn bộ: " + stats["pack_error"][:130]
    note += _connections(doc, target, sources, stats)
    forms.alert(u"{:,} cấu kiện · {:,} tam giác · {:.1f} MB · {:.0f} s · chất lượng {}\n{}{}".format(
        elements, triangles, os.path.getsize(target) / 1e6, time.time() - started, quality, target, note),
        title=TITLE)


main()
