# -*- coding: utf-8 -*-
"""Explicit shared definitions, safe project binding and Family editing."""
from __future__ import unicode_literals
import clr
from System import Double
from Autodesk.Revit import DB
from manage_actions import atomic
import data_parameter


def definitions(app, path):
    previous = app.SharedParametersFilename
    try:
        app.SharedParametersFilename = path
        file = app.OpenSharedParameterFile()
        if file is None:
            raise ValueError('File không phải Shared Parameter hợp lệ.')
        return sorted([(g.Name,d) for g in file.Groups for d in g.Definitions],key=lambda r:(r[0],r[1].Name))
    finally:
        app.SharedParametersFilename = previous


def parsed(doc, parameter, text):
    storage = parameter.StorageType
    if storage == DB.StorageType.String:
        return text
    if storage == DB.StorageType.Integer:
        try: value = int(text)
        except (TypeError,ValueError): raise ValueError('Giá trị cần là số nguyên.')
        if value < -2147483648 or value > 2147483647:
            raise ValueError('Số nguyên vượt giới hạn Revit.')
        if parameter.Definition.GetDataType().Equals(DB.SpecTypeId.Boolean.YesNo) and value not in (0,1):
            raise ValueError('Yes/No nhận 0 hoặc 1.')
        return value
    if storage == DB.StorageType.Double:
        result = clr.Reference[Double]()
        if not DB.UnitFormatUtils.TryParse(doc.GetUnits(),parameter.Definition.GetDataType(),text,result):
            raise ValueError('Giá trị/đơn vị không hợp lệ theo Units của tài liệu.')
        return result.Value
    raise ValueError('Không hỗ trợ nhập giá trị mặc định cho tham số tham chiếu ElementId.')


def bind_model(doc, definition, categories, instance=True, selected=None, seed=None):
    if not categories:
        raise ValueError('Chọn ít nhất một Category.')
    if DB.SharedParameterElement.Lookup(doc,definition.GUID) is not None:
        raise ValueError('GUID này đã có trong project; không thay binding hiện hữu.')
    iterator = doc.ParameterBindings.ForwardIterator()
    while iterator.MoveNext():
        if iterator.Key.Name == definition.Name:
            raise ValueError('Tên tham số đã có trong project; không tạo tên trùng.')
    cats = doc.Application.Create.NewCategorySet()
    ids = set()
    for category in categories:
        if not category.AllowsBoundParameters:
            raise ValueError('Category không cho phép binding.')
        cats.Insert(category)
        ids.add(int(category.Id.Value))
    targets = {}
    for element in selected or []:
        if element.Category and int(element.Category.Id.Value) in ids:
            target = element if instance else doc.GetElement(element.GetTypeId())
            if target is None:
                raise ValueError('Đối tượng được chọn không có Type hợp lệ.')
            targets[target.UniqueId] = target
    if seed is not None and not targets:
        raise ValueError('Muốn ghi giá trị ban đầu, cần chọn đối tượng thuộc Category đã chọn.')
    expected = {}
    def apply():
        create = doc.Application.Create
        binding = create.NewInstanceBinding(cats) if instance else create.NewTypeBinding(cats)
        if not doc.ParameterBindings.Insert(definition,binding,DB.GroupTypeId.Data):
            raise ValueError('Revit từ chối binding Shared Parameter.')
        doc.Regenerate()
        if seed is not None:
            for uid in targets:
                p = doc.GetElement(uid).get_Parameter(definition.GUID)
                if p is None or p.IsReadOnly:
                    raise ValueError('Không ghi được tham số mới cho đối tượng đã chọn.')
                expected[uid] = parsed(doc,p,seed)
                p.Set(expected[uid])
        return len(ids)
    def verify(count):
        shared = DB.SharedParameterElement.Lookup(doc,definition.GUID)
        if shared is None:
            raise ValueError('Không tìm thấy Shared Parameter sau Commit.')
        bound = doc.ParameterBindings.get_Item(shared.GetDefinition())
        if not isinstance(bound,DB.InstanceBinding if instance else DB.TypeBinding) or set(int(c.Id.Value) for c in bound.Categories)!=ids:
            raise ValueError('Binding sau Commit không đúng phương án.')
        for uid,value in expected.items():
            if not data_parameter._same(data_parameter.value(doc.GetElement(uid).get_Parameter(definition.GUID)),value):
                raise ValueError('Giá trị Shared Parameter sau Commit không đúng.')
    return atomic(doc,'Shared Parameter cho Model',apply,verify)


