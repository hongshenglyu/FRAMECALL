"""Development-only process replay. Human references enter after both queues are built."""
import argparse
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import groupby
import csv
import json
import math
from pathlib import Path
from runpy import run_path

base = run_path(str(Path(__file__).with_name("summarize-contact-development.py")))
ROOT, RUNS, read, rows, union, latest = (base[k] for k in ("ROOT","RUNS","read","rows","union","latest"))
from app.contact_candidates import FeatureStream, _ranges, _score

cfg = read(ROOT/"config/contact-candidates.json")
params = read(ROOT/"config/contact-interaction.dev.json")
clips = read(ROOT/"config/contact-clips.json")
CLOSE = "closingSpeedHeightPerSecond"
CHANGE = "relativeVelocityChangeHeightPerSecond"


def classify(samples, short=None):
    if short is None:
        short = params["short"]
    sustained = params["sustained"]
    timespan = samples[-1]["timeMs"] - samples[0]["timeMs"]
    if any(r["qualityFlags"] for r in samples):
        return "QUALITY", []
    if timespan + short.get("spanToleranceMs", 0) < short["minSpanMs"]:
        return "SHORT_OR_FRAGMENTED", []
    far = max(r["normalizedDistance"] for r in samples)
    dynamic = [r for r in samples if r["normalizedDistance"] <= short["maxDistance"]
               and far-r["normalizedDistance"] >= short["minDistanceExcursion"]
               and ((r[CLOSE] is not None and r[CLOSE] >= short["minClosing"]) or
                    (r[CHANGE] is not None and r[CHANGE] >= short["minChange"]))]
    if dynamic:
        return "DYNAMIC", dynamic
    steady = []
    for tight, run in groupby(samples, lambda r:r["normalizedDistance"] <= sustained["maxDistance"]):
        if not tight:
            continue
        seq = list(run)
        if seq[-1]["timeMs"]-seq[0]["timeMs"] < sustained["minSpanMs"]:
            continue
        def relative(r):
            p,q = r["points"]
            return [(b-a)/r["pairScalePx"] for a,b in zip(p,q)]
        origin = relative(seq[0])
        if max(math.dist(origin,relative(r)) for r in seq) >= sustained["minRelativeExcursion"]:
            steady.extend(seq)
    if steady:
        return "SUSTAINED", steady
    if all(r[CLOSE] is None and r[CHANGE] is None for r in samples):
        return "MOTION_UNAVAILABLE", []
    return "INSUFFICIENT_INTERACTION", []


def make_processes(frames, segment, lo, hi, *, classify_process=classify, describe_process=None):
    engine = FeatureStream(cfg)
    runs, last = [], {}
    uncertain, poor = [], []
    missing = Counter()
    for i,f in enumerate(frames):
        assert f["partId"]==segment["partId"] and f["segmentId"]==segment["sourceSegmentId"]
        t = f["timeMs"]/1000
        uncertain_here = poor_here = False
        for r in engine.process(f):
            if r["normalizedDistance"] > cfg["scoring"]["near_distance"]:
                continue
            if lo<=t<hi:
                for name in ("closingUnavailableReason","velocityChangeUnavailableReason"):
                    if r[name]:
                        missing[name+":"+r[name]] += 1
                uncertain_here |= r[CLOSE] is None or r[CHANGE] is None
                poor_here |= bool(r["qualityFlags"])
            key = tuple(r["pairTrackKeys"])
            seq = last.get(key)
            if (not seq or seq[-1]["frameIndex"]+1!=r["frameIndex"]
                    or seq[-1]["trackBlocks"]!=r["trackBlocks"]
                    or bool(seq[-1]["qualityFlags"])!=bool(r["qualityFlags"])):
                seq = []
                last[key] = seq
                runs.append(seq)
            seq.append(r)
        if lo<=t<hi:
            end = min(hi,frames[i+1]["timeMs"]/1000)
            if poor_here:
                poor.append((t,end))
            if uncertain_here or len(f["tracks"])<2:
                uncertain.append((t,end))
    tb = Fraction(segment["timeBase"])
    processes, queue = [], []
    for seq in runs:
        first,end = seq[0],seq[-1]
        if end["timeMs"]/1000<lo or first["timeMs"]/1000>=hi:
            continue
        reason, support = classify_process(seq)
        row = dict(id=first["evidenceId"],pair=first["pairTrackKeys"],first=first["frameIndex"],
                   last=end["frameIndex"],start=first["sourcePts"],end=end["sourcePts"],reason=reason)
        processes.append(row)
        if not support:
            continue
        peak = max(support,key=lambda r:_score(r,cfg,cfg["methods"]["combined"])[0])
        score,terms = _score(peak,cfg,cfg["methods"]["combined"])
        if score < cfg["scoring"]["minimum_score"]:
            row["reason"]="BELOW_ORIGINAL_SCORE"
            continue
        if not lo <= peak["timeMs"]/1000 < hi:
            row["reason"]="PEAK_OUTSIDE"
            continue
        row.update(peak=peak["sourcePts"],peakFrame=peak["frameIndex"],
                   triggered=[(r["startFrameIndex"],r["endFrameIndex"]) for r in
                              _ranges(support,cfg["motion"]["max_step_ms"])],
                   score=score,terms=terms,features=[peak[k] for k in
                   ("normalizedDistance",CLOSE,CHANGE)],block=peak["trackBlocks"])
        if describe_process is not None:
            describe_process(row,seq)
        window = [max(lo/tb,first["sourcePts"]-round(clips["before_ms"]/1000/tb)),
                  min(hi/tb,end["sourcePts"]+round(clips["after_ms"]/1000/tb))]
        queue.append(dict(id=row["id"],peak=row["peak"],window=list(map(int,window)),
                          children=[row["id"]],distanceOnly=score==terms["distance"],
                          distanceMajority=2*terms["distance"]>=score,
                          bothMissing=peak[CLOSE] is None and peak[CHANGE] is None))
    return processes,queue,dict(missingPairFeatures=missing,lowQuality=union(poor),uncertain=union(uncertain))


