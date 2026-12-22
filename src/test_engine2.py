r"""Exercise the embedded sample, editable export and temporary-only review and each-copy rotations offline.

Run with "python -B -X utf8 src\test_engine2.py".
No real customer task is loaded. All temporary files are under work/.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
from copy import deepcopy
from unittest.mock import patch
from xml.etree import ElementTree as ET
import hashlib, json, os, sys, tempfile, zipfile

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))


def snapshot(app):
    if not app.p:return {}
    updates={}
    for part in app.p['parts']:
        obj={k:part[k] for k in ('selected','qty','infill','support','orientation')}
        obj['delta']={h['id']:h.get('delta') or 0 for h in part.get('geo',{}).get('holes',[])}
        updates[part['id']]=obj
    return dict(key=app.p['key'],settings=deepcopy(app.p['settings']),updates=updates)


def reviewed_preview(app, data):
    app.action('safety',data)
    report=app.tool_result
    assert report['preview'] and not report['print'] and report['releaseBlocked'], (report['blocks'],report['trust']['issues'])
    checks={k:True for k in ('machine','material','plate','condition','cavities','risks','defaults')}
    app.action('previewPrint',dict(data,ticket=report['token'],confirmed=True,checks=checks))
    assert app.pending_print is None
    assert app.tool_result['releaseBlocked'] and 'token' not in app.tool_result


def run(app,op,**extra):
    data={**snapshot(app),**extra}
    if op=='previewPrint':
        reviewed_preview(app,data)
    else:
        app.action(op,data)
    app.persist()


def checksum(path):
    with Path(path).open('rb') as fp:return hashlib.file_digest(fp,'sha256').hexdigest()


def plate_state(app):
    return {r['id']:(r['name'],r['face'],r['rotation'],r['size'],checksum(r['path'])) for t in app.items for r in t}


def validate_export(app,mode):
    import numpy as np, slicer, trimesh
    if mode=='preview':
        s=app.tool_result
        assert len(s['stats'])==len(app.items)
        for stat in s['stats']:
            assert stat['sliced'] and not stat['files'] and stat['layers']>0 and stat['grams']>0
            assert not stat['paths']['travel']['complete'] and stat['releaseBlocked']
        assert not list(Path(app.pref['out']).rglob('*.gcode.3mf'))
        print('PASS only temporary review', s['stats'][0]['layers'],'layers', s['stats'][0]['grams'],'g')
        return
    assert mode=='project'
    result=app.result
    assert len(app.items)==1
    assert result['mode']==mode
    folder=Path(result['path'])
    files=list(folder.glob('*.3mf'))
    assert len(files)==1,result
    metrics=result['stats'][0]
    assert metrics['files']==[files[0].name]
    assert not metrics['sliced']
    report=json.loads((folder/'核对记录.json').read_text('utf8'))
    assert report['mode']==mode and report['trays']==[[{k:v for k,v in r.items() if k!='path'} for r in tray] for tray in app.items]
    task=(folder/'打印任务.txt').read_text('utf-8-sig')
    assert task.count('XYZ')==sum(map(len,app.items))
    with zipfile.ZipFile(files[0]) as z:
        assert z.testzip() is None
        opt=app.p['settings'];machine=opt['machine'];nozzle=opt['nozzle']
        template=json.loads(app.template(machine).read_text('utf-8-sig'))
        cfg=json.loads(z.read(slicer.SET))
        assert cfg.keys()==template.keys()
        diffs={k for k,v in cfg.items() if v!=template[k]}
        assert diffs <= {'filament_map','filament_nozzle_map','filament_map_mode'},diffs
        assert cfg['enable_prime_tower']==template['enable_prime_tower']=='1'
        assert int(cfg['filament_map'][0])==nozzle
        objects=[n for n in z.namelist() if n.startswith('3D/Objects/')]
        assert slicer.CODE not in z.namelist()
        assert not files[0].name.endswith('.gcode.3mf')
        assert len(objects)==len(app.items[0])
        main=ET.fromstring(z.read(slicer.MAIN))
        for index,part in enumerate(app.items[0]):
            root=ET.fromstring(z.read('3D/Objects/object_%d.model'%(index+1)))
            verts=np.array([[float(v.get(c)) for c in 'xyz'] for v in root.iterfind('.//{*}vertex')])
            tr=main.findall('.//{*}item')[index].get('transform')
            placed=verts+np.array(list(map(float,tr.split()[-3:])))
            assert np.allclose(np.ptp(placed,axis=0),part['size'],atol=2e-5)
            assert abs(placed[:,2].min())<1e-5
            raw=trimesh.load_mesh(part['path'])
            assert np.allclose(raw.vertices+[part['x'],part['y'],0],placed,atol=2e-5)
        print('PASS',mode,files[0].name,'template changes',sorted(diffs),'layers',metrics['layers'],'g',metrics['grams'],flush=True)


def main(data):
    os.environ['SWPRINT_DATA']=str(data)
    tempfile.tempdir=str(data)
    import engine, importer, slicer, trimesh
    assert engine.DATA==data
    app=engine.Engine()
    assert Path(app.pref['out']).is_relative_to(data)
    app.progress=lambda s:print(s,flush=True)
    before={m:checksum(app.template(m)) for m in ('H2D','H2S')}
    run(app,'sample')
    if '--left' in sys.argv:app.p['settings'].update(machine='H2D',nozzle=1)
    if '--h2s' in sys.argv:app.p['settings'].update(machine='H2S',nozzle=1)
    copies=next(p for p in app.p['parts'] if p['qty']==2 and p['selected'])
    assert copies.get('geo'),copies
    assert sum(p['qty'] for p in app.p['parts'] if p['selected'])==3
    # Exercise one compensated part and two copies of the same configured CAD model.
    for p in app.p['parts']:
        if not p['selected']:continue
        p['infill']=37 if p is copies else 24
        for h in p['geo']['holes']:
            if h.get('editable') and h.get('suggest'):h['delta']=h['suggest']
    run(app,'plan')
    assert len(app.items)==1
    before_pose=plate_state(app)
    id1=copies['id']+'_1';id2=copies['id']+'_2'
    angles=[16.5,-23.25,39.75]
    run(app,'rotate',id=id2,face='Z',rotation=angles)
    after_pose=plate_state(app)
    assert after_pose[id1]==before_pose[id1]
    assert after_pose[id2][-1]!=before_pose[id2][-1]
    assert after_pose[id2][2]==angles
    assert set(copies['poses'])=={'2'}
    with patch.object(slicer,'_run_cli',side_effect=AssertionError('Project invoked CLI')) as cli:
        run(app,'export',autoOpenStudio=False, mode='project')
        assert not cli.called
    validate_export(app,'project')
    saved_state=deepcopy(app.state())
    plan_files={f.name:checksum(f) for f in (app.task/'plan').glob('*.stl')}
    for bad in (dict(id='missing'),dict(face='bad'),dict(rotation=[1,2]),
                dict(rotation=[0,361,0]),dict(rotation=[0,float('nan'),0])):
        try:run(app,'rotate',**{**dict(id=id2,face='Z',rotation=[0,0,0]),**bad})
        except ValueError:pass
        else:raise AssertionError(bad)
        assert saved_state==app.state()
        assert plate_state(app)==after_pose
    src=app.originals[copies['id']]
    try:
        big=data/'large.stl'
        trimesh.creation.box([290,290,12]).export(big)
        app.originals[copies['id']]=big
        try:run(app,'rotate',id=id2,face='Z',rotation=[0,0,45])
        except ValueError as e:assert '超出' in str(e)
        else:raise AssertionError('Oversize pose accepted')
    finally:app.originals[copies['id']]=src
    assert saved_state==app.state() and plate_state(app)==after_pose
    assert plan_files=={f.name:checksum(f) for f in (app.task/'plan').glob('*.stl')}
    print('PASS invalid inputs and oversize rollback',flush=True)
    run(app,'plan')
    assert plate_state(app)[id2]==after_pose[id2]
    print('PASS poses retained on repack',flush=True)
    key=app.p['key']
    if hasattr(importer,'enrich') or all('material_source' in row for row in app.p['parts']):
        app=engine.Engine()
        app.progress=lambda s:print(s,flush=True)
        run(app,'open',which=key)
        assert not app.items
        run(app,'plan')
        assert plate_state(app)[id2]==after_pose[id2]
        print('PASS reopen in fresh engine',flush=True)
    else:print('PENDING importer.enrich, rerun required',flush=True)
    run(app,'rotate',id=id2,face='Z',rotation=[0,0,90])
    assert app.result is None
    assert plate_state(app)[id2][2]==[0,0,90]
    previous=set(Path(app.pref['out']).rglob('*.3mf'))
    if '--skip-cli' not in sys.argv:
        with patch.object(slicer,'_run_cli',side_effect=RuntimeError('forced CLI failure')):
            try:run(app,'previewPrint')
            except ValueError as exc:assert 'forced CLI failure' in str(exc),exc
            else:raise AssertionError('Failed slice was released')
        assert app.result is None and app.pending_print is None
        assert set(Path(app.pref['out']).rglob('*.3mf'))==previous
    print('PASS failed preview leaves no fallback .3mf',flush=True)
    if '--skip-cli' not in sys.argv:
        run(app,'previewPrint')
        validate_export(app,'preview')
    assert before=={m:checksum(app.template(m)) for m in ('H2D','H2S')}
    updates=snapshot(app)['updates'];updates[copies['id']]['qty']=1
    run(app,'save',updates=updates)
    assert app.items is None
    assert not next(p for p in app.p['parts'] if p['id']==copies['id']).get('poses')
    print('PASS removal of deleted copy and template checksums',flush=True)


if __name__=='__main__':
    with TemporaryDirectory(dir=HERE.parent,prefix='pose_engine_') as tmp:
        main(Path(tmp))
