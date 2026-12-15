// Post-hoc replay on archived single-part matches. No changes to the frozen scorer.
import assert from "node:assert/strict";
import {createReadStream, readFileSync} from "node:fs";
import {join, resolve} from "node:path";
import {createInterface} from "node:readline";
import {reviewQueue} from "../frontend/src/reviewQueue.js";
import {evaluateContact} from "./evaluate-contact.mjs";

const [root, receipts] = process.argv.slice(2);
if (!receipts) throw Error("Usage: node scripts/audit-v35-review.mjs formal-root receipts-dir");
const read = path => JSON.parse(readFileSync(path, "utf8").replace(/^\uFEFF/, ""));
const archived = read(join(root,"tests-e219ad1f71f6-feadcd044a32.json"));

async function shortlist(dir, method, m) {
  const [part] = m.segments;
  assert.equal(m.segments.length,1);
  const path = join(dir,part.partId,"score",method,method+".jsonl");
  const events = [];
  for await (const line of createInterface({input:createReadStream(path), crlfDelay:Infinity})) {
    const {candidate:c, prediction, window:w} = JSON.parse(line);
    assert.equal(c.matchId,m.matchId);
    assert.equal(c.method,method);
    assert.equal(c.eventId,prediction.id);
    assert.equal(c.sourceTimeBase,part.timeBase);
    assert.ok(Number.isFinite(c.candidateScore));
    assert.deepEqual(prediction,m.predictions[events.length]);
    assert.deepEqual(w,m.clips[events.length]);
    const [num,den] = part.timeBase.split("/").map(Number);
    const startPts = w.start.sourcePts, endPts = w.end.sourcePts;
    const reviewWindow = {segmentId:part.segmentId,timeBase:part.timeBase,startPts,endPts,
      startMs:startPts*num*1000/den,endMs:endPts*num*1000/den};
    events.push({externalId:c.eventId, id:c.eventId, contactMetadataJson:JSON.stringify({
      candidate:{candidateScore:c.candidateScore}, reviewWindow})});
  }
  assert.equal(events.length,m.predictions.length);
  const rows = reviewQueue(events,"QUICK");
  assert.ok(rows.every(({window:w},i) => !i || w.startPts >= rows[i-1].window.endPts));
  const ids = new Set(rows.map(row=>row.event.externalId));
  assert.equal(ids.size,rows.length);
  return {ids, linked:new Set(rows.flatMap(row=>row.linked.map(e=>e.externalId)))};
}

function median(values) {
  const a = values.slice().sort((a,b)=>a-b);
  return a.length ? (a[Math.floor((a.length-1)/2)]+a[Math.floor(a.length/2)])/2 : null;
}

function report(name, matches) {
  const hits = matches.flatMap(m=>m.truth.filter(t=>t.outcome==="TP"));
  const clips = matches.flatMap(m=>m.clips);
  const byId = new Map(clips.map(w=>[w.id,w]));
  assert.equal(byId.size,clips.length);
  const inWindow = hits.filter(t=>{
    const w=byId.get(t.candidateId);
    return w.startMs<=t.firstContactMs && t.firstContactMs<w.endMs;
  });
  const medianMs = median(hits.map(t=>t.errorMs));
  const total = f=>matches.reduce((n,m)=>n+f(m),0);
  const scored=hits.length+total(m=>m.metrics.fp);
  const positive=hits.length+total(m=>m.metrics.fn);
  const rawSeconds = clips.reduce((s,w)=>s+(w.endMs-w.startMs)/1000,0);
  if(name.includes("QUICK")) assert.ok(rawSeconds<=300*matches.length+1e-6);
  console.log(name,JSON.stringify({windows:clips.length,scored,hits:hits.length,positive,
    precision:hits.length/scored,recall:hits.length/positive,medianMs,first:inWindow.length,
    complete:total(m=>m.reviewMedia.complete),unionSeconds:total(m=>m.reviewMedia.unionMs)/1000,
    ...(name.includes("QUICK")?{rawSeconds, outcomes:matches.map(m=>m.metrics.predictionOutcomes)}:{})}));
}

for (const method of ["distance-baseline","combined","V1"]) {
  const full = archived[method].matches;
  const picked = [], withLinked = [];
  for (const match of full) {
    const short = match.matchId.split("-")[1].slice(0,4);
    report(method+" "+short,[match]);
    if(method==="V1") continue;
    const dir = join(root,short);
    const input = read(join(dir,"evaluation-inputs",method+".json"));
    const [m] = input.matches;
    assert.equal(m.matchId,match.matchId);
    const selection = await shortlist(dir,method,m);
    const file = resolve(receipts,match.participantReviewRef.split(/[\\/]/).at(-1));
    const receipt = read(file);
    for(const [label,ids] of Object.entries(selection)) {
      const subset = {...m};
      subset.predictions = m.predictions.filter(p=>ids.has(p.id));
      subset.clips = m.clips.filter(w=>ids.has(w.id));
      assert.equal(subset.clips.length,ids.size);
      subset.participantReview = {recordRef:file,pairs:receipt.rows.filter(r=>r.method===method && ids.has(r.predictionId))};
      const [scored] = evaluateContact({...input,matches:[subset]}).matches;
      if (label==="ids") {
        report(method+" QUICK "+short,[scored]);
        picked.push(scored);
      } else withLinked.push(scored);
    }
  }
  report(method+" TEST",full);
  if(withLinked.length) report(method+" LINKED TEST",withLinked);
  if(picked.length) report(method+" QUICK TEST",picked);
}

// Compare the same events as well as the two methods' separate hit populations.
function hitErrors(method) {
  return new Map(archived[method].matches.flatMap(m=>m.truth.filter(t=>t.outcome==="TP")
    .map(t=>[JSON.stringify([m.matchId,t.id]),t.errorMs])));
}
const a = hitErrors("combined"), b = hitErrors("distance-baseline");
const common = [...a.keys()].filter(k=>b.has(k));
const differences = common.map(k=>Math.round((a.get(k)-b.get(k))*1e6)/1e6);
console.log("COMMON", {n:common.length, combinedMs:median(common.map(k=>a.get(k))),
  baselineMs:median(common.map(k=>b.get(k))), differenceMs:median(differences),
  closer:differences.filter(x=>x<0).length, equal:differences.filter(x=>x===0).length,
  farther:differences.filter(x=>x>0).length});
