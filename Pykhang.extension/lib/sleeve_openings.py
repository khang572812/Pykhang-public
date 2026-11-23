# -*- coding: utf-8 -*-
"""Solid-based sleeve placement and explicit host-model void cuts."""
from __future__ import division, unicode_literals
import os
import math
import json
from System import Guid, String
from System.Collections.Generic import List
from pyrevit import DB
from Autodesk.Revit.DB.ExtensibleStorage import Schema, SchemaBuilder, Entity, AccessLevel, ExtensibleStorageFilter
from clash.collector_engine import get_element_solids
from manage_actions import atomic
from manage_geometry import finite_number
from unit_converter import mm_to_feet as ft, feet_to_mm as mm
from duct_joint_json import dumps_ascii

SCHEMA = 'd362b5a8-84c4-443a-bdf5-76d9e06f9f54'
ASSETS = os.path.abspath(os.path.join(os.path.dirname(__file__),'..','Pykhang.tab','Sleeve.panel','Sleeve.pushbutton','family'))
FAMILIES = {'round':'Pykhang_Sleeve_Round','rect':'Pykhang_Sleeve_Rectangular'}
MEP = (DB.Plumbing.Pipe, DB.Mechanical.Duct, DB.Electrical.CableTray, DB.Electrical.Conduit)
CATEGORIES = [DB.BuiltInCategory.OST_Walls,DB.BuiltInCategory.OST_Floors,DB.BuiltInCategory.OST_StructuralFraming]


def options(clearance=25, protrusion=25, thickness=2.5, insulation=True):
    return dict(clearance=finite_number(clearance,0,1000),protrusion=finite_number(protrusion,1,1000),
                thickness=finite_number(thickness,.5,50),insulation=bool(insulation))


def _schema(create=False):
    s=Schema.Lookup(Guid(SCHEMA))
    if s is None and create:
        builder=SchemaBuilder(Guid(SCHEMA));builder.SetSchemaName('PykhangSleeveV1')
        builder.SetReadAccessLevel(AccessLevel.Public);builder.SetWriteAccessLevel(AccessLevel.Public)
        builder.AddSimpleField('Payload',String);s=builder.Finish()
    return s


def managed(doc):
    if _schema() is None:return []
    result=[]
    for e in DB.FilteredElementCollector(doc).WherePasses(ExtensibleStorageFilter(Guid(SCHEMA))):
        data=json.loads(e.GetEntity(_schema()).Get[String]('Payload'))
        # Copies do not acquire ownership of the original source/host pair.
        if data.get('owner')==e.UniqueId:result.append((e,data))
    return result


def _write(element,job,cut,plane):
    data=dict(owner=element.UniqueId,source=job['source'],host=job['host'],link=job['link'],cut=cut,plane=plane.UniqueId,version=1)
    ent=Entity(_schema(True));ent.Set[String]('Payload',dumps_ascii(data));element.SetEntity(ent)


def _read_length(e,bip):
    p=e.get_Parameter(bip)
    if p is None or p.AsDouble()<=0:raise ValueError('Không đọc được kích thước ID {}.'.format(e.Id.Value))
    return p.AsDouble()


