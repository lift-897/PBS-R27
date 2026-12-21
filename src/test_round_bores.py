"""Round-mouth and round-bottom bores, via real STEP and the exported STL."""
from pathlib import Path
import tempfile
import unittest

import cadquery as cq
import numpy as np
import trimesh

import geo


class RoundedBores(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='rounded_')
        self.addCleanup(tmp.cleanup)
        self.src=Path(tmp.name)/'rounded.step'
        self.dst=self.src.with_suffix('.stl')
        self.plate=cq.Workplane('XY').box(24,20,8).faces('>Z').workplane()

    def scan(self, obj):
        obj.val().exportStep(str(self.src))
        self.original=self.src.read_bytes()
        return geo.scan(self.src,self.dst)['holes']

    def apply(self,*edits):
        out=geo.apply(self.src,self.dst,list(edits))
        self.assertEqual(self.src.read_bytes(),self.original)
        mesh=trimesh.load_mesh(str(self.dst))
        self.assertTrue(mesh.is_volume)
        return out['holes'],mesh.vertices

    def test_both_rims_keep_by_default_or_remove(self):
        h,=self.scan(self.plate.hole(4).edges('%Circle').fillet(.5))
        self.assertEqual((h['kind'],h['depth'],h['d']),('through',8.,4.))
        self.assertTrue(h['editable'] and h['keepFillet'])
        self.assertEqual(h['fillets'],[dict(kind='rim',side=s,r=.5) for s in (-1,1)])
        # Neither a fabricated radius nor client geometry can change the cutter.
        edit=dict(id=h['id'],target=4.4,fillets=[dict(kind='rim',r=9,side=1)])
        for keep in (True,False):
            if not keep:
                edit['keepFillet']=False
            (changed,),xyz=self.apply(edit)
            self.assertEqual((changed['d'],changed['keepFillet']),(4.4,keep))
            r=np.linalg.norm(xyz[:,:2],axis=1)
            self.assertAlmostEqual(r.min(),2.2,places=5)
            for z in (-4.,4.):
                self.assertAlmostEqual(r[np.isclose(xyz[:,2],z)].min(),2.7 if keep else 2.2,places=5)
            if keep:
                arc=(r<4)&(np.abs(xyz[:,2])>=3.5)
                profile=np.hypot(r[arc]-2.7,np.abs(xyz[arc,2])-3.5)
                np.testing.assert_allclose(profile,.5,atol=2.e-5)
            else:
                np.testing.assert_allclose(r[r<4],2.2,atol=2.e-5)
        with self.assertRaisesRegex(ValueError,'保留圆角'):
            self.apply(dict(edit,keepFillet='false'))

    def test_oblique_blind_different_radii(self):
        part=(self.plate.hole(4,5).edges('%Circle and >Z').fillet(.6)
              .edges('%Circle').edges('<Z').fillet(.3)
              .rotate((0,0,0),(1,0,0),33))
        h,=self.scan(part)
        self.assertEqual((h['kind'],h['depth']),('blind',5.))
        self.assertEqual(h['fillets'],[dict(kind='base',side=-1,r=.3),dict(kind='rim',side=1,r=.6)])
        for keep in (True,False):
            (_,),xyz=self.apply(dict(h,delta=.4,keepFillet=keep))
            axis=np.array(h['axis'])
            z=xyz@axis
            r=np.linalg.norm(xyz-z[:,None]*axis,axis=1)
            self.assertAlmostEqual(z[r<4].min(),-1.,places=5)
            self.assertAlmostEqual(r[np.isclose(z,-1.,atol=1.e-5)].min(),1.9 if keep else 2.2,places=5)
            self.assertAlmostEqual(r[np.isclose(z,4.,atol=1.e-5)].min(),2.8 if keep else 2.2,places=5)

    def test_shoulder_width_constrained_by_both_roundovers(self):
        small,big=self.scan(self.plate.cboreHole(4,9,2).edges('%Circle').fillet(.4))
        self.assertEqual((small['depth'],big['depth'],big['kind']),(6.,2.,'counterbore'))
        self.assertEqual(small['group'],big['group'])
        before=self.dst.read_bytes()
        with self.assertRaisesRegex(ValueError,'圆角.*同轴台阶'):
            self.apply(dict(small,target=7.5))
        self.assertEqual(before,self.dst.read_bytes())
        for remove in (False,True):
            (_, _),xyz=self.apply(dict(small,target=7.5,keepFillet=not remove),dict(big,target=10))
            ring=xyz[np.isclose(xyz[:,2],2.),:2]
            radius=np.linalg.norm(ring,axis=1)
            self.assertAlmostEqual(radius.min(),3.75 if remove else 4.15,places=5)
            self.assertAlmostEqual(radius.max(),4.6,places=5)

    def test_single_roundover_and_non_round_chamfer(self):
        h,=self.scan(self.plate.hole(4).edges('%Circle and >Z').fillet(.7))
        self.assertEqual(h['fillets'],[dict(kind='rim',side=1,r=.7)])
        (out,),_=self.apply(dict(h,target=5.6,keepFillet=False))
        self.assertEqual(out['d'],5.6)
        h,=self.scan(self.plate.hole(4).edges('%Circle and >Z').chamfer(.7))
        self.assertFalse(h['editable'])
        self.assertFalse(h.get('fillets'))

    def test_adjacent_lips_and_sharp_clearance(self):
        a,b=self.scan(self.plate.pushPoints([(0,0),(5.3,0)]).hole(4).edges('%Circle').fillet(.5))
        with self.assertRaisesRegex(ValueError,'相邻孔'):
            self.apply(dict(a,delta=.4),dict(b,delta=.4))
        self.apply(dict(a,delta=.4),dict(b,delta=.4,keepFillet=False))
        h,=self.scan(self.plate.pushPoints([(9.4,0)]).hole(4).edges('%Circle').fillet(.5))
        with self.assertRaisesRegex(ValueError,'切穿孔口'):
            self.apply(dict(h,delta=.4))
        (out,),_=self.apply(dict(h,delta=.4,keepFillet=False))
        self.assertEqual(out['wall'],.4)


if __name__=='__main__':
    unittest.main()