def add_family_parameter(doc, definition, instance=True, seed=None, definition_file=None):
    manager = doc.FamilyManager
    for p in manager.Parameters:
        if p.Definition.Name==definition.Name or (p.IsShared and p.GUID==definition.GUID):
            raise ValueError('Family đã có tên hoặc GUID này; giữ nguyên tham số cũ.')
    old_type = manager.CurrentType
    expected = {}
    def apply():
        p = manager.AddParameter(definition,DB.GroupTypeId.Data,instance)
        if seed is not None:
            types = list(manager.Types)
            if not types:
                raise ValueError('Family chưa có Type để gán giá trị mặc định.')
            value = parsed(doc,p,seed)
            for typ in types:
                manager.CurrentType = typ
                manager.Set(p,value)
                expected[typ.Name] = value
            if old_type is not None: manager.CurrentType = old_type
        return len(expected)
    def verify(count):
        p = next((p for p in manager.Parameters if p.IsShared and p.GUID==definition.GUID),None)
        if p is None or p.IsInstance!=instance:
            raise ValueError('Không xác minh được tham số Family sau Commit.')
        for typ in manager.Types:
            if typ.Name in expected:
                if p.StorageType==DB.StorageType.String: actual=typ.AsString(p) or ''
                elif p.StorageType==DB.StorageType.Double: actual=typ.AsDouble(p)
                else: actual=typ.AsInteger(p)
                if not data_parameter._same(actual,expected[typ.Name]):
                    raise ValueError('Giá trị mặc định Family không đúng sau Commit.')
    previous = doc.Application.SharedParametersFilename
    try:
        # FamilyManager resolves the external GUID through the active definition file.
        if definition_file: doc.Application.SharedParametersFilename = definition_file
        return atomic(doc,'Shared Parameter cho Family',apply,verify)
    finally:
        doc.Application.SharedParametersFilename = previous


class PreserveFamilyValues(DB.IFamilyLoadOptions):
    def OnFamilyFound(self,familyInUse,overwriteParameterValues):
        overwriteParameterValues.Value=False
        return True
    def OnSharedFamilyFound(self,sharedFamily,familyInUse,source,overwriteParameterValues):
        return False


def edit_loaded_family(doc, family, definition, instance=True, seed=None, definition_file=None):
    if not family.IsEditable or family.IsInPlace:
        raise ValueError('Family này không hỗ trợ EditFamily.')
    edited = doc.EditFamily(family)
    group = DB.TransactionGroup(doc,'Pykhang · Shared Parameter cho Family')
    try:
        add_family_parameter(edited,definition,instance,seed,definition_file)
        group.Start()
        loaded = edited.LoadFamily(doc,PreserveFamilyValues())
        if loaded is None:
            raise ValueError('Không nạp lại được Family; giữ nguyên project.')
        loaded_id = loaded.Id
        edited.Close(False)
        edited = None
        # Inspect the reloaded definition, including unused Families/Types.
        probe = doc.EditFamily(doc.GetElement(loaded_id))
        try:
            found = next((p for p in probe.FamilyManager.Parameters if p.IsShared and p.GUID==definition.GUID),None)
            if found is None or found.IsInstance!=instance:
                raise ValueError('Family nạp lại thiếu tham số đúng GUID/phạm vi.')
        finally: probe.Close(False)
        if group.Assimilate()!=DB.TransactionStatus.Committed:
            raise ValueError('Không hoàn tất Undo của Family.')
        return True
    except Exception:
        if group.GetStatus()==DB.TransactionStatus.Started: group.RollBack()
        raise
    finally:
        group.Dispose()
        if edited is not None: edited.Close(False)
