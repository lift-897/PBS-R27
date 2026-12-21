"""Bambu Studio adapter for the offline print preparation app.

The template supplies process, printer and filament settings only. No mesh, script,
camera image, plate metadata or sliced data is imported from a Pack and Go ZIP.
"""
import copy
import contextlib
import os
import datetime
import hashlib
import io
import itertools
import json
import math
import re
import shutil
import subprocess
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

XML = '<?xml version="1.0" encoding="UTF-8"?>\n'
CORE = 'http://schemas.microsoft.com/3dmanufacturing/core/2015/02'
PROD = 'http://schemas.microsoft.com/3dmanufacturing/production/2015/06'
BB = 'http://schemas.bambulab.com/package/2021'
REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
MODEL = 'http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel'
SET = 'Metadata/project_settings.config'
META = 'Metadata/model_settings.config'
SLICE = 'Metadata/slice_info.config'
CODE = 'Metadata/plate_1.gcode'
SEQ = 'Metadata/filament_sequence.json'
MAIN = '3D/3dmodel.model'
I3 = '1 0 0 0 1 0 0 0 1'
I4 = '1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1'
PATTERNS = {'inherit','alignedrectilinear','grid','triangles','tri-hexagon',
            'cubic','line','concentric','honeycomb','3dhoneycomb','gyroid',
            'adaptivecubic','supportcubic','lightning','crosshatch','zig-zag',
            'zigzag','crosszag','lockedzag','2dlattice','hilbertcurve'}
import machines
PROFILES = {m:profile['id'] for m,profile in machines.MODELS.items()}
IMAGES = ['plate_1.png','plate_1_small.png','plate_no_light_1.png','top_1.png','pick_1.png']
TYPES = XML + '''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
 <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
 <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
 <Default Extension="png" ContentType="image/png"/>
 <Default Extension="gcode" ContentType="text/x.gcode"/>
</Types>'''
HEADER = (XML + f'<model unit="millimeter" xml:lang="en-US" xmlns="{CORE}" '
          f'xmlns:BambuStudio="{BB}" xmlns:p="{PROD}" requiredextensions="p">\n'
          '<metadata name="BambuStudio:3mfVersion">1</metadata>\n')
ODDS = '3D/_rels/3dmodel.model.rels'


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _dump(element):
    ET.indent(element, space='  ')
    return XML + ET.tostring(element, encoding='unicode') + '\n'


def _meta(el, **items):
    for k, v in items.items():
        ET.SubElement(el,'metadata',key=k,value=str(v))


def _props(el):
    return {m.get('key'): m.get('value') for m in el.findall('metadata') if m.get('key')}


def _rels(entries):
    root = ET.Element('Relationships',xmlns=REL)
    for idx, (target, kind) in enumerate(entries,1):
        ET.SubElement(root,'Relationship',Target='/'+target,Id=f'rel-{idx}',Type=kind)
    return _dump(root)


def _main_header(cfg):
    version = str(cfg.get('version',''))
    if not re.fullmatch(r'\d+(\.\d+){3}',version):
        version = '02.09.01.70'
    day = datetime.date.today().isoformat()
    return (HEADER + f'<metadata name="Application">BambuStudio-{version}</metadata>\n'
            f'<metadata name="CreationDate">{day}</metadata>\n'
            f'<metadata name="ModificationDate">{day}</metadata>\n')


def read_template(template):
    """Read only a local trusted profile. The controller must never take this from a parts archive."""
    path = Path(template)
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            _check(z.getinfo(SET).file_size < 8*1024*1024, '打印模板参数文件异常')
            cfg = json.loads(z.read(SET))
    else:
        cfg = json.loads(path.read_text(encoding='utf-8-sig'))
    _check(isinstance(cfg, dict) and cfg.get('filament_ids') and cfg.get('printer_model'),
           '模板缺少机型或耗材信息。请使用 Bambu Studio 保存的完整工程。')
    return cfg


