"""Measure frozen 05A-2 queues over completed development caches."""
from collections import Counter, defaultdict
from fractions import Fraction
import argparse
import hashlib
import importlib
from pathlib import Path
from roi_intervals import ObservationFile, Regions

j = importlib.import_module("v34-05a-2")
b, root = j.base, j.root
out = root/"v34-06b-3"
runs = importlib.import_module("v34-06b-2-summary").RUNS
audit = root/"v34-03b-2a/owner-roi-followup/summary.json"


def classify(kinds):
    if not kinds or "UNKNOWN" in kinds:
        return "UNKNOWN"
    return next(iter(kinds)) if len(kinds)==1 else "BOUNDARY"


def play_groups(processes, originals, part):
    groups = defaultdict(list)
    for p in processes:
        ids, w = p["candidateIds"], tuple(p["window"])
        if len(ids)==1 and w==originals[ids[0]]["window"]:
            key = (part,ids[0],*w)
        else:
            key = (part,"process",p["id"])
        groups[key].append(p["id"])
    return [dict(key=k,processIds=v) for k,v in groups.items()]


def run(short, destination=out, receipt=None):
    folder, mid = runs[short]
    source = root/folder
    complete = b.read(source/"complete.json")
    assert complete["matchId"]==mid and complete["status"]=="COMPLETED"
    frozen = b.read(out/"roi-reference/frozen-roi.json")
    known = {r["clip"]:r["sha256"] for r in b.read(audit)}
    rois = {}
    for packet in frozen["confirmed"]:
        f = out/"roi-reference"/(packet["label"]+"-owner-roi.json")
        assert hashlib.sha256(f.read_bytes()).hexdigest()==packet["sha256"]==known[packet["label"]]
        roi = b.read(f)
        assert roi==packet["roi"] and roi["region"]["confirmed"] and not roi["region"].get("outside")
        rois[roi["partId"]] = roi
    cfg = j.s.contact.four_methods(b.read(j.s.SETTINGS/"contact-candidates.json"))
    rules = b.read(j.s.SETTINGS/"contact-joint.052.dev.json")
    historical = b.read(j.OUT/"verified/full/summary.json")
    assert (cfg,rules)==(historical["A"],historical["config"])
    target = destination/short
    if receipt:
        if short!="74AA":
            raise ValueError("This receipt is for 74AA")
        packet=b.read(receipt)
        ui=b.read(root/"v34-06b-3a/roi-config.json")
        if not (packet.get("schema")=="framecall.roi-timeline.v1" and packet.get("identity")==ui["identity"] and
                packet.get("regions") and type(packet.get("activeMs")) is int and packet["activeMs"]>=0):
            raise ValueError("WAITING_ROI_CONFIRMATION: valid new confirmed intervals required")
    else:
        packet=None
    target.mkdir(parents=True)
    results, frames_total = [], 0
    scores = [source/"score"] if (source/"score").exists() else sorted(source.glob(f"{mid}-P*/score"))
    for score in scores:
        assert j.s.contact.four_methods(cfg)==b.read(score/"summary.json")["contact"]
        [folder] = [f.parent for f in score.parent.glob("*/segments.json")]
        segments = b.read(folder/"segments.json")
        part = folder.name
        tb = Fraction(segments[0]["timeBase"])
        roi = rois.get(part)
        regions = []
        if roi:
            index=root.parent/"annotations/full-match/frame-index"/(part+".json")
            meta=b.read(source/"run-config.json")["source"] if (source/"run-config.json").exists() else b.read(score.parent/"run-config.json")["source"]
            assert hashlib.sha256(index.read_bytes()).hexdigest()==meta["indexSha256"]
            assert all(roi[k]==meta[k] for k in ("partId","matchId","width","height")) and roi["sourceTimeBase"]==meta["timeBase"]
            if packet:
                hashes=packet["identity"]
                assert (hashes["partId"],hashes["indexSha256"],hashes["legacySha256"])==(
                    part,meta["indexSha256"],known["74AA-check"])
            regions=[dict(roi["region"],legacy=True)]
            if packet:
                regions.extend({k:r[k] for k in ("startPts","endPts","near","nearReference","confirmed")}
                               for r in packet["regions"])
            select=Regions(regions,b.read(index)["frames"]["pts"],meta["first"]["frameIndex"],segments)
        else:
            select=None
        originals = dict(j.source_rows(score/"combined/combined.jsonl"))
        all_kinds, local_kinds = defaultdict(set), defaultdict(set)

        def observe(uids, in_scope, kind):
            for key,_ in uids:
                all_kinds[key].add(kind)
                if in_scope:
                    local_kinds[key].add(kind)

        with ObservationFile(cfg,j.h.usable,j.h.Observations) as obs:
            def retain(frame):
                assert frame["sourceTimeBase"]==roi["sourceTimeBase"] and frame["width"]==roi["width"] and frame["height"]==roi["height"]
                obs.put(frame)
            maxima,hits,_ = j.replay(folder/"tracks.jsonl",originals,cfg,rules,select,observe,retain)
            processes = j.organize(hits,obs,originals,rules) if obs.frames else []
            frame_cache=obs.read.cache_info().currsize
        assert len(all_kinds)==len(originals)
        used = {k for p in processes for k in p["candidateIds"]}
        unknown = {k for (k,_),r in maxima.items() if r["unknown"]}-used
        priority = {k for k,v in all_kinds.items() if classify(v)!="OTHER_PLAY"}
        windows = dict(A=[x["window"] for x in originals.values()],
            P1=[originals[k]["window"] for k in priority],
            selected=[p["window"] for p in processes],
            unknown=[originals[k]["window"] for k in unknown])
        windows["fallback"] = windows["selected"]+windows["unknown"]
        groups = play_groups(processes,originals,part)
        def stats(lo,hi):
            return {k:j.media(v,(lo,hi),tb) for k,v in windows.items()}
        metrics = stats(segments[0]["sourceStartPts"],segments[-1]["sourceEndPts"])
        # Original W0 clips are segment-bound, so this duration excludes any genuine discontinuity.
        duration = sum((x["sourceEndPts"]-x["sourceStartPts"])*Fraction(x["timeBase"]) for x in segments)
        roi_seconds = 0
        local = None
        if regions:
            spans=[(r["startPts"],r["endPts"]) for r in regions]
            roi_seconds=sum((hi-lo)*tb for lo,hi in spans)
            local={}
            for k,ws in windows.items():
                parts=[j.media(ws,(lo,hi),tb) for lo,hi in spans]
                local[k]=dict(watch=sum(p["watch"] for p in parts),
                    intersectingWindows=sum(any(a<hi and lo<z for lo,hi in spans) for a,z in ws))
                local[k]["ratio"]=local[k]["watch"]/float(roi_seconds)
            local["supportEntries"]=len(local_kinds)
            local["prioritySupportEntries"]=sum(k in priority for k in local_kinds)
        result=dict(partId=part,frames=b.read(score/"combined/scoring.json")["statistics"]["frames"],
            durationSeconds=float(duration),roiSeconds=float(roi_seconds),metrics=metrics,local=local,
            classes=Counter(map(classify,all_kinds.values())),localClasses=Counter(map(classify,local_kinds.values())),
            playbackEntries=len(groups),frameCacheEntries=frame_cache,
            activeReviewMs=packet["activeMs"] if packet else None,
            receiptSha256=hashlib.sha256(receipt.read_bytes()).hexdigest() if receipt else None)
        b.write(target/(part+"-queues.json"),dict(processes=processes,playbackGroups=groups,unknown=sorted(unknown),
            priority=sorted(priority),originalWindows={k:v["window"] for k,v in originals.items()}))
        results.append(result)
        frames_total+=result["frames"]
    assert frames_total==complete["frames"]
    b.write(target/"summary.json",results)
    print(results,flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("match",choices=tuple(runs))
    p.add_argument("--out",type=Path,default=out)
    p.add_argument("--receipt",type=Path)
    a=p.parse_args()
    run(a.match,a.out,a.receipt)
