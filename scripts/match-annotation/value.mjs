const el=id=>document.getElementById(id);
const video=el("video"), form=el("form"), fields=form.elements;
const report=message=>el("status").textContent=message;
const role=new URLSearchParams(location.search).get("role")==="referee"?"REFEREE_SELF_REPORTED":"OWNER_PRELIMINARY";
const key="framecall-05a-3:"+role;
const state=JSON.parse(localStorage.getItem(key)??'{"covered":{},"events":{},"decisions":{},"locked":false}');
const store=()=>localStorage.setItem(key,JSON.stringify(state));
const api=async path=>{
  const r=await fetch(path);
  const value=await r.json();
  if(!r.ok)throw Error(value.error);
  return value;
};
const blind=await api("/value-data/blind");
const labels=[["","请选择"],["R3_HIGH_PRIORITY","R3 优先复核"],["R2_REVIEW_WORTHY","R2 值得复核"],
  ["R1_LOW_PRIORITY","R1 普通或合理"],["R0_IRRELEVANT","R0 无关"],["U_UNCERTAIN","U 无法判断"]];
const options=(select,entries)=>select.replaceChildren(...entries.map(([v,t])=>new Option(t,v)));
for(const name of ["reviewValue","triggerValue"])options(fields[name],labels);
const watch=(id,event,action)=>el(id).addEventListener(event,async e=>{
  try{await action(e)}catch(error){report(error.message)}
});
el("role").textContent=role==="OWNER_PRELIMINARY"?"负责人初标 · 草稿保存于本机浏览器":
  "独立复核员填写 · 身份与持证资格由项目方另行核验";
let item,map,items,marks,recordId,frame,selected,overlay=false;
const maps=new Map();
const phase=()=>el("phase").value;
const stamp=n=>n==null?"—":(n*map.secondsPerTick).toFixed(3)+" 秒";
function pendingBlind(){
  return [
    ["连续原片覆盖",blind.ranges,r=>state.covered[r.id]],
    ["历史初标补充",blind.history,r=>state.decisions[r.id]],
    ["重点补核",blind.extra,r=>state.decisions[r.id]]
  ].map(([label,items,saved])=>({label,total:items.length,missing:items.filter(r=>!saved(r)).map(r=>r.id)}));
}

