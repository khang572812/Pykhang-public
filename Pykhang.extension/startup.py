# -*- coding: utf-8 -*-
"""
Pykhang Extension Ribbon Layout Engine.
Sắp xếp HVAC và Pykhang Manage; PLUMBING dùng layout bundle gốc của pyRevit.
"""

def layout_hvac_panel():
    original_items = []
    original_tree = []
    created_containers = []
    hvac_panel = None
    try:
        import clr
        # Startup can run before pyRevit has loaded the Ribbon/WPF assemblies.
        for assembly in ("AdWindows", "WindowsBase", "PresentationCore", "PresentationFramework"):
            clr.AddReference(assembly)
        from Autodesk.Windows import ComponentManager, RibbonRowPanel, RibbonRowBreak, RibbonItemSize, RibbonSeparator
        from pyrevit import HOST_APP, script
        mlogger = script.get_logger()

        ribbon = ComponentManager.Ribbon
        if not ribbon:
            return

        pykhang_tab = None
        for t in ribbon.Tabs:
            if (t.Title or "") == "Pykhang":
                pykhang_tab = t
                break

        if not pykhang_tab:
            return

        for p in list(pykhang_tab.Panels):
            title = (p.Source.Title or "")
            if title == "HVAC":
                hvac_panel = p
                break

        if not hvac_panel:
            return

        original_items = list(hvac_panel.Source.Items)
        for it in original_items:
            children = list(it.Items) if hasattr(it, "Items") else None
            original_tree.append((it, children))

        # Collect existing AdWindows items by exact suffix
        items_by_exact_name = {}
        for item in original_items:
            candidates = [item]
            if hasattr(item, "Items"):
                candidates.extend(list(item.Items))
            for c in candidates:
                iid = getattr(c, "Id", "") or ""
                if iid:
                    token = iid.split("%")[-1].strip().lower()
                    if token:
                        items_by_exact_name[token] = c

        uiapp = getattr(HOST_APP, "uiapp", None)

        def resolve_command_item(exact_name, allow_fallback=True):
            target = exact_name.strip().lower()
            candidate = items_by_exact_name.get(target)
            if candidate is not None:
                if getattr(candidate, "IsVisible", True) is not False:
                    return candidate

            if allow_fallback and uiapp:
                try:
                    from System.Reflection import BindingFlags
                    flags = BindingFlags.Instance | BindingFlags.NonPublic
                    for p in uiapp.GetRibbonPanels("Pykhang"):
                        if p.Name == "HVAC":
                            for it in p.GetItems():
                                iname = getattr(it, "Name", "") or ""
                                if iname.strip().lower() == target and getattr(it, "Visible", True) is not False:
                                    t = it.GetType()
                                    while t:
                                        f = t.GetField("m_RibbonItem", flags)
                                        if f:
                                            adw = f.GetValue(it)
                                            if adw and getattr(adw, "IsVisible", True) is not False:
                                                return adw
                                            break
                                        t = t.BaseType
                except Exception:
                    pass

            return None

        # Flagship Tool (WPF Window)
        btn_bypass = resolve_command_item("DuctBypass")

        # Cot 1: Chia dot & phu kien
        btn_split  = resolve_command_item("SplitDuct")
        btn_remove = resolve_command_item("RemoveSplit")
        btn_flip   = resolve_command_item("FlipTakeoff")

        # Cot 2: Cut & Ket noi phu kien
        btn_mconn  = resolve_command_item("MoveAndConnect")
        btn_tap    = resolve_command_item("Tapconnect")
        btn_trans  = resolve_command_item("TransitionFitting")

        # Cot 3: Air Terminal, FCU and FAN pulldowns
        btn_at_flex = resolve_command_item("AirTerminal")
        btn_fcu     = resolve_command_item("FCU")
        btn_fan     = resolve_command_item("FanTools")

        # Pre-clear validation: verify all required surviving HVAC commands
        required_surviving = [
            ("DuctBypass", btn_bypass),
            ("SplitDuct", btn_split),
            ("RemoveSplit", btn_remove),
            ("FlipTakeoff", btn_flip),
            ("MoveAndConnect", btn_mconn),
            ("Tapconnect", btn_tap),
            ("TransitionFitting", btn_trans),
            ("AirTerminal", btn_at_flex),
            ("FCU", btn_fcu),
            ("FanTools", btn_fan),
        ]
        missing_required = [name for name, btn in required_surviving if not btn]
        if missing_required:
            mlogger.warning(
                "HVAC layout reconstruction skipped: surviving command(s) could not be resolved: %s. Preserving original items.",
                ", ".join(missing_required)
            )
            return

        managed_items = {b for b in [btn_bypass, btn_split, btn_remove, btn_flip, btn_mconn, btn_tap, btn_trans, btn_at_flex, btn_fcu, btn_fan] if b}
        obsolete_tokens = {"ductsize", "fan", "fantest", "trapdrain", "canvasequipment", "connectairbox", "ventdrain"}

        def is_obsolete(it):
            iid = getattr(it, "Id", "") or ""
            tok = iid.split("%")[-1].strip().lower()
            return tok in obsolete_tokens

        def clr_type_name(obj):
            # CLR System.Type exposes Name (no __name__); Python types expose __name__.
            try:
                t = obj.GetType()
            except Exception:
                t = type(obj)
            return getattr(t, "Name", None) or getattr(t, "__name__", "") or ""

        # Collect unhandled / extra current commands and containers (R3)
        extra_items = []
        for it in original_items:
            if it in managed_items or is_obsolete(it):
                continue
            if hasattr(it, "Items"):
                unmanaged_children = [
                    c for c in it.Items
                    if c not in managed_items and not is_obsolete(c) and clr_type_name(c) not in ("RibbonRowBreak", "RibbonSeparator")
                ]
                if unmanaged_children:
                    managed_children = [c for c in it.Items if c in managed_items]
                    if not managed_children:
                        extra_items.append(it)
                    else:
                        for c in unmanaged_children:
                            extra_items.append(c)
            else:
                type_name = clr_type_name(it)
                if type_name not in ("RibbonSeparator", "RibbonRowBreak"):
                    extra_items.append(it)

        import os
        from System.Windows.Media.Imaging import BitmapImage, BitmapCacheOption
        from System import Uri

        fcu_icon_path = os.path.join(os.path.dirname(__file__), "Pykhang.tab", "HVAC.panel", "col3.stack", "FCU.pulldown", "icon.png")
        fan_icon_path = os.path.join(os.path.dirname(__file__), "Pykhang.tab", "HVAC.panel", "col3.stack", "FanTools.pulldown", "icon.png")

        # DPI scale for decoding compact icons at the size of adjacent buttons (16/24 DIP)
        dpi_scale = 1.0
        try:
            from System.Drawing import Graphics
            from System import IntPtr
            g = Graphics.FromHwnd(IntPtr.Zero)
            dpi_scale = float(g.DpiX) / 96.0
            g.Dispose()
        except Exception:
            pass

        def load_scaled(path, dip):
            try:
                bi = BitmapImage()
                bi.BeginInit()
                bi.UriSource = Uri(path)
                bi.DecodePixelWidth = int(round(dip * dpi_scale))
                bi.CacheOption = BitmapCacheOption.OnLoad
                bi.EndInit()
                bi.Freeze()
                return bi
            except Exception:
                return BitmapImage(Uri(path))

        h_orient = None
        try:
            from System.Windows.Controls import Orientation
            h_orient = Orientation.Horizontal
        except Exception:
            pass

        def compact_style(btn, icon_path):
            btn.Size = RibbonItemSize.Standard
            if h_orient is not None:
                btn.Orientation = h_orient
            btn.ShowImage = True
            btn.ShowText = True
            if os.path.exists(icon_path):
                btn.Image = load_scaled(icon_path, 16)
                btn.LargeImage = load_scaled(icon_path, 24)

        if btn_fcu:
            btn_fcu.Text = "FCU"
            btn_fcu.ToolTip = "Bo cong cu dan lanh FCU (Gan co bat mem & Bay xa nuoc ngung)"
            compact_style(btn_fcu, fcu_icon_path)

        if btn_fan:
            btn_fan.Text = "FAN"
            btn_fan.ToolTip = "Dat Quat len ong gio va tu dong gan Canvas 2 dau (Tuy chon: Dong tam / Bang dinh / Bang day)"
            compact_style(btn_fan, fan_icon_path)

        if btn_bypass:
            btn_bypass.Text = "Duct\nBypass"
            btn_bypass.Size = RibbonItemSize.Large

        standard_btns = [btn_split, btn_remove, btn_flip, btn_mconn, btn_tap, btn_trans, btn_at_flex, btn_fcu, btn_fan]
        for b in standard_btns:
            if b:
                b.Size = RibbonItemSize.Standard

        def safe_add(container, item):
            if not item:
                return
            parent = getattr(item, "Parent", None)
            if parent and hasattr(parent, "Items"):
                try:
                    if item in list(parent.Items):
                        parent.Items.Remove(item)
                except Exception:
                    pass
            container.Items.Add(item)

        hvac_panel.Source.Items.Clear()

        # Nut lon: Duct Bypass (WPF)
        if btn_bypass:
            safe_add(hvac_panel.Source, btn_bypass)
            safe_add(hvac_panel.Source, RibbonSeparator())

        # Cot 1 (3 hang): Split Duct, Remove Split, Flip Takeoff
        if btn_split or btn_remove or btn_flip:
            row1 = RibbonRowPanel()
            created_containers.append(row1)
            if btn_split: safe_add(row1, btn_split)
            if btn_remove:
                if row1.Items.Count > 0: safe_add(row1, RibbonRowBreak())
                safe_add(row1, btn_remove)
            if btn_flip:
                if row1.Items.Count > 0: safe_add(row1, RibbonRowBreak())
                safe_add(row1, btn_flip)
            safe_add(hvac_panel.Source, row1)

        # Cot 2 (3 hang): Move & Connect, Tap connect, Transition Fitting
        if btn_mconn or btn_tap or btn_trans:
            row2 = RibbonRowPanel()
            created_containers.append(row2)
            if btn_mconn: safe_add(row2, btn_mconn)
            if btn_tap:
                if row2.Items.Count > 0: safe_add(row2, RibbonRowBreak())
                safe_add(row2, btn_tap)
            if btn_trans:
                if row2.Items.Count > 0: safe_add(row2, RibbonRowBreak())
                safe_add(row2, btn_trans)
            safe_add(hvac_panel.Source, row2)

        # Cot 3 (3 hang): Air Terminal Flex VCD, FCU, FAN
        if btn_at_flex or btn_fcu or btn_fan:
            row3 = RibbonRowPanel()
            created_containers.append(row3)
            if btn_at_flex: safe_add(row3, btn_at_flex)
            if btn_fcu:
                if row3.Items.Count > 0: safe_add(row3, RibbonRowBreak())
                safe_add(row3, btn_fcu)
            if btn_fan:
                if row3.Items.Count > 0: safe_add(row3, RibbonRowBreak())
                safe_add(row3, btn_fan)
            safe_add(hvac_panel.Source, row3)

        # Extra preserved items / containers (R3)
        for extra in extra_items:
            safe_add(hvac_panel.Source, extra)

    except Exception as ex:
        if hvac_panel and original_tree:
            try:
                for c in created_containers:
                    if hasattr(c, "Items"):
                        c.Items.Clear()
                hvac_panel.Source.Items.Clear()

                for orig_item, orig_children in original_tree:
                    if orig_children is not None and hasattr(orig_item, "Items"):
                        orig_item.Items.Clear()
                        for child in orig_children:
                            p = getattr(child, "Parent", None)
                            if p and hasattr(p, "Items"):
                                try:
                                    if child in list(p.Items):
                                        p.Items.Remove(child)
                                except Exception:
                                    pass
                            orig_item.Items.Add(child)

                for orig_item, _ in original_tree:
                    p = getattr(orig_item, "Parent", None)
                    if p and hasattr(p, "Items"):
                        try:
                            if orig_item in list(p.Items):
                                p.Items.Remove(orig_item)
                        except Exception:
                            pass
                    hvac_panel.Source.Items.Add(orig_item)
            except Exception as rollback_ex:
                try:
                    from pyrevit import script
                    script.get_logger().error("layout_hvac_panel rollback failed: %s", rollback_ex)
                except Exception:
                    pass
        try:
            from pyrevit import script
            script.get_logger().error("layout_hvac_panel failed: %s", ex)
        except Exception:
            pass


