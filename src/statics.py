"""PBS single-part linear static screening. Units: mm, N, MPa.

An ideal solid on a regular voxel grid. No slicer settings, bead geometry,
layer failure, contact, safety certification or printer paths are inferred.
"""
from pathlib import Path
import json
import math
import os
import subprocess
import sys
import tempfile

import numpy as np

SIDES = ('-X', '+X', '-Y', '+Y', '-Z', '+Z')
CORNERS = np.array([[i, j, k] for i in range(2) for j in range(2) for k in range(2)])
MAX_CELLS = 8192


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def read_params(inputs):
    fixed, load = inputs.get('fixed'), inputs.get('load')
    need(fixed in SIDES and load in SIDES and fixed != load, '请选择不同的固定面和载荷面。')
    force = inputs.get('force')
    need(isinstance(force, list) and len(force) == 3, '请填写 X、Y、Z 三个方向的力。')
    e, nu = inputs.get('e'), inputs.get('nu')
    need(all(type(v) in (int, float) and math.isfinite(v) for v in [e, nu, *force]),
         '材料参数和力必须为有限数值。')
    need(0 < e <= 1e7 and -0.9 < nu < 0.49, '弹性模量须为正，泊松比须在 −0.9 与 0.49 之间。近不可压材料不适用。')
    need(0 < math.hypot(*force) <= 1e7, '合力须大于 0 且不超过本工具数值范围。')
    return fixed, load, np.array(force, dtype=float), float(e), float(nu)


def grid_shape(size, detail):
    need(detail in ('regular', 'dense'), '请选择常规或细化网格。')
    span = min(54, int((MAX_CELLS / np.prod(size / size.max())) ** (1/3)))
    if detail == 'regular':
        span = int(span * .8)
    while span >= 8:
        shape = np.maximum(4, 2 * np.rint(.5 * span * size / size.max()).astype(int))
        if np.prod(shape) <= MAX_CELLS:
            break
        span -= 1
    step = size / shape
    need(span >= 8 and step.max() / step.min() <= 6,
         '零件过于细长或薄，当前体素网格无法可靠描述，请改用专业有限元软件。')
    return shape


def solid_grid(mesh, shape):
    # Slice closed triangle surfaces at cell centres. Unlike flood-fill,
    # even an enclosed void is retained if the grid resolves it.
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkPolyData, vtkCellArray
    from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray, vtk_to_numpy
    from vtkmodules.vtkImagingStencil import vtkPolyDataToImageStencil, vtkImageStencilToImage
    from scipy.ndimage import label
    from shapely import STRtree, points, polygons
    dims = np.array(shape, dtype=int)
    h = mesh.extents / dims
    origin = mesh.bounds[0] + h * .5
    p = vtkPoints()
    p.SetData(numpy_to_vtk(np.asarray(mesh.vertices), deep=True))
    tris = vtkCellArray()
    tris.SetData(3, numpy_to_vtkIdTypeArray(np.asarray(mesh.faces).ravel(), deep=True))
    surface = vtkPolyData()
    surface.SetPoints(p)
    surface.SetPolys(tris)
    raster = vtkPolyDataToImageStencil()
    raster.SetInputData(surface)
    raster.SetOutputSpacing(*h)
    raster.SetOutputOrigin(*origin)
    raster.SetOutputWholeExtent(0, dims[0]-1, 0, dims[1]-1, 0, dims[2]-1)
    binary = vtkImageStencilToImage()
    binary.SetInputConnection(raster.GetOutputPort())
    binary.SetInsideValue(1)
    binary.SetOutsideValue(0)
    binary.SetOutputScalarTypeToUnsignedChar()
    binary.Update()
    vox = vtk_to_numpy(binary.GetOutput().GetPointData().GetScalars()).reshape(tuple(dims), order='F')
    cells = np.argwhere(vox)
    need(8 <= len(cells) <= MAX_CELLS and label(vox)[1] == 1,
         '网格为空、断开或过密。请改用单个连续实体，或调整网格精度。')
    vol = float(len(cells) * np.prod(h))
    delta = abs(vol / mesh.volume - 1)
    need(delta <= .18, '体素体积与实体偏差超过 18%，已停止。薄壁和小孔请改用贴体网格分析。')
    # Only use actual planar patches on the six bounding planes. An extreme
    # point of a cylinder or fillet must not turn into an artificial clamp.
    areas, faces = {}, {}
    for s, side in enumerate(SIDES):
        axis, high = divmod(s, 2)
        uv = [k for k in range(3) if k != axis]
        idx = np.flatnonzero(cells[:,axis] == (dims[axis]-1 if high else 0))
        mask = np.all(np.abs(mesh.triangles[:,:,axis] - mesh.bounds[high,axis]) <= mesh.extents.max()*1e-6, axis=1)
        if not np.any(mask):
            continue
        flat = polygons(np.asarray(mesh.triangles[mask][:,:,uv]))
        xy = (origin + cells[idx]*h)[:,uv]
        hits, _ = STRtree(flat).query(points(xy), predicate='intersects')
        chosen = idx[np.unique(hits)]
        actual = float(mesh.area_faces[mask].sum())
        area = float(len(chosen)*np.prod(h[uv]))
        if len(chosen) and actual > 0 and abs(area / actual - 1) <= .3:
            faces[side] = chosen.tolist()
            areas[side] = [area, actual]
    return dict(cells=cells.tolist(), step=h.tolist(), dims=dims.tolist(), delta=float(delta),
                faces=faces, areas=areas, volume=vol)


