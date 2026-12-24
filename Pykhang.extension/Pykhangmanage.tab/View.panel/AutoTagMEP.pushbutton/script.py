# -*- coding: utf-8 -*-
"""Mở AutoTag MEP bằng lõi C# chạy trên Revit 2025."""
import os

import clr
from pyrevit import forms, revit, script
from System import AppDomain, Array, BitConverter, Object
from System.IO import File
from System.Reflection import Assembly, TargetInvocationException

import settings_manager


TITLE = u"AutoTag MEP"


def main():
    doc = revit.doc
    if doc is None or str(doc.Application.VersionNumber) != "2025":
        forms.alert(u"Mở dự án trong Revit 2025 để dùng AutoTag MEP.", title=TITLE)
        return

    extension = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    core_path = os.path.join(extension, "lib", "auto_tag", "Pykhang.AutoTag.Core.dll")
    if not os.path.isfile(core_path):
        forms.alert(u"Thiếu thư viện AutoTag MEP:\n{}".format(core_path), title=TITLE)
        return

    # Hash the same bytes passed to Load so a rebuild can be picked up next run.
    clr.AddReference("System.Security.Cryptography")
    from System.Security.Cryptography import SHA256

    raw = File.ReadAllBytes(core_path)
    sha = SHA256.Create()
    try:
        cache_key = "Pykhang.AutoTag.Core." + BitConverter.ToString(sha.ComputeHash(raw))
    finally:
        sha.Dispose()
    domain = AppDomain.CurrentDomain
    assembly = domain.GetData(cache_key)
    if assembly is None:
        assembly = Assembly.Load(raw)
        domain.SetData(cache_key, assembly)

    settings_key = "auto_tag_mep_" + str(doc.ActiveView.ViewType)
    saved = settings_manager.load_settings(settings_key, {}).get("layout")
    if not isinstance(saved, basestring):
        saved = None
    run = assembly.GetType("Pykhang.AutoTag.Command", True).GetMethod("Run")
    try:
        updated = run.Invoke(None, Array[Object]([__revit__, saved]))
    except TargetInvocationException as exc:
        if exc.InnerException is not None:
            raise exc.InnerException
        raise
    if updated is not None:
        settings_manager.save_settings(settings_key, {"layout": unicode(updated)})


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        script.get_logger().exception("AutoTag MEP failed")
        forms.alert(u"Không chạy được AutoTag MEP:\n{}".format(exc), title=TITLE)
