"""Per-object first-layer / mid-print risk review. No global profile mutations.

Source for brim range, initial-layer guidance and the overhang check:
https://wiki.bambulab.com/zh/filament-acc/filament/print-quality/spaghetti
Geometry thresholds and post-first-layer speed caps are local heuristics.
They do not measure adhesion or predict a probability. Studio handles first-layer
speeds globally even when an object-level key survives a 3MF round trip.
"""
import math
from collections import defaultdict
import layout
import machines
import slicer


# Speed arrays include variants for both H2D nozzles. A scalar object override
# can round-trip in Studio's XML without changing the actual toolpath.
_SPEEDS = {
    'outer_wall_speed': ('外墙', 100),
    'inner_wall_speed': ('内墙', 150),
    'support_speed': ('支撑', 75),
    'support_interface_speed': ('支撑接触面', 40),
}


def _speed(cfg, key, nozzle):
    """Return lowered per-variant speeds only for the selected nozzle."""
    values, ids = cfg.get(key), cfg.get('print_extruder_id')
    if not isinstance(values, list) or not isinstance(ids, list) or len(ids) != len(values):
        return None
    try:
        speeds = [float(v) for v in values]
    except (ValueError, TypeError):
        return None
    if not all(math.isfinite(v) and v > 0 for v in speeds):
        return None
    cap = _SPEEDS[key][1]
    limited = [str(cap) if str(i) == str(nozzle) and v > cap else str(old)
               for v, i, old in zip(speeds, ids, values)]
    return ','.join(limited) if limited != list(map(str, values)) else None


def export_options(item, cfg, nozzle):
    """Narrow allowlist for object metadata; never pass through arbitrary fields."""
    if cfg.get('pbs_geometry_only'):
        raise ValueError('仅几何模式不允许写入防炒面工艺。')
    opts = item['guard']
    if not isinstance(opts, dict):
        raise ValueError('防炒面参数格式错误，请重新排盘。')
    allowed = {k: value for k in _SPEEDS if (value := _speed(cfg, k, nozzle))}
    if item.get('support','inherit') == 'inherit':
        allowed['enable_support'] = '1'
        allowed['support_type'] = 'normal(auto)'
    if 'brim_type' in opts or 'brim_width' in opts:
        if opts.get('brim_type') != 'outer_only' or opts.get('brim_width') not in ('5','6','7','8'):
            raise ValueError('防炒面外沿参数无效，请重新排盘。')
        allowed.update(brim_type='outer_only', brim_width=opts['brim_width'])
    if any(k not in allowed or allowed[k] != v for k, v in opts.items()):
        raise ValueError('防炒面参数与喷嘴、支撑或模板不匹配，请重新排盘。')
    return opts.copy()


def _room(item, tray, limits, cfg):
    """Reserve space on both objects. Supports require a separate sliced check."""
    left, right, depth, _ = limits
    x, y = item['x'], item['y']
    a, b = item['w']/2, item['d']/2
    border = min(x-a-left, right-x-a, y-b, depth-y-b)
    for x0, y0, x1, y1 in getattr(limits, 'excluded', ()):
        # Brim can extend in both axes around the placed footprint.
        border = min(border, max(x0-x-a, x-a-x1, y0-y-b, y-b-y1))
    def distance(other):
        if other.get('nestedIn') and other.get('nestedIn') == item.get('id'):
            return other['nestGap']
        if item.get('nestedIn') and item.get('nestedIn') == other.get('id'):
            return item['nestGap']
        return max(abs(other['x']-x)-other['w']/2-a, abs(other['y']-y)-other['d']/2-b)
    gap = min((distance(other) for other in tray if other is not item), default=math.inf)
    template_width = _positive(cfg.get('brim_width'), 5) if cfg.get('brim_type') != 'no_brim' else 0
    extra = _positive(cfg.get('brim_object_gap'), .1)
    # Leave at least 1 mm to the bed edge and 2 mm between nominal brim extents.
    return math.floor(min(border-1-extra, gap/2-1-extra, gap-template_width-2-2*extra) + 1e-6)


def _positive(value, default):
    try:
        value = float(value)
        return value if math.isfinite(value) and value >= 0 else default
    except (TypeError, ValueError):
        return default


