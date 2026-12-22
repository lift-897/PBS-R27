'use strict';
const $=id=>document.getElementById(id), esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),num=v=>Number.isFinite(v)?Number(v.toFixed(2)):'—',host=window.chrome?.webview;
let state={},job=null,selected='',part=null,dirty=false,locked=false,page='part',plate=0,holeId='',filter='print',query='',view=null,timer=0,instance='',matFilter='any',copyNo=1,pickingFace=false,photoMode=false;
const statusName={print:'推荐',review:'待确认',exclude:'已排除'},kindName={counterbore:'沉孔',insert:'嵌件预孔',through:'通孔',blind:'盲孔',slot:'长孔',window:'窗口',special:'特殊孔'};
const support={inherit:'沿用模板',tree:'自动树状',normal:'自动普通',off:'关闭支撑'},patterns={inherit:'沿用模板',cubic:'立方体',gyroid:'螺旋体',honeycomb:'蜂窝',grid:'网格',triangles:'三角形','zig-zag':'直线'},faces={Z:'原始方向',auto:'推荐面朝下','-Z':'上下翻面',X:'X 轴朝上','-X':'X 轴朝下',Y:'Y 轴朝上','-Y':'Y 轴朝下'};
function options(obj,v){return Object.entries(obj).map(([k,t])=>'<option value="'+esc(k)+'" '+(String(v)==k?'selected':'')+'>'+esc(t)+'</option>').join('')}
function btn(id,t,cls=''){return '<button id="'+id+'" class="'+cls+'">'+t+'</button>'}
function bind(id,f){if($(id))$(id).onclick=f}
function picked(){return job.parts.filter(p=>p.selected)}
function failureOf(p){return p.error||p.plan_error||''}
function pendingParts(parts=picked()){return parts.filter(p=>!p.geo||p.error)}
function updateAnalysisButton(parts){
 const n=pendingParts(parts).length,read=$('read'),badge=$('pendingCount');
 read.disabled=!n;badge.hidden=!parts.length;badge.textContent=n?String(n):'✓';
 read.title=!parts.length?'请先勾选打印件':n?'仅分析已选的 '+n+' 款待检查零件':'已选零件均已分析，可直接排盘';
 read.setAttribute('aria-label','一键分析，'+read.title);
 $('all').disabled=!parts.length
}
function msg(t){clearTimeout(timer);$('toast').textContent=t;$('toast').hidden=false;timer=setTimeout(()=>$('toast').hidden=true,3600)}
function modal(title,body,cta,fn){
 $('modal').innerHTML='<div class="row"><h2>'+esc(title)+'</h2><span class="spacer"></span>'+btn('close','✕','flat')+'</div>'+body+(cta?'<div class="row"><span class="spacer"></span>'+btn('cancel','取消')+btn('yes',cta,'primary')+'</div>':'');
 if(!$('dialog').open)$('dialog').showModal();
 bind('close',()=>$('dialog').close());bind('cancel',()=>$('dialog').close());bind('yes',()=>{if(fn()!==false)$('dialog').close()})
}
const note=(s,w=true)=>'<div class="note '+(w?'warn':'')+'">'+esc(s)+'</div>';
async function req(path,data){const r=await fetch(path,data?{method:'POST',body:JSON.stringify(data),headers:{'Content-Type':'application/json'}}:{});const x=await r.json();if(!r.ok)throw Error(x.error||'请求失败');return x}
function snapshot(){
 if(!job)return {};
 const updates={};for(let p of job.parts){const {selected,qty,infill,support,orientation}=p;updates[p.id]={selected,qty,infill,infillPurpose:p.infillPurpose||'auto',support,orientation,resetposes:!!p.resetposes,keepFillet:Object.fromEntries((p.geo?.holes||[]).filter(h=>h.fillets?.length&&h.delta).map(h=>[h.id,h.keepFillet!==false])),target:Object.fromEntries((p.geo?.holes||[]).filter(h=>h.target!=null).map(h=>[h.id,h.target])),delta:Object.fromEntries((p.geo?.holes||[]).map(h=>[h.id,h.delta||0]))}}
 return {key:job.key,updates,settings:job.settings}
}
const pause=ms=>new Promise(r=>setTimeout(r,ms));
function busy(t){$('working').hidden=false;$('busyTitle').textContent=t;$('busyMsg').textContent='请稍候…';$('busyElapsed').textContent=''}
async function run(op,more={},planAfter=false){

 if(locked)return;locked=true;$('dialog').close();clearTimeout(timer);$('toast').hidden=true;
 const switching=op==='save'&&typeof more.settings?.strict_official==='boolean'&&more.settings.strict_official!==strictOfficial();
 busy(({storage:storageProgress[more.mode],aiShare:'创建 AI 任务副本',aiOpen:'接收 AI 任务',aiAllow:'授权模型目录',aiRemove:'撤销授权',favorite:'保存机型收藏',safety:'正在核对模板与实际排盘',previewPrint:'临时切片并检查挤出与空驶路径',stock:'正在载入耗材预设',weigh:more.slice?'切片复核用料':'估算成品重量',recover:'重新处理多实体',guard:'核对逐件防炒面设置',handoff:'准备 Bambu Studio 副本',cutApply:'应用镂空',cutClear:'恢复原始板件',sample:'载入示例',import:'读取项目',native:'读取 SOLIDWORKS 装配',plan:'排盘与几何校验',rotate:'更新朝向并检查整盘',export:more.mode==='geometry'?'导出纯几何':'导出可编辑工程',analyze:'检查零件',prepare3d:'准备交互 3D',save:'保存任务'})[op]||'更新工作区');
 try{
  if(job&&dirty&&['import','sample','open','aiOpen','storage'].includes(op)){await req('save',snapshot());await waitDone()}
  const payload=['storage','autoOpenStudio','wizardImport'].includes(op)?more:{...snapshot(),...more};
  if(op==='save')delete payload.autoOpenStudio;
  await req(op,payload);await waitDone();
  if(op==='save'&&typeof more.autoOpenStudio==='boolean'&&more.autoOpenStudio!==(state.pref.autoOpenStudio!==false)){
   try{await req('autoOpenStudio',{enabled:more.autoOpenStudio});await waitDone()}
   catch(e){await reload();modal('任务已保存，本机设置未更新',note(e.message));return}
  }
  if(['open','aiOpen','sample','import','home','native','wizardImport'].includes(op)){reviewMode='holes';selected='';photoMode=false;filter='print';query='';instance='';copyNo=1;pickingFace=false;matFilter='any';page='part';plate=0;holeId=''}
  if(['cutApply','cutClear','recover'].includes(op)){page='part';holeId='';pickingFace=photoMode=false;selected=more.id;instance='';copyNo=1;reviewMode='holes'}
  if(op==='recover'){filter='all';matFilter='any';query=''}
  if(op==='plan'){page='bed';pickingFace=false;holeId='';plate=0}
  if(op==='rotate'){pickingFace=false;holeId='';if(!more.beforePlan)page='bed'}
  if(op==='analyze'||op==='prepare3d'){page='part';photoMode=false;pickingFace=false;holeId=''}
  if(op==='rotate'||op==='plan')photoMode=false;
  if(!['rotate','plan','export'].includes(op))pickingFace=false;
  await reload();
  if(window.pbsWizard?.after(op,more))return;
  if(op==='storage')showStorage(more.mode);
  if(op==='aiAllow'||op==='aiRemove')aiHub('access');
  if(op==='aiShare')aiHub('jobs',state.toolResult);
  if(op==='aiOpen')msg('已打开 AI 任务的独立副本。请重新排盘。');
  if(op==='plan')planFeedback();
  if(op==='weigh')showMass();
  if(op==='stock')msg('已使用 '+state.profiles[job.settings.machine].material+' · 仅对当前任务生效。请重新排盘。');
  if(op==='save'&&more.device){
   const {level,reason}=eligibility(job.settings.machine,jobDiameter());
   msg(job.settings.machine+' · '+toolLabel(job.settings)+' Ø'+jobDiameter()+' mm　'+(level==='geometry'?reason:'已切换为模板耗材 '+onJob().material+'，请重新核对。'))
  }
  if(op==='guard')msg(enabledGuards().length?'防炒面设置已应用到 '+enabledGuards().length+' 款，仅对当前排盘有效。':'按原参数继续。');
  if(op==='handoff'){showHandoff(state.toolResult);return}
  if(op==='cutApply'||op==='cutClear')msg((op==='cutApply'?'已应用到同款所有副本。':'已恢复原始板件。')+'请重新排盘。');
  if(op==='recover'){
   if(part?.error&&!part.selected){msg(part.error);return}
   if(pendingParts().length)return analysisDialog(planAfter,true);
   if(planAfter&&picked().length){busy('正在排盘');await req('plan',snapshot());await waitDone();page='bed';plate=0;await reload();planFeedback()}
   else msg(part?.recovery?.warning||'已重新分析，核对零件数量后可继续排盘。')
   return
  }
  if(op==='analyze'&&more.id&&part?.error&&part.selected){analysisDialog(false,true);return}
  if(op==='analyze'&&!more.id){
   if(pendingParts().length){analysisDialog(planAfter,true);return}
   if(planAfter){
    // Keep the same busy lock and use freshly saved hole IDs and settings.
    busy('分析完成，正在排盘');
    await req('plan',snapshot());await waitDone();
    page='bed';plate=0;
    await reload();
    planFeedback()
   }else msg('已选 '+picked().length+' 款零件均已分析，可核对孔位或自动排盘。')
  }
  if(op==='home'&&more.clearWorkspace)msg('工作区已清空，刚才的任务已保存在「最近任务」');
  if(op==='rotate'){
   msg(checkFace(downKey())||(state.plates?.moved?'已贴床，并调整了 '+state.plates.moved+' 件的位置。请复核整盘。':downKey()?faceText(downKey())+' 已朝下 · 仅修改当前件':'已更新这一件的朝向'));
   if(state.plates&&Object.values(state.plates.risks||{}).some(r=>r.level!=='low'))guardDialog(true)
  }
  if(op==='analyze'&&more.force&&!part?.error)msg(more.reselect&&part.selected?'已通过分析，已重新加入「已选」。':'已重新检查，匹配的孔位保留原有补偿');
  if(op==='prepare3d'){
   if(!has3D(part))modal('未能生成三维模型',note(part?.error||'请检查 SOLIDWORKS 版本、授权或单独导入 STEP。'));
   else if(more.selected&&picked().some(p=>!p.path&&p.error))msg('部分零件转换失败，请在左侧查看异常项。');
   else msg('STEP 已保存。可拖动查看，检查孔位时会复用这个文件。')
  }
  if(op==='safety')safetyDialog(state.toolResult,more.mode);
  if(op==='previewPrint')pathDialog(state.toolResult);
  else if(op==='export')results();
  if(switching)msg('已切换为「'+modeName()+'」。导出前请重新排盘并核对参数。');
  else if(op=='save'&&!more.device)msg('任务已保存在本机');
  else if(op==='autoOpenStudio')msg('已保存 Bambu Studio 打开方式');
  if(op=='template'||op=='restore')msg('模板已切换，已设置的逐件填充率保留。');
  if(['open','sample','import','native'].includes(op)&&job){
   const manual=job.parts.filter(failureOf);
   if(manual.some(p=>p.bodyCount>1&&p.selected))return analysisDialog(false,true);
   if(manual.length)msg(manual.length+' 款需要处理，可在「待手动」查看原因。');
   else if(!picked().length){filter='all';drawList();msg('请在清单中勾选需要打印的零件。')}
  }
 }catch(e){window.pbsWizard?.failed(op);if(op==='storage')return storageError(e);if(op==='previewPrint')return pathFailure(e.message);if(op==='stock'||more.device)drawTools();modal('本次操作未完成','<p>'+esc(e.message)+'</p>'+note('原始文件没有改动。请检查提示后重试。',false))}
 finally{locked=false;$('working').hidden=true}
}
function planFeedback(){
 if(!state.plates){
  if(picked().some(failureOf))return analysisDialog(true,true);
  return modal('未能排盘',note('请检查所选零件和打印机设置。'))
 }
 if(reviewAfterPlan())return;
 const count=state.plates.orientationWarnings?.length;
 msg('已排 '+state.plates.trays.length+' 盘。'+(count?'有 '+count+' 条朝向提醒，请查看「核对提示」。':'请核对孔位和朝向。'))
}
async function waitDone(){
 const start=performance.now();
 for(;;){
  const s=await req('status'),elapsed=Math.floor((performance.now()-start)/1000);
  $('busyMsg').textContent=s.msg;
  $('busyElapsed').textContent=elapsed?'已用 '+elapsed+' 秒':'';
  if(!s.busy){if(s.error)throw Error(s.error);return}
  await pause(elapsed?260:120)
 }
}
async function reload(){
 state=await req('state');job=state.job;dirty=false;
 $('work').hidden=!job;$('home').hidden=!!job;$('clearWorkspace').hidden=$('save').hidden=!job;
 $('project').textContent=job?.name||'';$('project').title=job?.name||'';
 if(!job){
  if(view){view.dispose();view=null}
  part=null;clearTimeout(timer);$('toast').hidden=true;
  for(const id of ['machine','selectprofile','partTools','lefttop','list','activePart','faceStrip','which','sceneLabel','sceneEmpty','sceneHelp','heading','holeActions','details','holeFoot','summary','modal'])$(id).replaceChildren();
  delete $('details').dataset.part;
  $('filepick').value='';$('which').hidden=$('faceStrip').hidden=$('result').hidden=true;
  $('downTool').classList.remove('selecting');$('downTool').setAttribute('aria-pressed','false');
  $('projectExport').disabled=$('pathReview').disabled=$('tray').disabled=true;
  drawHome();$('home').scrollTop=0;return
 }
 if(!state.plates)page='part';
 else if(page==='bed'){
  if(!state.plates.trays.flat().some(i=>i.id===instance))instance=state.plates.trays[0][0].id;
  const index=state.plates.trays.findIndex(t=>t.some(i=>i.id===instance));
  plate=index>=0?index:Math.min(plate,state.plates.trays.length-1)
 }
 if(!view&&window.ModelView)try{view=new ModelView($('scene'),id=>focusHole(id,true),id=>chooseItem(id))}catch(e){console.error(e)}
 if(page==='bed')selected=state.plates.trays[plate].find(i=>i.id===instance)?.part||'';
 part=job.parts.find(p=>p.id===selected)||picked()[0]||job.parts[0];selected=part?.id||'';
 if(filter==='print'&&!picked().length)filter=job.parts.some(failureOf)?'manual':'all';
 if(filter==='manual'&&part&&!failureOf(part))filter=part.selected?'print':'all';
 drawTools();drawLeft();drawInspector();renderScene();summary()
}
function drawHome(){
 const rec=state.history;
 $('home').innerHTML='<div class="homewrap"><div class="hero"><div><div class="kicker" lang="en">Print Bridge for SOLIDWORKS</div><h1>从装配体到打印盘</h1><p>把 Pack and Go 压缩包拖进窗口，按装配数量核对零件、孔径和填充，选择拓竹机型和喷嘴，按可用预设排盘并导出。</p><div class="row">'+btn('bring','选择压缩包')+btn('folder','导入文件夹')+btn('sample','试用示例')+'</div><small>支持 ZIP、SLDPRT、STEP、STL　·　文件仅在本机处理</small></div>'+sketch()+'</div><div class="recent"><div class="pane"><h3 class="historyTitle">最近任务<button id="allHistory" class="flat">查看全部 →</button></h3>'+
 (rec.length?rec.slice(0,5).map(r=>'<button class="history" data-key="'+esc(r.key)+'"><span class="cut">'+esc(r.name)+'</span>'+(r.packed?'<span class="archiveBadge">已归档</span>':'')+'<small>'+r.count+' 行 · '+esc(r.time)+'</small></button>').join(''):'<div class="empty">还没有本地任务。可以先试用内置示例。</div>')+
 '</div><div class="pane"><h3>本机环境</h3>'+[['几何检查',true,'STEP / STL'],['SOLIDWORKS',state.sw,state.sw?'可调用':'未检测到'],['Bambu Studio',!!state.pref.studio,state.pref.studio?'已配置':'仅导出工程']].map(([n,b,t])=>'<div class="row"><i class="status '+(b?'':'off')+'"></i>'+n+'<small class="right">'+t+'</small></div>').join('')+note('本版已停用上机文件导出，不发送打印任务。仅打开可信来源的原生 CAD 图纸。',false)+'</div></div></div>';
 bind('allHistory',openStorage);bind('bring',()=>pick('import'));bind('folder',()=>pick('folder'));bind('sample',()=>run('sample'));document.querySelectorAll('.history').forEach(b=>b.onclick=()=>run('open',{which:b.dataset.key}))
}
function sketch(){
 // Local isometric drawing. Both plates and the hardware share one projection.
 const pins=[[-91,-59],[91,-59],[91,59],[-91,59]];
 const plane='matrix(.94 .438 -.94 .438 0 0)';
 const outline='M-97 -77H97Q109 -77 109 -65V65Q109 77 97 77H-97Q-109 77 -109 65V-65Q-109 -77 -97 -77Z';
 const windowCut='M-54 -34H54Q62 -34 62 -26V26Q62 34 54 34H-54Q-62 34 -62 26V-26Q-62 -34 -54 -34Z';
 const bore=(x,y,r)=>`M${x-r} ${y}a${r} ${r} 0 1 0 ${r*2} 0a${r} ${r} 0 1 0 ${-r*2} 0`;
 const metal=(id,colors)=>`<linearGradient id="${id}">${colors.map(([x,c])=>`<stop offset="${x}%" stop-color="${c}"/>`).join('')}</linearGradient>`;
 const defs=`<defs>
   ${metal('jade',[[0,'#2b8775'],[10,'#79d9be'],[34,'#bcf7e4'],[55,'#4fb497'],[76,'#81dec2'],[100,'#398f7d']])}
   ${metal('graphite',[[0,'#36484d'],[34,'#889fa5'],[63,'#465d63'],[100,'#607980']])}
   ${metal('bevel',[[0,'#1b5d51'],[6,'#48b696'],[45,'#297767'],[50,'#b1f6e0'],[56,'#1d6d5b'],[100,'#144c43']])}
   ${metal('pin',[[0,'#516a70'],[17,'#acc6cc'],[34,'#effcfc'],[62,'#91aeb8'],[100,'#344d54']])}
   <pattern id="lattice" width="52" height="26" patternUnits="userSpaceOnUse"><path d="M0 0L52 26M0 26L52 0" stroke="#65b19f" opacity=".3" stroke-width=".6"/></pattern>
   <radialGradient id="falloff"><stop offset="40%" stop-color="white"/><stop offset="100%" stop-color="white" stop-opacity="0"/></radialGradient>
   <mask id="fade"><rect width="460" height="300" fill="url(#falloff)"/></mask>
   <path id="plateShape" fill-rule="evenodd" d="${outline+windowCut+pins.map(([x,y])=>bore(x,y,8)).join('')}"/>
 </defs>`;
 function plate(y,top){
  const rim=top?'#abf6dd':'#a1b4b8';
  const side=top?'url(#bevel)':'#1e3439';
  return `<g transform="translate(230 ${y})">
    ${[12,9,6,3].map(z=>`<use href="#plateShape" transform="translate(0 ${z}) ${plane}" fill="${side}" stroke="${z===12?rim:top?'#194c43':'#14252a'}" stroke-width=".75"/>`).join('')}
    <g transform="${plane}">
      <use href="#plateShape" fill="url(#${top?'jade':'graphite'})" stroke="${rim}" stroke-width="1.5"/>
      <path d="${windowCut}" fill="none" stroke="${top?'#21614f':'#2a3c44'}" stroke-width="2"/>
      ${pins.map(([x,v])=>`<circle cx="${x}" cy="${v}" r="11" stroke="${rim}" fill="none" stroke-width="1.2"/>`).join('')}
    </g>
   </g>`
 }
 const supports=pins.map(([u,v])=>{
  const x=230+.94*(u-v),y=194+.438*(u+v);
  return `<g transform="translate(${x} ${y})">
   <path d="M0 -99V0" stroke="#a3f7dd" opacity=".85" stroke-dasharray="4 4"/>
   <ellipse cy="1" rx="12" ry="6" fill="#122327" stroke="#8db4ba"/>
   <path d="M-9 -54V-1Q0 8 9 -1V-54" stroke="#86a5ae" stroke-width=".75" fill="url(#pin)"/>
   <ellipse cy="-54" rx="9" ry="4.6" fill="#c2dce1" stroke="#e8fffc"/>
   <ellipse cy="-54" rx="4" ry="2.2" fill="#3e575d"/>
  </g>`
 }).join('');
 return `<svg class="assembly" viewBox="0 0 460 300" fill="none" role="img" aria-label="安装板和支承柱的分解图">
   ${defs}<rect width="460" height="300" mask="url(#fade)" fill="url(#lattice)"/>
   ${plate(194,false)}${supports}${plate(93,true)}
 </svg>`
}
function changed(){
 dirty=true;state.plates=null;state.result=null;state.mass=null;
 refreshReviews();
 if(page==='bed'||pickingFace){page='part';pickingFace=false;drawList();drawInspector();renderScene()}
 $('angles').disabled=true;
 summary()
}
function drawTools(){deviceControls()}
function partMat(p){
 if(p.material)return p.material+' · '+(p.material_source||'清单');
 if(p.material_hint)return p.material_hint+' · 名称提示';
 return p.material_source==='SW 未指定'?'SW 未指定材质':'材质未读取'
}
function materialMatches(p,k){
 if(k==='poly')return !!p.plastic;
 if(k==='hint')return !p.material&&!!p.material_hint;
 if(k==='unknown')return !p.material;
 if(k==='known')return !!p.material;
 return true
}
function drawLeft(){
 $('lefttop').innerHTML='<div class="row"><h3>零件清单</h3><small class="right">'+job.parts.length+' 行</small></div><input id="search" placeholder="搜索名称、材料或来源" value="'+esc(query)+'"><select id="matFilter" aria-label="筛选设计材质">'+options(Object.fromEntries(Object.entries({any:'全部材质',poly:'已标注塑料',hint:'仅有名称提示',known:'材质已标注',unknown:'材质未确认'}).map(([k,v])=>[k,v+(k==='any'?'':'  ·  '+job.parts.filter(p=>materialMatches(p,k)).length)])),matFilter)+'</select><div class="filters" id="filters"></div>';
 $('matFilter').onchange=e=>{matFilter=e.target.value;filter='all';drawList();if(page==='part')$('list').querySelector('.part')?.click()};
 $('search').oninput=e=>{query=e.target.value;drawList()};
 drawList()
}
function drawList(){
 const pp=job.parts.filter(p=>materialMatches(p,matFilter));
 const match=(p,k)=>k==='all'||(k==='print'?p.selected:k==='manual'?!!failureOf(p):!failureOf(p)&&k===p.state);
 const categories={print:'已选',review:'待定',manual:'待手动',exclude:'排除',all:'全部'};
 $('filters').innerHTML=Object.entries(categories).map(([k,n])=>{
  const count=pp.filter(p=>match(p,k)).length;
  return '<button id="f'+k+'" aria-pressed="'+(k===filter)+'" class="'+(k===filter?'active ':'')+(k==='manual'&&count?'hasErrors':'')+'" title="'+n+' '+count+(k==='manual'?' · 分析或排盘失败的零件':'')+'">'+n+' <b>'+count+'</b></button>'
 }).join('');
 for(let k of Object.keys(categories))bind('f'+k,()=>{
  filter=k;drawList();
  if(k==='manual'&&!$('list').querySelector('.sel'))$('list').querySelector('.part')?.click()
 });
 let list=pp.filter(p=>match(p,filter)&&[p.name,p.source,p.material,p.material_hint,p.material_source,p.material_bom,p.config,p.plastic?'塑料 塑胶 plastic':''].join(' ').toLowerCase().includes(query.toLowerCase()));
 $('list').innerHTML=list.map(p=>'<div class="part '+(p.id===selected?'sel':'')+'" data-id="'+p.id+'" title="'+esc(p.name+' · '+partMat(p)+' · '+(failureOf(p)||p.reason))+'"><input aria-label="选择 '+esc(p.name)+'" type="checkbox" '+(p.selected?'checked':'')+'><div><b class="cut">'+esc(p.name)+'</b><small class="cut mat '+(p.plastic?'poly':'')+'">'+esc(partMat(p))+'</small><small class="cut '+(failureOf(p)?'err':'')+'">'+esc((failureOf(p)?(p.error?'分析失败':'排盘失败')+' · '+failureOf(p):p.geo?p.geo.size.map(n=>num(n)).join(' × '):statusName[p.state]+' · '+p.reason))+'</small></div><strong>× '+p.qty+'</strong></div>').join('')||'<div class="empty">当前没有匹配项</div>';
 $('handList')?.remove();
 if(filter==='manual'&&list.length){
  $('filters').insertAdjacentHTML('afterend',btn('handList','将列表中 '+list.length+' 款送到 Bambu Studio ↗','soft'));
  bind('handList',()=>handoff(list.map(p=>p.id)))
 }
 $('list').querySelectorAll('.part').forEach(el=>{
  const p=pp.find(p=>p.id===el.dataset.id);
  el.onclick=e=>{if(e.target.type==='checkbox')return;if(page==='bed'&&p.selected){const here=state.plates.trays[plate].find(i=>i.part===p.id)||state.plates.trays.flat().find(i=>i.part===p.id);if(here)return chooseItem(here.id)}selectPart(p)};
  el.querySelector('input').onchange=e=>{p.selected=e.target.checked;changed();if(p.selected)selectPart(p);else{drawList();drawInspector()}}
 })
}
function selectPart(p){
 if(!p)return;
 if(part?.id!==p.id){instance='';copyNo=1;holeId='';photoMode=false}
 part=p;selected=p.id;page='part';pickingFace=false;drawList();drawInspector();renderScene();summary()
}
function has3D(p){return !!(p?.geo||p?.path)}
function isPhoto(){
 return !!part&&page==='part'&&!pickingFace&&(photoMode||!has3D(part))
}
function showPicture(){
 if(!part||locked)return;
 page='part';pickingFace=false;photoMode=true;holeId='';
 drawList();drawInspector();renderScene();summary()
}
function show3D(){
 const p=part;
 if(!p||locked)return;
 if(has3D(p)){photoMode=false;selectPart(p);return}
 if(p.blocked)return modal('需要单件 STEP',note(p.blocked)+note('请核对装配后的几何，再导入对应的 STEP 文件。',false));
 if(!state.sw||!p.native)return modal('暂时无法转换原生零件',note('本机需要能打开此文件的 SOLIDWORKS。也可以导入该零件的 STEP / STP 或 STL 文件。',false));
 const count=picked().filter(a=>a.id!==p.id&&!a.path&&!a.blocked&&a.native).length;
 modal('准备交互 3D','<p><b>'+esc(p.name)+'</b></p>'+
  note('用本机 SOLIDWORKS 将任务副本转为 STEP。首次启动需要一些时间。预览先生成轻量网格，检查孔位时复用 STEP。',false)+
  (count?'<label class="cadChoice"><input type="checkbox" id="bulk3d"> 同时转换另外 '+count+' 款已勾选原生件，减少重复启动</label>':'')+
  note('仅打开可信来源的文件。原生文档可能包含宏。'),
  '信任并转换',()=>run('prepare3d',{id:p.id,selected:!!$('bulk3d')?.checked,trust:true}))
}
function showPhoto(p,empty){
 $('scene').style.visibility='hidden';$('sceneHelp').hidden=true;empty.hidden=false;
 $('top').disabled=$('reset').disabled=true;
 const raw=!has3D(p),key=job.key,cut=currentCut(p);
 if(raw)view?.clear();
 $('sceneLabel').textContent=p.native?'SW 保存的图片 · 配置和朝向请在交互 3D 中核对':'静态快照 · 切换到交互 3D 可旋转';
 empty.innerHTML='<div class="photo"><span id="photoMsg">正在读取图片…</span><img id="savedImage" draggable="false" alt="'+esc(p.name)+' 的静态预览" hidden></div>'+
  (raw?'<div class="photoActions">'+(job.roots.length&&!job.instances?btn('readassembly','读取 SW 装配实例','dark'):'')+btn('readone','查看交互 3D','soft')+'</div>':'');
 const img=$('savedImage'),line=$('photoMsg');
 const valid=()=>img.isConnected&&job?.key===key&&p===part&&isPhoto();
 img.onload=()=>{if(valid()){img.hidden=false;line.hidden=true}};
 const fallback=async()=>{
  if(!valid())return;
  img.onerror=null;
  if(raw||!view){line.textContent=raw?'没有可用的 SW 图片。点击「交互 3D」查看转换选项。':'无法生成快照，请重试交互 3D。';return}
  $('sceneLabel').textContent=(cut?'已镂空模型快照':'模型快照')+' · 切换到交互 3D 可旋转';
  img.parentElement.classList.add('model');line.textContent='正在生成模型快照…';
  try{
   const loading=view.part(p,'',cut?cutURL(cut):p.geo?'':'draft/'+key+'/'+p.id);
   view.setDown(p.geo?downKey()||'-Z':'-Z');
   await loading;
   if(valid())img.src=view.snapshot()
  }catch(e){if(valid())line.textContent=e.message}
 };
 if(p.native&&!cut){img.onerror=fallback;img.src='preview/'+key+'/'+p.id}else fallback();
 bind('readassembly',native);bind('readone',show3D)
}
function renderScene(){
 drawViewportBar();
 const bed=page==='bed'&&!pickingFace,empty=$('sceneEmpty');
 empty.hidden=true;empty.replaceChildren();$('scene').style.visibility='visible';$('sceneHelp').hidden=false;
 $('top').disabled=$('reset').disabled=false;
 $('sceneHelp').textContent=pickingFace?'点击模型外侧面贴床　·　拖动查看背面　·　Esc 退出':bed?'点击模型选中单件　·　拖动旋转视角　·　滚轮缩放':'点击孔口定位　·　拖动旋转　·　滚轮缩放';
 $('sceneLabel').textContent='';
 view?.setFaceMode(false,null,null);
 if(renderSafetyMap())return;
 if(bed){
  const pp=state.plates,items=pp.trays[plate],model=state.machines[job.settings.machine];
  const [x0,x1,y1]=pp.limits;
  const zoneLabel=model.exclude.length?'红色禁区':x0>0||x1<model.bed[0]||y1<model.bed[1]?'斜纹不可达':'';
  $('sceneLabel').textContent=job.settings.machine+' · '+toolLabel(job.settings)+' Ø'+jobDiameter()+' mm　·　间距 '+job.settings.gap+' mm　·　'+(pp.nested?'套排 '+pp.nested+' 件':zoneLabel||'补偿后预览');
  view?.bed(items,pp.limits,job.settings.machine,instance,model)
 }else if(part){
  if(isPhoto()){showPhoto(part,empty);return}
  if(!view){$('sceneLabel').textContent='三维视图不可用，请检查 WebView2 或切换到图片。';return}
  if(part.geo){
   const k=downKey(),message=checkFace(k);
   $('sceneLabel').textContent=pickingFace?'选择原始模型的贴床面':message||(k?'原始孔径 · '+faceText(k)+' 朝下':'原始几何 · 实际朝向请看整盘');
   const cut=currentCut(part);
   if(cut)$('sceneLabel').textContent='已镂空 '+cut.report.count+' 孔 · 含已设孔补偿'+(k?' · '+faceText(k)+' 朝下':'');
   view?.part(part,pickingFace?'':holeId,cut?cutURL(cut):'');
   view?.setDown(pickingFace?'-Z':k||'-Z');
   view?.setFaceMode(pickingFace,placeFace,k||null)
  }else if(part.path){
   $('sceneLabel').textContent='快速预览 · 尚未检查孔洞';
   $('sceneHelp').textContent='拖动旋转　·　滚轮缩放　·　右侧可分析当前零件';
   view?.part(part,'','draft/'+job.key+'/'+part.id)
  }
 }else{view?.clear();$('sceneLabel').textContent='请读取装配实例或导入零件'}
}
function summary(){
 let p=picked(),q=p.reduce((s,a)=>s+a.qty,0),n=p.reduce((s,a)=>s+a.qty*(a.geo?.holes.filter(h=>h.delta).length||0),0);
 $('summary').innerHTML='<b>'+p.length+' 款 / '+q+' 件</b><span>扩孔 '+n+' 段</span><span>'+(state.plates?state.plates.trays.length+' 盘':'待排盘')+'</span>'+(dirty?'<span>有修改</span>':'');
 $('result').hidden=!state.result;updateAnalysisButton(p);massButton(p);
 $('projectExport').disabled=!state.plates;$('pathReview').disabled=!state.plates||onJob().level!=='slice';$('tray').disabled=!state.plates;$('plan').disabled=!q;$('notices').textContent='核对提示 ('+warnings().length+')'
}
function warnings(){
 if(!job)return [];
 const manual=job.parts.filter(p=>failureOf(p)&&!p.selected);
 const output=eligibility(job.settings.machine,jobDiameter());
 return Array.from(new Set([...(output.level==='slice'?[]:[output.reason]),...(manual.length?['待手动 '+manual.length+' 款未参与排盘，未包含在本次导出中。']:[]),...(job.warnings||[]),...(state.plates?.nested?['已在大件空位内套排 '+state.plates.nested+' 件。请复核首层、支撑与 Brim。可在排盘设置中关闭套排。']:[]),...picked().flatMap(p=>[...(p.geo?.warnings||[]).map(s=>p.name+' · '+s),...(p.material_conflict?[p.name+' · '+p.material_conflict]:[]),...(failureOf(p)?[p.name+' · '+failureOf(p)]:[]),...(p.similar&&p.similar!==p.id?[p.name+' 存在相同网格，请检查用量。']:[])]),...(state.plates?.warnings||[]),...(state.plates?.trays.flat().map(it=>{const f=state.plates.faces?.[it.part]?.[flip(it.face)];return !it.rotation[0]&&!it.rotation[1]&&f&&(!f.flat||f.stable===false)?it.name+' 选定的贴床面接触有限，请复核支撑。':''}).filter(Boolean)||[])]))
}
function label(t,id,list,v){return '<label>'+t+'<select id="'+id+'">'+options(list,v)+'</select></label>'}
function range(t,id,v,m=0,M=100){return '<label>'+t+'<input id="'+id+'" type="number" min="'+m+'" max="'+M+'" step="1" value="'+v+'"></label>'}
function field(id,fn){$(id).onchange=e=>{let b=e.target;if(!b.checkValidity()||b.value===''){b.value=b.defaultValue;msg('请输入范围内的整数');return}fn(b.value)}}
function holeSize(h,d=0){
 return h.d?'Ø'+Number((h.d+d).toFixed(3)):h.w?num(h.w+d)+' × '+num(h.h+d):'待核对'
}
function holeChoices(h){
 const list={'0':'不补偿','0.3':'+0.30','0.4':'+0.40','0.5':'+0.50'};
 if(h.target!=null)list.current='手动 Ø'+h.target;
 if(h.editable&&h.d>0)list.manual='手动改孔径…';
 return options(list,h.target!=null?'current':h.delta||0)
}
function filletInfo(h){
 return (h.fillets||[]).map(f=>(f.side>0?'正向':'反向')+(f.kind==='rim'?'孔口':h.kind==='counterbore'?'台阶':'孔底')+' R'+num(f.r)).join(' / ')
}
function filletChoice(h,count=1){
 if(!count||h&&!h.fillets?.length)return '';
 const keep=h?.keepFillet!==false;
 return '<fieldset id="roundChoice"><legend>改径后是否保留圆角？</legend><small>'+esc(h?filletInfo(h):'涉及 '+count+' 段圆角孔，已手动指定孔径的保持原设置')+'</small><div class="roundRadios">'+
 '<label><input type="radio" name="rim" id="keepRim" '+(keep?'checked':'')+'>保留原半径</label>'+
 '<label><input type="radio" name="rim" id="dropRim" '+(keep?'':'checked')+'>去除圆角</label></div></fieldset>'
}
function chooseOffset(h,value,el){
 if(!value||!h.fillets?.length)return setHole(h,value);
 el.value=h.target!=null?'current':String(h.delta||0);
 modal('圆角孔补偿','<p>'+esc(h.id.split('-')[0])+'　'+holeSize(h)+' → '+holeSize(h,value)+' mm</p>'+filletChoice(h),'应用补偿',()=>setHole(h,value,null,$('keepRim').checked))
}
const roundedSuggestions=hs=>hs.filter(h=>h.target==null&&h.editable&&h.suggest&&h.fillets?.length).length;
function setHole(h,delta,target,keep=true){
 if(delta&&h.fillets?.length)h.keepFillet=keep;
 else delete h.keepFillet;
 if(target==null)delete h.target;else h.target=target;
 h.delta=delta;holeId=h.id;pickingFace=false;photoMode=false;
 changed();drawInspector();renderScene();
 $('info'+h.id)?.previousElementSibling?.scrollIntoView({block:'nearest'})
}
function editDiameter(h){
 const d=+h.d.toFixed(6),current=h.target??(h.delta?+(d+h.delta).toFixed(3):'');
 // In older jobs the reported edge may be another adjustable step in the bore.
 const stepped=h.group&&part.geo.holes.some(other=>other!==h&&other.group===h.group);
 const title=h.id.split('-')[0]+' · '+(kindName[h.kind]||h.kind);
 modal('手动改孔径','<p class="diameterPart">'+esc(part.name)+'　·　'+esc(title)+'　·　深 '+num(h.depth)+' mm</p>'+
  '<div class="diameterRow"><div><small>原孔径</small><b>Ø'+d+' mm</b></div><span>→</span><label>目标孔径 (mm)<input id="holeTarget" type="number" inputmode="decimal" min="0" step="0.001" required placeholder="输入最终直径" value="'+current+'"></label></div>'+
  '<div id="diaHint" aria-live="polite"></div>'+filletChoice(h)+
  note('输入扩孔后的最终直径，替换当前补偿。'+(part.qty>1?'同款 '+part.qty+' 件会一起修改。':'')+'请核对螺纹底孔、通孔或嵌件的实际用途。排盘时校验几何。',false),
  '应用孔径',()=>{
   if(!validate()){input.focus();return false}
   const target=input.valueAsNumber;
   setHole(h,+(target-d).toFixed(6),target,$('keepRim')?.checked!==false)
  });
 const input=$('holeTarget');
 function validate(){
  const target=input.valueAsNumber,delta=+(target-d).toFixed(6),wall=stepped||$('dropRim')?.checked||h.wall==null?null:h.wall-delta/2;
  const problem=!Number.isFinite(target)?'请输入目标孔径，单位 mm。':target<=d?'仅支持扩孔，目标直径须大于 '+d+' mm。':+target.toFixed(3)!==target?'最多输入 3 位小数。':wall!=null&&wall<=.0001?'预计会穿透孔口边缘，请减小目标孔径。':'';
  $('diaHint').textContent=problem||'直径增加 '+delta+' mm'+(stepped?'　·　排盘时会一并检查同轴台阶和余边':wall==null?'':'　·　预计孔口余边 '+num(wall)+' mm'+(wall<1?'，请复核壁厚':''));
  $('diaHint').className=problem||wall!=null&&wall<1?'caution':'';
  $('yes').disabled=!!problem;
  return !problem
 }
 input.oninput=validate;input.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();$('yes').click()}};
 if($('roundChoice'))$('roundChoice').onchange=validate;
 validate();input.focus();input.select()
}
function drawInspector(){
 ensureInstance();stageTools();refreshReviews();
 const p=part,geo=p?.geo,holes=geo?.holes||[],done=holes.filter(h=>h.delta).length;
 const groupCount=new Set(holes.map(h=>h.group||h.id)).size;
 const label=geo?groupCount+' 孔位 · '+holes.length+' 段':'等待分析';
 const wrap=$('details'),prior=wrap.dataset.part===p?.id?wrap.scrollTop:0;
 wrap.dataset.part=p?.id||'';
 $('heading').innerHTML='<div class="row"><h3>孔洞检查</h3><span class="tag right '+(!geo||p.error?'warn':'')+'">'+(p?.error?'需复核':label)+'</span></div>'+
 (p?'<b class="cut" title="'+esc(p.name)+'">'+esc(p.name)+'</b><small class="cut">'+esc([geo?.size?.map(num).join(' × ')+(geo?' mm':''),partMat(p)].filter((s,i)=>i||geo).join(' · '))+'</small>':'');
 $('holeActions').innerHTML='';$('holeFoot').innerHTML='';
 if(!p){wrap.innerHTML='<p class="empty">在左侧选择零件</p>';return}
 if(!geo||p.error){
  wrap.innerHTML=note(p.error||(p.path?'已载入几何。分析当前零件后可查看孔径和补偿建议。':'可切换到「交互 3D」预览，或直接转换并分析孔位。'),!!p.error)+
  btn('inspectOne',p.error&&!p.selected?'重试分析，成功后加入已选':p.error?'重试分析':p.path?'分析当前零件':'转换并分析','soft')+note(p.reason,false);
  bind('inspectOne',()=>analyze(p.id,true));return
 }
 $('holeActions').innerHTML='<div class="row">'+btn('adopt','本件采用建议','soft')+btn('none','本件清零')+'</div>'+
 '<small>按直径或总宽增加 · '+done+' 段已补偿</small>';
 $('adopt').disabled=!holes.some(h=>h.editable&&h.suggest&&h.target==null);$('none').disabled=!done;
 $('adopt').title='采用各孔建议，保留手动指定的孔径';$('none').title='清除本件所有补偿和手动孔径';
 bind('adopt',()=>{
  const count=roundedSuggestions(holes),commit=keep=>{applyHoles([p],true,keep);drawInspector();renderScene()};
  if(count)modal('采用孔径建议',filletChoice(null,count),'采用建议',()=>commit($('keepRim').checked));
  else commit(true)
 });bind('none',()=>{applyHoles([p],false);drawInspector();renderScene()});
 $('holeFoot').innerHTML='<small>'+(p.qty>1?'补偿应用于同款 '+p.qty+' 件':'点击孔号定位')+'</small>'+btn('inspectOne','重新检查','flat');
 bind('inspectOne',()=>analyze(p.id,true));
 const notices=[...geo.warnings,...(p.faceError?[p.faceError]:[])];
 const counts={};for(const h of holes)counts[h.group]=(counts[h.group]||0)+1;
 const display=[...holes].sort((a,b)=>(a.group||a.id).localeCompare(b.group||b.id,'en',{numeric:true}));
 wrap.innerHTML=(p.plan_error?note('上次排盘失败 · '+p.plan_error)+btn('retryPlan',p.selected?'重试排盘':'加入已选并重试排盘','soft'):'')+(holes.length?display.map(h=>{
  const numId=h.id.split('-')[0],sz=holeSize(h),target=h.delta?' → '+holeSize(h,h.delta):'';
  const group=h.group&&counts[h.group]>1?h.group+' · ':'';
  return '<div class="hole" data-h="'+esc(h.id)+'" title="'+esc(h.note)+'"><button class="holeLink" type="button"><div><code>'+esc(numId)+'</code> '+esc(kindName[h.kind]||h.kind)+(h.fillets?.length?' · 圆角':'')+'</div><b>'+esc(sz)+'<em>'+esc(target)+'</em></b><small>'+esc(group)+'深 '+num(h.depth)+' · '+(h.editable&&h.suggest?'建议 +'+Number(h.suggest).toFixed(2):'需复核')+'</small></button><select aria-label="'+esc(numId)+' 孔径补偿" '+(h.editable?'':'disabled')+'>'+holeChoices(h)+'</select></div><div class="holeNote" id="info'+esc(h.id)+'" hidden></div>'
 }).join(''):'<p class="empty">'+(p.path?.toLowerCase().endsWith('.stl')?'STL 只能校验网格，请用单实体 STEP 识别孔洞。':'未识别到规则孔位，请核对模型。')+'</p>')+
 notices.map(x=>note(x)).join('');
 bind('retryPlan',()=>{if(!p.selected){p.selected=true;changed();drawList();drawInspector()}checkSelection(true)});
 wrap.querySelectorAll('.hole').forEach(el=>{
  const h=holes.find(a=>a.id===el.dataset.h);
  el.onclick=e=>{if(!e.target.closest('select'))focusHole(h.id,false)};
  el.querySelector('select').onchange=e=>{
   if(e.target.value==='manual'){
    e.target.value=h.target!=null?'current':String(h.delta||0);
    editDiameter(h);return
   }
   if(e.target.value!=='current')chooseOffset(h,+e.target.value,e.target)
  }
 });
 if(holeId&&holes.some(h=>h.id===holeId))focusHole(holeId,false,true);
 wrap.scrollTop=prior
}
function focusHole(id,scroll,pass=false){
 if(!pass&&reviewMode!=='holes')showReview('holes');
 if(!id||!part?.geo?.holes.some(h=>h.id===id))return;
 holeId=id;
 const changedMode=!pass&&(page==='bed'||pickingFace||isPhoto());
 if(changedMode){pickingFace=false;photoMode=false;page='part';drawList();renderScene()}
 $('details').querySelectorAll('.hole').forEach(el=>{
  const on=id===el.dataset.h;el.classList.toggle('active',on);
  const info=$('info'+el.dataset.h);info.hidden=!on;
  if(on){
   const h=part.geo.holes.find(h=>h.id===id);
   info.innerHTML=(h.fillets?.length?'<div class="rimInfo">'+esc(filletInfo(h))+(h.delta?' · '+(h.keepFillet===false?'去除圆角':'保留原半径'):'')+'</div>':'')+note('目标 '+holeSize(h,h.delta||0)+' mm · '+h.note+(h.wall!=null?'　原孔口余边约 '+num(h.wall)+' mm':''),h.kind==='insert'||!h.editable);
  }
 });
 // Reveal the selected hole and its warning after the previous note collapses.
 if(!pass){
  if(scroll)$('details').querySelector('.hole.active')?.scrollIntoView({block:'nearest'});
  $('info'+id)?.scrollIntoView({block:'nearest'})
 }
 if(!pass&&!scroll&&!changedMode)view?.highlight(id)
}
function applyHoles(ps,yes,keep=true){
 for(const p of ps)for(const h of p.geo?.holes||[]){
  if(yes&&h.target!=null)continue;
  delete h.target;h.delta=yes&&h.editable?h.suggest||0:0;
  if(h.delta&&h.fillets?.length)h.keepFillet=keep;else delete h.keepFillet
 }
 changed();
 view?.queue()
}
function currentItem(){
 return state.plates?.trays.flat().find(i=>i.id===instance&&i.part===part?.id)
}
const flip=k=>k?.startsWith('-')?k.slice(1):'-'+k;
const sides={'-Z':'底面',Z:'顶面','-X':'左面',X:'右面','-Y':'前面',Y:'后面'};
function currentPose(){
 const inst=currentItem();
 return inst||part?.poses?.[String(copyNo)]||{face:part?.orientation||'auto',rotation:[0,0,0]}
}
function downKey(){
 const p=currentPose();
 if(p.rotation[0]%360||p.rotation[1]%360)return '';
 if(p.face==='auto')return Object.entries(faceData()||{}).find(([,f])=>f.recommended)?.[0]||'';
 return flip(p.face)
}
function faceData(){return state.plates?.faces?.[part?.id]||currentCut(part)?.faces||part?.faces}
function faceText(k){return sides[k]+' '+(k[0]==='-'?k:'+'+k)}
function checkFace(k){
 const f=faceData()?.[k];
 return !f?'':!f.flat?'此方向只有点或线接触，建议换面或核对支撑。':f.stable===false?'重心投影靠近或超出支承区域，请核对支撑。':''
}
function turnMode(on){
 if(on&&(!part?.geo||part.error))return msg('先分析当前零件，才可以选择贴床面。');
 pickingFace=!!on;
 if(on){holeId='';photoMode=false}
 drawInspector();renderScene();if(on)view?.reset()
}
function ensureInstance(){
 const it=currentItem();
 if(it){copyNo=it.copy;return}
 copyNo=Math.max(1,Math.min(copyNo,part?.qty||1,300));
 instance=part?part.id+'_'+copyNo:''
}
function stageTools(){
 const p=part;
 $('native').hidden=!job.roots.length;
 $('partTools').innerHTML=p?'<label class="inlineCheck"><input type="checkbox" id="chosen" '+(p.selected?'checked':'')+'>打印</label>'+
 range('数量','qty',p.qty,1,300)+range('填充 %','fill',p.infill)+label('支撑','support',support,p.support)+
 btn('source','零件信息','flat'):'<small>请选择零件</small>';
 if(!p)return;
 field('qty',v=>{p.qty=+v;changed();ensureInstance();drawList();renderScene()});
 field('fill',v=>{p.infill=+v;changed()});
 field('support',v=>{p.support=v;changed()});
 if(onJob().level==='geometry'){
  $('support').disabled=$('fill').disabled=true;
  $('support').title=$('fill').title='当前仅导出 STL，无填充或支撑设置。'
 }
 $('chosen').onchange=e=>{p.selected=e.target.checked;changed();drawList();stageTools()};
 bind('source',()=>modal('零件信息','<h3>'+esc(p.name)+'</h3>'+note([p.source,p.native!==p.source?p.native:'',p.config].filter(Boolean).join(' · '),false)+note([p.reason,p.note,partMat(p),p.material_bom?'清单材质 '+p.material_bom:'','数量依据 · '+p.qty_source].filter(Boolean).join('　'),false)+(p.material_conflict?note(p.material_conflict):'')+(p.geo?.warnings||[]).map(x=>note(x)).join('')+(failureOf(p)?note(failureOf(p)):'')));
}
function showTray(){
 if(!state.plates)return;
 const trays=state.plates.trays,all=trays.flat();
 const item=currentItem()||all.find(i=>i.part===selected)||all[0];
 pickingFace=false;page='bed';instance=item.id;plate=trays.findIndex(t=>t.includes(item));chooseItem(item.id,true)
}
function chooseItem(id,force=false){
 if(!state.plates)return;
 const i=state.plates.trays.findIndex(t=>t.some(a=>a.id===id));if(i<0)return;
 const newView=force||plate!==i||page!=='bed'||pickingFace;
 instance=id;plate=i;page='bed';pickingFace=false;photoMode=false;holeId='';
 const it=state.plates.trays[i].find(a=>a.id===id);
 part=job.parts.find(p=>p.id===it.part);selected=part.id;copyNo=it.copy;
 drawList();drawInspector();summary();
 if(newView)renderScene();else{drawViewportBar();view?.selectBed(instance)}
 const selectedRow=$('list').querySelector('.sel');if(selectedRow)selectedRow.scrollIntoView({block:'nearest'})
}
function drawViewportBar(){
 const bed=page==='bed'&&!pickingFace,p=part;
 const activeMode=bed?'tray':isPhoto()?'picture':'piece';
 for(const id of ['picture','piece','tray']){
  $(id).classList.toggle('current',id===activeMode);
  $(id).setAttribute('aria-pressed',String(id===activeMode))
 }
 $('picture').disabled=$('piece').disabled=!p;$('tray').disabled=!state.plates;
 $('downTool').disabled=!p?.geo||!!p.error;
 $('downTool').classList.toggle('selecting',pickingFace);
 $('downTool').setAttribute('aria-pressed',pickingFace?'true':'false');
 $('angles').disabled=!currentItem();$('angles').title=currentItem()?'输入当前这一件的旋转角度':'排盘后可微调任一件的旋转角度';
 $('which').hidden=!bed;
 if(bed){
  $('which').innerHTML=options(state.plates.trays.map((t,i)=>'第 '+(i+1)+' 盘 · '+t.length+' 件'),plate);
  $('which').onchange=e=>chooseItem(state.plates.trays[+e.target.value][0].id)
 }
 const active=$('activePart');
 if(!p){active.innerHTML='';$('faceStrip').hidden=true;return}
 const pose=currentPose(),down=downKey(),it=currentItem();
 const title=it?.name||p.name;
 const copyList=Object.fromEntries(Array.from({length:Math.min(p.qty,300)},(_,i)=>[i+1,'第 '+(i+1)+' 件']));
 const instSelect=bed?'<select id="instance" aria-label="选择盘中打印件">'+options(Object.fromEntries(state.plates.trays[plate].map(i=>[i.id,i.name])),instance)+'</select>':
 '<b class="cut" title="'+esc(title)+'">'+esc(title)+'</b>'+(p.qty>1?'<select id="copyNo" aria-label="选择第几件">'+options(copyList,copyNo)+'</select>':'');
 const info=down?(pose.face==='auto'?'自动 · ':'')+faceText(down)+' 朝下':pose.face==='auto'?'排盘时自动评估':'自定义角度';
 active.innerHTML=instSelect+(p.geo?'<small id="downStatus" title="'+esc(checkFace(down))+'" class="'+(checkFace(down)?'risk':'')+'">'+esc(info)+'</small>':'');
 if($('instance'))$('instance').onchange=e=>chooseItem(e.target.value);
 if($('copyNo'))$('copyNo').onchange=e=>{copyNo=+e.target.value;instance=p.id+'_'+copyNo;const j=state.plates?.trays.findIndex(t=>t.some(i=>i.id===instance));if(j>=0)plate=j;renderScene()};
 const strip=$('faceStrip');
 strip.hidden=!p.geo||!!p.error;
 if(strip.hidden){strip.replaceChildren();return}
 strip.innerHTML=Object.entries(sides).map(([k,title])=>{
  const f=faceData()?.[k],risk=checkFace(k);
  const area=f?f.flat?(f.area<1?num(f.area):Math.round(f.area))+' mm²':f.contact==='edge'?'线接触':'点接触':'朝下';
  const description=f?['接触面积 '+num(f.area)+' mm²','支承跨度 '+f.span.map(num).join(' × ')+' mm','高度 '+num(f.height)+' mm',f.recommended?'建议优先核对这个面':'',risk].filter(Boolean).join(' · '):'';
  const outline=f?.outline?'<svg viewBox="0 0 100 70" aria-hidden="true"><path fill-rule="evenodd" '+(f.flat?'fill="currentColor"':'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"')+' d="'+esc(f.outline)+'"/></svg>':'';
  return '<button data-down="'+k+'" title="'+esc(faceText(k)+' 朝下　'+description)+'" aria-pressed="'+(down===k)+'" class="'+(down===k?'on ':'')+(risk?'risk':'')+'">'+outline+'<span>'+title+(f?.recommended?'<i>荐</i>':'')+'<small>'+esc(area)+'</small></span></button>'
 }).join('');
 strip.querySelectorAll('[data-down]').forEach(b=>{
  b.onclick=()=>placeFace(b.dataset.down);
  b.onmouseenter=()=>{if(pickingFace)view?.hoverFace(b.dataset.down)};
  b.onmouseleave=()=>{if(pickingFace)view?.hoverFace(null)}
 })
}
function placeFace(k){
 if(locked||!sides[k]||!part?.geo||part.error)return;
 const it=currentItem();
 if(state.plates&&!it)return msg('当前零件没有排入打印盘。请先勾选或重新排盘。');
 run('rotate',{id:it?.id,part:part.id,copy:copyNo,beforePlan:!it,face:flip(k),rotation:[0,0,0]})
}
function fineTune(){
 const it=currentItem();if(!it)return;
 modal('微调角度 · 仅当前件','<p>'+esc(it.name)+'</p>'+label('基准朝向','baseFace',faces,it.face)+
 '<div class="anglegrid">'+['X','Y','Z'].map((ax,i)=>'<label>'+ax+' 轴 (°)<input type="number" id="angle'+i+'" step="any" min="-360" max="360" value="'+it.rotation[i]+'" required><button type="button" data-inc="'+i+'">+90°</button></label>').join('')+'</div>'+
 note('按 X、Y、Z 顺序旋转并贴床。任意角度请复核首层接触和支撑。',false),'应用到这一件',()=>{
  const axes=[0,1,2].map(i=>$('angle'+i));
  for(const a of axes)if(!a.reportValidity())return false;
  run('rotate',{id:it.id,face:$('baseFace').value,rotation:axes.map(a=>a.valueAsNumber)})
 });
 $('baseFace').onchange=()=>[0,1,2].forEach(i=>$('angle'+i).value=0);
 $('modal').querySelectorAll('[data-inc]').forEach(e=>e.onclick=()=>{const a=$('angle'+e.dataset.inc);a.value=(Number(a.value)+90)%360})
}
