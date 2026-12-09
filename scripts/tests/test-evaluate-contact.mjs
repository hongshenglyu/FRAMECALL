import { readFileSync } from "node:fs";
import test from "node:test";
import assert from "node:assert/strict";
import { evaluateContact, convertContactCandidates, collectContactReviewEdges, convertV1ContactProcess } from "../evaluate-contact.mjs";

const fixture = () => JSON.parse(readFileSync(new URL("../../docs/examples/contact-evaluation.synthetic.json", import.meta.url), "utf8"));
const point = sourcePts => ({ segmentId: "S1", partId: "SYNTH-P1", sourcePts });
const candidate = (id, time, extra) => ({ id, eventType: "CONTACT", peak: point(time), ...extra });
const truth = (id, time) => ({
  id, sceneType: "CONTEST", visibility: "VISIBLE_CONTACT",
  start: point(time - 200), firstContact: point(time), end: point(time + 200)
});

test("delivered windows clip to valid coverage and deduplicate across media kinds", () => {
  const input = fixture();
  const [match] = input.matches;
  match.segments[0].invalidRanges = [[6000, 6500]];
  match.truth = [truth("A", 4000), truth("B", 7500), truth("C", 8900)];
  match.clips = [
    { id: "M", mediaRef: "m.mp4", start: point(2500), end: point(6900) },
    { id: "S", kind: "SOURCE", mediaRef: "original.mp4", start: point(6300), end: point(10500) }
  ];
  match.predictions = [candidate("P1", 4000, { playableClipId: "M" }),
    candidate("P2", 7500, { playableClipId: "S" }), candidate("P3", 8900)];
  const media = evaluateContact(input).reviewMedia;
  assert.deepEqual([media.eligibleMs,media.mp4Ms,media.sourceMs,media.unionMs], [8500,3900,3500,7000]);
  assert.deepEqual([media.completeMp4,media.completeSource,media.matchedWithoutWindow], [1,1,1]);
  assert.equal(media.completeOfPositive, 2/3);
  assert.equal(media.watchShare, 7000/8500);
});

test("an exact tolerance boundary matches; overlapping clips cannot rescue an out-of-tolerance peak", () => {
  const input = fixture();
  const [match] = input.matches;
  match.clips = [{ id: "CLIP", mediaRef: "synthetic", start: point(3000), end: point(7000) }];
  match.predictions = [candidate("A", 6000, { playableClipId: "CLIP" })];
  assert.equal(evaluateContact(input).matches[0].predictions[0].errorMs, 2000);
  match.predictions[0].peak = point(6001);
  const { micro } = evaluateContact(input);
  assert.deepEqual([micro.tp, micro.fp, micro.fn], [0, 1, 1]);
});

test("adjacent contests maximize match count first and assign duplicates by least timing error", () => {
  const input = fixture();
  const [match] = input.matches;
  match.truth = [truth("A", 4000), truth("B", 7000)];
  match.predictions = [candidate("C", 2100), candidate("D", 5500)];
  assert.deepEqual(evaluateContact(input).matches[0].truth.map(t => t.candidateId), ["C", "D"]);
  match.truth = [truth("A", 4000)];
  match.predictions = [candidate("C", 2100), candidate("D", 5500), candidate("E", 5500)];
  const result = evaluateContact(input);
  assert.equal(result.matches[0].truth[0].candidateId, "D");
  assert.equal(result.matches[0].predictions.find(p => p.id === "E").outcome, "FP");
  assert.deepEqual([result.micro.tp, result.micro.fp, result.micro.fn], [1, 2, 0]);
});

