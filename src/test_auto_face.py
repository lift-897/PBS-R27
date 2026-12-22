"""Use a private workspace to inspect automatic placement and editable 3MF geometry."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np
import trimesh


class AutomaticFace(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=Path(__file__).resolve().parent.parent, prefix='auto_face_')
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        with patch.dict(os.environ, SWPRINT_DATA=tmp.name):
            import engine
        isolated = patch.object(engine, 'DATA', self.folder)
        isolated.start()
        self.addCleanup(isolated.stop)
        self.app = engine.Engine()

    def load(self, mesh):
        source = self.folder / '打印件.stl'
        mesh.export(source)
        self.app.action('import', dict(path=str(source)))
        part, = self.app.p['parts']
        self.assertTrue(part['selected'] and part.get('geo'), part.get('error'))
        self.assertEqual(part['orientation'], 'auto')
        return part

    def reopen(self):
        key = self.app.p['key']
        self.app.persist()
        self.app = type(self.app)()
        self.app.action('open', dict(which=key))
        return self.app.p['parts'][0]

    def plan(self):
        self.app.plan()
        return {i['copy']:i for t in self.app.items for i in t}

    def test_default_repack_overrides_and_3mf(self):
        p = self.load(trimesh.creation.box([5, 50, 25]))
        p['qty'] = 3
        self.assertTrue(p['faces']['-X']['recommended'])
        self.app.rotate(dict(beforePlan=True, part=p['id'], copy=2, face='-Y', rotation=[0,0,0]))
        items = self.plan()
        self.assertEqual([items[k]['face'] for k in (1,2,3)], ['X','-Y','X'])
        self.assertEqual(self.app.plates['orientationWarnings'], [])
        angles = [12.5, 0, 90]
        self.app.rotate(dict(id=items[3]['id'], face='Z', rotation=angles))
        for reopen in (False, True):
            if reopen:
                self.reopen()
            items = self.plan()
            self.assertEqual([items[k]['face'] for k in (1,2,3)], ['X','-Y','Z'])
            self.assertEqual(items[3]['rotation'], angles)
            self.assertEqual(items[1]['size'][2], 5)
            self.assertEqual(items[2]['size'][2], 50)
            self.assertTrue(items[2]['manual'] and items[3]['manual'])
        self.app.action('export', dict(mode='project', autoOpenStudio=False))
        out, = Path(self.app.result['path']).glob('*.3mf')
        with ZipFile(out) as archive:
            for n, item in enumerate(self.app.items[0], 1):
                root = ET.fromstring(archive.read(f'3D/Objects/object_{n}.model'))
                verts = [[float(v.get(k)) for k in 'xyz'] for v in root.iterfind('.//{*}vertex')]
                np.testing.assert_allclose(np.ptp(verts, axis=0), item['size'], atol=1e-5)
                mesh = trimesh.load_mesh(item['path'])
                self.assertAlmostEqual(mesh.bounds[0,2], 0, places=5)

    def test_positive_side_is_really_down_in_3mf(self):
        points = np.array([[x,y,z] for y in [-5,5] for x,z in [(-20,8),(20,8),(14,0),(17,0)]], float)
        p = self.load(trimesh.convex.convex_hull(points))
        self.assertTrue(p['faces']['Z']['recommended'])
        self.assertEqual(self.plan()[1]['face'], '-Z')
        self.app.action('export', dict(mode='project', autoOpenStudio=False))
        out, = Path(self.app.result['path']).glob('*.3mf')
        with ZipFile(out) as archive:
            root = ET.fromstring(archive.read('3D/Objects/object_1.model'))
            vertices = np.array([[float(v.get(k)) for k in 'xyz'] for v in root.iterfind('.//{*}vertex')])
            bottom = vertices[vertices[:,2] == vertices[:,2].min()]
            self.assertEqual(sorted(np.ptp(bottom[:,:2], axis=0)), [10,40])

    def test_legacy_default_and_explicit_directions(self):
        p = self.load(trimesh.creation.box([3, 24, 17]))
        p.update(qty=2, orientation='Z', poses={'2':dict(face='Z', rotation=[0,0,0])})
        self.app.p.pop('recommendedFaceDefault')
        p = self.reopen()
        items = self.plan()
        self.assertEqual([items[k]['face'] for k in (1,2)], ['X','Z'])
        update = {k:p[k] for k in ('selected','qty','infill','support')}
        self.app.sync(dict(key=self.app.p['key'], updates={p['id']:dict(update, orientation='Z', resetposes=True)}))
        self.assertEqual(self.reopen()['orientation'], 'Z')
        self.assertEqual(self.plan()[1]['face'], 'Z')
        self.app.p.pop('recommendedFaceDefault')
        self.app.p['parts'][0]['orientation'] = '-Y'
        self.assertEqual(self.reopen()['orientation'], '-Y')

    def test_fallback_respects_machine_and_nozzle(self):
        p = self.load(trimesh.creation.box([310, 125, 15]))
        self.assertTrue(p['faces']['-Z']['recommended'])
        for nozzle in (1, 2):
            self.app.p['settings'].update(machine='H2D', nozzle=nozzle)
            item = self.plan()[1]
            self.assertEqual(item['face'], 'X')
            self.assertEqual(item['size'][2], 310)
            message, = self.app.plates['orientationWarnings']
            self.assertIn('喷嘴', message)
            self.assertIn(message, self.app.plates['warnings'])
        self.app.p['settings'].update(machine='H2S', nozzle=1)
        self.assertEqual(self.plan()[1]['face'], 'Z')
        self.assertEqual(self.app.plates['orientationWarnings'], [])

    def test_explicit_oversize_pose_is_never_silently_changed(self):
        p = self.load(trimesh.creation.box([310, 125, 15]))
        p['orientation'] = 'Z'
        self.app.plan()
        self.assertIsNone(self.app.plates)
        self.assertIn('超出', p['plan_error'])
        self.assertEqual(p['orientation'], 'Z')

    def test_no_stable_recommendation(self):
        p = self.load(trimesh.creation.icosphere(subdivisions=2, radius=10))
        p['qty'] = 2
        items = self.plan()
        self.assertEqual(items[1]['face'], 'Z')
        message, = self.app.plates['orientationWarnings']
        self.assertIn('支撑', message)
        for n in (1, 2):
            self.app.rotate(dict(id=items[n]['id'], face='Y', rotation=[0,0,0]))
            self.assertEqual(message in self.app.plates['warnings'], n == 1)
        self.assertEqual(self.plan()[1]['face'], 'Y')
        self.assertEqual(self.app.plates['orientationWarnings'], [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
