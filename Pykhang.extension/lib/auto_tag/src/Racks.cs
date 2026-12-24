using System;
using System.Collections.Generic;
using System.Linq;

namespace Pykhang.AutoTag;

// Drafting layout for parallel runs: one straight text column per rack, equal pitch, parallel leaders.
// Runs closer to vertical get level leaders; the others get slanted leaders with a level landing.
internal static class Racks
{
    const double Reach = 15;      // widest space between neighbouring runs of one rack
    const double Landing = 2;     // level piece of leader next to the text
    const double Stagger = 3;     // space between slanted leaders
    const double SnapRange = 40;  // extra leader length accepted to line up with an earlier column
    const int MaxRows = 10;
    static readonly double[] Steps = [1, 1.5, 2, 3, 4, 6, 8, 10];

    // A run described along its main axis (S) with its cross position (C): S is Y for steep runs, X otherwise.
    sealed class Run
    {
        public Label Label { get; }
        public double Lo { get; }
        public double Hi { get; }
        readonly double s0, c0, slope;

        public Run(Label label, bool steep)
        {
            Label = label;
            var run = label.Run ?? new Segment(label.Anchor, label.Anchor);
            var (a, b) = steep ? (new Pt(run.A.Y, run.A.X), new Pt(run.B.Y, run.B.X)) : (run.A, run.B);
            Lo = Math.Min(a.X, b.X);
            Hi = Math.Max(a.X, b.X);
            s0 = a.X;
            c0 = a.Y;
            slope = Hi - Lo < 1e-6 ? 0 : (b.Y - a.Y) / (b.X - a.X);
        }

        public double Cross(double s) => c0 + slope * (s - s0);
        public double Slope => slope;
        public double Clamp(double s)
        {
            double margin = Math.Min(2, (Hi - Lo) * 0.1);
            return Math.Clamp(s, Lo + margin, Hi - margin);
        }
    }

    sealed record Rack(bool Steep, List<Run> Runs, double Lo, double Hi);
    readonly record struct Spot(Run Run, Pt Head, Pt End, Pt Elbow, Pt Tip, Box Box);

    static double Length(Segment s) => Math.Sqrt(Math.Pow(s.B.X - s.A.X, 2) + Math.Pow(s.B.Y - s.A.Y, 2));

    static bool Parallel(Segment a, Segment b)
    {
        double la = Length(a), lb = Length(b);
        if (la < 0.5 || lb < 0.5) return false;
        double cross = (a.B.X - a.A.X) * (b.B.Y - b.A.Y) - (a.B.Y - a.A.Y) * (b.B.X - b.A.X);
        return Math.Abs(cross) <= la * lb * Math.Sin(8 * Math.PI / 180);
    }

    // Pieces of one straight run that would repeat the same text close to a tag already kept.
    public static HashSet<long> Repeats(IEnumerable<Label> labels, IEnumerable<(Segment Run, string Text)> tagged)
    {
        var kept = tagged.Where(t => t.Text != "").GroupBy(t => t.Text).ToDictionary(g => g.Key, g => g.Select(t => t.Run).ToList());
        var drop = new HashSet<long>();
        foreach (var l in labels.Where(l => l.Run != null && l.Text != "").OrderByDescending(l => Length(l.Run.Value)).ThenBy(l => l.Id))
        {
            if (!kept.TryGetValue(l.Text, out var runs)) kept[l.Text] = runs = [];
            if (runs.Any(r => SameLine(r, l.Run.Value))) drop.Add(l.Id); else runs.Add(l.Run.Value);
        }
        return drop;
    }

    static bool SameLine(Segment a, Segment b)
    {
        if (!Parallel(a, b)) return false;
        double la = Length(a), ux = (a.B.X - a.A.X) / la, uy = (a.B.Y - a.A.Y) / la;
        double Along(Pt p) => (p.X - a.A.X) * ux + (p.Y - a.A.Y) * uy;
        double Off(Pt p) => Math.Abs((p.Y - a.A.Y) * ux - (p.X - a.A.X) * uy);
        if (Off(b.A) > 1 || Off(b.B) > 1) return false;
        double lo = Math.Min(Along(b.A), Along(b.B)), hi = Math.Max(Along(b.A), Along(b.B));
        // Overlapping lengths are two stacked runs, not two pieces of one run.
        if (Math.Min(la, hi) - Math.Max(0, lo) > 1) return false;
        return Math.Abs((lo + hi) / 2 - la / 2) <= 150;
    }

