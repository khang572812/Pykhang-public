using System;
using System.Collections.Generic;
using System.Linq;

namespace Pykhang.AutoTag;

// All coordinates are projected onto the view and expressed in paper millimetres.
internal readonly record struct Pt(double X, double Y);
internal readonly record struct Segment(Pt A, Pt B)
{
    static double Side(Pt a, Pt b, Pt p) =>
        (b.X - a.X) * (p.Y - a.Y) - (b.Y - a.Y) * (p.X - a.X);

    public bool Hits(Segment s) =>
        Math.Max(A.X, B.X) >= Math.Min(s.A.X, s.B.X) && Math.Max(s.A.X, s.B.X) >= Math.Min(A.X, B.X) &&
        Math.Max(A.Y, B.Y) >= Math.Min(s.A.Y, s.B.Y) && Math.Max(s.A.Y, s.B.Y) >= Math.Min(A.Y, B.Y) &&
        Side(A, B, s.A) * Side(A, B, s.B) <= 0 && Side(s.A, s.B, A) * Side(s.A, s.B, B) <= 0;
}

internal readonly record struct Box(double L, double B, double R, double T)
{
    public Box Move(double x, double y) => new(L + x, B + y, R + x, T + y);
    public bool Overlaps(Box b, double gap) =>
        L < b.R + gap - 1e-7 && R > b.L - gap + 1e-7 && B < b.T + gap - 1e-7 && T > b.B - gap + 1e-7;
    public static Box Between(Pt a, Pt b) => new(Math.Min(a.X, b.X), Math.Min(a.Y, b.Y), Math.Max(a.X, b.X), Math.Max(a.Y, b.Y));
    public bool Contains(Pt p) => p.X >= L && p.X <= R && p.Y >= B && p.Y <= T;

    // Middle (0..1 along a-b) of the part of a straight run inside the box; null when it stays outside.
    public double? VisibleMiddle(Pt a, Pt b) => Visible(a, b) is var (from, to) ? (from + to) / 2 : null;

    public (double From, double To)? Visible(Pt a, Pt b)
    {
        double from = 0, to = 1;
        foreach (var (start, delta, low, high) in new[] { (a.X, b.X - a.X, L, R), (a.Y, b.Y - a.Y, B, T) })
        {
            if (Math.Abs(delta) < 1e-9)
            {
                if (start < low || start > high) return null;
                continue;
            }
            double t0 = (low - start) / delta, t1 = (high - start) / delta;
            from = Math.Max(from, Math.Min(t0, t1));
            to = Math.Min(to, Math.Max(t0, t1));
        }
        return from <= to ? (from, to) : null;
    }
    public bool Hits(Segment s) => Contains(s.A) || Contains(s.B) ||
        s.Hits(new(new(L, B), new(R, B))) || s.Hits(new(new(R, B), new(R, T))) ||
        s.Hits(new(new(R, T), new(L, T))) || s.Hits(new(new(L, T), new(L, B)));
}

internal enum Mode { Rack, Nearby, Right, Left, Fixed, Split }
internal record Label(long Id, Pt Anchor, Pt Preferred, Box Relative, bool Leader, double? Bearing = null,
    Segment? Run = null, string Text = "");
internal record Barrier(Segment Axis, double Radius)
{
    public bool Blocks(Box box, double gap)
    {
        var d = Radius + gap;
        return new Box(box.L - d, box.B - d, box.R + d, box.T + d).Hits(Axis);
    }
}

// Buckets items by paper position so a tag is tested only against its neighbours.
// Near may return extra items, never fewer: callers still run the exact test.
internal sealed class SpatialIndex<T>
{
    const double Cell = 20, Slack = 0.01;
    const int MaxCells = 2500;
    readonly Dictionary<(int, int), List<int>> cells = new();
    readonly List<T> items = [];
    readonly List<int> seen = [];
    readonly List<int> large = [];
    int query;

    static (int L, int B, int R, int T) Span(Box b, double grow) => (
        (int)Math.Floor((b.L - grow - Slack) / Cell), (int)Math.Floor((b.B - grow - Slack) / Cell),
        (int)Math.Floor((b.R + grow + Slack) / Cell), (int)Math.Floor((b.T + grow + Slack) / Cell));

    static bool TooWide((int L, int B, int R, int T) s) => (s.R - s.L + 1L) * (s.T - s.B + 1L) > MaxCells;