def _profile(template, machine, nozzle):
    cfg = slicer.read_template(template)
    if cfg['printer_model'] != 'Bambu Lab '+machine:
        raise ValueError('机型和打印模板不匹配。')
    limits = layout.limits(machine, nozzle)
    return cfg, limits


def _review(samples, cfg, machine, nozzle, support, room=None, *, strict_official=False):
    """Merge risk drivers across all copies, not just the first pose."""
    geometry_only = bool(cfg.get('pbs_geometry_only'))
    diameters = cfg.get('nozzle_diameter')
    if not isinstance(diameters, list) or len(diameters) < nozzle:
        raise ValueError('当前工具的喷嘴直径未确定。')
    diameter = _positive(diameters[nozzle-1], None)
    machines.validate(machine, nozzle, diameter)
    filament = '' if geometry_only else str((cfg.get('filament_type') or [''])[0]).upper()
    shrink = filament.split('-')[0] in {'ABS','ASA','PC','PA','PA6','PA12','PPA'}
    material = '未核验' if geometry_only else str(cfg['filament_settings_id'][0]).split('@')[0].strip()
    reasons, tips, changes, options = [], [], [], {}
    worst = None
    requested_brim = 0
    tall = support_needed = broad_overhang = False
    for n, f in samples:
        height = f['height']
        width = min(f['span'])
        area, overhang = f['area'], f['overhang']
        ratio = height / max(diameter, width)
        severity, triggers = 0, {}
        if not f['flat'] or area <= 0:
            severity = 2
            triggers['contact'] = '仅点或线接触，优先换面朝下'
        else:
            if not f['stable'] or f['margin'] < max(diameter, height*.05):
                severity = 2
                triggers['margin'] = '重心投影靠近或超出底面支承边缘'
            if area < (25*diameter)**2 or width < 10*diameter:
                severity = max(severity, 2 if area < (12*diameter)**2 else 1)
                triggers['area'] = f'贴床面积 {area:.1f} mm²，短边跨度 {width:.1f} mm'
            if ratio >= 3 and height >= 15:
                severity = max(severity, 2 if ratio >= 5 else 1)
                triggers['height'] = f'细高结构，高度为接触短边的 {ratio:.1f} 倍'
                tall = True
            if shrink or (max(f['span']) >= 120 and height <= 12):
                severity = max(severity, 1)
                triggers['warp'] = '高收缩耗材，边角易翘起' if shrink else '大跨度薄板，注意边角翘起'
            if triggers:
                requested_brim = max(requested_brim, 8 if severity == 2 else 6 if shrink else 5)
        if overhang >= max(15, area*.08):
            severity = max(severity, 2 if overhang >= max(80, area*.5) else 1)
            triggers['overhang'] = f'陡悬垂候选面约 {overhang:.1f} mm²，需核对桥接与支撑'
            support_needed = True
            broad_overhang |= overhang >= max(250, area*.5)
        if worst is None or (severity, len(triggers)) > worst[:2]:
            worst = severity, len(triggers), n, f
        for key, trigger in triggers.items():
            message = f'第 {n} 件 · {trigger}' if len(samples) > 1 else trigger
            reasons.append((severity, key, message))
    level, _, n, f = worst
    if len(samples) > 1:
        tips.append(f'检查了 {len(samples)} 件，重点复核第 {n} 件。' +
                    ('' if geometry_only or strict_official else '确认后同款全部实例使用相同参数。'))
    # Keep the worst report for each cause rather than repeating 300 copies.
    distinct = {}
    for _, key, message in sorted(reasons, key=lambda r:-r[0]):
        distinct.setdefault(key, message)
    reasons = list(distinct.values()) or ['当前几何未触发明显风险，建议沿用原参数。']

    def lower_speed(key):
        value = _speed(cfg, key, nozzle)
        if value:
            options[key] = value
            label, limit = _SPEEDS[key]
            changes.append(f'非首层{label}速度上限 {limit} mm/s')

    if geometry_only:
        if not level:
            reasons = ['当前几何未触发明显风险。']
        tips.append('仅检查几何。无法验证支撑、Brim 和材料，请在 Bambu Studio 中按实际机型核对。')
    elif strict_official:
        tips.append('严格官方参数模式仅报告风险。请核对朝向、贴床和支撑，不写入 PBS 防炒面参数。')
    elif requested_brim:
        mode = cfg.get('brim_type','auto_brim')
        prev = _positive(cfg.get('brim_width'), 5)
        width = min(room, requested_brim) if room is not None else requested_brim
        if mode not in ('auto_brim','no_brim','outer_only'):
            tips.append('模板已有专用 Brim，保留原类型并检查边距。')
        elif mode == 'outer_only' and prev >= width:
            tips.append(f'保留模板外侧 Brim {prev:g} mm，切片后核对实际间距。')
        elif width < 5:
            tips.append('边距或件间距不足以加 5 mm 外侧 Brim，请增大间距后重新排盘。')
        else:
            options.update(brim_type='outer_only', brim_width=str(width))
            changes.append(f'仅外侧 Brim，宽 {width} mm')
            tips.append('Brim 会增加耗材，切片后检查外沿与支撑间距。')
    if tall and not (geometry_only or strict_official):
        lower_speed('outer_wall_speed')
        lower_speed('inner_wall_speed')
        tips.append('可换用更宽的底面或在 Bambu Studio 手绘加固支撑。')
    if support_needed and not (geometry_only or strict_official):
        if support == 'off':
            tips.append('此款已手动关闭支撑，保留设置。请核对悬垂能否桥接或自行开启支撑。')
        else:
            heading = str(cfg.get('support_type',''))
            if support == 'inherit':
                if str(cfg.get('enable_support')) == '0':
                    options['enable_support'] = '1'
                    changes.append('开启支撑')
                if heading.endswith('(manual)'):
                    tips.append('模板采用手动支撑，请在 Bambu Studio 补画支撑或改用自动支撑。')
                elif (broad_overhang and heading == 'tree(auto)' and
                      cfg.get('support_style','default') == 'default'):
                    options['support_type'] = 'normal(auto)'
                    changes.append('改用普通自动支撑')
            lower_speed('support_speed')
            lower_speed('support_interface_speed')
            tips.append('切片后核对支撑落点、悬垂降速和冷却，留意封闭腔内无法取出的支撑。')
    tips.append('核对实际打印板，清洁板面，检查热床调平和耗材干燥情况。')
    if level and not (geometry_only or strict_official):
        tips.append('首层若粘附不稳，可在 Bambu Studio 将首层外墙降至 ≤30、填充 ≤60 mm/s。此为整盘设置，不会自动改动。')
    return dict(level=('low','medium','high')[level], reasons=reasons, tips=tips, changes=changes,
                options=options, enabled=False, area=f['area'], height=f['height'], copy=n,
                machine=machine, nozzle=nozzle, material=material, geometryOnly=geometry_only, strict_official=strict_official,
                bed='未核验' if geometry_only else cfg.get('curr_bed_type',''),
                overhang=f['overhang'], preview=room is None)


