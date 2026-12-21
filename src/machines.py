"""PBS 0.7 single-material build envelopes. No machine instructions.

The geometry in machines.json was resolved from the four official BBL
machine variants for each model (see each record's link and source). The
base machine JSON inherits fdm_bbl_3dp_001_common/002_common and
fdm_machine_common. Overrides in the 0.2, 0.6 and 0.8 variants use the
same build bounds as 0.4. Values are in mm in the slicer's coordinate
system. X2D's primary Z uses the lower product-spec limit. A fixed tool
on a changer does not imply that tool changes have been checked.
"""
from pathlib import Path
import hashlib
import json
import math


def _load():
    models = json.loads(Path(__file__).with_name("machines.json").read_text("utf-8"))
    payload = json.dumps(models, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    # A changed bed envelope must not silently weaken the existing print checks.
    if hashlib.sha256(payload.encode()).hexdigest() != "1e739b0fc7722a2799ec27e1f58b78e5c88af6cdb092a3c928fc9880da950b38":
        raise ValueError("打印区域配置与发布版本不符，请重新安装完整的 PBS R27。")
    return models


MODELS = _load()


def _tool(machine, nozzle):
    if not isinstance(machine, str) or machine not in MODELS:
        raise ValueError("未知打印机型号，请重新选择设备。")
    if type(nozzle) is int:
        for tool in MODELS[machine]["tools"]:
            if tool["nozzle"] == nozzle:
                return tool
    raise ValueError("机型与喷嘴不匹配")


def validate(machine, nozzle, diameter):
    """Validate a placement choice. Machine-file authorization is separate."""
    _tool(machine, nozzle)
    if type(diameter) not in (int, float) or diameter not in MODELS[machine]["diameters"]:
        raise ValueError("机型与喷嘴直径不匹配")


def limits(machine, nozzle):
    """Return [min X, max X, max Y, max Z]. All catalog beds begin at Y=0."""
    return list(_tool(machine, nozzle)["limits"])


def exclusion_boxes(machine):
    """Conservatively enclose each keep-out polygon for both packing and path checks."""
    boxes = []
    for polygon in MODELS[machine]["exclude"]:
        xs, ys = zip(*polygon)
        boxes.append((min(xs), min(ys), max(xs), max(ys)))
    return tuple(boxes)


def allowed(machine, nozzle, x0, y0, x1, y1):
    """True if these closed extrusion bounds fit without touching a forbidden area."""
    left, right, top, _ = limits(machine, nozzle)
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
        return False
    if not (left <= x0 <= x1 <= right and 0 <= y0 <= y1 <= top):
        return False
    return all(x1 < l or x0 > r or y1 < b or y0 > t
               for l, b, r, t in exclusion_boxes(machine))
