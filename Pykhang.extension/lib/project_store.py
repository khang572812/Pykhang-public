# -*- coding: utf-8 -*-
"""Lưu dữ liệu JSON theo dự án trong ProjectInformation (ExtensibleStorage), theo khoá.

Mọi người mở model dùng chung dữ liệu này (khác settings_manager lưu theo máy).
IronPython 2.7; import Revit trễ để module nạp được khi test.
"""
import json

SCHEMA_GUID = "6b1f3c2e-8d4a-4f7e-9c51-2a7e5d0b9f13"
SCHEMA_NAME = "PykhangProjectStore"


def _schema(create=False):
    from System import Guid, String
    from Autodesk.Revit.DB.ExtensibleStorage import Schema, SchemaBuilder, AccessLevel
    schema = Schema.Lookup(Guid(SCHEMA_GUID))
    if schema is None and create:
        builder = SchemaBuilder(Guid(SCHEMA_GUID))
        builder.SetSchemaName(SCHEMA_NAME)
        builder.SetReadAccessLevel(AccessLevel.Public)
        builder.SetWriteAccessLevel(AccessLevel.Public)
        builder.AddSimpleField("Payload", String)
        schema = builder.Finish()
    return schema


def _read_all(doc):
    from System import String
    schema = _schema()
    if schema is None or doc is None or doc.IsFamilyDocument:
        return {}
    entity = doc.ProjectInformation.GetEntity(schema)
    if not entity.IsValid():
        return {}
    data = json.loads(entity.Get[String]("Payload"))
    return data if isinstance(data, dict) else {}


def load(doc, key, default=None):
    try:
        value = _read_all(doc).get(key)
        return value if value is not None else default
    except Exception:
        return default


def save(doc, key, value, tx_name=u"[PYKHANG] Lưu dữ liệu dự án"):
    """Ghi value vào khoá key. Trả None hoặc chuỗi lỗi."""
    from System import String
    from Autodesk.Revit.DB import Transaction, TransactionStatus
    from Autodesk.Revit.DB.ExtensibleStorage import Entity
    from duct_joint_json import dumps_ascii
    try:
        data = _read_all(doc)
        data[key] = value
        t = Transaction(doc, tx_name)
        t.Start()
        try:
            entity = Entity(_schema(True))
            entity.Set[String]("Payload", dumps_ascii(data, sort_keys=True))
            doc.ProjectInformation.SetEntity(entity)
            if t.Commit() != TransactionStatus.Committed:
                return u"Revit không ghi được dữ liệu dự án."
        except Exception:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
            raise
        return None
    except Exception as ex:
        return u"{}".format(ex)
