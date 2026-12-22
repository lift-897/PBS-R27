"""Run from src with python -B -m unittest test_strict_official. No printer I/O."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import filaments
import safety
import slicer
import spaghetti
import trustcheck


class StrictPolicy(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.template = trustcheck._TEMPLATES/'H2D.json'
        self.cfg = slicer.read_template(self.template)

    def test_pinned_reference_and_abs_are_preserved(self):
        for m,n in [('H2D',1), ('H2D',2), ('H2S',1)]:
            template = trustcheck._TEMPLATES/(m+'.json')
            cfg = slicer.read_template(template)
            for ident in ('','Bambu ABS'):
                active = filaments.resolve(template,m,n,'',ident,self.root/'active.json')
                stock = dict(id=ident,nozzle=n) if ident else None
                result = trustcheck.audit(active,m,n,stock=stock,base=template,strict_official=True)
                self.assertTrue(result['project'],result['issues'])
                self.assertFalse(result['print'])  # offline, no verified Studio
                self.assertEqual(slicer.read_template(active)['enable_prime_tower'],cfg['enable_prime_tower'])
                self.assertFalse(any(r['source']=='建议' for r in result['changes']))

    def test_custom_process_and_stale_guard_rejected_before_writing(self):
        variant = dict(self.cfg,brim_width='7.3')
        self.assertTrue(trustcheck.audit(variant,'H2D',2)['project'])
        self.assertFalse(trustcheck.audit(variant,'H2D',2,strict_official=True)['project'])
        custom = self.root/'custom.json'
        custom.write_text(json.dumps(variant),encoding='utf-8')
        for source, item in [(custom,{}),(self.template,dict(guard={'brim_width':'8'}))]:
            for mode in ('project','preview'):
                settings = dict(mode=mode,strict_official=True,_approved=slicer.read_template(source))
                with self.subTest(source=source.name,mode=mode), self.assertRaisesRegex(ValueError,'严格'):
                    slicer.export(source,'H2D',2,[item],settings,self.root)
        self.assertFalse(list(self.root.glob('*.3mf')))

    def test_missing_material_fields_cannot_be_accepted(self):
        stock = dict(id='Bambu PLA Matte',nozzle=2)
        # A compatible material with a missing field, whether or not the
        # fallback happens to match the original project, is still a fallback.
        preset = filaments._extract(self.cfg,0)
        actual = filaments._merge(self.cfg,preset,2)
        missing = {'optional_cooling_fan_speed'}
        with patch('trustcheck._system', return_value=(preset,missing)):
            with self.assertRaisesRegex(ValueError,'补齐'):
                trustcheck.check_strict_stock('H2D',2,'studio',stock['id'])
            normal = trustcheck.audit(actual,'H2D',2,'studio',stock,base=self.cfg)
            self.assertTrue(normal['project'])
            self.assertIn('建议',{r['source'] for r in normal['changes']})
            strict = trustcheck.audit(actual,'H2D',2,'studio',stock,base=self.cfg,strict_official=True)
            self.assertFalse(strict['project'] or strict['print'])
            self.assertIn('补齐',strict['issues'][0])
        with self.assertRaisesRegex(ValueError,'严格'):
            trustcheck.check_strict_stock('H2D',2,'',stock['id'])

    def test_strict_risks_report_geometry_without_parameters(self):
        face = dict(height=61, span=[5,5], area=25, flat=True, stable=True, margin=1, overhang=800)
        regular = spaghetti._review([(1,face)],self.cfg,'H2D',2,'inherit',room=8)
        self.assertTrue(regular['options'])
        with patch('spaghetti._speed',side_effect=AssertionError('must not compute caps')):
            strict = spaghetti._review([(1,face)],self.cfg,'H2D',2,'inherit',room=8,strict_official=True)
        self.assertEqual(regular['level'],strict['level'])
        self.assertEqual(regular['reasons'],strict['reasons'])
        self.assertFalse(strict['changes'] or strict['options'])
        self.assertNotIn('mm/s',str(strict['tips']))


class StrictJob(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,SWPRINT_DATA=str(self.root)))
        import engine
        self.enterContext(patch.object(engine,'DATA',self.root))
        self.enterContext(patch.object(engine,'detect',return_value=''))
        self.enterContext(patch.object(engine,'cad_present',return_value=False))
        self.app = engine.Engine()
        self.addCleanup(safety.clear,self.app)
        self.app.action('sample',{})
        self.key = self.app.p['key']
        self.assertIs(self.app.p['settings']['strict_official'],True)
        self.app.action('plan',dict(key=self.key))

    def switch(self, value):
        self.app.action('save',dict(key=self.key,settings=dict(self.app.p['settings'],strict_official=value)))

    def test_switch_legacy_persistence_and_stale_review(self):
        req = safety.review(self.app)
        for value in ['false',0,None]:
            with self.assertRaisesRegex(ValueError,'布尔'):
                self.switch(value)
        stripped = self.app.p['settings'].copy()
        stripped.pop('strict_official')
        self.app.sync(dict(key=self.key,settings=stripped))
        self.assertIs(self.app.p['settings']['strict_official'],True)
        self.switch(False)
        self.assertIsNone(self.app.items)
        self.assertIsNone(self.app.review)
        with self.assertRaisesRegex(ValueError,'失效'):
            self.app.action('export',dict(ticket=req['token'],confirmed=True,autoOpenStudio=False))
        self.app.p['settings'].pop('strict_official')
        self.app.persist()
        self.app.action('open',dict(which=self.key))
        self.assertIs(self.app.p['settings']['strict_official'],False)
        self.switch(True)
        self.app.persist()
        self.app.action('open',dict(which=self.key))
        self.assertIs(self.app.p['settings']['strict_official'],True)

    def test_guard_request_and_inherited_values(self):
        part = self.app.items[0][0]['part']
        for risk in self.app.plates['risks'].values():
            self.assertFalse(risk['proposals'] or risk['options'] or risk['selected'])
        with self.assertRaisesRegex(ValueError,'严格'):
            self.app.action('guard',dict(key=self.key,fields={part:['brim']}))
        self.app.items[0][0]['guard'] = {'brim_width':'8'}
        trust = safety.review(self.app)['trust']
        self.assertTrue(trust['strict_official'])
        self.assertFalse(trust['project'] or trust['print'])
        with patch('slicer.export') as writer:
            for op,args in [('export',dict(autoOpenStudio=False, mode='project')),('weigh',dict(key=self.key,slice=True))]:
                with self.assertRaisesRegex(ValueError,'严格'):
                    self.app.action(op,args)
            writer.assert_not_called()
        self.app.action('export',dict(mode='geometry'))
        self.assertEqual(len(list(Path(self.app.result['path']).glob('*.stl'))),3)

    def test_explicit_settings_and_template_tower(self):
        part = next(p for p in self.app.p['parts'] if p['selected'])
        change = dict(qty=part['qty'],selected=True,infill=38,support='normal',orientation='auto')
        self.app.action('plan',dict(key=self.key,updates={part['id']:change}))
        self.app.action('export',dict(autoOpenStudio=False, mode='project'))
        folder = Path(self.app.result['path'])
        with ZipFile(next(folder.glob('*.3mf'))) as z:
            cfg = json.loads(z.read(slicer.SET))
            reference = slicer.read_template(self.app.template('H2D'))
            self.assertEqual(cfg['enable_prime_tower'],reference['enable_prime_tower'])
            self.assertTrue({k for k in cfg if cfg[k]!=reference[k]}
                            <= {'filament_map','filament_map_mode','filament_nozzle_map'})
            model = z.read('Metadata/model_settings.config')
            self.assertIn(b'38%',model)
            self.assertIn(b'normal(auto)',model)
        audit = json.loads((folder/'核对记录.json').read_text(encoding='utf-8-sig'))
        self.assertTrue(audit['safety']['trust']['strict_official'])
        self.assertTrue(audit['settings']['strict_official'])

    def test_strict_initial_density_ignores_existing_custom_profile(self):
        import engine
        settings = self.app.p['settings']
        fill = self.app.default_infill(settings)
        custom = dict(slicer.read_template(self.app.template('H2D')),sparse_infill_density='71%')
        engine.save(self.root/'H2D.json',custom)
        self.app.pref['custom']['H2D'] = 'local'
        self.assertEqual(self.app.default_infill(settings),fill)
        self.assertEqual(self.app.default_infill(dict(settings,strict_official=False)),71)
        self.app.action('plan',dict(key=self.key))
        self.assertFalse(safety.review(self.app)['project'])


if __name__ == '__main__':
    unittest.main()
