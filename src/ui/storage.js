'use strict';

// Always request a fresh inventory on entry. Only a matching estimate may start an archive.
const storageProgress={
 scan:'统计任务空间',clean:'清理可再生缓存',estimate:'按文件内容检查重复模型',
 pack:'校验并归档任务',unpack:'恢复独立任务副本',location:'设置新任务目录'
};
const storageView={order:'size',desc:true,search:'',picked:new Set(),scroll:0};
function storageBytes(value){
 if(!Number.isFinite(value)||value<0)return '—';
 const units=['B','KiB','MiB','GiB','TiB'];
 let i=0;
 while(value>=1024&&i<units.length-1){value/=1024;i++}
 return Number(value.toFixed(i===0||value>=100?0:value>=10?1:2))+' '+units[i]
}
function openStorage(){
 storageView.search='';storageView.picked.clear();storageView.scroll=0;
 run('storage',{mode:'scan'})
}
bind('manageStorage',openStorage);
function storageError(error){
 modal('空间管理未完成',note(error.message)+'<p>请重新扫描，核对各任务的最新状态。</p>','刷新列表',openStorage)
}
function storageSummary(s){
 const total=s.total||0, clean=s.cleanable||0, shared=s.shared||0;
 const parts=[['任务文件',Math.max(0,total-clean-shared)],['共享模型',shared],['可清缓存',clean]];
 return '<div class="spaceOverview"><div class="spaceStats">'+
  '<div class="spaceHeadline"><span>本机任务占用</span><b>'+storageBytes(total)+'</b></div>'+
  '<div class="spaceTrack" aria-hidden="true">'+parts.map(([,n])=>'<i style="width:'+(total?100*n/total:0)+'%"></i>').join('')+'</div>'+
  '<div class="spaceLegend">'+parts.map(([label,n])=>'<span><i></i>'+label+' <b>'+storageBytes(n)+'</b></span>').join('')+'</div></div>'+
  '<div class="spaceLocation"><div class="spaceHeadline"><span>新任务目录</span><small>'+(s.free==null?'磁盘不可用':'剩余 '+storageBytes(s.free))+'</small></div>'+
  '<div class="cut spacePath" dir="ltr" title="'+esc(s.root)+'">'+esc(s.root)+'</div>'+
  '<div>'+btn('storagePath','更改目录')+(s.custom?btn('storageDefault','恢复默认','flat'):'<small>默认位置</small>')+'</div></div></div>'
}
function showStorage(mode){
 const s=state.storage,v=storageView;
 if(!s)throw Error('未读取到任务信息，请刷新。');
 if(s.disabled){
  modal('空间管理',note(s.message||'请在 PBS 主窗口中管理本机任务。',false));return
 }
 if(mode==='estimate'){
  if(!s.estimate)throw Error(s.message||'未收到本次检查结果。');
  return confirmArchive(s)
 }
 if(mode==='clean'||mode==='pack'||mode==='unpack'){
  v.picked.clear();v.scroll=0
 }
 const warnings=s.warnings||[];
 const heightRows=Math.min(s.rows.length,7)+Number(!!s.message)+Number(!!warnings.length);
 const content='<div class="storageHub" style="--space-rows:'+heightRows+'">'+storageSummary(s)+
  (s.message?'<div class="spaceResult" role="status">'+esc(s.message)+'</div>':'')+
  (warnings.length?'<div class="spaceWarnings" role="status">'+warnings.map(esc).join('<br>')+'</div>':'')+
  '<div class="spaceActions"><h3>历史任务 <small id="spaceCount"></small></h3>'+
  '<input type="search" placeholder="搜索任务或目录" id="spaceFilter" aria-label="搜索任务或目录" value="'+esc(v.search)+'">'+
  btn('storageRefresh','重新扫描','flat')+'</div>'+
  '<div class="spaceList"><div class="spaceGrid spaceLabels">'+
  '<input type="checkbox" id="storageAll" aria-label="选择可处理的全部任务">'+
  '<span>任务名称</span><span>状态</span>'+
  '<button data-sort="time">上次保存</button><button data-sort="size">磁盘占用</button><span>可清缓存</span><span></span></div>'+
  '<div id="spaceRows" class="scroll"></div></div>'+
  '<div class="spaceFooter"><div id="spaceScope" aria-live="polite"></div>'+
  btn('storageUnpack','恢复副本')+btn('storageEstimate','扫描重复模型','soft')+btn('storageClean','一键清理','primary')+'</div></div>';
 modal('空间管理',content);
 bind('storagePath',()=>pick('cache'));
 bind('storageDefault',()=>confirmStoragePath(''));
 bind('storageRefresh',()=>run('storage',{mode:'scan'}));

 const list=$('spaceRows'), all=$('storageAll');
 const blocked=r=>!!(r.busy||r.missing||r.reason||r.key===job?.key||(r.legacy&&r.packed));
 const available=new Set(s.rows.filter(r=>!blocked(r)).map(r=>r.key));
 v.picked=new Set([...v.picked].filter(k=>available.has(k)));
 let rows=[],eligible=[];
 function footer(){
  const chosen=eligible.filter(r=>v.picked.has(r.key));
  const target=chosen.length?chosen:eligible;
  const clean=target.filter(r=>!r.legacy&&r.cleanable>0), ready=target.filter(r=>!r.packed&&r.inputs>0), packed=chosen.filter(r=>r.packed&&!r.legacy);
  const amount=clean.reduce((sum,r)=>sum+r.cleanable,0);
  all.disabled=!eligible.length;all.checked=eligible.length>0&&chosen.length===eligible.length;
  all.indeterminate=!!chosen.length&&!all.checked;
  $('spaceScope').innerHTML='<b>'+(chosen.length?'已选 '+chosen.length+' 个任务':'可处理 '+eligible.length+' 个任务')+'</b>'+
   '<small>'+(chosen.length?'只处理已选任务':'未勾选时处理当前列表中的可用任务')+'</small>';
  const cleanButton=$('storageClean'), scanButton=$('storageEstimate'), unpackButton=$('storageUnpack');
  cleanButton.disabled=!amount;
  cleanButton.textContent='一键清理'+(amount?'  '+storageBytes(amount):'');
  cleanButton.title=amount?'仅清理可重新生成的缓存，操作前会列出明细。':'当前范围内没有可清理缓存。';
  scanButton.disabled=!ready.length;
  scanButton.title=ready.length?'比对 '+ready.length+' 个未归档任务的文件内容，确认后才会归档。':'请选择含有导入文件的未归档任务。';
  unpackButton.hidden=!packed.length;
  bind('storageClean',()=>storageConfirm('清理可再生缓存',clean,'预计释放 '+storageBytes(amount),
   '仅清理排盘和预览缓存。原始图纸、分析网格、任务设置及导出文件都会保留。再次预览或排盘时将按需重建。','确认清理',()=>act('clean',clean),'cache'));
  bind('storageEstimate',()=>act('estimate',ready));
  bind('storageUnpack',()=>storageConfirm('恢复独立副本',packed,'恢复 '+packed.length+' 个归档任务',
   '导入文件将恢复到各自的任务目录。请确保原磁盘有足够可用空间。','确认恢复',()=>act('unpack',packed)));
 }
 function act(action,targets){
  if(!targets.length)return;
  run('storage',{mode:action,keys:targets.map(r=>r.key),confirmed:action!=='estimate'})
 }
 function render(){
  const filter=v.search.trim().toLowerCase();
  rows=s.rows.filter(r=>!filter||[r.name,r.time,r.root].some(t=>String(t||'').toLowerCase().includes(filter)));
  rows.sort((a,b)=>(v.desc?-1:1)*(v.order==='size'?a.size-b.size:String(a.time).localeCompare(String(b.time))));
  eligible=rows.filter(r=>!blocked(r));
  $('spaceCount').textContent=filter?rows.length+' / '+s.rows.length:s.rows.length;
  document.querySelectorAll('.spaceLabels [data-sort]').forEach(b=>{
   const current=b.dataset.sort===v.order;
   b.setAttribute('aria-pressed',current);
   b.textContent=(b.dataset.sort==='size'?'磁盘占用':'上次保存')+' '+(current?(v.desc?'↓':'↑'):'↕')
  });
  list.innerHTML=rows.map((r,i)=>{
   const lockedRow=blocked(r),disabled=lockedRow?' disabled':'';
   const status=r.missing?'不可用':r.key===job?.key?'当前任务':r.busy?'使用中':r.reason?'已跳过':r.legacy?'旧版保护':r.packed?'已归档':'可用';
   const disk=/^[A-Za-z]:/.test(r.root)?r.root[0].toUpperCase()+' 盘':r.root;
   const hint=r.reason||(r.legacy&&r.packed?'请先保存并关闭旧版 PBS，再重新扫描。':lockedRow?'请先结束当前任务，再重新扫描。':'导入文件 '+storageBytes(r.inputs)+' · '+disk+' · '+r.key.slice(-6));
   return '<div class="spaceGrid spaceItem" title="'+esc(hint+' · '+r.root)+'">'+
    '<input type="checkbox" id="spaceRow'+i+'" aria-label="选择 '+esc(r.name)+'" data-row="'+i+'"'+disabled+(v.picked.has(r.key)?' checked':'')+'>'+
    '<label for="spaceRow'+i+'"><b class="cut" title="'+esc(r.name)+'">'+esc(r.name)+'</b><small class="cut">'+esc(hint)+'</small></label>'+
    '<span class="spaceState '+(lockedRow||r.legacy?'skip':r.packed?'archiveBadge':'')+'">'+status+'</span>'+
    '<time>'+esc(r.time||'—')+'</time><span>'+storageBytes(r.size)+'</span>'+
    '<span class="'+(r.cleanable&&!lockedRow&&!r.legacy?'spacePotential':'')+'">'+(r.cleanable?storageBytes(r.cleanable):'—')+'</span>'+
    '<button class="flat" data-open="'+i+'"'+disabled+'>'+(r.packed?'恢复并打开':'打开')+'</button></div>'
  }).join('')||'<div class="spaceEmpty">'+(filter?'没有匹配的任务。':'还没有历史任务。导入模型后可在这里管理。')+'</div>';
  list.scrollTop=v.scroll;
  footer()
 }
 list.onscroll=()=>v.scroll=list.scrollTop;
 list.onchange=e=>{
  const r=rows[e.target.dataset.row];if(!r||blocked(r))return;
  if(e.target.checked)v.picked.add(r.key);else v.picked.delete(r.key);
  footer()
 };
 list.onclick=e=>{
  const r=rows[e.target.dataset.open];if(!r||blocked(r))return;
  run('open',{which:r.key})
 };
 all.onchange=()=>{
  v.picked=new Set(all.checked?eligible.map(r=>r.key):[]);render()
 };
 $('spaceFilter').oninput=e=>{
  v.search=e.target.value;v.scroll=0;v.picked.clear();render()
 };
 document.querySelectorAll('.spaceLabels [data-sort]').forEach(b=>{
  b.onclick=()=>{
   v.desc=v.order!==b.dataset.sort||!v.desc;v.order=b.dataset.sort;v.scroll=0;render()
  }
 });
 render()
}

