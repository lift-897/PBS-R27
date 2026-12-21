"""Headless adapter to the same PBS R27 engine used in the desktop application."""
from collections import Counter
from pathlib import Path
import argparse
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


def arguments():
    top = Parser(description="PBS R27 | local AI bridge", allow_abbrev=False)
    cmds = top.add_subparsers(dest="command", required=True)
    cmds.add_parser("doctor")
    for command in ("materials","catalog"):
        m = cmds.add_parser(command, allow_abbrev=False)
        m.add_argument("--device", type=device_key, choices=DEVICES, default="h2d-right" if command=="materials" else None)
        m.add_argument("--diameter", type=float, default=.4)
        m.add_argument("--strict-official", choices=("on", "off"))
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
    r.add_argument("--to", choices=("list", "inspect", "plan", "project", "stl"), default="plan")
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
    a = top.parse_args()
    if a.command=="statics":
        inputs = (a.mesh_id,a.fixed,a.load,a.force,a.e,a.nu)
        if a.mode=="preview":
            need(all(x is None for x in inputs),"预览只选任务、行号、副本和网格。求解请指定 --mode solve。")
        else:
            need(all(x is not None for x in inputs),"求解需提供预览 meshId、固定面、载荷面、三轴力 N、弹性模量 MPa 和泊松比。")
    if a.command == "run":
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
        risks.append(dict(row=rows[pid],**fields(r,"level","reasons","proposals","selected","area","overhang")))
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
        if (review or any(not p["selected"] and (p.get("error") or p.get("plan_error")) for p in job["parts"])) and not (a.selected_only or a.select):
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
    return finish()

def run(a,folder):
    # The application resolves DATA at import time.
    os.environ["SWPRINT_DATA"] = str(folder)
    import engine
    need(engine.ROOT==HOME/"app" and engine.DATA==folder, "请使用 PBS R27 随附运行环境。")
    if a.strict_official=="on" or (not a.job and a.strict_official is None):
        need(strict_mode(engine.base_config()), "当前引擎不支持严格官方参数，请升级 PBS 完整包。")
    if not a.job:
        bridge.snapshot(BASE,folder)

    class Session(engine.Engine):
        def analyze(self, parts, force=False):
            if a.to!="list":
                super().analyze(parts,force)

    app = Session()
    if a.job:
        idx, jobfile = index(folder)
        if a.revision is not None or MCP:
            need(a.revision and a.revision == idx["summary"].get("revision"),"版本已失效。请先读取最新摘要，核对后重试。")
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
    if a.to!="list":
        native = [p for p in app.p["parts"] if p["selected"] and not p.get("path") and not p.get("blocked")]
        if native and not a.trust_sw:
            app.analyze([p for p in app.p["parts"] if p["selected"] and p.get("path") and engine.needs_analysis(p)])
        else:
            if native:
                need(app.sw, "此电脑未检测到 SOLIDWORKS。可提供 STEP / STL。")
            app.action("analyze",dict(trust=bool(a.trust_sw)))
    info = detail_view(app,a)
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


def main(a):
    if MCP and getattr(a,"out",None):
        bridge.authorized(BASE,a.out,output=True)
    if a.command=="doctor":
        import engine
        p=BASE/"preferences.json"
        studio=read(p).get("studio") if p.exists() else engine.detect()
        return dict(bridge=2, engine="0.7", releaseBlocked=True, sw=engine.cad_present(), studio=Path(studio or "").is_file(),
                    models=len(machines.MODELS), tools=len(DEVICES), outputs=["project","stl"])
    if a.command in ("materials","catalog"):
        return catalog(a)
    if a.command=="run" and not a.job:
        if a.path:
            if MCP:
                a.source_root=bridge.authorized(BASE,a.path)
            f = Path(a.path).resolve()
            need(f.exists(), "找不到指定的模型或文件夹。")
            need(not STORE.is_relative_to(f) and not f.is_relative_to(STORE), "请单独指定源模型文件夹。")
            a.path=str(f)
        folder = STORE/secrets.token_hex(6)
        need(folder.resolve()==folder,"AI 任务路径异常。")
        folder.mkdir(parents=True)
    else:
        folder = bridge.session(BASE,a.job)
    with exclusive(folder):
        if MCP and a.job:
            idx,_=index(folder)
            bridge.check_access(BASE,idx)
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
            except Exception:
                if saved and original==digest(file):
                    for p,b in saved.items():
                        if not p.exists() or p.read_bytes()!=b:
                            p.write_bytes(b)
                raise
        idx, path = index(folder)
        if a.command=="gui":
            return desktop(folder,idx)
        if digest(path)!=idx["digest"]:
            if MCP and getattr(a,"detail",None)=="summary":
                return dict(job=a.job, status="needs_input", revision=idx["summary"]["revision"],
                            reason="窗口已修改任务。只传 job、revision 和 to=list 刷新，再核对行号。")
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
