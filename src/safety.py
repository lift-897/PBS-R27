"""PBS 0.6. Bind reviews to plate contents. No machine or network I/O."""
from pathlib import Path
import hashlib
import json
import secrets
import shutil
import tempfile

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
    if not catalog_profiles.legacy(m,d):
        return cfg,catalog_profiles.audit(app.pref.get("studio"),m,o["nozzle"],d,cfg)
    return cfg, trustcheck.audit(cfg, m, o["nozzle"], app.pref.get("studio"),
                                 stock=app.p.get("stock"), base=app.base_template(m))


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
    if trust["print"] and not Path(app.pref.get("studio") or "").is_file():
        blocks.append("未配置 Bambu Studio，请指定本机切片程序。")
    require(stamp == fingerprint(app,cfg), "核查期间排盘文件已变化，请重新排盘。")
    report = dict(token=secrets.token_hex(16),stamp=stamp,trust=trust,blocks=blocks,
                  notes=list(dict.fromkeys(notes)),rows=rows,zones=zones,
                  print=bool(trust["project"] and trust["print"] and not blocks),
                  project=bool(trust["project"]),machine=app.p["settings"]["machine"],
                  nozzle=app.p["settings"]["nozzle"],profile=app.profile(app.p["settings"]["machine"]))
    app.review = report
    return report


def validate(app, data, mode):
    report = app.review
    require(report and app.items and data.get("ticket")==report["token"],"核查已失效，请重新检查。")
    cfg,trust = audit(app)
    require(fingerprint(app,cfg)==report["stamp"] and trust==report["trust"],
            "设备预设、模型或排盘已变化，请重新检查。")
    require(report["project"] and trust["project"], restriction(trust))
    if mode=="print":
        require(report["print"] and trust["print"],"上机导出已拦截。" + " ".join((report["blocks"]+trust["issues"])[:3]))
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
    if app.pending_print:
        app.pending_print["temp"].cleanup()
        app.pending_print = None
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
    require(mode in ("geometry","project","print"),"请选择独立导出类型。")
    if mode=="geometry":
        clear(app)
        return raw_geometry(app)
    # Offline tools may write editable projects only. They cannot apply masks
    # or obtain a machine file without the complete review handshake.
    if mode=="project" and "ticket" not in data:
        require(not data.get("masks"),"屏蔽内腔需要先核对剖面。")
        clear(app)
        report=review(app)
        data=dict(data,ticket=report["token"],confirmed=True)
    cfg,report=validate(app,data,mode)
    requested=data.get("masks",[])
    require(isinstance(requested,list) and all(isinstance(x,str) for x in requested)
            and set(requested)<={z["key"] for z in report["zones"] if z["enabled"] and z["outline"] and z["section"]},
            "内腔选项无效，请重新核对。")
    masks={}
    for key in requested:
        ident,k=key.rsplit(":",1)
        masks.setdefault(ident,[]).append(int(k))
    audit_record=dict(machine=report["machine"],nozzle=report["nozzle"],trust=report["trust"],
                      rows=report["rows"],notes=report["notes"],blocks=report["blocks"],
                      masks=requested,checks=data.get("checks",{}),stamp=report["stamp"])
    if mode=="project":
        app._write(mode,Path(app.pref["out"]),cfg,masks,audit_record)
        clear(app)
        return
    require(not app.pending_print,"已有待确认切片，请重新检查。")
    temp=tempfile.TemporaryDirectory(prefix="PBS-review-")
    old_mass=app.mass
    app.result=None
    try:
        app._write(mode,Path(temp.name),cfg,masks,audit_record)
        result=app.result
        require(len(result["stats"]) == len(app.items) > 0, "切片盘数不一致，整批未交付。")
        expected={"打印任务.txt","核对记录.json"}
        for i,stat in enumerate(result["stats"],1):
            require(stat.get("sliced") and stat.get("paths") and len(stat["files"])==1,
                    f"第 {i} 盘未通过切片检查，整批上机文件未交付。"+str(stat.get("slice_error","")))
            file=stat["files"][0]
            require(file.endswith(".gcode.3mf") and Path(file).name==file and file not in expected,
                    "切片文件名不一致，整批未交付。")
            expected.add(file)
        validate(app,data,mode)
        folder=Path(result["path"])
        require({f.name for f in folder.iterdir()} == expected, "切片文件与清单不一致，整批未交付。")
        app.pending_print=dict(temp=temp,folder=folder,token=secrets.token_hex(16),
                               hashes={f.name:digest(f) for f in folder.iterdir()},
                               result=result, mass=app.mass, request=data)
        app.tool_result=dict(token=app.pending_print["token"],stats=result["stats"])
    except Exception:
        temp.cleanup()
        app.review=None
        raise
    finally:
        app.result=None
        app.mass=old_mass


def release(app,data):
    import storage
    require(not storage.internal(app,Path(app.pref["out"])), "请在任务工作区之外选择导出目录。")
    from engine import save
    p=app.pending_print
    require(p and data.get("token")==p["token"] and data.get("confirmed") is True,
            "切片核对已失效，请重新检查。")
    validate(app,p["request"],"print")
    folder=p["folder"]
    root=Path(app.pref["out"])
    dest=root/folder.name
    require(not dest.exists(),"目标目录已存在，请重新导出。")
    root.mkdir(parents=True,exist_ok=True)
    # Copy only reviewed files, verify the copies, then publish the whole batch
    # in one rename on the destination volume.
    with tempfile.TemporaryDirectory(prefix=".PBS-",dir=root) as tmp:
        ready=Path(tmp)/"verified"
        ready.mkdir()
        for name,expected in p["hashes"].items():
            target=ready/name
            shutil.copyfile(folder/name,target)
            require(digest(target)==expected,"临时文件已改变，整批未交付。")
        record=ready/"核对记录.json"
        meta=json.loads(record.read_text("utf8"))
        meta["safety"]["pathReviewConfirmed"]=True
        save(record,meta)
        ready.rename(dest)
    app.result=dict(p["result"],path=str(dest))
    app.mass=p["mass"]
    app.p["lastOutput"]=str(dest)
    clear(app)
