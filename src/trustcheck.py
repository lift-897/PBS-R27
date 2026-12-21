"""Validate project, active material and local system presets before slicing.

No checks rely on the name of an imported project or its stated origin.
These integrity fingerprints are pinned to reviewed *content*. They do not
authenticate the Studio executable, the attached printer, or the loaded spool.
"""
import hashlib
import json
from pathlib import Path
import re
import zipfile

import filaments
import slicer


_TEMPLATES = Path(__file__).resolve().parent / 'templates'

# Bambu Studio 02.09.01.70, 0.4 mm Standard. For a new Studio/profile release
# review differences first, then regenerate using digest() on the bundled
# project, _machine() and _material() respectively. Never bootstrap pins from
# a user's installation at runtime. No stock fingerprint includes user knobs.
_PINS = {
    "H2D": {
        "machine": "7c5e6377c53c43ff4356637b0e99dd0e7efb46d9f5595a57e93160034adb950a",
        "baseline": "801f2d97d7e9f3408adbb8d52b8100cb0814f72c2984047b98d8365b3ce5fe95",
        "Bambu PLA Basic": "c9a0a7e1b9e429fa299f89155b577a61fd64a568244ab29d0f8e930e2a39c8c5",
        "Bambu ABS": "60015861b0fcd6a868ddce869fc3851be5fcd39e90347142aaee4be3291129f8",
        "Bambu PLA Matte": "fee7d50b24de7047ab17e4c35ecf1a51317e95f4445e506d103c4db6c26f44ed",
        "Bambu PLA Tough+": "52ff00aae83788827ce6778e7b3943989598a3d7d894b3c8dcab2edad3ee0f34",
        "Bambu PETG Basic": "2e9809393c7bad62ffea45b0977f02e4f4a14effaf4b4f8c2cf7b968a1288b0a",
        "Bambu PETG HF": "4f921bf60faf880c8e552a61d07d720dd27e61ea82fe6e38905ee63b4cb2dbef",
        "Bambu ASA": "0fcaf9ded0b91c32ca62eaf46935a72cbc269bc712c07214369252e7a267fd9e",
        "Bambu TPU 95A HF": "fe08703f957b4d805d12d3f87febcfadaf1ccb01436428f6e795f68a6dfb1c3d",
        "Bambu TPU for AMS": "eac5b0eabff075c1426a5ed944cc4860cf57c65a8d831ef47ae3b75c973b6397",
        "Bambu PC": "1bd35be63495ecfc0a09e6e93623ad1e3eea84a0e648c6e0436b8c80f0e1bafa",
        "Generic PLA": "6cb0899bc22c65ba3d62740c3a43cc6f78ff0e8e6fd72d6c79188d28fbd1df20",
        "Generic PETG": "1d73bc43d49fe91a467d8eb67cbb4cb2e46579acf7ce83421c4c074fb7f1cf04",
        "Generic ABS": "8f973aa3f002badc80a46c421d04b1900f4e7232e2c4ef418cbd0c8ae9b2850f",
        "Generic ASA": "fc5f8925c8131ae694bc2da827c91b512474cd7774f2750fa459f7e49ff6551d",
        "Generic PC": "7b2465d37f63ed8b41a0f3977d961d41ae982ee232911f46a9f316a335fb3e1b"
    },
    "H2S": {
        "machine": "cc00eee183f7084c5f30be7bbc380ca41d9578bf40edcdc683046f9d3f7aa776",
        "baseline": "c958b85bcf250d75f13e70559541a04ae707012f0f9ef5c5fd7eebec9cf1e201",
        "Bambu PLA Basic": "6cdd798ac6f7fed5f0ec784f7a54adf92388f48179ad6c8671e444ce04ed66c7",
        "Bambu ABS": "40ae8f369255805efa113e4b871435c44cca1c54f77cf4ebae1137bf5d324041",
        "Bambu PLA Matte": "1180858087cf713895cf52ce470b3282f362032189154be9ab3726807dd9d759",
        "Bambu PLA Tough+": "d3918ba231e9fea90dc80972ef2d80e0a5ba22d92c48aae65dcae244d09a6ad6",
        "Bambu PETG Basic": "a870fb645789aa79e9c136a716762c22fd1119737f2d3ce8b2b479dafa21632d",
        "Bambu PETG HF": "5e5f91f2ba299e69abc7fa162ee53bb064e1b3d287bdd2fd947c365698fc8a07",
        "Bambu ASA": "5460168b7f1c18516b6b7d8d1d465db83b61a293625000c4592cfce88aa823c6",
        "Bambu TPU 95A HF": "73146f1258f5e37810f022dda880399321e54e9a02e30e26e9a1ab195919cc16",
        "Bambu TPU for AMS": "c57d474b27f63509770ebe6dc6e40c9a85e660e4a884cc91026c880c8d225c6c",
        "Bambu PC": "ce8cdb407ea72604958e39de75cf4ec740f2dd3cd9dc081f8bc054220691abc1",
        "Generic PLA": "16c428c52e3d32af72448c847d7e85d5eb9bca295a63e7eaf86656fddc79fe64",
        "Generic PETG": "b15d3a45647a18d67540d5b1e09087ecf549e1c1779bbedb0b92a481e4fd419b",
        "Generic ABS": "8c95d5c7817923e2eda5d9c3155827d10193a253e1ff49e25e40cb7799f4a408",
        "Generic ASA": "90d6b50bb0b26f4ea05f578479067df5c2586ff3e423654c9457e202f50cf26a",
        "Generic TPU": "710e9e5943105353d1b0a6a0749235a8c1e8581d6d50843d28d8c003b92c8cea",
        "Generic PC": "58814283b28959eeb3e03723841ea12011ac0ed81337fcd1c91d360bf6debb8e"
    }
}


