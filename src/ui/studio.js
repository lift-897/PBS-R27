'use strict';
// Tools use job-scoped state. Only explicit confirmation commits a cut or an object override.
let reviewMode='holes';
const riskLabels={low:'低风险',medium:'需留意',high:'较高风险'};
const shapes={slot:'长槽',ellipse:'椭圆',circle:'圆',hexagon:'正六边形',triangle:'正三角形'};
const cutURL=c=>'cut/'+encodeURIComponent(c.key)+'/'+encodeURIComponent(c.token);
function currentCut(p){
 const c=p?.cut;
 if(!c||c.signature!==p.signature||!p.geo)return null;
 const edits=p.geo.holes.filter(h=>h.delta||h.target!=null).map(h=>[h.id,h.delta||0,h.target??null]);
 return JSON.stringify(c.edits)===JSON.stringify(edits)?c:null
}
function repairButtons(p){
 if(!failureOf(p))return '';
 const key=esc(p.id);
 return '<div class="repairRow">'+(p.bodyCount>1?'<small>共 '+Number(p.bodyCount)+' 个实体</small><button data-repair="merge" data-key="'+key+'" class="soft" title="相交时求并集，分离时保留相对位置">合为一件</button><button data-repair="split" data-key="'+key+'" class="soft" title="各实体分别分析，保留原数量">分开分析</button>':'')+'<button data-repair="handoff" data-key="'+key+'">送到 Bambu Studio ↗</button></div>'
}
function bindRepairs(root,after){
 root.querySelectorAll('[data-repair]').forEach(el=>el.onclick=()=>{
  const id=el.dataset.key,mode=el.dataset.repair;
  if(mode==='handoff')return handoff([id]);
  run('recover',{id,mode},after)
 })
}
function handoff(ids){
 const native=job.parts.some(p=>ids.includes(p.id)&&!p.path&&p.native&&!p.blocked);
 if(native&&!confirm('需要调用本机 SOLIDWORKS 转换。原生文件可能含宏，请确认来源可信。'))return;
 run('handoff',{id:ids[0],ids,trust:native})
}
function showHandoff(res){
 if(!res)return;
 const failures=(res.failed||[]).map(f=>note(f.name+' · '+f.reason)).join('');
 modal(res.launched?'已请求 Bambu Studio 打开副本':res.files?.length?'已导出模型副本':'未生成可用模型',
  '<p>'+esc(res.message)+'</p>'+(res.folder?note(res.folder,false):'')+
  (res.files?.length?'<ul class="pendingList">'+res.files.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>':'')+failures,
  res.folder?'打开输出目录':'关闭',()=>{if(res.folder)openDir(res.folder)})
}
function showReview(mode){
 if(locked)return;
 reviewMode=mode;refreshReviews();
 if(mode==='risk'&&!state.plates&&part?.geo&&!part.error)preflight()
}
function refreshReviews(){
 const p=part,hasError=p&&failureOf(p),tools=$('exceptionTools'),active=currentCut(p);
 $('cutTool').disabled=!p||(!p.cut&&(!p.geo||!!p.error));
 $('cutTool').textContent=p?.cut?'修改镂空':'一键镂空';
 $('cutTool').title=p?.geo?'设置图形、圆角和间距，先预览再应用':'请先分析 STEP 或原生零件';
 tools.hidden=!hasError;
 tools.innerHTML=hasError?repairButtons(p):'';
 if(hasError)bindRepairs(tools,false);
 const banner=$('cutInfo');
 banner.hidden=!p?.cut;
 banner.innerHTML=p?.cut?'<div class="row"><span>'+(active?'已镂空 '+active.report.count+' 孔 · 去除 '+num(active.report.removedPct)+'% 体积':'孔位或几何已改，请重新计算镂空')+'</span><button class="flat right" id="undoCut">撤销镂空</button></div>':'';
 banner.classList.toggle('invalid',!!p?.cut&&!active);
 bind('undoCut',()=>run('cutClear',{id:p.id}));
 const r=state.plates?.risks?.[p?.id],risk=reviewMode==='risk';
 $('holesTab').setAttribute('aria-pressed',String(!risk));
 $('riskTab').setAttribute('aria-pressed',String(risk));
 $('riskDot').textContent=r?(r.enabled?'✓':riskLabels[r.level]||''):'';
 $('riskDot').className=r?.enabled?'ok':r?.level||'';
 document.querySelector('.inspector').classList.toggle('riskMode',risk);
 $('riskPanel').hidden=!risk;
 if(risk)drawRisk(p,r)
}
bind('holesTab',()=>showReview('holes'));bind('riskTab',()=>showReview('risk'));
function riskInfo(r){
 const opt=job.settings,pr=state.profiles[opt.machine];
 const machine=opt.machine+(opt.machine==='H2S'?' · 单喷嘴':opt.nozzle===1?' · 左喷嘴':' · 右喷嘴');
 return '<div class="row"><b class="level '+esc(r.level)+'">'+esc(riskLabels[r.level]||'需复核')+'</b><small>'+machine+'</small></div>'+
  '<small>'+esc(pr.material)+' · '+esc(pr.bed)+'</small>'+
  '<div class="riskNumbers"><span>贴床面积<b>'+num(r.area)+' mm²</b></span><span>高度<b>'+num(r.height)+' mm</b></span></div>'+
  (r.reasons||[]).map(x=>note(x,r.level!=='low')).join('')+
  '<h3>本款参数</h3>'+(r.changes.length?'<ul>'+r.changes.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>':note('当前没有可自动调整的逐件参数。',false))
}
function riskTips(r){
 return '<h3>打印前复核</h3><ul>'+[...new Set([...(r.tips||[]),'核对实际打印板，清洁板面，检查热床调平和耗材干燥情况。'])].map(t=>'<li>'+esc(t)+'</li>').join('')+'</ul>'+
  '<small>参考拓竹 Wiki《3D 打印炒面问题排查与解决方案》。评级按几何和模板估算，无法检测实际粘附力。</small>'
}
function drawRisk(p,r){
 const panel=$('riskPanel');
 panel.innerHTML='<b class="cut riskTitle">'+esc(p?.name||'请选择零件')+'</b>';
 if(!p?.geo||p.error){panel.innerHTML+=note('需先分析当前零件，确认模型可用。',false);return}
 const placed=state.plates?.risks?.[p.id];
 if(!r){
  panel.innerHTML+=note('先按当前朝向初评。自动排盘后会按实际贴床面和同款各副本重新核对。',false)+btn('assessNow','评估当前零件','soft');
  bind('assessNow',preflight);return
 }
 panel.innerHTML+=riskInfo(r)+(placed?(r.changes.length?btn('guardOne',r.enabled?'撤销本款调整':'仅对本款采用建议',r.enabled?'soft':'primary'):'')+
  '<small>按本盘方案中的同款 '+p.qty+' 件应用。重排或旋转后重新核对。</small>'+btn('reviewAll','查看全部已排零件','flat'):
  note('初评仅供参考。排盘后才会询问是否修改参数。',false))+riskTips(r);
 bind('guardOne',()=>{
  const ids=enabledGuards().filter(id=>id!==p.id);if(!r.enabled)ids.push(p.id);
  run('guard',{guardIds:ids})
 });
 bind('reviewAll',()=>guardDialog(false))
}
async function preflight(){
 if(locked||!part)return;
 const p=part;locked=true;busy('检查贴床与悬垂');
 try{
  await req('risk',{...snapshot(),id:p.id});await waitDone();
  const data=await req('state');if(part===p&&reviewMode==='risk')drawRisk(p,data.toolResult)
 }catch(e){$('riskPanel').innerHTML=note(e.message)}
 finally{locked=false;$('working').hidden=true}
}
function enabledGuards(){
 return Object.entries(state.plates?.risks||{}).filter(([,r])=>r.enabled).map(([id])=>id)
}
function guardExportNote(){
 const ids=enabledGuards();
 return ids.length?note('已应用防炒面参数 · '+job.parts.filter(p=>ids.includes(p.id)).map(p=>p.name).join('、'),false):''
}
function reviewAfterPlan(){
 const risks=Object.values(state.plates?.risks||{});
 if(!risks.length)return false;
 guardDialog(true);
 return true
}

// A preview is a validated temporary STL, never a modification to the source.
bind('cutTool',openCut);
const radiused=['slot','hexagon','triangle'];
const glyphs={
 slot:'<rect x="2" y="8" width="32" height="16" rx="5"/>',
 ellipse:'<ellipse cx="18" cy="16" rx="16" ry="9"/>',
 circle:'<circle cx="18" cy="16" r="12"/>',
 hexagon:'<path d="M11 4H25L32 16L25 28H11L4 16Z"/>',
 triangle:'<path d="M18 3 33 28H3Z"/>'
};
function openCut(){
 const p=part;
 if(locked||!p)return;
 if(!p.geo||p.error||!/\.(step|stp)$/i.test(p.path||'')){
  modal('需要单实体板件',note('请先分析单实体 STEP 或转换后的 SOLIDWORKS 零件。网格不能可靠辨别隐蔽槽和内腔，暂不自动镂空。'));return
 }
 const old=p.cut?.report?.config,chosen=old?.shapes||['hexagon'];
 const configInput=(id,title,min)=>'<label>'+title+'<input id="'+id+'" type="number" min="'+min+'" step="any" inputmode="decimal" placeholder="自动" value="'+esc(old?.[id]??'')+'"></label>';
 const picker=Object.entries(shapes).map(([key,label])=>'<label class="cutChoice"><input type="checkbox" name="pattern" value="'+key+'" '+(chosen.includes(key)?'checked':'')+'><svg viewBox="0 0 36 32" aria-hidden="true">'+glyphs[key]+'</svg>'+label+'</label>').join('');
 modal('一键镂空',
  '<div class="cutPart cut">'+esc(p.name)+' · 同款 '+p.qty+' 件</div>'+
  '<div class="cutBody"><div class="cutOptions"><fieldset id="cutInputs">'+
  '<h3>图形 <small>可多选，交替排布</small></h3><div class="patternGrid">'+picker+'</div>'+
  '<div class="row"><h3>尺寸 <small>mm</small></h3><button class="flat right" id="autoCut">恢复自动推荐</button></div>'+
  '<div class="cutDims">'+configInput('margin','最小留边',1.2)+configInput('gap','最小净距',1.2)+configInput('size','图形长径',2.4)+'</div>'+
  '<small>留空自动搜索。长槽与椭圆长宽比 2∶1，外沿、原孔和内部特征均需留边。</small>'+
  '<div id="fillets"><div class="row"><h3>圆角</h3><select class="right" id="cornerMode" aria-label="圆角模式"><option value="auto">一键圆角</option><option value="manual">分别指定半径</option><option value="off">不倒圆角</option></select></div>'+
  '<div id="radii" class="cutDims">'+radiused.map(k=>'<label id="radRow'+k+'">'+shapes[k]+' R<input type="number" step="any" min="0" placeholder="自动" id="rad'+k+'" value="'+esc(old?.fillet?.[k]??'')+'"></label>').join('')+'</div></div></fieldset>'+
  '<button class="soft" id="computeCut">计算推荐并预览</button>'+
  '<div id="cutSummary" aria-live="polite"></div></div>'+
  '<div class="cutCanvas"><div id="cutScene"></div><div class="row"><span id="cutLabel">原始模型</span><button class="right" id="cutReset">复位</button><button id="cutTop">俯视</button></div><small>拖动旋转 · 滚轮缩放</small></div></div>'+
  '<div id="cutWarning" class="note warn">仅适用于近等厚单实体板件。会在已设置的孔补偿后贯穿切除。请确认无受力、密封、配合或走线冲突。</div>',
  '应用到本款',()=>{if(!candidate||locked)return false;run('cutApply',{id:p.id,token:candidate.token})});
 const panel=$('cutInputs'),out=$('cutSummary'),button=$('computeCut'),mode=$('cornerMode'),apply=$('yes');
 let candidate=null,timeout=0,dead=false;
 apply.disabled=true;
 if(old)mode.value='manual';
 const selectedShapes=()=>[...panel.querySelectorAll('input[name="pattern"]:checked')].map(i=>i.value);
 const model=new ModelView($('cutScene'),()=>{});
 const close=()=>{dead=true;clearTimeout(timeout);model.dispose()};
 $('dialog').addEventListener('close',close,{once:true});
 bind('cutTop',()=>model.top());bind('cutReset',()=>model.reset());
 const original=()=>model.part({id:p.id,signature:p.signature,geo:{holes:[]}},'');
 original();
 function read(id){
  const input=$(id);
  if(!input.checkValidity())throw Error('请检查尺寸。留边与间距至少 1.2 mm，图形长径至少 2.4 mm。');
  return input.value===''?null:Number(input.value)
 }
 function config(){
  const keys=selectedShapes(),fillet=mode.value==='manual'?Object.fromEntries(keys.filter(k=>radiused.includes(k)).map(k=>[k,read('rad'+k)])):mode.value==='off'?0:'auto';
  return {shapes:keys,margin:read('margin'),gap:read('gap'),size:read('size'),fillet}
 }
 function invalidate(){
  candidate=null;apply.disabled=true;clearTimeout(timeout);
  const keys=selectedShapes();
  $('fillets').hidden=!keys.some(k=>radiused.includes(k));
  $('radii').hidden=mode.value!=='manual';
  for(const k of radiused)$('radRow'+k).hidden=!keys.includes(k);
  button.disabled=!keys.length;
  $('cutLabel').textContent='待计算 · 图中为修改前的状态';
  out.innerHTML=keys.length?'<small>修改参数后请重新计算。</small>':note('至少选择一种图形。')
 }
 function refresh(){
  invalidate();if(!button.disabled)timeout=setTimeout(compute,380)
 }
 panel.oninput=e=>{if(e.target.type==='number')invalidate();else refresh()};
 panel.addEventListener('keydown',e=>{if(e.key==='Enter'&&e.target.type==='number'){e.preventDefault();compute()}});
 bind('autoCut',()=>{
  for(const el of panel.querySelectorAll('input[type=number]'))el.value='';
  mode.value='auto';refresh()
 });
 async function compute(){
  clearTimeout(timeout);
  if(locked||dead||!$('dialog').open||!selectedShapes().length)return;
  apply.disabled=true;candidate=null;
  let cfg;
  try{cfg=config()}catch(e){out.innerHTML=note(e.message);return}
  panel.disabled=button.disabled=locked=true;
  $('cutLabel').textContent='计算中…';button.textContent='正在校验几何…';
  out.innerHTML='<small>正在避开原孔、内腔和外沿，校验实体及切片网格。</small>';
  try{
   await req('cutPreview',{...snapshot(),id:p.id,config:cfg});await waitDone();
   const draft=(await req('state')).toolResult;
   if(dead||!$('dialog').open)return;
   if(!draft||draft.key!==job.key||draft.part!==p.id)throw Error('预览已失效。');
   const r=draft.report;
   await model.part({id:p.id,geo:{holes:[]}},'',cutURL(draft));
   if(dead||!$('dialog').open)return;
   if(!model.items.length||model.message)throw Error(model.message||'预览模型加载失败');
   model.setDown('-'+r.axis);
   $('cutLabel').textContent='预览 · 尚未应用';
   for(const key of ['margin','gap','size'])$(key).placeholder='荐 '+num(r[key]);
   for(const key of radiused)$('rad'+key).placeholder='荐 '+num(r.radii[key]);
   const summary=Object.entries(r.counts).map(([k,n])=>shapes[k]+' × '+n+(r.radii[k]?' · R'+num(r.radii[k]):'')).join('　');
   out.innerHTML='<b>'+r.count+' 处镂空　去除 '+num(r.removedPct)+'% 体积</b><p>'+esc(summary)+'</p><small>留边 '+num(r.margin)+' · 净距 '+num(r.gap)+' · 长径 '+num(r.size)+' mm<br>实测最小侧壁距 '+num(r.clearance)+' mm · 板厚 '+num(r.thickness)+' mm</small>';
   $('cutWarning').textContent=(r.warnings||[]).join(' ');
   candidate=draft;apply.disabled=false
  }catch(e){
   if(dead||!$('dialog').open)return;
   out.innerHTML=note(e.message);$('cutLabel').textContent='未应用 · 原始模型';original()
  }finally{
   locked=false;panel.disabled=button.disabled=false;button.textContent='重新计算并预览'
  }
 }
 button.onclick=compute;refresh()
}
function guardDialog(first){
 const risks=state.plates?.risks;if(!risks)return;
 const rank={high:0,medium:1,low:2};
 const pp=job.parts.filter(p=>risks[p.id]).sort((a,b)=>rank[risks[a.id].level]-rank[risks[b.id].level]);
 const actionable=pp.filter(p=>risks[p.id].changes.length);
 const rows=pp.map(p=>{
  const r=risks[p.id],possible=r.changes.length>0;
  return '<li><label><input type="checkbox" data-guard="'+esc(p.id)+'" '+(possible?'':'disabled ')+(r.enabled||first&&possible?'checked':'')+'><b>'+esc(p.name)+' × '+p.qty+'</b><span class="level '+esc(r.level)+'">'+esc(riskLabels[r.level])+'</span></label>'+
    '<small>'+esc(r.reasons.join(' · ')||'未发现明显几何风险')+'</small>'+
    (possible?'<div class="alter">'+esc(r.changes.join(' · '))+'</div>':'')+
    (r.tips?.length?'<details><summary>人工复核</summary>'+esc(r.tips.join(' '))+'</details>':'')+'</li>'
 }).join('');
 const count=state.plates.orientationWarnings?.length,critical=pp.filter(p=>risks[p.id].level!=='low').length;
 const title=job.settings.machine+(job.settings.machine==='H2D'?(job.settings.nozzle===1?' 左喷嘴':' 右喷嘴'):' 单喷嘴');
 const advice=actionable.length?'是否仅调整勾选款的打印参数？':critical?'请复核提示，当前没有可自动调整的项目。':'未发现明显风险，建议保留当前打印参数。';
 modal('防炒面检查 · '+title,
   '<p>已排 '+state.plates.trays.length+' 盘，共 '+pp.length+' 款。'+(state.plates.nested?'已将 '+state.plates.nested+' 件放入大件空位，请复核支撑和 Brim。':'')+advice+'</p>'+
   (count?note('有 '+count+' 条朝向提醒，请查看「核对提示」。'):'')+
   '<ul class="guardList">'+rows+'</ul>'+note(actionable.length?'按当前摆放估算，不改变全局工艺和擦料塔。重新排盘或旋转会重置本次调整。':'几何检查无法判断实际粘附力。打印前请核对打印板、调平和耗材状态。',false),
   actionable.length?'应用勾选项':'沿用原参数，继续',()=>{if(actionable.length)run('guard',{guardIds:[...document.querySelectorAll('#modal [data-guard]:checked:not(:disabled)')].map(e=>e.dataset.guard)})});
 $('cancel').textContent=first?'不更改，继续':'保持现状';
 if(!actionable.length)$('cancel').hidden=true
}
