import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

function check(condition, message) {
  if (!condition) throw new Error(message);
}

const text = value => typeof value === "string" && value.trim().length > 0;
const ratio = (n, d) => d ? n / d : null;
const order = (a, b) => a.timeMs - b.timeMs || (a.id < b.id ? -1 : Number(a.id > b.id));
const inside = (ranges, t) => ranges.some(([start, end]) => start <= t && t < end);

// Each augmentation adds one match. Reverse edges can undo an earlier choice,
// including when two concurrent contests require crossing assignments.
function* eligiblePairs(truth, predictions, toleranceMs) {
  const limit = toleranceMs + 1e-7;
  let first = 0;
  for (const [i, t] of truth.entries()) {
    while (first < predictions.length && predictions[first].timeMs < t.timeMs - limit) first++;
    for (let j = first; j < predictions.length && predictions[j].timeMs <= t.timeMs + limit; j++) {
      yield [i, j];
    }
  }
}

function matchEvents(truth, predictions, edges) {
  const source = truth.length + predictions.length, sink = source + 1;
  const graph = Array.from({ length: sink + 1 }, () => []);
  function edge(from, to, cost) {
    const forward = { to, cost, open: true, reverse: graph[to].length };
    graph[to].push({ to: from, cost: -cost, open: false, reverse: graph[from].length });
    graph[from].push(forward);
    return forward;
  }
  const pairs = [];
  for (const i of truth.keys()) edge(source,i,0);
  for (const [i, j] of edges) {
    const t = truth[i], p = predictions[j];
    pairs.push([t,p,edge(i,truth.length+j,Math.abs(t.timeMs-p.timeMs))]);
  }
  for (let j = 0; j < predictions.length; j++) edge(truth.length+j,sink,0);
  for (;;) {
    const distance = Array(graph.length).fill(Infinity);
    const via = [], queue = [source], queued = new Set(queue);
    distance[source] = 0;
    for (let k = 0; k < queue.length; k++) {
      const u = queue[k];
      queued.delete(u);
      if (u === sink) continue;
      for (const e of graph[u]) {
        const next = distance[u]+e.cost;
        if (!e.open || e.to === source || next >= distance[e.to]-1e-8) continue;
        distance[e.to] = next;
        via[e.to] = [u,e];
        if (!queued.has(e.to)) { queue.push(e.to); queued.add(e.to); }
      }
    }
    if (!via[sink]) break;
    for (let v = sink; v !== source;) {
      const [u,e] = via[v];
      e.open = false;
      graph[v][e.reverse].open = true;
      v = u;
    }
  }
  return pairs.filter(([, ,e]) => !e.open);
}

function unique(rows, key, name) {
  const values = new Map();
  for (const row of rows) {
    const value = key(row);
    check(text(value) && !values.has(value), `Missing or duplicate ${name}: ${value}`);
    values.set(value, row);
  }
  return values;
}

