"""Plan and cut a perforation pattern in one plate, after any CAD hole edits.

Candidate selection uses the projected end faces. The final check uses the
actual solid, including geometry invisible from either side. No caller-supplied
position or preview mesh is ever used to make a cut.
"""
from __future__ import annotations

import math
from collections import Counter

import cadquery as cq
import numpy as np


_NAMES = {'slot': '槽', 'ellipse': '椭圆', 'circle': '圆', 'hexagon': '正六边形', 'triangle': '正三角形'}
_HEIGHT = {'slot': .5, 'ellipse': .5, 'circle': 1., 'hexagon': math.sqrt(3)/2, 'triangle': math.sqrt(3)/2}
# Inradius as a fraction of the specified overall width.
_LIMIT = {'slot': .25, 'hexagon': math.sqrt(3)/4, 'triangle': math.sqrt(3)/6}
_MAX_CUTS = 96
_VOLUME_LIMIT = .32
_FLAT = 1.e-5
_SAG = .015


def _number(value, name, low, high=500.):
    if value is None or value in ('', 'auto'):
        return None
    if (type(value) not in (int, float) or not low <= value <= high):
        raise ValueError(f'{name}请填写 {low:g} 至 {high:g} mm 之间的数值，或选择自动。')
    return float(value)


def _settings(config):
    if not isinstance(config, dict):
        raise ValueError('请重新选择镂空参数。')
    if type(config.get('throughAll', False)) is not bool:
        raise ValueError('贯穿全部选项必须是布尔值。')
    kinds = config.get('shapes', ['hexagon'])
    if (not isinstance(kinds, list) or not 1 <= len(kinds) <= len(_NAMES)
            or not all(isinstance(k, str) and k in _NAMES for k in kinds)
            or len(set(kinds)) != len(kinds)):
        raise ValueError('请至少选择一种镂空图形，勿重复选择。')
    f = config.get('fillet')
    if isinstance(f, dict) and not set(f).issubset(_NAMES):
        raise ValueError('请检查各图形的圆角设置。')
    radii = {}
    for kind in kinds:
        r = _number(f.get(kind) if isinstance(f, dict) else f, '圆角半径', 0.)
        if kind not in _LIMIT:
            continue  # Circles and ellipses have no vertices.
        if r is not None and 0 < r < .1:
            raise ValueError('圆角半径至少 0.1 mm，也可设为 0 保留直角。')
        radii[kind] = r
    return (kinds, radii, _number(config.get('margin'), '边界留边', 1.2),
            _number(config.get('gap'), '孔间净距', 1.2), _number(config.get('size'), '图形尺寸', 2.4))


def _canonical(v):
    xyz = v.toTuple()
    axis = max(range(3), key=lambda i: round(abs(xyz[i]), 8))
    return -v if xyz[axis] < 0 else v


def _bounds(shape):
    # Never infer stock dimensions from a previously tessellated STEP shape.
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped, box, False, False)
    return np.array(box.Get()).reshape(2, 3)


def _rim(faces):
    """Collect closed contours as segments, orientation independent for ray tests."""
    segments = []
    for face in faces:
        for edge in face.Edges():
            pts = [v.toTuple()[:2] for v in edge.sample(_SAG)[0]]
            if edge.IsClosed() and pts:
                pts.append(pts[0])
            segments.extend(zip(pts, pts[1:]))
    if not segments or len(segments) > 8000:
        raise ValueError('板件轮廓缺失或过于复杂，请使用简化的 STEP 板件。')
    return np.asarray(segments).reshape(-1, 4)