def _configure(template,machine,nozzle):
    base = template if isinstance(template,dict) else read_template(template)
    _check(machine in PROFILES and base['printer_model']=='Bambu Lab '+machine,'机型和打印模板不匹配')
    _check(not base.get('pbs_geometry_only'),'仅有几何尺寸，不能导出含工艺的工程。')
    machines.validate(machine,nozzle,float(base['nozzle_diameter'][0]))
    cfg = copy.deepcopy(base)
    count = len(cfg['filament_ids'])
    _check(0<count<=64 and len(cfg.get('filament_settings_id',[]))==count,
           '耗材配置异常，无法导出')
    _check(len(cfg.get('nozzle_diameter',[])) >= nozzle, '该模板不含所选喷嘴')
    _check(cfg.get('print_sequence','by layer')=='by layer',
           '模板采用逐件打印。内测版只支持按层打印，请选择按层打印的模板。')
    for k in ('support_filament','support_interface_filament','solid_infill_filament',
              'sparse_infill_filament','wall_filament'):
        _check(str(cfg.get(k,0)) in ('0','1'),f'模板的 {k} 指向另一卷耗材。请先在模板中确认单色打印。')
    if len(machines.MODELS[machine]['tools'])>1:
        cfg['filament_map_mode']='Manual'
        for k, offset in [('filament_map',0),('filament_nozzle_map',1)]:
            arr=cfg.get(k) or [str(1-offset)]*count
            _check(len(arr)==count,f'模板 {k} 与耗材数量不一致')
            cfg[k]=[str(nozzle-offset)]+arr[1:]
    changed={k for k in cfg if base.get(k)!=cfg[k]}
    _check(changed <= {'filament_map_mode','filament_map','filament_nozzle_map'},
           '模板参数保护失败')
    return cfg


def _overrides(item, pattern):
    density = int(item['infill'])
    _check(0<=density<=100 and float(item['infill'])==density,'填充密度须为 0–100 之间的整数')
    options={'sparse_infill_density': str(density)+'%'}
    pattern = {'rectilinear':'zig-zag','stars':'tri-hexagon','cubicsubdivision':'adaptivecubic'}.get(pattern,pattern) or 'inherit'
    _check(pattern in PATTERNS, '暂不支持的填充图案 '+str(pattern))
    if pattern!='inherit':
        options['sparse_infill_pattern']=pattern
    mode=item.get('support') or 'inherit'
    _check(mode in ('inherit','auto','off','tree','normal'),'支撑选项不正确')
    if mode!='inherit':
        options['enable_support']='0' if mode=='off' else '1'
        if mode in ('tree','normal'):
            options['support_type']=mode+'(auto)'
    return options


def cavity_zones(mesh):
    """Find closed internal shells. Detection alone never paints a support blocker."""
    import numpy as np
    import trimesh
    if mesh.body_count<2:
        return []
    zones=[]
    for idx in trimesh.graph.connected_components(mesh.face_adjacency,
                nodes=np.arange(len(mesh.faces)), engine='scipy'):
        if len(idx)<4:
            continue
        idx=np.asarray(idx,dtype=np.int64)
        shell=mesh.submesh([idx],append=True,repair=False)
        if shell.is_watertight and shell.is_winding_consistent and shell.volume < -1e-6:
            ids=idx[mesh.face_normals[idx,2]<-.1]
            # Use stable triangle order, even if the graph backend changes.
            if len(ids):
                zones.append((sorted(ids.tolist()),shell))
    return sorted(zones,key=lambda z:z[0][0])


def _name(value):
    s=re.sub(r'[\x00-\x1f<>:"/\\|?*;&]+','_',str(value))[:86].strip(' .')
    if re.match(r'(?i)^(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)',s):
        s='_'+s
    return s or 'Part'


