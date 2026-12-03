"""Run the pinned ByteTrack and original CONTACT methods on the frozen 01D frames."""
from collections import Counter, defaultdict
from fractions import Fraction
import argparse
import importlib
import json
import os

import yaml

pipeline = importlib.import_module("v34-01d")
base, q, OUT = pipeline.base, pipeline.quality, pipeline.OUT
contact = importlib.import_module("real-contact-match")
FIELDS = pipeline.BOX_FIELDS
METHODS = ("distance-baseline", "combined")
SETTINGS = base.ROOT / "config"


def interval_union(windows):
    edge = None
    total = 0
    for lo, hi in sorted(windows):
        if edge is None:
            edge = lo
        total += max(0, hi - max(edge, lo))
        edge = max(hi, edge)
    return total


def bounds(event, clip, window_config):
    tb = Fraction(event["sourceTimeBase"])
    start = round(Fraction(str(event["startTimeMs"] - window_config["before_ms"])) / (1000 * tb))
    end = round(Fraction(str(event["endTimeMs"] + window_config["after_ms"])) / (1000 * tb))
    return max(start, int(clip["start"]/tb)), min(end, int(clip["end"]/tb))


def evidence_hit(event, sample):
    pair = sample.get("pair")
    return bool(pair and any(e["pairTrackKeys"] == pair and any(
        span["startFrameIndex"] <= sample["frameIndex"] <= span["endFrameIndex"]
        for span in e["evidenceIntervals"]
    ) for e in event["pairEpisodes"]))


def summarize_case(case, sample, entries, tb):
    start, end = int(case["startPts"]), int(case["endPts"])
    anchor = int(case["firstContactPts"] or start)
    near = [e for e, lo, hi in entries if abs(e["peakSourcePts"]-anchor)*tb <= 2]
    complete = [e for e, lo, hi in entries if lo <= start and end <= hi]
    same = [(e, lo, hi) for e, lo, hi in entries if any(evidence_hit(e, s) for s in sample)]
    return dict(near=bool(near), complete=bool(complete),
                sampleVerified=any(s.get("pair") for s in sample),
                samePair=bool(same),
                samePairNear=any(abs(s["sourcePts"]-anchor)*tb <= 2 and evidence_hit(e,s)
                                 for e, lo, hi in same for s in sample),
                samePairComplete=any(lo <= start and end <= hi for _, lo, hi in same))


def detection_rows(frames, boxes_by_key, clip):
    for i, frame in enumerate(frames):
        r = boxes_by_key[pipeline.key(frame)]
        yield dict(frame, matchId=clip["matchId"], clipFrameIndex=i,
                   timeMs=float(r["sourcePts"]*Fraction(r["sourceTimeBase"])*1000),
                   detections=[dict(zip(FIELDS, b)) for b in r["boxes"]])


