import { classify,rectFromDrag } from "./review-query.mjs";
const el=id=>document.getElementById(id);
const video=el("video"), canvas=el("overlay"), ctx=canvas.getContext("2d");
const labels={NEAR_PLAY:"近端有效比赛区域",OTHER_PLAY:"其他比赛区域",OUTSIDE_CONFIRMED:"已确认场外干扰",
  BOUNDARY_OR_MIXED:"边界或混合",UNKNOWN:"待核",CONTEXT_ONLY:"邻近上下文"};
const fetchJSON=async path=>{
  const r=await fetch(path), data=await r.json();
  if (!r.ok) throw Error(data.error);
  return data;
};
const report=e=>{el("status").textContent=e.message};
const tick=()=>{const [a,b]=data.meta.timeBase.split("/").map(Number);return a/b};
const secs=pts=>(pts*tick()).toFixed(3);
const parse=value=>{
  const parts=value.trim().split(":");
  if (!parts.every(x=>/^\d+(\.\d+)?$/.test(x)) || ![1,3].includes(parts.length)) throw Error("请输入源秒数或 HH:MM:SS");
  return parts.reduce((a,x)=>60*a+Number(x),0);
};
let data, lo, hi, region, frame, active, drag, selected;
function seek(pts){
  video.pause();
  video.currentTime=Math.ceil(pts*tick()*1000)/1000;
}
function paint() {
  ctx.clearRect(0,0,canvas.width,canvas.height);
  for (const [r,color] of [[region?.near,"#55edb5"],[region?.outside,"#ffc16c"],[drag?.rect,"#ffffff"]]){
    if (!r) continue;
    ctx.strokeStyle=color;ctx.lineWidth=3;
    ctx.strokeRect(r[0]*canvas.width,r[1]*canvas.height,(r[2]-r[0])*canvas.width,(r[3]-r[1])*canvas.height);
  }
}
const position=e=>{
  const r=canvas.getBoundingClientRect(), clamp=x=>Math.min(1,Math.max(0,x));
  return [clamp((e.clientX-r.left)/r.width),clamp((e.clientY-r.top)/r.height)];
};
function clearRegion(){
  region=null;active=null;drag=null;el("confirmed").checked=false;canvas.classList.remove("draw");paint();
}
function render(){
  const main=[], other=[];
  const rows=data.entries.map(e=>[e,classify(e,lo,hi,region)]);
  const all=el("all").checked;
  for (const item of rows){
    const [entry,kind]=item;
    if (!all && (!kind || el("priority").checked && entry.candidate.candidateScore<.5)) continue;
    (all || !["OTHER_PLAY","OUTSIDE_CONFIRMED","CONTEXT_ONLY"].includes(kind)? main:other).push(item);
  }
  const order=el("order").value;
  const sort=(a,b)=>{
    if(order==="score") return b[0].candidate.candidateScore-a[0].candidate.candidateScore;
    if(order==="near" && (a[1]==="NEAR_PLAY")!==(b[1]==="NEAR_PLAY"))return a[1]==="NEAR_PLAY"?-1:1;
    return a[0].candidate.peakSourcePts-b[0].candidate.peakSourcePts;
  };
  const add=(id,items)=>{
    const host=el(id);host.replaceChildren();
    for(const [e,k] of items.sort(sort)){
      const b=document.createElement("button");
      b.dataset.id=e.candidate.eventId;
      b.textContent=secs(e.candidate.peakSourcePts)+" 秒 · "+(labels[k]||(k===null?"区间外":"全部"))+
        " · A "+e.candidate.candidateScore.toFixed(3);
      b.setAttribute("aria-pressed",String(selected===e));
      b.onclick=()=>openEntry(e);
      host.append(b);
    }
  };
  add("list",main);add("otherList",other);
  const counts={};
  for(const [,kind] of rows) if(kind && kind!=="CONTEXT_ONLY")counts[kind]=(counts[kind]||0)+1;
  el("counts").textContent="主列表 "+main.length+" · 另有 "+other.length+" · 原候选 "+data.entries.length+
    " · 近端 "+(counts.NEAR_PLAY||0)+" · 待核 "+(counts.UNKNOWN||0);
  el("others").hidden=!other.length;
  const timeline=el("timeline");timeline.replaceChildren();
  for(const [e,k] of [...main,...other]){
    if(!k)continue;
    const peak=e.candidate.peakSourcePts;
    const pts=peak>=lo && peak<hi?peak:k==="CONTEXT_ONLY"?Math.min(Math.max(peak,lo),hi-1):
      Math.min(...e.episodes.map(ep=>ep.samples.find(([p])=>p>=lo && p<hi)?.[0]??Infinity));
    const b=document.createElement("button");b.style.left=(100*(pts-lo)/(hi-lo))+"%";
    b.style.top=8+((pts%3)*8)+"px";
    b.className=k==="NEAR_PLAY"?"near":k==="CONTEXT_ONLY"?"context":"";
    b.title=secs(pts)+" 秒 "+(labels[k]||"原候选")+" · 定位原峰 "+secs(peak)+" 秒";
    b.setAttribute("aria-label",b.title);
    b.onclick=()=>openEntry(e);timeline.append(b);
  }
  el("axis").textContent=secs(lo)+"–"+secs(hi)+" 源秒";
}
function openEntry(entry){
  selected=entry;const e=entry.candidate;seek(e.peakSourcePts);render();
  const host=el("detail");host.replaceChildren();
  const title=document.createElement("h3");title.textContent=e.eventId;host.append(title);
  const info=document.createElement("p");
  info.textContent="原回看 "+secs(entry.startPts)+"–"+secs(entry.endPts)+" 秒 · 人工复核记录在生产工作台";
  host.append(info);
  entry.episodes.forEach((ep,i)=>{
    const d=document.createElement("details"), title=document.createElement("summary");
    title.textContent="双人 Episode "+(i+1)+" · "+ep.samples.length+" 支持帧";
    const b=document.createElement("button");b.textContent="定位本 Episode 峰 "+secs(ep.peak.sourcePts)+" 秒";
    b.onclick=()=>seek(ep.peak.sourcePts);
    const pre=document.createElement("p"), orig=e.pairEpisodes[i], v=ep.peak;
    const f=n=>Number.isFinite(n)?n.toFixed(3):"缺失";
    const heights=ep.samples.find(([pts])=>pts===v.sourcePts)[2].map(([, , height])=>f(height));
    pre.textContent=orig.pairTrackKeys.join(" / ")+"。距离 "+f(v.normalizedDistance)+"，接近 "+f(v.closingSpeedHeightPerSecond)+
      "，变化 "+f(v.relativeVelocityChangeHeightPerSecond)+"。评分贡献（距离 / 接近 / 变化） "+Object.values(v.components).map(f).join(" / ")+
      "。框 IoU "+f(v.boxIoU)+"，双方框高 "+heights.join(" / ")+
      "（相对画高）。历史 "+(v.motionSupport?.samples??"未知")+" 帧。"+(v.qualityFlags.join(" / ")||"无质量标记")+
      "。支持区间 "+orig.evidenceIntervals.map(r=>(r.startTimeMs/1000).toFixed(3)+"–"+(r.endTimeMs/1000).toFixed(3)).join("，");
    d.append(title,b,pre);host.append(d);
  });
}
function restore(){
  lo=data.meta.startPts;hi=data.meta.endPts;
  el("lo").value=secs(lo);el("hi").value=secs(hi);
  el("priority").checked=false;el("all").checked=false;el("order").value="time";clearRegion();render();
}
async function openClip(){
  const name=el("clip").value;
  data=await fetchJSON("/review-window/"+name);
  frame=null;selected=null;el("detail").replaceChildren();
  video.src="/media/"+data.meta.partId;
  canvas.width=data.meta.width;canvas.height=data.meta.height;
  el("reference").hidden=!data.meta.reference;restore();
  el("status").textContent=data.meta.reference?"真实 ROI 待负责人确认":"原片缓存就绪";
}
video.onloadedmetadata=()=>seek(data.meta.reference?.sourcePts??data.frames[0][0]);
video.onerror=()=>report(Error("原片无法播放，请核对本机盘符和缓存来源"));
function frameShown(_, {mediaTime}){
  if(data){
    frame=data.frames.find(([pts])=>Math.abs(pts*tick()-mediaTime)<.001);
    el("position").textContent=frame?"源 PTS "+frame[0]+" · 帧 "+frame[1]:mediaTime.toFixed(3)+" 源秒";
  }
  video.requestVideoFrameCallback(frameShown);
}
video.requestVideoFrameCallback(frameShown);
el("clip").onchange=()=>openClip().catch(report);
el("reference").onclick=()=>seek(data.meta.reference.sourcePts);
el("rate").onchange=e=>video.playbackRate=Number(e.target.value);
el("clearAll").onclick=restore;
el("clearRegion").onclick=()=>{clearRegion();render()};
el("fromPlay").onclick=()=>el("lo").value=video.currentTime.toFixed(3);
el("range").onsubmit=e=>{
  e.preventDefault();
  try{
    const a=Math.round(parse(el("lo").value)/tick()),b=Math.round(parse(el("hi").value)/tick());
    if(a<data.meta.startPts || b>data.meta.endPts || a>=b)throw Error("请在当前物理缓存窗口内指定有效区间");
    lo=a;hi=b;render();
    el("status").textContent=region?.confirmed && (lo<region.startPts || hi>region.endPts)?
      "超出区域适用时段，已回退到时间查询。请核对画面后重新确认区域。":"时间查询已更新";
  }catch(e){report(e)}
};
for(const k of ["order","priority","all"])el(k).onchange=render;
for(const k of ["near","outside"])el(k).onclick=()=>{
  if(video.seeking || !frame){report(Error("先定位到缓存内的实际源帧"));return}
  video.pause();active=k;canvas.classList.add("draw");el("status").textContent="在当前原片上拖框";
};
canvas.onpointerdown=e=>{
  if(!active || !frame || video.seeking)return;
  canvas.setPointerCapture(e.pointerId);drag={start:position(e),frame:[...frame]};
};
canvas.onpointermove=e=>{if(drag){drag.rect=rectFromDrag(drag.start,position(e));paint()}};
canvas.onpointercancel=()=>{drag=null;active=null;canvas.classList.remove("draw");paint()};
canvas.onpointerup=e=>{
  if(!drag)return;
  const rect=rectFromDrag(drag.start,position(e));
  if(rect[0]<rect[2] && rect[1]<rect[3]){
    region={...region,[active]:rect,[active+"Reference"]:drag.frame,confirmed:false,startPts:lo,endPts:hi};
    el("confirmed").checked=false;render();
  }
  drag=null;active=null;canvas.classList.remove("draw");paint();
};
el("confirmed").onchange=e=>{
  if(!region?.near){e.target.checked=false;report(Error("请先绘制近端有效比赛区域"));return}
  const valid=[region.nearReference,region.outsideReference].filter(Boolean).every(([pts])=>lo<=pts && pts<hi);
  if(e.target.checked && !valid){e.target.checked=false;report(Error("参考帧需位于确认适用的时段内"))}
  Object.assign(region,{confirmed:e.target.checked,startPts:lo,endPts:hi});render();
};
el("export").onclick=()=>{
  if(!region){report(Error("请先绘制区域"));return}
  const {matchId,partId,width,height,timeBase}=data.meta;
  const blob=new Blob([JSON.stringify({matchId,partId,width,height,sourceTimeBase:timeBase,region,
    status:region.confirmed?"CONFIRMED_BY_OPERATOR":"WAITING_OWNER"},null,2)],{type:"application/json"});
  const url=URL.createObjectURL(blob);
  Object.assign(document.createElement("a"),{href:url,download:data.meta.name+"-roi.json"}).click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
};
try{
  const windows=await fetchJSON("/review-index");
  for(const m of windows)el("clip").add(new Option(m.name+" · "+m.count+" 候选",m.name));
  await openClip();
}catch(e){report(e)}
