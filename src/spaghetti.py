"""Per-object first-layer / mid-print risk review. No global profile mutations.

Source for brim range, initial-layer guidance and the overhang check:
https://wiki.bambulab.com/zh/filament-acc/filament/print-quality/spaghetti
Geometry thresholds and post-first-layer speed caps are local heuristics.
They do not measure adhesion or predict a probability. Studio handles first-layer
speeds globally even when an object-level key survives a 3MF round trip.
"""
import math
from collections import defaultdict
import guard_limits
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


def _speed(cfg, key, nozzle, ceiling=math.inf):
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
    cap = min(_SPEEDS[key][1], ceiling)
    limited = [str(cap) if str(i) == str(nozzle) and v > cap else str(old)
               for v, i, old in zip(speeds, ids, values)]
    return ','.join(limited) if limited != list(map(str, values)) else None


def _dimensions(item):
    """Older direct callers may supply only a placed STL, without cached bounds."""
    if all(k in item for k in ('w', 'd', 'size')):
        return item
    import trimesh
    size = trimesh.load_mesh(item['path'], file_type='stl').extents.tolist()
    return dict(item, w=size[0], d=size[1], size=size)


def export_options(item, cfg, nozzle, tray=None):
    """Narrow allowlist for object metadata; never pass through arbitrary fields."""
    if cfg.get('pbs_geometry_only'):
        raise ValueError('仅几何模式不允许写入防炒面工艺。')
    opts = item['guard']
    if not isinstance(opts, dict):
        raise ValueError('防炒面参数格式错误，请重新排盘。')
    limits = guard_limits.envelope(cfg, cfg['printer_model'].removeprefix('Bambu Lab '), nozzle)
    if tray is not None:
        at = next((i for i, other in enumerate(tray) if other is item), None)
        if at is None:
            raise ValueError('防炒面对象已变化，请重新排盘。')
        tray = [_dimensions(p) for p in tray]
        item = tray[at]
    if not (guard_limits.inside_xy(item, limits) and 0 < item['size'][2] <= limits[3]
            and _nominal(cfg)):
        raise ValueError('当前零件的空间或高度无法核验，请重新排盘。')
    caps, _ = guard_limits.speed_envelope(cfg, nozzle)
    allowed = {k: value for k in _SPEEDS if k in caps and (value := _speed(cfg, k, nozzle, caps[k]))}
    if item.get('support','inherit') == 'inherit':
        allowed['enable_support'] = '1'
        allowed['support_type'] = 'normal(auto)'
    if 'brim_type' in opts or 'brim_width' in opts:
        if opts.get('brim_type') != 'outer_only' or opts.get('brim_width') not in ('5','6','7','8'):
            raise ValueError('防炒面外沿参数无效，请重新排盘。')
        if tray is None or int(opts['brim_width']) > _room(item, tray, limits, cfg, verify=True):
            raise ValueError('外侧 Brim 与打印边界、禁区或相邻件余量不足，请重新排盘。')
        allowed.update(brim_type='outer_only', brim_width=opts['brim_width'])
    if any(k not in allowed or allowed[k] != v for k, v in opts.items()):
        raise ValueError('防炒面参数与喷嘴、支撑或模板不匹配，请重新排盘。')
    return opts.copy()


def _nominal(cfg):
    """The placed mesh does not include a raft, sequential clearance or scaling."""
    return (cfg.get('print_sequence') == 'by layer'
            and _positive(cfg.get('raft_layers'), None) == 0
            and _positive(cfg.get('xy_contour_compensation'), None) == 0
            and str((cfg.get('filament_shrink') or [''])[0]) == '100%')


def _room(item, tray, limits, cfg, *, verify=False):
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
            host, child = item, other
        elif item.get('nestedIn') and item.get('nestedIn') == other.get('id'):
            host, child = other, item
        else:
            return max(abs(other['x']-x)-other['w']/2-a, abs(other['y']-y)-other['d']/2-b)
        reserve = _positive(child.get('nestGap'), 0)
        if verify:
            import nesting
            # Export STLs already contain the placement turn.
            if not nesting.separated(dict(host, turn=False), child, reserve):
                return 0
        return reserve
    gap = min((distance(other) for other in tray if other is not item), default=math.inf)
    template_width = _positive(cfg.get('brim_width'), None) if cfg.get('brim_type') != 'no_brim' else 0
    extra = _positive(cfg.get('brim_object_gap'), None)
    if extra is None or template_width is None:
        return 0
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
    limits = guard_limits.envelope(cfg, machine, nozzle, review=True)
    return cfg, limits