def evaluate_clip(clip, input_path, run_root, config, windows, tracker_config, refs, cases, historical):
    name = clip["purpose"]
    output = run_root / name
    output.mkdir()
    frames = clip["frames"]
    expected = [pipeline.key(f) for f in frames]
    prediction = q.records(input_path, set(expected))
    assert set(prediction) == set(expected), name
    tb = Fraction(frames[0]["sourceTimeBase"])
    rate = (len(frames)-1) / float((frames[-1]["sourcePts"]-frames[0]["sourcePts"])*tb)
    track_frames, samples = defaultdict(list), []
    det_bins = Counter()
    for pred in prediction.values():
        det_bins["zeroFrames"] += not pred["boxes"]
        for box in pred["boxes"]:
            score = box[4]
            assert box[5] == 0
            level = ("high" if score >= tracker_config["track_high_thresh"] else
                     "low" if score > tracker_config["track_low_thresh"] else "excluded")
            det_bins[level] += 1

    with (output/"tracks.jsonl").open("x", encoding="utf8") as track_file:
        observed = []

        def emit(frame):
            k = pipeline.key(frame)
            observed.append(k)
            print(json.dumps(frame),file=track_file)
            for t in frame["tracks"]:
                track_frames[t["trackKey"]].append(frame["frameIndex"])
            if k not in refs:
                return
            ref = refs[k]
            tracks = frame["tracks"]
            boxes = [tuple(t[x] for x in FIELDS) for t in tracks]
            det, tr = q.match(ref, prediction[k]["boxes"]), q.match(ref, boxes)
            matched_tracks = {label: dict(key=tracks[index]["trackKey"], iou=iou,
                                          detectionIndex=tracks[index]["detectionIndex"])
                              for label, (index,iou) in tr.items()}
            sample = dict(caseId=ref["caseId"], role=ref["role"], frameIndex=ref["frameIndex"],
                          sourcePts=ref["sourcePts"], known=[k for k in q.LABELS if ref[k]!="UNKNOWN"],
                          detection=det, tracks=matched_tracks)
            if len(tr) == 2:
                sample["pair"] = sorted(t["key"] for t in matched_tracks.values())
            if ref["caseId"] == "152F-check-03":
                sample["sensitivity"] = {str(t): [list(q.match(ref, data, threshold=t)) for data in
                                                    (prediction[k]["boxes"],boxes)] for t in (.45,.50,.55)}
            samples.append(sample)

        _, tracker = contact.script("real-bytetrack").associate(
            detection_rows(frames,prediction,clip), tracker_config, 1.0, frame_rate=rate, emit_frame=emit)
    assert observed == expected
    assert tracker["implementationSha256"] == historical["implementationSha256"]
    assert tracker["lowScoreCandidateObservations"] == det_bins["low"]
    lengths = [len(x) for x in track_frames.values()]
    spans = [x[-1]-x[0]+1 for x in track_frames.values()]
    runs = []
    for indices in track_frames.values():
        breaks = [i for i, (a,b) in enumerate(zip(indices,indices[1:]),1) if b>a+1]
        runs.extend(end-start for start,end in zip([0]+breaks, breaks+[len(indices)]))
    pairs = {tuple(s["pair"]) for s in samples if "pair" in s}
    by_sample = {(s["frameIndex"], tuple(s["pair"])): s for s in samples if "pair" in s}
    motion = Counter()
    pair_frames = defaultdict(list)

    def measure(row):
        close = row["closingSpeedHeightPerSecond"] is not None
        change = row["relativeVelocityChangeHeightPerSecond"] is not None
        motion["observations"] += 1
        motion["withHistory"] += row["motionSupport"] is not None
        motion["closing"] += close
        motion["change"] += change
        motion["bothMissing"] += not close and not change
        endpoints = tuple(row["pairTrackKeys"])
        if endpoints in pairs:
            pair_frames[endpoints].append((row["frameIndex"],close,change))
        sample = by_sample.get((row["frameIndex"],endpoints))
        if sample is not None:
            sample.update(closing=close, change=change, motionSupport=row["motionSupport"])

    candidates = defaultdict(list)

    def emit_candidate(method,event):
        lo, hi = bounds(event,clip,windows)
        candidates[method].append((event,lo,hi))

    scored = contact.analyze_frames(pipeline.rows(output/"tracks.jsonl"), config,
                                    emit=measure,emit_event=emit_candidate)
    assert scored["statistics"]["pairObservations"] == motion["observations"]
    evidence = []
    for case in cases:
        sample = [r for r in samples if r["caseId"]==case["caseId"]]
        evidence.append(dict(caseId=case["caseId"], visibility=case["visibility"],
                             methods={m:summarize_case(case,sample,candidates[m],tb) for m in METHODS}))
        for a,b in zip(sample,sample[1:]):
            continuity = {}
            for label in a["tracks"].keys() & b["tracks"].keys():
                x, y = a["tracks"][label]["key"], b["tracks"][label]["key"]
                if x == y:
                    n = sum(a["frameIndex"] <= i <= b["frameIndex"] for i in track_frames[x])
                    continuity[label] = dict(sameID=True, observed=n, span=b["frameIndex"]-a["frameIndex"]+1)
                else:
                    continuity[label] = dict(sameID=False, interveningIdentity="UNKNOWN")
            b["sincePrevious"] = continuity
            if "pair" in b and b["pair"] == a.get("pair"):
                shared = [t for t in pair_frames[tuple(b["pair"])] if a["frameIndex"] <= t[0] <= b["frameIndex"]]
                b["jointSincePrevious"] = dict(observations=len(shared), closing=sum(t[1] for t in shared),
                                               change=sum(t[2] for t in shared), span=b["frameIndex"]-a["frameIndex"]+1)
    costs = {}
    for method in METHODS:
        entries = candidates[method]
        with (output/f"{method}.jsonl").open("x",encoding="utf8") as out:
            for event,lo,hi in entries:
                print(json.dumps(dict(candidate=event,startPts=lo,endPts=hi)),file=out)
        costs[method] = dict(entries=len(entries), seconds=float(interval_union((a,b) for _,a,b in entries)*tb))
    return dict(clip=name, frames=len(frames), detBins=det_bins, tracker=tracker,
                observations=sum(lengths), trackLengths=sorted(lengths), trackSpans=sorted(spans),
                contiguousLengths=sorted(runs), motion=motion, costs=costs, cases=evidence, samples=samples)


