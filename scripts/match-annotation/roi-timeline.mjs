const el=id=>document.getElementById(id);
const video=el("video"), canvas=el("overlay"), ctx=canvas.getContext("2d");
const reply=await fetch("/roi-info");
if (!reply.ok) throw Error("无法读取 74AA 索引");
const {identity,legacy,references,sourceEndPts,firstFrameIndex,frames}=await reply.json();
const pts=frames.pts, tick=frames.secondsPerTick;
const key="framecall.roi-timeline.v1:"+identity.indexSha256+":"+identity.legacySha256;
const state=JSON.parse(localStorage.getItem(key) ?? '{"regions":[],"activeMs":0}');
const templates=state.templates ??= {};
const angles=new Map([[28800510,"右转·远景"],[179997988,"左转·近边线"],
  [332998781,"中路·正侧面"],[413998384,"右转·近边线"]]);
let {start,end,near,drawingFrame,angle}=state.draft ?? {near:legacy.near};
let cursor=null, points=[], activeAt=null, drawing=false;
const seconds=p=>p==null?"未标":(p*tick).toFixed(3)+" 秒";
const active=()=>state.activeMs+(activeAt===null?0:Math.round(performance.now()-activeAt));
function persist(){
  state.draft={start,end,near,drawingFrame,angle};
  localStorage.setItem(key,JSON.stringify({...state,activeMs:active()}));
}
function visibility(){
  if(activeAt!==null) state.activeMs=active();
  activeAt=document.visibilityState==="visible" && document.hasFocus()?performance.now():null;
  persist();
}
for (const name of ["focus","blur","pagehide"]) addEventListener(name,visibility);
document.addEventListener("visibilitychange",visibility);
visibility();
function corners(shape){
  if(!shape)return [];
  if(Array.isArray(shape[0]))return shape;
  const [x,y,z,w]=shape;
  return [[x,y],[z,y],[z,w],[x,w]];
}
function cross(a,b,p){return (b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0]);}
function intersects(a,b,c,d){
  const on=(x,y,p)=>Math.abs(cross(x,y,p))<=1e-10 &&
    p.every((v,i)=>Math.min(x[i],y[i])-1e-10<=v && v<=Math.max(x[i],y[i])+1e-10);
  return on(a,b,c)||on(a,b,d)||on(c,d,a)||on(c,d,b)||
    cross(a,b,c)*cross(a,b,d)<0 && cross(c,d,a)*cross(c,d,b)<0;
}
function validPolygon(p){
  if(p.length!==4 || new Set(p.map(x=>x.join(","))).size!==4)return false;
  const [a,b,c,d]=p;
  return Math.abs(cross(a,b,c)+cross(a,c,d))>1e-10 && !intersects(a,b,c,d) && !intersects(b,c,d,a);
}
function setDrawing(value){
  drawing=value;
  canvas.style.pointerEvents=value?"auto":"none";
}
function render(){
  canvas.width=identity.width; canvas.height=identity.height;
  const shown=drawing?points:corners(near);
  if(shown.length){
    ctx.strokeStyle="#58ffde";ctx.lineWidth=4;
    ctx.beginPath();
    shown.forEach(([x,y],i)=>ctx[i?"lineTo":"moveTo"](x*canvas.width,y*canvas.height));
    if(shown.length===4 && !drawing)ctx.closePath();
    ctx.stroke();
    ctx.fillStyle="#58ffde";ctx.font="bold 22px system-ui";
    shown.forEach(([x,y],i)=>{
      ctx.beginPath();ctx.arc(x*canvas.width,y*canvas.height,7,0,2*Math.PI);ctx.fill();
      if(drawing)ctx.fillText(String(i+1),x*canvas.width+10,y*canvas.height-7);
    });
  }
  el("undo").disabled=!points.length;
  el("selection").textContent=`起点 ${seconds(start?.[0])} · 排他终点 ${seconds(end)}`;
}
function locate(p){
  video.pause();
  video.currentTime=Math.ceil(p*tick*1000)/1000;
}
function display(){
  el("regions").replaceChildren();
  for(const r of [legacy,...state.regions]){
    const row=document.createElement("div"), use=document.createElement("button");
    use.textContent=`${seconds(r.startPts)}–${seconds(r.endPts)}${r===legacy?"（已继承）":""}`;
    use.onclick=()=>{points=[];setDrawing(false);near=r.near;locate(r.nearReference[0]);persist();render();};
    row.append(use);
    if(r!==legacy){
      const remove=document.createElement("button");
      remove.textContent="撤回本条";
      remove.onclick=()=>{state.regions=state.regions.filter(x=>x!==r);persist();display();};
      row.append(remove);
    }
    el("regions").append(row);
  }
}
function current(){
  if(cursor===null || video.seeking) throw Error("请等待当前源帧显示");
  video.pause();return cursor;
}
function button(k,fn){
  el(k).onclick=()=>{try{fn();persist();render();}catch(e){el("status").textContent=e.message;}};
}
function options(){
  el("reference").replaceChildren(new Option("选四个参考角度之一",""),
    ...references.filter(r=>angles.has(r.sourcePts)).map(r=>new Option(
      `${angles.get(r.sourcePts)} · ${seconds(r.sourcePts)}${templates[r.sourcePts]?"（已存）":""}`,String(r.sourcePts))));
  if(angle)el("reference").value=String(angle);
}
options();
el("reference").onchange=()=>{
  const p=Number(el("reference").value);
  if(!p)return;
  angle=p;
  points=[];setDrawing(false);
  near=templates[p]?.near ?? null;
  drawingFrame=templates[p]?.reference ?? null;
  locate(p);persist();render();
};
video.src="/media/"+identity.partId;
video.onloadedmetadata=()=>locate(start?.[0] ?? angle ?? legacy.nearReference[0]);
video.requestVideoFrameCallback(function onFrame(_,data){
  const at=data.mediaTime/tick;
  let l=0,h=pts.length;
  while(l<h){const m=(l+h)>>>1;if(pts[m]<at)l=m+1;else h=m;}
  const i=l===0||l<pts.length&&pts[l]-at<at-pts[l-1]?l:l-1;
  cursor=Math.abs(pts[i]-at)*tick<.002 && pts[i]<sourceEndPts?i:null;
  el("position").textContent=cursor===null?"正在定位源帧":`${seconds(pts[i])} · PTS ${pts[i]}`;
  video.requestVideoFrameCallback(onFrame);
});
for(const [name,delta] of [["back",-5],["forward",5]])button(name,()=>locate(
  Math.max(pts[0],Math.min(pts.at(-1),(video.currentTime+delta)/tick))));
