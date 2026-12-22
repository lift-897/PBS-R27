"""Offline tests. Never start the downloaded program or use an installed folder."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

import pbs_update as u


def digest(raw):
    return sha256(raw).hexdigest()


class Updates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(base), SWPRINT_DATA=str(base/'data'),
                                     PBS_NO_UPDATE_CHECK='0'))
        self.open = self.enterContext(patch.object(os, 'startfile', create=True))
        self.get = self.enterContext(patch.object(u, '_get', side_effect=self.fetch))
        self.tag = 'v0.8.1-beta.2'
        self.dest = base/'Programs'/'PBS-R27'/self.tag
        self.package()

    def package(self, extra=None):
        self.notes = json.dumps(dict(tag=self.tag,notes=['一项说明','另一项说明'])).encode()
        buf = BytesIO()
        with ZipFile(buf,'w') as z:
            for f in u.REQUIRED:
                z.writestr('PBS R27/'+f,self.notes if f=='update-notes.json' else b'fixture')
            if extra:
                z.writestr(extra,b'x')
        self.archive = buf.getvalue()
        self.manifest = (digest(self.archive)+'  '+u.PACKAGE+'\n').encode()
        notes = self.notes
        self.pin = dict(tag=self.tag, asset=u.PACKAGE, sha256=digest(self.archive), notesSha256=digest(notes))
        self.rel = dict(tag_name=self.tag, immutable=True, draft=False, published_at='2026-01-01',
                        html_url=f'https://github.com/{u.REPO}/releases/tag/{self.tag}', assets=[
            dict(name=name, state='uploaded',size=len(raw),digest='sha256:'+digest(raw))
            for name,raw in [(u.PACKAGE,self.archive),('SHA256SUMS.txt',self.manifest)]])
        self.wanted = dict(action='prepare',confirmed=True,tag=self.tag,sha256=digest(self.archive))

    def fetch(self,url,timeout):
        u._check_url(url)
        if url == u.LOCK:
            return BytesIO(json.dumps(self.pin).encode())
        if url == u.API+'/releases/tags/'+self.tag:
            return BytesIO(json.dumps(self.rel).encode())
        if url == u.API+'/contents/update-notes.json?ref='+self.tag:
            return BytesIO(self.notes)
        base = f'https://github.com/{u.REPO}/releases/download/{self.tag}/'
        return BytesIO({base+u.PACKAGE:self.archive,base+'SHA256SUMS.txt':self.manifest}[url])

    def test_notice_cache_manual_and_offline(self):
        self.assertEqual(u.request({})['status'],'available')
        self.assertEqual(self.get.call_count,3)
        self.assertEqual(u.request({})['tag'], self.tag)
        self.assertEqual(self.get.call_count,3)
        self.assertFalse(self.dest.exists())
        self.assertEqual(u.request(dict(action='configure',enabled=False,confirmed=True))['status'],'disabled')
        self.assertEqual(u.request({})['status'],'disabled')
        self.assertEqual(self.get.call_count,3)
        self.assertEqual(u.request(dict(action='check'))['status'],'available')
        self.get.side_effect = TimeoutError
        self.assertEqual(u.request(self.wanted)['status'],'failed')
        self.assertFalse(self.dest.exists())
        self.open.assert_not_called()

    def test_prepared_side_by_side_never_runs(self):
        self.assertEqual(u.request(self.wanted)['status'],'prepared')
        self.assertEqual(u.request({})['status'],'prepared')
        file = self.dest/'PBS R27'/'PBS-Setup.exe'
        self.assertEqual(file.read_bytes(),b'fixture')
        file.write_bytes(b'previous')
        self.assertEqual(u.request(self.wanted)['status'],'blocked')
        self.assertEqual(file.read_bytes(),b'previous')
        self.open.assert_not_called()
        self.assertEqual(u.request(dict(self.wanted,action='reveal'))['status'],'blocked')
        self.assertEqual(u.request({})['status'],'blocked')
        self.open.assert_not_called()
        file.write_bytes(b'fixture')
        self.assertEqual(u.request(dict(self.wanted,action='reveal'))['status'],'prepared')
        self.open.assert_called_once_with(str(file.parent),'explore')

    def test_no_implicit_approval(self):
        self.assertEqual(u.request(dict(self.wanted,confirmed=False))['status'],'blocked')
        self.assertEqual(u.request(dict(action='configure',enabled=False))['status'],'blocked')
        self.get.assert_not_called()
        self.assertFalse(self.dest.exists())

    def test_modified_metadata_or_file(self):
        for target,key,val in [(self.rel,'immutable',False),(self.rel,'draft',True),
                               (self.rel,'tag_name',u.CURRENT),(self.rel,'html_url','https://example.com'),
                               (self.wanted,'sha256','0'*64),(self.pin,'sha256','0'*64),
                               (self.pin,'notesSha256','0'*64),(self.rel['assets'][0],'digest','sha256:'+'1'*64)]:
            with self.subTest(key=key),patch.dict(target,{key:val}):
                self.assertEqual(u.request(self.wanted)['status'],'blocked')
        for attr in ('archive','manifest','notes'):
            with self.subTest(attr=attr), patch.object(self,attr,b'untrusted'):
                self.assertEqual(u.request(self.wanted)['status'],'blocked')
        self.assertFalse(self.dest.exists())
        self.open.assert_not_called()

    def test_unsafe_member_and_link(self):
        link = ZipInfo('PBS R27/link')
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for extra in ('../outside','PBS R27/../file','PBS R27/CON.txt','PBS R27/f:stream',
                      'PBS R27/APP/ENGINE.py','PBS R27/C:/unsafe',r'PBS R27/..\escape',link):
            with self.subTest(extra=extra):
                self.package(extra)
                self.assertEqual(u.request(self.wanted)['status'],'blocked')
                self.assertFalse(self.dest.exists())
        self.open.assert_not_called()

    def test_no_downgrade_and_no_redirect_to_third_party(self):
        self.pin['tag'] = 'v0.7.2-beta.1'
        self.assertEqual(u.request({})['status'],'current')
        self.assertEqual(u.request(self.wanted)['status'],'blocked')
        self.assertLess(u._version('v1.0.0-beta.10'),u._version('v1.0.0'))
        for url in ('http://github.com','https://github.com.example','https://github.com@evil.invalid','file:///x'):
            with self.assertRaises(u.Invalid):
                u._check_url(url)
        self.assertFalse(self.dest.exists())
