"""Pack and Go importer. Stages a private CAD copy and never edits the original files."""
from __future__ import annotations

import csv
import hashlib
import io
import os
import re
import shutil
import stat
import struct
import zlib
import zipfile
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

SOLIDWORKS = {'.sldasm', '.sldprt'}
NEUTRAL = {'.step', '.stp', '.stl'}
TYPES = SOLIDWORKS | NEUTRAL | {'.csv', '.sldlfp', '.sldblk'}
MAX_BYTES = 4 * 1024**3
MAX_FILES = 16000
MAX_CSV = 12 * 1024**2
NOOP = lambda text: None


def _name(info):
    # ZipFile (default metadata encoding) retains the central directory spelling
    # in orig_filename.  On 3.13 filename may already be the Unicode path from
    # 0x7075, or a Windows-normalized path. Never encode that display name.
    original = info.orig_filename
    if '\x00' in original:
        raise ValueError('压缩包内路径含有无效字符，已停止导入。')
    if info.flag_bits & 0x800:
        return info.filename
    try:
        raw = original.encode('cp437')
    except UnicodeEncodeError:
        # A reader using an explicit metadata encoding already decoded the name.
        return info.filename
    ext = info.extra
    while len(ext) >= 4:
        t, n = struct.unpack_from('<HH', ext)
        b = ext[4:4+n]
        ext = ext[4+n:]
        if t == 0x7075 and len(b) > 5 and b[0] == 1 and struct.unpack_from('<I', b, 1)[0] == zlib.crc32(raw):
            return b[5:].decode('utf-8')
    for codec in ('utf8', 'gb18030'):
        try:
            return raw.decode(codec)
        except UnicodeError:
            pass
    return info.filename


def _relative(name):
    name = str(name).replace('\\', '/')
    path = PurePosixPath(name)
    if (not path.parts or path.is_absolute() or
            re.search(r'[:*?"<>|\x00-\x1f]', name) or
            any(p in ('..', '.') or p.rstrip('. ') != p or os.path.isreserved(p)
                for p in path.parts)):
        raise ValueError('压缩包内路径不安全，已停止导入。')
    return Path(*path.parts)


