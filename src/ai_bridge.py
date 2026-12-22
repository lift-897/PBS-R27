"""Local AI integration. No machine commands, network server or shell interpolation."""
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import ctypes
import hashlib
import json
import msvcrt
import os
import re
import secrets
import shutil
import tempfile
import time

HOME = Path(__file__).resolve().parent.parent
SKILL = HOME / "skills" / "pbs-r27"
MCP = SKILL / "scripts" / "mcp_server.py"
GEOMETRY = {".stp", ".step", ".stl", ".sldprt", ".sldasm"}
JOB_RE = re.compile(r"[0-9a-f]{12}")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(file):
    return file.read_text("utf-8-sig")


def load(file):
    return json.loads(read(file))


def write(file, data):
    tmp = file.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), "utf-8")
    os.replace(tmp, file)


def digest(file):
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


@contextmanager
def exclusive(folder):
    # Always acquire this on both sides of a handoff, including CLI & MCP.
    with (folder / "session.lock").open("a+b") as f:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise ValueError("该任务正在处理，请稍后再试。") from None
        pidfile = folder / "gui.pid"
        if pidfile.exists():
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.restype = ctypes.c_void_p
            handle = kernel.OpenProcess(0x100000, False, int(read(pidfile)))
            if handle:
                kernel.CloseHandle(ctypes.c_void_p(handle))
                raise ValueError("该任务已在独立 PBS 窗口中打开，请先保存并关闭窗口。")
            require(ctypes.get_last_error() == 87, "暂时无法确认窗口状态。")
            pidfile.unlink()
        yield


def roots(base):
    path = base / "ai-access.json"
    if not path.is_file():
        return []
    entries = load(path)
    require(type(entries) is list and all(type(p) is str for p in entries), "授权目录记录无效。")
    return entries


def _local(path):
    # Reject UNC and device paths before making a filesystem query.
    require(isinstance(path, str) and re.match(r"^[a-zA-Z]:[\\/]", path)
            and ":" not in path[2:] and not os.path.isreserved(path)
            and ".." not in Path(path).parts, "请使用本地磁盘绝对路径。")
    raw = Path(path)
    drive_type = ctypes.windll.kernel32.GetDriveTypeW
    require(drive_type(raw.anchor) in (2, 3), "仅支持本地磁盘。")
    p = raw.resolve()
    require(len(p.drive)==2 and drive_type(p.anchor) in (2, 3), "不支持网络或虚拟设备路径。")
    return p


def valid_root(base, value):
    folder = _local(value)
    require(folder.is_dir() and folder != Path(folder.anchor), "请选择专用模型目录，不能授权整盘。")
    import storage
    private = [base, HOME, *storage.private_roots(base)] + [Path(os.environ[k]) for k in
        ("WINDIR","ProgramFiles","ProgramFiles(x86)","LOCALAPPDATA","APPDATA","PROGRAMDATA") if k in os.environ]
    require(not Path.home().resolve().is_relative_to(folder) and not any(
        folder.is_relative_to(p.resolve()) or p.resolve().is_relative_to(folder) for p in private),
        "请选专用模型文件夹，不能授权用户根目录、系统、程序或任务缓存目录。")
    return folder


def authorized(base, value, *, output=False):
    p = _local(value)
    for root in roots(base):
        allowed = Path(root)
        if not p.is_relative_to(allowed):
            continue
        require(allowed == valid_root(base, root), "授权路径已变化，请重新选择。")
        if not output:
            require(p.is_dir() or (p.suffix.lower() in GEOMETRY | {".zip"} and p.is_file()),
                    "仅支持授权目录内的模型、ZIP 或模型文件夹。")
        return str(allowed)
    raise ValueError("请先在 PBS「AI 接入」授权该模型或输出目录。")


def check_access(base, idx):
    access = idx.get("access")
    if access in ("shared","sample"):
        return access
    require(isinstance(access, str) and access in roots(base), "该任务未授权或授权已撤销，请在 PBS 中重新分享。")
    require(valid_root(base, access)==Path(access), "授权路径已变化。")
    return access


def session(base, key):
    require(isinstance(key,str) and JOB_RE.fullmatch(key), "任务编号无效。")
    folder = base / "ai-jobs" / key
    file = folder / "index.json"
    require(file.resolve()==file and file.is_file(), "没有此 AI 任务。")
    return folder


