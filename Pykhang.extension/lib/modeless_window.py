# -*- coding: utf-8 -*-
"""Cửa sổ WPF không khóa Revit: mỗi lệnh một cửa sổ, việc cần API chạy qua ExternalEvent (IronPython 2.7)."""
import os
import traceback

from pyrevit import UI, forms, script
from System import AppDomain

import pk_styles


class ModelessWindow(forms.WPFWindow):
    """Lớp con khai XAML, SESSION, USER_ERRORS và viết run(uidoc); cửa sổ phải có lbl_status."""
    XAML = SESSION = None
    USER_ERRORS = ()

    def __init__(self, uidoc):
        forms.WPFWindow.__init__(self, os.path.join(os.path.dirname(os.path.abspath(__file__)), self.XAML))
        pk_styles.apply(self)
        self.doc = uidoc.Document
        self.closed = self.busy = False
        self.event = self.task = None
        self.Closed += self._on_closed

    def _on_closed(self, sender, args):
        self.closed = True
        AppDomain.CurrentDomain.SetData(self.SESSION, None)
        if self.event is not None:
            self.event.Dispose()

    def request(self, task, text):
        """Xin Revit chạy task = (tên, dữ liệu) khi rảnh."""
        if self.busy or self.closed:
            return
        self.task, self.busy = task, True
        try:
            accepted = self.event.Raise() == UI.ExternalEventRequest.Accepted
        except Exception:
            self.busy = False
            raise
        if accepted:
            if text:
                self.lbl_status.Text = text
        else:
            self.busy = False
            self.lbl_status.Text = u"Revit đang bận, hãy kết thúc lệnh đang chạy rồi bấm lại."

    def run(self, uidoc):
        raise NotImplementedError()

    @classmethod
    def open(cls, uidoc):
        """Đưa cửa sổ đang mở của đúng file ra trước, không có thì tạo mới."""
        doc = uidoc.Document
        window = AppDomain.CurrentDomain.GetData(cls.SESSION)
        if window is not None and (window.closed or not window.doc.IsValidObject or not window.doc.Equals(doc)):
            if not window.closed:
                window.Close()
            window = None
        if window is None:
            window = cls(uidoc)
            window.event = UI.ExternalEvent.Create(Handler(window))
            window.Show()
            AppDomain.CurrentDomain.SetData(cls.SESSION, window)
        else:
            window.Activate()
        return window


class Handler(UI.IExternalEventHandler):
    def __init__(self, window):
        self.window = window

    def GetName(self):
        return self.window.SESSION

    def Execute(self, uiapp):
        window = self.window
        if window.closed:
            return
        try:
            uidoc = uiapp.ActiveUIDocument
            if uidoc is None or not uidoc.Document.Equals(window.doc):
                window.lbl_status.Text = u"Cửa sổ này thuộc file {}. Hãy quay lại file đó.".format(window.doc.Title)
                return
            window.run(uidoc)
        except window.USER_ERRORS as error:
            window.lbl_status.Text = u"{}".format(error.args[0])
        except Exception as error:
            script.get_logger().error(traceback.format_exc())
            window.lbl_status.Text = u"Không chạy được: {}".format(error)
        finally:
            window.busy = False
