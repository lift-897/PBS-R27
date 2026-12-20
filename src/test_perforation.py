"""Run with python -m unittest test_perforation from src, without a printer."""
import itertools
import json
import math
from pathlib import Path
import tempfile
import unittest
import zipfile

import cadquery as cq
import numpy as np

import geo
import perforation as cuts


class PerforationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.plate = cq.Workplane('XY').box(74, 46, 4)

    def sample(self, prefix):
        with zipfile.ZipFile(Path(__file__).with_name('sample.zip')) as archive:
            name = next(n for n in archive.namelist() if n.startswith(prefix))
            src = self.folder / (prefix + '.step')
            src.write_bytes(archive.read(name))
            return src

    def check_report(self, report):
        self.assertGreater(report['count'], 0)
        self.assertLessEqual(report['count'], 96)
        self.assertEqual(sum(report['counts'].values()), report['count'])
        self.assertGreaterEqual(report['clearance']+.0001, report['margin'])
        self.assertLessEqual(report['removedPct'], 32)
        self.assertGreater(report['removedPct'], 0)
        json.dumps(report, allow_nan=False)

    def test_bundled_windowed_tray_with_counterbores(self):
        src = self.sample('01_')
        dst = self.folder / 'first.stl'
        original = src.read_bytes()
        before = geo.scan(src, dst)
        topology = geo._validated_mesh(dst).euler_number
        after = geo.apply(src, dst, [], cutouts={'shapes':['hexagon']})
        report = after['cutouts']
        self.check_report(report)
        self.assertEqual(after['holes'], before['holes'])
        self.assertEqual(after['size'], before['size'])
        self.assertEqual(geo._validated_mesh(dst).euler_number, topology-2*report['count'])
        self.assertEqual(report['thickness'], 5.)
        self.assertGreater(report['radii']['hexagon'], 0.)
        self.assertGreater(report['removedPct'], 10.)
        self.assertEqual(src.read_bytes(), original)
        again = geo.apply(src, dst, [], cutouts=report['config'])
        self.assertEqual(report, again['cutouts'])
        self.assertAlmostEqual(after['volume'], again['volume'], places=4)

    def test_mixed_profiles_and_manual_radii_after_compensation(self):
        src = self.sample('01_')
        dst = self.folder / 'print.stl'
        before = geo.scan(src, dst)
        through = next(r for r in before['holes'] if r.get('d') == 3.4)
        fillet = {'slot':1.1, 'hexagon':0., 'triangle':.4}
        cfg = dict(shapes=['slot','ellipse','circle','hexagon','triangle'],
                   size=7., gap=2.5, margin=3., fillet=fillet)
        result = geo.apply(src, dst, [dict(through, delta=.4)], cutouts=cfg)
        report = result['cutouts']
        self.check_report(report)
        self.assertEqual(report['config'], cfg)
        self.assertEqual(set(report['counts']), set(cfg['shapes']))
        self.assertLessEqual(max(report['counts'].values())-min(report['counts'].values()), 1)
        self.assertEqual(next(h['d'] for h in result['holes'] if h['id']==through['id']), 3.8)
        self.assertTrue(geo._validated_mesh(dst).is_volume)

    def test_clearance_to_hidden_pocket_and_cross_drilling(self):
        stock = self.plate.faces('>Z').workplane().rect(21,12).cutBlind(-1.2)
        stock = stock.faces('>Y').workplane().hole(1.5).val()
        out, rep = cuts.apply(stock, dict(shapes=['circle'], size=6, margin=2, gap=2))
        self.check_report(rep)
        cylinders = [f for f in out.Faces() if f.geomType()=='CYLINDER' and f.BoundingBox().zlen > 3.99]
        self.assertEqual(len(cylinders), rep['count'])
        for pair in itertools.combinations(cylinders, 2):
            self.assertGreaterEqual(pair[0].distance(pair[1]), 2.-1.e-5)
        self.assertTrue(all(abs(f.Center().x) >= 5.75-1.e-5 for f in cylinders))
        self.assertTrue(all(abs(f.Center().x) >= 15.5-1.e-5 or abs(f.Center().y) >= 11-1.e-5 for f in cylinders))

    def test_exact_margin_and_sharp_slot(self):
        out, rep = cuts.apply(cq.Workplane('XY').box(10,10,3).val(),
                              dict(shapes=['circle'],size=6,margin=2,gap=2))
        self.assertEqual(rep['count'],1)
        self.assertAlmostEqual(out.Volume(), 300-27*math.pi, places=5)
        for radius in (0., 'auto'):
            out, rep = cuts.apply(self.plate.val(), dict(shapes=['slot'],size=8,fillet=radius))
            self.check_report(rep)
            self.assertEqual(rep['radii']['slot'], 0. if radius==0 else 2.)
            self.assertEqual(any(f.geomType()=='CYLINDER' for f in out.Faces()),radius=='auto')

    def test_rotated_plate_and_ellipse(self):
        stock = self.plate.edges('|Z').fillet(5).rotate((0,0,0),(1,-1,1),33).translate((12,25,-19)).val()
        out, rep = cuts.apply(stock,dict(shapes=['ellipse']))
        self.check_report(rep)
        self.assertEqual(rep['thickness'], 4.)
        self.assertGreater(abs(rep['normal'][0]), .1)
        self.assertTrue(out.isValid())
        self.assertTrue(np.allclose(cuts._bounds(out),cuts._bounds(stock),atol=.0001,rtol=0))

    def test_invalid_parameters_and_unsupported_shapes_leave_mesh_alone(self):
        src = self.sample('02_')
        dst = self.folder/'preview.stl'
        dst.write_bytes(b'previous mesh')
        with self.assertRaisesRegex(ValueError,'平板'):
            geo.apply(src,dst,[],cutouts={})
        self.assertEqual(dst.read_bytes(), b'previous mesh')
        for cfg in (dict(shapes=[]), dict(shapes=['circle','circle']), dict(shapes=['bad']),
                    dict(shapes=['slot'], size=6, fillet=2), dict(gap=1.), dict(margin=1.),
                    dict(size=math.nan), dict(size=True), dict(margin=1.e20),
                    dict(fillet=-.5), dict(size=100), dict(shapes=['triangle'],fillet=.01)):
            with self.subTest(cfg=cfg), self.assertRaises(ValueError):
                cuts.apply(self.plate.val(),cfg)
        compound = cq.Compound.makeCompound([self.plate.val(), self.plate.translate((0,0,9)).val()])
        with self.assertRaisesRegex(ValueError, '单个有效实体'):
            cuts.apply(compound,{})


if __name__ == '__main__':
    unittest.main()