def source(e,values):
    if not isinstance(e,MEP) or not isinstance(e.Location.Curve,DB.Line):
        raise ValueError('Chỉ nhận Pipe, Duct, CableTray, Conduit thẳng trong model hiện hành.')
    line=e.Location.Curve
    direction=(line.GetEndPoint(1)-line.GetEndPoint(0)).Normalize()
    ends=[c for c in e.ConnectorManager.Connectors if c.ConnectorType==DB.ConnectorType.End]
    if not ends:raise ValueError('Không xác minh được tiết diện tuyến.')
    c=ends[0]
    if isinstance(e,DB.Plumbing.Pipe):
        shape='round';w=h=_read_length(e,DB.BuiltInParameter.RBS_PIPE_OUTER_DIAMETER)
    elif isinstance(e,DB.Electrical.Conduit):
        shape='round';w=h=_read_length(e,DB.BuiltInParameter.RBS_CONDUIT_OUTER_DIAM_PARAM)
    elif c.Shape==DB.ConnectorProfileType.Round:
        shape='round';w=h=2*c.Radius
    elif c.Shape==DB.ConnectorProfileType.Rectangular:
        shape='rect';w=c.Width;h=c.Height
    else:raise ValueError('Tiết diện Oval chưa được hỗ trợ.')
    ins=0
    if values['insulation'] and isinstance(e,(DB.Plumbing.Pipe,DB.Mechanical.Duct)):
        ids=list(DB.InsulationLiningBase.GetInsulationIds(e.Document,e.Id))
        if len(ids)>1:raise ValueError('Tuyến có nhiều lớp bảo ôn; cần xác minh trước.')
        if ids:ins=e.Document.GetElement(ids[0]).Thickness
    height=c.CoordinateSystem.BasisY
    if shape=='round':
        height=DB.XYZ.BasisZ-direction*DB.XYZ.BasisZ.DotProduct(direction)
        if height.GetLength()<1e-6:height=DB.XYZ.BasisY
    height=height.Normalize()
    width=direction.CrossProduct(height).Normalize()
    inner_w=w+2*ins+2*ft(values['clearance']);inner_h=h+2*ins+2*ft(values['clearance'])
    return dict(start=line.GetEndPoint(0),end=line.GetEndPoint(1),direction=direction,x=width,z=height,shape=shape,
                inner_w=inner_w,inner_h=inner_h,w=inner_w+2*ft(values['thickness']),h=inner_h+2*ft(values['thickness']),line=line)


def extrusion(data,start,length,inner=False):
    w=data['inner_w'] if inner else data['w'];h=data['inner_h'] if inner else data['h']
    x,z=data['x'],data['z'];loop=DB.CurveLoop()
    if data['shape']=='round':
        loop.Append(DB.Arc.Create(start,w/2,0,math.pi,x,z))
        loop.Append(DB.Arc.Create(start,w/2,math.pi,2*math.pi,x,z))
    else:
        corners=[start+x*a*w/2+z*b*h/2 for a,b in [(-1,-1),(1,-1),(1,1),(-1,1)]]
        for i in range(4):loop.Append(DB.Line.CreateBound(corners[i],corners[(i+1)%4]))
    return DB.GeometryCreationUtilities.CreateExtrusionGeometry(List[DB.CurveLoop]([loop]),data['direction'],length)


def _vertices(solid):
    return [p for f in solid.Faces for p in f.Triangulate().Vertices]


def _bounds(solid):
    box=solid.GetBoundingBox()
    points=[box.Transform.OfPoint(DB.XYZ(x,y,z)) for x in [box.Min.X,box.Max.X] for y in [box.Min.Y,box.Max.Y] for z in [box.Min.Z,box.Max.Z]]
    return [(min(getattr(p,k) for p in points),max(getattr(p,k) for p in points)) for k in ['X','Y','Z']]


def _overlap(a,b):
    return all(min(x[1],y[1])-max(x[0],y[0])>1e-7 for x,y in zip(a,b))


def _solids(host,transform):
    solids=get_element_solids(host,DB.ViewDetailLevel.Fine)
    return [DB.SolidUtils.CreateTransformed(s,transform) for s in solids]


