"""Descriptive 02A candidate audit using the unmodified CONTACT analyzer."""
from collections import Counter, defaultdict
from fractions import Fraction
import argparse
import hashlib
import math
import importlib
import json

s = importlib.import_module("v34-01d-score")
p, base = s.pipeline, s.base
ROOT = p.OUT
OUT = base.STORE / "v34-02a"
A = "combined"
GEO, WEAK = 1, 2
CLOSE, CHANGE = "closingSpeedHeightPerSecond", "relativeVelocityChangeHeightPerSecond"


def media_masks(windows):
    edges = defaultdict(Counter)
    for lo, hi, mask in windows:
        edges[lo][mask] += 1
        edges[hi][mask] -= 1
    tally, active = Counter(), Counter()
    prev = None
    for point, transitions in sorted(edges.items()):
        if prev is not None and any(v>0 for v in active.values()):
            mask = 0
            for kind, count in active.items():
                if count>0:
                    mask |= kind
            tally[mask] += point-prev
        active.update(transitions)
        prev = point
    return tally


def features(row, boxes):
    a,b = (boxes[k] for k in row["pairTrackKeys"])
    close, change = row[CLOSE], row[CHANGE]
    flags = row["qualityFlags"]
    duplicate = "POSSIBLE_DUPLICATE_PERSON_TRACKS" in flags
    scale = "PERSPECTIVE_SCALE_MISMATCH" in flags
    disjoint = (min(a["x2"],b["x2"]) <= max(a["x1"],b["x1"]) or
                min(a["y2"],b["y2"]) <= max(a["y1"],b["y1"]))
    depth = abs(a["y2"]-b["y2"]) > row["pairScalePx"]
    near = row["normalizedDistance"] <= .8
    missing = close is None and change is None
    weak = (close is not None and change is not None and abs(close)<=.15 and change<=.20)
    mask = (GEO if scale or duplicate else 0) | (WEAK if near and (missing or weak) else 0)
    return mask, dict(duplicate=duplicate, scale=scale, disjoint=disjoint, depthProxy=depth,
                      bothMissing=missing, nearBothMissing=near and missing, weakMeasured=near and weak,
                      closingZero=close==0, changeZero=change==0, near=near)


