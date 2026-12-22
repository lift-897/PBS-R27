"""Nominal, pre-slice checks for anti-spaghetti advice, never machine clearance.

Use the catalog envelope and the actual selected Bambu Studio preset together.
Only limit speeds downwards. Studio still determines the actual variable bead
geometry, support paths, adhesion and motion at slice time.
"""
import math

import layout


def _number(value, *, positive=True):
    result = float(value)
    if isinstance(value, bool) or not math.isfinite(result) or (positive and result <= 0):
        raise ValueError
    return result


def _box(points, *, rectangular=False):
    coords = [tuple(_number(c, positive=False) for c in point.split('x')) for point in points]
    if len(coords) < 3 or any(len(pair) != 2 for pair in coords):
        raise ValueError
    xs, ys = zip(*coords)
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    if rectangular and (x0 >= x1 or y0 != 0 or y1 <= 0 or
                        len(coords) != 4 or set(coords) != {(x0, 0), (x1, 0), (x1, y1), (x0, y1)}):
        raise ValueError
    return x0, y0, x1, y1


def envelope(cfg, machine, nozzle, *, review=False):
    """Intersect the trusted machine tool and the selected profile. Never widen."""
    limits = layout.limits(machine, nozzle)
    if cfg.get('pbs_geometry_only'):
        return limits
    try:
        limits[3] = min(limits[3], _number(cfg['printable_height']))
        if cfg.get('extruder_printable_height'):
            limits[3] = min(limits[3], _number(cfg['extruder_printable_height'][nozzle-1]))
        areas = [cfg['printable_area']]
        if cfg.get('extruder_printable_area'):
            areas.append(cfg['extruder_printable_area'][nozzle-1].split(','))
        for points in areas:
            left, _, right, depth = _box(points, rectangular=True)
            limits[:3] = max(limits[0], left), min(limits[1], right), min(limits[2], depth)
        if limits[0] >= limits[1]:
            raise ValueError
        if cfg.get('bed_exclude_area'):
            box = _box(cfg['bed_exclude_area'])
            if box not in limits.excluded:
                limits.excluded += (box,)
    except (IndexError, KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
        if review:
            # Keep the nominal catalog for orientation and hard bounds, but
            # do not offer any setting based on incomplete profile geometry.
            limits = layout.limits(machine, nozzle)
            limits.incomplete = True
            return limits
        raise ValueError('请核对当前预设的可打印区域、禁区和喷嘴限高。') from exc
    return limits


def inside_xy(item, limits):
    x, y = item['x'], item['y']
    a, b = item['w']/2, item['d']/2
    return (a > 0 and b > 0 and limits[0] <= x-a and x+a <= limits[1]
            and 0 <= y-b and y+b <= limits[2]
            and all(x+a < left or x-a > right or y+b < bottom or y-b > top
                    for left, bottom, right, top in limits.excluded))


def speeds(cfg, nozzle, key):
    """Reject missing, automatic, invalid or unmappable print process slots."""
    values, ids = cfg[key], cfg['print_extruder_id']
    if not isinstance(values, list) or not isinstance(ids, list) or len(values) != len(ids):
        raise ValueError
    selected = [_number(value) for value, tool in zip(values, ids) if str(tool) == str(nozzle)]
    if not selected:
        raise ValueError
    return selected


def speed_envelope(cfg, nozzle):
    """Conservative nominal feed ceiling for each proposed width and layer.

    BambuStudio GCode.cpp applies a filament volumetric limit / path.mm3_per_mm.
    Overestimate the nominal rounded strand by a rectangle and never increase
    a ceiling for a flow ratio below 1. Use the most restrictive drive/mode
    on this single-material project, including E-axis filament feed (mm/s).
    """
    if cfg.get('pbs_geometry_only'):
        return {}, '仅有机型几何，无法核验速度、线宽和耗材流量。'
    try:
        indexes = cfg['filament_self_index']
        slots = [i for i, idx in enumerate(indexes) if str(idx) == '1']
        def filament(key):
            if not isinstance(cfg[key], list) or len(cfg[key]) != len(indexes) or not slots:
                raise ValueError
            return [cfg[key][i] for i in slots]
        if any(str(v) != '0' for v in filament('filament_adaptive_volumetric_speed')):
            raise ValueError
        if any(str(cfg.get(k, 0)) not in ('0', '1') for k in
               ('wall_filament', 'support_filament', 'support_interface_filament',
                'solid_infill_filament', 'sparse_infill_filament')):
            raise ValueError
        def axis(key):
            vals = cfg['machine_max_speed_' + key]
            if not isinstance(vals, list):
                raise ValueError
            return min(map(_number, vals))
        xy, e = min(axis('x'), axis('y')), axis('e')
        diameter = _number(cfg['filament_diameter'][0])
        flow = min(map(_number, filament('filament_max_volumetric_speed')))
        capacity = min(flow, e * math.pi * (diameter/2)**2)
        ratio = max(1, *map(_number, filament('filament_flow_ratio'))) * max(1, _number(cfg['print_flow_ratio']))
        first_ratio = max(1, _number(cfg['initial_layer_flow_ratio']))
        caps = {}
        for key, width in (('initial_layer_speed', 'initial_layer_line_width'),
                           ('initial_layer_infill_speed', 'initial_layer_line_width'),
                           ('outer_wall_speed', 'outer_wall_line_width'),
                           ('inner_wall_speed', 'inner_wall_line_width'),
                           ('support_speed', 'support_line_width'),
                           ('support_interface_speed', 'support_line_width')):
            speeds(cfg, nozzle, key)
            first = key.startswith('initial_layer_')
            h = _number(cfg['initial_layer_print_height' if first else 'layer_height'])
            area = _number(cfg[width]) * h * ratio * (first_ratio if first else 1)
            caps[key] = math.floor(min(xy, capacity/area))
            if caps[key] < 1:
                raise ValueError
    except (IndexError, KeyError, ValueError, TypeError, ArithmeticError):
        return {}, '无法核验机型速度、所选喷嘴工艺或耗材流量，暂不给出数值限速。'
    return caps, (f'预设 XY ≤ {xy:g} mm/s，E ≤ {e:g} mm/s，首卷 ≤ {flow:g} mm³/s。'
                  '按线宽与层高估算，只降速。实际走线与流量需切片复核。')
