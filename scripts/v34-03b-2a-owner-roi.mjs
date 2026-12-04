import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { classify } from './match-annotation/review-query.mjs';

const root='storage/experiments/';
const audit=root+'v34-03b-2a/owner-roi-followup/';
const read=path=>JSON.parse(readFileSync(path,'utf8'));
const save=(name,data)=>writeFileSync(audit+name+'.json',JSON.stringify(data,null,2)+'\n');

export function splitReasons(samples, region) {
  const [x0,y0,x1,y1]=region.near;
  const bothByFrame=samples.map(([, , points])=>points.filter(
    ([x,y])=>x>=x0 && x<=x1 && y>=y0 && y<=y1).length);
  return { split:bothByFrame.includes(1), bothMoveAcross:bothByFrame.includes(0) && bothByFrame.includes(2) };
}

export function union(intervals, start=-Infinity, stop=Infinity) {
  let end=start, total=0;
  for(const [a,b] of [...intervals].sort((x,y)=>x[0]-y[0])){
    const lo=Math.max(a,start), hi=Math.min(b,stop);
    if(hi<=lo)continue;
    total+=Math.max(0,hi-Math.max(end,lo));
    end=Math.max(end,hi);
  }
  return total;
}

export function hasUnconfirmedSupport(entry, scope) {
  return !scope || entry.episodes.some(ep=>ep.samples.some(([pts])=>pts<scope[0] || pts>=scope[1]));
}

function auditClip(name, path) {
  const bytes=readFileSync(path), roi=JSON.parse(bytes);
  const { region }=roi;
  const { meta, entries, frames }=read(root+'v34-03b/'+name+'.json');
  for(const k of ['matchId','partId','width','height'])assert.equal(roi[k],meta[k]);
  assert.equal(roi.sourceTimeBase,meta.timeBase);
  assert.equal(roi.status,'CONFIRMED_BY_OPERATOR');
  const [n,d]=meta.timeBase.split('/').map(Number), tick=n/d;
  const [lo,hi]=[region.startPts,region.endPts];
  assert.ok(meta.startPts<=lo && lo<hi && hi<=meta.endPts);
  const [rp,ri]=region.nearReference;
  const [x0,y0,x1,y1]=region.near;
  assert.ok(region.confirmed && lo<=rp && rp<hi && frames.some(([p,i])=>p===rp && i===ri));
  assert.ok(0<=x0 && x0<x1 && x1<=1 && 0<=y0 && y0<y1 && y1<=1);
  const rows=entries.map(entry=>{
    const episodes=entry.episodes.map((episode,i)=>{
      const samples=episode.samples.filter(([p])=>lo<=p && p<hi);
      const kind=classify({...entry,episodes:[episode]},lo,hi,region);
      return {i,pair:entry.candidate.pairEpisodes[i].pairTrackKeys,kind,
        ...splitReasons(samples,region),first:samples[0]?.[0],last:samples.at(-1)?.[0]};
    });
    return {entry,episodes,kind:classify(entry,lo,hi,region)};
  });
  const time=rows.filter(r=>r.kind && r.kind!=='CONTEXT_ONLY');
  const near=time.filter(r=>r.kind==='NEAR_PLAY');
  const mixed=time.filter(r=>r.kind==='BOUNDARY_OR_MIXED');
  const priority=time.filter(r=>r.kind!=='OTHER_PLAY');
  const windows=rs=>rs.map(({entry:e})=>[e.startPts,e.endPts]);
  const inside=rs=>union(windows(rs),lo,hi)*tick;
  const edges=[];
  for(const [i,a] of near.entries()){
    for(const b of near.slice(i+1)){
      if(a.entry.endPts<=b.entry.startPts || b.entry.endPts<=a.entry.startPts)continue;
      for(const p of a.episodes.filter(e=>e.kind==='NEAR_PLAY')){
        for(const q of b.episodes.filter(e=>e.kind==='NEAR_PLAY')){
          const shared=p.pair.filter(k=>q.pair.includes(k)).length;
          if(!shared)continue;
          const [before,after]=p.first<=q.first?[p,q]:[q,p];
          edges.push({ids:[a.entry.candidate.eventId,b.entry.candidate.eventId],p,q,shared,
            gapSeconds:(after.first-before.last)*tick});
        }
      }
    }
  }
  const flags=mixed.map(({entry,episodes})=>({
    id:entry.candidate.eventId,split:episodes.some(ep=>ep.split),
    bothMoveAcross:episodes.some(ep=>ep.bothMoveAcross),
    acrossPureEpisodes:episodes.some(ep=>ep.kind==='NEAR_PLAY') && episodes.some(ep=>ep.kind==='OTHER_PLAY'),
    otherReason:region.outside? 'OUTSIDE_REFERENCE_MAY_CONTRIBUTE':null,episodes}));
  const summary={
    clip:name,sha256:createHash('sha256').update(bytes).digest('hex'),pts:[lo,hi],
    entries:{original:entries.length,time:time.length,near:near.length,mixed:mixed.length,priority:priority.length},
    nearEpisodes:{all:near.reduce((sum,r)=>sum+r.episodes.length,0),
      supportedInScope:near.flatMap(r=>r.episodes).filter(ep=>ep.kind==='NEAR_PLAY').length},
    watch:{time:inside(time),near:inside(near),priority:inside(priority),nearFullW0:union(windows(near))*tick},
    mixedReasons:Object.fromEntries(['split','bothMoveAcross','acrossPureEpisodes'].map(k=>[k,flags.filter(r=>r[k]).length])),
    overlapLinks:{samePair:edges.filter(e=>e.shared===2).length,sharedOne:edges.filter(e=>e.shared===1).length}
  };
  summary.exclusiveMixedReasons=flags.reduce((counts,f)=>{
    const key=['split','bothMoveAcross','acrossPureEpisodes'].filter(k=>f[k]).join('+')||'other';
    counts[key]=(counts[key]||0)+1;
    return counts;
  },{});
  save(name,{...summary,flags,edges,entries:rows.filter(r=>r.kind).map(({entry,episodes,kind})=>({
    id:entry.candidate.eventId,kind,startPts:entry.startPts,endPts:entry.endPts,peakPts:entry.candidate.peakSourcePts,episodes
  }))});
  return summary;
}