def _model_files(job,cfg,machine,nozzle,items,pattern,stem,warnings):
    import trimesh
    import numpy as np
    raw=job/'project.3mf'
    root=ET.Element('config')
    plate=ET.Element('plate')
    count=len(cfg['filament_ids'])
    mapping=cfg.get('filament_map') or ['1']*count
    volumes=cfg.get('filament_volume_map') or ['0']*count
    _meta(plate,plater_id=1,plater_name=stem,locked='false',
          filament_map_mode=cfg.get('filament_map_mode','Auto For Flush'),
          filament_maps=' '.join(mapping),filament_volume_maps=' '.join(volumes),
          thumbnail_file='Metadata/plate_1.png',thumbnail_no_light_file='Metadata/plate_no_light_1.png',
          top_file='Metadata/top_1.png',pick_file='Metadata/pick_1.png')
    assembled=ET.Element('assemble')
    cuts=ET.Element('objects')
    rels=[]
    resources=[_main_header(cfg),'<resources>']
    build=[f'<build p:UUID="{uuid.uuid4()}">']
    records=[]
    names=set()
    _check(1<=len(items)<=256,'每盘需要 1–256 个零件')
    with zipfile.ZipFile(raw,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=4) as z:
        z.writestr('[Content_Types].xml',TYPES)
        z.writestr('_rels/.rels',_rels([(MAIN,MODEL),
             ('Metadata/plate_1.png',REL+'/metadata/thumbnail'),
             ('Metadata/plate_1.png',BB+'/cover-thumbnail-middle'),
             ('Metadata/plate_1_small.png',BB+'/cover-thumbnail-small')]))
        z.writestr(SET,json.dumps(cfg,ensure_ascii=False,indent=4))
        h=ET.Element('config')
        hd=ET.SubElement(h,'header')
        ET.SubElement(hd,'header_item', key='X-BBL-Client-Type',value='slicer')
        ET.SubElement(hd,'header_item', key='X-BBL-Client-Version',value=str(cfg.get('version','02.09.01.70')))
        z.writestr(SLICE,_dump(h))
        z.writestr(SEQ,json.dumps({'plate_1':{'nozzle_sequence':[],'optimal_assignment':[],'sequence':[]}}))
        for i,item in enumerate(items,1):
            label=_name(item.get('name','Part'))
            if label.casefold() in names:
                label+=f'_{i:02}'
            while label.casefold() in names:
                label+='_'
            names.add(label.casefold())
            opts=_overrides(item,pattern)
            if item.get('guard'):
                from spaghetti import export_options
                opts.update(export_options(item,cfg,nozzle))
            path=Path(item['path'])
            mesh=trimesh.load_mesh(path,file_type='stl')
            _check(mesh.is_volume, f'{label} 网格未闭合或法向异常，请先修复。')
            mid=mesh.bounds.mean(axis=0)
            mesh.apply_translation(-mid)
            w,h,d=map(float,mesh.extents)
            x,y=float(item['x']),float(item['y'])
            x0,x1,depth,zmax=machines.limits(machine,nozzle)
            heights=cfg.get('extruder_printable_height') or []
            height=heights[nozzle-1] if len(heights)>=nozzle else cfg['printable_height']
            _check(machines.allowed(machine,nozzle,x-w/2,y-h/2,x+w/2,y+h/2) and 0<d<=min(zmax,float(height))+.001,
                   f'{label} 超出 {machine} 当前喷嘴可打印范围')
            blocks=set()
            zones=cavity_zones(mesh)
            selected=item.get('maskZones',[])
            _check(isinstance(selected,list) and all(type(k) is int and 0<=k<len(zones) for k in selected),
                   '内腔编号已变化，请重新核对。')
            for k in selected:
                blocks.update(zones[k][0])
            if zones:
                warnings.append(f'{label} 封闭内腔 {len(zones)} 个，依确认屏蔽 {len(selected)} 个腔顶。复核桥接及支撑可取出性。')
            oid,pid=str(i*2),str(i*2-1)
            loc=f'3D/Objects/object_{i}.model'
            tr=f'{I3} {x:.10g} {y:.10g} {d*.5:.10g}'
            pv=uuid.uuid4()
            with z.open(loc,'w') as sub:
                sub.write((HEADER+f'<resources><object id="{pid}" p:UUID="{pv}" type="model"><mesh><vertices>\n').encode())
                for a in range(0,len(mesh.vertices),8192):
                    sub.write(''.join('<vertex x="%.10g" y="%.10g" z="%.10g"/>\n'%tuple(v) for v in mesh.vertices[a:a+8192]).encode())
                sub.write(b'</vertices><triangles>\n')
                for a in range(0,len(mesh.faces),8192):
                    sub.write(''.join(('<triangle v1="%d" v2="%d" v3="%d"'%tuple(f))+(' paint_supports="8"' if fid in blocks else '')+'/>\n' for fid,f in enumerate(mesh.faces[a:a+8192],a)).encode())
                sub.write(b'</triangles></mesh></object></resources><build/></model>\n')
            rels.append((loc,MODEL))
            resources.append(f'<object id="{oid}" p:UUID="{uuid.uuid4()}" type="model"><components><component p:path="/{loc}" objectid="{pid}" p:UUID="{uuid.uuid4()}" transform="{I3} 0 0 0"/></components></object>')
            build.append(f'<item objectid="{oid}" p:UUID="{uuid.uuid4()}" transform="{tr}" printable="1"/>')
            obj=ET.SubElement(root,'object',id=oid)
            _meta(obj,name=label,extruder=1,**opts)
            ET.SubElement(obj,'metadata',face_count=str(len(mesh.faces)))
            part=ET.SubElement(obj,'part',id=pid,subtype='normal_part',uuid=str(pv))
            _meta(part,name=label,matrix=I4,source_file=label+'.stl',source_object_id=0,
                  source_volume_id=0,source_offset_x=mid[0],source_offset_y=mid[1],source_offset_z=mid[2])
            ET.SubElement(part,'mesh_stat',face_count=str(len(mesh.faces)),edges_fixed='0',degenerate_facets='0',
                          facets_removed='0',facets_reversed='0',backwards_edges='0')
            _meta(ET.SubElement(plate,'model_instance'),object_id=oid,instance_id=0,identify_id=100+i)
            ET.SubElement(assembled,'assemble_item',object_id=oid,instance_id='0',transform=tr,offset='0 0 0')
            ET.SubElement(assembled,'assemble_item',object_id=oid,volume_id='0',transform=I3+' 0 0 0')
            ET.SubElement(ET.SubElement(cuts,'object',id=str(i)),'cut_id',id='0',check_sum='1',connectors_cnt='0')
            records.append(dict(id=100+i,label=label,path=path,x=x,y=y,h=d,opts=opts,blocks=len(blocks)))
        root.extend([plate,assembled])
        z.writestr(MAIN,'\n'.join(resources+['</resources>']+build+['</build>','</model>','']))
        z.writestr(ODDS,_rels(rels))
        z.writestr(META,_dump(root))
        z.writestr('Metadata/cut_information.xml',_dump(cuts))
    return raw,records


