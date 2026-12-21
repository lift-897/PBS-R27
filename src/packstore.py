"""Recoverable, content-addressed storage for inactive PBS input copies.

All operations on a given base must be serialized by the desktop manager.
Only jobs/<key>/input and packed/<key>/input model files are eligible. The
working copy is moved to packed/ by the manager before pack() and is not
opened until restore() succeeds. Never read a path out of job.json here.

A durable manifest precedes any removal. At any point the verified bytes for
each row exist in the input tree, the object store, or both. Restores publish
independent files and can be retried after a partial write.
"""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile


MANIFEST = "pbs-packed-input.json"
STORE = "packstore"
_MAGIC = b"PBS R27 private model store v1\n"
_MODEL = {".sldasm", ".sldprt", ".stl", ".stp", ".step"}
_KEY = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{6}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_SUFFIX = ".pbsblob"
_REF = ".pbsref"
_MAX_MANIFEST = 32 * 1024**2
_reserved = getattr(os.path, "isreserved", lambda _: False)


def _require(ok, message="归档记录无效，请保留原目录并检查。"):
    if not ok:
        raise ValueError(message)


def _check(path, *, folder=False, optional=False):
    """Never follow links, junctions, reparse files or shared writable names."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        if optional:
            return None
        raise ValueError("归档所需的目录或文件缺失，请检查存储位置。") from None
    _require(not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
             and (stat.S_ISDIR(info.st_mode) if folder else
                  stat.S_ISREG(info.st_mode) and info.st_nlink == 1),
             "发现链接、共享文件或异常目录，已停止整理。")
    return info


def _base(base):
    base = Path(base).absolute()
    _check(base, folder=True)
    _require(base.resolve(strict=True) == base, "归档根目录发生变化，请重新扫描。")
    return base


def _task(base, task):
    task = Path(task).absolute()
    _require(task.parent.parent == base and task.parent.name in ("jobs", "packed")
             and _KEY.fullmatch(task.name), "不是可归档的 PBS 历史任务。")
    _check(task.parent, folder=True)
    _check(task, folder=True)
    _check(task / "job.json")
    return task


def _parts(name):
    parts = name.split("/")
    _require(not re.search(r'[:*?"<>|\\\x00-\x1f]', name)
             and all(s and s.rstrip(" .") == s and not _reserved(s) for s in parts)
             and Path(parts[-1]).suffix.lower() in _MODEL, "归档模型路径无效。")
    return parts


def _input(task, name):
    parts = _parts(name)
    dest = task / "input"
    _check(dest, folder=True)
    for part in parts[:-1]:
        dest = dest / part
        _check(dest, folder=True)
    return dest / parts[-1]


def _atomic(path, write):
    """Publish a new file in the same directory. Windows rename refuses overwrite."""
    file = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".pbs-", delete=False)
    tmp = Path(file.name)
    try:
        with file as f:
            write(f)
            f.flush()
            os.fsync(f.fileno())
        _require(_check(path, optional=True) is None, "目标文件已存在，请重新检查。")
        tmp.rename(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _room(base, needed):
    available = shutil.disk_usage(base).free
    _require(available >= needed,
             f"工作盘可用空间不足。此任务还需写入约 {needed / 1024**2:.1f} MiB，"
             f"当前可用 {available / 1024**2:.1f} MiB。")


def _library(base, create=False):
    library = base / STORE
    if _check(library, folder=True, optional=True) is None:
        if not create:
            return None
        library.mkdir()
    marker = library / "version"
    if create and not any(library.iterdir()):
        _atomic(marker, lambda f: f.write(_MAGIC))
    _require(_check(marker).st_size == len(_MAGIC) and marker.read_bytes() == _MAGIC,
             "模型库版本或目录不匹配，已停止整理。")
    return library


def _signature(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def _guard_dirs(*folders):
    """Catch moved workspaces or replaced parents during long I/O operations."""
    def identities():
        return tuple(_signature(_check(folder, folder=True))[:2] for folder in folders)
    expected = identities()

    def recheck():
        _require(identities() == expected, "工作区或任务目录发生变化，已停止整理。")
    return recheck


def _hash(path, before):
    with path.open("rb") as f:
        token = hashlib.file_digest(f, "sha256").hexdigest()
    _require(_signature(_check(path)) == _signature(before), "文件在核对时发生变化，请重新扫描。")
    return token


def _verify(path, size, digest):
    info = _check(path)
    _require(info.st_size == size and _hash(path, info) == digest,
             "模型内容已变化或归档校验失败，文件不会被覆盖。")
    return info


def _copy(source, dest, size, digest):
    def copy(f):
        check = hashlib.sha256()
        with source.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                f.write(chunk)
                check.update(chunk)
        _require(f.tell() == size and check.hexdigest() == digest, "复制期间文件发生变化，请重试。")
    _atomic(dest, copy)
    _verify(dest, size, digest)


def _validate_rows(rows):
    _require(isinstance(rows, list) and 1 <= len(rows) <= 16000)
    seen = set()
    for row in rows:
        _require(isinstance(row, (list, tuple)) and len(row) == 4)
        name, size, digest, mtime = row
        _require(isinstance(name, str) and name.casefold() not in seen
                 and type(size) is int and 0 < size <= 4 * 1024**3
                 and isinstance(digest, str) and _DIGEST.fullmatch(digest)
                 and type(mtime) is int and 0 <= mtime < 2**63)
        _parts(name)
        seen.add(name.casefold())
    _require(sum(row[1] for row in rows) <= 4 * 1024**3)


def _rows(task):
    file = task / MANIFEST
    ref = task.parent.parent / STORE / (task.name + _REF)
    info = _check(file, optional=True)
    exists = _check(ref.parent, folder=True, optional=True) and _check(ref, optional=True)
    if info is None:
        _require(not exists, "归档清单缺失，请保留共享模型库并检查任务。")
        return []
    _require(0 < info.st_size <= _MAX_MANIFEST)
    raw = file.read_bytes()
    if exists:
        _require(exists.st_size == 64 and ref.read_bytes() == hashlib.sha256(raw).hexdigest().encode(),
                 "任务的归档清单与模型库不匹配。")
    doc = json.loads(raw)
    _require(isinstance(doc, dict) and doc.get("version") == 1 and doc.get("key") == task.name)
    _validate_rows(doc.get("rows"))
    return doc["rows"]


def summary(task):
    """Read only the archive index, never hash large geometry for the history list."""
    try:
        task = Path(task).absolute()
        rows = _rows(_task(_base(task.parent.parent), task))
        if rows:
            return dict(files=len(rows), size=sum(r[1] for r in rows))
        return None
    except (OSError, RecursionError, ValueError) as exc:
        raise ValueError("无法读取任务的归档记录，请保留任务和模型库。") from exc


def _models(task):
    root = task / "input"
    if _check(root, folder=True, optional=True) is None:
        return
    folders = [root]
    while folders:
        parent = folders.pop()
        _check(parent, folder=True)
        with os.scandir(parent) as entries:
            for entry in entries:
                path = Path(entry.path)
                if entry.is_dir(follow_symlinks=False):
                    _check(path, folder=True)
                    folders.append(path)
                elif path.suffix.lower() in _MODEL:
                    info = _check(path)
                    if info.st_size and not path.name.startswith(("~$", "._")):
                        yield path, info


def _objects(library):
    if library:
        for file in library.iterdir():
            if file.suffix == _SUFFIX and _DIGEST.fullmatch(file.stem):
                yield file, _check(file)


def _candidate(item):
    task, path, info = item
    name = path.relative_to(task / "input").as_posix()
    _input(task, name)
    _require(_signature(_check(path)) == _signature(info), "比对期间文件发生变化，请重新扫描。")
    return task.name, (name, info.st_size, _hash(path, info), info.st_mtime_ns)


def scan(base, tasks, progress=None):
    """Size prefilter, then hash candidates. Keep _rows server-side for pack()."""
    base = _base(base)
    library = _library(base)
    existing = {p.stem: s.st_size for p, s in _objects(library)}
    sizes = Counter(existing.values())
    jobs = {}
    items = []
    for folder in tasks:
        task = _task(base, folder)
        _require(task.name not in jobs and not _rows(task), "任务已归档或重复，请刷新。")
        jobs[task.name] = dict(files=0, size=0, saving=0, _rows=[])
        for path, info in _models(task):
            sizes[info.st_size] += 1
            items.append((task, path, info))
    matches = defaultdict(list)
    candidates = [item for item in items if sizes[item[2].st_size] > 1]
    # Small batches cap outstanding work. The GUI receives progress only from
    # the caller's thread, even while the workers stream large model files.
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="PBS-model") as readers:
        for start in range(0, len(candidates), 64):
            if progress:
                progress(f"比对模型内容  {start} / {len(candidates)}")
            for key, row in readers.map(_candidate, candidates[start:start+64]):
                matches[row[2]].append((key, row))
    if progress and candidates:
        progress(f"比对模型内容  {len(candidates)} / {len(candidates)}")
    count = saving = 0
    for digest, entries in matches.items():
        known = digest in existing
        if not known and len(entries) < 2:
            continue
        size = entries[0][1][1]
        if known:
            _verify(library / (digest + _SUFFIX), size, digest)
        for i, (key, row) in enumerate(entries):
            item = jobs[key]
            item["_rows"].append(row)
            item["files"] += 1
            item["size"] += row[1]
            if known or i > 0:
                count += 1
                saving += row[1]
                item["saving"] += row[1]
    return dict(saving=saving, count=count, jobs=jobs, _base=str(base))


def pack(base, task, plan, progress=None):
    """Archive one selected task. The caller holds the store lock for the batch."""
    base = _base(base)
    task = _task(base, task)
    _require(task.parent.name == "packed" and plan.get("_base") == str(base)
             and task.name in plan["jobs"] and not _rows(task), "归档计划已失效，请重新扫描。")
    rows = plan["jobs"][task.name]["_rows"]
    if not rows:
        return 0
    _validate_rows(rows)
    library = _library(base, create=True)
    recheck = _guard_dirs(base, task.parent, task, task / "input", library)
    data = json.dumps(dict(version=1, key=task.name, rows=rows),
                      ensure_ascii=False, separators=(",", ":")).encode()
    _require(len(data) <= _MAX_MANIFEST)
    needed = {digest: size for _, size, digest, _ in rows
              if _check(library / (digest + _SUFFIX), optional=True) is None}
    _room(base, sum(needed.values()) + len(data) + 64)
    # Copy and verify before publishing. If staging fails no input has moved;
    # unreferenced blobs are independently reclaimable by gc().
    added = 0
    checked = {}
    for i, (name, size, digest, mtime) in enumerate(rows, 1):
        if progress and (i == 1 or i % 64 == 0 or i == len(rows)):
            progress(f"核对归档模型  {i} / {len(rows)}")
        recheck()
        source = _input(task, name)
        info = _verify(source, size, digest)
        _require(info.st_mtime_ns == mtime, "文件时间已变化，请重新扫描。")
        blob = library / (digest + _SUFFIX)
        if _check(blob, optional=True):
            _verify(blob, size, digest)
        else:
            _copy(source, blob, size, digest)
            added += size
        checked[name] = (_signature(info), _signature(_check(blob)))

    recheck()
    _atomic(task / MANIFEST, lambda f: f.write(data))
    _atomic(library / (task.name + _REF), lambda f: f.write(hashlib.sha256(data).hexdigest().encode()))
    _require(len(_rows(task)) == len(rows))
    # After publication an interruption is just a partially restored archive.
    for name, size, digest, _ in rows:
        recheck()
        source = _input(task, name)
        blob = library / (digest + _SUFFIX)
        _require(checked[name] == (_signature(_check(source)), _signature(_check(blob))),
                 "文件在归档时发生变化，已停止整理。")
        source.unlink()
    return sum(r[1] for r in rows) - added


def restore(base, task, progress=None):
    """Verify before materializing, never replace an existing destination."""
    base = _base(base)
    task = _task(base, task)
    rows = _rows(task)
    if not rows:
        return 0  # Moved to packed/ just before pack(), or restore already completed.
    library = _library(base)
    _require(library is not None, "归档库缺失，请检查工作目录。")
    recheck = _guard_dirs(base, task.parent, task, task / "input", library)
    ref = library / (task.name + _REF)
    pending = []
    for i, (name, size, digest, mtime) in enumerate(rows, 1):
        if progress and (i == 1 or i % 64 == 0 or i == len(rows)):
            progress(f"校验任务模型  {i} / {len(rows)}")
        recheck()
        target = _input(task, name)
        if _check(target, optional=True):
            _verify(target, size, digest)
        else:
            _check(ref)
            _verify(library / (digest + _SUFFIX), size, digest)
            pending.append((name, size, digest, mtime))

    amount = sum(r[1] for r in pending)
    _room(base, amount)
    for i, (name, size, digest, mtime) in enumerate(pending, 1):
        if progress and (i == 1 or i % 64 == 0 or i == len(pending)):
            progress(f"恢复任务模型  {i} / {len(pending)}")
        recheck()
        target = _input(task, name)
        _copy(library / (digest + _SUFFIX), target, size, digest)
        os.utime(target, ns=(_check(target).st_atime_ns, mtime))
    recheck()
    ref.unlink(missing_ok=True)
    (task / MANIFEST).unlink()
    return amount


def gc(base):
    """Release only verified orphans, after validating *all* archive references."""
    base = _base(base)
    library = _library(base)
    if library is None:
        return 0
    recheck = _guard_dirs(base, library)
    live = set()
    known = set()
    for group in ("packed", "jobs"):
        parent = base / group
        if _check(parent, folder=True, optional=True) is None:
            continue
        for task in parent.iterdir():
            if not _KEY.fullmatch(task.name):
                _require(group == "jobs", "归档目录包含未识别的任务，已保留共享模型库。")
                continue
            _check(task, folder=True)
            if _check(task / MANIFEST, optional=True) is None:
                _require(group == "jobs", "有未完成的归档任务，请恢复后再清理共享模型库。")
                continue
            rows = _rows(_task(base, task))
            _require(rows and task.name not in known)
            known.add(task.name)
            live.update(r[2] for r in rows)
    _require(all(f.stem in known for f in library.iterdir() if f.suffix == _REF),
             "存在未核实的模型库引用，暂不清理。")
    reclaimed = 0
    for path, info in _objects(library):
        if path.stem not in live:
            _verify(path, info.st_size, path.stem)
            recheck()
            path.unlink()
            reclaimed += info.st_size
    return reclaimed
