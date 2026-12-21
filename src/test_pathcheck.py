"""Offline trajectory checks. No printer, network or controller is accessed."""
from pathlib import Path
import json
import os
from tempfile import TemporaryDirectory
import unittest

import pathcheck
import machines


def trace(owner, points, kind='Outer wall', width=.5):
    x, y = points[0]
    return '\n'.join([
        f'; OBJECT_ID: {owner}', f'; start printing object, unique label id: {owner}',
        f'G1 X{x} Y{y}', 'G1 E.4', f'; FEATURE: {kind}', f'; LINE_WIDTH: {width}',
        *(f'G1 X{a} Y{b} E.01' for a, b in points[1:]),
        f'; stop printing object, unique label id: {owner}', ''])


def layer(body, z=.2):
    return f'; CHANGE_LAYER\n; Z_HEIGHT: {z}\nG1 Z{z}\n' + body


def check(body, count=2, machine='H2D', nozzle=2, cfg=None):
    if cfg is None:
        template = Path(__file__).parent/'templates'/(machine+'.json')
        cfg = json.loads(template.read_text(encoding='utf8'))
    g = ('G90\nM83\n' + body + '\n; MACHINE_END_GCODE_START\n').encode()
    records = [dict(id=101+i, label=chr(65+i)) for i in range(count)]
    result = pathcheck.inspect(g, records, machine, nozzle, cfg)
    return json.loads(json.dumps(result, allow_nan=False))


