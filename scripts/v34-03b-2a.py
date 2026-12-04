"""Audit the fixed D2 episodes and reproduce the conservative fallback."""
import argparse
import csv
import hashlib
import importlib
import json
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
from statistics import mean, median

s = importlib.import_module("v34-01d-score")
history = importlib.import_module("v34-02b-1")
root = s.base.STORE


def scope_for(pts, regions):
    return next((r for r in regions if r["status"] == "OWNER_CONFIRMED"
                 and r["startPts"] <= pts < r["endPts"]), None)


def h_min(points):
    a, b = points
    return min(a[2], b[2])


def fallback(config):
    assert not config["confirmedRegions"], "Confirmed regions require evaluating G1/G3"
    assert config["scale"]["status"] == "SCALE_UNCALIBRATED"
    assert config["scale"]["minimum"] is None, "A scale rule requires evaluating G2/G3"
    return {"G1": "WAITING_OWNER", "G2": "SCALE_UNCALIBRATED",
            "G3_strict": "NOT_RUN", "G3_conservative": "UNKNOWN"}


def check_owner_queue(name, audit):
    read = s.base.read
    data = read(audit / f"{name}.json")
    lo, hi = data["pts"]
    folder = s.OUT / "D2/association" / name
    cache = read(root / "v34-03b" / f"{name}.json")
    originals = {e["candidate"]["eventId"]: e for e in cache["entries"]}
    tb = Fraction(cache["meta"]["timeBase"])
    samples = read(folder / "summary.json")["samples"]
    kinds = {"time": {"NEAR_PLAY", "OTHER_PLAY", "BOUNDARY_OR_MIXED", "UNKNOWN"},
             "near": {"NEAR_PLAY"}, "priority": {"NEAR_PLAY", "BOUNDARY_OR_MIXED", "UNKNOWN"}}
    cases = s.base.rows(root / "mde-01a/mde01a-32events-index.csv")
    events = []
    for i, case in enumerate(cases, 1):
        if case["caseId"].rsplit("-", 1)[0] != name or case["visibility"] != "VISIBLE_CONTACT":
            continue
        a, z, anchor = (int(case[k]) for k in ("startPts", "endPts", "firstContactPts"))
        if not lo <= anchor < hi:
            continue
        relevant = [p for p in samples if p["caseId"] == case["caseId"] and lo <= p["sourcePts"] < hi]
        stats = {}
        for queue, categories in kinds.items():
            selected = [e for e in data["entries"] if e["kind"] in categories]
            windows = [history.Window(e["startPts"], e["endPts"], (originals[e["id"]],)) for e in selected]
            stats[queue] = history.event_coverage(windows, case, relevant, tb)
            stats[queue]["anchorSupport"] = sum(any(pts == anchor for ep in originals[e["id"]]["episodes"]
                                                    for pts, _, _ in ep["samples"]) for e in selected)
        events.append(dict(event=i, fullEventInScope=lo <= a <= z < hi, stats=stats,
                           exactPairReference=any("pair" in p for p in relevant)))

    cfg = read(s.SETTINGS / "contact-candidates.json")
    obs = history.Observations(s.pipeline.rows(folder / "tracks.jsonl"), cfg)
    indices = {f["sourcePts"]: i for i, f in obs.frames.items()}
    checked = []
    for e in data["edges"]:
        if e["shared"] != 2:
            continue
        first, last = sorted([e["p"], e["q"]], key=lambda ep: ep["first"])
        a, z = indices[first["last"]], indices[last["first"]]
        prev, fail = obs.frames[a], None
        for i in range(a + 1, z + 1):
            item = obs.supported_pair(i, first["pair"], prev)
            if item is None or item[1] > cfg["scoring"]["near_distance"]:
                fail = obs.frames[i]["sourcePts"]
                break
            prev = item[0]
        checked.append(dict(edge=e, continuousClose=a < z and fail is None, firstBreakPts=fail))
    return dict(clip=name, events=events, samePairBridge=checked)


