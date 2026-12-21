"""Bed placement using the final, rotated mesh bounds and XY clearance."""
import math, random, itertools
from collections import OrderedDict
from copy import deepcopy
import hashlib, threading
import machines

_MARGIN=10.0
_EPS=1e-7
_PLANE_EPS=5e-5  # mm; also used by the interactive contact highlight
_NORMAL_COS=.999999
_face_cache=OrderedDict()
_face_lock=threading.Lock()


def _rim(facets,vertex_count):
 """Return closed rims of the contact patches, including their holes."""
 import numpy as np
 edges=np.sort(facets[:,[0,1,1,2,2,0]].reshape(-1,2),axis=1)
 codes,multiplicity=np.unique(edges[:,0].astype(np.int64)*vertex_count+edges[:,1],return_counts=True)
 boundary=codes[multiplicity==1]
 if len(boundary)>24000:return
 links={}
 for code in boundary.tolist():
  i,j=divmod(code,vertex_count)
  links.setdefault(i,set()).add(j)
  links.setdefault(j,set()).add(i)
 while links:
  start=at=next(iter(links))
  loop=[start]
  while at in links:
   other=links[at].pop()
   links[other].remove(at)
   if not links[at]:del links[at]
   if not links[other]:del links[other]
   at=other
   loop.append(at)
   if at==start:break
  if at==start and len(loop)>=4:yield loop


def _simplify(loop,tol=.14):
 """Reduce a closed rim in SVG pixels only. Measurements use the original triangles."""
 import numpy as np
 if len(loop)<=5:return loop[:-1]
 pending=[(0,len(loop)-1)]
 keep=[0]
 while pending:
  a,b=pending.pop()
  if b-a<=1:continue
  vx,vy=loop[b]-loop[a]
  x,y=(loop[a+1:b]-loop[a]).T
  length=math.hypot(vx,vy)
  d=np.abs(x*vy-y*vx)/length if length else np.hypot(x,y)
  k=int(d.argmax())
  if d[k]>tol:
   middle=a+k+1
   keep.append(middle)
   if len(keep)>640:return []
   pending.extend(((a,middle),(middle,b)))
 if len(keep)<3:return loop[:-1]
 return loop[sorted(keep)]


def _contact_path(uv,facets,touching):
 """100 × 70, viewed from above after placing this side down, even-odd fill."""
 import numpy as np
 scale=min(94/np.ptp(uv[:,0]),64/np.ptp(uv[:,1]))
 coords=uv*[scale,-scale]+[50,35]
 def point(i):
  x,y=i
  return f'{x:.1f} {y:.1f}'
 chunks=[]
 if len(facets):
  total=0
  for ring in _rim(facets,len(uv)):
   xy=_simplify(coords[ring])
   total+=len(xy)
   if total>640 or len(xy)<3:return ''
   chunks.append('M'+'L'.join(map(point,xy))+'Z')
 else:
  # No planar patch. A stroke with round caps shows tangencies and isolated points.
  edges,points=touching
  if len(edges)+len(points)>320:return ''
  chunks.extend('M'+point(coords[i])+'L'+point(coords[j]) for i,j in edges)
  chunks.extend('M'+point(coords[i])+'h0.1' for i in points)
 return ''.join(chunks)


def _support_margin(xy):
 """Signed distance of projected mass centre (origin) to the support hull."""
 from scipy.spatial import ConvexHull,QhullError
 try:return -float(ConvexHull(xy).equations[:,-1].max())
 except QhullError:return 0.


def faces(path):
 """Measure each outer contact plane of the input STL, in original coordinates.

 Keys are outward directions. E.g. selecting '-Z' uses pose(..., 'Z', ...).
 The contact area excludes holes and gaps. The hull is used for stability only.
 """
 import trimesh
 mesh=trimesh.load_mesh(path)
 return mesh_faces(mesh)


def mesh_faces(mesh):
 """Use the checked STL already in memory during geometry analysis."""
 if not mesh.is_volume:raise ValueError('请先修复未闭合的零件')
 return deepcopy(_cached_faces(mesh))


def _cached_faces(mesh):
 # Keys follow actual vertex data, including the model's current orientation.
 # A newly compensated STL can replace a previous file at the same path.
 import numpy as np
 digest=hashlib.sha256()
 for values in (mesh.vertices,mesh.faces):
  digest.update(str((values.shape,values.dtype)).encode('ascii'))
  digest.update(np.ascontiguousarray(values))
 key=digest.digest()
 with _face_lock:
  if key not in _face_cache:
   _face_cache[key]=_faces(mesh)
   if len(_face_cache)>256:_face_cache.popitem(last=False)
  _face_cache.move_to_end(key)
  return _face_cache[key]


