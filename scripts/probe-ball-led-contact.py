"""Offline, development-only pre-pair region experiment. No online service imports."""
import argparse
from bisect import bisect_left
from fractions import Fraction
from itertools import groupby
import json
import math
from pathlib import Path
from runpy import run_path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
base = run_path(str(ROOT/"scripts/summarize-contact-development.py"))
read, rows, runs, union, latest = (base[k] for k in ("read","rows","RUNS","union","latest"))
match = run_path(str(ROOT/"scripts/real-contact-match.py"))
score = match["analyze_frames"]
config = match["four_methods"](read(ROOT/"config/contact-candidates.json"))
clips = read(ROOT/"config/contact-clips.json")
store = ROOT/"storage/experiments"


def interpolate(a,b,f):
    return tuple(x+(y-x)*f for x,y in zip(a,b))


def manual_region(sample,t):
    for i,anchors in enumerate(sample["runs"]):
        for a,b in zip(anchors,anchors[1:]):
            if a[0]<=t<=b[0]:
                return i,interpolate(a[1:],b[1:],(t-a[0])/(b[0]-a[0]))
    return None


def feet(frame):
    sx,sy=320/frame["width"],180/frame["height"]
    return {p["trackKey"]:((p["x1"]+p["x2"])*.5*sx,p["y2"]*sy,(p["y2"]-p["y1"])*sy)
            for p in frame["tracks"] if p["y2"]>p["y1"]}


def auto_regions(frames,ballrows):
    # Screen coordinates share a 320 x 180 reference with the review overlay.
    obs, people, offsets, blocks = [], [], [], []
    dx=dy=0.
    block=0
    times=[f["timeMs"]/1000 for f in frames]
    for i,f in enumerate(frames):
        g=feet(f)
        if i:
            last=people[-1]
            ids=g.keys() & last.keys()
            if (len(ids)<3 or times[i]-times[i-1]>.15 or f["segmentId"]!=frames[i-1]["segmentId"]
                    or f["frameIndex"]!=frames[i-1]["frameIndex"]+1):
                block+=1
                dx=dy=0.
            else:
                dx+=median(g[k][0]-last[k][0] for k in ids)
                dy+=median(g[k][1]-last[k][1] for k in ids)
        people.append(g)
        offsets.append((dx,dy))
        blocks.append(block)
        hits=[]
        b=ballrows[f["sourcePts"]]
        assert all(b[k]==f[k] for k in ("matchId","partId","frameIndex","sourceTimeBase","segmentId"))
        for hit in b["football"]:
            x,y=[v*s for v,s in zip(hit["center"],(320/f["width"],180/f["height"]))]
            a,c,d,e=hit["bbox"]
            if hit["confidence"]<.20 or y<15 or not .55<=(d-a)/max(1,e-c)<=1.8:
                continue
            # Ground projection requires a player near the observed ball. Airborne
            # stretches without such a player may be bridged by the later reception.
            local=[p for p in g.values() if abs(x-p[0])<=1.5*p[2] and -.4*p[2]<=p[1]-y<=1.4*p[2]
                   and .035<=(e-c)*180/f["height"]/p[2]<=.5]
            if local:
                anchor=min(local,key=lambda p:math.dist((x,y),p[:2])/p[2])
                hits.append((x-dx,anchor[1]-dy,anchor[2]))
        obs.append(hits[0] if len(hits)==1 else None)
    # Require nearby earlier AND later observations on a plausible short path.
    detected=[i for i,p in enumerate(obs) if p]
    good=[]
    for a,i,b in zip(detected,detected[1:],detected[2:]):
        if blocks[a]==blocks[b] and max(times[i]-times[a],times[b]-times[i])<=.20 and all(
            math.dist(obs[j][:2],obs[k][:2]) <= (.3+10*(times[k]-times[j]))*max(obs[j][2],obs[k][2])
            for j,k in ((a,i),(i,b))):
            good.append(i)
    regions=[]
    for i,t in enumerate(times):
        pos=bisect_left(good,i)
        left=good[pos-1] if pos else None
        right=good[pos] if pos<len(good) else None
        point=None
        if right==i:
            point=obs[i]
        elif left is not None and right is not None and blocks[left]==blocks[i]==blocks[right]:
            dt=times[right]-times[left]
            if dt<=.75 and math.dist(obs[left][:2],obs[right][:2])<=10*dt*max(obs[left][2],obs[right][2]):
                point=interpolate(obs[left],obs[right],(t-times[left])/dt)
        if point is None:
            # Carry a recently anchored group only while two of the same local IDs
            # are still observed and remain together after camera compensation.
            if left is not None and blocks[left]==blocks[i] and t-times[left]<=.30:
                x,y,h=obs[left]
                ids=[k for k,p in people[left].items() if k in people[i] and
                     math.dist((x+offsets[left][0],y+offsets[left][1]),p[:2])<=1.5*h]
                group=[(people[i][k][0]-offsets[i][0],people[i][k][1]-offsets[i][1]) for k in ids]
                if len(group)>=2 and max(math.dist(q,(x,y)) for q in group)<=2*h:
                    point=(median(q[0] for q in group),median(q[1] for q in group),h)
        if point is None:
            regions.append(None)
            continue
        x,y,h=point
        # Use a short corridor towards the next observed reception, with a limited
        # rear margin for the players still challenging after the ball is released.
        ahead=bisect_left(good,i+1)
        rx,ry=1.65*h,.85*h
        if ahead<len(good):
            j=good[ahead]
            u,v,_=obs[j]
            if blocks[j]==blocks[i] and times[j]-t<=.35 and math.dist((x,y),(u,v))<=3*h:
                rx+=abs(x-u)/2
                ry+=abs(y-v)/2
                x,y=(x+u)/2,(y+v)/2
        regions.append((blocks[i],(x+offsets[i][0],y+offsets[i][1],rx,ry,h)))
    return regions


