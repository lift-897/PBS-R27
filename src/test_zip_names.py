r"""Run via the current PBS release's runtime\python.exe -B src\test_zip_names.py."""
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # The embedded Python runtime normally imports from app/.
import importer


class ArchiveEntry(zipfile.ZipInfo):
    """Write the exact bytes a legacy Windows ZIP writer would emit."""

    def __init__(self, raw, *, utf8=False, unicode_path=None, corrupt_crc=False):
        super().__init__(raw.hex() + ".SLDPRT")
        self.raw = raw
        self.utf8 = utf8
        if unicode_path is not None:
            crc = zlib.crc32(raw) ^ int(corrupt_crc)
            payload = struct.pack("<BI", 1, crc) + unicode_path.encode("utf-8")
            self.extra = struct.pack("<HH", 0x7075, len(payload)) + payload

    def _encodeFilenameFlags(self):
        return self.raw, (self.flag_bits & ~0x800) | (0x800 if self.utf8 else 0)


class ImportNames(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory(prefix="zip_names_", dir=HERE.parent)
        self.addCleanup(tree.cleanup)
        self.base = Path(tree.name)
        self.src = self.base / "总装 pack and go.zip"
        self.dest = self.base / "staged"

    def check_names(self, *cases):
        expected = {}
        with zipfile.ZipFile(self.src, "w") as z:
            for i, (entry, expected_path) in enumerate(cases):
                data = f"file #{i}".encode("ascii")
                expected[expected_path] = data
                z.writestr(entry, data)
        original = self.src.read_bytes()
        importer._stage(self.src, self.dest, lambda _: None)
        actual = {f.relative_to(self.dest).as_posix(): f.read_bytes()
                  for f in self.dest.rglob("*") if f.is_file()}
        self.assertEqual(actual, expected)
        self.assertEqual(self.src.read_bytes(), original)

    def test_unicode_path_extra(self):
        name = "01_安装座.SLDPRT"
        self.check_names((ArchiveEntry(name.encode("gbk"), unicode_path=name), name))

    def test_unicode_path_overrides_ascii_with_backslashes(self):
        entry = ArchiveEntry(rb"CAD\part01.STEP", unicode_path=r"模型\连接板.STEP")
        self.check_names((entry, "模型/连接板.STEP"))

    def test_bad_crc_ignored(self):
        name = "零件/固定夹.SLDPRT"
        entry = ArchiveEntry(name.encode("gbk"), unicode_path="错误.STEP", corrupt_crc=True)
        self.check_names((entry, name))

    def test_legacy_gbk(self):
        name = "托架/尼龙板.SLDPRT"
        self.check_names((ArchiveEntry(name.encode("gbk")), name))

    def test_gbk_trail_byte_is_backslash(self):
        name = "零件/錦.STEP"
        self.assertTrue("錦".encode("gbk").endswith(b"\\"))
        self.check_names((ArchiveEntry(name.encode("gbk")), name))

    def test_standard_utf8(self):
        name = "电子件/顶盖 ③.SLDASM"
        self.check_names((ArchiveEntry(name.encode(), utf8=True), name))

    def test_utf8_no_flag(self):
        name = "结构/电池盒.stl"
        self.check_names((ArchiveEntry(name.encode()), name))

    def test_mixed_names(self):
        self.check_names(
            (ArchiveEntry(b"model.SLDASM", unicode_path="总装.SLDASM"), "总装.SLDASM"),
            (ArchiveEntry(r"打印件\安装座.step".encode("gbk")), "打印件/安装座.step"),
            (ArchiveEntry("清单/打印件.csv".encode(), utf8=True), "清单/打印件.csv"),
            (ArchiveEntry(rb"other\test.stp"), "other/test.stp"),
        )

    def check_unsafe(self, entry):
        with zipfile.ZipFile(self.src, "w") as z:
            z.writestr(entry, b"invalid")
        with self.assertRaisesRegex(ValueError, "路径"):
            importer._stage(self.src, self.dest, lambda _: None)
        self.assertEqual([p for p in self.base.rglob("*") if p.is_file()], [self.src])

    def test_traversal_utf8(self):
        self.check_unsafe(ArchiveEntry("../非法.step".encode(), utf8=True))

    def test_traversal_gbk(self):
        self.check_unsafe(ArchiveEntry(r"..\非法.SLDPRT".encode("gbk")))

    def test_traversal_unicode_extra(self):
        self.check_unsafe(ArchiveEntry(b"safe.STEP", unicode_path=r"..\非法.STEP"))

    def test_nul_in_original(self):
        self.check_unsafe(ArchiveEntry(b"part.step\0tail"))


if __name__ == "__main__":
    print(sys.version, importer.__file__, flush=True)
    unittest.main(verbosity=2)