def matrices(step, e, nu):
    """Full 2 x 2 x 2 integration of an eight-node linear hexahedron."""
    lam = e*nu / ((1+nu)*(1-2*nu))
    mu = e / (2*(1+nu))
    d = np.diag([2*mu]*3 + [mu]*3)
    d[:3,:3] += lam
    k = np.zeros((24,24))
    samples = []
    signs = CORNERS*2-1
    for xi in signs / math.sqrt(3):
        a = 1 + signs*xi
        dx, dy, dz = (signs * np.roll(a,1,axis=1) * np.roll(a,2,axis=1) / (4*step)).T
        b = np.zeros((6,24))
        b[0,0::3], b[1,1::3], b[2,2::3] = dx, dy, dz
        b[3,0::3], b[3,1::3] = dy, dx
        b[4,1::3], b[4,2::3] = dz, dy
        b[5,0::3], b[5,2::3] = dz, dx
        samples.append(d @ b)
        k += b.T @ d @ b * np.prod(step) / 8
    return k, samples


def solve(grid, params):
    from scipy.sparse import coo_matrix
    from scipy.sparse.linalg import cg, LinearOperator
    fixed, load, force, e, nu = params
    cells, h = np.array(grid['cells']), np.array(grid['step'])
    node_ids = np.ravel_multi_index((cells[:,None,:]+CORNERS).transpose(2,0,1), np.array(grid['dims'])+1)
    unique, indices = np.unique(node_ids, return_inverse=True)
    nodes = indices.reshape(-1,8).astype(np.int32)
    n = len(unique)

    def face_ids(side):
        need(side in grid['faces'], f'{side} 接触面未被两档网格稳定识别。请换面或细化网格。')
        axis, high = divmod(SIDES.index(side), 2)
        return nodes[grid['faces'][side]][:,CORNERS[:,axis] == high].ravel()

    held, pushed = np.unique(face_ids(fixed)), face_ids(load)
    need(not np.intersect1d(held, pushed).size, '固定与施力区域共用节点，请选择分离的两个外端面。')
    free = np.ones((n,3), dtype=bool)
    free[held] = False
    free = free.ravel()
    f = np.zeros((n,3))
    np.add.at(f, pushed, force / len(pushed))
    k, samples = matrices(h, e, nu)
    dofs = (3*nodes[:,:,None]+np.arange(3,dtype=np.int32)).reshape(-1,24)
    size = (n*3,n*3)
    # Limit transient assembly memory. All regular cells share one stiffness matrix.
    K = None
    for start in range(0,len(cells),1536):
        block = dofs[start:start+1536]
        a = coo_matrix((np.tile(k.ravel(),len(block)),
                       (block.repeat(24,axis=1).ravel(), np.tile(block,(1,24)).ravel())),shape=size).tocsr()
        K = a if K is None else K + a
    A = K[free][:,free]
    diag = A.diagonal()
    need(np.all(diag > 0), '刚度矩阵异常，无法求解。')
    inv = 1 / diag
    u = np.zeros(3*n)
    rhs = f.ravel()[free]
    u[free], status = cg(A, rhs, rtol=1e-8, atol=0, maxiter=2000,
                         M=LinearOperator(A.shape, matvec=lambda v: inv*v))
    need(status == 0 and np.isfinite(u).all(), '静力求解未收敛，请核对约束、薄壁与材料。')
    residual = K @ u - f.ravel()
    reaction = residual.reshape(n,3)[held].sum(axis=0)
    need(np.linalg.norm(reaction+force) < np.linalg.norm(force)*1e-5 and
         np.linalg.norm(residual[free]) < np.linalg.norm(rhs)*1e-6, '载荷平衡检查失败，结果不可用。')
    peak = np.zeros(len(cells))
    local = u[dofs]
    for op in samples:
        x,y,z,xy,yz,zx = (local @ op.T).T
        equiv = np.sqrt(.5*((x-y)**2+(y-z)**2+(z-x)**2) + 3*(xy**2+yz**2+zx**2))
        peak = np.maximum(peak, equiv)
    displacement = np.linalg.norm(u.reshape(n,3),axis=1)[nodes].max(axis=1)
    need(np.isfinite(peak).all() and displacement.max() > 0, '结果无效，请检查载荷大小。')
    return dict(nodes=n, reaction=reaction.tolist(), stress=float(peak.max()), travel=float(displacement.max()),
                stressMap=peak.tolist(), displacementMap=displacement.tolist())


