'use strict';
function materialPicker(profile,field='filament'){
 const id=job.stock?.id||'',materials=state.materials||[];
 const desc=state.materialIssue||profile.material+' · 所有打印盘共用。切换机型或喷嘴时恢复相应模板的耗材。';
 const named=materials.map(m=>'<option value="'+esc(m.id)+'" '+(m.id===id?'selected':'')+'>'+esc(m.name)+(m.id?'':' · 默认')+'</option>').join('');
 const missing=state.materialIssue||id&&!materials.some(m=>m.id===id);
 return '<select id="'+esc(field)+'" aria-label="打印耗材" title="'+esc(desc)+'">'+(missing?'<option disabled selected>'+esc(state.materialIssue?'请重选材料':id+' · 已保存')+'</option>':'')+
  (named||'<option value="">'+esc(profile.material)+' · 模板默认</option>')+'</select>'
}
function grams(value){
 return Number.isFinite(value)?(value>0&&value<0.01?'＜0.01':value.toFixed(2))+' g':'—'
}
function massButton(parts){
 const b=$('weigh');
 const geometry=onJob().level==='geometry';
 b.disabled=geometry||!parts.length;
 b.textContent=Number.isFinite(state.mass?.net)?'净重 ≈ '+grams(state.mass.net):'重量预估';
 b.title=geometry?'尚无工艺和材料预设，无法预估重量':b.disabled?'请先勾选打印件':'查看每件成品净重及含支撑的耗材总量'
}
function massCards(m){
 return '<div class="massCards"><div>成品净重<b>'+grams(m.net)+'</b></div><div>总耗材 · 含支撑<b>'+grams(m.total)+'</b></div><div>其中支撑<b>'+grams(m.support)+'</b></div></div>'
}
function showMass(){
 const m=state.mass;
 if(!m)return;
 const prof=state.profiles[job.settings.machine],current=state.materials?.find(x=>x.id===(job.stock?.id||''));
 const sliced=m.mode==='sliced',ready=!!state.plates,canSlice=prof.level==='slice';
 const rows=m.rows.map(r=>'<tr><td>'+esc(r.name)+'</td><td>'+(r.plate?'第 '+r.plate+' 盘':r.qty+' 件')+'</td><td>'+grams(r.net==null?null:r.net/r.qty)+'</td><td>'+grams(r.net)+'</td></tr>').join('');
 const plateSummary=m.plates.map((r,i)=>'<p>第 '+(i+1)+' 盘 · 成品 '+grams(r.net)+'　支撑 '+grams(r.support)+'　其他 '+grams(r.other)+'　总耗材 '+grams(r.total)+'</p>').join('');
 const text=sliced?'按切片路径估算。成品净重不含支撑和其他辅助用料，其他用料包括 Brim 等。实际重量会受流量和耗材状态影响。':
 '按网格、壁厚、上下壳、填充和材料密度快速估算。支撑与辅助用料需切片复核，空白项不代表零用料。';
 const cost=sliced&&Number.isFinite(m.total)?' · 材料费约 ¥'+(m.total*job.settings.price/1000).toFixed(2):'';
 const action=ready?'切片复核':'自动排盘';
 modal(sliced?'切片重量复核':'重量预估',
  '<div class="massBar">'+esc(job.settings.machine+' · '+prof.material+(current?.density?' · '+current.density+' g/cm³':'')+cost)+'</div>'+
  massCards(m)+'<div class="weightList"><table><thead><tr><th>零件</th><th>'+(sliced?'盘号':'数量')+'</th><th>单件净重</th><th>小计</th></tr></thead><tbody>'+rows+'</tbody></table></div>'+
  '<div class="massBreakdown">'+plateSummary+'</div>'+m.warnings.map(w=>note(w)).join('')+
  note(text,false)+(!canSlice?note('此组合不支持临时切片。需要含支撑重量时，请在 Bambu Studio 中切片核对。',false):sliced?'':(ready?(state.pref.studio?'<small>'+(strictOfficial()?'严格模式须先通过参数核验。':'')+'临时调用本机 Bambu Studio 切片。仅核对用量，不判断喷头碰撞或输出上机文件。</small>':note('请先在设置中指定 Bambu Studio，才可估算含支撑的总耗材。')):'<small>请先排盘并核对防炒面风险，再点工具栏重量按钮进行切片复核。</small>')),
  (sliced||!canSlice)?'完成':action,()=>{if(!sliced&&canSlice){if(ready)run('weigh',{slice:true});else checkSelection(true)}});
 if(sliced||!canSlice)$('cancel').hidden=true;
 else if(ready&&!state.pref.studio)$('yes').disabled=true
}
bind('weigh',()=>{if(state.mass)showMass();else run('weigh')})
