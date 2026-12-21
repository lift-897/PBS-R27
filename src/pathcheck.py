"""Inspect temporary Studio paths. No result authorizes a printer file.

Extrusion footprints are checked per layer. A separate, incomplete geometric
screen compares linear non-deposition moves against already deposited lines.
It never models the physical tool envelope, startup, purge, or print warping.
"""
from collections import Counter, defaultdict
from functools import cached_property
from io import BytesIO
import math

import numpy as np
import shapely
import machines


# This is a local reminder threshold, not a printer specification.
_REVIEW_MM = 5.
_ROLE = {'model': '模型', 'support': '支撑', 'brim': 'Brim'}
_BEGIN = b'; start printing object, unique label id: '
_END = b'; stop printing object'
_ID = b'; OBJECT_ID: '
_MODEL = {b'Inner wall', b'Outer wall', b'Overhang wall', b'Sparse infill',
          b'Internal solid infill', b'Top surface', b'Bottom surface', b'Ironing',
          b'Bridge', b'Internal bridge', b'Gap infill', b'Floating vertical shell',
          b'Skin infill', b'Skeleton infill', b'Perimeter', b'External perimeter'}


class _Traces:
    """Segments with the same owner, path role and extrusion radius."""
    def __init__(self, label, role, radius, segments):
        self.label = label
        self.role = role
        self.r = radius
        self.coords = np.asarray(segments).reshape(-1, 2, 2)
        points = self.coords.reshape(-1, 2)
        self.x0, self.y0 = points.min(axis=0) - radius
        self.x1, self.y1 = points.max(axis=0) + radius

    @cached_property
    def lines(self):
        return shapely.linestrings(self.coords)

    @cached_property
    def index(self):
        return shapely.STRtree(self.lines)

    def gap(self, other):
        # For a fixed pair of widths the minimum deposited edge distance is
        # the minimum segment distance minus the two half widths.
        if len(self.coords) < len(other.coords):
            return other.gap(self)
        _, dist = self.index.query_nearest(other.lines, all_matches=False, return_distance=True)
        return float(dist.min()) - self.r - other.r


def _layer(index, groups, names, limits, zones):
    left, right, top, _ = limits
    traces = []
    contact = set()
    for (owner, role, radius), segments in groups.items():
        t = _Traces(names[owner], role, radius, segments)
        if t.x0 < left-1e-6 or t.x1 > right+1e-6 or t.y0 < -1e-6 or t.y1 > top+1e-6:
            raise ValueError(f'第 {index} 层 {t.label} 的{_ROLE[role]}挤出路径超出当前喷嘴打印范围。')
        for zone in zones:
            x0, y0, x1, y1 = zone.bounds
            if t.x1 < x0 or t.y1 < y0 or t.x0 > x1 or t.y0 > y1:
                continue
            # The bounding box may span a keep-out without any deposition in it.
            if np.any(shapely.distance(t.lines, zone) <= t.r + 1e-6):
                raise ValueError(f'第 {index} 层 {t.label} 的{_ROLE[role]}挤出路径进入打印禁区。')
        if role != 'brim':
            contact.add(owner)
        traces.append(t)
    if index == 1 and names.keys() != contact:
        missing = '、'.join(names[k] for k in names if k not in contact)
        raise ValueError('未验证首层模型或支撑的挤出路径，请检查贴床面：' + missing[:160])
    if not contact:
        raise ValueError(f'第 {index} 层缺少可验证的模型或支撑挤出路径。')
    if len(groups) == 1:
        return math.inf, []
    # Upper layers only need overlap checks. The first layer needs its actual
    # nearest pair even for nested objects whose bounding boxes overlap.
    limit = math.inf if index == 1 else 0.
    nearest = []
    traces.sort(key=lambda t: t.x0)
    for i, a in enumerate(traces):
        for j in range(i+1, len(traces)):
            b = traces[j]
            if b.x0 - a.x1 >= limit:
                break
            if a.label == b.label or b.y0 - a.y1 >= limit or a.y0 - b.y1 >= limit:
                continue
            gap = a.gap(b)
            if gap < -1.e-6:
                raise ValueError(f'第 {index} 层 {a.label}（{_ROLE[a.role]}）与 '
                                 f'{b.label}（{_ROLE[b.role]}）的挤出范围重叠，请增大间距或重新排盘。')
            if gap < limit:
                limit, nearest = max(0., gap), [a.label, b.label]
    return limit, nearest


def _number(token):
    try:
        n = float(token)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError('无法读取切片路径的数值。') from exc
    if not math.isfinite(n):
        raise ValueError('挤出路径包含非有限数值。')
    return n


