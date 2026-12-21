"""Offline STEP feature analysis and compensated STL export. Coordinates are mm.

The UI never supplies cutters. On apply, feature IDs and the original diameter
for an absolute target are resolved afresh from the original part.
"""
from __future__ import annotations
import hashlib
import math
import os
from pathlib import Path
import re
import tempfile
from collections import defaultdict
from threading import RLock

import numpy as np
import trimesh

_LOCK = RLock()  # OCCT STEP import changes process-wide transfer settings.
_TOL = 0.0001
_PI = math.pi
GEO_VERSION = '0.5.0'


def _vec(v):
    return np.array(v.toTuple() if hasattr(v, 'toTuple') else v.Coord(), dtype=float)


def _direction(v):
    u = v / np.linalg.norm(v)
    # Resolve nearly equal components consistently for 45-degree features.
    idx = np.flatnonzero(np.abs(u) >= np.max(np.abs(u))-1.e-8)[0]
    return -u if u[idx] < 0 else u


def _frame(n, tangent=None):
    """Two orthonormal directions in the section plane, with stable signs."""
    i = int(np.flatnonzero(np.abs(n) >= np.max(np.abs(n))-1.e-8)[0])
    e = np.eye(3)[1 if i == 0 else 0]
    x = _direction(e - n * (n @ e))
    if tangent is not None:
        a = _direction(tangent)
        b = _direction(np.cross(n, a))
        # A 45° slot can be drawn with a different first edge at either rim.
        # Keep the basis deterministic so width/height never swap at a tie.
        x = max((a,b),key=lambda t:(round(abs(float(x@t)),8),*np.round(t,8)))
    return x, np.cross(n, x)


def _arr(x):
    return np.round(np.asarray(x, dtype=float), 7).tolist()


def _bbox(obj):
    b = obj.BoundingBox()
    return np.array([[b.xmin, b.ymin, b.zmin], [b.xmax, b.ymax, b.zmax]])


def _radial(p, n):
    return p - n * (n @ p)


def _rounded_area(w, h, r):
    return w * h - (4 - _PI) * r * r


def _outline(wire, axis, cq):
    """Extract a round or rounded rectangular inner wire in any plane."""
    lines, circles = [], []
    for e in wire.Edges():
        if e.geomType() == 'LINE':
            lines.append(np.array([_vec(e.startPoint()), _vec(e.endPoint())]))
        elif e.geomType() == 'CIRCLE':
            circles.append((_vec(e.arcCenter()), float(e.radius())))
        else:
            return
    if circles:
        r = circles[0][1]
        if any(abs(radius-r) > _TOL for _, radius in circles):
            return
    else:
        r = 0.0
    if not lines:
        if circles and all(np.linalg.norm(p-circles[0][0]) < _TOL for p, _ in circles):
            if abs(wire.Length() - 2*_PI*r) < _TOL:
                return dict(pt=circles[0][0], d=2*r)
        return
    if len(lines) < 2:
        return
    tangent = max((q-p for p, q in lines), key=np.linalg.norm)
    if np.linalg.norm(tangent) < _TOL:
        return
    x, y = _frame(axis, tangent)
    if any(min(abs((b-a)@x), abs((b-a)@y)) > _TOL for a,b in lines):
        return
    pts = np.array([p for p, _ in circles]) if circles else np.vstack(lines)
    local = pts @ np.stack([x, y]).T
    sizes = np.ptp(local, axis=0) + 2*r
    w, h = map(float, sizes)
    if min(w, h) <= _TOL:
        return
    if abs(wire.Length() - (2*(w+h) + (2*_PI-8)*r)) > _TOL:
        return
    if abs(cq.Face.makeFromWires(wire).Area() - _rounded_area(w,h,r)) > _TOL:
        return
    cx, cy = (local.max(axis=0) + local.min(axis=0))/2
    return dict(pt=x*cx + y*cy + axis*(pts[0]@axis), w=w, h=h, r=r, dirX=x, dirY=y)


def _wall(loop):
    # Conservative rim clearance on the end plane, not the global wall minimum.
    if 'wall' in loop:
        return loop['wall']
    edge = loop['wire']
    d = edge.distance(loop['outer'])
    # The old shortcut ignored adjacent holes altogether on dense plates.
    # Discard a rim only if its bounding box proves it cannot be closer.
    boxes=loop.get('boxes')
    if boxes is not None:
        lo,hi=boxes[loop['idx']]
        gap=np.maximum(0.,np.maximum(lo-boxes[:,1],boxes[:,0]-hi))
        lower=np.linalg.norm(gap,axis=1)
        candidates=np.argsort(lower)
    else:
        candidates=range(len(loop['siblings']))
    for i in candidates:
        if boxes is not None and lower[i]>d+_TOL:
            break
        if i!=loop['idx']:
            d=min(d,edge.distance(loop['siblings'][i]))
    loop['wall'] = float(d)
    return loop['wall']


