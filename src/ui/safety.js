'use strict';
const sourceClass={官方:'official',模板:'template',用户:'user',建议:'proposal',未知:'unknown'};
const fieldTitles={
 printer_model:'机型',nozzle_volume_type:'喷嘴流量类型',print_sequence:'打印顺序',nozzle_temperature_initial_layer:'首层喷嘴温度',filament_flow_ratio:'流量比例',
 machine_start_gcode:'启动 G-code',machine_end_gcode:'结束 G-code',change_filament_gcode:'换料 G-code',machine_pause_gcode:'暂停 G-code',layer_change_gcode:'换层 G-code',
 time_lapse_gcode:'延时摄影 G-code',wrapping_detection_gcode:'裹头检测 G-code',machine_max_speed_x:'X 轴速度上限',machine_max_speed_y:'Y 轴速度上限',machine_max_speed_z:'Z 轴速度上限',
 machine_max_acceleration_travel:'空驶加速度上限',z_hop:'回抽抬升',z_hop_types:'抬升方式',retraction_length:'回抽长度',retraction_speed:'回抽速度',brim_type:'Brim 类型',brim_width:'Brim 宽度',
 outer_wall_speed:'外墙速度',inner_wall_speed:'内墙速度',support_speed:'支撑速度',support_interface_speed:'支撑界面速度',
 sparse_infill_density:'填充率',sparse_infill_pattern:'填充图案',enable_support:'启用支撑',support_type:'支撑类型',nozzle_temperature:'喷嘴温度',initial_layer_speed:'首层速度',initial_layer_infill_speed:'首层填充速度',enable_prime_tower:'擦料塔',wall_loops:'墙层数',curr_bed_type:'打印板',nozzle_diameter:'喷嘴直径',layer_height:'层高',filament_max_volumetric_speed:'最大体积流量',filament_settings_id:'耗材预设'};
