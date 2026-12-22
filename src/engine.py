"""Single-user local beta. Jobs contain private working copies. Do not run a public server."""
from pathlib import Path
import zipfile, json, os, time, re, secrets, traceback, shutil, hashlib, threading, sys, datetime, math
import importer,layout,machines,catalog_profiles,storage
from branding import DISPLAY_NAME
ROOT=Path(__file__).resolve().parent
DATA=Path(os.getenv('SWPRINT_DATA') or Path(os.environ['LOCALAPPDATA'])/'SWPrintStudio')
DATA.mkdir(parents=True,exist_ok=True)
def save(path,x):
 tmp=path.with_suffix('.tmp')
 tmp.write_text(json.dumps(x,ensure_ascii=False,allow_nan=False),encoding='utf8')
 os.replace(tmp,path)
def read(path):
 return json.loads(path.read_text('utf-8-sig'))
def require(ok,msg):
 if not ok:raise ValueError(msg)
def needs_analysis(part):
 return not part.get('geo') or bool(part.get('error'))
def cut_edits(part):
 return [[h['id'],h.get('delta') or 0,h.get('target')]+([False] if h.get('fillets') and h.get('keepFillet') is False else []) for h in part['geo']['holes']
         if h.get('delta') or h.get('target') is not None]
def file_digest(path):
 with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def safe(base,p):
 p=Path(p).resolve()
 require(p.is_relative_to(base.resolve()) and p!=base.resolve(),'任务路径无效')
 return p
def detect():
 paths=[Path(r'D:\Bambu Studio\bambu-studio.exe'),Path(os.getenv('ProgramFiles','C:/Program Files'))/'Bambu Studio/bambu-studio.exe',Path(os.getenv('LOCALAPPDATA',''))/'Bambu Studio/bambu-studio.exe']
 try:
  import winreg
  key=r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\bambu-studio.exe'
  for hive in (winreg.HKEY_LOCAL_MACHINE,winreg.HKEY_CURRENT_USER):
   try:paths.append(Path(winreg.QueryValue(hive,key).strip('"')))
   except OSError:pass
 except Exception:pass
 return next((str(f) for f in paths if f.is_file()),'')
def cad_present():
 try:
  import winreg
  with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,r'SldWorks.Application\CLSID'):return True
 except Exception:return False
def result_name(s):
 return re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',s).strip(' .')[:36] or '任务'
def newname():
 return time.strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(3)
def base_config():
 return dict(machine='H2D',nozzle=2,diameter=.4,pattern='inherit',gap=20,price=100,nest=True,strict_official=True)
def hole_key(h):
 # Do not attach an earlier compensation to a different bore after re-indexing.
 def rounded(values):return tuple(round(float(v),4) for v in values)
 axis=rounded(h.get('axis',[]));axis=min(axis,tuple(-v for v in axis))
 dims=rounded(h.get(key) or 0 for key in ('depth','d','w','h','r'))
 return h.get('kind'),rounded(h.get('center',[])),axis,dims

def carry_holes(old,new):
 from collections import Counter
 from geo import hole_delta
 prev=old.get('holes',[]);current=new['holes']
 before=Counter(map(hole_key,prev));after=Counter(map(hole_key,current))
 mapping={hole_key(h):h for h in current}
 unresolved=[]
 for h in prev:
  target=h.get('target')
  if not h.get('delta') and target is None:continue
  k=hole_key(h);v=mapping.get(k)
  if before[k]==after[k]==1 and v.get('editable'):
   try:v['delta']=hole_delta(v,h.get('delta'),target)
   except ValueError:pass
   else:
    if v.get('fillets') and h.get('fillets')==v.get('fillets'):v['keepFillet']=h.get('keepFillet',True)
    if target is not None:v['target']=target
    continue
  unresolved.append(h['id'].split('-')[0]+(f'（目标 Ø{target}）' if target is not None else ''))
 if unresolved:
  new['warnings'].insert(0,'原孔位 '+ '、'.join(unresolved)+' 无法唯一匹配或已不支持补偿，原补偿未沿用，请复核。')

def hole_edits(part,update):
 # Validate the whole request before touching the active job or an existing plan.
 offsets=update.get('delta',{});targets=update.get('target',{})
 require(isinstance(offsets,dict) and isinstance(targets,dict),'孔径选项无效')
 if not offsets and not targets:return
 from geo import hole_delta
 holes={h['id']:h for h in (part.get('geo') or {}).get('holes',[])}
 for key in offsets.keys()|targets.keys():
  require(key in holes,part['name']+' · 孔号与当前零件不匹配，请重新分析。')
  h=holes[key];target=targets.get(key)
  try:value=hole_delta(h,offsets.get(key,0),target)
  except ValueError as exc:raise ValueError(part['name']+' · '+str(exc)) from exc
  keep=update.get('keepFillet',{})
  require(isinstance(keep,dict) and type(keep.get(key,True)) is bool,'圆角选项无效')
  yield h,value,target,keep.get(key,h.get('keepFillet',True))

