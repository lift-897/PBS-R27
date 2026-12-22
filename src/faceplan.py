"""Plan cuts on a selected surface of a printable mesh, in millimetres.

The projected entry and exit patches must overlap, and a sweep between
them must avoid other geometry. This is a geometric screen, not FEA.
Caller-provided centres always go through the same checks as suggestions.
"""
from __future__ import annotations

from collections import Counter
from functools import lru_cache
import math

import numpy as np
import shapely as shp
import trimesh
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from perforation import _HEIGHT, _LIMIT, _MAX_CUTS, _number, _profile, _settings


# Upper bounds apply both to projected panel area and to whole-part volume.
_STRENGTH = {'sturdy': (.12, 2.4), 'balanced': (.22, 1.6), 'light': (.32, 1.2)}
_EPS = 1e-5
_OVER = .05


def _vector(values, shape):
    a = np.asarray(values)
    if a.shape != shape or a.dtype.kind not in 'iuf' or not np.isfinite(a).all():
        raise ValueError('坐标格式无效，请重新选择镂空面或拖动位置。')
    return a.astype(float)


def _groups(mesh, mask, cos_angle):
    """Connected smooth patches, with a separate ID for each sharp edge."""
    pairs = mesh.face_adjacency
    pairs = pairs[mask[pairs].all(axis=1)]
    a, b = mesh.face_normals[pairs].transpose(1, 0, 2)
    pairs = pairs[np.einsum('ij,ij->i', a, b) >= cos_angle]
    size = len(mesh.faces)
    graph = coo_matrix((np.ones(len(pairs), bool), pairs.T), shape=(size, size))
    return connected_components(graph, directed=False)[1]


def _by_area(ids, mask, weights, limit):
    areas = np.bincount(ids[mask], weights=weights[mask])
    indices = np.argsort(-areas, kind='stable')[:limit]
    for idx in indices:
        if areas[idx] > _EPS:
            yield np.flatnonzero(mask & (ids == idx))


def _seeds(mesh, face, flats):
    if face is not None:
        if not isinstance(face, dict):
            raise ValueError('请在模型上重新选择一个面。')
        point = _vector(face.get('point'), (3,))
        direction = _vector(face.get('normal'), (3,))
        norm = np.linalg.norm(direction)
        if not 1.e-6 < norm < 1.e6:
            raise ValueError('选面法向无效，请重新选面。')
        dots = mesh.face_normals @ (direction / norm)
        # Match a picked triangle, never trust a caller-supplied cutting frame.
        tri = mesh.triangles
        hit = np.flatnonzero((dots > .8) & (tri.min(axis=1) <= point + .3).all(axis=1)
                             & (tri.max(axis=1) >= point - .3).all(axis=1))
        if len(hit):
            near = trimesh.triangles.closest_point(tri[hit], np.tile(point, (len(hit), 1)))
            dist = np.linalg.norm(near - point, axis=1)
            idx = (dist + .01 * (1. - dots[hit])).argmin()
            if dist[idx] <= .3:
                yield hit[idx]
                return
        raise ValueError('所选位置与当前模型表面不符，请重新点选。')
    for group in _by_area(flats, mesh.area_faces > _EPS, mesh.area_faces, 8):
        yield group[mesh.area_faces[group].argmax()]


def _projection(xy):
    """Projected union of adjacent mesh triangles, retaining holes."""
    if not len(xy):
        return shp.Polygon()
    polys = shp.polygons(xy)
    polys = polys[shp.area(polys) > 1.e-10]
    if not len(polys):
        return shp.Polygon()
    try:
        poly = shp.coverage_union_all(polys)
        if poly.is_valid:
            return poly
    except shp.errors.GEOSException:
        pass
    return shp.union_all(polys, grid_size=1.e-6)


def _polygons(geom):
    if geom.geom_type == 'Polygon':
        if geom.area > _EPS:
            yield geom
    elif hasattr(geom, 'geoms'):
        for sub in geom.geoms:
            yield from _polygons(sub)


