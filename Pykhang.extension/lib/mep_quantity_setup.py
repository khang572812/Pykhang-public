# -*- coding: utf-8 -*-
"""
mep_quantity_setup.py — Module thuần túy chuẩn hóa, kiểm tra và diễn giải quy cách ma trận MEP.

Không phụ thuộc Revit API hay WPF. Tương thích CPython 3 và IronPython 2.7.
Cung cấp các hàm:
- normalize_quantity_setup: Chuẩn hóa cấu trúc dữ liệu quy cách gia công/thống kê (bảo toàn Unicode, unknown keys và bands).
- validate_quantity_setup: Kiểm tra tính hợp lệ dữ liệu (số hữu hạn, không nan/inf, chiều dài > 0, dải band, min_remainder < standard_length).
- is_setup_configured: Kiểm tra xem người dùng đã cấu hình bất kỳ mục bổ sung nào chưa (kể cả cấu hình chỉ có band).
- create_run_snapshot: Tạo bản chụp độc lập, bất biến cho một phiên chạy QuickTakeoff.
- build_matrix_explanation: Tạo chuỗi tóm tắt hiển thị giao diện kết quả QuickTakeoff (kèm cảnh báo nếu cấu hình bất đồng bộ).
- build_notes_sheet_rows: Tạo các dòng bổ sung đính kèm vào sheet 'Ghi chú' của Excel (Sheet 5).
- sanitize_for_persistence: Bảo toàn dữ liệu gốc khi lưu qua settings_manager.
"""

from __future__ import unicode_literals
import copy
import math
import sys

# Hỗ trợ chuỗi tương thích Python 2/3
if sys.version_info[0] < 3:
    text_type = unicode
    string_types = (str, unicode)
else:
    text_type = str
    string_types = (str,)

VALID_CALC_METHODS = ("workbook", "geometry", "")
METHOD_LABELS = {
    "workbook": "Bảng tính chuẩn (Workbook formulas - QTO approved)",
    "geometry": "Hình học mô hình (Model geometry)",
    "": "Chưa chọn (Mặc định công thức bóc tách)",
}


def _clean_str(val):
    """
    Làm sạch chuỗi an toàn, bảo tồn nguyên vẹn ký tự Unicode, tiếng Việt có dấu
    và đường dẫn Windows nguyên bản (không thực hiện giải mã escape làm hỏng đường dẫn).
    """
    if val is None:
        return ""
    if sys.version_info[0] < 3:
        if isinstance(val, unicode):
            return val.strip()
        elif isinstance(val, str):
            try:
                return val.decode("utf-8").strip()
            except Exception:
                return text_type(val).strip()
        return text_type(val).strip()
    return str(val).strip()


def sanitize_for_persistence(obj):
    """
    Bảo toàn cấu trúc dữ liệu và chuỗi Unicode gốc.
    settings_manager đã ghi UTF-8 chuẩn xác, không áp dụng biến đổi escape/unescape.
    """
    return obj


def _is_finite_number(n):
    if n is None:
        return False
    if isinstance(n, (int, float)):
        return not (math.isnan(n) or math.isinf(n))
    return False


def _clean_num(val):
    """
    Chuẩn hóa giá trị số:
    None hoặc chuỗi rỗng -> None
    Số hoặc chuỗi số hợp lệ -> int (nếu nguyên) hoặc float
    Chuỗi không hợp lệ, nan, inf -> giữ nguyên chuỗi (để validator bắt lỗi chính xác)
    """
    if val is None:
        return None
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            return str(val)
        return int(val) if float(val).is_integer() else float(val)
    s = _clean_str(val)
    if not s:
        return None
    try:
        f = float(s)
        if math.isnan(f) or math.isinf(f):
            return s
        return int(f) if f.is_integer() else f
    except (ValueError, TypeError):
        return s


def _parse_float(val, field_name, errors):
    """
    Chuyển đổi số thực an toàn.
    Nếu để trống/None thì trả về None (không lỗi).
    Nếu nhập chuỗi không phải số hoặc là nan/inf thì ghi nhận lỗi vào errors (không fallback ngầm).
    """
    if val is None:
        return None
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            errors.append("Trường '{}' phải là số thực hữu hạn (nhận được: '{}').".format(field_name, val))
            return val
        return float(val)
    s = _clean_str(val)
    if not s:
        return None
    try:
        f = float(s)
        if math.isnan(f) or math.isinf(f):
            errors.append("Trường '{}' phải là số thực hữu hạn (nhận được: '{}').".format(field_name, s))
            return s
        return f
    except (ValueError, TypeError):
        errors.append("Trường '{}' phải là số hợp lệ (nhận được: '{}').".format(field_name, s))
        return s


def normalize_quantity_setup(raw_data):
    """
    Chuẩn hóa dict quy cách ma trận MEP.
    Không tự ý phát minh giá trị định mức mặc định nếu người dùng chưa cấu hình.
    Bảo toàn toàn bộ các trường dải quy cách (bands) và các key tùy chọn/lạ.
    Nếu cấu trúc section hoặc bands bị sai kiểu (không phải dict/list), giữ nguyên để validator báo lỗi.
    """
    if not isinstance(raw_data, dict):
        return raw_data

    def _norm_pipe_bands(bands_raw):
        if bands_raw is None:
            return []
        if not isinstance(bands_raw, list):
            return bands_raw
        cleaned = []
        for b in bands_raw:
            if isinstance(b, dict):
                item = dict(b)
                item.update({
                    "min_val": _clean_num(b.get("min_val")),
                    "max_val": _clean_num(b.get("max_val")),
                    "standard_length_mm": _clean_num(b.get("standard_length_mm")),
                    "min_remainder_mm": _clean_num(b.get("min_remainder_mm")),
                    "joint_type": _clean_str(b.get("joint_type")),
                    "pipe_type": _clean_str(b.get("pipe_type")),
                    "material": _clean_str(b.get("material")),
                    "item_code": _clean_str(b.get("item_code")),
                    "unit": _clean_str(b.get("unit")),
                })
                cleaned.append(item)
            else:
                cleaned.append(b)
        return cleaned

    def _norm_duct_bands(bands_raw):
        if bands_raw is None:
            return []
        if not isinstance(bands_raw, list):
            return bands_raw
        cleaned = []
        for b in bands_raw:
            if isinstance(b, dict):
                item = dict(b)
                item.update({
                    "shape": _clean_str(b.get("shape")),
                    "min_val": _clean_num(b.get("min_val")),
                    "max_val": _clean_num(b.get("max_val")),
                    "standard_length_mm": _clean_num(b.get("standard_length_mm")),
                    "min_remainder_mm": _clean_num(b.get("min_remainder_mm")),
                    "joint_type": _clean_str(b.get("joint_type")),
                    "sheet_thickness": _clean_str(b.get("sheet_thickness")),
                    "material": _clean_str(b.get("material")),
                    "item_code": _clean_str(b.get("item_code")),
                    "unit": _clean_str(b.get("unit")),
                })
                cleaned.append(item)
            else:
                cleaned.append(b)
        return cleaned

    normalized = dict(raw_data)

    pipe_raw = raw_data.get("pipe")
    if pipe_raw is not None and not isinstance(pipe_raw, dict):
        normalized["pipe"] = pipe_raw
    else:
        pipe_dict = pipe_raw if isinstance(pipe_raw, dict) else {}
        p_norm = dict(pipe_dict)
        p_norm.update({
            "pipe_type": _clean_str(pipe_dict.get("pipe_type")),
            "standard_length_mm": _clean_num(pipe_dict.get("standard_length_mm")),
            "min_remainder_mm": _clean_num(pipe_dict.get("min_remainder_mm")),
            "joint_type": _clean_str(pipe_dict.get("joint_type")),
            "item_code": _clean_str(pipe_dict.get("item_code")),
            "unit": _clean_str(pipe_dict.get("unit")),
            "basis_note": _clean_str(pipe_dict.get("basis_note")),
            "bands": _norm_pipe_bands(pipe_dict.get("bands")),
        })
        normalized["pipe"] = p_norm

    duct_raw = raw_data.get("duct")
    if duct_raw is not None and not isinstance(duct_raw, dict):
        normalized["duct"] = duct_raw
    else:
        duct_dict = duct_raw if isinstance(duct_raw, dict) else {}
        d_norm = dict(duct_dict)
        d_norm.update({
            "standard_length_mm": _clean_num(duct_dict.get("standard_length_mm")),
            "min_remainder_mm": _clean_num(duct_dict.get("min_remainder_mm")),
            "joint_type": _clean_str(duct_dict.get("joint_type")),
            "sheet_thickness": _clean_str(duct_dict.get("sheet_thickness")),
            "item_code": _clean_str(duct_dict.get("item_code")),
            "unit": _clean_str(duct_dict.get("unit")),
            "basis_note": _clean_str(duct_dict.get("basis_note")),
            "bands": _norm_duct_bands(duct_dict.get("bands")),
        })
        normalized["duct"] = d_norm

    tray_raw = raw_data.get("tray")
    if tray_raw is not None and not isinstance(tray_raw, dict):
        normalized["tray"] = tray_raw
    else:
        tray_dict = tray_raw if isinstance(tray_raw, dict) else {}
        t_norm = dict(tray_dict)
        t_norm.update({
            "standard_length_mm": _clean_num(tray_dict.get("standard_length_mm")),
            "joint_type": _clean_str(tray_dict.get("joint_type")),
            "item_code": _clean_str(tray_dict.get("item_code")),
            "unit": _clean_str(tray_dict.get("unit")),
            "basis_note": _clean_str(tray_dict.get("basis_note")),
        })
        normalized["tray"] = t_norm

    insul_raw = raw_data.get("insulation")
    if insul_raw is not None and not isinstance(insul_raw, dict):
        normalized["insulation"] = insul_raw
    else:
        insul_dict = insul_raw if isinstance(insul_raw, dict) else {}
        calc_method = _clean_str(insul_dict.get("calc_method")).lower()
        i_norm = dict(insul_dict)
        i_norm.update({
            "calc_method": calc_method,
            "material_description": _clean_str(insul_dict.get("material_description")),
            "unit": _clean_str(insul_dict.get("unit")),
            "basis_note": _clean_str(insul_dict.get("basis_note")),
        })
        normalized["insulation"] = i_norm

    return normalized


