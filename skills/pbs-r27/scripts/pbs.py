"""Headless adapter to the same PBS R27 engine used in the desktop application."""
from collections import Counter
from pathlib import Path
import argparse
import hashlib
import shutil
import stat
import tempfile
import time
import zipfile
import json
import os
import re
import secrets
import subprocess
import sys

import machines
import ai_bridge as bridge
from ai_bridge import digest, exclusive, index, load as read, require as need, write

HOME = Path(sys.executable).resolve().parent.parent
BASE = Path(os.environ.get("SWPRINT_DATA") or Path(os.environ["LOCALAPPDATA"]) / "SWPrintStudio").resolve()
STORE = BASE / "ai-jobs"
MCP = os.environ.get("PBS_MCP_BRIDGE") == "1"
AXES = ("auto", "X", "-X", "Y", "-Y", "Z", "-Z")
FIELDS = ("selected", "qty", "infill", "support", "orientation")
DETAILS = ("summary", "parts", "holes", "roots", "risks", "issues", "plates", "mass", "settings")
RELEASE_NOTE = "本版暂停交付上机文件，仅可导出可编辑工程或 STL。临时离线切片只供复核。"
SIDES = ("-X","+X","-Y","+Y","-Z","+Z")


def output_scope(profile):
    # Legacy indexes use "slice" to describe the local slicer's capability.
    # That capability never authorizes publishing a machine file.
    if profile.get("level")=="slice":
        return dict(profile, level="project", reason=RELEASE_NOTE)
    return profile


def device_names():
    # Dual-tool devices must identify the actual active tool.
    for name, rec in machines.MODELS.items():
        slug = name.lower().replace(" ", "-")
        for tool in rec["tools"]:
            n = tool["nozzle"]
            suffix = ""
            if len(rec["tools"]) > 1:
                sides = ("main", "aux") if name=="X2D" else ("left", "right")
                suffix = "-" + sides[n-1]
            yield slug + suffix, (name, n)


DEVICES = dict(device_names())


def device_key(value):
    slug = value.lower().strip().replace(" ", "-")
    return {"x1c":"x1-carbon", "a1mini":"a1-mini"}.get(slug,slug)


def update(a):
    # The updater owns the repository, destination and verification. Do not
    # accept a caller-provided URL, executable path, or project approval here.
    action=a.action
    need(a.confirmed==(action in ("configure","prepare")), "配置或准备更新需要用户独立同意后传入 --confirmed。")
    need((a.enabled is not None)==(action=="configure"), "仅 configure 需提供 --enabled on/off。")
    data=dict(action=action)
    if a.confirmed:
        data['confirmed']=True
    if action in ("prepare","reveal"):
        need(re.fullmatch(r"v[0-9]+(?:\.[0-9]+){2}(?:-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?",a.tag or "")
             and re.fullmatch("[0-9a-f]{64}",a.sha256 or ""), "需要更新检查返回的完整 tag 和 sha256。")
        data.update(tag=a.tag,sha256=a.sha256)
    else:
        need(a.tag is None and a.sha256 is None,"仅 prepare 或 reveal 接受 tag 和 sha256。")
    if action=="configure":
        data["enabled"]=a.enabled=="on"
    import pbs_update
    return pbs_update.request(data)


def update_notice():
    # A release check is informational. It must never invalidate an approved
    # plan, change a running engine, or prevent offline CAD work.
    try:
        import pbs_update
        info=pbs_update.request({"action":"status"})
        notice=fields(info,"status","enabled","current","tag","message","sha256","size")
        if info.get("notes"):
            notice["notes"]=[str(line)[:160] for line in info["notes"][:3]]
        return notice
    except Exception:
        return dict(status="failed",message="暂时无法读取更新状态，不影响模型处理。")


def catalog(a):
    import engine
    app = engine.Engine()
    settings = engine.base_config()
    mode = getattr(a,"strict_official",None)
    if not a.device:
        need(mode is None, "查询严格或兼容模式的可用耗材需指定机型。")
        return dict(engine="0.7", models=len(machines.MODELS), devices=list(DEVICES),
                    diameters=sorted({d for r in machines.MODELS.values() for d in r["diameters"]}),
                    strict_official_default=strict_mode(settings),
                    releaseBlocked=True, releaseReason=RELEASE_NOTE,
                    outputs=["project","stl"], mcpRoots=len(bridge.roots(BASE)))
    if mode is not None:
        need(mode=="off" or "strict_official" in settings,"当前引擎不支持严格官方参数，请升级 PBS 完整包。")
        settings["strict_official"] = mode=="on"
    strict = strict_mode(settings)
    m, n = DEVICES[a.device]
    machines.validate(m, n, a.diameter)
    result = dict(device=a.device, machine=m, nozzle=n, diameter=a.diameter, strict_official=strict,releaseBlocked=True,
                  limits=machines.limits(m,n), exclude=machines.MODELS[m]["exclude"])
    # A thin temporary job selects the tool for the same profile resolver as the GUI.
    app.p = dict(settings=dict(settings, machine=m, nozzle=n, diameter=a.diameter))
    p = output_scope(app.profile(m, True, diameter=a.diameter))
    result.update(level=p["level"], reason=p.get("reason",""), default=p.get("material"))
    if p["level"]!="geometry":
        if strict:
            import safety
            import trustcheck
            trust = safety.audit(app)[1]
            if not trust["project"]:
                result.update(level="geometry", reason=safety.restriction(trust))
                return result
        result["options"] = []
        for row in app.material_catalog(m,n,a.diameter):
            if strict and row["id"]:
                try:
                    trustcheck.check_strict_stock(m,n,app.pref.get("studio"),row["id"])
                except ValueError:
                    continue
            result["options"].append(row["name"])
    return result


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def arguments(argv=None):
    argv=list(sys.argv[1:] if argv is None else argv)
    top = Parser(description="PBS R27 | local AI bridge", allow_abbrev=False)
    cmds = top.add_subparsers(dest="command", required=True)
    cmds.add_parser("doctor")
    u=cmds.add_parser("update",allow_abbrev=False)
    u.add_argument("--action",choices=("check","status","configure","prepare","reveal"),default="status")
    u.add_argument("--enabled",choices=("on","off"))
    u.add_argument("--tag")
    u.add_argument("--sha256")
    u.add_argument("--confirmed",action="store_true")
    for command in ("materials","catalog"):
        m = cmds.add_parser(command, allow_abbrev=False)
        m.add_argument("--device", type=device_key, choices=DEVICES, default="h2d-right" if command=="materials" else None)
        m.add_argument("--diameter", type=float, default=.4)
        m.add_argument("--strict-official", choices=("on", "off"))
    guided=cmds.add_parser("guided",allow_abbrev=False,help="打开 PBS 可视向导，或按编号查询进度。")
    guided.add_argument("path",nargs="?")
    guided.add_argument("--sample",action="store_true")
    guided.add_argument("--id")
    g = cmds.add_parser("gui")
    g.add_argument("job")
    review = cmds.add_parser("path-review",allow_abbrev=False)
    review.add_argument("job")
    review.add_argument("--revision",required=True)
    s = cmds.add_parser("statics", allow_abbrev=False)
    s.add_argument("job")
    s.add_argument("--revision",required=True)
    s.add_argument("--row",type=int,required=True)
    s.add_argument("--copy",type=int)
    s.add_argument("--mode",choices=("preview","solve"),default="preview")
    s.add_argument("--detail",choices=("regular","dense"),default="regular")
    s.add_argument("--mesh-id")
    s.add_argument("--fixed",choices=SIDES)
    s.add_argument("--load",choices=SIDES)
    s.add_argument("--force",nargs=3,type=float)
    s.add_argument("--e",type=float)
    s.add_argument("--nu",type=float)
    q = cmds.add_parser("show", allow_abbrev=False)
    q.add_argument("job")
    q.add_argument("detail", choices=DETAILS, nargs="?", default="summary")
    q.add_argument("--row", type=int)
    q.add_argument("--find")
    q.add_argument("--filter", choices=("pending", "selected", "failed", "flagged"))
    q.add_argument("--limit", type=int, default=8)
    q.add_argument("--offset", type=int, default=0)
    r = cmds.add_parser("run", allow_abbrev=False)
    r.add_argument("path", nargs="?")
    r.add_argument("--sample", action="store_true")
    r.add_argument("--job")
    r.add_argument("--to", choices=("list", "inspect", "plan", "project", "stl"))
    r.add_argument("--revision")
    r.add_argument("--device", type=device_key, choices=DEVICES)
    r.add_argument("--diameter",type=float,choices=(.2,.4,.6,.8))
    r.add_argument("--material")
    r.add_argument("--gap", type=float)
    r.add_argument("--nest", choices=("on", "off"))
    r.add_argument("--strict-official", choices=("on", "off"),
                   help="严格官方参数。新任务默认 on，续办保留原值。关闭需用户明确授权。")
    r.add_argument("--infill", type=int)
    r.add_argument("--support", choices=("inherit", "normal", "tree", "off"))
    r.add_argument("--out")
    r.add_argument("--trust-sw", action="store_true")
    r.add_argument("--assembly", type=int)
    r.add_argument("--mass", choices=("quick", "sliced"))
    r.add_argument("--selected-only", action="store_true")
    for key in ("select", "include", "exclude"):
        r.add_argument("--"+key)
    for key in ("part", "hole", "recover", "guard"):
        r.add_argument("--"+key, action="append", default=[])
    r.add_argument("--open-studio",choices=("on","off"))
    r.add_argument("--skip-failed",action="store_true",help="仅允许跳过已识别的逐件几何分析失败。")
    cmds.add_parser("preflight",parents=[r],add_help=False,allow_abbrev=False)
    r.add_argument("--approval")
    a = top.parse_args(argv)
    if a.command=="guided":
        need(sum((a.path is not None,a.sample,a.id is not None))==1,"请选择单个本机文件、--sample 或 --id。")
    if a.command=="statics":
        inputs = (a.mesh_id,a.fixed,a.load,a.force,a.e,a.nu)
        if a.mode=="preview":
            need(all(x is None for x in inputs),"预览只选任务、行号、副本和网格。求解请指定 --mode solve。")
        else:
            need(all(x is not None for x in inputs),"求解需提供预览 meshId、固定面、载荷面、三轴力 N、弹性模量 MPa 和泊松比。")
    if a.command in ("run","preflight"):
        if getattr(a,"approval",None) is not None:
            need((len(argv)==2 and argv[1].startswith("--approval=")) or
                 (len(argv)==3 and argv[1]=="--approval"), "确认后只传 approval，修改设置需重新预检。")
            return a
        a._argv=argv
        a.to=a.to or ("project" if a.command=="preflight" else "plan")
        need(a.open_studio is None or a.to=="project","仅导出可编辑工程时可选择打开 Bambu Studio。")
        need(not a.skip_failed or a.to in ("project","stl","plan"),"仅排盘或导出时可跳过逐件分析失败。")
        need(sum(bool(x) for x in (a.path, a.job, a.sample)) == 1, "指定文件、--sample 或 --job 三选一。")
        need(a.gap is None or 10 <= a.gap <= 45, "间距 10–45 mm。")
        need(a.infill is None or 0 <= a.infill <= 100, "填充率 0–100。")
        need(not a.out or a.to in ("project", "stl"), "--out 只用于 project / stl。")
        need(not a.out or Path(a.out).is_absolute(), "--out 请用绝对路径。")
        rows = a.select or a.include or a.exclude or a.part or a.hole or a.guard or a.recover
        need(not rows or a.job, "先取得 job 和行号，再用 run --job 调整。")
        if a.assembly is not None:
            need(a.job and a.trust_sw and not rows and a.to!="list", "读取装配将重建清单。单独指定 --job、--trust-sw 和 --assembly 序号。")
        if a.recover:
            need(not (a.select or a.include or a.exclude or a.part or a.hole or a.guard), "多实体操作会改变行号，请单独执行。")
        if a.to == "list":
            need(not (a.hole or a.recover or a.trust_sw), "仅清单不转换、不修改几何。")
        if a.to in ("list", "inspect"):
            need(not a.guard and not a.mass, "逐件防炒面和重量复核需先排盘。")
    return a