def inside(p,region):
    x,y,rx,ry=region[:4]
    if len(region)==5:
        # A close-up thrower can span most of the screen; distant small players
        # in that projection must not all enter local pairing.
        if not .5*region[4]<=p[2]<=2*region[4]:
            return False
        rx,ry=min(rx,2*p[2]),min(ry,1.2*p[2])
    return ((p[0]-x)/rx)**2+((p[1]-y)/ry)**2<=1


def event_rows(frames,regions):
    events=[]
    evidence=[]
    counts=dict.fromkeys(config["methods"],0)
    scope=lambda item: None if item[1] is None else (item[0]["segmentId"],item[1][0])
    for key,items in groupby(zip(frames,regions,strict=True),scope):
        if key is None:
            continue
        filtered=[]
        for f,(_,region) in items:
            if region is None:
                filtered.append(f)
            else:
                coords=feet(f)
                filtered.append(dict(f,tracks=[p for p in f["tracks"] if p["trackKey"] in coords and
                                               inside(coords[p["trackKey"]],region)]))
        methods=score(filtered,config)["methods"]
        for method,found in methods.items():
            counts[method]+=len(found)
        for e in methods["combined"]:
            events.append(e)
            evidence.append(dict(id=e["eventId"],pts=e["peakSourcePts"],timeBase=e["sourceTimeBase"],
                                 score=e["candidateScore"],pair=e["peakEvidence"]["pairTrackKeys"],
                                 components=e["peakEvidence"]["scoreComponents"]["combined"],episodes=e["pairEpisodes"]))
    return [(e["eventId"],e["startTimeMs"]/1000-clips["before_ms"]/1000,e["peakTimeMs"]/1000,
             e["endTimeMs"]/1000+clips["after_ms"]/1000) for e in events],evidence,counts


def ranges(frames,regions,lo,hi):
    times=[f["timeMs"]/1000 for f in frames]+[hi]
    return union([(lo,times[0])] * (times[0]>lo)+[(times[i],times[i+1]) for i,r in enumerate(regions) if r is None])


def length(intervals):
    return sum(b-a for a,b in union(intervals))


