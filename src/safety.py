"""Bind editable exports and ephemeral offline reviews to the current layout."""
from pathlib import Path
import hashlib
import json
import secrets

import layout
import slicer


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(f):
    with Path(f).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def audit(app):
    import trustcheck
    o = app.p["settings"]
    m = o["machine"]
    cfg = slicer.read_template(app.template(m))
    import catalog_profiles
    d=o.get("diameter",.4)
    strict=o.get("strict_official",False)
    require(type(strict) is bool,"严格官方参数模式须为布尔值。")
    legacy=catalog_profiles.legacy(m,d)
    if not legacy:
        trust=catalog_profiles.audit(app.pref.get("studio"),m,o["nozzle"],d,cfg)
    else:
        trust=trustcheck.audit(cfg, m, o["nozzle"], app.pref.get("studio"),
                               stock=app.p.get("stock"), base=app.base_template(m),
                               strict_official=strict)
    trust["strict_official"]=strict
    if strict:
        blocked=[]
        if legacy and m in app.pref.get("custom",{}):
            blocked.append("严格官方参数模式不使用自定义模板，请恢复内置模板后重新排盘，或仅导出 STL。")
        if (any(it.get("guard") for tray in app.items or [] for it in tray) or
                any(r.get("enabled") or r.get("selected") for r in (app.plates or {}).get("risks",{}).values())):
            blocked.append("严格官方参数模式检测到已应用的防炒面建议，请重新排盘。")
        if any(f.get("source") in ("建议","未知") for f in trust["changes"]+trust["fields"]):
            blocked.append("严格官方参数模式不允许未核验参数或 PBS 兼容补值。")
        if blocked:
            trust.update(level="blocked",project=False,print=False,issues=blocked+trust["issues"])
    # The internal preset audit tests slicing eligibility only. Never expose
    # it to callers as permission to issue a printer file.
    trust.update(preview=trust['print'],print=False,releaseBlocked=True,releaseReason=slicer.RELEASE_BLOCK)
    return cfg,trust


def restriction(trust):
    return "模板核验未通过。" + " ".join(trust["issues"][:3])


def plan_files(app):
    paths = {it["path"] for tray in app.items for it in tray}
    return {p: digest(p) for p in paths}


def record_plan(app):
    app._plan_files = plan_files(app)
    app._plan_template = digest(app.template(app.p["settings"]["machine"]))


def check_plan(app, *, geometry_only=False):
    require(plan_files(app) == app._plan_files, "排盘网格已变化，请重新排盘。")
    if not geometry_only:
        require(digest(app.template(app.p["settings"]["machine"])) == app._plan_template,
                "模板已变化，请重新排盘并核对。")


def fingerprint(app, cfg):
    # Include the actual bytes of each posed mesh, not just its part ID.
    paths = {it["path"] for tray in app.items for it in tray}
    inputs = [app.p["key"], app.p["settings"], app.p.get("stock"), app.pref,
              cfg, app.items, {p:digest(p) for p in paths}]
    return hashlib.sha256(json.dumps(inputs, sort_keys=True, allow_nan=False).encode()).hexdigest()


def sections(path):
    """Preview the actual closed voids, centered as in the 3MF writer."""
    import trimesh
    mesh = trimesh.load_mesh(path, file_type="stl")
    if mesh.body_count < 2:
        return []
    mesh.apply_translation(-mesh.bounds.mean(axis=0))
    out = []
    for idx, (_,shell) in enumerate(slicer.cavity_zones(mesh)):
        lo, hi = shell.bounds
        mid = shell.bounds.mean(axis=0)
        # X/Z section of the whole part passing through this cavity. Never
        # infer printable bridge length from the bounding box alone.
        def trace(obj):
            sect = obj.section(plane_normal=[0,1,0], plane_origin=mid)
            if sect is None:
                return []
            return [r[:,[0,2]].round(3).tolist() for r in sect.discrete
                    if len(r) > 1 and len(r) < 10000][:96]
        out.append(dict(index=idx, size=(hi-lo).round(2).tolist(),
                        span=round(float(min((hi-lo)[:2])),2),
                        height=round(float(hi[2]-mesh.bounds[0,2]),2),
                        bounds=mesh.bounds[:,[0,2]].tolist(), outline=trace(mesh), section=trace(shell)))
    return out


