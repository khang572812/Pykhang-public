# -*- coding: utf-8 -*-
__title__ = u'Đổi\ntầng'
__author__ = "Pykhang"
__doc__ = u'Chọn nhóm MEP/Family rồi chọn tầng đích, hoặc chọn Tự động theo cao độ để tool xếp từng ống vào đúng tầng (ống treo dưới sàn thuộc tầng dưới, có xem trước). Ống đứng xuyên sàn không tự đổi. Giữ nguyên vị trí, vật chủ và kết nối.'

from manage_runner import run

if __name__ == "__main__":
    run("ChangeLevel")
