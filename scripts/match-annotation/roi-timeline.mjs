const el=id=>document.getElementById(id);
const video=el("video"), canvas=el("overlay"), ctx=canvas.getContext("2d");
const reply=await fetch("/roi-info");
if (!reply.ok) throw Error("无法读取 74AA 索引");
const {identity,legacy,references,sourceEndPts,firstFrameIndex,frames}=await reply.json();
const pts=frames.pts, tick=frames.secondsPerTick;
const key="framecall.roi-timeline.v1:"+identity.indexSha256+":"+identity.legacySha256;
const state=JSON.parse(localStorage.getItem(key) ?? '{"regions":[],"activeMs":0}');
let {start,end,near}=state.draft ?? {near:legacy.near};
let cursor=null, drag=null, activeAt=null;
const seconds=p=>p==null?"未标":(p*tick).toFixed(3)+" 秒";
const active=()=>state.activeMs+(activeAt===null?0:Math.round(performance.now()-activeAt));
function persist(){
  state.draft={start,end,near};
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
function render(){
  canvas.width=identity.width; canvas.height=identity.height;
  if(near){
    const [x,y,z,w]=near;
    ctx.strokeStyle="#58ffde";ctx.lineWidth=4;
    ctx.strokeRect(x*canvas.width,y*canvas.height,(z-x)*canvas.width,(w-y)*canvas.height);
  }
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
    use.onclick=()=>{near=r.near;locate(r.nearReference[0]);persist();render();};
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
el("reference").append(new Option("选参考帧",""),
  ...references.map((r,i)=>new Option(`${i+1} · ${seconds(r.sourcePts)}`,String(r.sourcePts))));
el("reference").onchange=()=>{if(el("reference").value)locate(Number(el("reference").value));};
video.src="/media/"+identity.partId;
video.onloadedmetadata=()=>locate(start?.[0] ?? legacy.nearReference[0]);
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
button("reuse",()=>{near=legacy.near;});
button("draw",()=>{current();canvas.style.pointerEvents="auto";});
function pos(e){
  const r=canvas.getBoundingClientRect();
  return [Math.max(0,Math.min(1,(e.clientX-r.left)/r.width)),Math.max(0,Math.min(1,(e.clientY-r.top)/r.height))];
}
canvas.onpointerdown=e=>{drag=pos(e);canvas.setPointerCapture(e.pointerId);};
function update(e){
  const [x,y]=drag,[z,w]=pos(e);near=[Math.min(x,z),Math.min(y,w),Math.max(x,z),Math.max(y,w)];render();
}
canvas.onpointermove=e=>{if(drag)update(e);};
canvas.onpointerup=e=>{if(drag)update(e);drag=null;canvas.style.pointerEvents="none";persist();};
canvas.onpointercancel=()=>{drag=null;canvas.style.pointerEvents="none";};
button("save",()=>{
  if(!start || !end || start[0]>=end || !near || near[0]>=near[2] || near[1]>=near[3])
    throw Error("请标有效起止和青框");
  if([legacy,...state.regions].some(r=>start[0]<r.endPts && end>r.startPts))
    throw Error("区间有重叠，请调整起止");
  state.regions.push({startPts:start[0],endPts:end,near,nearReference:[start[2] ?? start[0],start[1]],confirmed:true,
    confirmedAt:new Date().toISOString()});
  state.regions.sort((a,b)=>a.startPts-b.startPts);
  start=end=null;display();el("status").textContent="已保存，当前青框可供下一段沿用";
});
button("export",()=>{
  if(!state.regions.length)throw Error("请先确认至少一个新增区间");
  const payload={schema:"framecall.roi-timeline.v1",identity,activeMs:active(),regions:state.regions};
  const href=URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:"application/json"}));
  Object.assign(document.createElement("a"),{href,download:"74AA-roi-confirmed.json"}).click();
  setTimeout(()=>URL.revokeObjectURL(href),1000);
});
render();display();