def _surface_depth(xy, z, ids, point):
    """Depth on a curved wall at a probe in a projected cell, or no unique hit."""
    triangles = xy[ids]
    at = triangles[:, 0]
    a, b, p = triangles[:, 1] - at, triangles[:, 2] - at, point - at
    def det(x, y):
        return x[:, 0] * y[:, 1] - x[:, 1] * y[:, 0]
    area = det(a, b)
    with np.errstate(divide='ignore', invalid='ignore'):
        u, v = det(p, b) / area, det(a, p) / area
    hit = (np.abs(area) > 1.e-10) & (u >= -1.e-8) & (v >= -1.e-8) & (u+v <= 1.+1.e-8)
    if not hit.any():
        return None
    levels = z[ids[hit]]
    depths = (levels[:, 0] * (1-u[hit]-v[hit]) + levels[:, 1] * u[hit] + levels[:, 2] * v[hit])
    if np.ptp(depths) <= _EPS:
        return float(depths.mean())


def _through_panels(mesh, front, nearby, dots, xy, z, entry, data):
    """Partition the selected projection into continuous, ordered material stacks.

    Every contour must clear the boundaries of *each* layer. A wall's inner
    loops remain protected even when another wall covers that opening. A
    silhouette is never enough to infer a passage through a blind bore.
    """
    # A flat selection must not absorb a chamfer. Round tubes retain the same
    # limited normal cone used when growing their entry patch.
    threshold = math.cos(math.radians(30)) if data['curved'] else 1. - 1.e-5
    parallel = nearby & (np.abs(dots) >= threshold)
    groups = _groups(mesh, parallel, math.cos(math.radians(15)))
    pieces, blockers = [], []
    other = nearby.copy()
    for ids in _by_area(groups, parallel, np.abs(dots) * mesh.area_faces, 128):
        region = _projection(xy[ids])
        if region.area < 1 or not region.intersects(entry):
            continue
        for poly in _polygons(region):
            blockers.extend(shp.Polygon(ring) for ring in poly.interiors)
        pieces.append((region, float(z[ids].min()), float(z[ids].max()), dots[ids[0]] > 0, ids))
        other[ids] = False
    if not pieces:
        return
    # Reject overlapping shadows of side holes, fillets, steps and any
    # unclassified material. Do not use a coverage union for overlapping faces.
    if other.any():
        shadows = shp.polygons(xy[other])
        blockers.extend(shadows[shp.area(shadows) > 1.e-10])
    usable = entry.difference(shp.union_all(blockers, grid_size=1.e-6)) if blockers else entry
    if usable.is_empty or usable.area < 1:
        return

    # Noding the projected edges prevents a single cutter from straddling a
    # wall edge whose vertical faces have zero projected area.
    boundaries = [usable.boundary] + [p.boundary for p, *_ in pieces]
    lines = shp.union_all(boundaries, grid_size=1.e-6)
    cells = shp.polygonize(shp.get_parts(lines))
    for p in [usable, *(p for p, *_ in pieces)]:
        shp.prepare(p)
    zones = {}
    for cell in _polygons(cells):
        if cell.area < 1:
            continue
        probe = cell.representative_point()
        if not usable.covers(probe):
            continue
        indexes = [i for i, (p, *_) in enumerate(pieces) if p.covers(probe)]
        if not len(indexes) % 2:
            continue
        # On concentric curved skins the global depth intervals can overlap
        # even when a local ray crosses each layer unambiguously.
        if data['curved']:
            pt = np.array(probe.coords[0])
            last = _surface_depth(xy, z, np.flatnonzero(front), pt)
            hits = {i: _surface_depth(xy, z, pieces[i][4], pt) for i in indexes}
            if last is None or None in hits.values():
                continue
        else:
            last = float(z[front].max())
            hits = {i: pieces[i][1] for i in indexes}
        stack = tuple(sorted(indexes, key=hits.get))
        # Inward sweep starts inside the selected skin. Exit, re-enter, exit...
        # The actual split must subsequently reproduce this whole stack.
        for j, i in enumerate(stack):
            if pieces[i][3] != bool(j % 2) or hits[i] <= last + _EPS:
                break
            last = hits[i] if data['curved'] else pieces[i][2]
        else:
            zones.setdefault(stack, []).append(cell)

    ranked = sorted(zones.items(), key=lambda item: (-len(item[0]), -sum(c.area for c in item[1])))
    for stack, cells in ranked[:9]:
        layers = (len(stack) + 1) // 2
        outer = pieces[stack[-1]][2]
        # Air between walls contributes no removed volume. The thickness bound
        # uses the deepest exit and nearest entry on each traversed wall.
        material = sum(pieces[i][2] for i in stack[::2]) - sum(pieces[i][1] for i in stack[1::2])
        yield shp.union_all(cells), dict(data, depth=float(z.max())+_OVER, thickness=outer,
                                         materialDepth=material, through=True, throughAll=True, layers=layers)