# Values defined per extruder variant in Studio's saved project. Loading the exact
# per-filament profile avoids the CLI upload path replacing prime volume by 45.
_VARIANT_KEYS=set("""filament_adaptive_volumetric_speed filament_bridge_speed filament_cooling_before_tower
filament_deretraction_speed filament_enable_overhang_speed filament_extruder_variant filament_flow_ratio
filament_flush_temp filament_flush_temp_fast filament_flush_volumetric_speed filament_long_retractions_when_cut
filament_max_volumetric_speed filament_overhang_1_4_speed filament_overhang_2_4_speed filament_overhang_3_4_speed
filament_overhang_4_4_speed filament_overhang_totally_speed filament_pre_cooling_temperature
filament_pre_cooling_temperature_nc filament_preheat_temperature_delta filament_ramming_travel_time
filament_ramming_travel_time_nc filament_ramming_volumetric_speed filament_ramming_volumetric_speed_nc
filament_retract_before_wipe filament_retract_length_nc filament_retract_restart_extra filament_retract_when_changing_layer
filament_retraction_distances_when_cut filament_retraction_length filament_retraction_minimum_travel filament_retraction_speed
filament_wipe filament_wipe_distance filament_z_hop filament_z_hop_types long_retractions_when_ec nozzle_temperature
nozzle_temperature_initial_layer override_process_overhang_speed retraction_distances_when_ec slow_down_min_speed
volumetric_speed_coefficients""".split())


def _profiles(job,cfg):
    files=[]
    indices=cfg.get('filament_self_index',[])
    for i,name in enumerate(cfg['filament_settings_id']):
        f={'type':'filament','name':name,'from':'system','instantiation':'true',
           'version':cfg.get('version','02.09.01.70'),'filament_id':cfg['filament_ids'][i],
           'filament_settings_id':[name]}
        for k in ('filament_prime_volume','filament_colour','filament_type','filament_start_gcode','filament_end_gcode'):
            if k in cfg:
                f[k]=[cfg[k][i]]
        for k in _VARIANT_KEYS:
            vals=cfg.get(k)
            if not isinstance(vals,list):
                continue
            if indices and len(vals)==len(indices):
                f[k]=[v for idx,v in zip(indices,vals) if str(idx)==str(i+1)]
            elif len(vals)==len(cfg['filament_ids']):
                f[k]=[vals[i]]
        filename=f'f{i+1}.json'
        (job/filename).write_text(json.dumps(f,ensure_ascii=False,indent=2),encoding='utf-8')
        files.append(filename)
    return ';'.join(files)


@contextlib.contextmanager
def _slice_slot():
    # One background slice per Windows session across all PBS windows.
    # Windows releases the handle when its owner exits, even after a crash.
    if os.name != 'nt':
        yield
        return
    import ctypes as ct
    kernel=ct.WinDLL('kernel32',use_last_error=True)
    create=kernel.CreateEventW
    create.argtypes=[ct.c_void_p,ct.c_int,ct.c_int,ct.c_wchar_p]
    create.restype=ct.c_void_p
    ct.set_last_error(0)
    handle=create(None,1,0,r'Local\PBS_R27_StudioSlice')
    existing=ct.get_last_error()==183
    _check(handle,'无法确认切片任务状态，请稍后重试。')
    try:
        _check(not existing,'已有 PBS 窗口正在切片。请在当前任务完成后再试。')
        yield
    finally:
        kernel.CloseHandle(ct.c_void_p(handle))


def _available_memory():
    if os.name!='nt':
        return math.inf
    import ctypes as ct
    class Memory(ct.Structure):
        _fields_=[('length',ct.c_uint32),('load',ct.c_uint32)]+[
            (key,ct.c_uint64) for key in
            ('physical','free','commit','available','virtual','address','reserved')]
    info=Memory()
    info.length=ct.sizeof(info)
    _check(ct.windll.kernel32.GlobalMemoryStatusEx(ct.byref(info)), '无法核对系统剩余内存，已停止切片。')
    return min(info.free,info.available,info.address)


