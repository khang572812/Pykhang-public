# -*- coding: utf-8 -*-
"""Screen "Giá đỡ ống gió": width bands edited straight in the table."""
from __future__ import unicode_literals

import copy

import duct_band_text
import mep_quantity_setup as mqs

text_type = type(u"")
NO_FAMILY = u"<Chưa chọn>"
# (cell, caption, width, field kind of mep_quantity_setup or None)
COLUMNS = (("w", u"Kích thước W", 170, None), ("family", u"Family/Type giá đỡ", None, None),
           ("spacing_h_mm", u"Khoảng cách (mm)", 120, None), ("steel_v_text", u"Thép V đỡ", 110, "text"),
           ("rod_mm", u"Ty Ø (mm)", 85, "num"), ("anchor_mm", u"Nở Ø (mm)", 85, "num"))


# ------------------------------------------------------------------ rows (pure)

def cells_of(band, family_label):
    """Texts shown for one stored band."""
    band = band if isinstance(band, dict) else {}
    cells = {"w": duct_band_text.condition(band),
             "family": family_label(band) if band.get("support_family") else NO_FAMILY}
    for name, kind in (("spacing_h_mm", "num"), ("steel_v_text", "text"), ("rod_mm", "num"), ("anchor_mm", "num")):
        cells[name] = mqs.format_field_text(kind, band.get(name), na=mqs._is_na(band, name))
    return cells


def apply_cells(band, before, cells, families):
    """Write the changed cells onto a band; everything else of the band stays as stored."""
    if cells["w"].strip() != before["w"]:
        text = cells["w"].strip()
        bounds = duct_band_text.interval(text) if text else dict(min_mm=None, min_op="", max_mm=None, max_op="")
        band.update(bounds, source_label=text)
    if cells["family"] != before["family"]:
        if cells["family"] == NO_FAMILY:
            band.pop("support_family", None)
        elif cells["family"] in families:
            band["support_family"] = copy.deepcopy(families[cells["family"]])
    if cells["spacing_h_mm"].strip() != before["spacing_h_mm"]:
        band["spacing_h_mm"] = duct_band_text.positive(
            cells["spacing_h_mm"], u"Khoảng cách giá đỡ dải {}".format(cells["w"].strip()), optional=True)
    for name, _caption, _width, kind in COLUMNS:
        if kind and cells[name].strip() != before[name]:
            mqs.set_row_field(band, name, kind, cells[name])
    return band


class SupportBandEditor(object):
    def __init__(self, window):
        self.window = window
        self.grid = window.FindName("dgDuctSupports")
        self.bands, self.table = [], None
        window.FindName("btnAddSupportBand").Click += self._add
        window.FindName("btnRemoveSupportBand").Click += self._remove

    def _family_label(self, band):
        uid = (band.get("support_family") or {}).get("symbol_unique_id")
        for label, choice in self.window._support_family_choices.items():
            if uid and choice.get("symbol_unique_id") == uid:
                return label
        if uid in ((getattr(self.window, "inventory", None) or {}).get("support_symbol_ids") or ()):
            return mqs.support_family_label(band)  # loaded in the project, only not one of the library families
        return u"Không có trong dự án: " + mqs.support_family_label(band)

    def _build_columns(self, labels):
        from System import String
        from System.Collections.ObjectModel import ObservableCollection
        from System.Windows.Controls import (DataGridComboBoxColumn, DataGridLength, DataGridLengthUnitType,
                                             DataGridTextColumn)
        from System.Windows.Data import Binding, BindingMode, UpdateSourceTrigger
        self.grid.Columns.Clear()
        for name, caption, width, _kind in COLUMNS:
            binding = Binding(name)
            if name == "family":
                column = DataGridComboBoxColumn()
                binding.Mode = BindingMode.TwoWay
                binding.UpdateSourceTrigger = UpdateSourceTrigger.PropertyChanged
                column.ItemsSource = ObservableCollection[String](labels)
                column.SelectedItemBinding = binding
            else:
                column = DataGridTextColumn()
                column.Binding = binding
            column.Header = caption
            column.Width = (DataGridLength(1, DataGridLengthUnitType.Star) if width is None else DataGridLength(width))
            self.grid.Columns.Add(column)

    def load(self, bands):
        from System import String
        from System.Data import DataTable
        self.bands = copy.deepcopy(bands)
        shown = [cells_of(band, self._family_label) for band in self.bands]
        labels = [NO_FAMILY] + sorted(self.window._support_family_choices)
        for cells in shown:  # a Family the project no longer has stays visible
            if cells["family"] not in labels:
                labels.append(cells["family"])
        table = DataTable("support_bands")
        table.Columns.Add("_ref", String)
        for name, _caption, _width, _kind in COLUMNS:
            table.Columns.Add(name, String)
        for index, cells in enumerate(shown):
            row = table.NewRow()
            row["_ref"] = text_type(index)
            for name in cells:
                row[name] = cells[name]
            table.Rows.Add(row)
        self.grid.ItemsSource = None
        self._build_columns(labels)
        self.table = table
        self.grid.ItemsSource = table.DefaultView

    def _commit(self):
        from System.Windows.Controls import DataGridEditingUnit
        if (not self.grid.CommitEdit(DataGridEditingUnit.Cell, True)
                or not self.grid.CommitEdit(DataGridEditingUnit.Row, True)):
            raise ValueError(u"Hãy hoàn tất ô đang nhập ở bảng Giá đỡ ống gió.")

    def _add(self, sender, args):
        self._commit()
        row = self.table.NewRow()
        for column in self.table.Columns:
            row[column.ColumnName] = u""
        row["family"] = NO_FAMILY
        self.table.Rows.Add(row)
        self.grid.SelectedIndex = self.table.Rows.Count - 1
        self.grid.ScrollIntoView(self.grid.SelectedItem)

    def _remove(self, sender, args):
        self._commit()
        item = self.grid.SelectedItem
        if item is not None and hasattr(item, "Row"):
            self.table.Rows.Remove(item.Row)

    def collect(self):
        self._commit()
        result = []
        blank = cells_of({}, self._family_label)
        for row in self.table.Rows:
            cells = dict((name, text_type(row[name])) for name, _c, _w, _k in COLUMNS)
            ref = text_type(row["_ref"])
            if not ref and cells == blank:
                continue  # added but nothing typed yet
            band = copy.deepcopy(self.bands[int(ref)]) if ref else {}
            if not isinstance(band, dict):
                result.append(band)
                continue
            before = cells_of(band, self._family_label) if ref else blank
            result.append(apply_cells(band, before, cells, self.window._support_family_choices))
        return result