class _Deposits:
    """One layer of variable-width beads in chronological order."""
    def __init__(self, layer, entries):
        self.layer = layer
        self.top = max(e[0] for e in entries)
        self.labels = [e[1:3] for e in entries]
        self.radii = np.asarray([e[3] for e in entries])
        self.radius = float(self.radii.max())
        self.lines = shapely.linestrings(np.asarray([e[4] for e in entries]).reshape(-1,2,2))
        self.index = shapely.STRtree(self.lines)

    def contact(self, start, end, limit):
        # Clip at the observed highest deposition Z, not a made-up safe Z-hop.
        # Treat a pure descent (or the end of a diagonal descent) as a point.
        if limit == 0 or min(start[2],end[2]) > self.top:
            return None
        a,b = start[:2],end[:2]
        if max(start[2],end[2]) > self.top:
            t = (self.top-start[2])/(end[2]-start[2])
            pt = tuple(x+t*(y-x) for x,y in zip(a,b))
            if start[2] > self.top:
                a = pt
            else:
                b = pt
        shape = shapely.Point(a) if a == b else shapely.LineString([a,b])
        indices = self.index.query(shape, predicate='dwithin', distance=self.radius)
        if limit is not None:
            indices = indices[indices < limit]
        if not len(indices):
            return None
        lines, radii = self.lines[indices], self.radii[indices]
        hit = shapely.distance(shape,lines) <= radii
        if start[2] <= end[2]:
            # Exiting a bead at the departure point is expected. Bead capsules
            # are convex, so a straight segment cannot exit and re-enter one.
            hit &= shapely.distance(shapely.Point(a),lines) > radii
        if np.any(hit):
            return self.labels[int(indices[hit].min())]
        return None


class _Travel:
    """Bound working memory to the current and previous layer."""
    def __init__(self):
        self.entries = []
        self.moves = []
        self.previous = None
        self.older_top = None
        self.report = dict(complete=False,moves=0,unassessed=0,candidates=0,
                           retracting=0,descending=0,examples=[])
        self.examples = [[],[],[]]

    def add(self, cmd, start, end, retracting):
        if cmd in (b'G2',b'G3'):
            self.report['unassessed'] += 1
        elif start != end:
            if None in start or None in end:
                self.report['unassessed'] += 1
            else:
                self.moves.append((start,end,len(self.entries),retracting))
                self.report['moves'] += 1

    def finish(self, layer):
        current = _Deposits(layer,self.entries)
        for start,end,limit,retracting in self.moves:
            if self.older_top is not None and min(start[2],end[2]) <= self.older_top:
                self.report['unassessed'] += 1
            for deposits,count in ((current,limit),(self.previous,None)):
                if deposits is None:
                    continue
                hit = deposits.contact(start,end,count)
                if hit:
                    self.report['candidates'] += 1
                    descending = end[2] < start[2]
                    self.report['descending'] += int(descending)
                    self.report['retracting'] += int(retracting)
                    # Repeated planar wipe strokes can otherwise crowd out
                    # every descent from the bounded preview.
                    samples = self.examples[0 if descending else 2 if retracting else 1]
                    if len(samples) < 8:
                        label,role = hit
                        samples.append({'layer':layer,'from':list(start),'to':list(end),
                            'label':label,'role':_ROLE[role],'depositedLayer':deposits.layer,
                            'descending':descending,'retracting':retracting})
                    break
        if self.previous is not None:
            self.older_top = self.previous.top
        self.previous = current
        self.entries.clear()
        self.moves.clear()

    def result(self):
        r = self.report
        r['examples'] = [row for group in self.examples for row in group][:8]
        r['summary'] = (f"发现 {r['candidates']} 段空驶或下降可能接触已挤出的线条。"
                        f"其中 {r['descending']} 段下降，{r['retracting']} 段带回抽，两类可能重叠。"
                        "正常擦拭也可能计入，候选数量不代表碰撞次数。"
                        "仅按喷嘴中心轨迹、当前及上一层已挤出的线宽筛查。"
                        "未完整覆盖喷头外形、圆弧空驶、启动、擦料和实机偏差，不能据此判定安全。")
        return r


