using System;
using System.Linq;
using Pykhang.AutoTag;

void Check(bool valid, string name)
{
    if (!valid) throw new Exception(name);
    Console.WriteLine("PASS " + name);
}

var diag = new Segment(new(0,0),new(5,5));
Check(diag.Hits(new(new(0,5),new(5,0))),"crossing");
Check(diag.Hits(new(new(1,1),new(6,6))),"collinear overlap");
Check(!diag.Hits(new(new(6,6),new(8,8))),"disjoint");
var rect = new Box(-3,-1,3,1);
Check(rect.Hits(new(new(-7,0),new(7,0))),"leader through text");
Check(!rect.Overlaps(rect.Move(0,3.5),1.5),"exact gap");
var one = new Label(1,new(0,0),new(10,0),rect,true);
var pair = new[]{one, new Label(2,new(0,-1),new(10,-1),rect,true)};
foreach (var mode in new[]{Mode.Left,Mode.Right}) {
    var placed = Planner.Arrange(pair.Reverse(),[],mode,1.5,6).ToArray();
    Check(placed[0].Id == 1 && placed.All(p=>!p.Conflict && p.Head.X == (mode == Mode.Left ? -9 : 9)),mode+" order and edge");
    Check(placed[1].Head.Y == -3.5 && placed[1].Elbow != null,mode+" gap and elbow");
}
var wide = new Box(-2, -2, 10, 2);
var mixed = Planner.Arrange([one, pair[1] with { Relative = wide }], [], Mode.Left, 1.5, 6).ToArray();
var upper = rect.Move(mixed[0].Head.X, mixed[0].Head.Y);
var lower = wide.Move(mixed[1].Head.X, mixed[1].Head.Y);
Check(upper.R == -6 && lower.R == -6 && upper.B - lower.T == 1.5,
    "unequal text widths align at the same edge with the requested gap");
var text = rect.Move(10,0);
var moved = Planner.Arrange([one],[text],Mode.Nearby,1,6).Single();
Check(!moved.Conflict && !text.Overlaps(rect.Move(moved.Head.X,moved.Head.Y),1),"avoid existing note");
var fixedHead = Planner.Arrange([one],[text],Mode.Fixed,1,6).Single();
Check(fixedHead.Conflict && fixedHead.Head == one.Preferred,"fixed placement warning");
var cross = new Label(2,new(0,-6),new(10,6),rect,true);
var first = new Label(1,new(0,6),new(10,-6),rect,true);
Check(Planner.Arrange([first,cross],[],Mode.Fixed,1,6).Last().Conflict,"detect crossing leaders");
Check(!Planner.Arrange([first,cross],[],Mode.Nearby,1,6).Last().Conflict,"reroute crossing leaders");
Check(!Planner.Arrange([one with {Leader=false}],[new(2,-1,4,1)],Mode.Fixed,1,6).Single().Conflict,"no invisible leader");
var region = Box.Between(new(8,-4),new(-4,8));
Check(region.Contains(new(8,8)) && !region.Contains(new(9,0)),"region boundaries and reverse drag");
var runs = new[] {
    one with {Bearing=0},
    pair[1] with {Bearing=Math.PI},
    one with {Id=3,Bearing=Math.PI/2},
    one with {Id=4,Bearing=0,Anchor=new(36,0)}
};
var groups = Planner.Groups(runs);
Check(groups.Count == 3 && groups[0].Count == 2,"parallel reverse, perpendicular and distant");
var split = Planner.Arrange(pair,[],Mode.Split,1,6).ToList();
Check(split[0].Head.X == -9 && split[1].Head.X == 9,"balance two columns");
var blocked = Planner.Arrange([one],[new(-15,-200,-5,10)],Mode.Split,1,6).Single();
Check(blocked.Head.X == 9 && !blocked.Conflict,"choose unobstructed column");
foreach (int angle in new[]{45,60,90}) {
    var p = Planner.Arrange([one],[],Mode.Right,1,6,angle).Single();
    var elbow = p.Elbow.Value;
    Check(!p.Conflict && Math.Abs(Math.Atan2(Math.Abs(elbow.Y),elbow.X)*180/Math.PI-angle)<1e-7,
        $"leader {angle} degrees");
}
var pipe = new Barrier(new(new(5,2),new(16,2)),1.1);
Check(pipe.Blocks(text,0) && !pipe.Blocks(text.Move(0,-4),0),"pipe radius");
var avoided = Planner.Arrange([one],[],Mode.Nearby,1,6,0,[pipe]).Single();
Check(!avoided.Conflict && !pipe.Blocks(rect.Move(avoided.Head.X,avoided.Head.Y),1),"avoid pipe");
Check(Planner.Arrange([one],[],Mode.Right,1,0,45).Single().Conflict,"impossible angle warning");