def synthetic(machine, **overrides):
    # Deliberately oversize the mock profile. The catalog must still constrain it.
    data = dict(printer_model='Bambu Lab '+machine, use_relative_e_distances='1',
                printable_height='999', initial_layer_print_height='.2')
    data.update(overrides)
    return data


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

    def test_temporal_travel_screen_and_raised_crossing(self):
        bead = trace(101, [(90,60),(90,100)])
        crossing = 'G1 X70 Y75\nG1 X110 Y75\n'
        # All moves before extrusion cannot hit a future wall.
        before = check(layer(crossing+bead),1)['travel']
        self.assertEqual(before['candidates'],0)
        raised = check(layer(bead+'G1 Z.6\n'+crossing+'G1 Z.2\n'),1)['travel']
        self.assertEqual(raised['candidates'],0)
        crossing = check(layer(bead+crossing),1)['travel']
        self.assertEqual(crossing['candidates'],1)
        self.assertFalse(crossing['complete'])
        self.assertEqual(crossing['examples'][0]['from'],[70,75,.2])
        self.assertEqual(crossing['examples'][0]['role'],'模型')

    def test_travel_descent_previous_layer_and_incomplete_paths(self):
        bead = trace(101, [(90,60),(90,100)])
        descend = 'G1 X90.2 Y75\nG1 Z.2\nG1 Z.4\nG3 Z.6 I1 J0 P1\nG1 Z.4\n'
        report = check(layer(bead)+layer(descend+bead,.4),1)['travel']
        self.assertEqual(report['candidates'],1)
        self.assertEqual(report['examples'][0]['depositedLayer'],1)
        self.assertEqual(report['examples'][0]['layer'],2)
        self.assertEqual(report['descending'],1)
        self.assertGreater(report['unassessed'],0)
        self.assertFalse(report['complete'])
        outside = check(layer(bead)+layer(descend.replace('X90.2','X90.3')+bead,.4),1)['travel']
        self.assertEqual(outside['candidates'],0)

    def test_travel_candidates_are_bounded_and_do_not_promise_clearance(self):
        bead = trace(101, [(90,60),(90,100)])
        report = check(layer(bead+'G1 X70 Y75\nG1 X110 Y75\n'*12),1)['travel']
        self.assertGreater(report['candidates'],8)
        self.assertEqual(len(report['examples']),8)
        self.assertIn('不能',report['summary'])
        retract = check(layer(bead+'G1 X70 Y75\nG1 X110 Y75 E-.01\n'),1)['travel']
        self.assertEqual(retract['retracting'],1)
        self.assertTrue(retract['examples'][0]['retracting'])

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

    def test_all_catalog_tools_cap_xyz(self):
        body = trace(101, [(50,50), (60,70)])
        for machine, model in machines.MODELS.items():
            for tool in model['tools']:
                nozzle = tool['nozzle']
                left, right, top, height = tool['limits']
                cfg = synthetic(machine)
                with self.subTest(machine=machine, nozzle=nozzle):
                    valid = layer(body) + layer(body, height)
                    self.assertEqual(check(valid, 1, machine, nozzle, cfg)['layers'], 2)
                    for x, y in [(left+.2, 55), (right-.2, 55), (50, top-.2)]:
                        outside = trace(101, [(50,50), (x,y)])
                        with self.assertRaisesRegex(ValueError, '打印范围'):
                            check(layer(outside), 1, machine, nozzle, cfg)
                    with self.assertRaisesRegex(ValueError, '高度异常'):
                        check(layer(body) + layer(body, height+.2), 1, machine, nozzle, cfg)

    def test_exclusions_all_layers_and_line_width(self):
        # Its bounding box clips the forbidden corner, but the path does not.
        good = trace(101, [(20,10), (20,35), (10,35)])
        for machine in ('X1', 'X1 Carbon', 'X1E', 'P1P', 'P1S'):
            cfg = synthetic(machine)
            self.assertEqual(check(layer(good), 1, machine, 1, cfg)['segments'], {'model':2})
            for role in ('Brim', 'Support interface', 'Outer wall'):
                touch = trace(101, [(18.25,12), (18.25,20)], role)
                with self.subTest(machine=machine, role=role):
                    with self.assertRaisesRegex(ValueError, '第 1 层.*禁区'):
                        check(layer(good+touch), 1, machine, 1, cfg)
                    with self.assertRaisesRegex(ValueError, '第 2 层.*禁区'):
                        check(layer(good)+layer(good+touch,.4), 1, machine, 1, cfg)
            cross = trace(101, [(1,30), (20,1)])
            with self.assertRaisesRegex(ValueError, '禁区'):
                check(layer(cross), 1, machine, 1, cfg)

    def test_local_profile_can_only_restrict(self):
        items = layer(self.ring) + layer(self.ring,.4)
        for cfg in [synthetic('A1'), synthetic('H2D', pbs_geometry_only=True),
                    synthetic('H2D', extruder_printable_height=['320','.3']),
                    synthetic('H2D', printable_height='.2', extruder_printable_height=['320','325']),
                    synthetic('H2D', extruder_printable_height=['320'])]:
            with self.subTest(cfg=cfg), self.assertRaises(ValueError):
                check(items, 1, 'H2D', 2, cfg)
        wrong_z = items.replace('G1 Z0.4', 'G1 Z0.401')
        with self.assertRaisesRegex(ValueError, '层高'):
            check(wrong_z, 1, 'H2D', 2, synthetic('H2D', printable_height='.4'))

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
            settings = dict(mode='preview', studio=os.environ['PBS_TEST_STUDIO'])
            template = Path(__file__).parent/'templates/H2D.json'
            result = slicer.export(template, 'H2D', 2, items, settings, root,
                                   progress=lambda _: None)
            self.assertTrue(result['sliced'], result.get('slice_error'))
            self.assertFalse(result['files'] or list(root.glob('*.3mf')))
            self.assertTrue(result['releaseBlocked'])
            paths = result['paths']
            self.assertFalse(paths['travel']['complete'])
            self.assertGreater(paths['travel']['moves'], 0)
            self.assertGreater(paths['first_layer_segments']['support'], 0)
            self.assertGreater(paths['first_layer_gap_mm'], 20)
            self.assertCountEqual(paths['closest_parts'], ['ring', 'nested'])


if __name__ == '__main__':
    unittest.main()