const atOrAfter=t=>{
  let lo=0,hi=map.pts.length-1;
  while(lo<hi){const mid=(lo+hi)>>1;if(map.pts[mid]<t)lo=mid+1;else hi=mid}
  return lo;
};
const nearest=t=>{
  const lo=atOrAfter(t);
  return lo && t-map.pts[lo-1]<map.pts[lo]-t?map.pts[lo-1]:map.pts[lo];
};
function seek(pts){video.pause();video.currentTime=Math.ceil(pts*map.secondsPerTick*1000)/1000}
function seekStart(){seek(map.pts[atOrAfter(item.window[0])])}
function updateMarks(){
  el("marks").textContent=["startPts","contactPts","endPts"].map((k,i)=>["开始","接触","结束"][i]+" "+stamp(marks[k])).join("　");
}
function paint(){
  const canvas=el("overlay");
  canvas.hidden=!(overlay && video.paused && !video.seeking && frame===item?.trigger?.pts);
  if(overlay)el("trigger-help").textContent=canvas.hidden?
    "正在定位触发帧。请暂停在触发帧查看标记。":"触发帧已显示 · 青色 A、黄色 B，圆圈标在脚点。";
  if(canvas.hidden)return;
  const ctx=canvas.getContext("2d");
  canvas.width=video.videoWidth;canvas.height=video.videoHeight;
  item.trigger.points.forEach(([x,y],i)=>{
    const px=x*canvas.width,py=y*canvas.height;
    const labelX=Math.max(5,Math.min(canvas.width-34,px+(i?22:-52)));
    const labelY=Math.max(42,py-20);
    const color=["#4cf2c7","#ffcb72"][i];
    ctx.beginPath();ctx.arc(px,py,15,0,2*Math.PI);
    ctx.strokeStyle="#071915";ctx.lineWidth=8;ctx.stroke();
    ctx.strokeStyle=color;ctx.lineWidth=4;ctx.stroke();
    ctx.font="bold 40px system-ui";ctx.strokeStyle="#071915";ctx.lineWidth=7;
    ctx.strokeText(i?"B":"A",labelX,labelY);
    ctx.fillStyle=color;ctx.fillText(i?"B":"A",labelX,labelY);
  });
}
function renderRecord(id){
  el("progress").textContent=pendingBlind().map(({label,total,missing})=>
    label+" "+(total-missing.length)+"/"+total).join(" · ");
  const continuous=phase()==="ranges", candidate=phase()==="selected";
  const record=continuous?state.events[id]:state.decisions[item.id];
  recordId=record?.id??null;
  marks=Object.fromEntries(["startPts","contactPts","endPts"].map(k=>[k,record?.[k]??item[k]??null]));
  form.reset();
  const choices=Object.values(state.events).filter(e=>e.partId===item.partId && e.startPts<item.window[1] && e.endPts>item.window[0]);
  for(const key of ["referenceId","linkedEvent"])options(fields[key],[["","不关联"],...choices.map(r=>[r.id,r.id+" · "+stamp(r.startPts)])]);
  Object.entries(record??{}).forEach(([k,v])=>{
    if(!fields[k])return;
    if(fields[k].type==="checkbox")fields[k].checked=v;
    else fields[k].value=v??"";
  });
  el("seen").hidden=!continuous;
  el("seen").disabled=Boolean(state.covered[item.id])||state.locked;
  el("rangeEdit").hidden=!continuous;
  el("existing").hidden=continuous || candidate;
  el("reference").hidden=candidate;
  el("candidate").hidden=!candidate;
  el("reveal").disabled=!record?.reviewValue;
  el("trigger-help").hidden=!candidate;
  if(candidate&&!overlay)el("trigger-help").textContent=record?.reviewValue?
    "点击「查看触发帧 A / B」显示双方脚点。":"先保存无框片段的判断，再点击「查看触发帧 A / B」。";
  fields.relation.disabled=!record?.triggerOpened;
  fields.triggerValue.disabled=!record?.triggerOpened;
  fields.reviewValue.disabled=Boolean(record?.triggerOpened);
  fields.sufficient.disabled=Boolean(record?.triggerOpened);
  fields.note.readOnly=Boolean(record?.triggerOpened);
  form.querySelector("button.primary").disabled=state.locked&&!candidate;
  const prior=Object.values(state.events).filter(e=>e.rangeId===item.id);
  options(el("edit"),[["","新记录"],...prior.map(r=>[r.id,r.id+" · "+stamp(r.startPts)])]);
  el("edit").value=recordId??"";
  updateMarks();
}
async function openItem(){
  video.pause();
  item=items[Number(el("item").value)];
  overlay=false;frame=null;el("overlay").hidden=true;
  if(!maps.has(item.partId))maps.set(item.partId,await api("/frames/"+item.partId));
  map=maps.get(item.partId);
  if(!video.src.endsWith("/"+item.partId)) video.src="/media/"+item.partId;
  seekStart();
  renderRecord();
  report(stamp(item.window[0])+" 至 "+stamp(item.window[1]));
}
async function openPhase(){
  if(phase()==="selected"){
    if(!state.locked)throw Error("请先锁定原片记录");
    selected??=await api("/value-data/selected");
  }
  items=phase()==="selected"?selected:blind[phase()];
  options(el("item"),items.map((r,i)=>[i,r.id]));
  await openItem();
}
video.requestVideoFrameCallback(function shown(_,data){
  if(map&&item){
    frame=nearest(data.mediaTime/map.secondsPerTick);
    if(data.mediaTime>=item.window[1]*map.secondsPerTick)video.pause();
    el("position").textContent=stamp(frame)+" · 源 PTS "+frame;
    paint();
  }
  video.requestVideoFrameCallback(shown);
});
video.onerror=()=>report("原片加载失败，请核对录像盘符");
video.addEventListener("seeked",paint);
video.addEventListener("play",()=>{
  if(!overlay)return;
  overlay=false;paint();
  el("trigger-help").textContent="正在播放无框原片。点击「查看触发帧 A / B」返回标记帧。";
});
watch("phase","change",openPhase);
watch("item","change",openItem);
watch("start","click",async()=>{seekStart();await video.play()});
watch("seen","click",()=>{state.covered[item.id]=[...item.window];store();renderRecord(recordId);report("已保存完整检查声明")});
watch("add","click",()=>renderRecord());
watch("edit","change",()=>renderRecord(el("edit").value));
watch("clearContact","click",()=>{marks.contactPts=null;updateMarks()});
document.querySelectorAll("[data-mark]").forEach(button=>button.onclick=()=>{
  if(!frame || video.seeking || frame<item.window[0] || frame>=item.window[1])return report("请定位到本片段内的实际帧");
  marks[button.dataset.mark]=frame;updateMarks();
});
watch("reveal","click",()=>{
  const record=state.decisions[item.id];
  if(!record?.reviewValue)throw Error("请先保存无框片段判断");
  if(!record.triggerOpened){
    record.triggerOpened=true;
    store();renderRecord();
  }
  overlay=true;
  video.pause();
  if(frame!==item.trigger.pts || video.seeking)seek(item.trigger.pts);
  paint();
});
watch("form","submit",e=>{
  e.preventDefault();
  const phaseNow=phase(), continuous=phaseNow==="ranges", candidate=phaseNow==="selected";
  if(state.locked&&!candidate)throw Error("原片记录已锁定");
  const data=Object.fromEntries(new FormData(form));
  const id=continuous?(recordId??crypto.randomUUID()):item.id;
  const linked=(!continuous&&!candidate)?state.events[data.referenceId]:null;
  const record={id,partId:item.partId,matchId:blind.parts[item.partId].matchId,
    timeBase:map.timeBase,window:item.window,regionConfirmed:continuous||candidate?true:(item.scope??null),role};
  if(candidate){
    const previous=state.decisions[id];
    Object.assign(record,{triggerPts:item.trigger.pts,triggerOpened:previous?.triggerOpened??false,
      relation:previous?.triggerOpened?data.relation:"",
      triggerValue:previous?.triggerOpened?data.triggerValue:"",complete:data.complete,linkedEvent:data.linkedEvent,
      duplicateOf:data.duplicateOf,unrelated:Boolean(data.unrelated)});
  }else{
    const source=linked??marks;
    if(!source.startPts || !source.endPts || source.startPts>=source.endPts ||
       (source.contactPts!==null && !(source.startPts<=source.contactPts && source.contactPts<source.endPts))){
      throw Error("请记录有效的开始和结束，首次接触可标无法确认");
    }
    if(source.startPts<item.window[0] || source.endPts>item.window[1])throw Error("事件时间超出当前复核片段");
    Object.assign(record,{startPts:source.startPts,endPts:source.endPts,contactPts:source.contactPts,
      participants:linked?.participants??data.participants.trim(),referenceId:linked?.id??"",rangeId:continuous?item.id:null});
  }
  Object.assign(record,{reviewValue:linked?.reviewValue??data.reviewValue,sufficient:linked?.sufficient??data.sufficient,
    note:linked?.note??data.note.trim()});
  if(candidate&&record.triggerOpened){
    const prior=state.decisions[id];
    for(const k of ["reviewValue","sufficient","note"])record[k]=prior[k];
  }
  if(!record.reviewValue||!record.sufficient||!record.note)throw Error("请选择价值和证据状态，并填写简短依据");
  if(!candidate&&!record.participants)throw Error("请填写实际双方；辨认不清可写“无法确认”");
  (continuous?state.events:state.decisions)[id]=record;
  store();renderRecord(id);report("已保存 "+(continuous?"事件":id));
});
watch("lock","click",()=>{
  const missing=pendingBlind().filter(group=>group.missing.length);
  if(missing.length)throw Error("还不能锁定。"+missing.map(group=>
    group.label+"尚缺 "+group.missing.join("、")).join("。")+"。");
  state.locked=true;store();el("phase").options[3].disabled=false;
  renderRecord(recordId);report("原片记录已锁定，可以打开回看片段");
});
watch("export","click",()=>{
  const url=URL.createObjectURL(new Blob([JSON.stringify({schema:"framecall.review-value.v1",role,...state},null,2)],{type:"application/json"}));
  Object.assign(document.createElement("a"),{href:url,download:"v34-05a-3-"+role+".json"}).click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
});
el("phase").options[3].disabled=!state.locked;
await openPhase();
