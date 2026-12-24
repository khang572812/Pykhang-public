using System;
using System.Collections.Generic;
using System.Linq;
using Autodesk.Revit.DB;
using Autodesk.Revit.UI;
using Autodesk.Revit.UI.Selection;

namespace Pykhang.AutoTag;

public static class Command
{
    record Host(Element Element, RevitLinkInstance Link);
    record Job(Reference Ref, XYZ Anchor, XYZ Direction, IndependentTag Existing = null,
        (XYZ From, XYZ To)? Run = null);

    static XYZ Direction(Element e, RevitLinkInstance link)
    {
        if (e.Location is not LocationCurve lc || !lc.Curve.IsBound) return null;
        var delta = lc.Curve.GetEndPoint(1) - lc.Curve.GetEndPoint(0);
        return link == null ? delta : link.GetTotalTransform().OfVector(delta);
    }

    static Pt InView(View view, XYZ p) => new(p.DotProduct(view.RightDirection), p.DotProduct(view.UpDirection));

    // Ends of the visible part of a straight run; null for curves, points and runs outside the crop.
    static (XYZ From, XYZ To)? VisibleRun(View view, Box? crop, Element e, RevitLinkInstance link)
    {
        if (e?.Location is not LocationCurve { Curve: Line line } || !line.IsBound) return null;
        XYZ a = line.GetEndPoint(0), b = line.GetEndPoint(1);
        if (link != null) (a, b) = (link.GetTotalTransform().OfPoint(a), link.GetTotalTransform().OfPoint(b));
        if (crop is not Box frame) return (a, b);
        return frame.Visible(InView(view, a), InView(view, b)) is var (from, to) ? (a + (b - a) * from, a + (b - a) * to) : null;
    }

    static string TextOf(IndependentTag tag)
    {
        try { return tag.TagText ?? ""; }
        catch (Autodesk.Revit.Exceptions.ApplicationException) { return ""; }
    }

    // Runs seen end-on in this view, such as risers on a plan.
    static bool EndOn(View view, XYZ direction)
    {
        if (direction == null) return false;
        var p = InView(view, direction);
        return Math.Sqrt(p.X * p.X + p.Y * p.Y) < 0.1 * direction.GetLength();
    }

    static Box? CropArea(View view)
    {
        if (!view.CropBoxActive) return null;
        var crop = view.CropBox;
        return Box.Between(InView(view, crop.Transform.OfPoint(crop.Min)), InView(view, crop.Transform.OfPoint(crop.Max)));
    }

    static List<Job> SelectedTags(UIDocument ui, Options o, out int selectedCount)
    {
        var doc = ui.Document;
        var picked = ui.Selection.PickObjects(ObjectType.Element, "Chọn các tag MEP cần căn lại rồi bấm Finish");
        var ids = picked.Select(p => p.ElementId).Distinct().ToList();
        selectedCount = ids.Count;
        var jobs = new List<Job>();
        var crop = CropArea(doc.ActiveView);
        foreach (var id in ids)
        {
            if (doc.GetElement(id) is not IndependentTag tag || tag.Pinned || tag.IsOrphaned ||
                tag.OwnerViewId != doc.ActiveView.Id || tag.MultiLeader) continue;
            var refs = tag.GetTaggedReferences();
            if (refs.Count != 1) continue;
            var r = refs[0];
            var host = doc.GetElement(r.ElementId);
            var link = host as RevitLinkInstance;
            var e = link == null ? host : link.GetLinkDocument()?.GetElement(r.LinkedElementId);
            var anchor = o.Anchor(e);
            if (anchor == null) continue;
            if (link != null) anchor = link.GetTotalTransform().OfPoint(anchor);
            if (tag.HasLeader && tag.LeaderEndCondition == LeaderEndCondition.Free)
                anchor = tag.GetLeaderEnd(r);
            jobs.Add(new(r, anchor, Direction(e, link), tag, VisibleRun(doc.ActiveView, crop, e, link)));
        }
        return jobs;
    }