# Visual handoff uses the installed desktop, not the isolated headless job.
# The CLI can open and observe it. Only a person in PBS can authorize work.
def guided_desktop():
    import win32api
    exe=HOME/"PBS R27.exe"
    message="可视向导需要同目录的 PBS R27 0.7.4 完整包。请核对 AI 的安装路径。"
    need(exe.resolve()==exe and exe.is_file() and bridge.HOME==HOME,message)
    try:
        info=win32api.GetFileVersionInfo(str(exe),"\\")
        versions=win32api.GetFileVersionInfo(str(exe),r"\VarFileInfo\Translation")
        product=win32api.GetFileVersionInfo(str(exe),r"\StringFileInfo\%04x%04x\ProductName"%versions[0])
    except Exception:
        raise ValueError(message) from None
    need(product=="PBS R27" and info["FileVersionMS"]==7 and info["FileVersionLS"]>>16==4,message)
    return exe


def guided_alive(launch):
    """A reused process ID must not keep an interrupted wizard 'running'."""
    import win32api, win32event, win32process
    try:
        process=win32api.OpenProcess(0x101000,False,launch["pid"])
    except win32api.error as exc:
        if exc.winerror==87:  # No matching process.
            return False
        raise ValueError("暂时无法核实 PBS 窗口状态，请稍后用同一编号查询。") from None
    try:
        created=win32process.GetProcessTimes(process)["CreationTime"].timestamp()
        return (abs(created-launch["time"])<30 and
                win32event.WaitForSingleObject(process,0)==win32event.WAIT_TIMEOUT)
    finally:
        process.Close()


def guided_read(file):
    need(file.resolve()==file and file.is_file() and file.stat().st_size<=256*1024,"向导记录无效，请核对编号。")
    data=read(file)
    need(isinstance(data,dict),"向导记录无效。")
    return data


def guided_status(folder,channel,refresh=True):
    request=guided_read(folder/"request.json")
    need(request.get("channel")==channel and request.get("version")==1 and request.get("id")==folder.name,
         "向导编号、来源或当前调用渠道不匹配。")
    launch=guided_read(folder/"launch.json")
    need(launch["requestSha256"]==digest(folder/"request.json"),"向导请求已改变，请回到 PBS 核对。")
    source=request["source"]
    if MCP and source.get("sample") is not True:
        need(Path(source["path"]).is_relative_to(source["root"]),"向导来源不在授权目录内。")
        bridge.check_access(BASE,dict(access=source["root"]))
    file=folder/"status.json"
    data=guided_read(file) if file.is_file() else dict(id=folder.name,status="opening",message="正在启动 PBS 可视向导。")
    state=data.get("status")
    active=("opening","waiting","running")
    need(data.get("id")==folder.name and state in (*active,"closed","failed","needs_input","done"),"向导状态无效。")
    result=dict(id=folder.name,status=state,releaseBlocked=True)
    for key in ("step","message","desktopJob"):
        if isinstance(data.get(key),str):
            result[key]=data[key][:300]
    for key in ("files","plates","selected","pieces","manual","holesEdited","cuts"):
        if type(data.get(key)) is int:
            result[key]=data[key]
    if data.get("output"):
        output=data["output"]
        need(isinstance(output,str) and Path(output).is_absolute() and not output.lower().endswith((".gcode",".gcode.3mf")),
             "向导输出路径无效，请在 PBS 中核对。")
        result["output"]=output
    if isinstance(data.get("warnings"),list) and data["warnings"]:
        result["warningCount"]=len(data["warnings"])
        result["warnings"]=[str(v)[:180] for v in data["warnings"][:6]]
    if isinstance(data.get("studioOpen"),dict):
        result["studioOpen"]=fields(data["studioOpen"],"status","message")
    if state in active and not guided_alive(launch):
        # A final write may have raced with process exit. Re-read it once.
        if refresh and file.is_file() and guided_read(file).get("status") not in active:
            return guided_status(folder,channel,False)
        result.update(status="closed",lastStatus=state,
                      message="窗口已退出，未收到完成记录。请在 PBS 最近任务中核对进度。")
    return result


