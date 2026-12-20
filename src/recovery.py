"""Operator-requested recovery of failed parts. Originals stay in the job."""
from pathlib import Path
import json
import math
import os
import re
import secrets
import shutil
import subprocess

import importer


def mark(part, error):
    """Recognise both current and pre-upgrade multibody analysis failures."""
    found = re.search(r'(?:STEP|STL)\s*含\s*(\d+)\s*个实体', str(error))
    if not part.get('bodyCount') and found and int(found[1]) > 1:
        part['bodyCount'] = int(found[1])


def _shells(mesh):
    if mesh.body_count < 2:
        return []
    bodies = mesh.split(only_watertight=False, repair=False)
    # An inner void is a negative shell. Never turn it into another printed solid.
    if not all(b.is_volume for b in bodies):
        return []
    return bodies


def check_mesh(part, source, mesh):
    if Path(source).suffix.lower() != '.stl' or (part.get('recovery') or {}).get('kind') == 'group':
        return
    if isinstance(mesh, (str, Path)):
        import geo
        mesh = geo._validated_mesh(mesh)
    count = len(_shells(mesh))
    if count > 1:
        part['bodyCount'] = count
        raise ValueError(f'STL 含 {count} 个实体，请选择合并或拆分后分析。')


def _job(app, data):
    if not app.p or not app.task or data.get('key') != app.p['key'] or app.task.name != app.p['key']:
        raise ValueError('任务已切换，请重新选择零件。')
    return {p['id']: p for p in app.p['parts']}


def _source(app, path):
    src = Path(path).resolve()
    if not src.is_relative_to(app.task.resolve()) or src.suffix.lower() not in importer.NEUTRAL:
        raise ValueError('文件不在当前任务中，或不是 STEP / STL。')
    if not src.is_file() or not src.stat().st_size:
        raise ValueError('未找到可交接的模型文件，请检查原件或导入 STEP。')
    return src


def _touches(bodies):
    """AABB broad phase. Completely separate shells need no expensive CSG."""
    for i, body in enumerate(bodies):
        lo, hi = body.bounds
        for other in bodies[:i]:
            a, b = other.bounds
            if (hi >= a).all() and (b >= lo).all():
                return True
    return False


def _faceted(body, cq):
    faces = [cq.Face.makeFromWires(cq.Wire.makePolygon(tri.tolist(), close=True))
             for tri in body.triangles]
    shell = cq.Shell.makeShell(faces)
    if shell.ShapeType() != 'Shell' or not shell.Closed():
        raise ValueError('STL 面片无法缝合成封闭体，请拆分或换用 STEP。')
    solid = cq.Solid.makeSolid(shell)
    if not solid.isValid() or not math.isclose(solid.Volume(), body.volume, rel_tol=.001):
        raise ValueError('STL 体积校验不通过，请拆分或换用 STEP。')
    return solid


def _union(bodies):
    import cadquery as cq
    if not all(b.isValid() and b.Volume() > 0 for b in bodies):
        raise ValueError('存在无效实体，不能直接合并，请尝试拆分。')
    result = bodies[0].fuse(*bodies[1:])
    if not result.isValid() or not result.Solids():
        raise ValueError('布尔并集无效，请尝试拆分。')
    volumes = [b.Volume() for b in bodies]
    if not max(volumes) * .999 <= result.Volume() <= sum(volumes) * 1.001:
        raise ValueError('合并体积异常，请拆分核对。')
    # A boolean result must retain the original envelope even for distant solids.
    a = cq.Compound.makeCompound(bodies).BoundingBox()
    b = result.BoundingBox()
    if any(abs(getattr(a, k)-getattr(b, k)) > .01 for k in ('xmin','ymin','zmin','xmax','ymax','zmax')):
        raise ValueError('合并后外轮廓异常，请拆分核对。')
    return result


