"""Read a saved CAD thumbnail via Windows Shell. Never use a generic file icon."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import BoundedSemaphore
from uuid import UUID


_IMAGE_FACTORY = UUID("bcc18b79-ba16-442f-80c4-8a59c30c463b").bytes_le
_SIIGBF_THUMBNAILONLY = 0x08
_MAX_SIZE = 1024
_SLOTS = BoundedSemaphore(2)


class _Bitmap(ct.Structure):
    _fields_ = [
        ("type", wt.LONG), ("width", wt.LONG), ("height", wt.LONG),
        ("stride", wt.LONG), ("planes", wt.WORD), ("bpp", wt.WORD),
        ("pixels", ct.c_void_p)
    ]


class _Info(ct.Structure):
    _fields_ = [
        ("size", wt.DWORD), ("width", wt.LONG), ("height", wt.LONG),
        ("planes", wt.WORD), ("bpp", wt.WORD), ("compression", wt.DWORD),
        ("bytes", wt.DWORD), ("xppm", wt.LONG), ("yppm", wt.LONG),
        ("used", wt.DWORD), ("important", wt.DWORD)
    ]


def _png_image(handle):
    from PIL import Image
    gdi = ct.WinDLL("gdi32")
    gdi.GetObjectW.argtypes = [wt.HBITMAP, ct.c_int, ct.POINTER(_Bitmap)]
    gdi.CreateCompatibleDC.argtypes = [wt.HDC]
    gdi.CreateCompatibleDC.restype = wt.HDC
    gdi.GetDIBits.argtypes = [
        wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ct.c_void_p, ct.POINTER(_Info), wt.UINT
    ]
    gdi.DeleteDC.argtypes = [wt.HDC]
    bitmap = _Bitmap()
    if not gdi.GetObjectW(handle, ct.sizeof(bitmap), ct.byref(bitmap)):
        return None
    w, h = bitmap.width, bitmap.height
    if not (0 < w <= _MAX_SIZE and 0 < h <= _MAX_SIZE):
        return None
    # Request top-down, uncompressed 32-bit pixels regardless of the source DIB.
    # Include room for the BITMAPINFO color table even for providers that
    # internally supply a paletted bitmap.
    raw_info = ct.create_string_buffer(ct.sizeof(_Info) + 256 * 4)
    info = _Info.from_buffer(raw_info)
    info.size, info.width, info.height = ct.sizeof(_Info), w, -h
    info.planes, info.bpp = 1, 32
    pixels = ct.create_string_buffer(w * h * 4)
    dc = gdi.CreateCompatibleDC(None)
    if not dc:
        return None
    try:
        if gdi.GetDIBits(dc, handle, 0, h, pixels, ct.byref(info), 0) != h:
            return None
    finally:
        gdi.DeleteDC(dc)
    return Image.frombytes("RGB", (w, h), pixels.raw, "raw", "BGRX")


def _thumbnail(source):
    ptr = ct.c_void_p
    factory = ptr()
    create = ct.OleDLL("shell32").SHCreateItemFromParsingName
    create.argtypes = [wt.LPCWSTR, ptr, ptr, ct.POINTER(ptr)]
    create(str(source), None, _IMAGE_FACTORY, ct.byref(factory))
    if not factory:
        return None
    methods = ct.cast(factory, ct.POINTER(ct.POINTER(ptr))).contents
    release = ct.WINFUNCTYPE(wt.ULONG, ptr)(methods[2])
    try:
        # IShellItemImageFactory::GetImage
        get_image = ct.WINFUNCTYPE(
            wt.LONG, ptr, wt.SIZE, wt.DWORD, ct.POINTER(wt.HBITMAP)
        )(methods[3])
        bitmap = wt.HBITMAP()
        hr = get_image(factory, wt.SIZE(_MAX_SIZE, _MAX_SIZE),
                       _SIIGBF_THUMBNAILONLY, ct.byref(bitmap))
        if hr < 0 or not bitmap:
            return None
        try:
            return _png_image(bitmap)
        finally:
            ct.WinDLL("gdi32").DeleteObject(bitmap)
    finally:
        release(factory)


def _worker(source: Path, dest: Path) -> bool:
    # Third-party shell extensions can block or fail. Suppress OS error dialogs
    # in this short-lived worker only.
    ct.WinDLL("kernel32").SetErrorMode(0x0001 | 0x0002 | 0x8000)
    tmp = None
    try:
        source, dest = Path(source).resolve(), Path(dest)
        if (source.suffix.casefold() not in (".sldprt", ".sldasm")
                or not source.is_file() or dest.suffix.casefold() != ".png"):
            return False
        ole = ct.WinDLL("ole32")
        hr = ole.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
        if hr < 0 and hr != -2147417850:  # RPC_E_CHANGED_MODE: COM already active
            return False
        try:
            image = _thumbnail(source)
        finally:
            if hr >= 0:
                ole.CoUninitialize()
        if image is None:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as out:
            tmp = Path(out.name)
            image.save(out, format="PNG", compress_level=2)
        os.replace(tmp, dest)
        return True
    except (OSError, ValueError, ImportError, AttributeError, ct.ArgumentError):
        return False
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def extract(source: Path, dest: Path) -> bool:
    """Write a PNG atomically. Missing providers or previews are non-fatal.

    The caller supplies a staged CAD path and a separate per-job cache path.
    This is a saved document thumbnail, not necessarily the current configuration.
    """
    if os.name != "nt":
        return False
    source, dest = Path(source), Path(dest)
    if (source.suffix.casefold() not in (".sldprt", ".sldasm")
            or not source.is_file() or dest.suffix.casefold() != ".png"):
        return False
    args = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--preview",
            str(source.resolve()), str(dest.absolute())]
    try:
        with _SLOTS:
            proc = subprocess.run(
                args, timeout=12, creationflags=subprocess.CREATE_NO_WINDOW,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        return proc.returncode == 0 and dest.is_file() and dest.stat().st_size > 0
    except (OSError, subprocess.TimeoutExpired):
        return False


if __name__ == "__main__" and os.name == "nt" and len(sys.argv) == 4 and sys.argv[1] == "--preview":
    raise SystemExit(0 if _worker(Path(sys.argv[2]), Path(sys.argv[3])) else 1)