def review(app):
    require(app.items and app.plates, "请重新排盘。")
    check_plan(app)
    app.progress("核对模板、耗材和实际摆放")
    cfg,trust = audit(app)
    stamp = fingerprint(app,cfg)
    blocks, notes, rows, zones = [], [], [], []
    cached = {}
    for plate,tray in enumerate(app.items,1):
        for it in tray:
            pid = it["part"]
            f = app.plates["faces"][pid][layout.opposite(it["face"])]
            if any(angle % 360 for angle in it.get("rotation",[])[:2]):
                f = layout.faces(it["path"])["-Z"]
            r = app.plates["risks"][pid]
            label = f"第 {plate} 盘 · {it['name']}"
            changes = slicer._overrides(it, app.p["settings"]["pattern"])
            guard = it.get("guard",{})
            enabled = guard.get("enable_support", changes.get("enable_support",cfg.get("enable_support"))) == "1"
            if not f["flat"] or f["area"] <= 0:
                blocks.append(label+" 仅点或线接触。请换面，或在可编辑工程里设计支撑。")
            elif not f["stable"]:
                blocks.append(label+" 重心投影落在支承边界或外侧，请调整朝向。")
            if not enabled and not cfg.get('pbs_geometry_only') and f["overhang"] >= max(80., f["area"]*.5):
                blocks.append(label+" 存在较大悬垂且支撑关闭。请换面、核对桥接或启用支撑。")
            if it["path"] not in cached:
                cached[it["path"]] = sections(it["path"])
            for z in cached[it["path"]]:
                zones.append(dict(z, key=it["id"]+":"+str(z["index"]), label=label, enabled=enabled))
            if r["level"] != "low":
                notes.extend(label+" · "+msg for msg in r["reasons"])
            fields = []
            for k,v in changes.items():
                fields.append(dict(key=k,before=str(cfg.get(k,"未设")),after=v,
                                   source="模板" if str(cfg.get(k))==v else "用户",reason="当前款的逐件设置"))
            for p in r["proposals"]:
                if p["key"] in r["selected"]:
                    fields.append(dict(p,key=p["title"]))
            rows.append(dict(id=it["id"], label=label, fields=fields, level=r["level"],
                             area=f["area"], overhang=f["overhang"], support=enabled))
    if zones:
        notes.append("存在封闭内腔。默认保留原支撑设置，需核对支撑能否取出及腔顶桥接。")
    if app.plates.get("nested"):
        notes.append("已使用空位套排。请核对小件与外圈之间的支撑和 Brim。")
    if trust["preview"] and not Path(app.pref.get("studio") or "").is_file():
        blocks.append("未配置 Bambu Studio，请指定本机切片程序。")
    require(stamp == fingerprint(app,cfg), "核查期间排盘文件已变化，请重新排盘。")
    report = dict(token=secrets.token_hex(16),stamp=stamp,trust=trust,blocks=blocks,
                  notes=list(dict.fromkeys(notes)),rows=rows,zones=zones,
                  print=False,releaseBlocked=True,releaseReason=slicer.RELEASE_BLOCK,
                  preview=bool(trust["project"] and trust["preview"] and not blocks),
                  project=bool(trust["project"]),machine=app.p["settings"]["machine"],
                  nozzle=app.p["settings"]["nozzle"],profile=app.profile(app.p["settings"]["machine"]))
    app.review = report
    return report


def validate(app, data, mode):
    require(mode in ("project","preview"),slicer.RELEASE_BLOCK)
    report = app.review
    require(report and app.items and data.get("ticket")==report["token"],"核查已失效，请重新检查。")
    cfg,trust = audit(app)
    require(fingerprint(app,cfg)==report["stamp"] and trust==report["trust"],
            "设备预设、模型或排盘已变化，请重新检查。")
    require(report["project"] and trust["project"], restriction(trust))
    if mode=="preview":
        require(report["preview"] and trust["preview"],"临时切片已拦截。" + " ".join((report["blocks"]+trust["issues"])[:3]))
        required = ["machine","material","plate","condition","risks"]
        if report["zones"]:
            required.append("cavities")
        if any(f.get("source")=="建议" for f in trust["changes"]+trust["fields"]):
            required.append("defaults")
        checks = data.get("checks")
        require(isinstance(checks,dict) and all(checks.get(k) is True for k in required),
                "请逐项核对实机、耗材、打印板和风险。")
    require(data.get("confirmed") is True,"请核对打印清单和输出范围。")
    return cfg,report