def _run_cli(job,cfg,studio):
    args=[str(studio),'--arrange','0','--slice','1','--debug','2','--export-3mf',
          'sliced.3mf','--load-filaments',_profiles(job,cfg),'project.3mf']
    with _slice_slot():
        # Local PBS headroom rule, not a printer setting or a Studio requirement.
        _check(_available_memory()>=2*1024**3,
               'Windows 可用内存或可提交内存不足 2 GiB，本盘未启动切片。请先保存工作、释放内存或拆分打印盘。')
        try:
            proc=subprocess.run(args,cwd=job,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
                                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=1200)
        except subprocess.TimeoutExpired:
            raise RuntimeError('Bambu Studio 切片超过 20 分钟，已中止本盘。') from None
        except (MemoryError,OSError) as exc:
            raise RuntimeError('无法启动本盘切片，请核对可用内存和 Bambu Studio 安装。') from exc
    _check(proc.returncode not in (0xC0000017,0xC000009A,0xC000012D,0xC0000005),
           'Bambu Studio 内存不足或异常退出，本盘未通过复核。请保存工作并检查可用内存和预设。')
    report=job/'result.json'
    info=json.loads(report.read_text('utf-8-sig')) if report.exists() else {}
    _check(proc.returncode==0 and info.get('return_code')==0 and (job/'sliced.3mf').exists(),
           'Bambu Studio 未完成切片。'+str(info.get('error_string','返回代码 '+str(proc.returncode)))[:320])
    return info