def original(cached,lo,hi,by_pair,tb):
    queue, children = [], []
    for data in cached:
        c,w = data["candidate"],data["window"]
        if not lo<=c["peakSourcePts"]*tb<hi:
            continue
        ids = []
        for j,e in enumerate(c["pairEpisodes"]):
            ranges = [(r["startFrameIndex"],r["endFrameIndex"]) for r in e["evidenceIntervals"]]
            matched = [p for p in by_pair[tuple(e["pairTrackKeys"])] if
                       any(p["first"]<=b and a<=p["last"] for a,b in ranges)]
            causes = sorted({p["reason"] for p in matched})
            ids.append(c["eventId"]+"/"+str(j))
            children.append(dict(id=ids[-1],pair=e["pairTrackKeys"],ranges=ranges,
                                 reason=causes or ["OUTSIDE_INTERVAL"],new=[p["id"] for p in matched if "peak" in p]))
        terms = c["peakEvidence"]["scoreComponents"]["combined"]
        queue.append(dict(id=c["eventId"],peak=c["peakSourcePts"],children=ids,
                          window=[max(int(lo/tb),w["start"]["sourcePts"]),min(int(hi/tb),w["end"]["sourcePts"])],
                          distanceOnly=not (terms["closing_speed"] or terms["relative_velocity_change"]),
                          distanceMajority=2*terms["distance"]>=c["candidateScore"],
                          bothMissing=all(c["peakEvidence"][k] is None for k in (CLOSE,CHANGE))))
    return queue,children


def evaluate(queue, labels, tb):
    metrics=Counter()
    cases=[]
    for e in labels:
        visible=e["visibility"]=="VISIBLE_CONTACT"
        anchor=(e["firstContact"] if visible else e["start"])["sourcePts"]
        nearby=[q for q in queue if abs(q["peak"]-anchor)*tb<=2]
        full=any(q["window"][0]<=e["start"]["sourcePts"] and q["window"][1]>=e["end"]["sourcePts"] for q in nearby)
        key="visible" if visible else "noContact"
        metrics[key]+=1
        metrics[key+"Near"]+=bool(nearby)
        metrics[key+"Full"]+=full
        cases.append(dict(id=e["id"],near=bool(nearby),full=full))
    spans=union([q["window"] for q in queue])
    return dict(metrics,windows=len(queue),children=sum(len(q["children"]) for q in queue),
                distanceOnly=sum(q["distanceOnly"] for q in queue),unionRuns=len(spans),
                distanceMajority=sum(q["distanceMajority"] for q in queue),
                missingBoth=sum(q["bothMissing"] for q in queue),
                watchSeconds=round(float(sum(b-a for a,b in spans)*tb),4)),cases


def subject_checks(refs, frames, originals, proposed):
    lookup={f["frameIndex"]:f for f in frames}
    out=[]
    for ref in refs:
        def matches(rows, field):
            for r in rows:
                pair=sorted(int(k.rsplit(":T",1)[1]) for k in r["pair"])
                for a,b,x,y in ref["spans"]:
                    if pair!=sorted((x,y)):
                        continue
                    ranges=r[field] if field else [(r["first"],r["last"])]
                    if any(a<=lookup[i]["timeMs"]/1000<=b for lo,hi in ranges
                           for i in range(lo,hi+1) if i in lookup):
                        return True
            return False
        out.append(dict(case=ref["case"],view=ref["view"],initial=ref["initial"],type=ref["type"],
                        A=matches(originals,"ranges"),process=matches(proposed,None),
                        trigger=matches(proposed,"triggered")))
    return out