    // Long diagonal lines are cut into short pieces; one bounding box would cover the whole sheet.
    static IEnumerable<Box> Pieces(Segment s)
    {
        double dx = s.B.X - s.A.X, dy = s.B.Y - s.A.Y;
        int n = (int)Math.Clamp(Math.Ceiling(Math.Max(Math.Abs(dx), Math.Abs(dy)) / Cell), 1, MaxCells);
        for (int i = 0; i < n; i++)
            yield return Box.Between(new(s.A.X + dx * i / n, s.A.Y + dy * i / n),
                new(s.A.X + dx * (i + 1) / n, s.A.Y + dy * (i + 1) / n));
    }

    public void Add(T item, Box box) => Add(item, [box], 0);
    public void Add(T item, Segment line, double radius = 0) => Add(item, Pieces(line), radius);

    void Add(T item, IEnumerable<Box> parts, double grow)
    {
        int id = items.Count;
        items.Add(item);
        seen.Add(0);
        var spans = parts.Select(p => Span(p, grow)).ToList();
        if (spans.Any(TooWide)) { large.Add(id); return; }
        foreach (var s in spans)
            for (int x = s.L; x <= s.R; x++)
                for (int y = s.B; y <= s.T; y++)
                {
                    if (!cells.TryGetValue((x, y), out var list)) cells[(x, y)] = list = [];
                    if (list.Count == 0 || list[^1] != id) list.Add(id);
                }
    }

    public List<T> Near(Box box, double grow = 0) => Near([box], grow);
    public List<T> Near(Segment line) => Near(Pieces(line), 0);

    List<T> Near(IEnumerable<Box> parts, double grow)
    {
        query++;
        var found = new List<T>();
        foreach (int id in large) { seen[id] = query; found.Add(items[id]); }
        foreach (var part in parts)
        {
            var s = Span(part, grow);
            if (TooWide(s)) return items.ToList();
            for (int x = s.L; x <= s.R; x++)
                for (int y = s.B; y <= s.T; y++)
                    if (cells.TryGetValue((x, y), out var list))
                        foreach (int id in list)
                            if (seen[id] != query) { seen[id] = query; found.Add(items[id]); }
        }
        return found;
    }
}

// End: point on the run the leader should touch; null keeps the anchor.
internal record Placement(long Id, Pt Head, Pt? Elbow, bool Conflict, Pt? End = null);

internal static class Planner
{
    // Compare undirected axes: reversed endpoints describe the same run.
    internal static List<List<Label>> Groups(IEnumerable<Label> labels)
    {
        var groups = new List<List<Label>>();
        foreach (var l in labels)
        {
            var group = groups.FirstOrDefault(g =>
            {
                var a = g[0];
                if (a.Bearing.HasValue != l.Bearing.HasValue) return false;
                if (Math.Abs(Math.Sin((a.Bearing - l.Bearing) ?? 0)) > Math.Sin(Math.PI / 36)) return false;
                return Math.Abs(l.Anchor.X - a.Anchor.X) <= 35 && Math.Abs(l.Anchor.Y - a.Anchor.Y) <= 35;
            });
            if (group == null) groups.Add([l]); else group.Add(l);
        }
        return groups;
    }

