"""Offline trajectory checks. No printer, network or controller is accessed."""
from pathlib import Path
import json
import os
from tempfile import TemporaryDirectory
import unittest

import pathcheck


def trace(owner, points, kind='Outer wall', width=.5):
    x, y = points[0]
    return '\n'.join([
        f'; OBJECT_ID: {owner}', f'; start printing object, unique label id: {owner}',
        f'G1 X{x} Y{y}', 'G1 E.4', f'; FEATURE: {kind}', f'; LINE_WIDTH: {width}',
        *(f'G1 X{a} Y{b} E.01' for a, b in points[1:]),
        f'; stop printing object, unique label id: {owner}', ''])


def layer(body, z=.2):
    return f'; CHANGE_LAYER\n; Z_HEIGHT: {z}\nG1 Z{z}\n' + body


def check(body, count=2, machine='H2D', nozzle=2):
    template = Path(__file__).parent/'templates'/(machine+'.json')
    cfg = json.loads(template.read_text(encoding='utf8'))
    g = ('G90\nM83\n' + body + '\n; MACHINE_END_GCODE_START\n').encode()
    records = [dict(id=101+i, label=chr(65+i)) for i in range(count)]
    result = pathcheck.inspect(g, records, machine, nozzle, cfg)
    return json.loads(json.dumps(result, allow_nan=False))


class Paths(unittest.TestCase):
    ring = trace(101, [(60, 40), (180, 40), (180, 160), (60, 160), (60, 40)])
    inner = trace(102, [(80, 80), (130, 80), (130, 120), (80, 120), (80, 80)])

    def test_true_nested_gap_and_travel(self):
        move = 'G1 X110 Y100 E-.2\nG1 X95 Y55\nG1 F3000\nG3 Z.4 I1 J0 P1\nG1 Z.2\n'
        data = check(layer(self.ring + move + self.inner))
        self.assertEqual(data['first_layer_gap_mm'], 19.5)
        self.assertCountEqual(data['closest_parts'], ['A', 'B'])
        self.assertFalse(data['warnings'])
        self.assertEqual(data['first_layer_segments'], {'model':8})

    def test_variable_width_brim_and_support(self):
        body = (self.ring + trace(101, [(68, 60), (68, 100)], 'Brim', .6) +
                self.inner + trace(102, [(71, 63), (71, 110)], 'Support', .4))
        data = check(layer(body))
        self.assertEqual(data['first_layer_gap_mm'], 2.5)
        self.assertIn('经验', data['warnings'][0])
        self.assertEqual(data['segments'], {'model':8, 'brim':1, 'support':1})

    def test_brim_or_support_collision(self):
        for kind in ('Brim', 'Support', 'Support interface'):
            extra = trace(102, [(60.42, 55), (60.42, 99)], kind)
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, '第 1 层.*重叠'):
                check(layer(self.ring + self.inner + extra))

    def test_an_upper_support_crosses_the_ring(self):
        second = self.ring + trace(102, [(55, 70), (80, 70)], 'Support')
        with self.assertRaisesRegex(ValueError, '第 2 层.*重叠'):
            check(layer(self.ring + self.inner) + layer(second, .4))

    def test_boundaries_by_nozzle_and_bead_radius(self):
        cases = [('H2D', 1, 324.8), ('H2D', 2, 25.2), ('H2S', 1, 339.8)]
        for machine, nozzle, x in cases:
            with self.subTest(machine=machine, nozzle=nozzle), self.assertRaisesRegex(ValueError, '打印范围'):
                check(layer(trace(101, [(x, 20), (x, 50)])), 1, machine, nozzle)
        with self.assertRaisesRegex(ValueError, '打印范围'):
            check(layer(trace(101, [(44, 319.9), (66, 319.9)], 'Support')), 1)

    def test_single_label_and_support_contact(self):
        # Single-object Studio output may omit the start/stop pair.
        single = '; OBJECT_ID: 101\nG1 X35 Y50\n; FEATURE: Support\n; LINE_WIDTH: 0.5\nG1 Y55 E.2\n'
        info = check(layer(single) + layer(self.ring.replace(
            '; start printing object, unique label id: 101', ''), .4), 1)
        self.assertEqual(info['layers'], 2)
        self.assertIsNone(info['first_layer_gap_mm'])
        self.assertEqual(info['first_layer_segments'], {'support':1})

    def test_no_contact_and_unverifiable_paths(self):
        bad = [self.ring, self.ring + trace(102, [(70, 60), (70, 100)], 'Brim'),
               self.ring + self.inner.replace('E.01', 'E-.1'),
               self.ring + self.inner.replace('102', '999'),
               self.ring.replace('0.5', 'nan') + self.inner,
               'G91\n'+self.ring+self.inner, 'M82\n'+self.ring+self.inner,
               self.ring + self.inner.replace('G1 X130 Y80 E', 'G2 X130 Y80 E'),
               self.ring.replace('Outer wall', 'Unknown') + self.inner]
        for i, body in enumerate(bad):
            with self.subTest(i=i), self.assertRaises(ValueError):
                check(layer(body))
        with self.assertRaisesRegex(ValueError, '首层路径高度'):
            check(layer(self.ring+self.inner, z=2))
        with self.assertRaisesRegex(ValueError, '缺少实际模型'):
            check(layer(self.ring+self.inner.replace('Outer wall', 'Support')))

    @unittest.skipUnless(os.environ.get('PBS_TEST_STUDIO'), 'requires local Studio CLI')
    def test_real_nested_part_with_supports(self):
        import slicer
        import trimesh

        outer = trimesh.creation.annulus(r_min=50, r_max=58, height=4, sections=128)
        block = trimesh.creation.box([9, 9, 6])
        cap = trimesh.creation.box([28, 14, 3]).apply_translation([0, 0, 3])
        with TemporaryDirectory(prefix='pbs_path_test_') as tmp:
            root = Path(tmp)
            items = []
            for name, mesh in [('ring', outer), ('nested', block.union(cap))]:
                path = root / (name+'.stl')
                mesh.export(path)
                size = mesh.extents.tolist()
                items.append(dict(part=name, name=name, copy=1, x=165, y=160,
                                  w=size[0], d=size[1], size=size, face='Z', path=str(path),
                                  infill=30, support='inherit'))
            settings = dict(mode='print', studio=os.environ['PBS_TEST_STUDIO'])
            template = Path(__file__).parent/'templates/H2D.json'
            result = slicer.export(template, 'H2D', 2, items, settings, root,
                                   progress=lambda _: None)
            self.assertTrue(result['sliced'], result.get('slice_error'))
            paths = result['paths']
            self.assertGreater(paths['first_layer_segments']['support'], 0)
            self.assertGreater(paths['first_layer_gap_mm'], 20)
            self.assertCountEqual(paths['closest_parts'], ['ring', 'nested'])


if __name__ == '__main__':
    unittest.main()