def _reparse(path):
    return bool(getattr(path.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _stage(source, target, progress):
    if not source.exists():
        raise ValueError('找不到待导入的文件。')
    if target.exists() and (_reparse(target) or any(target.iterdir())):
        raise ValueError('工作目录中已有导入文件，请创建新任务。')
    target.mkdir(parents=True, exist_ok=True)
    seen, size = set(), 0

    def write(name, length, opener):
        nonlocal size
        rel = _relative(name)
        if rel.suffix.lower() not in TYPES or rel.name.startswith(('~$', '._')) or '__MACOSX' in rel.parts:
            return
        key = str(rel).casefold()
        if key in seen:
            raise ValueError('压缩包中存在同名文件，请检查大小写或重复条目。')
        seen.add(key)
        size += length
        if size > MAX_BYTES or len(seen) > MAX_FILES:
            raise ValueError('导入上限为 4 GiB、16000 个 CAD 或清单文件。')
        dest = target / rel
        if not dest.resolve().is_relative_to(target):
            raise ValueError('解压路径超出工作目录。')
        dest.parent.mkdir(parents=True, exist_ok=True)
        with opener() as f, dest.open('xb') as g:
            shutil.copyfileobj(f, g, 1024*1024)
        if dest.stat().st_size != length:
            raise ValueError('文件大小发生变化，请重新打包。')
        if len(seen) % 100 == 0:
            progress(f'已复制 {len(seen)} 份模型与清单…')

    if source.suffix.lower() == '.zip' and source.is_file():
        with zipfile.ZipFile(source) as z:
            if len(z.infolist()) > 50000:
                raise ValueError('压缩包的条目过多，请移除无关文件。')
            for info in z.infolist():
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise ValueError('不支持含有符号链接的压缩包。')
                if info.is_dir():
                    continue
                if info.flag_bits & 1:
                    raise ValueError('不支持加密 ZIP，请先解密。')
                write(_name(info), info.file_size, lambda: z.open(info))
    elif source.is_dir():
        for here, dirs, names in os.walk(source, followlinks=False):
            here = Path(here)
            dirs[:] = [n for n in dirs if not _reparse(here/n)
                       and not (here/n).resolve().is_relative_to(target.parent)]
            for n in names:
                f = here / n
                if f.suffix.lower() in TYPES and f.is_file() and not _reparse(f):
                    write(f.relative_to(source), f.stat().st_size, lambda: f.open('rb'))
    elif source.suffix.lower() in NEUTRAL | SOLIDWORKS:
        write(source.name, source.stat().st_size, lambda: source.open('rb'))
    else:
        raise ValueError('请导入 Pack and Go ZIP、项目文件夹、SLDPRT、STEP 或 STL。')


def _root_order(p):
    rank = 0 if re.search('总装|总成|主装|整机|top.?level|^main|^master', p.stem, re.I) else 1
    return rank, -p.stat().st_size, len(p.parts), p.name.casefold()


def _text(s):
    return re.sub(r'[\W_]', '', s.casefold())


def _key(path):
    n = path.stem if path.suffix.lower() in NEUTRAL | SOLIDWORKS else path.name
    return _text(n)


def _alias(path):
    n = re.sub(r'^[a-z][_. -]+', '', path.stem, flags=re.I)
    n = re.sub(r'[-_ .](?:v|rev|r)\d+(?:\.\d+)*$', '', n, flags=re.I)
    return _text(n)


def _uid(*parts):
    return 'p' + hashlib.sha256('\0'.join(parts).encode('utf8')).hexdigest()[:16]


def _bom(files, warnings):
    lookup = {}
    amb = set()
    for p in sorted(files, key=lambda p: ('bom' not in p.name.lower() and '总表' not in p.name, p.name)):
        if p.suffix.lower() != '.csv' or p.stat().st_size > MAX_CSV:
            continue
        raw = p.read_bytes()
        for enc in ('utf-8-sig', 'gb18030', 'utf-16'):
            try:
                text = raw.decode(enc)
                if '\0' not in text:
                    break
            except UnicodeError:
                pass
        else:
            continue
        try:
            head = text.partition('\n')[0]
            sep = max(',;\t', key=head.count)
            rows = csv.reader(io.StringIO(text), delimiter=sep)
            cols = [_text(n) for n in next(rows, [])]

            def idx(keys):
                return next((cols.index(key) for key in keys.split() if key in cols), None)

            name = idx('装配零件 文件名 零件名称 零件名 零件号 零部件名称 物料名称 图号 名称 filename file partnumber partname component part name')
            qty = idx('总数 装机数量 总数量 数量 用量 件数 台套数 打印数量 qty quantity count pieces')
            mat = idx('材料 材质 原材料 材料名称 材质名称 材料牌号 材质牌号 material materialname swmaterial 类别或材料')
            category = idx('类别 类型 物料类别 类别或材料 type category')
            note = idx('规格与核对说明 生产方式 加工工艺 加工方式 制造方式 工艺 备注 说明 描述 description note process')
            if name is None or (qty is None and mat is None and note is None and category is None):
                continue
            for r in rows:
                field = lambda j: r[j].strip()[:512] if j is not None and j < len(r) else ''
                key = _key(Path(field(name).replace('\\','/')))
                if not key:
                    continue
                m = re.fullmatch(r'0*(\d+)(?:\.0+)?\s*(?:个|件|pcs)?', field(qty), re.I)
                n = int(m.group(1)) if m and 0 < int(m.group(1)) < 1000000 else None
                if key in lookup:
                    if lookup[key][0] != n:
                        amb.add(key)
                    continue
                material, info = field(mat), field(note)
                if category is not None:
                    if mat is None and (_POLY.search(field(category)) or _METAL.search(field(category))):
                        material = field(category)
                    if _CATEGORY.fullmatch(material):
                        material = ''
                    if field(category) != material:
                        info = (field(category)+' '+info).strip()
                lookup[key] = n, material, info
        except (csv.Error, ValueError):
            warnings.append('无法完整读取清单 ' + p.name)
    if amb:
        warnings.append(f'清单中有 {len(amb)} 个同名条目的用量冲突，请手动复核。')
        for k in amb:
            lookup[k] = (None,) + lookup[k][1:]
    return lookup


_FASTENER = re.compile(r'螺母|螺帽|螺丝|螺钉|螺栓|垫圈|弹垫|平垫|螺柱|铜柱|尼龙柱|隔离柱|轴承|销钉|热熔铜|紧固件|(?:^|[_\W])(?:GB[/ ]?T?|DIN|ISO)[_ ]*\d|(?:^|[_\W])(?:bolt|nut|washer|screw|bearing|standoff|spacer)s?(?:[_\W]|$)',re.I)
_CATEGORY = re.compile(r'电子件|电子元件|电气件|标准件|机械件|原厂件|采购件|外购件|加工件|自制件|打印件|紧固件|快接端子|绝缘套|电机转接板')
_BUY = re.compile(r'外购|采购件|原厂|标准件|模切|硅胶|泡棉|铝合金|电子件|端子|电路板|电机转接板|转接板|采集板|控制板|主板|电源模块|稳压模块|伺服电机|舵机本体|连接器|PCB[A]?($|[_\W])|(?:^|[_\W])(?:purchased|bought|off.the.shelf)(?:[_\W]|$)',re.I)
_PRINT = re.compile(r'3[dD]\s*打[印样]|打印件|一体打印|打印预孔|FDM|F[FL]F|[Pp]rintable|3[dD][ _-]*[Pp]rint|[Pp]rinted|预孔版|打印版')
_POLY = re.compile(
    r'塑料|塑胶|尼龙|树脂|亚克力|有机玻璃|聚碳酸酯|聚酰胺|聚甲醛|聚丙烯|聚苯乙烯|聚乙烯|'
    r'聚氯乙烯|聚醚醚酮|聚乳酸|聚氨酯|聚四氟乙烯|'
    r'polyamide|nylon|plastic|acrylic|polycarbonate|polyethylene|polypropylene|polystyrene|polyurethane|'
    r'(?<![A-Z])(?:ABS|PLA|PETG?|TPU|TPE|PA(?:[- ]?(?:6[06]?|1[12]|46))?|ASA|PPS|POM|PC|'
    r'PMMA|PBT|PVC|PEEK|PEI|PTFE|HDPE|LDPE|PP|PE|HIPS)(?![A-Z])',re.I)
_METAL = re.compile(r'钢|鋼|铜|铝|铸铁|钛合金|镁合金|金属|steel|alloy|iron|alumin[iu]|brass|bronze|copper|titanium|'
                    r'(?<!\d)(?:[56]0(?:51|52|56|61|63|82|83)|7075|2024|SUS[- ]?(?:304|316))(?!\d)',re.I)
_MOUNT = re.compile('支架|一体托架|压盖|托板|支座|卡座|安装座|护罩|支撑座|连接架|托架|夹具|导风罩|卡扣|bracket|holder|mount|enclosure|housing',re.I)
_PILOT = re.compile(r'预孔|打印前|打印版|毛坯|pilot|pre.?insert',re.I)
_FITTED = re.compile(r'植入态|植入后|装配态|装后孔|安装态|嵌件装后|post.?insert',re.I)


def _material(value):
    """Accept a concrete name, never a formula or 'not specified' placeholder."""
    value=str(value or '').replace('\x00','').strip(' \r\n\t"')
    tokens=value.split('|')
    if len(tokens)>=3:  # ModelDoc2.MaterialIdName: database|name|id
        value=tokens[1].strip()
    if not value or re.search(r'\$PRP|SW[- ]?(?:Material|材质|材料)@|未指定|未定义|未设置|未指派|'
                              r'not (?:specified|assigned|defined)|unspecified|^(-+|N/A|none|null|未知|无)$',value,re.I):
        return ''
    return ' '.join(value.split())[:120]


def _material_fields(name, bom='', stored=None, native='', custom=''):
    """Keep material evidence independent of a guess from the file name."""
    bom,native,custom=map(_material,(bom,native,custom))
    saved=_material(stored)
    candidates=[('SW 配置',native),('SW 自定义属性',custom),('SW 文件',saved),('CSV 清单',bom)]
    source,mat=next(((s,m) for s,m in candidates if m),
                    ('SW 未指定' if stored is not None else '未读取',''))
    hint=_POLY.search(name)
    plastic=bool(_POLY.search(mat))
    conflict=''
    if (plastic or _METAL.search(mat)) and any(m and
            (plastic and _METAL.search(m) and not _POLY.search(m) or
             not plastic and _POLY.search(m)) for _,m in candidates):
        conflict='塑料与金属标注冲突，请核对'+'、'.join(s+' '+v for s,v in candidates if v)
    return dict(material=mat,material_source=source,material_hint=hint.group() if hint else '',
                plastic=plastic,material_bom=bom,material_conflict=conflict)


def _index_material(path):
    # Read only the saved material property published by the installed
    # SOLIDWORKS Windows Search filter. No SolidWorks.Application is started.
    from win32com.ifilter import ifilter,ifiltercon as c
    handler=ifilter.LoadIFilter(str(path))
    handler.Init(c.IFILTER_INIT_APPLY_INDEX_ATTRIBUTES | c.IFILTER_INIT_APPLY_OTHER_ATTRIBUTES)
    for _ in range(128):
        chunk=handler.GetChunk()
        guid,pid=chunk[4]
        if pid==107 and str(guid).upper()=='{6A9EEB69-672C-4B73-B1F3-A6EF662CF3C2}':
            if chunk[2]==c.CHUNK_VALUE:
                return _material(handler.GetValue())
            if chunk[2]==c.CHUNK_TEXT:
                return _material(handler.GetText())
    return None


def _stored_materials(files):
    # Shell extensions are native code. Isolate hangs and failures so a
    # missing or damaged filter never stops the quick import.
    if not files or os.name!='nt':
        return {}
    files=list(dict.fromkeys(files))
    args=[sys.executable,'-B',str(Path(__file__).resolve()),'--read-materials']
    try:
        out=subprocess.run(args,input=json.dumps([str(p) for p in files]).encode('ascii'),
                           stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW,
                           timeout=min(90,8+len(files)*.04)).stdout
    except subprocess.TimeoutExpired as e:
        out=e.stdout or b''
    except OSError:
        return {}
    results={}
    for line in out.splitlines():
        try:
            idx,value=json.loads(line)
            if type(idx) is int and 0<=idx<len(files) and isinstance(value,str):
                results[files[idx]]=value
        except (ValueError,TypeError):
            pass
    return results


def _read_materials():
    import pythoncom
    pythoncom.CoInitialize()
    try:
        for idx,f in enumerate(json.load(sys.stdin.buffer)):
            try:
                p=Path(f)
                if p.suffix.lower()!='.sldprt' or not p.is_file():
                    continue
                value=_index_material(p)
                if value is not None:
                    print(json.dumps([idx,value]),flush=True)
            except Exception:
                continue
    finally:
        pythoncom.CoUninitialize()


def _classify(name, mat, note, has_sw, conflict=''):
    s = ' '.join([name, mat, note])
    if re.search('不打印|无需打印|禁止打印|不需打印|非打印件|仅示意|参考模型', s):
        return 'exclude', '清单或文件标明无需打印'
    if _FASTENER.search(name):
        return 'exclude', '疑似标准紧固件或采购件'
    if _BUY.search(name+' '+mat) or re.search(r'模切|按图加工|外购|采购|标准件|电子件|机加工|铣削|purchased|^buy\b',note.strip(),re.I):
        return 'exclude', '疑似外购、电子或另行加工件'
    if conflict:
        return 'review', conflict
    if _METAL.search(mat) and not _POLY.search(mat):
        if _PRINT.search(s):
            return 'review', '金属材料与打印工艺同时出现，请核实'
        return 'exclude', '材料标注为金属，请复核是否自制'
    if _PRINT.search(s):
        return 'print', '名称、属性或清单标明打印工艺'
    if re.search('总装|总成|整机|无布线|复建待核|assembly',name,re.I):
        return 'exclude', '疑似装配体或参考几何'
    if _POLY.search(mat):
        return 'print', '材质标注为塑料，请确认打印用途'
    if not mat and _POLY.search(name) and (_MOUNT.search(name) or '自制' in note):
        return 'print', '名称提示塑料结构件，实际材质待核对'
    if _MOUNT.search(name) and ('自制' in s or re.search(r'[^a-z]print|3D打印',s,re.I)):
        return 'print', '自制固定结构'
    if not has_sw and not mat:
        return 'print', '独立几何文件，请确认制造用途'
    if _MOUNT.search(name):
        return 'review', '可能是自制支架，请核对工艺'
    return 'review', '缺少制造方式，请确认用途'


def _match(p, byexact, byalias, pilots):
    def match(choices):
        if not choices:
            return None
        best = min((q.parent != p.parent, q.suffix.lower() == '.stl') for q in choices)
        group = [q for q in choices if (q.parent != p.parent, q.suffix.lower() == '.stl') == best]
        return group[0] if len(group)==1 else None
    fitted = _FITTED.search(p.stem)
    if fitted:
        code = set(re.findall(r'[A-Za-z]{2,}[0-9]*|\d{2,}', p.stem.lower()))
        candidates = []
        for q in pilots:
            tokens = set(re.findall(r'[A-Za-z]{2,}[0-9]*|\d{2,}', q.stem.lower()))
            a = re.sub('尼龙|一体|支架|托架|植入态|装配态|打印预孔版|打印版|预孔版','',_alias(p))
            b = re.sub('尼龙|一体|支架|托架|植入态|装配态|打印预孔版|打印版|预孔版','',_alias(q))
            if (a and a == b) or len(tokens & code)>=2:
                candidates.append(q)
        if len(candidates)==1:
            return candidates[0]
    return match(byexact[_key(p)]) or match(byalias[_alias(p)])


def _catalog(target, progress):
    files = sorted((p for p in target.rglob('*') if p.is_file()),key=lambda x:str(x).casefold())
    assemblies = sorted([p for p in files if p.suffix.lower()=='.sldasm'],key=_root_order)
    native_files = [p for p in files if p.suffix.lower()=='.sldprt']
    neutral = [p for p in files if p.suffix.lower() in NEUTRAL]
    progress('正在比对清单、原生零件和打印模型…')
    warnings = []
    lookup = _bom(files, warnings)
    if native_files:
        progress(f'读取 {len(native_files)} 个零件的 SW 材料属性…')
    materials=_stored_materials(native_files)
    matched = set()
    exact, alias = defaultdict(list),defaultdict(list)
    pilots = [p for p in neutral if _PILOT.search(p.stem)]
    for p in neutral:
        if _key(p):
            exact[_key(p)].append(p)
        if _alias(p):
            alias[_alias(p)].append(p)

    def rel(p):
        return p.relative_to(target).as_posix() if p else ''

    parts = []
    def add(n, q):
        f = n or q
        count,mat,note = lookup.get(_key(f),lookup.get(_key(q), (None,'','')) if q else (None,'',''))
        name=f.stem+' '+(q.stem if q else '')
        evidence=_material_fields(name,mat,materials.get(n))
        state, reason = _classify(name,evidence['material'],note,bool(native_files or assemblies),
                                  evidence['material_conflict'])
        if n and _FITTED.search(n.stem):
            if q and _PILOT.search(q.stem):
                reason = '已匹配打印预孔版，未采用植入态孔'
            else:
                state, reason = 'review','装配态文件，打印前须核对预孔版'
        if n and q and not count and _alias(n)!=_alias(q) and not _PILOT.search(q.stem):
            state, reason = 'review','文件名匹配不唯一，请核对几何'
        if q and q.stat().st_size>50*1024**2 and state=='print':
            state, reason = 'review','较大几何，先核实是否整机'
        if not n and native_files and q and _key(q) not in lookup and _alias(q) in counts:
            state,reason='review','另有同名原生件，请勿重复勾选'
        if n and not q and state!='exclude':
            reason += '，需 SW 转换'
        part=dict(id=_uid(rel(f),rel(q)),name=(q or f).stem,qty=count or 1,
                  state=state,reason=reason,source=rel(q or n),native=rel(n),
                  path=str(q) if q else '',config='',**evidence,
                  qty_source='BOM' if count else '文件',note=note)
        parts.append(part)

    counts=Counter(_alias(p) for p in native_files)
    for p in native_files:
        q=_match(p,exact,alias,pilots)
        if q is not None and (q in matched or (counts[_alias(p)]>1 and q.parent!=p.parent)):
            warnings.append('不同原生件可能对应同一几何，请核对 ' + p.name)
            q=None
        add(p,q)
        if q is not None:matched.add(q)
    for p in neutral:
        if p not in matched:
            add(None,p)
    if not parts and not assemblies:
        raise ValueError('未找到 SLDASM、SLDPRT、STEP 或 STL 几何文件。')
    roots=[rel(p) for p in assemblies]
    if roots and any(t['state']!='exclude' and t['qty_source']=='文件' for t in parts):
        warnings.append('快速清单中无用量的零件暂按 1 件。请按总装复核或用 SOLIDWORKS 读取实例。')
    if not roots and native_files:
        warnings.append('未找到总装文件，未列入清单的零件暂按 1 件。')
    if any(t['state']=='print' and t['qty_source']=='BOM' for t in parts):
        warnings.append('已按 CSV 清单填写数量。请核实清单对应的装配版本。')
    if any(t['state']=='print' and not t['path'] for t in parts):
        warnings.append('部分候选只有原生文件，选择后需调用本机 SOLIDWORKS。')
    if native_files and not materials:
        warnings.append('无法读取 SW 文件材质。请读取装配实例或补充 CSV 清单后核对。')
    elif native_files:
        absent=sum(bool(p['native']) and not p['material'] for p in parts)
        if absent:
            warnings.append(f'{absent} 款原生件缺少明确材料，名称提示仅供筛选。')
    return dict(parts=_ordered(parts),roots=roots,warnings=warnings,root=roots[0] if roots else '')


def _ordered(parts):
    return sorted(parts, key=lambda t:({'print':0,'review':1,'exclude':2}[t['state']], t['name'].lower(), t['id']))


def scan(source:Path, job:Path, progress=NOOP):
    source=Path(source).resolve()
    job=Path(job).resolve()
    target=job/'input'
    progress('正在复制工程并检查压缩包…')
    try:
        _stage(source,target,progress)
    except UnicodeError as exc:
        raise ValueError('无法识别包内文件名编码。可将压缩包解压后选择「导入文件夹」。') from exc
    except zipfile.BadZipFile as exc:
        raise ValueError('ZIP 文件结构或校验异常。请检查压缩包是否完整，或解压后选择「导入文件夹」。') from exc
    return _catalog(target,progress)


def _message(ex):
    return str(ex).strip()[:240] or type(ex).__name__


# SOLIDWORKS is isolated from UI/HTTP threads. Its COM session belongs only to this worker.
import contextlib
import gc
import json
import subprocess
import sys
import threading
import time
import uuid

_CAD_LOCK = threading.Lock()


def _inside(target, name, exts):
    p = (target / _relative(name)).resolve()
    if not p.is_relative_to(target) or p.suffix.lower() not in exts or not p.is_file():
        raise ValueError('该文件不在任务包内，或文件类型不符。')
    return p


def enrich(job:Path, parts:list):
    """Backfill older local tasks. Keep every selection and print parameter intact."""
    pending=[p for p in parts if 'material_source' not in p or 'plastic' not in p]
    if not pending:
        return parts
    target=Path(job).resolve()/'input'
    paths={}
    for p in pending:
        if p.get('native'):
            with contextlib.suppress(OSError,ValueError):
                paths[p['native']]=_inside(target,p['native'],{'.sldprt'})
    mats=_stored_materials(list(paths.values()))
    bom=_bom([f for f in target.rglob('*') if f.suffix.lower()=='.csv' and f.is_file()
              and f.resolve().is_relative_to(target)],[])
    for p in pending:
        src=paths.get(p.get('native'))
        name=p['name']+' '+(src.stem if src else '')
        legacy=p.get('material','')
        oldbom=p.get('material_bom','')
        for filename in (p.get('native'),p.get('source')):
            if filename and _key(Path(filename)) in bom:
                _,oldbom,_=bom[_key(Path(filename))]
                break
        if not oldbom and p.get('qty_source')=='BOM' and not _CATEGORY.fullmatch(legacy):
            oldbom=legacy
        sw=legacy if p.get('qty_source')=='SW' and legacy!=oldbom and not _CATEGORY.fullmatch(legacy) else ''
        p.update(_material_fields(name,oldbom,mats.get(src),sw))
        if p.get('reason','').startswith('塑料材质与自制结构件') and not p['plastic']:
            p['reason']='名称提示塑料结构件，实际材质待核对'
        if p.get('reason','').startswith(('缺少制造方式','可能是自制支架','名称提示塑料结构件')) and p['material']:
            p['state'],p['reason']=_classify(name,p['material'],p.get('note',''),bool(src),p['material_conflict'])
        if p['material_conflict']:
            p['reason']=p['material_conflict']
    return parts


def _sw_job(job, request, progress):
    job=Path(job).resolve()
    run=job/'sw'/uuid.uuid4().hex
    run.mkdir(parents=True)
    (run/'in.json').write_text(json.dumps(request),encoding='utf8')
    exe=Path(sys.executable)
    if exe.name.lower()=='pythonw.exe' and exe.with_name('python.exe').exists():
        exe=exe.with_name('python.exe')
    progress('等待独立 SOLIDWORKS 会话…')
    with _CAD_LOCK:
        args=[str(exe),'-B',str(Path(__file__).resolve()),'--sw-worker',str(run)]
        with (run/'worker.log').open('wb') as log:
            proc=subprocess.Popen(args, cwd=run, stdin=subprocess.DEVNULL, stdout=log,
                                  stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
            stamp=time.monotonic()
            event=''
            try:
                while proc.poll() is None:
                    status=run/'progress.txt'
                    if status.exists():
                        msg=status.read_text('utf8',errors='replace')
                        if msg and msg!=event:
                            progress(msg); event=msg; stamp=time.monotonic()
                    if time.monotonic()-stamp>180:
                        raise TimeoutError('SOLIDWORKS 超过 180 秒没有返回。请核对许可、引用和版本，或改用 STEP 文件。')
                    time.sleep(.35)
            finally:
                if proc.poll() is None:
                    proc.kill()  # this short-lived Python worker only
                    proc.wait(timeout=10)
            # ExitApp is asynchronous. A second DispatchEx can otherwise land in a closing process.
            with contextlib.suppress(Exception):
                import win32api,win32event
                pid=int((run/'owned.pid').read_text('ascii'))
                proc_handle=win32api.OpenProcess(0x100000,False,pid)  # SYNCHRONIZE only
                try:win32event.WaitForSingleObject(proc_handle,12000)
                finally:proc_handle.Close()
    result=run/'out.json'
    if not result.exists():
        raise RuntimeError('SOLIDWORKS 转换进程未返回有效结果。请确认已安装 SW 和 pywin32。')
    response=json.loads(result.read_text(encoding='utf8'))
    if 'error' in response:
        raise RuntimeError(response['error'])
    return response['data']


def native(job:Path, root:str, progress=NOOP):
    """Read the referenced configuration in an isolated SW process; use only on trusted CAD."""
    job=Path(job).resolve()
    if not root:
        roots=_catalog(job/'input',progress)['roots']
        if not roots:raise ValueError('请先导入包含 SLDASM 的工程。')
        root=roots[0]
    _inside(job/'input',root,{'.sldasm'})
    return _sw_job(job,dict(op='native',root=root),progress)


def convert(job:Path,part:dict,progress=NOOP):
    """Convert an operator-selected part on demand. No COM calls for an existing STEP."""
    job=Path(job).resolve()
    if part.get('path'):
        path=Path(part['path']).resolve()
        if not path.is_relative_to(job) or path.suffix.lower() not in NEUTRAL or not path.is_file():
            raise ValueError('文件已移动或不在当前任务目录。')
        return str(path)
    if part.get('blocked'):
        raise ValueError(str(part['blocked']))
    src=part.get('native') or part['source']
    _inside(job/'input',src,{'.sldprt'})
    result=_sw_job(job,dict(op='part',source=src,config=part.get('config','')),progress)
    _converted(part,result)
    return part['path']


def _converted(part, change):
    part['path']=change['path']
    name=part['name']+' '+Path(part.get('native','')).stem
    prev=part.get('material_source')
    mat=part.get('material') if prev in ('SW 文件','SW 未指定') else None
    native=change.get('native_material') or (part.get('material') if prev=='SW 配置' else '')
    custom=change.get('custom_material') or (part.get('material') if prev=='SW 自定义属性' else '')
    part.update(_material_fields(name,part.get('material_bom'),mat,native,custom))
    if part['material_conflict']:
        part['reason']=part['material_conflict']
    elif part.get('reason','').startswith(('缺少制造方式','可能是自制支架','名称提示塑料结构件')) and part['material']:
        part['state'],part['reason']=_classify(name,part['material'],part.get('note','')+' '+change.get('process',''),True)
    else:
        part['reason']=part.get('reason','').replace('，需 SW 转换','')
    part.pop('error',None)


def convert_many(job:Path,parts:list,progress=NOOP):
    """Update selected unresolved records in place, keeping related parts in one SW session."""
    job=Path(job).resolve()
    todo=[];lookup={}
    for t in parts:
        if t.get('path'):continue
        try:
            if t.get('blocked'):raise ValueError(t['blocked'])
            src=t.get('native') or t['source']
            _inside(job/'input',src,{'.sldprt'})
            lookup[t['id']]=t
            todo.append(dict(source=src,id=t['id'],config=t.get('config','')))
        except Exception as ex:
            t['error']=_message(ex)
    if not todo:return parts
    changes=_sw_job(job,dict(op='batch',parts=todo),progress)
    for change in changes:
        t=lookup[change['id']]
        if change.get('path'):
            _converted(t,change)
        else:t['error']=change['error']
    return parts


def _prop(obj, name, fallback=None):
    try:
        v=getattr(obj,name)
        return v() if callable(v) and not hasattr(v,'_oleobj_') else v
    except Exception:
        return fallback


class _Session:
    def __init__(self,run):
        import pythoncom
        import win32com.client
        import win32process
        self.pc=pythoncom
        self.w=win32com.client
        self.run=run
        self.job=run.parent.parent
        self.input=self.job/'input'
        self.sw=None
        self.warnings=[]
        self.stage=''

    def status(self,text):
        (self.run/'progress.txt').write_text(self.stage+text,'utf8')

    def ref(self,dtype=None,v=0):
        return self.w.VARIANT(self.pc.VT_BYREF|(dtype or self.pc.VT_I4),v)

    def _only_task_docs(self,app,pid):
        # ActivateDoc3 may raise our separate SW window. Leave it open if it
        # was taken over for other documents or there could be unsaved work.
        try:
            import tempfile
            if _prop(app,'GetProcessID')!=pid or (self.run/'owned.pid').read_text('ascii')!=str(pid):
                return False
            auto_import=(Path(tempfile.gettempdir())/('swx'+str(pid))).resolve()
            docs=_prop(app,'GetDocuments') or []
            if len(docs)!=_prop(app,'GetDocumentCount'):return False
            for doc in docs:
                path=Path(_prop(doc,'GetPathName') or '').resolve()
                if (not path.is_relative_to(self.input.resolve()) and not path.is_relative_to(auto_import)):
                    return False
                if _prop(doc,'GetSaveFlag')!=False:return False
            return True
        except Exception:
            return False

    def _separate_server(self):
        """Bind only to the automation process created here, never to an open document."""
        import winreg
        clsid=winreg.QueryValue(winreg.HKEY_CLASSES_ROOT,r'SldWorks.Application\CLSID')
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,'CLSID\\'+clsid+'\\LocalServer32') as key:
            cmd=os.path.expandvars(winreg.QueryValueEx(key,None)[0])
        match=re.match(r'^\s*"?(.+?SLDWORKS\.exe)"?(?:\s|$)',cmd,flags=re.I)
        if not match:
            raise RuntimeError('无法定位独立 SOLIDWORKS 程序。请检查本机安装。')
        exe=Path(match.group(1)).resolve(strict=True)
        if exe.name.lower()!='sldworks.exe':raise RuntimeError('无法确认 SOLIDWORKS 安装路径。')
        opts=subprocess.STARTUPINFO()
        opts.dwFlags|=subprocess.STARTF_USESHOWWINDOW
        opts.wShowWindow=subprocess.SW_HIDE
        proc=subprocess.Popen([str(exe),'/r'],cwd=exe.parent,startupinfo=opts,creationflags=subprocess.CREATE_NO_WINDOW,
                              stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        expected='solidworks_pid_'+str(proc.pid)
        self.status('等待独立 SOLIDWORKS 进程启动，保留已打开的会话…')
        until=time.monotonic()+105
        while proc.poll() is None and time.monotonic()<until:
            rot=self.pc.GetRunningObjectTable()
            ctx=self.pc.CreateBindCtx(0)
            for moniker in rot.EnumRunning():
                try:
                    name=moniker.GetDisplayName(ctx,None).casefold().lstrip('!')
                    if name!=expected:continue
                    dispatch=rot.GetObject(moniker).QueryInterface(self.pc.IID_IDispatch)
                    candidate=self.w.Dispatch(dispatch)
                    if (_prop(candidate,'GetProcessID')==proc.pid and proc.poll() is None and
                            _prop(candidate,'GetDocumentCount')==0):
                        return candidate
                except self.pc.com_error:continue
            time.sleep(.35)
        raise RuntimeError('未能启动独立 SOLIDWORKS 会话，现有工程已保留。请检查许可或改用 STEP。')

    @contextlib.contextmanager
    def connect(self):
        import win32process
        self.pc.CoInitialize()
        old=set(win32process.EnumProcesses())
        self.status('正在启动独立 SOLIDWORKS 会话并以只读方式载入副本…')
        try:
            app=self.w.DispatchEx('SldWorks.Application')
            pid=_prop(app,'GetProcessID')
            if pid in old:
                app=None
                app=self._separate_server()
                pid=_prop(app,'GetProcessID')
            if not pid or pid in old or _prop(app,'GetDocumentCount',1)!=0:
                raise RuntimeError('未取得空闲的独立 SW 进程，为保护已打开的文档停止操作。')
            self.sw=app
            (self.run/'owned.pid').write_text(str(pid),encoding='ascii')
            with contextlib.suppress(Exception):app.UserControl=False
            app.Visible=False
            try:
                yield self
            finally:
                # Never close a session taken over by an operator.
                if not _prop(app,'Visible',True) or self._only_task_docs(app,pid):
                    with contextlib.suppress(Exception):
                        _prop(app,'ExitApp')
                self.sw=None
        finally:
            gc.collect()
            self.pc.CoUninitialize()

    def open(self,p,cfg=''):
        p=p.resolve()
        if not p.is_relative_to(self.input) or not p.is_file():
            raise ValueError('原生文档不在任务副本里。')
        self.status('只读载入 '+p.name)
        self.sw.SetCurrentWorkingDirectory(str(p.parent))
        e,w=self.ref(),self.ref()
        kind=2 if p.suffix.lower()=='.sldasm' else 1
        # swOpenDocOptions: Silent | ReadOnly | OverrideDefaultLoadLightweight.
        doc=self.sw.OpenDoc6(str(p),kind,3|(64 if kind==2 else 0),cfg,e,w)
        if doc is None or Path(_prop(doc,'GetPathName','')).resolve()!=p:
            raise RuntimeError(f'无法载入 {p.name}（SW 错误码 {e.value}），请检查版本、关联文件和文件名冲突。')
        if e.value:
            self.warnings.append(f'{p.name} 载入返回 SW 错误码 {e.value}，请复核。')
        if w.value:
            self.warnings.append(f'{p.name} 载入返回 SW 警告码 {w.value}。')
        return doc

    def export(self,doc,cfg,tag,virtual=False):
        title=_prop(doc,'GetTitle','')
        self.status('转换为 STEP · '+title+' '+cfg)
        err=self.ref()
        active=self.sw.ActivateDoc3(title,False,0,err)
        if not active or _prop(active,'GetPathName','')!=_prop(doc,'GetPathName','!'):
            raise RuntimeError('无法安全激活对应配置，未导出。')
        if cfg and active.ConfigurationManager.ActiveConfiguration.Name!=cfg:
            if not active.ShowConfiguration2(cfg) or active.ConfigurationManager.ActiveConfiguration.Name!=cfg:
                raise RuntimeError('找不到引用配置 '+cfg)
        active.ClearSelection2(True)
        filename=self.run/(_uid(tag,cfg)+'.step')
        result=active.SaveAs3(str(filename),0,3)
        if result or not filename.is_file() or filename.stat().st_size<128:
            raise RuntimeError('导出 STEP 失败，SW 错误码 '+str(result))
        with filename.open('rb') as f:
            if b'ISO-10303-21' not in f.read(512):
                raise RuntimeError('导出的文件不是有效 STEP。')
        return str(filename)

    def metadata(self,model,cfg):
        """Read the actual instance configuration before the general properties."""
        vals=[]
        material=custom=''
        active=_prop(_prop(_prop(model,'ConfigurationManager'),'ActiveConfiguration'),'Name','')
        name=cfg or active
        try:
            database=self.ref(self.pc.VT_BSTR,'')
            material=_material(model.GetMaterialPropertyName2(name,database))
        except Exception:
            pass
        if not material and (not cfg or active==cfg):
            # SW returns the literal "Steel" even on unassigned parts. Only a
            # database-qualified fallback ID is evidence of an assignment.
            legacy=str(_prop(model,'MaterialIdName','') or '')
            if legacy.count('|')>=2 and legacy.split('|',1)[0].strip():
                material=_material(legacy)
        for name in dict.fromkeys((name,'')):
            try:
                manager=model.Extension.CustomPropertyManager(name)
                for prop in _prop(manager,'GetNames',()) or ():
                    if re.search(r'材料|材质|工艺|打印|加工|类别|备注|分类|采购|自制|print|material|manufact|process|make.?or.?buy|description',prop,re.I):
                        raw=self.ref(self.pc.VT_BSTR,'')
                        res=self.ref(self.pc.VT_BSTR,'')
                        try:
                            manager.Get2(prop,raw,res)
                        except Exception:
                            continue
                        val=(res.value or raw.value or '').strip()
                        if val:
                            if re.fullmatch(r'(?:sw[-_ ]*)?(?:材质|材料|原材料|material)(?:名称|牌号|[-_ ]?name)?',prop.strip(),re.I):
                                custom=custom or _material(val)
                                continue
                            if re.search('打印|print',prop,re.I):
                                if val.casefold() in {'1','true','是','yes','y'}:val='打印件'
                                elif val.casefold() in {'0','false','否','no','n'}:val='不打印'
                            vals.append(val[:160])
            except Exception:
                continue
        return dict(native_material=material,custom_material=custom,process=' '.join(vals[:8]))

    def assembly(self,root):
        base=_catalog(self.input,self.status)
        warning=self.warnings
        filename=_inside(self.input,root,{'.sldasm'})
        doc=self.open(filename)
        config=doc.ConfigurationManager.ActiveConfiguration
        child=config.GetRootComponent3(True)
        native={t['native'].casefold():t for t in base['parts'] if t['native']}
        groups={}
        counts=Counter()
        missing=set()
        active_native=set()
        models={}
        suppressed=0
        instances=0
        bad_assemblies=0

        def visit(parent,depth):
            nonlocal instances,suppressed,bad_assemblies
            if depth>80:
                raise ValueError('装配层级异常，请核对引用。')
            kids=_prop(parent,'GetChildren',None)
            if kids is None:
                bad_assemblies+=1
                return
            for c in kids:
                instances+=1
                if instances>50000:
                    raise ValueError('当前内测版只支持 50000 个装配节点。')
                if instances%30==1:
                    self.status(f'读取装配关系与引用配置 · {instances} 个节点')
                state=_prop(c,'GetSuppression2',-1)
                if state==0:
                    suppressed+=1
                    continue
                name=_prop(c,'Name2','未命名组件')
                cfg=_prop(c,'ReferencedConfiguration','') or ''
                path=_prop(c,'GetPathName','') or ''
                virtual=_prop(c,'IsVirtual',False)
                model=_prop(c,'GetModelDoc2')
                real=Path(_prop(model,'GetPathName','') or path)
                kind=real.suffix.lower()
                rel=real.resolve().relative_to(self.input).as_posix() if real.resolve().is_relative_to(self.input) else ''
                islocal=bool(rel and real.is_file())
                if kind=='.sldasm' and model is not None and (virtual or islocal):
                    visit(c,depth+1)
                    continue
                if islocal:active_native.add(rel.casefold())
                block=''
                if state not in (2,3) or model is None or kind!='.sldprt':
                    block='未完整解析组件，请重新打包并核对引用。'
                elif not (islocal or virtual):
                    block='检测到包外引用，请在 Pack and Go 中包含这个文件。'
                elif _prop(c,'IsEnvelope',False):
                    block='包络参考件，请从独立模型导入。'
                else:
                    try:
                        # swBodyInfo_e.swUserBody_e == 0 means the assembly modified this instance.
                        info=self.ref(self.pc.VT_VARIANT,None)
                        bodies=c.GetBodies3(0,info)
                        if not bodies:
                            block='未读取到实体，请先另存实体 STEP。'
                        elif 0 in (info.value or ()):
                            block='装配级加工改变了实体，请核对并导入装配后单件 STEP。'
                    except Exception:
                        block='无法确认装配级几何，请另存单件 STEP 核实。'
                code=rel if islocal else real.name or name
                key=(code.casefold(),cfg,block,name if block else '')
                counts[key]+=1
                if key in groups:continue
                if islocal and rel.casefold() in native:
                    rec=native[rel.casefold()].copy()
                else:
                    rec=dict(name=real.stem or name,native='',source=code,path='',material='',note='',state='review',reason='虚拟零件')
                rec.update(id=_uid(*key),config=cfg,qty_source='SW',qty=1)
                if 'material_source' not in rec:
                    rec.update(_material_fields(rec['name']))
                if block:
                    rec.update(path='',blocked=block,state='review',reason=block)
                    missing.add(name)
                elif model is not None:
                    meta=self.metadata(model,cfg)
                    full_name=rec['name']+' '+Path(code).stem
                    multiple=len(_prop(model,'GetConfigurationNames',()) or ())>1
                    saved=rec['material'] if rec['material_source']=='SW 文件' and not multiple else (
                        '' if rec['material_source']=='SW 未指定' else None)
                    rec.update(_material_fields(full_name,rec['material_bom'],saved,
                                                meta['native_material'],meta['custom_material']))
                    if rec['reason'] not in ('文件名匹配不唯一，请核对几何','较大几何，先核实是否整机'):
                        rec['state'],rec['reason']=_classify(full_name,rec['material'],
                            meta['process']+' '+rec['note'],True,rec['material_conflict'])
                    if _prop(_prop(model,'Extension'),'ToolboxPartType',0):
                        rec.update(state='exclude',reason='SOLIDWORKS Toolbox 标准件')
                    if rec['path'] and not _PILOT.search(rec['name']) and multiple:
                        rec.update(path='',reason='多配置，按 SW 实例引用转换')
                    if _FITTED.search(code) and not _PILOT.search(rec['name']):
                        rec.update(state='review',reason='装配态模型，请核对打印预孔')
                    if not rec['path'] and (rec['state']=='print' or virtual):
                        models[key]=(model,virtual)
                groups[key]=rec

        visit(child,0)
        if not groups:
            raise RuntimeError('所选总装没有可用的零件实例，检查压缩状态与外部引用。')
        for key,rec in groups.items():
            rec['qty']=counts[key]
            if key not in models:continue
            model,virtual=models[key]
            try:
                rec['path']=self.export(model,rec['config'],rec['id'],virtual)
                rec['reason']=rec['reason'].replace('，需 SW 转换','')+' · SW 转换'
            except Exception as ex:
                rec['reason']='STEP 转换失败，'+_message(ex)
                rec['state']='review'
                warning.append(rec['name']+' '+rec['reason'])
        if missing:
            warning.append(f'{len(missing)} 个组件未能确认可打印几何，已单列待核。')
        if bad_assemblies:
            warning.append(f'{bad_assemblies} 个装配无法读取子组件，请核对缺失引用。')
        if suppressed:
            warning.append(f'当前配置跳过 {suppressed} 个被压缩的组件节点。')
        parts=list(groups.values())
        # Keep all unreferenced models available, without adding them to the selected print count.
        for rec in base['parts']:
            if rec['native'].casefold() in active_native:continue
            rec.update(state='exclude',reason='未归入本次总装，请确认后再加入')
            parts.append(rec)
        return dict(parts=_ordered(parts),roots=base['roots'],root=root,config=config.Name,
                    warnings=warning,instances=instances,suppressed=suppressed)


def _worker(run):
    try:
        req=json.loads((run/'in.json').read_text('utf8'))
        with _Session(run).connect() as session:
            if req['op']=='part':
                p=_inside(session.input,req['source'],{'.sldprt'})
                doc=session.open(p,req['config'])
                data=dict(path=session.export(doc,req['config'],req['source']),**session.metadata(doc,req['config']))
            elif req['op']=='batch':
                data=[]
                for i,t in enumerate(req['parts'],1):
                    doc=None
                    try:
                        session.stage=f"{i} / {len(req['parts'])}  ·  "
                        p=_inside(session.input,t['source'],{'.sldprt'})
                        doc=session.open(p,t['config'])
                        path=session.export(doc,t['config'],t['source'])
                        data.append(dict(id=t['id'],path=path,**session.metadata(doc,t['config'])))
                    except Exception as ex:
                        data.append(dict(id=t['id'],error=_message(ex)))
                    finally:
                        if doc is not None and not _prop(session.sw,'Visible',True):
                            with contextlib.suppress(Exception):
                                session.sw.CloseDoc(_prop(doc,'GetTitle'))
            else:
                data=session.assembly(req['root'])
            session.stage=''
            session.status('正在结束独立 SOLIDWORKS 会话…')
        result={'data':data}
    except Exception as ex:
        import traceback
        traceback.print_exc()
        result={'error':_message(ex)}
    (run/'out.json').write_text(json.dumps(result),encoding='utf8')


if __name__=='__main__' and len(sys.argv)==3 and sys.argv[1]=='--sw-worker':
    _worker(Path(sys.argv[2]).resolve())
elif __name__=='__main__' and sys.argv[1:]==['--read-materials']:
    _read_materials()