def validate_quantity_setup(setup_data):
    """
    Kiểm tra tính hợp lệ của cấu hình quy cách ma trận MEP.
    Trả về: (is_valid: bool, errors: list[str])
    Không dùng fallback ngầm để che giấu lỗi người dùng nhập.
    Kiểm tra đầy đủ kiểu container, số hữu hạn, khoảng dải, chiều dài > 0 và min_remainder < standard_length.
    """
    errors = []
    if not isinstance(setup_data, dict):
        return False, ["Dữ liệu cấu hình quy cách không phải định dạng đối tượng hợp lệ (nhận được: {}).".format(type(setup_data).__name__)]

    # 0. Kiểm tra kiểu container của từng phân hệ
    sections = [("pipe", "Ống nước (Pipe)"), ("duct", "Ống gió (Duct)"), ("tray", "Máng cáp (Tray)"), ("insulation", "Bảo ôn (Insulation)")]
    for sec_key, sec_name in sections:
        if sec_key in setup_data and setup_data[sec_key] is not None:
            if not isinstance(setup_data[sec_key], dict):
                errors.append("Mục '{}' phải là đối tượng từ điển dict (nhận được: {}).".format(sec_name, type(setup_data[sec_key]).__name__))

    # 1. Tab 1: Pipe
    p = setup_data.get("pipe")
    if isinstance(p, dict):
        # Kiểm tra bands của Pipe
        if "bands" in p and p["bands"] is not None:
            if not isinstance(p["bands"], list):
                errors.append("Trường 'bands' của Pipe phải là danh sách (nhận được: {}).".format(type(p["bands"]).__name__))
            else:
                for idx, b in enumerate(p["bands"], 1):
                    if not isinstance(b, dict):
                        errors.append("Pipe Band {}: Dòng dữ liệu không phải định dạng đối tượng hợp lệ.".format(idx))
                        continue
                    b_min = _parse_float(b.get("min_val"), "Pipe Band {} DN min".format(idx), errors)
                    b_max = _parse_float(b.get("max_val"), "Pipe Band {} DN max".format(idx), errors)
                    if _is_finite_number(b_min) and b_min < 0:
                        errors.append("Pipe Band {}: DN min phải >= 0 (nhập: {}).".format(idx, b_min))
                    if _is_finite_number(b_max) and b_max < 0:
                        errors.append("Pipe Band {}: DN max phải >= 0 (nhập: {}).".format(idx, b_max))
                    if _is_finite_number(b_min) and _is_finite_number(b_max):
                        if b_min > b_max:
                            errors.append("Pipe Band {}: Dải đường kính min ({}) lớn hơn max ({}).".format(idx, b_min, b_max))

                    b_len = _parse_float(b.get("standard_length_mm"), "Pipe Band {} Chiều dài chuẩn".format(idx), errors)
                    b_rem = _parse_float(b.get("min_remainder_mm"), "Pipe Band {} Đoạn ngắn min".format(idx), errors)
                    if _is_finite_number(b_len) and b_len <= 0:
                        errors.append("Pipe Band {}: Chiều dài tiêu chuẩn phải > 0 mm (nhập: {}).".format(idx, b_len))
                    if _is_finite_number(b_rem) and b_rem < 0:
                        errors.append("Pipe Band {}: Đoạn ngắn tối thiểu phải >= 0 mm (nhập: {}).".format(idx, b_rem))
                    if _is_finite_number(b_len) and _is_finite_number(b_rem):
                        if b_rem >= b_len:
                            errors.append("Pipe Band {}: Đoạn ngắn tối thiểu ({} mm) không được lớn hơn hoặc bằng chiều dài chuẩn ({} mm).".format(idx, b_rem, b_len))

        p_len = _parse_float(p.get("standard_length_mm"), "Chiều dài ống tiêu chuẩn (Tab 1)", errors)
        p_rem = _parse_float(p.get("min_remainder_mm"), "Đoạn ống ngắn tối thiểu (Tab 1)", errors)

        if _is_finite_number(p_len) and p_len <= 0:
            errors.append("Chiều dài ống tiêu chuẩn phải > 0 mm (nhập: {}).".format(p_len))
        if _is_finite_number(p_rem) and p_rem < 0:
            errors.append("Đoạn ống ngắn tối thiểu phải >= 0 mm (nhập: {}).".format(p_rem))
        if _is_finite_number(p_len) and _is_finite_number(p_rem):
            if p_rem >= p_len:
                errors.append("Đoạn ống ngắn tối thiểu ({} mm) không được lớn hơn hoặc bằng chiều dài ống chuẩn ({} mm).".format(p_rem, p_len))

    # 2. Tab 2: Duct & Tray
    d = setup_data.get("duct")
    if isinstance(d, dict):
        # Kiểm tra bands của Duct
        if "bands" in d and d["bands"] is not None:
            if not isinstance(d["bands"], list):
                errors.append("Trường 'bands' của Duct phải là danh sách (nhận được: {}).".format(type(d["bands"]).__name__))
            else:
                for idx, b in enumerate(d["bands"], 1):
                    if not isinstance(b, dict):
                        errors.append("Duct Band {}: Dòng dữ liệu không phải định dạng đối tượng hợp lệ.".format(idx))
                        continue
                    b_min = _parse_float(b.get("min_val"), "Duct Band {} Cỡ min".format(idx), errors)
                    b_max = _parse_float(b.get("max_val"), "Duct Band {} Cỡ max".format(idx), errors)
                    if _is_finite_number(b_min) and b_min < 0:
                        errors.append("Duct Band {}: Kích thước min phải >= 0 (nhập: {}).".format(idx, b_min))
                    if _is_finite_number(b_max) and b_max < 0:
                        errors.append("Duct Band {}: Kích thước max phải >= 0 (nhập: {}).".format(idx, b_max))
                    if _is_finite_number(b_min) and _is_finite_number(b_max):
                        if b_min > b_max:
                            errors.append("Duct Band {}: Dải kích thước min ({}) lớn hơn max ({}).".format(idx, b_min, b_max))

                    b_len = _parse_float(b.get("standard_length_mm"), "Duct Band {} Chiều dài chuẩn".format(idx), errors)
                    b_rem = _parse_float(b.get("min_remainder_mm"), "Duct Band {} Đốt ngắn min".format(idx), errors)
                    if _is_finite_number(b_len) and b_len <= 0:
                        errors.append("Duct Band {}: Chiều dài tiêu chuẩn phải > 0 mm (nhập: {}).".format(idx, b_len))
                    if _is_finite_number(b_rem) and b_rem < 0:
                        errors.append("Duct Band {}: Đốt ngắn tối thiểu phải >= 0 mm (nhập: {}).".format(idx, b_rem))
                    if _is_finite_number(b_len) and _is_finite_number(b_rem):
                        if b_rem >= b_len:
                            errors.append("Duct Band {}: Đốt ngắn tối thiểu ({} mm) không được lớn hơn hoặc bằng chiều dài chuẩn ({} mm).".format(idx, b_rem, b_len))

        d_len = _parse_float(d.get("standard_length_mm"), "Chiều dài đốt ống gió chuẩn (Tab 2)", errors)
        d_rem = _parse_float(d.get("min_remainder_mm"), "Đốt ống gió ngắn tối thiểu (Tab 2)", errors)

        if _is_finite_number(d_len) and d_len <= 0:
            errors.append("Chiều dài đốt ống gió chuẩn phải > 0 mm (nhập: {}).".format(d_len))
        if _is_finite_number(d_rem) and d_rem < 0:
            errors.append("Đốt ống gió ngắn tối thiểu phải >= 0 mm (nhập: {}).".format(d_rem))
        if _is_finite_number(d_len) and _is_finite_number(d_rem):
            if d_rem >= d_len:
                errors.append("Đốt ống gió ngắn tối thiểu ({} mm) không được lớn hơn hoặc bằng chiều dài đốt chuẩn ({} mm).".format(d_rem, d_len))

        _validate_duct_extra(d, errors)

    t = setup_data.get("tray")
    if isinstance(t, dict):
        t_len = _parse_float(t.get("standard_length_mm"), "Chiều dài cây máng cáp chuẩn (Tab 2)", errors)
        if _is_finite_number(t_len) and t_len <= 0:
            errors.append("Chiều dài cây máng cáp chuẩn phải > 0 mm (nhập: {}).".format(t_len))

    # 3. Tab 3: Insulation
    ins = setup_data.get("insulation")
    if isinstance(ins, dict):
        c_method = ins.get("calc_method", "")
        if c_method and c_method not in VALID_CALC_METHODS:
            errors.append("Phương pháp tính bảo ôn '{}' không nằm trong danh mục hỗ trợ (chỉ chấp nhận: 'workbook', 'geometry').".format(c_method))

    return len(errors) == 0, errors


