"""Resolve official Studio presets into editable-only projects, with no application launch.

The index records results of the Studio settings round trip for each printer,
diameter and verified release. Commands always come from that installation.
Only the two legacy combinations may use PBS's independent slicing policy.
"""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

import machines

_INDEX = Path(__file__).with_name("preset_index.json")
_INDEX_SHA = "0f6561cb5ddeb4abcd307052a18301c2eecf803abddd7455ab9169255a72677a"
_LEGACY = ("H2D", "H2S")


def digest(x):
    return hashlib.sha256(json.dumps(x, ensure_ascii=False, sort_keys=True,
                        allow_nan=False, separators=(",",":")).encode()).hexdigest()


def legacy(model, diameter):
    return model in _LEGACY and diameter == .4


def check(ok, message):
    if not ok:
        raise ValueError(message)


@lru_cache(maxsize=1)
def index():
    table=json.loads(_INDEX.read_text("utf8"))
    check(digest(table)==_INDEX_SHA,"预设索引校验异常，请恢复完整安装包。")
    return table


@lru_cache(maxsize=1536)
def _cached(path, stamp):
    return _read(path)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _load(folder, kind, name, fresh, trail=()):
    check(len(trail)<12 and isinstance(name,str) and name not in trail and
          re.fullmatch(r"[\w @+.()\-]{1,144}",name), "配置继承关系无效。")
    path=folder/kind/(name+".json")
    if kind=="filament" and not path.is_file():
        path=path.parent/"P1P"/path.name
    stat=path.stat()
    check(0<stat.st_size<=1024*1024 and path.resolve().is_relative_to(folder),"预设文件无效。")
    doc=_read(path) if fresh else _cached(path,(stat.st_mtime_ns,stat.st_size))
    check(doc.get("name")==name,"预设名称与文件不一致。")
    refs=doc.get("include",[])
    check(isinstance(refs,list) and len(refs)<=16,"预设引用异常。")
    result={}
    parents=[doc["inherits"]] if doc.get("inherits") else []
    for r in parents+refs:
        result.update(_load(folder,kind,r,fresh,trail+(name,)))
    result.update(doc)
    result.pop("include",None)
    result.pop("inherits",None)
    return result


def sources(folder, model, diameter, fresh=True):
    name="Bambu Lab "+model
    m=_load(folder,"machine",name,fresh)
    a=_load(folder,"machine",name+f" {diameter:g} nozzle",fresh)
    p=_load(folder,"process",a["default_print_profile"],fresh)
    f=_load(folder,"filament",a["default_filament_profile"][0],fresh)
    check(m["model_id"]==machines.MODELS[model]["id"] and
          a["name"] in p["compatible_printers"] and a["name"] in f["compatible_printers"],
          "机型与默认工艺或材料不兼容。")
    return [m,a,p,f]


def resolve(studio, model, diameter, fresh=False):
    machines.validate(model,1,diameter)
    exe=Path(studio or "")
    check(exe.is_absolute() and exe.name.lower()=="bambu-studio.exe" and exe.is_file(),
          "未配置 Bambu Studio，当前仅支持几何排盘和 STL。")
    folder=(exe.parent/"resources/profiles/BBL").resolve()
    try:
        source=sources(folder,model,diameter,fresh)
    except (OSError,IndexError,TypeError,KeyError,AttributeError,json.JSONDecodeError) as exc:
        raise ValueError("本机缺少完整的 "+model+f" {diameter:g} mm 预设，请核对 Studio 版本。") from exc
    data=index()
    entry=data["profiles"].get(digest(source))
    check(entry,"本机预设内容与已核验版本不同，仅允许几何排盘和 STL。")
    cfg={}
    for k,v in {**data["common"], **entry["values"]}.items():
        if isinstance(v,dict) and set(v)=={"ref"}:
            v=source[v["ref"]][k]
        cfg[k]=v
    check(digest(cfg)==entry["sha"] and cfg["printer_model"]=="Bambu Lab "+model and
          all(float(d)==diameter for d in cfg["nozzle_diameter"]),
          "还原的工程与 Studio 回读结果不符。")
    return cfg


def project_reason(model,diameter):
    if model in ("X2D","H2C","H2D Pro","H3C","P3C") or (model=="H2D" and diameter!=.4):
        return "工程回读通过，Studio 2.9.2.65 命令行切片测试未通过。请在 Studio 中核对预设并手动切片。"
    if model in ("A1 mini","A1","A2L"):
        return "工程回读通过，样例路径含未能复核的运动指令。请在 Studio 中重新切片并核对路径。"
    return "官方默认工艺 · 可编辑 3MF，需在 Bambu Studio 复核并切片。"


def status(studio,m,d):
    if legacy(m,d):
        return dict(level="slice",reason="参考工程 · 仅临时切片复核，无法完整核验喷头防碰撞，禁止导出上机文件。")
    try:
        resolve(studio,m,d)
        return dict(level="project",reason=project_reason(m,d))
    except (ValueError,OSError,KeyError,TypeError) as e:
        return dict(level="geometry",reason=str(e)[:160])


def devices(studio):
    return {name:dict(record,levels=levels,local=any(it["level"]!="geometry" for it in levels.values()))
            for name,record in machines.MODELS.items()
            for levels in [{str(d):status(studio,name,d) for d in record["diameters"]}]}


def template(data,studio,model,diameter):
    try:
        cfg=resolve(studio,model,diameter)
    except (ValueError,OSError,TypeError,KeyError) as e:
        # Not a slicer configuration: only dimensions and a clear UI diagnostic.
        cfg=dict(pbs_geometry_only=True,reason=str(e)[:160],printer_model="Bambu Lab "+model,
                 nozzle_diameter=[str(diameter)]*len(machines.MODELS[model]["tools"]),
                 filament_settings_id=["未载入"],filament_ids=[""])
    cache=data/"verified-presets"
    cache.mkdir(exist_ok=True)
    serialized=json.dumps(cfg,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(",",":")).encode()
    key=hashlib.sha256(serialized).hexdigest()
    path=cache/(key+".json")
    if path.exists():
        check(hashlib.sha256(path.read_bytes()).hexdigest()==key,"本地预设缓存已被修改，请核对安装。")
    else:
        with tempfile.NamedTemporaryFile(dir=cache,delete=False) as f:
            f.write(serialized)
        os.replace(f.name,path)
    return path


def audit(studio,model,nozzle,diameter,actual):
    import trustcheck
    machines.validate(model,nozzle,diameter)
    try:
        cfg=resolve(studio,model,diameter,True)
        check(digest(cfg)==digest(actual),"工程预设发生变化，当前仅可导出 STL。")
    except (ValueError,OSError,TypeError,KeyError) as exc:
        return trustcheck._decision("blocked",[str(exc)[:180]],[],[],digest(actual))
    fields=[trustcheck._row(k,cfg[k],cfg[k],"官方","本机 BBL · Studio 工程回读核验")
            for k in trustcheck._WATCH if k in cfg]
    return trustcheck._decision("review",[project_reason(model,diameter)],
                                [],fields,digest(cfg))
