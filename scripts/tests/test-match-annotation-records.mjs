import assert from "node:assert/strict";
import test from "node:test";
import { reviewRows, validateAppend } from "../match-annotation/records.mjs";

const first = { id: "a", start: { sourcePts: 100 }, revision: 1 };
const other = { id: "a", start: { sourcePts: 200 }, revision: 2 };

test("legacy revisions keep distinct contests and original row provenance", () => {
  const same = { ...first, revision: 2, savedAt: "later" };
  const rows = reviewRows([first, same, other]);
  assert.deepEqual(rows.map(r => [r.id, r.originalRows, r.start.sourcePts]), [
    ["a:row-1", [1, 2], 100], ["a:row-3", [3], 200],
  ]);
});

test("an explicit amendment only replaces the selected record in the export", () => {
  const amendment = { ...first, note: "verified", revision: 2, revisesRow: 1 };
  validateAppend([first, other], [first, other, amendment]);
  const rows = reviewRows([first, other, amendment]);
  assert.deepEqual(rows.map(r => r.originalRows), [[1, 3], [2]]);
  assert.equal(rows[0].note, "verified");
});

test("ordinary new saves cannot reuse an ID or rewrite the original history", () => {
  assert.throws(() => validateAppend([first], [first, other]), /重复/);
  assert.throws(() => validateAppend([first], [other]), /保留/);
  assert.throws(() => validateAppend([first], [first, { ...other, revisesRow: 2 }]), /原记录/);
});
