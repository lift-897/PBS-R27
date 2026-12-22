'use strict';
// All edits live in a draft until the user accepts the exact per-part results.
window.pbsInfill=(()=>{
 const kinds=()=>Object.fromEntries(Object.entries(state.infillPurposes||{}).map(([k,v])=>[k,v[0]]));
 function open({wizard=false}={}){
  if(!job||!picked().length){msg('请先选择要打印的零件。');return Promise.resolve(false)}
  if($('fillPanel'))return Promise.resolve(false);
  const key=job.key, choices=state.infillPurposes||{}, hints=state.infillHints||{};
  const rows=picked().map((p,i)=>({p,i,kind:p.infillPurpose||'auto',value:p.infill,checked:true,h:hints[p.id]||{kind:'unknown',reason:'请先分析几何。'}}));
  const panel=document.createElement('dialog');panel.id='fillPanel';panel.setAttribute('aria-labelledby','fillTitle');
  const field=(id,txt,css='')=>'<button type="button" id="'+id+'" class="'+css+'">'+txt+'</button>';
  panel.innerHTML='<div class="fillBar"><h2 id="fillTitle">用途与填充</h2><small>按款设置 · 同款副本一起调整</small><span class="spacer"></span>'+field('fillClose','✕','flat')+'</div>'+
   '<div class="fillHelp">依据名称、外形和孔位推测用途。建议值仅供试装，不能证明承载能力。壁数、层向和材料仍需核对。<br>'+
    (job.settings.strict_official?'严格模式下仅显示参考值。可自行指定百分比，套用建议需明确选择允许 PBS 建议的模式。':'仅当你点「填入建议」并确认应用后，建议值才会写入任务。')+'</div>'+
   '<div class="fillBar"><input id="fillFind" placeholder="搜索零件、设计材料" aria-label="搜索零件和材料"><select id="fillFilter" aria-label="筛选用途">'+options({all:'全部用途',...kinds(),review:'优先复核',changed:'仅看已改'},'all')+'</select><span class="spacer"></span>'+
   '<span>选中 <b id="fillCount"></b> 款</span><input id="fillPercent" aria-label="批量填充率" type="number" min="0" max="100" step="1" value="30">%'+
   field('fillUniform','批量填入')+field('fillSuggest','填入建议')+'</div>'+
   '<div id="fillScroll"><table><thead><tr><th><input type="checkbox" id="fillAll" aria-label="全选当前筛选结果"></th><th>零件 / 设计材料</th><th>用途</th><th>判断依据与注意事项</th><th>原值</th><th>建议</th><th>填充 %</th></tr></thead><tbody id="fillRows"></tbody></table></div>'+
   '<div class="fillBar"><span id="fillChanges" role="status"></span><span class="spacer"></span>'+(wizard?field('fillBack','返回选件'):'')+field('fillKeep',wizard?'保持原值，继续':'取消')+field('fillCommit',wizard?'应用并核对孔径':'应用修改','primary')+'</div>';
  document.body.append(panel);
  $('fillClose').setAttribute('aria-label','关闭填充窗口');
  $('fillSuggest').disabled=!!job.settings.strict_official;
  const mode=r=>r.kind==='auto'?r.h.kind:r.kind;
  const review=r=>mode(r)==='drive'||mode(r)==='unknown'||!r.h.available||r.p.cut;
  const target=r=>r.kind==='auto'?r.h.suggested:r.h.available?choices[r.kind]?.[1]:null;
  const valid=v=>Number.isInteger(v)&&v>=0&&v<=100;
  const changedRow=r=>r.value!==r.p.infill||r.kind!==(r.p.infillPurpose||'auto');
  let visible=rows;
  function sync(){
   const n=visible.filter(r=>r.checked).length;
   $('fillAll').checked=!!n&&n===visible.length;$('fillAll').indeterminate=n>0&&n<visible.length;
   $('fillCount').textContent=n+' / '+visible.length;
   $('fillUniform').disabled=!n;$('fillSuggest').disabled=!!job.settings.strict_official||!visible.some(r=>r.checked&&valid(target(r)));
   const bad=rows.filter(r=>!valid(r.value)).length;
   $('fillChanges').textContent=bad?bad+' 款填充值无效，请输入 0–100 的整数':'已改 '+rows.filter(changedRow).length+' 款 · 批量操作仅针对当前筛选中勾选的款';
   $('fillCommit').disabled=!!bad;
  }
  function render(){
   const filter=$('fillFilter').value,query=$('fillFind').value.trim().toLowerCase();
   visible=rows.filter(r=>(filter==='all'||mode(r)===filter||filter==='review'&&review(r)||filter==='changed'&&changedRow(r))&&
    (r.p.name+' '+(r.p.material||'')).toLowerCase().includes(query));
   $('fillRows').innerHTML=visible.map(r=>{
    const p=r.p,value=target(r),why=r.kind==='auto'||!r.h.available?r.h.reason:choices[r.kind]?.[2];
    return '<tr data-index="'+r.i+'"><td><input class="take" type="checkbox" aria-label="选中第 '+(r.i+1)+' 款" '+(r.checked?'checked':'')+'></td><td><strong>'+esc(p.name)+'</strong><small>'+esc(p.material||'材料未标注')+'　× '+p.qty+'</small></td>'+
     '<td><select class="kind" aria-label="第 '+(r.i+1)+' 款用途">'+options({auto:'自动 · '+(r.h.label||'待核实'),...kinds()},r.kind)+'</select></td>'+
     '<td class="why '+(review(r)?'check':'')+'">'+esc(why)+'</td><td>'+p.infill+'%</td><td class="reference">'+(valid(value)?value+'%':'复核')+'</td>'+
     '<td><input class="rate" type="number" min="0" max="100" step="1" value="'+(valid(r.value)?r.value:'')+'" aria-label="第 '+(r.i+1)+' 款填充率"></td></tr>'
   }).join('')||'<tr><td colspan="7">没有符合条件的零件</td></tr>';sync()
  }
  $('fillFind').oninput=render;$('fillFilter').onchange=render;
  $('fillAll').onchange=e=>{visible.forEach(r=>r.checked=e.target.checked);render()};
  $('fillRows').oninput=e=>{
   const el=e.target,row=rows[+el.closest('tr')?.dataset.index];if(!row)return;
   if(el.className==='take')row.checked=el.checked;
   if(el.className==='rate')row.value=el.valueAsNumber;
   if(el.className==='kind'){row.kind=el.value;render();return}
   sync()
  };
  $('fillUniform').onclick=()=>{
   const el=$('fillPercent'),v=el.valueAsNumber;
   if(!valid(v)){el.focus();$('fillChanges').textContent='请输入 0–100 的整数';return}
   visible.forEach(r=>{if(r.checked)r.value=v});render()
  };
  $('fillSuggest').onclick=()=>{
   if(job.settings.strict_official)return;
   visible.forEach(r=>{const v=target(r);if(r.checked&&valid(v))r.value=v});render()
  };
  return new Promise(resolve=>{
   let result=false;
   function finish(value){result=value;panel.close()}
   panel.onclose=()=>{panel.remove();resolve(result)};
   $('fillClose').onclick=()=>finish(false);
   if(wizard)$('fillBack').onclick=()=>finish('back');
   $('fillKeep').onclick=()=>finish(wizard);
   $('fillCommit').onclick=()=>{
    if(job?.key!==key||rows.some(r=>!valid(r.value)))return;
    if(rows.some(changedRow)){
     for(const r of rows){r.p.infill=r.value;r.p.infillPurpose=r.kind}
     changed();drawList();drawInspector();drawTools()
    }
    finish(true)
   };
   render();panel.showModal()
  })
 }
 return {open}
})();
