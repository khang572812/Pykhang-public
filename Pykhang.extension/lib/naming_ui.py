# -*- coding: utf-8 -*-
"""Naming Check — cửa sổ kiểm & đổi tên, cửa sổ sửa quy tắc (IronPython 2.7, pyRevit WPF)."""
import io
import json
import os

from pyrevit import forms

import naming_core as core
import naming_revit as nr
import pk_styles
import xlsx_tables
from model_health_ui import save_path

TITLE = u"Kiểm tra tên"
DIR_KEY = "naming_check_export"
_HERE = os.path.dirname(os.path.abspath(__file__))


class KindRow(object):
    def __init__(self, kind, bad, total):
        self.kind = kind
        self.Label = core.KIND_LABELS.get(kind, kind) if kind else u"Tất cả"
        self.Summary = u"{} / {}".format(bad, total)


class NameRow(object):
    def __init__(self, row):
        self.row = row
        self.IsChecked = False
        self.Group = row["group"]
        self.Name = row["name"]
        self.Issues = u"; ".join(row["issues"]) if row["issues"] else u"✓ đạt"
        self.NewName = u""
        self.NewCheck = u""


def _dumps(rules):
    return json.dumps(rules, ensure_ascii=False, indent=2, sort_keys=True)


class NamingRulesWindow(forms.WPFWindow):
    def __init__(self, rules):
        forms.WPFWindow.__init__(self, os.path.join(_HERE, "NamingRulesWindow.xaml"))
        pk_styles.apply(self)
        self.result = None
        self.tb_json.Text = _dumps(rules)

    def header_drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def _parse(self):
        try:
            return core.normalize_rules(json.loads(self.tb_json.Text))
        except ValueError as ex:
            forms.alert(u"Quy tắc chưa hợp lệ:\n{}".format(ex), title=TITLE)
        except Exception as ex:
            forms.alert(u"JSON sai cú pháp:\n{}".format(ex), title=TITLE)
        return None

    def default_click(self, sender, args):
        self.tb_json.Text = _dumps(core.default_rules())

    def import_click(self, sender, args):
        from Microsoft.Win32 import OpenFileDialog
        dialog = OpenFileDialog()
        dialog.Filter = "JSON (*.json)|*.json"
        if dialog.ShowDialog() != True:  # noqa: E712 - .NET Nullable[bool]
            return
        with io.open(dialog.FileName, encoding="utf-8-sig") as f:
            self.tb_json.Text = f.read()

    def export_click(self, sender, args):
        rules = self._parse()
        if rules is None:
            return
        path = save_path(u"Xuất quy tắc đặt tên", u"QuyTacDatTen.json", DIR_KEY, "JSON (*.json)|*.json", ".json")
        if path:
            with io.open(path, "w", encoding="utf-8") as f:
                f.write(_dumps(rules))

    def save_click(self, sender, args):
        rules = self._parse()
        if rules is not None:
            self.result = rules
            self.Close()

    def cancel_click(self, sender, args):
        self.Close()


# ---------------------------------------------------------------- presets (theo máy)

PRESET_DIR = os.path.join(os.environ.get("APPDATA", _HERE), "Pykhang", "naming_presets")
BUILTIN_PRESET = u"★ Kiểu ISO 19650 (mặc định Pykhang)"
PROJECT_PRESET = u"★ Bộ đang lưu trong dự án"


def _safe_file_name(name):
    return u"".join(u"_" if ch in u'<>:"/\\|?*' else ch for ch in name).strip() or u"preset"


def list_presets():
    if not os.path.isdir(PRESET_DIR):
        return []
    return sorted(os.path.splitext(f)[0] for f in os.listdir(PRESET_DIR) if f.lower().endswith(".json"))


def read_json_file(path):
    with io.open(path, encoding="utf-8-sig") as f:
        return core.normalize_rules(json.loads(f.read()))


def write_json_file(path, rules):
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(_dumps(rules))


# ---------------------------------------------------------------- table editor

class RuleKindRow(object):
    def __init__(self, kind, enabled):
        self.kind = kind
        self.Enabled = bool(enabled)
        self.Label = core.KIND_LABELS.get(kind, kind)