def digest(value):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(',', ':')).encode('utf8')
    return hashlib.sha256(data).hexdigest()


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _machine(folder, name, trail=()):
    # Studio machine scripts can live in separate include files without a
    # 'type' key. Resolve them like the application, then pin the full result.
    _require(len(trail) < 10 and isinstance(name, str) and name not in trail
             and re.fullmatch(r'[\w @+.()-]{1,140}', name), '设备预设引用无效')
    file = (folder / (name+'.json')).resolve()
    _require(file.parent == folder and file.stat().st_size <= 1024*1024, '设备预设文件无效')
    doc = json.loads(file.read_text(encoding='utf-8-sig'))
    _require(isinstance(doc, dict) and doc.get('name') == name, '设备预设名称不匹配')
    refs = doc.get('include', [])
    _require(isinstance(refs, list) and len(refs) <= 12, '设备预设引用异常')
    inherited = [doc['inherits']] if doc.get('inherits') else []
    out = {}
    for ref in inherited + refs:
        out.update(_machine(folder, ref, trail+(name,)))
    out.update(doc)
    return out


def _material(reference, profile, nozzle):
    # Pin only the actual PBS material fields for slot 1, including every
    # extruder variant. Unrelated cost/metadata in the installation may vary
    # only when they are not copied into the effective project.
    return filaments._extract(filaments._merge(reference, profile, nozzle), 0)


def _system(studio, machine, nozzle, reference, name):
    exe = Path(studio or '')
    _require(exe.is_absolute() and exe.name.lower() == 'bambu-studio.exe'
             and exe.is_file(), '未找到 Bambu Studio')
    folder = (exe.resolve().parent / 'resources/profiles/BBL/machine').resolve()
    actual = _machine(folder, reference['printer_settings_id'])
    _require(digest(actual) == _PINS[machine]['machine'], '本机机型预设或机器指令与已核对版本不符')
    filled = set()
    preset = filaments._local(exe, machine, name, filled=filled, fresh=True)
    _require(digest(_material(reference, preset, nozzle)) == _PINS[machine].get(name),
             '本机耗材预设与已核对版本不符')
    return preset, filled


def _strict_material(name, preset, filled):
    # The unchanged first slot and explicitly selected ABS slot already
    # exist in the pinned reference. Neither is rebuilt from missing keys.
    if name == 'Bambu ABS':
        return
    _require(preset is not None, '严格官方参数模式无法核验该耗材来源。请恢复模板默认耗材，或仅导出 STL。')
    _require(not filled, '严格官方参数模式禁止 PBS 补齐耗材缺项。请恢复模板默认耗材，或仅导出 STL。缺项：'
             + '、'.join(sorted(filled)))


