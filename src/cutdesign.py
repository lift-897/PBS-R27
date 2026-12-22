"""Apply a face layout to the checked print mesh after any STEP bore edits."""
import hashlib
import json
import math
import tempfile
from pathlib import Path

import numpy as np
import trimesh

import geo
import faceplan
import meshcut


def section_sample(plan):
    """Minimum remaining projected width on sampled U/V lines, not a stress result."""
    import shapely as sh

    face = sh.Polygon()
    for ring in plan["outlines"]:
        face = face.symmetric_difference(sh.make_valid(sh.Polygon(ring)))
    if face.is_empty or not face.area:
        raise ValueError("无法验证选面轮廓，试试改选较大的外表面。")
    openings = sh.union_all([sh.Polygon(r) for r in plan["loops"]])
    centers = np.array(plan["centers"])
    x0, y0, x1, y1 = face.bounds
    lines = []
    for a, (low, high) in enumerate(((x0, x1), (y0, y1))):
        for t in np.unique(np.r_[centers[:, a], np.linspace(low, high, 51)[1:-1]]):
            lines.append(((x0-1, t), (x1+1, t)) if a else ((t, y0-1), (t, y1+1)))
    scan = sh.intersection(sh.linestrings(lines), face)
    before = sh.length(scan)
    taken = sh.length(sh.intersection(scan, openings))
    ratio = np.divide(taken, before, out=np.zeros_like(taken), where=before > 1.e-6)
    return round(100 * max(0., 1. - float(ratio.max())), 1)


def _base(source, meshfile, folder, changes, label, progress, cache, signature):
    # Keep only the last validated mesh. Changing the source, part, bore
    # diameter or fillet policy must invalidate it before the next drag.
    with source.open("rb") as raw:
        digest = hashlib.file_digest(raw, "sha256").digest()
    key = (source, digest, signature, label, json.dumps(changes, sort_keys=True))
    if cache is not None and cache.get("key") == key:
        return cache["mesh"], list(cache["warnings"])
    warnings = []
    if changes:
        meshfile = folder / "resized.stl"
        data = geo.apply(source, meshfile, changes, label=label, progress=progress)
        warnings.extend(data["warnings"])
    mesh = trimesh.load_mesh(meshfile)
    if cache is not None:
        cache.clear()
        if len(mesh.faces) <= 500000:
            cache.update(key=key, mesh=mesh, warnings=tuple(warnings))
    return mesh, warnings


def preview(source, meshfile, dest, changes, label, config, progress, *, cache=None, signature=None):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix="preview_") as tmp:
        mesh, warnings = _base(source, meshfile, Path(tmp), changes, label, progress, cache, signature)
        progress("检查选面、原孔和可用区域")
        r = faceplan.plan(mesh, config)
        progress("校验截面、剩余实体与切片网格")
        r["sectionPct"] = section_sample(r)
        out, layers = meshcut.cut(mesh, r["origin"], r["u"], r["v"], r["normal"],
                                  r["loops"], r["depth"], gap=r["gap"], margin=r["margin"],
                                  max_fraction=r["maxFraction"], through_all=r.get("throughAll", False),
                                  return_layers=True)
        if r.get("throughAll"):
            if any(n != r["layers"] for n in layers):
                raise ValueError("实际切削层数与投影不一致，已停止贯穿。请换面或移动图形。")
            r["layerCounts"] = layers
            r["layers"] = max(layers)
        target = Path(tmp) / "cut.stl"
        out.export(target)
        check = trimesh.load_mesh(target)
        if (not check.is_volume or check.euler_number != out.euler_number
                or not math.isclose(check.volume, out.volume, rel_tol=.0001)
                or not 0 < check.volume < mesh.volume):
            raise ValueError("镂空网格复检未通过，请调整尺寸或更换选面。")
        r["removedPct"] = round(100 * (1. - float(check.volume / mesh.volume)), 2)
        r["warnings"] = list(dict.fromkeys(r.get("warnings", []) + warnings))
        target.replace(dest)
        return r
