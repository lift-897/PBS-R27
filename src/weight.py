"""Finished-part mass estimates, in grams. Never control a printer.

The fast estimate uses the posed mesh and a shell/core approximation. The
slice estimate uses only Bambu Studio's marked, single-material model paths.
Studio's own total additionally includes adhesion, support and startup use.
"""
from functools import lru_cache
import math
from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import ZipFile


def _number(x, key, allow_zero=False):
    try:
        v = float(x)
        if math.isfinite(v) and (v > 0 or allow_zero and v == 0):
            return v
    except (ValueError, TypeError, OverflowError):
        pass
    raise ValueError('无法估算重量，请检查'+key+'。')


def _value(settings, key, nozzle=1, base=1., allow_zero=False):
    raw = settings.get(key)
    if isinstance(raw, (list, tuple)):
        raw = raw[nozzle-1] if 1 <= nozzle <= len(raw) else None
    if isinstance(raw, str) and raw.endswith('%'):
        return base * _number(raw[:-1], key, allow_zero) / 100
    return _number(raw, key, allow_zero)


def _metrics(mesh):
    import numpy as np
    if not mesh.is_volume:
        raise ValueError('重量估算需要封闭且法向一致的网格。')
    v = _number(mesh.volume, '实体体积')
    # For a closed mesh each horizontal column has equal entry and exit
    # projected area. Interior holes and cavities have their own surfaces.
    nz = mesh.face_normals[:, 2]
    projected = float((mesh.area_faces * np.abs(nz)).sum()) / 2
    side = float((mesh.area_faces * np.sqrt(np.maximum(0., 1 - nz*nz))).sum())
    return v, projected, side


@lru_cache(maxsize=512)
def _read_mesh(path, mtime_ns, size):
    import trimesh
    return _metrics(trimesh.load_mesh(path, file_type='stl'))


def estimate(path, infill, settings, nozzle):
    """Approximate net mass of one STL (or trimesh object) at its current pose.

    This is a pre-slice estimate, excluding support and adhesion. Shell volumes
    overlap at edges: apply infill only to the fraction outside both shells.
    """
    density = _value(settings, 'filament_density')
    fill = _number(str(infill).removesuffix('%'), '填充率', True) / 100
    if fill > 1:
        raise ValueError('填充率须在 0–100% 之间。')
    if hasattr(path, 'area_faces'):
        volume, cap, sides = _metrics(path)
    else:
        try:
            path = Path(path).resolve()
            stat = path.stat()
            volume, cap, sides = _read_mesh(path, stat.st_mtime_ns, stat.st_size)
        except Exception as exc:
            raise ValueError('无法读取零件网格以预估重量。') from exc
    diameter = _value(settings, 'nozzle_diameter', nozzle)
    layer = _value(settings, 'layer_height', nozzle, diameter)
    first = _value(settings, 'initial_layer_print_height', nozzle, layer) if 'initial_layer_print_height' in settings else layer
    loops = _value(settings, 'wall_loops', nozzle, allow_zero=True)

    def width(key):
        w = _value(settings, key, nozzle, diameter, True) if key in settings else 0
        return w or _value(settings, 'line_width', nozzle, diameter, True) or diameter

    # Adjacent flattened beads overlap at their rounded shoulders.
    wall = 0
    if loops:
        pitch = max(0., width('inner_wall_line_width') - layer * (1 - math.pi / 4))
        wall = width('outer_wall_line_width') + max(0., loops - 1) * pitch

    def shell(face):
        n = _value(settings, face+'_shell_layers', nozzle, allow_zero=True)
        if not n:
            return 0
        t = n*layer + (first-layer if face == 'bottom' else 0)
        key = face+'_shell_thickness'
        return max(t, _value(settings, key, nozzle, layer, True) if key in settings else 0)

    core = max(0., 1 - sides * wall / volume) * max(0., 1 - cap * (shell('top') + shell('bottom')) / volume)
    return round(volume * (1 - core * (1 - fill)) * density / 1000., 4)


_MODEL = {
    b'Outer wall', b'Inner wall', b'Overhang wall', b'Gap infill', b'Bridge',
    b'Internal bridge', b'Sparse infill', b'Internal solid infill', b'Solid infill',
    b'Bottom surface', b'Top surface', b'Floating vertical shell', b'Ironing',
}
_START = b'; start printing object, unique label id: '
_STOP = b'; stop printing object, unique label id: '
_FEATURE = b'; FEATURE: '
_OBJECT = b'; OBJECT_ID: '


