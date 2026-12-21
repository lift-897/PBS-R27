'use strict';
(()=>{
 const labels={'-X':'−X 左端','+X':'+X 右端','-Y':'−Y 前端','+Y':'+Y 后端','-Z':'−Z 底面','+Z':'+Z 顶面'};
 const order=Object.keys(labels),fmt=x=>Number(x.toPrecision(4)),pct=x=>fmt(x*100)+'%';
 const sheet=document.createElement('dialog'); sheet.id='feDialog';document.body.append(sheet);
 let data,item,model,observer,az,el,zoom,layer='faces',pending=false;
 function create(){
  sheet.innerHTML=`<div class="feTop"><h2>静力初筛</h2><strong>${esc(item.name)}</strong>
   <span class="spacer"></span><small>有限元 · 实心近似</small><button id="feClose" aria-label="关闭静力初筛">关闭</button></div>
   <div class="feBody"><div>
   <div class="feArt"><div class="feTools"><button id="feFaces">固定与载荷</button><button id="feStress" disabled>等效应力</button>
   <button id="feDisp" disabled>位移</button><button id="feReset" class="feShortcut">复位</button></div>
   <canvas id="feCanvas" aria-label="单件有限元网格，可拖动旋转、滚轮缩放"></canvas><div class="feLegend" id="feLegend">正在生成体素网格</div></div>
   <div id="feResults" aria-live="polite"></div>
   <div id="feGrid" class="feFoot"></div>
   </div>
   <div class="feParams">
    <label>网格精度<select id="feDetail"><option value="regular">常规 · 双网格检查</option><option value="dense">细化 · 双网格检查</option></select></label>
    <div class="feGroup"><label>固定端 · 全约束<select id="feFixed"></select></label><label>受力端 · 均布<select id="feLoad"></select></label></div>
    <small id="feAreas">端面按摆盘后的坐标识别</small>
    <div class="feGroup"><label>弹性模量 E（MPa）<input type="number" id="feE" min="0" step="any" placeholder="填入有效模量"></label><label>泊松比 ν<input type="number" id="feNu" step="any" placeholder="据试验或材料表"></label></div>
    <div>总载荷分量（N）<div class="feGroup feVector">${['X','Y','Z'].map(a=>'<label>F'+a+'<input type="number" id="fe'+a+'" value="0" step="any"></label>').join('')}</div></div>
    <small>力沿打印坐标轴，向下为负 Z。材料参数请用同工艺试样数据，勿将填充率直接换算为模量。</small>
    <button class="primary" id="feSolve" disabled>开始计算</button><div id="feStatus" role="status"></div><div id="feError" role="alert"></div>
   </div></div>
   <div class="feBox feAlert">仅比较静态工况。按均匀、各向同性、线弹性实心件估算，未模拟填充、层间结合、螺栓接触、疲劳和冲击。不能据此判定安全载荷或打印是否合格。</div>
   <div class="feFoot">全约束与均布载荷覆盖所选最外平面上的全部可辨认区域。细孔、薄壁、圆角与应力集中可能失真。显示未变形体素，峰值取单元高斯点。改变形状后请重新排盘。</div>`;
  bind('feClose',()=>sheet.close());
  bind('feReset',()=>{az=.63;el=.57;zoom=1;draw()});
  bind('feFaces',()=>{layer='faces';draw()});
  bind('feStress',()=>{layer='stress';draw()});
  bind('feDisp',()=>{layer='displacement';draw()});
  bind('feDetail',()=>submit(false));
  for(const id of ['feFixed','feLoad','feX','feY','feZ','feE','feNu']){
   $(id).oninput=()=>{clearResult();draw()};
  }
  bind('feSolve',()=>submit(true));
  let last;
  const c=$('feCanvas');
  c.onpointerdown=e=>{c.setPointerCapture(e.pointerId);last=[e.clientX,e.clientY]};
  c.onpointermove=e=>{if(!last)return;az-=(e.clientX-last[0])*.009;el=Math.max(-1.52,Math.min(1.52,el+(e.clientY-last[1])*.009));last=[e.clientX,e.clientY];draw()};
  c.onlostpointercapture=()=>last=null;
  c.onwheel=e=>{e.preventDefault();zoom=Math.max(.42,Math.min(4,zoom*Math.exp(-e.deltaY*.001)));draw()};
  observer=new ResizeObserver(()=>draw());observer.observe(c);
 }
 function clearResult(){
  onlyInputs();
  $('feError').textContent='';$('feResults').replaceChildren();
  $('feStress').disabled=$('feDisp').disabled=true;
  if(data)delete data.result;layer='faces';
 }
 function onlyInputs(){
  if(!data)return;
  const fix=$('feFixed').value,load=$('feLoad').value;
  $('feAreas').textContent=['固定','受力'].map((t,i)=>{const a=data.areas[[fix,load][i]];return a?t+' '+fmt(a[0])+' / '+fmt(a[1]):t+'未选'}).join('　')+' mm²（网格 / 实体）';
 }
 function settings(){
  const number=id=>$(id).valueAsNumber;
  const o={fixed:$('feFixed').value,load:$('feLoad').value,e:number('feE'),nu:number('feNu'),force:['X','Y','Z'].map(a=>number('fe'+a))};
  if(!o.fixed||!o.load||o.fixed===o.load)throw Error('请核对网格，选择两个不同的平端面。');
  if(!(o.e>0)||!(o.nu>-.9&&o.nu<.49))throw Error('请填写正弹性模量和 −0.9 到 0.49 之间的泊松比。');
  if(!(Math.hypot(...o.force)>0))throw Error('请填写三个力分量，合力应大于零。');
  return o
 }
 async function submit(solve){
  if(locked||pending)return;
  let send;
  try{send=solve?{...settings(),meshId:data.meshId}:{}}catch(e){$('feError').textContent=e.message;return}
  pending=locked=true;clearResult();
  if(!solve){data=model=null;$('feGrid').textContent='';$('feAreas').textContent='';$('feFixed').replaceChildren();$('feLoad').replaceChildren();draw()}
  sheet.querySelectorAll('.feParams input,.feParams select,.feParams button,#feClose').forEach(b=>b.disabled=true);
  $('feStatus').textContent=solve?'正在求解两档网格，核对反力平衡…':'正在划分网格并识别平端面…';
  try{
   await req('statics',{...send,key:job.key,itemId:item.id,mode:solve?'solve':'preview',detail:$('feDetail').value});
   await waitDone();
   const d=(await req('state')).toolResult;
   if(d?.itemId!==item.id||!d.cells?.length)throw Error('排盘已变化，请重试。');
   data=d;
   if(!solve){
    const opts='<option value="">请选择</option>'+options(Object.fromEntries(d.available.map(k=>[k,labels[k]])),null);
    $('feFixed').innerHTML=opts;$('feLoad').innerHTML=opts;
   }
   model=surfaces(d);
   $('feGrid').textContent=(d.hasCut?'已镂空 · ':'当前排盘 · ')+d.cells.length+' 个六面体单元 · 单元尺寸 '+d.step.map(fmt).join(' × ')+' mm · 体积偏差 '+pct(d.delta)+'。拖动旋转，滚轮缩放。';
   $('feSolve').textContent=d.hasCut?'计算并对比镂空前后':'开始计算';
   onlyInputs();
   if(solve){layer='stress';$('feStress').disabled=$('feDisp').disabled=false;summary(d)}
   draw()
  }catch(e){$('feError').textContent=e.message}
  finally{
   $('feStatus').textContent='';locked=pending=false;
   sheet.querySelectorAll('.feParams input,.feParams select,.feParams button,#feClose').forEach(b=>b.disabled=false);
   $('feSolve').disabled=!data;
  }
 }
 function summary(d){
  const r=d.result;
  const values=(a,b)=>'<div class="feGroup feResult"><div>峰值等效应力<b>'+fmt(a)+' MPa</b></div><div>最大位移<b>'+fmt(b)+' mm</b></div></div>';
  let body=values(r.stress,r.travel)+'粗网格为 '+fmt(r.coarse.stress)+' MPa、'+fmt(r.coarse.travel)+' mm。两档差异分别为 '+pct(r.change.stress)+'、'+pct(r.change.travel)+'。';
  if(Math.max(r.change.stress,r.change.travel)>.1)body+='<span class="feHot">两档结果相差超过 10%，网格敏感。加密复查，峰值附近请做贴体分析。</span>';
  if(r.travel>.02*Math.max(...d.dims.map((n,i)=>n*d.step[i])))body+='<span class="feHot">位移超过最长边的 2%，小变形假设可能失效。</span>';
  if(d.baseline){
   const a=d.baseline,delta=(v,v0)=>v0>0?((v>=v0?'+':'')+pct(v/v0-1)):'无可比值';
   body+='<div class="feFoot">同工况镂空前为 '+fmt(a.stress)+' MPa、'+fmt(a.travel)+' mm。网格体积减少 '+pct(a.removed)+'，镂空后峰值变化 '+delta(r.stress,a.stress)+'，位移变化 '+delta(r.travel,a.travel)+'。</div>';
   if(Math.max(a.change.stress,a.change.travel)>.1)body+='<span class="feHot">镂空前的粗细网格差异也超过 10%，请谨慎比较。</span>';
  }
  if(d.baselineIssue)body+='<span class="feHot">仅展示镂空后结果。'+esc(d.baselineIssue)+'</span>';
  $('feResults').innerHTML='<div class="feBox">'+body+'</div>';
 }
 // Emit exposed faces of the *solved* voxel mesh, with a stable material legend.
 function surfaces(g){
  const have=new Set(g.cells.map(v=>v.join(','))),out=[],masks=order.map(s=>new Set(g.faces[s]||[]));
  g.cells.forEach((cell,i)=>{
   for(let s=0;s<6;s++){
    const a=s>>1,sign=s%2?1:-1,nb=cell.slice();nb[a]+=sign;
    if(have.has(nb.join(',')))continue;
    const b=(a+1)%3,c=(a+2)%3;
    const centroid=cell.map((n,k)=>(n+.5-g.dims[k]/2)*g.step[k]);centroid[a]+=sign*g.step[a]*.5;
    const corners=[[-1,-1],[1,-1],[1,1],[-1,1]].map(([u,v])=>{const p=centroid.slice();p[b]+=.5*u*g.step[b];p[c]+=.5*v*g.step[c];return p});
    out.push({i,a,sign,plane:masks[s].has(i)?order[s]:'',centroid,corners})
   }
  });
  return out
 }
 const scale=[[64,90,213],[40,185,207],[110,215,147],[255,207,96],[244,102,81]];
 function heat(v){const q=Math.max(0,Math.min(4,v*4)),i=Math.min(3,Math.floor(q));return scale[i].map((c,j)=>c+(q-i)*(scale[i+1][j]-c))}
 function draw(){
  const c=$('feCanvas'); if(!c||!sheet.open)return;
  const w=c.clientWidth,h=c.clientHeight,dpr=Math.min(2,devicePixelRatio||1);if(!w||!h)return;
  const ctx=c.getContext('2d'); c.width=w*dpr;c.height=h*dpr;ctx.scale(dpr,dpr);
  if(!model||!data)return;
  const fix=$('feFixed').value,load=$('feLoad').value;
  const cos=Math.cos(az),sin=Math.sin(az),ce=Math.cos(el),se=Math.sin(el);
  const right=[cos,sin,0],up=[-sin*se,cos*se,ce],eye=[sin*ce,-cos*ce,se];
  const dot=(a,b)=>a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
  const size=data.dims.map((n,i)=>n*data.step[i]), span=e=>size.reduce((s,n,i)=>s+n*Math.abs(e[i]),0);
  const mag=Math.min((w-76)/span(right),(h-64)/span(up))*zoom;
  const project=p=>[w*.5+mag*dot(p,right),h*.5-mag*dot(p,up)];
  const result=data.result,key=layer==='stress'?'stress':'travel',grad=layer!=='faces'&&result;
  const visible=model.filter(f=>eye[f.a]*f.sign>1e-5);
  visible.sort((a,b)=>dot(a.centroid,eye)-dot(b.centroid,eye));
  for(const f of visible){
   const base=grad?heat(result[layer+'Map'][f.i]/(result[key]||1)):
     f.plane&&f.plane===fix?[100,190,255]:f.plane&&f.plane===load?[255,171,82]:[117,203,188];
   const light=.74+.19*Math.abs(eye[f.a])+.06*f.sign*(f.a===2?1:.3);
   ctx.fillStyle='rgb('+base.map(v=>Math.round(light*v)).join(',')+')';
   ctx.beginPath();f.corners.forEach((p,j)=>{const [x,y]=project(p);j?ctx.lineTo(x,y):ctx.moveTo(x,y)});ctx.closePath();ctx.fill();
   ctx.strokeStyle=grad?ctx.fillStyle:'#10212170';ctx.lineWidth=grad ? .8 : .65;ctx.stroke()
  }
  function arrow(x,y,dir,len,color,text){
   const dx=dot(dir,right)*len,dy=-dot(dir,up)*len;
   ctx.strokeStyle=ctx.fillStyle=color;ctx.lineWidth=2;ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(x+dx,y+dy);ctx.stroke();
   const angle=Math.atan2(dy,dx);ctx.beginPath();ctx.moveTo(x+dx,y+dy);
   for(const a of [angle+.48,angle-.48])ctx.lineTo(x+dx-7*Math.cos(a),y+dy-7*Math.sin(a));
   ctx.fill();ctx.font='bold 12px sans-serif';ctx.fillText(text,x+dx+4,y+dy+3)
  }
  [[1,0,0],[0,1,0],[0,0,1]].forEach((v,i)=>arrow(36,h-36,v,25,['#ff9a85','#8be3a6','#72caff'][i],'XYZ'[i]));
  const F=['X','Y','Z'].map(k=>$('fe'+k).valueAsNumber),total=Math.hypot(...F);
  if(load&&total>0&&Number.isFinite(total)){
   const ends=model.filter(f=>f.plane===load);
   if(ends.length){
    const center=[0,1,2].map(k=>ends.reduce((s,f)=>s+f.centroid[k],0)/ends.length);
    const [x,y]=project(center);arrow(x,y,F.map(v=>v/total),36,'#ffb354','F')
   }
  }
  $('feLegend').innerHTML=grad?'<span>0</span><i class="feRamp"></i><span>'+fmt(result[key])+(key==='stress'?' MPa':' mm')+'</span>':
    '<span style="color:#85caff">■ 固定端 '+esc(fix)+'</span><span style="color:#ffb354">■ 受力端 '+esc(load)+'</span><span>打印坐标 · Z 向上</span>';
  ['feFaces','feStress','feDisp'].forEach((id,i)=>$(id).setAttribute('aria-pressed',String(layer===['faces','stress','displacement'][i])))
 }
 sheet.oncancel=e=>{if(pending)e.preventDefault()};
 sheet.onclose=()=>{observer?.disconnect();model=data=null;sheet.replaceChildren()};
 bind('staticCheck',()=>{
  if(locked)return;
  item=currentItem()||state.plates?.trays.flat().find(x=>x.part===part?.id&&x.copy===copyNo);
  if(!item)return msg('请先应用改孔或镂空，再自动排盘并选中一件。');
  az=.63;el=.57;zoom=1;layer='faces';create();sheet.showModal();submit(false)
 })
})();
