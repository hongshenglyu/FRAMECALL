import {createReadStream,readFileSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {createInterface} from 'node:readline';
import {classify} from './match-annotation/review-query.mjs';
import {union} from './v34-03b-2a-owner-roi.mjs';

const out=process.argv[2]??'storage/experiments/v34-05a-full-74AA';
const {meta,region,roiSha256}=JSON.parse(readFileSync(join(out,'roi-config.json'),'utf8'));
const [n,d]=meta.timeBase.split('/').map(Number);
const [lo,hi]=[region.startPts,region.endPts];
const rows=createInterface({input:createReadStream(join(out,'roi-query.jsonl')),crlfDelay:Infinity});
const local={time:[],near:[],priority:[]};
const full={original:[],priority:[]};
const classes={};
let unknown=0;
for await(const line of rows){
  const e=JSON.parse(line), w=[e.startPts,e.endPts];
  const kind=classify(e,lo,hi,region);
  full.original.push(w);
  const uncertain=e.outsideScope || kind==='UNKNOWN';
  if(uncertain) unknown++;
  if(uncertain || kind!=='OTHER_PLAY')full.priority.push(w);
  if(kind){
    classes[kind]=(classes[kind]??0)+1;
    if(kind==='CONTEXT_ONLY')continue;
    local.time.push(w);
    if(kind==='NEAR_PLAY')local.near.push(w);
    if(kind!=='OTHER_PLAY')local.priority.push(w);
  }
}
const stats=(groups,start,stop)=>Object.fromEntries(Object.entries(groups).map(([k,windows])=>
  [k,{entries:windows.length,watchSeconds:union(windows,start,stop)*n/d}]));
const result={roiSha256,scopePts:[lo,hi],timeBase:meta.timeBase,classes,unknown,
  local:stats(local,lo,hi),full:stats(full,meta.startPts,meta.endPts)};
writeFileSync(join(out,'roi-summary.json'),JSON.stringify(result,null,2)+'\n',{flag:'wx'});
console.log(result);
