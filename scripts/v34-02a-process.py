"""Process-level evidence for the few exact-frame crosswalks that can be verified."""
import argparse
from collections import Counter
from fractions import Fraction
import importlib
from itertools import groupby
import math
from statistics import median

n = importlib.import_module("v34-02a-noise")
s,p,base,q,ROOT,OUT = n.s,n.p,n.base,n.p.quality,n.ROOT,n.OUT
engine = importlib.import_module("app.contact_candidates")
KEYS = ("x1","y1","x2","y2")
FEATURES = ("distance","approach","change","A","pDistance","pApproach","pChange","pA")


def proposed_pair(boxes, tracks):
    ranked = [sorted(((q.iou(b,[t[k] for k in KEYS]),i) for i,t in enumerate(tracks)),reverse=True)
              for b in boxes]
    if any(not a or a[0][0]<.5 or len(a)>1 and a[0][0]-a[1][0]<.15 for a in ranked):
        return None
    indices = [a[0][1] for a in ranked]
    return [tracks[i] for i in indices] if len(set(indices))==2 else None


def proposals():
    import cv2
    import numpy as np
    refs = base.read(q.OUT/"owner-reference.json")
    old = base.STORE/"mde-01a-2"
    contest = base.rows(old/"mde01a2-competitors-review.csv")
    assert len(contest)==19
    positives, target = {},{}
    for clip in base.read(ROOT/"clips.json"):
        folder=ROOT/"D2/association"/clip["purpose"]
        summary=base.read(folder/"summary.json")
        for r in summary["samples"]:
            if "pair" in r:
                positives[r["caseId"],r["sourcePts"]]=(clip,r)
    todo = {}
    for slot,row in enumerate(contest,1):
        pts=int(row["sourcePts"])
        pair=positives.get((row["caseId"],pts))
        if row["human_decision"]=="CONFIRMED_UNRELATED" and pair is not None:
            todo[slot]=(row,*pair)
    historic={}
    for short in {c["short"] for _,c,_ in todo.values()}:
        wanted={int(r["sourcePts"]) for r,c,_ in todo.values() if c["short"]==short}
        for f in p.rows(p.history(short)/"tracks.jsonl"):
            if f["sourcePts"] in wanted:
                historic[short,f["sourcePts"]]=f
            if f["sourcePts"]>=max(wanted):
                break
    mapped, panels = [],[]
    for slot,row in enumerate(contest,1):
        result=dict(slot=slot,event=int(row["number"]),decision=row["human_decision"],status="UNKNOWN")
        if slot not in todo:
            result["reason"]="no verified D2 two-subject sample at this exact PTS" if row["human_decision"]=="CONFIRMED_UNRELATED" else "historical label is not unrelated"
        else:
            _,clip,positive=todo[slot]
            pts=int(row["sourcePts"])
            trackfile=ROOT/"D2/association"/clip["purpose"]/"tracks.jsonl"
            f=next(f for f in p.rows(trackfile) if f["sourcePts"]==pts)
            old_frame=historic[clip["short"],pts]
            assert q.key(f)==q.key(old_frame)
            ids={int(i) for i in row["pair"].split("+")}
            hist_boxes=[[t[k] for k in KEYS] for t in old_frame["tracks"] if t["trackId"] in ids]
            assert len(hist_boxes)==2
            same=proposed_pair(hist_boxes,f["tracks"])
            if not same:
                result["reason"]="exact frame but unique geometric crosswalk failed"
                mapped.append(result)
                continue
            negative=sorted(t["trackKey"] for t in same)
            assert negative != positive["pair"]
            result.update(status="PROPOSED",clip=clip["purpose"],caseId=row["caseId"],pts=pts,
                          frame=f["frameIndex"],positive=positive["pair"],negative=negative)
            ref=next(r for r in refs if r["caseId"]==row["caseId"] and r["sourcePts"]==pts)
            image=cv2.imdecode(np.fromfile(base.OUT/"review"/ref["image"],dtype="uint8"),1)
            new_boxes=[[t[k] for k in KEYS] for t in same]
            expanded=hist_boxes+new_boxes+[ref["A"],ref["B"]]
            x=max(0,int(min(b[0] for b in expanded))-20)
            y=max(0,int(min(b[1] for b in expanded))-20)
            xx=min(image.shape[1],int(max(b[2] for b in expanded))+20)
            yy=min(image.shape[0],int(max(b[3] for b in expanded))+20)
            scale=min(520/(xx-x),240/(yy-y))
            im=cv2.resize(image[y:yy,x:xx],None,fx=scale,fy=scale)
            chunks=[]
            for phase,boxes in (("historic",hist_boxes),("D2",new_boxes)):
                v=im.copy()
                for b,color in zip([ref["A"],ref["B"],*boxes],[(255,190,0),(255,190,0),(40,220,40),(255,0,255)]):
                    a,c,e,d=[round(t*scale) for t in (b[0]-x,b[1]-y,b[2]-x,b[3]-y)]
                    cv2.rectangle(v,(a,c),(e,d),color,2)
                tile=np.zeros((267,530,3),dtype=np.uint8)
                tile[25:25+v.shape[0],:v.shape[1]]=v
                cv2.putText(tile,f'{slot} event {row["number"]} {phase}',(4,18),0,.58,(255,255,255),1)
                chunks.append(tile)
            panels.append(np.hstack(chunks))
        mapped.append(result)
    if panels:
        cv2.imencode(".jpg",np.vstack(panels))[1].tofile(OUT/"C-crosswalk.jpg")
    base.write(OUT/"C-crosswalk.json",mapped)
    print([(r["slot"],r["event"],r["status"]) for r in mapped])