def inspect(g, records, machine, nozzle, cfg):
    """Return JSON-safe statistics for offline review only."""
    limits = machines.limits(machine, nozzle)
    if (cfg.get('pbs_geometry_only') or cfg.get('printer_model') != 'Bambu Lab '+machine
            or str(cfg.get('use_relative_e_distances')) != '1'):
        raise ValueError('机型、喷嘴或挤出模式不支持路径检查。')
    zones = [shapely.Polygon(points) for points in machines.MODELS[machine]['exclude']]
    heights = cfg.get('extruder_printable_height', [])
    if not isinstance(heights, list) or (heights and len(heights) < nozzle):
        raise ValueError('缺少当前喷嘴的最大打印高度。')
    height = min(limits[3], _number(cfg.get('printable_height')))
    if heights:
        height = min(height, _number(heights[nozzle-1]))
    if height <= 0:
        raise ValueError('机型或喷嘴的最大打印高度无效。')
    first_z = _number(cfg.get('initial_layer_print_height'))
    names = {str(r['id']).encode('ascii'): r['label'] for r in records}
    if not names or len(set(names.values())) != len(records):
        raise ValueError('切片对象编号或名称不唯一。')
    begin, end = g.find(b'\n; CHANGE_LAYER'), g.rfind(b'\n; MACHINE_END_GCODE_START')
    if begin < 0 or end < begin:
        raise ValueError('缺少完整的模型层路径标记。')
    many = g.find(_BEGIN, begin, end) != -1
    if not many and len(names) != 1:
        raise ValueError('多件切片未标明逐件路径，不能确认件间干涉。')
    line_width = x = y = z = None
    printed = set()
    layer_z = 0.
    layer = 0
    groups = defaultdict(list)
    counts = Counter()
    travel = _Travel()
    stats = {'warnings': [], 'first_layer_gap_mm': None, 'closest_parts': []}

    def finish():
        gap, parts = _layer(layer, groups, names, limits, zones)
        travel.finish(layer)
        if layer == 1:
            stats['first_layer_segments'] = dict(counts)
            stats['closest_parts'] = parts
            if parts:
                stats['first_layer_gap_mm'] = round(gap, 3)
                if gap < _REVIEW_MM:
                    stats['warnings'].append(
                        f'首层 {parts[0]} 与 {parts[1]} 的挤出净距约 {gap:.2f} mm（含支撑、Brim）。'
                        '小于 PBS 的 5 mm 经验提醒值，请核对实际轮廓和附着情况。')
        groups.clear()

    data = BytesIO(g)
    data.seek(begin + 1)
    while data.tell() < end:
        line = data.readline().strip()
        if not line:
            continue
        if line == b'; CHANGE_LAYER':
            if layer:
                finish()
            layer += 1
            owner = role = None
            got_z = False
            continue
        if line.startswith(b';'):
            if line.startswith(b'; Z_HEIGHT:'):
                h = _number(line.split(b':', 1)[1])
                if got_z or not layer_z < h <= height+1e-6:
                    raise ValueError(f'第 {layer} 层高度异常，请复核喷嘴与机型。')
                if layer == 1 and abs(h-first_z) > .001:
                    raise ValueError('首层路径高度与当前设置不符。')
                layer_z, got_z = h, True
            elif line.startswith(_BEGIN) or (not many and line.startswith(_ID)):
                owner = line.split(b':', 1)[1].strip()
                if owner not in names:
                    raise ValueError('切片轨迹含未知零件编号。')
            elif line.startswith(_END):
                owner = None
            elif line.startswith(b'; FEATURE:'):
                feature = line.split(b':', 1)[1].strip()
                if feature.startswith(b'Support'):
                    role = 'support'
                elif feature == b'Brim':
                    role = 'brim'
                elif feature in _MODEL:
                    role = 'model'
                else:
                    role = None
            elif line.startswith(b'; LINE_WIDTH:'):
                line_width = _number(line.split(b':', 1)[1])
                if line_width <= 0:
                    raise ValueError('切片挤出线宽异常。')
            continue
        if line.startswith(b'M'):
            if line.partition(b';')[0].split()[0] == b'M82':
                raise ValueError('不支持模型层内切换绝对挤出模式。')
            continue
        cmd, *tokens = line.partition(b';')[0].split()
        if cmd in (b'G17', b'G21', b'G90', b'G4'):
            continue
        if cmd == b'G92' and len(tokens) == 1 and tokens[0].startswith(b'E'):
            continue
        if cmd not in (b'G0', b'G1', b'G2', b'G3'):
            raise ValueError('模型层含无法复核的运动指令，请在 Bambu Studio 检查切片。')
        oldx, oldy, oldz = x, y, z
        e = 0.
        for token in tokens:
            key = token[:1]
            if key == b'X':
                x = _number(token[1:])
            elif key == b'Y':
                y = _number(token[1:])
            elif key == b'Z':
                z = _number(token[1:])
            elif key == b'E':
                e = _number(token[1:])
            elif key not in (b'F', b'I', b'J', b'P', b'R'):
                raise ValueError('切片运动参数无法识别。')
        if e <= 0:
            travel.add(cmd,(oldx,oldy,oldz),(x,y,z),e<0)
            continue
        if cmd in (b'G2', b'G3'):
            raise ValueError('暂不支持圆弧挤出路径复核，请关闭圆弧拟合后重切。')
        if (x, y) == (oldx, oldy):
            continue  # stationary unretract
        if (owner is None or role is None or line_width is None or not got_z
                or None in (oldx, oldy, oldz, x, y, z)
                or not (0 < min(oldz,z) and max(oldz,z) <= height+1e-6)
                or max(abs(oldz-layer_z), abs(z-layer_z)) > .002):
            raise ValueError(f'第 {layer} 层挤出路径的零件、线宽、坐标或层高无法确认。')
        groups[owner, role, line_width/2].append((oldx, oldy, x, y))
        travel.entries.append((max(oldz,z),names[owner],role,line_width/2,(oldx,oldy,x,y)))
        if role == 'model':
            printed.add(owner)
        counts[role] += 1
    if not layer:
        raise ValueError('切片未包含可复核的打印层。')
    finish()
    if names.keys() != printed:
        raise ValueError('部分零件只有支撑或附着路径，缺少实际模型挤出。')
    stats.update(layers=layer, segments=dict(counts), travel=travel.result())
    return stats