def _review(samples, cfg, machine, nozzle, support, room=None, *, strict_official=False,
            xy=None, max_height=None, limits=None):
    """Merge risk drivers across all copies, not just the first pose."""
    geometry_only = bool(cfg.get('pbs_geometry_only'))
    diameters = cfg.get('nozzle_diameter')
    if not isinstance(diameters, list) or len(diameters) < nozzle:
        raise ValueError('当前工具的喷嘴直径未确定。')
    diameter = _positive(diameters[nozzle-1], None)
    machines.validate(machine, nozzle, diameter)
    limits = limits or guard_limits.envelope(cfg, machine, nozzle, review=True)
    highest = max(max_height or 0, max(f['height'] for _, f in samples))
    z_ok = 0 < highest <= limits[3]
    caps, basis = guard_limits.speed_envelope(cfg, nozzle)
    checks = dict(placed=room is not None, xy=xy, z=z_ok, maxZ=highest, limitZ=limits[3],
                  speed=True if caps else None, speedBasis=basis)
    advisory = []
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
        if key not in caps:
            return
        value = _speed(cfg, key, nozzle, caps[key])
        if value:
            options[key] = value
            label, limit = _SPEEDS[key]
            changes.append(f'非首层{label}速度上限 {min(limit, caps[key])} mm/s')

    def advise(key, title, before, after, reason, source='拓竹指南 · 只读'):
        advisory.append(dict(key=key, title=title, before=before, after=after,
                             reason=reason, source=source))

    valid = z_ok and xy is not False
    if not valid:
        level = 2
        reasons = [msg for msg in reasons if not msg.startswith('当前几何未触发')]
        if not z_ok:
            reasons.insert(0, f'最高件 {highest:g} mm 不在当前喷嘴限高 {limits[3]:g} mm 内。')
        if xy is False:
            reasons.insert(0, '有实例超出当前喷嘴可达范围或进入打印禁区。')
        advise('bounds', '打印空间', '越界', '换面或重新排盘',
               '先解决所有副本的空间问题，再复核对策。', '机型与喷嘴 · 只读')
    elif getattr(limits, 'incomplete', False):
        valid = False
        checks.update(xy=None, z=None, limitZ=None)
        advise('bounds', '打印空间', '预设不完整', '核对机型和喷嘴',
               '仅有机型标称范围，无法确认当前预设的可达区域、禁区及限高。', '预设 · 只读')
    elif not geometry_only and not _nominal(cfg):
        valid = False
        checks.update(xy=None, z=None)
        advise('bounds', '打印空间', '待核验', '切片复核',
               '请核对筏层、轮廓补偿、材料缩放或逐件打印对实际空间的影响。', '预设 · 只读')

    writable = valid and not (geometry_only or strict_official)

    if geometry_only:
        if not level:
            reasons = ['当前几何未触发明显风险。']
        tips.append('仅检查几何。无法验证支撑、Brim 和材料，请在 Bambu Studio 中按实际机型核对。')
    elif strict_official:
        tips.append('严格官方参数模式只显示建议，保留当前工艺。')
    if requested_brim and valid and not geometry_only:
        mode = cfg.get('brim_type')
        prev = _positive(cfg.get('brim_width'), None)
        width = min(room, requested_brim) if room is not None else requested_brim
        if prev is None or _positive(cfg.get('brim_object_gap'), None) is None:
            tips.append('Brim 宽度或间隙未核验，请在切片后检查外沿。')
        elif mode not in ('auto_brim','no_brim','outer_only'):
            tips.append('模板已有专用 Brim，保留原类型并检查边距。')
        elif width < 5:
            tips.append('边距或件间距不足以加 5 mm 外侧 Brim，请增大间距后重新排盘。')
        elif mode == 'outer_only' and prev >= width:
            if room is not None and prev > room:
                tips.append('原外侧 Brim 可能超出可用余量，请增大间距后切片复核。')
            else:
                tips.append(f'保留模板外侧 Brim {prev:g} mm，切片后核对实际间距。')
        elif strict_official:
            upper = 8 if room is None else min(8, room)
            advise('brim', '外侧 Brim', f'{mode} / {prev:g} mm',
                   '5 mm' if upper == 5 else f'5–{upper} mm',
                   '排盘后再核对外沿空间。' if room is None else
                   '已按所有副本的边界、禁区与间距收窄范围。切片后复核支撑落点。')
        else:
            options.update(brim_type='outer_only', brim_width=str(width))
            changes.append(f'仅外侧 Brim，宽 {width} mm')
            tips.append('Brim 会增加耗材，切片后检查外沿与支撑间距。')
    if tall and writable:
        lower_speed('outer_wall_speed')
        lower_speed('inner_wall_speed')
        tips.append('可换用更宽的底面或在 Bambu Studio 手绘加固支撑。')
    if support_needed and writable:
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
    if level and valid:
        if not writable and (requested_brim or tall or 'contact' in distinct):
            advise('pose', '贴床', '当前朝向', '优先选择宽底面', '检查重心、底面接触和板面清洁度。')
        if support_needed and not writable:
            advise('support', '悬垂', '已手动关闭支撑' if support == 'off' else '当前支撑',
                   '复核桥接与支撑落点', '核对悬垂降速、冷却和支撑的可拆除性。')
        if not caps:
            advise('speed', '速度', '待核验', '检查首层与悬垂降速', basis, '预设 · 只读')
        else:
            for key, label, target in (('initial_layer_speed', '首层外墙', 30),
                                       ('initial_layer_infill_speed', '首层填充', 60)):
                current = sorted(set(guard_limits.speeds(cfg, nozzle, key)))
                limit = min(target, caps[key])
                if max(current) > limit:
                    before = ' / '.join(f'{v:g}' for v in current) + ' mm/s'
                    advise(key, label + '（整盘）', before, f'≤ {limit} mm/s',
                           '粘附不足时在 Bambu Studio 复核。只降低超限档位，保留更慢设置。')
        tips.append('支撑、外沿与实际走线需切片后复核，几何检查不能排除碰撞。')
    return dict(level=('low','medium','high')[level], reasons=reasons, tips=tips, changes=changes,
                options=options, advisory=advisory, checks=checks, enabled=False, area=f['area'], height=f['height'], copy=n,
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
    r = _review([(1,faces[down])], cfg, machine, nozzle, part.get('support','inherit'),
                strict_official=strict_official, limits=limits)
    if any(a % 360 for a in pose.get('rotation',[])[:2]):
        r['checks'].update(z=None, maxZ=None)
        r.update(level='medium', changes=[], options={}, advisory=[], tips=r['tips'] if r['geometryOnly'] else [],
                 reasons=['首件有自定义倾角。上方数据仅对应倾斜前的基准面，请排盘后用实际贴床面复核。'])
    r['tips'].insert(0, '按首件基准面初评。排盘后按实际几何、朝向及间距复核。')
    return r


def assess(plates, template, machine, nozzle, *, strict_official=False):
    """Review placed meshes after each successful plan or change of pose."""
    cfg, limits = _profile(template, machine, nozzle)
    groups = defaultdict(list)
    margins, supports, xy, heights = {}, {}, {}, {}
    for tray in plates['trays']:
        for item in tray:
            item.pop('guard', None)
            pid = item['part']
            f = plates['faces'][pid][layout.opposite(item['face'])]
            if any(a % 360 for a in item.get('rotation',[])[:2]):
                # A tilted copy no longer rests on its original principal face.
                f = layout.faces(item['path'])['-Z']
            groups[pid].append((item.get('copy',1), f))
            xy[pid] = xy.get(pid, True) and guard_limits.inside_xy(item, limits)
            heights[pid] = max(heights.get(pid, 0), item['size'][2])
            if cfg.get('pbs_geometry_only') or not xy[pid]:
                margins[pid] = 0
            else:
                margins[pid] = min(margins.get(pid,8), _room(item, tray, limits, cfg))
            supports[pid] = item.get('support','inherit')
    risks={pid:_review(group, cfg, machine, nozzle, supports[pid], margins[pid],
                       strict_official=strict_official, xy=xy[pid], max_height=heights[pid], limits=limits)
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
    for k,(label,_) in _SPEEDS.items():
        if k in opts:
            adjusted=[(float(v),float(after)) for v,n,after in zip(cfg[k],cfg['print_extruder_id'],opts[k].split(','))
                      if int(n)==nozzle and float(v)>float(after)]
            old=sorted({before for before,_after in adjusted})
            limit=max(after for _before,after in adjusted)
            add(k,'非首层'+label,' / '.join(f'{v:g}' for v in old)+' mm/s',f'上限 {limit:g} mm/s',
                'PBS 经验限速已按当前预设与耗材流量收窄，只下调所选喷嘴超限档位。未经机料组合实测。')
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