def _round_ends(bore, edges, toroids, planes):
    """Extend a bore to its actual end planes only for complete 90° blends.

    Match by shared edges, including split SolidWorks faces. A tangent arc on
    part of the circumference or a rounded countersink is not a round opening.
    """
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    p,n,h,r=bore['p'],bore['axis'],bore['depth'],bore['d']/2
    ends=defaultdict(set)
    for edge in edges:
        if edge not in toroids or edge.geomType()!='CIRCLE':
            continue
        point=_vec(edge.arcCenter())
        side=1 if (point-p)@n>0 else -1
        if np.linalg.norm(point-(p+n*(side*h/2)))<_TOL:
            ends[side].add(toroids[edge])
    blends=[]
    for side,faces in sorted(ends.items()):
        tangent=p+n*(side*h/2)
        area=length=0.
        profile=None
        for face in faces:
            s=BRepAdaptor_Surface(face.wrapped)
            t=s.Torus()
            major,minor=t.MajorRadius(),t.MinorRadius()
            kind='rim' if major>r else 'base'
            sign=1 if kind=='rim' else -1
            if (minor<_TOL or major<_TOL or abs(major-r-sign*minor)>_TOL
                    or abs(_vec(t.Axis().Direction())@n)<.999999999
                    or np.linalg.norm(_vec(t.Location())-tangent)>_TOL
                    or abs(s.LastVParameter()-s.FirstVParameter()-_PI/2)>1.e-6
                    or (profile and (profile[0]!=kind or abs(profile[1]-minor)>1.e-6))):
                break
            profile=(kind,minor)
            end=tangent+n*(side*minor)
            for e in face.Edges():
                if (e in planes and planes[e]@n*side*sign>.999999999
                        and e.geomType()=='CIRCLE' and abs(e.radius()-major)<_TOL
                        and np.linalg.norm(_vec(e.arcCenter())-end)<_TOL):
                    length+=e.Length()
            area+=face.Area()
        else:
            # Surface of revolution, integral of 2π(R ± r cos t) r dt.
            expected=2*_PI*minor*(major*_PI/2-sign*minor)
            if (abs(length-2*_PI*major)<_TOL and
                    math.isclose(area,expected,rel_tol=1.e-6,abs_tol=1.e-9)):
                blends.append(dict(side=side,r=minor,kind=kind))
                bore['depth']+=minor
                bore['p']=bore['p']+n*(side*minor/2)
                continue
        bore['partial']=True
    bore['fillets']=blends


def _end_offset(bore, side):
    for f in bore.get('fillets',[]):
        if f['side']==side:
            return f['r'] if f['kind']=='rim' else -f['r']
    return 0.


def _loops_and_cylinders(solid, cq):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    walls = []
    adjacent = defaultdict(list)
    loops = []
    # A wholly enclosed void can have multiple shoulders and "openings" into
    # itself. Neither its bores nor its windows are accessible from outside.
    planes={}
    faces=solid.outerShell().Faces()
    toroids={e:f for f in faces if f.geomType()=='TORUS' for e in f.Edges()}
    for f in faces:
        geo = f.geomType()
        if geo == 'PLANE':
            if toroids:
                for e in f.Edges():
                    if e in toroids:
                        planes[e]=_vec(f.normalAt())
            inner = f.innerWires()
            if not inner:
                continue
            norm = _vec(f.normalAt())
            axis = _direction(norm)
            outer = f.outerWire()
            boxes=np.array([_bbox(w) for w in inner]) if len(inner)>30 else None
            for i, wire in enumerate(inner):
                try:
                    info = _outline(wire, axis, cq)
                except Exception:
                    # An unsupported spline/degenerate wire must not suppress
                    # every unrelated, valid bore on this part.
                    info = None
                if info is not None:
                    info.update(axis=axis, sign=1 if norm@axis > 0 else -1,
                                wire=wire, outer=outer, siblings=inner, idx=i, boxes=boxes)
                    loops.append(info)
        if geo != 'CYLINDER':
            continue
        # SolidWorks can split a cylindrical wall into half faces, axial
        # strips or both. Use shared topology rather than rounded centres.
        s = BRepAdaptor_Surface(f.wrapped)
        c = s.Cylinder()
        r = c.Radius()
        loc, a = _vec(c.Location()), _vec(c.Axis().Direction())
        v0, v1 = s.FirstVParameter(), s.LastVParameter()
        h = v1-v0
        if h < _TOL or r < _TOL:
            continue
        point = _vec(s.Value((s.FirstUParameter()+s.LastUParameter())/2, (v0+v1)/2))
        if _vec(f.normalAt()) @ (point-loc) >= 0:
            continue  # External boss or post
        n = _direction(a)
        p = loc + a*((v0+v1)/2)
        idx=len(walls)
        edges=f.Edges()
        walls.append((p,n,r,h,f.Area(),edges))
        for edge in edges:
            adjacent[edge].append(idx)
    joined=[]
    used=set()
    for idx,(pt,n,r,_,_,_) in enumerate(walls):
        if idx in used:
            continue
        pending=[idx]
        boundary=set()
        lo,hi,area=math.inf,-math.inf,0.
        while pending:
            i=pending.pop()
            if i in used:
                continue
            center,axis,radius,h,size,edges=walls[i]
            if (abs(radius-r)>1.e-6 or np.linalg.norm(axis-n)>1.e-7 or
                    np.linalg.norm(_radial(center-pt,n))>1.e-5):
                continue
            used.add(i)
            z=float((center-pt)@n)
            lo=min(lo,z-h/2)
            hi=max(hi,z+h/2)
            area+=size
            if toroids:
                boundary.update(edges)
            for edge in edges:
                pending.extend(neighbor for neighbor in adjacent[edge] if neighbor not in used)
        h=hi-lo
        if h>_TOL and math.isclose(area,_PI*2*r*h,rel_tol=1.e-6,abs_tol=1.e-9):
            bore=dict(p=pt+n*((hi+lo)/2),axis=n,depth=h,d=2*r)
            if boundary:
                _round_ends(bore,boundary,toroids,planes)
            joined.append(bore)
    return loops,joined


