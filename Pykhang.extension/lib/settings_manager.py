# -*- coding: utf-8 -*-
"""
Quản lý cấu hình người dùng (User Settings Persistence) cho Pykhang.extension.
Lưu vào %APPDATA%\\Pykhang\\user_settings.json để ghi nhớ các giá trị người dùng
vừa nhập qua các phiên làm việc của Revit (Theo mô hình của Erik Frits).
"""

import codecs
import json
import os
import shutil
import sys
import warnings

SETTINGS_DIR = os.path.join(os.getenv("APPDATA") or os.path.expanduser("~"), "Pykhang")
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "user_settings.json")


def _read_json_file(file_path):
    """Đọc file JSON UTF-8 tương thích hoàn toàn cả IronPython 2.7 và CPython 3."""
    if not os.path.exists(file_path):
        return {}
    with codecs.open(file_path, "r", encoding="utf-8") as f:
        content = f.read()
        if not content or not content.strip():
            return {}
        return json.loads(content)


def _write_json_file(file_path, data):
    """Ghi dict ra file JSON UTF-8 tương thích hoàn toàn cả IronPython 2.7 và CPython 3."""
    parent = os.path.dirname(file_path)
    if parent and not os.path.exists(parent):
        os.makedirs(parent)
    try:
        raw_text = json.dumps(data, indent=4, ensure_ascii=False)
    except Exception:
        raw_text = json.dumps(data, indent=4)

    if sys.version_info[0] < 3 and isinstance(raw_text, str):
        try:
            raw_text = raw_text.decode("utf-8")
        except UnicodeError:
            # IronPython: str đã là văn bản Unicode, không cần (và không thể) decode lại.
            pass

    with codecs.open(file_path, "w", encoding="utf-8") as f:
        f.write(raw_text)


def default_pyrevit_ini_path():
    return os.path.join(
        os.getenv("APPDATA") or os.path.expanduser("~"),
        "pyRevit",
        "pyRevit_config.ini",
    )


def _read_ini_section(ini_path, section_name):
    """Đọc các cặp key=value trong một [section] của pyRevit_config.ini."""
    if not ini_path or not os.path.exists(ini_path):
        return {}
    result = {}
    in_section = False
    target = section_name.strip().lower()
    with codecs.open(ini_path, "r", encoding="utf-8", errors="replace") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or line.startswith(";"):
                continue
            if line.startswith("[") and line.endswith("]"):
                in_section = line[1:-1].strip().lower() == target
                continue
            if not in_section or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and (
                (val[0] == '"' and val[-1] == '"')
                or (val[0] == "'" and val[-1] == "'")
            ):
                val = val[1:-1]
            if key:
                result[key] = val
    return result


def _coerce_ini_value(raw_value, default_value):
    if isinstance(default_value, bool):
        low = raw_value.strip().lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no"):
            return False
        raise ValueError("Invalid boolean: {}".format(raw_value))
    if isinstance(default_value, int):
        return int(raw_value.strip())
    if isinstance(default_value, float):
        num = float(raw_value.strip().replace(",", "."))
        if num != num or num in (float("inf"), float("-inf")):
            raise ValueError("Non-finite float")
        return num
    return raw_value


def load_settings(tool_key, default_dict, settings_file=None):
    """
    Tải cấu hình đã lưu cho một tool cụ thể (theo tool_key).
    Nếu chưa có hoặc lỗi, trả về bản sao của default_dict.
    """
    target_file = settings_file or SETTINGS_FILE
    if not os.path.exists(target_file):
        return dict(default_dict)
    try:
        all_settings = _read_json_file(target_file)
        tool_data = all_settings.get(tool_key, {})
        merged = dict(default_dict)
        if isinstance(tool_data, dict):
            merged.update(tool_data)
        return merged
    except Exception:
        return dict(default_dict)


def _preserve_corrupt_file(target_file):
    backup_path = target_file + ".corrupt"
    try:
        shutil.copy2(target_file, backup_path)
    except Exception:
        pass
    return backup_path


def save_settings(tool_key, new_data, settings_file=None):
    """
    Lưu cấu hình của một tool cụ thể vào file json dùng chung mà không ghi đè tool khác.
    """
    target_file = settings_file or SETTINGS_FILE
    try:
        all_settings = {}
        if os.path.exists(target_file):
            try:
                loaded = _read_json_file(target_file)
                if not isinstance(loaded, dict):
                    raise ValueError("Settings root must be a JSON object")
                all_settings = loaded
            except Exception as ex:
                backup = _preserve_corrupt_file(target_file)
                warnings.warn(
                    "Pykhang settings JSON corrupt at {}; backed up to {}: {}".format(
                        target_file, backup, ex
                    ),
                    RuntimeWarning,
                )
                all_settings = {}

        all_settings[tool_key] = new_data
        _write_json_file(target_file, all_settings)
    except Exception:
        pass


def load_with_legacy_ini(
    tool_key,
    default_dict,
    ini_section,
    ini_path=None,
    settings_file=None,
    validators=None,
    status_out=None,
):
    """Tải settings JSON; nếu chưa có tool_key thì migrate giá trị hợp lệ từ pyRevit INI."""
    target_file = settings_file or SETTINGS_FILE
    all_settings = {}
    corrupt_json = False
    if os.path.exists(target_file):
        try:
            loaded = _read_json_file(target_file)
            if not isinstance(loaded, dict):
                raise ValueError("Settings root must be a JSON object")
            all_settings = loaded
        except Exception as ex:
            corrupt_json = True
            if isinstance(status_out, dict):
                status_out["state"] = "corrupt_json_preserved"
                status_out["error"] = str(ex)
                status_out["settings_file"] = target_file
            warnings.warn(
                "Pykhang settings JSON unreadable at {}; skipping migration write to preserve file: {}".format(
                    target_file, ex
                ),
                RuntimeWarning,
            )

    existing = all_settings.get(tool_key)
    if isinstance(existing, dict) and existing:
        if isinstance(status_out, dict):
            status_out["state"] = "loaded_existing"
        merged = dict(default_dict)
        merged.update(existing)
        return merged

    merged = dict(default_dict)
    migrated = False
    try:
        legacy = _read_ini_section(ini_path or default_pyrevit_ini_path(), ini_section)
        for key, default_val in default_dict.items():
            if key not in legacy:
                continue
            try:
                val = _coerce_ini_value(legacy[key], default_val)
            except (ValueError, TypeError):
                continue
            if validators and key in validators and not validators[key](val):
                continue
            merged[key] = val
            migrated = True
    except Exception:
        migrated = False

    if corrupt_json:
        return merged

    if migrated:
        save_settings(tool_key, merged, settings_file=target_file)
        if isinstance(status_out, dict):
            status_out["state"] = "migrated_from_ini"
    elif isinstance(status_out, dict):
        status_out["state"] = "defaults_only"
    return merged
