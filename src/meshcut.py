"""Verify and subtract face-local perforations on closed triangle solids."""
import numpy as np
import trimesh
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient

_ENTRY = 0.05  # mm above the selected face's outermost point
_TOL = 1.e-5


def _profiles(loops, gap, margin, vertices):
    polygons = []
    low = vertices[:, :2].min(axis=0) + margin
    high = vertices[:, :2].max(axis=0) - margin
    for loop in loops:
        xy = np.asarray(loop, dtype=np.float64)
        if xy.ndim != 2 or xy.shape[1] != 2 or not np.isfinite(xy).all():
            raise ValueError('镂空轮廓坐标无效。')
        if len(xy) < 3 or len(polygons) >= 96:
            raise ValueError('每个轮廓至少需要三个顶点，每次最多 96 个。')
        p = Polygon(xy)
        if not p.is_valid or p.area < _TOL:
            raise ValueError('镂空轮廓自交或面积过小。')
        # The planner checks actual face edges, ribs and protected regions.
        # This cheap bound also catches frames translated off the body.
        if (xy < low - _TOL).any() or (xy > high + _TOL).any():
            raise ValueError('镂空超出零件边界或留边不足。')
        if any(p.distance(other) < max(_TOL, gap - _TOL) for other in polygons):
            raise ValueError('镂空相交或间距不足，请重新移动。')
        polygons.append(orient(p, sign=1.))
    if not polygons:
        raise ValueError('没有可用的镂空轮廓。')
    return polygons


def _checked_components(solid, backend):
    if solid.status() != backend.Error.NoError or solid.is_empty():
        raise ValueError('布尔运算没有得到封闭实体，已停止镂空。')
    bodies = solid.decompose()
    if not bodies or any(not np.isfinite(b.volume()) or b.volume() <= 0 for b in bodies):
        raise ValueError('镂空产生异常实体，请检查原始模型或更换位置。')
    return bodies


def _check_chips(chips, polygons, *, through_all=False, depth=None):
    # Each layer must produce a separate, full-footprint chip. Normal cuts
    # retain the one-chip rule, even when a caller requests a long depth.
    if not through_all and len(chips) != len(polygons):
        raise ValueError('镂空未完全落在所选壁面或穿过多层结构，请调整位置或深度。')
    intervals = [[] for _ in polygons]
    boxes = np.array([p.bounds for p in polygons])
    for chip in chips:
        bounds = np.array(chip.bounding_box())
        if not np.isfinite(bounds).all() or bounds[5] >= _ENTRY - _TOL:
            raise ValueError('镂空入口与其他结构干涉，请更换位置。')
        if through_all and (bounds[2] <= -depth + _TOL or bounds[5]-bounds[2] <= _TOL):
            raise ValueError('无法确认贯穿出口或材料层厚度。')
        xy_bounds = bounds[[0, 1, 3, 4]]
        matches = np.flatnonzero(np.max(np.abs(xy_bounds - boxes), axis=1) < _TOL)
        if len(matches) != 1:
            raise ValueError('镂空在零件边缘缺料，请重新选面或移动轮廓。')
        index = matches[0]
        p = polygons[index]
        intervals[index].append((bounds[2], bounds[5]))
        raw = chip.to_mesh64()
        xy = raw.vert_properties[raw.tri_verts, :2]
        a = xy[:, 1] - xy[:, 0]
        b = xy[:, 2] - xy[:, 0]
        area = np.maximum(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0], 0.).sum() * .5
        if abs(area - p.area) > max(_TOL, p.area * 1.e-6):
            raise ValueError('镂空覆盖已有孔槽或多层结构，请调整位置。')
    for stack in intervals:
        stack.sort()
        if not stack or (not through_all and len(stack) != 1):
            raise ValueError('镂空未完整覆盖所选材料，请调整位置。')
        if any(a[1]+_TOL >= b[0] for a,b in zip(stack, stack[1:])):
            raise ValueError('贯穿路径中的材料层重叠，无法可靠确认出口。')
    return [len(stack) for stack in intervals]