def _plate(shape):
    if not isinstance(shape, cq.Shape) or len(shape.Solids()) != 1 or not shape.isValid():
        raise ValueError('镂空需要单个有效实体，请先拆分或修复零件。')
    planes = [f for f in shape.Faces() if f.geomType() == 'PLANE']
    not_plate = '暂仅支持近等厚、两侧有平行大面的平板。此件请在 CAD 中手动镂空。'
    if len(planes) < 2:
        raise ValueError(not_plate)
    face = max(planes, key=lambda f: f.Area())
    normal = _canonical(face.normalAt())
    lines = [e for e in face.outerWire().Edges() if e.geomType() == 'LINE']
    xdir = _canonical(max(lines, key=lambda e: e.Length()).tangentAt()) if lines else None
    plane = cq.Plane(face.Center(), xDir=xdir, normal=normal)
    local = plane.toLocalCoords(shape)
    bounds = _bounds(local)
    w, h, depth = bounds[1] - bounds[0]
    if not .4 <= depth <= .4*min(w, h) or max(w, h) > 600:
        raise ValueError(not_plate)
    ends = [[], []]
    walls, keepouts = [], []
    for f in local.Faces():
        limits = _bounds(f)
        low, high = limits[:, 2]
        level = abs(high-low) < _FLAT and f.geomType() == 'PLANE'
        if level and abs(low-bounds[0, 2]) < _FLAT:
            ends[0].append(f)
        elif level and abs(high-bounds[1, 2]) < _FLAT:
            ends[1].append(f)
        else:
            walls.append(f)
            # Vertical, straight extrusions are already represented by rim
            # segments. Reserve the full projected box of internal shoulders,
            # sloping faces, blind pocket floors, and enclosed cavities.
            if (f.geomType() not in ('PLANE', 'CYLINDER')
                    or abs(f.normalAt().z) > _FLAT
                    or (low > bounds[0, 2]+_FLAT and high < bounds[1, 2]-_FLAT)):
                keepouts.append(limits[:, :2].flatten())
    volume = shape.Volume()
    if not walls or volume <= 0 or min(sum(f.Area() for f in side) for side in ends)*depth < .72*volume:
        raise ValueError(not_plate)
    return (plane, bounds, [_rim(side) for side in ends],
            np.asarray(keepouts).reshape(-1,4), cq.Compound.makeCompound(walls))


def _eligible(points, pad, rims, keepouts):
    """Test both end contours against a conservative, margin-expanded cell.

    The three separating axes for a segment and an axis-aligned box are X, Y,
    and the normal of the segment. Even-odd crossings also exclude cells wholly
    in a window or outside a concave plate.
    """
    px, py = pad
    out = []
    for block in np.array_split(points, max(1, math.ceil(len(points)/256))):
        x, y = block.T[:, :, None]
        ok = np.ones(len(block), dtype=bool)
        if len(keepouts):
            a, b, c, d = keepouts.T
            ok &= ~np.any((x+px > a) & (x-px < c) & (y+py > b) & (y-py < d), axis=1)
        for rim in rims:
            a, b, c, d = rim.T
            dx, dy = c-a, d-b
            cross = dx*(y-b)-dy*(x-a)
            hit = ((b > y) != (d > y)) & ((cross > 0) == (dy > 0))
            ok &= (np.count_nonzero(hit, axis=1) % 2 == 1)
            intersects = ((x+px > np.minimum(a,c)) & (x-px < np.maximum(a,c))
                          & (y+py > np.minimum(b,d)) & (y-py < np.maximum(b,d))
                          & (abs(cross) < px*abs(dy)+py*abs(dx)))
            ok &= ~np.any(intersects, axis=1)
        out.append(ok)
    return np.concatenate(out)


def _profile(kind, size, requested, turn):
    radius = 0.
    if kind in _LIMIT:
        limit = _LIMIT[kind]*size
        radius = requested if requested is not None else (limit if kind == 'slot' else round(.10*size, 3))
        if radius > limit+1.e-8 or (kind != 'slot' and radius >= limit-.01):
            raise ValueError(f'{_NAMES[kind]}的圆角半径过大，请减小半径或增加图形尺寸。')
    wp = cq.Workplane('XY')
    if kind == 'circle':
        wire = wp.circle(size/2).val()
    elif kind == 'ellipse':
        wire = wp.ellipse(size/2,size/4).val()
    elif kind == 'slot' and abs(radius-size/4) < 1.e-8:
        wire = wp.slot2D(size,size/2).val()
    else:
        if kind == 'triangle':
            dh = _HEIGHT[kind]*size/2
            wire = wp.polyline([(-size/2,-dh),(size/2,-dh),(0,dh)]).close().val()
        elif kind == 'hexagon':
            wire = wp.polygon(6,size).val()
        else:
            wire = wp.rect(size,size/2).val()
        if radius:
            wire = wire.fillet2D(radius, wire.Vertices())
    if turn:
        wire = wire.rotate((0,0,0),(0,0,1),90)
    if not wire.isValid() or not wire.IsClosed():
        raise ValueError('圆角轮廓无效，请减小圆角半径。')
    return wire, cq.Face.makeFromWires(wire).Area(), radius