def guided(a):
    root=BASE/"ai-guided"
    channel="mcp" if MCP else "cli"
    need(root.resolve()==root,"向导目录异常。")
    if a.id is not None:
        need(re.fullmatch("[0-9a-f]{12}",a.id),"向导编号无效。")
        folder=root/a.id
        need(folder.resolve()==folder and folder.is_dir(),"找不到该向导，请核对编号。")
        return guided_status(folder,channel)
    if a.sample:
        source=dict(sample=True)
    else:
        import importer
        allowed=bridge.authorized(BASE,a.path) if MCP else None
        path=bridge._local(a.path)
        need(path.is_file() and path.suffix.lower() in bridge.GEOMETRY|{".zip"},
             "向导仅接受一个模型文件或 Pack and Go ZIP，不接受目录。")
        before=path.stat()
        counts,sha=inspect_source(path,single_file=True)
        need(set(counts)&(importer.NEUTRAL|importer.SOLIDWORKS),"未找到可导入的模型文件。")
        after=path.stat()
        need((before.st_ino,before.st_size,before.st_mtime_ns)==(after.st_ino,after.st_size,after.st_mtime_ns)
             and path.resolve()==path,"模型在检查期间发生变化，请重新核实。")
        source=dict(path=str(path),sha256=sha)
        if MCP:
            need(allowed==bridge.authorized(BASE,str(path)),"授权已变更，请重新确认。")
            source["root"]=allowed
    exe=guided_desktop()
    key=secrets.token_hex(6)
    folder=root/key
    need(folder.resolve()==folder,"向导目录异常。")
    folder.mkdir(parents=True)
    file=folder/"request.json"
    write(file,dict(version=1,id=key,channel=channel,source=source))
    env=dict(os.environ,SWPRINT_DATA=str(BASE))
    env.pop("PBS_MCP_BRIDGE",None)
    now=time.time()
    checksum=digest(file)
    process=subprocess.Popen([str(exe),"--guided",key],cwd=HOME,env=env,shell=False,
                             stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    write(folder/"launch.json",dict(pid=process.pid,time=now,requestSha256=checksum))
    return dict(id=key,status="opening",releaseBlocked=True,
                message="已请求打开 PBS 可视向导，请在窗口中选择机型并确认。可用同一编号查询进度。")


def desktop(folder, idx):
    jobs = list((folder / "jobs").glob("*/job.json"))
    need(len(jobs) == 1 and jobs[0].parent.name == idx["key"], "该工作区有多个任务，无法保证自动打开正确任务。")
    exe = HOME / "PBS R27.exe"
    env=dict(os.environ, SWPRINT_DATA=str(folder))
    env.pop("PBS_MCP_BRIDGE",None)
    p = subprocess.Popen([str(exe), "--last"], cwd=HOME, env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    (folder / "gui.pid").write_text(str(p.pid), "ascii")
    return dict(job=folder.name, status="opening", note="已请求打开独立任务。请重新排盘并复核逐件防炒面设置。")


def fields(obj, *keys):
    return {k: obj[k] for k in keys if k in obj}


def parts(job):
    for i, p in enumerate(job["parts"], 1):
        g = p.get("geo") or {}
        yield dict(row=i, holes=len(g.get("holes", [])) if g else None,
                   **fields(p, "name", "state", "selected", "qty", "qty_source", "material", "reason",
                            "infill", "support", "error", "plan_error", "bodyCount", "blocked", "config"),
                   **fields(g, "size"))


def holes(job):
    for i, p in enumerate(job["parts"], 1):
        for h in (p.get("geo") or {}).get("holes", []):
            yield dict(row=i, hole=h["id"].split("-")[0], fillet=bool(h.get("fillets")),
                       **fields(h,"kind","d","w","h","depth","center","editable","suggest","delta","target","keepFillet","note"))


def strict_mode(settings):
    # Legacy jobs predate the strict policy. Never infer strictness from their age or preset.
    mode = settings.get("strict_official", False)
    need(type(mode) is bool, "任务的严格参数设置无效，请回到桌面端核对。")
    return mode


def show(a, idx, job):
    if a.detail == "summary":
        summary = idx["summary"]
        if "strict_official" not in summary:
            # A desktop handoff or an older index has only the persisted job setting.
            summary = dict(summary, strict_official=strict_mode(job["settings"]))
        if summary.get("level")=="slice":
            summary = dict(summary,level="project",scope=RELEASE_NOTE)
        return dict(summary, releaseBlocked=True)
    if a.detail == "settings":
        settings = job["settings"]
        return dict(job=a.job, settings=dict(settings,strict_official=strict_mode(settings)), profile=output_scope(idx["profile"]))
    need(1<=a.limit<=40 and a.offset>=0, "limit 为 1–40，offset 从 0 开始。")
    if a.detail=="parts":
        items = parts(job)
    elif a.detail=="holes":
        items = holes(job)
    elif a.detail=="roots":
        items = (dict(root=i, path=s) for i,s in enumerate(job["roots"], 1))
    else:
        items = idx.get(a.detail, [])
    if a.filter:
        need((a.detail,a.filter) in {("parts","pending"),("parts","selected"),("parts","failed"),("risks","flagged")}, "仅支持 parts 筛选款或 risks --filter flagged。")
    page = []
    n = 0
    for item in items:
        if a.row is not None and item.get("row") != a.row:
            continue
        if a.detail=="parts" and a.row is not None:
            import infill
            source=job["parts"][a.row-1]
            item.update(infillPurpose=source.get("infillPurpose") or "auto",
                        infillSuggestion=infill.suggest(source))
        if a.filter=="pending" and (item["selected"] or item["state"]!="review"):
            continue
        if a.filter=="failed" and not (item.get("error") or item.get("plan_error") or item.get("blocked")):
            continue
        if a.filter=="selected" and not item["selected"]:
            continue
        if a.filter=="flagged" and item["level"]=="low":
            continue
        if a.find and a.find.casefold() not in json.dumps(item, ensure_ascii=False).casefold():
            continue
        if a.offset <= n < a.offset+a.limit:
            page.append(item)
        n += 1
    return dict(job=a.job, total=n, **{a.detail:page})

def numbered(rows, key):
    need(str(key).isdigit() and 1<=int(key)<=len(rows), "编号不在本次清单内。")
    return rows[int(key)-1]


def configure(app, a, fresh):
    import layout
    job = app.p
    if a.open_studio is not None:
        app.pref["autoOpenStudio"]=a.open_studio=="on"
    opt = job["settings"].copy()
    if a.strict_official is not None:
        opt["strict_official"] = a.strict_official == "on"
    if a.device:
        opt["machine"], opt["nozzle"] = DEVICES[a.device]
    opt["diameter"] = a.diameter if a.diameter is not None else opt.get("diameter",.4)
    machines.validate(opt["machine"],opt["nozzle"],opt["diameter"])
    if a.gap is not None:
        opt["gap"] = a.gap
    if a.nest:
        opt["nest"] = a.nest == "on"
    def selected(s):
        return {numbered(job["parts"], i)["id"] for i in s.split(",")} if s else set()
    exact, add, drop = [selected(s) for s in (a.select,a.include,a.exclude)]
    need(not (exact and (add or drop)) and not (add & drop), "零件选择存在冲突。")
    updates = {}
    default_fill = None
    if fresh:
        profile = app.profile(opt["machine"],True,diameter=opt["diameter"])
        # Geometry-only placeholders carry no print parameters. Keep the same
        # original part settings as a manual device switch in the GUI.
        if profile["level"]!="geometry":
            default_fill = app.default_infill(opt) if hasattr(app,"default_infill") else profile["infill"]
    for p in job["parts"]:
        pid = p["id"]
        u = updates[pid] = fields(p,*FIELDS)
        if exact:
            u["selected"] = pid in exact
        elif pid in add or pid in drop:
            u["selected"] = pid in add
        if default_fill is not None:
            u["infill"] = default_fill
        if u["selected"]:
            if a.infill is not None:
                u["infill"] = a.infill
            if a.support:
                u["support"] = a.support
    for expr in a.part:
        n, body = expr.split(":",1)
        p = numbered(job["parts"], n)
        u = updates[p["id"]]
        need(u["selected"], "先用 --include 勾选要调整的款。")
        for pair in body.split(","):
            field, value = pair.split("=",1)
            if field in ("qty","infill"):
                u[field] = int(value)
                if field=="qty" and u[field]!=p["qty"]:
                    p["qty_source"]="用户"
            elif field == "support":
                need(value in ("inherit","off","tree","normal"), "支撑模式无效。")
                u[field] = value
            elif field == "down":
                need(value in AXES, "朝下的面应为 X / -X / Y / -Y / Z / -Z / auto。")
                u.update(orientation=value if value=="auto" else layout.opposite(value), resetposes=True)
            else:
                raise ValueError("逐件参数仅支持 qty/infill/support/down。")
    for expr in a.hole:
        n, hid, value, *keep = expr.split(":")
        p = numbered(job["parts"],n)
        u = updates[p["id"]]
        need(u["selected"] and not p.get("cut"), "请选择已选且未镂空的款。")
        found = [h for h in (p.get("geo") or {}).get("holes",[]) if h["id"].split("-")[0] == hid]
        need(len(found)==1 and found[0].get("editable"), "孔号不存在、不唯一或不可编辑。")
        h = found[0]
        k = h["id"]
        need(k not in u.get("delta",{}), "同一个孔不可重复修改。")
        if h.get("fillets") and value!="reset":
            need(keep in (["keep"],["remove"]), "圆角孔需指定 keep 或 remove。")
            u.setdefault("keepFillet",{})[k] = keep==["keep"]
        else:
            need(not keep, "此孔不需要圆角选项。")
        delta = 0
        if value.startswith("+"):
            delta = float(value)
            need(delta in (.3,.4,.5), "只支持 +0.3、+0.4 或 +0.5 毫米。")
        elif value!="reset":
            number=float(value)
            need(number>0 and number<float("inf"), "目标孔径必须为正数。")
            u.setdefault("target",{})[k] = number
        u.setdefault("delta",{})[k] = delta
    app.action("save",dict(key=job["key"],settings=opt,updates=updates))
    need(strict_mode(job["settings"]) == strict_mode(opt), "引擎未应用指定的参数模式，请核对 PBS 版本。")
    if a.material is not None:
        m = opt["machine"]
        catalog = app.material_catalog(m,opt["nozzle"],opt["diameter"])
        choices = [v["id"] for v in catalog if a.material == v["name"]]
        if a.material=="default":
            choices=[""]
        need(choices, "此组合没有此耗材，请先按机型、工具和直径查询 catalog。")
        app.action("stock",dict(key=job["key"],materialId=choices[0]))
    if MCP:
        dest = BASE/"ai-exports"
        need(dest.resolve()==dest, "AI 导出目录异常。")
        app.pref["out"]=str(dest)
    if a.out:
        path = Path(a.out)
        if MCP:
            bridge.authorized(BASE,a.out,output=True)
            path=path.resolve()
        need(not path.resolve().is_relative_to(STORE), "请在 AI 缓存之外指定导出目录。")
        app.pref["out"] = str(path)


def verify_cache(app):
    from engine import safe
    for p in app.p["parts"]:
        if p.get("geo") and not p.get("error"):
            mesh = app.mesh(p)
            need(mesh.is_file() and digest(mesh)==p.get("signature"), "分析缓存已变化，请重新导入原始文件。")
        if p.get("path"):
            safe(app.task, p["path"])


def detail_view(app, a):
    """Persist an index for follow-up questions without serializing the GUI or reading job history."""
    job = app.p
    opt = job["settings"]
    profile = output_scope(app.profile(opt["machine"]))
    selected = [p for p in job["parts"] if p["selected"]]
    device = next(k for k,v in DEVICES.items() if v==(opt["machine"], opt["nozzle"]))
    review = [p for p in job["parts"] if not p["selected"] and p["state"]=="review"]
    total = len(job["parts"])
    qty = sum(p["qty"] for p in selected)
    origins = dict(Counter(p["qty_source"] for p in selected))
    mass, risks, plates, issues = [], [], [], []
    rows = {p["id"]:i for i,p in enumerate(job["parts"],1)}
    flags = []
    summary = dict(job=app.jobs.parent.name, revision=secrets.token_hex(6), status=a.to, device=device,
                   strict_official=strict_mode(opt),releaseBlocked=True,
                   diameter=opt["diameter"],level=profile["level"],material=profile["material"],
                   rows=total, selected=len(selected), pieces=qty, pending=len(review), qtySource=origins)
    if profile.get("reason") and profile.get("reason")!=RELEASE_NOTE:
        summary["scope"]=profile["reason"]
    if job["roots"]:
        summary["assemblies"] = len(job["roots"])
    for p in job["parts"]:
        reason = p.get("error") or p.get("blocked") or p.get("plan_error")
        if reason:
            issues.append(dict(row=rows[p["id"]], selected=p["selected"], error=reason))
        if p["selected"] and Path(p.get("path") or "").suffix.lower()==".stl":
            flags.append("STL 孔位须人工复核")
        if p["selected"] and p.get("material_conflict"):
            flags.append("材料冲突")
    issues.extend(dict(note=x) for x in job.get("warnings",[]))
    idx = dict(key=job["key"], profile=profile, summary=summary, issues=issues, risks=risks, plates=plates, mass=mass)

    def stop(reason):
        summary.update(status="needs_input", reason=reason)

    def finish():
        if summary["status"]=="needs_input":
            summary["blockers"]=list(dict.fromkeys([summary["reason"]]+[
                (f"第 {v['row']} 行 " if "row" in v else "")+str(v.get("block") or v.get("error") or v.get("preset"))[:180]
                for v in issues if v.get("block") or v.get("error") or v.get("preset")]))[:8]
        if flags:
            summary["attention"] = list(dict.fromkeys(flags))
        if issues:
            summary["issues"] = len(issues)
        return idx

    if a.to=="list":
        return finish()
    if not selected:
        stop("没有勾选的打印件。查 parts 后用 --select 指定款号。" if total else "只有装配文件。查 roots，核实来源和零件引用。")
        return finish()
    hs = [h for p in selected for h in (p.get("geo") or {}).get("holes", [])]
    summary.update(holes=len(hs), suggested=sum(bool(h.get("suggest")) for h in hs),
                   edited=sum(bool(h.get("target") or h.get("delta")) for h in hs))
    missing = [rows[p["id"]] for p in selected if not p.get("path") and not p.get("error")]
    failed = [rows[p["id"]] for p in selected if p.get("error") or p.get("blocked") or not p.get("geo")]
    if failed:
        stop("选中款尚未全部分析。查 issues 或 parts。" + (" 需要可信原生 CAD 的 SW 转换。" if missing else ""))
        summary.update(failed=len(failed), firstRows=failed[:6])
        return finish()
    if a.to=="inspect":
        for p in selected:
            issues.extend(dict(row=rows[p["id"]],note=x) for x in p["geo"]["warnings"])
        return finish()
    verify_cache(app)
    app.action("plan",{})
    if not app.items or not app.plates:
        issues.extend(dict(row=rows[p["id"]],error=p.get("plan_error") or p.get("error"))
                      for p in selected if p.get("plan_error") or p.get("error"))
        stop("排盘失败，查 issues。没有导出。")
        return finish()
    need(Counter(it["part"] for t in app.items for it in t)==Counter({p["id"]:p["qty"] for p in selected}),
         "排盘件数与选择不一致，未导出。")
    if a.guard:
        choices = {}
        for expr in a.guard:
            n, keys = expr.split(":")
            pid = numbered(job["parts"], n)["id"]
            choices.setdefault(pid,[]).extend(keys.split(","))
        if hasattr(a,"expected"):
            actual=[dict(row=rows[pid],**fields(choice,"key","before","after"))
                    for pid,keys in choices.items() for choice in app.plates["risks"][pid]["proposals"]
                    if choice["key"] in keys]
            need(sorted(actual,key=packed)==a.expected["guards"],"排盘后的建议已变化，请重新核对。")
        app.action("guard",dict(key=job["key"],fields=choices))
    import layout
    for n,tray in enumerate(app.items,1):
        for t in tray:
            plates.append(dict(plate=n, row=rows[t["part"]], down=layout.opposite(t["face"]),
                               **fields(t,"copy","rotation","x","y","size","infill","support","guard")))
            # Keep only the filename and original plan hash, never the mesh payload.
            idx.setdefault("staticMeshes",[]).append(dict(
                row=rows[t["part"]], file=Path(t["path"]).name, hash=app._plan_files[t["path"]],
                **fields(t,"id","copy","face","rotation")))
    for pid,r in app.plates["risks"].items():
        risks.append(dict(row=rows[pid],**fields(r,"level","reasons","proposals","advisory","checks","selected","area","overhang")))
    issues.extend(dict(note=x) for x in app.plates["warnings"])
    summary["plates"] = len(app.items)
    summary["risk"] = dict(Counter(x["level"] for x in risks))
    if not all(r["level"]=="low" for r in risks):
        flags.append("查 risks --filter flagged")
    if app.plates.get("nested"):
        summary["nested"] = app.plates["nested"]
    if a.guard:
        summary["guarded"] = len(choices)
    app.action("safety",{})
    report = app.tool_result
    trust = report["trust"]
    # Persist the reviewed pose/settings, not a ticket or printer file. The
    # next process must match the original job, template and all mesh hashes.
    idx["pathPlan"] = dict(stamp=report["stamp"], template=app._plan_template,
                           items=app.items,files=app._plan_files,out=app.pref.get("out"),
                           faces={pid:{side:fields(f,"flat","area","stable","overhang")
                                       for side,f in faces.items()}
                                  for pid,faces in app.plates["faces"].items()},
                           risks={pid:fields(r,"level","reasons","selected","enabled","proposals")
                                  for pid,r in app.plates["risks"].items()})
    if summary["strict_official"]:
        need(trust.get("strict_official") is True,"引擎未确认严格官方参数模式，已停止。请核对 PBS 版本。")
        if not report["project"]:
            # Reflect the reviewed job's actual export limit, not just the device capability.
            scope = "严格模式下无法核验全部参数，查 issues。可导出纯几何 STL。"
            summary.update(level="geometry",scope=scope)
            idx["profile"] = dict(profile,level="geometry",reason=scope)
    summary["preset"] = trust["level"]
    summary["blocks"] = len(report["blocks"])
    if report["zones"]:
        summary["cavities"] = len(report["zones"])
        flags.append("内腔支撑需人工复核")
    if any(f.get("source")=="建议" for f in trust["changes"]+trust["fields"]):
        flags.append("耗材有兼容补值")
    issues[:0] = ([dict(block=x) for x in report["blocks"]] + [dict(preset=x) for x in trust["issues"]])
    issues.extend(dict(note=x) for x in report["notes"])
    if a.mass:
        if profile["level"]=="geometry":
            stop("当前机型缺少可信工艺，无法估重。")
            return finish()
        if a.mass=="sliced" and not report.get("preview"):
            stop("暂不具备临时离线切片条件。查 issues，或改用 --mass quick。")
            return finish()
        app.action("weigh",dict(key=job["key"],slice=a.mass=="sliced"))
        summary["grams"] = {k:v for k,v in fields(app.mass,"mode","net","support","total").items() if v is not None}
        mass.extend(dict(row=rows[r["part"]],**fields(r,"qty","plate","net")) for r in app.mass["rows"])
        issues.extend(dict(note=x) for x in app.mass["warnings"])
    if a.to in ("project","stl"):
        if (review or any(not p["selected"] and (p.get("plan_error") or p.get("blocked") or
                (p.get("error") and not (a.skip_failed and p.get("path")))) for p in job["parts"])) and not (a.selected_only or a.select):
            stop("有待定或失败款未纳入。先核对范围，确认只需已选件后加 --selected-only。")
        elif a.to=="project" and not report["project"]:
            stop("模板核验未通过。查 issues，仅允许 --to stl。")
        else:
            if MCP:
                if a.job:
                    old,_ = index(app.jobs.parent)
                    bridge.check_access(BASE,old)
                elif a.path:
                    bridge.authorized(BASE,a.path)
                if a.out:
                    bridge.authorized(BASE,a.out,output=True)
                dest=Path(app.pref["out"])
                need(dest.resolve()==dest,"导出目录已改变，请重试。")
            # Use only the engine's offline export surface. No ticket, physical checks or machine file.
            app.action("export", dict(mode="project" if a.to=="project" else "geometry"))
            result = app.result
            root = Path(result["path"])
            files = [f for s in result["stats"] for f in s["files"]]
            need(len(files)==(qty if a.to=="stl" else len(app.items)) and
                 all((root/f).is_file() and not f.endswith(".gcode.3mf") for f in files), "输出不完整。")
            summary["output"] = str(root / files[0] if len(files)==1 else root)
            summary["files"] = len(files)
            if a.to=="project":
                summary["studioOpen"]=result.get("studioOpen",dict(status="unavailable",message="当前引擎没有返回启动状态。"))
    return finish()

def run(a,folder):
    # The application resolves DATA at import time.
    os.environ["SWPRINT_DATA"] = str(folder)
    import engine
    if hasattr(a,"expected"):
        engine.DATA=folder  # Replace the isolated preflight workspace before import.
    need(engine.ROOT==HOME/"app" and engine.DATA==folder, "请使用 PBS R27 随附运行环境。")
    if a.strict_official=="on" or (not a.job and a.strict_official is None):
        need(strict_mode(engine.base_config()), "当前引擎不支持严格官方参数，请升级 PBS 完整包。")
    if not a.job:
        bridge.snapshot(BASE,folder)

    if hasattr(a,"expected"):
        need(digest(folder/"preferences.json")==a.expected["runningPreferences"],"设置已更新，请重新预检。")

    class Session(engine.Engine):
        def analyze(self, parts, force=False):
            if a.to!="list":
                super().analyze(parts,force)

    app = Session()
    if a.job:
        idx, jobfile = index(folder)
        if a.revision is not None or MCP:
            need(a.revision and a.revision == idx["summary"].get("revision"),"版本已失效。请先读取最新摘要，核对后重试。")
        if hasattr(a,"expected"):
            need(a.expected["job"]==digest(jobfile),"任务已变化，请重新预检。")
        if idx["digest"] != digest(jobfile):
            need(a.to=="list" and not any((a.select,a.include,a.exclude,a.part,a.device,a.diameter,a.material,
                 a.infill is not None,a.gap is not None,a.support,a.nest,a.strict_official)), "任务在窗口中有更改。先 run --job 编号 --to list 刷新。")
        app.action("open",dict(which=idx["key"]))
    elif a.sample:
        app.action("sample",{})
    else:
        app.action("import",dict(path=str(Path(a.path).resolve())))
    previous = strict_mode(app.p["settings"])
    if a.job and previous and a.strict_official=="off":
        need(a.revision, "关闭严格模式需用户明确授权并传入最新 --revision。")
    strict = previous if a.strict_official is None else a.strict_official=="on"
    need(not (strict and a.guard), "严格官方参数模式禁止 --guard 经验参数。保留风险提示，请移除 guard。")
    if a.assembly is not None:
        need(app.sw, "此电脑未检测到 SOLIDWORKS。")
        app.action("native",dict(root=numbered(app.p["roots"],a.assembly),trust=True))
    if a.recover:
        targets = []
        for s in a.recover:
            n, mode = s.split(":")
            targets.append((numbered(app.p["parts"],n)["id"],mode))
        for pid,mode in targets:
            app.action("recover",dict(key=app.p["key"],id=pid,mode=mode))
    configure(app,a,not a.job or a.assembly is not None)
    if hasattr(a,"expected"):
        m=app.p["settings"]["machine"]
        need(digest(app.base_template(m))==a.expected["base"] and digest(app.template(m))==a.expected["template"],
             "模板发生变化，请重新预检。")
    if a.to!="list":
        native = [p for p in app.p["parts"] if p["selected"] and not p.get("path") and not p.get("blocked")]
        if native and not a.trust_sw:
            app.analyze([p for p in app.p["parts"] if p["selected"] and p.get("path") and engine.needs_analysis(p)])
        else:
            if native:
                need(app.sw, "此电脑未检测到 SOLIDWORKS。可提供 STEP / STL。")
            app.action("analyze",dict(trust=bool(a.trust_sw)))
    skipped=[]
    if a.skip_failed:
        # Only per-row analysis errors may be waived. Never bypass missing CAD
        # consent, invalid geometry edits, placement, access or safety checks.
        for row,p in enumerate(app.p["parts"],1):
            if p["selected"] and p.get("error") and p.get("path") and not p.get("blocked"):
                p["selected"]=False
                skipped.append(row)
    info = detail_view(app,a)
    if skipped:
        info["summary"]["skippedRows"]=skipped
    if a.job:
        info["access"]=idx.get("access")
    elif a.sample:
        info["access"]="sample"
    elif MCP:
        info["access"]=a.source_root
    idx=info
    idx["baseHash"]=digest(app.base_template(app.p["settings"]["machine"]))
    app.persist()
    idx["digest"] = digest(app.task/"job.json")
    write(folder/"index.json",idx)
    write(folder/"summary.json",dict(name=app.p["name"],count=len(app.p["parts"])))
    return idx["summary"]


def statics(a, folder, idx, path):
    """Read the exact posed STL from the last reviewed plan. No replanning or saving."""
    summary = idx["summary"]
    need(a.revision==summary.get("revision"),"任务版本已变化，请查询最新摘要并重新预览。")
    need(summary.get("status") in ("plan","project","stl") and idx.get("staticMeshes"),
         "请先用当前版本完成排盘。")
    rows = [it for it in idx["staticMeshes"] if it["row"]==a.row and
            (a.copy is None or it["copy"]==a.copy)]
    need(len(rows)==1,"请查询 plates，指定已排盘的行号和唯一副本号。")
    saved = rows[0]
    job = read(path)
    part = numbered(job["parts"],a.row)
    ident = part["id"]+"_"+str(saved["copy"])
    need(saved["id"]==ident and part["selected"],"副本与任务不匹配，请重新排盘。")
    name = saved["file"]
    need(re.fullmatch(r"[a-zA-Z0-9_-]+\.stl",name),"排盘文件名无效，请重新排盘。")
    target = path.parent/"plan"/name
    need(target.resolve()==target and target.is_file(),"排盘缓存已变化，请重新排盘。")
    need(a.mode!="solve" or a.mesh_id==saved["hash"],"网格编号不符，请重新预览。")
    os.environ["SWPRINT_DATA"] = str(folder)
    import engine
    need(engine.ROOT==HOME/"app" and engine.DATA==folder,"请使用 PBS R27 随附运行环境。")
    app = engine.Engine()
    app.p, app.task = job, path.parent
    if part.get("cut"):
        verify_cache(app)
    app.items = [[dict(part=part["id"],name=part["name"],path=str(target),
                       **fields(saved,"id","copy","face","rotation"))]]
    app._plan_files = {str(target):saved["hash"]}
    opts = fields(vars(a),"mode","detail","fixed","load","force","e","nu")
    app.action("statics",dict(opts,key=job["key"],itemId=ident,meshId=a.mesh_id))
    raw = app.tool_result
    need(raw and raw.get("meshId")==saved["hash"] and digest(path)==idx["digest"],
         "排盘网格或任务已变化，请重新排盘并预览。")
    out = dict(job=a.job,revision=a.revision,row=a.row,status=a.mode,detail=a.detail,
               note="仅均匀实心线弹性静力初筛，未模拟打印填充、层间强度或实际连接，不能保证承载。",
               **fields(raw,"copy","meshId","available","dims","delta","hasCut","baselineIssue"))
    if a.mode=="solve":
        out.update(units=dict(force="N",e="MPa",stress="MPa",travel="mm"),
                   **fields(raw["result"],"nodes","reaction","stress","travel","coarse","change"))
        if "baseline" in raw:
            out["baseline"] = fields(raw["baseline"],"stress","travel","removed","change")
    return out


def path_review(a,folder,idx,path):
    """Technical review of the last plan, without operator confirmation, masks or exports."""
    summary=idx["summary"]
    need(a.revision==summary.get("revision"),"任务版本已变化，请查询最新摘要。")
    result=dict(job=a.job,revision=a.revision,status="needs_input",releaseBlocked=True,
                note="候选段数不是碰撞次数，可能含擦拭或回抽。仅筛查喷嘴中心与近两层挤出线，不能排除喷头和风罩、启停、翘曲等风险。本版禁止交付上机文件。")
    if not idx.get("pathPlan") or summary.get("status") not in ("plan","project","stl"):
        return dict(result,reason="请用当前版本完成排盘，并提供最新 revision。")
    os.environ["SWPRINT_DATA"]=str(folder)
    import engine, safety, weighing
    need(engine.ROOT==HOME/"app" and engine.DATA==folder,"请使用 PBS R27 随附运行环境。")
    try:
        need(hasattr(weighing,"technical_path_review"),"请使用支持离线路径复核的新版本重新排盘。")
        plan=idx["pathPlan"]
        app=engine.Engine()
        app.p,app.task=read(path),path.parent
        app.items=plan["items"]
        app.plates=dict(faces=plan["faces"],risks=plan["risks"],nested=summary.get("nested",0))
        app._plan_files,app._plan_template=plan["files"],plan["template"]
        app.pref["out"]=plan["out"]  # Fingerprint includes this path. No export is requested.
        need(len(app.items)==summary["plates"] and sum(map(len,app.items))==summary["pieces"],
             "排盘数量不一致，请重新排盘。")
        for tray in app.items:
            for item in tray:
                mesh=Path(item["path"])
                need(mesh.parent==app.task/"plan" and mesh.suffix==".stl" and
                     mesh.resolve()==mesh and mesh.is_file() and not item.get("maskZones"),
                     "排盘缓存已变更，请重新排盘。")
        safety.check_plan(app)
        cfg,_=safety.audit(app)
        need(safety.fingerprint(app,cfg)==plan["stamp"],"排盘或设置已改变，请重新排盘。")
        reports=weighing.technical_path_review(app)
        need(len(reports)==len(app.items) and digest(path)==idx["digest"],"任务已变化，请重新排盘。")
    except (ValueError,RuntimeError,OSError) as exc:
        return dict(result,reason=str(exc)[:280] or "离线复核未完成，请检查本机 Studio 与排盘。")
    if MCP:
        bridge.check_access(BASE,idx)
    plates=[]
    for n,p in enumerate(reports,1):
        t=p["travel"]
        plates.append(dict(plate=n,**fields(p,"layers","first_layer_gap_mm","closest_parts","warnings"),
                           travel=dict(**fields(t,"moves","unassessed","candidates","descending","retracting"),
                                       examples=t.get("examples",[])[:2])))
    result.update(status="reviewed",plates=plates,totalCandidates=sum(p["travel"]["candidates"] for p in plates))
    return result


# The ticket binds a short-lived plan, not a human identity. The calling
# assistant must obtain explicit consent before submitting it back to PBS.
VALID_SECONDS = 900


def approval_root():
    root=BASE/"ai-preflight"
    need(root.resolve()==root, "预检目录异常。")
    root.mkdir(parents=True,exist_ok=True)
    return root


def packed(data):
    return json.dumps(data,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode("utf8")


def inspect_source(path,single_file=False):
    """Hash without extracting archives, loading CAD, or following linked files."""
    import importer
    files={}
    types=Counter()
    size=0

    def add(name, length):
        nonlocal size
        ext=Path(name).suffix.lower()
        if ext in importer.TYPES:
            size+=length
            types[ext]+=1
            need(size<=importer.MAX_BYTES and types.total()<=importer.MAX_FILES,"模型过多或过大，请拆分任务。")

    if path.is_dir():
        for here,dirs,names in os.walk(path,followlinks=False):
            here=Path(here)
            dirs[:]=[n for n in dirs if not importer._reparse(here/n)]
            for name in names:
                f=here/name
                if f.suffix.lower() not in importer.TYPES or importer._reparse(f):
                    continue
                need(f.resolve().is_relative_to(path) and f.is_file(),"模型目录已变化，请重新预检。")
                add(name,f.stat().st_size)
                files[str(f.relative_to(path))]=digest(f)
    else:
        need(path.stat().st_size<=importer.MAX_BYTES,"源文件过大，请拆分任务。")
        if path.suffix.lower()==".zip":
            with zipfile.ZipFile(path) as z:
                need(len(z.infolist())<=50000,"压缩包条目过多，请移除无关文件。")
                seen=set()
                for entry in z.infolist():
                    need(not stat.S_ISLNK(entry.external_attr >> 16),"请先移除 ZIP 中的符号链接。")
                    if entry.is_dir():
                        continue
                    need(not entry.flag_bits&1,"不支持加密 ZIP，请先解密。")
                    rel=importer._relative(importer._name(entry))
                    if rel.suffix.lower() not in importer.TYPES or rel.name.startswith(("~$","._")) or "__MACOSX" in rel.parts:
                        continue
                    key=str(rel).casefold()
                    need(key not in seen,"压缩包有同名文件，请检查大小写或重复条目。")
                    seen.add(key)
                    add(rel,entry.file_size)
        else:
            add(path.name,path.stat().st_size)
        files[path.name]=digest(path)
    return types,files[path.name] if single_file else hashlib.sha256(packed(files)).hexdigest()


def review_plan(a,folder,stage):
    """Resolve preferences and requested changes using the desktop engine in a private copy."""
    import engine, safety, importer
    need(engine.ROOT==HOME/"app","请使用 PBS R27 随附运行环境。")
    engine.DATA=stage
    origin=folder or BASE
    bridge.snapshot(origin,stage)
    app=engine.Engine()
    app.task=stage/"review"
    app.task.mkdir()
    stamp=dict(preferences=digest(stage/"preferences.json"),engine={x.name:digest(x) for x in engine.ROOT.glob("*.py")},
               adapter=digest(Path(__file__)))
    stamp["runningPreferences"]=digest(folder/"preferences.json") if folder else stamp["preferences"]
    if folder:
        idx,path=index(folder)
        need(a.revision and a.revision==idx["summary"].get("revision"),"任务版本已变化，请先查询最新摘要并重新预检。")
        actual=digest(path)
        if actual!=idx["digest"]:
            need(a.to=="list" and not any((a.select,a.include,a.exclude,a.part,a.device,a.diameter,a.material,
                 a.infill is not None,a.gap is not None,a.support,a.nest,a.strict_official,a.selected_only)),
                 "窗口已修改任务。请仅用 job、revision 和 to=list 预检刷新清单，确认后再核对行号。")
        stamp.update(index=digest(folder/"index.json"),job=actual)
        app.p=read(path)
        app.p["settings"].setdefault("strict_official",False)
        for f in path.parent.glob("filament-*.json"):
            need(f.resolve()==f,"任务耗材路径异常。")
            shutil.copyfile(f,app.task/f.name)
        _,stamp["source"]=inspect_source(path.parent)
        source=dict(job=a.job,revision=a.revision,rows=len(app.p["parts"]))
    else:
        app.p=dict(key="preview",settings=engine.base_config(),parts=[])
        path=engine.ROOT/"sample.zip" if a.sample else Path(a.path)
        counts,stamp["source"]=inspect_source(path)
        need(set(counts)&(importer.NEUTRAL|importer.SOLIDWORKS),"未找到可导入的模型文件。")
        source=dict(path="PBS 内置示例" if a.sample else str(path),files=dict(counts))
    configure(app,a,not a.job or a.assembly is not None)
    opt=app.p["settings"]
    m,n=opt["machine"],opt["nozzle"]
    device=next(key for key,value in DEVICES.items() if value==(m,n))
    profile=output_scope(app.profile(m))
    stamp.update(base=digest(app.base_template(m)),template=digest(app.template(m)))
    blocked=[]
    notes=[]
    selected=[p for p in app.p["parts"] if p["selected"]]
    required_native=(any(not p.get("path") and not p.get("blocked") for p in selected) if folder else
                     not set(counts)&importer.NEUTRAL)
    if not folder and a.to!="list" and not required_native and not a.trust_sw and set(counts)&importer.SOLIDWORKS:
        notes.append("同时含中性模型和原生 CAD。如有选中款缺少对应模型会停止，确认时请一并决定是否信任 SW 转换。")
    if a.to!="list" and required_native and not a.trust_sw:
        blocked.append("需转换原生 CAD。请核实文件来源，可信时可在新预检中选择 trust_sw，或改用 STEP/STL。")
    if (a.trust_sw or (a.to!="list" and required_native)) and not app.sw:
        blocked.append("未检测到 SOLIDWORKS，请改用 STEP/STL。")
    if a.guard and strict_mode(opt):
        blocked.append("严格官方参数禁止写入防炒面建议，移除 guard 后可保留只读分析。")
    elif a.guard:
        requested=[]
        for expr in a.guard:
            row,keys=expr.split(":")
            for key in keys.split(","):
                item=next((p for risk in idx.get("risks",[]) if risk["row"]==int(row)
                           for p in risk["proposals"] if p["key"]==key),None)
                if not item:
                    blocked.append(f"第 {row} 行没有可写入的 {key} 建议，请先排盘并查看 risks。")
                else:
                    requested.append(dict(row=int(row),**fields(item,"key","before","after")))
        stamp["guards"]=sorted(requested,key=packed)
    if profile["level"]=="geometry":
        trust=dict(project=False,issues=[profile["reason"]])
        cfg={}
    else:
        cfg,trust=safety.audit(app)
    if not trust["project"]:
        profile.update(level="geometry",reason=safety.restriction(trust))
        if a.to=="project":
            blocked.append(profile["reason"])
    elif trust.get("issues"):
        notes.extend(trust["issues"][:3])
    if a.mass=="sliced" and not trust.get("preview"):
        blocked.append("此预设不支持临时切片估重。")
    studio=Path(app.pref.get("studio") or "")
    installed=studio.is_file()
    if installed:
        st=studio.stat()
        stamp["studio"]=[str(studio.resolve()),st.st_size,st.st_mtime_ns]
    auto=a.to=="project" and app.pref.get("autoOpenStudio",True) is True
    if auto and not installed:
        notes.append("未找到 Bambu Studio，若工程通过核验将保留文件和路径，无法自动打开。")
    if a.assembly is not None:
        numbered(app.p["roots"],a.assembly)
        notes.append("重新读取总装后将按装配用量重建清单，原逐件设置会重置。")
    if a.recover:
        for action in a.recover:
            row,mode=action.split(":")
            numbered(app.p["parts"],row)
            need(mode in ("split","merge"),"多实体仅支持 split 或 merge。")
        notes.append("多实体处理会改变清单和行号，数量以重新分析后的清单为准。")
    if a.to in ("plan","project","stl"):
        notes.append("排盘时再核实几何、空间、风险及数量。未通过则停止，不切换模式、不上机。")
    changes={k:v for k,v in fields(vars(a),"select","include","exclude","part","hole","guard","recover","assembly").items() if v}
    if "guards" in stamp:
        changes["guardValues"]=stamp["guards"]
    if folder and a.assembly is None:
        source.update(selected=len(selected),pieces=sum(p["qty"] for p in selected),
                      pending=sum(not p["selected"] and p["state"]=="review" for p in app.p["parts"]))
        if source["pending"] and not (a.selected_only or a.select) and a.to in ("project","stl"):
            blocked.append("有待定款，需核对范围或明确只导出已选件 selected_only。")
    fresh=not folder or a.assembly is not None
    if fresh:
        fill=a.infill if a.infill is not None else (app.default_infill(opt) if cfg else None)
        support=a.support or "inherit"
    else:
        fill=sorted({p["infill"] for p in selected})
        support=sorted({p["support"] for p in selected})
    edits=sum(bool(h.get("delta") or h.get("target")) for p in selected for h in (p.get("geo") or {}).get("holes",[]))
    plan=dict(source=source,to=a.to,device=device,settings=opt,limits=machines.limits(m,n),exclude=machines.MODELS[m]["exclude"],
              profile=profile,templateId=stamp["template"][:12],templateVerified=bool(trust["project"]),
              process=fields(cfg,"print_settings_id","wall_loops","top_shell_layers","bottom_shell_layers",
                             "brim_type","brim_width","support_threshold_angle","support_on_build_plate_only"),
              verifiedFields={v["key"]:v["after"] for v in trust.get("fields",[]) if v.get("source")!="建议"},
              compatibility=[v for v in trust.get("changes",[]) if v.get("source")=="建议"],
              infill=fill,support=support,selected_only=bool(a.selected_only or a.select),skip_failed=a.skip_failed,
              holeEdits=edits,guard="explicit" if a.guard else "report_only",trust_sw=a.trust_sw,
              swInstalled=bool(app.sw),mass=a.mass,changes=changes,open_studio=auto,studioInstalled=installed,
              out=app.pref["out"] if a.to in ("project","stl") else None)
    if not fresh:
        plan["perPart"]=dict(orientation=dict(Counter(p["orientation"] for p in selected)),
                             customPoses=sum(bool(p.get("poses")) for p in selected),
                             cuts=sum(bool(p.get("cut")) for p in selected))
    labels={"inherit":"沿用模板","normal":"普通","tree":"树状","off":"关闭","auto":"自动"}
    targets={"project":"可编辑 3MF","stl":"几何 STL","plan":"排盘","inspect":"分析","list":"列清单"}
    support_text="、".join(labels.get(v,v) for v in (support if isinstance(support,list) else [support]))
    fill_text="、".join(f"{v}%" for v in (fill if isinstance(fill,list) else [fill]) if v is not None)
    scope=(f"任务 {a.job} · 已选 {len(selected)} 款" if folder else source["path"])
    brief=[scope,f"{device} · {opt['diameter']} mm · {profile['material']} · {'严格官方' if strict_mode(opt) else '兼容模式'}",
           (f"{profile['name']} · 层高 {profile['layer']} mm · 填充 {fill_text} · 支撑 {support_text}（模板 {profile['support']}）"
            if cfg else "仅几何模式，无可用工艺模板"),
           f"间距 {opt['gap']:g} mm · " + ("允许套排" if opt["nest"] else "关闭套排") + " · " +
           ("按已选件处理" if plan["selected_only"] else "待定件阻止导出") + " · " +
           ("仅跳过逐件几何分析失败" if a.skip_failed else "失败停止"),
           ("允许 SW 转换" if a.trust_sw else "不调用 SW") + f" · 已设改孔 {edits} 处 · " +
           ("按清单写入防炒面设置" if a.guard else "防炒面只提示"),
           f"{targets[a.to]} · " + ("完成后请求 Bambu Studio 打开首盘" if auto else "不自动打开") + " · 不上机"]
    if plan["out"]:
        brief.append("输出至 "+plan["out"])
    if changes:
        brief.append("逐项操作 "+packed(changes).decode())
    return dict(plan=plan,brief=brief,notes=notes,blockers=blocked,releaseBlocked=True),stamp


def preflight(a,folder,approved=None):
    root=approval_root()
    import engine
    previous=engine.DATA
    try:
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            review,stamp=review_plan(a,folder,Path(tmp))
    finally:
        engine.DATA=previous
    signature=hashlib.sha256(packed([review,stamp])).hexdigest()
    if approved:
        need(not review["blockers"] and signature==approved["signature"],"预检后模型、任务、引擎或设置已变化，请重新预检并确认。")
        a.expected=stamp
        return
    review["update"]=update_notice()
    if review["blockers"]:
        return dict(review,status="needs_input",reason=" ".join(review["blockers"]))
    now=time.time()
    for old in root.glob("*.json"):
        try:
            if re.fullmatch("[a-f0-9]{64}",old.stem) and old.resolve()==old and old.stat().st_mtime < now-VALID_SECONDS:
                old.unlink()
        except OSError:
            pass
    data=packed(dict(argv=a._argv,mcp=MCP,nonce=secrets.token_hex(16),expires=now+VALID_SECONDS,signature=signature))
    token=hashlib.sha256(data).hexdigest()
    with (root/(token+".json")).open("xb") as f:
        f.write(data)
    return dict(review,status="needs_confirmation",approval=token,validSeconds=VALID_SECONDS,
                reason="请向用户展示来源、设置、变更和输出位置，明确同意后仅回传 approval。此编号不能代替真人同意。")


def consume(token):
    need(re.fullmatch("[0-9a-f]{64}",token),"无效的预检编号。")
    path=approval_root()/(token+".json")
    msg="预检已过期、已执行或已改变，请重新预检。"
    need(path.resolve()==path and path.is_file(),msg)
    try:
        data=path.read_bytes()
        path.unlink()  # Only one contender can remove it and proceed.
    except OSError:
        raise ValueError(msg)
    need(hashlib.sha256(data).hexdigest()==token,msg)
    record=json.loads(data)
    need(record["mcp"]==MCP and time.time()<record["expires"],msg)
    a=arguments(record["argv"])
    need(a.command in ("preflight","run") and not getattr(a,"approval",None),msg)
    a.command="run"
    return a,record


def main(a):
    approved=None
    if getattr(a,"approval",None) is not None:
        a,approved=consume(a.approval)
    if MCP and getattr(a,"out",None):
        bridge.authorized(BASE,a.out,output=True)
    if a.command=="doctor":
        import engine
        p=BASE/"preferences.json"
        studio=read(p).get("studio") if p.exists() else engine.detect()
        return dict(bridge=2, engine="0.7", releaseBlocked=True, sw=engine.cad_present(), studio=Path(studio or "").is_file(),
                    models=len(machines.MODELS), tools=len(DEVICES), outputs=["project","stl"])
    if a.command=="guided":
        return guided(a)
    if a.command=="update":
        return update(a)
    if a.command in ("materials","catalog"):
        result=catalog(a)
        if a.command=="catalog" and not a.device:
            result["update"]=update_notice()
        return result
    if a.command in ("preflight","run") and not a.job:
        if a.path:
            if MCP:
                a.source_root=bridge.authorized(BASE,a.path)
            f = Path(a.path).resolve()
            need(f.exists(), "找不到指定的模型或文件夹。")
            need(not STORE.is_relative_to(f) and not f.is_relative_to(STORE), "请单独指定源模型文件夹。")
            a.path=str(f)
        if approved:
            preflight(a,None,approved)
        elif a.command=="preflight" or MCP:
            return preflight(a,None)
        folder = STORE/secrets.token_hex(6)
        need(folder.resolve()==folder,"AI 任务路径异常。")
        folder.mkdir(parents=True)
    else:
        folder = bridge.session(BASE,a.job)
    with exclusive(folder):
        if MCP and a.job:
            idx,_=index(folder)
            bridge.check_access(BASE,idx)
        if a.job and a.command in ("preflight","run"):
            if approved:
                preflight(a,folder,approved)
            elif a.command=="preflight" or MCP:
                return preflight(a,folder)
        if a.command=="run":
            # Changing an existing stock writes a derived file before the geometry checks.
            # Restore the previous preset if a later operation fails before job persistence.
            saved = {}
            if a.job and a.material:
                _, file = index(folder)
                original = digest(file)
                saved = {p:p.read_bytes() for p in file.parent.glob("filament-*.json")}
            try:
                return run(a,folder)
            except Exception as exc:
                if saved and original==digest(file):
                    for p,b in saved.items():
                        if not p.exists() or p.read_bytes()!=b:
                            p.write_bytes(b)
                if approved:
                    reason=str(exc)[:300] or type(exc).__name__
                    return dict(status="needs_input",reason=reason,blockers=[reason],releaseBlocked=True,
                                note="已停止。请核对任务与导出目录，不要自动改设置重试。")
                raise
        idx, path = index(folder)
        if a.command=="gui":
            return desktop(folder,idx)
        if digest(path)!=idx["digest"]:
            if MCP and getattr(a,"detail",None)=="summary":
                return dict(job=a.job, status="needs_input", revision=idx["summary"]["revision"],
                            reason="窗口已修改任务。用 job、revision 和 to=list 重新预检，确认后刷新并核对行号。")
            raise ValueError("已变更。先 run --job 编号 --to list 刷新。")
        if a.command=="path-review":
            return path_review(a,folder,idx,path)
        if a.command=="statics":
            return statics(a,folder,idx,path)
        read_job = a.detail in ("parts","holes","roots","settings") or (
            a.detail=="summary" and "strict_official" not in idx["summary"])
        return show(a,idx,read(path) if read_job else {})


if __name__ == "__main__":
    try:
        result = main(arguments())
        reply = dict(ok=True, **result)
        line = json.dumps(reply,ensure_ascii=False,allow_nan=False,separators=(",",":"))
        code = 0
    except Exception as e:
        line = json.dumps(dict(ok=False,error=str(e)[:300] or type(e).__name__),ensure_ascii=False,separators=(",",":"))
        code = 2
    print(line)
    sys.exit(code)
