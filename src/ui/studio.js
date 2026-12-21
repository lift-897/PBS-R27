'use strict';
// Tools use job-scoped state. Only explicit confirmation commits a cut or an object override.
let reviewMode='holes';
const riskLabels={low:'低风险',medium:'需留意',high:'较高风险'};
const shapes={slot:'长槽',ellipse:'椭圆',circle:'圆',hexagon:'正六边形',triangle:'正三角形'};
const cutURL=c=>'cut/'+encodeURIComponent(c.key)+'/'+encodeURIComponent(c.token);
function currentCut(p){
 const c=p?.cut;
 if(!c||c.signature!==p.signature||!p.geo)return null;
 const edits=p.geo.holes.filter(h=>h.delta||h.target!=null).map(h=>[h.id,h.delta||0,h.target??null,...(h.fillets?.length&&h.keepFillet===false?[false]:[])]);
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
 $('cutTool').title=p?.geo?'设置图形、圆角和间距，先预览再应用':'请先分析 STEP、STL 或原生零件';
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