def analyze(sample,region_status,region_builder=auto_regions):
    mid=sample["match"]
    pid=mid+"-P001"
    lo,hi=sample["start"],sample["end"]
    part=store/runs[mid]/pid
    frames=[]
    for f in rows(part/"tracks.jsonl"):
        t=f["timeMs"]/1000
        if t>=hi: break
        if t>=lo: frames.append(f)
    assert frames and len({f["segmentId"] for f in frames})==1
    tb=Fraction(frames[0]["sourceTimeBase"])
    def at(p): return float(p["sourcePts"]*tb)
    state=read(ROOT/"storage/annotations/full-match/INITIAL"/("owner-"+mid+".json"))
    covered=union([(max(lo,float(a*tb)),min(hi,float(b*tb))) for r in state["coverage"]
                   if r["partId"]==pid and r["timeBase"]==str(tb) for a,b in [r["range"]] if a*tb<hi and b*tb>lo])
    assert abs(length(covered)-(hi-lo))<.001
    initial=[e for e in latest(state) if e["visibility"]=="VISIBLE_CONTACT" and e["firstContact"]["partId"]==pid
             and lo<=at(e["firstContact"])<hi]
    baseline=[]
    for row in rows(part/"combined.jsonl"):
        w,c=row["window"],row["candidate"]
        a,b=at(w["start"]),at(w["end"])
        if a<hi and b>lo:baseline.append((c["eventId"],a,c["peakTimeMs"]/1000,b))
    balls={r["sourcePts"]:r for r in rows(store/sample["football"]) if lo<=at(r)<hi}
    assert len(balls)==len(frames)
    result={}
    plans={"A-cache":None,"A-local":[(0,None)]*len(frames)}
    if "runs" in sample:
        plans[region_status]=[manual_region(sample,f["timeMs"]/1000) for f in frames]
    plans["D2"]=region_builder(frames,balls)
    for name,regions in plans.items():
        events,evidence,method_counts=(baseline,[],{}) if regions is None else event_rows(frames,regions)
        unknown=ranges(frames,regions,lo,hi) if name in (region_status,"D2") else []
        windows=union([(max(lo,a),min(hi,b)) for _,a,t,b in events])
        retained=[];complete=[]
        for e in initial:
            near=[r for r in events if abs(r[2]-at(e["firstContact"]))<=2]
            if near: retained.append(e["id"])
            if any(max(lo,a)<=at(e["start"]) and min(hi,b)>=at(e["end"]) for _,a,t,b in near):
                complete.append(e["id"])
        result[name]=dict(peaks=sum(lo<=t<hi for _,a,t,b in events),windows=len(events),
                          watch=length(windows),unknown=unknown,unknownSeconds=length(unknown),
                          watchWithUnknown=length(windows+unknown),initial=len(initial),near=retained,
                          complete=complete,missed=[e["id"] for e in initial if e["id"] not in retained],
                          unknownAtContact=sum(any(a<=at(e["firstContact"])<b for a,b in unknown) for e in initial),
                          sourceEvents=events,evidence=evidence,methodCounts=method_counts,
                          regionTrace=[(f["sourcePts"],r) for f,r in zip(frames,regions)]
                                      if name in (region_status,"D2") else [])
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    study=read(ROOT/"config/ball-region-pilot.dev.json")
    status="D1" if study["status"]=="HUMAN_REVIEWED" else "REGION_PREVIEW"
    result={s["case"]:analyze(s,status) for s in study["samples"]}
    for s in read(store/"v30-11b-continuous/summary.json")["samples"]:
        mid=s["partId"].rsplit("-P",1)[0]
        result["continuous-"+mid]=analyze(dict(match=mid,start=s["start"],end=s["end"],
            football="v30-11b-continuous/"+s["sample"]+".jsonl"),status)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x",encoding="utf8") as f:
        json.dump(result,f,indent=2)
    for case,methods in result.items():
        for method,r in methods.items():
            print(case,method,r["peaks"],round(r["watch"],2),round(r["unknownSeconds"],2),
                  round(r["watchWithUnknown"],2),len(r["near"]),r["initial"],len(r["complete"]))