def _classify(shape, path, cq, label=''):
    """Accept bores with planar openings, shoulders and flat blind bottoms."""
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON
    classifier = BRepClass3d_SolidClassifier(shape.wrapped)

    def inside(pt):
        classifier.Perform(gp_Pnt(*pt), 1.e-6)
        return classifier.State() in (TopAbs_IN, TopAbs_ON)

    loops, cylinders = _loops_and_cylinders(shape,cq)
    rings = [x for x in loops if 'd' in x]
    shaped = [x for x in loops if 'd' not in x]
    warnings, records = [], []
    # Converted SolidWorks geometry is stored under a generated file name.
    # Use its source part label, which carries the manufacturing intent.
    stem = (label or path.stem).lower()
    pilot = re.search(r'预孔|热熔|热压|嵌件|pilot|insert|heat.?set',stem)
    post = re.search(r'植入态|植入后|已植入|装配态|inserted',stem)
    fit = re.search(r'轴承|过盈|螺纹|内牙|攻丝|攻牙|压配|铰孔|销孔|定位销|bearing|press.?fit|interference|tap(?:ped)?(?![a-z])|thread|reamed|dowel',stem)
    compensated = re.search(r'已扩孔|已补偿|扩孔版|holeplus|hole.?compensated|oversize',stem)
    if post:
        warnings.append('文件名含装配或已植入状态。请寻找打印预孔版，核对后再扩孔。')
    if compensated:
        warnings.append('该文件可能已经补偿，建议确认原孔径，避免重复放大。')
    unmatched=0
    for i,c in enumerate(cylinders):
        p,n,d,h = (c[k] for k in ('p','axis','d','depth'))
        ends = [p-n*h/2, p+n*h/2]
        openings = []
        links = []
        blocked = []
        for j,pt in enumerate(ends):
            end_d=d+2*_end_offset(c,2*j-1)
            opening = next((loop for loop in rings if
                            abs(loop['d']-end_d)<_TOL and loop['sign']==2*j-1
                            and np.linalg.norm(loop['pt']-pt)<_TOL and
                            abs(loop['axis'] @ n) > .999999),None)
            peers = [k for k,v in enumerate(cylinders) if k!=i and
                     v['axis']@n>.999999999 and
                     np.linalg.norm(v['p']+(1-2*j)*v['axis']*v['depth']/2-pt)<_TOL]
            openings.append(opening)
            links.append(peers[0] if len(peers)==1 else None)
            blocked.append(inside(pt+n*(2*j-1)*min(.002,h*.1)))
        c.update(links=links,rims=openings,blocked=blocked)
    for i,c in enumerate(cylinders):
        p,n,d,h = (c[k] for k in ('p','axis','d','depth'))
        links,openings,blocked=c['links'],c['rims'],c['blocked']
        if all(blocked) or inside(p):
            continue
        connected=[cylinders[k] for k in links if k is not None]
        external=[o for o in openings if o]
        valid=all(o or l is not None or b for o,l,b in zip(openings,links,blocked))
        # Identify the two observable ends of this *segment*. A shoulder can
        # expose the small bore through the large bore, but not vice versa.
        group={i}
        visible=[]
        blind=False
        for j in (0,1):
            k=i
            clear=True
            while cylinders[k]['links'][j] is not None:
                peer=cylinders[k]['links'][j]
                if peer in group or cylinders[peer]['links'][1-j]!=k:
                    valid=clear=False
                    break
                clear &= cylinders[peer]['d'] >= d-_TOL
                group.add(peer)
                k=peer
            end=cylinders[k]
            if end['blocked'][j]:
                blind=True
            elif end['rims'][j] is None:
                valid=False
            elif clear:
                visible.append(2*j-1)
        if not visible or any(cylinders[k].get('partial') for k in group):
            valid=False
        # A shoulder's narrow side has an inner circular boundary but no
        # exterior opening at the same plane; neither side changes depth.
        if any(l['d'] < d-_TOL for l in connected):
            kind,guess,note='counterbore',.4,'同心沉孔，直径补偿，台阶深度保持不变。'
        elif blind:
            if pilot and not post:
                kind,guess,note='insert',.3,'疑似热熔预孔，请按嵌件规格核实过盈和深度，再决定是否扩孔。'
            else:
                kind,guess,note='blind',0.,'盲孔用途未确认。请核对螺纹、热熔嵌件或定位销配合。'
        else:
            kind,guess,note='through',.4,'圆形通孔。请排除螺纹、轴承座和过盈配合。'
        if not valid:
            kind,guess,note='special',0.,'非平底、锥面或复杂孔口，建议回原图核对。'
            unmatched+=1
        elif blind and kind=='counterbore':
            guess=0.
            note='盲孔的台阶沉孔，请核对底孔深度、配合与紧固件尺寸。'
        # A shoulder ring moves when the neighbouring segment is enlarged.
        # Keep its original width for suggestions only. _check_bores validates
        # both final diameters together before cutting.
        wall = min((_wall(o) for j,o in enumerate(openings) if o and links[j] is None), default=None)
        suggested_wall = min((_wall(o) for o in external), default=None)
        if guess and (fit or d>10 or d<1.5):
            guess=0.
            note='可能为精密配合或特殊尺寸，请先核对用途和公差。'
        records.append(dict(kind=kind,p=p,axis=n,d=d,depth=h,suggest=guess,note=note,wall=wall,editable=valid,
                            _suggested_wall=suggested_wall,_group=('bore', min(group)),openings=[2*j-1 for j,o in enumerate(openings) if o],
                            throughEnds=visible))
        if c.get('fillets'):
            records[-1].update(fillets=c['fillets'],keepFillet=True)
            records[-1]['_sharp_wall']=min((_wall(o)+_end_offset(c,2*j-1)
                                           for j,o in enumerate(openings) if o and links[j] is None),default=None)
    # A through slot/window must have two matching planar inner loops.
    # Rectangular bases of posts on one face are not holes.
    for a in shaped:
        if a['sign'] != -1:
            continue
        n=a['axis']
        candidates=[]
        for b in shaped:
            if b['sign'] != 1 or abs(b['axis']@n)<.999999:
                continue
            diff=b['pt']-a['pt']
            h=float(diff@n)
            if h<_TOL or np.linalg.norm(_radial(diff,n))>_TOL:
                continue
            if not all(abs(a[k]-b[k])<_TOL for k in ('w','h','r')):
                continue
            if abs(a['dirX'] @ b['dirX'])<.999999:
                continue
            candidates.append((h,b))
        if not candidates:
            continue
        h,b=min(candidates,key=lambda v:v[0])
        if any(inside(a['pt']+n*h*f) for f in (.01,.25,.5,.75,.99)):
            continue
        w,l,r=a['w'],a['h'],a['r']
        kind='slot' if max(w,l)/min(w,l)>=2 else 'window'
        records.append(dict(kind=kind,p=(a['pt']+b['pt'])/2,axis=n,depth=h,
                            w=w,h=l,r=r,dirX=a['dirX'],dirY=a['dirY'],
                            _group=('slot',len(records)),openings=[-1,1],throughEnds=[-1,1],
                            wall=min(_wall(a),_wall(b)),suggest=.4,editable=True,
                            note='长和宽均按总增量放大，位置不变。请核对窗口周围的净边距。'))
    if unmatched:
        warnings.append('有圆柱面与复杂入口相接，未纳入自动扩孔，请手动复核。')
    for rec in records:
        if post or compensated or fit:
            rec['suggest']=0.
        suggested_wall=rec.pop('_suggested_wall',rec['wall'])
        if suggested_wall is not None and suggested_wall-rec['suggest']/2 < 1.0:
            rec['suggest']=0.
            rec['note']='孔口余边较薄，请先核对壁厚。'+rec['note']
        if abs(rec['axis'][2]) < .999:
            rec['note']+=' 斜孔或横孔需检查打印方向和支撑。'
    records.sort(key=lambda x: tuple(np.round([*x['p'][::-1],x.get('d',0.),*x['axis'],x['depth'],
                                                x.get('w',0.),x.get('h',0.)],5)))
    groups={}
    for rec in records:
        rec['group']=groups.setdefault(rec.pop('_group'),f'P{len(groups)+1:03d}')
    if not records:
        warnings.append('未检测到可确认的规则孔。请检查异形孔、锥孔及开放式卡口。')
    return records,warnings