def check_strict_stock(machine, nozzle, studio, name):
    """Reject unsupported material choices before replacing a task's derived file."""
    if name == 'Bambu ABS':
        return
    reference = _read(_TEMPLATES / (machine + '.json'))
    _require(digest(reference) == _PINS[machine]['baseline'], '内置参考工程校验失败，请重新安装')
    try:
        preset, filled = _system(studio, machine, nozzle, reference, name)
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError) as exc:
        raise ValueError('严格官方参数模式无法核验所选耗材，请选用内置耗材。') from exc
    _strict_material(name, preset, filled)


# This is a positive list of existing user controls, not a blacklist of
# known machine commands. Unknown settings and new Studio fields stay closed.
_CHOICES = {
    'enable_support': {'0', '1'},
    'support_on_build_plate_only': {'0', '1'},
    'support_remove_small_overhang': {'0', '1'},
    'support_critical_regions_only': {'0', '1'},
    'support_type': {'normal(auto)', 'tree(auto)', 'normal(manual)', 'tree(manual)'},
    'support_style': {'default', 'grid', 'snug', 'tree_slim', 'tree_strong',
                      'tree_hybrid', 'tree_organic'},
    'sparse_infill_pattern': slicer.PATTERNS - {'inherit'},
    'brim_type': {'auto_brim', 'no_brim', 'outer_only', 'inner_only', 'outer_and_inner'},
    'enable_prime_tower': {'1', '0'},
    'curr_bed_type': set(filaments._BEDS),
    'filament_map_mode': {'Auto For Flush', 'Manual'},
}
_INTEGERS = {
    'wall_loops': (1, 100), 'top_shell_layers': (0, 100), 'bottom_shell_layers': (0, 100),
    'support_threshold_angle': (0, 90), 'support_interface_top_layers': (0, 100),
    'support_interface_bottom_layers': (0, 100),
}
_DENSITIES = {'sparse_infill_density', 'skeleton_infill_density', 'skin_infill_density'}
_SPEEDS = {'initial_layer_speed', 'initial_layer_infill_speed', 'outer_wall_speed',
           'inner_wall_speed', 'support_speed', 'support_interface_speed'}
_WATCH = """printer_model nozzle_diameter nozzle_volume_type print_sequence curr_bed_type
filament_settings_id nozzle_temperature_initial_layer nozzle_temperature
filament_max_volumetric_speed filament_flow_ratio machine_start_gcode
machine_end_gcode change_filament_gcode machine_pause_gcode layer_change_gcode
time_lapse_gcode wrapping_detection_gcode machine_max_speed_x machine_max_speed_y
machine_max_speed_z machine_max_acceleration_travel z_hop z_hop_types
retraction_length retraction_speed layer_height wall_loops sparse_infill_density
sparse_infill_pattern enable_support support_type enable_prime_tower brim_type
brim_width initial_layer_speed initial_layer_infill_speed outer_wall_speed
inner_wall_speed support_speed support_interface_speed""".split()


def _numeric(v):
    return isinstance(v, str) and re.fullmatch(r'\d{1,4}(?:\.\d{1,5})?', v)


def _permit(k, v, reference):
    prev = reference.get(k)
    if k not in reference or type(v) is not type(prev):
        return False
    if k in _CHOICES:
        return v in _CHOICES[k]
    if k in _INTEGERS:
        lo, hi = _INTEGERS[k]
        return bool(re.fullmatch(r'\d{1,3}', v)) and lo <= int(v) <= hi
    if k in _DENSITIES:
        return bool(re.fullmatch(r'\d{1,3}%', v)) and int(v[:-1]) <= 100
    if k in _SPEEDS:
        return (len(v) == len(prev) and
                all(_numeric(x) and 0 < float(x) <= float(y) for x, y in zip(v, prev)))
    if k == 'layer_height':
        return (_numeric(v) and max(map(float, reference['min_layer_height'])) <= float(v)
                <= min(map(float, reference['max_layer_height'])))
    if k in ('support_object_xy_distance','support_top_z_distance','support_bottom_z_distance',
             'support_base_pattern_spacing','support_interface_spacing',
             'support_bottom_interface_spacing','brim_width','brim_object_gap'):
        return bool(_numeric(v))
    if k == 'different_settings_to_system':
        return (len(v) == len(prev) and all(isinstance(s, str) and len(s) <= 4096 and
                all(not key or key in reference for key in s.split(';')) for s in v))
    if k == 'filament_colour':
        return (len(v) == len(prev) and all(isinstance(s, str) and
                re.fullmatch(r'#[A-Fa-f0-9]{6}(?:[A-Fa-f0-9]{2})?', s) for s in v))
    if k in ('filament_map', 'filament_nozzle_map') and len(reference['nozzle_diameter']) == 2:
        # Only slot 1 is used and slicer._configure always remaps it explicitly.
        return (len(v) == len(prev) and v[1:] == prev[1:] and
                v[0] in (('1','2') if k == 'filament_map' else ('0','1')))
    return False


