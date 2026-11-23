# -*- coding: utf-8 -*-
"""
Pykhang BIM MEP Clash Detection & Resolution Package
=====================================================
Package providing MEP & Structural clash detection, intelligent priority scoring,
resolution recommendation engine, and reporting capabilities for pyRevit.
"""

from __future__ import print_function

# Safe relative/absolute imports for collector_engine
try:
    from clash.collector_engine import (
        ClashItem,
        find_clashes,
        collect_elements,
        are_elements_connected,
        get_mep_categories,
        get_structural_categories,
        get_element_solids,
        check_solid_intersection,
        check_clash_pair,
    )
except ImportError:
    try:
        from .collector_engine import (
            ClashItem,
            find_clashes,
            collect_elements,
            are_elements_connected,
            get_mep_categories,
            get_structural_categories,
            get_element_solids,
            check_solid_intersection,
            check_clash_pair,
        )
    except Exception:
        ClashItem = None
        find_clashes = None
        collect_elements = None
        are_elements_connected = None
        get_mep_categories = None
        get_structural_categories = None
        get_element_solids = None
        check_solid_intersection = None
        check_clash_pair = None

# Safe relative/absolute imports for priority_engine
try:
    from clash.priority_engine import (
        process_clashes,
        evaluate_clash_priority,
        group_clashes_by,
        get_clash_statistics,
        export_clash_report_html,
        export_clash_report_csv,
        get_category_discipline,
    )
except ImportError:
    try:
        from .priority_engine import (
            process_clashes,
            evaluate_clash_priority,
            group_clashes_by,
            get_clash_statistics,
            export_clash_report_html,
            export_clash_report_csv,
            get_category_discipline,
        )
    except Exception:
        process_clashes = None
        evaluate_clash_priority = None
        group_clashes_by = None
        get_clash_statistics = None
        export_clash_report_html = None
        export_clash_report_csv = None
        get_category_discipline = None

__all__ = [
    "ClashItem",
    "find_clashes",
    "collect_elements",
    "are_elements_connected",
    "get_mep_categories",
    "get_structural_categories",
    "get_element_solids",
    "check_solid_intersection",
    "check_clash_pair",
    "process_clashes",
    "evaluate_clash_priority",
    "group_clashes_by",
    "get_clash_statistics",
    "export_clash_report_html",
    "export_clash_report_csv",
    "get_category_discipline",
]
