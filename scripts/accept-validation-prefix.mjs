// Reproduce only the three adjudicated validation contests in the owner's receipt.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { collectContactReviewEdges, evaluateContact } from "./evaluate-contact.mjs";

const [root, run, out] = process.argv.slice(2);
const read = path => JSON.parse(readFileSync(path,"utf8").replace(/^\uFEFF/,""));
const receipt = resolve(root,"referee-receipts/23A6-participant-a26e2bdd9047.json");
const hash = path => createHash("sha256").update(readFileSync(path)).digest("hex");
assert.equal(hash(receipt),"a26e2bdd90471d2363eb015cfafcbc8e1aa4108a9e3a43ed21ced53524e4b25f");
const bundle = read(join(root,"23A6-contact-review.json"));
const [material] = bundle.matches;
const first = material.truth.filter(t => t.visibility==="VISIBLE_CONTACT").slice(0,3);
const ids = new Set(first.map(t=>t.id));
const rows = read(receipt).rows;
const scope = "23A6 first three visible contests in original order, eligible predictions only";
assert.equal(rows.length,128);
mkdirSync(out,{recursive:true});
const summary = [];
for (const method of bundle.methods) {
  const original = join(run,"evaluation-inputs",method+".json");
  const input = read(original), [m] = input.matches;
  assert.equal(input.kind,"ADJUDICATED");
  assert.equal(m.split,"VALIDATION");
  assert.equal(m.matchId,material.matchId);
  assert.deepEqual(m.truth.filter(t=>t.visibility==="VISIBLE_CONTACT").slice(0,3).map(t=>t.id),[...ids]);
  const edges = collectContactReviewEdges(m,input.protocol.toleranceMs,true).filter(e=>ids.has(e.truthId));
  const key = e => JSON.stringify([e.truthId,e.predictionId]);
  const review = rows.filter(r=>r.method===method);
  assert.ok(review.every(r=>r.matchId===m.matchId));
  assert.deepEqual(review.map(key).sort(),edges.map(key).sort());
  const references = new Map(material.evidence.filter(e=>e.method===method && ids.has(e.truthId)).map(e=>[key(e),e]));
  const predictions = new Map(m.predictions.map(p=>[p.id,p]));
  const clips = new Map(m.clips.map(c=>[c.id,c]));
  for (const e of edges) {
    const p = predictions.get(e.predictionId), ref = references.get(key(e));
    assert.deepEqual(p.peak,ref.peak);
    assert.deepEqual(clips.get(p.playableClipId),ref.window);
  }
  m.truth = m.truth.filter(t=>ids.has(t.id));
  const eligible = new Set(edges.map(e=>e.predictionId));
  m.predictions = m.predictions.filter(p=>eligible.has(p.id));
  m.clips = m.predictions.map(p=>clips.get(p.playableClipId));
  input.protocol.acceptanceScope = scope;
  const copy = join(out,method+"-scope.json");
  writeFileSync(copy,JSON.stringify(input));
  const reviewed = JSON.parse(execFileSync(process.execPath,["scripts/apply-contact-review.mjs",copy,receipt],{encoding:"utf8"}));
  const result = evaluateContact(reviewed);
  writeFileSync(join(out,method+"-reviewed.json"),JSON.stringify(reviewed));
  const matches = result.matches[0].truth.filter(t=>t.outcome==="TP").map(t=>[t.id,t.candidateId]);
  summary.push({method,sourceSha256:hash(original),rows:edges.length,matches});
}
assert.equal(summary.reduce((n,s)=>n+s.rows,0),128);
writeFileSync(join(out,"acceptance.json"),JSON.stringify({scope,receiptSha256:hash(receipt),fullMatchMetrics:null,summary},null,2));
console.log(summary.map(s=>[s.method,s.rows,s.matches.length]));