class FieldRow(object):
    def __init__(self, edit, index):
        self.Index = index + 1
        self.Key = edit["key"]
        self.Label = edit["label"]
        self.Kind = edit["kind"]
        self.Codes = edit["codes"]
        self.Digits = edit["digits"]
        self.Value = edit["value"]
        self.Case = edit["case"]
        self.Source = edit["source"]
        self.MinLen = edit["min_len"]
        self.MaxLen = edit["max_len"]

    def edit(self):
        return {"key": self.Key, "label": self.Label, "kind": self.Kind, "codes": self.Codes,
                "digits": self.Digits, "value": self.Value, "case": self.Case, "source": self.Source,
                "min_len": self.MinLen, "max_len": self.MaxLen}


class CodeRow(object):
    def __init__(self, group, key, code):
        self.Group = group
        self.Key = key
        self.Code = code


class NamingRulesEditor(forms.WPFWindow):
    """Sửa quy tắc dạng bảng: preset, loại đối tượng, trường, bảng mã tự động, thử tên."""

    def __init__(self, rules, project_rules=None):
        forms.WPFWindow.__init__(self, os.path.join(_HERE, "NamingRulesEditor.xaml"))
        pk_styles.apply(self)
        self.result = None
        self.project_rules = project_rules
        self.kind = None
        self.state = {}
        self._case_items = None
        self._add_field_columns()
        self._fill_presets()
        self.load_rules(rules)

    # ------------------------------------------------------------ build
    def _combo_column(self, header, binding_name, choices, width):
        from System import String
        from System.Collections.ObjectModel import ObservableCollection
        from System.Windows.Controls import DataGridComboBoxColumn, DataGridLength
        from System.Windows.Data import Binding, BindingMode, UpdateSourceTrigger
        col = DataGridComboBoxColumn()
        col.Header = header
        col.Width = DataGridLength(width)
        items = ObservableCollection[String](list(choices))
        col.ItemsSource = items
        binding = Binding(binding_name)
        binding.Mode = BindingMode.TwoWay
        binding.UpdateSourceTrigger = UpdateSourceTrigger.PropertyChanged
        col.SelectedItemBinding = binding
        self.dg_fields.Columns.Add(col)
        return items

    def _text_column(self, header, binding_name, width, tip=None):
        from System.Windows.Controls import DataGridTextColumn, DataGridLength
        from System.Windows.Data import Binding, BindingMode, UpdateSourceTrigger
        col = DataGridTextColumn()
        col.Header = header
        col.Width = DataGridLength(width)
        binding = Binding(binding_name)
        binding.Mode = BindingMode.TwoWay
        binding.UpdateSourceTrigger = UpdateSourceTrigger.PropertyChanged
        col.Binding = binding
        self.dg_fields.Columns.Add(col)

    def _add_field_columns(self):
        self._combo_column(u"Kiểu", "Kind", [t for _, t in core.FIELD_KIND_TEXT], 120)
        self._text_column(u"Danh sách mã", "Codes", 200)
        self._text_column(u"Số chữ số", "Digits", 70)
        self._text_column(u"Giá trị cố định", "Value", 100)
        self._case_items = self._combo_column(u"Kiểu chữ", "Case", core.CASE_CHOICES, 230)
        self._combo_column(u"Mã tự động", "Source", [t for _, t in core.SOURCE_TEXT], 120)
        self._text_column(u"Tối thiểu", "MinLen", 66)
        self._text_column(u"Tối đa", "MaxLen", 60)

    def _fill_presets(self):
        self.cb_preset.Items.Clear()
        self.cb_preset.Items.Add(BUILTIN_PRESET)
        if self.project_rules:
            self.cb_preset.Items.Add(PROJECT_PRESET)
        for name in list_presets():
            self.cb_preset.Items.Add(name)
        self.cb_preset.SelectedIndex = 0

    # ------------------------------------------------------------ state <-> UI
    def load_rules(self, rules):
        self.kind = None
        self.tb_name.Text = rules.get("name") or u""
        self.state = {}
        for kind in core.KINDS:
            rule = rules["targets"].get(kind) or core.default_rules()["targets"][kind]
            self.state[kind] = {
                "sep": rule.get("sep", u""), "example": rule.get("example", u""),
                "forbidden": u"; ".join(rule.get("forbidden") or []),
                "exempt": u"; ".join(rule.get("exempt") or []),
                "rows": [FieldRow(core.field_to_edit(f), i) for i, f in enumerate(rule["fields"])],
            }
            for row in self.state[kind]["rows"]:
                if row.Case not in self._case_items:
                    self._case_items.Add(row.Case)
        self.kind_rows = [RuleKindRow(k, (rules["targets"].get(k) or {}).get("enabled", False))
                          for k in core.KINDS]
        self.dg_kinds.ItemsSource = self.kind_rows
        self.dg_codes.ItemsSource = [CodeRow(g, k, c) for g, k, c in core.code_rows(rules)]
        self.dg_kinds.SelectedIndex = 1  # View
        self.lbl_try.Text = u""

    def _commit_grids(self):
        for grid in (self.dg_fields, self.dg_kinds, self.dg_codes):
            try:
                grid.CommitEdit()
                grid.CommitEdit()
            except Exception:
                pass

    def _store_kind(self):
        if self.kind is None:
            return
        self._commit_grids()
        st = self.state[self.kind]
        st["sep"] = self.tb_sep.Text or u""
        st["example"] = self.tb_example.Text or u""
        st["forbidden"] = self.tb_forbidden.Text or u""
        st["exempt"] = self.tb_exempt.Text or u""

    def _show_kind(self, kind):
        self.kind = kind
        st = self.state[kind]
        self.tb_sep.Text = st["sep"]
        self.tb_example.Text = st["example"]
        self.tb_forbidden.Text = st["forbidden"]
        self.tb_exempt.Text = st["exempt"]
        self._refresh_fields()

    def _refresh_fields(self):
        rows = self.state[self.kind]["rows"]
        for i, row in enumerate(rows):
            row.Index = i + 1
        self.dg_fields.ItemsSource = None
        self.dg_fields.ItemsSource = rows

    def _rule_of(self, kind, enabled):
        st = self.state[kind]
        label = core.KIND_LABELS.get(kind, kind)
        if not st["rows"]:
            raise ValueError(u"{}: cần ít nhất 1 trường.".format(label))
        fields = []
        for i, row in enumerate(st["rows"]):
            try:
                fields.append(core.edit_to_field(row.edit(), i))
            except ValueError as ex:
                raise ValueError(u"{} - {}".format(label, ex))
        return {"enabled": enabled, "sep": st["sep"], "fields": fields,
                "forbidden": core.split_list(st["forbidden"], ";"),
                "exempt": core.split_list(st["exempt"], ";"), "example": st["example"]}

    def build_rules(self):
        """Quy tắc từ bảng (đã chuẩn hoá). ValueError nếu sai."""
        self._store_kind()
        enabled = dict((r.kind, bool(r.Enabled)) for r in self.kind_rows)
        rules = {"name": (self.tb_name.Text or u"").strip() or u"Bộ quy tắc dự án",
                 "targets": dict((k, self._rule_of(k, enabled[k])) for k in core.KINDS)}
        rules = core.normalize_rules(rules)
        codes = [(r.Group, r.Key, r.Code or u"") for r in (self.dg_codes.ItemsSource or [])]
        return core.normalize_rules(core.apply_code_rows(rules, codes))

    def _built_or_alert(self):
        try:
            return self.build_rules()
        except ValueError as ex:
            forms.alert(u"Quy tắc chưa hợp lệ:\n{}".format(ex), title=TITLE)
            return None

    # ------------------------------------------------------------ events
    def header_drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def kind_selected(self, sender, args):
        row = self.dg_kinds.SelectedItem
        if row is None or row.kind == self.kind:
            return
        self._store_kind()
        self._show_kind(row.kind)

    def add_field_click(self, sender, args):
        self._store_kind()
        rows = self.state[self.kind]["rows"]
        edit = core.field_to_edit(core.edit_to_field({"label": u"Trường mới", "kind": u"Chữ tự do"}, len(rows)))
        rows.append(FieldRow(edit, len(rows)))
        self._refresh_fields()

    def _selected_index(self):
        row = self.dg_fields.SelectedItem
        rows = self.state[self.kind]["rows"]
        return rows.index(row) if row in rows else -1

    def remove_field_click(self, sender, args):
        self._store_kind()
        idx = self._selected_index()
        rows = self.state[self.kind]["rows"]
        if idx < 0:
            forms.alert(u"Chọn 1 dòng trường cần xoá.", title=TITLE)
            return
        if len(rows) == 1:
            forms.alert(u"Mỗi loại cần ít nhất 1 trường.", title=TITLE)
            return
        rows.pop(idx)
        self._refresh_fields()

    def _move(self, step):
        self._store_kind()
        idx = self._selected_index()
        rows = self.state[self.kind]["rows"]
        new = idx + step
        if idx < 0 or new < 0 or new >= len(rows):
            return
        rows[idx], rows[new] = rows[new], rows[idx]
        self._refresh_fields()
        self.dg_fields.SelectedIndex = new

    def up_click(self, sender, args):
        self._move(-1)

    def down_click(self, sender, args):
        self._move(1)

    def try_click(self, sender, args):
        rules = self._built_or_alert()
        if rules is None:
            return
        name = self.tb_try.Text or u""
        issues = core.check_name(name, rules["targets"][self.kind])
        fix = core.suggest(name, rules["targets"][self.kind])
        text = u"✓ Đạt" if not issues else u"✗ " + u"; ".join(issues)
        if issues and fix:
            text += u"   → gợi ý: {}".format(fix)
        self.lbl_try.Text = text

    def load_preset_click(self, sender, args):
        choice = self.cb_preset.SelectedItem
        try:
            if choice == BUILTIN_PRESET:
                rules = core.default_rules()
            elif choice == PROJECT_PRESET:
                rules = self.project_rules
            else:
                rules = read_json_file(os.path.join(PRESET_DIR, choice + u".json"))
        except Exception as ex:
            forms.alert(u"Không đọc được preset:\n{}".format(ex), title=TITLE)
            return
        self.load_rules(rules)

    def save_preset_click(self, sender, args):
        rules = self._built_or_alert()
        if rules is None:
            return
        name = forms.ask_for_string(default=rules.get("name") or u"", prompt=u"Tên preset:", title=TITLE)
        if not name:
            return
        name = _safe_file_name(name)
        path = os.path.join(PRESET_DIR, name + u".json")
        if os.path.exists(path) and not forms.alert(u"Preset \"{}\" đã có. Ghi đè?".format(name),
                                                     title=TITLE, yes=True, no=True):
            return
        write_json_file(path, rules)
        self._fill_presets()
        self.cb_preset.SelectedItem = name

    def delete_preset_click(self, sender, args):
        choice = self.cb_preset.SelectedItem
        if choice in (None, BUILTIN_PRESET, PROJECT_PRESET):
            forms.alert(u"Chỉ xoá được preset đã lưu trên máy.", title=TITLE)
            return
        if forms.alert(u"Xoá preset \"{}\" khỏi máy này?".format(choice), title=TITLE, yes=True, no=True):
            os.remove(os.path.join(PRESET_DIR, choice + u".json"))
            self._fill_presets()

    def json_click(self, sender, args):
        rules = self._built_or_alert()
        if rules is None:
            return
        win = NamingRulesWindow(rules)
        win.Owner = self
        win.ShowDialog()
        if win.result is not None:
            self.load_rules(win.result)

    def import_click(self, sender, args):
        from Microsoft.Win32 import OpenFileDialog
        dialog = OpenFileDialog()
        dialog.Filter = "JSON (*.json)|*.json"
        if dialog.ShowDialog() != True:  # noqa: E712 - .NET Nullable[bool]
            return
        try:
            self.load_rules(read_json_file(dialog.FileName))
        except Exception as ex:
            forms.alert(u"Không đọc được file quy tắc:\n{}".format(ex), title=TITLE)

    def export_click(self, sender, args):
        rules = self._built_or_alert()
        if rules is None:
            return
        path = save_path(u"Xuất quy tắc đặt tên", u"QuyTacDatTen.json", DIR_KEY, "JSON (*.json)|*.json", ".json")
        if path:
            write_json_file(path, rules)

    def save_click(self, sender, args):
        rules = self._built_or_alert()
        if rules is not None:
            self.result = rules
            self.Close()

    def cancel_click(self, sender, args):
        self.Close()