def _bore_profile(rec, delta, keep, cq):
    """Revolve the true meridian, including independently sized transitions."""
    p,n=rec['p'],rec['axis']
    h,r=rec['depth']/2,(rec['d']+delta)/2
    x,_=_frame(n)
    a,b=(_end_offset(rec,s) if keep else 0. for s in (-1,1))
    if not a and not b:
        return cq.Solid.makeCylinder(r,2*h,cq.Vector(*(p-n*h)),cq.Vector(*n))
    plane=cq.Plane(origin=cq.Vector(*p),xDir=cq.Vector(*x),normal=cq.Vector(*np.cross(x,n)))
    k=1.-math.sqrt(.5)
    wp=cq.Workplane(plane).moveTo(0,-h).lineTo(r+a,-h)
    if a:
        wp=wp.threePointArc((r+a*k,-h+abs(a)*k),(r,-h+abs(a)))
    wp=wp.lineTo(r,h-abs(b))
    if b:
        wp=wp.threePointArc((r+b*k,h-abs(b)*k),(r+b,h))
    return wp.lineTo(0,h).close().revolve(360,(0,0),(0,1)).val()


def _tool(rec, delta, cq):
    n,h=rec['axis'],rec['depth']
    p=rec['p']-n*h/2
    if 'd' in rec:
        r=rec['d']/2
        return (cq.Solid.makeCylinder(r+delta/2,h,cq.Vector(*p),cq.Vector(*n)),
                _PI*((r+delta/2)**2-r*r)*h)
    x=rec['dirX']
    w,l,r=rec['w'],rec['h'],rec['r']
    wp=cq.Workplane(cq.Plane(origin=cq.Vector(*p), xDir=cq.Vector(*x), normal=cq.Vector(*n)))
    rr=r+delta/2 if r>0 else 0.
    if abs(min(w,l)-2*r)<1e-5:
        wp=wp.slot2D(max(w,l)+delta,min(w,l)+delta,angle=0 if w>l else 90).extrude(h)
    else:
        wp=wp.box(w+delta,l+delta,h,centered=(True,True,False))
        if rr:
            wp=wp.edges(cq.selectors.ParallelDirSelector(cq.Vector(*n))).fillet(rr)
    return wp.val(), (_rounded_area(w+delta,l+delta,rr)-_rounded_area(w,l,r))*h


