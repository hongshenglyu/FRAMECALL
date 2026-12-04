"""Read-only V3.4-03A cache query. Results stay under ignored local storage."""
import argparse
from fractions import Fraction
import importlib
import json
from pathlib import Path

s = importlib.import_module("v34-01d-score")
p, base = s.pipeline, s.base


def query(clip, entries, frames, lo, hi, roi, camera_comparable):
    by_index = {frame["frameIndex"]: frame for frame in frames}
    assert [(f["frameIndex"],f["sourcePts"]) for f in by_index.values()] == [
        (f["frameIndex"],f["sourcePts"]) for f in clip["frames"]]
    result = []
    for entry in entries:
        if not (entry["startPts"] < hi and lo < entry["endPts"]):
            continue
        decision, witnesses, in_time = "CONTEXT_ONLY", [], False
        for n, episode in enumerate(entry["candidate"]["pairEpisodes"]):
            for span in episode["evidenceIntervals"]:
                for index in range(span["startFrameIndex"],span["endFrameIndex"]+1):
                    f=by_index[index]
                    if not lo<=f["sourcePts"]<hi:
                        continue
                    in_time=True
                    if not camera_comparable:
                        continue
                    tracks={x["trackKey"]:x for x in f["tracks"]}
                    pair=[tracks[k] for k in episode["pairTrackKeys"]]
                    if all(roi[0]<= (t["x1"]+t["x2"])/2/f["width"] <=roi[2]
                           and roi[1]<=t["y2"]/f["height"]<=roi[3] for t in pair):
                        witnesses.append(dict(episode=n,frameIndex=index,sourcePts=f["sourcePts"]))
        if in_time:
            decision="HIT" if witnesses else "OUTSIDE" if camera_comparable else "UNKNOWN"
        result.append(dict(original=entry,regionStatus=decision,witnesses=witnesses))
    return result


def durations(rows,lo,hi,tb):
    ranges=[(r["original"]["startPts"],r["original"]["endPts"]) for r in rows]
    inside=s.interval_union([(max(a,lo),min(b,hi)) for a,b in ranges if a<hi and b>lo])
    outside=s.interval_union(ranges)-inside
    return {"count":len(rows),"insideSeconds":float(inside*tb),"outsideSeconds":float(outside*tb)}


def main(request):
    if type(request["cameraComparable"]) is not bool:
        raise ValueError("cameraComparable must be supplied explicitly")
    clip=next(c for c in base.read(p.OUT/"clips.json") if c["purpose"]==request["clip"])
    f=clip["frames"][0]
    tb=Fraction(f["sourceTimeBase"])
    lo,hi=(request[k] for k in ("startPts","endPts"))
    if not all(type(t) is int for t in (lo,hi)) or not clip["start"]/tb<=lo<hi<=clip["end"]/tb:
        raise ValueError("Query must remain within one cached physical window")
    x,y,xx,yy=request["region"]
    if not (0<=x<xx<=1 and 0<=y<yy<=1):
        raise ValueError("Use normalized original-image coordinates")
    folder=p.OUT/"D2/association"/clip["purpose"]
    entries=list(p.rows(folder/"combined.jsonl"))
    result=query(clip,entries,p.rows(folder/"tracks.jsonl"),lo,hi,(x,y,xx,yy),request["cameraComparable"])
    scoped=[r for r in result if r["regionStatus"]!="CONTEXT_ONLY"]
    primary=[r for r in scoped if r["regionStatus"] in ("HIT","UNKNOWN")]
    out=base.STORE/"v34-03a"
    out.mkdir(exist_ok=True)
    report=dict(query=request,part=f["partId"],timeBase=str(tb),originalCount=len(entries),
        manual={"insideSeconds":float((hi-lo)*tb),"outsideSeconds":0,"count":None},
        timeOnly=durations(scoped,lo,hi,tb),regionPrimary=durations(primary,lo,hi,tb),results=result)
    base.write(out/"query-result.json",report)
    print(json.dumps({k:v for k,v in report.items() if k!="results"}))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query",type=Path)
    main(base.read(parser.parse_args().query))