    static List<Rack> Group(List<Label> labels)
    {
        var racks = new List<Rack>();
        var byPlace = new SpatialIndex<(Label Label, Segment Run)>();
        foreach (var l in labels) if (l.Run is Segment r) byPlace.Add((l, r), r);
        var used = new HashSet<long>();
        foreach (var seed in labels.OrderByDescending(l => l.Run is Segment r ? Length(r) : 0).ThenBy(l => l.Id))
        {
            if (!used.Add(seed.Id)) continue;
            bool steep = seed.Run is Segment s && Math.Abs(s.B.Y - s.A.Y) > Math.Abs(s.B.X - s.A.X);
            var first = new Run(seed, steep);
            var runs = new List<Run> { first };
            double lo = first.Lo, hi = first.Hi;
            if (seed.Run is Segment axis && Length(axis) >= 0.5)
            {
                var near = byPlace.Near(Box.Between(axis.A, axis.B), Reach * MaxRows).Where(n => !used.Contains(n.Label.Id) && Parallel(axis, n.Run))
                    .Select(n => new Run(n.Label, steep)).ToList();
                while (runs.Count < MaxRows)
                {
                    Run next = null;
                    double closest = Reach;
                    foreach (var r in near)
                    {
                        double l = Math.Max(lo, r.Lo), h = Math.Min(hi, r.Hi);
                        // Keep a shared stretch long enough to point every leader from the same place.
                        if (h - l < Math.Max(5, 0.5 * Math.Min(hi - lo, r.Hi - r.Lo))) continue;
                        double gap = runs.Min(m => Math.Abs(m.Cross((l + h) / 2) - r.Cross((l + h) / 2)));
                        if (gap < closest) { closest = gap; next = r; }
                    }
                    if (next == null) break;
                    near.Remove(next);
                    used.Add(next.Label.Id);
                    runs.Add(next);
                    lo = Math.Max(lo, next.Lo);
                    hi = Math.Min(hi, next.Hi);
                }
            }
            racks.Add(new(steep, runs, lo, hi));
        }
        return racks.OrderByDescending(r => r.Runs.Count).ThenByDescending(r => r.Hi - r.Lo).ToList();
    }

    static IEnumerable<double> Slides(double lo, double hi, double room)
    {
        double mid = (lo + hi) / 2, half = Math.Max(0, (hi - lo - room) / 2);
        yield return mid;
        // Long runs may need to slide far to find free space; stay within 120 mm of the middle.
        half = Math.Min(half, 120);
        double step = Math.Max(5, half / 8);
        for (double d = step; d <= half + 1e-6; d += step) { yield return mid + d; yield return mid - d; }
        if (half < step && room > 0) { yield return mid + room / 2; yield return mid - room / 2; }
    }

    public static IEnumerable<Placement> Arrange(List<Label> labels, SpatialIndex<Box> boxes, SpatialIndex<Barrier> walls,
        SpatialIndex<Segment> lines, double gap, double offset, int angle)
    {
        double tan = Math.Tan((angle == 0 ? 60 : angle) * Math.PI / 180);
        var columns = new List<(double X, int Side, double Y)>();
        foreach (var rack in Group(labels))
        {
            double best = double.PositiveInfinity;
            List<(Spot Spot, bool Conflict)> chosen = null;
            (double X, int Side, double Y) column = default;
            foreach (var (spots, x, side, soft) in rack.Steep ? Steep(rack, gap, offset, columns) : Shallow(rack, gap, offset, tan, columns))
            {
                double total = soft;
                if (total >= best) continue;
                var result = new List<(Spot, bool)>();
                foreach (var spot in spots)
                {
                    double cost = Cost(spot, spots, boxes, walls, lines, gap);
                    total += cost;
                    if (total >= best) break;
                    result.Add((spot, cost > 0));
                }
                if (total >= best) continue;
                best = total;
                chosen = result;
                column = (x, side, spots[0].Head.Y);
            }
            columns.Add(column);
            foreach (var (spot, conflict) in chosen)
            {
                boxes.Add(spot.Box, spot.Box);
                var parts = new[] { new Segment(spot.End, spot.Elbow), new Segment(spot.Elbow, spot.Tip) };
                foreach (var part in parts) lines.Add(part, part);
                yield return new(spot.Run.Label.Id, spot.Head, spot.Elbow, conflict, spot.End);
            }
        }
    }

    static double Cost(Spot spot, List<Spot> rack, SpatialIndex<Box> boxes, SpatialIndex<Barrier> walls, SpatialIndex<Segment> lines, double gap)
    {
        double cost = 0;
        foreach (var b in boxes.Near(spot.Box, gap)) if (spot.Box.Overlaps(b, gap)) cost += 1000;
        foreach (var w in walls.Near(spot.Box, gap / 2)) if (w.Blocks(spot.Box, gap / 2)) cost += 200;
        foreach (var l in lines.Near(spot.Box)) if (spot.Box.Hits(l)) cost += 100;
        foreach (var part in new[] { new Segment(spot.End, spot.Elbow), new Segment(spot.Elbow, spot.Tip) })
        {
            foreach (var b in boxes.Near(part)) if (b.Hits(part)) cost += 100;
            foreach (var l in lines.Near(part)) if (l.Hits(part)) cost += 60;
            foreach (var other in rack)
            {
                if (other.Run == spot.Run) continue;
                if (other.Box.Hits(part)) cost += 100;
                if (part.Hits(new(other.End, other.Elbow)) || part.Hits(new(other.Elbow, other.Tip))) cost += 60;
            }
        }
        return cost;
    }