def layout_pykhangmanage_tab():
    try:
        from Autodesk.Windows import ComponentManager
        ribbon = ComponentManager.Ribbon
        if not ribbon:
            return

        manage_tab = None
        for t in ribbon.Tabs:
            title = (t.Title or "").lower()
            tid = (t.Id or "").lower()
            if ("pykhang" in title and "manage" in title) or ("pykhang" in tid and "manage" in tid):
                manage_tab = t
                break

        if not manage_tab:
            return

        panels = list(manage_tab.Panels)
        gen_panel = next((p for p in panels if p.Source.Title == "General"), None)
        view_panel = next((p for p in panels if p.Source.Title == "View"), None)
        if gen_panel and view_panel:
            if manage_tab.Panels.IndexOf(gen_panel) > manage_tab.Panels.IndexOf(view_panel):
                manage_tab.Panels.Remove(gen_panel)
                manage_tab.Panels.Insert(0, gen_panel)

        # Sắp xếp đúng thứ tự các sub-items trong View Tools
        if view_panel:
            view_tools = next((it for it in view_panel.Source.Items if "ViewTools" in (it.Id or "")), None)
            if view_tools and hasattr(view_tools, "Items") and view_tools.Items.Count > 0:
                order = ["CropView", "DuplicateSheet", "DuplicateView", "Create3DView", "OverrideGraphic"]
                items_map = {}
                for it in list(view_tools.Items):
                    key = (it.Id or "").split("%")[-1]
                    items_map[key] = it
                view_tools.Items.Clear()
                for key in order:
                    if key in items_map:
                        view_tools.Items.Add(items_map[key])

            # Sắp xếp đúng thứ tự các sub-items trong Align 2D
            align_2d = next((it for it in view_panel.Source.Items if "Align2D" in (it.Id or "")), None)
            if align_2d and hasattr(align_2d, "Items") and align_2d.Items.Count > 0:
                align_order = [
                    "AlignElements",
                    "AlignTop",
                    "AlignBottom",
                    "AlignLeft",
                    "AlignRight",
                    "AlignMiddle",
                    "AlignCenter",
                    "AlignHorizontal",
                    "AlignVertical"
                ]
                align_map = {}
                for it in list(align_2d.Items):
                    key = (it.Id or "").split("%")[-1]
                    align_map[key] = it
                align_2d.Items.Clear()
                for key in align_order:
                    if key in align_map:
                        align_2d.Items.Add(align_map[key])
    except Exception:
        pass


