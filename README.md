# Pykhang

Add-in pyRevit cho Revit MEP (HVAC, cấp thoát nước, PCCC, giá đỡ, bóc khối lượng...).

## Yêu cầu
- Revit 2025 (các bản khác chưa kiểm thử)
- [pyRevit](https://github.com/pyrevitlabs/pyRevit/releases) bản mới nhất

## Cài đặt
Cách 1 — bằng pyRevit CLI (cập nhật được bằng 1 lệnh):
```
pyrevit extend ui Pykhang https://github.com/khang572812/Pykhang-public.git
```
Khi có bản mới: `pyrevit extensions update Pykhang` rồi khởi động lại Revit.

Cách 2 — thủ công: tải ZIP (Code > Download ZIP), giải nén, chép thư mục
`Pykhang.extension` vào `%APPDATA%\pyRevit\Extensions\` rồi mở lại Revit.
Khi có bản mới phải tải và chép lại.

Sau khi cài sẽ có tab **Pykhang** và **Pykhang Manage** trên ribbon.

## Lưu ý
Công cụ chỉnh sửa trực tiếp mô hình. Lưu file trước khi chạy lệnh lớn; mọi lệnh
đều có thể Undo trong Revit.

Phiên bản: main@ff1263b
