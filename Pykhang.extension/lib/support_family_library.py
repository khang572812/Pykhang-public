# -*- coding: utf-8 -*-
"""REE support library shared by MepConfig and Support.

Loaded families are replaced only by reload(), which the user asks for one Family at a time.
"""
from __future__ import unicode_literals
import os
from pyrevit import revit, DB
import pk_resources

LIBRARY_DIR = pk_resources.HANGER_FAMILY_DIR

# Only list a family under a service it is intended to support.  Accessory
# parts such as the Chiller foam seats and the MultiSupport U-bolt are loaded
# by their owning command and must not appear as generic single hangers.
ROLE_FAMILIES = {
    'pipe': (
        'REE_Pipe_Hanger_Omega',
        'REE_Pipe_Hanger_UU',
        'REE_Pipe_Hanger_U_ThreadedRod',
        'REE_Pipe_Hanger_V_ThreadedRod',
        'REE_Pipe_U',
        'REE_Pipe_SKI',
    ),
    'duct': (
        'REE_Duct_Hanger_U_ThreadedRod',
        'REE_Duct_Hanger_V_ThreadedRod',
    ),
    'round_duct': (
        'REE_Duct_Hanger_U_ThreadedRod',
    ),
    'tray': (
        'REE_CableTray_Hanger_V_ThreadedRod',
    ),
}

_SINGLE_SUPPORT_FAMILIES = set(
    name for names in ROLE_FAMILIES.values() for name in names)


def library_files():
    if not os.path.isdir(LIBRARY_DIR):
        raise ValueError('Không tìm thấy thư viện REE: {}'.format(LIBRARY_DIR))
    return sorted(os.path.join(LIBRARY_DIR, name) for name in os.listdir(LIBRARY_DIR)
                  if name.lower().endswith('.rfa') and
                  os.path.splitext(name)[0] in _SINGLE_SUPPORT_FAMILIES)


def roles_of(name, choices=None):
    """Services a Family is offered for: the user's list from MEP Setting, else the library's own."""
    entry = (choices or {}).get(name)
    if isinstance(entry, dict) and isinstance(entry.get('roles'), list):
        return set(entry['roles'])
    return set(role for role, names in ROLE_FAMILIES.items() if name.lower() in [n.lower() for n in names])


def collect_symbols(doc, role=None, choices=None):
    symbols = []
    known = {}
    for symbol in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
        name = symbol.Family.Name
        if name not in known:
            known[name] = roles_of(name, choices)
        if (role in known[name] or (role is None and known[name])) and symbol.Category \
                and symbol.Category.CategoryType == DB.CategoryType.Model:
            symbols.append(symbol)
    return sorted(symbols, key=lambda s: (s.Family.Name, DB.Element.Name.__get__(s)))


class KeepExisting(DB.IFamilyLoadOptions):
    def OnFamilyFound(self, familyInUse, overwriteParameterValues):
        return False

    def OnSharedFamilyFound(self, sharedFamily, familyInUse, source, overwriteParameterValues):
        return False


def ensure_loaded(doc):
    """Load missing REE .rfa files only. No placement, no settings or file writes."""
    files = library_files()
    loaded = set(f.Name.lower() for f in DB.FilteredElementCollector(doc).OfClass(DB.Family))
    missing = [p for p in files if os.path.splitext(os.path.basename(p))[0].lower() not in loaded]
    result = dict(loaded=[], existing=len(files)-len(missing), errors=[])
    if not missing:
        return result
    with revit.TransactionGroup('[PYKHANG] Nạp thư viện REE', doc=doc):
        transaction = DB.Transaction(doc, 'Nạp Family REE còn thiếu')
        transaction.Start()
        try:
            for path in missing:
                sub = DB.SubTransaction(doc)
                sub.Start()
                try:
                    outcome = doc.LoadFamily(path, KeepExisting())
                    success = outcome[0] if isinstance(outcome, tuple) else outcome
                    if not success:
                        raise ValueError('Không nạp được hoặc Family đã tồn tại với tên nội bộ khác.')
                    sub.Commit()
                    result['loaded'].append(os.path.basename(path))
                except Exception as ex:
                    sub.RollBack()
                    result['errors'].append((os.path.basename(path), '{}'.format(ex)))
            if transaction.Commit() != DB.TransactionStatus.Committed:
                raise ValueError('Revit không commit được thư viện REE.')
        except Exception:
            if transaction.GetStatus() == DB.TransactionStatus.Started:
                transaction.RollBack()
            raise
    return result


class ReplaceLoaded(DB.IFamilyLoadOptions):
    def OnFamilyFound(self, familyInUse, overwriteParameterValues):
        overwriteParameterValues.Value = False
        return True

    def OnSharedFamilyFound(self, sharedFamily, familyInUse, source, overwriteParameterValues):
        source.Value = DB.FamilySource.Family
        overwriteParameterValues.Value = False
        return True


def library_path(name):
    """Path of the library file of a Family, or None when it is not a library Family."""
    path = pk_resources.family_path(LIBRARY_DIR, name)
    return path if name in _SINGLE_SUPPORT_FAMILIES and os.path.isfile(path) else None


def reload(doc, name):
    """Replace the project's definition of a library Family; instances already placed follow it."""
    transaction = DB.Transaction(doc, 'Nạp lại Family {}'.format(name))
    transaction.Start()
    try:
        outcome = doc.LoadFamily(library_path(name), ReplaceLoaded())
        if not (outcome[0] if isinstance(outcome, tuple) else outcome):
            raise ValueError('Revit báo Family trong dự án đã giống bản thư viện.')
        if transaction.Commit() != DB.TransactionStatus.Committed:
            raise ValueError('Revit không commit được.')
    finally:
        if transaction.GetStatus() == DB.TransactionStatus.Started:
            transaction.RollBack()
