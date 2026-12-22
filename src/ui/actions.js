function analyze(id,force=false){
 const p=job.parts.find(p=>p.id===id);
 if(!p)return;
 if(!p.path&&!p.blocked&&!confirm('将使用本机 SOLIDWORKS 打开任务副本。内嵌宏可能执行，仅对可信来源继续。确定转换？'))return;
 run('analyze',{id,force,trust:!p.path&&!p.blocked,reselect:!!p.error&&!p.selected})
}
function checkSelection(planAfter){
 if(!job||locked)return;
 const parts=picked(),todo=pendingParts(parts);
 if(!parts.length)return msg('请先勾选需要打印的零件。');
 if(!todo.length)return planAfter?run('plan'):msg('已选零件均已分析。');
 if(planAfter||todo.some(p=>!p.path||p.error))return analysisDialog(planAfter);
 return run('analyze')
}
function analysisDialog(planAfter,retry=false){
 const parts=picked(),todo=pendingParts(parts),rows=parts.filter(p=>!p.geo||p.error||(planAfter&&p.plan_error));
 const failed=rows.filter(failureOf),left=parts.length-failed.length;
 const pending=todo.filter(p=>!failureOf(p)),planOnly=planAfter&&!todo.length;
 const native=todo.filter(p=>!p.path&&!p.blocked).length;
 const title=planOnly?failed.length+' 款零件排盘失败':retry?'还有 '+todo.length+' 款零件未通过分析':planAfter?'排盘前还需分析 '+todo.length+' 款零件':'一键分析 '+todo.length+' 款零件';
 const cta=planOnly?'重试排盘':(retry?'重试分析':'一键分析')+(planAfter?'并排盘':'');
 const info='已选 '+parts.length+' 款，已分析 '+(parts.length-todo.length)+' 款。'+(planOnly?'点零件名称可查看并调整设置。':retry?'只重新检查未完成项。':(planAfter?'全部通过后自动排盘。':'只检查下列零件。')+'新孔位默认不补偿。');
 const list=rows.map((p,i)=>{
  const detail=failureOf(p)||p.blocked||(p.path?'待检查':'需 SW 转换');
  return '<li><button type="button" class="findPart" data-index="'+i+'" title="在清单中定位"><span>'+esc(p.name)+'</span><small>定位 ↗</small></button>'+
   '<small class="'+(failureOf(p)||p.blocked?'err':'')+'">'+esc(detail)+'</small>'+repairButtons(p)+'</li>'
 }).join('');
 const notice=native?note('其中 '+native+' 款需要本机 SOLIDWORKS 转换，文件可能含宏。点击「'+cta+'」即确认文件来源可信。'):'';
 const skipLabel=!left?'全部转待手动':planAfter?'忽略失败并继续排盘':pending.length?'忽略失败并继续分析':'忽略失败并继续';
 const hint='跳过后，'+failed.length+' 款失败件将取消勾选，保留在「待手动」中。'+(!left?'本次没有可排盘的零件。':pending.length?'其余 '+pending.length+' 款仍需完成分析。':planAfter?'继续排盘 '+left+' 款。':'其余 '+left+' 款可继续操作。');
 modal(title,'<p>'+info+'</p><ul class="pendingList" aria-label="待分析零件">'+list+'</ul>'+
  (failed.length>1?btn('handFailed','将这 '+failed.length+' 款失败件送到 Bambu Studio ↗','flat'):'')+(failed.length?note(hint,false):'')+notice,
  cta,()=>planOnly?run('plan'):run('analyze',{trust:native>0},planAfter));
 bindRepairs($('modal'),planAfter);
 bind('handFailed',()=>handoff(failed.map(p=>p.id)));
 if(failed.length){
  $('yes').parentElement.insertAdjacentHTML('afterbegin',btn('passedOnly',skipLabel,'soft'));
  bind('passedOnly',()=>{
   if(locked)return;
   const needSW=pending.some(p=>!p.path&&!p.blocked);
   if(needSW&&!confirm('剩余零件需用本机 SOLIDWORKS 转换，文件可能含宏。确认来源可信并继续？'))return;
   for(const p of failed)p.selected=false;
   filter=left?'print':'manual';query='';matFilter='any';
   if(!part?.selected)selected=picked()[0]?.id||failed[0].id;
   changed();drawLeft();selectPart(job.parts.find(p=>p.id===selected));
   if(pending.length)return run('analyze',{trust:needSW},planAfter);
   run(left&&planAfter?'plan':'save')
  })
 }
 $('modal').querySelectorAll('.findPart').forEach(b=>b.onclick=()=>{
  const p=rows[+b.dataset.index];
  $('dialog').close();filter=failureOf(p)?'manual':'print';matFilter='any';query='';drawLeft();selectPart(p);
  $('list').querySelector('.sel')?.scrollIntoView({block:'nearest'})
 })
}
function native(){
 modal('读取原生装配实例','<p>选择根装配，按其保存的配置读取实际数量。重新读取会刷新零件清单、填充、扩孔与勾选。</p><select id="root" style="width:100%">'+job.roots.map(r=>'<option '+(r===job.root?'selected':'')+'>'+esc(r)+'</option>').join('')+'</select>'+note('仅打开来源可信的 Pack and Go。软件将调用独立 SOLIDWORKS 会话读取副本，无法保证拦截文档内的所有宏。')+'<label><input id="consent" type="checkbox"> 我已确认文件来源</label>','读取实例',()=>{if(!$('consent').checked){$('consent').focus();return false}run('native',{root:$('root').value,trust:true})})
}
function batch(){
 let pp=picked(),ct=pp.filter(p=>p.geo).length,hs=pp.flatMap(p=>p.geo?.holes||[]),pr=onJob()
 if(!pp.length)return msg('还没有勾选零件')
 modal('批量设置 · 已选 '+pp.length+' 款','<div class="fields"><label>填充密度 %<input id="bf" type="number" placeholder="保持各件设置" min="0" max="100"></label>'+label('支撑','bs',{keep:'保持各件设置',...support},'keep')+label('放置朝向','bo',{keep:'保持各件设置',...faces},'keep')+label('孔径补偿','bh',{keep:'保持当前数值',accept:'采用建议，保留手动孔径',clear:'清除补偿'},'keep')+'</div>'+filletChoice(null,roundedSuggestions(hs))+note('已分析 '+ct+' / '+pp.length+' 款，共 '+hs.length+' 段孔特征（每款计一次）。普通孔通常按直径增加 0.40 mm，预孔建议 +0.30 mm。螺纹、轴承和过盈孔请逐个复核。')+note('只更改已勾选项。清除补偿会同时清除手动孔径。'+(pr.level==='geometry'?'当前仅导出 STL，不包含填充和支撑。':'模板默认填充 '+pr.infill+'%，擦料塔及其余工艺保持模板设置。'),false),'应用设置',()=>{
  let x=$('bf');if(!x.checkValidity()){x.reportValidity();return false}
  if($('bh').value==='accept'&&ct!==pp.length){alert('请先分析所有已选件。');return false}
  for(let p of pp){if(x.value!=='')p.infill=+x.value;if($('bs').value!=='keep')p.support=$('bs').value;if($('bo').value!=='keep'){p.orientation=$('bo').value;p.poses={};p.resetposes=true}}
  if($('bh').value!=='keep')applyHoles(pp,$('bh').value==='accept',$('keepRim')?.checked!==false);changed();drawInspector();drawList();renderScene()
 })
 if(pr.level==='geometry')$('bf').disabled=$('bs').disabled=true;
 if($('roundChoice')){const update=()=>$('roundChoice').hidden=$('bh').value!=='accept';$('bh').onchange=update;update()}
}
function policyPicker(){
 if(!job)return note('打开任务后，可在「模板与工艺」中切换严格官方参数模式。',false);
 return '<div class="policyPanel">'+
  '<div class="policyChoice" role="radiogroup" aria-label="当前任务的打印参数模式" aria-describedby="policyDetails">'+
  '<b>当前任务的打印参数</b><label><input type="radio" id="strictOfficial" name="policy" '+(strictOfficial()?'checked':'')+'> 严格官方参数</label>'+
  '<label><input type="radio" id="allowSuggestions" name="policy" '+(strictOfficial()?'':'checked')+'> 允许 PBS 建议</label></div>'+
  '<div id="policyDetails" aria-live="polite"></div>'+
  '<small>两种模式都检查风险，保留已设填充、支撑和几何修改，擦料塔沿用模板。</small>'+
  '<div id="policyChange" role="status" hidden></div></div>'
}
function syncPolicy(){
 const strict=$('strictOfficial').checked,changing=strict!==strictOfficial(),o=job.settings;
 $('policyDetails').textContent=strict?
  '仅用已核验的官方预设或内置参考模板。防炒面建议只读，不写入经验参数或补充耗材缺项。核验失败仅可导出 STL。':
  '可逐项勾选防炒面建议。耗材预设缺项时可能使用兼容补值，请在导出前逐项复核。';
 const alerts=[];
 if(strict&&state.pref.custom?.[o.machine]&&$('restore'))alerts.push('当前机型有外部模板。建议恢复内置参考模板后重新核验。');
 if(changing&&state.plates)alerts.push('切换后，本次排盘和已应用的防炒面建议失效，需重新排盘。');
 $('policyChange').hidden=!alerts.length;
 $('policyChange').textContent=alerts.join(' ');
 if($('templateHelp'))$('templateHelp').hidden=strict;
 if($('stockHelp'))$('stockHelp').hidden=!strict;
 $('yes').textContent=changing?'保存并切换模式':'保存设置';
 syncPrefActions(changing)
}
function syncPrefActions(changing=false){
 const pending=changing||$('autoOpenStudio').checked!==(state.pref.autoOpenStudio!==false);
 for(const id of ['pickout','pickapp','restore','replace']){
  const b=$(id);if(!b)continue;
  b.disabled=pending||id==='replace'&&$('strictOfficial')?.checked;
  b.title=pending?'请先保存或取消设置':b.disabled?'严格模式下不载入外部模板':''
 }
}
function studioChoice(once=false){
 const help=once?'此选项仅影响本次导出。多盘只打开首盘，不发送打印。':'本机默认设置。仅限可编辑工程，多盘只打开首盘，不发送打印。';
 return '<label class="studioChoice"><input type="checkbox" id="'+(once?'openStudioOnce':'autoOpenStudio')+'" '+(state.pref.autoOpenStudio!==false?'checked':'')+'><span><b>导出后打开 Bambu Studio</b><small>'+help+'</small>'+
  (!state.pref.studio?'<small class="studioMissing">未找到切片程序。工程仍会保存，可在本机设置中指定程序。</small>':'')+'</span></label>'
}
function prefs(){
 const machine=job?.settings.machine||'H2D',p=state.pref,pr=job?onJob():state.profiles[machine];
 const d=job?jobDiameter():.4,legacy=['H2D','H2S'].includes(machine)&&d===.4;
 const geometry=pr.level==='geometry';
 modal(document.querySelector('.brand-name').textContent+' · 打印与本机设置','<div class="printSettings">'+policyPicker()+studioChoice()+
 '<div class="row"><b>'+esc(machine)+' · Ø'+d+' mm</b><div class="value">'+esc(pr.name||'未载入工艺模板')+'</div>'+(legacy?btn('replace','载入 3MF')+btn('restore','恢复'):'')+'</div>'+
 (geometry?'':note([pr.material,pr.bed,'层高 '+pr.layer,'模板填充 '+pr.infill+'% '+pr.pattern,'擦料塔 '+(pr.tower?'开':'关'),'支撑 '+pr.support].join(' · '),false))+
 (legacy?'<small id="templateHelp">仅导入可信的 Bambu Studio 全局工程设置和第一种耗材。忽略旧模型、对象覆盖和排布。支持 0.4 mm 标准范围、按层打印。</small>'+(job?'<small id="stockHelp">优先选内置参考模板中的 PLA Basic 或 ABS。外部模板和需要补值的材料不能用于严格模式导出。</small>':''):'')+
 (pr.level!=='slice'?note(eligibility(machine,d).reason):'')+
 (job?'<div class="fields">'+label('填充图案','pattern',patterns,job.settings.pattern)+range('最小间距 mm','gap',job.settings.gap,10,45)+range('材料单价 元/kg','price',job.settings.price,0,99999)+'</div><label class="nestControl"><input type="checkbox" id="enableNest" '+(job.settings.nest===false?'':'checked')+'> 利用通孔和开口区域套排小件</label><small>校验整个零件的垂直投影，保留最小间距。请在切片后复核支撑和 Brim。</small>':'')+
 '<div class="line"></div><div class="row"><b>输出目录</b><div class="value">'+esc(p.out)+'</div>'+btn('pickout','选择')+'</div><div class="row"><b>切片程序</b><div class="value">'+esc(p.studio||'未找到，请指定 bambu-studio.exe')+'</div>'+btn('pickapp','选择')+'</div><small>每次导出创建独立文件夹。新建任务的保存位置和缓存清理请到顶部「空间管理」查看。</small></div>',
 '保存设置',()=>{
  const enabled=$('autoOpenStudio').checked;
  if(!job){if(enabled!==(p.autoOpenStudio!==false))run('autoOpenStudio',{enabled});return}
  for(let k of ['gap','price'])if(!$(k).value||!$(k).checkValidity()){$(k).reportValidity();return false}
  run('save',{autoOpenStudio:enabled,settings:{...job.settings,strict_official:$('strictOfficial').checked,nest:$('enableNest').checked,pattern:$('pattern').value,gap:+$('gap').value,price:+$('price').value}})
 });
 $('autoOpenStudio').onchange=()=>job?syncPolicy():syncPrefActions();
 $('close').insertAdjacentHTML('beforebegin',btn('updateEntry','版本与更新','soft'));
 bind('updateEntry',updates.open);
 if(job){$('strictOfficial').onchange=$('allowSuggestions').onchange=syncPolicy;syncPolicy()}
 if(job&&geometry){$('pattern').parentNode.hidden=$('price').parentNode.hidden=true}
 bind('pickout',()=>pick('out'));bind('pickapp',()=>pick('studio'));bind('replace',()=>pick('template'));bind('restore',()=>run('restore',{machine}))
}
function results(){
 const r=state.result;
 if(!r||!['geometry','project'].includes(r.mode)||r.stats.some(s=>s.sliced))return explainRelease();
 const all=r.stats;
 if(r.mode==='geometry')return modal('纯几何已导出',note('共 '+all.flatMap(a=>a.files).length+' 个独立 STL，仅含几何和单件朝向，不含机器指令、板上位置与工艺。须在可信切片器中重新设置。',false)+'<p>'+esc(r.path)+'</p>','打开输出目录',()=>openDir(r.path));
 const heading='可编辑工程已导出 · '+all.length+' 盘';
 const opened=r.studioOpen,issue=['failed','unavailable'].includes(opened?.status);
 modal(heading,(opened?.message?note(opened.message,issue):'')+(state.mass?.mode==='sliced'?massCards(state.mass):'')+
 all.map((a,i)=>'<h3>第 '+(i+1)+' 盘　'+(a.files.length?'可编辑工程':'未生成工程')+'</h3>'+(a.files.length?note(a.files.join('　'),false):'')+a.warnings.map(w=>note(w)).join('')).join('')+
 '<p>'+esc(r.path)+'</p>'+note('已停用上机文件导出。请在 Bambu Studio 重新切片，逐层复核首层、支撑和空驶路径。',false),'打开输出目录',()=>openDir(r.path));
 $('cancel').textContent='完成'
}
function openDir(s){if(host)host.postMessage('show:'+s);else prompt('输出目录',s)}
function pick(type){
 if(locked)return;
 if(type==='template'&&!confirm('只导入自己确认可信的工程。3MF 可包含自定义打印机指令，导入后会替换本机此机型的模板。继续？'))return;
 if(type!=='aiAllow'&&type!=='cache')$('dialog').close();
 if(host)host.postMessage('pick:'+type)
 else if(['import','template'].includes(type)){let f=$('filepick');f.value='';f.accept=type==='import'?'.zip,.stp,.step,.stl,.sldprt':'.3mf';f.onchange=()=>f.files[0]&&upload(f.files[0],type);f.click()}
 else{let p=prompt('输入本机绝对路径');if(p)onPath(type,p)}
}
function onPath(type,path){if(!path)return;if(type==='aiAllow')return confirmFolder(path);if(type==='cache')return confirmStoragePath(path);run(type==='folder'?'import':type,{path,machine:job?.settings.machine||'H2D',trust:true})}
async function upload(file,type='import'){
 if(locked)return;
 if(type==='import'&&!/\.(zip|step|stp|sldprt|stl)$/i.test(file.name))return msg('请拖入一个 ZIP、SLDPRT、STEP 或 STL')
 busy('复制 '+file.name);locked=true;
 try{let res=await fetch('upload',{method:'POST',headers:{'X-File':encodeURIComponent(file.name)},body:file}),reply=await res.json();if(!res.ok)throw Error(reply.error);locked=false;await run(type,{uploaded:reply.key,machine:job?.settings.machine||'H2D',trust:true})}catch(e){locked=false;$('working').hidden=true;modal('导入失败',note(e.message))}
}
if(host)host.addEventListener('message',e=>onPath(e.data.pick,e.data.path));
window.ondragover=e=>{e.preventDefault();document.body.classList.add('drag')};
window.ondragleave=()=>document.body.classList.remove('drag');
window.ondrop=e=>{e.preventDefault();document.body.classList.remove('drag');const files=e.dataTransfer.files;if(files.length===1)upload(files[0]);else msg('一次拖入一个压缩包或一个零件文件')};
bind('brand',()=>job&&run('home'));bind('new',()=>pick('import'));bind('settings',prefs);bind('advanced',prefs);bind('all',batch);bind('save',()=>run('save'));bind('picture',showPicture);bind('piece',show3D);bind('tray',showTray);
bind('clearWorkspace',()=>job&&run('home',{clearWorkspace:true}));
bind('startWizard',()=>window.pbsWizard.start());
bind('infillAssist',()=>window.pbsInfill.open());
bind('native',native);bind('read',()=>checkSelection(false));bind('result',results);bind('angles',fineTune);bind('downTool',()=>turnMode(!pickingFace));
bind('top',()=>view?.top());bind('reset',()=>view?.reset());bind('plan',()=>checkSelection(true));bind('projectExport',()=>exportCheck('project'));bind('pathReview',()=>exportCheck('preview'));bind('noRelease',explainRelease);
bind('notices',()=>modal('核对提示',warnings().map(w=>note(w)).join('')||note('没有其他识别异常。请确认数量与孔的用途。',false)));
window.allowClose=()=>{if(locked){msg('任务运行中，请等待当前操作完成。');return false}if(dirty){msg('有未保存设置，已开始保存。完成后请再次关闭。');run('save');return false}return true};
window.addEventListener('keydown',e=>{if(document.querySelector('dialog[open]'))return;if(e.key==='Escape'&&pickingFace)turnMode(false);if(e.ctrlKey&&e.key.toLowerCase()==='s'&&job){e.preventDefault();run('save')}});
// Single-stroke widths and angled corners are shared by both halves of the wordmark.
// Keep the year sourced from the product name, including future seasons.
function drawWordmark(){
 const name=document.querySelector('.brand-name'),text=name.textContent;
 if(!/^PBS R\d{2}$/.test(text))return;
 const glyphs={
  P:'M0 0H19L23 4V11L19 15H6V20H0V10.5H16L17.5 9V6L16 4.5H3Z',
  B:'M0 0H19L22.5 3.5V8L20 10L23 12.5V16L19 20H0ZM6 4V8H16L17 7V5L16 4ZM6 12V16H16L17.2 14.8V13.2L16 12Z',
  S:'M23 0L20 4.5H7L6 5.5V7L7 8H19L23 12V16L19 20H0L3 15.5H16L17 14.5V13L16 12H4L0 8V4L4 0Z',
  R:'M0 0H19L23 4V10L19 14H16L23 20H15L8.5 14H6V20H0V9.5H16L17.5 8V6L16 4.5H3Z',
  0:'M4 0H18L22 4V16L18 20H4L0 16V4ZM7 4.5L5.5 6V14L7 15.5H15L16.5 14V6L15 4.5Z',
  1:'M5 0H16V20H10V4.5H2Z',
  2:'M0 4.5L3 0H18L22 4V8L18 12H7L5.5 13.5V15.5H22L19 20H0V12L4 8H15.5L16.5 7V5.5L15.5 4.5Z',
  3:'M0 4.5L3 0H18L22 4V8L19.5 10L22 12V16L18 20H0L3 15.5H15.5L16.5 14.5V13L15.5 12H7V8H15.5L16.5 7V5.5L15.5 4.5Z',
  4:'M6 0H12L5.5 11H14V4L19.5 0V11H22V15.5H19.5V20H14V15.5H0V10Z',
  5:'M0 0H22L19 4.5H5.5V8H18L22 12V16L18 20H0L3 15.5H15.5L16.5 14.5V13L15.5 12H0Z',
  6:'M4 0H22L19 4.5H7L5.5 6V8H18L22 12V16L18 20H4L0 16V4ZM5.5 12V14.5L6.5 15.5H15.5L16.5 14.5V13L15.5 12Z',
  7:'M0 0H22V4.5L11 20H4L15.3 4.5H3Z',
  8:'M4 0H18L22 4V8L19.5 10L22 12V16L18 20H4L0 16V12L2.5 10L0 8V4ZM6.5 4.5L5.5 5.5V7L6.5 8H15.5L16.5 7V5.5L15.5 4.5ZM6.5 12L5.5 13V14.5L6.5 15.5H15.5L16.5 14.5V13L15.5 12Z',
  9:'M4 0H18L22 4V16L18 20H0L3 15.5H15L16.5 14V12H4L0 8V4ZM6.5 4.5L5.5 5.5V7L6.5 8H16.5V5.5L15.5 4.5Z'
 };
 name.innerHTML='<svg viewBox="0 0 164 20" aria-hidden="true"><title>'+text+'</title><defs><linearGradient id="season" x2="0" y2="1"><stop stop-color="#7aeacf"/><stop offset="1" stop-color="#7aeacf"/></linearGradient></defs><g transform="translate(5 0) skewX(-13)" fill-rule="evenodd">'+
  [...text.replace(' ','')].map((ch,i)=>'<path transform="translate('+[0,26,52,85,111,136][i]+' 0)" fill="'+(i<3?'#f2f7fc':'url(#season)')+'" d="'+glyphs[ch]+'"/>').join('')+'</g></svg>'
}
async function init(){
 drawWordmark();
 locked=true;
 try{
  const s=await req('status');
  if(s.busy){busy('正在检查保存的零件和孔位');await waitDone()}
  await reload();
  host?.postMessage('ready');
  updates.start();
  if(state.wizard?.active)setTimeout(()=>window.pbsWizard.start(),0);
 }catch(e){modal('界面加载失败',note(e.message))}
 finally{$('working').hidden=true;locked=false}
}
init();
