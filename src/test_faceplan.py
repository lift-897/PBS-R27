"""Mesh-only regression tests. Run python -m unittest test_faceplan from src."""
import json
import math
import unittest

import numpy as np
import shapely as shp
import trimesh

import faceplan
import meshcut


def box(size, offset=(0, 0, 0)):
    return trimesh.creation.box(size).apply_translation(offset)


def picked(point, normal=(0, 0, 1)):
    return dict(point=list(point), normal=list(normal))


class FacePlanTests(unittest.TestCase):
    def check(self, mesh, config):
        before = mesh.vertices.copy()
        result = faceplan.plan(mesh, config)
        data = json.loads(json.dumps(result, allow_nan=False))
        self.assertTrue(1 <= data['count'] <= 96)
        self.assertEqual(data['count'], len(data['loops']))
        self.assertEqual(data['count'], len(data['kinds']))
        self.assertEqual(data['count'], sum(data['counts'].values()))
        self.assertGreaterEqual(data['clearance'] + 1.e-5, data['margin'])
        self.assertLessEqual(data['areaPct'], 100 * data['maxFraction'] + .005)
        self.assertTrue(np.allclose(np.cross(data['u'], data['v']), data['normal']))
        replay = faceplan.plan(mesh, dict(data['config'], centers=data['centers']))
        for key in ('origin', 'normal', 'u', 'v', 'centers', 'kinds', 'loops', 'depth', 'turn'):
            self.assertEqual(data[key], replay[key])
        out = meshcut.cut(mesh, data['origin'], data['u'], data['v'], data['normal'],
                          data['loops'], data['depth'], gap=data['gap'], margin=data['margin'],
                          max_fraction=data['maxFraction'])
        self.assertTrue(out.is_volume)
        self.assertLess(out.volume, mesh.volume)
        self.assertLessEqual(1. - out.volume / mesh.volume, data['maxFraction'] + 1.e-6)
        np.testing.assert_array_equal(before, mesh.vertices)
        return data, out

    def test_strength_mixed_shapes_and_saved_preview(self):
        mesh = box((89, 55, 4))
        kinds = ['slot', 'ellipse', 'circle', 'hexagon', 'triangle']
        for name, cap, web in [('sturdy', .12, 2.4), ('balanced', .22, 1.6), ('light', .32, 1.2)]:
            with self.subTest(name=name):
                r, _ = self.check(mesh, dict(shapes=kinds, fillet=dict(slot=.75, triangle=0),
                                            strength=name, size=6., turn=True))
                self.assertEqual(r['radii']['slot'], .75)
                self.assertEqual(r['radii']['triangle'], 0)
                self.assertEqual(r['maxFraction'], cap)
                self.assertGreaterEqual(min(r['margin'], r['gap']), web)
                self.assertEqual(set(kinds), set(r['kinds']))
                self.assertEqual(r['loops'], faceplan.plan(mesh, r['config'])['loops'])

    def test_drag_and_collision_checks(self):
        mesh = box((75, 54, 4))
        r = faceplan.plan(mesh, dict(shapes=['circle'], size=6., gap=3., margin=2.))
        cfg = dict(r['config'], centers=[[-9., 0.], [9., 0.]])
        dragged, _ = self.check(mesh, cfg)
        self.assertEqual(dragged['centers'], cfg['centers'])
        for bad in ([[0, 0], [0, 0]], [[0, 0], [8, 0]], [[35, 0]], [[math.nan, 0]],
                    [[0, 0]] * 97, [[0, 1, 3]], []):
            with self.subTest(centers=bad), self.assertRaises(ValueError):
                faceplan.plan(mesh, dict(cfg, centers=bad))

    def test_boss_counterbore_and_cross_drilling(self):
        plate = box((86, 60, 5))
        boss = box((14, 14, 4), (18, 0, 4))
        hole = trimesh.creation.cylinder(3, 12, sections=48).apply_translation((-18, 0, 0))
        recess = trimesh.creation.cylinder(7, 3, sections=48).apply_translation((-18, 0, -2))
        cross = trimesh.creation.cylinder(.8, 80, sections=32)
        cross.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, [1, 0, 0]))
        mesh = plate.union(boss).difference([hole, recess, cross])
        r, _ = self.check(mesh, dict(face=picked((32, 0, 2.5)), shapes=['circle'], size=5.))
        self.assertAlmostEqual(r['thickness'], 5.)
        self.assertGreater(len(r['outlines']), 2)
        # The counterbore is invisible from the selected top face.
        for center in ([-18, 0], [-10, 0], [18, 0], [0, 15]):
            with self.subTest(center=center), self.assertRaises(ValueError):
                faceplan.plan(mesh, dict(r['config'], centers=[center]))

    def test_sloping_plate_and_arbitrary_orientation(self):
        mesh = box((58, 33, 5))
        mesh.vertices[mesh.vertices[:, 2] < 0, 2] += mesh.vertices[mesh.vertices[:, 2] < 0, 0] * .05
        transform = trimesh.transformations.rotation_matrix(.7, [1., -1., 1.])
        mesh.apply_transform(transform)
        n = transform[:3, 2]
        r, _ = self.check(mesh, dict(face=picked(n * 2.5, n)))
        self.assertTrue(np.allclose(n, r['normal']))
        self.assertGreater(r['depth'], 6.45)
        self.assertTrue(r['through'])

    def test_select_side_and_blind_pocket(self):
        mesh = box((48, 34, 20))
        face = picked((-24, 0, 0), (-1, 0, 0))
        r, out = self.check(mesh, dict(face=face, depth=3., shapes=['ellipse']))
        self.assertEqual(r['normal'], [-1., 0., 0.])
        self.assertFalse(r['through'])
        self.assertEqual(r['depth'], 3.)
        area = sum(shp.Polygon(loop).area for loop in r['loops'])
        self.assertAlmostEqual(mesh.volume - out.volume, area * 3., places=4)
        with self.assertRaises(ValueError):
            faceplan.plan(mesh, dict(face=face, depth=47.8))
        self.assertFalse(faceplan.plan(mesh, dict(face=face, depth=46.4))['through'])

    def test_oblique_narrow_strip(self):
        mesh = box((72, 7, 3)).apply_translation([0, 0, 13])
        mesh.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 4, [0, 0, 1]))
        r, _ = self.check(mesh, dict(face=picked((0, 0, 14.5)), shapes=['slot'],
                                     size=6., gap=1.6, margin=1.6))
        self.assertGreaterEqual(r['count'], 4)
        self.assertAlmostEqual(abs(r['u'][0]), math.sqrt(.5))
        self.assertAlmostEqual(abs(r['u'][1]), math.sqrt(.5))

    def test_round_tube_only_cuts_one_wall(self):
        mesh = trimesh.creation.annulus(28, 32, 80, sections=64)
        r, out = self.check(mesh, dict(face=picked((32, 0, 0), (1, 0, 0))))
        self.assertTrue(r['curved'])
        self.assertTrue(r['through'])
        self.assertLess(r['depth'], 20.)
        self.assertEqual(mesh.euler_number - out.euler_number, 2 * r['count'])
        with self.assertRaises(ValueError):
            faceplan.plan(mesh, dict(face=r['face'], depth=66.))

    def test_no_silent_face_substitution(self):
        mesh = box((45, 30, 3))
        for cfg in [dict(face=picked((22.5, 0, 0), (1, 0, 0))),
                    dict(face=picked((0, 0, 1.5), (0, 0, -1))),
                    dict(face=picked((0, 0, 5.))), dict(face=picked((0, 0, 0), (0, 0, 0))),
                    dict(strength='bad'), dict(panel=9), dict(turn=2), dict(depth=0),
                    dict(strength='sturdy', gap=2.), dict(strength='balanced', margin=1.2)]:
            with self.subTest(config=cfg), self.assertRaises(ValueError):
                faceplan.plan(mesh, cfg)
        with self.assertRaises(ValueError):
            faceplan.plan(mesh.submesh([[0, 1]], append=True), {})


if __name__ == '__main__':
    unittest.main()