def contiguous(rows,at):
    def same(a,b):
        return (b["frameIndex"]==a["frameIndex"]+1 and
                b["trackBlocks"]==a["trackBlocks"] and b["timeMs"]-a["timeMs"]<=150 and
                not any(v.startswith("QUALITY_BLOCKED") for v in
                        (a["closingUnavailableReason"] or "",b["closingUnavailableReason"] or "")))
    if (rows[at]["closingUnavailableReason"] or "").startswith("QUALITY_BLOCKED"):
        return []
    lo=hi=at
    while lo>0 and same(rows[lo-1],rows[lo]): lo-=1
    while hi+1<len(rows) and same(rows[hi],rows[hi+1]): hi+=1
    return rows[lo:hi+1]


def valley(rows):
    return min((b for a,b,c in zip(rows,rows[1:],rows[2:])
                if b["normalizedDistance"]<=a["normalizedDistance"] and b["normalizedDistance"]<=c["normalizedDistance"]
                and (b["normalizedDistance"]<a["normalizedDistance"] or b["normalizedDistance"]<c["normalizedDistance"])),
                key=lambda r:(r["normalizedDistance"],r["sourcePts"]), default=None)


def process(rows, anchor, cfg):
    if anchor is None: return dict(pDistance=None,pApproach=None,pChange=None,pA=None)
    t=anchor["timeMs"]
    points=[dict(r,timeMs=r["timeMs"],relative=[b-a for a,b in zip(*r["points"])]) for r in rows]
    prior=[r for r in points if t-600<=r["timeMs"]<=t]
    before=[r for r in points if t-300<=r["timeMs"]<=t]
    after=[r for r in points if t<r["timeMs"]<=t+300]
    close=change=None
    if engine._available(prior,4,100):
        rel=prior[-1]["relative"]; norm=math.hypot(*rel)
        if norm>1e-9:
            close=-sum(x*y for x,y in zip(rel,engine._slope(prior)))/norm/median(r["pairScalePx"] for r in prior)
    centered=before+after
    if engine._available(centered,8,240) and engine._available(before,3,80) and engine._available(after,3,80):
        change=math.dist(engine._slope(before),engine._slope(after))/median(r["pairScalePx"] for r in centered)
    d=anchor["normalizedDistance"]
    row=dict(normalizedDistance=d,closingSpeedHeightPerSecond=close,relativeVelocityChangeHeightPerSecond=change)
    score=engine._score(row,cfg,cfg["methods"]["combined"])[0]
    return dict(pDistance=-d,pApproach=close,pChange=change,pA=score)


def trace_case(rows, r, pair, case, cfg):
    sequence=[x for x in rows if x["pairTrackKeys"]==pair and
              int(case["startPts"])<=x["sourcePts"]<=int(case["endPts"])]
    point=next((i for i,f in enumerate(sequence) if f["sourcePts"]==r["pts"]),None)
    if point is None: return None
    original=sequence[point]
    run=contiguous(sequence,point)
    v=valley(run)
    return dict(distance=-original["normalizedDistance"], approach=original[n.CLOSE],
                change=original[n.CHANGE], A=original["scores"]["combined"],
                **process(run,v,cfg), manual=process(run,original if run else None,cfg),
                rawRunLength=len(run), medianDistance=median(x["normalizedDistance"] for x in run) if run else None, valleyPts=None if v is None else v["sourcePts"])


