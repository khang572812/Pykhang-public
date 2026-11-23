# -*- coding: utf-8 -*-
"""Shared Pykhang WPF styles loaded from pk_styles.xaml (WP-A spike).

apply(window) merges the dictionary at index 0 so local window styles still win.
Failures never raise: a dialog must open even when the shared dictionary fails.
Runs under IronPython 2.7 (pyRevit) and CPython 3.12 (tests).
"""
from __future__ import absolute_import, print_function, unicode_literals

import io
import os

XAML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pk_styles.xaml")
MERGE_INDEX = 0


def _log(message):
    try:
        print("pk_styles: " + message)
    except Exception:
        pass


def read_xaml_text(path=None):
    with io.open(path or XAML_PATH, "r", encoding="utf-8") as handle:
        return handle.read()


def _default_loader(text):
    """Parse XAML text into a new ResourceDictionary. Only works inside Revit/WPF."""
    import clr

    clr.AddReference("PresentationFramework")
    from System.IO import MemoryStream
    from System.Text import Encoding
    from System.Windows.Markup import XamlReader

    # XamlReader.Load needs a Stream; a text reader is rejected under IronPython.
    stream = MemoryStream(Encoding.UTF8.GetBytes(text))
    try:
        return XamlReader.Load(stream)
    finally:
        stream.Close()


def load_dictionary(loader=None, text=None):
    """Return a new ResourceDictionary parsed from pk_styles.xaml.

    A new instance is parsed for every window, so windows never share one dictionary object.
    Raises on failure; apply() is the tolerant entry point.
    """
    source = text if text is not None else read_xaml_text()
    return (loader or _default_loader)(source)


def apply(window, loader=None, text=None):
    """Merge the shared dictionary into window.Resources at index 0. Returns True on success."""
    try:
        merged = window.Resources.MergedDictionaries
        merged.Insert(MERGE_INDEX, load_dictionary(loader, text))
        return True
    except Exception as ex:
        _log("not applied: %s" % ex)
        return False