test("different matches and distinct continuous segments cannot share a TP", () => {
  const input = fixture();
  const [match] = input.matches;
  match.truth = [truth("A", 9500)];
  match.segments[0].sourceEndPts = 10000;
  match.segments.push({ ...match.segments[0], partId: "P2", segmentId: "S2", continuityId: "C2", matchStartMs: 9000 });
  match.predictions = [candidate("A", 1010, { peak: { ...point(1010), segmentId: "S2", partId: "P2" } })];
  input.matches.push({ ...fixture().matches[0], matchId: "M2", truth: [], predictions: [candidate("B", 9500)] });
  const gap = evaluateContact(input);
  assert.deepEqual([gap.micro.tp, gap.micro.fp, gap.micro.fn], [0, 2, 1]);
  match.segments[1].continuityId = "C1";
  assert.equal(evaluateContact(input).matches[0].metrics.tp, 1);
  match.predictions[0].peak.partId = "SYNTH-P1";
  assert.throws(() => evaluateContact(input), /Missing source PTS mapping/);
});

test("negative contests count as FP; insufficient view, scope, invalid video and unlabeled peaks stay distinct", () => {
  const input = fixture();
  const [match] = input.matches;
  match.truth = ["NO_VISIBLE_CONTACT", "INSUFFICIENT_VIEW", "OUT_OF_SCOPE"].map((visibility, i) =>
    ({ ...truth("T" + i, 3000 + i * 1000), visibility, firstContact: null }));
  match.segments[0].invalidRanges = [[6000, 6500]];
  match.predictions = [3000, 4000, 5000, 6200, 10500].map((time, i) => candidate("P" + i, time));
  const { micro, difficultNegatives } = evaluateContact(input);
  assert.deepEqual(difficultNegatives, { contests: 1, contestsWithFp: 1, fpPeaks: 1 });
  assert.deepEqual({ ...micro.predictionOutcomes },
    { FP: 1, INSUFFICIENT_VIEW: 1, OUT_OF_SCOPE: 1, INVALID_VIDEO: 1, UNANNOTATED: 1 });
  assert.deepEqual([micro.precision, micro.recall, micro.f1], [0, null, 0]);
  match.predictions = [];
  const empty = evaluateContact(input).micro;
  assert.deepEqual([empty.precision, empty.recall, empty.f1], [null, null, null]);
});

test("adjudicated inputs require protocol, independent review, run coverage and valid source mapping", () => {
  const input = fixture();
  const [match] = input.matches;
  input.kind = "ADJUDICATED";
  assert.throws(() => evaluateContact(input), /frozen protocol/);
  input.protocol.frozenRef = "fixture-protocol";
  match.coverageReviewRef = "fixture-coverage";
  match.predictionRunRef = "fixture-run";
  assert.throws(() => evaluateContact(input), /Annotated segment needs prediction run/);
  match.segments[0].predictionRunRef = match.predictionRunRef;
  assert.throws(() => evaluateContact(input), /independent adjudication/);
  match.truth[0].decision = {
    source: "LICENSED_REFEREE_ADJUDICATION", annotatorId: "A", reviewerId: "A", recordRef: "fixture"
  };
  assert.throws(() => evaluateContact(input), /independent adjudication/);
  match.truth[0].decision.reviewerId = "B";
  delete match.segments[0].timeBase;
  assert.throws(() => evaluateContact(input), /Invalid source PTS mapping/);
});

test("P3 conversion preserves original peak PTS and rejects unconfirmed upload scopes", () => {
  const run = { matchId: "M", partId: "P", segmentId: 0, sourceTimeBase: "1/90000", peakSourcePts: 90001, eventId: "X" };
  const scope = { matchId: "M", partId: "P", segmentId: "S", sourceSegmentId: 0, timeBase: "1/90000" };
  assert.equal(convertContactCandidates([run], scope)[0].peak.sourcePts, 90001);
  assert.throws(() => convertContactCandidates([{ ...run, matchId: "UPLOAD-T161" }], scope), /does not match/);
});

