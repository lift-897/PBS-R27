"""Offline risk checks. Set PBS_TEST_STUDIO for an actual CLI toolpath comparison."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import layout
import slicer
import spaghetti
import trimesh


class RiskCases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='PBS_guard_')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root/'column.stl'
        trimesh.creation.box([9,9,32]).export(self.path)
        self.items = [dict(x=x, y=160, w=9, d=9, part=name, name=name, face='Z',
                           size=[9,9,32], path=str(self.path), copy=1, infill=30,
                           support='inherit') for x,name in [(125,'guarded'),(195,'control')]]
        faces = layout.faces(self.path)
        self.plates = dict(trays=[self.items], faces={it['part']:faces for it in self.items})
        self.template = HERE/'templates/H2D.json'
        self.review()

    def review(self, machine='H2D', nozzle=2):
        self.plates['risks'] = spaghetti.assess(self.plates, self.template, machine, nozzle)
        return self.plates['risks']['guarded']

    def test_preflight_and_pose(self):
        p = dict(faces=self.plates['faces']['guarded'], orientation='Z')
        r = spaghetti.preview(p, self.template, 'H2D', 2)
        self.assertTrue(r['preview'])
        self.assertEqual(r['area'], 81)
        self.assertEqual(r['options']['brim_type'], 'outer_only')
        self.assertNotIn('initial_layer_speed', r['options'])
        self.assertNotIn('guard', self.items[0])
        p.update(orientation='auto')
        self.assertEqual(spaghetti.preview(p, self.template, 'H2D', 1)['level'], 'low')
        p['poses'] = {'1':dict(face='Z',rotation=[0,90,0])}
        self.assertFalse(spaghetti.preview(p, self.template, 'H2D', 1)['options'])
        posed = self.root/'posed.stl'
        layout.pose(self.path,'Z',posed,[0,90,0])
        spaghetti.apply(self.plates,['guarded'])
        self.items[0].update(path=str(posed),rotation=[0,90,0],w=32)
        r = self.review()
        self.assertEqual((r['level'],r['area']), ('low',288))
        self.assertNotIn('guard', self.items[0])

    def test_group_and_clearance(self):
        self.items[1].update(part='guarded', copy=2)
        self.items[0].update(face='X')
        r = self.review()
        self.assertEqual(r['copy'], 2)
        spaghetti.apply(self.plates,['guarded'])
        self.assertEqual(self.items[0]['guard'],self.items[1]['guard'])
        self.items[1]['x'] = self.items[0]['x'] + 19
        self.assertNotIn('brim_type',self.review()['options'])
        self.items[1]['x'] = 220
        self.items[0]['x'] = 32
        self.assertNotIn('brim_type',self.review()['options'])
        self.assertIn('brim_type',self.review('H2D',1)['options'])

    def test_brim_respects_hardware_keepout(self):
        cfg = slicer.read_template(self.template)
        cfg.update(printer_model='Bambu Lab P1S', nozzle_diameter=['0.4'])
        self.template = self.root/'p1s.json'
        self.template.write_text(json.dumps(cfg),encoding='utf8')
        self.items[0].update(x=26.5, y=19)
        self.assertNotIn('brim_type', self.review('P1S', 1)['options'])
        self.items[0].update(x=36.5)
        self.assertIn('brim_type', self.review('P1S', 1)['options'])

    def test_geometry_only_never_proposes_or_applies_settings(self):
        cfg = dict(pbs_geometry_only=True, printer_model='Bambu Lab X2D', filament_ids=['test'],
                   nozzle_diameter=['0.4','0.6'], filament_type=['ABS'])
        self.template = self.root/'x2d.json'
        self.template.write_text(json.dumps(cfg),encoding='utf8')
        self.plates['faces']['guarded']['-Z']['overhang'] = 300
        r = self.review('X2D',2)
        self.assertEqual(r['level'],'high')
        self.assertTrue(r['geometryOnly'])
        self.assertFalse(any(r[k] for k in ('options','changes','proposals')))
        self.assertNotIn('高收缩',' '.join(r['reasons']))
        self.assertIn('无法验证支撑、Brim 和材料',' '.join(r['tips']))
        with self.assertRaises(ValueError):
            spaghetti.apply(self.plates, ['guarded'])
        with self.assertRaises(ValueError):
            spaghetti.export_options(dict(guard={}),cfg,2)
        p = dict(faces=self.plates['faces']['guarded'], orientation='Z',
                 poses={'1':dict(face='Z',rotation=[0,25,0])})
        preview = spaghetti.preview(p,self.template,'X2D',2)
        self.assertIn('无法验证支撑、Brim 和材料',' '.join(preview['tips']))
        for values in [['0.4'], ['0.4', '.5'], ['.4', 'nan'], None]:
            cfg['nozzle_diameter'] = values
            self.template.write_text(json.dumps(cfg),encoding='utf8')
            with self.assertRaises(ValueError):
                self.review('X2D',2)

    def test_support_material_and_previous_limits(self):
        cfg = slicer.read_template(self.template)
        cfg.update(enable_support='0', filament_type=['ABS'], outer_wall_speed=['60']*7)
        self.template = self.root/'custom.json'
        self.template.write_text(json.dumps(cfg),encoding='utf8')
        self.plates['faces']['guarded']['-Z']['overhang'] = 300
        r = self.review()
        self.assertIn('高收缩',' '.join(r['reasons']))
        self.assertEqual(r['options']['enable_support'],'1')
        self.assertEqual(r['options']['support_type'],'normal(auto)')
        self.assertNotIn('outer_wall_speed',r['options'])
        self.items[0]['support'] = 'off'
        self.assertFalse(any('support' in k for k in self.review()['options']))
        self.items[0]['support'] = 'tree'
        self.assertNotIn('support_type',self.review()['options'])
        self.assertNotIn('enable_support',self.review()['options'])

    def test_no_implicit_changes(self):
        first,other = self.items
        self.assertNotIn('guard',first)
        spaghetti.apply(self.plates, ['guarded'])
        self.assertNotIn('guard',other)
        with self.assertRaises(ValueError):
            spaghetti.apply(self.plates, ['control','missing-id'])
        self.assertIn('guard',first)
        bad = dict(first, guard=dict(enable_prime_tower='0'))
        with self.assertRaises(ValueError):
            spaghetti.export_options(bad,slicer.read_template(self.template),2)
        spaghetti.apply(self.plates, [])
        self.assertFalse(any('guard' in i for i in self.items))
        self.assertFalse(self.plates['risks']['guarded']['enabled'])

    def test_other_nozzle_and_slower_variants_untouched(self):
        cfg = dict(print_extruder_id=['1','2','2'],
                   outer_wall_speed=['207.3456789','74.5551234','190'])
        self.assertEqual(spaghetti._speed(cfg,'outer_wall_speed',2),
                         '207.3456789,74.5551234,100')
        cfg['outer_wall_speed'] = ['200']
        self.assertIsNone(spaghetti._speed(cfg,'outer_wall_speed',2))

    def test_export(self):
        studio = os.environ.get('PBS_TEST_STUDIO')
        for machine,nozzle in [('H2D',1), ('H2D',2), ('H2S',1)]:
            with self.subTest(machine=machine,nozzle=nozzle):
                self.template = HERE/'templates'/(machine+'.json')
                expected = slicer._configure(self.template,machine,nozzle)
                r = self.review(machine,nozzle)
                spaghetti.apply(self.plates,['guarded'])
                opts = r['options']
                for i,extruder in enumerate(expected['print_extruder_id']):
                    if int(extruder) != nozzle:
                        self.assertEqual(opts['outer_wall_speed'].split(',')[i],expected['outer_wall_speed'][i])
                result = slicer.export(self.template,machine,nozzle,self.items,
                                       dict(mode='project',studio=studio),
                                       self.root,progress=lambda _:None)
                with ZipFile(self.root/result['files'][0]) as z:
                    self.assertEqual(json.loads(z.read(slicer.SET)),expected)
                    a,b = [slicer._props(o) for o in ET.fromstring(z.read(slicer.META)).findall('object')]
                    self.assertEqual({k:a[k] for k in opts},opts)
                    self.assertFalse(set(opts) & set(b))
                if studio:
                    validate=slicer._validate_slice
                    def inspect(z,*args):
                        validated=validate(z,*args)
                        code=z.read(slicer.CODE).decode('utf8','replace')
                        first,second = code.split('; CHANGE_LAYER')[1:3]
                        def section(layer, ident):
                            return layer.split('; start printing object, unique label id: '+ident,1)[1].split('; stop printing object',1)[0]
                        self.assertIn('; FEATURE: Brim',section(first,'101'))
                        self.assertNotIn('; FEATURE: Brim',section(first,'102'))
                        def outer_speed(obj):
                            wall = section(second,obj).split('; FEATURE: Outer wall',1)[1]
                            return float(re.search(r'^G1 F([\d.]+)',wall,re.MULTILINE)[1])/60
                        self.assertLessEqual(outer_speed('101'),100)
                        self.assertGreater(outer_speed('102'),100)
                        return validated
                    with patch.object(slicer,'_validate_slice',side_effect=inspect):
                        preview=slicer.export(self.template,machine,nozzle,self.items,
                                              dict(mode='preview',studio=studio),
                                              self.root,progress=lambda _:None)
                    self.assertTrue(preview['sliced'] and preview['releaseBlocked'] and not preview['files'])


if __name__=='__main__':
    unittest.main()