def index(folder):
    idx = load(folder / "index.json")
    require(re.fullmatch("[0-9a-f-]+", idx["key"]), "任务文件不可用。")
    job = folder / "jobs" / idx["key"] / "job.json"
    require(job.resolve()==job and job.is_file(), "任务记录丢失。")
    return idx, job


def snapshot(base, folder):
    import engine
    prefs = base / "preferences.json"
    p = load(prefs) if prefs.is_file() else {}
    opts = dict(studio=p.get("studio",engine.detect()), out=p.get("out") or str(base/"exports"), custom={},
                autoOpenStudio=p.get('autoOpenStudio',True) is True)
    for model in ("H2D","H2S"):
        if model in p.get("custom",{}):
            file = base / (model+".json")
            require(file.is_file(), "桌面自定义模板缺失，请先在 PBS 中复核。")
            shutil.copyfile(file, folder / file.name)
            opts["custom"][model] = p["custom"][model]
    write(folder / "preferences.json", opts)


def access_base(app):
    # A standalone AI window uses the task folder for settings, but permissions
    # and newly shared jobs must remain at the main user's original location.
    base = app.jobs.parent.resolve()
    if base.parent.name=="ai-jobs" and JOB_RE.fullmatch(base.name) and (base/"index.json").is_file():
        return base.parent.parent
    return base


def state(app):
    base = access_base(app)
    python = HOME / "runtime" / "python.exe"
    files = [python, MCP, SKILL/"SKILL.md", SKILL/"scripts"/"pbs.py", SKILL/"scripts"/"pbs.ps1",
             HOME/"app"/"engine.py", HOME/"app"/"machines.py", HOME/"runtime"/"python313._pth"]
    ready = all(f.is_file() and f.stat().st_size>0 for f in files)
    jobs = []
    store = base / "ai-jobs"
    if store.is_dir() and base == app.jobs.parent.resolve():
        entries = []
        for file in store.glob("*/index.json"):
            if JOB_RE.fullmatch(file.parent.name) and file.resolve()==file:
                try:
                    entries.append((file.stat().st_mtime, file))
                except OSError:
                    pass
        for stamp,file in sorted(entries, reverse=True)[:15]:
            try:
                brief = file.parent / "summary.json"
                if brief.is_file():
                    info = load(brief)
                else:  # Original local bridge v0.1
                    _,job = index(file.parent)
                    data = load(job)
                    info = dict(name=data["name"],count=len(data["parts"]))
                jobs.append(dict(id=file.parent.name, name=info["name"], count=info["count"],
                                 time=time.strftime("%m-%d %H:%M",time.localtime(stamp))))
            except (ValueError, OSError, KeyError, TypeError):
                continue
    note="" if ready else "缺少本地组件，请使用完整的 PBS R27 0.7 安装包。"
    try:
        allowed=roots(base)
    except (OSError,ValueError):
        # A damaged access list must not prevent ordinary desktop use.
        allowed=[]
        ready=False
        note="目录授权记录异常，已停用目录访问。请复核数据目录中的 ai-access.json。"
    return dict(ready=ready, command=str(python), args=["-I","-B","-X","utf8",str(MCP)], skill=str(SKILL),
                roots=allowed, jobs=jobs, note=note)


def _copy_job(source, job, target):
    """Copy only project inputs and persistent geometry. Do not transfer tickets, logs or sliced output."""
    original = source.resolve()
    new_job = deepcopy(job)
    new_job.pop("lastOutput",None)
    new_job["key"] = target.name
    copied = set()

    def clone(p):
        rel = p.resolve().relative_to(original)
        require((original / rel)==p and p.is_file() and not p.is_symlink(), "任务来源包含不支持的链接。")
        dest = target / rel
        if rel not in copied:
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(p,dest)
            copied.add(rel)
        return dest

    for f in (original/"input").rglob("*"):
        if f.is_file() and f.suffix.lower() in GEOMETRY | {".csv",".sldlfp",".sldblk"}:
            clone(f)
    for p in new_job["parts"]:
        require(re.fullmatch("[A-Za-z0-9_-]+",p["id"]), "零件编号无效。")
        if p.get("path"):
            geom=Path(p["path"]).resolve()
            require(geom.suffix.lower() in (".step",".stp",".stl"), "零件来源格式异常。")
            p["path"]=str(clone(geom))
        if p.get("geo") and not p.get("error"):
            mesh=clone(original/"mesh"/(p["id"]+".stl"))
            require(digest(mesh)==p.get("signature"), "几何缓存已变化，请重新分析。")
        if p.get("cut"):
            cut=p["cut"]
            require(re.fullmatch("[a-f0-9]{24}",cut["token"]), "镂空缓存无效。")
            mesh=clone(original/"cuts"/(cut["token"]+".stl"))
            require(digest(mesh)==cut["digest"], "镂空模型已变化。")
            cut["key"]=target.name
    if new_job.get("stock"):
        m = new_job["settings"]["machine"]
        import machines
        require(m in machines.MODELS, "请重新核对机型。")
        clone(original/("filament-"+m+".json"))
    write(target/"job.json",new_job)
    return new_job


