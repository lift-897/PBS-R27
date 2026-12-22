"""Use the real sample and editable writer, but never start a process."""
import copy
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import safety
import studio_open


@unittest.skipUnless(os.name == 'nt', 'The Studio handoff requires a local Windows drive.')
class Handoff(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, SWPRINT_DATA=str(root), PBS_NO_STUDIO_OPEN='0'))
        self.open = self.enterContext(patch.object(studio_open.recovery, '_request_open'))
        self.signature = self.enterContext(patch.object(studio_open, '_signed_studio', return_value=True))
        self.memory = self.enterContext(patch.object(studio_open.slicer, '_available_memory',
                                                     return_value=4 * 1024**3))
        self.exe = root/'本机 安装'/'bambu-studio.exe'
        self.exe.parent.mkdir()
        self.exe.touch()
        import engine
        self.enterContext(patch.object(engine, 'DATA', root))
        self.enterContext(patch.object(engine, 'detect', return_value=''))
        self.enterContext(patch.object(engine, 'cad_present', return_value=False))
        self.app = engine.Engine()
        self.addCleanup(safety.clear, self.app)
        self.app.action('sample', {})
        self.app.action('plan', dict(key=self.app.p['key']))
        self.app.pref['studio'] = str(self.exe)

    def export(self, expected, **kwargs):
        self.app.action('export', dict(mode='project', **kwargs))
        result = self.app.result
        self.assertEqual(result['studioOpen']['status'], expected, result['studioOpen'])
        self.assertEqual(len(result['stats']), len(self.app.items))
        for stat in result['stats']:
            self.assertFalse(stat['sliced'])
            file = Path(result['path'])/stat['files'][0]
            self.assertEqual(stat['projectSha256'], hashlib.sha256(file.read_bytes()).hexdigest())
            with ZipFile(file) as z:
                self.assertFalse(any(n.lower().endswith('.gcode') for n in z.namelist()))
        return Path(result['path'])/result['stats'][0]['files'][0]

    def test_persistence_per_export_override_and_kill_switch(self):
        import engine
        self.assertIs(self.app.pref['autoOpenStudio'], True)
        for invalid in (0, 'true', None):
            with self.assertRaises(ValueError):
                self.app.action('autoOpenStudio', dict(enabled=invalid))
            with self.assertRaises(ValueError):
                self.app.action('export', dict(mode='project', autoOpenStudio=invalid))
        self.app.action('autoOpenStudio', dict(enabled=False))
        self.assertIs(engine.Engine().pref['autoOpenStudio'], False)
        self.export('skipped')
        self.signature.assert_not_called()
        first = self.export('requested', autoOpenStudio=True)
        self.open.assert_called_once_with(self.exe, [first])
        self.assertIs(engine.Engine().pref['autoOpenStudio'], False)
        self.app.action('autoOpenStudio', dict(enabled=True))
        self.assertIs(engine.Engine().pref['autoOpenStudio'], True)
        self.export('skipped', autoOpenStudio=False)
        with patch.dict(os.environ, PBS_NO_STUDIO_OPEN='1'):
            self.export('skipped', autoOpenStudio=True)
        self.app.action('export', dict(mode='geometry'))
        self.assertNotIn('studioOpen', self.app.result)
        self.open.assert_called_once()

    def test_multi_plate_only_requests_first_completed_project(self):
        tray, = self.app.items
        self.assertGreater(len(tray), 1)
        self.app.items = self.app.plates['trays'] = [tray[:1], tray[1:]]
        first = self.export('requested')
        self.signature.assert_called_once_with(self.exe)
        self.open.assert_called_once_with(self.exe, [first])
        handoff = self.app.result['studioOpen']
        self.assertEqual((handoff['plates'], handoff['file']), (2, first.name))
        self.assertEqual(len(list(first.parent.glob('*.3mf'))), 2)
        self.open.reset_mock()
        self.app.result['stats'].pop()
        self.assertEqual(studio_open.after_export(self.app, True)['status'], 'failed')
        self.open.assert_not_called()

    def test_tampered_project_wrong_path_and_non_project(self):
        first = self.export('skipped', autoOpenStudio=False)
        original = copy.deepcopy(self.app.result)
        for patch_result, patch_stat in [
                ({'mode': 'geometry'}, {}), ({'path': str(first.parent.parent)}, {}),
                ({}, {'files': ['../wrong.3mf']}), ({}, {'files': ['job.gcode.3mf']}),
                ({}, {'sliced': True}), ({}, {'projectSha256': '0'*64}),
                ({}, {'files': [first.name, first.name]})]:
            with self.subTest(result=patch_result, stat=patch_stat):
                self.app.result = copy.deepcopy(original)
                self.app.result.update(patch_result)
                self.app.result['stats'][0].update(patch_stat)
                self.assertEqual(studio_open.after_export(self.app, True)['status'], 'failed')
        self.app.result = original
        with first.open('ab') as f:
            f.write(b'changed after saving')
        self.assertEqual(studio_open.after_export(self.app, True)['status'], 'failed')
        self.assertTrue(first.exists())
        self.open.assert_not_called()

    def test_untrusted_or_unavailable_studio(self):
        first = self.export('skipped', autoOpenStudio=False)
        internal = self.app.jobs/'bambu-studio.exe'
        internal.touch()
        for invalid in ('', 'bambu-studio.exe', str(self.exe.with_name('other.exe')),
                        str(internal), str(first.parent/'bambu-studio.exe'), r'\\remote\app\bambu-studio.exe'):
            with self.subTest(studio=invalid), patch.dict(self.app.pref, studio=invalid):
                self.assertEqual(studio_open.after_export(self.app, True)['status'], 'unavailable')
        self.signature.assert_not_called()
        self.memory.return_value = 2 * 1024**3 - 1
        self.assertEqual(studio_open.after_export(self.app, True)['status'], 'skipped')
        self.signature.assert_not_called()
        self.memory.return_value = 2 * 1024**3
        self.signature.return_value = False
        self.assertEqual(studio_open.after_export(self.app, True)['status'], 'unavailable')
        self.signature.side_effect = TimeoutError
        self.assertEqual(studio_open.after_export(self.app, True)['status'], 'failed')
        self.open.assert_not_called()
        self.assertTrue(first.exists())

    def test_launch_error_keeps_saved_result(self):
        self.open.side_effect = OSError('process unavailable')
        first = self.export('failed')
        self.open.assert_called_once_with(self.exe, [first])
        self.assertEqual(Path(self.app.p['lastOutput']), first.parent)
        self.assertTrue((first.parent/'核对记录.json').is_file())


if __name__ == '__main__':
    unittest.main()