    // Failed counts elements Revit refused; they are left untagged (or unmoved) and the rest continue.
    // Merged counts pieces of one straight run that would have repeated the same text.
    static (int Conflicts, int Failed, int Merged) Arrange(Document doc, View v, Options o, List<Job> jobs, XYZ shift)
    {
        double unit = UnitUtils.ConvertToInternalUnits(v.Scale, UnitTypeId.Millimeters);
        Pt Project(XYZ p) => new(p.DotProduct(v.RightDirection) / unit, p.DotProduct(v.UpDirection) / unit);
        XYZ Restore(XYZ origin, Pt point)
        {
            var start = Project(origin);
            return origin + v.RightDirection * ((point.X - start.X) * unit) + v.UpDirection * ((point.Y - start.Y) * unit);
        }
        Box? Bounds(Element element)
        {
            var b = element.get_BoundingBox(v);
            if (b == null) return null;
            var corners = (from x in new[] { b.Min.X, b.Max.X }
                           from y in new[] { b.Min.Y, b.Max.Y }
                           from z in new[] { b.Min.Z, b.Max.Z }
                           select Project(b.Transform.OfPoint(new XYZ(x, y, z)))).ToArray();
            return new Box(corners.Min(p => p.X), corners.Min(p => p.Y), corners.Max(p => p.X), corners.Max(p => p.Y));
        }

        int failed = 0;
        var moving = new Dictionary<long, (Job Job, bool Leader)>();
        foreach (var job in jobs)
        {
            try
            {
                var tag = job.Existing ?? IndependentTag.Create(doc, o.Symbol.Id, v.Id, job.Ref,
                    false, TagOrientation.Horizontal, job.Anchor + shift);
                moving.Add(tag.Id.Value, (job, job.Existing == null ? o.UseLeader : tag.HasLeader));
            }
            catch (Autodesk.Revit.Exceptions.ApplicationException) { failed++; }
        }
        doc.Regenerate();
        var obstacles = new List<Box>();
        var barriers = new List<Barrier>();
        void AddCurve(Curve curve, double radius)
        {
            if (!curve.IsBound) return;
            var pts = curve.Tessellate();
            for (int i = 1; i < pts.Count; i++)
                barriers.Add(new(new(Project(pts[i - 1]), Project(pts[i])), radius));
        }
        if (o.AvoidModel)
        {
            foreach (var dim in new FilteredElementCollector(doc, v.Id).OfClass(typeof(Dimension)))
                if (Bounds(dim) is Box box) obstacles.Add(box);
            foreach (Grid grid in new FilteredElementCollector(doc, v.Id).OfClass(typeof(Grid)))
            {
                if (!grid.CanBeVisibleInView(v)) continue;
                foreach (var curve in grid.GetCurvesInView(DatumExtentType.ViewSpecific, v)) AddCurve(curve, 0.1);
            }
            var categories = new List<BuiltInCategory>{BuiltInCategory.OST_PipeCurves,BuiltInCategory.OST_DuctCurves,
                BuiltInCategory.OST_CableTray,BuiltInCategory.OST_Conduit};
            void AddRuns(FilteredElementCollector runs, Transform transform)
            {
                foreach (var e in runs.WherePasses(new ElementMulticategoryFilter(categories)).WhereElementIsNotElementType())
                {
                    if (e.Location is not LocationCurve lc) continue;
                    var width = e.get_Parameter(BuiltInParameter.RBS_PIPE_OUTER_DIAMETER)?.AsDouble()
                        ?? e.get_Parameter(BuiltInParameter.RBS_CURVE_WIDTH_PARAM)?.AsDouble()
                        ?? e.get_Parameter(BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)?.AsDouble()
                        ?? e.get_Parameter(BuiltInParameter.RBS_CABLETRAY_WIDTH_PARAM)?.AsDouble()
                        ?? e.get_Parameter(BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM)?.AsDouble() ?? 0;
                    AddCurve(transform == null ? lc.Curve : lc.Curve.CreateTransformed(transform), width / (2 * unit));
                }
            }
            AddRuns(new FilteredElementCollector(doc, v.Id), null);
            foreach (RevitLinkInstance link in new FilteredElementCollector(doc, v.Id).OfClass(typeof(RevitLinkInstance)))
                if (link.GetLinkDocument() != null)
                    AddRuns(new FilteredElementCollector(doc, v.Id, link.Id), link.GetTotalTransform());
        }
        foreach (var type in new[] { typeof(IndependentTag), typeof(TextNote) })
            foreach (var e in new FilteredElementCollector(doc, v.Id).OfClass(type))
                if (!moving.ContainsKey(e.Id.Value) && Bounds(e) is Box b) obstacles.Add(b);

        // Hide selected leaders temporarily so their length does not inflate text bounds.
        var labels = new List<Label>();
        var unmeasured = new HashSet<long>();
        IndependentTag Get(long id) => (IndependentTag)doc.GetElement(new ElementId(id));
        using (var measure = new SubTransaction(doc))
        {
            if (measure.Start() != TransactionStatus.Started)
                throw new InvalidOperationException("Không mở được giao dịch đo khung tag.");
            foreach (var id in moving.Keys)
            {
                var tag = Get(id);
                try { if (tag.HasLeader) tag.HasLeader = false; }
                catch (Autodesk.Revit.Exceptions.ApplicationException) { unmeasured.Add(id); }
            }
            doc.Regenerate();
            foreach (var (id, (job, leader)) in moving)
            {
                if (unmeasured.Contains(id)) continue;
                var tag = Get(id);
                var p = Project(tag.TagHeadPosition);
                if (Bounds(tag) is not Box b) { unmeasured.Add(id); continue; }
                var dir = job.Direction == null ? default : InView(v, job.Direction);
                double? bearing = Math.Abs(dir.X) + Math.Abs(dir.Y) < 1e-7 ? null : Math.Atan2(dir.Y, dir.X);
                labels.Add(new(id, Project(job.Anchor), Project(job.Anchor + shift), b.Move(-p.X, -p.Y), leader, bearing,
                    job.Run is var (from, to) ? new Segment(Project(from), Project(to)) : null, TextOf(tag)));
            }
            if (measure.RollBack() != TransactionStatus.RolledBack)
                throw new InvalidOperationException("Không hoàn tác được bước đo khung tag.");
        }
        foreach (var id in unmeasured)
        {
            failed++;
            if (moving[id].Job.Existing == null) doc.Delete(new ElementId(id));
        }
        int merged = 0;
        if (o.PlacementMode == Mode.Rack && !o.Editing)
        {
            var tagged = new List<(Segment, string)>();
            var crop = CropArea(v);
            foreach (IndependentTag tag in new FilteredElementCollector(doc, v.Id).OfClass(typeof(IndependentTag)))
            {
                if (moving.ContainsKey(tag.Id.Value) || tag.IsOrphaned) continue;
                foreach (var r in tag.GetTaggedReferences())
                {
                    var host = doc.GetElement(r.ElementId);
                    var link = host as RevitLinkInstance;
                    var e = link == null ? host : link.GetLinkDocument()?.GetElement(r.LinkedElementId);
                    if (VisibleRun(v, crop, e, link) is var (from, to)) tagged.Add((new(Project(from), Project(to)), TextOf(tag)));
                }
            }
            var repeats = Racks.Repeats(labels, tagged);
            foreach (var id in repeats) doc.Delete(new ElementId(id));
            labels.RemoveAll(l => repeats.Contains(l.Id));
            merged = repeats.Count;
        }
        int conflicts = 0;
        foreach (var place in Planner.Arrange(labels, obstacles, o.PlacementMode, o.Gap, o.Offset, o.Angle, barriers))
        {
            var tag = Get(place.Id);
            var (job, leader) = moving[place.Id];
            var before = tag.TagHeadPosition;
            try
            {
                if (leader && !tag.HasLeader) tag.HasLeader = true;
                tag.TagHeadPosition = Restore(tag.TagHeadPosition, place.Head);
                if (leader)
                {
                    var r = tag.GetTaggedReferences().Single();
                    if ((job.Existing == null || place.End != null) && tag.CanLeaderEndConditionBeAssigned(LeaderEndCondition.Free))
                    {
                        tag.LeaderEndCondition = LeaderEndCondition.Free;
                        tag.SetLeaderEnd(r, place.End is Pt end ? Restore(job.Anchor, end) : job.Anchor);
                    }
                    if (place.Elbow is Pt elbow) tag.SetLeaderElbow(r, Restore(tag.TagHeadPosition, elbow));
                    else if (tag.HasLeaderElbow(r)) tag.SetLeaderElbow(r, tag.TagHeadPosition);
                }
                if (place.Conflict) conflicts++;
            }
            catch (Autodesk.Revit.Exceptions.ApplicationException)
            {
                failed++;
                if (job.Existing == null) doc.Delete(tag.Id);
                else tag.TagHeadPosition = before;
            }
        }
        return (conflicts, failed, merged);
    }