function provenance(f){
 const src=sourceClass[f.source]?f.source:'未知';
 return '<div class="originLine"><span class="origin '+sourceClass[src]+'">'+src+'</span><span><b title="'+esc(f.key)+'">'+esc(fieldTitles[f.key]||f.title||f.key)+'</b><small>'+esc(f.reason)+'</small></span><span class="originValue">'+
  (String(f.before)===String(f.after)?'':esc(f.before)+' → ')+'<strong>'+esc(f.after)+'</strong></span></div>'
}
function guardDialog(first,only){
 const risks=state.plates?.risks;if(!risks)return;
 const rank={high:0,medium:1,low:2};
 const pp=job.parts.filter(p=>risks[p.id]&&(!only||p.id===only)).sort((a,b)=>rank[risks[a.id].level]-rank[risks[b.id].level]);
 const rows=pp.map(p=>{
  const r=risks[p.id];
  return '<li><div class="row"><b>'+esc(p.name)+' × '+p.qty+'</b><span class="level right '+esc(r.level)+'">'+esc(riskLabels[r.level])+'</span></div>'+
   '<small>'+esc(r.reasons.join(' · '))+'</small>'+
   r.proposals.map(f=>'<label class="choiceLine"><input type="checkbox" data-guard="'+esc(p.id)+'" value="'+esc(f.key)+'" '+(r.selected.includes(f.key)?'checked':'')+'>'+provenance(f)+'</label>').join('')+
   '<details><summary>人工复核</summary>'+esc(r.tips.join(' '))+'</details></li>'
 }).join('');
 const o=job.settings,adjustable=pp.some(p=>risks[p.id].proposals.length);
 modal('防炒面检查 · '+o.machine+' '+toolLabel(o)+' Ø'+jobDiameter()+' mm',
  '<p>已排 '+state.plates.trays.length+' 盘 · '+(only?'当前款':pp.length+' 款')+(state.plates.nested?' · 套排 '+state.plates.nested+' 件':'')+'</p>'+
  (state.plates.orientationWarnings?.length?note(state.plates.orientationWarnings.join(' ')):'')+
  '<ul class="guardList guard06">'+rows+'</ul>'+note('新建议默认关闭。按勾选的参数应用于同款全部副本。重排或旋转将重置，风险仍需复核。全局工艺和擦料塔保持原设置。',false),
  adjustable?'应用勾选项':'沿用原参数，继续',()=>{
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
 const {level,reason}=eligibility(job.settings.machine,jobDiameter());
 if(mode==='print'&&level!=='slice')return modal('暂不支持预切片',note(reason));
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
function safetyDialog(s,mode){
 const print=mode==='print',t=s.trust,p=s.profile;
 const device=toolLabel(s);
 const can=print?s.print:s.project,extras=[...t.changes,...t.fields].filter(f=>f.source==='建议');
 const checks=print?[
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
 const summary=can?(print?'待核对实机':'工程可编辑'):(s.project?'仅限可编辑工程':'仅限纯几何');
 const body='<div class="gate"><div class="gateLead"><span>'+(print?'01 / 02　切片前核对':'导出前核对')+'　·　'+state.plates.trays.length+' 盘　·　'+s.rows.length+' 件</span><b class="'+(can?'low':'high')+'">'+summary+'</b></div>'+
 '<div class="gateMeta">'+meta.map(([k,v])=>'<div><small>'+k+'</small><b>'+esc(v)+'</b></div>').join('')+'</div>'+
 '<div class="gateColumns"><section class="gateScroll"><h3>参数来源与风险</h3>'+
 '<p>基准 · '+esc(p.name)+'　层高 '+esc(p.layer)+' mm</p>'+
 (reasons.length?'<div class="redBox"><b>上机限制</b>'+reasons.map(m=>'<p>'+esc(m)+'</p>').join('')+'</div>':'<div class="auditOK">✓　模板关键项通过软件核对</div>')+
 (s.zones.length?'<details open><summary>封闭内腔 · '+s.zones.length+' 个</summary>'+note('默认沿用支撑。屏蔽后腔顶可能塌陷，保留时支撑可能无法取出。')+s.zones.map(sectionCard).join('')+'</details>':'')+
 (notices.length?'<details open><summary>人工复核 · '+notices.length+'</summary><ul>'+notices.map(m=>'<li>'+esc(m)+'</li>').join('')+'</ul></details>':'')+
 '<details '+(t.changes.length?'open':'')+'><summary>模板差异 · '+t.changes.length+'</summary>'+(t.changes.map(provenance).join('')||'<small>与内置基准相同</small>')+'</details>'+
 '<details id="protected"><summary>机型、耗材与受保护参数 · '+t.fields.length+'</summary>'+t.fields.map(provenance).join('')+'</details>'+
 '<details id="byPart"><summary>逐件参数 · '+s.rows.length+' 件</summary>'+s.rows.map(r=>'<div class="unit"><b class="'+r.level+'">'+esc(r.label)+'　'+riskLabels[r.level]+'</b><small>贴床 '+num(r.area)+' mm² · 悬垂候选 '+num(r.overhang)+' mm²</small>'+r.fields.map(provenance).join('')+'</div>').join('')+'</details></section>'+
 '<section class="gateCheck"><h3>'+(print?'实机与工艺确认':'工程内容')+'</h3>'+
 (can?checks.map(([k,text])=>'<label><input type="checkbox" data-confirm="'+k+'">'+esc(text)+'</label>').join('')+
 '<label><input id="confirmed" type="checkbox"> 已核对数量、孔径、逐件设置及输出范围</label>'+
 (print?'<small>勾选后仅进行临时切片。路径检查通过后还需确认交付。</small>':'<p>包含模型、摆放、工艺与模板配置。须在 Bambu Studio 核对并切片。</p>'):
 note(s.project?'请先处理上机限制，或导出可编辑工程复核。':'模板存在风险。请还原可信基准，或只导出无机器设置的 STL。'))+
 '<details><summary>在打印机旁核对什么？</summary><small>清洁板面并核对板型，检查调平和耗材干燥。首层不粘时查首层速度，易翘边时查外侧 Brim。大悬垂要检查冷却、降速与支撑。空驶剐蹭要排查 Z 抬升。发生撞件或脱落请暂停检查。</small></details></section></div></div>';
 modal('打印安全 · '+(print?'上机文件':'可编辑工程'),body,can?(print?'临时切片并检查路径':'导出可编辑工程'):'返回复核',()=>{
  if(!can)return;
  const verified=Object.fromEntries([...document.querySelectorAll('[data-confirm]')].map(c=>[c.dataset.confirm,c.checked]));
  if(!$('confirmed').checked||Object.values(verified).includes(false))return false;
  run('export',{mode,ticket:s.token,checks:verified,confirmed:true,masks:[...document.querySelectorAll('[data-mask]:checked')].map(el=>el.dataset.mask)})
 });
 if(can){
  const ready=()=>{$('yes').disabled=!!document.querySelector('.gateCheck input:not(:checked)')};
  for(const c of document.querySelectorAll('.gateCheck input'))c.onchange=ready;
  ready()
 }
 const row=$('yes').parentElement;
 row.insertAdjacentHTML('afterbegin',btn('rawSTL','仅导出 STL','flat')+(print&&s.project?btn('toProject','转可编辑工程','soft'):''));
 bind('rawSTL',rawGeometry);
 bind('toProject',()=>safetyDialog(s,'project'))
}
function pathDialog(d){
 const plates=d.stats,alerts=plates.flatMap(s=>s.warnings);
 let released=false;
 modal('实际路径复核','<div class="gate finalGate"><div class="gateLead"><span>02 / 02　临时切片　·　'+plates.length+' 盘</span><b class="'+(alerts.length?'medium':'low')+'">'+(alerts.length?'有提醒待复核':'路径检查通过')+'</b></div>'+
 plates.map((s,i)=>{
  const a=s.paths,segments=a.segments||{};
  return '<article class="unit"><h3>第 '+(i+1)+' 盘　·　'+s.layers+' 层　·　'+num(s.grams)+' g</h3><p>首层最小路径净距　<b>'+(a.first_layer_gap_mm==null?'单件，无件间距':num(a.first_layer_gap_mm)+' mm')+'</b></p>'+
  (a.closest_parts?.length?'<small>最近两件　'+a.closest_parts.map(esc).join(' / ')+'</small>':'')+
  '<small>挤出线段　模型 '+num(segments.model||0)+'　支撑 '+num(segments.support||0)+'　Brim '+num(segments.brim||0)+'</small>'+
  s.warnings.map(w=>note(w)).join('')+'</article>'
 }).join('')+note('仅核对可解析的挤出路径及文件一致性。无法验证真实粘附力、热变形或喷头空驶时的全部碰撞。文件尚未交付。',false)+
 '<label><input type="checkbox" id="releaseCheck"> 已复核检查结果和提醒，仅导出到本机，不发送打印</label></div>',
 '确认导出上机文件',()=>{
  if(!$('releaseCheck').checked)return false;
  released=true;run('releasePrint',{token:d.token,confirmed:true})
 });
 $('yes').disabled=true;
 $('releaseCheck').onchange=e=>$('yes').disabled=!e.target.checked;
 $('dialog').addEventListener('close',()=>{if(!released&&!locked)run('cancelPrint')},{once:true})
}