var crop = new Box(0,0,100,50);
Check(crop.VisibleMiddle(new(-100,25),new(50,25)) is double half && Math.Abs(-100+150*half-25)<1e-9,"crop: middle of visible part");
Check(crop.VisibleMiddle(new(10,10),new(30,10)) == 0.5,"crop: fully visible run keeps its middle");
Check(crop.VisibleMiddle(new(-50,60),new(150,60)) == null && crop.VisibleMiddle(new(-10,45),new(5,75)) == null,"crop: run outside");
Check(crop.VisibleMiddle(new(5,5),new(5,5)) == 0.5,"crop: run seen end-on");

// The index must return every item an exact scan finds.
var rnd = new Random(7);
double Next(double size) => (rnd.NextDouble()-0.5)*size;
var segments = Enumerable.Range(0,400).Select(i => { var a = new Pt(Next(900),Next(900)); var s = i%20==0 ? 3000 : 80;
    return new Segment(a,new(a.X+Next(s),a.Y+Next(s))); }).ToList();
var index = new SpatialIndex<Segment>();
foreach (var s in segments) index.Add(s,s);
bool complete = true;
for (int i=0;i<400;i++) {
    var q = rect.Move(Next(900),Next(900));
    complete &= segments.Where(s=>q.Hits(s)).All(index.Near(q).ToHashSet().Contains);
    complete &= segments.Where(s=>segments[i].Hits(s)).All(index.Near(segments[i]).ToHashSet().Contains);
}
Check(complete,"spatial index misses nothing");

// Rack layout: parallel runs share one straight column with equal pitch and parallel leaders.
Label Pipe(long id, Pt a, Pt b, string text = "") => new(id,new((a.X+b.X)/2,(a.Y+b.Y)/2),new(0,0),rect,true,
    Math.Atan2(b.Y-a.Y,b.X-a.X),new Segment(a,b),text);
bool On(Pt p, Segment s) => Math.Abs((s.B.X-s.A.X)*(p.Y-s.A.Y)-(s.B.Y-s.A.Y)*(p.X-s.A.X)) < 1e-6;
bool Column(Placement[] ps) => ps.All(p => Math.Abs(p.Head.X-ps[0].Head.X) < 1e-9) &&
    ps.Zip(ps.Skip(1)).All(z => Math.Abs(z.First.Head.Y-z.Second.Head.Y-3.5) < 1e-9);
foreach (var (name, flip) in new[]{("steep",false),("shallow",true)}) {
    Pt At(double x, double y) => flip ? new(y,-x) : new(x,y);
    var rack = Enumerable.Range(0,4).Select(i => Pipe(i+1,At(i*6,0),At(i*6+12,-90))).ToArray();
    var walls = rack.Select(l => new Barrier(l.Run.Value,1)).ToList();
    var ps = Planner.Arrange(rack,[],Mode.Rack,1.5,6,0,walls).OrderByDescending(p=>p.Head.Y).ToArray();
    Check(ps.Length == 4 && Column(ps) && ps.All(p=>!p.Conflict),name+" rack: one straight column, equal pitch");
    Check(ps.All(p => On(p.End.Value,rack[p.Id-1].Run.Value)),name+" rack: every leader touches its own run");
    var slopes = ps.Select(p => Math.Atan2(p.Elbow.Value.Y-p.End.Value.Y,p.Elbow.Value.X-p.End.Value.X)).ToArray();
    Check(slopes.All(a => Math.Abs(a-slopes[0]) < 1e-6) && ps.All(p => p.Elbow.Value.Y == p.Head.Y),name+" rack: parallel leaders, level landing");
}
var far = Planner.Arrange([Pipe(1,new(0,0),new(0,90)),Pipe(2,new(200,0),new(200,90))],[],Mode.Rack,1.5,6).ToArray();
Check(Math.Abs(far[0].Head.X-far[1].Head.X) > 100,"distant runs are separate racks");
var point = Planner.Arrange([one],[],Mode.Rack,1.5,6).Single();
Check(point.End == one.Anchor && !point.Conflict,"accessory keeps its insertion point");
Check(Planner.Arrange([one with {Leader=false}],[],Mode.Rack,1.5,6).Single().End == null,"text without leader stays near");
var pieces = new[]{Pipe(1,new(0,0),new(50,0),"A"),Pipe(2,new(52,0),new(80,0),"A"),Pipe(3,new(82,0),new(99,0),"B"),
    Pipe(4,new(0,6),new(50,6),"A"),Pipe(5,new(0,0),new(40,0),"A"),Pipe(6,new(400,0),new(430,0),"A")};
Check(Racks.Repeats(pieces,[]).SetEquals([2L]),"repeat: only pieces of the same run with the same text");
Check(Racks.Repeats([pieces[1]],[(pieces[0].Run.Value,"A")]).SetEquals([2L]),"repeat: a second run of the command adds nothing");
