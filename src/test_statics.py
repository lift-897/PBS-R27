"""Linear elastic verification cases and the actual pierced-part workflow."""
from pathlib import Path
import math
import os
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
import trimesh

import statics

LOAD = dict(mode='solve',detail='regular',fixed='-X',load='+X',force=[0,0,-1],nu=.3,e=2000.)


class StaticsTests(unittest.TestCase):
    def test_axial_exact(self):
        # Zero Poisson ratio removes end-restraint effects. F/A=0.5 MPa, FL/EA=0.02 mm.
        result = statics.simulate(trimesh.creation.box([80,20,10]),dict(LOAD,nu=0.,force=[100.,0.,0.]))
        v = result['result']
        self.assertAlmostEqual(v['stress'],.5,places=6)
        self.assertAlmostEqual(v['travel'],.02,places=7)
        np.testing.assert_allclose(v['reaction'],[-100,0,0],atol=1e-5)
        self.assertLess(v['change']['travel'],.00001)
        self.assertEqual(len(v['stressMap']),len(result['cells']))

    def test_cantilever(self):
        beam=trimesh.creation.box([80,20,10])
        v=statics.simulate(beam,LOAD)['result']
        theory=80**3/(3*2000*(20*10**3/12))
        self.assertLess(abs(v['travel']/theory-1),.08)
        np.testing.assert_allclose(v['reaction'],[0,0,1],atol=1e-5)

    def test_invalid(self):
        for bad in [dict(e=-1),dict(nu=.5),dict(fixed='+X'),dict(force=[0,0,0]),dict(e=math.nan)]:
            with self.assertRaises(ValueError):
                statics.read_params(dict(LOAD,**bad))
        with self.assertRaises(ValueError):
            statics.simulate(trimesh.creation.box([30,5,5]),dict(LOAD,load='+Y'))
        bodies=trimesh.creation.box()+trimesh.creation.box().apply_translation([3,0,0])
        with self.assertRaises(ValueError):
            statics.simulate(bodies,LOAD)

    def test_hollow(self):
        outer=trimesh.creation.box([20,20,20])
        inner=trimesh.creation.box([10,10,10])
        inner.invert()
        g=statics.simulate(outer+inner,dict(LOAD,mode='preview'))
        self.assertAlmostEqual(g['volume'],7000)

    def test_cut_and_corrected_bore(self):
        import cadquery as cq
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,SWPRINT_DATA=tmp):
            import engine
            from test_engine2 import checksum,snapshot
            root=Path(tmp)
            raw=root/'打印件_试验侧板.step'
            (cq.Workplane('XY').box(66,48,5).faces('>Z').workplane().hole(3)
                .edges('%Circle').fillet(.45).translate((100,75,5)).val().exportStep(str(raw)))
            before=checksum(raw)
            with patch.object(engine,'DATA',root),patch.object(engine,'detect',return_value=''):
                app=engine.Engine()
                app.action('import',dict(path=raw))
                part=app.p['parts'][0]
                pid=part['id']
                hid=part['geo']['holes'][0]['id']
                data=snapshot(app)
                data['updates'][pid].update(delta={hid:.6},target={hid:3.6},keepFillet={hid:False})
                cfg=dict(strength='balanced',face=dict(point=[90,68,7.5],normal=[0,0,1]))
                app.action('cutPreview',dict(data,id=pid,config=cfg))
                app.action('cutApply',dict(data,id=pid,token=app.tool_result['token']))
                app.action('plan',data)
                item=app.items[0][0]
                request=dict(LOAD,key=data['key'],itemId=item['id'],detail='dense')
                app.action('statics',dict(request,mode='preview'))
                preview=app.tool_result
                self.assertTrue(preview['hasCut'])
                with self.assertRaises(ValueError):
                    app.action('statics',dict(request,meshId='obsolete'))
                app.action('statics',dict(request,meshId=preview['meshId']))
                r=app.tool_result
                self.assertIn('baseline',r,r.get('baselineIssue'))
                self.assertGreater(r['baseline']['removed'],0)
                self.assertGreater(r['result']['travel'],r['baseline']['travel'])
                self.assertEqual(before,checksum(raw))
                print('cut comparison',r['baseline'],r['result']['travel'],r['result']['stress'])


if __name__=='__main__':
    unittest.main()
