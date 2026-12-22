'use strict';
const sourceClass={官方:'official',模板:'template',用户:'user',建议:'proposal',未知:'unknown',拓竹指南:'official',机型与喷嘴:'template',预设:'template'};
const fieldTitles={
 printer_model:'机型',nozzle_volume_type:'喷嘴流量类型',print_sequence:'打印顺序',nozzle_temperature_initial_layer:'首层喷嘴温度',filament_flow_ratio:'流量比例',
 machine_start_gcode:'启动 G-code',machine_end_gcode:'结束 G-code',change_filament_gcode:'换料 G-code',machine_pause_gcode:'暂停 G-code',layer_change_gcode:'换层 G-code',
 time_lapse_gcode:'延时摄影 G-code',wrapping_detection_gcode:'裹头检测 G-code',machine_max_speed_x:'X 轴速度上限',machine_max_speed_y:'Y 轴速度上限',machine_max_speed_z:'Z 轴速度上限',
 machine_max_acceleration_travel:'空驶加速度上限',z_hop:'回抽抬升',z_hop_types:'抬升方式',retraction_length:'回抽长度',retraction_speed:'回抽速度',brim_type:'Brim 类型',brim_width:'Brim 宽度',
 outer_wall_speed:'外墙速度',inner_wall_speed:'内墙速度',support_speed:'支撑速度',support_interface_speed:'支撑界面速度',
 sparse_infill_density:'填充率',sparse_infill_pattern:'填充图案',enable_support:'启用支撑',support_type:'支撑类型',nozzle_temperature:'喷嘴温度',initial_layer_speed:'首层速度',initial_layer_infill_speed:'首层填充速度',enable_prime_tower:'擦料塔',wall_loops:'墙层数',curr_bed_type:'打印板',nozzle_diameter:'喷嘴直径',layer_height:'层高',filament_max_volumetric_speed:'最大体积流量',filament_settings_id:'耗材预设'};