function storageConfirm(title,rows,summary,detail,cta,apply,preview){
 const back=()=>showStorage('back');
 const list=rows.length?'<ul class="spaceConfirmList">'+rows.map(r=>
  '<li title="'+esc(r.root)+'"><div><b>'+esc(r.name)+'</b><small>'+esc(r.time)+' · '+esc(r.key.slice(-6))+'</small></div><span>'+
  (preview==='cache'?'缓存 '+storageBytes(r.cleanable):'导入文件 '+storageBytes(r.inputs))+'</span></li>'
 ).join('')+'</ul>':'';
 modal(title,'<div class="spaceConfirm"><h3>'+esc(summary)+'</h3><p>'+esc(detail)+'</p>'+list+'</div>',cta||'返回任务列表',cta?apply:()=>{back();return false});
 if(cta)bind('cancel',back);else $('cancel').hidden=true
}
function confirmArchive(s){
 const estimate=s.estimate,keys=new Set(estimate.keys);
 const affected=new Set(estimate.affected||estimate.keys);
 const selected=s.rows.filter(r=>keys.has(r.key)), rows=selected.filter(r=>affected.has(r.key));
 if(selected.length!==keys.size||rows.length!==affected.size||!estimate.token)throw Error('任务已变化，请重新扫描。');
 if(!rows.length||!estimate.bytes||!estimate.files){
  return storageConfirm('重复模型检查',[],'未发现可节省的空间',s.message||'仅在同一个工作目录内比对。可以选择更多包含相同图纸的任务一起检查。')
 }
 if(selected.some(r=>r.busy||r.reason||r.missing||r.legacy||r.packed||r.key===job?.key)){
  return storageConfirm('重复模型检查',rows,'预计节省 '+storageBytes(estimate.bytes),'检查范围内有任务正在使用或受旧版窗口保护。请先保存并关闭相关窗口，再重新扫描。')
 }
 storageConfirm('归档并去重',rows,'重复文件 '+estimate.files+' 份 · 预计节省 '+storageBytes(estimate.bytes),
  '归档以下 '+rows.length+' 个任务，同一工作目录内的重复模型只保留一份。用 PBS 0.7.1 或更新版本打开时，会恢复独立副本。旧版无法读取归档。',
  '确认归档',()=>run('storage',{mode:'pack',keys:estimate.keys,token:estimate.token,confirmed:true}))
}
function confirmStoragePath(path){
 const back=()=>showStorage('back');
 modal(path?'更改新任务目录':'恢复默认目录',
  '<p>'+(path?'将使用所选目录下的专用工作区。':'新任务将保存在本机默认目录。')+'</p>'+
  (path?'<div class="spaceDestination">'+esc(path.replace(/[\\/]+$/,''))+'\\PBS R27 工作区</div>':'')+
  note('仅影响新建的桌面任务和从 AI 接收的副本。现有任务和导出目录保持原位。',false),
  path?'使用此目录':'恢复默认',()=>run('storage',{mode:'location',path,confirmed:true}));
 bind('cancel',back)
}