def layout_compact_panels():
    import clr
    clr.AddReference("AdWindows")
    from Autodesk.Windows import ComponentManager, RibbonRowPanel, RibbonRowBreak, RibbonItemSize
    from System.Windows.Controls import Orientation
    from pyrevit import script

    ribbon = ComponentManager.Ribbon
    tab = next((t for t in ribbon.Tabs if t.Title == "Pykhang"), None) if ribbon else None
    if tab is None:
        return
    groups_by_panel = {
        "GEN": (("Support", "MultiSupport"), ("CutGap", "HorizonGaps", "Bloom")),
        "Modify": (("Align3D", "AlignBranch"), ("RotateCW45", "RotateCCW45")),
        "PLUMBING": (("ConnectBranch", "ConnectAxis", "ConnectPipe"),
                     ("PipeAccessory", "CreateCleanOut", "SprinklerFlex")),
    }

    def token(item):
        return (getattr(item, "Id", "") or "").split("%")[-1]

    for panel in tab.Panels:
        groups = groups_by_panel.get(panel.Source.Title)
        if groups is None:
            continue
        source = panel.Source
        original = list(source.Items)
        wanted = set(name for group in groups for name in group)
        old_rows = []
        flat = []
        for item in original:
            children = list(item.Items) if isinstance(item, RibbonRowPanel) else []
            if any(token(child) in wanted for child in children):
                old_rows.append((item, children))
                flat.extend(child for child in children
                            if child.GetType().Name not in ("RibbonRowBreak", "RibbonSeparator")
                            and getattr(child, "IsVisible", True))
            else:
                flat.append(item)
        commands = dict((token(item), item) for item in flat
                        if token(item) in wanted and getattr(item, "IsVisible", True))
        missing = wanted.difference(commands)
        if missing:
            script.get_logger().warning("Compact %s layout skipped; missing: %s",
                                        source.Title, ", ".join(sorted(missing)))
            continue
        styles = [(item, item.Size, item.Text, item.ShowText, item.ShowImage, item.Image, item.Orientation)
                  for item in commands.values()]
        created = []
        try:
            # Detach old stack children before reparenting them into new stacks.
            source.Items.Clear()
            for row, children in old_rows:
                row.Items.Clear()
            for item in commands.values():
                item.Size = RibbonItemSize.Standard
                item.Orientation = Orientation.Horizontal
                item.ShowText = True
                item.ShowImage = True
                item.Text = (item.Text or "").replace("\r", "").replace("\n", " ").replace("\\n", " ")
                if item.Image is None:
                    item.Image = item.LargeImage
            added = set()
            for item in flat:
                name = token(item)
                if name not in wanted:
                    source.Items.Add(item)
                    continue
                group = next(group for group in groups if name in group)
                if group in added:
                    continue
                row = RibbonRowPanel()
                created.append(row)
                for index, member in enumerate(group):
                    if index:
                        row.Items.Add(RibbonRowBreak())
                    row.Items.Add(commands[member])
                source.Items.Add(row)
                added.add(group)
        except Exception:
            script.get_logger().exception("Compact %s layout failed; restoring original items.", source.Title)
            for row in created:
                row.Items.Clear()
            source.Items.Clear()
            for row, children in old_rows:
                row.Items.Clear()
                for child in children:
                    row.Items.Add(child)
            for item, size, text, show_text, show_image, image, orientation in styles:
                item.Size, item.Text = size, text
                item.ShowText, item.ShowImage, item.Image = show_text, show_image, image
                item.Orientation = orientation
            for item in original:
                source.Items.Add(item)


if __name__ == "__main__" or __name__ == "__builtin__":
    layout_hvac_panel()
    layout_pykhangmanage_tab()
    layout_compact_panels()
