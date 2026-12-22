'use strict';
// The guide is a client of the ordinary editor actions. A successful action may
// advance one step. Errors, cancellation and unrelated toolbar actions never do.
window.pbsWizard=(()=>{
 const titles=['选择设备','选件与分析','智能填充','孔位核对','逐件镂空','防炒面','授权导出'];
 let flow=null,preview=null,progress=Promise.resolve();
 const ai=()=>state.wizard?.active&&state.wizard.id===flow?.id;
 function report(stage){
  if(!ai())return Promise.resolve();
  const id=flow.id;
  progress=progress.then(async()=>{
   if(flow?.id===id)await req('api/wizard',{action:'progress',stage})
  }).catch(()=>msg('暂时无法同步向导进度，请核对本机 AI 连接。'));
  return progress
 }
 function launcher(){
  const b=$('startWizard');
  b.textContent=flow?'继续向导 '+(flow.step+1)+'/7':'分步向导';
  b.title=flow?'继续 · '+titles[flow.step]:'从机型选择到工程导出';
  b.classList.toggle('resumeWizard',!!flow)
 }
 function dispose(){preview?.dispose();preview=null}
 function reset(){
  dispose();flow=null;launcher()
 }
 function pause(){
  if(!flow)return;
  flow.wait=null;flow.paused=true;dispose();$('dialog').close();
  report('paused');launcher();
  msg('向导已暂停。可在工作区调整，点顶部「继续向导」返回。')
 }
 async function cancel(){
  if(!flow||locked||!confirm('结束本次向导？已应用的更改保留在任务中，未应用的选择将丢弃。'))return;
  const current=flow;
  current.wait=null;current.paused=true;dispose();$('dialog').close();
  if(ai()){
   await report('cancelled');
   if(flow!==current)return;
   state.wizard.active=false
  }
  reset();msg('已结束向导。没有启动新的导出。')
 }
 function enter(n,stage){
  dispose();flow.step=n;flow.paused=false;flow.wait=null;launcher();report(stage)
 }
 function defer(next){
  const current=flow;
  setTimeout(()=>{if(current===flow&&flow&&!flow.paused&&!locked)next()},0)
 }
 function wait(ops,next){flow.wait={ops,next}}
 function send(op,data,next){wait([op],next);run(op,data)}
 function after(op){
  if(!flow)return false;
  if(op==='export'){reset();return false}
  const w=flow.wait;
  if(!flow.paused&&w?.ops.includes(op)){
   flow.wait=null;defer(w.next);return true
  }
  if(['sample','import','home','open','aiOpen'].includes(op)||flow.key&&flow.key!==job?.key)reset();
  return false
 }
 function failed(op){
  if(flow&&!flow.paused&&(flow.wait?.ops.includes(op)||op==='export'))pause()
 }
 function frame(back){
  const header=$('modal').firstElementChild,row=$('yes').parentNode;
  header.insertAdjacentHTML('beforeend','<span class="wizardStep" aria-label="步骤 '+(flow.step+1)+' / 7"><b>'+(flow.step+1)+' / 7</b>'+titles.map((name,i)=>'<i class="'+(i===flow.step?'now':i<flow.step?'done':'')+'" title="'+name+'"></i>').join('')+'</span>'+btn('endWizard','取消向导','flat'));
  if(back){
   row.insertAdjacentHTML('afterbegin',btn('wizardBack','上一步','flat'));
   bind('wizardBack',()=>{if(!locked)back()})
  }
  header.append($('close'));$('close').title='暂停并返回工作区';$('close').setAttribute('aria-label','暂停向导');
  bind('close',pause);bind('endWizard',cancel);
  $('cancel').textContent='暂停';bind('cancel',pause)
 }
 $('dialog').addEventListener('cancel',e=>{
  if(flow&&!flow.paused&&$('endWizard')){e.preventDefault();pause()}
 });
 function show(heading,body,action,next,back){
  modal(heading,body,action,()=>{if(!locked)next();return false});frame(back)
 }
 function start(){
  if(locked||$('dialog').open)return;
  if(flow?.key&&flow.key!==job?.key)reset();
  if(!flow)flow={id:state.wizard?.active?state.wizard.id:null,step:0,key:job?.key};
  const w=flow;
  w.paused=false;
  if(!job||!w.step)return device();
  if(w.step>1&&(!picked().length||pendingParts().length))return parts();
  if(w.step>=5&&!state.plates)return cuts();
  [device,parts,infill,holes,cuts,guard,review][w.step]()
 }
 function device(saved){
  if(!flow)return;
  enter(0,'device');
  const chosen=saved||flow.chosen||(ai()&&!state.wizard.loaded?state.wizard.device:null);
  chooseDevice(chosen,choice=>{
   flow.chosen=choice;
   if(ai()&&!state.wizard.loaded){
    const settings={...choice,strict_official:true};
    send('wizardImport',{settings},loaded)
   }else if(job)applyDevice();else source()
  });
  frame();
  const name=ai()?String(state.wizard.sourceName||'AI 指定的任务'):job?.name||'下一步选择输入文件';
  const n=document.querySelector('.catalogWarning');
  n.textContent=(ai()?'AI 任务 · ':'')+name;n.title=name;
  if(ai()&&!state.wizard.loaded)$('yes').textContent='确认机型并载入'
 }
 function source(){
  enter(0,'device');
  show('导入模型','<p>已选 '+esc(flow.chosen.machine)+' · '+esc(toolLabel(flow.chosen))+' Ø'+num(flow.chosen.diameter)+' mm</p>'+
   '<p>可选择 Pack and Go ZIP、STEP、STL 或 SLDPRT。原生件在分析前单独确认转换授权。</p>','选择文件',()=>{
    wait(['import'],applyDevice);pick('import')
   },()=>device());
  $('cancel').insertAdjacentHTML('beforebegin',btn('wizardSample','试用示例','soft'));
  bind('wizardSample',()=>send('sample',{},applyDevice))
 }
 function applyDevice(){
  flow.key=job.key;
  const o=job.settings,d=flow.chosen;
  if(o.machine===d.machine&&o.nozzle===d.nozzle&&jobDiameter()===d.diameter&&!dirty)return loaded();
  send('save',{settings:{...o,...d}},loaded)
 }
 function loaded(){flow.key=job.key;parts()}
 function parts(draft){
  enter(1,'parts');
  const list=job.parts,chosen=draft?.chosen||new Set(picked().map(p=>p.id)),suspects=list.filter(p=>p.state==='exclude'&&p.name.includes('打印件')&&!p.selected);
  const qty=draft?.qty||new Map(list.map(p=>[p.id,p.qty])),profile=onJob(),geo=profile.level==='geometry';
  const valid=n=>Number.isInteger(n)&&n>=1&&n<=1000000;
  const quantity=p=>chosen.has(p.id)?qty.get(p.id):p.qty;
  const counts=()=>list.filter(p=>chosen.has(p.id));
  const filters={all:['全部',()=>true],selected:['已选',p=>chosen.has(p.id)],review:['待定',p=>p.state==='review'&&!failureOf(p)],
   exclude:['排除',p=>p.state==='exclude'&&!failureOf(p)],failed:['待手动',p=>!!failureOf(p)],miss:['疑似漏选',p=>suspects.includes(p)]};
  let mode=draft?.mode||'all';
  const resume=()=>{const find=$('wizFind').value;return ()=>parts({chosen,qty,mode,find})};
  show('选择要打印的零件','<div class="wizardPanel"><div class="wizPolicy"><b>'+esc(job.settings.machine)+' · '+esc(toolLabel(job.settings))+' Ø'+num(jobDiameter())+' mm</b>'+
   (geo?'<small>仅可导出纯几何，未载入耗材。</small>':'<label>打印耗材 '+materialPicker(profile,'wizFilament')+'</label>')+
   '<span class="spacer"></span><b>'+esc(modeName())+'</b>'+(!geo?btn('switchPolicy',strictOfficial()?'允许 PBS 建议':'恢复严格模式'):'')+'</div>'+
   '<div class="wizSearch"><input type="search" id="wizFind" placeholder="按名称、设计材料或行号搜索" aria-label="搜索零件"><span id="wizTotals"></span>'+btn('wizOne','每款 1 件')+'</div>'+
   '<div class="wizFilters" id="wizFilters"></div>'+
   (suspects.length?note('有 '+suspects.length+' 款名称含“打印件”但已排除。请在「疑似漏选」中核对，不会自动加入。'):'')+
   '<div class="wizList" id="wizParts"></div>'+
   '<div class="row"><small id="wizTrustLabel"></small></div><label id="wizTrustBox" hidden><input type="checkbox" id="wizTrust"> 我确认文件来源可信，允许 SOLIDWORKS 打开副本。原生文件可能含宏。</label></div>',
   '分析已选件',()=>{
    const pp=counts(),todo=pendingParts(pp),native=todo.some(p=>!p.path&&!p.blocked);
    if(!pp.length||pp.some(p=>!valid(quantity(p)))||native&&!$('wizTrust').checked)return;
    const diff=list.some(p=>p.selected!==chosen.has(p.id)||quantity(p)!==p.qty);
    if(diff){for(const p of list){p.selected=chosen.has(p.id);p.qty=quantity(p)}changed()}
    if(todo.length){
     report('analysis');send('analyze',{trust:native},analyzed)
    }else if(dirty)send('save',{},analyzed);else analyzed()
   },()=>device());
  function totals(){
   const pp=counts(),todo=pendingParts(pp),native=todo.filter(p=>!p.path&&!p.blocked).length;
   const bad=pp.find(p=>!valid(quantity(p)));
   $('wizTotals').textContent=bad?'请检查第 '+(list.indexOf(bad)+1)+' 行数量':'已选 '+pp.length+' 款 / '+pp.reduce((a,p)=>a+quantity(p),0)+' 件';
   $('wizOne').disabled=!pp.length||pp.every(p=>quantity(p)===1);
   $('wizTrustLabel').textContent=(todo.length?'待分析 '+todo.length+' 款，其中 '+native+' 款需 SW 转换。':'所选零件暂无待分析项。')+'请核对装配用量。列表材质为设计参考，实际打印使用上方耗材。';
   $('wizTrustBox').hidden=!native;
   $('yes').textContent=todo.length?'分析已选件':'继续到填充';
   $('yes').disabled=!pp.length||!!bad||!!native&&!$('wizTrust').checked;
   const menu=$('wizFilters');
   menu.innerHTML=Object.entries(filters).map(([k,[label,test]])=>'<button data-wfilter="'+k+'" aria-pressed="'+(mode===k)+'">'+label+' '+list.filter(test).length+'</button>').join('')
  }
  function draw(){
   const q=$('wizFind').value.trim().toLowerCase(),predicate=filters[mode][1];
   $('wizParts').innerHTML=list.map((p,i)=>{
    if(!predicate(p)||q&&q!==String(i+1)&&![p.name,p.material,p.material_hint,p.source].join(' ').toLowerCase().includes(q))return '';
    return '<div class="wizPart"><label><input type="checkbox" data-wpart="'+i+'" '+(chosen.has(p.id)?'checked':'')+'><small>'+(i+1)+'</small><span><b>'+esc(p.name)+'</b><small>'+esc(partMat(p))+' · '+esc(failureOf(p)||p.reason)+'</small></span><small class="'+(failureOf(p)?'high':'')+'">'+esc(failureOf(p)?'待手动':statusName[p.state])+'</small></label><input type="number" min="1" max="1000000" step="1" aria-label="第 '+(i+1)+' 行件数" data-qty="'+i+'" value="'+(Number.isFinite(qty.get(p.id))?qty.get(p.id):'')+'" '+(chosen.has(p.id)?'':'disabled')+'></div>'
   }).join('')||'<p class="empty">没有匹配的零件。</p>';
   totals()
  }
  bind('switchPolicy',()=>{
   const strict=strictOfficial();
   const desc=strict?'允许主动套用填充建议、勾选防炒面建议。耗材预设缺项时可能使用补值，请在导出前复核。':'仅用核验过的官方预设或内置参考模板。建议只读，保留已设置的填充与支撑。';
   if(confirm(desc+'切换后需重新排盘。确认修改当前任务？'))send('save',{settings:{...job.settings,strict_official:!strict}},resume())
  });
  if($('wizFilament'))$('wizFilament').onchange=e=>{
   if(!confirm('将所有盘的打印耗材改为「'+e.target.selectedOptions[0].textContent+'」？需重新排盘并核对实际装料。')){
    e.target.value=job.stock?.id||'';return
   }
   send('stock',{materialId:e.target.value},resume())
  };
  bind('wizOne',()=>{for(const p of counts())qty.set(p.id,1);draw()});
  $('wizParts').oninput=e=>{
   const p=list[+e.target.dataset.qty];if(!p)return;
   qty.set(p.id,e.target.valueAsNumber);totals()
  };
  $('wizParts').onchange=e=>{
   const p=list[+e.target.dataset.wpart];
   if(!p)return;
   if(e.target.checked)chosen.add(p.id);else chosen.delete(p.id);
   e.target.closest('.wizPart').querySelector('[data-qty]').disabled=!e.target.checked;
   if(!p.path&&!p.blocked)$('wizTrust').checked=false;
   if(mode==='selected')draw();else totals()
  };
  $('wizFilters').onclick=e=>{if(e.target.dataset.wfilter){mode=e.target.dataset.wfilter;draw();$('wizParts').scrollTop=0}};
  $('wizTrust').onchange=totals;$('wizFind').oninput=draw;$('wizFind').value=draft?.find||'';draw()
 }
 function analyzed(){
  if(!picked().length)return parts();
  if(pendingParts().length)return repairs(false);
  infill()
 }
 function repairs(planning){
  enter(planning?5:1,planning?'layout':'analysis');
  analysisDialog(planning,true);
  frame(planning?cuts:parts);
  wait(['save','analyze','recover','plan'],()=>{
   if(!planning||!picked().length||pendingParts().length)return analyzed();
   if(state.plates)return guard();
   if(picked().some(failureOf))return repairs(true);
   cuts()
  });
  for(const b of $('modal').querySelectorAll('.findPart,[data-repair="handoff"],#handFailed')){
   const old=b.onclick;b.onclick=e=>{pause();old?.call(b,e)}
  }
 }
 async function infill(){
  enter(2,'infill');$('dialog').close();
  const w=flow;
  const outcome=await window.pbsInfill.open({wizard:true});
  if(w!==flow)return;
  if(outcome==='back')return parts();
  if(outcome!==true)return pause();
  if(dirty)send('save',{},holes);else holes()
 }
 function modelStage(onSelect){
  if(!window.ModelView)return;
  try{preview=new ModelView($('wizView'),onSelect)}
  catch{$('wizView').textContent='无法载入三维视图，请核对原始模型。'}
 }
 const carousel=(id,pp,idx)=>'<div class="wizPager"><button class="flat" id="prevWiz">上一款</button><select aria-label="选择当前款" id="'+id+'">'+pp.map((p,i)=>'<option value="'+i+'" '+(i===idx?'selected':'')+'>'+(i+1)+' / '+pp.length+'　'+esc(p.name)+'</option>').join('')+'</select><button class="flat" id="nextWiz">下一款</button></div>';
 function navigate(pp,idx,fn,allow=()=>true){
  const sel=$('wizWhich');
  const change=i=>{if(!allow()){sel.selectedIndex=idx;return}idx=i;sel.selectedIndex=idx;$('prevWiz').disabled=!idx;$('nextWiz').disabled=idx===pp.length-1;fn(pp[idx])};
  bind('prevWiz',()=>change(idx-1));bind('nextWiz',()=>change(idx+1));sel.onchange=()=>change(sel.selectedIndex);change(idx)
 }
 function holes(){
  enter(3,'holes');
  const all=picked(),pp=all.filter(p=>p.geo.holes.length),draft=new Map();
  const count=pp.reduce((n,p)=>n+p.geo.holes.length,0);
  if(!count){
   show('孔位核对',note('未识别出可核对的规则孔。异形孔、锥孔或开放卡口仍需对照图纸检查。',false),'保持不改，继续',cuts,infill);
   return
  }
  let current,active,subset;
  for(const p of pp)draft.set(p,p.geo.holes.map(h=>({...h})));
  function changedHole(h,old){return h.target!==old.target||(h.delta||0)!==(old.delta||0)||h.keepFillet!==old.keepFillet}
  function changes(){return pp.filter(p=>draft.get(p).some((h,i)=>changedHole(h,p.geo.holes[i])))}
  function refresh(){
   const done=changes(),n=done.reduce((n,p)=>n+draft.get(p).filter((h,i)=>changedHole(h,p.geo.holes[i])).length,0);
   $('wizHCount').textContent='共 '+count+' 段孔位，已改 '+n+' 段';
   $('yes').textContent=n?'保存修改并继续':'保持不改，继续';
   $('wizUndoHoles').hidden=!n;
   $('wizHWarning').textContent=done.some(p=>currentCut(p))?'修改孔位会使该款原有镂空失效。下一步请重新预览并应用。':'显示原始模型。同款副本共用修改。请排除螺纹、轴承座与过盈配合。'
  }
  function save(){
   if(!validate())return;
   const done=changes();
   if(!done.length)return cuts();
   if(done.some(p=>currentCut(p))&&!confirm('孔位修改会使原镂空失效。继续并在下一步重新核对镂空？'))return;
   for(const p of done)p.geo.holes=draft.get(p);
   changed();send('save',{},cuts)
  }
  show('在模型上核对孔位','<div class="wizardPanel">'+carousel('wizWhich',pp,0)+
   '<div class="wizSplit"><div class="wizGraphic"><div id="wizView"></div><small>点选模型孔位定位。拖动旋转，滚轮缩放。</small></div>'+
   '<div class="wizHolePane"><div class="row"><b id="wizHCount"></b>'+btn('wizUndoHoles','撤销全部修改','flat right')+'</div>'+
   '<div class="row">'+btn('wizSuggestPart','采用本款建议')+btn('wizSuggestAll','采用所有款建议')+'</div>'+
   '<div class="wizList" id="wizHoles"></div></div></div><small id="wizHWarning"></small></div>','保持不改，继续',save,infill);
  const area=$('wizHoles');
  const locate=(id,jump=false)=>{
   active=id;
   preview?.highlight(id);
   for(const row of area.querySelectorAll('[data-wh]')){
    const hit=subset[+row.dataset.wh].id===id;
    row.classList.toggle('focused',hit);
    if(hit&&jump)row.scrollIntoView({block:'nearest'})
   }
  };
  modelStage(id=>locate(id,true));
  function line(h,i){
   const key=h.id.split('-')[0],editable=h.editable===true;
   return '<div class="wizHole" data-wh="'+i+'"><div class="row"><button class="flat" data-locate>'+esc(key)+'</button><b>'+esc(kindName[h.kind]||h.kind)+'　'+esc(holeSize(h))+' mm</b><small class="right">'+(h.suggest?'建议 +'+num(h.suggest)+' mm':'无自动建议')+'</small></div>'+
    '<small>'+esc(h.note)+'</small>'+
    (editable?'<div class="wizInputs"><select aria-label="'+esc(key)+' 补偿" data-offset>'+holeChoices(h)+'</select>'+
     (h.d?'<input data-final aria-label="'+esc(key)+' 目标直径" type="number" min="0" step="0.001" placeholder="目标直径 mm" value="'+esc(h.target??'')+'" '+(h.target==null?'hidden':'')+'>':'')+
     (h.fillets?.length?'<label title="'+esc(filletInfo(h))+'"><input data-keep type="checkbox" '+(h.keepFillet!==false?'checked':'')+'> 保留圆角</label>':'')+
     '<small data-size></small></div>':'<small class="medium">形状受限，保留原尺寸</small>')+'</div>'
  }
  function revise(row){
   const h=subset[+row.dataset.wh],control=row.querySelector('[data-offset]');if(!control)return true;
   const box=row.querySelector('[data-final]'),keep=row.querySelector('[data-keep]');
   const manual=['manual','current'].includes(control.value);
   if(box){box.hidden=!manual;box.setCustomValidity('')}
   if(manual){
    const n=box.valueAsNumber,d=+h.d.toFixed(6);
    const stepped=h.group&&subset.some(v=>v!==h&&v.group===h.group);
    const msg=!Number.isFinite(n)||n<=d?'请输入大于原孔径的最终直径。':n!==+n.toFixed(3)?'最多输入三位小数。':
      !stepped&&h.wall!=null&&keep?.checked!==false&&h.wall-(n-d)/2<=.0001?'该直径可能穿透孔口边缘。':'';
    box.setCustomValidity(msg);
    if(msg){row.querySelector('[data-size]').textContent='待填写';return false}
    h.target=n;h.delta=+(n-d).toFixed(6)
   }else{delete h.target;h.delta=+control.value}
   if(keep){
    keep.disabled=!h.delta;
    if(h.delta)h.keepFillet=keep.checked;else delete h.keepFillet
   }
   row.querySelector('[data-size]').textContent='结果 '+holeSize(h,h.delta)+' mm';return true
  }
  function validate(){
   const field=area.querySelector('input:not([hidden]):invalid');
   if(field){field.reportValidity();return false}
   return true
  }
  function render(p){
   current=p;subset=draft.get(p);area.innerHTML=subset.map(line).join('');area.scrollTop=0;
   subset.forEach((h,i)=>{
    const row=area.children[i],control=row.querySelector('[data-offset]');
    if(control){
     row.querySelector('[data-size]').textContent='结果 '+holeSize(h,h.delta||0)+' mm';
     if(row.querySelector('[data-keep]'))row.querySelector('[data-keep]').disabled=!h.delta;
     control.onchange=()=>{revise(row);if(control.value==='manual')row.querySelector('[data-final]')?.focus();refresh()};
     for(const el of row.querySelectorAll('input'))el.oninput=()=>{revise(row);refresh()}
    }
    row.onclick=()=>locate(h.id)
   });
   $('wizSuggestPart').disabled=!subset.some(h=>h.editable&&h.suggest&&h.target==null);
   $('wizSuggestAll').disabled=![...draft.values()].some(hs=>hs.some(h=>h.editable&&h.suggest&&h.target==null));
   active=subset[0].id;preview?.part({...p,geo:{...p.geo,holes:subset}},active);locate(active);refresh()
  }
  function accept(group){
   if(!validate())return;
   const targets=group.flatMap(p=>draft.get(p)).filter(h=>h.editable&&h.suggest&&h.target==null);
   if(!targets.length)return;
   if(!confirm('将 '+targets.length+' 段孔位设为建议补偿，保留手动目标直径和原有圆角。请先核对配合用途。确认后仍需保存。'))return;
   for(const h of targets){h.delta=h.suggest;if(h.fillets?.length)h.keepFillet=true}
   render(current)
  }
  bind('wizSuggestPart',()=>accept([current]));bind('wizSuggestAll',()=>accept(pp));
  bind('wizUndoHoles',()=>{for(const p of pp)draft.set(p,p.geo.holes.map(h=>({...h})));render(current)});
  navigate(pp,0,p=>render(p),validate)
 }
 function cuts(){
  enter(4,'cut');
  const pp=picked(),idx=Math.max(0,pp.findIndex(p=>p.id===flow.cut));
  if(!pp.length||pendingParts().length)return parts();
  show('逐件选择是否镂空','<div class="wizardPanel">'+carousel('wizWhich',pp,idx)+
   '<div class="wizSplit"><div class="wizGraphic"><div id="wizView"></div><small>拖动旋转，滚轮缩放。应用前可点选表面、拖动图形并预览。</small></div>'+
   '<div class="wizCutPanel scroll"><h3 id="wizCutTitle"></h3><p id="wizCutMeta"></p><div id="wizCutState"></div>'+
   '<b>根据用途选择</b><p>安装板可先试保守留边。夹爪、受力件、配合面与密封壁建议保留原形。多层贯穿会切到背壁，请检查背面结构。</p>'+
   '<div class="row">'+btn('wizCutOpen','选择面与镂空方式','soft')+btn('wizCutClear','移除本款镂空','flat')+'</div>'+
   '<small>几何检查无法验证承载。必要时在排盘后用静力初筛复核。</small></div></div>'+
   '<small id="wizCutCount"></small></div>','保持不改，排盘',layout,holes);
  modelStage();
  navigate(pp,idx,p=>{
   flow.cut=p.id;
   const cut=currentCut(p);
   $('wizCutTitle').textContent=p.name;
   $('wizCutMeta').textContent=partMat(p)+'　'+p.geo.size.map(num).join(' × ')+' mm　× '+p.qty;
   $('wizCutState').innerHTML=cut?note('已应用 '+cut.report.count+' 处，去除 '+num(cut.report.removedPct)+'% 体积。'+(cut.report.throughAll?'贯穿最多 '+num(cut.report.layers)+' 层。':''),false):
    p.cut?note('旧镂空已失效，请重新计算或明确移除。'):note('保留原形。未应用的预览不会写入工程。',false);
   $('wizCutClear').hidden=!p.cut;
   const done=pp.filter(currentCut).length;
   $('yes').textContent=done?'保留当前选择，排盘':'保持不改，排盘';
   $('wizCutCount').textContent='共 '+pp.length+' 款，已镂空 '+done+' 款。同款全部副本共用此设置。';
   preview?.part(p,'',cut?cutURL(cut):'');
   bind('wizCutClear',()=>{if(confirm('移除本款全部镂空？'))send('cutClear',{id:p.id},cuts)});
   bind('wizCutOpen',()=>{
    dispose();selectPart(p);openCut();
    if(!$('cutInputs'))return pause();
    frame();$('cancel').textContent='返回零件列表';
    bind('cancel',()=>{if(!locked){$('dialog').close();defer(cuts)}});
    wait(['cutApply'],cuts)
   })
  })
 }
 function layout(){
  enter(5,'layout');
  send('plan',{},()=>{
   if(!state.plates){
    if(picked().some(failureOf))return repairs(true);
    pause();return planFeedback()
   }
   guard()
  })
 }
 function guard(){
  enter(5,'guard');
  if(!state.plates?.risks)return cuts();
  guardDialog(true);
  const adjustable=!$('cancel').hidden;
  frame(cuts);
  if(adjustable){
   $('cancel').textContent='保持不改，继续';
   bind('cancel',review);
   wait(['guard'],review)
  }else bind('yes',review);
  if(eligibility(job.settings.machine,jobDiameter()).level==='geometry')return;
  const strict=strictOfficial();
  $('wizardBack').insertAdjacentHTML('afterend',btn('switchGuard',strict?'切换至兼容模式':'恢复严格模式','flat'));
  bind('switchGuard',()=>{
   if(!confirm((strict?'兼容模式允许勾选可写的逐件建议，也可能使用耗材补值。':'恢复严格官方参数，建议只读。')+'切换会重新排盘，清除已选的防炒面调整。继续？'))return;
   send('save',{settings:{...job.settings,strict_official:!strict}},layout)
  })
 }
 function review(){
  enter(6,'review');
  if(!state.plates)return cuts();
  if(eligibility(job.settings.machine,jobDiameter()).level==='geometry'){
   return show('当前配置仅支持纯几何',note('该机型和喷嘴尚无可用工程模板。可返回重选，或暂停后在工作区单独导出 STL。'),'重新选择机型',()=>device(),guard)
  }
  send('safety',{mode:'project'},()=>finish(state.toolResult))
 }
 function finish(s){
  safetyDialog(s,'project',true);frame(guard);
  $('rawSTL').hidden=true;
  const pp=picked(),unpicked=job.parts.filter(p=>!p.selected);
  const changedHoles=p=>p.geo.holes.filter(h=>h.delta);
  const detail=pp.map(p=>{
   const cut=currentCut(p),risk=state.plates.risks[p.id];
   const edits=changedHoles(p).map(h=>esc(h.id.split('-')[0])+' → '+esc(holeSize(h,h.delta))+' mm'+(h.fillets?.length?(h.keepFillet===false?' 去圆角':' 保留圆角'):'')).join('、');
   const guard=(risk?.proposals||[]).filter(f=>risk.selected.includes(f.key)).map(f=>esc(f.title)+' '+esc(f.after)).join('、');
   return '<p><b>'+esc(p.name)+' × '+num(p.qty)+'</b><small>'+num(p.infill)+'% 填充 · '+esc(support[p.support]||p.support)+(cut?' · 镂空 '+num(cut.report.count)+' 处'+(cut.report.throughAll?'（多层贯穿）':''):'')+(edits?'<br>'+edits:'')+(guard?'<br>防炒面 · '+guard:'')+'</small></p>'
  }).join('');
  const summary='<div class="wizFinal"><b>'+pp.length+' 款入盘 · 未选 '+unpicked.length+' 款（含待手动 '+unpicked.filter(failureOf).length+' 款）</b>'+
   '<small>改孔 '+pp.reduce((n,p)=>n+changedHoles(p).length,0)+' 段 · 镂空 '+pp.filter(currentCut).length+' 款 · 防炒面调整 '+enabledGuards().length+' 款</small>'+
   '<details><summary>逐款核对所选内容</summary>'+detail+'</details></div>';
  $('modal').querySelector('.gateCheck h3').insertAdjacentHTML('afterend',summary);
  if(!s.project){bind('yes',guard);return}
  const use=$('yes').onclick;
  $('yes').textContent='确认并导出可编辑工程';
  $('yes').onclick=e=>{
   if(locked||$('yes').disabled)return;
   report('running');use(e)
  }
 }
 return {start,device,after,failed}
})();