def is_setup_configured(setup_data):
    """
    Kiểm tra xem người dùng đã cấu hình bất kỳ mục bổ sung nào chưa.
    Nhận diện chính xác cả trường hợp chỉ có dải phân đoạn (band-only)
    hoặc dữ liệu cấu hình thô không hợp lệ/cần cảnh báo.
    """
    if not isinstance(setup_data, dict):
        return setup_data is not None and setup_data != ""

    for sec_key in ("pipe", "duct", "tray", "insulation"):
        if sec_key in setup_data and setup_data[sec_key] is not None:
            sec_val = setup_data[sec_key]
            if not isinstance(sec_val, dict):
                return True
            for k, v in sec_val.items():
                if k == "bands":
                    if not isinstance(v, list):
                        if v is not None and v != "":
                            return True
                    else:
                        for b in v:
                            if not isinstance(b, dict):
                                if b is not None and b != "":
                                    return True
                            else:
                                for bk, bv in b.items():
                                    if bv is not None and _clean_str(bv) != "":
                                        return True
                elif sec_key == "duct" and k in DUCT_EXTRA_KEYS:
                    if _has_content(v):
                        return True
                else:
                    if v is not None and _clean_str(v) != "":
                        return True
    return False


def create_run_snapshot(mep_settings):
    """
    Tạo bản chụp sâu độc lập (deep-copy snapshot) của quy cách ma trận MEP
    tại thời điểm chạy QuickTakeoff.
    Bảo đảm việc mở lại và sửa đổi MepConfig sau đó không làm thay đổi
    cơ sở giải trình hoặc dữ liệu xuất Excel của phiên chạy hiện tại.
    """
    if not isinstance(mep_settings, dict):
        mep_settings = {}
    raw_setup = mep_settings.get("quantity_setup")
    if not isinstance(raw_setup, dict):
        return copy.deepcopy(raw_setup) if raw_setup is not None else {}
    norm = normalize_quantity_setup(raw_setup)
    return copy.deepcopy(norm)


def build_matrix_explanation(setup_data):
    """
    Tạo đoạn văn bản giải trình hiển thị trong kết quả QuickTakeoff
    về cơ sở ma trận MEP đã được áp dụng.
    Nếu cấu hình có lỗi/bất đồng bộ, trình bày cảnh báo rõ ràng thay vì
    báo thiếu hoặc hiển thị giá trị sai lệch như căn cứ đã duyệt.
    """
    if not is_setup_configured(setup_data):
        return (
            "Chưa cấu hình quy cách gia công bổ sung trong MepConfig.\n"
            "(Báo cáo hiện sử dụng kích thước hình học mô hình và công thức bóc tách chuẩn đã được phê duyệt)."
        )

    norm = normalize_quantity_setup(setup_data) if isinstance(setup_data, dict) else {}
    valid, errors = validate_quantity_setup(setup_data)

    lines = ["=== CƠ SỞ TỪ MA TRẬN MEP (MepConfig) ==="]

    if not valid and errors:
        lines.append("[CẢNH BÁO BẤT ĐỒNG BỘ / DỮ LIỆU CHƯA HỢP LỆ TRONG MA TRẬN MEP]")
        for err in errors:
            lines.append("  ⚠ " + err)
        lines.append("  (Hạng mục có thông số chưa hợp lệ được bóc tách theo đo đạc hình học mô hình mặc định).")
        lines.append("")

    # Pipe
    p = norm.get("pipe") if isinstance(norm, dict) and isinstance(norm.get("pipe"), dict) else {}
    p_parts = []
    if p.get("pipe_type"):
        p_parts.append("Loại ống: {}".format(p["pipe_type"]))
    if p.get("standard_length_mm") is not None and str(p.get("standard_length_mm")).strip():
        p_parts.append("Đoạn chuẩn: {} mm".format(p["standard_length_mm"]))
    if p.get("min_remainder_mm") is not None and str(p.get("min_remainder_mm")).strip():
        p_parts.append("Đoạn ngắn min: {} mm".format(p["min_remainder_mm"]))
    if p.get("joint_type"):
        p_parts.append("Kiểu mối nối: {}".format(p["joint_type"]))
    if p.get("item_code"):
        p_parts.append("Mã hiệu: {}".format(p["item_code"]))
    if p.get("unit"):
        p_parts.append("ĐVT: {}".format(p["unit"]))
    if p_parts:
        lines.append("• Ống nước (Pipe): " + ", ".join(p_parts))
    if p.get("basis_note"):
        lines.append("  Ghi chú: {}".format(p["basis_note"]))

    # Pipe Bands
    p_bands = p.get("bands") if isinstance(p.get("bands"), list) else []
    if p_bands:
        for idx, b in enumerate(p_bands, 1):
            if not isinstance(b, dict):
                continue
            b_desc = []
            min_v = b.get("min_val")
            max_v = b.get("max_val")
            if min_v is not None or max_v is not None:
                b_desc.append("DN {}-{}".format(min_v if min_v is not None else 0, max_v if max_v is not None else "+"))
            if b.get("standard_length_mm") is not None:
                b_desc.append("L_std: {} mm".format(b["standard_length_mm"]))
            if b.get("min_remainder_mm") is not None:
                b_desc.append("L_min_rem: {} mm".format(b["min_remainder_mm"]))
            if b.get("joint_type"):
                b_desc.append("Nối: {}".format(b["joint_type"]))
            if b.get("pipe_type") or b.get("material"):
                b_desc.append("VL: {}".format(b.get("pipe_type") or b.get("material")))
            if b.get("item_code"):
                b_desc.append("Mã: {}".format(b["item_code"]))
            if b_desc:
                lines.append("  - Pipe Band #{}: {}".format(idx, ", ".join(b_desc)))

    # Duct
    d = norm.get("duct") if isinstance(norm, dict) and isinstance(norm.get("duct"), dict) else {}
    d_parts = []
    if d.get("standard_length_mm") is not None and str(d.get("standard_length_mm")).strip():
        d_parts.append("Đốt chuẩn: {} mm".format(d["standard_length_mm"]))
    if d.get("min_remainder_mm") is not None and str(d.get("min_remainder_mm")).strip():
        d_parts.append("Đốt ngắn min: {} mm".format(d["min_remainder_mm"]))
    if d.get("joint_type"):
        d_parts.append("Kiểu nẹp/bích: {}".format(d["joint_type"]))
    if d.get("sheet_thickness"):
        d_parts.append("Độ dày/vật liệu tôn: {}".format(d["sheet_thickness"]))
    if d.get("item_code"):
        d_parts.append("Mã hiệu: {}".format(d["item_code"]))
    if d.get("unit"):
        d_parts.append("ĐVT: {}".format(d["unit"]))
    if d_parts:
        lines.append("• Ống gió (Duct): " + ", ".join(d_parts))
    if d.get("basis_note"):
        lines.append("  Ghi chú: {}".format(d["basis_note"]))

    # Duct Bands
    d_bands = d.get("bands") if isinstance(d.get("bands"), list) else []
    if d_bands:
        for idx, b in enumerate(d_bands, 1):
            if not isinstance(b, dict):
                continue
            b_desc = []
            shape = b.get("shape", "")
            if shape:
                b_desc.append("Hình dạng: {}".format(shape))
            min_v = b.get("min_val")
            max_v = b.get("max_val")
            if min_v is not None or max_v is not None:
                b_desc.append("Cỡ {}-{} mm".format(min_v if min_v is not None else 0, max_v if max_v is not None else "+"))
            if b.get("standard_length_mm") is not None:
                b_desc.append("L_std: {} mm".format(b["standard_length_mm"]))
            if b.get("min_remainder_mm") is not None:
                b_desc.append("L_min_rem: {} mm".format(b["min_remainder_mm"]))
            if b.get("joint_type"):
                b_desc.append("Nối/Bích: {}".format(b["joint_type"]))
            if b.get("sheet_thickness"):
                b_desc.append("Độ dày: {}".format(b["sheet_thickness"]))
            if b.get("material"):
                b_desc.append("VL: {}".format(b["material"]))
            if b.get("item_code"):
                b_desc.append("Mã: {}".format(b["item_code"]))
            if b_desc:
                lines.append("  - Duct Band #{}: {}".format(idx, ", ".join(b_desc)))

    # Duct: thông tin bổ sung có cấu trúc (tôn, tăng cứng, giá đỡ, bọc EI)
    d_extra = duct_extra_summary(d)
    if d_extra:
        lines.append("• Ống gió - quy cách bổ sung ({}):".format(CONSUMPTION_INFO))
        for label, text in d_extra:
            lines.append("  - {}: {}".format(label, text))

    # Tray
    t = norm.get("tray") if isinstance(norm, dict) and isinstance(norm.get("tray"), dict) else {}
    t_parts = []
    if t.get("standard_length_mm") is not None and str(t.get("standard_length_mm")).strip():
        t_parts.append("Cây chuẩn: {} mm".format(t["standard_length_mm"]))
    if t.get("joint_type"):
        t_parts.append("Phụ kiện nối: {}".format(t["joint_type"]))
    if t.get("item_code"):
        t_parts.append("Mã hiệu: {}".format(t["item_code"]))
    if t.get("unit"):
        t_parts.append("ĐVT: {}".format(t["unit"]))
    if t_parts:
        lines.append("• Máng cáp (Tray): " + ", ".join(t_parts))
    if t.get("basis_note"):
        lines.append("  Ghi chú: {}".format(t["basis_note"]))

    # Insulation
    ins = norm.get("insulation") if isinstance(norm, dict) and isinstance(norm.get("insulation"), dict) else {}
    ins_parts = []
    if ins.get("calc_method"):
        ins_parts.append("Cơ sở tính: {}".format(METHOD_LABELS.get(ins["calc_method"], ins["calc_method"])))
    if ins.get("material_description"):
        ins_parts.append("Vật liệu: {}".format(ins["material_description"]))
    if ins.get("unit"):
        ins_parts.append("ĐVT: {}".format(ins["unit"]))
    if ins_parts:
        lines.append("• Bảo ôn (Insulation): " + ", ".join(ins_parts))
    if ins.get("basis_note"):
        lines.append("  Ghi chú: {}".format(ins["basis_note"]))

    lines.append("")
    lines.append("* Lưu ý: Các giá trị trên là quy cách đặc tả được cấu hình trong MepConfig làm cơ sở đối chiếu; khối lượng thực tế trong bảng được đo từ hình học và thuộc tính cấu kiện trong mô hình Revit.")
    return "\n".join(lines)


