# -*- coding: utf-8 -*-
"""Single place for bundled Pykhang resources (families, Excel templates).

Layout under ``Pykhang.extension/resources``:
    Pykhang_SharedParameters.txt   shared parameter file
    families/annotation/           tag families (PK_*)
    families/supports/hangers/     REE single hangers (MEP Setting, Support)
    families/supports/multi/       REE multi/chiller frames, foam seats, U-bolt
    templates/                     Excel templates the tools fill in (never edited in place)
    reference/                     source workbooks kept for provenance/samples

Naming: folders and Excel files are lowercase ASCII snake_case.  Family files
keep their family name (REE_*, PK_*) because Revit uses the file name as the
family name; renaming them would load duplicate families into old projects.
"""
from __future__ import unicode_literals
import os

EXT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESOURCES_DIR = os.path.join(EXT_ROOT, 'resources')

SHARED_PARAMETERS_FILE = os.path.join(RESOURCES_DIR, 'Pykhang_SharedParameters.txt')

FAMILY_DIR = os.path.join(RESOURCES_DIR, 'families')
ANNOTATION_FAMILY_DIR = os.path.join(FAMILY_DIR, 'annotation')
HANGER_FAMILY_DIR = os.path.join(FAMILY_DIR, 'supports', 'hangers')
MULTI_SUPPORT_FAMILY_DIR = os.path.join(FAMILY_DIR, 'supports', 'multi')

TEMPLATE_DIR = os.path.join(RESOURCES_DIR, 'templates')
DUCT_ORDER_TEMPLATE = os.path.join(TEMPLATE_DIR, 'duct_order.xlsx')
# material_request_{chiller,plumbing,fire_protection}.xlsx: see TEMPLATE_MAP in
# material_request_export / water_material_export.

REFERENCE_DIR = os.path.join(RESOURCES_DIR, 'reference')


def family_path(folder, family_name):
    """Full .rfa path for ``family_name`` inside one of the family folders."""
    return os.path.join(folder, family_name + '.rfa')
