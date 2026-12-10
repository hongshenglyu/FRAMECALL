// Run after both authorized reviewers' full-match exports have been received.
import assert from "node:assert/strict";
import {readFileSync, writeFileSync} from "node:fs";
import {join, resolve} from "node:path";
import {isDeepStrictEqual} from "node:util";
import {evaluateContact} from "./evaluate-contact.mjs";

const [root, firstReceipt, secondReceipt, output] = process.argv.slice(2);
if (!output) throw Error("Usage: node scripts/score-frozen-tests.mjs formal-root 0E06-receipt 3299-receipt new-results.json");
const read = path => JSON.parse(readFileSync(path,"utf8").replace(/^\uFEFF/,""));
const grouped = new Map();
const methods = ["combined","distance-baseline","without-closing-speed","without-relative-velocity-change","V1"];
const key = r => JSON.stringify([r.truthId,r.method,r.predictionId]);
for (const [short,id,file] of [["0E06","E2026-0E0681C00F",firstReceipt],["3299","E2025-329938CCB6",secondReceipt]]) {
  const dir = join(root,short);
  const receipt = read(file);
  const [material] = read(join(dir,"contact-review.json")).matches;
  assert.equal(material.matchId,id);
  assert.deepEqual(receipt.rows.map(key).sort(),material.evidence.map(key).sort(),"Missing, extra or duplicate participant judgments");
  assert.ok(receipt.rows.every(r=>r.matchId===id && r.reviewer?.trim() && r.notes?.trim()));
  for (const method of methods) {
    const input = read(join(dir,"evaluation-inputs",method+".json"));
    const [m] = input.matches;
    assert.equal(input.kind,"ADJUDICATED");
    assert.equal(input.method,method);
    assert.equal(m.matchId,id);
    assert.equal(m.split,"TEST");
    m.participantReview = {recordRef:resolve(file),pairs:receipt.rows.filter(r=>r.method===method)};
    if (!grouped.has(method)) grouped.set(method,input);
    else {
      const group = grouped.get(method);
      assert.ok(isDeepStrictEqual(group.protocol,input.protocol));
      group.matches.push(m);
    }
  }
}
const results = Object.fromEntries([...grouped].map(([method,input])=>[method,evaluateContact(input)]));
writeFileSync(output,JSON.stringify(results),{flag:"wx"});