def build_notes_sheet_rows(setup_data):
    """
    Tạo danh sách các dòng [tiêu đề, nội dung] bổ sung để append vào
    sheet 'Ghi chú' (Sheet 5) của file Excel QuickTakeoff.
    Tuyệt đối không tạo sheet thứ 6.
    Trình bày cả cấu hình dải quy cách (bands) và ghi nhận cảnh báo nếu có.
    """
    rows = []
    rows.append(["---", "---"])
    rows.append(["CƠ SỞ TỪ MA TRẬN MEP (MepConfig)", "Nội dung quy chuẩn"])

    if not is_setup_configured(setup_data):
        rows.append(["Quy cách gia công bổ sung", "Chưa cấu hình trong MepConfig (sử dụng thông số hình học và công thức mẫu chuẩn)."])
        return rows

    norm = normalize_quantity_setup(setup_data) if isinstance(setup_data, dict) else {}
    valid, errors = validate_quantity_setup(setup_data)

    if not valid and errors:
        rows.append(["CẢNH BÁO BẤT ĐỒNG BỘ MA TRẬN MEP", "; ".join(errors)])

    # Pipe rows
    p = norm.get("pipe") if isinstance(norm, dict) and isinstance(norm.get("pipe"), dict) else {}
    p_info = []
    if p.get("pipe_type"):
        p_info.append("Loại: {}".format(p["pipe_type"]))
    if p.get("standard_length_mm") is not None and str(p.get("standard_length_mm")).strip():
        p_info.append("L_std: {} mm".format(p["standard_length_mm"]))
    if p.get("min_remainder_mm") is not None and str(p.get("min_remainder_mm")).strip():
        p_info.append("L_min_remainder: {} mm".format(p["min_remainder_mm"]))
    if p.get("joint_type"):
        p_info.append("Mối nối: {}".format(p["joint_type"]))
    if p.get("item_code"):
        p_info.append("Mã: {}".format(p["item_code"]))
    if p.get("unit"):
        p_info.append("ĐVT: {}".format(p["unit"]))
    if p_info:
        rows.append(["Ống nước (Pipe) - Quy cách", "; ".join(p_info)])
    if p.get("basis_note"):
        rows.append(["Ống nước (Pipe) - Cơ sở tham chiếu", p["basis_note"]])

    # Pipe band rows
    p_bands = p.get("bands") if isinstance(p.get("bands"), list) else []
    for idx, b in enumerate(p_bands, 1):
        if not isinstance(b, dict):
            continue
        b_info = []
        min_v = b.get("min_val")
        max_v = b.get("max_val")
        if min_v is not None or max_v is not None:
            b_info.append("DN {}-{}".format(min_v if min_v is not None else 0, max_v if max_v is not None else "+"))
        if b.get("standard_length_mm") is not None:
            b_info.append("L_std: {} mm".format(b["standard_length_mm"]))
        if b.get("min_remainder_mm") is not None:
            b_info.append("L_min_rem: {} mm".format(b["min_remainder_mm"]))
        if b.get("joint_type"):
            b_info.append("Nối: {}".format(b["joint_type"]))
        if b.get("pipe_type") or b.get("material"):
            b_info.append("Loại/VL: {}".format(b.get("pipe_type") or b.get("material")))
        if b.get("item_code"):
            b_info.append("Mã: {}".format(b["item_code"]))
        if b.get("unit"):
            b_info.append("ĐVT: {}".format(b["unit"]))
        if b_info:
            rows.append(["Ống nước - Dải quy cách #{}".format(idx), "; ".join(b_info)])

    # Duct rows
    d = norm.get("duct") if isinstance(norm, dict) and isinstance(norm.get("duct"), dict) else {}
    d_info = []
    if d.get("standard_length_mm") is not None and str(d.get("standard_length_mm")).strip():
        d_info.append("L_std: {} mm".format(d["standard_length_mm"]))
    if d.get("min_remainder_mm") is not None and str(d.get("min_remainder_mm")).strip():
        d_info.append("L_min_remainder: {} mm".format(d["min_remainder_mm"]))
    if d.get("joint_type"):
        d_info.append("Mối nối: {}".format(d["joint_type"]))
    if d.get("sheet_thickness"):
        d_info.append("Độ dày/Tôn: {}".format(d["sheet_thickness"]))
    if d.get("item_code"):
        d_info.append("Mã: {}".format(d["item_code"]))
    if d.get("unit"):
        d_info.append("ĐVT: {}".format(d["unit"]))
    if d_info:
        rows.append(["Ống gió (Duct) - Quy cách", "; ".join(d_info)])
    if d.get("basis_note"):
        rows.append(["Ống gió (Duct) - Cơ sở tham chiếu", d["basis_note"]])

    # Duct band rows
    d_bands = d.get("bands") if isinstance(d.get("bands"), list) else []
    for idx, b in enumerate(d_bands, 1):
        if not isinstance(b, dict):
            continue
        b_info = []
        if b.get("shape"):
            b_info.append("Hình dạng: {}".format(b["shape"]))
        min_v = b.get("min_val")
        max_v = b.get("max_val")
        if min_v is not None or max_v is not None:
            b_info.append("Cỡ {}-{} mm".format(min_v if min_v is not None else 0, max_v if max_v is not None else "+"))
        if b.get("standard_length_mm") is not None:
            b_info.append("L_std: {} mm".format(b["standard_length_mm"]))
        if b.get("min_remainder_mm") is not None:
            b_info.append("L_min_rem: {} mm".format(b["min_remainder_mm"]))
        if b.get("joint_type"):
            b_info.append("Nối/Bích: {}".format(b["joint_type"]))
        if b.get("sheet_thickness"):
            b_info.append("Độ dày: {}".format(b["sheet_thickness"]))
        if b.get("material"):
            b_info.append("VL: {}".format(b["material"]))
        if b.get("item_code"):
            b_info.append("Mã: {}".format(b["item_code"]))
        if b.get("unit"):
            b_info.append("ĐVT: {}".format(b["unit"]))
        if b_info:
            rows.append(["Ống gió - Dải quy cách #{}".format(idx), "; ".join(b_info)])

    # Duct: thông tin bổ sung có cấu trúc (THAM CHIẾU)
    for label, text in duct_extra_summary(d):
        rows.append([label, text])

    # Tray rows
    t = norm.get("tray") if isinstance(norm, dict) and isinstance(norm.get("tray"), dict) else {}
    t_info = []
    if t.get("standard_length_mm") is not None and str(t.get("standard_length_mm")).strip():
        t_info.append("L_std: {} mm".format(t["standard_length_mm"]))
    if t.get("joint_type"):
        t_info.append("Phụ kiện liên kết: {}".format(t["joint_type"]))
    if t.get("item_code"):
        t_info.append("Mã: {}".format(t["item_code"]))
    if t.get("unit"):
        t_info.append("ĐVT: {}".format(t["unit"]))
    if t_info:
        rows.append(["Máng cáp (Tray) - Quy cách", "; ".join(t_info)])
    if t.get("basis_note"):
        rows.append(["Máng cáp (Tray) - Cơ sở tham chiếu", t["basis_note"]])

    # Insulation rows
    ins = norm.get("insulation") if isinstance(norm, dict) and isinstance(norm.get("insulation"), dict) else {}
    ins_info = []
    if ins.get("calc_method"):
        ins_info.append("Cơ sở tính: {}".format(METHOD_LABELS.get(ins["calc_method"], ins["calc_method"])))
    if ins.get("material_description"):
        ins_info.append("Vật liệu: {}".format(ins["material_description"]))
    if ins.get("unit"):
        ins_info.append("ĐVT: {}".format(ins["unit"]))
    if ins_info:
        rows.append(["Bảo ôn (Insulation) - Quy cách", "; ".join(ins_info)])
    if ins.get("basis_note"):
        rows.append(["Bảo ôn (Insulation) - Cơ sở tham chiếu", ins["basis_note"]])

    rows.append(["Lưu ý quy cách", "Quy cách cấu hình là cơ sở đặc tả tham chiếu, không thay thế kích thước đo đạc thực tế từ mô hình."])
    return rows


# ============================================================================
# DUCT-UI-LAYOUT: dữ liệu ống gió có cấu trúc (additive, THAM CHIẾU)
# Lưu trong MepConfig.quantity_setup.duct. Không công cụ nào tự áp dụng các giá trị này.
# Nguồn chép từ ảnh dự án; ranh giới chưa rõ được giữ nguyên và đánh dấu "Cần xác nhận".
# ============================================================================
NA_TEXT = "—"
MISSING_TEXT = "Chưa cấu hình"
UNRESOLVED_TEXT = "Cần xác nhận"

STATUS_LABELS = {
    "as_source": "Theo ảnh",
    "needs_confirmation": "Cần xác nhận",
    "not_configured": "Chưa cấu hình",
}
VALID_STATUSES = ("", "as_source", "needs_confirmation", "not_configured")
MIN_OPS = ("", ">=", ">")
MAX_OPS = ("", "<=", "<")

CONSUMPTION_INFO = "THAM CHIẾU — riêng Family/Type người dùng chọn được Support dùng theo chiều rộng khi bật ma trận; các định mức khác chưa tự áp dụng."
CONSUMPTION_HANGER = "ĐANG DÙNG — công cụ Support đọc các giá trị này khi đặt giá đỡ ống gió."
CONSUMPTION_SUMMARY = "ĐANG DÙNG — QuickTakeoff chỉ đọc để hiển thị/ghi chú; không đổi khối lượng đo."