test("reviewed concurrent contests may cross; a closer wrong pair and duplicate get no credit", () => {
  const input = fixture();
  const [m] = input.matches;
  m.truth = [truth("A",4000), truth("B",4100)];
  m.predictions = [candidate("X",4000),candidate("Y",4100),candidate("Z",4200)];
  const pairs = [];
  for (const t of m.truth) for (const p of m.predictions) {
    const same = t.id === "A" ? p.id !== "X" : p.id === "X";
    pairs.push({ truthId:t.id, predictionId:p.id, decision:same ? "SAME_PAIR_AND_CONTEST" : "DIFFERENT" });
  }
  m.participantReview = { recordRef:"synthetic-pair-review", pairs };
  const result = evaluateContact(input).matches[0];
  assert.deepEqual(result.truth.map(t => t.candidateId), ["Y","X"]);
  assert.equal(result.predictions[2].outcome,"FP");
  // A can now take X cheaply, but B needs X. An augmenting path must reassign A.
  pairs[0].decision = "SAME_PAIR_AND_CONTEST";
  assert.deepEqual(evaluateContact(input).matches[0].truth.map(t => t.candidateId), ["Y","X"]);
  pairs[0].decision = "UNRESOLVED";
  assert.throws(() => evaluateContact(input), /review pending/);
  pairs.shift();
  assert.throws(() => evaluateContact(input), /review pending/);
});

test("adjudicated inputs cannot fall back to timing alone", () => {
  const input = fixture();
  input.kind = "ADJUDICATED";
  input.protocol.frozenRef = "synthetic-only";
  const [m] = input.matches;
  m.coverageReviewRef = m.predictionRunRef = m.segments[0].predictionRunRef = "synthetic-only";
  m.truth[0].decision = { source:"LICENSED_REFEREE_ADJUDICATION", annotatorId:"A", reviewerId:"B", recordRef:"fixture" };
  assert.throws(() => evaluateContact(input), /Missing participant review/);
});

test("V1 uses its seed frame for both matching and Track ID overlay", () => {
  const seed = { pts: 1200, i: 7, uid: ["A", 3], pair: ["S:T1","S:T2"], points: [[30,70],[55,75]] };
  const { prediction } = convertV1ContactProcess({ id: 2, seed, peak: { pts: 1300 }, window: [900,2000] },
    { partId: "P", segmentId: "S" }, "source.mp4");
  assert.equal(prediction.peak.sourcePts, 1200);
  assert.deepEqual(prediction.reviewEvidence.points, seed.points);
  assert.deepEqual(prediction.reviewEvidence.pair, seed.pair);
});

test("reviewed uncertainty admits one optimistic match and keeps the same truth denominator", () => {
  const input = fixture();
  const [m] = input.matches;
  m.truth = [truth("A",4000)];
  m.segments[0].invalidRanges = [[5000,5300]];
  m.predictions = [candidate("wrong-contest",3900), candidate("uncertain-a",4000),
    candidate("uncertain-b",4100), candidate("invalid",5100), candidate("boundary",6000), candidate("late",6001)];
  const { truthId } = collectContactReviewEdges(m, 2000, false)[0];
  m.participantReview = { recordRef: "fixture", pairs: [
    { truthId, predictionId: "wrong-contest", decision: "DIFFERENT" },
    ...["uncertain-a", "uncertain-b", "boundary"].map(predictionId => ({ truthId, predictionId, decision: "MATCH_UNCERTAIN" }))
  ] };
  const result = evaluateContact(input);
  assert.deepEqual([result.micro.tp,result.micro.fp,result.micro.fn], [0,5,1]);
  assert.deepEqual([result.optimisticMicro.tp,result.optimisticMicro.fp,result.optimisticMicro.fn], [1,4,0]);
  assert.deepEqual(result.uncertain, { edges: 3, truth: 1, predictions: 3 });
  assert.equal(result.micro.predictionOutcomes.INVALID_VIDEO, 1);
  m.participantReview.pairs.pop();
  assert.throws(() => evaluateContact(input), /review pending: A \/ boundary/);
});
