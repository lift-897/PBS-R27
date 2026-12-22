"""Offline through-all regressions using generated solids and real boolean cuts."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cadquery as cq
import shapely as shp
import trimesh

import cutdesign
import faceplan
import meshcut


def box(size, offset=(0, 0, 0)):
    return trimesh.creation.box(size).apply_translation(offset)


def settings(**extras):
    return dict(dict(face=dict(point=[0, 0, 12.5], normal=[0, 0, 1]), throughAll=True,
                     size=6., shapes=['circle'], margin=2., gap=2., centers=[[0., 0.]]), **extras)


def subtract(mesh, plan, through=True):
    return meshcut.cut(mesh, *(plan[k] for k in ('origin','u','v','normal','loops','depth')),
                       gap=plan['gap'], margin=plan['margin'], max_fraction=plan['maxFraction'],
                       through_all=through, return_layers=True)


class ThroughAll(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.body = box([90, 60, 25])
        self.channel = self.body.difference(box([82, 64, 17]))

    def check_preview(self, mesh, config, layers, material=None):
        src, dst = self.root/'input.stl', self.root/'output.stl'
        mesh.export(src)
        original = src.read_bytes()
        r = cutdesign.preview(src, src, dst, [], 'test', config, lambda _: None)
        self.assertEqual(src.read_bytes(), original)
        self.assertTrue(r['through'] and r['throughAll'] and r['config']['throughAll'])
        self.assertEqual(r['layerCounts'], [layers]*r['count'])
        self.assertEqual(r['layers'], layers)
        out = trimesh.load_mesh(dst)
        self.assertTrue(out.is_volume)
        before = trimesh.load_mesh(src)
        self.assertEqual(before.euler_number-out.euler_number, 2*layers*r['count'])
        self.assertTrue(0 < r['removedPct'] <= 100*r['maxFraction'])
        self.assertEqual(r['removedPct'], round(100*(1.-out.volume/before.volume), 2))
        replay = faceplan.plan(before, json.loads(json.dumps(r['config'], allow_nan=False)))
        self.assertEqual(replay['loops'], r['loops'])
        if material:
            self.assertAlmostEqual(r['materialDepth'], material, places=4)
            projected = sum(shp.Polygon(loop).area for loop in r['loops'])
            self.assertAlmostEqual(before.volume-out.volume, projected*material, delta=.003)
        return r

    def test_sealed_box_and_two_wall_channel(self):
        closed = self.body.difference(box([82, 52, 17]))
        self.check_preview(closed, settings(), 2, 8)
        grid = self.check_preview(self.channel, settings(centers=None,shapes=['slot','hexagon']), 2, 8)
        self.assertGreater(grid['count'], 2)
        self.assertEqual(grid['depth'], 25.05)
        self.assertGreaterEqual(grid['clearance'], 2.-1.e-5)

    def test_three_walls_and_normal_reversed(self):
        layers = self.body.difference([box([82,64,6], (0,0,-6)), box([82,64,6], (0,0,6))])
        r = self.check_preview(layers, settings(face=dict(point=[0,0,-12.5], normal=[0,0,-1]),
                                                centers=[[-8,0],[8,0]]), 3, 13)
        self.assertEqual(r['normal'], [0.,0.,-1.])
        with self.assertRaises(ValueError):
            subtract(layers, r, through=False)

    def test_rotated_wall_and_round_tube(self):
        rotation = trimesh.transformations.rotation_matrix(.61, [1.,-2.,3.])
        rotated = self.channel.copy().apply_transform(rotation)
        n = rotation[:3,2]
        self.check_preview(rotated, settings(face=dict(point=(12.5*n).tolist(), normal=n.tolist())), 2, 8)
        tube = trimesh.creation.annulus(28, 32, 80, sections=64)
        r = self.check_preview(tube, settings(face=dict(point=[32,0,0], normal=[1,0,0])), 2)
        self.assertTrue(r['curved'])

    def test_through_all_requires_opt_in_and_unambiguous_depth(self):
        for bad in (dict(depth=24),dict(throughAll=1),dict(throughAll='false')):
            with self.subTest(config=bad), self.assertRaises(ValueError):
                faceplan.plan(self.channel, settings(**bad))
        cfg = settings()
        cfg.pop('throughAll')
        plan = faceplan.plan(self.channel, cfg)
        self.assertAlmostEqual(plan['depth'], 4.05)
        original, counts = subtract(self.channel, plan, False)
        self.assertEqual(counts, [1])
        self.assertEqual(original.euler_number, self.channel.euler_number-2)
        with self.assertRaisesRegex(ValueError,'完整投影深度'):
            subtract(self.channel, plan)
        self.check_preview(self.body, settings(), 1, 25)

    def test_hidden_bore_counterbore_and_chamfer(self):
        # The bore and the seat are on the back wall only.
        drill = trimesh.creation.cylinder(3, 10, sections=48).apply_translation([0,0,-11])
        seat = trimesh.creation.cylinder(6, 3, sections=48).apply_translation([0,0,-12])
        stock = self.channel.difference([drill,seat])
        plan = faceplan.plan(stock, settings(centers=[[17,0]]))
        for x in (0, 7, 10, 39, 43):
            with self.subTest(x=x), self.assertRaises(ValueError):
                faceplan.plan(stock, dict(plan['config'], centers=[[x,0]]))
        out, levels = subtract(stock, plan)
        self.assertEqual(levels, [2])
        self.assertLess(out.volume, stock.volume)
        # A rear chamfer must remain clear even when the entry appears wide.
        src = self.root/'chamfer.stl'
        cq.Workplane('XY').box(90,60,25).faces('<Z').edges().chamfer(3).val().exportStl(str(src))
        chamfer = trimesh.load_mesh(src)
        with self.assertRaises(ValueError):
            faceplan.plan(chamfer, settings(centers=[[39,0]]))

    def test_partial_chip_or_failed_preview_never_replaces_good_output(self):
        clean = faceplan.plan(self.channel, settings())
        notch = box([4,5,8],(2,0,-11))
        with self.assertRaises(ValueError):
            subtract(self.channel.difference(notch), clean)
        self.check_preview(self.channel, settings(), 2)
        src, dst = self.root/'input.stl', self.root/'output.stl'
        good = dst.read_bytes()
        with self.assertRaises(ValueError):
            cutdesign.preview(src, src, dst, [], 'test', settings(centers=[[43,0]]), lambda _: None)
        self.assertEqual(good, dst.read_bytes())

    def test_disconnection_and_individual_body_budget(self):
        # A narrow bridge on the lower layer is severed by this cutter.
        legs = box([8,8,3],(-6,0,-10)).union([box([8,8,3],(6,0,-10)), box([8,2,3],(0,0,-10))])
        stock = trimesh.util.concatenate([self.body.copy().apply_scale([1,1,.2]), legs])
        plan = faceplan.plan(self.body, settings())
        with self.assertRaisesRegex(ValueError, '切断'):
            subtract(stock,plan)
        small = box([8,8,3],(0,0,-10))
        stock = trimesh.util.concatenate([box([90,60,4], (0,0,10.5)),small])
        with self.assertRaisesRegex(ValueError, '单个实体'):
            subtract(stock,plan)

    def test_step_and_stl_apply_reopen_reuses_exact_preview(self):
        self.enterContext(patch.dict(os.environ, SWPRINT_DATA=str(self.root),
                                     PBS_NO_STUDIO_OPEN='1',PBS_NO_UPDATE_CHECK='1'))
        import engine
        self.enterContext(patch.object(engine,'DATA',self.root))
        self.enterContext(patch.object(engine,'detect',return_value=''))
        self.enterContext(patch.object(engine,'cad_present',return_value=False))
        stock = cq.Workplane('XY').box(90,60,25).cut(cq.Workplane('XY').box(82,64,17)).val()
        for suffix in ('step','stl'):
            with self.subTest(kind=suffix):
                src = self.root/('printed_part.'+suffix)
                if suffix == 'step':
                    stock.exportStep(str(src))
                else:
                    stock.exportStl(str(src))
                original = src.read_bytes()
                app = engine.Engine()
                app.action('import', dict(path=src))
                part, = app.p['parts']
                args = dict(key=app.p['key'], id=part['id'])
                app.action('cutPreview', dict(args, config=settings()))
                preview = app.tool_result
                self.assertEqual(preview['report']['layerCounts'], [2])
                actual = app.checked_cut(part, preview).read_bytes()
                with self.assertRaises(ValueError):
                    app.action('cutApply', dict(args, token='stale'))
                app.action('cutApply', dict(args, token=preview['token']))
                app.persist()
                reopened = engine.Engine()
                reopened.action('open', dict(which=args['key']))
                saved, = reopened.p['parts']
                self.assertTrue(saved['cut']['report']['config']['throughAll'])
                self.assertEqual(reopened.checked_cut(saved,saved['cut']).read_bytes(), actual)
                self.assertEqual(src.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