    static IEnumerable<Host> Candidates(UIDocument ui, Options o)
    {
        var doc = ui.Document;
        var view = doc.ActiveView.Id;
        if (!o.Automatic)
        {
            var kind = o.Linked ? ObjectType.LinkedElement : ObjectType.Element;
            foreach (var r in ui.Selection.PickObjects(kind, "Chọn đối tượng MEP rồi bấm Finish"))
            {
                var link = o.Linked ? doc.GetElement(r.ElementId) as RevitLinkInstance : null;
                var e = o.Linked ? link?.GetLinkDocument()?.GetElement(r.LinkedElementId) : doc.GetElement(r.ElementId);
                if (e?.Category?.Id.Value == (long)o.Target) yield return new(e, link);
            }
        }
        else if (o.Linked)
        {
            foreach (RevitLinkInstance link in new FilteredElementCollector(doc, view).OfClass(typeof(RevitLinkInstance)))
            {
                if (link.GetLinkDocument() == null) continue;
                foreach (var e in new FilteredElementCollector(doc, view, link.Id)
                    .OfCategory(o.Target).WhereElementIsNotElementType()) yield return new(e, link);
            }
        }
        else
        {
            foreach (var e in new FilteredElementCollector(doc, view).OfCategory(o.Target)
                .WhereElementIsNotElementType()) yield return new(e, null);
        }
    }