    public static IEnumerable<Placement> Arrange(IEnumerable<Label> source, IEnumerable<Box> fixedBoxes,
        Mode mode, double gap, double offset, int angle = 0, IReadOnlyList<Barrier> barriers = null)
    {
        var labels = source.OrderByDescending(l => l.Anchor.Y).ThenBy(l => l.Anchor.X).ThenBy(l => l.Id).ToList();
        if (labels.Count == 0) yield break;
        var boxes = new SpatialIndex<Box>();
        foreach (var b in fixedBoxes) boxes.Add(b, b);
        var walls = new SpatialIndex<Barrier>();
        foreach (var b in barriers ?? []) walls.Add(b, b.Axis, b.Radius);
        var lines = new SpatialIndex<Segment>();
        if (mode == Mode.Rack)
        {
            foreach (var place in Racks.Arrange(labels.Where(l => l.Leader).ToList(), boxes, walls, lines, gap, offset, angle))
                yield return place;
            // Text without a leader has to stay beside its own run.
            labels = labels.Where(l => !l.Leader).ToList();
            if (labels.Count == 0) yield break;
            mode = Mode.Nearby;
        }
        bool column = mode is Mode.Right or Mode.Left or Mode.Split;
        var groups = mode == Mode.Split ? Groups(labels) : [labels];
        foreach (var group in groups)
        {
            double leftEdge = group.Min(l => l.Anchor.X) - offset, rightEdge = group.Max(l => l.Anchor.X) + offset;
            var ceiling = new[] { double.PositiveInfinity, double.PositiveInfinity };
            int[] counts = [0, 0];
            foreach (var label in group)
            {
                var r = label.Relative;
                double step = Math.Max(1, r.T - r.B + gap);
                int best = int.MaxValue;
                int selectedSide = 0;
                Placement result = null;
                Segment[] chosen = [];
                int firstSide = mode == Mode.Left ? 0 : 1;
                if (mode == Mode.Split && label.Anchor.X - leftEdge + counts[0] * step <= rightEdge - label.Anchor.X + counts[1] * step)
                    firstSide = 0;
                for (int attempt = 0; attempt < (mode == Mode.Split ? 2 : 1); attempt++)
                {
                    int side = firstSide ^ attempt;
                    double x = !column ? label.Preferred.X : side == 0 ? leftEdge - r.R : rightEdge - r.L;
                    bool angled = angle != 0 && column && label.Leader;
                    double y = column ? Math.Min(label.Anchor.Y - (angled ? Math.Min(1.5, offset / 2) : 0), ceiling[side] - r.T) : label.Preferred.Y;
                    // Keep the requested column and vertical order. Nearby labels can move either way.
                    for (int i = 0; i < (mode == Mode.Fixed ? 1 : column ? 25 : 49); i++)
                    {
                        int n = (i + 1) / 2;
                        int row = column ? -i : (n % 2 == 0 ? -n / 2 : (n + 1) / 2);
                        bool horizontal = !column && i > 0 && i % 2 == 0;
                        var head = horizontal ? new Pt(x + row * (r.R - r.L + gap), y) : new Pt(x, y + step * row);
                        var box = r.Move(head.X, head.Y);
                        int cost = 0;
                        foreach (var other in boxes.Near(box, gap)) if (box.Overlaps(other, gap)) cost += 1000;
                        foreach (var wall in walls.Near(box, gap)) if (wall.Blocks(box, gap)) cost += 200;
                        if (cost >= best) continue;
                        foreach (var line in lines.Near(box)) if (box.Hits(line)) cost += 100;
                        bool left = box.R < label.Anchor.X;
                        var tip = new Pt(left ? box.R : box.L, head.Y);
                        bool bend = label.Leader && mode != Mode.Fixed &&
                            (left || box.L > label.Anchor.X) && Math.Abs(head.Y - label.Anchor.Y) > 0.01;
                        if (angled && !bend) cost += 10;
                        for (int k = 0; k < (bend && !angled ? 3 : 1); k++)
                        {
                            Pt? elbow = null;
                            if (bend)
                            {
                                double dx = tip.X - label.Anchor.X;
                                double run = angled ? Math.Abs(head.Y - label.Anchor.Y) / Math.Tan(angle * Math.PI / 180)
                                    : Math.Abs(dx) - Math.Min(Math.Abs(dx) * 0.8, (k + 1) * 1.5);
                                if (run >= Math.Abs(dx) - 0.01)
                                {
                                    cost += 10;
                                    run = Math.Abs(dx) * 0.5;
                                }
                                elbow = new(label.Anchor.X + Math.Sign(dx) * run, head.Y);
                            }
                            Segment[] path = !label.Leader ? [] : elbow is Pt e
                                ? [new(label.Anchor, e), new(e, tip)] : [new(label.Anchor, head)];
                            int score = cost;
                            foreach (var part in path)
                            {
                                foreach (var other in boxes.Near(part)) if (other.Hits(part)) score += 100;
                                foreach (var line in lines.Near(part)) if (part.Hits(line)) score++;
                            }
                            if (score >= best) continue;
                            best = score;
                            chosen = path;
                            selectedSide = side;
                            result = new(label.Id, head, elbow, score != 0);
                            if (best == 0) break;
                        }
                        if (best == 0) break;
                    }
                    if (best == 0) break;
                }
                var placed = r.Move(result.Head.X, result.Head.Y);
                boxes.Add(placed, placed);
                foreach (var part in chosen) lines.Add(part, part);
                if (column) ceiling[selectedSide] = placed.B - gap;
                counts[selectedSide]++;
                yield return result;
            }
        }
    }
}
