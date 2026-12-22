'use strict';
// This channel never calls run(), reload() or modal(). A background response
// must leave the current task, its pending edits and the active dialog intact.
const updates=(()=>{
 const panel=$('updateDialog'),enabled=$('syncUpdates'),consent=$('acceptUpdate');
 const names={current:'已是最新版本',available:'有新版本可用',disabled:'已关闭自动检查',
  failed:'检查未完成',blocked:'无法准备此版本',prepared:'新版已准备好'};
 const activity={status:'正在读取更新状态…',check:'正在检查更新…',configure:'正在保存更新偏好…',
  prepare:'正在下载、核验并解压…',reveal:'正在打开新版目录…'};
 let info={},pending='',later='';
 const releaseKey=()=>info.status+'|'+info.tag;
 const hasIdentity=()=>typeof info.tag==='string'&&/^v(?:0|[1-9]\d{0,4})(?:\.(?:0|[1-9]\d{0,4})){2}(?:-beta\.[1-9]\d{0,4})?$/.test(info.tag)&&
  typeof info.sha256==='string'&&/^[0-9a-f]{64}$/.test(info.sha256);
 function badge(){
  const ready=info.status==='prepared';
  const visible=(ready||info.status==='available')&&releaseKey()!==later;
  $('updateChip').classList.toggle('hasUpdate',visible);
  $('updateFlag').textContent=ready?'新版已就绪':'发现新版';
  $('buildLabel').hidden=visible;
  $('updateFlag').hidden=$('muteUpdate').hidden=!visible
 }
 function render(){
  const waiting=!!pending,prepared=info.status==='prepared',available=info.status==='available';
  const valid=hasIdentity(),issue=info.status==='failed'||info.status==='blocked'||((prepared||available)&&!valid);
  const text=(id,value)=>{$(id).textContent=value||''};
  text('currentBuild',info.current||$('buildLabel').textContent);
  text('updateState',activity[pending]||names[info.status]||'版本信息');
  $('updateState').classList.toggle('medium',!waiting&&issue);
  text('updateMessage',pending==='prepare'?'可关闭本页继续工作。请等准备完成后再退出 PBS。':
   waiting?'此操作不会更改当前工程。':(available||prepared)&&!valid?'版本或校验信息不完整，请重新检查。':info.message);
  $('releaseDetails').hidden=!(available||prepared)||!info.tag;
  const size=Number.isFinite(info.size)&&info.size>0?'　·　'+(info.size/1048576).toFixed(1)+' MiB':'';
  text('updateTag',(info.tag||'')+size);
  const list=$('updateNotes');
  list.replaceChildren();
  for(const line of Array.isArray(info.notes)?info.notes:[]){
   const item=document.createElement('li');item.textContent=line;list.append(item)
  }
  list.hidden=!list.childElementCount;
  $('digestInfo').hidden=!valid;
  text('updateDigest',info.sha256);
  $('preparedHelp').hidden=!prepared||!valid;
  text('updateFolder',info.folder);
  if(pending!=='configure'){
   enabled.indeterminate=typeof info.enabled!=='boolean';
   enabled.checked=info.enabled===true
  }
  enabled.disabled=$('checkUpdate').disabled=waiting;
  $('prepareLine').hidden=$('prepareUpdate').hidden=!available||!valid||pending==='prepare';
  consent.disabled=waiting;
  $('prepareUpdate').disabled=waiting||!consent.checked;
  $('showUpdate').hidden=!prepared||!valid;
  $('showUpdate').disabled=waiting;
  text('laterUpdate',!waiting&&(available||prepared)?'以后再说':'关闭');
  badge()
 }
 async function request(action,params={}){
  if(pending)return;
  pending=action;consent.checked=false;render();
  try{
   const result=await req('api/update',{action,...params});
   if(!result||!Object.hasOwn(names,result.status))throw Error('未能读取更新状态，请稍后重试。');
   info=result.status==='prepared'&&result.tag===info.tag&&result.sha256===info.sha256?
    {...result,notes:result.notes||info.notes,size:result.size||info.size}:result
  }catch(e){
   info={current:info.current,enabled:info.enabled,status:'failed',message:e.message}
  }finally{
   pending='';render()
  }
 }
 function open(){
  if(locked||panel.open||($('dialog').open&&!$('updateEntry')))return;
  consent.checked=false;render();panel.showModal()
 }
 function dismiss(){
  if(!pending)later=releaseKey();
  badge();panel.close()
 }
 bind('updateHub',open);
 bind('muteUpdate',()=>{later=releaseKey();badge()});
 bind('closeUpdate',()=>panel.close());
 bind('laterUpdate',dismiss);
 bind('checkUpdate',()=>request('check'));
 enabled.onchange=()=>request('configure',{enabled:enabled.checked,confirmed:true});
 consent.onchange=()=>{$('prepareUpdate').disabled=!!pending||!consent.checked};
 bind('prepareUpdate',()=>{
  if(panel.open&&consent.checked&&info.status==='available'&&hasIdentity())
   request('prepare',{tag:info.tag,sha256:info.sha256,confirmed:true})
 });
 bind('showUpdate',()=>{
  if(panel.open&&info.status==='prepared'&&hasIdentity())
   request('reveal',{tag:info.tag,sha256:info.sha256})
 });
 return {open,start:()=>request('status')}
})();
