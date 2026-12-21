"""Fit small, separately printable objects in full-depth openings of a larger one.

A coarse drawing only proposes locations. Every accepted placement must also
pass an independent triangle/expanded-rectangle separating-axis test against
the entire oriented mesh, including roofs, bottom skins and overhangs.
"""
import math
from pathlib import Path
from functools import lru_cache


@lru_cache(maxsize=6)
def _projection(path, stamp, length, turn):
    import numpy as np
    import trimesh
    from PIL import Image, ImageDraw
    mesh=trimesh.load_mesh(path, file_type='stl',process=False)
    if not len(mesh.faces) or len(mesh.faces)>240000:
        return None
    vertices=mesh.vertices[:,:2]
    if turn:
        vertices=np.column_stack((-vertices[:,1],vertices[:,0]))
    if not np.isfinite(vertices).all():
        return None
    lo=vertices.min(axis=0)
    hi=vertices.max(axis=0)
    if np.max(np.abs(hi+lo))>.01:
        return None
    w,d=hi-lo
    if min(w,d)<1 or max(w,d)>500:
        return None
    triangles=np.array(vertices[mesh.faces])
    # Positive-area faces suffice for generating candidates. The precise
    # narrow phase below includes vertical and degenerate projections too.
    grid=Image.new('L',(math.ceil(w)+1,math.ceil(d)+1))
    paint=ImageDraw.Draw(grid)
    pts=np.rint(triangles-lo).astype(np.int32).reshape(-1,6)
    for p in pts.tolist():
        paint.polygon(p,fill=1)
    return triangles,np.array(grid),float(w),float(d)


def _shape(p):
    f=Path(p['path'])
    stat=f.stat()
    return _projection(str(f.resolve()),stat.st_mtime_ns,stat.st_size,bool(p['turn']))


def _clear(tris,x,y,hw,hd):
    """True if no projected triangle intersects the given closed box."""
    import numpy as np
    half=np.array([hw,hd])
    center=np.array([x,y])
    keep=((tris.max(axis=1)>=center-half)&(tris.min(axis=1)<=center+half)).all(axis=1)
    t=tris[keep]-center
    if not len(t):
        return True
    edges=np.roll(t,-1,axis=1)-t
    axes=np.stack((edges[:,:,1],-edges[:,:,0]),axis=-1)
    radius=np.abs(axes)@half
    projection=axes@t.transpose(0,2,1)
    apart=(projection.min(axis=2)>radius)|(projection.max(axis=2)<-radius)
    return bool(np.all(apart.any(axis=1)))


def _contained(host,p,gap):
    return (abs(p['x']-host['x'])+p['w']/2<=host['w']/2 and
            abs(p['y']-host['y'])+p['d']/2<=host['d']/2 and
            not host.get('nestedIn') and p.get('nestGap',0)>=gap)


def separated(a,b,gap):
    if a.get('nestedIn')==b['id']:
        a,b=b,a
    if b.get('nestedIn')!=a['id'] or not _contained(a,b,gap):
        return False
    shape=_shape(a)
    if shape is None:
        return False
    triangles,_,w,d=shape
    if abs(w-a['w'])>.01 or abs(d-a['d'])>.01:
        return False
    reserve=b['nestGap']
    return _clear(triangles,b['x']-a['x'],b['y']-a['y'],b['w']/2+reserve,b['d']/2+reserve)


def _fit(host,children,part,spacing):
    import numpy as np
    from layout import _footprint,_turns
    shape=_shape(host)
    if shape is None:
        return None
    triangles,ink,w,d=shape
    if abs(w-host['w'])>.01 or abs(d-host['d'])>.01:
        return None
    free=ink.copy()
    for p in children:
        x=p['x']+w/2;y=p['y']+d/2
        free[max(0,math.floor(y-p['d']/2)):math.ceil(y+p['d']/2)+1,
             max(0,math.floor(x-p['w']/2)):math.ceil(x+p['w']/2)+1]=1
    summed=np.pad(free,((1,0),(1,0))).cumsum(0,dtype=np.int32).cumsum(1,dtype=np.int32)
    candidates=[]
    for turn in _turns(part):
        a,b=_footprint(part,turn)
        aw=math.ceil(a+2*spacing)+2; ah=math.ceil(b+2*spacing)+2
        if aw>free.shape[1] or ah>free.shape[0]:
            continue
        blocked=summed[ah:,aw:]-summed[ah:,:-aw]-summed[:-ah,aw:]+summed[:-ah,:-aw]
        yy,xx=np.nonzero(blocked==0)
        if not len(xx):
            continue
        xx=xx+(aw-1-w)/2;yy=yy+(ah-1-d)/2
        scores=yy+b/2+.16*np.abs(xx)
        for k in np.argsort(scores)[:12]:
            candidates.append((float(scores[k]),turn,float(xx[k]),float(yy[k]),a,b))
    for _,turn,x,y,a,b in sorted(candidates):
        if all(max(abs(x-q['x'])-(a+q['w'])/2,abs(y-q['y'])-(b+q['d'])/2)>=spacing for q in children):
            if _clear(triangles,x,y,a/2+spacing+.01,b/2+spacing+.01):
                return dict(part,turn=turn,w=a,d=b,x=x,y=y,nestedIn=host['id'],nestGap=spacing)
    return None


def _area(trays):
    return sum((max(p['x']+p['w']/2 for p in t)-min(p['x']-p['w']/2 for p in t))*
               (max(p['y']+p['d']/2 for p in t)-min(p['y']-p['d']/2 for p in t)) for t in trays)


def improve(items,baseline,machine,nozzle,gap,reserve):
    import layout
    if len(items)<2 or not all(p.get('path') for p in items):
        return baseline
    spacing=max(float(gap),float(reserve))
    bounds=layout.limits(machine,nozzle).xy()
    ordered=sorted(items,key=lambda p:-p['size'][0]*p['size'][1])
    turns={p['id']:p['turn'] for tray in baseline for p in tray}
    inside=set();groups={};trials=0;seen=set()
    for n,outer in enumerate(ordered):
        key=outer['id']
        if key in inside or min(outer['size'][:2])<2*spacing+4:
            continue
        turn=turns[key]
        w,d=layout._footprint(outer,turn)
        host=dict(outer,turn=turn,w=w,d=d)
        children=[]
        for part in ordered[n+1:]:
            if part['id'] in inside:
                continue
            if not any(a+2*spacing+1<w and b+2*spacing+1<d for a,b in
                       (layout._footprint(part,t) for t in layout._turns(part))):
                continue
            fitkey=(host['path'],turn,len(children),tuple(part['size'][:2]),layout._turns(part))
            if not children and fitkey in seen:
                continue
            if trials>=250:
                break
            trials+=1
            child=_fit(host,children,part,spacing)
            if child:
                children.append(child)
                inside.add(part['id'])
            elif not children:
                seen.add(fitkey)
        if children:
            groups[key]=children
    if not inside:
        return baseline
    roots=[dict(p,fixed_turn=turns[p['id']]) if p['id'] in groups else p
           for p in items if p['id'] not in inside]
    trays=layout._rectangles(roots,machine,nozzle,gap)
    if len(trays)>len(baseline):
        return baseline
    for tray in trays:
        for host in list(tray):
            for p in groups.get(host['id'],[]):
                tray.append(dict(p,x=p['x']+host['x'],y=p['y']+host['y']))
        if not layout._valid(tray,bounds,gap):
            return baseline
    if len(trays)==len(baseline) and _area(trays)>_area(baseline)+.01:
        return baseline
    return trays