DUCT_TABLE_KEYS = ("sheet_bands", "stiffening_bands", "support_bands", "ei_rules")
# Superseded reference data: sheet thickness lives in the fabrication rules, stiffening /
# EI rods in the order workbook's "Tra cứu tăng cứng" sheet. Not saved, not printed.
LEGACY_DUCT_KEYS = ("sheet_bands", "stiffening_bands", "ei_rules", "stiffening_layout", "ei_setup")
DUCT_DICT_KEYS = ("stiffening_layout", "support_setup", "ei_setup")
DUCT_EXTRA_KEYS = DUCT_TABLE_KEYS + DUCT_DICT_KEYS

_STATUS_FIELDS = [
    ("status", "Trạng thái", "status"),
    ("confirm_note", "Nội dung cần xác nhận", "text"),
]


def _interval_fields(axis_caption, axis_key_prefix, shared_prefix=""):
    return [
        (axis_key_prefix + "min_mm", axis_caption + " từ (mm)", "num"),
        (axis_key_prefix + "min_op", "Cận dưới (≥ hoặc >)", "op_min"),
        (axis_key_prefix + "max_mm", axis_caption + " đến (mm)", "num"),
        (axis_key_prefix + "max_op", "Cận trên (≤ hoặc <)", "op_max"),
    ]


DUCT_TABLE_SPECS = {
    "sheet_bands": {
        "title": "Tôn ống gió chữ nhật theo cạnh dài nhất W",
        "short": "Tôn",
        "axis": "W",
        "interval": ("min_mm", "min_op", "max_mm", "max_op"),
        "columns": ["Cạnh dài nhất W (mm)", "Tôn (mm)", "Dung sai (mm)", "Trạng thái"],
        "fields": [("source_label", "Nhãn nguồn (W)", "text")]
        + _interval_fields("W", "")
        + [("thickness_mm", "Tôn (mm)", "num"), ("tolerance_mm", "Dung sai ± (mm)", "num")]
        + _STATUS_FIELDS + [("note", "Ghi chú", "text")],
    },
    "stiffening_bands": {
        "title": "Tăng cứng thân ống theo cạnh lớn nhất",
        "short": "Tăng cứng thân",
        "axis": "Cạnh lớn",
        "interval": ("min_mm", "min_op", "max_mm", "max_op"),
        "columns": ["Cạnh lớn nhất (mm)", "Quy cách tăng cứng", "Ghi chú"],
        "fields": [("source_label", "Nhãn nguồn (cạnh lớn)", "text")]
        + _interval_fields("Cạnh lớn", "")
        + [("spec_text", "Quy cách (nguyên văn)", "text"),
           ("bead_mm", "Gân nổi (mm)", "num"),
           ("profile_a_mm", "Thép V cạnh a (mm)", "num"),
           ("profile_b_mm", "Thép V cạnh b (mm)", "num"),
           ("profile_t_mm", "Thép V dày (mm)", "num")]
        + _STATUS_FIELDS + [("note", "Ghi chú", "text")],
    },
    "support_bands": {
        "title": "Giá treo & đỡ ống gió theo kích cỡ",
        "short": "Giá đỡ",
        "axis": "Kích cỡ",
        "interval": ("min_mm", "min_op", "max_mm", "max_op"),
        "columns": ["Chiều rộng (mm)", "Tôn (mm)", "Nẹp H×T @1.2m", "Gia cường", "Thép C đỡ",
                    "Thép V đỡ", "U strut", "Ty/nở Ø (mm)", "Family/Type"],
        "fields": [("source_label", "Nhãn nguồn (kích cỡ)", "text")]
        + _interval_fields("Kích cỡ", "")
        + [("sheet_mm", "Tôn (mm)", "num"),
           ("batten_text", "Nẹp H×T @1.2m", "text"),
           ("reinforcement_text", "Gia cường", "text"),
           ("steel_c_text", "Thép C đỡ", "text"),
           ("steel_v_text", "Thép V đỡ", "text"),
           ("steel_u_text", "U strut", "text"),
           ("rod_mm", "Ty Ø (mm)", "num"),
           ("anchor_mm", "Nở Ø (mm)", "num"),
           ("spacing_h_mm", "Bước đỡ ngang (mm)", "num"),
           ("spacing_v_mm", "Bước đỡ đứng (mm)", "num")]
        + _STATUS_FIELDS + [("note", "Ghi chú", "text")],
    },
    "ei_rules": {
        "title": "Tấm chống cháy & tăng cứng EI",
        "short": "Bọc EI",
        "axis": "W",
        "interval": ("w_min", "w_min_op", "w_max", "w_max_op"),
        "group_by": "ei_label",
        "columns": ["Cấp EI", "Cạnh lớn nhất W (mm)", "Tấm (lớp × mm)", "L dải 1", "L dải 2", "Điều kiện"],
        "fields": [("ei_label", "Cấp EI (nguyên văn)", "text"),
                   ("ei_classes", "Các cấp EI (30, 45, 60)", "intlist"),
                   ("w_label", "Nhãn nguồn (W)", "text"),
                   ("w_min", "W từ (mm)", "num"), ("w_min_op", "Cận dưới (≥ hoặc >)", "op_min"),
                   ("w_max", "W đến (mm)", "num"), ("w_max_op", "Cận trên (≤ hoặc <)", "op_max"),
                   ("layers", "Số lớp tấm", "int"), ("layer_mm", "Dày mỗi lớp (mm)", "num"),
                   ("l1_n", "Dải L1: số thanh n", "int"), ("l1_m", "Dải L1: ty M", "text"),
                   ("l2_n", "Dải L2: số thanh n", "int"), ("l2_m", "Dải L2: ty M", "text"),
                   ("condition", "Điều kiện (nguyên văn)", "text")]
        + _STATUS_FIELDS + [("note", "Ghi chú", "text")],
    },
}

DUCT_DICT_SPECS = {
    "stiffening_layout": {
        "title": "Vị trí & khoảng cách tăng cứng",
        "fields": [("middle_l_min_mm", "Tăng cứng giữa ống khi L từ (mm)", "num"),
                   ("middle_l_max_mm", "… đến L (mm)", "num"),
                   ("max_segment_mm", "Đốt tối đa theo hình (mm)", "num"),
                   ("bead_pitch_mm", "Gân cách nhau (mm)", "num"),
                   ("end_offset_mm", "Gân đầu cách đầu ống (mm)", "num")]
        + _STATUS_FIELDS + [("note", "Ghi chú", "text")],
    },
    "support_setup": {
        "title": "Cơ sở tra kích cỡ giá đỡ",
        "fields": [("size_basis_text", "Cơ sở kích cỡ theo nguồn", "text")]
        + _STATUS_FIELDS + [("note", "Ghi chú", "text")],
    },
    "ei_setup": {
        "title": "Bọc EI: sản phẩm, hệ thống & giới hạn áp dụng",
        "fields": [("product", "Sản phẩm tấm (nguyên văn)", "text"),
                   ("system_filter", "Hệ thống áp dụng (SAD, RAD…)", "text"),
                   ("duct_type_filter", "Loại ống gió áp dụng", "text"),
                   ("l1_label", "Nhãn dải L1", "text"),
                   ("l1_min_mm", "L1 từ (mm)", "num"), ("l1_max_mm", "L1 đến (mm)", "num"),
                   ("l2_label", "Nhãn dải L2", "text"),
                   ("l2_min_mm", "L2 từ (mm)", "num"), ("l2_max_mm", "L2 đến (mm)", "num"),
                   ("applicability_note", "Giới hạn áp dụng", "text")]
        + _STATUS_FIELDS + [("note", "Ghi chú", "text")],
    },
}

DEFAULT_EI_L1_LABEL = "600 ≤ L ≤ 1200"
DEFAULT_EI_L2_LABEL = "1200 ≤ L ≤ 1800"


def duct_control_name(key, field):
    """Tên control XAML chính: cbDct_<key>_<field> cho status/toán tử, txtDct_<key>_<field> cho còn lại."""
    if field == "status" or field.endswith("_op"):
        return "cbDct_{}_{}".format(key, field)
    return "txtDct_{}_{}".format(key, field)


def duct_control_candidates(key, field):
    """Danh sách tên control ứng viên (cả cbDct_ và txtDct_) để tìm đúng bất kể control trong XAML."""
    pri = duct_control_name(key, field)
    alt = "txtDct_{}_{}".format(key, field) if pri.startswith("cbDct_") else "cbDct_{}_{}".format(key, field)
    return [pri, alt]


# ---------------------------------------------------------------- parsing/format
def _fmt_num(v):
    if isinstance(v, bool):
        return text_type(v)
    if isinstance(v, int):
        return text_type(v)
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return text_type(v)
        if v.is_integer():
            return text_type(int(v))
        return text_type("%.6g" % v)
    return _clean_str(v)


def _norm_op(text, minimal):
    s = _clean_str(text).replace(" ", "")
    table = {"≥": ">=", "=>": ">=", ">=": ">=", ">": ">", "≤": "<=", "=<": "<=", "<=": "<=", "<": "<"}
    return table.get(s, s)


def _norm_status(text):
    s = _clean_str(text)
    low = s.lower()
    if low in STATUS_LABELS:
        return low
    for key, label in STATUS_LABELS.items():
        if label.lower() == low:
            return key
    return s


def parse_field_text(kind, text):
    """Chuyển chuỗi trong ô nhập thành (giá trị lưu, na). Rỗng -> None/""; '—' -> (None, True)."""
    s = _clean_str(text)
    if kind in ("op_min", "op_max"):
        return _norm_op(s, kind == "op_min"), False
    if kind == "status":
        return _norm_status(s), False
    if s == "":
        return None, False
    if s in ("—", "-", "–"):
        return None, True
    if kind == "text":
        return s, False
    if kind in ("num", "int"):
        return _clean_num(s), False
    if kind == "intlist":
        parts = [p for p in s.replace(";", ",").replace("/", ",").split(",") if p.strip()]
        return [_clean_num(p) for p in parts], False
    return s, False