def pair(doc,element,host,link,values):
    data=source(element,values)
    transform=link.GetTotalTransform() if link else DB.Transform.Identity
    sweep=extrusion(data,data['start'],data['line'].Length)
    bounds=_bounds(sweep);ranges=[]
    box=host.get_BoundingBox(None)
    if box is None:return []
    points=[transform.OfPoint(box.Transform.OfPoint(DB.XYZ(x,y,z))) for x in [box.Min.X,box.Max.X] for y in [box.Min.Y,box.Max.Y] for z in [box.Min.Z,box.Max.Z]]
    host_bounds=[(min(getattr(p,k) for p in points),max(getattr(p,k) for p in points)) for k in ['X','Y','Z']]
    if not _overlap(bounds,host_bounds):return []
    solids=_solids(host,transform)
    if not solids:raise ValueError('Không đọc được Solid của kết cấu ID {}.'.format(host.Id.Value))
    opt=DB.SolidCurveIntersectionOptions()
    try:
        for solid in solids:
            if not _overlap(bounds,_bounds(solid)):continue
            crossing=solid.IntersectWithCurve(data['line'],opt)
            try:
                if crossing.SegmentCount==0:continue
            finally:crossing.Dispose()
            overlap=DB.BooleanOperationsUtils.ExecuteBooleanOperation(solid,sweep,DB.BooleanOperationsType.Intersect)
            if overlap.Volume<1e-8:continue
            for piece in DB.SolidUtils.SplitVolumes(overlap):
                distances=[(p-data['start']).DotProduct(data['direction']) for p in _vertices(piece)]
                if distances:ranges.append((min(distances),max(distances)))
    finally:opt.Dispose()
    merged=[]
    for lo,hi in sorted(ranges):
        if merged and lo<=merged[-1][1]+ft(1):merged[-1]=(merged[-1][0],max(hi,merged[-1][1]))
        else:merged.append((lo,hi))
    jobs=[]
    for lo,hi in merged:
        if lo<ft(1) or hi>data['line'].Length-ft(1):
            raise ValueError('ID {} chỉ đi vào một phần kết cấu {}; cần tuyến xuyên hết để tính chiều dài.'.format(element.Id.Value,host.Id.Value))
        center=data['start']+data['direction']*((lo+hi)/2)
        length=hi-lo+2*ft(values['protrusion'])
        signature=[round(v,8) for p in [data['start'],data['end'],data['z'],center] for v in [p.X,p.Y,p.Z]]+[round(v,8) for v in [data['w'],data['h'],length]]
        jobs.append(dict(source=element.UniqueId,host=host.UniqueId,link=link.UniqueId if link else None,
                         center=center,length=length,data=data,signature=signature,values=values))
    return jobs


def prepare(doc,elements,values,link=None,cut=False):
    if not elements:raise ValueError('Chọn ít nhất một tuyến.')
    if cut and link is not None:raise ValueError('Không cắt kết cấu trong Revit Link. Chọn Đặt sleeve để phối hợp với model Link.')
    model=link.GetLinkDocument() if link else doc
    if model is None:raise ValueError('Link chưa nạp.')
    existing=set((r['source'],r['host'],r['link']) for e,r in managed(doc))
    hosts=list(DB.FilteredElementCollector(model).WherePasses(DB.ElementMulticategoryFilter(List[DB.BuiltInCategory](CATEGORIES))).WhereElementIsNotElementType())
    jobs=[];duplicates=0
    if len(elements)*len(hosts)>50000:raise ValueError('Vùng kiểm tra quá lớn; chọn ít tuyến hơn (tối đa 50.000 cặp).')
    for e in elements:
        source(e,values)
        for host in hosts:
            key=(e.UniqueId,host.UniqueId,link.UniqueId if link else None)
            if key in existing:
                duplicates+=1;continue
            jobs.extend(pair(doc,e,host,link,values))
    if len(jobs)>500:raise ValueError('Tối đa 500 sleeve mỗi lượt; thu hẹp vùng chọn.')
    return jobs,duplicates


def _set(element,name,value):
    p=element.LookupParameter(name)
    if p is None or p.IsReadOnly or p.StorageType!=DB.StorageType.Double or not p.Definition.GetDataType().Equals(DB.SpecTypeId.Length):
        raise ValueError('Family không đúng hợp đồng tham số Length: {}.'.format(name))
    p.Set(value)


def _symbol(doc,shape,thickness):
    name=FAMILIES[shape]
    symbols=[s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol) if s.Family.Name==name]
    if not symbols:
        if not doc.LoadFamily(os.path.join(ASSETS,name+'.rfa')):raise ValueError('Không nạp được Family sleeve.')
        symbols=[s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol) if s.Family.Name==name]
    s=sorted(symbols,key=lambda s:s.Id.Value)[0]
    if s.Family.FamilyPlacementType!=DB.FamilyPlacementType.WorkPlaneBased:
        raise ValueError('Family sleeve trong project không phải bản WorkPlaneBased; nạp lại Family từ thư viện Pykhang trước khi chạy.')
    if shape=='round':
        match=next((s for s in symbols if abs(s.LookupParameter('Thickness').AsDouble()-thickness)<1e-9),None)
        if match:s=match
        else:
            used=set(DB.Element.Name.GetValue(s) for s in symbols)
            name='PK {:.3f} mm'.format(mm(thickness))
            while name in used:name+='+'
            s=s.Duplicate(name);_set(s,'Thickness',thickness)
    if not s.IsActive:s.Activate();doc.Regenerate()
    return s