function evaluateMatch(match, toleranceMs, formal, collect = false) {
  const { matchId } = match;
  check(["DEVELOPMENT", "VALIDATION", "TEST"].includes(match.split), `Invalid split for ${matchId}`);
  check(!formal || text(match.coverageReviewRef) && text(match.predictionRunRef),
    `Reviewed annotation coverage and completed prediction run are required for ${matchId}`);
  check(match.segments.length > 0, `Missing source PTS mapping for ${matchId}`);
  const segments = unique(match.segments, s => s.segmentId, "segmentId");
  const groups = new Map();
  for (const segment of segments.values()) {
    const { partId, timeBase, sourceStartPts, sourceEndPts, matchStartMs, continuityId } = segment;
    check(!formal || !segment.annotatedRanges.length || text(segment.predictionRunRef),
      `Annotated segment needs prediction run evidence: ${segment.segmentId}`);
    const base = typeof timeBase === "string" && /^(\d+)\/(\d+)$/.exec(timeBase);
    check(text(partId) && text(continuityId) && base && Number(base[1]) > 0 && Number(base[2]) > 0
      && Number.isSafeInteger(sourceStartPts) && Number.isSafeInteger(sourceEndPts)
      && sourceEndPts > sourceStartPts && Number.isFinite(matchStartMs), `Invalid source PTS mapping: ${segment.segmentId}`);
    const toMs = pts => matchStartMs + (pts - sourceStartPts) * 1000 * Number(base[1]) / Number(base[2]);
    function ranges(rows) {
      return rows.map(([start, end]) => {
        check(Number.isSafeInteger(start) && Number.isSafeInteger(end)
          && sourceStartPts <= start && start < end && end <= sourceEndPts, `Invalid source range: ${segment.segmentId}`);
        return [toMs(start), toMs(end)];
      });
    }
    const group = groups.get(continuityId) ?? { truth: [], candidates: [], ignored: [], spans: [], covered: [], invalid: [] };
    group.spans.push([matchStartMs, toMs(sourceEndPts)]);
    group.covered.push(...ranges(segment.annotatedRanges));
    group.invalid.push(...ranges(segment.invalidRanges ?? []));
    groups.set(continuityId, group);
    segments.set(segment.segmentId, { ...segment, toMs, group });
  }
  const spans = [...groups.values()].flatMap(group => group.spans).sort((a, b) => a[0] - b[0]);
  check(spans.every(([start], i) => !i || start >= spans[i - 1][1] - 1e-7), `Overlapping match mappings: ${matchId}`);
  for (const group of groups.values()) {
    group.spans.sort((a, b) => a[0] - b[0]);
    check(group.spans.every(([start], i) => !i || Math.abs(start - group.spans[i - 1][1]) < 1e-7),
      `Discontinuous mapping shares a continuityId in ${matchId}`);
    const merged = [];
    for (const [start, end] of group.covered.sort((a, b) => a[0] - b[0])) {
      const last = merged.at(-1);
      if (last && start <= last[1] + 1e-7) last[1] = Math.max(last[1], end);
      else merged.push([start, end]);
    }
    group.covered = merged;
  }

  function point(value, allowEnd = false) {
    const segment = segments.get(value?.segmentId);
    const pts = value?.sourcePts;
    check(segment && value.partId === segment.partId && Number.isSafeInteger(pts)
      && pts >= segment.sourceStartPts && (pts < segment.sourceEndPts || allowEnd && pts === segment.sourceEndPts),
    `Missing source PTS mapping or point outside mapped segment: ${matchId} ${JSON.stringify(value)}`);
    return { timeMs: segment.toMs(pts), group: segment.group, continuityId: segment.continuityId };
  }

  const clips = unique(match.clips ?? [], clip => clip.id, "clip ID");
  for (const clip of clips.values()) {
    const start = point(clip.start);
    const end = point(clip.end, true);
    const kind = clip.kind ?? "MP4";
    check(["MP4", "SOURCE"].includes(kind) && text(clip.mediaRef) && start.group === end.group && start.timeMs < end.timeMs,
      `Invalid delivered clip: ${clip.id}`);
    clips.set(clip.id, { ...clip, kind, startMs: start.timeMs, endMs: end.timeMs, continuityId: start.continuityId });
  }

  const truthDetails = [];
  const negativeContests = new Set(), hitNegativeContests = new Set();
  let predictionsOnNegativeContests = 0;
  for (const event of unique(match.truth, e => e.id, "truth ID").values()) {
    const { visibility, sceneType, decision } = event;
    check(["VISIBLE_CONTACT", "NO_VISIBLE_CONTACT", "INSUFFICIENT_VIEW", "OUT_OF_SCOPE"].includes(visibility),
      `Unknown truth visibility: ${event.id}`);
    check(text(sceneType) && (!formal || decision?.source === "LICENSED_REFEREE_ADJUDICATION"
      && text(decision.annotatorId) && text(decision.reviewerId)
      && decision.annotatorId !== decision.reviewerId && text(decision.recordRef)), `Missing independent adjudication: ${event.id}`);
    const start = point(event.start);
    const end = point(event.end, true);
    const { group } = start;
    check(group === end.group && start.timeMs < end.timeMs
      && group.covered.some(([a, b]) => a <= start.timeMs && end.timeMs <= b)
      && !group.invalid.some(([a, b]) => start.timeMs < b && end.timeMs > a),
    `Truth must be within one fully annotated, valid continuous interval: ${event.id}`);
    const detail = { ...event, startMs: start.timeMs, endMs: end.timeMs, outcome: visibility };
    truthDetails.push(detail);
    if (visibility === "VISIBLE_CONTACT") {
      const first = point(event.firstContact);
      check(sceneType === "CONTEST" && first.group === group && start.timeMs <= first.timeMs && first.timeMs < end.timeMs,
        `Positive truth requires visible contact within a contest: ${event.id}`);
      group.truth.push({ id: event.id, timeMs: first.timeMs, detail });
      detail.firstContactMs = first.timeMs;
      detail.outcome = "FN";
    } else {
      check(event.firstContact == null, `Unexpected first contact: ${event.id}`);
      if (visibility !== "NO_VISIBLE_CONTACT") group.ignored.push(detail);
      else if (sceneType === "CONTEST") {
        (group.negatives ??= []).push(detail);
        negativeContests.add(event.id);
      }
    }
  }

  const predictionDetails = [];
  for (const prediction of unique(match.predictions, e => e.id, "candidate ID").values()) {
    check(prediction.eventType === "CONTACT", `Expected CONTACT candidate: ${prediction.id}`);
    const peak = point(prediction.peak);
    const { timeMs, group, continuityId } = peak;
    if (prediction.playableClipId != null) {
      const clip = clips.get(prediction.playableClipId);
      check(clip?.continuityId === continuityId && clip.startMs <= timeMs && timeMs < clip.endMs,
        `Delivered clip does not cover candidate peak: ${prediction.id}`);
    }
    const detail = { ...prediction, peakMs: timeMs, continuityId };
    predictionDetails.push(detail);
    if (inside(group.invalid, timeMs)) detail.outcome = "INVALID_VIDEO";
    else if (!inside(group.covered, timeMs)) detail.outcome = "UNANNOTATED";
    else group.candidates.push({ id: prediction.id, timeMs, detail });
  }
  for (const group of groups.values()) {
    group.truth.sort(order);
    group.candidates.sort(order);
    group.edges = [...eligiblePairs(group.truth, group.candidates, toleranceMs)];
  }
  if (collect) {
    return [...groups.values()].flatMap(group => group.edges.map(([i, j]) => ({
      truthId: group.truth[i].id, predictionId: group.candidates[j].id,
      errorMs: Math.abs(group.truth[i].timeMs - group.candidates[j].timeMs)
    })));
  }
  const record = match.participantReview;
  check(!formal || record, `Missing participant review: ${matchId}`);
  let review = null;
  if (record) {
    check(text(record.recordRef) && Array.isArray(record.pairs), "Participant review needs a recordRef and pairs");
    review = new Map();
    const positiveIds = new Set(truthDetails.filter(t => t.visibility === "VISIBLE_CONTACT").map(t => t.id));
    const predictionIds = new Set(predictionDetails.map(p => p.id));
    for (const { truthId, predictionId, decision } of record.pairs) {
      check(positiveIds.has(truthId) && predictionIds.has(predictionId)
        && ["SAME_PAIR_AND_CONTEST","DIFFERENT","MATCH_UNCERTAIN","UNRESOLVED"].includes(decision), "Invalid participant decision");
      if (!review.has(truthId)) review.set(truthId,new Map());
      check(!review.get(truthId).has(predictionId), "Duplicate participant decision");
      review.get(truthId).set(predictionId,decision);
    }
  }
  const uncertainTruth = new Set(), uncertainPredictions = new Set();
  let uncertainEdges = 0, optimisticTp = 0, optimisticFp = 0;
  for (const group of groups.values()) {
    const confirmed = [], uncertain = [];
    for (const [i, j] of group.edges) {
      const truth = group.truth[i], candidate = group.candidates[j];
      const decision = review ? review.get(truth.id)?.get(candidate.id) : "SAME_PAIR_AND_CONTEST";
      check(decision && decision !== "UNRESOLVED", `Participant review pending: ${truth.id} / ${candidate.id}`);
      if (decision === "SAME_PAIR_AND_CONTEST") confirmed.push([i, j]);
      if (decision === "MATCH_UNCERTAIN") {
        uncertain.push([i, j]);
        uncertainTruth.add(truth.id);
        uncertainPredictions.add(candidate.id);
      }
    }
    uncertainEdges += uncertain.length;
    const primary = matchEvents(group.truth, group.candidates, confirmed);
    const optimistic = uncertain.length
      ? matchEvents(group.truth, group.candidates, [...confirmed, ...uncertain]) : primary;
    optimisticTp += optimistic.length;
    const ignoredAt = timeMs => group.ignored.find(event => event.startMs <= timeMs && timeMs < event.endMs)?.visibility;
    const optimisticMatched = new Set(optimistic.map(([, candidate]) => candidate.id));
    optimisticFp += group.candidates.filter(p => !optimisticMatched.has(p.id) && !ignoredAt(p.timeMs)).length;
    for (const [truth, candidate] of primary) {
      const errorMs = Math.abs(truth.timeMs - candidate.timeMs);
      Object.assign(truth.detail, { outcome: "TP", candidateId: candidate.id, errorMs });
      Object.assign(candidate.detail, { outcome: "TP", truthId: truth.id, errorMs });
    }
    for (const { detail, timeMs } of group.candidates) {
      detail.outcome ??= ignoredAt(timeMs) ?? "FP";
      if (detail.outcome === "FP") {
        const negatives = (group.negatives ?? []).filter(event => event.startMs <= timeMs && timeMs < event.endMs);
        if (negatives.length) predictionsOnNegativeContests++;
        negatives.forEach(event => hitNegativeContests.add(event.id));
      }
    }
  }
  const positives = truthDetails.filter(t => t.visibility === "VISIBLE_CONTACT").length;
  return { matchId, split: match.split, participantReviewRef: record?.recordRef ?? null, metrics: metrics(truthDetails, predictionDetails),
    uncertain: { edges: uncertainEdges, truth: uncertainTruth.size, predictions: uncertainPredictions.size },
    difficultNegatives: { contests: negativeContests.size, contestsWithFp: hitNegativeContests.size,
      fpPeaks: predictionsOnNegativeContests },
    optimistic: rates(optimisticTp, optimisticFp, positives - optimisticTp),
    truth: truthDetails, predictions: predictionDetails, clips: [...clips.values()],
    reviewMedia: match.clips === undefined ? null : reviewMedia(groups, clips, truthDetails, predictionDetails) };
}

