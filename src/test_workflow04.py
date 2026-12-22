"""Exercise the 0.4 tools together. PBS_TEST_STUDIO optionally enables local slicing."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import os
from test_engine2 import snapshot, run, validate_export, checksum


def check(data):
    os.environ['SWPRINT_DATA'] = str(data)
    import engine, geo, trimesh
    assert engine.DATA == data
    app = engine.Engine()
    run(app, 'sample')
    key = app.p['key']
    pt = app.p['parts'][0]
    pid = pt['id']
    raw = app.mesh(pt)
    original = checksum(raw)
    base = trimesh.load_mesh(raw)
    hole = next(h for h in pt['geo']['holes'] if h['editable'] and h['suggest'])
    hole['delta'] = hole['suggest']
    run(app, 'plan')
    reference = trimesh.load_mesh(app.originals[pid])
    assert reference.volume < base.volume
    args = dict(snapshot(app), id=pid, config={'shapes':['hexagon']})
    app.action('cutPreview', args)
    c = app.tool_result
    assert 'cut' not in pt and app.plates and c['report']['count'] > 0
    assert checksum(raw) == original
    try:
        run(app, 'cutApply', id=pid, token='wrong')
    except ValueError:
        pass
    else:
        raise AssertionError('Invalid token accepted')
    run(app, 'cutApply', id=pid, token=c['token'])
    assert app.plates is None
    app = engine.Engine()
    run(app, 'open', which=key)
    pt = app.p['parts'][0]
    assert pt['cut']['digest'] == c['digest']
    with patch.object(geo, 'apply', side_effect=AssertionError('Cut applied twice')):
        run(app, 'plan')
    plated = trimesh.load_mesh(app.originals[pid])
    assert plated.euler_number == reference.euler_number - 2*c['report']['count']
    assert abs((1 - plated.volume / reference.volume)*100 - c['report']['removedPct']) < .05
    assert all(not r['enabled'] for r in app.plates['risks'].values())
    run(app, 'export', autoOpenStudio=False, mode='project')
    validate_export(app,'project')
    if os.environ.get('PBS_TEST_STUDIO'):
        app.pref['studio'] = os.environ['PBS_TEST_STUDIO']
        run(app, 'previewPrint')
        validate_export(app,'preview')
    changes = snapshot(app)['updates']
    changes[pid]['delta'][hole['id']] = 0
    run(app, 'plan', updates=changes)
    assert not app.plates and '镂空' in pt['plan_error']
    run(app, 'cutClear', id=pid)
    run(app, 'plan')
    assert 'cut' not in pt and 'plan_error' not in pt and checksum(app.originals[pid]) == original
    print('PASS preview, token, reopen, single compensation, actual cut volume, stale edit and undo')


if __name__ == '__main__':
    with TemporaryDirectory() as root:
        check(Path(root).resolve())