    // Returns the saved layout only after Revit has accepted the entire batch.
    public static string Run(UIApplication application, string savedLayout)
    {
        try
        {
            var ui = application.ActiveUIDocument;
            if (ui == null) return null;
            var doc = ui.Document;
            var v = doc.ActiveView;
            if (v is not (ViewPlan or ViewSection) || v.IsTemplate)
            {
                TaskDialog.Show("AutoTag MEP", "Hãy mở mặt bằng, mặt đứng hoặc mặt cắt.");
                return null;
            }
            var o = new Options(doc, savedLayout);
            if (!o.ShowDialog(application.MainWindowHandle)) return null;
            var saved = o.CaptureLayout();
            var jobs = new List<Job>();
            var direction = o.AxisIndex switch
            {
                0 => v.RightDirection,
                1 => v.UpDirection,
                _ => (v.RightDirection + v.UpDirection).Normalize()
            };
            var shift = direction * UnitUtils.ConvertToInternalUnits(o.Offset * v.Scale, UnitTypeId.Millimeters);
            int candidateCount = 0, tagged = 0, filtered = 0, vertical = 0, outside = 0;
            if (o.Editing)
                jobs = SelectedTags(ui, o, out candidateCount);
            else
            {
                var used = new FilteredElementCollector(doc, v.Id).OfClass(typeof(IndependentTag))
                    .Cast<IndependentTag>().SelectMany(t => t.GetTaggedElementIds())
                    .Select(id => (id.LinkInstanceId.Value, id.LinkInstanceId == ElementId.InvalidElementId
                        ? id.HostElementId.Value : id.LinkedElementId.Value)).ToHashSet();
                Box? region = null;
                if (o.Region)
                {
                    var selection = ui.Selection.PickBox(PickBoxStyle.Enclosing, "Khoanh vùng chứa điểm giữa tuyến hoặc điểm chèn phụ kiện");
                    region = Box.Between(InView(v, selection.Min), InView(v, selection.Max));
                }
                var crop = CropArea(v);
                foreach (var (e, link) in Candidates(ui, o))
                {
                    candidateCount++;
                    if (!used.Add((link?.Id.Value ?? ElementId.InvalidElementId.Value, e.Id.Value))) { tagged++; continue; }
                    var point = o.Anchor(e);
                    if (point == null) { filtered++; continue; }
                    var run = Direction(e, link);
                    if (o.SkipVertical && EndOn(v, run)) { vertical++; continue; }
                    var reference = new Reference(e);
                    if (link != null)
                    {
                        point = link.GetTotalTransform().OfPoint(point);
                        reference = reference.CreateLinkReference(link);
                    }
                    if (crop is Box frame)
                    {
                        // Anchor at the middle of the visible part, not of the whole run.
                        if (run != null && e.Location is LocationCurve { Curve: Line })
                        {
                            var start = point - run * 0.5;
                            if (frame.VisibleMiddle(InView(v, start), InView(v, start + run)) is not double t) { outside++; continue; }
                            point = start + run * t;
                        }
                        else if (!frame.Contains(InView(v, point))) { outside++; continue; }
                    }
                    if (region is Box area && !area.Contains(InView(v, point))) { outside++; continue; }
                    jobs.Add(new(reference, point, run, Run: VisibleRun(v, crop, e, link)));
                }
            }
            var skipped = o.Editing ? "" : $"\nBỏ qua: {tagged} đã có tag, {filtered} ngoài bộ lọc kích thước, {vertical} ống đứng, {outside} ngoài vùng.";
            if (jobs.Count == 0)
            {
                TaskDialog.Show("AutoTag MEP", o.Editing ? "Không có tag MEP phù hợp để căn lại." : "Không có đối tượng phù hợp chưa được gắn tag. Kiểm tra nguồn, loại và bộ lọc." + skipped);
                return null;
            }
            var prompt = o.Editing ? $"Căn lại {jobs.Count} tag trong “{v.Name}”?" : $"Tạo {jobs.Count} tag trong “{v.Name}” với kiểu {o.Symbol.Name}?" + skipped;
            var heads = jobs.Select(j => InView(v, j.Anchor)).ToList();
            var wide = UnitUtils.ConvertFromInternalUnits(heads.Max(p => p.X) - heads.Min(p => p.X), UnitTypeId.Millimeters) / v.Scale;
            if (o.PlacementMode is Mode.Right or Mode.Left && wide > 150)
                prompt += $"\n\nVùng chọn rộng {wide:F0} mm trên giấy nên leader căn cột sẽ rất dài. Nên chọn vùng nhỏ hơn hoặc bố trí “Theo bó ống”.";
            if (jobs.Count > 500)
                prompt += "\n\nSố lượng lớn, Revit có thể dừng phản hồi một lúc.";
            if (TaskDialog.Show("AutoTag MEP", prompt,
                TaskDialogCommonButtons.Yes | TaskDialogCommonButtons.No, TaskDialogResult.No) != TaskDialogResult.Yes)
                return null;

            using var group = new TransactionGroup(doc, "AutoTag MEP");
            if (group.Start() != TransactionStatus.Started)
                throw new InvalidOperationException("Không mở được nhóm giao dịch AutoTag.");
            int conflicts, failed, merged;
            using (var tx = new Transaction(doc, "AutoTag MEP"))
            {
                if (tx.Start() != TransactionStatus.Started)
                    throw new InvalidOperationException("Không mở được giao dịch AutoTag.");
                tx.SetFailureHandlingOptions(tx.GetFailureHandlingOptions()
                    .SetClearAfterRollback(true).SetForcedModalHandling(true));
                if (!o.Editing && !o.Symbol.IsActive) o.Symbol.Activate();
                (conflicts, failed, merged) = Arrange(doc, v, o, jobs, shift);
                if (failed + merged == jobs.Count)
                {
                    tx.RollBack();
                    TaskDialog.Show("AutoTag MEP", $"Không có tag mới: {merged} đoạn đã có tag cùng nội dung trên cùng tuyến, Revit từ chối {failed}.");
                    return null;
                }
                if (tx.Commit() != TransactionStatus.Committed)
                    throw new InvalidOperationException("Revit chưa xác nhận giao dịch AutoTag.");
            }
            if (conflicts > 0 && TaskDialog.Show("AutoTag MEP",
                $"{conflicts}/{jobs.Count - failed - merged} vị trí có nguy cơ va chạm hoặc chưa đạt góc leader. Giữ kết quả? Chọn Không để hoàn tác cả đợt.",
                TaskDialogCommonButtons.Yes | TaskDialogCommonButtons.No, TaskDialogResult.No) != TaskDialogResult.Yes)
            {
                if (group.RollBack() != TransactionStatus.RolledBack)
                    throw new InvalidOperationException("Revit chưa hoàn tác được đợt AutoTag.");
                return null;
            }
            if (group.Assimilate() != TransactionStatus.Committed)
                throw new InvalidOperationException("Revit chưa xác nhận đợt AutoTag.");
            string action = o.Editing ? "Đã căn lại" : "Đã tạo";
            TaskDialog.Show("AutoTag MEP",
                $"{action} {jobs.Count - failed - merged} tag. {(o.Editing ? $"Bỏ qua: {candidateCount - jobs.Count}. " : "")}{(merged > 0 ? $"Gộp {merged} đoạn trùng nội dung trên cùng tuyến. " : "")}Revit từ chối: {failed}. Còn vị trí cần kiểm tra: {conflicts}." + skipped);
            return saved;
        }
        catch (Autodesk.Revit.Exceptions.OperationCanceledException)
        {
            return null;
        }
    }
}
