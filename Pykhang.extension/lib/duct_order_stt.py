# -*- coding: utf-8 -*-
"""Revit adapter for the order STT: 10_STT binding, tag family and value writes.

All functions that change the model expect an open Transaction (the drawing's
single Undo group). Pure decisions live in duct_order_drawing (stt_write_plan).
"""
from __future__ import unicode_literals
import os

import clr
from System import Guid
from Autodesk.Revit import DB

import duct_order_drawing as drawing
import shared_parameter
import pk_resources

EXT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHARED_FILE = pk_resources.SHARED_PARAMETERS_FILE
TAG_FAMILY_FILE = pk_resources.family_path(pk_resources.ANNOTATION_FAMILY_DIR, drawing.STT_TAG_FAMILY)
GUID = Guid(drawing.STT_PARAM_GUID)


def _categories(doc):
    cats = []
    for name in drawing.STT_CATEGORIES:
        cat = doc.Settings.Categories.get_Item(getattr(DB.BuiltInCategory, name))
        if cat is None:
            raise ValueError('Dự án không có category {}.'.format(name))
        cats.append(cat)
    return cats


def _binding_by_name(doc):
    iterator = doc.ParameterBindings.ForwardIterator()
    while iterator.MoveNext():
        if iterator.Key is not None and iterator.Key.Name == drawing.STT_PARAM_NAME:
            return iterator.Key, iterator.Current
    return None, None


def binding_state(doc):
    """Read-only: 'complete', 'partial' or 'missing'. Raises when 10_STT has a foreign GUID."""
    defn, binding = _binding_by_name(doc)
    if defn is None:
        return 'missing'
    shared = DB.SharedParameterElement.Lookup(doc, GUID)
    if shared is None or shared.GetDefinition().Id != defn.Id:
        raise ValueError('Tham số {} trong dự án không cùng GUID với family tag STT; '
                         'không tự thay binding.'.format(drawing.STT_PARAM_NAME))
    if not isinstance(binding, DB.InstanceBinding):
        raise ValueError('Tham số {} đang là Type Parameter; cần Instance.'.format(drawing.STT_PARAM_NAME))
    if any(not binding.Categories.Contains(cat) for cat in _categories(doc)):
        return 'partial'
    return 'complete'


def ensure_binding(doc):
    """Bind 10_STT (fixed GUID from the extension's shared file) on Duct + Duct Fitting."""
    state = binding_state(doc)
    if state == 'complete':
        return False
    cats = _categories(doc)
    if state == 'partial':
        defn, binding = _binding_by_name(doc)
        for cat in cats:
            if not binding.Categories.Contains(cat):
                binding.Categories.Insert(cat)
        if not doc.ParameterBindings.ReInsert(defn, binding, DB.GroupTypeId.Data):
            raise ValueError('Revit từ chối mở rộng binding {}.'.format(drawing.STT_PARAM_NAME))
        return True
    if not os.path.isfile(SHARED_FILE):
        raise ValueError('Thiếu file shared parameter: {}'.format(SHARED_FILE))
    definition = None
    for _group, item in shared_parameter.definitions(doc.Application, SHARED_FILE):
        if item.Name == drawing.STT_PARAM_NAME:
            definition = item
    if definition is None or definition.GUID != GUID:
        raise ValueError('File shared parameter không có {} đúng GUID.'.format(drawing.STT_PARAM_NAME))
    cat_set = doc.Application.Create.NewCategorySet()
    for cat in cats:
        cat_set.Insert(cat)
    binding = doc.Application.Create.NewInstanceBinding(cat_set)
    if not doc.ParameterBindings.Insert(definition, binding, DB.GroupTypeId.Data):
        raise ValueError('Revit từ chối binding {}.'.format(drawing.STT_PARAM_NAME))
    doc.Regenerate()
    return True


def tag_symbol(doc):
    """Return the active STT tag type, loading the bundled family when the project lacks it."""
    symbols = [s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol)
               if s.FamilyName == drawing.STT_TAG_FAMILY]
    if not symbols:
        if not os.path.isfile(TAG_FAMILY_FILE):
            raise ValueError('Thiếu family tag: {}'.format(TAG_FAMILY_FILE))
        family_ref = clr.Reference[DB.Family]()
        if not doc.LoadFamily(TAG_FAMILY_FILE, family_ref) or family_ref.Value is None:
            raise ValueError('Không nạp được family {}.'.format(drawing.STT_TAG_FAMILY))
        symbols = [doc.GetElement(i) for i in family_ref.Value.GetFamilySymbolIds()]
    if not symbols:
        raise ValueError('Family {} không có type nào.'.format(drawing.STT_TAG_FAMILY))
    symbol = sorted(symbols, key=lambda s: s.Id.Value)[0]
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()
    return symbol


def read(element):
    """Current 10_STT text, '' when unbound or empty."""
    param = element.get_Parameter(GUID) if element is not None else None
    if param is None or param.StorageType != DB.StorageType.String:
        return ''
    return (param.AsString() or '').strip()


def write(doc, writes):
    """Set 10_STT on each member id -> text; caller has bound the parameter."""
    for key, text in writes.items():
        element = doc.GetElement(DB.ElementId(int(key)))
        param = element.get_Parameter(GUID) if element is not None else None
        if param is None or param.IsReadOnly:
            raise ValueError('Không ghi được {} cho cấu kiện {}.'.format(drawing.STT_PARAM_NAME, key))
        param.Set(text)


def create_tag(doc, symbol, view, element, point):
    return DB.IndependentTag.Create(doc, symbol.Id, view.Id, DB.Reference(element), False,
                                    DB.TagOrientation.Horizontal, point)


def tagged_ids(tag):
    return set(i.Value for i in tag.GetTaggedLocalElementIds())
