"""Single-user local beta. Jobs contain private working copies. Do not run a public server."""
from pathlib import Path
import zipfile, json, os, time, re, secrets, traceback, shutil, hashlib, threading, sys, datetime, math
import importer,layout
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
 return dict(machine='H2D',nozzle=2,pattern='inherit',gap=20,price=100)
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
  yield h,value,target

class Engine:
 def __init__(self):
  self.jobs=DATA/'jobs';self.jobs.mkdir(exist_ok=True)
  self.db=DATA/'preferences.json'
  self.pref=read(self.db) if self.db.exists() else dict(studio=detect(),out=str(DATA/'exports'),custom={})
  self.p=None;self.task=None;self.status={'busy':False,'error':'','msg':'','op':'','rev':0}
  self.lock=threading.RLock();self.sw=cad_present();self.preview_lock=threading.Lock()
  self.result=None;self.plates=None;self.items=None
 def progress(self,m):
  self.status['msg']=str(m)
 def template(self,m):
  return DATA/(m+'.json') if m in self.pref['custom'] and (DATA/(m+'.json')).is_file() else ROOT/'templates'/(m+'.json')
 def profile(self,m):
  cfg=read(self.template(m))
  return dict(name=self.pref['custom'].get(m,'内置参考工程'),material=cfg['filament_settings_id'][0].split('@')[0].strip(),nozzles=cfg['nozzle_diameter'],bed=cfg['curr_bed_type'],layer=cfg['layer_height'],infill=int(float(str(cfg['sparse_infill_density']).strip('%'))),pattern=cfg['sparse_infill_pattern'],support=cfg.get('support_type','') if cfg.get('enable_support')=='1' else '关闭',tower=cfg.get('enable_prime_tower')=='1',comp=float(cfg.get('xy_hole_compensation',0)),circle=cfg.get('enable_circle_compensation')=='1')
 def history(self):
  rows=[]
  for p in sorted(self.jobs.glob('*/job.json'),key=lambda p:p.stat().st_mtime,reverse=True)[:15]:
   try:
    m=read(p);rows.append(dict(key=p.parent.name,name=m['name'],time=time.strftime('%m-%d %H:%M',time.localtime(p.stat().st_mtime)),count=len(m['parts'])))
   except Exception:continue
  return rows
 def state(self):
  return dict(job=self.p,plates=self.plates,result=self.result,history=self.history(),sw=self.sw,pref=self.pref,profiles={m:self.profile(m) for m in ('H2D','H2S')})
 def reset_layout(self):
  self.items=None;self.plates=None;self.result=None;self.originals={}
 def persist(self):
  if self.p:save(self.task/'job.json',self.p)
 def prepare(self,p,task):
  p['recommendedFaceDefault']=True
  for pt in p['parts']:
   require(re.fullmatch('[a-zA-Z0-9_-]+',pt['id']),'零件标识无效')
   pt.update(selected=pt['state']=='print',infill=self.profile(p['settings']['machine'])['infill'],support='inherit',orientation='auto')
  self.p=p;self.task=task;self.reset_layout()
  self.analyze([pt for pt in p['parts'] if pt['selected'] and pt.get('path')])
 def load(self,source,name):
  task=self.jobs/newname();task.mkdir()
  q=importer.scan(source,task,self.progress)
  require(q.get('parts') or q.get('roots'),'未找到可导入文件')
  q.update(name=name,key=task.name,settings=base_config())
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
  import geo
  total=len(parts)
  for n,pt in enumerate(parts):
   old=pt.get('geo') or {}
   def report(stage):
    self.progress(f'{n+1} / {total}  ·  '+pt['name']+'  ·  '+stage)
   try:
    target=self.mesh(pt)
    if (not force and old and not pt.get('error') and pt.get('geo_version')==geo.GEO_VERSION
        and pt.get('faces') and target.is_file()):continue
    report('读取几何')
    require(bool(pt.get('path')),'须先使用 SOLIDWORKS 转换此零件')
    src=safe(self.task,pt['path'])
    target.parent.mkdir(parents=True,exist_ok=True)
    faces={}
    def measure(mesh):
     report('核对六面接触范围')
     try:faces['faces']=layout.mesh_faces(mesh)
     except Exception as exc:faces['faceError']=str(exc) or '无法计算外侧支承面'
    result=geo.scan(src,target,label=pt['name'],progress=report,inspect_mesh=measure)
    carry_holes(old,result)
    with target.open('rb') as raw:pt['signature']=hashlib.file_digest(raw,'sha256').hexdigest()
    pt['geo']=result;pt.pop('error',None)
    pt['geo_version']=geo.GEO_VERSION
    pt.pop('faceError',None);pt.pop('faces',None);pt.update(faces)
   except Exception as exc:
    pt['error']=str(exc) or type(exc).__name__
  seen={}
  for pt in self.p['parts']:
   pt.pop('similar',None)
   if pt.get('signature'):
    pt['similar']=seen.setdefault(pt['signature'],pt['id'])
 def mesh(self,part):
  return safe(self.task,self.task/'mesh'/(part['id']+'.stl'))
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
  changes=d.get('updates',{})
  prev=json.dumps(self.p,sort_keys=True)
  edits=[e for a in self.p['parts'] for e in hole_edits(a,changes.get(a['id'],{}))]
  for a in self.p['parts']:
   t=changes.get(a['id'],{})
   if not t:continue
   q=int(t['qty']);f=int(t['infill'])
   require(1<=q<=1000000 and 0<=f<=100,'请检查件数和填充率')
   require(t['support'] in ('inherit','off','tree','normal','auto'),'无效支撑')
   require(t['orientation'] in ('auto','Z','X','Y','-Z','-X','-Y'),'朝向无效')
   if a.get('orientation')!=t['orientation'] or t.get('resetposes'):
    a.pop('poses',None)
   if a.get('poses') and q<a['qty']:
    a['poses']={k:v for k,v in a['poses'].items() if int(k)<=q}
   a.update(selected=bool(t['selected']),qty=q,infill=f,support=t['support'],orientation=t['orientation'])
  opt=d.get('settings',self.p['settings'])
  require(opt['machine'] in ('H2D','H2S') and int(opt['nozzle']) in (1,2),'无效机型')
  self.p['settings']=dict(machine=opt['machine'],nozzle=int(opt['nozzle']) if opt['machine']=='H2D' else 1,gap=float(opt['gap']),pattern=opt['pattern'],price=max(0,min(float(opt['price']),99999)))
  for h,value,target in edits:
   h['delta']=value
   if target is None:h.pop('target',None)
   else:h['target']=target
  if prev!=json.dumps(self.p,sort_keys=True):self.reset_layout()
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
   if changes:
    orig=dest/(p['id']+'_plus.stl')
    r=geo.apply(safe(self.task,p['path']),orig,changes,label=p['name'])
    warnings.extend(p['name']+' · '+w for w in r.get('warnings',[]))
   if any(h['kind'] in ('blind','special','insert') for h in p['geo']['holes']):warnings.append(p['name']+' 包含预孔、盲孔或特殊孔，请核对配合。')
   contact[p['id']]=layout.faces(orig) if changes else p.get('faces') or layout.faces(orig)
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
  trays=layout.arrange(jobs,m,opt['nozzle'],opt['gap'])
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
   trays=layout.reuse(jobs,self.items,*args) or layout.arrange(jobs,*args)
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
 def export(self,mode='both'):
  import slicer
  require(self.items,'请先排盘并核对预览')
  opt=self.p['settings'];m=opt['machine'];noz=opt['nozzle']
  require(mode in ('project','print','both'),'请选择导出格式')
  if mode=='print':require(Path(self.pref['studio']).is_file(),'请在设置中指定本机 Bambu Studio，或选择导出可编辑工程。')
  root=Path(self.pref['out'])
  label={'project':'可编辑工程','print':'上机文件','both':'工程和上机文件'}[mode]
  folder=root/(result_name(self.p['name'])+'_'+m+'_'+label+'_'+newname())
  folder.mkdir(parents=True,exist_ok=False)
  stats=[];settings=dict(opt,studio=self.pref['studio'],slice=mode!='project',mode=mode)
  self.result=dict(path=str(folder),stats=stats,mode=mode)
  lines=[f"{DISPLAY_NAME}    {self.p['name']}  |  {m}  |  喷嘴 {noz}",label+'　'+('请在 Bambu Studio 中检查并切片。' if mode=='project' else '仅 .gcode.3mf 已切片。请确认每盘只打印一次。'),'模板：'+self.profile(m)['name']+'　耗材：'+self.profile(m)['material'],'机型、喷嘴、耗材和支撑要与实机匹配。时间和耗材用量为切片估计。','']
  pending=[dict(name=p['name'],qty=p['qty'],reason=p.get('error') or p.get('plan_error'))
           for p in self.p['parts'] if not p['selected'] and (p.get('error') or p.get('plan_error'))]
  if pending:
   lines.append(f'待手动 {len(pending)} 款，以下零件未包含在打印盘中')
   lines.extend(f"  {p['name']} × {p['qty']}  ·  {p['reason']}" for p in pending)
   lines.append('')
  for i,items in enumerate(self.items,1):
   def notice(s):self.progress(f'第 {i} / {len(self.items)} 盘 · '+s)
   settings['prefix']=f'{m}_N{noz}_Plate_{i:02d}'
   stat=slicer.export(self.template(m),m,noz,items,settings,folder,notice)
   stats.append(stat)
   lines.append(f"第 {i} 盘  共 {len(items)} 件  "+(f"{stat['grams']:.2f} g   {round(stat['seconds']/60)} 分钟" if stat['sliced'] else '可编辑工程' if stat['files'] else '未通过切片校验，未输出上机文件'))
   for it in items:
    p=next(a for a in self.p['parts'] if a['id']==it['part'])
    delta=[h for h in p['geo']['holes'] if h.get('delta') or h.get('target') is not None]
    cnt='，'.join(h['id'].split('-')[0]+(f" Ø{h['d']} → Ø{h['target']}" if h.get('target') is not None else ' +'+str(h['delta'])) for h in delta) or '无'
    lines.append(f"  {it['name']}   材质 {p.get('material') or '未标注'}   填充 {it['infill']}%   支撑 {it['support']}   扩孔 mm  {cnt}   基准 {it['face']}   XYZ 角度 {it['rotation']}")
   lines.extend(stat['warnings']);lines.append('')
   (folder/'打印任务.txt').write_text('\n'.join(lines+self.plates['warnings']),'utf-8-sig')
  save(folder/'核对记录.json',dict(mode=mode,settings=opt,profile=self.profile(m),stats=stats,manual=pending,trays=[[{k:v for k,v in it.items() if k!='path'} for it in tray] for tray in self.items],parts=[{k:v for k,v in p.items() if k not in ('path','signature')} for p in self.p['parts'] if p.get('selected')]))
  self.p['lastOutput']=str(folder)
 def action(self,op,d):
  self.sync(d)
  if op=='sample':self.load(ROOT/'sample.zip','示例 · 电子板安装组件')
  elif op=='import':
   path=Path(d['path']).resolve()
   require(path.exists(),'找不到导入文件')
   if path.is_dir():require(not self.jobs.resolve().is_relative_to(path),'请单独选择模型文件夹')
   self.load(path,path.stem)
  elif op=='open':
   key=d['which'];require(re.fullmatch(r'[\da-f-]+',key),'项目编号错误')
   task=safe(self.jobs,self.jobs/key);p=read(task/'job.json')
   require(p['key']==key,'项目已失效')
   if not p.get('recommendedFaceDefault'):
    # Earlier jobs used Z for every untouched part. Keep explicit non-Z axes
    # and all per-copy poses; a newly chosen Z must survive the next reopen.
    for pt in p['parts']:
     if pt.get('orientation','Z')=='Z':pt['orientation']='auto'
    p['recommendedFaceDefault']=True
   if any('material_source' not in item for item in p['parts']):importer.enrich(task,p['parts'])
   self.p=p;self.task=task;self.reset_layout()
   self.analyze([pt for pt in p['parts'] if pt.get('geo') and pt.get('path') and not pt.get('error')])
  elif op=='home':
   # Keep the active job available if writing the history entry fails.
   self.persist()
   self.p=None;self.task=None;self.reset_layout()
  elif op=='native':
   root=d['root'];require(root in self.p['roots'] and d.get('trust'),'请确认可信的总装文件')
   sub=importer.native(self.task,root,self.progress)
   require(sub['parts'],'未读取到实例')
   self.prepare(dict(sub,name=self.p['name'],key=self.p['key'],settings=self.p['settings']),self.task)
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
  elif op=='export':self.export(d.get('mode','both'))
  elif op=='save':pass
  elif op in ('template','restore'):
   import slicer
   m=d['machine'];require(m in ('H2D','H2S'),'机型无效')
   if op=='restore':self.pref['custom'].pop(m,None)
   else:
    f=Path(d['path']);require(d.get('trust') and f.name.lower().endswith('.3mf') and not f.name.lower().endswith('.gcode.3mf'),'只允许导入可信的未切片 3MF 工程')
    cfg=slicer.read_template(f);slicer._configure(f,m,1)
    reference=read(ROOT/'templates'/(m+'.json'))
    require(cfg.get('printer_model')==reference['printer_model'] and cfg.get('nozzle_diameter')==reference['nozzle_diameter'],'内测版请使用匹配的 0.4 mm 喷嘴模板')
    require(cfg['printable_area']==reference['printable_area'] and not cfg.get('bed_exclude_area'),'打印区域有特殊限制，请用标准打印板模板')
    require(all(k in cfg for k in ['curr_bed_type','layer_height','sparse_infill_density','sparse_infill_pattern']),'模板参数不完整')
    float(str(cfg['sparse_infill_density']).strip('%'));float(cfg.get('xy_hole_compensation',0))
    save(DATA/(m+'.json'),cfg);self.pref['custom'][m]=f.name
   self.reset_layout();save(self.db,self.pref)
  elif op in ('out','studio'):
   f=Path(d['path']).resolve()
   require(f.is_dir() if op=='out' else (f.is_file() and f.name.lower()=='bambu-studio.exe'),'请选择有效的输出目录或 Bambu Studio 程序')
   self.pref[op]=str(f);save(self.db,self.pref)
  else:raise ValueError('不支持的操作')
 def start(self,op,d):
  with self.lock:
   require(not self.status['busy'],'上个任务尚未完成')
   self.status.update(busy=True,msg='正在准备…',op=op,error='')
  def run():
   try:
    self.action(op,d)
    if not (op=='open' and d.get('startup')):self.persist()
   except Exception as e:
    self.status['error']=str(e)[:450] or '处理失败，请查看日志'
    with (DATA/'studio.log').open('a',encoding='utf8') as log:traceback.print_exc(file=log)
   finally:
    self.status['rev']+=1;self.status['busy']=False
  threading.Thread(target=run,daemon=True).start()