def check_full_owner_queue(audit):
    read = s.base.read
    kept = read(audit / "full-kept.json")
    cases = s.base.rows(root / "mde-01a/mde01a-32events-index.csv")
    baseline = {r["event"]: r["stats"]["W0"]
                for r in read(root / "v34-02b-1/summary.json")["caseReports"]}
    results = []
    for name, ids in kept.items():
        chosen = set(ids)
        folder = s.OUT / "D2/association" / name
        source = read(folder / "summary.json")
        rows = list(s.pipeline.rows(folder / "combined.jsonl"))
        tb = Fraction(rows[0]["candidate"]["sourceTimeBase"])
        windows = [history.Window(e["startPts"], e["endPts"], (e,)) for e in rows
                   if e["candidate"]["eventId"] in chosen]
        assert len(windows) == len(chosen)
        for i, case in enumerate(cases, 1):
            if case["caseId"].rsplit("-", 1)[0] != name:
                continue
            samples = [p for p in source["samples"] if p["caseId"] == case["caseId"]]
            metrics = history.event_coverage(windows, case, samples, tb)
            results.append(dict(event=i, visibility=case["visibility"], original=baseline[i], priority=metrics))
    assert len(results) == len(cases) == 32
    return sorted(results, key=lambda row: row["event"])