def _extrusions(stream, labels):
    """Sum XY deposition only. E-only commands include prime and unretract."""
    lengths = dict.fromkeys(labels, 0.)
    support = adhesion = 0.
    model = feature = None
    relative = False
    in_build = False
    single = len(labels) == 1
    implicit = explicit = ended = wiping = False
    for line in stream:
        if line.startswith(b'M83'):
            relative = True
        elif line.startswith(b'M82'):
            relative = False
        elif line.startswith(b'; CHANGE_LAYER'):
            in_build = True
            if implicit:
                model = None
        elif not in_build:
            continue
        elif line.startswith(b'; MACHINE_END_GCODE_START'):
            ended = True
            if implicit:
                model = None
            break
        elif single and line.startswith(_OBJECT):
            # With one item Studio may disable object cancellation and emit
            # an object ID per layer but no explicit start/stop pair.
            label = line[len(_OBJECT):].strip()
            if label not in lengths:
                raise ValueError('单件切片的零件编号不一致。')
            if not explicit:
                model, implicit = label, True
        elif line.startswith(_START):
            label = line[len(_START):].strip()
            if (model is not None and not implicit) or label not in lengths:
                raise ValueError('切片中的零件编号与清单不符。')
            implicit, explicit = False, True
            model = label
        elif line.startswith(_STOP):
            if line[len(_STOP):].strip() != model:
                raise ValueError('切片中的零件结束标记异常。')
            model = None
        elif line.startswith(_FEATURE):
            feature = line[len(_FEATURE):].strip()
        elif line.startswith(b'; WIPE_START'):
            wiping = True
        elif line.startswith(b'; WIPE_END'):
            wiping = False
        elif model is not None and not wiping and line.startswith((b'G0 ', b'G1 ', b'G2 ', b'G3 ')) and b' E' in line:
            code = line.partition(b';')[0]
            if b' E' not in code or (b' X' not in code and b' Y' not in code):
                continue
            if not relative:
                raise ValueError('仅可分解使用相对挤出的切片。')
            extrusion = float(code.split(b' E', 1)[1].split()[0])
            if not math.isfinite(extrusion):
                raise ValueError('切片挤出量无效。')
            if extrusion <= 0:
                continue
            if feature in _MODEL:
                lengths[model] += extrusion
            elif feature in (b'Brim', b'Skirt', b'Skirt/Brim'):
                adhesion += extrusion
            elif feature and feature.startswith((b'Support', b'Raft')):
                support += extrusion
            elif feature not in (b'Custom', b'Prime tower', b'Wipe tower'):
                raise ValueError('切片中有无法归类的挤出路径。')
    if (implicit and not ended) or model is not None or not lengths or not all(lengths.values()):
        raise ValueError('切片的零件路径不完整。')
    return lengths, support, adhesion


def from_slice(path, items, settings):
    """Read Studio's validated temporary slice. Other includes adhesion and purging.

    Labels are the 101-based IDs assigned in slicer._model_files before the
    CLI reorders the objects. Missing features degrade to the reported total
    only; never present total filament as net part mass.
    """
    import slicer
    with ZipFile(path) as z:
        plate = ET.fromstring(z.read(slicer.SLICE)).find('plate')
        total = _number(slicer._props(plate).get('weight'), '切片用量', True)
        result = dict(total=total, net=None, support=None, other=None, adhesion=None,
                      perItem={}, warnings=[])
        try:
            labels = {str(i).encode(): item['id'] for i, item in enumerate(items, 101)}
            ids = {obj.get('identify_id', '').encode() for obj in plate.findall('object')
                   if obj.get('skipped') == 'false'}
            if ids != labels.keys() or len(set(labels.values())) != len(items):
                raise ValueError('无法匹配切片与盘内零件。')
            if len(plate.findall('filament')) != 1 or plate.find('filament').get('id') != '1':
                raise ValueError('仅支持单料打印盘的用量拆分。')
            g_per_mm = _value(settings, 'filament_density') * math.pi * (_value(settings, 'filament_diameter')/2)**2 / 1000
            with z.open(slicer.CODE) as stream:
                lens, support, adhesion = _extrusions(stream, labels)
            masses = {labels[k]: n*g_per_mm for k,n in lens.items()}
            net = sum(masses.values())
            support *= g_per_mm
            adhesion *= g_per_mm
            accounted = net + support + adhesion
            # Studio reports grams to two decimals; startup material typically
            # explains the small positive remainder. Large discrepancies are
            # evidence of missing path categories or incompatible profiles.
            if not math.isfinite(accounted) or accounted > total + max(.011, total*.001) or total-accounted > max(.5, total*.05):
                raise ValueError('路径挤出量与切片总用料不符。')
            result.update(net=round(net, 4), support=round(support, 4),
                          other=round(max(adhesion, total-net-support), 4),
                          adhesion=round(adhesion, 4),
                          perItem={key: round(v, 4) for key,v in masses.items()})
        except (ValueError, KeyError, IndexError, TypeError, OverflowError) as exc:
            result['warnings'].append('仅提供切片总用料，无法可靠拆分成品净重。'+str(exc))
        return result