function fullFallback(results) {
  const index=read(root+'v34-03b/index.json');
  const totals={original:0,kept:0,unknown:0,watchOriginal:0,watchKept:0};
  const selected={};
  for(const meta of index){
    const {entries}=read(root+'v34-03b/'+meta.name+'.json');
    const confirmed=results.find(r=>r.clip===meta.name && r.pts);
    const auditRows=confirmed?read(audit+meta.name+'.json').entries:[];
    const classes=new Map(auditRows.map(r=>[r.id,r.kind]));
    const windows=[];
    selected[meta.name]=[];
    for(const e of entries){
      const unknown=hasUnconfirmedSupport(e,confirmed?.pts) || classes.get(e.candidate.eventId)==='UNKNOWN';
      if(unknown)totals.unknown++;
      if(unknown || classes.get(e.candidate.eventId)!=='OTHER_PLAY'){
        windows.push([e.startPts,e.endPts]);
        selected[meta.name].push(e.candidate.eventId);
      }
    }
    const [n,d]=meta.timeBase.split('/').map(Number);
    totals.original+=entries.length;
    totals.kept+=windows.length;
    totals.watchOriginal+=union(entries.map(e=>[e.startPts,e.endPts]))*n/d;
    totals.watchKept+=union(windows)*n/d;
  }
  save('full-kept',selected);
  return totals;
}

if(process.argv[1] && pathToFileURL(process.argv[1]).href===import.meta.url){
  mkdirSync(audit,{recursive:true});
  const results=['74AA-check','0587-design','152F-design'].map(name=>{
    const path=root+'v34-03b-2a/'+name+'-owner-roi.json';
    return existsSync(path)?auditClip(name,path):{clip:name,status:'WAITING_OWNER'};
  });
  save('summary',results);
  const full=fullFallback(results);
  save('full-fallback',full);
  console.log(JSON.stringify(results,null,2));
  console.log(JSON.stringify(full,null,2));
}
