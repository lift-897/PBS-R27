"""Offline tests for source checks; set PBS_TEST_STUDIO to check installed profiles."""
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import filaments
import slicer
import trustcheck


class TrustTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix='pbs-audit-')
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.base = trustcheck._TEMPLATES / 'H2D.json'
        self.cfg = slicer.read_template(self.base)

    def inspect(self, cfg, **opts):
        result = trustcheck.audit(cfg, 'H2D', 2, **opts)
        json.dumps(result, allow_nan=False)
        return result

    def assertBlocked(self, result):
        self.assertEqual(result['level'], 'blocked')
        self.assertFalse(result['project'] or result['print'])
        self.assertTrue(result['issues'])

    def test_offline_keeps_known_project(self):
        for m,n in [('H2D', 1), ('H2D', 2), ('H2S', 1)]:
            path = trustcheck._TEMPLATES / (m+'.json')
            before = path.read_bytes()
            r = trustcheck.audit(path, m, n)
            self.assertEqual(r['level'], 'review')
            self.assertFalse(r['print'])
            self.assertTrue(r['project'])
            self.assertEqual(r['changes'], [])
            self.assertTrue(r['issues'])
            fields = {row['key']: row for row in r['fields']}
            self.assertEqual(fields['nozzle_temperature']['after'], '220')
            self.assertEqual(fields['filament_max_volumetric_speed']['after'], '25')
            self.assertIn('machine_start_gcode', fields)
            self.assertEqual(path.read_bytes(), before)

    def test_modified_builtin_not_a_new_reference(self):
        cfg = dict(self.cfg, wall_loops='4')
        (self.folder/'H2D.json').write_text(json.dumps(cfg), 'utf8')
        with patch.object(trustcheck, '_TEMPLATES', self.folder):
            self.assertBlocked(self.inspect(cfg))

    def test_custom_process_and_diff(self):
        cfg = dict(self.cfg, wall_loops='4', enable_support='0', sparse_infill_density='45%',
                   sparse_infill_pattern='gyroid', support_type='normal(auto)',
                   support_threshold_angle='45', initial_layer_speed=['30']*7,
                   initial_layer_infill_speed=['60']*7)
        initial = deepcopy(cfg)
        r = self.inspect(cfg)
        self.assertTrue(r['project'], r['issues'])
        self.assertEqual(cfg, initial)
        rows = {row['key']: row for row in r['changes']}
        self.assertEqual(rows['wall_loops']['before'], '2')
        self.assertEqual(rows['wall_loops']['after'], '4')
        self.assertEqual(rows['support_type']['source'], '模板')
        self.assertNotIn('enable_prime_tower', rows)

    def test_protected_and_unknown_settings(self):
        for key in ('machine_start_gcode','machine_end_gcode','before_layer_change_gcode',
                    'filament_start_gcode','filament_end_gcode','change_filament_gcode',
                    'layer_change_gcode','time_lapse_gcode','machine_pause_gcode',
                    'machine_max_acceleration_x','machine_max_speed_x','z_hop','z_hop_types',
                    'filament_retraction_speed','filament_flow_ratio','filament_max_volumetric_speed',
                    'nozzle_temperature','nozzle_temperature_initial_layer','textured_plate_temp',
                    'curr_bed_type','nozzle_diameter','nozzle_volume_type','printer_model',
                    'printable_area','print_sequence','unknown_settings','post_process'):
            with self.subTest(key=key):
                value = self.cfg.get(key, '')
                after = ['unknown']+value[1:] if isinstance(value, list) else 'unknown'
                r = self.inspect(dict(self.cfg, **{key:after}))
                self.assertBlocked(r)
                self.assertEqual(r['changes'][0]['key'], key)
                self.assertEqual(r['changes'][0]['source'], '未知')
                if 'gcode' in key:
                    self.assertNotIn('unknown', r['changes'][0]['after'])
        for key,value in [('initial_layer_speed',['250']*7),('sparse_infill_density','101%'),
                          ('wall_loops','1.2'),('support_type','normal()'),
                          ('sparse_infill_pattern',''),('brim_width','nan'),
                          ('support_threshold_angle','-1'),('layer_height', '0.9')]:
            self.assertBlocked(self.inspect(dict(self.cfg, **{key:value})))

    def test_missing_and_invalid_data(self):
        damaged = self.cfg.copy()
        del damaged['nozzle_temperature']
        self.assertBlocked(self.inspect(damaged))
        self.assertBlocked(self.inspect(dict(self.cfg, layer_height=float('nan'))))
        self.assertBlocked(self.inspect(dict(self.cfg, extruder_type=None)))
        self.assertBlocked(self.inspect(self.cfg, stock={'id':'Unknown'}))
        self.assertBlocked(self.inspect(self.cfg, stock={'id':'Bambu ABS','nozzle':1}))
        self.assertBlocked(trustcheck.audit(self.cfg, 'H2S', 2))
        self.assertBlocked(trustcheck.audit(self.cfg, 'H2D', True))
        self.assertBlocked(trustcheck.audit(self.cfg, 'H2D', 0))

    def test_offline_material_and_replaced_values(self):
        ident = 'Bambu ABS'
        path = filaments.resolve(self.base,'H2D',2,'',ident,self.folder/'stock.json')
        stock = {'id':ident,'nozzle':2}
        data = slicer.read_template(path)
        r = self.inspect(path, stock=stock, base=self.base)
        self.assertTrue(r['project'], r['issues'])
        self.assertFalse(r['print'])
        self.assertIn('nozzle_temperature', {c['key'] for c in r['changes']})
        self.assertBlocked(self.inspect(path))
        self.assertBlocked(self.inspect(data, stock=stock, base=dict(self.cfg, machine_start_gcode='')))
        self.assertBlocked(self.inspect(dict(data, nozzle_temperature=['300']*12),
                                        stock=stock, base=self.base))
        self.assertBlocked(self.inspect(dict(data, enable_prime_tower='0'),
                                        stock=stock, base=self.base))

    def test_unverified_system_cannot_slice(self):
        exe = self.folder/'bambu-studio.exe'
        exe.touch()  # Only the profile files are read; no process is launched.
        folder = self.folder/'resources/profiles/BBL/machine'
        folder.mkdir(parents=True)
        name = self.cfg['printer_settings_id']
        path = folder/(name+'.json')
        for data in (dict(name=name, type='machine', machine_start_gcode='changed'),
                     dict(name=name, inherits=name),dict(name=name, include=['../unknown'])):
            path.write_text(json.dumps(data), 'utf8')
            r = self.inspect(self.cfg, studio=exe)
            self.assertEqual(r['level'], 'review')
            self.assertFalse(r['print'])
            self.assertTrue(r['project'])

    @unittest.skipUnless(os.getenv('PBS_TEST_STUDIO'), 'Requires reviewed local BBL presets')
    def test_bbl_presets_and_fallbacks(self):
        studio = os.environ['PBS_TEST_STUDIO']
        for m,n in [('H2D', 1), ('H2D', 2), ('H2S', 1)]:
            path = trustcheck._TEMPLATES / (m+'.json')
            self.assertTrue(trustcheck.audit(path, m, n, studio)['print'])
            cfg = slicer.read_template(path)
            for row, active in filaments._options(cfg, m, n, studio):
                with self.subTest(m=m,n=n,stock=row['id']):
                    stock = dict(id=row['id'], nozzle=n)
                    result = trustcheck.audit(active,m,n,studio,stock,base=cfg)
                    self.assertTrue(result['print'], result['issues'])
                    offline = trustcheck.audit(active,m,n,None,stock,base=cfg)
                    self.assertTrue(offline['project'], offline['issues'])
                    self.assertFalse(offline['print'])
                    if row['source'] == 'studio':
                        self.assertIn('建议', {c['source'] for c in result['changes']})
                    self.assertEqual(cfg['enable_prime_tower'], active['enable_prime_tower'])
            with patch.object(filaments, '_local', side_effect=ValueError('changed')):
                self.assertFalse(trustcheck.audit(path,m,n,studio)['print'])


if __name__ == '__main__':
    unittest.main()
