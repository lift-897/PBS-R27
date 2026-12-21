"""Exercise the desktop workspace with disposable local tasks. Never start Studio."""
import os
from pathlib import Path
import tempfile
import json
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import storage
import ai_bridge


class TestSpace(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory(dir=os.getenv("PBS_TEST_ROOT"))
        self.addCleanup(folder.cleanup)
        self.top=Path(folder.name).resolve()
        self.home=self.top/"data"
        self.jobs=self.home/"jobs"
        self.jobs.mkdir(parents=True)
        self.app=SimpleNamespace(jobs=self.jobs,p=None,task=None,_pack_plan=None,storage=None,
                                 pref={"out":str(self.home/"exports")},progress=lambda _:None)
        self.a,self.b=(self.make(i) for i in (1,2))
        self.keys=[self.a.name,self.b.name]

    def make(self,i):
        task=self.jobs/f"20261221-184300-{i:06x}"
        for name in ("input","plan","preview","mesh","cuts","sw","recovered"):
            (task/name).mkdir(parents=True)
        model=task/"input"/"底座.stp"
        model.write_bytes(b"identical-payload"*200)
        pid="p"+str(i)*16
        for folder,suffix in [('preview','.png'),('plan','_90.stl'),('plan','_1_edit_123abcde.stl'),('mesh','.stl')]:
            (task/folder/(pid+suffix)).write_bytes(b"1234")
        for name in ("cuts/manual.stl","input/BOM.csv","plan/other.stl","sw/original.step","recovered/manual.stl"):
            (task/name).write_bytes(b"preserve")
        storage._save(task/"job.json",dict(name="测试",key=task.name,
                      parts=[dict(path=str(model),id=pid)]))
        return task

    def run_op(self,mode="scan",**opts):
        storage.action(self.app,dict(mode=mode,**opts))
        return self.app.storage

    def test_order_and_safe_cleanup(self):
        job=self.a/"job.json"
        before=(job.read_bytes(),job.stat().st_mtime_ns)
        self.assertEqual(self.run_op()["cleanable"],24)
        with self.assertRaises(ValueError):
            self.run_op("clean",keys=self.keys)
        with storage.visit(self.app,self.a.name) as current:
            self.app.task=current
            self.assertEqual(self.run_op()["cleanable"],12)
            with self.assertRaises(ValueError):
                self.run_op("clean",confirmed=True,keys=self.keys[::-1])
        self.assertTrue(storage._in_use(self.home,self.a.name))
        self.app._lease=None
        self.assertFalse(storage._in_use(self.home,self.a.name))
        with patch("storage._old_gui",return_value=True):
            self.assertEqual(self.run_op()["cleanable"],0)
            with self.assertRaises(ValueError):
                self.run_op("clean",confirmed=True,keys=self.keys)
        self.assertEqual(self.run_op("clean",confirmed=True,keys=self.keys)["cleanable"],0)
        self.assertEqual((job.read_bytes(),job.stat().st_mtime_ns),before)
        self.assertTrue((self.a/"plan/other.stl").is_file())
        self.assertEqual(len(list((self.a/"mesh").glob("*"))),1)
        self.assertTrue((self.a/"cuts/manual.stl").is_file())
        self.assertTrue((self.a/"sw/original.step").is_file())
        self.assertTrue((self.a/"recovered/manual.stl").is_file())
        self.assertEqual(self.run_op("clean",confirmed=True,keys=self.keys)["cleanable"],0)

    def test_location_and_offline_disk(self):
        parent=self.top/"新工作盘"
        parent.mkdir()
        self.run_op("location",path=str(parent),confirmed=True)
        dest=storage.destination(self.app)
        self.assertEqual(dest,parent/storage.FOLDER/"jobs")
        self.assertTrue(storage.internal(self.app,dest/"some.stl"))
        with self.assertRaises(ValueError):
            storage.check_import(self.app,parent)
        with self.assertRaises(ValueError):
            ai_bridge.valid_root(self.home,str(parent))
        third=dest/"20261221-184301-aaaaaa"
        third.mkdir()
        storage._save(third/"job.json",dict(key=third.name,name="移动盘任务",parts=[]))
        self.assertEqual(len(storage.history(self.app)),3)
        other=self.top/"已断开"
        parent.rename(other)
        self.assertIsNone(self.run_op()["free"])
        self.assertEqual(len(storage.history(self.app)),2)
        with self.assertRaises(ValueError):
            storage.destination(self.app)
        self.run_op("location",path="",confirmed=True)
        self.assertEqual(storage.destination(self.app),self.jobs)
        other.rename(parent)
        self.assertEqual(len(storage.history(self.app)),3)
        self.assertTrue(self.a.exists())

    def test_location_conflicts(self):
        p=self.top/"models"
        p.mkdir()
        storage._save(self.home/"ai-access.json",[str(p)])
        with self.assertRaises(ValueError):
            self.run_op("location",path=str(p),confirmed=True)
        storage._save(self.home/"ai-access.json",[])
        (p/storage.FOLDER).mkdir()
        with self.assertRaises(ValueError):
            self.run_op("location",path=str(p),confirmed=True)
        self.assertEqual(storage.destination(self.app),self.jobs)

    def test_archive_and_reopen(self):
        model=self.a/"input/底座.stp"
        before=model.read_bytes()
        preview=self.run_op("estimate",keys=self.keys)["estimate"]
        self.assertEqual(preview["bytes"],len(before))
        self.assertTrue(model.exists())
        with self.assertRaises(ValueError):
            self.run_op("pack",keys=self.keys,token="stale",confirmed=True)
        preview=self.run_op("estimate",keys=self.keys)["estimate"]
        data=self.run_op("pack",keys=self.keys,token=preview["token"],confirmed=True)
        self.assertTrue(all(p["packed"] for p in data["rows"]))
        self.assertEqual(len(storage.history(self.app)),2)
        self.assertFalse(model.exists())
        with storage.visit(self.app,self.a.name) as task:
            self.assertEqual(task,self.a)
            self.assertEqual(model.read_bytes(),before)
            model.write_bytes(b"independent")
        result=self.run_op("unpack",keys=[self.b.name],confirmed=True)
        self.assertEqual((self.b/"input/底座.stp").read_bytes(),before)
        self.assertEqual(model.read_bytes(),b"independent")
        self.assertFalse(any(x["packed"] for x in result["rows"]))

    def test_unknown_files_and_stale_state(self):
        with self.assertRaises(ValueError):
            self.run_op("clean",keys=["../temp"],confirmed=True)
        target=next((self.a/"preview").glob("*.png"))
        other=self.top/"outside.png"
        os.link(target,other)
        self.assertEqual(self.run_op()["cleanable"],20)
        self.run_op("clean",keys=self.keys,confirmed=True)
        self.assertEqual(target.read_bytes(),other.read_bytes())
        file=self.b/"job.json"
        file.write_text("broken",encoding="utf8")
        self.assertEqual(sum(r["missing"] for r in self.run_op()["rows"]),1)
        with self.assertRaises(ValueError):
            self.run_op("clean",keys=self.keys,confirmed=True)


if __name__=="__main__":
    unittest.main(verbosity=2)
