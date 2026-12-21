"""Geometric regression tests for the selected-face mesh cutter."""
import io
import unittest

import numpy as np
import trimesh

from meshcut import cut


class MeshCutTests(unittest.TestCase):
    def setUp(self):
        self.stock = trimesh.creation.box([40., 30., 4.])
        self.origin = [0., 0., 2.]
        self.square = np.array([[-2., -2.], [2., -2.], [2., 2.], [-2., 2.]])

    def plate_cut(self, *loops, **kwargs):
        return cut(self.stock, self.origin, *np.eye(3), loops, **kwargs)

    def test_mixed_winding_and_round_trip(self):
        original = self.stock.vertices.copy()
        a, b = self.square - (12, 0), self.square[::-1] + (12, 0)
        out = self.plate_cut(a, b, margin=6., gap=20.)
        self.assertTrue(out.is_volume)
        self.assertEqual(out.euler_number, -2)
        self.assertAlmostEqual(out.volume, self.stock.volume - 128.)
        np.testing.assert_array_equal(original, self.stock.vertices)
        saved = trimesh.load_mesh(io.BytesIO(out.export(file_type='stl')), file_type='stl')
        self.assertTrue(saved.is_volume)
        self.assertEqual(saved.euler_number, -2)

    def test_rotated_mirrored_pocket(self):
        tr = trimesh.transformations.rotation_matrix(.45, [1., 2., 3.])
        tr[:3, 3] = [19., -23., 31.]
        self.stock.apply_transform(tr)
        u, v, n = tr[:3, :3].T
        origin = tr[:3, 3] + 2 * n
        out = cut(self.stock, origin, u, -v, n, [self.square + (5, 8)], depth=1.25)
        self.assertTrue(out.is_volume)
        self.assertEqual(out.euler_number, 2)
        self.assertAlmostEqual(out.volume, self.stock.volume - 20.)
        local = (out.vertices - origin) @ tr[:3, :3]
        floor = local[np.isclose(local[:, 2], -1.25)]
        np.testing.assert_allclose(floor[:, :2].mean(axis=0), [5., -8.], atol=1.e-6)

    def test_one_wall_of_curved_shell_and_opposite_wall_guard(self):
        tube = trimesh.creation.annulus(r_min=30., r_max=35., height=40., sections=180)
        args = (tube, [35., 0., 0.], *np.eye(3)[[1, 2, 0]], [self.square])
        out = cut(*args, depth=6.)
        self.assertTrue(out.is_volume)
        self.assertEqual(out.euler_number, tube.euler_number - 2)
        self.assertAlmostEqual(tube.volume - out.volume, 80., delta=1.)
        with self.assertRaises(ValueError):
            cut(*args)

    def test_volume_limit_and_disconnection(self):
        with self.assertRaisesRegex(ValueError, '体积'):
            self.plate_cut(self.square * 5)
        with self.assertRaisesRegex(ValueError, '体积'):
            self.plate_cut(self.square, max_fraction=.01)
        with self.assertRaisesRegex(ValueError, '切断'):
            self.plate_cut(self.square * (1, 7.5))

    def test_independent_budget_per_body(self):
        small = trimesh.creation.box([10., 10., 4.])
        small.apply_translation([32., 0., 0.])
        self.stock = trimesh.util.concatenate([self.stock, small])
        legal = self.plate_cut(self.square + (32, 0))
        self.assertAlmostEqual(legal.volume, self.stock.volume - 64.)
        with self.assertRaisesRegex(ValueError, '单个实体'):
            self.plate_cut(self.square * 1.5 + (32, 0))

    def test_protect_existing_void_and_validate_input(self):
        with self.assertRaises(ValueError):
            self.plate_cut(self.square, self.square + (5, 0), gap=1.5)
        with self.assertRaises(ValueError):
            self.plate_cut(self.square + (16, 0), margin=3.)
        for loops in [[], [self.square, self.square], [self.square[[0, 1, 3, 2]]],
                      [[[0, 0], [0, 1], [np.nan, 0]]]]:
            with self.subTest(loops=loops), self.assertRaises(ValueError):
                self.plate_cut(*loops)
        for kwargs in [dict(depth=-1), dict(depth=np.inf), dict(margin=-1), dict(gap=np.nan)]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.plate_cut(self.square, **kwargs)
        with self.assertRaises(ValueError):
            cut(self.stock, self.origin, [1, 0, 0], [1, 0, 0], [0, 0, 1], [self.square])
        self.stock = self.plate_cut(self.square)
        with self.assertRaises(ValueError):
            self.plate_cut(self.square * 2)
        self.stock.update_faces(np.arange(len(self.stock.faces) - 1))
        with self.assertRaisesRegex(ValueError, '封闭'):
            self.plate_cut(self.square + (8, 0))


if __name__ == '__main__':
    unittest.main()
