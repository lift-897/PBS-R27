"""Read compatible local BBL presets into an isolated, single-material project.

No Studio installation is required to retain the original template or reuse a
compatible material already in that template. No printer or process presets
are loaded. The slicer maps the first material to the requested tool later.
"""
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import tempfile

import slicer


_NAMES = (
    'Bambu PLA Basic', 'Bambu PLA Matte', 'Bambu PLA Tough+',
    'Bambu PETG Basic', 'Bambu PETG HF', 'Bambu ABS', 'Bambu ASA',
    'Bambu TPU 95A HF', 'Bambu TPU for AMS', 'Bambu PC',
    'Generic PLA', 'Generic PETG', 'Generic ABS', 'Generic ASA',
    'Generic TPU', 'Generic PC',
)
_BEDS = {
    'Textured PEI Plate': 'textured', 'High Temp Plate': 'hot',
    'Smooth PEI Plate': 'hot', 'Engineering Plate': 'eng',
    'Cool Plate': 'cool', 'Cool Plate SuperTack': 'supertack',
}

# Only these material properties can be replaced. In particular, don't import
# new commands, change prime/wipe tower settings or alter the filament map.
_SINGLE = frozenset("""
activate_air_filtration additional_cooling_fan_speed additional_fan_full_speed_layer
chamber_temperatures circle_compensation_speed close_additional_fan_first_x_layers
close_fan_the_first_x_layers complete_print_exhaust_fan_speed cool_plate_temp
cool_plate_temp_initial_layer cooling_perimeter_transition_distance cooling_slowdown_logic
counter_coef_1 counter_coef_2 counter_coef_3 counter_limit_max counter_limit_min
diameter_limit during_print_exhaust_fan_speed eng_plate_temp eng_plate_temp_initial_layer
fan_cooling_layer_time fan_max_speed fan_min_speed filament_adhesiveness_category
filament_change_length filament_change_length_nc filament_cost filament_density
filament_dev_chamber_drying_bed_temperature filament_dev_chamber_drying_time
filament_dev_drying_cooling_temperature filament_diameter filament_extruder_compatibility
filament_ids filament_is_support filament_metal_stickiness filament_pre_heating_enabled
filament_printable filament_retract_length_toolchange filament_retract_restart_extra_toolchange
filament_scarf_gap filament_scarf_height filament_scarf_length filament_scarf_seam_type
filament_settings_id filament_shrink filament_soluble filament_type
filament_velocity_adaptation_factor filament_vendor fins_extrude_safe_temp
first_x_layer_fan_speed full_fan_speed_layer hole_coef_1 hole_coef_2 hole_coef_3
hole_limit_max hole_limit_min hot_plate_temp hot_plate_temp_initial_layer impact_strength_z
no_slow_down_for_cooling_on_outwalls nozzle_temperature_range_high nozzle_temperature_range_low
optional_cooling_fan_speed overhang_fan_speed overhang_fan_threshold pre_start_fan_time
reduce_fan_stop_start_freq required_nozzle_HRC slow_down_for_layer_cooling slow_down_layer_time
supertack_plate_temp supertack_plate_temp_initial_layer temperature_vitrification
textured_plate_temp textured_plate_temp_initial_layer
""".split())
_VARIANTS = slicer._VARIANT_KEYS - {'filament_cooling_before_tower'}
_AMS = 'filament_dev_ams_drying_ams_limitations'
_WIDTHS = {
    'filament_dev_ams_drying_temperature': 8, 'filament_dev_ams_drying_time': 8,
    'filament_dev_ams_drying_heat_distortion_temperature': 4,
    'filament_dev_drying_softening_temperature': 4,
}
_FIELDS = _SINGLE | _VARIANTS | set(_WIDTHS) | {_AMS}
_REQUIRED = {
    'filament_ids', 'filament_settings_id', 'filament_density', 'filament_type',
    'filament_diameter', 'filament_flow_ratio', 'filament_max_volumetric_speed',
    'nozzle_temperature', 'nozzle_temperature_initial_layer', 'filament_extruder_variant',
    'filament_is_support', 'filament_soluble',
}


def _require(test):
    if not test:
        raise ValueError('耗材配置与当前打印机、喷嘴、打印板或模板不兼容。')


def _density(cfg):
    try:
        value = float(cfg['filament_density'][0])
        return value if math.isfinite(value) and 0 < value < 10 else None
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _entry(cfg, ident='', source='template'):
    name = cfg['filament_settings_id'][0].split('@')[0].strip()
    return dict(id=ident, name=name, type=(cfg.get('filament_type') or [''])[0],
                density=_density(cfg), source=source)