def _layouts(bounds, rims, keepouts, size, kinds, margin, gap, turn):
    cell = size*np.array([1.,max(_HEIGHT[k] for k in kinds)])
    if turn:
        cell = cell[::-1]
    pad = cell/2 + margin
    lo, hi = bounds[0,:2]+pad, bounds[1,:2]-pad
    pitch = cell+gap
    nx, ny = np.floor((hi-lo+1.e-7)/pitch).astype(int)+1
    if min(nx,ny) < 1:
        return
    slack = hi-lo-(np.array([nx,ny])-1)*pitch
    ix, iy = np.meshgrid(np.arange(nx),np.arange(ny))
    grid = lo + np.column_stack([ix.ravel(),iy.ravel()])*pitch
    # Evaluate a centred pattern, then try shifting rows or columns to fit
    # around existing features. Large arrays are thinned on their own lattice.
    if len(grid)>4*_MAX_CUTS:
        grid = grid[np.linspace(0,len(grid)-1,4*_MAX_CUTS,dtype=int)]
    shifts = [(.5,.5),(0,.5),(1,.5),(.5,0),(.5,1)]
    if not len(keepouts) and len(rims[0]) == len(rims[1]) == 4:
        shifts = shifts[:1]
    for shift in shifts:
        candidates = grid + slack*shift
        # Accept an exact fit on a straight boundary. CAD rechecks actual
        # clearance, including deviations of sampled arcs, before subtraction.
        mask = _eligible(candidates,pad-1.e-7,rims,keepouts)
        if mask.sum() >= len(kinds):
            yield candidates[mask]


def _choose(plate, volume, config):
    plane, bounds, rims, keepouts, _ = plate
    kinds, fillets, margin, gap, size = _settings(config)
    depth = float(bounds[1,2]-bounds[0,2])
    margin = margin or round(max(2.4, min(8., .7*depth)), 2)
    auto_gap = gap is None
    gap = gap or round(max(1.6, min(6., .5*depth)), 2)
    target = max(4., min(32., max(1.7*depth, math.sqrt(volume/depth/64))))
    minsize = max([((r or 0)+(.011 if k != 'slot' else 0))/_LIMIT[k] for k,r in fillets.items()]+[2.4])
    sizes = [size] if size else sorted({max(2.5, round(target*s*2)/2)
                 for s in (.42,.6,.8,1.,1.2,1.5,2.)} | {math.ceil(minsize*2+.1)/2})
    best, score = None, -math.inf
    for width in sizes:
        if not size and (width < minsize or width > 500):
            continue
        height = width*max(_HEIGHT[k] for k in kinds)
        for turn in ([False] if 'circle' in kinds else [False,True]):
            profiles = {k:_profile(k,width,fillets.get(k),turn) for k in kinds}
            volumes = np.cumsum([profiles[kinds[i % len(kinds)]][1]*depth for i in range(_MAX_CUTS)])
            max_n = int(np.searchsorted(volumes, volume*_VOLUME_LIMIT, side='right'))
            if max_n < len(kinds):
                continue
            gaps = [gap]
            if auto_gap:
                # Try a complete regular lattice near the material budget,
                # rather than always omitting cells from a tight lattice.
                area = volume/(depth*max_n)
                spaced = round((math.sqrt((width-height)**2+4*area)-width-height)/2, 1)
                if spaced > gap:
                    gaps.append(spaced)
            for spacing in gaps:
                for candidates in _layouts(bounds,rims,keepouts,width,kinds,margin,spacing,turn):
                    count = min(max_n,len(candidates))
                    # Prefer efficient, regular, balanced layouts near the
                    # stock-dependent scale. Keep the first layout on a tie.
                    omission = 1-count/len(candidates)
                    indices = np.rint((np.arange(count)+.5)*len(candidates)/count-.5).astype(int)
                    points = candidates[indices]
                    offset = points.mean(axis=0)-bounds[:,:2].mean(axis=0)
                    balance = np.linalg.norm(offset / (bounds[1,:2]-bounds[0,:2]))
                    value = (volumes[count-1]/volume - .024*abs(math.log(width/target))
                             - .0004*count - .12*omission - .12*balance)
                    if value > score+1.e-9:
                        best = (points, profiles, kinds, width, margin, spacing, depth,
                                float(volumes[count-1]), len(candidates)>count, turn)
                        score = value
    if best is None:
        raise ValueError('可用平面放不下所选图形或移除体积超过上限，请减小尺寸、减少图形种类或调整留边。')
    return best


