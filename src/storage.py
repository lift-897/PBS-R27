"""Manage PBS-owned desktop copies. Do not infer file ownership from a suffix alone."""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import time

JOB = re.compile(r"\d{8}-\d{6}-[a-f0-9]{6}", re.ASCII)
PART = r"(?:p[a-f0-9]{16}(?:[a-f0-9]{4})?)"
PLAN = re.compile(rf"({PART})(?:_plus|_90|_[1-9]\d*_(?:posed|edit_[0-9a-f]{{8}}))?\.stl")
PREVIEW = re.compile(rf"({PART})\.(?:png|stl)")
REGISTRY = "storage-v1.json"
MARKER = ".pbs-workspace"
FOLDER = "PBS R27 工作区"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _plain(p):
    s = p.lstat()
    require(not (getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
            and not stat.S_ISLNK(s.st_mode), "目录中存在链接或重定向，已跳过。")
    return s


def _text(p):
    s = _plain(p)
    require(stat.S_ISREG(s.st_mode) and s.st_size <= 96*1024*1024, "任务资料异常。")
    return p.read_text("utf-8-sig")


def _save(p, value):
    fd, tmp = tempfile.mkstemp(dir=p.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf8") as f:
            json.dump(value, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _read_registry(home):
    path = home / REGISTRY
    if not path.exists():
        return {"active": "", "roots": {}}
    doc = json.loads(_text(path))
    require(isinstance(doc, dict) and isinstance(doc.get("roots"), dict) and
            isinstance(doc.get("active"), str) and
            (not doc["active"] or doc["active"] in doc["roots"]), "工作区索引异常，请恢复完整索引。")
    for root, token in doc["roots"].items():
        p = Path(root)
        require(p.is_absolute() and len(p.drive)==2 and ".." not in p.parts
                and p.name==FOLDER and isinstance(token,str) and re.fullmatch("[a-f0-9]{32}", token),
                "工作区记录无效，请检查目录设置。")
    return doc


def private_roots(home):
    """Extra folders are private even while a removable disk is disconnected."""
    return [Path(k) for k in _read_registry(home)["roots"]]


def internal(app, path):
    p = Path(path).resolve()
    home = app.jobs.parent.resolve()
    return any(p.is_relative_to(x) for x in
               [home/"jobs", home/"packed", home/"packstore", *private_roots(home)])


def _overlap(a, b):
    return a.is_relative_to(b) or b.is_relative_to(a)


def check_import(app, source):
    home = app.jobs.parent.resolve()
    roots = [r/n for r in [home,*private_roots(home)] for n in ("jobs","packed","packstore")]
    require(not any(_overlap(x, source) for x in roots), "请选择独立的模型目录，不能导入 PBS 工作区。")


def _isolated(home):
    return home.parent.name == "ai-jobs" and re.fullmatch("[0-9a-f]{12}", home.name) is not None


def _valid_workspace(root, token):
    require(root.resolve()==root and stat.S_ISDIR(_plain(root).st_mode) and
            _text(root/MARKER)==token, "工作盘未连接或文件夹已被替换，请检查存储位置。")


def _branch(base,name,create=False):
    folder = base/name
    if create:
        folder.mkdir(exist_ok=True)
    if os.path.lexists(folder):
        require(stat.S_ISDIR(_plain(folder).st_mode), "任务库目录异常。")
    return folder


def _root(home):
    doc = _read_registry(home)
    active = doc["active"]
    if not active:
        return home
    try:
        _valid_workspace(Path(active),doc["roots"][active])
        return Path(active)
    except (OSError,ValueError):
        raise ValueError("所选工作盘不可用。请重新连接，或到「空间管理」切换新任务位置。") from None


def destination(app):
    return _branch(_root(app.jobs.parent.resolve()), "jobs", True)


def _roots(home, warnings=None):
    doc = _read_registry(home)
    yield home
    for k, token in doc["roots"].items():
        folder = Path(k)
        try:
            _valid_workspace(folder,token)
        except (OSError, ValueError):
            if warnings is not None:
                warnings.append("工作区暂不可用，未计入统计。"+k)
            continue
        yield folder


def _set_location(app, home, path):
    import ai_bridge
    doc = _read_registry(home)
    require(type(path) is str,"请选择文件夹。")
    if path:
        parent = ai_bridge._local(path)
        base = parent / FOLDER
        require(parent.is_dir() and parent.name!=FOLDER and not _overlap(base,home),
                "请选择专用的上级文件夹，不能使用 PBS 数据目录或重复嵌套。")
        forbidden = [Path(os.environ[v]).resolve() for v in
                     ("WINDIR","ProgramFiles","ProgramFiles(x86)","PROGRAMDATA") if v in os.environ]
        forbidden += [ai_bridge.HOME.resolve(),Path(app.pref["out"]).resolve()]
        forbidden += [Path(p).resolve() for p in ai_bridge.roots(home)]
        require(not any(_overlap(base,f) for f in forbidden),
                "工作区不能与系统、软件、输出或已授权 AI 访问的目录重叠。")
        require(not any(_overlap(base,p) and p!=base for p in private_roots(home)),
                "工作区不能嵌套。")
        if str(base) in doc["roots"]:
            _valid_workspace(base,doc["roots"][str(base)])
        else:
            require(not os.path.lexists(base), "此处已有同名工作区，不能接管。请另选文件夹。")
            token = secrets.token_hex(16)
            base.mkdir()
            with (base/MARKER).open("x",encoding="ascii") as f:
                f.write(token)
                f.flush()
                os.fsync(f.fileno())
            doc["roots"][str(base)] = token
        _branch(base,"jobs",True)
        doc["active"] = str(base)
    else:
        doc["active"] = ""
    _save(home/REGISTRY,doc)


def _object(home, key):
    ident = hashlib.sha256((str(home).casefold()+"|"+key).encode()).hexdigest()
    return "Local\\PBSR27_"+ident


@contextmanager
def _exclusive(home):
    import win32event
    handle = win32event.CreateMutex(None,False,_object(home,"storage"))
    try:
        ok = win32event.WaitForSingleObject(handle,0)
        require(ok in (0,128),"其他窗口正在管理任务，请稍后再试。")
        try:
            yield
        finally:
            win32event.ReleaseMutex(handle)
    finally:
        handle.Close()


def _pin(home,key):
    import win32event
    return win32event.CreateEvent(None,True,False,_object(home,key))


def _in_use(home,key):
    import win32event, pywintypes
    try:
        handle = win32event.OpenEvent(0x00100000,False,_object(home,key))
    except pywintypes.error as e:
        return e.winerror!=2
    handle.Close()
    return True


def _old_gui(home):
    # Versions through 0.7.0 lack task leases. Only the original library is shared.
    if home != (Path(os.environ["LOCALAPPDATA"])/"SWPrintStudio").resolve():
        return False
    import win32api, win32process, pywintypes
    for pid in win32process.EnumProcesses():
        if not pid:
            continue
        try:
            proc=win32api.OpenProcess(0x0410,False,pid)
            try:
                exe=win32process.GetModuleFileNameEx(proc,0)
            finally:
                proc.Close()
        except pywintypes.error:
            continue
        if Path(exe).name.casefold()!="pbs r27.exe":
            continue
        try:
            v=win32api.GetFileVersionInfo(exe,"\\")
            if (v["FileVersionMS"],v["FileVersionLS"]) < (7,65536):
                return True
        except (OSError,KeyError,pywintypes.error):
            return True
    return False


def _locations(home,warnings=None):
    found={}
    for root in _roots(home,warnings):
        for branch in ("jobs","packed"):
            try:
                folder=_branch(root,branch)
                if not folder.exists():
                    continue
                for task in folder.iterdir():
                    if not JOB.fullmatch(task.name):
                        continue
                    if task.name in found:
                        if warnings is not None:
                            warnings.append("发现重复任务编号，已避免操作。"+task.name)
                        found[task.name]=None
                    else:
                        found[task.name]=task
            except (OSError,ValueError):
                if warnings is not None:
                    warnings.append("无法读取任务目录。"+str(root/branch))
    return {k:p for k,p in found.items() if p is not None}


def _job(task):
    require(stat.S_ISDIR(_plain(task).st_mode),"任务路径异常。")
    data=json.loads(_text(task/"job.json"))
    require(isinstance(data,dict) and data.get("key")==task.name and
            isinstance(data.get("name"),str) and isinstance(data.get("parts"),list),
            "缺少有效的任务记录。")
    return data


def history(app):
    home=app.jobs.parent.resolve()
    try:
        tasks=_locations(home)
    except (OSError,ValueError):
        return []
    candidates=[]
    for task in tasks.values():
        try:
            _plain(task)
            candidates.append((_plain(task/"job.json").st_mtime,task))
        except (OSError,ValueError):
            continue
    rows=[]
    for stamp,task in sorted(candidates,reverse=True):
        try:
            data=_job(task)
            rows.append(dict(key=task.name,name=data["name"],count=len(data["parts"]),
                             packed=task.parent.name=="packed",
                             time=time.strftime("%m-%d %H:%M",time.localtime(stamp))))
            if len(rows)==15:
                break
        except (OSError,ValueError):
            continue
    return rows


def _gc(root):
    import packstore
    try:
        return packstore.gc(root)
    except (OSError,ValueError):
        # A successful restore is still usable if reclaiming a different blob fails.
        return None


def _restore(task,progress):
    import packstore
    root=task.parent.parent
    target=_branch(root,"jobs",True)/task.name
    require(not os.path.lexists(target),"目标任务已存在，请检查原工作区。")
    amount=packstore.restore(root,task,progress)
    task.rename(target)
    return target,amount


@contextmanager
def visit(app,key):
    """Keep the previous lease until the new task replaces it, including on errors."""
    home=app.jobs.parent.resolve()
    require(isinstance(key,str) and JOB.fullmatch(key),"任务编号无效。")
    with _exclusive(home):
        task=_locations(home).get(key)
        require(task,"任务不存在、编号冲突或工作盘未连接。")
        _job(task)
        if task.parent.name=="packed":
            require(not _in_use(home,key) and not (task.parent.parent==home and _old_gui(home)),
                    "请先保存并关闭正在使用此任务的窗口及旧版 PBS。")
            task,_=_restore(task,app.progress)
            _gc(task.parent.parent)
        lease=_pin(home,key)
    try:
        yield task
    finally:
        if app.task==task:
            app._lease=lease


def _inventory(root,job=None):
    """Return physical file lengths (not cluster sizes), model bytes and safe candidates."""
    size=inputs=0
    candidates=[]
    ids=set()
    if job:
        for p in job["parts"]:
            require(isinstance(p,dict) and isinstance(p.get("id"),str),"任务零件记录异常。")
            ids.add(p["id"])
            if p.get("path"):
                source=Path(p["path"])
                require(source.is_absolute() and ".." not in source.parts,"任务中包含异常路径。")
                first=source.relative_to(root.parent.parent/"jobs"/root.name).parts[0].lower()
                require(first not in ("plan","preview"),"任务正引用临时文件，已跳过。")
    todo=[(root,"")]
    while todo:
        folder,group=todo.pop()
        with os.scandir(folder) as entries:
            for item in entries:
                info=item.stat(follow_symlinks=False)
                require(not (getattr(info,"st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
                        and not stat.S_ISLNK(info.st_mode),"存在链接，已跳过。")
                if stat.S_ISDIR(info.st_mode):
                    todo.append((Path(item.path),group or item.name))
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                size+=info.st_size
                if group=="input" and item.name.lower().endswith((".sldprt",".sldasm",".step",".stp",".stl")):
                    inputs+=info.st_size
                if not job or group not in ("plan","preview") or folder!=root/group:
                    continue
                found=(PLAN if group=="plan" else PREVIEW).fullmatch(item.name)
                if found and found[1] in ids:
                    # On Windows DirEntry.stat() omits the link count.
                    file=Path(item.path)
                    full=_plain(file)
                    if full.st_nlink==1:
                        candidates.append((file,full.st_size,full.st_mtime_ns))
    return size,inputs,candidates


def _clean(task,job):
    total=0
    for f,size,mtime in _inventory(task,job)[2]:
        require(f.parent.parent==task and f.resolve()==f,"缓存位置已变化，请重新扫描。")
        s=_plain(f)
        require(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and
                (s.st_size,s.st_mtime_ns)==(size,mtime),"缓存发生变化，请重新扫描。")
        f.unlink()
        total+=size
    return total


def _receipt(n):
    if n>=1024**3:
        return f"{n/1024**3:.2f} GiB"
    return f"{n/1024**2:.2f} MiB" if n>=1024**2 else f"{n/1024:.1f} KiB"


def overview(app):
    import packstore
    home=app.jobs.parent.resolve()
    doc=_read_registry(home)
    warnings=[]
    active=Path(doc["active"] or home)
    try:
        free=shutil.disk_usage(_root(home)).free
    except (OSError,ValueError):
        free=None
    result=dict(root=str(active),custom=active!=home,free=free,total=0,shared=0,cleanable=0,
                rows=[],warnings=warnings,message="",estimate=None,disabled=_isolated(home))
    if result["disabled"]:
        warnings.append("请在 PBS 桌面主窗口管理历史任务。")
        return result
    old=_old_gui(home)
    if old:
        warnings.append("检测到旧版 PBS 正在运行。默认库可扫描，清理或归档前请先保存并关闭旧版窗口。")
    for root in _roots(home):
        try:
            folder=_branch(root,"packstore")
            if folder.is_dir():
                result["shared"]+=_inventory(folder)[0]
        except (OSError,ValueError):
            warnings.append("共享库未能完整统计。"+str(root))
    result["total"]=result["shared"]
    tasks=_locations(home,warnings)
    for i,(key,task) in enumerate(tasks.items(),1):
        app.progress(f"检查任务占用  {i} / {len(tasks)}")
        root=task.parent.parent
        packed=task.parent.name=="packed"
        busy=bool(_in_use(home,key) or (app.p and app.p.get("key")==key))
        row=dict(key=key,name="未完成的导入",time=key[:8],size=0,inputs=0,cleanable=0,packed=packed,
                 busy=busy,root=str(root),legacy=root==home and old,reason="",missing=False)
        try:
            stamp=_plain(task).st_mtime
            if not os.path.lexists(task/"job.json"):
                row.update(missing=True,reason="没有任务记录，请保留并检查。")
                job=None
            else:
                job=_job(task)
                stamp=_plain(task/"job.json").st_mtime
                row.update(name=job["name"])
            row["time"]=time.strftime("%Y-%m-%d %H:%M",time.localtime(stamp))
            size,inputs,candidates=_inventory(task,job)
            row.update(size=size,inputs=inputs,cleanable=sum(s for _,s,_ in candidates))
            if packed:
                summary=packstore.summary(task)
                if summary:
                    row["inputs"]+=summary["size"]
            if not busy and not row["legacy"]:
                result["cleanable"]+=row["cleanable"]
        except (OSError,ValueError,KeyError,TypeError,IndexError):
            row.update(missing=True,reason="任务记录不完整、路径异常或正在变动，已跳过。",cleanable=0)
        result["rows"].append(row)
        result["total"]+=row["size"]
    return result


def _selected(app,home,keys,mode):
    require(isinstance(keys,list) and keys and len(keys)<=5000 and
            all(isinstance(k,str) and JOB.fullmatch(k) for k in keys) and len(set(keys))==len(keys),
            "请选择有效任务。")
    found=_locations(home)
    groups={}
    old=_old_gui(home)
    for key in keys:
        task=found.get(key)
        require(task is not None and not _in_use(home,key) and
                not (app.p and app.p.get("key")==key),"任务已打开或不在原工作区，请刷新。")
        root=task.parent.parent
        require(mode=="estimate" or not old or root!=home,"请先保存并关闭旧版 PBS 窗口。")
        require(mode=="clean" or (task.parent.name=="packed")== (mode=="unpack"),"归档状态已变化，请重新选择。")
        job=_job(task)
        if mode!="clean":
            _inventory(task,job)
        groups.setdefault(root,[]).append(task)
    return groups


def action(app,d):
    import packstore
    home=app.jobs.parent.resolve()
    mode=d.get("mode")
    require(mode in ("scan","location","estimate","clean","pack","unpack"),"请选择空间管理操作。")
    require(not _isolated(home) or mode=="scan","请在 PBS 主窗口管理空间。")
    require(mode in ("scan","estimate") or d.get("confirmed") is True,"请先核对要操作的范围。")
    keys=d.get("keys")
    message=""
    estimate=None
    pending=app._pack_plan
    app._pack_plan=None
    with _exclusive(home):
        if mode=="location":
            _set_location(app,home,d.get("path"))
            message="新桌面任务将使用所选位置，已有任务和导出位置保持不变。"
        elif mode not in ("scan","location"):
            groups=_selected(app,home,keys,mode)
            if mode=="estimate":
                plans={root:packstore.scan(root,tasks,app.progress) for root,tasks in groups.items()}
                token=secrets.token_hex(16)
                estimate=dict(keys=list(keys),token=token,bytes=sum(x["saving"] for x in plans.values()),
                              files=sum(x["count"] for x in plans.values()),
                              affected=[k for x in plans.values() for k,info in x['jobs'].items() if info['files']])
                app._pack_plan=(token,list(keys),plans)
            elif mode=="clean":
                size=0
                for tasks in groups.values():
                    for task in tasks:
                        size+=_clean(task,_job(task))
                message=f"已清理 {len(keys)} 个任务的可再生缓存，释放 {_receipt(size)}。"
            elif mode=="pack":
                require(pending and d.get("token")==pending[0] and keys==pending[1] and
                        set(groups)==set(pending[2]) and sum(x["saving"] for x in pending[2].values())>0,
                        "去重预览已失效，请重新扫描。")
                total=done=0
                for root,tasks in groups.items():
                    plan=pending[2][root]
                    for task in tasks:
                        require(task.name in plan["jobs"],"任务位置已变更，请重新扫描。")
                        if not plan["jobs"][task.name]["files"]:
                            continue
                        target=_branch(root,"packed",True)/task.name
                        require(not os.path.lexists(target),"该归档已存在。")
                        task.rename(target)
                        try:
                            total+=packstore.pack(root,target,plan,app.progress)
                            done+=1
                        except Exception:
                            if not os.path.lexists(target/packstore.MANIFEST) and not os.path.lexists(task):
                                target.rename(task)
                                _gc(root)
                            raise
                message=f"已归档 {done} 个任务，重复模型减少 {_receipt(total)}。打开时自动恢复独立副本。"
            else:
                pending_gc=False
                for root,tasks in groups.items():
                    for task in tasks:
                        _restore(task,app.progress)
                    if _gc(root) is None:
                        pending_gc=True
                message=f"已恢复 {len(keys)} 个任务的独立副本。"
                if pending_gc:
                    message+="共享库暂未回收，请核对其他归档任务。"
        app.storage=overview(app)
        app.storage.update(message=message,estimate=estimate)