def hole_delta(rec, delta=0., target=None):
    """Resolve preset offsets and absolute round-bore diameters against an original record."""
    num=rec['id'].split('-')[0]
    if target is not None:
        if not rec.get('editable') or 'd' not in rec:
            raise ValueError(f'{num} 仅可对可编辑的圆孔段指定孔径。')
        d=round(float(rec['d']),6)
        try:
            number=float(target) if type(target) in (int,float) else math.nan
        except OverflowError:
            number=math.inf
        if not math.isfinite(number) or number<=d or round(number,6)!=target:
            raise ValueError(f'{num} 目标孔径须大于原孔径 {d:g} mm，最多 6 位小数。')
        value=round(number-d,6)
    else:
        try:
            value=float(delta or 0)
        except (ValueError,TypeError,OverflowError):
            value=-1.
        if value not in (0.,.3,.4,.5):
            raise ValueError(f'{num} 请选择标准孔补偿，或手动输入目标孔径。')
    if value and not rec.get('editable'):
        raise ValueError(f'{num} 是复杂孔，暂不支持自动扩孔。')
    return value


def _changes(holes,records):
    original={r['id']:r for r in records}
    updates={}
    for hole in holes:
        key=str(hole['id'])
        if key in updates:
            raise ValueError('检测到重复孔号，需重新分析。')
        if key not in original:
            raise ValueError('孔号与当前模型不匹配，请重新分析原始零件。')
        rec=original[key]
        target=hole.get('target')
        updates[key]=hole_delta(rec,hole.get('delta'),target)
        if rec.get('fillets') and updates[key]:
            keep=hole.get('keepFillet',True)
            if not isinstance(keep,bool):
                raise ValueError('请选择是否保留圆角。')
            rec['keepFillet']=keep
            if not keep:
                rec['wall']=rec['_sharp_wall']
        if target is not None:
            rec['target']=target
    return updates