function union(ranges) {
  const merged = [];
  for (const [start, end] of [...ranges].sort((a,b) => a[0] - b[0])) {
    const prev = merged.at(-1);
    if (prev && start <= prev[1]) prev[1] = Math.max(prev[1], end);
    else merged.push([start, end]);
  }
  return merged;
}

function reviewMedia(groups, clips, truth, predictions) {
  const totals = {
    eligibleMs: 0, mp4Ms: 0, sourceMs: 0, unionMs: 0, completeMp4: 0, completeSource: 0,
    matched: 0, positive: 0, matchedWithoutWindow: 0
  };
  const delivered = [...clips.values()];
  for (const [id, group] of groups) {
    const eligible = group.invalid.reduce((runs, [lo, hi]) => runs.flatMap(([a,b]) => {
      if (lo >= b || hi <= a) return [[a,b]];
      return [[a,lo],[hi,b]].filter(([s,e]) => s < e);
    }), group.covered);
    const duration = runs => runs.reduce((sum,[a,b]) => sum + b - a, 0);
    const windows = delivered.filter(clip => clip.continuityId === id);
    const within = items => union(items.flatMap(({ startMs, endMs }) =>
      eligible.map(([a,b]) => [Math.max(a,startMs), Math.min(b,endMs)]).filter(([a,b]) => a < b)));
    totals.eligibleMs += duration(eligible);
    totals.mp4Ms += duration(within(windows.filter(c => c.kind === "MP4")));
    totals.sourceMs += duration(within(windows.filter(c => c.kind === "SOURCE")));
    totals.unionMs += duration(within(windows));
  }
  const byId = new Map(predictions.map(p => [p.id, p]));
  for (const t of truth) {
    if (t.visibility !== "VISIBLE_CONTACT") continue;
    totals.positive++;
    if (t.outcome !== "TP") continue;
    totals.matched++;
    const clip = clips.get(byId.get(t.candidateId).playableClipId);
    if (!clip) totals.matchedWithoutWindow++;
    else if (clip.startMs <= t.startMs && t.endMs <= clip.endMs) {
      totals[clip.kind === "MP4" ? "completeMp4" : "completeSource"]++;
    }
  }
  return mediaRatios(totals);
}