def score(group):
    (base.OUT/"settings").mkdir(exist_ok=True)
    os.environ["YOLO_CONFIG_DIR"] = str(base.OUT/"settings")
    os.environ["YOLO_AUTOINSTALL"] = "false"
    clips = base.read(OUT/"clips.json")
    cfg = base.read(SETTINGS/"contact-candidates.json")
    win = base.read(SETTINGS/"contact-clips.json")
    track_cfg = yaml.safe_load((SETTINGS/"bytetrack-p2.yaml").read_text(encoding="utf8"))
    output = OUT/group/"association"
    output.mkdir()
    refs,_,_ = q.references(q.OUT/"owner-reference.json")
    ref_keys = {pipeline.key(r):r for r in refs}
    old = base.STORE/"mde-01a-2"
    cases = base.rows(base.STORE/"mde-01a/mde01a-32events-index.csv")
    subj = {r["caseId"]:r for r in base.rows(old/"mde01a2-chat-review.csv")}
    competitors = base.rows(old/"mde01a2-competitors-review.csv")
    assert len(cases)==len(subj)==32 and len(competitors)==19
    assert {c["caseId"] for c in cases} == subj.keys()
    chosen = set()
    reports = []
    for clip in clips:
        historic = pipeline.history(clip["short"])
        saved = base.read(historic.parent/"run-config.json")
        assert saved["tracker"]==track_cfg and saved["reviewWindows"]==win
        assert all(saved["contact"]["methods"][m]==cfg["methods"][m] for m in METHODS)
        assert all(saved["contact"][k]==cfg[k] for k in cfg if k!="methods")
        source = (OUT/group/f'{clip["short"]}.jsonl' if group=="D0" else
                  OUT/"D3-pilot"/"detections.jsonl" if group=="D3" and clip==clips[0] else
                  pipeline.detection_path(group))
        part = clip["frames"][0]["partId"]
        selected = [c for c in cases if c["partId"]==part and clip["start"] <=
                    int(c["firstContactPts"] or c["startPts"])*Fraction(c["timeBase"]) < clip["end"]]
        assert all(c["segmentId"]==clip["segmentId"] for c in selected)
        chosen.update(c["caseId"] for c in selected)
        result = evaluate_clip(clip,source,output,cfg,win,track_cfg,ref_keys,selected,
                               base.read(historic/"tracking-run.json"))
        base.write(output/clip["purpose"]/"summary.json",result)
        reports.append(result)
        print(group,clip["purpose"], result["observations"],result["costs"],flush=True)
    assert len(chosen)==32 and sum(len(r["cases"]) for r in reports)==32
    assert sum(len(r["samples"]) for r in reports)==18
    base.write(output/"complete.json", dict(frames=sum(r["frames"] for r in reports), trackerConfig=track_cfg,
               historicalCompetition=Counter(r["human_decision"] for r in competitors)))


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group",choices=pipeline.GROUPS)
    score(parser.parse_args().group)
