import { createReadStream } from "node:fs";
import { readFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { createInterface } from "node:readline";
import { isDeepStrictEqual } from "node:util";
import { collectContactReviewEdges } from "./evaluate-contact.mjs";

const files = process.argv.slice(2);
if (!files.length) throw Error("Usage: node scripts/prepare-contact-review.mjs method.json [method.json ...]");
const matches = new Map(), methods = new Set();
for (const file of files) {
  const input = JSON.parse((await readFile(file, "utf8")).replace(/^\uFEFF/, ""));
  if (input.schema !== "framecall.contact-evaluation.v1" || !["SYNTHETIC", "ADJUDICATED"].includes(input.kind)
      || !input.method || methods.has(input.method)) throw Error(`Invalid or duplicate method package: ${file}`);
  methods.add(input.method);
  for (const match of input.matches) {
    const timeTolerance = input.protocol?.toleranceMs ?? 2000;
    const edges = collectContactReviewEdges(match, timeTolerance, input.kind === "ADJUDICATED");
    const subject = matches.get(match.matchId) ?? {
      matchId: match.matchId, split: match.split, timeTolerance, segments: match.segments,
      truth: match.truth, evidence: []
    };
    if (subject.split !== match.split || timeTolerance !== subject.timeTolerance
        || !isDeepStrictEqual(subject.truth, match.truth) || !isDeepStrictEqual(subject.segments, match.segments)) {
      throw Error(`Methods have different truth, coverage, or time settings: ${match.matchId}`);
    }
    const predictions = new Map(match.predictions.map(p => [p.id, p]));
    const windows = new Map((match.clips ?? []).map(clip => [clip.id, clip]));
    const evidence = new Map();
    const required = new Set(edges.map(edge => edge.predictionId));
    for (const ref of match.evidenceFiles ?? []) {
      const lines = createInterface({ input: createReadStream(resolve(dirname(file), ref), "utf8"), crlfDelay: Infinity });
      for await (const line of lines) {
        if (!line.trim()) continue;
        const { prediction, candidate } = JSON.parse(line);
        if (!required.has(prediction.id)) continue;
        const peak = candidate.peakEvidence;
        const expected = predictions.get(prediction.id).peak;
        if (!isDeepStrictEqual(prediction.peak, expected) || peak.sourcePts !== expected.sourcePts ||
            peak.partId !== expected.partId || evidence.has(prediction.id)) throw Error(`Evidence mismatch: ${prediction.id}`);
        evidence.set(prediction.id, { pair: peak.pairTrackKeys, points: peak.points,
          triggerRef: peak.evidenceId, frameIndex: peak.frameIndex, support: peak.motionSupport });
      }
    }
    for (const edge of edges) {
      const p = predictions.get(edge.predictionId);
      const proof = evidence.get(p.id) ?? p.reviewEvidence;
      if (input.kind === "ADJUDICATED" && (!proof?.triggerRef || proof.pair?.length !== 2
          || (input.method === "V1" && !isDeepStrictEqual(proof.seedPeak, p.peak)))) {
        throw Error(`Missing original trigger evidence: ${p.id}`);
      }
      subject.evidence.push({ ...edge, method: input.method, peak: p.peak,
        window: windows.get(p.playableClipId) ?? null, proof });
    }
    matches.set(match.matchId, subject);
  }
}
console.log(JSON.stringify({ methods: [...methods], matches: [...matches.values()] }, null, 2));
