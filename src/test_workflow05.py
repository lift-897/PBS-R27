"""Edit a filleted STEP, cut its selected face, save and slice offline."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import os

from test_engine2 import checksum, snapshot, validate_export, reviewed_preview


def check(root):
    os.environ['SWPRINT_DATA'] = str(root)
    import cadquery as cq
    import engine, geo, trimesh
    raw = root / '圆角板_打印件.step'
    (cq.Workplane('XY').box(66, 48, 5).faces('>Z').workplane().hole(3)
     .edges('%Circle').fillet(.45).translate((100, 75, 5)).val().exportStep(str(raw)))
    digest = checksum(raw)
    app = engine.Engine()
    app.action('import', dict(path=raw))
    pt = app.p['parts'][0]
    pid = pt['id']
    hole = pt['geo']['holes'][0]
    assert hole['editable'] and len(hole['fillets']) == 2
    hid = hole['id']
    data = snapshot(app)
    data['updates'][pid].update(delta={hid:.6}, target={hid:3.6}, keepFillet={hid:False})
    config = dict(strength='balanced', face=dict(point=[90, 68, 7.5], normal=[0, 0, 1]))

    def preview(cfg):
        app.action('cutPreview', dict(data, id=pid, config=cfg))
        return app.tool_result

    first = preview(config)
    r = first['report']
    assert first['edits'][0][-1] is False
    assert 0 < r['removedPct'] <= 22 and 0 < r['sectionPct'] < 100
    invalid = dict(r['config'], centers=deepcopy(r['centers']))
    invalid['centers'][0][0] += 500
    with patch.object(geo, 'apply', side_effect=AssertionError('Same bore cut twice')):
        try:
            preview(invalid)
        except ValueError as exc:
            assert '越界' in str(exc)
        else:
            raise AssertionError('position outside face accepted')
        assert app.checked_cut(pt, first).is_file()
        # A rigid translation below the available spare clearance is valid.
        moved = [[x+.01, y] for x,y in r['centers']]
        last = preview(dict(r['config'], centers=moved))
    assert last['report']['centers'] == moved
    app.action('cutApply', dict(data, id=pid, token=last['token']))
    app.persist()
    app = engine.Engine()
    app.action('open', dict(which=data['key']))
    pt = app.p['parts'][0]
    assert pt['cut']['report']['config']['centers'] == moved
    assert not pt['geo']['holes'][0]['keepFillet']
    assert 'loops' not in pt['cut']['report']
    app.action('plan', data)
    assert app.plates and app.items
    assert trimesh.load_mesh(app.originals[pid]).is_volume
    app.action('export', dict(data, autoOpenStudio=False, mode='project'))
    validate_export(app, 'project')
    if os.environ.get('PBS_TEST_STUDIO'):
        app.pref['studio'] = os.environ['PBS_TEST_STUDIO']
        reviewed_preview(app, dict(data, mode='preview'))
        validate_export(app, 'preview')
    data['updates'][pid]['keepFillet'][hid] = True
    app.action('plan', data)
    assert not app.plates and '镂空' in pt['plan_error']
    new = preview(config)
    assert new['digest'] != first['digest']
    assert checksum(raw) == digest
    print('PASS rounded bore, face pick, rollback, drag, reopen, export and invalidation')


if __name__ == '__main__':
    with TemporaryDirectory() as folder:
        check(Path(folder).resolve())