function provenance(f,preferTitle=false){
 const source=String(f.source||'').replace(/ · 只读$/,'');
 const src=Object.hasOwn(sourceClass,source)?source:'未知';
 const label=preferTitle===true&&f.title||fieldTitles[f.key]||f.title||f.key;
 return '<div class="originLine"><span class="origin '+sourceClass[src]+'">'+src+'</span><span><b title="'+esc(f.key)+'">'+esc(label)+'</b><small>'+esc(f.reason)+'</small></span><span class="originValue">'+
  (String(f.before)===String(f.after)?'':esc(f.before)+' → ')+'<strong>'+esc(f.after)+'</strong></span></div>'
}
function guardChecks(r){
 const c=r.checks;if(!c)return '';
 const item=(title,ok,pass)=>'<span>'+title+'<b class="'+(ok===true?'low':ok===false?'high':'')+'">'+(ok===true?pass:ok===false?'未通过':'未核验')+'</b></span>';
 const height=Number.isFinite(c.maxZ)&&Number.isFinite(c.limitZ)?num(c.maxZ)+' / '+num(c.limitZ)+' mm':'';
 return '<div class="guardChecks">'+item(c.placed?'XY 位置':'XY 尺寸',c.xy,'范围内')+
  item('Z 高度',c.z,'范围内')+item('建议速度',c.speed,'已核限值')+'</div>'+
  (height?'<small>最高件 / 高度上限　'+height+'</small>':'')+
  (c.speedBasis?'<details class="speedBasis"><summary>建议速度的核验依据</summary>'+esc(c.speedBasis)+'</details>':'')
}
function guardAdvice(r){
 if(!r.advisory?.length)return '';
 return '<section class="guardAdvice"><b>仅供参考 · 不写入工程</b>'+r.advisory.map(f=>provenance(f,true)).join('')+'</section>'
}
function guardDialog(first,only){
 const risks=state.plates?.risks;if(!risks)return;
 const strict=strictOfficial();
 const rank={high:0,medium:1,low:2};
 const pp=job.parts.filter(p=>risks[p.id]&&(!only||p.id===only)).sort((a,b)=>rank[risks[a.id].level]-rank[risks[b.id].level]);
 const counts=['high','medium'].map(level=>[level,pp.filter(p=>risks[p.id].level===level).length])
  .map(([level,n])=>n?'　<span class="'+level+'">'+riskLabels[level]+' '+n+' 款</span>':'').join('');
 const rows=pp.map(p=>{
  const r=risks[p.id];
  return '<li><div class="row"><b>'+esc(p.name)+' × '+p.qty+'</b><span class="level right '+esc(r.level)+'">'+esc(riskLabels[r.level])+'</span></div>'+
   '<small>'+esc(r.reasons.join(' · '))+'</small>'+guardChecks(r)+
   (strict||!r.proposals.length?'':'<b class="guardPick">可选调整 · 应用于同款全部副本</b>'+r.proposals.map(f=>'<label class="choiceLine"><input type="checkbox" data-guard="'+esc(p.id)+'" value="'+esc(f.key)+'" '+(r.selected.includes(f.key)?'checked':'')+'>'+provenance(f,true)+'</label>').join(''))+
   guardAdvice(r)+(r.tips.length?'<details><summary>人工复核</summary>'+esc(r.tips.join(' '))+'</details>':'')+'</li>'
 }).join('');
 const o=job.settings,adjustable=!strict&&pp.some(p=>risks[p.id].proposals.length);
 modal('防炒面检查 · '+o.machine+' '+toolLabel(o)+' Ø'+jobDiameter()+' mm',
  '<p>已排 '+state.plates.trays.length+' 盘 · '+(only?'当前款':pp.length+' 款')+(state.plates.nested?' · 套排 '+state.plates.nested+' 件':'')+(!only?counts:'')+'</p>'+
  (state.plates.orientationWarnings?.length?note(state.plates.orientationWarnings.join(' ')):'')+
  '<ul class="guardList guard06">'+rows+'</ul>'+note((strict?'严格官方参数 · 建议只读，不写入经验参数或耗材补值。':adjustable?'新建议默认关闭，只应用勾选项。重排或旋转会重置。全局工艺和擦料塔不变。':'没有可写入的逐件调整项。')+'范围核对不能排除碰撞，仍需切片复核。',false),
  adjustable?'应用勾选项':strict?'已查看，继续':'沿用原参数，继续',()=>{
   if(!adjustable)return;
   const fields=Object.fromEntries(Object.entries(risks).map(([k,v])=>[k,only&&k!==only?v.selected:[]]));
   for(const c of document.querySelectorAll('[data-guard]:checked'))fields[c.dataset.guard].push(c.value);
   run('guard',{fields})
  });
 $('cancel').textContent=first?'不更改，继续':'保持现状';
 if(!adjustable)$('cancel').hidden=true;
 if(adjustable){
  const sync=()=>{$('yes').disabled=first&&![...document.querySelectorAll('[data-guard]')].some(c=>c.checked)};
  for(const c of document.querySelectorAll('[data-guard]'))c.onchange=sync;
  sync()
 }
}
function rawGeometry(){
 modal('仅导出纯几何',note('每件一个 STL，含已应用的孔径和镂空，不含工艺、机器指令和板上位置。',false),'导出 STL',()=>run('export',{mode:'geometry'}))
}
function exportCheck(mode){
 if(locked||!state.plates)return;
 if(!['project','preview'].includes(mode))return explainRelease();
 const {level,reason}=eligibility(job.settings.machine,jobDiameter());
 if(mode==='preview'&&level!=='slice')return modal('暂不支持临时切片',note(reason));
 if(level==='geometry')return rawGeometry();
 run('safety',{mode})
}
function sectionCard(z){
 const [[x,y],[X,Y]]=z.bounds,pad=Math.max(X-x,Y-y)*.05;
 const shape=lines=>lines.map(l=>'M'+l.map(v=>v.join(' ')).join('L')).join('');
 return '<article class="voidCard">'+(z.section.length?'<svg role="img" aria-label="腔体中心 XZ 剖面" viewBox="'+[x-pad,-Y-pad,X-x+2*pad,Y-y+2*pad].join(' ')+'"><g transform="scale(1,-1)"><path d="'+shape(z.outline)+'" fill-rule="evenodd"/><path class="innerVoid" d="'+shape(z.section)+'"/></g></svg>':'<small>中心剖面不可用，请在工程中复核</small>')+
  '<div><b>'+esc(z.label)+' · 腔 '+(z.index+1)+'</b><small>XZ 中心剖面 · 腔体 '+z.size.join(' × ')+' mm · 腔顶高度 '+num(z.height)+' mm<br>水平短边 '+num(z.span)+' mm，仅为包围尺寸。实际桥接请看切片。</small>'+
  (!z.section.length||!z.outline.length?'<small>剖面不完整，请在可编辑工程中复核。</small>':z.enabled?'<label><input type="checkbox" data-mask="'+esc(z.key)+'"> 仅屏蔽此腔顶支撑</label>':'<small>此款支撑已关闭，无需额外屏蔽。</small>')+'</div></article>'
}
function safetyDialog(s,mode,guided=false){
 const preview=mode==='preview',t=s.trust,p=s.profile;
 const device=toolLabel(s);
 const can=preview?s.preview===true&&s.releaseBlocked===true:s.project,extras=[...t.changes,...t.fields].filter(f=>f.source==='建议');
 const checks=preview?[
  ['machine','实机为 '+s.machine+' · '+device+' Ø'+jobDiameter()+' mm，喷嘴类型与预设一致'],
  ['material','实际料位、材料和预设一致 · '+p.material],
  ['plate','打印板与预设一致，已检查板面清洁、背面异物和调平'],
  ['condition','已按材料要求检查干燥状态，准备观察首层'],
  ...(s.zones.length?[['cavities','已逐腔核对桥接、封闭支撑与可取出性']]:[]),
  ...(extras.length?[['defaults','已核对耗材预设的兼容补值']]:[]),
  ['risks','已复核朝向、套排、悬垂、支撑及全部风险提示']
 ]:[];
 const reasons=[...t.issues,...s.blocks];
 const notices=[...new Set([...s.notes,...warnings()])];
 const meta=[['设备',s.machine+' · '+device+' Ø'+jobDiameter()],['材料',p.material],['打印板',p.bed],['擦料塔',p.tower?'模板开启':'模板关闭']];
 const summary=can?(preview?'仅查风险':'工程可编辑'):(s.project?'仅限可编辑工程':'仅限纯几何');
 const body='<div class="gate"><div class="gateLead"><span>'+(preview?'临时切片前核对':'导出前核对')+'　·　'+state.plates.trays.length+' 盘　·　'+s.rows.length+' 件　·　'+modeName()+'</span><b class="'+(!can?'high':preview?'medium':'low')+'">'+summary+'</b></div>'+
 '<div class="gateMeta">'+meta.map(([k,v])=>'<div><small>'+k+'</small><b>'+esc(v)+'</b></div>').join('')+'</div>'+
 '<div class="gateColumns"><section class="gateScroll"><h3>参数来源与风险</h3>'+
 '<p>基准 · '+esc(p.name)+'　层高 '+esc(p.layer)+' mm</p>'+
 (reasons.length?'<div class="redBox"><b>'+(s.project?'临时切片限制':'导出限制')+'</b>'+reasons.map(m=>'<p>'+esc(m)+'</p>').join('')+'</div>':'<div class="auditOK">✓　模板关键项通过软件核对</div>')+
 (s.zones.length?'<details open><summary>封闭内腔 · '+s.zones.length+' 个</summary>'+note('默认沿用支撑。屏蔽后腔顶可能塌陷，保留时支撑可能无法取出。')+s.zones.map(sectionCard).join('')+'</details>':'')+
 (notices.length?'<details open><summary>人工复核 · '+notices.length+'</summary><ul>'+notices.map(m=>'<li>'+esc(m)+'</li>').join('')+'</ul></details>':'')+
 '<details '+(t.changes.length?'open':'')+'><summary>模板差异 · '+t.changes.length+'</summary>'+(t.changes.map(provenance).join('')||'<small>与内置基准相同</small>')+'</details>'+
 '<details id="protected"><summary>机型、耗材与受保护参数 · '+t.fields.length+'</summary>'+t.fields.map(provenance).join('')+'</details>'+
 '<details id="byPart"><summary>逐件参数 · '+s.rows.length+' 件</summary>'+s.rows.map(r=>'<div class="unit"><b class="'+r.level+'">'+esc(r.label)+'　'+riskLabels[r.level]+'</b><small>贴床 '+num(r.area)+' mm² · 悬垂候选 '+num(r.overhang)+' mm²</small>'+r.fields.map(provenance).join('')+'</div>').join('')+'</details></section>'+
 '<section class="gateCheck"><h3>'+(preview?'实机与工艺确认':'工程内容')+'</h3>'+
 note('本版已停用上机文件导出。离线检查无法排除喷头碰撞。')+
 (can?checks.map(([k,text])=>'<label><input type="checkbox" data-confirm="'+k+'">'+esc(text)+'</label>').join('')+
 (guided&&s.blocks.length?'<label class="high"><input id="ackLimits" type="checkbox"> 已了解切片限制。仅导出可编辑工程，禁止直接上机。</label>':'')+
 '<label><input id="confirmed" type="checkbox"> 已核对数量、孔径、逐件设置及输出范围</label>'+
 (preview?'<small>临时调用本机 Bambu Studio，清理切片后只显示报告，不连接打印机。</small>':studioChoice(true)+'<p>包含模型、摆放、工艺与模板配置。须在 Bambu Studio 重新切片，逐层复核挤出与空驶路径。</p>'):
 note(s.project?'请先处理临时切片限制，或导出可编辑工程复核。':strictOfficial()?'严格模式未通过。请核对内置模板和默认耗材，重新排盘，或仅导出不含工艺的 STL。':'模板存在风险。请还原可信基准，或只导出无机器设置的 STL。'))+
 '<details><summary>在打印机旁核对什么？</summary><small>清洁板面并核对板型，检查调平和耗材干燥。首层不粘时查首层速度，易翘边时查外侧 Brim。大悬垂要检查冷却、降速与支撑。空驶剐蹭要排查 Z 抬升。发生撞件或脱落请暂停检查。</small></details></section></div></div>';
 modal('打印安全 · '+(preview?'路径风险检查':'可编辑工程'),body,can?(preview?'临时切片并检查路径':'导出可编辑工程'):'返回复核',()=>{
  if(!can)return;
  const verified=Object.fromEntries([...document.querySelectorAll('[data-confirm]')].map(c=>[c.dataset.confirm,c.checked]));
  if(!$('confirmed').checked||$('ackLimits')&&!$('ackLimits').checked||Object.values(verified).includes(false))return false;
  const request={ticket:s.token,checks:verified,confirmed:true,masks:[...document.querySelectorAll('[data-mask]:checked')].map(el=>el.dataset.mask)};
  if(preview)run('previewPrint',request);
  else run('export',{...request,mode:'project',autoOpenStudio:$('openStudioOnce').checked})
 });
 if(can){
  const required=document.querySelectorAll('.gateCheck :is(#confirmed,#ackLimits,[data-confirm])');
  const ready=()=>{$('yes').disabled=[...required].some(c=>!c.checked)};
  for(const c of required)c.onchange=ready;
  ready()
 }
 const row=$('yes').parentElement;
 row.insertAdjacentHTML('afterbegin',btn('rawSTL','仅导出 STL','flat')+(preview&&s.project?btn('toProject','转可编辑工程','soft'):''));
 bind('rawSTL',rawGeometry);
 bind('toProject',()=>safetyDialog(s,'project'))
}
// This dialog is a read-only report. The backend disposes its temporary
// slice before it returns. No control can publish a machine file.
function reviewGuidance(){
 return '<div class="reviewGuide"><h3>在 Bambu Studio 中重新复核</h3>'+
  '<p>打开可编辑工程，按实机、喷嘴、耗材和打印板重新切片。逐层显示空驶轨迹，检查喷头跨件、下降、支撑、Brim 与套排内外圈的净空。</p>'+
  '<small>离线路径无法完整模拟喷头和风罩外形、启停清料动作、翘曲或零件移位。切片设置改变后，旧结果不再适用。无法确认净空时，请调整布局或拆盘，勿直接打印。</small></div>'
}
function explainRelease(){
 modal('上机文件已停用',note(state.releaseReason||'本版无法完整核验喷头防碰撞，已停用上机文件导出。')+
  '<p>仅导出可编辑 3MF 或纯几何 STL。支持临时切片的设备可在排盘后点「路径风险检查」，本机仅保留检查结果。</p>'+reviewGuidance())
}
function pathFailure(reason){
 modal('离线路径检查未完成',note(reason)+note('本次没有可用的完整报告。上机文件已停用，请排查原因后重试。',false)+reviewGuidance())
}
function travelReview(t){
 if(!t||![t.moves,t.candidates,t.unassessed].every(n=>Number.isSafeInteger(n)&&n>=0))return note('缺少完整的空驶统计，无法判断喷头碰撞风险。');
 const points=v=>Array.isArray(v)?v.map(x=>Number.isFinite(x)?Number(x.toFixed(3)):'—').join(', '):'—';
 const examples=Array.isArray(t.examples)?t.examples.slice(0,8):[];
 const detail=examples.length?'<details'+(examples.length<=2?' open':'')+'><summary>查看路径示例 · '+(examples.length<t.candidates?'仅列前 ':'')+examples.length+' 段</summary><ol class="travelList">'+
  examples.map(x=>'<li><b>第 '+num(x.layer)+' 层</b>　'+esc(x.label)+' · '+esc(x.role)+
   (Number.isFinite(x.depositedLayer)?'（第 '+num(x.depositedLayer)+' 层挤出）':'')+
   '<small>XYZ (mm)　'+points(x.from)+' → '+points(x.to)+'</small></li>').join('')+'</ol></details>':'';
 return '<div class="travelCheck"><b class="'+(t.candidates?'high':'medium')+'">'+
  (t.candidates?'可能接触已挤出线条的路径 · '+t.candidates+' 段':t.moves?'已检查范围内未识别到接触候选，仍无法排除碰撞':'没有可复核的线性空驶路径，无法判断碰撞风险')+'</b>'+
  '<small>线性空驶 '+t.moves+' 段　·　未完整复核 '+t.unassessed+' 段</small>'+
  (t.candidates?'<small>候选可能含擦拭或回抽动作，数量不代表实机碰撞次数。</small>':'')+
  (t.summary?'<small>'+esc(t.summary)+'</small>':'')+detail+'</div>'
}
function pathDialog(d){
 const plates=d?.stats;
 if(!d?.releaseBlocked||!Array.isArray(plates)||!plates.length||plates.length!==state.plates?.trays.length||
    plates.some(s=>!s?.paths||!s.sliced||s.files?.length))return pathFailure('临时切片结果不完整，无法复核全部打印盘。');
 const body='<div class="gate finalGate"><div class="gateLead"><span>临时切片已清理　·　'+plates.length+' 盘</span><b class="medium">上机文件已停用</b></div>'+
  note(d.releaseReason||'无法完整复核喷头空驶与机身净空，不交付上机文件。')+
  plates.map((s,i)=>{
   const a=s.paths,segments=a.segments||{};
   return '<article class="unit"><h3>第 '+(i+1)+' 盘　·　'+num(s.layers)+' 层　·　'+num(s.grams)+' g</h3>'+
    travelReview(a.travel)+
    '<p>首层最小挤出路径净距　<b>'+(a.first_layer_gap_mm==null?'无可比较间距':num(a.first_layer_gap_mm)+' mm')+'</b></p>'+
    (a.closest_parts?.length?'<small>最近两件　'+a.closest_parts.map(esc).join(' / ')+'</small>':'')+
    '<small>挤出线段　模型 '+num(segments.model??0)+'　支撑 '+num(segments.support??0)+'　Brim '+num(segments.brim??0)+'</small>'+
    (s.warnings||[]).filter(m=>m!==a.travel?.summary&&m!==d.releaseReason).map(m=>note(m)).join('')+'</article>'
  }).join('')+reviewGuidance()+'</div>';
 modal('离线路径风险报告',body,'关闭报告',()=>{});
 $('cancel').hidden=true
}
