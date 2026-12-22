"""Offline device handoff, editable-project limits and Windows slice preflight.

Run as a standalone script. PBS_TEST_STUDIO optionally points at the install
whose default presets are read. This script never launches Studio.
"""
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import catalog_profiles as presets
import slicer


class TestDevices(unittest.TestCase):
    def test_choices(self):
        opts=presets.devices('')
        self.assertEqual(len(opts),16)
        self.assertEqual(sum(len(v['levels']) for v in opts.values()),64)
        modes=[x['level'] for v in opts.values() for t in v['tools'] for x in v['levels'].values()]
        self.assertEqual((len(modes),modes.count('slice'),modes.count('geometry')),(80,3,77))
        self.assertFalse(presets.legacy('H2D Pro',.4))
        self.assertFalse(presets.legacy('H2D',.8))
        self.assertTrue(presets.index()['profiles'])

    def test_slot(self):
        if os.name!='nt':
            self.skipTest('Win32 only')
        self.assertGreater(slicer._available_memory(),0)
        with slicer._slice_slot():
            with self.assertRaisesRegex(ValueError,'已有 PBS'):
                with slicer._slice_slot():
                    self.fail('duplicate slice slot')
        with slicer._slice_slot():
            pass

    def test_preflight(self):
        with TemporaryDirectory() as f, patch.object(slicer.subprocess,'run') as run:
            args=(Path(f),dict(filament_settings_id=[]),'not-launched')
            with patch.object(slicer,'_available_memory',return_value=1024**3):
                with self.assertRaisesRegex(ValueError,'可提交内存'):
                    slicer._run_cli(*args)
                run.assert_not_called()
            with patch.object(slicer,'_available_memory',return_value=4*1024**3):
                run.return_value.returncode=0xc0000005
                with self.assertRaisesRegex(ValueError,'异常退出'):
                    slicer._run_cli(*args)
                run.return_value.returncode=0
                with self.assertRaisesRegex(ValueError,'未完成切片'):
                    slicer._run_cli(*args)

    def test_job(self):
        with TemporaryDirectory() as temp, patch.dict(os.environ,SWPRINT_DATA=temp), \
                patch.object(slicer,'_run_cli',side_effect=AssertionError('unexpected slice')) as cli:
            import engine, safety
            # Test discovery can import engine before SWPRINT_DATA is set.
            isolated = patch.object(engine, 'DATA', Path(temp))
            isolated.start()
            self.addCleanup(isolated.stop)
            self.assertEqual(engine.DATA,Path(temp))
            app=engine.Engine()
            app.pref['studio']=''
            app.action('sample',{})
            key=app.p['key']
            app.p['settings'].pop('diameter',None)
            app.persist()
            app.action('open',dict(which=key))
            self.assertEqual(app.p['settings']['diameter'],.4)
            opt=dict(app.p['settings'],machine='P1S',nozzle=1,diameter=.6)
            app.action('plan',dict(key=key,settings=opt))
            self.assertTrue(app.items)
            report=safety.review(app)
            self.assertFalse(report['print'] or report['project'])
            with self.assertRaises(ValueError):
                app.action('export',dict(autoOpenStudio=False, mode='project'))
            old=deepcopy(app.p)
            first=app.p['parts'][0]
            data={k:first[k] for k in ('infill','selected','support','orientation','qty')}
            data['infill']=37
            with self.assertRaises(ValueError):
                app.sync(dict(key=key,settings=dict(opt,nozzle=2),updates={first['id']:data}))
            self.assertEqual(old,app.p)
            partial=opt.copy()
            partial.pop('diameter')
            app.sync(dict(key=key,settings=partial))
            self.assertEqual(app.p['settings']['diameter'],.6)
            app.sync(dict(key=key,settings=dict(opt,diameter=.4)))
            self.assertIsNone(app.items)
            self.assertIsNone(app.plates)
            cli.assert_not_called()

    @unittest.skipUnless(os.environ.get('PBS_TEST_STUDIO'),'no local preset tree supplied')
    def test_local_presets(self):
        exe=Path(os.environ['PBS_TEST_STUDIO'])
        with TemporaryDirectory() as temp, patch.object(slicer,'_run_cli') as cli:
            for m,n,d in [('P1S',1,.4),('H2D',2,.8),('X2D',2,.6),('H2D Pro',1,.4)]:
                profile=presets.template(Path(temp),exe,m,d)
                cfg=slicer.read_template(profile)
                approved=presets.audit(exe,m,n,d,cfg)
                self.assertTrue(approved['project'])
                self.assertFalse(approved['print'])
                self.assertFalse(presets.audit(exe,m,n,d,dict(cfg,layer_height='1'))['project'])
                config=slicer._configure(cfg,m,n)
                self.assertEqual(config.get('enable_prime_tower'),cfg.get('enable_prime_tower'))
                self.assertEqual(config['machine_start_gcode'],cfg['machine_start_gcode'])
                for mode in ('print','both'):
                    with self.assertRaisesRegex(ValueError,'仅可导出可编辑工程'):
                        slicer.export(profile,m,n,[],dict(diameter=d,studio=exe,mode=mode),temp)
            cli.assert_not_called()
            self.assertFalse(list(Path(temp).glob('*.3mf')))


if __name__=='__main__':
    unittest.main(verbosity=2)