function mediaRatios(t) {
  const complete = t.completeMp4 + t.completeSource;
  return { ...t, complete, completeOfMatched: ratio(complete,t.matched), completeOfPositive: ratio(complete,t.positive),
    mp4Share: ratio(t.mp4Ms,t.eligibleMs), sourceShare: ratio(t.sourceMs,t.eligibleMs), watchShare: ratio(t.unionMs,t.eligibleMs) };
}

function rates(tp, fp, fn) {
  return { tp, fp, fn, precision: ratio(tp, tp + fp), recall: ratio(tp, tp + fn), f1: ratio(2 * tp, 2 * tp + fp + fn) };
}

function metrics(truth, predictions) {
  const outcomes = Object.create(null);
  for (const { outcome } of predictions) outcomes[outcome] = (outcomes[outcome] ?? 0) + 1;
  return { ...rates(outcomes.TP ?? 0, outcomes.FP ?? 0, truth.filter(e => e.outcome === "FN").length), predictionOutcomes: outcomes };
}

export function evaluateContact(input) {
  check(input.schema === "framecall.contact-evaluation.v1", "Expected framecall.contact-evaluation.v1");
  check(["SYNTHETIC", "ADJUDICATED"].includes(input.kind), "Declare SYNTHETIC or ADJUDICATED input");
  const formal = input.kind === "ADJUDICATED";
  const toleranceMs = input.protocol?.toleranceMs ?? 2000;
  check(Number.isFinite(toleranceMs) && toleranceMs >= 0, "Invalid toleranceMs");
  check(!formal || text(input.protocol?.frozenRef) && Number.isFinite(input.protocol.toleranceMs),
    "Adjudicated evaluation requires a frozen protocol reference and explicit toleranceMs");
  const matches = [...unique(input.matches, m => m.matchId, "matchId").values()]
    .map(match => evaluateMatch(match, toleranceMs, formal));
  check(matches.length > 0, "No matches supplied");
  check(!formal || new Set(matches.map(m => m.split)).size === 1, "Evaluate one split per adjudicated report");
  const mediaKeys = ["eligibleMs","mp4Ms","sourceMs","unionMs","completeMp4","completeSource","matched","positive","matchedWithoutWindow"];
  const media = matches.every(m => m.reviewMedia !== null) ? mediaRatios(Object.fromEntries(
    mediaKeys.map(key => [key, matches.reduce((sum,m) => sum + m.reviewMedia[key],0)]))) : null;
  return { kind: input.kind, protocol: { ...input.protocol, toleranceMs },
    micro: metrics(matches.flatMap(m => m.truth), matches.flatMap(m => m.predictions)),
    optimisticMicro: rates(...["tp", "fp", "fn"].map(key => matches.reduce((sum, m) => sum + m.optimistic[key], 0))),
    uncertain: Object.fromEntries(["edges", "truth", "predictions"].map(key =>
      [key, matches.reduce((sum, m) => sum + m.uncertain[key], 0)])),
    difficultNegatives: Object.fromEntries(["contests", "contestsWithFp", "fpPeaks"].map(key =>
      [key, matches.reduce((sum, m) => sum + m.difficultNegatives[key], 0)])),
    matches, reviewMedia: media };
}