def execute(doc,jobs,cut=False):
    if not jobs:raise ValueError('Không có giao cắt mới để tạo sleeve.')
    owned=set((r['source'],r['host'],r['link']) for e,r in managed(doc))
    for job in jobs:
        if (job['source'],job['host'],job['link']) in owned:raise ValueError('Đã có sleeve cho tuyến/kết cấu; không tạo trùng.')
        link=doc.GetElement(job['link']) if job['link'] else None
        if job['link'] and link is None:raise ValueError('Link không còn tồn tại.')
        if cut and link is not None:raise ValueError('Không được cắt Link.')
        model=link.GetLinkDocument() if link else doc
        host=model.GetElement(job['host']);element=doc.GetElement(job['source'])
        if host is None or element is None:raise ValueError('Tuyến hoặc kết cấu đã bị xóa sau xem trước.')
        current=pair(doc,element,host,link,job['values'])
        if job['signature'] not in [j['signature'] for j in current]:raise ValueError('Hình học đã đổi sau xem trước; tính lại phương án.')
        if cut and not DB.InstanceVoidCutUtils.CanBeCutWithVoid(host):raise ValueError('Kết cấu không cho phép cắt bằng void.')
    created=[]
    def apply():
        for job in jobs:
            data=job['data'];symbol=_symbol(doc,data['shape'],ft(job['values']['thickness']))
            view=next((v for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewPlan) if not v.IsTemplate),None)
            if view is None:raise ValueError('Cần một View Plan để tạo mặt phẳng sleeve.')
            plane=doc.Create.NewReferencePlane(job['center']-data['x'],job['center']+data['x'],data['direction'],view)
            doc.Regenerate()
            e=doc.Create.NewFamilyInstance(plane.GetReference(),job['center'],data['x'],symbol)
            plane.Name='PK Sleeve {}'.format(e.Id.Value)
            _set(e,'Sleeve Length',job['length'])
            if data['shape']=='round':_set(e,'Diameter',data['w'])
            else:
                _set(e,'Sleeve Width',data['w']);_set(e,'Sleeve Height',data['h']);_set(e,'Thickness',ft(job['values']['thickness']))
            doc.Regenerate()
            if cut:DB.InstanceVoidCutUtils.AddInstanceVoidCut(doc,doc.GetElement(job['host']),e)
            _write(e,job,cut,plane);created.append(e.Id)
        return created
    def verify(ids):
        for eid,job in zip(ids,jobs):
            e=doc.GetElement(eid);data=job['data'];solids=get_element_solids(e,DB.ViewDetailLevel.Fine)
            points=[p for s in solids for p in _vertices(s)]
            if not points:raise ValueError('Sleeve không có hình học sau Commit.')
            for axis,dimension in [(data['direction'],job['length']),(data['x'],data['w']),(data['z'],data['h'])]:
                coords=[(p-job['center']).DotProduct(axis) for p in points]
                if abs(max(coords)-min(coords)-dimension)>ft(.5) or abs(max(coords)+min(coords))>ft(.5):
                    raise ValueError('Kích thước/vị trí sleeve sau Commit không đạt: span {:.3f}/{:.3f} mm, lệch tâm {:.3f} mm.'.format(mm(max(coords)-min(coords)),mm(dimension),mm((max(coords)+min(coords))/2)))
            if cut:
                host=doc.GetElement(job['host'])
                if not DB.InstanceVoidCutUtils.InstanceVoidCutExists(host,e):raise ValueError('Quan hệ cắt chưa được tạo.')
                check=extrusion(data,job['center']-data['direction']*job['length']/2,job['length'],True)
                for solid in get_element_solids(host,DB.ViewDetailLevel.Fine):
                    hit=DB.BooleanOperationsUtils.ExecuteBooleanOperation(solid,check,DB.BooleanOperationsType.Intersect)
                    if hit.Volume>1e-7:raise ValueError('Lỗ chưa xuyên hết kết cấu sau Commit.')
    return atomic(doc,'Sleeve và lỗ mở',apply,verify)