def _check_group(bodies, tools, limit, backend):
    # For a grouped file a large untouched part must not hide a cut that
    # removes too much of a smaller part, or the loss of a whole component.
    bounds = np.asarray(tools.bounding_box())
    for body in bodies:
        box = np.asarray(body.bounding_box())
        if (box[:3] > bounds[3:]).any() or (box[3:] < bounds[:3]).any():
            continue
        rest = body - tools
        if len(_checked_components(rest, backend)) != 1:
            raise ValueError('镂空将切断独立实体，请调整位置。')
        if rest.volume() < (1. - limit) * body.volume() - _TOL:
            raise ValueError(f'镂空去除单个实体的体积超过 {limit:.1%}，请减小尺寸。')


def cut(mesh, origin, u, v, normal, loops, depth=None, *, margin=0, gap=0, max_fraction=.32,
        through_all=False, return_layers=False):
    """Cut disjoint polygons in millimetres without modifying the input.

    origin lies at the outside of the selected patch. Positive depth goes
    along -normal, None goes through. faceplan checks local wall clearances
    before calling this function. These guards are not a load calculation.
    """
    try:
        import manifold3d as backend
    except ImportError as exc:
        raise ValueError('需要安装 manifold3d 才能执行选面镂空。') from exc

    try:
        if not isinstance(mesh, trimesh.Trimesh) or mesh.is_empty or not mesh.is_volume:
            raise ValueError('镂空需要封闭、法向一致的实体，请先修复网格。')
        origin = np.asarray(origin, dtype=float)
        frame = np.asarray([u, v, normal], dtype=float).T
        if (origin.shape != (3,) or frame.shape != (3, 3) or not np.isfinite(origin).all()
                or not np.allclose(frame.T @ frame, np.eye(3), atol=1.e-6, rtol=0.)):
            raise ValueError('所选面的坐标系无效。')
        margin, gap, limit = map(float, (margin, gap, max_fraction))
        if not np.isfinite([margin, gap, limit]).all() or min(margin, gap) < 0 or not 0 < limit <= 1:
            raise ValueError('镂空留边、间距或体积限制无效。')
        verts = (mesh.vertices - origin) @ frame
        if not np.isfinite(verts).all():
            raise ValueError('模型包含无效坐标。')
        through = -float(verts[:, 2].min()) + _ENTRY
        depth = through if depth is None else float(depth)
        if not np.isfinite(depth) or depth <= 0 or through <= _ENTRY:
            raise ValueError('镂空深度无效或所选面朝向错误。')
        if type(through_all) is not bool or (through_all and depth < through - _TOL):
            raise ValueError('贯穿全部必须使用完整投影深度。')
        depth = through if through_all else min(depth, through)
        polygons = _profiles(loops, gap, margin, verts)
        mirrored = np.linalg.det(frame) < 0
        faces = mesh.faces[:, ::-1] if mirrored else mesh.faces
        source = backend.Manifold(backend.Mesh64(
            vert_properties=np.ascontiguousarray(verts, dtype=np.float64),
            tri_verts=np.ascontiguousarray(faces, dtype=np.uint64)))
        before = _checked_components(source, backend)
        contours = [np.asarray(p.exterior.coords)[:-1] for p in polygons]
        section = backend.CrossSection(contours)
        tools = backend.Manifold.extrude(section, depth + _ENTRY).translate((0., 0., -depth))
        removed, result = source.split(tools)
        remaining = _checked_components(result, backend)
        if len(remaining) != len(before):
            raise ValueError('镂空将切断零件或移除独立实体，请调整位置。')
        if len(before) > 1:
            _check_group(before, tools, limit, backend)
        layers = _check_chips(_checked_components(removed, backend), polygons,
                              through_all=through_all, depth=depth)
        volume = float(source.volume())
        loss = float(removed.volume())
        if loss > volume * limit + _TOL:
            raise ValueError(f'镂空去除体积超过 {limit:.1%}，请缩小轮廓或增大间距。')
        if abs(volume - loss - result.volume()) > max(_TOL, volume * 1.e-7):
            raise ValueError('镂空前后体积校验失败。')
        raw = result.to_mesh64()
        vertices = raw.vert_properties[:, :3] @ np.linalg.inv(frame) + origin
        faces = raw.tri_verts[:, ::-1] if mirrored else raw.tri_verts
        out = trimesh.Trimesh(vertices, faces, process=False)
        if not out.is_volume or not np.isfinite(out.vertices).all():
            raise ValueError('镂空后网格未封闭，请调整轮廓或更换面。')
        return (out, layers) if return_layers else out
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f'所选面镂空失败，请检查轮廓、深度和原始网格。{exc}') from exc