    // Text edge positions to try, nearest first, plus earlier columns this one can line up with.
    static IEnumerable<(double X, double Soft)> Edges(double nearest, int side, double offset, double y, List<(double X, int Side, double Y)> columns)
    {
        foreach (var c in columns)
        {
            double extra = (c.X - nearest) * side - offset;
            if (c.Side == side && extra >= -1e-6 && extra <= SnapRange && Math.Abs(c.Y - y) <= 150) yield return (c.X, extra * 0.1 - 3);
        }
        foreach (var k in Steps) yield return (nearest + side * offset * k, offset * (k - 1) * 0.2);
    }

    static Spot Place(Run run, double x, int side, double y, Pt end, Pt elbow)
    {
        var r = run.Label.Relative;
        var head = new Pt(side > 0 ? x - r.L : x - r.R, y);
        return new(run, head, end, elbow, new(x, y), r.Move(head.X, head.Y));
    }

    static IEnumerable<(List<Spot>, double, int, double)> Steep(Rack rack, double gap, double offset, List<(double X, int Side, double Y)> columns)
    {
        double pitch = rack.Runs.Max(r => r.Label.Relative.T - r.Label.Relative.B) + gap, height = (rack.Runs.Count - 1) * pitch;
        double middle = (rack.Lo + rack.Hi) / 2;
        var across = rack.Runs.OrderBy(r => r.Cross(middle)).ThenBy(r => r.Label.Id).ToList();
        foreach (double centre in Slides(rack.Lo, rack.Hi, height))
            foreach (int side in new[] { 1, -1 })
            {
                double top = centre + height / 2, bottom = centre - height / 2;
                double outer = across.Select(r => Math.Max(side * r.Cross(r.Clamp(top)), side * r.Cross(r.Clamp(bottom)))).Max() * side;
                foreach (var (x, soft) in Edges(outer, side, offset, top, columns))
                    foreach (bool reverse in rack.Runs.Count > 1 ? new[] { false, true } : [false])
                    {
                        var spots = new List<Spot>();
                        for (int i = 0; i < across.Count; i++)
                        {
                            var run = across[reverse ? across.Count - 1 - i : i];
                            double y = top - i * pitch, s = run.Clamp(y);
                            spots.Add(Place(run, x, side, y, new(run.Cross(s), s), new(x - side * Landing, y)));
                        }
                        yield return (spots, x, side, soft + Math.Abs(centre - middle) * 0.03 + (side < 0 ? 1 : 0) + (reverse ? 0.5 : 0));
                    }
            }
    }

    static IEnumerable<(List<Spot>, double, int, double)> Shallow(Rack rack, double gap, double offset, double tan, List<(double X, int Side, double Y)> columns)
    {
        int n = rack.Runs.Count;
        double pitch = rack.Runs.Max(r => r.Label.Relative.T - r.Label.Relative.B) + gap;
        double stagger = Math.Min(Stagger, (rack.Hi - rack.Lo) / (n + 1)), middle = (rack.Lo + rack.Hi) / 2;
        var down = rack.Runs.OrderByDescending(r => r.Cross(middle)).ThenBy(r => r.Label.Id).ToList();
        foreach (double x0 in Slides(rack.Lo, rack.Hi, n * stagger))
            foreach (int up in new[] { 1, -1 })
            {
                double reference = down.Average(r => r.Cross(x0)), outer = down.Max(r => up * r.Cross(x0)) * up;
                foreach (int side in new[] { 1, -1 })
                    foreach (double k in Steps)
                    {
                        // Row nearest the rack keeps the requested clearance between text and runs.
                        double first = outer + up * offset * k - (up > 0 ? down.Min(r => r.Label.Relative.B) : down.Max(r => r.Label.Relative.T));
                        double lean = side * up / tan;
                        var legs = new List<(Run Run, double Y, Pt End, Pt Elbow)>();
                        double strain = 0;
                        for (int i = 0; i < n; i++)
                        {
                            int row = up > 0 ? n - 1 - i : i;
                            double y = first + up * row * pitch, start = x0 - side * (row - (n - 1) / 2.0) * stagger;
                            var run = down[i];
                            double divisor = 1 - lean * run.Slope;
                            double x = Math.Abs(divisor) < 0.05 ? start : (start + lean * (run.Cross(0) - reference)) / divisor;
                            double on = run.Clamp(x);
                            strain += Math.Min(20, Math.Abs(on - x));
                            legs.Add((run, y, new(on, run.Cross(on)), new(start + lean * (y - reference), y)));
                        }
                        double nearest = legs.Max(l => side * l.Elbow.X) * side;
                        double soft = offset * (k - 1) * 0.2 + strain + Math.Abs(x0 - middle) * 0.03 + (side < 0 ? 1 : 0) + (up < 0 ? 0.5 : 0);
                        foreach (var (edge, extra) in Edges(nearest, side, Landing, legs[0].Y, columns).Where(e => e.Soft <= 0 || (e.X - nearest) * side <= Landing + 1e-6))
                            yield return (legs.Select(l => Place(l.Run, edge, side, l.Y, l.End, l.Elbow)).ToList(), edge, side, soft + extra);
                    }
            }
    }
}
