"""Audit the fixed D2 episodes and reproduce the conservative fallback."""
import argparse
import csv
import hashlib
import importlib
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
    run(parser.parse_args().out)
