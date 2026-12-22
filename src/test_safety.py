"""Exercise the Engine safety handshake with the bundled sample, never a printer.

Run python -B -m unittest test_safety in src. Set PBS_TEST_STUDIO to a
local Bambu Studio executable to additionally exercise real offline slicing.
"""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_engine2 import snapshot, validate_export


class SafetyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SWPRINT_DATA=str(self.root)))
        self.enterContext(patch.object(tempfile, 'tempdir', str(self.root)))
        import engine, safety
        self.enterContext(patch.object(engine, 'DATA', self.root))
        self.enterContext(patch.object(engine, 'detect', return_value=''))
        self.enterContext(patch.object(engine, 'cad_present', return_value=False))
        self.app = engine.Engine()
        self.addCleanup(safety.clear, self.app)
        self.out = Path(self.app.pref['out'])
        self.assertTrue(self.out.is_relative_to(self.root))
        self.call('sample')
        self.call('plan')
        self.assertEqual(sum(map(len, self.app.items)), 3)

    def call(self, op, **kw):
        self.app.action(op, dict(snapshot(self.app), **kw))
        return self.app.tool_result

    def offline_studio(self, fail_on=None):
        # Keep the real Engine writer, plan hashes, template policy and release.
        # Only stub the system preset lookup, slicing and G-code mass calculation.
        self.app.pref['studio'] = str(Path(__file__).resolve())
        self.enterContext(patch('trustcheck._system', return_value=({}, set())))
        self.enterContext(patch('weighing.from_file', return_value={'net': None}))
        self.enterContext(patch('weighing.combine', return_value=None))
        self.staged = []

        def write(template, machine, nozzle, items, settings, folder, notice):
            self.assertEqual(settings['mode'],'preview')
            self.assertIsNone(folder)
            self.staged.append(settings['prefix'])
            if len(self.staged) == fail_on:
                return dict(files=[],sliced=False,slice_error='test failure')
            return dict(files=[],sliced=True,paths={'travel':{'complete':False}},
                        seconds=1,grams=1,warnings=[],mass={'net':None},releaseBlocked=True)

        self.enterContext(patch('slicer.export', side_effect=write))

    def request(self):
        review = self.call('safety')
        self.assertFalse(review['print'] or review['trust']['print'])
        self.assertTrue(review['releaseBlocked'])
        self.assertTrue(review['preview'], (review['blocks'], review['trust']['issues']))
        checks = dict.fromkeys(('machine', 'material', 'plate', 'condition',
                                'risks', 'cavities', 'defaults'), True)
        return dict(mode='preview', ticket=review['token'], confirmed=True, checks=checks)

    def unpublished(self):
        self.assertIsNone(self.app.result)
        self.assertFalse(self.app.p.get('lastOutput'))
        self.assertEqual(list(self.out.glob('*')), [])

    def test_requires_current_review_and_every_check(self):
        self.offline_studio()
        with self.assertRaises(ValueError):
            self.call('previewPrint', mode='preview', confirmed=True)
        data = self.request()
        for key in ('machine', 'material', 'plate', 'condition', 'risks'):
            checks = data['checks'].copy()
            del checks[key]
            with self.subTest(missing=key), self.assertRaisesRegex(ValueError, '逐项'):
                self.call('previewPrint', **dict(data, checks=checks))
        for invalid in (dict(ticket='obsolete'), dict(confirmed=False), dict(checks={}),
                        dict(checks=dict(data['checks'], machine=1)), dict(masks=['unknown:1'])):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.call('previewPrint', **dict(data, **invalid))
        self.assertEqual(self.staged, [])
        self.unpublished()

    def test_previous_review_or_changed_position(self):
        self.offline_studio()
        old, current = self.request(), self.request()
        with self.assertRaises(ValueError):
            self.call('previewPrint', **old)
        self.app.items[0][0]['x'] += 1
        with self.assertRaisesRegex(ValueError, '变化'):
            self.call('previewPrint', **current)
        self.assertEqual(self.staged, [])
        self.unpublished()

    def test_cavities_and_fallbacks_require_explicit_checks(self):
        import safety
        self.offline_studio()
        original = safety.audit

        def with_fallback(app):
            cfg, trust = original(app)
            trust['changes'].append(dict(source='建议', key='test'))
            return cfg, trust

        zone = dict(index=0, outline=[[0, 0]], section=[[0, 0]])
        with patch('safety.audit', side_effect=with_fallback), \
                patch('safety.sections', return_value=[zone]):
            data = self.request()
            for key in ('cavities', 'defaults'):
                checks = dict(data['checks'], **{key: False})
                with self.subTest(missing=key), self.assertRaisesRegex(ValueError, '逐项'):
                    self.call('previewPrint', **dict(data, checks=checks))
        self.assertEqual(self.staged, [])
        self.unpublished()

    def test_changed_mesh_requires_replan_even_for_geometry(self):
        self.offline_studio()
        data = self.request()
        mesh = Path(self.app.items[0][0]['path'])
        self.assertTrue(mesh.resolve().is_relative_to(self.root.resolve()))
        with mesh.open('ab') as f:
            f.write(b'changed')
        with self.assertRaises(ValueError):
            self.call('previewPrint', **data)
        with self.assertRaisesRegex(ValueError, '重新排盘'):
            self.call('safety')
        with self.assertRaisesRegex(ValueError, '重新排盘'):
            self.call('export', mode='geometry')
        self.unpublished()

    def test_modified_script_only_allows_raw_meshes_after_replan(self):
        import engine, slicer
        self.offline_studio()
        data = self.request()
        machine = self.app.p['settings']['machine']
        cfg = slicer.read_template(self.app.base_template(machine))
        cfg['machine_start_gcode'] += '\n; altered\n'
        engine.save(self.root / (machine + '.json'), cfg)
        self.app.pref['custom'][machine] = 'modified'
        with self.assertRaises(ValueError):
            self.call('export', **data)
        with self.assertRaisesRegex(ValueError, '重新排盘'):
            self.call('safety')
        self.call('plan')
        report = self.call('safety')
        self.assertFalse(report['project'] or report['print'])
        for mode in ('print', 'project'):
            with self.assertRaises(ValueError):
                self.call('export', **dict(data, mode=mode, ticket=report['token']))
        with self.assertRaises(ValueError):
            self.call('export', autoOpenStudio=False, mode='project')
        self.unpublished()
        self.call('export', mode='geometry')
        files = list(Path(self.app.result['path']).iterdir())
        self.assertEqual(len(files), 3)
        self.assertTrue(all(f.suffix == '.stl' and f.stat().st_size for f in files))
        self.assertEqual(self.staged, [])

    def test_missing_studio_allows_editable_only(self):
        report = self.call('safety')
        self.assertTrue(report['project'])
        self.assertFalse(report['print'])
        self.call('export', autoOpenStudio=False, mode='project', ticket=report['token'], confirmed=True)
        validate_export(self.app, 'project')

    def test_failed_second_plate_returns_no_partial_result(self):
        self.offline_studio(fail_on=2)
        tray, = self.app.items
        self.app.items = [tray[:1],tray[1:]]
        with self.assertRaisesRegex(ValueError,'第 2 盘'):
            self.call('previewPrint',**self.request())
        self.assertEqual(len(self.staged),2)
        self.assertIsNone(self.app.tool_result)
        self.assertIsNone(self.app.pending_print)
        self.unpublished()

    def test_print_and_both_blocked_at_every_layer(self):
        import safety
        for mode in ['print','both']:
            request = dict(mode=mode,confirmed=True,checks={},ticket=self.call('safety')['token'])
            for func in (lambda:self.call('export',**request),
                         lambda:self.app.export(mode),
                         lambda:safety.export(self.app,request),
                         lambda:self.app._write(mode,self.out,None,{},{})):
                with self.subTest(mode=mode), self.assertRaisesRegex(ValueError,'喷头防碰撞'):
                    func()
        self.unpublished()

    def test_direct_writer_requires_project_or_metrics_only(self):
        import slicer
        for opts in [dict(mode='both'),dict(mode='print'),dict(slice=True),
                     dict(mode='project',slice=True),dict(mode='preview',slice=True),
                     dict(mode='project',prefix='trick.gcode')]:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                slicer.export(self.app.template('H2D'),'H2D',2,self.app.items[0],opts,self.out)
        self.unpublished()

    def test_stale_release_is_revoked_without_copying_anything(self):
        import safety
        for func in [self.app.action,safety.release]:
            previous = tempfile.TemporaryDirectory(dir=self.root)
            self.addCleanup(previous.cleanup)
            temp = Path(previous.name)
            (temp/'staged.gcode.3mf').write_bytes(b'old non-printable fixture')
            self.app.pending_print = dict(temp=previous,folder=temp,token='old')
            with self.assertRaisesRegex(ValueError,'喷头防碰撞'):
                data = dict(token='old',confirmed=True)
                if func==self.app.action:
                    func('releasePrint',data)
                else:
                    func(self.app,data)
            self.assertFalse(temp.exists())
            self.assertIsNone(self.app.pending_print)
            self.unpublished()

    def test_preview_has_no_publish_token_or_retained_file(self):
        self.offline_studio()
        data = self.request()
        result = self.call('previewPrint',**data)
        self.assertNotIn('token',result)
        self.assertTrue(result['releaseBlocked'])
        self.assertFalse(result['stats'][0]['files'])
        self.assertIsNone(self.app.pending_print)
        self.assertIsNone(self.app.review)
        with self.assertRaisesRegex(ValueError,'失效'):
            self.call('previewPrint',**data)
        with self.assertRaisesRegex(ValueError,'喷头防碰撞'):
            self.call('releasePrint',token=data['ticket'],confirmed=True)
        self.unpublished()

    def test_preset_change_during_preview_discards_metrics(self):
        import weighing
        self.offline_studio()
        request=self.request()
        def changed(*args):
            self.app.items[0][0]['x'] += 1
            return []
        with patch.object(weighing,'inspect_plates',side_effect=changed):
            with self.assertRaisesRegex(ValueError,'变化'):
                self.call('previewPrint',**request)
        self.assertIsNone(self.app.tool_result)
        self.unpublished()

    @unittest.skipUnless(os.getenv('PBS_TEST_STUDIO'), 'optional local Studio test')
    def test_real_offline_slice(self):
        self.app.pref['studio'] = os.environ['PBS_TEST_STUDIO']
        result=self.call('previewPrint',**self.request())
        stat=result['stats'][0]
        self.assertTrue(result['releaseBlocked'])
        self.assertFalse(stat['files'])
        self.assertGreater(stat['layers'],0)
        self.assertGreater(stat['grams'],0)
        self.assertFalse(stat['paths']['travel']['complete'])
        self.assertFalse(list(self.root.rglob('*.3mf')))
        self.unpublished()


if __name__ == '__main__':
    unittest.main()
