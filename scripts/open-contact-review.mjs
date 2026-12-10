import {readFile, writeFile, mkdir} from "node:fs/promises";
import {resolve, dirname} from "node:path";
import {pathToFileURL} from "node:url";

// Prepare the private, file:// entry using only sources named in this review bundle.
const [material, manifest] = process.argv.slice(2);
if (!material || !manifest) throw Error("Usage: node scripts/open-contact-review.mjs bundle.json source-freeze-verified.json");
const bundle = JSON.parse(await readFile(material, "utf8"));
const sources = JSON.parse(await readFile(manifest, "utf8"));
const media = {};
for (const match of bundle.matches) {
  for (const segment of match.segments) {
    const part = sources.parts.find(p => p.matchId === match.matchId && p.segment.partId === segment.partId);
    if (!part || part.segment.timeBase !== segment.timeBase) throw Error("Source mismatch: " + segment.partId);
    media[segment.partId] = pathToFileURL(resolve(part.source)).href;
  }
}
const target = resolve("storage/experiments/contact-review/session.js");
await mkdir(dirname(target), {recursive:true});
await writeFile(target, "window.contactSession = " + JSON.stringify({bundle,media}) + ";\n");
console.log(resolve("scripts/match-annotation/contact-review.html"));