def format_field_text(kind, value, na=False):
    """Chuỗi hiển thị trong ô nhập từ giá trị lưu."""
    if value is None or value == "":
        return NA_TEXT if na else ""
    if not isinstance(value, (str, text_type)):
        if kind == "intlist" and isinstance(value, list):
            try:
                return " / ".join(_fmt_num(x) for x in value)
            except Exception:
                return _clean_str(value)
        if kind in ("num", "int") and isinstance(value, (int, float)) and not isinstance(value, bool):
            return _fmt_num(value)
        return _clean_str(value)
    if kind == "op_min":
        return {">=": "≥", ">": ">"}.get(value, _clean_str(value))
    if kind == "op_max":
        return {"<=": "≤", "<": "<"}.get(value, _clean_str(value))
    if kind == "status":
        return STATUS_LABELS.get(value, _clean_str(value))
    if kind == "intlist":
        return _clean_str(value)
    if kind in ("num", "int"):
        return _fmt_num(value)
    return _clean_str(value)


def set_row_field(row, field, kind, text):
    """Ghi một ô chỉnh sửa vào dòng (dict) mà vẫn giữ mọi key lạ; quản lý na_fields."""
    value, na = parse_field_text(kind, text)
    row[field] = value
    na_fields = row.get("na_fields")
    na_list = list(na_fields) if isinstance(na_fields, list) else []
    if na and field not in na_list:
        na_list.append(field)
    if not na and field in na_list:
        na_list.remove(field)
    if na_list:
        row["na_fields"] = na_list
    elif isinstance(na_fields, list):
        row["na_fields"] = []
    return row


def _is_na(row, field):
    if not isinstance(row, dict):
        return False
    na = row.get("na_fields")
    return isinstance(na, list) and field in na


