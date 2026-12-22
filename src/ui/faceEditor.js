'use strict';

// The viewport is centered by the STL viewer. Face picks are sent in original
// model coordinates; layout edits are in mm in the server's local U,V frame.
function openCut(){
 const p=part;
 if(locked||!p)return;
 if(!p.geo||p.error||!p.path){
  modal('需要分析零件',note('请先分析 STEP、STL 或转换后的 SOLIDWORKS 零件。'));return
 }
 const old=currentCut(p)?.report?.config,chosen=old?.shapes||['hexagon'];
 const input=(id,title,min)=>'<label>'+title+'<input id="'+id+'" type="number" min="'+min+'" step="any" inputmode="decimal" placeholder="自动" value="'+esc(old?.[id]??'')+'"></label>';
 const picker=Object.entries(shapes).map(([key,label])=>'<label class="cutChoice"><input type="checkbox" name="pattern" value="'+key+'" '+(chosen.includes(key)?'checked':'')+'><svg viewBox="0 0 36 32" aria-hidden="true">'+glyphs[key]+'</svg>'+label+'</label>').join('');
 modal('一键镂空',
  '<div class="cutPart cut">'+esc(p.name)+' · 同款 '+p.qty+' 件</div>'+
  '<div class="cutBody"><div class="cutOptions"><fieldset id="cutInputs">'+
  '<h3>图形 <small>多选可交替排列</small></h3><div class="patternGrid">'+picker+'</div>'+
  '<div class="row"><h3>留料策略</h3><select class="right" id="strength" aria-label="留料策略"><option value="sturdy">保守 · 最多去除 12%</option><option value="balanced">均衡 · 最多去除 22%</option><option value="light">轻量 · 最多去除 32%</option></select></div>'+
  '<div class="row"><h3>切入范围</h3><select class="right" id="cutScope" aria-label="切入范围"><option value="wall">单壁或指定深度</option><option value="all">贯穿所有材料层</option></select></div>'+
  '<small id="cutScopeHint"></small>'+
  '<div class="row"><h3>尺寸 <small>mm</small></h3><button class="flat right" id="autoCut">恢复自动推荐</button></div>'+
  '<div class="cutDims">'+input('margin','最小留边',1.2)+input('gap','最小净距',1.2)+input('size','图形长径',2.4)+input('depth','切入深度',.2)+'</div>'+
  '<small><span id="minWeb"></span>留空自动计算。</small>'+
  '<div id="fillets"><div class="row"><h3>圆角</h3><select class="right" id="cornerMode" aria-label="圆角模式"><option value="auto">一键圆角</option><option value="manual">分别指定半径</option><option value="off">不倒圆角</option></select></div>'+
  '<div id="radii" class="cutDims">'+radiused.map(k=>'<label id="radRow'+k+'">'+shapes[k]+' R<input type="number" step="any" min="0" placeholder="自动" id="rad'+k+'" value="'+esc(old?.fillet?.[k]??'')+'"></label>').join('')+'</div></div></fieldset>'+
  '<button class="soft" id="computeCut">计算推荐并预览</button>'+
  '<div id="cutSummary" aria-live="polite"></div></div>'+
  '<div class="cutCanvas"><div class="cutModes"><button id="chooseSurface">点选模型面</button><button id="autoSurface">自动选面</button><span class="spacer"></span><button id="moveCuts">移动镂空</button><button id="showCuts">3D 预览</button></div>'+
  '<div id="cutStage"><div id="cutScene"></div><svg id="layoutEditor" role="group" aria-label="在选面投影内拖动镂空" tabindex="0" hidden></svg></div>'+
  '<div class="cutBar"><span id="cutLabel" aria-live="polite"></span><span class="spacer"></span>'+
  '<div id="moveTools" hidden><label><input id="moveAll" type="checkbox"> 整组</label><button id="undoMove">撤销移动</button></div>'+
  '<div id="orbitTools"><button id="cutReset">复位</button> <button id="cutTop">俯视</button></div></div></div></div>'+
  '<div id="cutWarning" class="note warn" aria-live="polite"></div>',
  '应用到本款',()=>{if(!candidate||locked||drag||page==="pick")return false;run('cutApply',{id:p.id,token:candidate.token})});
 const panel=$('cutInputs'),out=$('cutSummary'),button=$('computeCut'),mode=$('cornerMode'),apply=$('yes');
 const svg=$('layoutEditor'),warning=$('cutWarning'),label=$('cutLabel'),undo=$('undoMove');
 const model=new ModelView($('cutScene'),()=>{}),history=[];
 let candidate=null,timeout=0,dead=false,page='pick',face=old?.face||null,drag=null,focus=0;
 const active=()=>!dead&&$('dialog').open&&$('cutInputs')===panel;
 const selectedShapes=()=>[...panel.querySelectorAll('[name=pattern]:checked')].map(i=>i.value);
 $('strength').value=old?.strength||'balanced';
 $('cutScope').value=old?.throughAll?'all':'wall';
 if(old?.fillet&&typeof old.fillet==='object')mode.value='manual';
 if(old?.fillet===0)mode.value='off';
 $('dialog').addEventListener('close',()=>{dead=true;clearTimeout(timeout);model.dispose()},{once:true});
 bind('cutTop',()=>model.top());bind('cutReset',()=>model.reset());
 bind('chooseSurface',()=>show('pick'));bind('showCuts',()=>show('preview'));
 bind('moveCuts',()=>show('move'));
 bind('autoSurface',()=>{if(!locked){face=null;compute()}});
 bind('undoMove',()=>{if(!locked&&history.length)relocate(history.at(-1),true)});
 function actions(){
  const ready=!!candidate&&!locked;
  apply.disabled=!ready||page==='pick'||!!drag;
  $('moveCuts').disabled=$('showCuts').disabled=!ready;
  $('chooseSurface').disabled=$('autoSurface').disabled=locked;
  $('moveTools').hidden=page!=='move';$('orbitTools').hidden=page==='move';
  undo.disabled=locked||!history.length;
  for(const [k,v] of Object.entries({chooseSurface:'pick',moveCuts:'move',showCuts:'preview'}))$(k).setAttribute('aria-pressed',String(v===page));
 }
 function pick(hit){
  if(locked||page!=='pick')return;
  face={point:hit.point.map((x,i)=>x+p.geo.origin[i]),normal:hit.normal};
  compute()
 }
 function hint(r){
  warning.textContent=(r?.warnings||['自动避开原孔和边缘。未做受力仿真，请复核承载、密封、配合和走线。']).join(' ')
 }
 async function show(next){
  if(!active())return;
  page=next;actions();model.onSurface=null;
  $('cutScene').style.visibility=page==='move'?'hidden':'visible';
  svg.toggleAttribute('hidden',page!=='move');
  const r=candidate?.report;
  if(page==='move'){
   drawLayout(r);
   label.textContent='拖动浅绿色图形 · 方向键微调 0.1 mm';
   return
  }
  if(page==='pick'){
   label.textContent='拖动旋转 · 单击要镂空的外表面';
   await model.part({id:p.id,signature:p.signature,geo:{holes:[]}},'');
   if(!active()||page!=='pick')return;
   model.setDown('-Z');model.onSurface=pick;
  }else{
   label.textContent=(r.curved?'曲面投影':'平面')+' · '+(r.throughAll?'贯穿最多 '+r.layers+' 层':r.through?'贯穿所选壁':'切深 '+num(r.depth)+' mm')+' · 拖动旋转';
   await model.part({id:p.id,geo:{holes:[]}},'',cutURL(candidate));
   if(!active()||page!=='preview')return;
   const axis='XYZ'.indexOf(r.axis);
   model.setDown((r.normal[axis]<0?'+':'-')+r.axis);
   if(!model.items.length||model.message)throw Error(model.message||'预览模型加载失败')
  }
 }
 function read(id){
  const field=$(id);
  if(!field.checkValidity())throw Error('请检查尺寸。留边与间距至少 1.2 mm，图形长径至少 2.4 mm，深度至少 0.2 mm。');
  return field.value===''?null:field.valueAsNumber
 }
 function config(){
  const keys=selectedShapes(),fillet=mode.value==='manual'?Object.fromEntries(keys.filter(k=>radiused.includes(k)).map(k=>[k,read('rad'+k)])):mode.value==='off'?0:'auto';
  const scope=$('cutScope').value==='all'?{throughAll:true}:{depth:read('depth')};
  return {shapes:keys,margin:read('margin'),gap:read('gap'),size:read('size'),...scope,fillet,strength:$('strength').value,face}
 }
 function invalidate(){
  candidate=null;clearTimeout(timeout);history.length=0;
  const all=$('cutScope').value==='all';
  if(all)$('depth').value='';
  $('depth').disabled=all;
  $('cutScopeHint').textContent=all?'沿所选面向内穿透多层壁，包括背壁。请核对背面结构、走线与承载。':'默认仅贯穿所选壁。需保留底壁时，填写切入深度。';
  $('cutScopeHint').classList.toggle('medium',all);
  const keys=selectedShapes();
  $('minWeb').textContent='当前最小留边和净距 '+({sturdy:2.4,balanced:1.6,light:1.2})[$('strength').value]+' mm。';
  $('fillets').hidden=!keys.some(k=>radiused.includes(k));
  $('radii').hidden=mode.value!=='manual';
  for(const k of radiused)$('radRow'+k).hidden=!keys.includes(k);
  button.disabled=!keys.length;
  if(page!=='pick')show('pick');
  out.innerHTML=keys.length?'<small>重新计算会重排所有镂空。</small>':note('至少选择一种图形。');
  actions()
 }
 function refresh(){
  invalidate();if(!button.disabled)timeout=setTimeout(()=>compute(),380)
 }
 panel.oninput=e=>{if(e.target.type==='number')invalidate();else refresh()};
 panel.addEventListener('keydown',e=>{if(e.key==='Enter'&&e.target.type==='number'){e.preventDefault();compute()}});
 bind('autoCut',()=>{
  for(const el of panel.querySelectorAll('input[type=number]'))el.value='';
  mode.value='auto';refresh()
 });
 function summary(r){
  for(const key of ['margin','gap','size'])$(key).placeholder='荐 '+num(r[key]);
  for(const key of radiused)$('rad'+key).placeholder='荐 '+num(r.radii[key]||0);
  const tally=Object.entries(r.counts).map(([k,n])=>shapes[k]+' × '+n+(r.radii[k]?' · R'+num(r.radii[k]):'')).join('　');
  out.innerHTML='<b>'+r.count+' 处镂空　去除 '+num(r.removedPct)+'% 体积</b><p>'+esc(tally)+'</p><small>留边 '+num(r.margin)+' · 净距 '+num(r.gap)+' · 长径 '+num(r.size)+' mm<br>实测最小留边 '+num(r.clearance)+' mm · 选面开孔率 '+num(r.areaPct)+'%<br>横纵截线抽样最小净宽保留 '+num(r.sectionPct)+'%（投影）</small>';
  if(r.throughAll)out.insertAdjacentHTML('beforeend','<small class="medium">贯穿最多 '+num(r.layers)+' 层 · 计算深度 '+num(r.depth)+' mm（含穿出余量）</small>');
  hint(r)
 }
 async function compute(options,move=false,back=false){
  clearTimeout(timeout);
  if(locked||!active()||!selectedShapes().length)return;
  const prior=move?candidate:null;
  let cfg;
  try{cfg=options||config()}catch(e){warning.textContent=e.message;return}
  panel.disabled=button.disabled=locked=true;actions();
  if($('endWizard'))$('cancel').disabled=$('endWizard').disabled=true;
  label.textContent='正在校验几何…';button.textContent='正在计算…';
  warning.textContent='正在检查原孔、留边和间距，并校验切割后的实体。';
  try{
   await req('cutPreview',{...snapshot(),id:p.id,config:cfg});await waitDone();
   const draft=(await req('state')).toolResult;
   if(!active())return;
   if(!draft||draft.key!==job.key||draft.part!==p.id)throw Error('预览已失效。');
   candidate=draft;
   if(move){
    if(back)history.pop();else history.push(prior.report.centers)
   }else{history.length=0;focus=0}
   summary(draft.report);await show(move?'move':'preview')
  }catch(e){
   if(!active())return;
   candidate=prior;
   if(prior){
    await show('move');warning.textContent='移动未生效，已恢复上一次位置。'+e.message
   }else{
    out.innerHTML=note(e.message);warning.textContent='未应用。可直接在原模型上点选其他面，或调整留边、尺寸和深度。';
    await show('pick')
   }
  }finally{
   locked=false;
   if(active()){
    if($('endWizard'))$('cancel').disabled=$('endWizard').disabled=false;
    panel.disabled=button.disabled=false;button.textContent='重新计算并预览';actions()
   }
  }
 }
 function relocate(centers,back=false){
  return compute({...candidate.report.config,centers},true,back)
 }
 function drawLayout(r){
  // One SVG unit is one millimeter. The inverse screen matrix also accounts
  // for fit-to-view letterboxing, Windows scaling and the Y-axis flip.
  let x=Infinity,y=Infinity,X=-Infinity,Y=-Infinity;
  for(const ring of r.outlines)for(const [a,b] of ring){
   x=Math.min(x,a);X=Math.max(X,a);y=Math.min(y,b);Y=Math.max(Y,b)
  }
  const pad=.07*Math.max(X-x,Y-y);
  svg.setAttribute('viewBox',[x-pad,-Y-pad,X-x+2*pad,Y-y+2*pad].join(' '));
  const path=pts=>'M'+pts.map(v=>v.join(' ')).join('L')+'Z';
  svg.innerHTML='<g transform="scale(1,-1)"><path class="usableFace" fill-rule="evenodd" d="'+r.outlines.map(path).join('')+'"/>'+
   r.loops.map((ring,i)=>'<path data-index="'+i+'" class="opening" d="'+path(ring)+'"><title>'+shapes[r.kinds[i]]+' '+(i+1)+'</title></path>').join('')+'</g>';
  select(focus)
 }
 function select(i){
  focus=i;
  for(const el of svg.querySelectorAll('.opening'))el.classList.toggle('selected',i===+el.dataset.index)
 }
 const local=e=>new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.firstChild.getScreenCTM().inverse());
 const shifted=(x,y,all)=>candidate.report.centers.map(([a,b],i)=>all||i===focus?[a+x,b+y]:[a,b]);
 svg.onpointerdown=e=>{
  if(locked||drag||!candidate||e.button!==0||!e.target.matches('.opening'))return;
  e.preventDefault();svg.focus();select(+e.target.dataset.index);
  const all=$('moveAll').checked||e.shiftKey;
  drag={start:local(e),id:e.pointerId,all,els:all?svg.querySelectorAll('.opening'):[e.target]};
  svg.setPointerCapture(e.pointerId);actions()
 };
 svg.onpointermove=e=>{
  if(!drag||e.pointerId!==drag.id)return;
  const {x,y}=local(e),dx=x-drag.start.x,dy=y-drag.start.y;
  for(const el of drag.els)el.setAttribute('transform','translate('+dx+' '+dy+')');
  label.textContent='ΔU '+num(dx)+'　ΔV '+num(dy)+' mm · 松开校验'
 };
 svg.onpointerup=e=>{
  if(!drag||e.pointerId!==drag.id)return;
  const {start,all}=drag,{x,y}=local(e);drag=null;
  const dx=x-start.x,dy=y-start.y;
  if(Math.hypot(dx,dy)<.01){show('move');return}
  relocate(shifted(dx,dy,all))
 };
 svg.onlostpointercapture=svg.onpointercancel=()=>{
  if(drag){drag=null;show('move')}
 };
 svg.onkeydown=e=>{
  const d={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowDown:[0,-1],ArrowUp:[0,1]}[e.key];
  if(!d||locked||drag||!candidate)return;
  e.preventDefault();relocate(shifted(d[0]*.1,d[1]*.1,$('moveAll').checked||e.shiftKey))
 };
 button.onclick=()=>compute();hint();invalidate();show('pick');
 timeout=setTimeout(()=>compute(old?.strength?old:null),380)
}
