# -*- coding: utf-8 -*-
"""Xuất CAD/PDF từ Sheet/View với bộ xử lý DWG riêng của Pykhang."""
__title__ = u"Xuất\nCAD/PDF"
__author__ = "Pykhang"

import os
import hashlib
import clr
from pyrevit import revit, DB, UI, forms, script
import settings_manager


def main():
    if revit.doc is None:
        forms.alert(u"Mở project Revit trước khi xuất.", title=u"Xuất CAD/PDF")
        return
    if str(revit.doc.Application.VersionNumber) != "2025":
        forms.alert(u"Bộ xuất này được biên dịch cho Revit 2025.", title=u"Xuất CAD/PDF")
        return
    extension = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    library = os.path.join(extension, "lib", "cad_pdf")
    for name in ("ACadSharp.dll", "Pykhang.CadPdf.Core.dll"):
        path = os.path.join(library, name)
        if not os.path.isfile(path):
            raise IOError(u"Thiếu thư viện: {}".format(path))
    # Load the core from bytes so rebuilding it does not require unloading Revit.
    # Reflection keeps this assembly separate from any previously loaded revision.
    clr.AddReferenceToFileAndPath(os.path.join(library, "ACadSharp.dll"))
    from System import Array, Object, AppDomain
    from System.IO import File
    from System.Reflection import Assembly
    core_path = os.path.join(library, "Pykhang.CadPdf.Core.dll")
    raw = File.ReadAllBytes(core_path)
    with open(core_path, "rb") as core_file:
        digest = hashlib.sha256(core_file.read()).hexdigest()
    cache_key = "Pykhang.CadPdf.Core." + digest
    assembly = AppDomain.CurrentDomain.GetData(cache_key)
    if assembly is None:
        assembly = Assembly.Load(raw)
        AppDomain.CurrentDomain.SetData(cache_key, assembly)
    runner = assembly.GetType("Pykhang.CadPdf.BatchExportRunner")
    pipeline = assembly.GetType("Pykhang.CadPdf.ExportPipeline")
    from System.Reflection import TargetInvocationException

    def call(owner, name, *args):
        # Reflection wraps core errors; show the core's own message, not the wrapper's.
        try:
            return owner.GetMethod(name).Invoke(None, Array[Object](list(args)))
        except TargetInvocationException as exc:
            inner = exc.InnerException
            raise Exception(inner.Message if inner is not None else exc.Message)

    saved = settings_manager.load_settings("cad_pdf_export", {})
    window = call(runner, "CreateWindow", __revit__)
    window.RestoreUiState(saved.get("ui", ""))
    if window.ShowDialog() != True:
        return
    settings_manager.save_settings("cad_pdf_export", {"ui": window.CaptureUiState()})
    report = call(runner, "RunExport", __revit__, window)
    summary = call(pipeline, "Summary", report, window.Choice == "pdf")
    script.get_output().print_md(u"## Pykhang — Xuất CAD/PDF")
    print(summary)
    answer = forms.alert(summary, title=u"Pykhang — Xuất CAD/PDF",
                         options=[u"Đóng", u"Mở thư mục"] if report.Files.Count else [u"Đóng"])
    if answer == u"Mở thư mục":
        os.startfile(window.Options.OutputFolder)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        script.get_logger().exception("CAD/PDF export failed")
        forms.alert(u"Không xuất được CAD/PDF:\n{}".format(exc), title=u"Xuất CAD/PDF")
