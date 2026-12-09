import { readFile } from "node:fs/promises";
import { evaluateContact } from "./evaluate-contact.mjs";

const [packagePath, progressPath] = process.argv.slice(2);
if (!packagePath || !progressPath) throw Error("Usage: node scripts/apply-contact-review.mjs method.json review-progress.json");
const read = async path => JSON.parse((await readFile(path, "utf8")).replace(/^\uFEFF/, ""));
const [input, progress] = await Promise.all([read(packagePath), read(progressPath)]);
if (!input.method) throw Error("Missing method name");
for (const match of input.matches) {
  const rows = progress.rows.filter(row => row.method === input.method && row.matchId === match.matchId);
  if (rows.some(row => !row.reviewer?.trim() || !row.notes?.trim())) throw Error("A decision lacks reviewer or evidence notes");
  match.participantReview = { recordRef: progressPath, pairs: rows };
}
// Refuse incomplete review before producing a scoreable package.
evaluateContact(input);
console.log(JSON.stringify(input, null, 2));
