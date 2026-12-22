"""Local tests for the wizard's consent, settings and reporting boundaries."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ai_bridge
import engine
import guided
import infill


class TrialRecommendations(unittest.TestCase):
    def sample(self, name, size=(60,20,8), holes=0, **extra):
        return dict(name=name,geo=dict(size=list(size),holes=[{}]*holes),**extra)

    def test_evidence_and_overrides(self):
        part=self.sample("外壳",holes=2)
        self.assertEqual(infill.suggest(part)['suggested'],20)
        self.assertEqual(infill.suggest(part,'drive')['suggested'],40)
        self.assertTrue(infill.suggest(self.sample('夹爪'))['review'])
        self.assertEqual(infill.suggest(self.sample("X",(50,30,4),3))['kind'],'bracket')
        self.assertIsNone(infill.suggest(self.sample("X"))['suggested'])
        self.assertNotIn('infill',part)

    def test_ambiguous_cases(self):
        for p in (self.sample('隔套',(20,4,1)),self.sample('TPU 外壳'),
                  self.sample('摆臂',error='检查失败'),self.sample('支架',material_conflict=True),dict(name='外壳')):
            self.assertIsNone(infill.suggest(p)['suggested'])
        with self.assertRaises(ValueError):
            infill.suggest({},'invalid')


class Guide(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory())).resolve()
        self.base=self.root/'workspace'
        self.base.mkdir()
        self.enterContext(patch.dict(os.environ,SWPRINT_DATA=str(self.base),PBS_NO_UPDATE_CHECK='1',PBS_NO_STUDIO_OPEN='1'))
        self.enterContext(patch.object(engine,'DATA',self.base))
        self.enterContext(patch.object(engine,'detect',return_value=''))
        self.enterContext(patch.object(engine,'cad_present',return_value=False))
        self.settings=dict(machine='H2S',nozzle=1,diameter=.4)

    def make(self, ident='abcdef123456', source=None, channel='cli', **kw):
        d=self.base/'ai-guided'/ident
        d.mkdir(parents=True)
        ai_bridge.write(d/'request.json',dict(id=ident,version=1,channel=channel,source=source or {'sample':True},**kw))
        self.app=engine.Engine()
        self.app.wizard=guided.Guided(self.base,ident)
        self.d=d
        return self.app.wizard

    def result(self):
        return ai_bridge.load(self.d/'status.json')

    def action(self,op,**kwargs):
        a=self.app
        a.action(op,kwargs)
        if op!='safety':
            a.persist()
        a.wizard.after(a,op)

    def test_operator_chooses_and_reuses_only_device(self):
        g=self.make()
        self.assertEqual(self.result()['step'],'device')
        self.assertFalse(self.app.p)
        self.action('wizardImport',settings=dict(self.settings,infill=100,trust=True))
        self.assertEqual(self.app.p['settings']['machine'],'H2S')
        self.assertTrue(self.app.p['settings']['strict_official'])
        p=self.app.p['parts'][0]
        self.assertNotEqual(p['infill'],100)
        change=dict(selected=True,qty=1,infill=35,infillPurpose='bracket',support='inherit',orientation='auto')
        self.action('save',key=self.app.p['key'],updates={p['id']:change})
        self.assertEqual(ai_bridge.load(self.app.task/'job.json')['parts'][0]['infillPurpose'],'bracket')
        self.assertEqual(p['infill'],35)
        self.assertTrue(g.state()['loaded'])
        with self.assertRaises(ValueError):
            self.action('wizardImport',settings=self.settings)
        g.progress(dict(action='progress',stage='paused'))
        self.assertEqual(self.result()['status'],'needs_input')
        g.progress(dict(action='progress',stage='infill'))
        self.assertEqual(self.result()['status'],'waiting')
        self.action('plan')
        with self.assertRaises(ValueError):
            self.action('export',mode='project')
        self.action('safety')
        self.action('export',mode='project',ticket=self.app.review['token'],confirmed=True)
        result=self.result()
        self.assertEqual(result['status'],'done')
        self.assertEqual(result['files'],1)
        self.assertEqual(result['studioOpen']['status'],'skipped')
        self.assertEqual(len(list(Path(result['output']).glob('*.3mf'))),1)
        g.close()
        self.assertEqual(self.result(),result)
        other=self.make('123456abcdef')
        self.assertEqual(other.state()['device'],self.settings)
        self.assertFalse(other.state()['loaded'])
        other.close()
        self.assertEqual(self.result()['status'],'closed')

    def test_no_injected_instructions_or_replay(self):
        with self.assertRaises(ValueError):
            self.make('abababababab',trust=True)
        g=self.make()
        with self.assertRaises(ValueError):
            guided.Guided(self.base,g.ident)
        with self.assertRaises(ValueError):
            g.progress(dict(action='progress',stage='done'))
        g.progress(dict(action='progress',stage='cancelled'))
        with self.assertRaises(ValueError):
            self.action('wizardImport',settings=self.settings)

    def test_changed_source_and_revocation_stop_import(self):
        f=self.root/'输入.zip'
        f.write_bytes((engine.ROOT/'sample.zip').read_bytes())
        source=dict(path=str(f),sha256=ai_bridge.digest(f))
        self.make(source=source)
        f.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'已改变'):
            self.action('wizardImport',settings=self.settings)
        self.assertFalse(self.app.p)
        self.make('123456abcdef',source=dict(source,root=str(self.root)),channel='mcp')
        with self.assertRaisesRegex(ValueError,'授权'):
            self.action('wizardImport',settings=self.settings)

    def test_switching_task_cannot_report_another_export(self):
        self.make()
        self.action('wizardImport',settings=self.settings)
        self.action('home')
        self.assertEqual(self.result()['status'],'closed')
        self.assertNotIn('output',self.result())