def compare(accept):
    inventory=base.read(OUT/"C-crosswalk.json")
    assert set(accept)<={r["slot"] for r in inventory if r["status"]=="PROPOSED"}
    cases={r["caseId"]:r for r in base.rows(base.STORE/"mde-01a/mde01a-32events-index.csv")}
    cfg=base.read(s.SETTINGS/"contact-candidates.json")
    pairs=[]
    for clip,group in groupby(sorted((r for r in inventory if r["slot"] in accept),key=lambda x:x["clip"]),
                              key=lambda x:x["clip"]):
        rows=list(p.rows(OUT/f"C-rows-{clip}.jsonl"))
        for r in group:
            check=[trace_case(rows,r,r[k],cases[r["caseId"]],cfg) for k in ("positive","negative")]
            pairs.append(dict(event=r["event"],slot=r["slot"],positive=check[0],negative=check[1]))
    def outcomes(dataset,field):
        counts=Counter()
        for r in dataset:
            a,b=r["positive"],r["negative"]
            if not a or not b or a[field] is None or b[field] is None: continue
            delta=a[field]-b[field]
            counts["tie" if abs(delta)<1e-9 else "lead" if delta>0 else "behind"]+=1
        n=sum(counts.values())
        return dict(counts,comparable=n,missing=len(dataset)-n)

    common=[r for r in pairs if all(r[k] and all(r[k][f] is not None for f in FEATURES) for k in ("positive","negative"))]
    base.write(OUT/"C-results-final.json",dict(accepted=accept,pairs=pairs,
               counts={f:outcomes(pairs,f) for f in FEATURES},
               commonCounts={f:outcomes(common,f) for f in FEATURES},
               common=len(common), commonEvents=len({r["event"] for r in common}),
               outsideDistanceGate=sum(r["negative"]["distance"]<-.8 for r in pairs),
               unknown=[r for r in inventory if r["slot"] not in accept]))


def hard_samples():
    import cv2
    import numpy as np
    inventory=base.read(OUT/"C-crosswalk.json")
    refs=base.read(q.OUT/"owner-reference.json")
    panels=[]
    requests=[]
    picked=set()
    for r in inventory:
        if r["status"]!="PROPOSED" or r["event"] in picked:
            continue
        picked.add(r["event"])
        available=[f for f in p.rows(OUT/f'C-rows-{r["clip"]}.jsonl')
                   if f["sourcePts"]==r["pts"] and f["pairTrackKeys"]!=r["positive"] and n.A in f["selectedBy"]]
        if not available: continue
        candidate=max(available,key=lambda f:f["scores"][n.A])
        ref=next(x for x in refs if x["caseId"]==r["caseId"] and x["sourcePts"]==r["pts"])
        path=ROOT/"D2/association"/r["clip"]/"tracks.jsonl"
        frame=next(f for f in p.rows(path) if f["sourcePts"]==r["pts"])
        review=[[t[k] for k in KEYS] for t in frame["tracks"] if t["trackKey"] in candidate["pairTrackKeys"]]
        image=cv2.imdecode(np.fromfile(base.OUT/"review"/ref["image"],dtype="uint8"),1)
        boxes=[ref["A"],ref["B"],*review]
        x=max(0,int(min(b[0] for b in boxes))-30)
        y=max(0,int(min(b[1] for b in boxes))-30)
        xx=min(image.shape[1],int(max(b[2] for b in boxes))+30)
        yy=min(image.shape[0],int(max(b[3] for b in boxes))+30)
        crop=image[y:yy,x:xx].copy()
        for box in boxes[:2]:
            x1,y1,x2,y2=[round(v) for v in box]
            cv2.rectangle(crop,(x1-x,y1-y),(x2-x,y2-y),(255,170,30),1)
        for i,box in enumerate(review,1):
            x1,y1,x2,y2=[round(v) for v in box]
            cv2.rectangle(crop,(x1-x,y1-y),(x2-x,y2-y),(30,225,100),1)
            cv2.putText(crop,str(i),(x1-x,max(12,y1-y)),0,.45,(30,225,100),1)
        factor=min(740/crop.shape[1],260/crop.shape[0])
        crop=cv2.resize(crop,None,fx=factor,fy=factor)
        canvas=np.zeros((284,750,3),dtype=np.uint8)
        canvas[22:22+crop.shape[0],:crop.shape[1]]=crop
        cv2.putText(canvas,f'Event {r["event"]}   Reference blue   Check green', (6,17),0,.58,(255,255,255),1)
        panels.append(canvas)
        requests.append(dict(event=r["event"],partId=ref["partId"],sourcePts=ref["sourcePts"],
              sourceTimeBase=ref["sourceTimeBase"],frameIndex=ref["frameIndex"],candidate=candidate["pairTrackKeys"],
              decision="UNKNOWN"))
    if panels:
        cv2.imencode(".jpg",np.vstack(panels))[1].tofile(OUT/"C-hard-cases.jpg")
    base.write(OUT/"C-hard-cases.json",requests)



if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["propose","compare","hard-samples"])
    parser.add_argument("--accepted-slots",nargs="*",type=int,default=[])
    args=parser.parse_args()
    if args.action=="propose":
        proposals()
    elif args.action=="compare":
        compare(args.accepted_slots)
    else:
        hard_samples()