def _show(key, value, other):
    if value is None:
        return '缺失'
    if 'gcode' in key:
        return 'SHA256 ' + digest(value)[:12]
    if isinstance(value, list):
        if len(value) == 1 or value and all(x == value[0] for x in value):
            value = value[0]
        elif len(value) > 4 and isinstance(other, list) and len(value) == len(other) and other != value:
            value = ', '.join(f'[{n}] {v}' for n,(v,w) in enumerate(zip(value, other),1) if v != w)
        else:
            value = ' / '.join(map(str, value))
    value = ' '.join(str(value).split())
    return value[:76]+'…' if len(value) > 76 else value


def _row(key, before, after, source, reason):
    return dict(key=key[:90], before=_show(key, before, after), after=_show(key, after, before),
                source=source, reason=reason)


def _read(src):
    return src if isinstance(src, dict) else slicer.read_template(src)


def _decision(level, issues, changes, fields, checksum):
    return dict(level=level, print=level == 'ok', project=level != 'blocked',
                issues=issues, changes=changes, fields=fields, digest=checksum)


def audit(template, machine, nozzle, studio=None, stock=None, *, base=None, strict_official=False):
    """Inspect original unmapped settings. Never mutate the caller's template.

    'review' is a trusted project without a verified local slicing environment.
    'blocked' means no embedded preset may be exported, even for editing.
    Both print and stock estimates using Studio must honor the print flag.
    """
    changes, fields, issues = [], [], []
    checksum = ''
    try:
        _require(type(strict_official) is bool, '严格官方参数模式须为布尔值。')
        _require(machine in _PINS and type(nozzle) is int and
                 nozzle in ((1,2) if machine == 'H2D' else (1,)), '机型或喷嘴不受支持')
        trusted = _read(_TEMPLATES / (machine+'.json'))
        _require(digest(trusted) == _PINS[machine]['baseline'], '内置参考工程校验失败，请重新安装')
        actual = _read(template)
        checksum = digest(actual)
        original = _read(base) if base is not None else (trusted if stock else actual)
        _require(all(isinstance(k, str) for cfg in (original,actual) for k in cfg), '模板字段无效')

        # Validate the base independently, even if selecting a material might
        # have overwritten one of its invalid fields in the effective copy.
        rejected = []
        for k in sorted(trusted.keys() | original.keys()):
            if k in original and k in trusted and original[k] == trusted[k]:
                continue
            allowed = k in original and _permit(k, original[k], trusted)
            if not allowed:
                rejected.append(k[:60])
            changes.append(_row(k, trusted.get(k), original.get(k), '模板' if allowed else '未知',
                                '导入工程设置' if allowed else '基准以外的字段或不允许覆盖的参数'))
            if len(rejected) >= 8:
                break
        _require(not rejected, '模板与受保护基准不符，请恢复内置模板。' + '、'.join(rejected))
        if strict_official:
            _require(digest(original) == _PINS[machine]['baseline'],
                     '严格官方参数模式不允许自定义工艺，请恢复内置模板后重新排盘，或仅导出 STL。')
        _require(original['sparse_infill_density'].endswith('%'), '填充率无效')
        name = trusted['filament_settings_id'][0].split('@')[0].strip()
        if stock is not None:
            _require(isinstance(stock, dict) and stock.get('nozzle',nozzle) == nozzle
                     and stock.get('id') in filaments._NAMES, '自选耗材记录无效')
            name = stock['id']

        # Even if a newer or absent installation cannot be verified, the
        # operator may open a previously checked project without running it.
        preset, filled = None, set()
        problem = '未找到 Bambu Studio，无法比对本机机型与耗材预设。'
        if studio:
            try:
                preset, filled = _system(studio, machine, nozzle, trusted, name)
            except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError) as exc:
                problem = ('本机系统机型或耗材与已核对的 02.09.01.70 预设不符或无法读取。'
                           '请复核本机 Bambu Studio 配置。')
        if preset is None:
            issues.append(problem)

        approved, source = original, '模板'
        if stock is not None:
            if strict_official:
                _strict_material(name, preset, filled)
            # The release also provides a verified offline ABS slot. Never
            # trust the arbitrary second slot of an imported project.
            if name == 'Bambu ABS':
                approved = filaments._merge(original, filaments._extract(trusted, 1), nozzle)
            elif preset is not None:
                approved = filaments._merge(original, preset, nozzle)
                source = '官方'
            else:
                saved = filaments._extract(actual, 0)
                _require(digest(saved) == _PINS[machine].get(name), '无法验证选定耗材，请恢复模板或重新选择耗材')
                approved = filaments._merge(original, saved, nozzle)
            for k in sorted(original):
                if original[k] != approved[k] or (k in filled and source == '官方'):
                    fallback = k in filled and source == '官方'
                    reason = ('耗材预设缺项，PBS 沿用辅助风扇值' if k == 'optional_cooling_fan_speed'
                              else '耗材预设缺项，PBS 格式兼容补值') if fallback else '手动选择兼容耗材'
                    changes.append(_row(k, original[k], approved[k], '建议' if fallback else source, reason))

        mismatches = [k for k in sorted(approved.keys() | actual.keys())
                      if k not in approved or k not in actual or actual[k] != approved[k]]
        for k in mismatches[:8]:
            changes.append(_row(k, approved.get(k), actual.get(k), '未知', '实际导出参数与复算值不符'))
        _require(not mismatches, '实际导出参数与复算值不符，请重新选择耗材或恢复模板。' +
                 '、'.join(k[:60] for k in mismatches[:8]))
        active = filaments._extract(approved, 0)
        filaments._check_material(approved, active, nozzle)

        # A saved project can have different inactive high-flow slots. The
        # signed Standard drive is enforced for both template and selected tool.
        bed = filaments._BEDS[approved['curr_bed_type']] + '_plate_temp'
        keys = list(_WATCH) + [bed, bed+'_initial_layer']
        for key in keys:
            value = approved[key]
            origin, reason = '模板', '战队参考工程'
            if original[key] != trusted[key]:
                reason = '导入工程设置'
            if key in active:
                value = active[key][0]
                if stock:
                    origin, reason = source, '手动选择兼容耗材'
                if key in filaments._VARIANTS:
                    index = active['filament_extruder_variant'].index('Direct Drive Standard')
                    value = active[key][index]
                    reason += ' · 标准流量'
            elif preset and ('gcode' in key or key.startswith('machine_max_') or
                             key in ('z_hop','z_hop_types','retraction_length','retraction_speed',
                                     'printer_model','nozzle_diameter')):
                origin, reason = '官方', '本机系统机型预设已核对'
            elif key in _SPEEDS and isinstance(value, list):
                ids = zip(approved['print_extruder_id'],approved['printer_extruder_variant'])
                index = next(i for i,pair in enumerate(ids) if pair == (str(nozzle),'Direct Drive Standard'))
                value = value[index]
                reason += ' · 标准流量'
            fields.append(_row(key, value, value, origin, reason))
        return _decision('review' if issues else 'ok', issues, changes, fields, checksum)
    except (TypeError, ValueError, OSError, KeyError, IndexError, RuntimeError, OverflowError,
            StopIteration, zipfile.BadZipFile) as exc:
        reason = str(exc)[:220] if type(exc) is ValueError else '模板、耗材或设备预设无法完整核对'
        return _decision('blocked', [reason or '模板参数校验失败'], changes, fields, checksum)
