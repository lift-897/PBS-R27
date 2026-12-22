"""Regression test for task-scoped materials, estimating, temporary slicing and exports."""
from pathlib import Path
import tempfile, os, zipfile, json
from test_engine2 import run, snapshot, checksum

def check(tmp):
    os.environ['SWPRINT_DATA']=str(tmp)
    import engine, slicer
    assert engine.DATA==tmp
    a=engine.Engine()
    run(a,'sample')
    key=a.p['key']
    profile=a.template('H2D')
    original=checksum(profile)
    opts=a.state()['materials']
    assert opts[0]['id']=='' and 'PLA' in opts[0]['name']
    run(a,'weigh')
    net=a.mass['net']
    assert net and not a.mass['total'] and len(a.mass['rows'])==2, a.mass
    run(a,'stock',materialId='Bambu ABS')
    assert not a.mass and not a.plates
    run(a,'weigh')
    assert 0<a.mass['net']<net
    print('PLA',net,'ABS',a.mass['net'])
    a=engine.Engine()
    run(a,'open',which=key)
    assert a.profile('H2D')['material']=='Bambu ABS'
    run(a,'plan')
    run(a,'export',autoOpenStudio=False, mode='project')
    with zipfile.ZipFile(next(Path(a.result['path']).glob('*.3mf'))) as z:
        cfg=json.loads(z.read(slicer.SET))
        assert cfg['filament_type'][0]=='ABS'
        assert cfg['enable_prime_tower']==slicer.read_template(profile)['enable_prime_tower']
    opts=snapshot(a)['settings']
    run(a,'save',settings=dict(opts,machine='H2S',nozzle=1))
    assert not a.p.get('stock')
    assert not a.items and a.template('H2S')==a.base_template('H2S')
    run(a,'plan')
    run(a,'weigh')
    assert a.mass['net']>0 and a.mass['net']<100
    if os.getenv('PBS_TEST_STUDIO'):
        a.pref['studio']=os.environ['PBS_TEST_STUDIO']
        before=set(tmp.rglob('*.3mf'))
        run(a,'weigh',slice=True)
        assert set(tmp.rglob('*.3mf'))==before
        net=a.mass['net']
        assert 0<net<=a.mass['total']+.01 and len(a.mass['rows'])==3,a.mass
        print('net',net,'total',a.mass['total'],'support',a.mass['support'])
        run(a,'previewPrint')
        assert a.mass['net']==net and a.tool_result['stats'][0]['mass']['net']==net and not a.tool_result['stats'][0]['files']
    assert original==checksum(profile)
    print('PASS materials, persistence, task isolation, preview, optional slice, exports')

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp).resolve())
