"""Offline checks of selected-tool geometry, process and material boundaries."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import guard_limits
import slicer
import spaghetti


class Advisory(unittest.TestCase):
    def setUp(self):
        self.cfg = slicer.read_template(HERE/'templates/H2D.json')
        self.face = dict(height=32, span=[8, 8], area=64, flat=True, stable=True, margin=4, overhang=300)
        self.item = dict(part='a', face='Z', w=8, d=8, x=100, y=100, size=[8, 8, 32])
        self.tray = [self.item]
        self.plates = dict(trays=[self.tray], faces={'a': {'-Z': self.face}})

    def review(self, nozzle=2, *, strict=False):
        machine = self.cfg['printer_model'].removeprefix('Bambu Lab ')
        with patch.object(slicer, 'read_template', return_value=self.cfg):
            risks = spaghetti.assess(self.plates, '', machine, nozzle, strict_official=strict)
        self.plates['risks'] = risks
        return risks['a']

    def test_strict_read_only_and_compatible_separation(self):
        before = copy.deepcopy(self.cfg)
        r = self.review(strict=True)
        self.assertTrue(r['checks']['xy'] and r['checks']['z'] and r['checks']['speed'])
        self.assertEqual((r['checks']['maxZ'], r['checks']['limitZ']), (32, 325))
        advice = {a['key']: a['after'] for a in r['advisory']}
        self.assertEqual(advice['initial_layer_speed'], '≤ 30 mm/s')
        self.assertEqual(advice['initial_layer_infill_speed'], '≤ 60 mm/s')
        self.assertIn('support', advice)
        self.assertIn('brim', advice)
        self.assertFalse(r['options'] or r['proposals'])
        with self.assertRaises(ValueError):
            spaghetti.apply_fields(self.plates, {'a': ['brim']})
        r = self.review()
        self.assertIn('outer_wall_speed', r['options'])
        self.assertNotIn('initial_layer_speed', r['options'])
        with self.assertRaises(ValueError):
            spaghetti.apply_fields(self.plates, {'a': ['initial_layer_speed']})
        self.assertNotIn('guard', self.item)
        self.assertEqual(self.cfg, before)

    def test_worst_copy_across_plates_and_tool_specific_z(self):
        self.plates['trays'].append([dict(self.item, size=[8, 8, 322], copy=2)])
        r = self.review(1)
        self.assertEqual((r['checks']['maxZ'], r['checks']['limitZ']), (322, 320))
        self.assertFalse(r['checks']['z'] or r['options'])
        self.assertTrue(self.review(2)['checks']['z'])
        self.cfg['extruder_printable_height'][1] = '321'
        self.assertFalse(self.review(2)['checks']['z'])
        self.cfg['printable_height'] = '300'
        self.assertEqual(self.review(2)['checks']['limitZ'], 300)
        self.cfg = slicer.read_template(HERE/'templates/H2S.json')
        self.assertTrue(self.review(1)['checks']['z'])

    def test_tighter_tool_area_and_exclusion(self):
        self.item.update(x=20)
        self.assertTrue(self.review(1)['checks']['xy'])
        self.assertFalse(self.review(2)['checks']['xy'])
        self.cfg['extruder_printable_area'][0] = '18x0,325x0,325x320,18x320'
        self.assertFalse(self.review(1)['checks']['xy'])
        self.cfg.update(bed_exclude_area=['90x90', '99x90', '99x110', '90x110'])
        self.item.update(x=100)
        self.assertFalse(self.review()['checks']['xy'])
        self.item.update(x=107)
        r = self.review(strict=True)
        self.assertTrue(r['checks']['xy'])
        self.assertNotIn('brim', [a['key'] for a in r['advisory']])

    def test_nominal_feed_limits_selected_tool_and_export(self):
        self.cfg['machine_max_speed_y'][0] = '28.7'
        self.cfg['outer_wall_speed'][3] = '24'
        r = self.review()
        vals = r['options']['outer_wall_speed'].split(',')
        self.assertEqual(vals[:3], self.cfg['outer_wall_speed'][:3])
        self.assertEqual(vals[3:], ['24', '28', '28', '28'])
        self.assertEqual(next(f['after'] for f in r['proposals']
                              if f['key'] == 'outer_wall_speed'), '上限 28 mm/s')
        self.assertEqual(next(f['after'] for f in r['advisory']
                              if f['key'] == 'initial_layer_speed'), '≤ 28 mm/s')
        spaghetti.apply_fields(self.plates, {'a': ['outer_wall_speed']})
        spaghetti.export_options(self.item, self.cfg, 2, self.tray)
        self.cfg['machine_max_speed_x'][0] = '22'
        with self.assertRaises(ValueError):
            spaghetti.export_options(self.item, self.cfg, 2, self.tray)

    def test_volumetric_ratio_and_filament_feed(self):
        self.cfg['filament_max_volumetric_speed'][1] = '3.05'
        self.cfg['filament_flow_ratio'][2] = '1.25'
        self.cfg['print_flow_ratio'] = '1.1'
        caps, _ = guard_limits.speed_envelope(self.cfg, 2)
        self.assertEqual(caps['outer_wall_speed'], int(3.05/(1.25*1.1*.42*.2)))
        self.cfg['machine_max_speed_e'][0] = '1'
        caps, _ = guard_limits.speed_envelope(self.cfg, 2)
        self.assertEqual(caps['outer_wall_speed'], 20)
        self.cfg['initial_layer_speed'] = ['12']*7
        self.assertNotIn('initial_layer_speed', [a['key'] for a in self.review()['advisory']])

    def test_incomplete_speed_evidence_and_geometry_only(self):
        for key, val in [('machine_max_speed_e', ['nan']), ('filament_max_volumetric_speed', []),
                         ('filament_adaptive_volumetric_speed', ['1']*12),
                         ('inner_wall_speed', ['0']*7), ('layer_height', 'auto')]:
            with self.subTest(key=key), patch.dict(self.cfg, {key: val}):
                r = self.review()
                self.assertIsNone(r['checks']['speed'])
                self.assertFalse(any('speed' in k for k in r['options']))
                self.assertNotIn('mm/s', str(r['advisory']))
        self.cfg.update(printer_model='Bambu Lab P1S', pbs_geometry_only=True)
        r = self.review(1)
        self.assertTrue(r['advisory'])
        self.assertEqual(r['checks']['limitZ'], 250)
        self.assertFalse(r['proposals'] or r['options'])
        self.assertNotIn('mm/s', str(r['advisory']))

    def test_export_rechecks_current_geometry_and_neighbors(self):
        self.review()
        spaghetti.apply_fields(self.plates, {'a': ['brim']})
        self.tray.append(dict(self.item, x=116, part='b', guard={}))
        with self.assertRaisesRegex(ValueError, 'Brim'):
            spaghetti.export_options(self.item, self.cfg, 2, self.tray)
        self.tray.pop()
        self.item.update(x=30)
        with self.assertRaisesRegex(ValueError, 'Brim'):
            spaghetti.export_options(self.item, self.cfg, 2, self.tray)
        self.item.update(x=100, size=[8, 8, 326])
        with self.assertRaisesRegex(ValueError, '高度'):
            spaghetti.export_options(self.item, self.cfg, 2, self.tray)

    def test_raft_needs_a_slice(self):
        self.cfg['raft_layers'] = '2'
        r = self.review()
        self.assertIsNone(r['checks']['z'])
        self.assertFalse(r['options'])
        self.assertIn('筏层', str(r['advisory']))

    def test_incomplete_profile_area_is_advisory_only(self):
        self.cfg['extruder_printable_area'][1] = 'unknown'
        r = self.review()
        self.assertIsNone(r['checks']['xy'])
        self.assertIsNone(r['checks']['limitZ'])
        self.assertFalse(r['options'])
        self.assertIn('预设不完整', str(r['advisory']))
        with self.assertRaisesRegex(ValueError, '喷嘴限高'):
            guard_limits.envelope(self.cfg, 'H2D', 2)

    def test_nested_export_rechecks_reserved_space_on_actual_mesh(self):
        import trimesh
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder/'ring.stl'
        trimesh.creation.annulus(r_min=30, r_max=46, height=4).export(path)
        self.tray.append(dict(id='ring', part='outer', x=100, y=100, path=str(path),
                              size=[92, 92, 4], w=92, d=92))
        self.item.update(id='part', nestedIn='ring', nestGap=14,
                         guard=dict(brim_type='outer_only', brim_width='5'))
        spaghetti.export_options(self.item, self.cfg, 2, self.tray)
        self.item['x'] += 16
        with self.assertRaisesRegex(ValueError, 'Brim'):
            spaghetti.export_options(self.item, self.cfg, 2, self.tray)


if __name__ == '__main__':
    unittest.main()