class NamingCheckWindow(forms.WPFWindow):
    def __init__(self, uidoc):
        forms.WPFWindow.__init__(self, os.path.join(_HERE, "NamingCheckWindow.xaml"))
        pk_styles.apply(self)
        self.doc = uidoc.Document
        self.rules, self.source = nr.load_rules(self.doc)
        self.rows = []
        self.name_rows = []
        self.kind = None
        self.tb_search.TextChanged += self.filter_changed
        self.scan()

    # ------------------------------------------------------------ data
    def scan(self):
        self.lbl_rules.Text = u"Bộ quy tắc: {}".format(self.rules.get("name"))
        self.lbl_source.Text = (u"Đã lưu trong file dự án - mọi người mở model dùng chung." if self.source == "document"
                                else u"Dự án chưa có bộ quy tắc - đang dùng mặc định. Mở Thiết lập quy tắc... để sửa và lưu.")
        self.rows = nr.collect(self.doc, self.rules)
        self.name_rows = [NameRow(r) for r in self.rows]
        summary = core.summarize(self.rows)
        bad = sum(b for b, _ in summary.values())
        kinds = [KindRow(None, bad, len(self.rows))]
        kinds += [KindRow(k, summary[k][0], summary[k][1]) for k in core.KINDS if k in summary]
        self.dg_kinds.ItemsSource = kinds
        self.dg_kinds.SelectedIndex = 0
        self.refresh()
        self.lbl_status.Text = u"{} tên sai / {} tên đã kiểm.".format(bad, len(self.rows))

    def refresh(self):
        key = (self.tb_search.Text or u"").strip().lower()
        bad_only = bool(self.cb_bad_only.IsChecked)
        shown = []
        for r in self.name_rows:
            if self.kind and r.row["kind"] != self.kind:
                continue
            if bad_only and not r.row["issues"] and not r.NewName:
                continue
            if key and key not in r.Name.lower() and key not in r.Group.lower():
                continue
            shown.append(r)
        self.dg_names.ItemsSource = shown

    def _commit(self):
        try:
            self.dg_names.CommitEdit()
            self.dg_names.CommitEdit()
        except Exception:
            pass

    def _checked(self):
        self._commit()
        return [r for r in (self.dg_names.ItemsSource or []) if r.IsChecked]

    def _recheck(self, rows):
        for r in rows:
            r.row["new_name"] = (r.NewName or u"").strip()
        dup = core.duplicate_names([r.row for r in self.name_rows])
        for r in rows:
            new = r.row["new_name"]
            if not new:
                r.NewCheck = u""
                continue
            issues = core.check_name(new, self.rules["targets"][r.row["kind"]], r.row["ctx"])
            if r.row["id"] in dup:
                issues.append(u"trùng tên mới khác")
            r.NewCheck = u"; ".join(issues) if issues else u"✓ đạt"

    # ------------------------------------------------------------ events
    def header_drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def close_click(self, sender, args):
        self.Close()

    def kind_selected(self, sender, args):
        row = self.dg_kinds.SelectedItem
        self.kind = row.kind if row is not None else None
        self.refresh()

    def filter_changed(self, sender, args):
        if getattr(self, "dg_names", None) is not None and getattr(self, "name_rows", None) is not None:
            self.refresh()

    def _set_all(self, value):
        for r in self.dg_names.ItemsSource or []:
            r.IsChecked = value
        self.dg_names.Items.Refresh()

    def check_all_click(self, sender, args):
        self._set_all(True)

    def uncheck_all_click(self, sender, args):
        self._set_all(False)

    def _ask_heads(self, rows):
        """Hỏi một lần mỗi loại giá trị trường đầu (vd mã Bộ môn) cho các dòng không đoán được.

        Trả {kind: giá trị} (loại bỏ qua thì không có), None nếu người dùng huỷ.
        """
        pending = {}
        for r in rows:
            if not r.row["editable"] or (r.NewName or u"").strip():
                continue
            rule = self.rules["targets"][r.row["kind"]]
            field = core.needs_head(r.Name, rule, r.row["ctx"])
            if field is not None:
                pending.setdefault(r.row["kind"], (field, []))[1].append(r.Name)
        heads = {}
        role_names = dict(core.ROLE_CODES)
        for kind, (field, names) in sorted(pending.items()):
            label = field.get("label") or field.get("key")
            sample = u", ".join(names[:4]) + (u"…" if len(names) > 4 else u"")
            prompt = u"{} · {} dòng không đoán được {} ({}).".format(
                core.KIND_LABELS.get(kind, kind), len(names), label, sample)
            if field["kind"] == "code" and field.get("codes"):
                options = [u"{} — {}".format(c, role_names[c]) if c in role_names else c for c in field["codes"]]
                skip = u"(Bỏ qua - để trống các dòng này)"
                picked = forms.SelectFromList.show([skip] + options, title=prompt + u" Chọn " + label,
                                                   multiselect=False, button_name=u"Dùng mã này",
                                                   width=640, height=520)
                if picked is None:
                    return None
                if picked != skip:
                    heads[kind] = picked.split(u" — ")[0]
            else:
                value = forms.ask_for_string(prompt=prompt + u" Nhập " + label + u" (để trống = bỏ qua):",
                                             title=TITLE)
                if value is None:
                    return None
                if value.strip():
                    heads[kind] = value.strip()
        return heads

    def suggest_click(self, sender, args):
        rows = self._checked()
        heads = self._ask_heads(rows)
        if heads is None:
            return
        n = 0
        reasons = {}
        for r in rows:
            new, why = core.suggest_with_reason(r.Name, self.rules["targets"][r.row["kind"]], r.row["ctx"],
                                                heads.get(r.row["kind"]))
            if not r.row["editable"]:
                reasons[id(r)] = (u"Revit không đổi được tên file đang mở (đổi bằng Save As)."
                                  + (u" Gợi ý: " + new if new else
                                     u" " + why.replace(u"Bấm đúp ô Tên mới để gõ tay theo mẫu", u"Đặt theo mẫu")))
            elif new:
                r.NewName = new
                n += 1
            elif not (r.NewName or u"").strip():
                reasons[id(r)] = why
        self._recheck(rows)
        for r in rows:
            if id(r) in reasons:
                r.NewCheck = u"⚠ " + reasons[id(r)]
        self.dg_names.Items.Refresh()
        text = u"Gợi ý được {} / {} dòng đã tích.".format(n, len(rows))
        if reasons:
            text += u" {} dòng không gợi ý được - xem lý do ở cột Kiểm tên mới.".format(len(reasons))
        self.lbl_status.Text = text + u" Kiểm lại cột Tên mới trước khi đổi."

    def recheck_click(self, sender, args):
        self._commit()
        self._recheck(self.name_rows)
        self.dg_names.Items.Refresh()

    def rename_click(self, sender, args):
        rows = [r for r in self._checked() if (r.NewName or u"").strip() and r.row["editable"]]
        if not rows:
            forms.alert(u"Tích các dòng đã có Tên mới (gõ tay hoặc bấm Gợi ý).", title=TITLE)
            return
        self._recheck(self.name_rows)
        dup = [r for r in rows if u"trùng tên mới" in r.NewCheck]
        if dup:
            self.dg_names.Items.Refresh()
            forms.alert(u"{} dòng có Tên mới trùng nhau - sửa trước khi đổi.".format(len(dup)), title=TITLE)
            return
        still_bad = sum(1 for r in rows if not r.NewCheck.startswith(u"✓"))
        msg = u"Đổi tên {} đối tượng?".format(len(rows))
        if still_bad:
            msg += u"\n{} tên mới vẫn chưa đạt quy tắc.".format(still_bad)
        if not forms.alert(msg + u"\n(Ctrl+Z trong Revit để hoàn tác.)", title=TITLE, yes=True, no=True):
            return
        done, failed = nr.rename(self.doc, [r.row for r in rows])
        self.scan()
        text = u"Đã đổi {} tên.".format(done)
        if failed:
            text += u" Lỗi {}: {}".format(len(failed), u"; ".join(u"{} ({})".format(n, e) for n, e in failed[:3]))
            forms.alert(text, title=TITLE)
        self.lbl_status.Text = text

    def rules_click(self, sender, args):
        win = NamingRulesEditor(self.rules, self.rules if self.source == "document" else None)
        win.Owner = self
        win.ShowDialog()
        if win.result is None:
            return
        err = nr.save_rules(self.doc, win.result)
        self.rules = win.result
        if err:
            forms.alert(u"Dùng bộ quy tắc mới cho lần này nhưng chưa lưu được vào dự án:\n{}".format(err), title=TITLE)
        else:
            self.source = "document"
        self.scan()

    def rescan_click(self, sender, args):
        self.scan()

    def export_click(self, sender, args):
        path = save_path(u"Xuất kết quả kiểm tra tên", u"{}_KiemTraTen.xlsx".format(self.doc.Title), DIR_KEY)
        if not path:
            return
        data = [[core.KIND_LABELS.get(r["kind"], r["kind"]), r["group"], r["name"], u"; ".join(r["issues"]),
                 r.get("new_name") or u""] for r in self.rows]
        try:
            xlsx_tables.write(path, [(u"Kiem tra ten", [u"Loại", u"Nhóm", u"Tên hiện tại", u"Lỗi", u"Tên mới"],
                                      data, [14, 24, 50, 70, 50])])
        except Exception as ex:
            forms.alert(u"Không ghi được file Excel:\n{}".format(ex), title=TITLE)
            return
        self.lbl_status.Text = u"Đã xuất: {}".format(path)


def run(uidoc):
    if uidoc.Document.IsFamilyDocument:
        forms.alert(u"Công cụ chỉ dùng trong file dự án (.rvt).", title=TITLE)
        return
    NamingCheckWindow(uidoc).ShowDialog()
