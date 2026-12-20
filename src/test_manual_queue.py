"""Exercise analysis and plate failures in an isolated task. No SOLIDWORKS or slicer."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import os
import time


def main(data):
    os.environ['SWPRINT_DATA'] = str(data)
    import engine, geo, importer, layout, trimesh
    assert engine.DATA == data
    app = engine.Engine()
    task = app.jobs / engine.newname()
    source = task / 'input'
    source.mkdir(parents=True)

    def box(name, size=(35, 21, 7)):
        path = source / (name + '.stl')
        trimesh.creation.box(size).export(path)
        return str(path)

    def part(name, path='', state='print', **extra):
        return dict(id=name, name=name, source=name, material_source='测试',
                    path=path, state=state, reason='待复核', qty=1, **extra)

    def run(op, **args):
        # Use the same asynchronous path as the UI, including automatic persistence.
        app.start(op, dict(key=task.name, **args))
        deadline = time.monotonic() + 20
        while app.status['busy']:
            assert time.monotonic() < deadline, app.status
            time.sleep(.01)
        assert not app.status['error'], app.status

    def skip(*names):
        updates = {}
        for p in app.p['parts']:
            if p['id'] in names:
                updates[p['id']] = dict(selected=False, **{k:p[k] for k in ('qty','infill','orientation','support')})
        return updates

    def rows():
        return {p['id']:p for p in app.p['parts']}

    def manual():
        return {k for k,p in rows().items() if p.get('error') or p.get('plan_error')}

    def planned():
        return [i['part'] for tray in app.items for i in tray]

    (source / 'sw.sldprt').touch()
    records = [
        part('ok', box('ok')),
        part('sw', native='sw.sldprt'),
        part('bad', str(source / 'bad.stl')),
        part('untouched', box('untouched'), state='review'),
        part('blocked', state='review', blocked='请提供单件 STEP'),
    ]
    job = dict(key=task.name, name='测试', settings=engine.base_config(), parts=records)
    app.prepare(job, task)
    assert manual() == {'bad'}
    with patch.object(importer, '_sw_job', side_effect=RuntimeError('模拟会话超时')):
        run('prepare3d', id='sw', trust=True)
    assert rows()['sw']['error'] == '模拟会话超时'
    with patch.object(importer, '_sw_job', return_value=[]):
        run('analyze', trust=True)
    assert '未返回' in rows()['sw']['error'] and manual() == {'bad','sw'}
    run('analyze', id='blocked', reselect=True)
    assert not rows()['blocked']['selected'] and rows()['blocked']['error'] == '请提供单件 STEP'
    run('plan', updates=skip('bad','sw'))
    assert planned() == ['ok'] and manual() == {'bad','sw','blocked'}
    assert 'geo' not in rows()['untouched']
    run('open', which=task.name)
    assert manual() == {'bad','sw','blocked'} and not rows()['sw']['selected']
    assert rows()['blocked']['state'] == 'review'
    box('bad')
    run('analyze', id='bad')
    assert not rows()['bad']['selected'] and manual() == {'sw','blocked'}
    with patch.object(importer, '_sw_job', return_value=[dict(id='sw',path=box('converted'))]):
        run('analyze', id='sw', reselect=True, trust=True)
    assert rows()['sw']['selected'] and manual() == {'blocked'}
    print('PASS conversion, missing worker result, manual queue, explicit retry, opt-in selection')

    # A failed recheck can leave old geometry for display. Reopening must not clear the error.
    with patch.object(geo, 'scan', side_effect=ValueError('模拟复检失败')):
        run('analyze', id='sw', force=True, reselect=True, updates=skip('sw'))
    run('open', which=task.name)
    assert rows()['sw']['error'] == '模拟复检失败' and not rows()['sw']['selected']
    run('analyze', id='sw', reselect=True)
    assert rows()['sw']['selected'] and manual() == {'blocked'}
    print('PASS prior geometry cannot mask failed analysis after reopening')

    big = part('big', box('big', (510, 510, 510)))
    big.update(selected=True, infill=20, orientation='Z', support='inherit')
    app.p['parts'].append(big)
    run('analyze')
    assert big.get('geo') and manual() == {'blocked'}
    app.mesh(rows()['sw']).unlink()
    run('plan')
    assert app.plates is app.items is None and manual() == {'blocked','sw','big'}
    assert '超出' in big['plan_error'] and '网格' in rows()['sw']['error']
    assert big['selected'] and rows()['sw']['selected']
    run('plan', updates=skip('big','sw'))
    assert planned() == ['ok']
    run('open', which=task.name)
    assert manual() == {'blocked','sw','big'}
    run('analyze', id='sw', reselect=True)
    run('analyze', id='big', reselect=True, force=True)
    assert not rows()['big']['selected'] and manual() == {'blocked','big'}
    box('big')
    rows()['big']['selected'] = True
    run('analyze', id='big', force=True)
    run('plan')
    assert set(planned()) == {'ok','sw','big'} and manual() == {'blocked'}
    print('PASS size, missing mesh, multiple errors in one plan, skip and successful re-plan')

    # A failed copy must keep the whole source row out of the plan until confirmed.
    p = rows()['sw']
    p.update(qty=2, poses={'2':dict(face='X',rotation=[8,0,0])})
    real_pose = layout.pose
    def pose(src, face, dst, *args, **kwargs):
        if Path(dst).name == 'sw_2_posed.stl':
            raise RuntimeError('第 2 件朝向错误')
        return real_pose(src, face, dst, *args, **kwargs)
    with patch.object(layout, 'pose', side_effect=pose):
        run('plan')
    assert app.plates is app.items is None and manual() == {'blocked','sw'}
    assert '第 2 件' in p['plan_error']
    run('plan')
    assert planned().count('sw') == 2 and manual() == {'blocked'}
    print('PASS no partial rows or stale plates after a single-copy failure')

    p['geo']['holes'] = [dict(id='H1', kind='through', target=3.4)]
    with patch.object(app, 'profile', return_value={'comp':.2, 'circle':False}):
        try:
            app.plan()
        except ValueError as exc:
            assert '模板' in str(exc) and manual() == {'blocked'}
        else:
            raise AssertionError('Global template conflict was accepted')
    with patch.object(geo, 'apply', side_effect=ValueError('孔径修改后穿壁')):
        run('plan')
    assert app.plates is None and p['plan_error'] == '孔径修改后穿壁'
    p['geo']['holes'] = []
    real_arrange, real_turn = layout.arrange, layout.turn90
    def force_turn(*args, **kwargs):
        trays = real_arrange(*args, **kwargs)
        next(i for t in trays for i in t if i['part']=='ok')['turn'] = True
        return trays
    def fail_turn(src, dst):
        if Path(src).stem == 'ok':
            raise RuntimeError('模拟平面转向失败')
        return real_turn(src, dst)
    with patch.object(layout, 'arrange', side_effect=force_turn), patch.object(layout, 'turn90', side_effect=fail_turn):
        run('plan')
    assert app.plates is None and manual() == {'blocked','ok'}
    assert rows()['ok']['plan_error'] == '模拟平面转向失败'
    run('plan', updates=skip('ok'))
    assert sorted(planned()) == ['big','sw','sw']
    print('PASS template conflicts stay global, hole and post-packing failures remain local')


if __name__ == '__main__':
    with TemporaryDirectory(prefix='manual_',dir=Path(__file__).resolve().parent.parent) as tmp:
        main(Path(tmp))