button("start",()=>{
  const i=current(), p=pts[i];
  const bound=p>=legacy.endPts && pts[i-1]<legacy.endPts?legacy.endPts:p;
  start=[bound,firstFrameIndex+i,p];
});
button("end",()=>{
  const i=current(), next=Math.min(pts[i+1] ?? sourceEndPts,sourceEndPts);
  end=pts[i]<legacy.startPts && legacy.startPts<next?legacy.startPts:next;
});
button("reuse",()=>{near=legacy.near;points=[];setDrawing(false);});
button("draw",()=>{
  const i=current();
  drawingFrame=[pts[i],firstFrameIndex+i];
  points=[];setDrawing(true);
  el("status").textContent="沿区域边缘顺时针或逆时针依次点四个角";
});
function pos(e){
  const r=canvas.getBoundingClientRect();
  return [Math.max(0,Math.min(1,(e.clientX-r.left)/r.width)),Math.max(0,Math.min(1,(e.clientY-r.top)/r.height))];
}
canvas.onpointerup=e=>{
  if(!drawing || points.length===4)return;
  points.push(pos(e));
  if(points.length===4){
    if(validPolygon(points)){
      near=points.slice();setDrawing(false);persist();
      el("status").textContent="四点区域已画好，可以保存这个角度";
    }else el("status").textContent="四点围成的边有交叉或重合，请撤回重选";
  }else el("status").textContent=`已点 ${points.length}/4 个角`;
  render();
};
button("undo",()=>{points.pop();setDrawing(true);el("status").textContent=`已点 ${points.length}/4 个角`;});
button("save-angle",()=>{
  const p=Number(el("reference").value);
  if(!angles.has(p) || drawing || !drawingFrame || !validPolygon(corners(near)))
    throw Error("请先选一个参考角度，并完成四点绘制");
  if(!Array.isArray(near[0]))throw Error("请为这个角度点四个角");
  templates[p]={label:angles.get(p),near,reference:drawingFrame};
  options();el("status").textContent="已存角度模板，可从参考角度列表再次载入";
});
button("save",()=>{
  if(!start || !end || start[0]>=end || drawing || !validPolygon(corners(near)))
    throw Error("请标有效起止和区域");
  if([legacy,...state.regions].some(r=>start[0]<r.endPts && end>r.startPts))
    throw Error("区间有重叠，请调整起止");
  state.regions.push({startPts:start[0],endPts:end,near,nearReference:[start[2] ?? start[0],start[1]],confirmed:true,
    confirmedAt:new Date().toISOString()});
  state.regions.sort((a,b)=>a.startPts-b.startPts);
  start=end=null;display();el("status").textContent="已保存，当前青框可供下一段沿用";
});
button("export",()=>{
  if(!state.regions.length&&!Object.keys(templates).length)throw Error("请先保存角度模板或确认区间");
  const payload={schema:"framecall.roi-timeline.v1",identity,activeMs:active(),regions:state.regions,templates};
  const href=URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:"application/json"}));
  Object.assign(document.createElement("a"),{href,download:state.regions.length?"74AA-roi-confirmed.json":"74AA-roi-templates.json"}).click();
  setTimeout(()=>URL.revokeObjectURL(href),1000);
});
render();display();