def _thumbnails(records, machine, cfg):
    """Top projections for editable projects exported without slicing."""
    import trimesh
    import numpy as np
    from PIL import Image, ImageDraw, ImageColor
    width,depth=machines.MODELS[machine]['bed']
    dim=max(width,depth)
    scale=1024/dim
    top=Image.new('RGBA',(1024,1024))
    pick=Image.new('RGBA',(512,512))
    renderer,ids=ImageDraw.Draw(top),ImageDraw.Draw(pick)
    try:
        color=ImageColor.getrgb(cfg['filament_colour'][0][:7])
    except (KeyError,IndexError,ValueError):
        color=(176,186,195)
    for r in records:
        mesh=trimesh.load_mesh(r['path'],file_type='stl')
        points=(mesh.vertices-mesh.bounds.mean(axis=0))[:,:2]
        points=points*np.array([1,-1])+[r['x']+(dim-width)*.5,(dim+depth)*.5-r['y']]
        points*=scale
        f=mesh.faces[mesh.face_normals[:,2]>1e-6]
        key=r['id']
        for triangle in points[f]:
            poly=tuple(map(tuple,triangle))
            renderer.polygon(poly,fill=(*color,255))
            ids.polygon([(x*.5,y*.5) for x,y in poly],fill=(key&255,(key>>8)&255,0,255))
    def png(im):
        stream=io.BytesIO()
        im.save(stream,format='PNG')
        return stream.getvalue()
    top=top.resize((512,512),Image.Resampling.LANCZOS)
    crop=top.crop(top.getbbox()) if top.getbbox() else top
    size=round(max(crop.size)*1.15)
    view=Image.new('RGBA',(size,size))
    view.paste(crop,((size-crop.width)//2,(size-crop.height)//2))
    return {'Metadata/'+k:png(v) for k,v in zip(IMAGES,[
        view.resize((512,512),Image.Resampling.LANCZOS),
        view.resize((128,128),Image.Resampling.LANCZOS),
        view.resize((512,512),Image.Resampling.LANCZOS),top,pick])}


def _settings_check(z,cfg,records,cli=False):
    effective=json.loads(z.read(SET))
    diff={k for k in cfg if k not in effective or cfg[k]!=effective[k]}
    extras=set(effective)-set(cfg)
    if cli:
        if not any(effective.get('inherits_group',[])):
            extras.discard('inherits_group')
        if effective.get('filament_map_2')==['1']:
            extras.discard('filament_map_2')
    diff.update(extras)
    _check(not diff,'检测到切片器改动了受保护的模板参数，已停止输出打印文件。'+', '.join(sorted(diff)[:8]))
    root=ET.fromstring(z.read(META))
    _check(len(root.findall('plate'))==1,'工程盘数校验失败')
    objs={_props(o)['name']:o for o in root.findall('object')}
    _check(len(objs)==len(records)==len(root.findall('plate/model_instance')),'零件数量不匹配')
    for row in records:
        name=row['label']
        _check(name in objs,f'工程中缺少 {name}')
        obj=_props(objs[name])
        _check(obj.get('extruder')=='1' and all(obj.get(k)==v for k,v in row['opts'].items()),
               f'{name} 的逐件参数或料位未按指定值写入')
    plate=_props(root.find('plate'))
    _check(plate['filament_maps'].split()[0]==str(cfg.get('filament_map',['1'])[0]),
           '盘内耗材映射与模板不一致')


def _clearance(bounds):
    """Conservative gap between first-layer bounding boxes, including supports."""
    gaps=[]
    for p,q in itertools.combinations(bounds,2):
        a,b=p['bbox'],q['bbox']
        g=math.hypot(max(0,a[0]-b[2],b[0]-a[2]),max(0,a[1]-b[3],b[1]-a[3]))
        gaps.append((g,p['name'],q['name']))
    return min(gaps) if gaps else None


def _check_print_segments(g, expected):
    """Validate plate object IDs even when a one-object job omits skip markers."""
    begin=g.find(b'; CHANGE_LAYER')
    end=g.rfind(b'; stop printing object')
    labels=rb'^; start printing object, unique label id: (\d+)\r?$'
    if len(expected)==1 and end<0 and b'; start printing object' not in g:
        # Studio 02.09 writes OBJECT_ID once per layer for a lone object.
        # Restrict the scan to the same print interval, excluding shutdown.
        end=g.rfind(b'\n; MACHINE_END_GCODE_START')
        _check(end>g.rfind(b'; CHANGE_LAYER') and
               g.find(b'\n; MACHINE_END_GCODE_START')==end,'G-code 缺少单件打印结束标记')
        labels=rb'^; OBJECT_ID: ([^\r\n]*)\r?$'
    _check(0<begin<end,'G-code 缺少模型打印段')
    _check(not re.compile(rb'^(?:T[0-9]+|M6(?:00|20|21)\b|M400 U1|M25\b|; FEATURE: Prime tower|; FEATURE: Wipe tower)',re.M).search(g,begin,end),
           '发现换料、切换喷嘴或暂停指令，请检查工程')
    found={m[1] for m in re.compile(labels,re.M).finditer(g,begin,end)}
    _check(found=={key.encode('ascii') for key in expected},'模型路径数量与清单不符')


def _validate_slice(z,cfg,records,machine,nozzle,info):
    _settings_check(z,cfg,records,cli=True)
    _check(len(info.get('sliced_plates',[]))==1,'切片器没有输出一份完整的单盘记录')
    data=info['sliced_plates'][0]
    _check(not data.get('warning_message'),'切片器提示需要复核。'+str(data.get('warning_message'))[:320])
    _check(data.get('filament_change_times')==0 and len(data['filaments'])==1 and
           data['filaments'][0]['filament_id']==cfg['filament_ids'][0],'切片料位不符或存在中途换料')
    expected={str(row['id']):row['label'] for row in records}
    actual={obj['name']:obj for obj in data['objects']}
    _check(len(records)==len(expected)==len(actual)==len(data['objects']) and
           set(actual)==set(expected.values()),'切片器未处理全部零件')
    for r in records:
        b=actual[r['label']]['bbox']
        _check(abs(r['x']-b['x']-.5*b['width'])<.02 and abs(r['y']-b['y']-.5*b['depth'])<.02 and
               abs(r['h']-b['height'])<.02 and abs(b['z'])<.02,'切片位置或尺寸与排盘不符')
    sl=ET.fromstring(z.read(SLICE))
    plate=sl.find('plate')
    props=_props(plate)
    _check(props.get('index')=='1' and props.get('outside')=='false' and props.get('pause_count')=='0',
           '切片存在越界、暂停或盘号错误')
    _check(props.get('printer_model_id','') in ('',PROFILES[machine]),'切片机型不符')
    _check(len(plate.findall('object'))==len(expected) and
           {o.get('identify_id'):o.get('name') for o in plate.findall('object') if o.get('skipped')=='false'}==expected,
           '打印文件中的零件发生遗漏或错配')
    _check(not plate.findall('warning'),'切片警告，请在 Bambu Studio 中打开工程检查')
    _check(len(plate.findall('filament'))==1 and plate.find('filament').get('id')=='1' and
           plate.find('filament').get('tray_info_idx')==cfg['filament_ids'][0],'耗材用量记录与选择不一致')
    _check(len(plate.findall('nozzle'))==1 and plate.find('nozzle').get('extruder_id')==str(nozzle) and
           abs(float(plate.find('nozzle').get('nozzle_diameter'))-float(cfg['nozzle_diameter'][nozzle-1]))<.0001,
           '喷嘴编号或直径不一致')
    seq=json.loads(z.read(SEQ))['plate_1']
    _check(seq.get('sequence')==[1] and seq.get('nozzle_sequence')==[nozzle-1] and
           props['filament_maps'].split()[0]==str(nozzle),'实际打印喷嘴或料位序列不符')
    box=json.loads(z.read('Metadata/plate_1.json'))
    _check({o.get('name') for o in box['bbox_objects'] if o.get('area',0)>0}==set(expected.values()),
           '部分零件没有首层接触面，需复核方向与支撑')
    x0,x1,depth,_=machines.limits(machine,nozzle)
    x,y,r,t=box['bbox_all']
    _check(x>=x0-.01 and y>=-.01 and r<=x1+.01 and t<=depth+.01,
           '首层（含支撑）超出当前喷嘴的可打印区域，请改变排盘。')
    g=z.read(CODE)
    digest=hashlib.md5(g,usedforsecurity=False).hexdigest()
    _check(digest==z.read(CODE+'.md5').decode().strip().lower(),'G-code 校验失败')
    _check(b'; EXECUTABLE_BLOCK_END' in g[-128:],'G-code 缺少结束段')
    header=dict(l[2:].split(' = ',1) for l in g[:200000].decode('utf8','replace').splitlines()
                if l.startswith('; ') and ' = ' in l)
    for k in ['printer_model','layer_height','wall_loops','sparse_infill_density','sparse_infill_pattern',
              'support_type','enable_support','initial_layer_print_height','top_shell_layers',
              'bottom_shell_layers','print_sequence','brim_type','xy_hole_compensation',
              'xy_contour_compensation','elefant_foot_compensation'] + [
              k for k in cfg if 'prime_tower' in k and isinstance(cfg.get(k),str)]:
        if k in cfg:
            _check(header.get(k)==str(cfg[k]),'G-code 参数校验不符。'+k)
    _check(header['filament_map'].split(',')[0]==str(nozzle) and
           header['filament_nozzle_map'].split(',')[0]==str(nozzle-1),'G-code 喷嘴选择不符')
    _check(re.search(rb'^; filament: 1\r?$',g,re.M),'G-code 含非预期料位')
    _check_print_segments(g,expected)
    layers=int(re.search(rb'; total layer number: (\d+)',g)[1])
    _check(layers==g.count(b'; CHANGE_LAYER') and layers>0,'G-code 层数异常')
    md=plate.find("metadata[@key='printer_model_id']")
    if md is None:
        _meta(plate, printer_model_id=PROFILES[machine])
    else:
        md.set('value',PROFILES[machine])
    secs=int(props['prediction'])
    # Some Studio CLI versions leave this optional estimate uninitialized.
    t=plate.find("metadata[@key='first_layer_time']")
    if t is not None and not 0<=float(t.get('value'))<=secs:
        t.set('value','0.000000')
    import pathcheck
    paths=pathcheck.inspect(g,records,machine,nozzle,cfg)
    return sl,dict(seconds=secs,grams=float(props['weight']),layers=layers,
                   first_layer_gap_mm=paths.get('first_layer_gap_mm'),
                   closest_parts=paths.get('closest_parts',[]),paths=paths)


def _editable(raw,target,cfg,records,images):
    with zipfile.ZipFile(raw) as z,zipfile.ZipFile(target,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=4) as pro:
        for n in z.namelist():
            pro.writestr(n,z.read(n))
        for n,data in images.items():
            pro.writestr(n,data)
    with zipfile.ZipFile(target) as z:
        _check(z.testzip() is None,'工程压缩包不完整')
        _settings_check(z,cfg,records)
        _check(sum(z.read(p).count(b'paint_supports="8"') for p in z.namelist() if p.startswith('3D/Objects/'))==
               sum(r['blocks'] for r in records),'封闭内腔屏蔽信息丢失')


def _print_file(source,target,cfg,sl,stats):
    meta=ET.Element('config')
    plate=ET.fromstring(source.read(META)).find('plate')
    for t in list(plate):
        if t.tag!='metadata':
            plate.remove(t)
    if 'pattern_bbox_file' not in _props(plate):
        _meta(plate,pattern_bbox_file='Metadata/plate_1.json')
    meta.append(plate)
    with zipfile.ZipFile(target,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=5) as dst:
        for n in ('[Content_Types].xml','_rels/.rels',*['Metadata/'+v for v in IMAGES],
                  CODE,CODE+'.md5','Metadata/_rels/model_settings.config.rels',
                  SEQ,'Metadata/cut_information.xml'):
            dst.writestr(n,source.read(n))
        bbox=json.loads(source.read('Metadata/plate_1.json'))
        if not 0<=float(bbox.get('first_layer_time',0))<=stats['seconds']:
            bbox['first_layer_time']=0.0
        dst.writestr('Metadata/plate_1.json',json.dumps(bbox,ensure_ascii=False,separators=(',',':')))
        dst.writestr(SET,json.dumps(cfg,ensure_ascii=False,indent=4))
        dst.writestr(SLICE,_dump(sl))
        dst.writestr(META,_dump(meta))
        dst.writestr(MAIN,_main_header(cfg)+'<resources/>\n<build/>\n</model>\n')
    with zipfile.ZipFile(target) as check:
        _check(check.testzip() is None and check.read(CODE)==source.read(CODE),'切片封装校验失败')
        _check(json.loads(check.read(SET))==cfg,'模板参数保护校验失败')


def export(template:Path, machine:str, nozzle:int, items:list, settings:dict, out:Path, progress=print):
    """Write a single plate into out. Never transfers data to a printer.

    A print-only request must never deliver an editable file as a fallback.
    settings['studio'] is a trusted local path, not an archive member.
    """
    mode=settings.get('mode','both' if settings.get('slice',False) else 'project')
    _check(mode in ('project','print','both'),'不支持的导出格式')
    out=Path(out)
    out.mkdir(parents=True,exist_ok=True)
    nozzle=int(nozzle)
    # Pin the exact reviewed configuration through model generation and slicing.
    base=read_template(template)
    if settings.get('_approved') is not None:
        _check(settings['_approved']==base,'模板或耗材设置已变化，请重新核对。')
    import catalog_profiles
    diameter=settings.get('diameter',.4)
    machines.validate(machine,nozzle,diameter)
    cfg=_configure(base,machine,nozzle)
    _check(float(cfg['nozzle_diameter'][nozzle-1])==diameter,'喷嘴直径与所选工艺不匹配。')
    if not catalog_profiles.legacy(machine,diameter):
        _check(mode=='project','此组合仅可导出可编辑工程。')
        review=catalog_profiles.audit(settings.get('studio'),machine,nozzle,diameter,base)
        _check(review['project'],'机型或预设未通过复核。')
    stem=_name(settings.get('prefix') or f'Plate_{machine}_N{nozzle}')
    base=stem
    counter=1
    while any((out/(stem+ext)).exists() for ext in ('.3mf','.gcode.3mf')):
        counter+=1
        stem=f'{base}_{counter:02d}'
    result=dict(files=[],warnings=[],grams=0.,seconds=0,layers=0,sliced=False)
    warnings=result['warnings']
    result['prime_tower']=cfg.get('enable_prime_tower')=='1'
    result['profile_sha256']=hashlib.sha256(Path(template).read_bytes()).hexdigest()
    progress(f'{machine} · 喷嘴 {nozzle} · 正在写入 {len(items)} 个零件及逐件工艺')
    with tempfile.TemporaryDirectory(prefix='SWPrint_') as tmp:
        job=Path(tmp)
        raw,records=_model_files(job,cfg,machine,nozzle,items,settings.get('pattern','inherit'),stem,warnings)
        project=job/'editable.3mf'
        printing=job/'ready.gcode.3mf'
        images={}
        if mode!='project':
            try:
                studio=Path(settings.get('studio') or '')
                _check(studio.is_file() and studio.name.lower()=='bambu-studio.exe','未找到本机 Bambu Studio')
                progress(f'Bambu Studio 正在切片 {stem}')
                info=_run_cli(job,cfg,studio.resolve())
                progress('核对喷嘴、料位、逐件填充、支撑和擦料塔参数')
                with zipfile.ZipFile(job/'sliced.3mf') as z:
                    sl,stats=_validate_slice(z,cfg,records,machine,nozzle,info)
                    _print_file(z,printing,cfg,sl,stats)
                    images={'Metadata/'+n:z.read('Metadata/'+n) for n in IMAGES}
                result.update(stats,sliced=True)
                warnings.extend(stats['paths']['warnings'])
            except Exception as exc:
                result['slice_error']=str(exc) or type(exc).__name__
                warnings.append(('未输出本盘上机文件。' if mode=='print' else '本盘仅导出可编辑工程。')+result['slice_error'])
        if mode!='print':
            if not images:
                images=_thumbnails(records,machine,cfg)
            _editable(raw,project,cfg,records,images)
        for p,suffix in [(project,'.3mf'),(printing,'.gcode.3mf')]:
            if p==project and mode=='print':
                continue
            if p==printing and not result['sliced']:
                continue
            target=out/(stem+suffix)
            with p.open('rb') as src,target.open('xb') as sink:
                shutil.copyfileobj(src,sink)
            result['files'].append(target.name)
    progress('单盘文件校验完成')
    return result
