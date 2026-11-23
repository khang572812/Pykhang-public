# -*- coding: utf-8 -*-
__title__ = u'Đổi\ntầng'
__author__ = "Pykhang"
__doc__ = u'Chọn nhóm MEP/Family, chọn tầng đích và giữ nguyên vị trí, vật chủ và kết nối. Family có host chỉ đổi tham số tầng ghi được; không tự đổi vật chủ.'

from manage_runner import run

if __name__ == "__main__":
    run("ChangeLevel")