def _contact_score(area,margin,height,overhang):
 # A broad contact and low build height help. Penalise elevated downward
 # surfaces and bases with the mass projected close to their tipping edge.
 return area*min(1.,margin/max(1.,height*.1))/(1+height/150)/(1+.4*overhang/area)


def _faces(mesh):
 import numpy as np
 vertices=np.asarray(mesh.vertices)-mesh.bounds.mean(axis=0)
 triangles=np.asarray(mesh.faces)
 mass=mesh.center_mass-mesh.bounds.mean(axis=0)
 areas=mesh.area_faces
 results={};scores={}
 for axis in (2,0,1):
  # pose() cycles the coordinate axes and flips the second in-plane axis
  # for a negative up direction. Mirror this in the contact picture.
  axes=[(axis+1)%3,(axis+2)%3]
  for sign in (-1,1):
   key=('-' if sign<0 else '')+'XYZ'[axis]
   uv=vertices[:,axes]*[1,-sign]
   z=vertices[:,axis]*sign
   depth=(z.max()-z)[triangles]
   normal=mesh.face_normals[:,axis]*sign
   flat=(depth.max(axis=1)<=_PLANE_EPS)&(normal>=_NORMAL_COS)
   facets=triangles[flat]
   area=float(areas[flat]@normal[flat])
   overhang=float(areas[(normal>math.sqrt(.5))&(depth.min(axis=1)>.1)].sum())
   height=float(mesh.extents[axis])
   touching=None
   if len(facets):
    contact='face'
    ids=np.unique(facets)
    margin=_support_margin(uv[ids]-mass[axes]*[1,-sign])
   else:
    ids=np.flatnonzero(z.max()-z<=_PLANE_EPS)
    edges=triangles[(depth<=_PLANE_EPS).sum(axis=1)==2]
    edges=edges[(z.max()-z[edges])<=_PLANE_EPS].reshape(-1,2)
    edges=np.unique(np.sort(edges,axis=1),axis=0)
    touching=(edges,np.setdiff1d(ids,edges))
    contact='edge' if len(edges) else 'point'
    margin=0.
   span=np.ptp(uv[ids],axis=0)
   stable=margin>_PLANE_EPS
   if stable and area>0:
    scores[key]=_contact_score(area,margin,height,overhang)
   results[key]=dict(area=round(area,6),span=span.round(6).tolist(),height=round(height,6),
                     contact=contact,flat=contact=='face',stable=stable,margin=round(margin,6),
                     overhang=round(overhang,6),recommended=False,
                     outline=_contact_path(uv,facets,touching))
 if scores:
  best=max(scores,key=lambda k:round(scores[k],6))
  results[best]['recommended']=True
 return results


