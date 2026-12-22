"""Synthetic STEP through editable 3MF, isolated from installed preferences/jobs."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

import cadquery as cq
import numpy as np
import trimesh
import geo


class DiameterTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='target_')
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.src=self.base/'part.step'
        self.dst=self.base/'part.stl'
        self.plate=cq.Workplane('XY').box(24,20,6).faces('>Z').workplane()

    def scan(self, shape):
        shape.val().exportStep(str(self.src))
        return geo.scan(self.src,self.dst)['holes']

    def apply(self,*changes):
        return geo.apply(self.src,self.dst,list(changes))

    def test_round_target_applied_to_original_only(self):
        h,=self.scan(self.plate.hole(2.5))
        before=self.src.read_bytes()
        for _ in range(2):
            # Never trust diameter or cutters supplied in an incoming UI record.
            out,=self.apply(dict(h,d=4.5,delta=.3,target=3.4))['holes']
            self.assertEqual((out['d'],out['target'],out['delta']),(3.4,3.4,.9))
        self.assertEqual(before,self.src.read_bytes())
        for delta in (0,.3,.4,.5):
            self.assertEqual(self.apply(dict(h,delta=delta))['holes'][0]['d'],2.5+delta)
        with self.assertRaisesRegex(ValueError,'标准孔补偿'):
            self.apply(dict(h,delta=.9))

    def test_invalid_or_uneditable_target(self):
        h,=self.scan(self.plate.hole(2.5))
        for target in (0,-1,2.5,2.4,True,'3.4',float('nan'),float('inf'),3.4444444,1e300,10**1000):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError,'目标孔径'):
                self.apply(dict(h,target=target))
        slot,=self.scan(self.plate.slot2D(10,4).cutThruAll())
        with self.assertRaisesRegex(ValueError,'圆孔段'):
            self.apply(dict(slot,d=4,target=5))
        cone,=self.scan(self.plate.cskHole(2.5,5,90))
        with self.assertRaisesRegex(ValueError,'圆孔段'):
            self.apply(dict(cone,editable=True,target=3.4))

    def test_step_order_and_depth(self):
        small,big=sorted(self.scan(self.plate.cboreHole(2.5,4,2)),key=lambda h:h['d'])
        for target in (4,4.2):
            with self.assertRaisesRegex(ValueError,'同轴台阶'):
                self.apply(dict(small,target=target))
        result=self.apply(dict(small,target=4.2),dict(big,target=6))
        self.assertEqual(sorted((h['d'],h['depth']) for h in result['holes']),[(4.2,4.),(6.,2.)])

    def test_rotated_blind_bore_keeps_depth(self):
        h,=self.scan(self.plate.hole(2.5,depth=3).rotate((0,0,0),(1,0,0),37))
        changed,=self.apply(dict(h,target=3.475))['holes']
        self.assertEqual((changed['d'],changed['depth'],changed['kind']),(3.475,3.,'blind'))

    def test_adjacent_bores_and_thin_walls(self):
        a,b=self.scan(self.plate.pushPoints([(0,0),(3.4,0)]).hole(2.5))
        before=self.dst.read_bytes()
        for d in (3.4,3.5):
            with self.assertRaisesRegex(ValueError,'相邻孔'):
                self.apply(dict(a,target=d),dict(b,target=d))
        self.assertEqual(before,self.dst.read_bytes())
        out=self.apply(dict(a,target=3),dict(b,target=3))
        self.assertTrue(any('孔间余边' in s for s in out['warnings']))
        edge,=self.scan(self.plate.pushPoints([(10,0)]).hole(2.5))
        with self.assertRaisesRegex(ValueError,'切穿孔口'):
            self.apply(dict(edge,target=4))
        self.assertTrue(any('余边不足' in w for w in self.apply(dict(edge,target=3.4))['warnings']))

    def test_job_reopen_reanalysis_and_exported_vertices(self):
        with patch.dict(os.environ,SWPRINT_DATA=str(self.base)):
            import engine
        with patch.object(engine,'DATA',self.base), patch.object(engine,'detect',return_value=''), \
                patch.object(engine,'cad_present',return_value=False):
            app=engine.Engine()
        key=engine.newname()
        task=app.jobs/key
        task.mkdir()
        src=task/'m3.step'
        self.plate.hole(2.5).val().exportStep(str(src))
        before=src.read_bytes()
        part=dict(id='p1',name='M3 螺纹底孔',qty=1,state='print',path=str(src),material_source='test')
        app.prepare(dict(key=key,parts=[part],name='M3',settings=engine.base_config()),task)
        def hole():
            return app.p['parts'][0]['geo']['holes'][0]
        hid=hole()['id']
        def request(**change):
            update=dict(qty=1,selected=True,orientation='Z',infill=30,support='inherit',**change)
            return dict(key=key,updates={'p1':update})
        edit=request(delta={hid:.9},target={hid:3.4})
        app.action('save',edit)
        app.persist()
        app.action('open',dict(which=key))
        self.assertEqual(hole()['target'],3.4)
        app.action('analyze',dict(edit,force=True))
        self.assertEqual((hole()['d'],hole()['target'],hole()['delta']),(2.5,3.4,.9))
        profile=app.profile('H2D')
        with patch.object(app,'profile',return_value=dict(profile,comp=.2)):
            with self.assertRaisesRegex(ValueError,'模板已设置孔补偿'):
                app.action('plan',edit)
        app.action('plan',edit)
        self.assertTrue(app.items,app.p['parts'][0].get('plan_error'))
        app.action('export',dict(edit,autoOpenStudio=False, mode='project'))
        folder=Path(app.result['path'])
        self.assertIn('Ø2.5 → Ø3.4',(folder/'打印任务.txt').read_text('utf-8-sig'))
        report=json.loads((folder/'核对记录.json').read_text('utf8'))
        self.assertEqual(report['parts'][0]['geo']['holes'][0]['target'],3.4)
        with zipfile.ZipFile(next(folder.glob('*.3mf'))) as z:
            obj=ET.fromstring(z.read('3D/Objects/object_1.model'))
            verts=np.array([[float(v.get(c)) for c in 'xyz'] for v in obj.iterfind('.//{*}vertex')])
        for xyz in (verts,trimesh.load_mesh(app.items[0][0]['path']).vertices):
            xy=xyz[:,:2]
            radius=np.linalg.norm(xy-(xy.max(axis=0)+xy.min(axis=0))/2,axis=1)
            bore=radius[radius<5]
            self.assertGreater(len(bore),32)
            np.testing.assert_allclose(2*bore,3.4,atol=2e-5)
        self.assertEqual(src.read_bytes(),before)
        for bad in ({hid:2.4},{hid:3.5,'H099-missing':3.2}):
            with self.assertRaises(ValueError):
                app.sync(request(target=bad))
            self.assertEqual(hole()['target'],3.4)
            self.assertTrue(app.items)
        app.sync(request(delta={hid:.4}))
        self.assertNotIn('target',hole())
        self.assertFalse(app.items)
        app.action('analyze',dict(request(delta={hid:.4}),force=True))
        self.assertEqual(hole()['delta'],.4)
        old=dict(hole(),target=3.4,delta=.9)
        new=dict(holes=[dict(hole(),delta=0)]*2,warnings=[])
        engine.carry_holes(dict(holes=[old]),new)
        self.assertIn('目标 Ø3.4',new['warnings'][0])
        self.assertFalse(any(h.get('target') for h in new['holes']))


if __name__=='__main__':
    unittest.main(verbosity=2)
