/* Local, Z-up millimetre viewer. Hole outlines are projected from CAD
   features, separately from the (unmodified) preview tessellation. */
(() => {
'use strict';
const T=window.THREE,V=T.Vector3, Z=new V(0,0,1);
const vec=a=>new V().fromArray(a);
const bg='#0d1b1c',cyan='#67dbff',orange='#ffb54b',compensated='#67dfae';
const selectedPart=0x44cfaa;
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
function readSTL(buf){
  const view=new DataView(buf), count=buf.byteLength>=84?view.getUint32(80,true):0;
  let pos;
  if(count && 84+count*50<=buf.byteLength){
    pos=new Float32Array(count*9);
    for(let i=0,k=0;i<count;i++){
      const start=96+i*50;
      for(let j=0;j<9;j++)pos[k++]=view.getFloat32(start+4*j,true);
    }
  }else{
    const numbers=[];
    const re=/\bvertex\s+([+\-.\deE]+)\s+([+\-.\deE]+)\s+([+\-.\deE]+)/gi;
    for(const r of new TextDecoder().decode(buf).matchAll(re))numbers.push(+r[1],+r[2],+r[3]);
    pos=new Float32Array(numbers);
  }
  if(!pos.length || pos.length%9 || !pos.every(Number.isFinite))throw Error('网格数据不完整');
  const g=new T.BufferGeometry();
  g.setAttribute('position',new T.BufferAttribute(pos,3));
  g.computeVertexNormals(); g.computeBoundingBox(); g.center(); g.computeBoundingBox();
  return g;
}
// Match the signed-permutation matrices in layout.pose. The selected face
// identifies its outward normal, so the printer's up axis is its opposite.
const downMatrices={
  '-Z':[1,0,0, 0,1,0, 0,0,1],Z:[1,0,0, 0,-1,0, 0,0,-1],
  '-X':[0,1,0, 0,0,1, 1,0,0],X:[0,1,0, 0,0,-1, -1,0,0],
  '-Y':[0,0,1, 1,0,0, 0,1,0],Y:[0,0,1, -1,0,0, 0,-1,0]
};
const validFace=k=>Object.prototype.hasOwnProperty.call(downMatrices,k);
function normalKey(n){
  const axis=Math.abs(n.x)>=Math.abs(n.y)&&Math.abs(n.x)>=Math.abs(n.z)?'x':Math.abs(n.y)>=Math.abs(n.z)?'y':'z';
  return (n[axis]<0?'-':'')+axis.toUpperCase();
}
function contact(g,key){
  const i='XYZ'.indexOf(key.slice(-1)),sign=key[0]==='-'?-1:1;
  const edge=(sign>0?g.boundingBox.max:g.boundingBox.min).getComponent(i);
  const p=g.attributes.position.array,n=g.attributes.normal.array;
  const patches=[],segments=[],points=[];
  const near=j=>Math.abs(p[j+i]-edge)<=.00005;
  for(let j=0;j<p.length;j+=9){
    const a=near(j),b=near(j+3),c=near(j+6);
    if(a&&b&&c&&n[j+i]*sign>=.999999){patches.push(j);continue}
    if(a&&b)segments.push(j,j+3);
    if(b&&c)segments.push(j+3,j+6);
    if(c&&a)segments.push(j+6,j);
    if(a)points.push(j);if(b)points.push(j+3);if(c)points.push(j+6);
  }
  // Shared triangle edges cancel, leaving the true contact perimeter.
  if(patches.length){
    const outline=new Map(),point=j=>p[j]+','+p[j+1]+','+p[j+2];
    for(const j of patches){
      for(let t=0;t<3;t++){
        const a=j+t*3,b=j+((t+1)%3)*3,u=point(a),v=point(b);
        const k=u<v?u+'|'+v:v+'|'+u;
        if(!outline.delete(k))outline.set(k,[a,b]);
      }
    }
    return {patches,boundary:Array.from(outline.values()),sign,i};
  }
  return {patches,segments,points,sign,i};
}
// Ray-test only the small subset of triangles along each line of sight.
// This works with both rendering backends, without reading GPU pixels.
function occluder(g){
  const p=g.attributes.position.array,indices=Array.from({length:p.length/9},(_,i)=>i*9);
  const a=new V(),b=new V(),c=new V(),hit=new V(),ray=new T.Ray();
  function build(start,end){
    const box=new T.Box3();
    for(let f=start;f<end;f++){
      const i=indices[f];
      for(let j=i;j<i+9;j+=3)box.expandByPoint(a.fromArray(p,j));
    }
    const ext=box.getSize(a);
    const k=ext.x>ext.y&&ext.x>ext.z?0:ext.y>ext.z?1:2;
    if(end-start<=16)return {box,start,end};
    const mid=3*box.getCenter(b).getComponent(k);
    let left=start,right=end;
    while(left<right){
      const i=indices[left]+k;
      if(p[i]+p[i+3]+p[i+6]<mid)left++;
      else{const tmp=indices[--right];indices[right]=indices[left];indices[left]=tmp}
    }
    if(Math.min(end-left,left-start)<(end-start)*.06)left=(start+end)>>1;
    return {box,l:build(start,left),r:build(left,end)};
  }
  const root=build(0,indices.length);
  function blocked(node){
    if(!ray.intersectsBox(node.box))return false;
    if(node.l)return blocked(node.l)||blocked(node.r);
    for(let f=node.start;f<node.end;f++){
      const i=indices[f];
      if(ray.intersectTriangle(a.fromArray(p,i),b.fromArray(p,i+3),c.fromArray(p,i+6),false,hit))return true;
    }
    return false;
  }
  return (point,dir,inverse)=>{
    ray.direction.copy(dir).applyMatrix3(inverse);
    ray.origin.copy(point).applyMatrix3(inverse).addScaledVector(ray.direction,.001);
    return blocked(root);
  };
}
function ring(h,mat){
  const n=vec(h.axis).applyMatrix3(mat).normalize(),p=vec(h.center).applyMatrix3(mat);
  const u=h.dirX?vec(h.dirX).applyMatrix3(mat):new V().crossVectors(n,Math.abs(n.z)<.9?Z:new V(0,1,0)).normalize();
  const v=h.dirY?vec(h.dirY).applyMatrix3(mat):new V().crossVectors(n,u);
  const w=(h.d||h.w)/2,b=(h.d||h.h)/2,r=h.d?w:(h.r||0);
  const pts=[],corners=[];
  for(let k=0;k<4;k++){
    const count=r?12:1;
    for(let j=0;j<=(r?count:0);j++){
      const a=(k+j/count)*Math.PI/2;
      const x=(k===0||k===3?1:-1)*(w-r)+r*Math.cos(a);
      const y=(k<2?1:-1)*(b-r)+r*Math.sin(a);
      corners.push(p.clone().addScaledVector(u,x).addScaledVector(v,y));
    }
  }
  corners.forEach((q,i)=>{
    const next=corners[(i+1)%corners.length],length=q.distanceTo(next);
    if(length<1e-7)return;
    const pieces=Math.min(24,Math.ceil(length/Math.max(1,Math.min(w,b))));
    for(let j=0;j<pieces;j++)pts.push(q.clone().lerp(next,j/pieces));
  });
  return {h,p,n,pts,w,b};
}

window.ModelView=class ModelView {
  constructor(element,onSelectHole,onSelectItem){
    this.el=element;this.select=onSelectHole||(()=>{});
    this.selectItem=onSelectItem||(()=>{});
    this.root=document.createElement('div');
    this.root.style.cssText='position:relative;overflow:hidden;width:100%;height:100%;background:'+bg+';user-select:none;touch-action:none';
    element.append(this.root);
    const canvas=()=>{
      const c=document.createElement('canvas');
      c.style.cssText='position:absolute;display:block;inset:0;width:100%;height:100%;outline:none';
      this.root.append(c);return c;
    };
    const surface=canvas();
    try{
      const ctx=surface.getContext('webgl2',{alpha:false,antialias:true})||surface.getContext('webgl',{alpha:false,antialias:true});
      if(!ctx)throw Error('no webgl');
      this.renderer=new T.WebGLRenderer({canvas:surface,context:ctx,antialias:true,alpha:false});
      this.renderer.setClearColor(bg);
    }catch{surface.remove(); this.renderer=null;}
    this.overlay=canvas();this.pen=this.overlay.getContext('2d');
    this.camera=new T.OrthographicCamera(-100,100,100,-100,.01,100000);
    this.camera.up.copy(Z);this.camera.position.set(250,-350,380);
    this.cam=this.camera;
    this.controls=new T.OrbitControls(this.camera,this.overlay);
    this.controls.screenSpacePanning=true;
    this.controls.minZoom=.12; this.controls.maxZoom=70;
    this.controls.addEventListener('change',()=>this.queue());
    this.scene=new T.Scene();
    this.scene.add(new T.HemisphereLight(0xf7f7f4,0x8e8b86,.58));
    for(const [x,y,z,c,t] of [[-1,-2,4,0xfff8ed,.76],[3,1,1,0xdce8fa,.39],[-2,3,1,0xffddab,.42]]){
      const l=new T.DirectionalLight(c,t);l.position.set(x,y,z);this.scene.add(l);
    }
    this.group=new T.Group();this.scene.add(this.group);
    this.epoch=0;this.items=[];this.rings=[];this.hits=[];this.size=new V(160,160,80);
    this.orientation=new T.Matrix3();this.inverse=new T.Matrix3();this.contacts={};this.down='-Z';
    this.message='选择零件以查看模型';this.mode='empty';
    const local=e=>{const r=this.overlay.getBoundingClientRect();return [e.clientX-r.left,e.clientY-r.top]};
    let start;
    this.overlay.addEventListener('pointerdown',e=>{start=e.button===0?[...local(e),e.pointerId,this.epoch]:null});
    this.overlay.addEventListener('pointercancel',()=>{start=null;this.hoverFace(null)});
    this.overlay.addEventListener('pointerleave',()=>this.hoverFace(null));
    this.overlay.addEventListener('pointermove',e=>{
      if(e.buttons){
        const [x,y]=local(e);
        if(start&&Math.hypot(x-start[0],y-start[1])>=4)start=null;
        if(this.hovered)this.hoverFace(null);
        return;
      }
      if(this.faceMode&&this.mode==='part'){
        const key=this.pickFace(...local(e));
        this.hoverFace(key);this.overlay.style.cursor=key?'pointer':'grab';
      }else if(this.onSurface||this.riskMap)this.overlay.style.cursor='crosshair';
      else this.overlay.style.cursor=this.mode==='bed'||this.pick(...local(e))?'pointer':'grab';
    });
    this.overlay.addEventListener('pointerup',e=>{
      const [x,y]=local(e);
      if(start&&start[2]===e.pointerId&&start[3]===this.epoch&&Math.hypot(x-start[0],y-start[1])<4){
        if(this.mode==='bed'){
          const id=this.pickItem(x,y);
          if(id)this.selectItem(id);
        }else if(this.riskMap){
          const hit=this.surfaceHit(x,y);
          if(hit)this.riskMap.pick(hit.triangle,hit.world);
        }else if(this.onSurface){
          const hit=this.surfaceHit(x,y);
          if(hit)this.onSurface(hit);
        }else if(this.faceMode){
          const key=this.pickFace(x,y);
          if(key){this.faceSelected=key;this.queue();this.onFace?.(key)}
        }else{
          const h=this.pick(x,y);
          if(h){this.active=h.id;this.queue();this.select(h.id)}
        }
      }
      start=null;
    });
    this.root.addEventListener('dblclick',()=>{if(!this.faceMode)this.reset()});
    this.obs=new ResizeObserver(()=>this.resize());this.obs.observe(this.root);this.resize();
  }
  resize(){
    if(this.dead)return;
    this.W=this.root.clientWidth;this.H=this.root.clientHeight;
    if(!this.W||!this.H)return;
    const d=this.dpr=Math.min(2,window.devicePixelRatio||1);
    if(this.renderer){this.renderer.setPixelRatio(d);this.renderer.setSize(this.W,this.H,false)}
    this.overlay.width=Math.round(d*this.W);this.overlay.height=Math.round(d*this.H);
    this.pen.setTransform(d,0,0,d,0,0);this.fit();this.queue();
  }
  fit(){
    const s=this.size,c=this.camera;
    const aspect=(this.W||1)/(this.H||1);
    const dir=this.viewDir||new V(.6,-.75,.87).normalize();
    const right=new V().crossVectors(Z,dir).normalize(),up=new V().crossVectors(dir,right).normalize();
    const span=v=>Math.abs(v.x)*s.x+Math.abs(v.y)*s.y+Math.abs(v.z)*s.z;
    const half=Math.max(span(right)/aspect,span(up),.01)*(this.mode==='bed'?.56:.64);
    c.top=half;c.bottom=-half;c.left=-half*aspect;c.right=half*aspect;c.updateProjectionMatrix();
  }
  pose(up){
    this.viewDir=up?new V(0,-.00001,1):this.mode==='bed'?new V(.27,-.7,1.38).normalize():new V(.65,-.88,1.06).normalize();
    const len=Math.max(this.size.length(),1);
    this.camera.near=.001;this.camera.far=len*20;
    this.camera.zoom=1;this.fit();
    this.controls.target.set(0,0,0);
    this.camera.position.copy(this.viewDir).multiplyScalar(4*len);
    this.controls.update();this.queue();
  }
  reset(){this.pose(false)}
  top(){this.pose(true)}
  setFaceMode(enabled,callback,selection){
    this.faceMode=!!enabled;this.onFace=callback;this.hovered=null;
    this.faceSelected=validFace(selection)?selection:null;this.hits=[];this.queue();
  }
  hoverFace(key){
    const next=this.faceMode&&validFace(key)?key:null;
    if(next===this.hovered)return;
    this.hovered=next;this.queue();
  }
  surfaceHit(x,y){
    const obj=this.items[0]?.obj;
    if(this.mode!=='part'||!obj||!this.W||!this.H)return null;
    this.camera.updateMatrixWorld();obj.updateMatrixWorld(true);
    const ray=new T.Raycaster();
    ray.setFromCamera(new T.Vector2(x*2/this.W-1,1-y*2/this.H),this.camera);
    const hit=ray.intersectObject(obj,false)[0];
    // The triangle normal is in the original, unrotated mesh coordinates.
    return hit?.face?{point:obj.worldToLocal(hit.point.clone()).toArray(),normal:hit.face.normal.toArray(),
      triangle:Math.floor(hit.face.a/3),world:hit.point}:null;
  }
  pickFace(x,y){
    const hit=this.surfaceHit(x,y);
    return hit?normalKey(new V(...hit.normal)):null;
  }
  // Temporary display buffers only. Keep the STL, hole data and bed view untouched.
  setRiskMap(data,pick){
    const old=this.riskMap;
    if(old){
      old.obj.geometry.dispose();old.obj.material.dispose();
      old.obj.geometry=old.g;old.obj.material=old.original;
      this.riskMap=null;this.queue();
    }
    if(!data||this.mode!=='part'||!this.items.length)return;
    const {g,obj}=this.items[0],count=g.attributes.position.count;
    const display=new T.BufferGeometry();
    // Share coordinates, not the GPU handle disposed with the overlay.
    display.setAttribute('position',new T.BufferAttribute(g.attributes.position.array,3));
    display.setAttribute('color',new T.BufferAttribute(new Float32Array(count*3),3));
    display.setIndex(new T.BufferAttribute(new Uint32Array(count),1));
    this.riskMap={g,obj,original:obj.material,pick,...data};
    obj.geometry=display;
    obj.material=new T.MeshBasicMaterial({vertexColors:true,polygonOffset:true,polygonOffsetFactor:1,polygonOffsetUnits:1});
    this.focusRisk();
  }
  focusRisk(zone=null,solo=false,triangle=null,align=false,world=null){
    const risk=this.riskMap;
    if(!risk)return;
    const {g,obj,zones,palette}=risk,display=obj.geometry;
    const colors=display.attributes.color,idx=display.index;
    const normal=g.attributes.normal.array,v=new V();
    const rgb=palette.map(color=>new T.Color(color));
    let n=0;
    risk.focus=zone;risk.solo=solo&&zone!==null;
    for(let i=0;i<zones.length;i++){
      const key=zones[i],on=key===zone;
      if(risk.solo&&!on)continue;
      v.fromArray(normal,i*9).applyMatrix3(this.orientation);
      const shade=(.81+.13*v.z+.07*v.x-.06*v.y)*(zone===null||on?1:.32),color=rgb[key];
      for(let j=i*3;j<i*3+3;j++){
        idx.array[n++]=j;
        colors.setXYZ(j,color.r*shade,color.g*shade,color.b*shade);
      }
    }
    display.setDrawRange(0,n);idx.needsUpdate=colors.needsUpdate=true;
    obj.material.side=risk.solo?T.DoubleSide:T.FrontSide;
    risk.mark=null;
    if(triangle!=null){
      const p=g.attributes.position.array,j=triangle*9;
      risk.mark=world||new V().fromArray(p,j).add(v.fromArray(p,j+3)).add(v.fromArray(p,j+6)).multiplyScalar(1/3).applyMatrix3(this.orientation);
      if(align){
        const dir=v.fromArray(normal,j).applyMatrix3(this.orientation).normalize();
        if(Math.abs(dir.z)>.999999){dir.y=-.00001;dir.normalize()}
        this.viewDir=dir;this.camera.zoom=1;this.fit();this.camera.updateProjectionMatrix();
        this.controls.target.set(0,0,0);this.camera.position.copy(dir).multiplyScalar(4*Math.max(1,this.size.length()));this.controls.update();
      }
      risk.markFrom=this.camera.position.clone().sub(this.controls.target).normalize();
    }
    this.queue();
  }
  setDown(key){
    if(!validFace(key))key='-Z';
    if(this.down===key&&this.applied)return;
    this.down=key;
    if(this.mode!=='part'||!this.items.length)return;
    const {g,obj,edges}=this.items[0];
    this.orientation.set(...downMatrices[key]);
    this.inverse.copy(this.orientation).transpose();
    const m4=new T.Matrix4().setFromMatrix3(this.orientation);
    obj.setRotationFromMatrix(m4);if(edges)edges.quaternion.copy(obj.quaternion);
    const oldHeight=this.size.z;
    this.size=g.boundingBox.clone().applyMatrix4(m4).getSize(new V());
    const dz=(oldHeight-this.size.z)/2;
    if(this.floor)this.floor.z+=dz;
    for(const o of this.group.children)if(o!==obj&&o!==edges)o.position.z+=dz;
    this.rings=this.holes.map(h=>ring(h,this.orientation));
    this.applied=true;this.hits=[];this.reset();
  }
  highlight(id){
    this.active=id||null;
    const r=this.rings.find(o=>o.h.id===id);
    if(r){
      const dir=this.camera.position.clone().sub(this.controls.target).normalize();
      let sign=dir.dot(r.n)<0?-1:1;
      const ends=r.h.throughEnds||r.h.openings;
      if(ends?.length&&!ends.includes(sign))sign=ends[0];
      const cap=r.p.clone().addScaledVector(r.n,sign*r.h.depth/2);
      if(dir.dot(r.n)*sign<.72||this.blocked?.(cap,dir,this.inverse)){
        dir.copy(r.n).multiplyScalar(sign);
        if(Math.abs(dir.z)>.999999){dir.y=-1e-5;dir.normalize()}
      }
      this.controls.target.copy(cap);
      this.camera.position.copy(dir).multiplyScalar(this.size.length()*4).add(cap);
      const c=this.camera;
      c.zoom=clamp(Math.min(c.top,c.right)/Math.max(5*r.w,5*r.b,this.size.length()*.09),1,5.5);
      c.updateProjectionMatrix();this.controls.update();
    }
    this.queue();
  }
  clear(){
    this.setRiskMap(null);
    this.epoch++;this.abort?.abort();this.abort=new AbortController();
    for(const o of this.group.children){o.geometry.dispose();o.material.dispose()}
    this.group.clear();this.items=[];this.rings=[];this.hits=[];this.active=null;this.key='';
    this.mode='empty';this.holes=[];this.blocked=null;this.down='-Z';this.applied=false;
    this.orientation.identity();this.inverse.identity();this.contacts={};
    this.onFace=null;this.faceMode=false;this.faceSelected=null;this.hovered=null;
    this.floor=null;this.message='';this.queue();
  }
  async mesh(url){
    const res=await fetch(url,{signal:this.abort.signal,cache:'no-store'});
    if(!res.ok){
      const data=await res.json().catch(()=>({}));
      throw Error(data.error||'无法载入预览文件');
    }
    return readSTL(await res.arrayBuffer());
  }
  show(g,offset,index=0,id=null){
    const color=[0xb9c7cc,0xbdc4cc,0xa6adb6][index%3];
    const m=new T.MeshStandardMaterial({color,roughness:.54,metalness:.2,flatShading:true,polygonOffset:true,polygonOffsetFactor:1,polygonOffsetUnits:1});
    const obj=new T.Mesh(g,m);obj.position.copy(offset);this.group.add(obj);
    const item={g,offset,obj,id,color};this.items.push(item);obj.userData.id=id;
    if(!this.renderer)return;
    if(g.attributes.position.count<310000&&this.items.length<=64){
      const line=new T.LineSegments(new T.EdgesGeometry(g,29),new T.LineBasicMaterial({color:0x283938,transparent:true,opacity:.56}));
      line.position.copy(offset);item.edges=line;this.group.add(line);
    }
  }
  ground(w,h,z,step,bed){
    this.floor={w,h,z,step,bed};
    if(!this.renderer)return;
    if(bed){
      const base=new T.Mesh(new T.PlaneGeometry(w,h),new T.MeshBasicMaterial({color:0x182c2c,side:T.DoubleSide}));
      base.position.z=z-.05;this.group.add(base);
    }
    for(let layer=0;layer<3;layer++){
      const pts=[];
      if(layer===2){
        if(!bed)continue;
        for(let s of [-1,1])pts.push(-w/2,s*h/2,z,w/2,s*h/2,z,s*w/2,-h/2,z,s*w/2,h/2,z);
      }else{
        for(let i=-Math.floor(w/(2*step));i<=w/(2*step);i++)if(Number(i%5===0)===layer)pts.push(i*step,-h/2,z,i*step,h/2,z);
        for(let i=-Math.floor(h/(2*step));i<=h/(2*step);i++)if(Number(i%5===0)===layer)pts.push(-w/2,i*step,z,w/2,i*step,z);
      }
      const lines=new T.BufferGeometry(); lines.setAttribute('position',new T.Float32BufferAttribute(pts,3));
      this.group.add(new T.LineSegments(lines,new T.LineBasicMaterial({color:[0x4d736b,0x689587,0x70d7bb][layer],transparent:true,opacity:bed?[.47,.76,.95][layer]:[.25,.4][layer],depthWrite:false})));
    }
  }
  async part(part,selectedHoleId,draft=''){
    const key=draft||part?.geo&&[part.id,part.signature,...(part.geo.holes||[]).map(h=>h.id)].join(':');
    if(key&&key===this.key){
      // A save can replace the hole records while keeping this same mesh and hole IDs.
      const holes=part.geo?.holes;
      if(holes&&this.holes!==holes){
        this.holes=holes;
        this.rings.forEach((r,i)=>{r.h=holes[i]});
      }
      if(this.active!==selectedHoleId)this.highlight(selectedHoleId);
      else this.queue();
      return this.loading;
    }
    return this.loading=this.loadPart(part,selectedHoleId,draft,key);
  }
  async loadPart(part,selectedHoleId,draft,key){
    this.clear();this.mode='part';this.key=key;const token=this.epoch;
    if(!key){this.message=part?.error||'选择已分析的零件以查看模型';return}
    this.active=selectedHoleId;this.message='正在读取几何…';
    try{
      const g=await this.mesh(draft||('mesh/'+encodeURIComponent(part.id)+'?v='+encodeURIComponent(part.signature||'')));
      if(token!==this.epoch){g.dispose();return}
      this.size=g.boundingBox.getSize(new V());
      this.show(g,new V());
      this.holes=part.geo?.holes||[];
      if(this.holes.length)this.blocked=occluder(g);
      const radius=Math.max(this.size.length(),1);
      const spacing=5*Math.pow(10,Math.floor(Math.log10(radius/40)));
      this.ground(radius*4,radius*4,-this.size.z/2-radius*.003,spacing*(radius/spacing>25?3:1),false);
      this.message='';this.setDown(this.down);if(this.active&&!this.faceMode)this.highlight(this.active);
      this.onReady?.({mode:'part',key});
    }catch(e){if(token===this.epoch){this.key='';this.message=e.message;this.queue()}}
  }
  snapshot(){
    if(this.mode!=='part'||!this.items.length||!this.W||!this.H)throw Error(this.message||'模型仍在准备，请稍后再试。');
    // Composite immediately after rendering, before the WebGL buffer is released.
    const photo=document.createElement('canvas');
    photo.width=this.overlay.width;photo.height=this.overlay.height;
    const ctx=photo.getContext('2d');
    this.draw();
    if(this.renderer)ctx.drawImage(this.renderer.domElement,0,0);
    ctx.drawImage(this.overlay,0,0);
    return photo.toDataURL('image/png');
  }
  pickItem(x,y){
    this.camera.updateMatrixWorld();this.scene.updateMatrixWorld(true);
    const ray=new T.Raycaster();
    ray.setFromCamera(new T.Vector2(x*2/this.W-1,1-y*2/this.H),this.camera);
    return ray.intersectObjects(this.items.map(i=>i.obj),false)[0]?.object.userData.id;
  }
  selectBed(id){
    this.chosen=id;
    for(const i of this.items)if(i.id)i.obj.material.color.setHex(i.id===id?selectedPart:i.color);
    this.queue();
  }
  async bed(tray,limits,machine,id,model){
    this.chosen=id;
    this.clear();this.mode='bed';const token=this.epoch;
    if(!tray?.length||!limits){this.message='暂无排盘数据';return}
    const [a,b,y1]=limits,[w,h]=model?.bed||[b,y1];
    this.message='正在读取排盘…';this.machine=machine;
    try{
      const cache=new Map(),stamp=Date.now();
      for(const it of tray)if(!cache.has(it.mesh))cache.set(it.mesh,this.mesh('placed/'+encodeURIComponent(it.mesh)+'?v='+stamp));
      await Promise.all(cache.values());
      if(token!==this.epoch)return;
      const items=await Promise.all(tray.map(it=>cache.get(it.mesh)));
      if(token!==this.epoch)return;
      const heights=items.map(g=>g.boundingBox.getSize(new V()).z);
      this.size=new V(w,h,Math.max(...heights));
      this.ground(w,h,-this.size.z/2-.08,10,true);
      // Bed coordinates are absolute, including the margins inaccessible to a tool.
      const zones=this.floor.zones=[];
      if(a>0)zones.push({points:[[0,0],[a,0],[a,h],[0,h]]});
      if(b<w)zones.push({points:[[b,0],[w,0],[w,h],[b,h]]});
      if(y1<h)zones.push({points:[[a,y1],[b,y1],[b,h],[a,h]]});
      for(const points of model?.exclude||[])zones.push({points,excluded:true});
      tray.forEach((it,i)=>this.show(items[i],new V(it.x-w/2,it.y-h/2,(heights[i]-this.size.z)/2),i,it.id));
      this.selectBed(this.chosen);
      this.message='';this.reset();this.onReady?.({mode:'bed',key:this.chosen});
    }catch(e){if(token===this.epoch){this.message=e.message;this.queue()}}
  }
  project(pt){
    const p=pt.clone().project(this.camera);
    return [(p.x+1)*this.W/2,(1-p.y)*this.H/2,p.z];
  }
  // Orthographic software painter for remote desktops without WebGL.
  paint(ctx){
    ctx.fillStyle=bg;ctx.fillRect(0,0,this.W,this.H);
    const f=this.floor;
    if(!f)return;
    const {w,h,z,step}=f;
    if(f.bed){
      ctx.beginPath();
      for(const [x,y] of [[-w,-h],[w,-h],[w,h],[-w,h]]){
        const [u,v]=this.project(new V(x/2,y/2,z));ctx.lineTo(u,v);
      }
      ctx.closePath();ctx.fillStyle='#182c2c';ctx.fill();
      ctx.strokeStyle='#70d7bb';ctx.lineWidth=1;ctx.stroke();
    }
    ctx.strokeStyle=f.bed?'#466860':'#385752';ctx.lineWidth=.6;ctx.beginPath();
    const line=(a,b,c,d)=>{const p=this.project(new V(a,b,z)),q=this.project(new V(c,d,z));ctx.moveTo(p[0],p[1]);ctx.lineTo(q[0],q[1])};
    for(let x=0;x<w/2;x+=step){line(x,-h/2,x,h/2);line(-x,-h/2,-x,h/2)}
    for(let y=0;y<h/2;y+=step){line(-w/2,y,w/2,y);line(-w/2,-y,w/2,-y)}
    ctx.stroke();
    const faces=[],risk=this.riskMap;
    for(const {g,offset,id} of this.items){
      const p=g.attributes.position.array,n=g.attributes.normal.array;
      for(let i=0;i<p.length;i+=9){
        const zone=risk?.zones[i/9];
        if(risk?.solo&&zone!==risk.focus)continue;
        const a=this.project(new V().fromArray(p,i).applyMatrix3(this.orientation).add(offset)),b=this.project(new V().fromArray(p,i+3).applyMatrix3(this.orientation).add(offset)),c=this.project(new V().fromArray(p,i+6).applyMatrix3(this.orientation).add(offset));
        if(!risk?.solo&&(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])>=0)continue;
        const normal=new V().fromArray(n,i).applyMatrix3(this.orientation);
        const brightness=Math.round(117+77*(.92*normal.z+.16*normal.y-.28*normal.x));
        faces.push([a[2]+b[2]+c[2],a,b,c,brightness,id&&id===this.chosen,zone]);
      }
    }
    ctx.lineWidth=.65;
    for(const [,a,b,c,t,on,zone] of faces.sort((a,b)=>b[0]-a[0])){
      ctx.fillStyle=ctx.strokeStyle=risk?(risk.focus===null||zone===risk.focus?risk.palette[zone]:'#39524f'):
        on?'rgb('+(t-51)+','+(t+65)+','+(t+31)+')':'rgb('+(t+19)+','+(t+22)+','+(t+26)+')';
      ctx.beginPath();ctx.moveTo(a[0],a[1]);ctx.lineTo(b[0],b[1]);ctx.lineTo(c[0],c[1]);ctx.closePath();ctx.fill();ctx.stroke();
    }
  }
  drawContact(c,key,dir){
    const g=this.items[0].g;
    const zone=this.contacts[key]||(this.contacts[key]=contact(g,key));
    const {patches,segments,points,sign,i}=zone;
    const back=dir.clone().applyMatrix3(this.inverse).getComponent(i)*sign<0;
    const path=new Path2D(),p=g.attributes.position.array;
    const toScreen=j=>this.project(new V().fromArray(p,j).applyMatrix3(this.orientation));
    c.save();c.lineJoin='round';c.lineCap='round';
    if(patches.length){
      for(const k of patches){
        const a=toScreen(k),b=toScreen(k+3),d=toScreen(k+6);
        path.moveTo(a[0],a[1]);path.lineTo(b[0],b[1]);path.lineTo(d[0],d[1]);path.closePath();
      }
      c.fillStyle=back?'#27d5b65e':'#18c6a4c9';c.fill(path);
      const border=new Path2D();
      for(const [j,k] of zone.boundary){
        const a=toScreen(j),b=toScreen(k);border.moveTo(a[0],a[1]);border.lineTo(b[0],b[1]);
      }
      c.strokeStyle=back?'#56ffe9ab':'#b2ffef';c.lineWidth=1.3;c.stroke(border);
    }else{
      c.strokeStyle=orange;c.lineWidth=3;
      for(let j=0;j<segments.length;j+=2){
        const a=toScreen(segments[j]),b=toScreen(segments[j+1]);
        path.moveTo(a[0],a[1]);path.lineTo(b[0],b[1]);
      }
      c.stroke(path);c.fillStyle=orange;
      for(const j of points){
        const [x,y]=toScreen(j);c.beginPath();c.arc(x,y,2.6,0,Math.PI*2);c.fill();
      }
    }
    const label=(sign>0?'+':'')+key+' 面朝下'+(patches.length?(back?' · 背侧':''):segments.length?' · 仅边缘接触':' · 仅点接触');
    c.font='bold 13px "Microsoft YaHei UI",sans-serif';c.textAlign='center';
    const w=c.measureText(label).width+24;
    c.fillStyle='#0c2222f5';c.fillRect((this.W-w)/2,this.H-72,w,28);
    c.fillStyle=patches.length?'#70f9dd':orange;c.fillText(label,this.W/2,this.H-53);
    c.restore();
  }
  drawZones(ctx){
    const {w,h,z,zones}=this.floor;
    for(const {points,excluded} of zones){
      const shape=new Path2D();
      points.forEach(([u,v],i)=>{
        const [x,y]=this.project(new V(u-w/2,v-h/2,z));
        if(i)shape.lineTo(x,y);else shape.moveTo(x,y)
      });
      shape.closePath();
      ctx.save();
      ctx.fillStyle=excluded?'#eb61599e':'#995d284d';
      ctx.strokeStyle=excluded?'#ffabab':'#efb26fcc';
      ctx.lineWidth=1.5;ctx.fill(shape);ctx.stroke(shape);
      if(!excluded){
        ctx.clip(shape);ctx.beginPath();
        for(let x=0;x<this.W+this.H;x+=10){ctx.moveTo(x,0);ctx.lineTo(x-this.H,this.H)}
        ctx.stroke()
      }
      ctx.restore()
    }
  }
  draw(){
    if(this.dead||!this.W||!this.H)return;
    this.camera.updateMatrixWorld();
    const c=this.pen;
    c.clearRect(0,0,this.W,this.H);
    if(this.renderer)this.renderer.render(this.scene,this.camera);else this.paint(c);
    if(this.floor?.zones?.length)this.drawZones(c);
    this.hits=[];
    const dir=this.camera.position.clone().sub(this.controls.target).normalize();
    if(this.riskMap){
      const mark=this.riskMap.mark;
      if(mark&&dir.dot(this.riskMap.markFrom)>.999){
        const [x,y]=this.project(mark);
        c.save();c.beginPath();c.arc(x,y,8,0,Math.PI*2);
        c.lineWidth=4;c.strokeStyle=bg;c.stroke();c.lineWidth=2;c.strokeStyle='white';c.stroke();
        c.fillStyle='white';c.beginPath();c.arc(x,y,2,0,Math.PI*2);c.fill();c.restore();
      }
      return;
    }
    if(this.faceMode&&this.mode==='part'&&this.items.length){
      const k=this.hovered||this.faceSelected;
      if(k)this.drawContact(c,k,dir);
      return;
    }
    const scale=this.H*this.camera.zoom/(2*this.camera.top);
    for(const r of this.rings.slice().sort((a,b)=>Number(a.h.id===this.active)-Number(b.h.id===this.active))){
      const on=this.active===r.h.id;
      const dot=dir.dot(r.n),sign=dot<0?-1:1;
      const ends=r.h.throughEnds||r.h.openings;
      if(Math.abs(dot)<.012||(ends?.length&&!ends.includes(sign)))continue;
      const shift=r.n.clone().multiplyScalar(sign*r.h.depth/2);
      const cap=r.p.clone().add(shift);
      const [x,y,z]=this.project(cap);
      const centerVisible=!this.blocked(cap,dir,this.inverse);
      const points=r.pts.map(p=>{
        const world=p.clone().add(shift);
        const screen=this.project(world);
        // Sample just inside the edge to allow for chords of tessellated arcs.
        screen.push(!this.blocked(world.lerp(cap,.001),dir,this.inverse));return screen;
      });
      if(!centerVisible&&!points.some(a=>a[3]))continue;
      const poly=new Path2D();points.forEach(([a,b],i)=>i?poly.lineTo(a,b):poly.moveTo(a,b));poly.closePath();
      const outline=new Path2D(),segments=[];
      points.forEach((a,i)=>{
        const b=points[(i+1)%points.length];
        if(!a[3]||!b[3])return;
        outline.moveTo(a[0],a[1]);outline.lineTo(b[0],b[1]);segments.push([a,b]);
      });
      const color=on?cyan:r.h.delta?compensated:orange;
      c.save();c.lineJoin='round';c.lineCap='round';c.strokeStyle='#091718e6';c.lineWidth=on?5:3;c.stroke(outline);
      c.strokeStyle=color;c.lineWidth=on?2.7:1.5;c.stroke(outline);
      if(centerVisible&&segments.length===points.length){c.fillStyle=color+(on?'39':'20');c.fill(poly)}
      if(centerVisible&&(on||Math.min(r.w,r.b)*scale<4||!segments.length)){
        c.beginPath();c.arc(x,y,on?3.5:2.2,0,2*Math.PI);c.fillStyle=color;c.fill();
      }
      c.restore();
      this.hits.push({x,y,z,poly,segments,centerVisible,h:r.h,area:r.w*r.b,cap,dir,n:r.n});
    }
    if(this.message){
      c.fillStyle='#c3dbd6';c.font='14px "Microsoft YaHei UI",sans-serif';c.textAlign='center';
      c.fillText(this.message,this.W/2,this.H/2,this.W*.88);
    }
  }
  pick(x,y){
    if(!this.hits.length||this.faceMode)return;
    const c=this.pen;c.save();c.setTransform(1,0,0,1,0,0);
    const hits=[];
    for(const hit of this.hits){
      let edge=Infinity;
      for(const [a,b] of hit.segments){
        const dx=b[0]-a[0],dy=b[1]-a[1];
        const t=clamp(((x-a[0])*dx+(y-a[1])*dy)/(dx*dx+dy*dy||1),0,1);
        edge=Math.min(edge,Math.hypot(a[0]+t*dx-x,a[1]+t*dy-y));
      }
      const distance=Math.hypot(x-hit.x,y-hit.y);
      let inside=c.isPointInPath(hit.poly,x,y);
      if(inside){
        const q=new V(x*2/this.W-1,1-y*2/this.H,hit.z).unproject(this.camera);
        q.addScaledVector(hit.dir,hit.cap.clone().sub(q).dot(hit.n)/hit.dir.dot(hit.n));
        inside=!this.blocked(q,hit.dir,this.inverse);
      }
      if(inside||edge<3.5||(hit.centerVisible&&distance<5))hits.push({...hit,edge,distance,inside});
    }
    c.restore();
    // On a counterbore choose the actual rim first, then the smaller clear
    // aperture. Tiny distant markers should never steal a larger visible hit.
    const rank=h=>h.edge<1.8?0:h.inside?1:2;
    const score=h=>rank(h)===0?h.edge:h.inside?h.area:Math.min(h.edge,h.distance);
    hits.sort((a,b)=>rank(a)-rank(b)||score(a)-score(b)||a.distance-b.distance||a.z-b.z);
    return hits[0]?.h;
  }
  queue(){
    if(this.dead||this.frame)return;
    this.frame=requestAnimationFrame(()=>{this.frame=0;this.draw()});
  }
  dispose(){
    this.dead=true;this.clear();this.obs.disconnect();this.controls.dispose();
    this.renderer?.dispose();this.renderer?.forceContextLoss();
    cancelAnimationFrame(this.frame);this.root.remove();
  }
};
})();
