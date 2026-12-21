"""Offline build-envelope, tool and protected-zone checks. No printer access."""
import json
import math
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import layout
import machines


def part(name, w, d, h=5, **kwargs):
    return dict(name=name, id=name, size=[w,d,h], **kwargs)


class MachineCatalog(unittest.TestCase):
    def test_all_model_tool_sizes(self):
        self.assertEqual(set(machines.MODELS), {
            'A1 mini','A1','A2L','P1P','P1S','P2S','P3C','X1','X1 Carbon','X1E','X2D',
            'H2D','H2D Pro','H2S','H2C','H3C'})
        self.assertEqual(16,len({v['id'] for v in machines.MODELS.values()}))
        count=0
        for model,desc in machines.MODELS.items():
            self.assertEqual(desc['diameters'],[.2,.4,.6,.8])
            self.assertEqual(len(desc['tools']),2 if model in ('X2D','H2D','H2D Pro','H2C') else 1)
            for i,tool in enumerate(desc['tools'],1):
                self.assertEqual(i,tool['nozzle'])
                limits=layout.limits(model,i)
                self.assertEqual(tool['limits'],json.loads(json.dumps(limits)))
                self.assertEqual(limits.excluded,deepcopy(limits).excluded)
                left,right,top,z=limits
                self.assertTrue(0 <= left < right <= desc['bed'][0])
                self.assertEqual(top,desc['bed'][1])
                with self.assertRaises(ValueError):
                    layout.arrange([part('too-tall',10,10,z+.1)],model,i,20)
                for diameter in desc['diameters']:
                    with self.subTest(model=model,nozzle=i,diameter=diameter):
                        machines.validate(model,i,diameter)
                        trays=layout.arrange([part('A',80,80,z),part('B',50,32)],model,i,20)
                        self.assertEqual(len(trays),1)
                        for item in trays[0]:
                            x,y,w,d=(item[k] for k in ('x','y','w','d'))
                            self.assertTrue(machines.allowed(model,i,x-w/2,y-d/2,x+w/2,y+d/2))
                    count+=1
        self.assertEqual(count,80)

    def test_conservative_tool_specific_bounds(self):
        for name in ('H2D','H2D Pro'):
            self.assertEqual(layout.limits(name,1),[0,325,320,320])
            self.assertEqual(layout.limits(name,2),[25,350,320,325])
        self.assertEqual(layout.limits('H2S',1),[0,340,320,340])
        self.assertEqual(layout.limits('H2C',1),[0,325,320,320])
        self.assertEqual(layout.limits('H2C',2),[25,330,320,325])
        self.assertEqual(layout.limits('X2D',1),[0,256,256,260])
        self.assertEqual(layout.limits('X2D',2),[20.5,256,256,256])
        self.assertEqual(layout.limits('P3C',1),[0,256,256,260])
        self.assertEqual(layout.limits('H3C',1),[0,330,320,325])
        self.assertFalse(machines.allowed('X2D',2,20.49,0,45,12))
        self.assertTrue(machines.allowed('X2D',2,20.5,0,45,12))
        with self.assertRaises(ValueError):
            layout.arrange([part('plate',161,162)],'A1 mini',1,10)

    def test_unknown_or_invalid_selection_fails_closed(self):
        for args in (('unknown',1,.4),('A1',2,.4),('P3C',2,.4),('H2D',0,.4),
                     ('H2D',True,.4),('X2D',1,.5),('X2D',1,math.nan),('X1',1,'0.4')):
            with self.assertRaises(ValueError):
                machines.validate(*args)
        for bounds in [(1,2,0,3),(0,0,0,math.nan),(-.01,1,2,3),(0,0,1,180.1)]:
            self.assertFalse(machines.allowed('A1 mini',1,*bounds))
        with patch.object(Path,'read_text',return_value='{}'), self.assertRaises(ValueError):
            machines._load()

    def test_excluded_corner_and_full_leg(self):
        for model in ('X1','X1 Carbon','X1E','P1P','P1S'):
            self.assertEqual(machines.exclusion_boxes(model),((0,0,18,28),))
            self.assertFalse(machines.allowed(model,1,17.9,27.9,180,180))
            self.assertFalse(machines.allowed(model,1,18,28,90,90))
            self.assertTrue(machines.allowed(model,1,18.1,12,180,180))
            self.assertTrue(machines.allowed(model,1,0,28.1,5,171))
            for w,d in [(218,236),(236,208)]:
                a,=layout.arrange([part('large',w,d,lock_turn=True)],model,1,10)[0]
                x,y=a['x']-w/2,a['y']-d/2
                self.assertTrue(x>=28 or y>=38)
            # The full rectangle fits a P2S but cannot avoid a P1S keep-out.
            with self.assertRaises(ValueError):
                layout.arrange([part('large',222,222)],model,1,10)
        self.assertTrue(layout.arrange([part('large',222,222)],'P2S',1,10))

    def test_automatic_orientation_checks_zone(self):
        faces={k:dict(stable=True,area=100,margin=10,height=4,overhang=0,recommended=k=='-Z')
               for k in ('-Z','-X')}
        self.assertEqual(layout._automatic_down(faces,[222,222,40],layout.limits('P1S',1)),'-X')

    def test_reuse_cannot_move_into_excluded_corner(self):
        base=part('item',36,34)
        former=[[dict(base,x=28,y=27,w=36,d=34,turn=False)]]
        self.assertIsNone(layout.reuse([base],former,'P1P',1,10))
        changed=part('item',36,32)
        moved,=layout.reuse([changed],former,'P1P',1,10)[0]
        self.assertTrue(moved['x']-18>=28 or moved['y']-16>=38)

    def test_nesting_respects_excluded_corner(self):
        import trimesh
        with TemporaryDirectory() as tmp:
            jobs=[]
            for name,mesh in [('ring',trimesh.creation.annulus(75,108,6,sections=64)),
                              ('child',trimesh.creation.box([36,36,4]))]:
                path=Path(tmp)/(name+'.stl')
                mesh.export(path)
                jobs.append(part(name,*mesh.extents,path=str(path)))
            tray,=layout.arrange(jobs,'P1S',1,15)
            self.assertTrue(any(p.get('nestedIn')=='ring' for p in tray))
            for p in tray:
                x=p['x']-p['w']/2
                y=p['y']-p['d']/2
                self.assertTrue(x>=28 or y>=38)
                self.assertTrue(machines.allowed('P1S',1,x,y,x+p['w'],y+p['d']))


if __name__=='__main__':
    unittest.main()
