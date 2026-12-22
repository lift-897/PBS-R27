'use strict';
// Machine metadata and export eligibility are supplied by the engine. Never infer
// support from a printer family, its bed size, or the presence of a Studio binary.
const outputLabels={slice:'可查路径',project:'可编辑工程',geometry:'仅几何'};
// The stored task policy is authoritative. Legacy jobs keep optional suggestions.
const strictOfficial=()=>job?.settings.strict_official===true;
const modeName=()=>strictOfficial()?'严格官方参数':'允许 PBS 建议';
function policyButton(geometry){
 const button=$('advanced'),heading=geometry?'排盘设置':'模板与工艺';
 const strict=strictOfficial();
 button.innerHTML='<span class="policyName">'+(geometry?'排盘':'工艺')+'</span><span class="policyFull">'+heading+'</span>'+
   '<span class="policyFlag"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 2 17 4.5v5.3q0 5.1-7 8.2-7-3.1-7-8.2V4.5Z"/>'+
   (strict?'<path d="m6.7 9.6 2.2 2.1 4.4-4.3"/>':'<path d="M7 8h6m-6 4h6"/>')+'</svg>'+(strict?'严格':'自选')+'</span>';
 button.classList.toggle('officialOnly',strict);
 button.title=heading+' · '+modeName()+'。点击切换当前任务的参数模式。';
 button.setAttribute('aria-label',button.title);
 button.setAttribute('aria-haspopup','dialog')
}
function onJob(){
 const o=job.settings, p=state.profiles[o.machine];
 if(p?.level==='geometry'||Number(p?.nozzles?.[o.nozzle-1])===jobDiameter())return p;
 return {level:'geometry',name:'仅几何',reason:'当前工艺预设与所选喷嘴不匹配，请重新核对机器设置。'}
}
const jobDiameter=()=>Number(job.settings.diameter||.4);
function toolLabel(o){
 return state.machines?.[o.machine]?.tools.find(t=>t.nozzle===o.nozzle)?.label||'工具 '+o.nozzle
}
function eligibility(m,d){
 const preset=state.machines[m].levels?.[String(d)];
 const active=job?.settings.machine===m&&jobDiameter()===d;
 const p=active?onJob():preset||(+d===.4?state.profiles[m]:null);
 const level=Object.hasOwn(outputLabels,p?.level)?p.level:'geometry';
 const reason=p?.reason||({
  slice:'支持临时切片检查路径风险，不能排除喷头碰撞。上机文件已停用。',
  project:'请在 Bambu Studio 中复核工程并切片。',
  geometry:'此组合未核实工艺配置，仅可排盘和导出 STL。'
 })[level];
 return {level,reason}
}
function tagForDevice(m,d){
 const {level,reason}=eligibility(m,d);
 return '<span class="deviceStatus '+level+'" title="'+esc(reason)+'">'+outputLabels[level]+'</span>'
}
function changeDevice(next){
 const o=job.settings;
 if(next.machine===o.machine && next.nozzle===o.nozzle && next.diameter===jobDiameter())return;
 // Preserve unsaved per-part edits, but never treat the previous plate as current
 // while the new tool is being checked. On failure, redraw the original controls.
 run('save',{device:true,settings:{...o,...next}})
}
function deviceControls(){
 const o=job.settings,m=o.machine,p=onJob(),info=state.machines[m],d=jobDiameter();
 const {level,reason}=eligibility(m,d);
 const geometry=level==='geometry';
 $('machine').innerHTML='<button class="active" id="chooseDevice" aria-haspopup="dialog" title="选择打印机与喷嘴"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 3h14v14H3zM3 7h14M6 14h8M8 7v2l2 2 2-2V7"/></svg>'+esc(m)+'<i></i></button>';
 bind('chooseDevice',()=>chooseDevice());
 $('selectprofile').innerHTML=
  '<select id="nozzle" aria-label="喷嘴位置" title="'+esc(toolLabel(o))+'" '+(info.tools.length===1?'disabled':'')+'>'+toolOptions(info,o.nozzle)+'</select>'+
  '<select id="diameter" aria-label="喷嘴直径">'+diameterOptions(info,d)+'</select>'+
  (geometry?'<span class="geometryNotice" title="'+esc(reason)+'">未载入工艺</span>':materialPicker(p))+
  '<button id="outputLevel" class="flat" title="'+esc(reason)+'">'+tagForDevice(m,d)+'</button>'+
  (geometry?'':'<span class="hideNarrow">层高 '+esc(p.layer)+' mm</span><span class="towerFlag" title="跟随模板，程序不自动修改">擦料塔 '+(p.tower?'开':'关')+' · 锁定</span>');
 const apply=()=>changeDevice({machine:m,nozzle:Number($('nozzle').value),diameter:Number($('diameter').value)});
 $('nozzle').onchange=$('diameter').onchange=apply;
 if(strictOfficial()&&!geometry){
  const status=$('outputLevel').querySelector('.deviceStatus');
  status.title='设备能力 · '+reason+' 严格模式下，导出前还须核验参数来源。';
  $('outputLevel').title=status.title
 }
 bind('outputLevel',()=>chooseDevice());
 if($('filament')){
  $('filament').onchange=e=>run('stock',{materialId:e.target.value});
  $('filament').disabled=(state.materials||[]).length<=1&&!job.stock
 }
 $('projectExport').textContent=geometry?'导出 STL':'导出可编辑工程';
 $('projectExport').title=geometry?'仅保留独立模型与朝向，去除打印参数':'可在 Bambu Studio 修改的 .3mf 工程';
 $('pathReview').title=level==='slice'?'排盘后临时切片，仅显示风险报告，无法排除喷头碰撞。':reason;
 policyButton(geometry)
}
function toolOptions(model,value){
 return options(Object.fromEntries(model.tools.map(t=>[t.nozzle,t.label])),value)
}
function diameterOptions(model,value){
 return options(Object.fromEntries(model.diameters.map(d=>[d,'Ø'+d+' mm'])),value)
}
// Preview natural bed coordinates. +Y runs away from the operator, hence the flip.
function bedPreview(model,tool){
 const [w,h]=model.bed,[x0,x1,y1,z1]=tool.limits;
 const restricted=x0>0||x1<w||y1<h,excluded=model.exclude.length>0;
 const step=Math.max(w,h)/12;
 const unavailable='<pattern id="unavailable" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="8" height="8" fill="#382d27"/><path stroke="#b98d57" stroke-width="2" d="M0 0V8"/></pattern>';
 const grid='<pattern id="deviceGrid" width="'+step+'" height="'+step+'" patternUnits="userSpaceOnUse"><path d="M0 '+step+'V0H'+step+'" fill="none" stroke="#426f66" stroke-width="1.4"/></pattern>';
 return '<div class="bedFigure"><svg role="img" aria-label="可达范围俯视图" viewBox="-3 -3 '+(w+6)+' '+(h+6)+'"><defs>'+grid+unavailable+'</defs>'+
  '<g transform="translate(0,'+h+') scale(1,-1)">'+
  '<rect width="'+w+'" height="'+h+'" fill="url(#unavailable)"/>'+
  '<rect x="'+x0+'" width="'+(x1-x0)+'" height="'+y1+'" fill="#163a35" stroke="#78dcbf" stroke-width="2"/>'+
  '<rect x="'+x0+'" width="'+(x1-x0)+'" height="'+y1+'" fill="url(#deviceGrid)"/>'+
  model.exclude.map(p=>'<polygon fill="#d16e6d" stroke="#ffc1bc" stroke-width="2" points="'+esc(p.map(v=>v.join(',')).join(' '))+'"/>').join('')+
  '</g></svg><div><small>当前工具可达范围</small><b>'+[num(x1-x0),num(y1),num(z1)].join(' × ')+' mm</b>'+
  '<small>X　'+num(x0)+' – '+num(x1)+' mm<br>Y　0 – '+num(y1)+' mm<br>Z　0 – '+num(z1)+' mm</small>'+
  (restricted?'<small class="toolLimit">斜纹 · 工具不可达</small>':'')+
  (excluded?'<small class="keepout">红色 · 禁止放置</small>':'')+'</div></div>'
}
function chooseDevice(saved,advance){
 const o=job?.settings||{machine:'H2D',nozzle:2,diameter:.4};
 const d={machine:o.machine,nozzle:o.nozzle,diameter:o.diameter||.4,family:'all',search:'',...saved};
 const machines=state.machines, favorites=state.pref.favorites||[];
 const names=Object.keys(machines).sort((a,b)=>Number(favorites.includes(b))-Number(favorites.includes(a))||a.localeCompare(b,'en',{numeric:true}));
 const families={all:'全部',fav:'收藏',A:'A 系列',P:'P 系列',X:'X 系列',H:'H 系列'};
 modal('选择打印机','<div class="catalog"><div class="catalogPick"><input type="search" id="findDevice" placeholder="搜索机型、设备 ID，如 X1C" value="'+esc(d.search)+'" aria-label="搜索打印机">'+
  '<div class="deviceFilters">'+Object.entries(families).map(([f,label])=>'<button data-family="'+f+'">'+label+'</button>').join('')+'</div>'+
  '<div class="deviceList scroll"></div></div><div id="deviceInfo" class="scroll"></div></div>',
  '应用到本任务',()=>{
   const choice={machine:d.machine,nozzle:d.nozzle,diameter:d.diameter};
   if(advance){advance(choice);return false}
   changeDevice(choice)
  });
 const list=document.querySelector('.deviceList');
 $('yes').parentNode.insertAdjacentHTML('afterbegin','<small class="catalogWarning">更换设备或喷嘴后恢复模板耗材，需重新排盘。</small>');
 function renderList(){
  const normalize=s=>String(s).toLowerCase().replace(/\s+/g,'');
  const matches=names.filter(m=>(d.family==='all'||(d.family==='fav'?favorites.includes(m):m.startsWith(d.family)))&&normalize(m+' '+machines[m].id).includes(normalize(d.search)));
  document.querySelectorAll('[data-family]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.family===d.family));
  list.innerHTML=matches.map(m=>{
   const f=favorites.includes(m),model=machines[m];
   return '<div class="catalogRow"><button class="modelPick" data-model="'+esc(m)+'" aria-pressed="'+(m===d.machine)+'"><b>'+esc(m)+'</b><small>'+model.bed.join(' × ')+' mm · '+esc(model.id)+'</small></button>'+
    '<button class="pinModel" data-pin="'+esc(m)+'" aria-pressed="'+f+'" title="'+(f?'取消收藏':'收藏')+' '+esc(m)+'"><svg viewBox="0 0 24 24"><path d="M12 3l2.8 6 6.5.7-4.8 4.5 1.3 6.4L12 17.4l-5.8 3.2 1.3-6.4-4.8-4.5 6.5-.7Z"/></svg></button></div>'
  }).join('')||'<div class="empty">'+(d.family==='fav'&&!favorites.length?'点击机型旁的星标即可收藏。':'没有匹配机型，试试其他关键词。')+'</div>';
  list.querySelectorAll('.modelPick').forEach(b=>b.onclick=()=>{
   const next=b.dataset.model;
   if(d.machine!==next){
    d.machine=next;
    d.nozzle=next===o.machine?o.nozzle:machines[next].tools[0].nozzle;
    if(!machines[next].diameters.includes(d.diameter))d.diameter=machines[next].diameters[0];
    list.querySelectorAll('.modelPick').forEach(item=>item.setAttribute('aria-pressed',item===b));
    renderDetail()
   }
  });
  list.querySelectorAll('.pinModel').forEach(b=>b.onclick=async()=>{
   const machine=b.dataset.pin;
   await run('favorite',{machine,favorite:!favorites.includes(machine)});
   if(!$('dialog').open){if(advance)window.pbsWizard.device(d);else if(job)chooseDevice(d)}
  })
 }
 function renderDetail(){
  const m=d.machine,model=machines[m],tool=model.tools.find(t=>t.nozzle===d.nozzle),active=!!job&&o.machine===m&&o.nozzle===d.nozzle&&jobDiameter()===d.diameter;
  const {level,reason}=eligibility(m,d.diameter);
  $('deviceInfo').innerHTML='<div class="deviceTitle"><h3>'+esc(m)+'</h3>'+tagForDevice(m,d.diameter)+'</div>'+
   '<div class="fields"><label>工具位置<select id="toolPick" '+(model.tools.length===1?'disabled':'')+'>'+toolOptions(model,d.nozzle)+'</select></label>'+
   label('喷嘴直径','diameterPick',Object.fromEntries(model.diameters.map(x=>[x,'Ø'+x+' mm'])),d.diameter)+'</div>'+
   bedPreview(model,tool)+
   '<div class="sourceDetail"><b>'+(model.local?'本机已识别机型':'本机缺少机型预设')+'</b><small>范围依据 · '+esc(model.source||'官方机型库')+'</small></div>'+
   (model.note?'<small>'+esc(model.note)+'</small>':'')+note(reason,level!=='slice')+
   (model.link?'<details class="catalogLinks"><summary>查看范围参考来源</summary>'+
    referenceLink('profileRef','拓竹 BBL 机型数据 · 标准 0.4 mm',model.link)+
    (model.specs?referenceLink('specsRef','拓竹技术规格',model.specs):'')+'</details>':'');
  for(const key of ['profileRef','specsRef'])bind(key+'Copy',()=>copyLocal($(key+'Copy'),$(key)));
  for(const id of ['toolPick','diameterPick'])$(id).onchange=()=>{
   d.nozzle=Number($('toolPick').value);d.diameter=Number($('diameterPick').value);
   renderDetail();$(id).focus()
  };
  $('yes').textContent=advance?'确认机型并继续':active?'当前设备':'应用到本任务';$('yes').disabled=!advance&&active
 }
 $('findDevice').oninput=e=>{d.search=e.target.value;renderList();list.scrollTop=0};
 document.querySelectorAll('[data-family]').forEach(b=>b.onclick=()=>{d.family=b.dataset.family;renderList();list.scrollTop=0});
 renderList();renderDetail();
 list.querySelector('[aria-pressed=true].modelPick')?.scrollIntoView({block:'nearest'});
 $('findDevice').focus()
}

function referenceLink(key,name,url){
 return '<small>'+esc(name)+'</small><div class="row"><input readonly id="'+key+'" value="'+esc(url)+'" aria-label="'+esc(name)+'">'+btn(key+'Copy','复制链接','soft')+'</div>'
}
async function copyLocal(button,field){
 const text=field.value, old=button.textContent;
 let ok=false;
 try{await navigator.clipboard.writeText(text);ok=true}
 catch(e){
  if(!field.isConnected)return;
  field.focus();field.select();
  try{ok=document.execCommand('copy')}catch(err){}
 }
 if(!button.isConnected)return;
 button.textContent=ok?'已复制':'请按 Ctrl+C';
 setTimeout(()=>button.textContent=old,2000)
}
function confirmFolder(path){
 modal('允许 AI 访问这个目录？','<p class="authPath">'+esc(path)+'</p>'+note('MCP 可读取此目录下的模型和清单，并新建导出结果。请只选择允许 AI 使用的专用文件夹。'),'允许访问',()=>run('aiAllow',{path}));
 bind('cancel',()=>aiHub('access'))
}
function aiHub(tab='jobs',shared){
 const tabs={jobs:'任务交接',setup:'连接配置',access:'目录授权'};
 let ai=state.ai||{};
 modal('AI 接入','<div class="aiHub"><div class="aiTabs">'+Object.entries(tabs).map(([key,title])=>'<button data-hub="'+key+'">'+title+'</button>').join('')+
  '<small id="aiStatus" class="right"></small></div><div class="scroll" id="aiBody"></div></div>');
 const panel=$('aiBody');
 function jobs(){
  const share=shared?'<div class="shareReceipt"><h3>已创建独立 AI 任务</h3><small>把下面的编号发给本机 AI，指定需要修改的内容。</small><div class="row"><input id="shareCode" readonly aria-label="AI 任务编号" value="'+esc(shared.id)+'">'+btn('copyCode','复制编号','soft')+'</div></div>':
   (job?'<div class="handoffCurrent"><div><small>当前工作区</small><b class="cut">'+esc(job.name)+'</b></div>'+btn('shareAI','交给 AI','primary')+'</div>':'');
  const recent=(ai.jobs||[]).map((j,i)=>'<div class="handoffItem"><div><b class="cut">'+esc(j.name)+'</b><small>'+esc(j.time)+'　·　'+num(j.count)+' 行　·　'+esc(j.id)+'</small></div><button data-ai-job="'+i+'">打开副本</button></div>').join('');
  const handoff='<ol class="aiSteps"><li><b>01　开工前核对</b>请 AI 列出机型、耗材、逐件参数和输出方式，一次确认。</li>'+
   '<li><b>02　按授权执行</b>在确认范围内排盘、导出。超出授权或遇到阻断时停止并汇报。</li>'+
   '<li><b>03　切片复核</b>'+(state.pref.autoOpenStudio!==false?'本机默认用 Bambu Studio 打开首盘，不发送打印。':'已关闭自动打开。请手动用 Bambu Studio 打开工程。')+'</li></ol>';
  panel.innerHTML=share+handoff+'<div class="row"><h3>最近 AI 任务</h3><button class="right flat" id="syncAI">刷新</button></div>'+
   (recent||'<div class="empty">暂无 AI 任务。可将当前任务交给 AI，或让 AI 运行内置示例。</div>')+
   note('交接会新建独立副本，双方之后的修改互不覆盖。接手后请重新排盘、核对参数和路径。桌面端和 AI 均已停用上机文件导出。',false);
  bind('copyCode',()=>copyLocal($('copyCode'),$('shareCode')));
  bind('shareAI',()=>{
   modal('将当前任务交给本机 AI？','<p>'+esc(job.name)+'</p>'+note('将复制任务中的图纸、清单和设置。AI 可在本机处理这个副本，返回内容由所用 AI 客户端接收。请确认有权分享这些图纸。'),'创建 AI 副本',()=>run('aiShare'));
   bind('cancel',()=>aiHub())
  });
  panel.querySelectorAll('[data-ai-job]').forEach(b=>b.onclick=()=>run('aiOpen',{id:ai.jobs[+b.dataset.aiJob].id}));
  bind('syncAI',refresh)
 }
 function setup(){
  const config=ai.command&&Array.isArray(ai.args)?[
   '{','  "mcpServers": {','    "pbs-r27": {','      "command": '+JSON.stringify(ai.command)+',',
   '      "args": '+JSON.stringify(ai.args),'    }','  }','}'
  ].join('\n'):'';
  panel.innerHTML='<div class="row"><h3>本地 MCP · STDIO</h3>'+btn('testAI','检查本机组件','right')+'</div>'+
   '<small>适用于支持本地 MCP 的客户端。合并到已有配置，保留其他服务器。启动后可用 pbs_catalog 测试连接。</small>'+
   '<textarea readonly spellcheck="false" id="mcpText" aria-label="MCP 客户端配置">'+esc(config)+'</textarea>'+
   '<div class="row"><small id="testResult" role="status">'+esc(ai.note||'仅检查本机文件，实际连接请在客户端确认。')+'</small>'+btn('copyMCP','复制配置','right soft')+'</div>'+
   '<div class="line"></div><div class="row"><h3>Skill · 本地命令</h3>'+btn('copySkill','复制目录','right flat')+'</div>'+
   '<input id="skillPath" aria-label="本地 Skill 路径" readonly value="'+esc(ai.skill||'未发现技能目录。请检查完整软件包。')+'">'+
   '<small>仅聊天的客户端无法直接访问本机模型。AI 只可导出可编辑 3MF 或 STL，不能交付上机文件或发送打印任务。</small>';
  $('copyMCP').disabled=!config||!ai.ready;
  bind('copyMCP',()=>copyLocal($('copyMCP'),$('mcpText')));
  $('copySkill').disabled=!ai.ready||!ai.skill;
  bind('copySkill',()=>copyLocal($('copySkill'),$('skillPath')));
  bind('testAI',refresh)
 }
 function access(){
  panel.innerHTML='<div class="row"><h3>允许 MCP 访问的文件夹</h3>'+btn('addAccess','添加目录','right soft')+'</div>'+
   '<small>无需授权即可使用内置示例和主动分享的任务。仅添加专用模型文件夹，MCP 可在其中读取模型和清单、新建导出结果。</small>'+
   ((ai.roots||[]).map((path,i)=>'<div class="handoffItem"><span class="authPath">'+esc(path)+'</span><button data-remove="'+i+'">撤销授权</button></div>').join('')||'<div class="empty">尚未授权任何目录</div>')+
   note('撤销授权不会删除已有模型、任务副本或导出结果。此处授权仅适用于 PBS 的 MCP 服务。',false);
  bind('addAccess',()=>pick('aiAllow'));
  panel.querySelectorAll('[data-remove]').forEach(b=>b.onclick=()=>run('aiRemove',{path:ai.roots[+b.dataset.remove]}))
 }
 function render(){
  document.querySelectorAll('[data-hub]').forEach(b=>b.setAttribute('aria-pressed',tab===b.dataset.hub));
  $('aiStatus').innerHTML='<i class="status '+(ai.ready?'':'off')+'"></i>'+(ai.ready?'组件就绪':'组件待检查');
  ({jobs,setup,access})[tab]();panel.scrollTop=0
 }
 async function refresh(){
  try{
   const response=await req('state');
   if(!panel.isConnected||!$('dialog').open)return;
   const latest=response.ai||{};
   if(ai.ready!==latest.ready||JSON.stringify(ai)!==JSON.stringify(latest)){ai=state.ai=latest;render()}
   if(tab==='setup')$('testResult').textContent=ai.ready?'本机运行时、接入脚本和 Skill 已就绪。':ai.note||'未找到完整组件。'
  }catch(e){if(panel.isConnected)panel.insertAdjacentHTML('afterbegin',note(e.message))}
 }
 document.querySelectorAll('[data-hub]').forEach(b=>b.onclick=()=>{tab=b.dataset.hub;render()});
 render();refresh()
}
bind('aiConnect',()=>aiHub())
