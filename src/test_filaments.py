"""Offline preset, slot isolation and one-object toolpath regression tests.

Set PBS_TEST_STUDIO to the locally installed Bambu Studio executable to perform
real, offline CLI slicing too. Nothing is sent to a printer.
"""
from pathlib import Path
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import filaments
import slicer


TEMPLATES = Path(__file__).resolve().parent / 'templates'


class Materials(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.template = TEMPLATES / 'H2D.json'
        self.dest = self.root / 'derived.json'
        self.base = slicer.read_template(self.template)

    def test_template_default_and_offline_slot(self):
        for m, n in [('H2D', 1), ('H2D', 2), ('H2S', 1)]:
            path = TEMPLATES / (m + '.json')
            source = path.read_bytes()
            options = filaments.catalog(path,m,n,'')
            self.assertEqual(options[0]['id'], '')
            self.assertEqual(options[0]['name'], 'Bambu PLA Basic')
            self.assertEqual(options[0]['density'], 1.26)
            self.assertEqual(filaments.resolve(path,m,n,'','',self.dest), path)
            self.assertIn('Bambu ABS', [r['id'] for r in options])
            derived = filaments.resolve(path,m,n,'','Bambu ABS',self.dest)
            active = slicer.read_template(derived)
            base = slicer.read_template(path)
            self.assertEqual(active['filament_type'][0], 'ABS')
            self.assertEqual(active['filament_density'][0], base['filament_density'][1])
            self.assertEqual(active['nozzle_temperature'][:3], base['nozzle_temperature'][3:6])
            self.assertEqual(active['textured_plate_temp'][0], base['textured_plate_temp'][1])
            self.assertEqual(active['filament_ids'][0], base['filament_ids'][1])
            self.assertEqual(active['filament_settings_id'][0], base['filament_settings_id'][1])
            self.assertEqual(path.read_bytes(), source)
            self.assertEqual(set(base), set(active))
            for key in base:
                if key not in filaments._FIELDS or 'tower' in key:
                    self.assertEqual(base[key], active[key], key)
                elif key == filaments._AMS:
                    self.assertEqual(base[key][4:], active[key][3:])
                else:
                    start = 3 if key in filaments._VARIANTS else filaments._WIDTHS.get(key,1)
                    self.assertEqual(base[key][start:], active[key][start:], key)

    def test_inheritance_and_reordered_drives(self):
        # Synthetic local preset with a separate drive include.
        studio = self.root/'bambu-studio.exe'
        studio.touch()
        folder = self.root/'resources/profiles/BBL/filament'
        folder.mkdir(parents=True)
        def fixture(name, **data):
            p = folder/(name+'.json')
            p.write_text(json.dumps(dict(data, name=name, type='filament', **{'from':'system'})), 'utf8')
        data = filaments._extract(self.base,0)
        labels = data.pop('filament_extruder_variant')
        data.update(filament_id='DEMO', filament_type=['PETG'], filament_density=['1.28'])
        fixture('base', **data)
        fixture('drive', filament_extruder_variant=labels[::-1], nozzle_temperature=['245','244','243'])
        name = 'Bambu PETG HF @BBL H2D 0.4 nozzle'
        fixture(name, inherits='base', include=['drive'], instantiation='true',
                compatible_printers=['Bambu Lab H2D 0.4 nozzle'], enable_prime_tower='0',
                filament_tower_ironing_area=['341'], sparse_infill_density='80%')
        derived = filaments.resolve(self.template,'H2D',1,studio,'Bambu PETG HF',self.dest)
        active = slicer.read_template(derived)
        self.assertEqual(active['filament_ids'][0], 'DEMO')
        self.assertEqual(active['nozzle_temperature'][:3], ['243','244','245'])
        self.assertEqual(active['filament_extruder_variant'], self.base['filament_extruder_variant'])
        for key in ['sparse_infill_density','enable_prime_tower','filament_tower_ironing_area']:
            self.assertEqual(active[key], self.base[key])
        fixture(name, inherits='base', instantiation='true',
                compatible_printers=['Bambu Lab H2D 0.6 nozzle'])
        with self.assertRaises(ValueError):
            filaments.resolve(self.template,'H2D',1,studio,'Bambu PETG HF',self.dest)
        self.assertEqual(slicer.read_template(derived), active)

    def test_reject_invalid_selection(self):
        for m, n, name in [('H2S',2,'Bambu ABS'), ('H2D',1,'../../file'),
                           ('H2D',1,'Bambu PETG HF'), ('H2D',1,None)]:
            with self.assertRaises(ValueError):
                filaments.resolve(self.template,m,n,'',name,self.dest)
        self.assertFalse(self.dest.exists())
        # A trusted custom project's original default still works without
        # importing a second, incompatible plate preset.
        self.base['textured_plate_temp'][1] = '0'
        self.base['filament_settings_id'][0] = 'Local profile'
        custom = self.root/'custom.json'
        custom.write_text(json.dumps(self.base), 'utf8')
        choices = filaments.catalog(custom, 'H2D', 1, None)
        self.assertEqual(choices[0]['name'], 'Local profile')
        self.assertNotIn('Bambu ABS', [r['id'] for r in choices])
        with self.assertRaises(ValueError):
            filaments.resolve(custom,'H2D',1,None,'Bambu ABS',self.dest)

    @unittest.skipUnless(os.getenv('PBS_TEST_STUDIO'), 'Set PBS_TEST_STUDIO to enable real slicing')
    def test_actual_slicing(self):
        import trimesh
        studio = Path(os.environ['PBS_TEST_STUDIO'])
        path = self.root/'column.stl'
        trimesh.creation.box([16,16,4]).export(path)
        first = dict(x=120, y=160, w=16, d=16, part='joint', name='joint',
                     face='Z', size=[16,16,4], path=str(path), copy=1, infill=30, support='inherit')
        for machine, nozzle in [('H2D',1), ('H2D',2), ('H2S',1)]:
            template = TEMPLATES/(machine+'.json')
            for ident, items in [('Bambu PETG HF',[first]), ('Bambu ABS',[first,dict(first,x=185,copy=2)])]:
                active = filaments.resolve(template,machine,nozzle,studio,ident,self.dest)
                expected = slicer._configure(active,machine,nozzle)
                project = slicer.export(active,machine,nozzle,items,dict(mode='project',studio=studio),
                                        self.root,progress=lambda _:None)
                with ZipFile(self.root/project['files'][0]) as z:
                    self.assertEqual(json.loads(z.read(slicer.SET)),expected)
                    self.assertNotIn(slicer.CODE,z.namelist())
                validate = slicer._validate_slice
                def inspect(z,*args):
                    validated = validate(z,*args)
                    code = z.read(slicer.CODE).decode('utf8','replace')
                    self.assertIn('; filament_type = '+expected['filament_type'][0], code)
                    self.assertIn('; nozzle_temperature = '+expected['nozzle_temperature'][0],code)
                    self.assertIn('; enable_prime_tower = 1',code)
                    self.assertIn('; OBJECT_ID: 101',code)
                    self.assertEqual('; OBJECT_ID: 102' in code, len(items)==2)
                    return validated
                with patch.object(slicer,'_validate_slice',side_effect=inspect):
                    settings=dict(mode='preview',studio=studio,_stock=dict(id=ident,nozzle=nozzle),_base=template)
                    result=slicer.export(active,machine,nozzle,items,settings,self.root,progress=lambda _:None)
                self.assertTrue(result['sliced'] and not result['files'] and result['releaseBlocked'])


class ObjectSegments(unittest.TestCase):
    single = b'header\n; CHANGE_LAYER\n; OBJECT_ID: 101\nG1 X1 E0.2\n; MACHINE_END_GCODE_START\nT1\n'
    def test_one_or_two(self):
        slicer._check_print_segments(self.single,{'101'})
        slicer._check_print_segments(self.single.replace(b'\n',b'\r\n'),{'101'})
        labeled = b'header\n; CHANGE_LAYER\n'+b''.join(
            b'; start printing object, unique label id: '+i+b'\n; stop printing object, unique label id: '+i+b'\n'
            for i in (b'101',b'102'))
        slicer._check_print_segments(labeled,{'101','102'})
        for g, expected in [(self.single,{'101','102'}), (labeled,{'101'}),
                            (self.single.replace(b'101',b'102'),{'101'}),
                            (self.single.replace(b'MACHINE_END_GCODE_START',b'OTHER'),{'101'}),
                            (self.single.replace(b'G1',b'; start printing object, unique label id: 101\nG1'),{'101'})]:
            with self.assertRaises(ValueError):
                slicer._check_print_segments(g,expected)

    def test_prohibit_pauses_and_tool_changes(self):
        for cmd in (b'M400 U1',b'T1',b'M600',b'M620',b'M25',b'; FEATURE: Prime tower',
                    b'; FEATURE: Wipe tower',b'; OBJECT_ID: 102'):
            with self.assertRaises(ValueError):
                slicer._check_print_segments(self.single.replace(b'G1',cmd+b'\nG1'),{'101'})


if __name__ == '__main__':
    unittest.main()