def _cell(row, field, fmt=None):
    if not isinstance(row, dict):
        return "<lỗi>"
    v = row.get(field)
    if v is None or v == "":
        return NA_TEXT if _is_na(row, field) else MISSING_TEXT
    try:
        return fmt(v) if fmt else (_fmt_num(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else _clean_str(v))
    except Exception:
        return _clean_str(v)


def _status_text(row):
    if not isinstance(row, dict):
        return "<lỗi>"
    status = row.get("status")
    if status in (None, ""):
        return MISSING_TEXT
    if not isinstance(status, (str, text_type)):
        return "<trạng thái không hợp lệ: {}>".format(_clean_str(status))
    label = STATUS_LABELS.get(status, _clean_str(status))
    note = _clean_str(row.get("confirm_note"))
    if status == "needs_confirmation" and note:
        return "{} {}".format(label, note)
    return label


def duct_table_columns(table_key, ei_setup=None):
    spec = DUCT_TABLE_SPECS[table_key]
    cols = list(spec["columns"])
    if table_key == "ei_rules":
        es = ei_setup if isinstance(ei_setup, dict) else {}
        cols[3] = _clean_str(es.get("l1_label")) or DEFAULT_EI_L1_LABEL
        cols[4] = _clean_str(es.get("l2_label")) or DEFAULT_EI_L2_LABEL
    return cols


def support_family_label(row):
    """Tên Family do người dùng chọn; không suy đoán hoặc tự gán Family."""
    reference = row.get("support_family") if isinstance(row, dict) else None
    if not isinstance(reference, dict):
        return "Chưa chọn Family"
    return _clean_str(reference.get("display_name")) or "Chưa chọn Family"


def has_support_family_mapping(duct_setup):
    """Có lựa chọn Family tường minh trong ma trận hay chưa."""
    rows = duct_setup.get("support_bands") if isinstance(duct_setup, dict) else None
    return isinstance(rows, list) and any(isinstance(r, dict) and r.get("support_family") for r in rows)


def select_support_family(duct_setup, width_mm, return_band=False):
    """Tra Family bằng chiều rộng thực; không làm tròn, ngoại suy hay đoán theo tên."""
    if not isinstance(duct_setup, dict) or not isinstance(duct_setup.get("support_bands"), list):
        return None, "Ma trận Family giá đỡ không hợp lệ."
    width = _clean_num(width_mm)
    if not _is_finite_number(width) or width <= 0:
        return None, "Không đọc được chiều rộng ống gió hợp lệ."
    matches = []
    for row in duct_setup["support_bands"]:
        if not isinstance(row, dict):
            return None, "Ma trận có dòng giá đỡ sai kiểu dữ liệu."
        lo, hi = _clean_num(row.get("min_mm")), _clean_num(row.get("max_mm"))
        # An unfinished, unassigned row is not an all-width Family mapping.
        # Preserve its stored ancillary fields, but exclude it from lookup.
        if row.get("min_mm") in (None, "") and row.get("max_mm") in (None, "") and not _clean_str(row.get("source_label")) and not row.get("support_family"):
            continue
        if (lo is not None and not _is_finite_number(lo)) or (hi is not None and not _is_finite_number(hi)):
            return None, "Dải kích cỡ giá đỡ chứa giới hạn không hợp lệ."
        lop, hop = row.get("min_op", ""), row.get("max_op", "")
        if lo is not None and lop not in (">", ">="):
            return None, "Dải kích cỡ thiếu toán tử cận dưới."
        if hi is not None and hop not in ("<", "<="):
            return None, "Dải kích cỡ thiếu toán tử cận trên."
        if lo is not None and hi is not None and lo > hi:
            return None, "Dải kích cỡ giá đỡ bị đảo ngược."
        # Sai số đổi feet/mm không được làm lệch các mốc như 1000 hoặc 1601.
        at_lo = lo is not None and abs(width - lo) <= 1e-7
        at_hi = hi is not None and abs(width - hi) <= 1e-7
        above = lo is None or ((width > lo and not at_lo) if lop == ">" else (width >= lo or at_lo))
        below = hi is None or ((width < hi and not at_hi) if hop == "<" else (width <= hi or at_hi))
        if above and below:
            matches.append(row)
    if len(matches) != 1:
        labels = "; ".join(_clean_str(row.get("source_label")) or "<dòng chưa có nhãn>" for row in matches)
        return None, "Chiều rộng {} mm {}{}.".format(_fmt_num(width), "không khớp dải Family nào" if not matches else "khớp nhiều dải Family", (": " + labels) if matches else "")
    reference = matches[0].get("support_family")
    if not isinstance(reference, dict) or not _clean_str(reference.get("symbol_unique_id")):
        return None, "Dải {} chưa chọn Family hợp lệ.".format(matches[0].get("source_label", "đang tra"))
    return copy.deepcopy(matches[0] if return_band else reference), None


def select_support_spacing(duct_setup, width_mm):
    """Use the same unique width band as the assigned Family; never guess a step."""
    band, error = select_support_family(duct_setup, width_mm, return_band=True)
    if error:
        return None, error
    spacing = _clean_num(band.get("spacing_h_mm"))
    if not _is_finite_number(spacing) or spacing <= 0:
        return None, "Dải {} chưa có khoảng cách giá đỡ ngang hợp lệ.".format(band.get("source_label", ""))
    return spacing, None


def duct_row_display(table_key, row):
    """Danh sách chuỗi hiển thị của một dòng (cột khớp duct_table_columns)."""
    spec = DUCT_TABLE_SPECS[table_key]
    n = len(spec["columns"])
    if not isinstance(row, dict):
        return ["<dòng không hợp lệ>"] + [""] * (n - 1)
    if table_key == "sheet_bands":
        tol = row.get("tolerance_mm")
        tol_txt = _cell(row, "tolerance_mm", lambda v: "± " + _fmt_num(v))
        return [_cell(row, "source_label"), _cell(row, "thickness_mm"), tol_txt, _status_text(row)]
    if table_key == "stiffening_bands":
        return [_cell(row, "source_label"), _cell(row, "spec_text"), _cell(row, "note")]
    if table_key == "support_bands":
        def pair(a, b):
            return "{} / {}".format(_cell(row, a), _cell(row, b))
        return [_cell(row, "source_label"), _cell(row, "sheet_mm"), _cell(row, "batten_text"),
                _cell(row, "reinforcement_text"), _cell(row, "steel_c_text"), _cell(row, "steel_v_text"),
                _cell(row, "steel_u_text"), pair("rod_mm", "anchor_mm"), support_family_label(row)]
    if table_key == "ei_rules":
        def layers_txt():
            if row.get("layers") in (None, "") and row.get("layer_mm") in (None, ""):
                return MISSING_TEXT
            return "{} × {}".format(_cell(row, "layers"), _cell(row, "layer_mm"))

        def rein(n_key, m_key):
            if _is_na(row, n_key) or _is_na(row, m_key):
                return NA_TEXT
            if row.get(n_key) in (None, "") and row.get(m_key) in (None, ""):
                return MISSING_TEXT
            return "{} × {}".format(_cell(row, n_key), _cell(row, m_key))
        return [_cell(row, "ei_label"), _cell(row, "w_label"), layers_txt(),
                rein("l1_n", "l1_m"), rein("l2_n", "l2_m"), _cell(row, "condition")]
    return [""] * n


def duct_table_display(table_key, rows, ei_setup=None):
    return duct_table_columns(table_key, ei_setup), [duct_row_display(table_key, r) for r in (rows if isinstance(rows, list) else [])]


# ---------------------------------------------------------------- coverage
def _interval(row, keys):
    """Khoảng nguyên-mm bao gồm hai đầu (lo, hi); None = mở. Trả None nếu không đọc được."""
    min_k, minop_k, max_k, maxop_k = keys
    lo_v = _clean_num(row.get(min_k))
    hi_v = _clean_num(row.get(max_k))
    for v in (lo_v, hi_v):
        if v is not None and not _is_finite_number(v):
            return None
    lo = hi = None
    if lo_v is not None:
        lo = int(math.floor(lo_v)) + 1 if row.get(minop_k) == ">" else int(math.ceil(lo_v))
    if hi_v is not None:
        hi = int(math.ceil(hi_v)) - 1 if row.get(maxop_k) == "<" else int(math.floor(hi_v))
    return lo, hi


def _coverage_rows(rows, spec, prefix=""):
    items = []
    for idx, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            continue
        iv = _interval(row, spec["interval"])
        if iv is None or (iv[0] is None and iv[1] is None):
            continue
        label = _clean_str(row.get("source_label") or row.get("w_label")) or "dòng {}".format(idx)
        items.append((iv[0], iv[1], label))
    items.sort(key=lambda t: (t[0] is not None, t[0] if t[0] is not None else 0))
    problems, notices = [], []
    axis = spec["axis"]
    for a, b in zip(items, items[1:]):
        a_hi, b_lo = a[1], b[0]
        if a_hi is None or b_lo is None:
            problems.append("{}Chồng lấn: «{}» và «{}» cùng không giới hạn ở một đầu.".format(prefix, a[2], b[2]))
        elif b_lo <= a_hi:
            problems.append("{}Chồng lấn giữa «{}» và «{}»: {} = {}–{} mm thuộc cả hai dải.".format(
                prefix, a[2], b[2], axis, b_lo, a_hi))
        elif b_lo > a_hi + 1:
            problems.append("{}Khoảng trống giữa «{}» và «{}»: {} = {} mm chưa được bao phủ.".format(
                prefix, a[2], b[2], axis,
                a_hi + 1 if b_lo - 1 == a_hi + 1 else "{}–{}".format(a_hi + 1, b_lo - 1)))
    if items:
        if items[0][0] is not None:
            notices.append("{}Chưa nêu quy tắc cho {} < {} mm (không ngoại suy).".format(prefix, axis, items[0][0]))
        if items[-1][1] is not None:
            notices.append("{}Chưa nêu quy tắc cho {} > {} mm (không ngoại suy).".format(prefix, axis, items[-1][1]))
    return problems, notices


def duct_table_diagnostics(table_key, rows, ei_setup=None):
    """Trả {'problems','notices','confirmations'}: chồng lấn/khoảng trống, giới hạn chưa nêu, mục cần xác nhận."""
    spec = DUCT_TABLE_SPECS[table_key]
    out = {"problems": [], "notices": [], "confirmations": []}
    if not isinstance(rows, list):
        return out
    if spec.get("group_by"):
        groups, order = {}, []
        for row in rows:
            if isinstance(row, dict):
                g = _clean_str(row.get(spec["group_by"])) or MISSING_TEXT
                if g not in groups:
                    groups[g] = []
                    order.append(g)
                groups[g].append(row)
        for g in order:
            p, n = _coverage_rows(groups[g], spec, "[{}] ".format(g))
            out["problems"].extend(p)
            out["notices"].extend(n)
    else:
        out["problems"], out["notices"] = _coverage_rows(rows, spec)
    if table_key == "ei_rules" and isinstance(ei_setup, dict):
        l1_hi = _clean_num(ei_setup.get("l1_max_mm"))
        l2_lo = _clean_num(ei_setup.get("l2_min_mm"))
        if _is_finite_number(l1_hi) and _is_finite_number(l2_lo) and l2_lo <= l1_hi:
            out["problems"].append("Hai dải L cùng chứa L = {} mm ({} và {}).".format(
                _fmt_num(l2_lo), _clean_str(ei_setup.get("l1_label")) or DEFAULT_EI_L1_LABEL,
                _clean_str(ei_setup.get("l2_label")) or DEFAULT_EI_L2_LABEL))
        l2_hi = _clean_num(ei_setup.get("l2_max_mm"))
        if _is_finite_number(l2_hi):
            out["notices"].append("Chưa nêu quy tắc cho L > {} mm (không ngoại suy).".format(_fmt_num(l2_hi)))
    for idx, row in enumerate(rows, 1):
        if isinstance(row, dict) and row.get("status") == "needs_confirmation":
            label = _clean_str(row.get("source_label") or row.get("w_label") or row.get("ei_label")) or "dòng {}".format(idx)
            note = _clean_str(row.get("confirm_note"))
            out["confirmations"].append("«{}»: {}{}".format(label, UNRESOLVED_TEXT, " " + note if note else ""))
    return out


# ---------------------------------------------------------------- source seed
def _band(label, lo, lop, hi, hop, **kw):
    row = {"source_label": label, "min_mm": lo, "min_op": lop, "max_mm": hi, "max_op": hop,
           "status": "as_source", "confirm_note": "", "note": ""}
    row.update(kw)
    return row


def source_duct_tables():
    """Bảng nguồn chép từ ảnh dự án (chưa xác thực tiêu chuẩn). Trả dict key -> dữ liệu mới."""
    sheet = [
        dict(_band("W ≤ 760", None, "", 760, "<=", thickness_mm=0.58, tolerance_mm=0.06)),
        dict(_band("761 < W ≤ 1370", 761, ">", 1370, "<=", thickness_mm=0.75, tolerance_mm=0.06,
                   status="needs_confirmation", confirm_note="mốc 761")),
        dict(_band("1370 < W ≤ 2130", 1370, ">", 2130, "<=", thickness_mm=0.95, tolerance_mm=0.06)),
        dict(_band("W > 2130", 2130, ">", None, "", thickness_mm=1.15, tolerance_mm=0.06)),
    ]
    stiff = []
    for label, lo, hi, spec_text, extra in [
        ("450–1000", 450, 1000, "Gân nổi 3 mm", {"bead_mm": 3}),
        ("1001–1600", 1001, 1600, "V30×30×2.0", {"profile_a_mm": 30, "profile_b_mm": 30, "profile_t_mm": 2}),
        ("1601–2200", 1601, 2200, "V30×30×2.5", {"profile_a_mm": 30, "profile_b_mm": 30, "profile_t_mm": 2.5}),
        ("2201 trở lên", 2201, None, "V30×30×2.5", {"profile_a_mm": 30, "profile_b_mm": 30, "profile_t_mm": 2.5}),
    ]:
        row = _band(label, lo, ">=", hi, "<=" if hi is not None else "", spec_text=spec_text, note="Tăng cứng thân ống")
        row.update(extra)
        stiff.append(row)

    sup_src = [
        ("≤400", None, "", 400, "<=", 0.58, "25×0.6 (trượt)", None, None, "25×25×3", "U41×21×1.5", 8, 8, 2500, 3000, "mốc 400"),
        ("401–600", 401, ">=", 600, "<=", 0.58, "25×0.6 (trượt)", None, None, "25×25×3", "U41×21×2.0", 8, 8, 2500, 3000, "mốc 400"),
        ("601–760", 601, ">=", 760, "<=", 0.58, "25×0.8 (đứng)", None, None, "32×32×3", "U41×21×2.0", 8, 8, 2500, 3000, ""),
        ("761–1000", 761, ">=", 1000, "<=", 0.75, "25×0.8 (đứng)", None, None, "32×32×3", "U41×41×2.0", 10, 10, 2500, 3000, ""),
        ("1001–1370", 1001, ">=", 1370, "<=", 0.75, None, "30×30×2", None, "40×40×3", "U41×41×2.0", 10, 10, 2500, 2000, ""),
        ("1371–1600", 1371, ">=", 1600, "<=", 0.95, None, "30×30×2", None, "40×40×3", "U41×41×2.5", 10, 10, 2000, 2000, ""),
        ("1601–2130", 1601, ">=", 2130, "<=", 0.95, None, "30×30×2.5", None, "40×40×3", None, 10, 10, 2000, 2000, ""),
        ("2131–2500", 2131, ">=", 2500, "<=", 1.15, None, "30×30×2.5", None, "50×50×7", None, 10, 10, 1500, 1500, ""),
        ("2501 trở lên", 2501, ">=", None, "", 1.15, None, "30×30×2.5", "C40×75×4", None, None, 12, 12, 1500, 1500, ""),
    ]
    support = []
    for (label, lo, lop, hi, hop, sheet_mm, batten, reinf, steel_c, steel_v, steel_u, rod, anchor, sh, sv, confirm) in sup_src:
        row = _band(label, lo, lop, hi, hop, sheet_mm=sheet_mm, batten_text=batten, reinforcement_text=reinf,
                    steel_c_text=steel_c, steel_v_text=steel_v, steel_u_text=steel_u,
                    rod_mm=rod, anchor_mm=anchor, spacing_h_mm=sh, spacing_v_mm=sv)
        if confirm:
            row["status"] = "needs_confirmation"
            row["confirm_note"] = confirm
        na = [f for f in ("batten_text", "reinforcement_text", "steel_c_text", "steel_v_text", "steel_u_text")
              if row.get(f) is None]
        if na:
            row["na_fields"] = na
        support.append(row)

    ei = []
    w_bands = [("<600", None, "", 600, "<", None, None),
               ("600 ≤ W ≤ 950", 600, ">=", 950, "<=", ("1", "M10"), ("2", "M10")),
               ("950 < W ≤ 1350", 950, ">", 1350, "<=", ("2", "M10"), ("4", "M10")),
               ("1350 < W ≤ 1750", 1350, ">", 1750, "<=", ("3", "M12"), ("6", "M12")),
               ("1750 < W ≤ 2200", 1750, ">", 2200, "<=", ("4", "M12"), ("8", "M12"))]
    for ei_label, classes, layers in [("30 / 45 / 60", [30, 45, 60], 1), ("90 / 120", [90, 120], 2)]:
        for w_label, lo, lop, hi, hop, r1, r2 in w_bands:
            row = {"ei_label": ei_label, "ei_classes": list(classes), "w_label": w_label,
                   "w_min": lo, "w_min_op": lop, "w_max": hi, "w_max_op": hop,
                   "layers": layers, "layer_mm": 14,
                   "l1_n": int(r1[0]) if r1 else None, "l1_m": r1[1] if r1 else None,
                   "l2_n": int(r2[0]) if r2 else None, "l2_m": r2[1] if r2 else None,
                   "condition": "Không áp dụng" if r1 is None else "L > 600",
                   "status": "as_source", "confirm_note": "", "note": ""}
            if r1 is None:
                row["na_fields"] = ["l1_n", "l1_m", "l2_n", "l2_m"]
            ei.append(row)

    return {
        "sheet_bands": sheet,
        "stiffening_bands": stiff,
        "support_bands": support,
        "ei_rules": ei,
        "stiffening_layout": {
            "middle_l_min_mm": 900, "middle_l_max_mm": 1820, "max_segment_mm": 1200,
            "bead_pitch_mm": 300, "end_offset_mm": 150,
            "status": "needs_confirmation",
            "confirm_note": "điều kiện áp dụng giữa văn bản (L 900–1820) và hình (đốt tối đa 1200)",
            "note": "",
        },
        "support_setup": {
            "size_basis_text": "chiều rộng nhất",
            "status": "needs_confirmation",
            "confirm_note": "chưa xác nhận có phải max(rộng, cao); mốc 400 chưa được bao phủ rõ",
            "note": "",
        },
        "ei_setup": {
            "product": "KHS.HF.Mpro14", "system_filter": None, "duct_type_filter": None,
            "l1_label": DEFAULT_EI_L1_LABEL, "l1_min_mm": 600, "l1_max_mm": 1200,
            "l2_label": DEFAULT_EI_L2_LABEL, "l2_min_mm": 1200, "l2_max_mm": 1800,
            "applicability_note": "Chưa nêu W > 2200 hoặc L > 1800; không ngoại suy.",
            "status": "needs_confirmation",
            "confirm_note": "hai cột cùng chứa L = 1200; điều kiện ghi L > 600 nhưng tiêu đề chứa L = 600",
            "note": "",
        },
    }


def _has_content(value):
    if isinstance(value, dict):
        return any(_has_content(v) for k, v in value.items() if k != "na_fields")
    if isinstance(value, list):
        return any(_has_content(v) for v in value)
    return value is not None and _clean_str(value) != ""


POSITIVE_NUM_FIELDS = {
    "thickness_mm", "sheet_mm", "rod_mm", "anchor_mm",
    "spacing_h_mm", "spacing_v_mm", "layer_mm",
    "max_segment_mm", "bead_pitch_mm",
    "middle_l_max_mm", "l1_max_mm", "l2_max_mm",
    "max_mm", "w_max",
}

NON_NEGATIVE_NUM_FIELDS = {
    "min_mm", "w_min", "tolerance_mm",
    "middle_l_min_mm", "end_offset_mm",
    "l1_min_mm", "l2_min_mm",
}

POSITIVE_INT_FIELDS = {
    "layers",
}

NON_NEGATIVE_INT_FIELDS = {
    "l1_n", "l2_n",
}


# ---------------------------------------------------------------- validation
def _validate_fields(fields, row, label, errors):
    if not isinstance(row, dict):
        errors.append("{}: Dữ liệu dòng không phải dạng đối tượng (dict).".format(label))
        return

    na_list = row.get("na_fields")
    if na_list is not None and not isinstance(na_list, list):
        errors.append("{}: 'na_fields' phải là danh sách (nhận được: {}).".format(label, type(na_list).__name__))

    for name, caption, kind in fields:
        v = row.get(name)
        if v is None or v == "":
            continue
        tag = "{} · {}".format(label, caption)
        if kind in ("num", "int"):
            val = _parse_float(v, tag, errors)
            if _is_finite_number(val):
                if name in POSITIVE_NUM_FIELDS and val <= 0:
                    errors.append("{}: phải là số dương > 0 (nhập: {}).".format(tag, v))
                elif name in NON_NEGATIVE_NUM_FIELDS and val < 0:
                    errors.append("{}: phải >= 0 (nhập: {}).".format(tag, v))
                elif val < 0:
                    errors.append("{}: phải >= 0 (nhập: {}).".format(tag, v))

                if kind == "int":
                    if float(val) != int(val):
                        errors.append("{}: phải là số nguyên (nhập: {}).".format(tag, v))
                    elif name in POSITIVE_INT_FIELDS and int(val) <= 0:
                        errors.append("{}: phải là số nguyên dương > 0 (nhập: {}).".format(tag, v))
                    elif name in NON_NEGATIVE_INT_FIELDS and int(val) < 0:
                        errors.append("{}: phải là số nguyên không âm >= 0 (nhập: {}).".format(tag, v))
        elif kind == "intlist":
            if not isinstance(v, list):
                errors.append("{}: phải là danh sách số (nhận được: {}).".format(tag, type(v).__name__))
            else:
                for item in v:
                    val = _parse_float(item, tag, errors)
                    if _is_finite_number(val):
                        if float(val) != int(val) or int(val) <= 0:
                            errors.append("{}: mỗi phần tử phải là số nguyên dương > 0 (nhận được: {}).".format(tag, item))
        elif kind == "op_min":
            if not isinstance(v, (str, text_type)) or v not in MIN_OPS:
                errors.append("{}: toán tử '{}' không hợp lệ (chỉ >= hoặc >).".format(tag, v))
        elif kind == "op_max":
            if not isinstance(v, (str, text_type)) or v not in MAX_OPS:
                errors.append("{}: toán tử '{}' không hợp lệ (chỉ <= hoặc <).".format(tag, v))
        elif kind == "status":
            if not isinstance(v, (str, text_type)) or v not in VALID_STATUSES:
                errors.append("{}: trạng thái '{}' không hợp lệ.".format(tag, v))


def _validate_duct_extra(d, errors):
    for key in DUCT_TABLE_KEYS:
        if key not in d or d[key] is None:
            continue
        spec = DUCT_TABLE_SPECS[key]
        rows = d[key]
        if not isinstance(rows, list):
            errors.append("Trường '{}' của Duct phải là danh sách (nhận được: {}).".format(key, type(rows).__name__))
            continue
        for idx, row in enumerate(rows, 1):
            label = "Duct {} dòng {}".format(spec["short"], idx)
            if not isinstance(row, dict):
                errors.append("{}: Dòng dữ liệu không phải định dạng đối tượng hợp lệ.".format(label))
                continue
            _validate_fields(spec["fields"], row, label, errors)
            lo_k, _, hi_k, _ = spec["interval"]
            lo, hi = _clean_num(row.get(lo_k)), _clean_num(row.get(hi_k))
            if _is_finite_number(lo) and _is_finite_number(hi) and lo > hi:
                errors.append("{}: cận dưới ({}) lớn hơn cận trên ({}).".format(label, lo, hi))
    for key in DUCT_DICT_KEYS:
        if key not in d or d[key] is None:
            continue
        if not isinstance(d[key], dict):
            errors.append("Trường '{}' của Duct phải là đối tượng dict (nhận được: {}).".format(key, type(d[key]).__name__))
            continue
        _validate_fields(DUCT_DICT_SPECS[key]["fields"], d[key], "Duct " + DUCT_DICT_SPECS[key]["title"], errors)


# ---------------------------------------------------------------- summary
def duct_extra_summary(d):
    """Danh sách (nhãn, nội dung) mô tả thông tin ống gió bổ sung đã cấu hình (THAM CHIẾU)."""
    items = []
    if not isinstance(d, dict):
        return items
    es = d.get("ei_setup") if isinstance(d.get("ei_setup"), dict) else None
    for key in DUCT_TABLE_KEYS:
        if key in LEGACY_DUCT_KEYS:
            continue
        rows = d.get(key)
        if not isinstance(rows, list) or not _has_content(rows):
            continue
        spec = DUCT_TABLE_SPECS.get(key)
        if not spec:
            continue
        cols = duct_table_columns(key, es)
        for idx, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                items.append(("Ống gió - {} #{}".format(spec["short"], idx), "<dòng không hợp lệ>"))
                continue
            try:
                vals = duct_row_display(key, row)
                parts = ["{}: {}".format(c, v) for c, v in zip(cols, vals) if v != MISSING_TEXT]
                if parts:
                    items.append(("Ống gió - {} #{}".format(spec["short"], idx), "; ".join(parts)))
            except Exception as e:
                items.append(("Ống gió - {} #{}".format(spec["short"], idx), "<lỗi hiển thị: {}>".format(_clean_str(e))))
        try:
            diag = duct_table_diagnostics(key, rows, es)
            for msg in diag.get("confirmations", []):
                items.append(("Ống gió - {} (cần xác nhận)".format(spec["short"]), msg))
            for msg in diag.get("problems", []):
                items.append(("Ống gió - {} (cảnh báo dải)".format(spec["short"]), msg))
            for msg in diag.get("notices", []):
                items.append(("Ống gió - {} (giới hạn)".format(spec["short"]), msg))
        except Exception as e:
            items.append(("Ống gió - {} (chẩn đoán)".format(spec["short"]), "<lỗi phân tích: {}>".format(_clean_str(e))))
    for key in DUCT_DICT_KEYS:
        if key in LEGACY_DUCT_KEYS:
            continue
        val = d.get(key)
        if not isinstance(val, dict) or not _has_content(val):
            continue
        spec = DUCT_DICT_SPECS.get(key)
        if not spec:
            continue
        parts = []
        for name, caption, kind in spec["fields"]:
            try:
                v = val.get(name)
                if v is None or v == "":
                    continue
                parts.append("{}: {}".format(caption, format_field_text(kind, v)))
            except Exception as e:
                parts.append("{}: <lỗi: {}>".format(caption, _clean_str(e)))
        if parts:
            items.append(("Ống gió - " + spec["title"], "; ".join(parts)))
    if items:
        items.append(("Ống gió - Trạng thái sử dụng", CONSUMPTION_INFO))
    return items