@lru_cache(maxsize=192)
def _read(path, mtime, size):
    doc = json.loads(path.read_text(encoding='utf-8-sig'))
    _require(isinstance(doc, dict) and doc.get('type') == 'filament'
             and doc.get('from') == 'system' and doc.get('name') == path.stem)
    return doc


def _load(folder, name, trail=(), *, fresh=False):
    _require(len(trail) < 12 and isinstance(name, str) and name not in trail
             and re.fullmatch(r'[\w @+.()-]{1,110}', name))
    file = (folder / (name + '.json')).resolve()
    _require(file.parent == folder)
    stat = file.stat()
    _require(stat.st_size <= 512*1024)
    # The picker may cache UI previews. Export checks must read the files again.
    read = _read.__wrapped__ if fresh else _read
    doc = read(file, stat.st_mtime_ns, stat.st_size)
    refs = doc.get('include', [])
    _require(isinstance(refs, list) and len(refs) <= 4)
    out = {}
    if doc.get('inherits'):
        out.update(_load(folder, doc['inherits'], trail+(name,), fresh=fresh))
    for ref in refs:
        out.update(_load(folder, ref, trail+(name,), fresh=fresh))
    out.update(doc)
    return out


def _local(studio, machine, name, *, filled=None, fresh=False):
    exe = Path(studio or '')
    _require(exe.is_absolute() and exe.name.lower() == 'bambu-studio.exe' and exe.is_file())
    folder = (exe.resolve().parent/'resources/profiles/BBL/filament').resolve()
    for suffix in (' 0.4 nozzle', ''):
        leaf = name + ' @BBL ' + machine + suffix
        if not (folder/(leaf+'.json')).is_file():
            continue
        cfg = _load(folder, leaf, fresh=fresh)
        if ('Bambu Lab '+machine+' 0.4 nozzle') not in cfg['compatible_printers']:
            continue
        _require(cfg['instantiation'] == 'true' and cfg['name'] == leaf)
        cfg['filament_settings_id'] = [leaf]
        cfg['filament_ids'] = [cfg['filament_id']]
        # Project-format compatibility values are PBS fallbacks, not fields
        # declared by the material preset. Expose their provenance in the audit.
        defaults = {
            'optional_cooling_fan_speed': cfg['additional_cooling_fan_speed'],
            'pre_start_fan_time': ['0'],
            'first_x_layer_fan_speed': ['0'],
            'filament_retract_length_toolchange': ['nil'],
            'filament_retract_restart_extra_toolchange': ['nil'],
        }
        if filled is not None:
            filled.update(defaults.keys() - cfg.keys())
        for key, value in defaults.items():
            cfg.setdefault(key, value)
        return cfg
    raise ValueError('本机未安装该机型的耗材预设。')


def _slots(cfg, index):
    """Indices for one material's per-drive profile, without reordering others."""
    return [i for i, s in enumerate(cfg['filament_self_index']) if str(s) == str(index+1)]


def _ams_span(cfg, index):
    vals = cfg[_AMS]
    # These per-material lists have variable width; each starts with AMS type 1.
    starts = [i for i, v in enumerate(vals) if v == '1']
    _require(len(starts) == len(cfg['filament_ids']) and starts[0] == 0)
    starts.append(len(vals))
    return slice(starts[index], starts[index+1])


def _extract(cfg, index):
    result = {}
    for key in _FIELDS | {'filament_start_gcode', 'filament_end_gcode'}:
        if key not in cfg:
            continue
        vals = cfg[key]
        if key in _VARIANTS:
            result[key] = [vals[i] for i in _slots(cfg, index)]
        elif key == _AMS:
            result[key] = vals[_ams_span(cfg, index)]
        else:
            w = _WIDTHS.get(key, 1)
            result[key] = vals[index*w:(index+1)*w]
    return result


def _check_material(cfg, profile, nozzle):
    _require(_REQUIRED <= cfg.keys() and _REQUIRED <= profile.keys() and _density(profile))
    _require(profile['filament_soluble'] == profile['filament_is_support'] == ['0']
             and profile.get('filament_printable', ['3']) == ['3']
             and profile.get('filament_extruder_compatibility', ['0']) == ['0'])
    _require(float(profile['filament_diameter'][0]) == 1.75)
    _require((cfg.get('filament_is_mixed') or ['0'])[0] == '0')
    for k in ('filament_start_gcode', 'filament_end_gcode'):
        for commands in (profile.get(k, [''])[0], cfg.get(k, [''])[0]):
            _require(all(not s.strip() or s.lstrip().startswith(';') for s in commands.splitlines()))
    bed = _BEDS[cfg['curr_bed_type']] + '_plate_temp'
    for key in (bed, bed+'_initial_layer'):
        _require(key in cfg and 0 < float(profile[key][0]) <= 120)
    _require((cfg.get('nozzle_volume_type') or ['Standard']*2)[nozzle-1] == 'Standard')
    for k in ('nozzle_temperature', 'nozzle_temperature_initial_layer'):
        _require(all(0 < float(v) <= 350 for v in profile[k]))
    for k in ('filament_flow_ratio','filament_max_volumetric_speed'):
        _require(all(0 < float(v) < 200 for v in profile[k]))