def _check_bores(records, updates, warnings):
    """A valid cut volume alone cannot detect a reversed or missing shoulder."""
    bores=[r for r in records if 'd' in r]
    for i,a in enumerate(bores):
        da=updates.get(a['id'],0.)
        if not da:
            continue
        for j,b in enumerate(bores):
            db=updates.get(b['id'],0.)
            if i==j or (j<i and db) or a['axis']@b['axis']<.999999999:
                continue
            diff=b['p']-a['p']
            overlap=(a['depth']+b['depth'])/2-abs(diff@a['axis'])
            if overlap < -_TOL:
                continue
            d1,d2=a['d']+da,b['d']+db
            ids=a['id'].split('-')[0]+'、'+b['id'].split('-')[0]
            if a['group']==b['group']:
                if abs(d1-d2)<=_TOL or (d1-d2)*(a['d']-b['d'])<=0:
                    raise ValueError(f'{ids} 扩孔会消除或反转同轴台阶，请保留内外径差。')
                side=1 if diff@a['axis']>0 else -1
                edge1=d1/2+(_end_offset(a,side) if a.get('keepFillet',True) else 0.)
                edge2=d2/2+(_end_offset(b,-side) if b.get('keepFillet',True) else 0.)
                if (edge1-edge2)*(1 if d1>d2 else -1)<=_TOL:
                    raise ValueError(f'{ids} 圆角将占满同轴台阶，请减小孔径或去除圆角。')
                if abs(edge1-edge2)<1.:
                    warnings.append(f'{ids} 扩孔后台阶余宽约 {abs(edge1-edge2):.3f} mm，请核对配合。')
                continue
            # At a common end plane the two mouths may meet before the
            # cylindrical walls do. Count both retained lip radii.
            extra=0.
            if a.get('fillets') or b.get('fillets'):
                for side in (-1,1):
                    if abs(diff@a['axis']+side*(b['depth']-a['depth'])/2)<_TOL:
                        extra=max(extra,sum(max(0.,_end_offset(rec,side)) for rec in (a,b)
                                            if rec.get('keepFillet',True)))
            gap=np.linalg.norm(_radial(diff,a['axis']))-(d1+d2)/2-extra
            if gap<=_TOL:
                raise ValueError(f'{ids} 扩孔后相邻孔会交叠或相切，请减小孔径。')
            if gap<1.:
                warnings.append(f'{ids} 扩孔后孔间余边约 {gap:.3f} mm，请核对强度。')


def _cut(solid, records, updates, cq, warnings):
    shape=solid
    _check_bores(records,updates,warnings)
    diagonal=np.linalg.norm(np.diff(_bbox(solid),axis=0))
    # Enlarge the wider step first, so a later bore may occupy part of the
    # old shoulder without touching the new one.
    for rec in sorted(records,key=lambda r:-r.get('d',0.)):
        value=updates.get(rec['id'],0.)
        if not value:
            continue
        num=rec['id'].split('-')[0]
        if rec.get('d',0.)+value>diagonal:
            raise ValueError(f'{num} 目标孔径超过零件尺寸，请减小孔径。')
        wall=rec['wall']
        if wall is not None:
            if wall<=value/2+1e-4:
                raise ValueError(f'{num} 扩孔会切穿孔口边缘，请减小补偿。')
            if wall-value/2 < 1.0:
                warnings.append(f'{num} 孔口余边不足 1 mm，建议核对强度。')
        try:
            if rec.get('fillets'):
                original=_bore_profile(rec,0.,True,cq)
                tool=_bore_profile(rec,value,rec['keepFillet'],cq)
                volume=tool.Volume()-original.Volume()
                # A sharp replacement can be narrower than the original lip.
                # Refill just this bore segment before recutting in that case.
                refill=not rec['keepFillet'] and any(f['kind']=='rim' and f['r']>value/2 for f in rec['fillets'])
                base=shape.fuse(original).clean() if refill else shape
                if refill and abs(base.Volume()-shape.Volume()-original.Volume())>max(.0001,original.Volume()*1.e-5):
                    raise ValueError(f'{num} 原孔圆角与周边结构冲突，无法安全去除。')
                after=base.cut(tool)
            else:
                tool,volume=_tool(rec,value,cq)
                after=shape.cut(tool)
            actual=shape.Volume()-after.Volume()
            if ((actual<=0 and rec.get('keepFillet',True)) or
                    abs(volume-actual)>max(.0001,abs(volume)*1.e-5) or len(after.Solids())!=1):
                raise ValueError(f'{num} 扩孔可能交叠、切穿或破坏台阶。请减小补偿或保留原孔。')
            shape=after
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f'{num} 的扩孔几何运算失败，请保留原孔。') from exc
    shape=shape.clean()
    if (not shape.isValid() or len(shape.Solids())!=1 or
        not np.allclose(_bbox(solid),_bbox(shape),rtol=0.,atol=1.e-4)):
        raise ValueError('补偿后模型外形或封闭性发生异常。请检查补偿值。')
    return shape


