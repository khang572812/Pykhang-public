# -*- coding: utf-8 -*-
"""Xuất view 3D đang mở trực tiếp sang REEMEBIM v1 (.reemebim) cho REEME BIM VIEW."""
__title__ = u"Xuất\nREEMEBIM"
__author__ = "Pykhang"

import os
import tempfile
import time

from pyrevit import DB, EXEC_PARAMS, forms, revit

import reeme_bim
import reeme_bim_revit
import reeme_connections
import reeme_glb
import reeme_glb_revit
import settings_manager

TITLE = u"Xuất REEMEBIM v1"


def _folder(saved):
    """Saved output folder; Shift+Click (or first run) asks again."""
    folder = saved.get("folder")
    if not folder:
        folder = settings_manager.load_settings("reeme_glb", {}).get("folder")
    if EXEC_PARAMS.config_mode or not folder or not os.path.isdir(folder):
        folder = forms.pick_folder(title=u"Chọn thư mục lưu file .reemebim cho REEME")
    return folder or None


def _quality(saved):
    """Ask for the export quality label; None when the user closes the window."""
    labels = [label for label, _ in reeme_glb.QUALITY]
    message = u"Chất lượng hình khi xuất REEMEBIM (Thấp: ống tròn, bu lông ít cạnh hơn, xuất nhanh hơn)"
    message += u"\n" + (u"Xuất lại toàn bộ" if EXEC_PARAMS.config_mode else
                        u"Tự cập nhật khi có dữ liệu cũ. Shift+Click để xuất lại toàn bộ.")
    if saved.get("quality") in labels:
        message += u"\nLần trước: {}".format(saved["quality"])
    return forms.CommandSwitchWindow.show(labels, message=message)


def _connections(doc, target, sources, stats):
    """Write <reemebim name>.connections.json beside the .reemebim file; never fails export."""
    try:
        try:
            path, count, skipped = reeme_connections.export_update(
                target, doc.Title, sources, stats["checkpoint"], stats)
        except Exception:
            path, count, skipped = reeme_connections.export(target, doc.Title, sources)
    except Exception as error:
        return u"\nKhông ghi được connections.json: {}".format(error)
    note = u"\nĐầu nối: {:,} cấu kiện MEP → {}".format(count, os.path.basename(path))
    if skipped:
        note += u" (bỏ qua {:,} cấu kiện không đọc được đầu nối)".format(skipped)
    return note


def _export(doc, view, raw_glb, target, cli, quality, sources, stats):
    """Read Revit view into raw GLB, then package into verified REEMEBIM v1."""
    with forms.ProgressBar(title=u"Đang đọc hình học từ Revit: {value}/{max_value} cấu kiện",
                           cancellable=True) as bar:
        def geometry(done, total):
            bar.update_progress(done, max(total, 1))
            return bar.cancelled

        elements, triangles = reeme_glb_revit.export_view(
            doc, view, raw_glb, reeme_glb.quality_level(quality),
            progress=geometry, sources=sources, stats=stats)
        if not elements:
            return elements, triangles, None

        bar.title = u"Đang đóng gói REEMEBIM v1: {value}/{max_value}"

        def pack_progress(phase, done, total):
            if total > 0:
                bar.title = u"{}: {{value}}/{{max_value}}".format(phase)
                bar.update_progress(done, total)
            else:
                bar.indeterminate = True
                bar.update_progress(1, 1)

        def cancelled():
            bar.update_progress(1, 1)
            return bar.cancelled

        summary = reeme_bim_revit.pack_reemebim(
            cli, raw_glb, target, os.path.basename(target),
            progress=pack_progress, cancelled=cancelled)
        return elements, triangles, summary


def main():
    doc, view = revit.doc, revit.active_view
    if doc is None or not isinstance(view, DB.View3D) or view.IsTemplate:
        forms.alert(u"Mở một view 3D rồi bấm lại.", title=TITLE)
        return

    cli = reeme_bim.find_cli()
    if not cli:
        forms.alert(
            u"Chưa tìm thấy reeme-bim.exe.\n"
            u"Chạy .\\viewer\\reemebim-cli\\build.ps1 -InstallPykhang từ repo REEME BIM VIEW "
            u"để cài vào %APPDATA%\\Pykhang\\tools\\reeme-bim\\v1\\reeme-bim.exe.",
            title=TITLE)
        return

    saved = settings_manager.load_settings("reeme_bim", {})
    folder = _folder(saved)
    if not folder:
        return
    quality = _quality(saved)
    if not quality:
        return
    saved.update(folder=folder, quality=quality)
    settings_manager.save_settings("reeme_bim", saved)

    filename = reeme_bim.output_name(doc.Title, view.Name, time.strftime("%Y%m%d-%H%M%S"))
    target = reeme_bim.unique_target_path(folder, filename)
    raw_glb = os.path.join(tempfile.gettempdir(), "pykhang_reemebim_raw_{}.glb".format(os.getpid()))
    started = time.time()
    sources, stats = [], {"incremental": True, "force_full": EXEC_PARAMS.config_mode}
    try:
        elements, triangles, summary = _export(doc, view, raw_glb, target, cli, quality, sources, stats)
    except reeme_glb_revit.Cancelled:
        for path in (raw_glb, target):
            if os.path.exists(path):
                os.remove(path)
        forms.alert(u"Đã hủy xuất REEMEBIM sau {:.0f} s. Không có file nào được tạo.".format(time.time() - started),
                    title=TITLE)
        return
    except Exception as error:
        if os.path.exists(raw_glb):
            os.remove(raw_glb)
        forms.alert(u"Không xuất được REEMEBIM.\n{}".format(error), title=TITLE)
        return

    if not elements:
        if os.path.exists(raw_glb):
            os.remove(raw_glb)
        forms.alert(u"View không có cấu kiện 3D nào để xuất.", title=TITLE)
        return

    raw_mb = os.path.getsize(raw_glb) / 1e6 if os.path.exists(raw_glb) else 0.0
    checkpoint = stats.get("checkpoint")
    if checkpoint is not None:
        try:
            checkpoint.Commit(raw_glb, elements)
        except Exception as cache_error:
            stats["cache_error"] = unicode(cache_error)
    if os.path.exists(raw_glb):
        os.remove(raw_glb)

    counts = (summary or {}).get("manifest", {}).get("counts", {})
    meshes = counts.get("meshes", 0)
    instances = counts.get("instances", 0)
    note = u"\nĐóng gói REEMEBIM v1: {:,} mesh dùng chung · {:,} instance (từ {:.1f} MB GLB thô)".format(
        meshes, instances, raw_mb)
    if checkpoint is not None:
        note += u"\nCập nhật Revit: dùng lại {:,} · đọc mới {:,}".format(
            checkpoint.Reused, elements - checkpoint.Reused)
    note += _connections(doc, target, sources, stats)

    forms.alert(
        u"{:,} cấu kiện · {:,} tam giác · {:.1f} MB · {:.0f} s · chất lượng {}\n{}{}".format(
            elements, triangles, os.path.getsize(target) / 1e6, time.time() - started, quality, target, note),
        title=TITLE)


main()