def _variants(p, k, labels):
    source = p['filament_extruder_variant']
    vals = p[k]
    _require(len(set(source)) == len(source))
    # Some TPU presets omit the final identical zero(s) in this array.
    if k == 'filament_flush_temp_fast' and set(vals) == {'0'}:
        return ['0']*len(labels)
    _require(len(vals) == len(source))
    return [vals[source.index(name)] for name in labels]


def _merge(cfg, p, nozzle):
    _check_material(cfg, p, nozzle)
    out = cfg.copy()
    slots = _slots(cfg, 0)
    labels = [cfg['filament_extruder_variant'][i] for i in slots]
    _require('Direct Drive Standard' in labels)
    for key in _FIELDS & cfg.keys() & p.keys():
        orig, vals = cfg[key], p[key]
        _require(isinstance(orig, list) and isinstance(vals, list) and vals
                 and all(isinstance(v, str) for v in vals))
        if key in _VARIANTS:
            _require(len(orig) == len(cfg['filament_self_index']))
            mod = orig.copy()
            for i, value in zip(slots, _variants(p, key, labels)):
                mod[i] = _serialize(value)
        else:
            if key == _AMS:
                span = _ams_span(cfg, 0)
                _require(vals[0] == '1' and vals.count('1') == 1)
            else:
                width = _WIDTHS.get(key, 1)
                _require(len(vals) == width and len(orig) == width * len(cfg['filament_ids']))
                span = slice(0, width)
            mod = orig.copy()
            mod[span] = [_serialize(v) for v in vals]
        out[key] = mod
    return out


def _serialize(v):
    # Match Bambu Studio's serialization of integral float strings.
    return v[:-2] if re.fullmatch(r'-?\d+\.0', v) else v


def _options(cfg, machine, nozzle, studio, wanted=None):
    if (machine not in ('H2D','H2S') or nozzle not in ((1,2) if machine=='H2D' else (1,))
            or cfg['printer_model'] != 'Bambu Lab '+machine
            or str(cfg['nozzle_diameter'][nozzle-1]) != '0.4'):
        return
    names = cfg['filament_settings_id']
    seen = {names[0].split('@')[0].strip()}
    for i, full in enumerate(names[1:], 1):
        name = full.split('@')[0].strip()
        if (name not in _NAMES or name in seen or (wanted and wanted != name) or
                full not in (name+' @BBL '+machine, name+' @BBL '+machine+' 0.4 nozzle')):
            continue
        try:
            out = _merge(cfg, _extract(cfg, i), nozzle)
        except (IndexError, KeyError, TypeError, ValueError):
            continue
        seen.add(name)
        yield _entry(out, name), out
    if studio:
        for name in _NAMES:
            if name in seen or (wanted and wanted != name):
                continue
            try:
                out = _merge(cfg, _local(studio, machine, name), nozzle)
            except (OSError, IndexError, KeyError, TypeError, ValueError):
                continue
            yield _entry(out, name, 'studio'), out


def catalog(template_path, machine, nozzle, studio):
    """Return the original first slot first, then compatible alternatives only."""
    cfg = slicer.read_template(template_path)
    return [_entry(cfg)] + [row for row, _ in _options(cfg, machine, nozzle, studio)]


def resolve(template_path, machine, nozzle, studio, id, dest):
    """Write an atomic derived JSON for an explicit choice. Never edit the source."""
    if id == '':
        return Path(template_path)
    if not isinstance(id, str) or id not in _NAMES:
        raise ValueError('请选择列表中的耗材，或恢复为模板默认耗材。')
    cfg = slicer.read_template(template_path)
    target = Path(dest)
    _require(target.resolve() != Path(template_path).resolve())
    for row, out in _options(cfg, machine, nozzle, studio, id):
        if row['id'] == id:
            data = json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False).encode('utf-8')
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_file() and target.read_bytes() == data:
                return target
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
                tmp = Path(f.name)
                f.write(data)
            try:
                os.replace(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
            return target
    raise ValueError('所选耗材与当前机型、喷嘴、打印板或本机预设不匹配，请重新选择或恢复模板默认。')
