"""Offline weight tests. Set PBS_TEST_STUDIO to include real Bambu slicing."""
from io import BytesIO
import os
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

import trimesh

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import slicer
import weight


class MassTests(unittest.TestCase):
    def setUp(self):
        self.cfg = slicer.read_template(HERE/'templates/H2D.json')
        self.box = trimesh.creation.box((40., 20., 5.))

    def test_solid_density_and_fill(self):
        self.cfg['filament_density'][0] = '1.25'
        solid = weight.estimate(self.box, 100, self.cfg, 2)
        hollow = weight.estimate(self.box, 0, self.cfg, 2)
        self.assertEqual(solid, 5.)
        self.assertGreater(hollow, 0)
        self.assertLess(hollow, solid)
        self.assertAlmostEqual(weight.estimate(self.box, '50%', self.cfg, 2),
                               (hollow+solid)/2, places=3)
        self.cfg['filament_density'][0] = '1.04'
        self.assertEqual(weight.estimate(self.box, 100, self.cfg, 2), 4.16)
        for bad in ('', '-1', '101%', float('inf'), float('nan')):
            with self.assertRaises(ValueError):
                weight.estimate(self.box, bad, self.cfg, 1)
        self.cfg['filament_density'] = []
        with self.assertRaises(ValueError):
            weight.estimate(self.box, 30, self.cfg, 1)

    def test_walls_shells_and_volume(self):
        original = weight.estimate(self.box, 15, self.cfg, 1)
        self.cfg['wall_loops'] = '5'
        self.assertGreater(weight.estimate(self.box, 15, self.cfg, 1), original)
        self.cfg['top_shell_thickness'] = '6'
        self.assertEqual(weight.estimate(self.box, 15, self.cfg, 1),
                         weight.estimate(self.box, 100, self.cfg, 1))
        self.box.update_faces([0, 1])
        with self.assertRaises(ValueError):
            weight.estimate(self.box, 15, self.cfg, 1)

    def test_multiple_objects_support_and_retractions(self):
        stream = BytesIO(b"""M83
G1 X25 E20
; CHANGE_LAYER
; start printing object, unique label id: 102
; FEATURE: Brim
G1 X1 E1
; FEATURE: Outer wall
G1 X2 E3
G1 E-.03
G1 E.03
G1 Y5 E-.5
G1 Y6 ; E20
G2 Y1 X2 I.5 J0 E1
; stop printing object, unique label id: 102
; start printing object, unique label id: 101
; FEATURE: Support
G1 X8 E4
; FEATURE: Support interface
G1 X7 E1
; FEATURE: Top surface
G1 X6 E2
; stop printing object, unique label id: 101
; FEATURE: Custom
G1 X25 E9
""")
        lengths, support, adhesion = weight._extrusions(stream, {b'101', b'102'})
        self.assertEqual(lengths, {b'101': 2., b'102': 4.})
        self.assertEqual((support, adhesion), (5., 1.))

    def test_single_object_without_cancel_labels(self):
        code = b"""M83
G1 X10 E200
; CHANGE_LAYER
; OBJECT_ID: 101
; FEATURE: Brim
G1 X5 E2
; FEATURE: Support
G1 X6 E4
; FEATURE: Outer wall
G1 X7 E3
; WIPE_START
G1 X10 E1
; WIPE_END
; CHANGE_LAYER
G1 X14 E100
; OBJECT_ID: 101
G1 E2
; FEATURE: Inner wall
G1 Y5 E1
; MACHINE_END_GCODE_START
G1 X12 E100
"""
        self.assertEqual(weight._extrusions(BytesIO(code), {b'101'}), ({b'101': 4.}, 4., 2.))
        for bad in (code.replace(b'101', b'102'), code.split(b'; MACHINE_END')[0]):
            with self.assertRaises(ValueError):
                weight._extrusions(BytesIO(bad), {b'101'})
        with self.assertRaises(ValueError):
            weight._extrusions(BytesIO(code), {b'101', b'102'})

    def test_unknown_gcode_only_reports_total(self):
        for mode, feature in [('M82','Inner wall'), ('M83','Unknown process'),
                              ('M83','Sparse infill')]:
            # Even with recognized features, an implausible total is rejected.
            z = BytesIO()
            with ZipFile(z, 'w') as fw:
                fw.writestr(slicer.SLICE, '<config><plate><metadata key="weight" value="35"/>'
                            '<object identify_id="101" skipped="false"/><filament id="1"/></plate></config>')
                fw.writestr(slicer.CODE, mode+'\n; CHANGE_LAYER\n'
                            '; start printing object, unique label id: 101\n; FEATURE: '+feature+
                            '\nG1 X2 E1\n; stop printing object, unique label id: 101\n')
            res = weight.from_slice(z, [dict(id='one')], self.cfg)
            self.assertEqual(res['total'], 35.)
            self.assertTrue(res['warnings'])
            self.assertIsNone(res['net'])
            self.assertFalse(res['perItem'])

    @unittest.skipUnless(os.getenv('PBS_TEST_STUDIO'), 'Set PBS_TEST_STUDIO for real slices')
    def test_real_support_brim_and_both_printers(self):
        import cadquery as cq
        post = cq.Workplane('XY').box(8,8,30).val()
        bracket = (cq.Workplane('XY').box(8,18,16).faces('>Z').workplane()
                   .box(48,18,3,centered=(True,True,False)).val())
        box = cq.Workplane('XY').box(32,32,6).val()
        with tempfile.TemporaryDirectory(prefix='PBS_weight_') as tmp:
            root = Path(tmp)
            items = []
            for i, obj in enumerate((post,bracket,box)):
                f = root / f'part{i}.stl'
                obj.exportStl(str(f))
                items.append(dict(name=f'Part_{i}',id=f't{i}',x=100+i*68,y=120,path=str(f),
                                  infill=30,support='normal'))
            items[0]['guard'] = {'brim_type':'outer_only','brim_width':'8'}
            for machine, nozzle in [('H2D',1), ('H2D',2), ('H2S',1)]:
                with self.subTest(machine=machine, nozzle=nozzle):
                    template = HERE/'templates'/(machine+'.json')
                    cfg = slicer.read_template(template)
                    result = slicer.export(template, machine, nozzle, items,
                                          dict(studio=os.environ['PBS_TEST_STUDIO'],mode='preview'),
                                          root, lambda _:None)
                    self.assertTrue(result['sliced'], result)
                    self.assertFalse(result['files'] or list(root.glob('*.3mf')))
                    report = result['mass']
                    self.assertFalse(report['warnings'])
                    self.assertGreater(report['support'], 0)
                    self.assertGreater(report['adhesion'], 0)
                    self.assertGreaterEqual(report['other'], report['adhesion'])
                    self.assertEqual(report['total'], result['grams'])
                    self.assertAlmostEqual(report['net'], sum(report['perItem'].values()), places=3)
                    self.assertAlmostEqual(report['net']+report['support']+report['other'],
                                           result['grams'], places=3)
                    for it in items:
                        quick = weight.estimate(it['path'], it['infill'], cfg, nozzle)
                        self.assertAlmostEqual(quick, report['perItem'][it['id']], delta=.2*quick)


if __name__=='__main__':
    unittest.main()