def clear(app):
    # Expire even a staged ticket inherited from an older engine.
    pending,app.pending_print=app.pending_print,None
    if pending and pending.get("temp"):
        pending["temp"].cleanup()
    app.review = None


def raw_geometry(app):
    """A clean escape hatch: standalone STLs, without any 3MF or machine settings."""
    import trimesh
    from engine import newname, result_name
    require(app.items,"请先排盘。")
    check_plan(app, geometry_only=True)
    root=Path(app.pref["out"])
    folder=root/("PBS_仅几何_"+newname())
    folder.mkdir(parents=True,exist_ok=False)
    stats=[]
    for n,tray in enumerate(app.items,1):
        files=[]
        for i,it in enumerate(tray,1):
            name=f"{n:02d}_{i:03d}_"+result_name(it["name"])+".stl"
            require(Path(name).name==name and ":" not in name,"零件标识无效")
            mesh=trimesh.load_mesh(it["path"],file_type="stl")
            require(mesh.is_volume,"零件网格异常，请重新分析。")
            mesh.export(folder/name)
            files.append(name)
        stats.append(dict(files=files,seconds=0,grams=0,sliced=False,warnings=[]))
    app.result=dict(mode="geometry",path=str(folder),stats=stats)
    app.p["lastOutput"]=str(folder)


def export(app, data):
    import storage
    require(not storage.internal(app,Path(app.pref["out"])), "请在任务工作区之外选择导出目录。")
    mode=data.get("mode","project")
    if mode not in ("geometry","project") or data.get("slice"):
        release(app,data)
    if mode=="geometry":
        clear(app)
        return raw_geometry(app)
    auto_open=data.get("autoOpenStudio",app.pref.get("autoOpenStudio",True))
    require(type(auto_open) is bool,"自动打开 Bambu Studio 选项无效。")
    # Offline tools may export bare editable projects. Masking a cavity
    # requires a current visual review. No branch publishes a printer file.
    if mode=="project" and "ticket" not in data:
        require(not data.get("masks"),"屏蔽内腔需要先核对剖面。")
        clear(app)
        report=review(app)
        data=dict(data,ticket=report["token"],confirmed=True)
    cfg,report=validate(app,data,mode)
    masks,requested = _masks(report,data)
    audit_record=dict(machine=report["machine"],nozzle=report["nozzle"],trust=report["trust"],
                      rows=report["rows"],notes=report["notes"],blocks=report["blocks"],
                      masks=requested,checks=data.get("checks",{}),stamp=report["stamp"],
                      releaseBlocked=True,releaseReason=slicer.RELEASE_BLOCK)
    app._write("project",Path(app.pref["out"]),cfg,masks,audit_record)
    clear(app)
    import studio_open
    app.result["studioOpen"]=studio_open.after_export(app,auto_open)


def _masks(report,data):
    requested=data.get("masks",[])
    require(isinstance(requested,list) and all(isinstance(x,str) for x in requested)
            and set(requested)<={z["key"] for z in report["zones"] if z["enabled"] and z["outline"] and z["section"]},
            "内腔选项无效，请重新核对。")
    masks={}
    for key in requested:
        ident,k=key.rsplit(":",1)
        masks.setdefault(ident,[]).append(int(k))
    return masks,requested


def preview(app,data):
    """Consume one review and retain only metrics after temporary cleanup."""
    import weighing
    app.tool_result=None
    cfg,report=validate(app,data,"preview")
    masks,_=_masks(report,data)
    try:
        stats=weighing.inspect_plates(app,cfg,masks)
        validate(app,data,"preview")
        app.mass=weighing.combine(app,[r["mass"] for r in stats])
        app.tool_result=dict(stats=stats,releaseBlocked=True,releaseReason=slicer.RELEASE_BLOCK)
    finally:
        clear(app)


def release(app,data):
    """Retired endpoint. No mode, profile, token or confirmation enables publishing."""
    clear(app)
    app.tool_result=None
    raise ValueError(slicer.RELEASE_BLOCK)
