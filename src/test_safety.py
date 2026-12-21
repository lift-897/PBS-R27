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
            path = folder / (settings['prefix'] + '.gcode.3mf')
            self.staged.append(path)
            if len(self.staged) == fail_on:
                return dict(files=[], sliced=False, warnings=[], slice_error='test failure')
            path.write_bytes(b'test fixture only')
            return dict(files=[path.name], sliced=True, paths={'ok': True},
                        seconds=1, grams=1, warnings=[])

        self.enterContext(patch('slicer.export', side_effect=write))

    def request(self):
        review = self.call('safety')
        self.assertTrue(review['print'], (review['blocks'], review['trust']['issues']))
        checks = dict.fromkeys(('machine', 'material', 'plate', 'condition',
                                'risks', 'cavities', 'defaults'), True)
        return dict(mode='print', ticket=review['token'], confirmed=True, checks=checks)

    def unpublished(self):
        self.assertIsNone(self.app.result)
        self.assertFalse(self.app.p.get('lastOutput'))
        self.assertEqual(list(self.out.glob('*')), [])

    def stage(self):
        data = self.request()
        report = self.call('export', **data)
        self.unpublished()
        self.assertNotEqual(report['token'], data['ticket'])
        self.assertTrue(self.app.pending_print)
        return dict(token=report['token'], confirmed=True)

    def test_requires_current_review_and_every_check(self):
        self.offline_studio()
        with self.assertRaises(ValueError):
            self.call('export', mode='print', confirmed=True)
        data = self.request()
        for key in ('machine', 'material', 'plate', 'condition', 'risks'):
            checks = data['checks'].copy()
            del checks[key]
            with self.subTest(missing=key), self.assertRaisesRegex(ValueError, '逐项'):
                self.call('export', **dict(data, checks=checks))
        for invalid in (dict(ticket='obsolete'), dict(confirmed=False), dict(checks={}),
                        dict(checks=dict(data['checks'], machine=1)), dict(masks=['unknown:1'])):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.call('export', **dict(data, **invalid))
        self.assertEqual(self.staged, [])
        self.unpublished()

    def test_previous_review_or_changed_position(self):
        self.offline_studio()
        old, current = self.request(), self.request()
        with self.assertRaises(ValueError):
            self.call('export', **old)
        self.app.items[0][0]['x'] += 1
        with self.assertRaisesRegex(ValueError, '变化'):
            self.call('export', **current)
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
                    self.call('export', **dict(data, checks=checks))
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
            self.call('export', **data)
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
            self.call('export', mode='project')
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
        self.call('export', mode='project', ticket=report['token'], confirmed=True)
        validate_export(self.app, 'project')

    def test_failed_second_plate_discards_first(self):
        self.offline_studio(fail_on=2)
        tray, = self.app.items
        self.app.items = [tray[:1], tray[1:]]
        with self.assertRaisesRegex(ValueError, '第 2 盘'):
            self.call('export', **self.request())
        self.assertEqual(len(self.staged), 2)
        self.assertFalse(self.staged[0].parent.exists())
        self.assertIsNone(self.app.pending_print)
        self.unpublished()

    def test_missing_plate_or_extra_files_block_publication(self):
        self.offline_studio()
        real_write = self.app._write

        def omit_plate(*args):
            real_write(*args)
            self.app.result['stats'].pop()

        def extra_file(*args):
            real_write(*args)
            (Path(self.app.result['path']) / 'unexpected.gcode.3mf').write_bytes(b'unreviewed')

        for writer, error in ((omit_plate, '盘数'), (extra_file, '清单')):
            with patch.object(self.app, '_write', side_effect=writer):
                with self.assertRaisesRegex(ValueError, error):
                    self.call('export', **self.request())
            self.unpublished()

    def test_corrupted_temp_file_cannot_be_published(self):
        self.offline_studio()
        release = self.stage()
        self.staged[0].write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, '临时文件'):
            self.call('releasePrint', **release)
        self.unpublished()

    def test_cancel_cleans_and_revokes_token(self):
        self.offline_studio()
        release = self.stage()
        self.assertTrue(self.staged[0].exists())
        self.call('cancelPrint')
        self.assertFalse(self.staged[0].parent.exists())
        self.assertIsNone(self.app.pending_print)
        with self.assertRaises(ValueError):
            self.call('releasePrint', **release)
        self.unpublished()

    def test_release_rechecks_local_presets(self):
        self.offline_studio()
        release = self.stage()
        with patch('trustcheck._system', side_effect=ValueError('changed preset')):
            with self.assertRaises(ValueError):
                self.call('releasePrint', **release)
        self.unpublished()

    def test_release_requires_second_confirmation_and_single_use_token(self):
        self.offline_studio()
        release = self.stage()
        for bad in (dict(token='stale'), dict(confirmed=False)):
            with self.assertRaises(ValueError):
                self.call('releasePrint', **dict(release, **bad))
            self.unpublished()
        self.call('releasePrint', **release)
        folder = Path(self.app.result['path'])
        self.assertEqual(folder.parent, self.out)
        self.assertFalse(self.staged[0].exists())
        self.assertEqual((folder / self.staged[0].name).read_bytes(), b'test fixture only')
        audit = json.loads((folder / '核对记录.json').read_text('utf8'))
        self.assertIs(audit['safety']['pathReviewConfirmed'], True)
        with self.assertRaises(ValueError):
            self.call('releasePrint', **release)
        self.assertEqual(list(self.out.iterdir()), [folder])

    @unittest.skipUnless(os.getenv('PBS_TEST_STUDIO'), 'optional local Studio test')
    def test_real_offline_slice(self):
        self.app.pref['studio'] = os.environ['PBS_TEST_STUDIO']
        release = self.stage()
        self.call('releasePrint', **release)
        validate_export(self.app, 'print')


if __name__ == '__main__':
    unittest.main()