def _public(rec,mid,delta):
    out={}
    for k,v in rec.items():
        if k.startswith('_'):
            continue
        if k=='p':
            out['center']=_arr(v-mid)
        elif isinstance(v,np.ndarray):
            out[k]=_arr(v)
        elif isinstance(v,(float,np.floating)):
            out[k]=round(float(v),6)
        elif isinstance(v,np.bool_):
            out[k]=bool(v)
        elif k=='fillets':
            out[k]=[dict(f,r=round(f['r'],6)) for f in v]
        else:
            out[k]=v
    out['delta']=delta
    if delta:
        for key in ('w','h','d'):
            if key in out:
                out[key]=round(out[key]+delta,6)
        if out.get('r'):
            out['r']=round(out['r']+delta/2,6)
        if out['wall'] is not None:
            out['wall']=round(out['wall']-delta/2,6)
        out['suggest']=0.
    return out


def _validated_mesh(file, *, generated=False):
    try:
        m=trimesh.load_mesh(str(file),file_type='stl')
    except Exception as exc:
        raise ValueError('读取 STL 失败，请检查文件。') from exc
    if generated and not m.is_empty and not m.is_volume and np.isfinite(m.vertices).all():
        # Only on our temporary STEP tessellation. A pole can produce faces
        # whose corners use the same vertex. They cover no area but add edges.
        a,b,c=m.faces.T
        keep=(a!=b)&(a!=c)&(b!=c)
        if not keep.all() and keep.any():
            bounds=m.bounds.copy()
            m.update_faces(keep)
            m.remove_unreferenced_vertices()
            if m.is_volume and np.array_equal(m.bounds,bounds):
                m.export(str(file),file_type='stl')
                return _validated_mesh(file)
    if m.is_empty or not np.isfinite(m.vertices).all() or not m.is_volume:
        raise ValueError('网格未封闭、法向异常或无有效体积，需先修复模型。')
    return m


def _print_mesh(shape, target):
    # Keep the same boundary sampling and linear tolerance. A tight interior
    # normal angle on trimmed splines massively over-refines helical teeth.
    if any(f.geomType() in ('BSPLINE', 'BEZIER') for f in shape.Faces()):
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from OCP.IMeshTools import IMeshTools_Parameters
        from OCP.StlAPI import StlAPI_Writer
        params=IMeshTools_Parameters()
        params.InParallel=True
        params.Relative=False
        params.Deflection=params.DeflectionInterior=.006
        params.Angle=.055
        params.AngleInterior=.36
        params.ControlSurfaceDeflection=True
        mesher=BRepMesh_IncrementalMesh(shape.wrapped,params)
        writer=StlAPI_Writer()
        writer.ASCIIMode=False
        if not mesher.IsDone() or not writer.Write(shape.wrapped,str(target)):
            raise ValueError('曲面划分失败，请检查 STEP 实体。')
    else:
        shape.exportStl(str(target),tolerance=.006,angularTolerance=.055,relative=False)
    return _validated_mesh(target,generated=True)


