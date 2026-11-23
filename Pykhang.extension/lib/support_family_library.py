# -*- coding: utf-8 -*-
"""REE support library shared by MepConfig and Support. Never replace loaded families."""
from __future__ import unicode_literals
import os
from pyrevit import revit, DB

LIBRARY_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..',
    'Pykhang.tab', 'GEN.panel', 'Support.pushbutton', 'family'))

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


def is_ree_name(name):
    return (name or '').strip().upper().startswith('REE')


def library_files():
    if not os.path.isdir(LIBRARY_DIR):
        raise ValueError('Không tìm thấy thư viện REE: {}'.format(LIBRARY_DIR))
    return sorted(os.path.join(LIBRARY_DIR, name) for name in os.listdir(LIBRARY_DIR)
                  if name.lower().endswith('.rfa') and
                  os.path.splitext(name)[0] in _SINGLE_SUPPORT_FAMILIES)


def collect_symbols(doc, role=None):
    if role is None:
        names = _SINGLE_SUPPORT_FAMILIES
    else:
        names = set(ROLE_FAMILIES.get(role, ()))
    allowed = set(os.path.splitext(os.path.basename(p))[0].lower()
                  for p in library_files()) & set(name.lower() for name in names)
    symbols = [s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol)
               if is_ree_name(s.Family.Name) and s.Family.Name.lower() in allowed
               and s.Category and s.Category.CategoryType == DB.CategoryType.Model]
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