def _surfaces(mesh, seed, flats, depth, web, *, through_all=False):
    """Yield safe through-cut regions and, if requested, blind pockets."""
    n = np.asarray(mesh.face_normals[seed])
    dots = mesh.face_normals @ n
    front = (flats == flats[seed]) & (dots > 1. - 1.e-5)
    # Grow locally on a curve. Keep a broad flat face separate from its fillets.
    allowed = dots >= math.cos(math.radians(30))
    smooth = _groups(mesh, allowed, math.cos(math.radians(15)))
    near = (smooth == smooth[seed]) & allowed
    curved = mesh.area_faces[near].sum() > 1.5 * mesh.area_faces[front].sum()
    if curved:
        front = near
    # A deterministic, right-handed frame keeps drag coordinates stable.
    u = np.eye(3)[0 if abs(n[0]) < .9 else 1]
    u = u - n * (n @ u)
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    frame = np.stack((u, v, n))
    local = mesh.vertices @ frame.T
    vertices = local[mesh.faces[front].ravel()]
    low, high = vertices.min(axis=0), vertices.max(axis=0)
    origin = (low + high) / 2
    origin[2] = high[2]
    tri = (local - origin)[mesh.faces]
    xy, z = tri[:, :, :2], -tri[:, :, 2]
    entry = _projection(xy[front])
    if entry.area < 1:
        return
    # Align long oblique strips to the lattice. Applying the same change to
    # the frame and every projection keeps all dimensions in physical mm.
    oriented = entry.minimum_rotated_rectangle
    if oriented.area < .8 * entry.envelope.area:
        edges = np.diff(np.asarray(oriented.exterior.coords), axis=0)
        dx, dy = edges[np.argmax(np.linalg.norm(edges, axis=1))]
        rotation = np.array([[dx, dy], [-dy, dx]]) / np.hypot(dx, dy)
        if dx < 0:
            rotation *= -1
        u, v = rotation @ frame[:2]
        xy = xy @ rotation.T
        entry = _projection(xy[front])
    xymin, xymax = np.array(entry.bounds).reshape(2, 2)
    lower, upper = z.min(axis=1), z.max(axis=1)
    nearby = ((xy.min(axis=1) < xymax + _EPS).all(axis=1)
              & (xy.max(axis=1) > xymin - _EPS).all(axis=1)
              & ~front & (upper > -_OVER - _EPS))
    data = dict(origin=(origin @ frame).tolist(), u=u.tolist(), v=v.tolist(),
                normal=n.tolist(), curved=bool(curved), axis='XYZ'[np.argmax(abs(n))],
                face=dict(normal=n.tolist(), point=mesh.triangles_center[seed].tolist()))
    if through_all:
        yield from _through_panels(mesh, front, nearby, dots, xy, z, entry, data)
        return
    opposite = nearby & (dots < -.45) & (upper > .1)
    backs = _groups(mesh, opposite, math.cos(math.radians(22)))

    def screen(region, distance, exit_mask, blind):
        # Include hidden cross-drillings, counterbores, enclosed cavities,
        # ribs, and any further wall the tool would enter behind the exit.
        limit = distance + (web - _EPS if blind else _OVER + _EPS)
        hit = nearby & ~exit_mask & (lower < limit)
        if hit.any():
            shadow = _projection(xy[hit])
            region = region.difference(shadow)
        parts = list(_polygons(region))
        if parts:
            return shp.union_all(parts)

    for group in _by_area(backs, opposite, -dots * mesh.area_faces, 8):
        region = entry.intersection(_projection(xy[group]))
        if region.area < 1:
            continue
        end = float(upper[group].max())
        if depth is not None and depth < end - _EPS:
            continue
        # A request ending exactly on the back face is a through-cut.
        distance = max(depth or 0., end + _OVER)
        backing = np.zeros(len(tri), bool)
        backing[group] = True
        usable = screen(region, distance, backing, False)
        if usable is not None:
            yield usable, dict(data, depth=distance, thickness=end, through=True)
    if depth is not None:
        # A blind cut needs a full residual web under the floor. Reject
        # surfaces that recede past the cutter before reaching the material.
        usable = screen(entry, depth, np.zeros(len(tri), bool), True)
        if usable is not None:
            shallow = _projection(xy[front & (upper > depth - .1)])
            usable = usable.difference(shallow)
            if usable.area > 1:
                yield usable, dict(data, depth=depth, thickness=depth, through=False)


