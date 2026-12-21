'use strict';

// Diagnostic overlay only. The selected copy's placed STL is authoritative
// after packing; the pre-layout display never claims to include pending edits.
const riskOverlay=(()=>{
 const red='#ff6869',orange='#ff9f55',yellow='#f3d978',green='#60d1aa';
 const palette=[green,'#9aefc8',yellow,orange,orange,red,red,red];
 const labels=['常规表面','贴床面','斜向下表面','贴床需留意','细高结构','陡悬垂','支承不足','封闭腔顶'];
 const order=[6,7,5,4,3,2,1,0];
 const metric=x=>Number.isFinite(x)?String(num(x)):'—';
 const keyPoint=v=>[v.x,v.y,v.z].join(',');
 const eps=.00005;
 let current=null,serial=0;

 // Match the orientation test in slicer.cavity_zones. Require every edge of
 // a shell to have exactly two oppositely wound neighbours. On larger or
 // incomplete meshes the optional overlay is explicitly marked unavailable.
 function cavityFaces(p,volume){
  const n=volume.length;
  if(n>120000)return null;
  const roots=new Int32Array(n),rank=new Uint8Array(n);
  function root(i){
   while(i!==roots[i]){roots[i]=roots[roots[i]];i=roots[i]}
   return i
  }
  function join(i,j){
   let a=root(i),b=root(j);if(a===b)return;
   if(rank[a]<rank[b])[a,b]=[b,a];
   roots[b]=a;if(rank[a]===rank[b])rank[a]++
  }
  const verts=new Map(),edges=new Map(),V=new THREE.Vector3(),stride=p.length/3;
  function vertex(j){
   const key=keyPoint(V.fromArray(p,j));
   let id=verts.get(key);
   if(id===undefined){id=verts.size;verts.set(key,id)}
   return id
  }
  function link(a,b,i){
   const k=Math.min(a,b)*stride+Math.max(a,b),last=edges.get(k);
   if(a===b||last===0)return false;
   if(last===undefined)edges.set(k,a<b?i+1:-i-1);
   else{
    if((last>0)===(a<b))return false;
    join(i,Math.abs(last)-1);edges.set(k,0);
   }
   return true
  }
  for(let i=0;i<n;i++){
   roots[i]=i;
   const j=i*9,a=vertex(j),b=vertex(j+3),c=vertex(j+6);
   if(!link(a,b,i)||!link(b,c,i)||!link(c,a,i))return null
  }
  if(edges.size*2!==3*n)return null;
  const volumes=new Map();
  for(let i=0;i<n;i++){
   const k=root(i);volumes.set(k,(volumes.get(k)||0)+volume[i])
  }
  if(![...volumes.values()].some(v=>v>0))return null;
  const cavities=new Set([...volumes.keys()].filter(k=>volumes.get(k)<-6e-6));
  return {count:cavities.size,contains:i=>cavities.has(root(i))}
 }

 // Monotone convex hull of actual coplanar bed contact. Test the projection
 // of the uniform-density volume centroid, not the bounding-box centre.
 function margin(points,x,y){
  points.sort((a,b)=>a[0]-b[0]||a[1]-b[1]);
  const cross=(a,b,c)=>(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
  function chain(){
   const out=[];
   for(const p of points){
    while(out.length>1&&cross(out.at(-2),out.at(-1),p)<=0)out.pop();
    out.push(p)
   }
   out.pop();return out
  }
  const hull=chain();points.reverse();const ring=hull.concat(chain());
  if(ring.length<3)return 0;
  let gap=Infinity;
  for(let i=0;i<ring.length;i++){
   const a=ring[i],b=ring[(i+1)%ring.length];
   gap=Math.min(gap,cross(a,b,[x,y])/Math.hypot(b[0]-a[0],b[1]-a[1]))
  }
  return gap
 }

 function inspect(model,diameter){
  const p=model.items[0].g.attributes.position.array,n=p.length/9;
  const height=model.size.z,base=-height/2;
  const zones=new Uint8Array(n),volume=new Float64Array(n),areas=new Float64Array(n);
  const flags=new Uint8Array(n),normalZ=new Float32Array(n);
  const V=THREE.Vector3,a=new V(),b=new V(),c=new V(),v=new V(),w=new V();
  const read=(pt,j)=>pt.fromArray(p,j).applyMatrix3(model.orientation);
  let x0=Infinity,y0=Infinity,x1=-Infinity,y1=-Infinity,mx=0,my=0,total=0,area=0;
  const points=new Map();
  for(let i=0;i<n;i++){
   const j=i*9;
   read(a,j);read(b,j+3);read(c,j+6);
   const d=a.dot(v.crossVectors(b,c));
   volume[i]=d;total+=d;mx+=d*(a.x+b.x+c.x);my+=d*(a.y+b.y+c.y);
   v.subVectors(b,a).cross(w.subVectors(c,a));
   const length=v.length(),nz=length?v.z/length:0;
   normalZ[i]=nz;areas[i]=.5*length;
   const min=Math.min(a.z,b.z,c.z)-base,max=Math.max(a.z,b.z,c.z)-base;
   if(max<=eps&&nz<=-.999999){
    area-=v.z/2;flags[i]=1;
    for(const q of [a,b,c]){
     points.set(q.x+','+q.y,[q.x,q.y]);
     x0=Math.min(x0,q.x);x1=Math.max(x1,q.x);y0=Math.min(y0,q.y);y1=Math.max(y1,q.y)
    }
   }else if(min<=eps)flags[i]=2;
   if(nz<-.001)zones[i]=min>.1&&nz<-Math.SQRT1_2?5:2
  }
  const span=area?Math.min(x1-x0,y1-y0):0;
  const gap=area&&total>0?margin([...points.values()],mx/(4*total),my/(4*total)):null;
  const unsteady=!area||gap==null||gap<Math.max(diameter,.05*height);
  const small=area<(25*diameter)**2||span<10*diameter;
  const ratio=height/Math.max(diameter,span),tall=area>0&&height>=15&&ratio>=3;
  const cavity=cavityFaces(p,volume);
  const rows=labels.map((name,id)=>({name,id,sum:0,largest:-1,face:null}));
  for(let i=0;i<n;i++){
   if(cavity?.contains(i)&&normalZ[i]<-.1)zones[i]=7;
   else if(!area&&flags[i]===2)zones[i]=6;
   else if(flags[i]===1)zones[i]=unsteady?6:small?3:1;
   else if(tall&&!zones[i])zones[i]=4;
   const row=rows[zones[i]];
   row.sum+=areas[i];
   if(areas[i]>row.largest){row.largest=areas[i];row.face=i}
  }
  const keys=order.filter(key=>rows[key].sum>0);
  return {zones,palette,keys,rows,area,height,span,gap,ratio,cavityCount:cavity?.count}
 }

 function advice(map,id){
  const metricGap=map.gap==null?'无法核对重心投影。':'实体重心投影至支承边的最小有向距离为 '+metric(map.gap)+' mm。';
  return [
   '此处未触发局部几何提示。仍需检查整体附着力、实际料盘和切片路径。',
   '此面直接贴床。请核实打印板类型、清洁状况和热床调平。',
   '向下的斜面或近床悬垂。请查看切片层间搭接、冷却和桥接。',
   '贴床短边跨度约 '+metric(map.span)+' mm。优先尝试更宽的底面，按需评估外侧 Brim 并检查间距。',
   '高度约为贴床短边的 '+metric(map.ratio)+' 倍。请尝试侧放，检查细长部位及稳定支撑。',
   '相对竖直方向的悬垂角超过 45°。'+(part.support==='off'?'本款已关闭支撑。':'')+'请在切片中核对桥接跨度、支撑落点及冷却。',
   map.area?metricGap+'请换更稳的底面，检查重心和支撑。':'未找到完整平面接触。红色标出最低点相邻面，请换面或复核支撑。',
   '检测到 '+map.cavityCount+' 个疑似封闭内腔。点下方「封闭腔顶」单独查看，核对桥接跨度及内部支撑能否取出。'
  ][id]
 }
 function header(){
  return '<div class="mapTitle"><b class="cut">'+esc(part?.name||'请选择零件')+'</b>'+
   (part?.qty>1?'<small>第 '+Number(copyNo)+' 件</small>':'')+'</div>'+
   '<div class="mapNotice">几何风险 · 无法检测实机状态</div>'
 }
 function footer(){
  return state.plates?'<button id="mapPlate" class="soft">整盘安全检查</button>':''
 }
 function bindPlate(){bind('mapPlate',()=>{if(!locked&&state.plates)exportCheck('project')})}
 function notice(message,action=false){
  $('safetyPanel').innerHTML=header()+'<p class="mapNote">'+esc(message)+'</p>'+
   (action?'<button class="soft" id="mapToPart">查看单件热图</button>':'')+footer();
  bind('mapToPart',show3D);bindPlate()
 }
 function syncPanel(){
  if(reviewMode!=='safety'||!$('safetyPanel'))return;
  if(!part||!view){notice(!part?'请先选择一个零件。':'交互视图不可用。请确认 WebView2 环境。');return}
  if(pickingFace){notice('请选定贴床面或退出选面，再查看热图。');return}
  if(!has3D(part)){notice('请先转换并分析零件，静态图片不能用于风险判断。');return}
  if(page==='bed'||isPhoto()){notice('请切回单件模型，核对这一件的风险区域。',true);return}
  if(current&&current.part===part&&current.plates===state.plates&&current.copy===copyNo)return;
  notice('正在读取当前朝向…');
  // Changing an input can invalidate a placed mesh without changing the tab.
  queueMicrotask(()=>{
   if(reviewMode==='safety'&&current&&current.plates!==state.plates&&page==='part'&&!pickingFace&&!isPhoto())renderScene()
  })
 }

 function choose(ctx,id,face=null,solo=false,world=null){
  if(current!==ctx)return;
  const {map,model}=ctx,row=map.rows[id],manual=face!==null;
  if(!row)return;
  ctx.selected=id;ctx.solo=solo;
  model.focusRisk(id,solo,face??row.face,!manual,world);
  const detail=$('mapDetail');
  detail.style.setProperty('--zone',palette[id]);
  detail.innerHTML='<strong>'+row.name+'</strong><span>'+esc(advice(map,id))+'</span>';
  $('mapSolo').disabled=false;$('mapSolo').setAttribute('aria-pressed',String(solo));
  $('mapSolo').textContent=solo?'显示其余表面':'仅看此类';
  $('mapClear').disabled=false;
  for(const b of $('safetyPanel').querySelectorAll('[data-zone]'))b.setAttribute('aria-pressed',String(+b.dataset.zone===id));
  if(manual)detail.scrollIntoView({block:'nearest'})
 }
 function describe(ctx){
  const {map,model}=ctx,panel=$('safetyPanel');
  const rows=map.keys.map(i=>'<button data-zone="'+i+'" style="--zone:'+palette[i]+'" aria-pressed="false"><i></i>'+
    map.rows[i].name+'<small>'+metric(map.rows[i].sum)+' mm²</small></button>').join('');
  const legend=[red,orange,yellow,green].map((c,i)=>'<span><i style="--zone:'+c+'"></i>'+['重点','稳定性','留意','较低'][i]+'</span>').join('');
  const guard=state.plates?.risks?.[part.id];
  panel.innerHTML=header()+
   '<div class="mapStats"><span>贴床面积<b>'+metric(map.area)+' mm²</b></span><span>打印高度<b>'+metric(map.height)+' mm</b></span></div>'+
   '<div class="mapLegend">'+legend+'</div><section id="mapDetail" aria-live="polite"></section>'+
   '<div class="mapTools"><button id="mapSolo" disabled>仅看此类</button><button id="mapClear" disabled>还原热图</button></div>'+
   '<div class="mapZones">'+rows+'</div>'+
   '<small class="mapNote">'+esc(ctx.note)+'</small>'+
   (guard?.level==='high'?'<p class="mapWarn">本款有较高风险提示，请复核各副本。采用参数后仍需检查。</p>':'')+
   (map.cavityCount==null?'<p class="mapWarn">网格规模或拓扑超出当前内腔预览范围，需另行核对内腔。</p>':'')+
   footer()+'<small class="mapNote">颜色仅供定位。列表面积按同类三角面汇总；稳定性按均匀实体估算，未计实际填充、Brim 和支撑。</small>';
  const explain=()=>{
   const id=map.keys[0],detail=$('mapDetail');
   detail.style.setProperty('--zone',palette[id]);
   detail.innerHTML='<strong>'+map.rows[id].name+'</strong><span>'+esc(advice(map,id))+'</span>'
  };
  bind('mapSolo',()=>choose(ctx,ctx.selected,null,!ctx.solo));
  bind('mapClear',()=>{
   ctx.selected=null;ctx.solo=false;model.focusRisk();model.reset();
   for(const b of panel.querySelectorAll('[data-zone],#mapSolo'))b.setAttribute('aria-pressed','false');
   $('mapSolo').textContent='仅看此类';$('mapSolo').disabled=$('mapClear').disabled=true;explain()
  });
  for(const b of panel.querySelectorAll('[data-zone]')){
   const id=+b.dataset.zone;
   b.onclick=()=>choose(ctx,id,null,id===7)
  }
  bindPlate();panel.scrollTop=0;explain()
 }

 function render(){
  if(reviewMode!=='safety'||!part||!view||pickingFace||page==='bed'||isPhoto()||!has3D(part)){
   current=null;view?.setRiskMap(null);syncPanel();return false
  }
  const item=currentItem(),cut=currentCut(part),k=part.geo?downKey():'';
  const down=item?'-Z':k||'-Z';
  const p=part,model=view,index=copyNo;
  if(current?.model===model&&current.part===p&&current.plates===state.plates&&current.copy===index&&current.down===down&&current.cut===cut&&current.key===model.key){
   $('sceneLabel').textContent=current.label;$('sceneHelp').textContent=current.help;
   return true
  }
  model.setRiskMap(null);
  // Use a separate display key for cuts so an overlay cannot replace the
  // main viewer’s CAD hole list on an already loaded cut preview.
  const draft=item?'placed/'+encodeURIComponent(item.mesh)+'?safety='+(++serial):
    cut?cutURL(cut)+'?safety=1':p.geo?'':'draft/'+job.key+'/'+encodeURIComponent(p.id);
  const label=item?'排盘后 · 第 '+index+' 件 · 实际摆放方向':!p.geo?'快速预览 · 原始朝向':k?'排盘前 · '+faceText(k)+' 朝下':'排盘前 · 原始朝向';
  const help='点击区域查看原因　·　拖动旋转　·　滚轮缩放';
  const note=item?'按该副本的最终模型与朝向检查，实际支撑请核对切片。':
    !p.geo?'轻量网格仅供初看。请先分析并排盘。':
    !k?'自定义旋转或缺少稳定面，当前仅看原始朝向。请排盘后再核对。':
    cut?'镂空预览包含已设孔补偿。排盘后请复核最终朝向。':'当前按原孔径检查。排盘后请复核实际补偿和朝向。';
  const ctx=current={model,part:p,plates:state.plates,copy:index,down,cut,label,help,note};
  $('sceneLabel').textContent=label;$('sceneHelp').textContent=help;
  notice('正在按三角面检查接触、悬垂和内腔…');
  const loading=model.part({id:p.id,signature:p.signature,geo:{holes:[]}},'',draft);
  model.setDown(down);ctx.key=model.key;
  const live=()=>current===ctx&&model===view&&p===part&&!model.dead&&reviewMode==='safety';
  loading.then(()=>{
   if(!live())return;
   if(!model.items.length||model.message)throw Error(model.message||'读取三维模型失败');
   const machine=job.settings.machine,nozzle=job.settings.nozzle;
   ctx.map=inspect(model,Number(state.profiles?.[machine]?.nozzles?.[nozzle-1])||.4);
   if(!ctx.map.keys.length)throw Error('未找到可供检查的三角面。');
   model.setRiskMap(ctx.map,(i,world)=>choose(ctx,ctx.map.zones[i],i,ctx.solo,world));
   describe(ctx)
  }).catch(e=>{
   if(live()){model.setRiskMap(null);current=null;notice('热图不可用。'+e.message)}
  });
  return true
 }
 return {render,syncPanel}
})();
function renderSafetyMap(){return riskOverlay.render()}
function refreshSafetyPanel(){riskOverlay.syncPanel()}