def preview(part, template, machine, nozzle, *, strict_official=False):
    """First-copy, pre-packing assessment; no overrides are written."""
    cfg, limits = _profile(template, machine, nozzle)
    faces = part.get('faces') or {}
    if not faces:
        raise ValueError('请先完成零件分析，再检查贴床风险。')
    pose = part.get('poses',{}).get('1',{})
    face = pose.get('face', part.get('orientation','auto'))
    if face == 'auto':
        down = layout._automatic_down(faces, [faces[a]['height'] for a in 'XYZ'], limits)
    else:
        down = layout.opposite(face)
    r = _review([(1,faces[down])], cfg, machine, nozzle, part.get('support','inherit'), strict_official=strict_official)
    if any(a % 360 for a in pose.get('rotation',[])[:2]):
        r.update(level='medium', changes=[], options={}, tips=r['tips'] if r['geometryOnly'] else [],
                 reasons=['首件有自定义倾角。上方数据仅对应倾斜前的基准面，请排盘后用实际贴床面复核。'])
    r['tips'].insert(0, '按首件基准面初评。排盘后按实际几何、朝向及间距复核。')
    return r


def assess(plates, template, machine, nozzle, *, strict_official=False):
    """Review placed meshes after each successful plan or change of pose."""
    cfg, limits = _profile(template, machine, nozzle)
    groups = defaultdict(list)
    margins, supports = {}, {}
    for tray in plates['trays']:
        for item in tray:
            item.pop('guard', None)
            pid = item['part']
            f = plates['faces'][pid][layout.opposite(item['face'])]
            if any(a % 360 for a in item.get('rotation',[])[:2]):
                # A tilted copy no longer rests on its original principal face.
                f = layout.faces(item['path'])['-Z']
            groups[pid].append((item.get('copy',1), f))
            if strict_official or cfg.get('pbs_geometry_only'):
                margins[pid] = 0
            else:
                margins[pid] = min(margins.get(pid,8), _room(item, tray, limits, cfg))
            supports[pid] = item.get('support','inherit')
    risks={pid:_review(group, cfg, machine, nozzle, supports[pid], margins[pid], strict_official=strict_official)
           for pid, group in groups.items()}
    for r in risks.values():
        r['proposals']=proposals(r['options'], cfg, nozzle)
        r['selected']=[]
    return risks