def apply(shape, config):
    """Return a fresh single-solid part and a serializable layout summary, in mm."""
    if isinstance(config, dict) and config.get('throughAll'):
        raise ValueError('贯穿全部需要选面镂空预览，请使用选面模式。')
    try:
        plate = _plate(shape)
        plane, bounds, _, _, walls = plate
        volume = shape.Volume()
        points, profiles, kinds, size, margin, gap, depth, expected, limited, turn = _choose(plate, volume, config)
        templates = {k:cq.Solid.extrudeLinear(w,[],(0,0,depth+2)) for k,(w,_,_) in profiles.items()}
        order = [kinds[i % len(kinds)] for i in range(len(points))]
        cutters = [templates[k].translate((float(x),float(y),float(bounds[0,2]-1))) for k,(x,y) in zip(order,points)]
        tools = cq.Compound.makeCompound(cutters)
        clearance = tools.distance(walls)
        if not math.isfinite(clearance) or clearance < margin-_FLAT:
            raise ValueError('镂空接近侧壁、孔位或内部特征，未通过留边校验，请调大留边或减小图形。')
        after = shape.cut(tools.transformShape(plane.rG))
        removed = volume-after.Volume()
        if not math.isclose(removed, expected, rel_tol=2.e-5, abs_tol=.0001):
            # Elliptical edges can leave a measurable quadrature error at
            # default precision. Refine both integrals before failing the cut.
            removed = shape.Volume(tol=1.e-9)-after.Volume(tol=1.e-9)
        if (not after.isValid() or len(after.Solids()) != 1 or removed <= 0
                or not math.isclose(removed, expected, rel_tol=2.e-5, abs_tol=.0001)
                or not np.allclose(_bounds(shape),_bounds(after),atol=.0001,rtol=0)):
            raise ValueError('镂空会改变外形、切断实体或碰到内部特征，已取消。请调整参数。')
        radii = {k:r for k,(_,_,r) in profiles.items()}
        normal = plane.zDir.toTuple()
        axis = 'XYZ'[int(np.argmax(np.abs(normal)))]
        warnings = ['已校验轮廓和孔位留边，未验证受力、密封、装配接触面及走线，请先复核用途。']
        if limited:
            warnings.append('已限制镂空数量，单件最多 96 处，移除体积不超过 32%。')
        report = dict(count=len(points),counts=dict(Counter(order)),axis=axis,
                      normal=[round(float(v),7) for v in normal],turn=turn,
                      margin=margin,gap=gap,size=size,thickness=round(depth,4),
                      removedPct=round(100*removed/volume,2),clearance=round(clearance,4),
                      radii=radii,warnings=warnings,
                      config=dict(shapes=kinds,margin=margin,gap=gap,size=size,
                                  fillet={k:r for k,r in radii.items() if k in _LIMIT}))
        return after.Solids()[0], report
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('此板件无法生成有效的镂空轮廓，请调整尺寸、留边或圆角，或在 CAD 中处理。') from exc
