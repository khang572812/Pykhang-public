# -*- coding: utf-8 -*-
"""Cửa sổ chọn kiểu nối có hình 3D (Nối nhánh, Nối ống lệch, Nối trục đứng, Ống thông hơi)."""
import os

from pyrevit import forms
import settings_manager
import pipe_connect_scenes as scenes
import pipe_connect_solids as solids_mod

from System import Action, Double
from System.Windows import (Point, Size, Thickness, FontWeights, HorizontalAlignment, TextAlignment,
                            TextWrapping)
from System.Windows.Controls import Canvas, TextBlock, RadioButton, StackPanel
from System.Windows.Input import Key
from System.Windows.Media import (SolidColorBrush, ColorConverter, PointCollection, DoubleCollection,
                                  PenLineCap, PenLineJoin, Int32Collection)
from System.Windows.Media.Media3D import (
    Model3DGroup, GeometryModel3D, MeshGeometry3D, Point3D, Vector3D, Point3DCollection,
    Vector3DCollection, MaterialGroup, DiffuseMaterial, SpecularMaterial, AmbientLight,
    DirectionalLight, ModelVisual3D, OrthographicCamera)
from System.Windows.Shapes import Polyline, Ellipse, Polygon
from System.Windows.Threading import DispatcherPriority

XAML_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "PipeConnectPicker.xaml")
BIG_W, BIG_H = 560, 250
MINI_W, MINI_H = 84, 40
_DIGITS = [Key.D1, Key.D2, Key.D3, Key.D4, Key.D5, Key.D6, Key.D7, Key.D8, Key.D9]
_PADS = [Key.NumPad1, Key.NumPad2, Key.NumPad3, Key.NumPad4, Key.NumPad5,
         Key.NumPad6, Key.NumPad7, Key.NumPad8, Key.NumPad9]
_BRUSHES = {}


def _color(hex_color):
    return ColorConverter.ConvertFromString(hex_color)


def _brush(hex_color):
    brush = _BRUSHES.get(hex_color)
    if brush is None:
        brush = SolidColorBrush(_color(hex_color))
        brush.Freeze()
        _BRUSHES[hex_color] = brush
    return brush


def _text(text, x, y, anchor, color, size, bold):
    tb = TextBlock()
    tb.Text = text
    tb.FontSize = size
    tb.Foreground = _brush(color)
    if bold:
        tb.FontWeight = FontWeights.Bold
    tb.Measure(Size(Double.PositiveInfinity, Double.PositiveInfinity))
    w, h = tb.DesiredSize.Width, tb.DesiredSize.Height
    Canvas.SetLeft(tb, x - w / 2.0 if anchor == "center" else (x - w if anchor == "right" else x))
    Canvas.SetTop(tb, y - h / 2.0)
    return tb


def _points(pairs):
    pts = PointCollection()
    for x, y in pairs:
        pts.Add(Point(x, y))
    pts.Freeze()
    return pts


def elements(prims):
    out = []
    for p in prims:
        kind = p["kind"]
        if kind == "path":
            line = Polyline()
            line.Points = _points(p["pts"])
            line.Stroke = _brush(scenes.ROLE_COLORS[p["role"]])
            line.StrokeThickness = p["width"]
            line.StrokeStartLineCap = line.StrokeEndLineCap = PenLineCap.Round
            line.StrokeLineJoin = PenLineJoin.Round
            if p["dash"]:
                dash = DoubleCollection()
                dash.Add(4.0)
                dash.Add(3.0)
                line.StrokeDashArray = dash
            out.append(line)
        elif kind == "click":
            dot = Ellipse()
            dot.Width = dot.Height = 20.0
            dot.Fill = _brush("#2563EB")
            dot.Stroke = _brush("#F8FAFC")
            dot.StrokeThickness = 1.5
            Canvas.SetLeft(dot, p["x"] - 10.0)
            Canvas.SetTop(dot, p["y"] - 10.0)
            out.append(dot)
            out.append(_text(str(p["n"]), p["x"], p["y"], "center", "#FFFFFF", 11, True))
        elif kind == "arrow":
            length = (p["dx"] ** 2 + p["dy"] ** 2) ** 0.5 or 1.0
            ux, uy = p["dx"] / length, p["dy"] / length
            x, y = p["x"], p["y"]
            tri = Polygon()
            tri.Points = _points([(x + ux * 9, y + uy * 9),
                                  (x - ux * 5 - uy * 7, y - uy * 5 + ux * 7),
                                  (x - ux * 5 + uy * 7, y - uy * 5 - ux * 7)])
            tri.Fill = _brush(scenes.ROLE_COLORS["main"])
            out.append(tri)
        elif kind == "text":
            out.append(_text(p["text"], p["x"], p["y"], p["anchor"],
                             scenes.ROLE_COLORS[p["role"]], p["size"], p["bold"]))
    return out


