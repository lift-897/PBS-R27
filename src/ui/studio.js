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
 const update=reviewMode==='safety'||mode==='safety';
 if(mode==='safety'){page='part';pickingFace=photoMode=false;holeId=''}
 reviewMode=mode;refreshReviews();
 if(update){drawList();renderScene()}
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
 $('holesTab').setAttribute('aria-pressed',String(reviewMode==='holes'));
 $('riskTab').setAttribute('aria-pressed',String(risk));
 const safety=reviewMode==='safety';
 $('riskDot').textContent=r&&r.level!=='low'?'●':'';
 $('riskDot').title=(r?riskLabels[r.level]:'')+(r?.enabled?' · 已调参数，仍需复核':'');
 $('riskDot').className=r?.level||'';
 $('safetyTab').setAttribute('aria-pressed',String(safety));$('safetyPanel').hidden=!safety;
 document.querySelector('.inspector').classList.toggle('riskMode',risk||safety);
 if(safety)refreshSafetyPanel();
 $('riskPanel').hidden=!risk;
 if(risk)drawRisk(p,r)
}
bind('safetyTab',()=>showReview('safety'));bind('holesTab',()=>showReview('holes'));bind('riskTab',()=>showReview('risk'));
function riskInfo(r){
 const opt=job.settings,pr=state.profiles[opt.machine];
 const machine=esc(opt.machine+' · '+toolLabel(opt)+' Ø'+jobDiameter()+' mm');
 return '<div class="row"><b class="level '+esc(r.level)+'">'+esc(riskLabels[r.level]||'需复核')+'</b><small>'+machine+'</small></div>'+
  '<small>'+(pr.level==='geometry'?'当前仅导出几何，不含工艺设置。':esc(pr.material)+' · '+esc(pr.bed))+'</small>'+
  '<div class="riskNumbers"><span>贴床面积<b>'+num(r.area)+' mm²</b></span><span>高度<b>'+num(r.height)+' mm</b></span></div>'+
  (r.reasons||[]).map(x=>note(x,r.level!=='low')).join('')+
  guardChecks(r)+guardAdvice(r)+
  (strictOfficial()?note('严格官方参数 · 建议只读，不写入经验参数。',false):
   r.changes.length?'<h3>本款可选调整</h3><ul>'+r.changes.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>':
   r.advisory?.length?'':note('当前没有可自动调整的逐件参数。',false))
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
 const canAdjust=placed&&!strictOfficial()&&r.proposals?.length;
 panel.innerHTML+=riskInfo(r)+(placed?(canAdjust?btn('guardOne',r.enabled?'复核本款已选参数':'选择本款调整项',r.enabled?'soft':'primary'):'')+
  '<small>'+(canAdjust?'勾选项应用于同款 '+p.qty+' 件。':'已检查同款 '+p.qty+' 件。')+'重排或旋转后重新核对。</small>'+btn('reviewAll','查看全部已排零件','flat'):
  note(strictOfficial()?'初评仅供参考，请排盘后核对实际放置情况。':'初评仅供参考。排盘后才会询问是否修改参数。',false))+riskTips(r);
 bind('guardOne',()=>guardDialog(false,p.id));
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
