"""Offline PBS R27 0.7.3 setup check. Run with runtime/python.exe -I -B probe.py."""
from collections import Counter
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import sys
import tempfile
import xml.etree.ElementTree as ET
from zipfile import ZipFile


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_project(folder, copies):
    import slicer

    files = list(folder.glob("*.3mf"))
    require(len(files) == 1 and not files[0].name.endswith(".gcode.3mf"), "未生成唯一的可编辑 3MF")
    with ZipFile(files[0]) as archive:
        require(archive.testzip() is None, "3MF 压缩包校验失败")
        require(slicer.CODE not in archive.namelist(), "输出含有意外的切片数据")
        require(isinstance(json.loads(archive.read(slicer.SET)), dict), "3MF 打印设置无效")
        model = ET.fromstring(archive.read(slicer.MAIN))
        require(len(model.findall("./{*}build/{*}item")) == copies, "3MF 放置数量异常")
        for i in range(1, copies + 1):
            mesh = ET.fromstring(archive.read(f"3D/Objects/object_{i}.model"))
            require(mesh.find(".//{*}triangle") is not None and mesh.find(".//{*}vertex") is not None,
                    "3MF 零件缺少网格")


def check(data, result):
    # engine reads its data directory at import time. Do not load the normal profile.
    os.environ["SWPRINT_DATA"] = str(data)
    tempfile.tempdir = str(data)
    result["stage"] = "runtime"
    # Check the bundled COM bridge without opening or requiring SOLIDWORKS.
    import pythoncom, win32com.client, win32process
    from win32com.ifilter import ifilter, ifiltercon
    root = Path(sys.executable).resolve().parent.parent
    app = root / "app"
    require((app / "engine.py").is_file(), "未找到内置程序，请将整个软件包解压后运行")
    import engine
    require(engine.ROOT == app and engine.DATA == data, "无法隔离自测数据")

    result["stage"] = "cad"
    import cadquery  # also loads the native CAD libraries
    import geo

    result["stage"] = "sample"
    studio = engine.Engine()
    require(Path(studio.pref["out"]).resolve() == data / "exports", "自测输出目录异常")
    studio.action("sample", {})
    parts = [p for p in studio.p["parts"] if p["selected"]]
    expected = Counter({p["id"]: p["qty"] for p in parts})
    result.update(parts=len(parts), copies=expected.total())
    require((result["parts"], result["copies"]) == (2, 3), "示例应选中 2 款共 3 件")
    for part in parts:
        require(part.get("geo") and not part.get("error"), part.get("error") or "示例模型分析失败")
    require(any(p["geo"]["holes"] for p in parts), "示例未检出孔洞")

    # Exercise the new geometry path only on the isolated sample copy.
    key, pid = studio.p["key"], parts[0]["id"]
    studio.action("cutPreview", dict(key=key, id=pid, config=dict(shapes=["hexagon"], strength="balanced")))
    draft = studio.tool_result
    require(draft["report"]["count"] > 0 and not parts[0].get("cut"), "镂空预览失败")
    studio.action("cutApply", dict(key=key, id=pid, token=draft["token"]))
    result["stage"] = "plan"
    studio.action("plan", {})
    if not studio.plates:
        raise RuntimeError(next((p["plan_error"] for p in parts if p.get("plan_error")), "示例排盘失败"))
    require(set(studio.plates["risks"]) == set(expected), "逐件防炒面分析不完整")
    require(not any(r["enabled"] for r in studio.plates["risks"].values()), "防炒面选项不应自动采用")
    trays = studio.plates["trays"]
    result["plates"] = len(trays)
    require(len(trays) == 1 and Counter(it["part"] for it in trays[0]) == expected, "示例未正确排成一盘")

    result["stage"] = "export"
    studio.action("export", {"mode": "project", "autoOpenStudio": False})
    require(studio.result["studioOpen"]["status"] == "skipped", "安装自测不应打开 Studio")
    result["stage"] = "verify"
    folder = Path(studio.result["path"]).resolve()
    require(folder.parent == data / "exports" and studio.result["mode"] == "project", "自测导出路径或格式异常")
    verify_project(folder, result["copies"])
    result["project"] = True


def main():
    result = dict(ok=False, parts=0, copies=0, plates=0, project=False, stage="temp", error="")
    try:
        with redirect_stdout(sys.stderr), tempfile.TemporaryDirectory(prefix="pbs-check-") as tmp:
            check(Path(tmp).resolve(), result)
            result["stage"] = "cleanup"
        result.update(ok=True, stage="done")
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"[:400]
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")), flush=True)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