class Engine:
 def __init__(self):
  self.wizard=None
  self.jobs=DATA/'jobs';self.jobs.mkdir(exist_ok=True)
  self.db=DATA/'preferences.json'
  self.pref=read(self.db) if self.db.exists() else dict(studio=detect(),out=str(DATA/'exports'),custom={})
  self.pref.setdefault('autoOpenStudio',True)
  self.p=None;self.task=None;self.status={'busy':False,'error':'','msg':'','op':'','rev':0}
  self.lock=threading.RLock();self.sw=cad_present();self.preview_lock=threading.Lock()
  self.result=None;self.plates=None;self.items=None
  self.tool_result=None;self.pending_cut=None;self.mass=None
  self.cut_base={}
  self.review=self.pending_print=None
  self._picker=None
  self._lease=self._pack_plan=self.storage=None
 def progress(self,m):
  self.status['msg']=str(m)
 def diameter(self,m):
  return self.p['settings'].get('diameter',.4) if self.p and self.p['settings']['machine']==m else .4
 def base_template(self,m,diameter=None):
  d=self.diameter(m) if diameter is None else diameter
  if not catalog_profiles.legacy(m,d):
   return catalog_profiles.template(self.jobs.parent,self.pref.get('studio'),m,d)
  return DATA/(m+'.json') if m in self.pref['custom'] and (DATA/(m+'.json')).is_file() else ROOT/'templates'/(m+'.json')
 def template(self,m):
  base=self.base_template(m)
  if not self.p or m!=self.p['settings']['machine'] or not self.p.get('stock'):return base
  require(catalog_profiles.legacy(m,self.diameter(m)),'当前组合仅支持默认材料，请重新选择机型。')
  c=self.p['stock']
  path=safe(self.task,self.task/('filament-'+m+'.json'))
  require(c.get('base')==file_digest(base) and c.get('nozzle')==self.p['settings']['nozzle']
          and path.is_file() and file_digest(path)==c.get('digest'),'耗材预设或基础模板已改变，请重新选择耗材。')
  return path
 def material_catalog(self,m,nozzle,diameter):
  import filaments
  machines.validate(m,nozzle,diameter)
  base=self.base_template(m,diameter)
  if catalog_profiles.legacy(m,diameter):return filaments.catalog(base,m,nozzle,self.pref.get('studio'))
  cfg=read(base)
  return [] if cfg.get('pbs_geometry_only') else [filaments._entry(cfg,source='studio')]
 def choose_stock(self,ident):
  import filaments
  opt=self.p['settings'];m=opt['machine'];n=opt['nozzle']
  require(isinstance(ident,str),'请选择耗材预设。')
  if ident:
   require(catalog_profiles.legacy(m,self.diameter(m)),'该组合目前仅开放已核验的默认材料。')
   base=self.base_template(m)
   if opt.get('strict_official'):
    import trustcheck
    trustcheck.check_strict_stock(m,n,self.pref.get('studio'),ident)
   path=filaments.resolve(base,m,n,self.pref.get('studio'),ident,safe(self.task,self.task/('filament-'+m+'.json')))
   self.p['stock']=dict(id=ident,nozzle=n,base=file_digest(base),digest=file_digest(path))
  else:self.p.pop('stock',None)
  self.reset_layout()
 def profile(self,m,base=False,diameter=None):
  d=self.diameter(m) if diameter is None else diameter
  cfg=read(self.base_template(m,d) if base or diameter is not None else self.template(m))
  if cfg.get('pbs_geometry_only'):
   return dict(level='geometry',reason=cfg['reason'],name='几何排盘',material='未载入',nozzles=cfg['nozzle_diameter'],bed='未载入',layer=None,
               infill=0,pattern='inherit',support='未载入',tower=None,comp=0,circle=False)
  legacy=catalog_profiles.legacy(m,d)
  name=self.pref['custom'].get(m,'内置参考工程') if legacy else cfg['print_settings_id']
  return dict(name=name,material=cfg['filament_settings_id'][0].split('@')[0].strip(),nozzles=cfg['nozzle_diameter'],bed=cfg['curr_bed_type'],
              layer=cfg['layer_height'],infill=int(float(str(cfg['sparse_infill_density']).strip('%'))),pattern=cfg['sparse_infill_pattern'],
              support=cfg.get('support_type','') if cfg.get('enable_support')=='1' else '关闭',tower=cfg.get('enable_prime_tower')=='1',
              comp=float(cfg.get('xy_hole_compensation',0)),circle=cfg.get('enable_circle_compensation')=='1',
              level='slice' if legacy else 'project',reason='仅开放临时切片复核。喷头防碰撞无法完整核验，禁止导出上机文件。' if legacy else catalog_profiles.project_reason(m,d))
 def history(self):
  return storage.history(self)
 def state(self):
  import ai_bridge,slicer,infill
  studio=self.pref.get('studio')
  # Cache the picker only. Active jobs and every export use the checked settings.
  if self._picker is None or self._picker[0]!=studio or time.monotonic()-self._picker[1]>90:
   devices=catalog_profiles.devices(studio)
   profiles={m:self.profile(m,True,diameter=.4) for m in machines.MODELS}
   self._picker=studio,time.monotonic(),devices,profiles
  _,_,devices,base=self._picker
  profiles=base.copy()
  materials=[];issue=''
  if self.p:
   opt=self.p['settings'];m=opt['machine']
   try:
    profiles[m]=self.profile(m,True)
    profiles[m]=self.profile(m)
    materials=self.material_catalog(m,opt['nozzle'],opt.get('diameter',.4))
   except (OSError,ValueError,TypeError,KeyError,IndexError) as exc:
    issue=str(exc)[:160]
  hints={p['id']:infill.suggest(p,'auto') for p in self.p['parts']} if self.p else {}
  for p in (self.p or {}).get('parts',[]):
   hint=hints[p['id']]
   hint['available']=infill.suggest(p,'bracket')['suggested'] is not None
  return dict(infillPurposes=infill.PURPOSES,infillHints=hints,wizard=self.wizard.state() if self.wizard else None,releaseBlocked=True,releaseReason=slicer.RELEASE_BLOCK,storage=self.storage,job=self.p,plates=self.plates,result=self.result,toolResult=self.tool_result,history=self.history(),sw=self.sw,pref=self.pref,profiles=profiles,
              machines=devices,ai=ai_bridge.state(self),materials=materials,materialIssue=issue,mass=self.mass)
 def reset_layout(self):
  self.items=None;self.plates=None;self.result=None;self.originals={};self.mass=None
 def persist(self):
  if self.p:save(self.task/'job.json',self.p)
 def default_infill(self,opt):
  m=opt['machine'];d=opt.get('diameter',.4)
  if opt.get('strict_official') and catalog_profiles.legacy(m,d):
   # A custom density must not survive "restore template" as a silently
   # inherited per-part setting. Explicit part edits remain independent.
   import trustcheck
   cfg=read(ROOT/'templates'/(m+'.json'))
   require(trustcheck.digest(cfg)==trustcheck._PINS[m]['baseline'],'内置参考工程校验失败，请重新安装。')
   return int(float(str(cfg['sparse_infill_density']).strip('%')))
  return self.profile(m,True,diameter=d)['infill']
 def prepare(self,p,task):
  p['recommendedFaceDefault']=True
  default_fill=self.default_infill(p['settings'])
  for pt in p['parts']:
   require(re.fullmatch('[a-zA-Z0-9_-]+',pt['id']),'零件标识无效')
   pt.update(selected=pt['state']=='print',infill=default_fill,support='inherit',orientation='auto')
  self._lease=storage._pin(self.jobs.parent.resolve(),task.name)
  self.p=p;self.task=task;self.reset_layout()
  self.analyze([pt for pt in p['parts'] if pt['selected'] and pt.get('path')])
 def load(self,source,name,settings=None):
  task=storage.destination(self)/newname();task.mkdir()
  q=importer.scan(source,task,self.progress)
  require(q.get('parts') or q.get('roots'),'未找到可导入文件')
  q.update(name=name,key=task.name,settings=dict(base_config(),**(settings or {})))
  self.prepare(q,task)
 def convert_pending(self,parts):
  # A failed worker or an incomplete batch must not block independent STEP/STL files.
  unresolved=[p for p in parts if not p.get('path')]
  if not unresolved:return
  for p in unresolved:p.pop('error',None)
  reason='SOLIDWORKS 未返回此零件的转换结果，请重试或导入 STEP。'
  try:importer.convert_many(self.task,unresolved,self.progress)
  except Exception as exc:reason=str(exc)[:300] or 'SOLIDWORKS 转换失败'
  for p in unresolved:
   if not p.get('path'):p['error']=p.get('blocked') or p.get('error') or reason
 def analyze(self,parts,force=False):
  if not parts:return
  import geo,recovery
  total=len(parts)
  for n,pt in enumerate(parts):
   old=pt.get('geo') or {}
   def report(stage):
    self.progress(f'{n+1} / {total}  ·  '+pt['name']+'  ·  '+stage)
   try:
    target=self.mesh(pt)
    if (not force and old and not pt.get('error') and pt.get('geo_version')==geo.GEO_VERSION
        and pt.get('faces') and target.is_file()):continue
    pt.pop('bodyCount',None)
    report('读取几何')
    require(bool(pt.get('path')),'须先使用 SOLIDWORKS 转换此零件')
    src=safe(self.task,pt['path'])
    target.parent.mkdir(parents=True,exist_ok=True)
    faces={}
    def measure(mesh):
     recovery.check_mesh(pt,src,mesh)
     report('核对六面接触范围')
     try:faces['faces']=layout.mesh_faces(mesh)
     except Exception as exc:faces['faceError']=str(exc) or '无法计算外侧支承面'
    result=geo.scan(src,target,label=pt['name'],progress=report,inspect_mesh=measure)
    carry_holes(old,result)
    if pt.get('recovery',{}).get('warning'):result['warnings'].append(pt['recovery']['warning'])
    with target.open('rb') as raw:pt['signature']=hashlib.file_digest(raw,'sha256').hexdigest()
    pt['geo']=result;pt.pop('error',None)
    pt['geo_version']=geo.GEO_VERSION
    pt.pop('faceError',None);pt.pop('faces',None);pt.update(faces)
   except Exception as exc:
    pt['error']=str(exc) or type(exc).__name__
    recovery.mark(pt,exc)
  seen={}
  for pt in self.p['parts']:
   pt.pop('similar',None)
   if pt.get('signature'):
    pt['similar']=seen.setdefault(pt['signature'],pt['id'])
 def mesh(self,part):
  return safe(self.task,self.task/'mesh'/(part['id']+'.stl'))
 def cut_path(self,key,token):
  require(self.task and self.task.name==key and re.fullmatch(r'[0-9a-f]{24}',token),'镂空预览已失效')
  return safe(self.task,self.task/'cuts'/(token+'.stl'))
 def checked_cut(self,pt,cut):
  require(cut.get('signature')==pt.get('signature') and cut['edits']==cut_edits(pt),
          '几何或孔径已改变，请重新计算镂空或取消镂空。')
  mesh=self.cut_path(self.p['key'],cut['token'])
  require(mesh.is_file() and file_digest(mesh)==cut['digest'],'镂空网格缺失或已变化，请重新计算。')
  return mesh
 def cut_action(self,op,pt,d):
  import geo
  if op=='cutClear':
   pt.pop('cut',None);pt.pop('plan_error',None);self.reset_layout();return
  require(not needs_analysis(pt),'请先完成零件分析')
  key=self.p['key']
  if op=='cutApply':
   c=self.pending_cut
   require(c and c['part']==pt['id'] and c['key']==key and c['token']==d.get('token'),'请重新预览镂空')
   c['faces']=layout.faces(self.checked_cut(pt,c))
   # Keep editable centers and settings, not the large SVG projection.
   pt['cut']=dict(c,report={k:v for k,v in c['report'].items() if k not in ('outlines','loops')})
   self.pending_cut=None;pt.pop('plan_error',None);self.reset_layout()
   return
  require(isinstance(d.get('config'),dict),'请设置镂空参数')
  source=safe(self.task,pt['path'])
  require(source.suffix.lower() in ('.stp','.step','.stl'),'请先完成零件转换与分析')
  token=secrets.token_hex(12);dest=self.cut_path(key,token)
  changes=[h for h in pt['geo']['holes'] if h.get('delta') or h.get('target') is not None]
  config=d['config']
  if source.suffix.lower()=='.stl' or any(k in config for k in ('face','strength','centers','depth','throughAll')):
   import cutdesign
   report=cutdesign.preview(source,self.mesh(pt),dest,changes,pt['name'],config,self.progress,
                            cache=self.cut_base,signature=pt['signature'])
  else:  # 0.4 API: retain the original exact plate workflow.
   data=geo.apply(source,dest,changes,label=pt['name'],cutouts=config,progress=self.progress)
   report=data['cutouts']
   report['warnings']=list(dict.fromkeys(report.get('warnings',[])+data['warnings']))
  candidate=dict(part=pt['id'],key=key,token=token,signature=pt['signature'],edits=cut_edits(pt),
                 digest=file_digest(dest),report=report)
  json.dumps(candidate,ensure_ascii=False,allow_nan=False)
  if self.pending_cut and self.pending_cut['key']==key:
   self.cut_path(key,self.pending_cut['token']).unlink(missing_ok=True)
  self.pending_cut=self.tool_result=candidate
 def tools(self,op,d):
  require(self.p and self.p['key']==d.get('key'),'任务已切换')
  if op in ('recover','handoff'):
   import recovery
   if op=='recover':recovery.recover(self,d)
   else:self.tool_result=recovery.handoff(self,d)
   return
  if op=='guard':
   import spaghetti
   require(self.plates and self.items,'当前排盘已失效，请重新排盘')
   fields=d.get('fields',{})
   if self.p['settings'].get('strict_official'):
    require(isinstance(fields,dict) and not any(fields.values()),'严格官方参数模式下防炒面仅作提示，不允许写入经验参数。')
   spaghetti.apply_fields(self.plates,fields)
   self.result=None;self.mass=None;return
  pt=next((a for a in self.p['parts'] if a['id']==d.get('id')),None)
  require(pt,'未找到零件')
  if op=='risk':
   import spaghetti
   require(not needs_analysis(pt),'请先完成零件分析')
   opt=self.p['settings'];m=opt['machine'];probe=pt
   if pt.get('cut'):
    self.checked_cut(pt,pt['cut']);probe=dict(pt,faces=pt['cut']['faces'])
   self.tool_result=spaghetti.preview(probe,self.template(m),m,opt['nozzle'],strict_official=opt.get('strict_official',False))
  else:self.cut_action(op,pt,d)
 def preview(self,key,ident,image):
  # Capture the task before loading the file so a late response cannot use another job.
  task,job=self.task,self.p
  require(job and task and key==job['key']==task.name and re.fullmatch(r'[a-zA-Z0-9_-]+',ident),'任务已切换')
  part=next((p for p in job['parts'] if p['id']==ident),None)
  require(part,'未找到零件')
  folder=safe(task,task/'preview');folder.mkdir(exist_ok=True)
  target=safe(folder,folder/(ident+('.png' if image else '.stl')))
  if image:
   import swpreview
   require(part.get('native'),'无原生文件')
   src=safe(task/'input',task/'input'/part['native'])
   require(src.suffix.lower()=='.sldprt' and src.is_file(),'缺少原生零件')
   with self.preview_lock:
    if not target.is_file():require(swpreview.extract(src,target),'未找到 SW 缩略图')
  else:
   require(part.get('path'),'请先转换零件')
   src=safe(task,part['path'])
   if src.suffix.lower()=='.stl':return src
   import geo
   geo.preview(src,target)
  return target
 def sync(self,d):
  if not self.p or not d.get('key'):return
  require(d['key']==self.p['key'],'项目已切换，请刷新')
  opt=d.get('settings',self.p['settings'])
  diameter=opt.get('diameter',self.p['settings'].get('diameter',.4))
  machines.validate(opt['machine'],opt['nozzle'],diameter)
  strict=opt.get('strict_official',self.p['settings'].get('strict_official',False))
  require(type(strict) is bool,'严格官方参数模式须为布尔值。')
  new_settings=dict(machine=opt['machine'],nozzle=opt['nozzle'],diameter=diameter,gap=float(opt['gap']),pattern=opt['pattern'],nest=opt.get('nest',True) is not False,price=max(0,min(float(opt['price']),99999)),strict_official=strict)
  changes=d.get('updates',{})
  prev=json.dumps(self.p,sort_keys=True)
  edits=[e for a in self.p['parts'] for e in hole_edits(a,changes.get(a['id'],{}))]
  for a in self.p['parts']:
   t=changes.get(a['id'],{})
   if not t:continue
   if 'infillPurpose' in t:
    from infill import PURPOSES
    kind=t['infillPurpose']
    require(kind=='auto' or kind in PURPOSES,'零件用途无效。')
    if kind=='auto':a.pop('infillPurpose',None)
    else:a['infillPurpose']=kind
   q=int(t['qty']);f=int(t['infill'])
   require(1<=q<=1000000 and 0<=f<=100,'请检查件数和填充率')
   require(t['support'] in ('inherit','off','tree','normal','auto'),'无效支撑')
   require(t['orientation'] in ('auto','Z','X','Y','-Z','-X','-Y'),'朝向无效')
   if a.get('orientation')!=t['orientation'] or t.get('resetposes'):
    a.pop('poses',None)
   if a.get('poses') and q<a['qty']:
    a['poses']={k:v for k,v in a['poses'].items() if int(k)<=q}
   a.update(selected=bool(t['selected']),qty=q,infill=f,support=t['support'],orientation=t['orientation'])
  if any(self.p['settings'].get(k,.4)!=new_settings[k] for k in ('machine','nozzle','diameter')):self.p.pop('stock',None)
  if strict != self.p['settings'].get('strict_official',False):
   import safety
   safety.clear(self)
  self.p['settings']=new_settings
  for h,value,target,keep in edits:
   h['delta']=value
   if value and h.get('fillets'):h['keepFillet']=keep
   else:h.pop('keepFillet',None)
   if target is None:h.pop('target',None)
   else:h['target']=target
  if prev!=json.dumps(self.p,sort_keys=True):self.reset_layout()
 def pack(self,jobs):
  opt=self.p['settings'];m=opt['machine']
  cfg=read(self.template(m))
  try:
   brim=0 if cfg.get('brim_type')=='no_brim' else float(cfg.get('brim_width',5))
   reserve=max(0,2*(brim+float(cfg.get('brim_object_gap',.1)))+2)
  except (ValueError,TypeError):reserve=math.inf
  enabled=bool(opt.get('nest',True)) and cfg.get('print_sequence')=='by layer'
  return layout.arrange(jobs,m,opt['nozzle'],opt['gap'],nest=enabled,reserve=reserve)
 def plan(self):
  import geo
  opt=self.p['settings'];m=opt['machine'];pr=self.profile(m)
  parts=[p for p in self.p['parts'] if p['selected']]
  require(1<=sum(p['qty'] for p in parts)<=300,'请选择 1–300 件要打印的零件')
  needs=sum(needs_analysis(p) for p in parts)
  require(not needs,f'还有 {needs} 款已选零件待检查，请点击工具栏的「一键分析」。')
  require(10<=float(opt['gap'])<=45,'间距请填写 10–45 mm')
  self.reset_layout()
  changes_by_id={p['id']:[h for h in p['geo']['holes'] if h.get('delta') or h.get('target') is not None] for p in parts}
  if pr['comp'] or pr['circle']:
   require(not any(changes_by_id.values()),'模板已设置孔补偿。请取消手动改孔或更换无孔补偿的模板，避免重复。')
  dest=self.task/'plan';dest.mkdir(exist_ok=True)
  jobs=[];warnings=[];sig=set();contact={}
  def jobs_for(p):
   batch=[]
   orig=self.mesh(p)
   if not orig.is_file():
    p['error']='分析网格已丢失，请重新分析此零件。'
    return batch
   if p['signature'] in sig:warnings.append(p['name']+' 与另一行的网格一致，请确认是否重复。')
   sig.add(p['signature'])
   if p.get('qty_source')=='文件':warnings.append(p['name']+' 用量来自文件清单，请确认实际数量。')
   if p['geo']['warnings']:warnings.extend([p['name']+' · '+w for w in p['geo']['warnings']])
   changes=changes_by_id[p['id']]
   if p.get('cut'):
    orig=self.checked_cut(p,p['cut'])
    report=p['cut']['report']
    warnings.append(p['name']+' 已镂空 '+str(report['count'])+' 孔，需核对承载、配合与打印方向。')
    warnings.extend(p['name']+' · '+w for w in report.get('warnings',[]))
   elif changes:
    orig=dest/(p['id']+'_plus.stl')
    r=geo.apply(safe(self.task,p['path']),orig,changes,label=p['name'])
    warnings.extend(p['name']+' · '+w for w in r.get('warnings',[]))
   if any(h['kind'] in ('blind','special','insert') for h in p['geo']['holes']):warnings.append(p['name']+' 包含预孔、盲孔或特殊孔，请核对配合。')
   contact[p['id']]=layout.faces(orig) if changes or p.get('cut') else p.get('faces') or layout.faces(orig)
   self.originals[p['id']]=orig
   ready=dest/(p['id']+'.stl')
   size,face=layout.pose(orig,p['orientation'],ready,contacts=contact[p['id']],build_limits=layout.limits(m,opt['nozzle']))
   for n in range(p['qty']):
    name=p['name']+(f'_{n+1:02d}' if p['qty']>1 else '')
    ident=p['id']+'_'+str(n+1)
    override=p.get('poses',{}).get(str(n+1))
    item=dict(id=ident,part=p['id'],copy=n+1,name=name,path=str(ready),size=size,infill=p['infill'],support=p['support'],face=face)
    if override:
     custom=dest/(ident+'_posed.stl')
     dims,axis=layout.pose(orig,override['face'],custom,override['rotation'])
     item.update(size=dims,face=axis,rotation=override['rotation'],path=str(custom),lock_turn=True,manual=True)
    batch.append(item)
   if batch:layout._validate(batch,m,opt['nozzle'],opt['gap'])
   return batch
  def failed(part,exc):
   # Disk and process failures affect the entire job, not an individual part.
   if isinstance(exc,MemoryError) or (isinstance(exc,OSError) and not isinstance(exc,FileNotFoundError)):raise exc
   part['plan_error']=str(exc) or type(exc).__name__
  def needs_manual():
   count=sum(bool(p.get('error') or p.get('plan_error')) for p in parts)
   if not count:return False
   # Never publish a partial plate without the operator confirming the skipped rows.
   self.reset_layout()
   self.progress(f'{count} 款零件需要手动处理，请修正重试或确认跳过。')
   return True
  for i,p in enumerate(parts):
   self.progress(f'校验尺寸与朝向  {i+1} / {len(parts)}  ·  '+p['name'])
   try:
    jobs.extend(jobs_for(p))
    p.pop('plan_error',None)
   except Exception as exc:failed(p,exc)
  if needs_manual():return
  self.progress('计算排盘位置与喷嘴有效范围')
  trays=self.pack(jobs)
  shapes=set();by_id={p['id']:p for p in parts}
  for tray in trays:
   for p in tray:
    if p['turn']:
     rot=dest/(p['part']+'_90.stl')
     if p['part'] not in shapes:
      shapes.add(p['part'])
      try:layout.turn90(p['path'],rot)
      except Exception as exc:failed(by_id[p['part']],exc)
     p['path']=str(rot)
    if 'rotation' not in p:p['rotation']=[0,0,90 if p['turn'] else 0]
    p['size']=[p['w'],p['d'],p['size'][2]]
    p['mesh']=Path(p['path']).stem
  if needs_manual():return
  self.items=trays
  self.plates=dict(trays=trays,faces=contact,limits=layout.limits(m,opt['nozzle']),warnings=list(dict.fromkeys(warnings)))
  self._orientation_warnings()
 def _orientation_warnings(self):
  self.mass=None
  self.plates['nested']=sum(bool(it.get('nestedIn')) for tray in self.items for it in tray)
  # Stop warning about a fallback once all its copies have been placed by hand.
  automatic={i['part']:layout.opposite(i['face']) for tray in self.items for i in tray if not i.get('manual')}
  messages=[]
  for p in self.p['parts']:
   down=automatic.get(p['id'])
   if not down or p.get('orientation')!='auto':continue
   faces=self.plates['faces'][p['id']]
   if faces[down]['recommended']:continue
   if any(f['recommended'] for f in faces.values()):
    reason='推荐面朝下会超出喷嘴可用空间，已改为 '+down+' 朝下'
   else:reason='六面均无稳定贴床面，暂用原始底面'
   messages.append(p['name']+' · '+reason+'，请复核首层接触和支撑。')
  stale=set(self.plates.get('orientationWarnings',[]))
  self.plates['warnings']=[w for w in self.plates['warnings'] if w not in stale]+messages
  self.plates['orientationWarnings']=messages
  import spaghetti
  opt=self.p['settings'];m=opt['machine']
  import safety
  safety.record_plan(self)
  self.plates['risks']=spaghetti.assess(self.plates,self.template(m),m,opt['nozzle'],strict_official=opt.get('strict_official',False))
 def rotate(self,d):
  face=d.get('face')
  require(face in ('Z','X','Y','-Z','-X','-Y','auto'),'朝向无效')
  require(isinstance(d.get('rotation'),list) and all(type(x) in (float,int) for x in d['rotation']),'请填写 X、Y、Z 的旋转角度')
  angles=[float(x) for x in d['rotation']]
  require(len(angles)==3 and all(math.isfinite(a) and -360<=a<=360 for a in angles),'各轴角度应为 -360° 至 360°')
  if not self.items and d.get('beforePlan'):
   part=next((p for p in self.p['parts'] if p['id']==d.get('part')),None)
   require(part and part.get('geo') and not part.get('error'),'请先检查当前零件')
   num=int(d.get('copy',1))
   require(1<=num<=part['qty'] and num<=300,'打印件编号无效')
   require(face!='auto','请选一个外侧面')
   part.setdefault('poses',{})[str(num)]=dict(face=face,rotation=angles)
   return
  require(self.items,'请先排盘')
  import safety
  safety.check_plan(self)
  target=next((it for tray in self.items for it in tray if it['id']==d.get('id')),None)
  require(target,'未找到此打印件，请重新排盘')
  part=next(p for p in self.p['parts'] if p['id']==target['part'])
  options=self.p['settings']; args=(options['machine'],options['nozzle'],options['gap'])
  self.progress('旋转 '+target['name']+' 并重新贴床')
  dst=self.task/'plan'/(target['id']+'_edit_'+secrets.token_hex(4)+'.stl')
  try:
   size,axis=layout.pose(self.originals[part['id']],face,dst,angles,contacts=self.plates['faces'][part['id']])
   jobs=[]
   for tray in self.items:
    for item in tray:
     # Previously placed meshes already incorporate the automatic in-plane turn.
     new=dict(item,lock_turn=True,turn=False)
     if item is target:new.update(size=size,face=axis,rotation=angles,mesh=dst.stem,path=str(dst),manual=True)
     jobs.append(new)
   self.progress('检查尺寸、间距与喷嘴范围')
   trays=layout.reuse(jobs,self.items,*args) or self.pack(jobs)
   require(len(jobs)==sum(map(len,trays)) and not any(i['turn'] for t in trays for i in t),'朝向校验失败')
  except Exception:
   dst.unlink(missing_ok=True)
   raise
  old={i['id']:(j,i['x'],i['y']) for j,t in enumerate(self.items) for i in t}
  moved=sum(old[i['id']]!=(j,i['x'],i['y']) for j,t in enumerate(trays) for i in t)
  part.setdefault('poses',{})[str(target['copy'])]=dict(face=axis,rotation=angles)
  self.items=trays;self.plates.update(trays=trays,moved=moved);self.result=None
  self._orientation_warnings()
  prev=Path(target['path'])
  if prev.parent==dst.parent and prev.stem.startswith(target['id']+'_edit_'):
   try:prev.unlink(missing_ok=True)
   except OSError:pass
 def export(self,mode='project'):
  import safety
  return safety.export(self,dict(mode=mode))
 def _write(self,mode,root,approved,masks,audit_record):
  import slicer
  require(self.items,'请先排盘并核对预览')
  opt=self.p['settings'];m=opt['machine'];noz=opt['nozzle']
  require(mode=='project',slicer.RELEASE_BLOCK)
  label='可编辑工程'
  folder=root/(result_name(self.p['name'])+'_'+m+'_'+label+'_'+newname())
  folder.mkdir(parents=True,exist_ok=False)
  stats=[];settings=dict(opt,studio=self.pref['studio'],slice=False,mode=mode,_approved=approved,_stock=self.p.get('stock'))
  self.result=dict(path=str(folder),stats=stats,mode=mode)
  lines=[f"{DISPLAY_NAME}    {self.p['name']}  |  {m}  |  喷嘴 {noz}",label+'　'+slicer.RELEASE_BLOCK,'模板：'+self.profile(m)['name']+'　耗材：'+self.profile(m)['material'],'机型、喷嘴、耗材和支撑要与实机匹配。时间和耗材用量为切片估计。','']
  pending=[dict(name=p['name'],qty=p['qty'],reason=p.get('error') or p.get('plan_error'))
           for p in self.p['parts'] if not p['selected'] and (p.get('error') or p.get('plan_error'))]
  if pending:
   lines.append(f'待手动 {len(pending)} 款，以下零件未包含在打印盘中')
   lines.extend(f"  {p['name']} × {p['qty']}  ·  {p['reason']}" for p in pending)
   lines.append('')
  for i,items in enumerate(self.items,1):
   def notice(s):self.progress(f'第 {i} / {len(self.items)} 盘 · '+s)
   settings['prefix']=f'{m}_N{noz}_Plate_{i:02d}'
   output_items=[dict(it,maskZones=masks.get(it['id'],[])) for it in items]
   stat=slicer.export(self.template(m),m,noz,output_items,settings,folder,notice)
   require(not stat['sliced'],'可编辑工程不能包含切片文件。')
   stats.append(stat)
   lines.append(f"第 {i} 盘  共 {len(items)} 件  可编辑工程")
   for it in items:
    p=next(a for a in self.p['parts'] if a['id']==it['part'])
    delta=[h for h in p['geo']['holes'] if h.get('delta') or h.get('target') is not None]
    cnt='，'.join(h['id'].split('-')[0]+(f" Ø{h['d']} → Ø{h['target']}" if h.get('target') is not None else ' +'+str(h['delta']))+((' 保留圆角' if h.get('keepFillet',True) else ' 去除圆角') if h.get('fillets') else '') for h in delta) or '无'
    lines.append(f"  {it['name']}   材质 {p.get('material') or '未标注'}   填充 {it['infill']}%   支撑 {it['support']}   扩孔 mm  {cnt}   基准 {it['face']}   XYZ 角度 {it['rotation']}")
    if p.get('cut'):
     rep=p['cut']['report']
     lines.append(f"    镂空 {rep['count']} 孔，去除体积约 {rep['removedPct']:.1f}%，留边 {rep['margin']} mm，间隔 {rep['gap']} mm")
    risk=self.plates.get('risks',{}).get(it['part'],{})
    if risk.get('enabled'):lines.append('    已采用防炒面建议：'+'，'.join(risk['applied']))
   lines.extend(stat['warnings']);lines.append('')
   (folder/'打印任务.txt').write_text('\n'.join(lines+self.plates['warnings']),'utf-8-sig')
  save(folder/'核对记录.json',dict(mode=mode,settings=opt,profile=self.profile(m),safety=audit_record,stats=stats,manual=pending,trays=[[{k:v for k,v in it.items() if k!='path'} for it in tray] for tray in self.items],parts=[{k:v for k,v in p.items() if k not in ('path','signature')} for p in self.p['parts'] if p.get('selected')]))
  self.p['lastOutput']=str(folder)
 def action(self,op,d):
  if self.wizard:self.wizard.before(self,op,d)
  if op=='wizardImport':
   require(self.wizard,'请从 AI 启动可视向导。')
   self.wizard.load(self,d)
   return
  if op=='autoOpenStudio':
   require(type(d.get('enabled')) is bool,'自动打开设置无效。')
   updated=dict(self.pref,autoOpenStudio=d['enabled'])
   save(self.db,updated)
   self.pref=updated
   return
  if op=='statics':
   import statics
   self.tool_result=None
   self.progress('按排盘后的单件几何计算静力初筛，仅供比较。')
   self.tool_result=statics.analyze(self,d)
   return
  self.storage=None
  if op=='storage':return storage.action(self,d)
  self._pack_plan=None
  import safety
  if op=='releasePrint' or (op=='export' and d.get('mode','project') not in ('project','geometry')):
   safety.release(self,d)
  if op not in ('export','previewPrint'):safety.clear(self)
  self.tool_result=None
  if op not in ('cutPreview','cutApply','risk','save'):self.cut_base.clear()
  self.sync(d)
  if op in ('aiOpen','aiShare','aiAllow','aiRemove'):
   import ai_bridge
   ai_bridge.action(self,op,d)
  elif op=='favorite':
   m=d.get('machine')
   require(m in machines.MODELS and type(d.get('favorite')) is bool,'收藏参数错误')
   keep=[x for x in self.pref.get('favorites',[]) if x!=m and x in machines.MODELS]
   self.pref['favorites']=keep+([m] if d['favorite'] else [])
   save(self.db,self.pref)
  elif op in ('stock','weigh'):
   require(self.p and self.p['key']==d.get('key'),'请先打开任务。')
   if op=='stock':self.choose_stock(d.get('materialId'))
   else:
    import weighing
    require(self.profile(self.p['settings']['machine'])['level']!='geometry','没有通过核验的材料与工艺，无法估重。')
    if self.items:safety.check_plan(self)
    self.mass=weighing.slice_report(self) if d.get('slice') else weighing.estimate(self)
  elif op in ('cutPreview','cutApply','cutClear','recover','handoff','guard','risk'):self.tools(op,d)
  elif op=='sample':self.load(ROOT/'sample.zip','示例 · 电子板安装组件')
  elif op=='import':
   path=Path(d['path']).resolve()
   require(path.exists(),'找不到导入文件')
   storage.check_import(self,path)
   self.load(path,path.stem)
  elif op=='open':
   key=d['which']
   with storage.visit(self,key) as task:
    p=read(task/'job.json')
    require(p['key']==key,'项目已失效')
    opt=p['settings'];opt.setdefault('diameter',.4);machines.validate(opt['machine'],opt['nozzle'],opt['diameter'])
    require(type(opt.setdefault('strict_official',False)) is bool,'保存的严格官方参数模式无效。')
    if not p.get('recommendedFaceDefault'):
     # Earlier jobs used Z for every untouched part. Keep explicit non-Z axes
     # and all per-copy poses; a newly chosen Z must survive the next reopen.
     for pt in p['parts']:
      if pt.get('orientation','Z')=='Z':pt['orientation']='auto'
     p['recommendedFaceDefault']=True
    if any('material_source' not in item for item in p['parts']):importer.enrich(task,p['parts'])
    import recovery
    for pt in p['parts']:
     if pt.get('error'):recovery.mark(pt,pt['error'])
    self.p=p;self.task=task;self.reset_layout()
    self.analyze([pt for pt in p['parts'] if pt.get('geo') and pt.get('path') and not pt.get('error')])
  elif op=='home':
   # Keep the active job available if writing the history entry fails.
   self.persist()
   self.p=None;self.task=None;self._lease=None;self.reset_layout()
  elif op=='native':
   root=d['root'];require(root in self.p['roots'] and d.get('trust'),'请确认可信的总装文件')
   sub=importer.native(self.task,root,self.progress)
   require(sub['parts'],'未读取到实例')
   self.prepare(dict(sub,name=self.p['name'],key=self.p['key'],settings=self.p['settings'],stock=self.p.get('stock')),self.task)
  elif op=='prepare3d':
   require(self.p and d.get('key')==self.p['key'],'任务已切换')
   current=next((p for p in self.p['parts'] if p['id']==d.get('id')),None)
   require(current,'未找到当前零件')
   parts=[p for p in self.p['parts'] if not p.get('path') and
          (p is current or (d.get('selected') and p['selected'] and not p.get('blocked')))]
   if parts:
    require(d.get('trust') is True,'请确认 CAD 来源')
    self.convert_pending(parts)
   # A draft never creates printable geometry or replaces an existing layout.
   # The local draft endpoint tessellates only the part that is viewed.
  elif op=='analyze':
   parts=[p for p in self.p['parts'] if p['id']==d.get('id') or (not d.get('id') and p['selected'])]
   if not d.get('id') and not d.get('force'):
    parts=[p for p in parts if needs_analysis(p)]
   if not parts:return
   native=[p for p in parts if not p.get('path')]
   if any(not p.get('blocked') for p in native):
    require(d.get('trust') is True,'请先确认 CAD 来源')
   self.reset_layout()
   self.convert_pending(native)
   self.analyze([p for p in parts if p.get('path')],force=bool(d.get('force')))
   if d.get('id') and d.get('reselect') is True and not needs_analysis(parts[0]) and not parts[0].get('plan_error'):
    parts[0]['selected']=True
  elif op=='plan':self.plan()
  elif op=='rotate':self.rotate(d)
  elif op=='safety':self.tool_result=safety.review(self)
  elif op=='export':safety.export(self,d)
  elif op=='previewPrint':safety.preview(self,d)
  elif op=='cancelPrint':pass
  elif op=='save':pass
  elif op in ('template','restore'):
   import slicer
   m=d['machine'];require(catalog_profiles.legacy(m,self.diameter(m)),'仅 H2D/H2S 0.4 标准喷嘴支持自定义模板。')
   self._picker=None
   if op=='restore':self.pref['custom'].pop(m,None)
   else:
    f=Path(d['path']);require(d.get('trust') and f.name.lower().endswith('.3mf') and not f.name.lower().endswith('.gcode.3mf'),'只允许导入可信的未切片 3MF 工程')
    cfg=slicer.read_template(f);slicer._configure(f,m,1)
    reference=read(ROOT/'templates'/(m+'.json'))
    require(cfg.get('printer_model')==reference['printer_model'] and cfg.get('nozzle_diameter')==reference['nozzle_diameter'],'内测版请使用匹配的 0.4 mm 喷嘴模板')
    require(cfg['printable_area']==reference['printable_area'] and not cfg.get('bed_exclude_area'),'打印区域有特殊限制，请用标准打印板模板')
    require(all(k in cfg for k in ['curr_bed_type','layer_height','sparse_infill_density','sparse_infill_pattern']),'模板参数不完整')
    float(str(cfg['sparse_infill_density']).strip('%'));float(cfg.get('xy_hole_compensation',0))
    import trustcheck
    report=trustcheck.audit(cfg,m,1,self.pref.get('studio'))
    require(report['project'],safety.restriction(report))
    save(DATA/(m+'.json'),cfg);self.pref['custom'][m]=f.name
   if self.p and self.p['settings']['machine']==m:self.p.pop('stock',None)
   self._picker=None;self.reset_layout();save(self.db,self.pref)
  elif op in ('out','studio'):
   f=Path(d['path']).resolve()
   require(f.is_dir() if op=='out' else (f.is_file() and f.name.lower()=='bambu-studio.exe'),'请选择有效的输出目录或 Bambu Studio 程序')
   require(not storage.internal(self,f),'请在任务工作区之外选择路径。')
   self.pref[op]=str(f);save(self.db,self.pref)
  else:raise ValueError('不支持的操作')
 def start(self,op,d):
  with self.lock:
   require(not self.status['busy'],'上个任务尚未完成')
   self.status.update(busy=True,msg='正在准备…',op=op,error='')
  def run():
   try:
    self.action(op,d)
    if op not in ('storage','risk','cutPreview','safety','cancelPrint','statics') and not (op=='open' and d.get('startup')):self.persist()
   except Exception as e:
    self.status['error']=str(e)[:450] or '处理失败，请查看日志'
    with (DATA/'studio.log').open('a',encoding='utf8') as log:traceback.print_exc(file=log)
   finally:
    if self.wizard:
     try:self.wizard.after(self,op,self.status['error'])
     except Exception:
      # Status reporting must not roll back an already saved operator export.
      with (DATA/'studio.log').open('a',encoding='utf8') as log:traceback.print_exc(file=log)
    self.status['rev']+=1;self.status['busy']=False
  threading.Thread(target=run,daemon=True).start()