def write_table(path, summary):
    table=[]
    for r in summary:
        for method in ("A","process"):
            counts=r[method]
            minutes=(r["end"]-r["start"])/60
            table.append(dict(match=r["match"],part=r["part"],split=r["split"],start=r["start"],end=r["end"],
                frames=r["frames"],method=method,**counts,childrenPerMinute=round(counts["children"]/minutes,3),
                windowsPerMinute=round(counts["windows"]/minutes,3),
                watchPct=round(100*counts["watchSeconds"]/(60*minutes),3),
                excludedA=r["excludedA"] if method=="process" else "",
                excludedAChildren=r["excludedAChildren"] if method=="process" else "",
                uncertainSeconds=r["uncertainSeconds"] if method=="process" else "",
                lowQualitySeconds=r["lowQualitySeconds"] if method=="process" else ""))
    with path.open("x",encoding="utf8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=table[0],lineterminator="\n")
        writer.writeheader()
        writer.writerows(table)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--references",type=Path,help="Optional private identity audit, evaluation only")
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    refs=read(args.references) if args.references else []
    summary=[]
    for mid,folder in RUNS.items():
        short=mid.split("-")[1][:4]
        part=mid+"-P001"
        src=ROOT/"storage/experiments"/folder/part
        archived=read(src.parent/"run-config.json")
        assert all(archived["contact"][k]==cfg[k] for k in ("geometry","motion","scoring","merging"))
        assert all(archived["reviewWindows"][k]==clips[k] for k in ("before_ms","after_ms"))
        segment,=read(src/"segments.json")
        tb=Fraction(segment["timeBase"])
        intervals=params["intervals"][short]
        cached=[item for item in rows(src/"combined.jsonl")
                if any(lo<=item["candidate"]["peakSourcePts"]*tb<hi for _,lo,hi in intervals)]
        state=read(ROOT/"storage/annotations/full-match/INITIAL"/("owner-"+mid+".json"))
        coverage=union([c["range"] for c in state["coverage"] if c["partId"]==part])
        for split,lo,hi in intervals:
            assert any(a*tb<=lo<hi<=b*tb for a,b in coverage)
            frames=[]
            for f in rows(src/"tracks.jsonl"):
                t=f["timeMs"]/1000
                if t>hi+params["contextSeconds"]:
                    break
                if t>=lo-params["contextSeconds"]:
                    frames.append(f)
            processes,queue,quality=make_processes(frames,segment,lo,hi)
            indexed=defaultdict(list)
            for r in processes:
                indexed[tuple(r["pair"])].append(r)
            aq,children=original(cached,lo,hi,indexed,tb)
            labels=[e for e in latest(state) if e["visibility"] in ("VISIBLE_CONTACT","NO_VISIBLE_CONTACT")
                    and e["start"]["partId"]==part and lo<=e[
                        "firstContact" if e["visibility"]=="VISIBLE_CONTACT" else "start"]["sourcePts"]*tb<hi]
            A,al=evaluate(aq,labels,tb)
            new,nl=evaluate(queue,labels,tb)
            subjects=subject_checks([r for r in refs if r["short"]==short and lo<=r["focus"]<hi and r["spans"]],
                                    frames,children,[p for p in processes if "peak" in p])
            kept={c["id"] for c in children if c["new"]}
            lost=[a["id"] for a,b,e in zip(al,nl,labels,strict=True)
                  if e["visibility"]=="VISIBLE_CONTACT" and a["near"] and not b["near"]]
            row=dict(match=short,part=part,split=split,start=lo,end=hi,frames=sum(lo<=f["timeMs"]/1000<hi for f in frames),
                     A=A,process=new,subjects=subjects,lostVisibleNear=len(lost),
                     excludedA=sum(not kept.intersection(q["children"]) for q in aq),
                     excludedAChildren=len(children)-len(kept),
                     excludedChildCauses=Counter("|".join(c["reason"]) for c in children if not c["new"]),
                     reasons=Counter(p["reason"] for p in processes),
                     uncertainSeconds=round(sum(b-a for a,b in quality["uncertain"]),3),
                     lowQualitySeconds=round(sum(b-a for a,b in quality["lowQuality"]),3))
            summary.append(row)
            detail=dict(part=part,timeBase=str(tb),revision=state["revision"],A=aq,Achildren=children,
                        processes=processes,review=queue,quality=quality,Acoverage=al,coverage=nl,lost=lost)
            (args.output/(short+"-"+split+".json")).write_text(json.dumps(detail),encoding="utf8")
            print(short,split,new,flush=True)
    (args.output/"summary.json").write_text(json.dumps(summary,indent=2),encoding="utf8")
    write_table(args.output/"comparison.csv",summary)


if __name__=="__main__":
    main()