def diagnose():
    OUT.mkdir(exist_ok=True)
    cfg = base.read(s.SETTINGS/"contact-candidates.json")
    windows = base.read(s.SETTINGS/"contact-clips.json")
    reports,samples = [],[]
    refs = base.read(p.quality.OUT/"owner-reference.json")
    ref_cases = {r["caseId"] for r in refs}
    cases = [r for r in base.rows(base.STORE/"mde-01a/mde01a-32events-index.csv") if r["caseId"] in ref_cases]
    for clip in base.read(ROOT/"clips.json"):
        name = clip["purpose"]
        folder = ROOT/"D2/association"/name
        tb = Fraction(clip["frames"][0]["sourceTimeBase"])
        keep = [(int(r["fromPts"]),int(r["throughPts"])) for r in cases
                if r["partId"]==clip["frames"][0]["partId"]]
        measures,obs,picked,support = Counter(),Counter(),Counter(),{}
        observed_all,observed_selected = Counter(),Counter()
        expected = {m:list(p.rows(folder/f"{m}.jsonl")) for m in ("distance-baseline",A)}
        matched,entries,track_boxes = Counter(),[],{}
        with (OUT/f"C-rows-{name}.jsonl").open("x",encoding="utf8") as evidence:
            def tracks():
                nonlocal track_boxes
                for frame in p.rows(folder/"tracks.jsonl"):
                    track_boxes = {t["trackKey"]:t for t in frame["tracks"]}
                    yield frame

            def measure(row):
                mask, props = features(row,track_boxes)
                obs[mask]+=1
                observed_all.update(k for k,v in props.items() if v)
                if A in row["selectedBy"]:
                    picked[mask]+=1
                    observed_selected.update(k for k,v in props.items() if v)
                    support[row["evidenceId"]] = (mask,props["duplicate"])
                if any(a<=row["sourcePts"]<=b for a,b in keep):
                    print(json.dumps(row),file=evidence)

            def candidate(method,event):
                lo,hi=s.bounds(event,clip,windows)
                saved=expected[method][matched[method]]
                assert saved==dict(candidate=event,startPts=lo,endPts=hi),(name,method,matched[method])
                matched[method]+=1
                if method==A:
                    entries.append((event,lo,hi))

            s.contact.analyze_frames(tracks(),cfg,emit=measure,emit_event=candidate)
        assert all(matched[m]==len(expected[m]) for m in expected)
        obs_episodes,obs_entries = Counter(),Counter()
        core,expanded,keep_duplicate,keep_quality = [],[],[],[]
        total_core_ticks,pure_distance_geo = 0,0
        for e,lo,hi in entries:
            mask=0
            pure_duplicate=pure_quality=True
            prefix=e["peakEvidence"]["evidenceId"].rsplit(":",2)[0]
            for ep in e["pairEpisodes"]:
                digest=hashlib.sha256("|".join(ep["pairTrackKeys"]).encode()).hexdigest()[:12]
                votes=[support[f"{prefix}:F{f}:{digest}"] for r in ep["evidenceIntervals"]
                       for f in range(r["startFrameIndex"],r["endFrameIndex"]+1)]
                assert len(votes)==ep["supportFrames"]
                ep_mask=0
                for flag in (GEO,WEAK):
                    if 2*sum(bool(v&flag) for v,_ in votes)>=len(votes):
                        ep_mask |= flag
                obs_episodes[ep_mask]+=1
                mask |= ep_mask
                measures["longSupportedNearEpisodes"] += any(
                    r["endTimeMs"]-r["startTimeMs"]>=600 for r in ep["evidenceIntervals"])
                pure_duplicate &= all(dup for _,dup in votes)
                pure_quality &= all(v&GEO for v,_ in votes)
                for r in ep["evidenceIntervals"]:
                    a=round(Fraction(str(r["startTimeMs"]))/(1000*tb))
                    b=round(Fraction(str(r["endTimeMs"]))/(1000*tb))
                    total_core_ticks+=b-a
                    core.append((a,b))
            peak=e["peakEvidence"]
            pure_distance_geo+=bool(support[peak["evidenceId"]][0]&GEO) and all(
                       peak[k] is None for k in (CLOSE,CHANGE))
            obs_entries[mask]+=1
            expanded.append((lo,hi,mask))
            if not pure_duplicate:
                keep_duplicate.append((lo,hi))
            if not pure_quality:
                keep_quality.append((lo,hi))
        media=media_masks(expanded)
        union=lambda ab:float(s.interval_union(ab)*tb)
        watch=float(sum(media.values())*tb)
        assert abs(watch-base.read(folder/"summary.json")["costs"][A]["seconds"])<1e-8
        measures.update(pureDistanceQualityPeaks=pure_distance_geo)
        reports.append(dict(clip=name,obs=obs,selected=picked,episodes=obs_episodes,entries=obs_entries,
                            flags=observed_all,selectedFlags=observed_selected,details=measures,
                            media={k:float(v*tb) for k,v in media.items()},
                            supportSum=float(total_core_ticks*tb),supportUnion=union(core),
                            expandedSum=float(sum(b-a for a,b,_ in expanded)*tb),watch=watch,
                            duplicateRemove=dict(entries=len(entries)-len(keep_duplicate),remaining=union(keep_duplicate)),
                            qualityRemove=dict(entries=len(entries)-len(keep_quality),remaining=union(keep_quality))))
        by_time=sorted(entries,key=lambda x:x[0]["peakSourcePts"])
        central=by_time[len(by_time)//2][0]
        upper=min(entries,key=lambda x:min(y[1] for y in x[0]["peakEvidence"]["points"]))[0]
        for label,event in (("median-time",central),("upper-foot",upper)):
            peak=event["peakEvidence"]
            frame=next(f for f in clip["frames"] if f["sourcePts"]==peak["sourcePts"])
            samples.append(dict(clip=name,label=label,frame=frame,points=peak["points"]))
        print(name,len(entries),watch,flush=True)
    assert sum(sum(r["entries"].values()) for r in reports)==1390
    assert abs(sum(r["watch"] for r in reports)-808.8333333333334)<1e-8
    base.write(OUT/"B-summary.json",reports)
    base.write(OUT/"B-field-samples.json",samples)


def merge_ranges(ranges):
    merged=[]
    for lo,hi in sorted(ranges):
        if merged and lo<=merged[-1][1]:
            merged[-1]=(merged[-1][0],max(merged[-1][1],hi))
        else:
            merged.append((lo,hi))
    return merged


def auxiliary():
    """Diagnostic zero-padding counterfactual and low net relative motion in retained case windows."""
    cases=base.rows(base.STORE/"mde-01a/mde01a-32events-index.csv")
    coverage=Counter()
    motion=Counter()
    for clip in base.read(ROOT/"clips.json"):
        name=clip["purpose"]
        tb=Fraction(clip["frames"][0]["sourceTimeBase"])
        part=clip["frames"][0]["partId"]
        saved=list(p.rows(ROOT/"D2/association"/name/"combined.jsonl"))
        ranges=[]
        for r in saved:
            intervals=[(round(Fraction(str(a["startTimeMs"]))/(1000*tb)),
                        round(Fraction(str(a["endTimeMs"]))/(1000*tb))) for e in r["candidate"]["pairEpisodes"]
                       for a in e["evidenceIntervals"]]
            ranges.append(merge_ranges(intervals))
        for case in cases:
            lo,hi=int(case["startPts"]),int(case["endPts"])
            anchor=int(case["firstContactPts"] or lo)
            if case["partId"]!=part or not clip["start"]<=anchor*tb<clip["end"]:continue
            vis=case["visibility"]
            coverage[f"{vis}/total"]+=1
            coverage[f"{vis}/withPadding"]+=any(r["startPts"]<=lo and hi<=r["endPts"] for r in saved)
            coverage[f"{vis}/supportOnly"]+=any(a<=lo and hi<=b for spans in ranges for a,b in spans)
        rows=list(p.rows(OUT/f"C-rows-{name}.jsonl"))
        by_time={(tuple(r["pairTrackKeys"]),r["timeMs"]):r for r in rows}
        for r in rows:
            h=r["motionSupport"]
            if r["normalizedDistance"]>.8 or not h: continue
            motion["nearWithSupport"]+=1
            before=by_time.get((tuple(r["pairTrackKeys"]),h["startTimeMs"]))
            if before is None or before["trackBlocks"]!=r["trackBlocks"]:continue
            diff=[tuple(b-a for a,b in zip(*item["points"])) for item in (before,r)]
            dt=(r["timeMs"]-before["timeMs"])/1000
            speed=math.dist(*diff)/dt/((r["pairScalePx"]+before["pairScalePx"])/2)
            motion["comparable"]+=1
            motion["lowNetRelative"]+=speed<=.15
    base.write(OUT/"B-aux.json",dict(coverage=coverage,motion=motion))


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--aux",action="store_true")
    if cli.parse_args().aux:
        auxiliary()
    else:
        diagnose()