// Preparation validates source and coverage with the same rules used for scoring.
export function collectContactReviewEdges(match, toleranceMs, formal) {
  check(Number.isFinite(toleranceMs) && toleranceMs >= 0, "Invalid toleranceMs");
  return evaluateMatch(match, toleranceMs, formal, true);
}

// Convert a P3 candidates.json method on original, identified footage.
// Upload-local scopes require an explicit external mapping before conversion.
export function convertContactCandidates(events, segment) {
  return events.map(event => {
    check(event.matchId === segment.matchId && event.partId === segment.partId
      && event.sourceTimeBase === segment.timeBase && event.segmentId === segment.sourceSegmentId
      && Number.isSafeInteger(event.peakSourcePts) && text(segment.segmentId),
    `Candidate source does not match original segment: ${event.eventId}`);
    return { id: event.eventId, eventType: "CONTACT",
      peak: { partId: event.partId, segmentId: segment.segmentId, sourcePts: event.peakSourcePts },
      playableClipId: null };
  });
}

// V1 process IDs are local to a run segment. Keep that namespace and the seed frame.
export function convertV1ContactProcess(process, segment, mediaRef) {
  const [lo, hi] = process.window;
  const { seed } = process;
  check(process.id != null && seed.pair?.length === 2 && Number.isSafeInteger(seed.pts)
    && Number.isSafeInteger(lo) && Number.isSafeInteger(hi) && lo <= seed.pts && seed.pts < hi,
    "V1 requires its original process, seed trigger and window");
  const point = sourcePts => ({ partId: segment.partId, segmentId: segment.segmentId, sourcePts });
  const id = `${segment.segmentId}:V1:${process.id}`, peak = point(seed.pts);
  return {
    prediction: { id, eventType: "CONTACT", peak, playableClipId: id,
      reviewEvidence: { seedPeak: peak, triggerRef: seed.uid, pair: seed.pair, points: seed.points,
        frameIndex: seed.i, support: seed } },
    window: { id, kind: "SOURCE", mediaRef, start: point(lo), end: point(hi) }
  };
}

if (process.argv[1] && fileURLToPath(import.meta.url) === resolve(process.argv[1])) {
  try {
    check(process.argv.length === 3, "Usage: node scripts/evaluate-contact.mjs input.json");
    const input = JSON.parse((await readFile(process.argv[2], "utf8")).replace(/^\uFEFF/, ""));
    console.log(JSON.stringify(evaluateContact(input), null, 2));
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
