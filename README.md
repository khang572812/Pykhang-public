# Pykhang

Add-in pyRevit cho Revit MEP (HVAC, cấp thoát nước, PCCC, giá đỡ, bóc khối lượng...).

## Yêu cầu
- Revit 2025 (các bản khác chưa kiểm thử)
- [pyRevit](https://github.com/pyrevitlabs/pyRevit/releases) bản mới nhất

## Cài đặt
1. Đóng Revit.
2. Tải [file ZIP](https://github.com/khang572812/Pykhang-public/archive/refs/heads/main.zip).
3. Chuột phải file ZIP > Properties > tích **Unblock** (nếu có) > OK, rồi giải nén.
4. Mở thư mục vừa giải nén, chép thư mục `Pykhang.extension` (thư mục có sẵn
   `Pykhang.tab` bên trong) vào `%APPDATA%\pyRevit\Extensions\`.
5. Mở lại Revit.

Khi có bản mới: đóng Revit, xóa thư mục `Pykhang.extension` cũ rồi làm lại như trên.

Sau khi cài sẽ có tab **Pykhang** và **Pykhang Manage** trên ribbon.

## Lưu ý
Công cụ chỉnh sửa trực tiếp mô hình. Lưu file trước khi chạy lệnh lớn; mọi lệnh
đều có thể Undo trong Revit.

Phiên bản: ad97317@ad97317