def _derive(src, folder, expected, mode, progress):
    import geo
    mesh = src.suffix.lower() == '.stl'
    if mesh:
        original = geo._validated_mesh(src)
        bodies = _shells(original)
    else:
        import cadquery as cq
        shapes = cq.importers.importStep(str(src)).vals()
        bodies = [b for item in shapes for b in item.Solids()]
    if len(bodies) != expected or len(bodies) < 2:
        raise ValueError('实体数量已变化，请先重新分析。')
    if mode == 'split':
        outputs = []
        for i, body in enumerate(bodies, 1):
            progress(f'拆分实体 {i} / {len(bodies)}')
            f = folder / (f'body_{i:03d}' + ('.stl' if mesh else '.step'))
            if mesh:
                body.export(str(f), file_type='stl')
            else:
                body.exportStep(str(f))
            if not f.is_file() or not f.stat().st_size:
                raise ValueError(f'第 {i} 个实体未能写出。')
            outputs.append(f)
        return 'split', outputs
    progress('计算多实体并集与相对位置')
    if mesh:
        if not _touches(bodies):
            f = folder / 'group.stl'
            shutil.copyfile(src, f)
            return 'group', [f]
        # Do not silently concatenate intersecting triangles. Faceted booleans
        # are very expensive, so fail explicitly on dense overlapping meshes.
        if len(original.faces) > 20000:
            raise ValueError('STL 碰撞范围内面片过多，请拆分或改用 STEP 合并。')
        import cadquery as cq
        bodies = [_faceted(b, cq) for b in bodies]
    combined = _union(bodies)
    single = len(combined.Solids()) == 1
    if single and not mesh:
        f = folder / 'union.step'
        combined.exportStep(str(f))
    else:
        # Disjoint solids stay on the same part in their original coordinate
        # frame. Do not fill gaps or add connecting material to an assembly.
        f = folder / 'combined.stl'
        triangulated = geo._print_mesh(combined, f)
        if not math.isclose(triangulated.volume, combined.Volume(), rel_tol=.005, abs_tol=.001):
            raise ValueError('合并网格的体积复核失败，请尝试拆分。')
    return ('union' if single else 'group'), [f]


def recover(app, data):
    """Replace one failed row only after the chosen operation has usable results."""
    import geo
    row = _job(app, data).get(data.get('id'))
    mode = data.get('mode')
    if row is None or mode not in ('merge','split'):
        raise ValueError('请选择多实体零件和处理方式。')
    mark(row, row.get('error', ''))
    count = row.get('bodyCount', 0)
    if count < 2 or not row.get('error'):
        raise ValueError('未检测到多实体分析错误，请先重新分析。')
    src = _source(app, row['path'])
    directory = (app.task / 'recovered').resolve()
    if not directory.is_relative_to(app.task.resolve()):
        raise ValueError('任务路径无效')
    folder = directory / secrets.token_hex(10)
    folder.mkdir(parents=True, exist_ok=False)
    try:
        with geo._LOCK:
            kind, files = _derive(src, folder, count, mode, app.progress)
        children = []
        warning = {
            'group': '实体不相连，按一件保留相对位置，没有填补间隙。请核对贴床、悬空和支撑，孔径需手动复核。',
            'union': '已做布尔并集，请核对内部配合和相交位置。',
            'split': '各实体独立排盘，每个实体沿用原件数量。请确认无需保持装配位置。'
        }[kind]
        for i, f in enumerate(files, 1):
            meta = dict(mode=mode, kind=kind, source=src.relative_to(app.task.resolve()).as_posix(),
                        count=count, index=i, warning=warning)
            part = {k:v for k,v in row.items() if k.startswith('material') or
                    k in ('config','source','qty','qty_source','plastic','infill','support','orientation')}
            label = f'实体 {i:02d}' if mode=='split' else ('组合' if kind=='group' else '合并')
            part.update(id=row['id'] if i==1 else 'p'+secrets.token_hex(10), recovery=meta,
                        name=row['name']+' · '+label, native='', path=str(f), state='print',
                        reason=warning, note=warning, selected=True)
            children.append(part)
        app.analyze(children, force=True)
        if not any(p.get('geo') and not p.get('error') for p in children):
            raise ValueError(children[0].get('error') or '未得到有效的打印几何。')
    except Exception as exc:
        # Keep the original STEP/STL and the recovery buttons available.
        row['error'] = ('合并' if mode=='merge' else '拆分')+'失败 · '+(str(exc) or type(exc).__name__)[:300]
        return
    parts = app.p['parts']
    index = parts.index(row)
    for p in children:
        if p.get('error'):
            p['selected'] = bool(row['selected'])
        elif warning not in p['geo']['warnings']:
            p['geo']['warnings'].append(warning)
    parts[index:index+1] = children
    app.reset_layout()


def _request_open(exe, files):
    """Ask Explorer's desktop to launch Studio outside the worker's kill-on-close job."""
    if os.name != 'nt':
        raise OSError('此功能需要 Windows 桌面。')
    import pythoncom
    import win32com.client
    import win32file
    # A file selected from a mapped drive is not a local application.
    if win32file.GetDriveType(exe.anchor) not in (2, 3):
        raise OSError('请选择本地安装的 Bambu Studio。')
    pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    try:
        # SWC_DESKTOP and SWFO_NEEDDISPATCH. No folder window needs to be open.
        desktop = win32com.client.Dispatch('Shell.Application').Windows().FindWindowSW(0,0,8,0,1)
        try:
            desktop.Document.Application.ShellExecute(
                str(exe), subprocess.list2cmdline([str(f) for f in files]), str(exe.parent), 'open', 1)
        finally:
            del desktop
    finally:
        pythoncom.CoUninitialize()


