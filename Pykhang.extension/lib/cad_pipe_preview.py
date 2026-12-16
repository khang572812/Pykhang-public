# -*- coding: utf-8 -*-
"""Interactive 2D preview & per-chain edit dialog for PIPE-FROM-CAD (Package C)."""

import os

from pyrevit import forms

import cad_auto_route_core as core
import pk_styles


_STATUS_HEX = {
    "ok": "#38BDF8",
    "warn": "#FACC15",
    "edited": "#C084FC",
    "skip": "#64748B",
    "dup": "#475569",
}


def _brush(hex_str):
    from System.Windows.Media import BrushConverter
    b = BrushConverter().ConvertFromString(hex_str)
    b.Freeze()
    return b


def _parse_opt_float(raw):
    txt = str(raw or "").replace(",", ".").strip()
    if not txt:
        return None
    try:
        return float(txt)
    except Exception:
        return None


class PipePreviewWindow(forms.WPFWindow):
    def __init__(self, chains, cfg, nominal_sizes=None, existing_lines=None,
                 existing_boxes=None, chain_overrides=None):
        xaml_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "PipePreviewWindow.xaml")
        forms.WPFWindow.__init__(self, xaml_path)
        pk_styles.apply(self)

        self.chains = chains or []
        self.cfg = cfg or {}
        self.nominal_sizes = nominal_sizes or []
        self.existing_lines = existing_lines or []
        self.existing_boxes = existing_boxes or []
        self.chain_overrides = dict((k, dict(v)) for k, v in (chain_overrides or {}).items())

        self.model = None
        self.transform = (1.0, 0.0, 0.0)
        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self._panning = False
        self._pan_last = None
        self.selected_idx = None
        self.hover_idx = None
        self.build_now = False

        self._brushes = dict((k, _brush(v)) for k, v in _STATUS_HEX.items())
        self._sel_brush = _brush("#22C55E")
        self._knot_brush = _brush("#EF4444")

        self._rebuild_model()

    def _rebuild_model(self):
        self.model = core.build_pipe_preview_model(
            self.chains, self.cfg,
            nominal_sizes=self.nominal_sizes,
            existing_lines=self.existing_lines,
            existing_boxes=self.existing_boxes,
            chain_overrides=self.chain_overrides,
        )
        c = self.model["counts"]
        self.lbl_counts.Text = (
            u"Tổng: {} tuyến · Sẽ dựng: {} · Cảnh báo: {} · Đã sửa: {} · Bỏ qua: {} · Trùng: {} · Nút lỗi: {}"
            .format(len(self.model["items"]), c["ok"], c["warn"], c["edited"], c["skip"], c["dup"], c["unsupported"])
        )
        self._render()

    def _render(self):
        from System.Windows import Point
        from System.Windows.Controls import Canvas
        from System.Windows.Media import PointCollection
        from System.Windows.Shapes import Ellipse, Polyline

        w = float(self.cnv_preview.ActualWidth or 860.0)
        h = float(self.cnv_preview.ActualHeight or 440.0)
        self.transform = core.world_to_canvas_transform(
            self.model["bounds"], w, h, pad=24.0, zoom=self.zoom, pan_x=self.pan_x, pan_y=self.pan_y
        )
        self.cnv_preview.Children.Clear()

        for item in self.model["items"]:
            ci = item["chain_idx"]
            is_sel = (ci == self.selected_idx)
            is_hov = (ci == self.hover_idx)
            pl = Polyline()
            pts = PointCollection()
            for p in item["points"]:
                cx, cy = core.project_pt_2d(p, self.transform)
                pts.Add(Point(cx, cy))
            pl.Points = pts
            pl.Stroke = self._sel_brush if is_sel else self._brushes.get(item["status"], self._brushes["ok"])
            base_t = 3.0 if item["dia_mm"] >= 100.0 else 2.0
            pl.StrokeThickness = base_t + (2.5 if is_sel else (1.5 if is_hov else 0.0))
            if item["status"] in ("skip", "dup"):
                pl.Opacity = 0.45
            pl.Tag = ci
            self.cnv_preview.Children.Add(pl)

        for k in self.model["knots"]:
            if k["kind"] != "unsupported":
                continue
            cx, cy = core.project_pt_2d(k["pt"], self.transform)
            dot = Ellipse()
            dot.Width = 9.0
            dot.Height = 9.0
            dot.Fill = self._knot_brush
            Canvas.SetLeft(dot, cx - 4.5)
            Canvas.SetTop(dot, cy - 4.5)
            self.cnv_preview.Children.Add(dot)

    def _hit_item(self, canvas_pt):
        scale, ox, oy = self.transform
        if scale <= 1e-9:
            return None
        wx = (canvas_pt.X - ox) / scale
        wy = (oy - canvas_pt.Y) / scale
        tol_w = 10.0 / scale
        best_item, best_d = None, tol_w
        for item in self.model["items"]:
            pts = item["points"]
            for i in range(len(pts) - 1):
                d = core.dist_point_to_seg_2d((wx, wy), pts[i], pts[i + 1])
                if d < best_d:
                    best_d = d
                    best_item = item
        return best_item

    def _show_hover(self, item):
        if item is None:
            self.lbl_hover.Text = u"Rê chuột lên đoạn ống để xem cỡ, nguồn cỡ, cao độ; click để sửa hoặc bỏ qua."
            return
        raw_sz = u" ({})".format(item["raw_text"]) if item["raw_text"] else u""
        txt = u"Layer: {} | Ø{:.0f} [nguồn: {}{}] | Cao độ: {:.0f} ({}, {}) | Dài: {:.2f} m".format(
            item["layer"], item["dia_mm"], item["size_source"], raw_sz,
            item["elev_mm"], item["elev_ref"], item["elev_src"], item["length_mm"] / 1000.0,
        )
        if item["note"]:
            txt += u" | ⚠ " + item["note"]
        self.lbl_hover.Text = txt

    def _load_selected_strip(self):
        if self.selected_idx is None:
            self.pnl_edit.IsEnabled = False
            self.lbl_sel.Text = u"Chưa chọn đoạn nào"
            self.tb_edit_dia.Text = ""
            self.tb_edit_elev.Text = ""
            self.ck_edit_skip.IsChecked = False
            return
        match = next((it for it in self.model["items"] if it["chain_idx"] == self.selected_idx), None)
        if match is None:
            return
        self.pnl_edit.IsEnabled = True
        self.lbl_sel.Text = u"Tuyến #{} ({})".format(match["chain_idx"] + 1, match["layer"])
        self.tb_edit_dia.Text = "{:g}".format(match["dia_mm"])
        self.tb_edit_elev.Text = "{:g}".format(match["elev_mm"])
        self.ck_edit_skip.IsChecked = bool(match["skip"])

    def header_drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def canvas_resized(self, sender, args):
        if self.model:
            self._render()

    def canvas_wheel(self, sender, args):
        pos = args.GetPosition(self.cnv_preview)
        old_zoom = self.zoom
        factor = 1.2 if args.Delta > 0 else (1.0 / 1.2)
        new_zoom = max(0.2, min(40.0, old_zoom * factor))
        ratio = new_zoom / old_zoom
        w = float(self.cnv_preview.ActualWidth or 860.0)
        h = float(self.cnv_preview.ActualHeight or 440.0)
        self.pan_x = (pos.X - 0.5 * w) * (1.0 - ratio) + self.pan_x * ratio
        self.pan_y = (pos.Y - 0.5 * h) * (1.0 - ratio) + self.pan_y * ratio
        self.zoom = new_zoom
        self._render()

    def canvas_left_down(self, sender, args):
        hit = self._hit_item(args.GetPosition(self.cnv_preview))
        self.selected_idx = hit["chain_idx"] if hit else None
        self._load_selected_strip()
        self._render()

    def canvas_move(self, sender, args):
        pos = args.GetPosition(self.cnv_preview)
        if self._panning and self._pan_last is not None:
            self.pan_x += pos.X - self._pan_last.X
            self.pan_y += pos.Y - self._pan_last.Y
            self._pan_last = pos
            self._render()
            return
        hit = self._hit_item(pos)
        new_hov = hit["chain_idx"] if hit else None
        if new_hov != self.hover_idx:
            self.hover_idx = new_hov
            self._show_hover(hit)
            self._render()

    def canvas_pan_down(self, sender, args):
        self._panning = True
        self._pan_last = args.GetPosition(self.cnv_preview)
        self.cnv_preview.CaptureMouse()

    def canvas_pan_up(self, sender, args):
        self._panning = False
        self._pan_last = None
        self.cnv_preview.ReleaseMouseCapture()

    def canvas_mid_down(self, sender, args):
        from System.Windows.Input import MouseButton
        if args.ChangedButton == MouseButton.Middle:
            self.canvas_pan_down(sender, args)

    def canvas_mid_up(self, sender, args):
        from System.Windows.Input import MouseButton
        if args.ChangedButton == MouseButton.Middle:
            self.canvas_pan_up(sender, args)

    def fit_click(self, sender, args):
        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self._render()

    def reset_click(self, sender, args):
        self.chain_overrides.clear()
        self.selected_idx = None
        self._load_selected_strip()
        self._rebuild_model()

    def apply_edit_click(self, sender, args):
        if self.selected_idx is None:
            return
        dia = _parse_opt_float(self.tb_edit_dia.Text)
        elev = _parse_opt_float(self.tb_edit_elev.Text)
        skip = bool(self.ck_edit_skip.IsChecked)
        ov = {}
        if dia is not None and dia >= 6.0:
            ov["dia_mm"] = dia
        if elev is not None:
            ov["elev_mm"] = elev
        if skip:
            ov["skip"] = True
        if ov:
            self.chain_overrides[self.selected_idx] = ov
        else:
            self.chain_overrides.pop(self.selected_idx, None)
        self._rebuild_model()
        self._load_selected_strip()

    def build_now_click(self, sender, args):
        self.build_now = True
        self.Close()

    def close_click(self, sender, args):
        self.build_now = False
        self.Close()