def run(out):
    read = s.base.read
    out.mkdir(exist_ok=True)
    frozen = s.base.ROOT / "config/contact-near-visibility.03b-2a.dev.json"
    config = read(frozen)
    status = fallback(config)
    clips = read(s.OUT / "clips.json")
    cases = s.base.rows(root / "mde-01a/mde01a-32events-index.csv")
    prior = read(root / "v34-02b-1/summary.json")
    case_index = {c["caseId"]: (i, c) for i, c in enumerate(cases, 1)}
    archive = {r["event"]: r["stats"]["W0"] for r in prior["caseReports"]}
    event_rows, segments, lengths = [], [], []
    for clip in clips:
        name = clip["purpose"]
        folder = s.OUT / "D2/association" / name
        payload = read(root / "v34-03b" / f"{name}.json")
        entries = payload["entries"]
        originals = list(s.pipeline.rows(folder / "combined.jsonl"))
        assert payload["frames"] == [[f["sourcePts"], f["frameIndex"]] for f in clip["frames"]]
        pts_by_index = {i: pts for pts, i in payload["frames"]}
        tb = Fraction(payload["meta"]["timeBase"])
        windows, supports, rows, scale = [], [], [], []
        pairs_per_frame = defaultdict(set)
        motion = Counter()
        for entry, original in zip(entries, originals, strict=True):
            assert {k: v for k, v in entry.items() if k != "episodes"} == original
            e = entry["candidate"]
            windows.append(history.Window(entry["startPts"], entry["endPts"], (original,)))
            for i, (ep, cache) in enumerate(zip(e["pairEpisodes"], entry["episodes"], strict=True)):
                spans = ep["evidenceIntervals"]
                observed = cache["samples"]
                assert [(pts_by_index[f], f) for r in spans for f in
                        range(r["startFrameIndex"], r["endFrameIndex"] + 1)] == [
                            (pts, f) for pts, f, _ in observed]
                assert len(observed) == ep["supportFrames"]
                for pts, f, points in observed:
                    assert len(points) == 2 and scope_for(pts, config["confirmedRegions"]) is None
                    scale.append(h_min(points))
                    pairs_per_frame[f].add(tuple(ep["pairTrackKeys"]))
                supports.extend((pts_by_index[r["startFrameIndex"]], pts_by_index[r["endFrameIndex"]]) for r in spans)
                peak = cache["peak"]
                pts, frame, points = next(row for row in observed if row[0] == peak["sourcePts"])
                measurement = dict(sourcePts=pts, frameIndex=frame, feet=[p[:2] for p in points],
                                   heightsPx=[p[2] * payload["meta"]["height"] for p in points],
                                   heightFractions=[p[2] for p in points], minHeightFraction=h_min(points),
                                   qualityFlags=peak["qualityFlags"])
                motion.update(k for k in ("closingSpeedHeightPerSecond", "relativeVelocityChangeHeightPerSecond")
                              if peak[k] is not None)
                rows.append(dict(eventId=e["eventId"], episode=i + 1, supportFrames=len(observed),
                                 pair=ep["pairTrackKeys"], status=status, peakMeasurement=measurement,
                                 reason="No confirmed region or calibrated scale"))
        lengths.extend(float((w.end - w.start) * tb) for w in windows)
        segments.append(dict(clip=name, frames=len(pts_by_index), entries=len(windows), episodes=len(rows),
                             support=float(s.interval_union(supports) * tb),
                             watch=float(s.interval_union((w.start, w.end) for w in windows) * tb),
                             minHeightMedian=median(scale), supportRows=len(scale), motion=motion,
                             simultaneousFrames=sum(len(pairs) > 1 for pairs in pairs_per_frame.values()),
                             disjointPairFrames=sum(any(set(a).isdisjoint(b) for a in pairs for b in pairs)
                                                    for pairs in pairs_per_frame.values())))
        result = read(folder / "summary.json")
        for old in result["cases"]:
            number, case = case_index[old["caseId"]]
            samples = [r for r in result["samples"] if r["caseId"] == old["caseId"]]
            metrics = history.event_coverage(windows, case, samples, tb)
            assert metrics == archive[number]
            event_rows.append(dict(event=number, visibility=case["visibility"], visualRegion="UNKNOWN",
                                   detectionPairFrames=sum(len(r["detection"]) == 2 for r in samples) if samples else None,
                                   pairReferenceFrames=sum("pair" in r for r in samples) if samples else None,
                                   G0=metrics, G1=status["G1"], G2=status["G2"],
                                   G3_strict=status["G3_strict"], G3_conservative=metrics,
                                   retainedAs="UNKNOWN_FALLBACK"))
        s.base.write(out / f"episode-audit-{name}.json", rows)

    totals = {k: sum(r[k] for r in segments) for k in ("frames", "entries", "episodes", "watch", "support")}
    assert (totals["frames"], totals["entries"], totals["episodes"], len(event_rows)) == (20729, 1390, 2608, 32)
    assert abs(totals["watch"] - 808.8333333333334) < 1e-8
    packed = sorted(event_rows, key=lambda row: row["event"])
    summary = dict(inputSha256=hashlib.sha256(frozen.read_bytes().replace(b"\r\n", b"\n")).hexdigest(), totals=totals,
                   meanLength=mean(lengths), maxLength=max(lengths), status=status, confirmedSeconds=0,
                   segments=segments, events=packed, ownerSameContest=[r["event"] for r in prior["ownerCases"]])
    s.base.write(out / "results.json", summary)
    columns = ("near", "complete", "samePair", "samePairComplete")
    with (out / "event-comparison.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["event", "initial_visibility", "visual_region", "detection_pair_frames",
                         "pair_reference_frames", *("G0_" + k for k in columns),
                         "G1", "G2", "G3_strict", *("G3_conservative_" + k for k in columns), "reason"])
        for r in packed:
            writer.writerow([r["event"], r["visibility"], r["visualRegion"], r["detectionPairFrames"],
                             r["pairReferenceFrames"], *(int(r["G0"][k]) for k in columns), r["G1"], r["G2"],
                             r["G3_strict"], *(int(r["G3_conservative"][k]) for k in columns), r["retainedAs"]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=root / "v34-03b-2a")
    parser.add_argument("--owner-clip", choices=("74AA-check", "0587-design", "152F-design", "all"))
    args = parser.parse_args()
    audit = args.out / "owner-roi-followup"
    if args.owner_clip:
        result = check_full_owner_queue(audit) if args.owner_clip == "all" else check_owner_queue(args.owner_clip, audit)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        run(args.out)