def _launch(app, files):
    """Launch the locally configured GUI with absolute filenames, no CLI actions."""
    exe = Path(app.pref.get('studio') or '')
    if not exe.is_absolute() or exe.name.lower()!='bambu-studio.exe' or not exe.is_file():
        return False, '未找到 Bambu Studio，请在设置中指定程序，或从副本目录手动导入。'
    exe = exe.resolve()
    if exe.name.lower() != 'bambu-studio.exe' or exe.is_relative_to(app.jobs.resolve()):
        return False, '请在设置中选择已安装的 Bambu Studio，不能使用任务内的可执行文件。'
    args = [str(exe), *map(str, files)]
    if len(subprocess.list2cmdline(args).encode('utf-16-le')) >= 65000:
        return False, '路径合计过长，请从副本目录分批导入。'
    try:
        _request_open(exe, files)
    except Exception as exc:
        return False, '无法启动 Bambu Studio，请从副本目录手动导入。'+str(exc)[:120]
    return True, '已请求 Bambu Studio 打开模型，请在软件中确认导入结果。'


def handoff(app, data):
    """Copy failed originals once per row. Never slice or send a print task."""
    from engine import newname
    parts = _job(app, data)
    ids = data.get('ids', [data.get('id')])
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i in parts for i in ids):
        raise ValueError('未找到要导出的待手动零件。')
    rows = [parts[i] for i in dict.fromkeys(ids)]
    if not all(p.get('error') or p.get('plan_error') for p in rows):
        raise ValueError('请只选择分析或排盘失败的待手动零件。')
    # Isolate a conversion retry from the job's pending/error state.
    retry = [dict(p) for p in rows if not p.get('path') and p.get('native') and not p.get('blocked')]
    if retry:
        if data.get('trust') is not True:
            raise ValueError('请先确认原生 CAD 来源，再调用 SOLIDWORKS 转换。')
        app.convert_pending(retry)
    attempts = {p['id']:p for p in retry}
    root = Path(app.pref['out']).resolve()
    if root.is_relative_to(app.jobs.resolve()):
        raise ValueError('请将输出目录设在任务副本以外。')
    out = root / ('待手动_Bambu_'+newname())
    created = False
    copied, failed = [], []
    for i, p in enumerate(rows, 1):
        app.progress(f'准备手动处理模型 {i} / {len(rows)} · '+p['name'])
        source = attempts.get(p['id'], p)
        try:
            if not source.get('path'):
                message = source.get('blocked') or source.get('error') or '原生件未转换'
                raise ValueError(str(message)+'。缺少可用模型，请先导出单件 STEP / STL。')
            src = _source(app, source['path'])
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', p['name']).strip(' .')[:60]
            file = out / f'{i:03d}_{name}{src.suffix.lower()}'
            if not created:
                out.mkdir(parents=True)
                created = True
            with src.open('rb') as raw, file.open('xb') as target:
                shutil.copyfileobj(raw, target)
            copied.append(dict(name=p['name'], file=file.name, qty=p['qty'],
                               reason=p.get('error') or p.get('plan_error')))
        except (ValueError, OSError) as exc:
            failed.append(dict(name=p['name'], reason=str(exc)[:350]))
    files = [item['file'] for item in copied]
    if not files:
        return dict(folder='', files=[], launched=False, message='没有可交给 Bambu Studio 的模型。', failed=failed)
    header = '待手动 · 每款一份源模型，未应用扩孔、镂空、排盘和打印设置。请复核数量与尺寸，未发送打印任务。'
    lines = [header] + [f"{x['file']} × {x['qty']} · {x['reason']}" for x in copied]
    lines.extend(f"未导出 {x['name']} · {x['reason']}" for x in failed)
    (out/'打印任务.txt').write_text('\n'.join(lines), 'utf-8-sig')
    (out/'核对记录.json').write_text(json.dumps(dict(mode='handoff', copied=copied, failed=failed),
                                             ensure_ascii=False, indent=2), 'utf8')
    launched, message = _launch(app, [out/f for f in files])
    return dict(folder=str(out), files=files, launched=launched, message=message+' '+header, failed=failed)