@lru_cache(maxsize=256)
def _template(kind, size, fillet, turn):
    wire, _, radius = _profile(kind, size, fillet, turn)
    coords = np.array([pt.toTuple()[:2] for pt in wire.sample(.01)[0]])
    polygon = shp.Polygon(coords)
    if not polygon.is_valid or polygon.area < _EPS:
        raise ValueError('无法生成有效的镂空图形，请调整圆角或尺寸。')
    if not polygon.exterior.is_ccw:
        coords = coords[::-1]
    return coords, polygon.area, radius


def _candidates(region, cell, margin, gap):
    lo, hi = np.array(region.bounds).reshape(2, 2)
    pad = cell / 2 + margin
    pitch = cell + gap
    available = hi - lo - 2 * pad
    count = np.floor((available + _EPS) / pitch).astype(int) + 1
    if min(count) < 1:
        return
    slack = available - (count - 1) * pitch
    # Sample the lattice before materialising it, including on very large CAD faces.
    total = int(count[0]) * int(count[1])
    idx = np.linspace(0, total - 1, min(6 * _MAX_CUTS, total), dtype=int)
    grid = lo + pad + np.column_stack([idx % count[0], idx // count[0]]) * pitch
    for shift in ((.5, .5), (0., .5), (.5, 0.), (1., .5), (.5, 1.)):
        points = grid + slack * shift
        cells = shp.box(*(points - pad + 1.e-7).T, *(points + pad - 1.e-7).T)
        valid = shp.covers(region, cells)
        if valid.any():
            yield points[valid]
        if valid.all():
            break


def _choose(region, params, data, budget, web, config):
    kinds, fillets, margin, gap, size = params
    depth = data.get('materialDepth', data['thickness'])
    scale = np.ptp(np.array(region.bounds).reshape(2, 2), axis=0)
    # Thickness alone can overestimate web widths on narrow brackets.
    span = min(scale.min(), 2 * region.area / max(region.length, _EPS))
    margin = margin or round(max(web, min(5., .5 * depth, .2 * span)), 2)
    gap_min = gap or round(max(web, min(4., .35 * depth, .2 * span)), 2)
    target = min(32., max(3., min(depth * 1.25, .6 * span), math.sqrt(region.area / 80)))
    need = max([((r or 0) + (.011 if k != 'slot' else 0)) / _LIMIT[k]
                for k, r in fillets.items()] + [2.4])
    sizes = [size] if size else sorted({round(target * s * 2) / 2
                for s in (.35, .5, .7, .85, 1., 1.25, 1.6)} | {math.ceil(need * 10) / 10})
    manual = config.get('centers')
    if manual is not None:
        if not isinstance(manual, list) or not len(kinds) <= len(manual) <= _MAX_CUTS or not size:
            raise ValueError('拖动的位置数量或尺寸无效，请重新推荐。')
        pts = _vector(manual, (len(manual), 2))
        return pts, size, margin, gap_min, bool(config.get('turn'))
    best, score = None, -math.inf
    shp.prepare(region)
    midpoint = np.array(region.centroid.coords[0])
    for width in sizes:
        if not size and not need <= width <= 500:
            continue
        height = width * max(_HEIGHT[k] for k in kinds)
        areas = [_template(k, width, fillets.get(k), False)[1] for k in kinds]
        totals = np.cumsum(np.resize(areas, _MAX_CUTS))
        max_n = int(np.searchsorted(totals, budget, side='right'))
        if max_n < len(kinds):
            continue
        spacings = [gap_min]
        if not gap:
            pitch = math.sqrt((width - height)**2 + 4 * region.area / max_n)
            optimal = round((pitch - width - height) / 2, 2)
            if gap_min < optimal <= 500:
                # Try a centered grid between dense packing and the budget pitch.
                # This avoids dropping isolated cells just to satisfy the area cap.
                spacings.extend((round((gap_min + optimal) / 2, 2), optimal))
        turns = [config['turn']] if 'turn' in config else ([False] if 'circle' in kinds else [False, True])
        for turn in turns:
            cell = np.array([height, width] if turn else [width, height])
            for spacing in spacings:
                for grid in _candidates(region, cell, margin, spacing):
                    count = min(max_n, len(grid))
                    if count < len(kinds):
                        continue
                    idx = np.floor((np.arange(count) + .5) * len(grid) / count).astype(int)
                    pts = grid[idx]
                    balance = np.linalg.norm((pts.mean(axis=0) - midpoint) / scale)
                    value = (totals[count-1] / budget - .075 * abs(math.log(width / target))
                             - .29 * (1 - count / len(grid)) - .3 * balance - .0008 * count)
                    if value > score + 1.e-8:
                        # A roomy candidate pitch is not a user constraint.
                        # Keep the selected minima for subsequent manual drags.
                        best = pts, width, params[2] or web, params[3] or web, turn
                        score = value
    return best


def _report(region, data, params, choice, config, fraction, budget, volume):
    kinds, fillets = params[:2]
    points, size, margin, gap, turn = choice
    order = [kinds[i % len(kinds)] for i in range(len(points))]
    profiles = {k: _template(k, size, fillets.get(k), turn) for k in kinds}
    loops = [(profiles[k][0] + point).tolist() for k, point in zip(order, points)]
    holes = np.array([shp.Polygon(loop) for loop in loops])
    clearance = float(shp.distance(region.boundary, holes).min())
    if not shp.covers(region, holes).all() or clearance < margin - _EPS:
        raise ValueError('镂空越界或过于靠近孔位、台阶及内部结构，请移回可用区域并保留边距。')
    i, j = np.triu_indices(len(holes), k=1)
    if (shp.distance(holes[i], holes[j]) < gap - _EPS).any():
        raise ValueError('镂空图形间距不足，请将图形分开并保留筋宽。')
    area = float(shp.area(holes).sum())
    if area > budget + _EPS:
        raise ValueError('镂空超出当前强度档的面积或体积上限，请减少图形或减小尺寸。')
    outlines = [list(map(list, ring.coords)) for polygon in _polygons(region)
                for ring in (polygon.exterior, *polygon.interiors)]
    radii = {k: p[2] for k, p in profiles.items()}
    settings = dict(shapes=kinds, size=size, margin=margin, gap=gap, turn=turn,
                    fillet={k:r for k,r in radii.items() if k in _LIMIT},
                    strength=config.get('strength', 'balanced'), face=data['face'],
                    panel=data['panel'])
    if config.get('depth') not in (None, '', 'auto'):
        settings['depth'] = data['depth']
    if data.get('throughAll'):
        settings['throughAll'] = True
    # Keep the actual grid, not just the minimum spacing: reopening must
    # reproduce even sparse automatic patterns exactly, without another search.
    settings['centers'] = points.tolist()
    warnings = ['已检查留边、筋宽和预计减重上限。未做受力仿真，请复核载荷、安装面、密封及走线。']
    if data['curved']:
        warnings.append('曲面按局部切平面投影，切口方向一致，请复核背面出口。')
    if not data['through']:
        warnings.append('已按指定深度保留底壁，本次镂空未贯穿。')
    if data.get('throughAll'):
        warnings.append(f"沿选面内法线贯穿 {data['layers']} 层材料。请核对内部空腔、背面出口和密封要求。")
    return dict(data, kinds=order, count=len(points), counts=dict(Counter(order)),
                centers=points.tolist(), loops=loops, outlines=outlines, radii=radii,
                turn=turn, size=size, margin=margin, gap=gap, maxFraction=fraction,
                strength=settings['strength'], regionArea=region.area, clearance=clearance,
                removedPct=round(100 * area * data.get('materialDepth', data['thickness']) / volume, 2),
                areaPct=round(100 * area / region.area, 2), warnings=warnings, config=settings)


def plan(mesh, config):
    """Return a JSON-serializable face layout without modifying the input."""
    params = _settings(config)
    strength = config.get('strength', 'balanced')
    if not isinstance(strength, str) or strength not in _STRENGTH:
        raise ValueError('请选择有效的强度档位。')
    fraction, web = _STRENGTH[strength]
    if any(p is not None and p < web for p in params[2:4]):
        raise ValueError(f'当前强度档的最小留边和筋宽为 {web:g} mm，请增大留边或间距。')
    depth = _number(config.get('depth'), '切入深度', .2)
    through_all = config.get('throughAll', False)
    if type(through_all) is not bool or (through_all and depth is not None):
        raise ValueError('贯穿全部必须使用自动深度。指定切入深度时请关闭贯穿全部。')
    if 'turn' in config and not isinstance(config['turn'], bool):
        raise ValueError('请重新选择图形方向。')
    if not isinstance(mesh, trimesh.Trimesh) or not mesh.is_volume:
        raise ValueError('镂空需要封闭且法向一致的实体网格，请先修复模型。')
    volume = float(mesh.volume)
    flats = _groups(mesh, mesh.area_faces > _EPS, 1. - 1.e-8)
    panel = config.get('panel')
    if panel is not None and (type(panel) is not int or not 0 <= panel <= 8):
        raise ValueError('镂空区域编号无效，请重新点选表面。')
    best = None
    score = (0, -math.inf)
    for seed in _seeds(mesh, config.get('face'), flats):
        for idx, (region, data) in enumerate(_surfaces(mesh, seed, flats, depth, web,
                                                     through_all=through_all)):
            if panel is not None and panel != idx:
                continue
            if through_all and data['layers'] < score[0]:
                # Through panels are ordered by number of complete walls.
                # A broad solid rim must not displace a feasible multi-wall cut.
                break
            data['panel'] = idx
            budget = fraction * min(region.area, volume / data.get('materialDepth', data['thickness']))
            choice = _choose(region, params, data, budget, web, config)
            if choice is None and (params[2] is None or params[3] is None):
                minimal = (*params[:2], params[2] or web, params[3] or web, params[4])
                choice = _choose(region, minimal, data, budget, web, config)
            if choice is not None:
                # An explicit pick can have several valid panels. A manual
                # centre over a hollow wall may miss the outer rim but fit
                # the next panel. Never switch the selected face or panel.
                if (panel is None and config.get('face') is not None and config.get('centers') is not None
                        and not shp.covers(region, shp.points(choice[0])).all()):
                    continue
                report = _report(region, data, params, choice, config, fraction, budget, volume)
                if panel is not None or config.get('centers') is not None:
                    return report
                # Prefer broad, shallow walls, avoiding long drilled tunnels.
                value = report['areaPct'] * region.area / (1. + data['thickness'] / 20.)
                rank = (data.get('layers', 1), value)
                if rank > score:
                    best, score = report, rank
                if report['removedPct'] >= fraction * 85:
                    return best
    if best is not None:
        return best
    if through_all:
        raise ValueError('贯穿路径越界、靠近原孔或无法确认每层边缘。请减小图形、换面或关闭贯穿全部。')
    if config.get('centers') is not None:
        raise ValueError('镂空越界或位置不适用，请将图形移回所选面的可用区域。')
    raise ValueError('所选面缺少连续壁厚或空间不足。请换面、减小图形尺寸或指定较浅的切入深度。')