def _fill(canvas, items):
    canvas.Children.Clear()
    for item in items:
        canvas.Children.Add(item)


def draw(canvas, prims):
    _fill(canvas, elements(prims))


def _material(role):
    material = MaterialGroup()
    material.Children.Add(DiffuseMaterial(_brush(scenes.ROLE_COLORS[role])))
    material.Children.Add(SpecularMaterial(_brush("#70FFFFFF"), 35.0))
    material.Freeze()
    return material


def _mesh(solid):
    mesh = MeshGeometry3D()
    pts, nors, tris = Point3DCollection(len(solid["positions"])), Vector3DCollection(), Int32Collection()
    for x, y, z in solid["positions"]:
        pts.Add(Point3D(x, y, z))
    for x, y, z in solid["normals"]:
        nors.Add(Vector3D(x, y, z))
    for i in solid["triangles"]:
        tris.Add(i)
    mesh.Positions, mesh.Normals, mesh.TriangleIndices = pts, nors, tris
    mesh.Freeze()
    return mesh


def build_scene3d(option, width=BIG_W, height=BIG_H):
    solids = solids_mod.build_solids(option)
    cam = solids_mod.make_camera(option, solids, width, height)
    group = Model3DGroup()
    group.Children.Add(AmbientLight(_color("#5A5F70")))
    group.Children.Add(DirectionalLight(_color("#FFFFFF"), Vector3D(-0.35, 0.55, -0.75)))
    group.Children.Add(DirectionalLight(_color("#4A5060"), Vector3D(0.6, -0.3, 0.25)))
    materials = {}
    for solid in solids:
        role = solid["role"]
        if role not in materials:
            materials[role] = _material(role)
        group.Children.Add(GeometryModel3D(_mesh(solid), materials[role]))
    group.Freeze()
    visual = ModelVisual3D()
    visual.Content = group
    camera = OrthographicCamera()
    camera.Position = Point3D(*cam["position"])
    camera.LookDirection = Vector3D(*cam["look"])
    camera.UpDirection = Vector3D(*cam["up"])
    camera.Width = cam["view_width"]
    camera.Freeze()
    return {"visual": visual, "camera": camera,
            "under": elements(solids_mod.build_overlay(option, cam, "under")),
            "over": elements(solids_mod.build_overlay(option, cam, "over"))}


def tile_tooltip(opt):
    return u"\n".join([opt["title"], u"Khi nào dùng: " + opt["when"],
                       u"Cách chọn: " + opt["pick"], u"Điều kiện: " + opt["cond"]])


class SceneView(object):
    def __init__(self, under, viewport, over, width=BIG_W, height=BIG_H, limit=24):
        self.under, self.viewport, self.over = under, viewport, over
        self.width, self.height, self.limit = width, height, limit
        self.cache = {}
        self.order = []

    def get(self, option, key):
        scene = self.cache.get(key)
        if scene is None:
            scene = build_scene3d(option, self.width, self.height)
            self.cache[key] = scene
            self.order.append(key)
            if len(self.order) > self.limit:
                self.cache.pop(self.order.pop(0), None)
        return scene

    def show(self, option, key):
        scene = self.get(option, key)
        _fill(self.under, scene["under"])
        self.viewport.Children.Clear()
        self.viewport.Children.Add(scene["visual"])
        self.viewport.Camera = scene["camera"]
        _fill(self.over, scene["over"])