def proposals(opts, cfg, nozzle):
    """Keep Brim type and width together, but never bundle unrelated changes."""
    out=[]
    def add(key,title,old,new,why):
        out.append(dict(key=key,title=title,before=str(old),after=str(new),reason=why,source='建议'))
    if 'brim_width' in opts:
        add('brim','外侧 Brim',str(cfg.get('brim_type'))+' / '+str(cfg.get('brim_width'))+' mm',
            '仅外侧 '+opts['brim_width']+' mm','拓竹排障指南建议 5–8 mm，具体宽度由 PBS 按几何与间距估算。')
    for k,(label,limit) in _SPEEDS.items():
        if k in opts:
            old=sorted({float(v) for v,n in zip(cfg[k],cfg['print_extruder_id'])
                        if int(n)==nozzle and float(v)>limit})
            add(k,'非首层'+label,' / '.join(f'{v:g}' for v in old)+' mm/s',f'上限 {limit} mm/s',
                'PBS 经验限速，只下调所选喷嘴超限档位。未经机料组合实测。')
    if 'enable_support' in opts:
        add('enable_support','支撑','关闭','开启','检测到悬垂候选面。请核对桥接、支撑落点与可拆除性。')
    if 'support_type' in opts:
        add('support_type','支撑类型',cfg.get('support_type'),'普通自动','较大悬垂的几何建议。必要时另行绘制支撑。')
    return out


def apply_fields(plates, selections):
    risks=plates['risks']
    if not isinstance(selections,dict) or not selections.keys() <= risks.keys():
        raise ValueError('调整对象失效，请重新检查。')
    decisions={}
    for pid,r in risks.items():
        chosen=selections.get(pid,[])
        if chosen and r.get('strict_official'):
            raise ValueError('严格官方参数模式不允许应用防炒面建议。')
        available={f['key'] for f in r['proposals']}
        if not isinstance(chosen,list) or not all(isinstance(k,str) and k in available for k in chosen):
            raise ValueError('调整选项失效，请重新检查。')
        keys=set(chosen)
        if 'support_type' in keys and 'enable_support' in available and 'enable_support' not in keys:
            raise ValueError('请先启用支撑再更改支撑类型。')
        if 'brim' in keys:keys.update(('brim_type','brim_width'))
        decisions[pid]={k:v for k,v in r['options'].items() if k in keys}
    for tray in plates['trays']:
        for it in tray:
            opts=decisions[it['part']]
            if opts:it['guard']=opts.copy()
            else:it.pop('guard',None)
    for pid,r in risks.items():
        r['selected']=list(dict.fromkeys(selections.get(pid,[])))
        r['enabled']=bool(decisions[pid])
        r['applied']=[p['title']+' → '+p['after'] for p in r['proposals'] if p['key'] in r['selected']]


def apply(plates, guard_ids):
    """Accept only IDs. Option values come from the latest server-side review."""
    if not plates or 'risks' not in plates:
        raise ValueError('请先排盘并复核防炒面建议。')
    risks = plates['risks']
    if not isinstance(guard_ids, list) or not all(isinstance(i,str) and i in risks
                                                 and not risks[i].get('strict_official')
                                                 and risks[i]['options'] for i in guard_ids):
        raise ValueError('防炒面方案已变化，请重新核对零件。')
    chosen = set(guard_ids)
    for tray in plates['trays']:
        for item in tray:
            if item['part'] in chosen:
                item['guard'] = risks[item['part']]['options'].copy()
            else:
                item.pop('guard',None)
    for pid,r in risks.items():
        r['enabled'] = pid in chosen