def _run(source,out,holes,*,label='',progress=None,inspect_mesh=None,cutouts=None):
    import shutil
    source=Path(source).resolve(strict=True)
    out=Path(out).resolve()
    if source==out or out.suffix.lower()!='.stl':
        raise ValueError('输出应为新的 STL 文件。')
    updates={}
    changed=any(h.get('delta') or h.get('target') is not None for h in holes)
    out.parent.mkdir(parents=True,exist_ok=True)
    warnings=[]
    records=[]
    digest=hashlib.sha256()
    with source.open('rb') as raw:
        for chunk in iter(lambda: raw.read(1048576),b''):
            digest.update(chunk)
    key=digest.hexdigest()[:10]
    with tempfile.TemporaryDirectory(prefix='mesh_',dir=out.parent) as tmp:
        target=Path(tmp)/'result.stl'
        if source.suffix.lower()=='.stl':
            if cutouts is not None:
                raise ValueError('镂空需要单实体 STEP，请先从 CAD 导出。')
            if changed:
                raise ValueError('STL 没有参数曲面，不能自动扩孔。请用 STEP 或原生零件。')
            mesh=_validated_mesh(source)
            shutil.copyfile(source,target)
            warnings.append('STL 按毫米解释，仅检查网格；孔径需手动复核。')
        elif source.suffix.lower() in ('.stp','.step'):
            if progress:progress('读取 STEP 实体')
            import cadquery as cq
            try:
                doc=cq.importers.importStep(str(source))
                solids=[s for v in doc.vals() for s in v.Solids()]
            except Exception as exc:
                raise ValueError('无法读取 STEP，请检查文件内容。') from exc
            if len(solids)!=1:
                raise ValueError(f'STEP 含 {len(solids)} 个实体，请选择合并或拆分后分析。')
            s=solids[0]
            if not s.isValid():
                raise ValueError('STEP 实体无效，请在 CAD 中修复后再试。')
            if progress:progress('检查孔位和孔口余边')
            records,warnings=_classify(s,source,cq,label)
            for i,rec in enumerate(records):
                rec['id']=f'H{i+1:03d}-{key}'
            updates=_changes(holes,records)
            shape=_cut(s,records,updates,cq,warnings) if changed else s
            if len(s.Shells())>1:
                warnings.append('模型有封闭内腔，请在切片预览中排查无法拆除的支撑。')
            if progress:progress(f'已识别 {len(records)} 段孔 · 生成并校验打印网格')
            if changed:
                before=Path(tmp)/'before.stl'
                old=_print_mesh(s,before)
            mesh=_print_mesh(shape,target)
            if changed and (mesh.euler_number!=old.euler_number or
                            not np.allclose(mesh.bounds,old.bounds,atol=.01,rtol=0.)):
                raise ValueError('补偿后网格拓扑或外轮廓改变，已停止导出。')
            if cutouts is not None:
                import perforation
                if progress:progress('避开孔位与轮廓，计算镂空并校验网格')
                before_mesh=mesh
                shape,report=perforation.apply(shape,cutouts)
                mesh=_print_mesh(shape,target)
                if (not np.allclose(mesh.bounds,before_mesh.bounds,atol=.01,rtol=0.) or
                        mesh.volume>=before_mesh.volume or
                        mesh.euler_number != before_mesh.euler_number-2*report['count']):
                    raise ValueError('镂空后外形、体积或贯穿孔数量校验未通过，请调整尺寸和留边。')
            # Default quadrature can be inaccurate on trimmed spline faces.
            # Recheck the CAD integral, keeping the original acceptance limits.
            if not math.isclose(mesh.volume,shape.Volume(),rel_tol=.005,abs_tol=.001) and not math.isclose(
                    mesh.volume,shape.Volume(tol=1.e-6),rel_tol=.005,abs_tol=.001):
                raise ValueError('网格与原始实体的体积偏差过大，请检查几何。')
        else:
            raise ValueError('请使用 STEP / STP 或 STL 零件文件。')
        mid=mesh.bounds.mean(axis=0)
        result=dict(version=GEO_VERSION,size=_arr(mesh.extents),origin=_arr(mid),volume=round(float(mesh.volume),4),
                    holes=[_public(r,mid,updates.get(r['id'],0.)) for r in records],
                    warnings=warnings)
        if cutouts is not None:result['cutouts']=report
        if inspect_mesh:inspect_mesh(mesh)
        os.replace(target,out)
        return result


def scan(path: Path,out: Path,*,label='',progress=None,inspect_mesh=None) -> dict:
    """Inspect an original component; no compensations are selected by default."""
    with _LOCK:
        return _run(path,out,[],label=label,progress=progress,inspect_mesh=inspect_mesh)


def preview(path: Path, out: Path):
    """Lightweight display mesh, never used for analysis, CAD changes or printing."""
    with _LOCK:
        if out.is_file():
            return
        if path.suffix.lower()=='.stl':
            raise ValueError('STL 直接预览')
        if path.suffix.lower() not in ('.step','.stp'):
            raise ValueError('不支持此预览格式')
        import cadquery as cq
        with tempfile.TemporaryDirectory(prefix='preview_',dir=out.parent) as tmp:
            target=Path(tmp)/'view.stl'
            shapes=cq.importers.importStep(str(path)).vals()
            if not shapes:
                raise ValueError('未读到实体')
            cq.Compound.makeCompound(shapes).exportStl(str(target),tolerance=.09,angularTolerance=.24,relative=False)
            if not target.is_file() or target.stat().st_size<=84:
                raise ValueError('文件未包含可用的预览模型')
            os.replace(target,out)


def apply(path: Path,out: Path,holes: list[dict],*,label='',cutouts=None,progress=None) -> dict:
    """Apply a preset or final diameter against the original STEP. Never stack offsets."""
    with _LOCK:
        return _run(path,out,holes,label=label,cutouts=cutouts,progress=progress)
