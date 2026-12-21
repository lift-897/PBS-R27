"""Offline archive tests with synthetic files only. Never open a user's job."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import packstore as store


class PackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=os.getenv("PACKSTORE_TEST_ROOT"))
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        (self.base / "packed").mkdir()
        self.library = self.base / store.STORE
        self.name = "板件 1/安装板.sldprt"
        self.payload = b"fake repeated geometry"
        self.a, self.b = self.make(1), self.make(2)

    def make(self, n):
        task = self.base / "jobs" / f"20261221-180911-{n:06x}"
        source = task / "input" / self.name
        source.parent.mkdir(parents=True)
        source.write_bytes(self.payload)
        (source.parent / "BOM.csv").write_bytes(self.payload)
        (task / "job.json").write_bytes(b"{}")
        (task / "mesh").mkdir()
        (task / "mesh/shape.stl").write_bytes(self.payload)
        return task

    def move(self, task):
        return task.rename(self.base / "packed" / task.name)

    def store_one(self):
        plan = store.scan(self.base, [self.a, self.b])
        self.a = self.move(self.a)
        self.assertEqual(store.pack(self.base, self.a, plan), 0)
        return next(self.library.glob("*.pbsblob"))

    def test_empty_unique_and_same_size(self):
        other = self.b / "input" / self.name
        other.write_bytes(self.payload.upper())
        (self.a / "input/extra.step").write_bytes(b"one")
        with patch.object(store, "_hash", wraps=store._hash) as hasher:
            plan = store.scan(self.base, [self.a, self.b])
            self.assertEqual(hasher.call_count, 2)
        self.assertEqual(plan["saving"], 0)
        self.assertEqual(plan["count"], 0)
        self.assertFalse(self.library.exists())
        self.assertIsNone(store.summary(self.a))
        self.assertEqual(store.scan(self.base, [])["saving"], 0)

    def test_cycle_with_shared_library_and_independent_restores(self):
        original = self.b / "input" / self.name
        original.rename(self.b / "input/same.STP")
        plan = store.scan(self.base, [self.a, self.b])
        n = len(self.payload)
        self.assertEqual((plan["saving"], plan["count"]), (n, 1))
        self.assertEqual(plan["jobs"][self.a.name]["files"], 1)
        self.assertEqual(plan["jobs"][self.b.name]["saving"], n)
        self.a, self.b = self.move(self.a), self.move(self.b)
        self.assertEqual(store.pack(self.base, self.a, plan), 0)
        self.assertEqual(store.pack(self.base, self.b, plan), n)
        with patch.object(store, "_hash", side_effect=AssertionError):
            self.assertEqual(store.summary(self.a), dict(files=1, size=n))
        self.assertEqual(len(list(self.library.glob("*.pbsblob"))), 1)
        self.assertFalse((self.a / "input" / self.name).exists())
        self.assertEqual((self.a / "input/板件 1/BOM.csv").read_bytes(), self.payload)
        self.assertEqual((self.b / "mesh/shape.stl").read_bytes(), self.payload)
        self.assertEqual((self.b / "job.json").read_bytes(), b"{}")
        self.assertEqual(store.gc(self.base), 0)
        self.assertEqual(store.restore(self.base, self.a), n)
        self.a = self.a.rename(self.base / "jobs" / self.a.name)
        first = self.a / "input" / self.name
        first.write_bytes(b"new input")
        self.assertEqual(store.gc(self.base), 0)
        self.assertEqual(store.restore(self.base, self.b), n)
        self.b = self.b.rename(self.base / "jobs" / self.b.name)
        self.assertEqual(store.gc(self.base), n)
        self.assertEqual(store.gc(self.base), 0)
        self.assertEqual((self.b / "input/same.STP").read_bytes(), self.payload)
        self.assertEqual(first.read_bytes(), b"new input")

    def test_match_existing_library(self):
        blob = self.store_one()
        plan = store.scan(self.base, [self.b])
        self.assertEqual(plan["saving"], len(self.payload))
        self.b = self.move(self.b)
        self.assertEqual(store.pack(self.base, self.b, plan), len(self.payload))
        self.assertEqual(len(list(self.library.glob("*.pbsblob"))), 1)
        self.assertEqual(blob.read_bytes(), self.payload)

    def test_stale_scan_same_metadata_rejected(self):
        plan = store.scan(self.base, [self.a, self.b])
        self.a = self.move(self.a)
        f = self.a / "input" / self.name
        s = f.stat()
        f.write_bytes(self.payload.upper())
        os.utime(f, ns=(s.st_atime_ns, s.st_mtime_ns))
        with self.assertRaises(ValueError):
            store.pack(self.base, self.a, plan)
        self.assertIsNone(store.summary(self.a))
        self.assertEqual(f.read_bytes(), self.payload.upper())

    def test_corrupt_object_never_overwrites_input(self):
        blob = self.store_one()
        blob.write_bytes(self.payload.upper())
        with self.assertRaises(ValueError):
            store.restore(self.base, self.a)
        self.assertFalse((self.a / "input" / self.name).exists())
        with self.assertRaises(ValueError):
            store.scan(self.base, [self.b])
        self.assertEqual((self.b / "input" / self.name).read_bytes(), self.payload)
        blob.write_bytes(self.payload)
        (self.a / "input" / self.name).write_bytes(b"new")
        with self.assertRaises(ValueError):
            store.restore(self.base, self.a)
        self.assertEqual((self.a / "input" / self.name).read_bytes(), b"new")
        self.assertTrue(blob.exists())

    def test_space_checks_leave_source_and_archive_available(self):
        plan = store.scan(self.base, [self.a, self.b])
        self.a = self.move(self.a)
        with patch.object(store.shutil, "disk_usage", return_value=SimpleNamespace(free=0)):
            with self.assertRaisesRegex(ValueError, "可用空间不足"):
                store.pack(self.base, self.a, plan)
        self.assertIsNone(store.summary(self.a))
        self.assertEqual((self.a / "input" / self.name).read_bytes(), self.payload)
        store.pack(self.base, self.a, plan)
        with patch.object(store.shutil, "disk_usage", return_value=SimpleNamespace(free=0)):
            with self.assertRaisesRegex(ValueError, "可用空间不足"):
                store.restore(self.base, self.a)
        self.assertTrue(store.summary(self.a))
        self.assertEqual(store.restore(self.base, self.a), len(self.payload))

    def test_invalid_paths_are_rejected_even_with_matching_checksum(self):
        self.store_one()
        manifest = self.a / store.MANIFEST
        doc = json.loads(manifest.read_bytes())
        doc["rows"][0][0] = "../outside.stl"
        raw = json.dumps(doc).encode()
        manifest.write_bytes(raw)
        next(self.library.glob("*.pbsref")).write_text(hashlib.sha256(raw).hexdigest(), "ascii")
        with self.assertRaises(ValueError):
            store.restore(self.base, self.a)
        self.assertFalse((self.a / "outside.stl").exists())

    def test_manifest_damage_stops_restore_and_gc(self):
        blob = self.store_one()
        manifest = self.a / store.MANIFEST
        data = manifest.read_bytes()
        for replacement in (b"{}", b"not valid", None):
            if replacement is None:
                manifest.unlink()
            else:
                manifest.write_bytes(replacement)
            for function, args in ((store.summary, (self.a,)),
                                   (store.gc, (self.base,)), (store.restore, (self.base, self.a))):
                with self.assertRaises(ValueError):
                    function(*args)
            self.assertTrue(blob.is_file())
            manifest.write_bytes(data)

    def test_traversal_or_link_rejected(self):
        task = self.a
        for invalid in ("../parent.step", "/outside.stl", "C:/absolute.stl",
                        "dir\\..\\outside.STL", "bad./part.stp", "mesh.bin", "ok.stl:alt"):
            with self.assertRaises(ValueError):
                store._input(task, invalid)
        with self.assertRaises(ValueError):
            store.scan(self.base, [task / "input"])
        for links, attrs in ((2, 0), (1, stat.FILE_ATTRIBUTE_REPARSE_POINT)):
            fake = SimpleNamespace(st_mode=stat.S_IFREG, st_nlink=links, st_file_attributes=attrs)
            with patch.object(Path, "lstat", return_value=fake), self.assertRaises(ValueError):
                store._check(task / "job.json")

    def test_other_workspace_refused(self):
        plan = store.scan(self.base, [self.a, self.b])
        other = self.base / "other"
        (other / "packed").mkdir(parents=True)
        self.a = self.a.rename(other / "packed" / self.a.name)
        with self.assertRaises(ValueError):
            store.scan(self.base, [self.a])
        with self.assertRaises(ValueError):
            store.pack(other, self.a, plan)
        self.assertFalse((other / store.STORE).exists())
        self.assertEqual((self.a / "input" / self.name).read_bytes(), self.payload)

    def test_swapped_store_during_restore(self):
        blob = self.store_one()
        moved = self.base / "detached"

        def swap(text):
            self.library.rename(moved)
            self.library.mkdir()
            (self.library / blob.name).write_bytes(self.payload)

        with self.assertRaisesRegex(ValueError, "目录发生变化"):
            store.restore(self.base, self.a, swap)
        self.assertFalse((self.a / "input" / self.name).exists())
        self.assertTrue((moved / blob.name).exists())

    def test_redirected_parent_or_shared_file_blocks_restore_and_gc(self):
        blob = self.store_one()
        original = Path.lstat
        current = None

        def pretend_link(path):
            actual = original(path)
            if path == current:
                return SimpleNamespace(st_mode=actual.st_mode,
                                       st_nlink=2 if path == blob else 1,
                                       st_file_attributes=0 if path == blob else stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return actual

        for current in (blob, self.library, self.a.parent):
            with patch.object(Path, "lstat", pretend_link):
                with self.assertRaises(ValueError):
                    store.restore(self.base, self.a)
                with self.assertRaises(ValueError):
                    store.gc(self.base)
            self.assertTrue(blob.exists())
            self.assertFalse((self.a / "input" / self.name).exists())

    def test_interrupted_pack_before_publish_leaves_inputs(self):
        plan = store.scan(self.base, [self.a, self.b])
        self.a = self.move(self.a)
        publish = store._atomic

        def interrupt(path, write):
            if path.name == store.MANIFEST:
                raise OSError("disk full")
            return publish(path, write)

        with patch.object(store, "_atomic", side_effect=interrupt), self.assertRaises(OSError):
            store.pack(self.base, self.a, plan)
        self.assertEqual((self.a / "input" / self.name).read_bytes(), self.payload)
        self.assertIsNone(store.summary(self.a))
        self.a.rename(self.base / "jobs" / self.a.name)
        self.assertEqual(store.gc(self.base), len(self.payload))

    def test_partial_pack_and_restore_can_resume(self):
        for n in range(2):
            (self.a / "input" / f"{n}.step").write_bytes(self.payload)
        plan = store.scan(self.base, [self.a])
        self.assertEqual(plan["count"], 2)
        self.a = self.move(self.a)
        removed = []
        unlink = Path.unlink

        def interrupt(path, *args, **kwargs):
            if path.suffix.lower() in store._MODEL:
                if len(removed) == 2:
                    raise OSError("busy")
                removed.append(path)
            return unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", interrupt), self.assertRaises(OSError):
            store.pack(self.base, self.a, plan)
        self.assertEqual(len(removed), 2)
        self.assertEqual(store.summary(self.a)["files"], 3)
        self.assertEqual(store.gc(self.base), 0)
        copy = store._copy

        def stop_after_one(*args):
            copy(*args)
            raise OSError("simulated interruption")

        with patch.object(store, "_copy", stop_after_one), self.assertRaises(OSError):
            store.restore(self.base, self.a)
        self.assertEqual(store.gc(self.base), 0)
        self.assertEqual(store.restore(self.base, self.a), len(self.payload))
        self.assertEqual(store.restore(self.base, self.a), 0)
        for p in removed:
            self.assertEqual(p.read_bytes(), self.payload)
        self.assertIsNone(store.summary(self.a))

    def test_gc_does_not_touch_unknown_files_or_unverified_objects(self):
        blob = self.store_one()
        external = self.library / "manual.step"
        external.write_bytes(b"not an object")
        bad = self.library / (hashlib.sha256(b"a").hexdigest() + ".pbsblob")
        bad.write_bytes(b"wrong digest")
        with self.assertRaises(ValueError):
            store.gc(self.base)
        self.assertEqual(external.read_bytes(), b"not an object")
        self.assertTrue(bad.is_file())
        self.assertTrue(blob.is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