def make_tiles(window, grid, options, group, on_checked, on_double=None, columns=3):
    grid.Columns = min(columns, len(options))
    style = window.FindResource("TileRadio")
    tiles = []
    for i, opt in enumerate(options):
        panel = StackPanel()
        mini = Canvas()
        mini.Width, mini.Height = MINI_W, MINI_H
        mini.HorizontalAlignment = HorizontalAlignment.Center
        draw(mini, scenes.build_mini(opt, MINI_W, MINI_H))
        panel.Children.Add(mini)
        name = TextBlock()
        name.Text = u"{}. {}".format(i + 1, opt["tile"])
        name.TextAlignment = TextAlignment.Center
        name.Margin = Thickness(0, 4, 0, 0)
        panel.Children.Add(name)
        sub = TextBlock()
        sub.Text = opt["sub"]
        sub.FontSize = 10.5
        sub.FontWeight = FontWeights.Normal
        sub.Opacity = 0.75
        sub.TextAlignment = TextAlignment.Center
        panel.Children.Add(sub)

        rb = RadioButton()
        rb.GroupName = group
        rb.Style = style
        rb.Content = panel
        tip = TextBlock()
        tip.Text = tile_tooltip(opt)
        tip.TextWrapping = TextWrapping.Wrap
        tip.MaxWidth = 420
        rb.ToolTip = tip
        rb.Tag = i
        rb.Checked += on_checked
        if on_double is not None:
            rb.MouseDoubleClick += on_double
        grid.Children.Add(rb)
        tiles.append(rb)
    return tiles


def digit_index(key, count):
    for keys in (_DIGITS, _PADS):
        if key in keys and keys.index(key) < count:
            return keys.index(key)
    return None


class PipeConnectPicker(forms.WPFWindow):
    def __init__(self, header, options, settings_key):
        forms.WPFWindow.__init__(self, XAML_FILE)
        try:
            import pk_styles
            pk_styles.apply(self)
        except Exception:
            pass
        self.options = options
        self.settings_key = settings_key
        self.choice = None
        self.Title = header
        self.FindName("txtHeader").Text = header
        self.canvas = self.FindName("cvScene")
        self.view = SceneView(self.FindName("cvUnder"), self.FindName("vpScene"), self.canvas)
        self.tiles = make_tiles(self, self.FindName("gridTiles"), options, "PipeConnectKind",
                                self.on_tile_checked, self.on_ok)
        self.FindName("txtTilesHint").Text = u"Chọn kiểu nối (phím 1–{} chọn nhanh, nháy đúp để chạy ngay):".format(
            len(options))

        saved = settings_manager.load_settings(settings_key, {"index": 0})
        try:
            index = int(saved.get("index", 0))
        except (TypeError, ValueError):
            index = 0
        if not 0 <= index < len(options):
            index = 0
        self.tiles[index].IsChecked = True
        self.show_option(index)

        self.FindName("HeaderBar").MouseLeftButtonDown += self.on_drag
        self.FindName("btnClose").Click += self.on_cancel
        self.FindName("btnCancel").Click += self.on_cancel
        self.FindName("btnOk").Click += self.on_ok
        self.KeyDown += self.on_key_down
        self.ContentRendered += self.on_rendered

    def show_option(self, index):
        self.view.show(self.options[index], index)

    def on_rendered(self, sender, args):
        pending = [i for i in range(len(self.options)) if i not in self.view.cache]

        def warm():
            if pending and self.IsVisible:
                i = pending.pop(0)
                self.view.get(self.options[i], i)
                self.Dispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle, Action(warm))

        self.Dispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle, Action(warm))

    def selected_index(self):
        for i, rb in enumerate(self.tiles):
            if rb.IsChecked:
                return i
        return 0

    def on_tile_checked(self, sender, args):
        self.show_option(int(sender.Tag))

    def on_drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def on_key_down(self, sender, args):
        if args.Key == Key.Escape:
            self.on_cancel(sender, args)
        elif args.Key in (Key.Return, Key.Enter):
            self.on_ok(sender, args)
        else:
            i = digit_index(args.Key, len(self.tiles))
            if i is not None:
                self.tiles[i].IsChecked = True
                args.Handled = True

    def on_ok(self, sender, args):
        index = self.selected_index()
        self.choice = self.options[index]
        settings_manager.save_settings(self.settings_key, {"index": index})
        self.Close()

    def on_cancel(self, sender, args):
        self.choice = None
        self.Close()


def choose(header, options, settings_key):
    window = PipeConnectPicker(header, options, settings_key)
    window.ShowDialog()
    return window.choice
