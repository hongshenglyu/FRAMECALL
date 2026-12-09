import { createReadStream } from "node:fs";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { convertV1ContactProcess, collectContactReviewEdges } from "./evaluate-contact.mjs";

const [evidenceDir, runDir] = process.argv.slice(2);
if (!evidenceDir || !runDir) throw Error("Usage: node scripts/pack-formal-contact.mjs frozen-evidence-dir completed-run-dir");
const parse = async path => JSON.parse((await readFile(path, "utf8")).replace(/^\uFEFF/, ""));
const [freeze, source, data, complete, timeline, v1] = await Promise.all([
  parse(join(evidenceDir, "formal-freeze.json")), parse(join(evidenceDir, "source-freeze-verified.json")),
  parse(join(evidenceDir, "formal-data-frozen.json")), parse(join(runDir, "complete.json")),
  parse(join(runDir, "segments.json")), parse(join(runDir, "formal-v1.json"))
]);
const gt = data.matches.find(m => m.matchId === complete.matchId);
if (!freeze.formalSplitFrozen || !data.formalSplitFrozen || complete.status !== "COMPLETED" ||
    v1.matchId !== complete.matchId || gt?.split !== freeze.split[complete.matchId]) throw Error("Frozen truth and completed prediction run must identify the same match");
const parts = new Map(source.parts.filter(p => p.matchId === gt.matchId).map(p => [p.segment.partId, p]));
const segments = timeline.map(segment => {
  const { sourceStartPts, sourceEndPts, partId } = segment;
  const part = parts.get(partId), gtSegment = gt.segments.find(s => s.segmentId === segment.segmentId);
  if (!gtSegment || part?.segment.timeBase !== segment.timeBase || gtSegment.continuityId !== segment.continuityId) {
    throw Error(`Prediction timeline differs from frozen coverage mapping: ${partId}`);
  }
  const clip = ranges => ranges.map(([lo, hi]) => [Math.max(lo, sourceStartPts), Math.min(hi, sourceEndPts)])
    .filter(([lo, hi]) => lo < hi);
  return { ...segment, mediaStartPts: part.mediaStartPts, annotatedRanges: clip(gtSegment.annotatedRanges),
    invalidRanges: clip(gtSegment.invalidRanges ?? []), predictionRunRef: resolve(runDir, "complete.json") };
});
const output = join(runDir, "evaluation-inputs");
await mkdir(output, { recursive: true });
for (const method of [...Object.keys(complete.methods), "V1"]) {
  const predictions = [], clips = [], evidenceFiles = [];
  for (const segment of segments) {
    if (method === "V1") {
      const part = v1.parts.find(p => p.segment.segmentId === segment.segmentId);
      if (!part) throw Error(`Missing V1 segment ${segment.segmentId}`);
      for (const process of part.processes) {
        const { prediction, window } = convertV1ContactProcess(process, segment, parts.get(segment.partId).source);
        predictions.push(prediction);
        clips.push(window);
      }
    } else {
      const file = resolve(runDir, segment.partId, "score", method, method + ".jsonl");
      evidenceFiles.push(file);
      const lines = createInterface({ input: createReadStream(file, "utf8"), crlfDelay: Infinity });
      for await (const line of lines) {
        if (!line.trim()) continue;
        const { prediction, window } = JSON.parse(line);
        predictions.push(prediction);
        clips.push(window);
      }
    }
  }
  const match = { matchId: gt.matchId, split: gt.split, truth: gt.truth, segments, predictions, clips,
    coverageReviewRef: gt.source, predictionRunRef: resolve(runDir, "complete.json"), evidenceFiles };
  collectContactReviewEdges(match, freeze.toleranceMs, true);
  const payload = { schema: "framecall.contact-evaluation.v1", kind: "ADJUDICATED", method, matches: [match],
    protocol: { frozenRef: resolve(evidenceDir, "formal-freeze.json"), toleranceMs: freeze.toleranceMs } };
  await writeFile(join(output, method + ".json"), JSON.stringify(payload, null, 2), { flag: "wx" });
}