def _share(app,base):
    import engine
    store=base/"ai-jobs"
    store.mkdir(exist_ok=True)
    folder=store/secrets.token_hex(6)
    require(store.resolve()==store and not folder.exists(), "AI 数据目录异常。")
    opt=app.p["settings"]
    model=opt["machine"]
    profile=app.profile(model)
    with tempfile.TemporaryDirectory(dir=store) as tmp:
        stage=Path(tmp)
        snapshot(app.jobs.parent.resolve(),stage)
        key=engine.newname()
        source=stage/"jobs"/key
        source.mkdir(parents=True)
        job=_copy_job(app.task,app.p,source)
        for p in job["parts"]:
            if p.get("path"):
                p["path"]=str(folder/Path(p["path"]).relative_to(stage))
        write(source/"job.json",job)
        chosen=[p for p in job["parts"] if p["selected"]]
        summary=dict(job=folder.name,revision=secrets.token_hex(6),status="shared",machine=model,
                     nozzle=opt["nozzle"],diameter=opt.get("diameter",.4),material=profile["material"],
                     rows=len(job["parts"]),selected=len(chosen),pieces=sum(p["qty"] for p in chosen),
                     note="任务副本，需重新排盘并复核逐件建议。")
        brief=dict(name=job["name"],count=len(job["parts"]))
        write(stage/"summary.json",brief)
        write(stage/"index.json",dict(key=key,access="shared",profile=profile,summary=summary,
              digest=digest(source/"job.json"),baseHash=digest(app.base_template(model))))
        stage.rename(folder)
    app.tool_result=dict(id=folder.name,**brief)


def _open(app,base,ident):
    import engine
    folder=session(base,ident)
    with exclusive(folder):
        idx,file=index(folder)
        require(idx["digest"]==digest(file), "任务在独立窗口内有变动，请先刷新任务。")
        job=load(file)
        machine=job["settings"]["machine"]
        import machines
        require(machine in machines.MODELS, "机型已失效。")
        require(job["key"]==idx["key"],"任务标识不一致。")
        key=engine.newname()
        import storage
        parent=storage.destination(app)
        target=parent/key
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            stage=Path(tmp)
            data=_copy_job(file.parent,job,stage)
            data["key"]=key
            for p in data["parts"]:
                if p.get("path"):
                    p["path"]=str(target/Path(p["path"]).relative_to(stage))
                if p.get("cut"):
                    p["cut"]["key"]=key
            write(stage/"job.json",data)
            stage.rename(target)
        other=engine.Engine()
        other.action("open",dict(which=key))
        if idx.get("baseHash") and idx["baseHash"]!=digest(other.base_template(machine)):
            other.p.setdefault("warnings",[]).append("当前模板与 AI 任务不同，请重新核对耗材与工艺。")
        other.profile(machine)
        if app.p:
            app.persist()
        app.p,app.task,app._lease=other.p,other.task,other._lease
        app.reset_layout()
        app.pending_cut=None
        app.tool_result=dict(id=ident,key=key)


def action(app,op,d):
    base=access_base(app)
    if op in ("aiAllow","aiRemove"):
        import storage
        with storage._exclusive(base), exclusive(base):
            entries=roots(base)
            if op=="aiAllow":
                path=str(valid_root(base,d.get("path")))
                if path not in entries:
                    entries.append(path)
            else:
                require(d.get("path") in entries,"此目录没有授权。")
                entries.remove(d["path"])
            write(base/"ai-access.json",entries)
    elif op=="aiShare":
        require(app.p and d.get("key")==app.p["key"],"请先选择要分享的任务。")
        _share(app,base)
    elif op=="aiOpen":
        require(base==app.jobs.parent.resolve(), "请在 PBS 主窗口打开 AI 任务副本。")
        _open(app,base,d.get("id"))
    else:
        raise ValueError("不支持的 AI 操作。")