def _rotation(angles):
 """Right-handed rotations around the fixed printer X, Y, then Z axes."""
 import numpy as np
 try:
  if not isinstance(angles,(list,tuple)) or len(angles)!=3:raise ValueError
  xyz=[math.remainder(float(a),360.) for a in angles]
  if not all(math.isfinite(a) for a in xyz):raise ValueError
 except (TypeError,ValueError,OverflowError):
  raise ValueError('请填写有效的 X、Y、Z 旋转角度。') from None
 def cs(angle):
  # Exact quarter turns avoid introducing a microscopic tilt at the bed.
  if angle%90==0:
   return ((1,0),(0,1),(-1,0),(0,-1))[int(angle//90)%4]
  return math.cos(math.radians(angle)),math.sin(math.radians(angle))
 (cx,sx),(cy,sy),(cz,sz)=map(cs,xyz)
 rx=np.array([[1,0,0],[0,cx,-sx],[0,sx,cx]])
 ry=np.array([[cy,0,sy],[0,1,0],[-sy,0,cy]])
 rz=np.array([[cz,-sz,0],[sz,cz,0],[0,0,1]])
 return rz@ry@rx


def opposite(side):
 return side[1:] if side.startswith('-') else '-'+side


def _automatic_down(stats,extents,build_limits):
 # The UI and the packer use the same measured contact, even after a hole edit.
 preferred=next((k for k,f in stats.items() if f['recommended']),None)
 if build_limits is None:
  if not preferred:raise ValueError('六侧都没有稳定贴床的外平面。请手动选择朝向并核对支撑。')
  return preferred
 def fits(side):
  i='XYZ'.index(side[-1])
  size=[extents[(i+n)%3] for n in (1,2,0)]
  return _fits_build(dict(size=size),build_limits)
 if preferred and fits(preferred):return preferred
 candidates={k:_contact_score(f['area'],f['margin'],f['height'],f['overhang'])
             for k,f in stats.items() if f['stable'] and f['area']>0 and fits(k)}
 # An unavailable stable bed contact leaves the original pose for review.
 # The engine warns the operator and validates the actual mesh before packing.
 return max(candidates,key=lambda k:round(candidates[k],6),default='-Z')


def pose(path,face,dst,rotation=None,*,initial_turn=False,contacts=None,build_limits=None):
 """Pose from the original mesh. initial_turn preserves an earlier packing turn."""
 import numpy as np,trimesh
 mesh=trimesh.load_mesh(path)
 if not mesh.is_volume:raise ValueError('请先修复未闭合的零件')
 mats={'Z':np.eye(3),'-Z':np.diag([1,-1,-1]),'X':np.array([[0,1,0],[0,0,1],[1,0,0]]),'Y':np.array([[0,0,1],[1,0,0],[0,1,0]])}
 for a in 'XY':mats['-'+a]=mats['-Z']@mats[a]
 if face=='auto':
  face=opposite(_automatic_down(contacts or _cached_faces(mesh),mesh.extents,build_limits))
 mesh.apply_translation(-mesh.bounds.mean(axis=0))
 if face not in mats:raise ValueError('未知放置方向')
 transform=mats[face]
 if initial_turn:transform=_rotation([0,0,90])@transform
 if rotation is not None:transform=_rotation(rotation)@transform
 mesh.vertices=mesh.vertices@transform.T
 # An asymmetric part's bounding-box centre can shift on a non-orthogonal turn.
 centre=mesh.bounds.mean(axis=0)
 centre[2]=mesh.bounds[0,2]
 mesh.apply_translation(-centre)
 mesh.export(dst)
 return mesh.extents.tolist(),face

class _Bounds(list):
 """Preserve the legacy four-number wire format; keep obstacles for the solver."""
 def __init__(self,values,excluded):
  super().__init__(values)
  self.excluded=excluded

 def xy(self):
  return _Bounds(self[:3],self.excluded)

def limits(machine,nozzle):
 return _Bounds(machines.limits(machine,nozzle),machines.exclusion_boxes(machine))

def _fits(a,b):
 return a[0]>=b[0] and a[1]>=b[1] and a[2]<=b[2] and a[3]<=b[3]
def cut(rects,used):
 x,y,r,t=used
 parts=[]
 for box in rects:
  l,b,h,k=box
  if x>=h or r<=l or y>=k or t<=b:parts.append(box);continue
  if l<x:parts.append((l,b,x,k))
  if h>r:parts.append((r,b,h,k))
  if b<y:parts.append((l,b,h,y))
  if k>t:parts.append((l,t,h,k))
 out=sorted(set(parts),key=lambda a:-(a[2]-a[0])*(a[3]-a[1]))
 free=[]
 for box in out:
  if not any(_fits(box,other) for other in free):free.append(box)
 return free
def _turns(item):
 # For edited instances the pose already includes every requested rotation.
 if item.get('lock_turn'):return (False,)
 if item.get('fixed_turn') is not None:return (bool(item['fixed_turn']),)
 return (False,True)

def _footprint(item,turn):
 x,y=item['size'][:2]
 return (y,x) if turn else (x,y)

def _free_regions(bounds,gap):
 # The rectangle solver places coordinates relative to (left+margin, margin)
 # and pads each part only on its top and right. Apply the bed-edge margin
 # around each hardware exclusion, compensating for that one-sided padding.
 l,r,h=bounds[:3]
 free=[(0,0,r-l-2*_MARGIN+gap,h-2*_MARGIN+gap)]
 for x,y,x1,y1 in getattr(bounds,'excluded',()):
  free=cut(free,(x-l-2*_MARGIN-gap,y-2*_MARGIN-gap,x1-l,y1))
 return free

def _fits_build(p,build_limits):
 if p['size'][2]>build_limits[3]+_EPS:return False
 for x,y,r,t in _free_regions(build_limits,0):
  for turn in _turns(p):
   w,d=_footprint(p,turn)
   if w<=r-x+_EPS and d<=t-y+_EPS:return True
 return False

def _validate(items,machine,nozzle,gap):
 if not 8<=gap<=45:raise ValueError('间距应在 8 至 45 mm')
 build_limits=limits(machine,nozzle)
 if not items or len(items)>300:raise ValueError('每个项目支持 1–300 件')
 for p in items:
  x,y,a=p['size']
  if not all(math.isfinite(v) and v>0 for v in (x,y,a)):
   raise ValueError(p['name']+' 的尺寸无效，请先检查网格。')
  if not _fits_build(p,build_limits):
   raise ValueError(p['name']+' 超出所选喷嘴可用空间，请换朝向或另行拆分。')
 return build_limits.xy()

def _inside(p,limits):
 l,r,h=limits
 return (l+_MARGIN+p['w']/2-_EPS<=p['x']<=r-_MARGIN-p['w']/2+_EPS
     and _MARGIN+p['d']/2-_EPS<=p['y']<=h-_MARGIN-p['d']/2+_EPS
     and all(p['x']+p['w']/2<=x-_MARGIN+_EPS or p['x']-p['w']/2>=x1+_MARGIN-_EPS
             or p['y']+p['d']/2<=y-_MARGIN+_EPS or p['y']-p['d']/2>=y1+_MARGIN-_EPS
             for x,y,x1,y1 in getattr(limits,'excluded',())))

def _apart(a,b,gap):
 if a.get('nestedIn')==b.get('id','') or b.get('nestedIn')==a.get('id',''):
  from nesting import separated
  return separated(a,b,gap)
 return max(abs(a['x']-b['x'])-(a['w']+b['w'])/2,
            abs(a['y']-b['y'])-(a['d']+b['d'])/2)>=gap-_EPS

def _valid(tray,limits,gap):
 return (1<=len(tray)<=256 and all(_inside(p,limits) for p in tray)
         and all(_apart(a,b,gap) for a,b in itertools.combinations(tray,2)))

def _nearest(p,others,limits,gap):
 """Find the nearest legal centre without displacing any other part."""
 l,r,h=limits
 halfw,halfd=p['w']/2,p['d']/2
 xlo,xhi=l+_MARGIN+halfw,r-_MARGIN-halfw
 ylo,yhi=_MARGIN+halfd,h-_MARGIN-halfd
 x0,y0=p['x'],p['y']
 # A nearest centre lies at the clamped X or along a forbidden box boundary.
 xs={min(xhi,max(xlo,x0))}
 boxes=[]
 for x,y,r,t in getattr(limits,'excluded',()):
  dx=halfw+_MARGIN;dy=halfd+_MARGIN
  boxes.append((y-dy,t+dy,x-dx,r+dx))
  xs.update(v for v in (x-dx,r+dx) if xlo-_EPS<=v<=xhi+_EPS)
 for q in others:
  dx=halfw+q['w']/2+gap
  dy=halfd+q['d']/2+gap
  a,b=q['x']-dx,q['x']+dx
  boxes.append((q['y']-dy,q['y']+dy,a,b))
  xs.update(x for x in (a,b) if xlo-_EPS<=x<=xhi+_EPS)
 boxes.sort()
 best=None
 for x in sorted(xs,key=lambda v:(abs(v-x0),v)):
  if best and (x-x0)**2>best[0]:break
  # Merge open (forbidden) Y intervals. Touching clearance boundaries are legal.
  low=ylo
  for bottom,top,a,b in boxes+[(yhi,yhi,-math.inf,math.inf)]:
   if x<=a+_EPS or x>=b-_EPS:continue
   high=min(bottom,yhi)
   if low<=high+_EPS:
    y=min(high,max(low,y0))
    score=((x-x0)**2+(y-y0)**2,x,y)
    if best is None or score<best:best=score
   low=max(low,top)
   if low>yhi+_EPS:break
 if not best:return False
 _,p['x'],p['y']=best
 return True

def reuse(items,previous,machine,nozzle,gap):
 """Keep plate membership and unedited placements. Return None to request repack.

 Pass fresh, unturned jobs and the previous list of trays. This function does not
 modify either argument, even when the edit cannot fit on its original plate.
 """
 bounds=_validate(items,machine,nozzle,gap)
 if not previous:return None
 by_id={p['id']:p for p in items}
 if len(by_id)!=len(items):return None
 trays=[]
 for old in previous:
  tray=[];fixed=[];changed=[]
  for o in old:
   p=by_id.pop(o['id'],None)
   if p is None:return None
   options=_turns(p)
   turn=o['turn'] if o['turn'] in options else options[0]
   w,d=_footprint(p,turn)
   placed=dict(p,x=o['x'],y=o['y'],w=w,d=d,turn=turn)
   tray.append(placed)
   if abs(w-o['w'])<=_EPS and abs(d-o['d'])<=_EPS:fixed.append(placed)
   else:changed.append(placed)
  if not _valid(tray,bounds,gap):
   if any(p.get('nestedIn') for p in tray):return None
   for p in sorted(changed,key=lambda p:p['w']*p['d'],reverse=True):
    if not _nearest(p,fixed,bounds,gap):return None
    fixed.append(p)
   if not _valid(tray,bounds,gap):return None
  trays.append(tray)
 if by_id:return None
 return trays

def arrange(items,machine,nozzle,gap,*,nest=True,reserve=0):
 clean=[{k:v for k,v in p.items() if k not in ('nestedIn','nestGap')} for p in items]
 regular=_rectangles(clean,machine,nozzle,gap)
 if not nest:return regular
 try:
  from nesting import improve
  return improve(clean,regular,machine,nozzle,gap,reserve)
 except (OSError,ValueError,ArithmeticError,ImportError):
  return regular

def _rectangles(items,machine,nozzle,gap):
 bounds=_validate(items,machine,nozzle,gap)
 l,r,h=bounds
 empty=_free_regions(bounds,gap)
 def run(order,mode):
  trays=[];free=[]
  for p in order:
   choices=[]
   for j,boxes in enumerate(free+[empty]):
    if j<len(trays) and len(trays[j])>=256:continue
    for x,y,a,b in boxes:
     for turned in _turns(p):
      w,d=_footprint(p,turned)
      u=a-x-w-gap;v=b-y-d-gap
      if u< -_EPS or v< -_EPS:continue
      score=[(min(u,v),max(u,v)),(y+d,x+w),((a-x)*(b-y)-w*d,min(u,v)),(max(y+d,x+w),x+y)][mode]
      choices.append((score,turned,j,x,y,w,d))
    if choices:break
   _,turned,j,x,y,w,d=min(choices)
   if j==len(trays):trays.append([]);free.append(empty)
   free[j]=cut(free[j],(x,y,x+w+gap,y+d+gap))
   trays[j].append(dict(p,x=x+w/2,y=y+d/2,w=w,d=d,turn=turned))
  area=0
  for tray in trays:
   sx=max(a['x']+a['w']/2 for a in tray)
   sy=max(a['y']+a['d']/2 for a in tray)
   area+=sx*sy+.12*(sx-sy)**2
   dx,dy=(r+l-sx)/2,(h-sy)/2
   if bounds.excluded:
    # A centred group may cross a keep-out. The original, unshifted
    # placement was constructed in the free regions and is always safe.
    minx=min(a['x']-a['w']/2 for a in tray)
    miny=min(a['y']-a['d']/2 for a in tray)
    dx-=minx/2;dy-=miny/2
    if not all(_inside(dict(a,x=a['x']+dx,y=a['y']+dy),bounds) for a in tray):
     dx,dy=l+_MARGIN,_MARGIN
   for a in tray:
    a['x']+=dx;a['y']+=dy
  return (len(trays),round(area,4),sum(p['turn'] for t in trays for p in t)),trays
 variants=[]
 rnd=random.Random(741)
 for key in [lambda a:max(a[:2]),lambda a:a[0]*a[1],lambda a:a[1],lambda a:a[0],lambda a:sum(a[:2])]+[lambda a:rnd.random() for _ in range(12 if len(items)<36 else 0)]:
  order=sorted(items,key=lambda a:key(a['size']),reverse=True)
  for mode in range(4 if len(items)<90 else 2):variants.append(run(order,mode))
 best=min(variants,key=lambda e:e[0])[1]
 for tray in best:
  if not _valid(tray,bounds,gap):raise RuntimeError('排盘间距或边界检查异常')
 return best
def turn90(source,dest):
 import trimesh,numpy as np
 m=trimesh.load_mesh(source);m.vertices=m.vertices@np.array([[0,1,0],[-1,0,0],[0,0,1]])
 m.export(dest)