def simulate(mesh, request):
    need(0 < len(mesh.faces) <= 300000 and mesh.is_volume and np.isfinite(mesh.vertices).all()
         and min(mesh.extents)>1e-4 and max(mesh.extents)<1e5, '只支持尺寸有效、闭合且法线一致的单个实体，最多 30 万个三角面。')
    # Multiple disconnected solids cannot be joined by contact in this model.
    if mesh.body_count > 1:
        shells = mesh.split(only_watertight=False)
        need(sum(x.volume > 0 for x in shells) == 1, '检测到多个实体，请先分开分析。')
    dims = grid_shape(mesh.extents, request.get('detail'))
    grid = solid_grid(mesh, dims)
    coarse = solid_grid(mesh, dims//2)
    grid['available'] = [s for s in SIDES if s in grid['faces'] and s in coarse['faces']]
    need(len(grid['available']) >= 2, '缺少两个可辨认的轴向平端面，请调整朝向或使用贴体有限元分析。')
    if request.get('mode') == 'preview':
        return grid
    need(request.get('mode') == 'solve', '分析类型无效。')
    params = read_params(request)
    basic = solve(coarse,params)
    result = solve(grid,params)
    result['change'] = {key: abs(result[key] - basic[key]) / max(result[key],1e-20)
                        for key in ('travel','stress')}
    result['coarse'] = {k:basic[k] for k in ('travel','stress')}
    result['work'] = request
    grid['result'] = result
    return grid


def _run(path,opts):
    # A separate worker for each shape avoids retaining the previous stiffness matrix.
    env = dict(os.environ, OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1', OMP_NUM_THREADS='1')
    try:
        isolated = '-I' if Path(sys.executable).with_name('python313._pth').exists() else '-s'
        run = subprocess.run([sys.executable,isolated,'-B','-X','utf8',__file__],
            input=json.dumps([str(path),opts]),capture_output=True,encoding='utf-8',
            timeout=70,env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except subprocess.TimeoutExpired:
        raise ValueError('计算超时，已停止本次分析，请选择常规网格。') from None
    need(run.returncode == 0 and run.stdout, '计算进程异常结束，请简化模型并检查可用内存。')
    result = json.loads(run.stdout)
    if result.get('error'):
        raise ValueError(result['error'])
    return result


def compare_cut(app,part,item,opts,current):
    import layout, geo
    from engine import safe
    # Reconstruct the same pose, preserving any accepted bore edits.
    with tempfile.TemporaryDirectory(prefix='pbs-static-') as tmp:
        orig = app.mesh(part)
        changes = [h for h in part['geo']['holes'] if h.get('delta') or h.get('target') is not None]
        if changes:
            orig = Path(tmp)/'bores.stl'
            geo.apply(safe(app.task,part['path']),orig,changes,label=part['name'])
        before = Path(tmp)/'baseline.stl'
        layout.pose(orig,item['face'],before,item.get('rotation'))
        ref = _run(before,opts)
    need(ref['dims']==current['dims'] and np.allclose(ref['step'],current['step'],rtol=1e-5),
         '外形边界已变，无法在同一网格下比较。')
    positions = lambda g,s: {tuple(g['cells'][i]) for i in g['faces'][s]}
    changed = any(positions(ref,s) != positions(current,s) for s in (opts['fixed'],opts['load']))
    need(not changed, '镂空改变了约束或载荷区域，无法直接比较。')
    diff = ref['volume']-current['volume']
    need(diff > 0 and set(map(tuple,current['cells'])).issubset(set(map(tuple,ref['cells']))),
         '网格未可靠分辨镂空差异，不能比较。请细化网格。')
    return dict(stress=ref['result']['stress'],travel=ref['result']['travel'],
                removed=diff/ref['volume'],change=ref['result']['change'])


def analyze(app, data):
    import safety
    need(app.p and app.p['key'] == data.get('key') and app.items, '请先排盘并选中具体零件。')
    safety.check_plan(app, geometry_only=True)
    item = next((i for t in app.items for i in t if i['id'] == data.get('itemId')),None)
    need(item, '当前零件不在盘中，请重新选择。')
    path = Path(item['path'])
    need(path.stat().st_size <= 16*1024*1024, '模型过大，请先简化网格。')
    digest = safety.digest(path)
    opts = {k:data.get(k) for k in ('mode','detail','fixed','load','force','e','nu')}
    if opts['mode'] == 'solve':
        need(data.get('meshId') == digest, '几何已变化，请重新选择端面。')
        read_params(opts)
    result = _run(path,opts)
    part = next(p for p in app.p['parts'] if p['id']==item['part'])
    result['hasCut'] = bool(part.get('cut'))
    if result['hasCut'] and opts['mode']=='solve':
        app.checked_cut(part,part['cut'])
        try:
            result['baseline'] = compare_cut(app,part,item,opts,result)
        except (ValueError, OSError, RuntimeError) as exc:
            result['baselineIssue'] = str(exc)[:220]
    safety.check_plan(app,geometry_only=True)
    result.update(meshId=digest,itemId=item['id'],name=item['name'],copy=item.get('copy',1))
    return result


if __name__ == '__main__':
    try:
        import trimesh
        source, cfg = json.load(sys.stdin)
        result = simulate(trimesh.load_mesh(source,file_type='stl'), cfg)
        print(json.dumps(result,ensure_ascii=True,allow_nan=False))
    except Exception as exc:
        print(json.dumps({'error':str(exc)[:240] or '网格或求解失败。'}))
