"""Isolated multibody and handoff regressions. No external CAD or slicer launched."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import os


def run(data):
    os.environ['SWPRINT_DATA'] = str(data)
    import cadquery as cq
    import trimesh
    import engine, recovery, importer
    app = engine.Engine()
    assert engine.DATA == data
    task = app.jobs / engine.newname()
    inputs = task / 'input'
    inputs.mkdir(parents=True)
    app.pref['out'] = str(data / '交接 副本')
    app.pref['studio'] = ''

    def prepare(file, count=2):
        p = dict(id='original', name='打印 支架', source=file.name, path=str(file),
                 material='PLA', material_source='BOM', state='print', qty=3, qty_source='BOM')
        job = dict(parts=[p], name='隔离测试', key=task.name, settings=engine.base_config())
        app.prepare(job, task)
        if count:
            assert p.get('error') and p.get('bodyCount') == count, p.get('error')
        p.update(infill=37, support='tree')
        return p

    def resolve(mode):
        app.action('recover', dict(key=task.name, id='original', mode=mode))
        return app.p['parts']

    def cad(distance):
        f = inputs / '多实体.step'
        one = cq.Workplane('XY').box(20, 8, 4).val()
        two = one.translate((distance, 0, 0))
        cq.Compound.makeCompound([one,two]).exportStep(str(f))
        return f

    for delta, kind in [(20, 'union'), (18, 'union'), (28, 'group')]:
        file = cad(delta)
        raw = file.read_bytes()
        before = prepare(file)
        before['selected'] = False
        result, = resolve('merge')
        assert result.get('recovery', {}).get('kind') == kind, result.get('error')
        assert abs(result['geo']['volume'] - 32*(20+min(delta,20))) < .01
        assert result['geo']['size'][0] == delta+20
        assert result['selected'] and result['id'] == before['id']
        assert result['qty'] == 3 and result['infill'] == 37 and result['support'] == 'tree'
        assert file.read_bytes() == raw and result['path'] != str(file)
        app.persist()
        app.action('open', {'which':task.name})
        app.action('analyze', dict(key=task.name, force=True))
        assert not app.p['parts'][0].get('error'), app.p['parts'][0].get('error')
    print('PASS touching, intersecting, separate CAD solids, forced recheck and persistence')

    before = prepare(file)
    with patch.object(recovery, '_union', side_effect=ValueError('模拟 CAD 并集失败')):
        result, = resolve('merge')
        assert result is before and result['bodyCount']==2 and '并集失败' in result['error']
        app.persist()
        app.action('open', {'which':task.name})
        assert app.p['parts'][0]['bodyCount']==2
    a, b = resolve('split')
    assert len({a['id'], b['id']}) == 2 and a['id'] == before['id']
    assert all(p['qty']==3 and p['infill']==37 and p['material']=='PLA' and p['selected'] for p in (a,b))
    assert all(p['geo']['size']==[20,8,4] and not p['native'] for p in (a,b))
    print('PASS failed merge followed by split, one row per body with original quantity')

    mesh = inputs/'打印 托盘.stl'
    part = trimesh.creation.box(extents=[20,8,4])
    for offset, mode in [((32,0,0),'split'), ((32,0,0),'merge'), ((12,2,1),'merge')]:
        trimesh.util.concatenate([part,part.copy().apply_translation(offset)]).export(mesh)
        prepare(mesh)
        rows = resolve(mode)
        assert all(r.get('geo') and not r.get('error') for r in rows), rows[0].get('error')
        if mode=='split':
            assert len(rows)==2 and all(p['geo']['volume']==640 for p in rows)
        else:
            assert len(rows)==1
            assert abs(rows[0]['geo']['volume']-(1280-(144 if offset[1] else 0)))<.01
    inner = trimesh.creation.box(extents=[12,4,2])
    inner.invert()
    trimesh.util.concatenate([part,inner]).export(mesh)
    enclosed = prepare(mesh,0)
    assert not enclosed.get('error') and not enclosed.get('bodyCount')
    print('PASS separate and overlapping STL shells, no splitting inner voids')

    before=prepare(file)
    other = dict(before,id='other',path='',native='bad.SLDPRT',blocked='缺少可信的装配引用')
    app.p['parts'].append(other)
    command=dict(key=task.name,ids=['original','other','original'])
    result=recovery.handoff(app,command)
    assert len(result['files'])==len(result['failed'])==1 and not result['launched']
    directory=Path(result['folder'])
    assert (directory/result['files'][0]).read_bytes()==file.read_bytes()
    log=json.loads((directory/'核对记录.json').read_text('utf8'))
    assert log['copied'][0]['qty']==3 and '缺少' in log['failed'][0]['reason']
    fake=data/'bambu-studio.exe'
    fake.touch()
    app.pref['studio']=str(fake)
    before.update(error='',plan_error='超出热床限制')
    with patch.object(recovery, '_request_open') as launch:
        result=recovery.handoff(app,command)
        assert result['launched'] and before['plan_error']
        launch.assert_called_once_with(fake,[Path(result['folder'])/result['files'][0]])
    with patch.object(recovery, '_request_open',side_effect=OSError('模拟无法启动')):
        result=recovery.handoff(app,command)
        assert not result['launched'] and result['files'] and '无法启动' in result['message']
    outside=data/'other.step'
    outside.write_bytes(b'not part of this job')
    before['path']=str(outside)
    with patch.object(recovery, '_request_open') as launch:
        result=recovery.handoff(app,command)
        assert not result['folder'] and len(result['failed'])==2 and not launch.called
    other.pop('blocked')
    (inputs/'bad.SLDPRT').touch()
    with patch.object(importer,'_sw_job',return_value=[dict(id='other',path=str(file))]) as convert:
        try:
            recovery.handoff(app,command)
        except ValueError as exc:
            assert '确认' in str(exc)
        else:
            raise AssertionError('SOLIDWORKS trust was not gated')
        convert.assert_not_called()
        app.pref['studio']=''
        result=recovery.handoff(app,dict(command,trust=True))
        assert result['files'] and other['path']=='' and other['error']
        convert.assert_called_once()
    print('PASS manual Bambu handoff, partial errors, missing app, guarded conversion, original files unchanged')


if __name__ == '__main__':
    with TemporaryDirectory(prefix='pbs-recovery-') as tmp:
        run(Path(tmp))
