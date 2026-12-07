"""Offline near-region processes over the original A supports."""
import argparse
from collections import Counter, defaultdict
import hashlib
import importlib
from fractions import Fraction
from pathlib import Path
from statistics import mean, median
import time

pilot = importlib.import_module("v34-03b-2b")
s, h, base = pilot.s, pilot.h, pilot.base
root = base.STORE
OUT = root/"v34-05a-2"
FULL = root/"v34-05a-full-74AA"
MOTION = ("closingSpeedHeightPerSecond", "relativeVelocityChangeHeightPerSecond")
BAD = {"SMALL_BOX", "LOW_CONFIDENCE_FOR_MOTION", "FILTER_DETECTION_DISAGREEMENT",
       "SUSPECTED_ID_OR_POSITION_JUMP", "SCALE_JUMP", "OBSERVATION_GAP",
       "PERSPECTIVE_SCALE_MISMATCH", "POSSIBLE_DUPLICATE_PERSON_TRACKS"}


def region_at(region, pts, points):
    if not region or not region["startPts"]<=pts<region["endPts"] or any(
            not (0<=x<=1 and 0<=y<=1) for x,y in points):
        return "UNKNOWN"
    def inside(rect, point):
        x,y=point
        return rect[0]<=x<=rect[2] and rect[1]<=y<=rect[3]
    if region.get("outside") and any(inside(region["outside"],p) for p in points):
        return "UNKNOWN"
    count=sum(inside(region["near"],p) for p in points)
    return ("OTHER_PLAY","BOUNDARY","NEAR_PLAY")[count]


def trigger(hit, rules):
    return hit["region"]=="NEAR_PLAY" and hit["score"]>=rules["triggerScore"]


def source_rows(path):
    for row in s.pipeline.rows(path):
        event=row["candidate"]
        bounds=(row["startPts"],row["endPts"]) if "startPts" in row else tuple(
            row["window"][edge]["sourcePts"] for edge in ("start","end"))
        yield event["eventId"], dict(event=event,window=bounds)


def replay(path, originals, cfg, rules, region, observe_support=None, retain_frame=None):
    wanted=defaultdict(lambda:defaultdict(list))
    maxima={}
    for key,content in originals.items():
        for i,ep in enumerate(content["event"]["pairEpisodes"]):
            uid=(key,i)
            maxima[uid]=dict(count=0,peak=0,near=None,unknown=False,unknownHigh=False,inScope=False)
            for span in ep["evidenceIntervals"]:
                for j in range(span["startFrameIndex"],span["endFrameIndex"]+1):
                    wanted[j][tuple(ep["pairTrackKeys"])].append(uid)
    engine=h.features.FeatureStream(cfg)
    hits=[]; frames=[]
    enabled=cfg["methods"]["combined"]
    for frame in s.pipeline.rows(path):
        i,pts=frame["frameIndex"],frame["sourcePts"]
        current=region(pts) if callable(region) else region
        in_scope=bool(current and current["startPts"]<=pts<current["endPts"])
        if in_scope:
            (retain_frame or frames.append)(frame)
        pairs=wanted.pop(i,{})
        w,ht=frame["width"],frame["height"]
        tracked={t["trackKey"]:t for t in frame["tracks"]} if pairs else {}
        for row in engine.process(frame):
            pair=tuple(row["pairTrackKeys"])
            if pair not in pairs:
                continue
            value,_=h.features._score(row,cfg,enabled)
            assert value+1e-12>=cfg["scoring"]["minimum_score"]
            points=[(x/w,y/ht) for x,y in row["points"]]
            kind=region_at(current,pts,points)
            if observe_support is not None:
                observe_support(pairs[pair], in_scope, kind)
            good=not BAD.intersection(row["qualityFlags"]) and all(
                tracked[k].get("detectionBbox") and tracked[k].get("detectionIndex") is not None for k in pair)
            for uid in pairs[pair]:
                m=maxima[uid]
                m["count"]+=1
                m["peak"]=max(value,m["peak"])
                m["inScope"]|=in_scope
                if kind=="UNKNOWN":
                    m["unknown"]=True
                    m["unknownHigh"]|=value>=rules["triggerScore"]
                if good and kind=="NEAR_PLAY":
                    m["near"]=max(value,m["near"] or 0)
                if in_scope and good and value>=rules["maintainScore"]:
                    hits.append(dict(uid=uid,pair=pair,i=i,pts=pts,region=kind,score=value,points=points,
                        minHeight=min((tracked[k]["y2"]-tracked[k]["y1"])/ht for k in pair),
                        **{k:row[k] for k in MOTION}))
    assert not wanted
    for key,content in originals.items():
        ms=[maxima[(key,i)] for i in range(len(content["event"]["pairEpisodes"]))]
        assert all(m["count"]==ep["supportFrames"] for m,ep in zip(ms,content["event"]["pairEpisodes"],strict=True))
        assert abs(max(m["peak"] for m in ms)-content["event"]["candidateScore"])<1e-10
    return maxima, hits, frames


def distance_step(obs, i, pair):
    if i not in obs.frames or i-1 not in obs.frames:
        return None
    prev=obs.frames[i-1]
    item=obs.supported_pair(i,pair,prev)
    return item[1] if item else None


def relation(obs, old, new):
    pair=old["pair"]
    same=pair==new["pair"]
    common=set(pair)&set(new["pair"])
    if not common:
        return None
    start,stop=old["i"],new["i"]
    cfg=obs.config
    near=cfg["scoring"]["near_distance"]
    gap=(obs.frames[stop]["timeMs"]-obs.frames[start]["timeMs"])
    if not same and (len(common)!=1 or new["region"]!="NEAR_PLAY" or
                     not 0<gap<=cfg["merging"]["shared_anchor_gap_ms"]):
        return None
    onset=None
    for i in range(start+1,stop+1):
        distance=distance_step(obs,i,pair)
        if distance is None or (not same and distance>near):
            return None
        onset,done=pilot.sustained_separation(onset,obs.frames[i]["timeMs"],distance,near,cfg["motion"]["window_ms"])
        if done:
            return None
    if not same:
        distance=distance_step(obs,stop,new["pair"])
        if distance is None or distance>near:
            return None
    return "same_pair" if same else "active_actor_handoff"


def end_check(obs,last,media_end):
    cfg=obs.config
    onset=None
    last_index=obs.last_index if hasattr(obs,"last_index") else max(obs.frames)
    for i in range(last["i"]+1,last_index+1):
        if obs.frames[i]["sourcePts"]>=media_end:
            return "UNKNOWN_W0_END", None
        distance=distance_step(obs,i,last["pair"])
        if distance is None:
            return "UNKNOWN_OBSERVATION", None
        now=obs.frames[i]
        previous=onset
        onset,done=pilot.sustained_separation(onset,now["timeMs"],distance,cfg["scoring"]["near_distance"],
                                             cfg["motion"]["window_ms"])
        if onset is not None and previous is None:
            onset_pts=now["sourcePts"]
        if done:
            return "SUSTAINED_SEPARATION", onset_pts
    return "UNKNOWN_SCOPE_END", None


def organize(hits, obs, originals, rules):
    processes=[]
    last_by_actor=defaultdict(set)
    for hit in sorted(hits,key=lambda r:(r["i"],not trigger(r,rules),-r["score"],r["uid"])):
        if hit["score"]<rules["maintainScore"]:
            continue
        indices=set().union(*(last_by_actor[k] for k in hit["pair"]))
        linked=[(i,relation(obs,processes[i]["accepted"][-1],hit)) for i in sorted(indices)]
        live=[(i,r) for i,r in linked if r]
        same=[(i,r) for i,r in live if r=="same_pair"]
        choices=same or live
        if len(choices)==1:
            i,why=choices[0]
            p=processes[i]
            last=p["accepted"][-1]
            if last["uid"]!=hit["uid"]:
                p["links"].append(dict(fromEpisode=last["uid"],toEpisode=hit["uid"],fromPts=last["pts"],toPts=hit["pts"],
                                       reason=why,fromPair=last["pair"],toPair=hit["pair"]))
            for k in last["pair"]:
                last_by_actor[k].discard(i)
        elif trigger(hit,rules):
            i=len(processes)
            p=dict(id=i+1,seed=hit,accepted=[],links=[],ambiguousStart=len(choices)>1)
            processes.append(p)
        else:
            continue
        p["accepted"].append(hit)
        for k in hit["pair"]:
            last_by_actor[k].add(i)
    for p in processes:
        ids=sorted({r["uid"][0] for r in p["accepted"]})
        p["candidateIds"]=ids
        p["episodes"]=sorted({r["uid"] for r in p["accepted"]})
        p["participants"]=sorted({k for r in p["accepted"] for k in r["pair"]})
        p["peak"]=max((r for r in p["accepted"] if trigger(r,rules)),key=lambda r:r["score"])
        windows=[originals[k]["window"] for k in ids]
        p["window"]=min(a for a,b in windows),max(b for a,b in windows)
        p["endReason"],p["endPts"]=end_check(obs,p["accepted"][-1],p["window"][1])
        p["bridgedPts"]=p["window"][1]-p["window"][0]-s.interval_union(windows)
    return processes


def media(windows, bounds, tb):
    lengths=[(z-a)*tb for a,z in windows]
    lo,hi=bounds
    pts=s.interval_union((max(lo,a),min(hi,z)) for a,z in windows if max(lo,a)<min(hi,z))
    return dict(entries=len(windows),watch=float(pts*tb),ratio=pts/(hi-lo),
                durations=[float(f(lengths)) for f in (mean,median,max)] if lengths else None)


def events_for(processes,unknown,originals,source_cases,samples,tb):
    output=[]
    for n,case in source_cases:
        a,z,anchor=(int(case[k]) for k in ("startPts","endPts","firstContactPts")) if case["firstContactPts"] else (
            int(case["startPts"]),int(case["endPts"]),int(case["startPts"]))
        refs={(r["sourcePts"],tuple(r["pair"])) for r in samples if r["caseId"]==case["caseId"] and "pair" in r}
        matches=[p for p in processes if any((r["pts"],r["pair"]) in refs for r in p["accepted"])]
        fallback=h.event_coverage([h.Window(*originals[k]["window"],(dict(candidate=originals[k]["event"]),)) for k in unknown],
                                  case,[r for r in samples if r["caseId"]==case["caseId"]],tb)
        output.append(dict(event=n,visibility=case["visibility"],anchor=anchor,
            near=any(abs(p["peak"]["pts"]-anchor)*tb<=2 for p in processes),
            complete=any(p["window"][0]<=a<=z<=p["window"][1] for p in processes),
            samePair=bool(matches),samePairComplete=any(p["window"][0]<=a<=z<=p["window"][1] for p in matches),
            anchorSupport=sum(any(r["pts"]==anchor for r in p["accepted"]) for p in processes),
            unknown=fallback))
    return output


def development_comparison(results):
    original=base.read(root/"v34-03b-2a/owner-roi-followup/full-event-evidence.json")
    observed={e["event"]: e for r in results for e in r["events"]}
    assert len(observed)==len(original)==32
    rows=[]
    for prior in original:
        e=observed[prior["event"]]
        fields=tuple(prior["original"])
        strict={k:e[k] for k in fields}
        fallback={k:e[k] or e["unknown"][k] for k in fields}
        rows.append(dict(event=e["event"],visibility=e["visibility"],P0=prior["original"],P1=prior["priority"],
                         selected=strict,unknown=e["unknown"],withFallback=fallback,
                         lostFromP1=[k for k in fields if prior["priority"][k] and not fallback[k]]))
    return rows


def run(out, group):
    out.mkdir(parents=True,exist_ok=True)
    target=out/group
    target.mkdir()
    hist=base.read(FULL/"score/summary.json")
    cfg=base.read(s.SETTINGS/"contact-candidates.json")
    assert s.contact.four_methods(cfg)==hist["contact"]
    rules=base.read(s.SETTINGS/"contact-joint.052.dev.json")
    archive=base.read(root/"v34-03b-2a/owner-roi-followup/summary.json")
    scoping={r["clip"]:r for r in archive}
    all_cases=list(enumerate(base.rows(root/"mde-01a/mde01a-32events-index.csv"),1))
    metas=base.read(root/"v34-03b/index.json")
    full=group=="full"
    if full:
        meta=base.read(FULL/"run-config.json")["source"]
        metas=[dict(meta,name="74AA-check")]
    results=[]
    start=time.perf_counter()
    for meta in metas:
        name=meta["name"]
        folder=FULL/meta["partId"] if full else s.OUT/"D2/association"/name
        source=FULL/"score/combined" if full else folder
        originals=dict(source_rows(source/"combined.jsonl"))
        bounds=(meta["startPts"],meta["endPts"])
        tb=Fraction(meta["timeBase"])
        region=None
        if name in scoping:
            path=root/"v34-03b-2a"/f"{name}-owner-roi.json"
            assert hashlib.sha256(path.read_bytes()).hexdigest()==scoping[name]["sha256"]
            region=base.read(path)["region"]
        maxima,hits,frames=replay(folder/"tracks.jsonl",originals,cfg,rules,region)
        processes=organize(hits,h.Observations(frames,cfg),originals,rules) if frames else []
        admitted={u for p in processes for u in p["episodes"]}
        used={k for k,i in admitted}
        unknown={k for (k,i),m in maxima.items() if m["unknown"]}-used
        qualified={u for u,m in maxima.items() if m["near"] is not None}
        base_level={u for u in qualified if maxima[u]["near"]>=rules["maintainScore"]}
        seeded={u for u in qualified if maxima[u]["near"]>=rules["triggerScore"]}
        summarize=lambda ids: dict(episodes=len(ids),entries=len({k for k,i in ids}))
        windows=[p["window"] for p in processes]
        back=[originals[k]["window"] for k in sorted(unknown)]
        stages=dict(original=summarize(maxima),inRoi=summarize([u for u,m in maxima.items() if m["inScope"]]),
                    near=summarize(qualified),base=summarize(base_level),
                    trigger=summarize(seeded),admitted=summarize(admitted))
        if full:
            # Cold-start 01D Track IDs cannot be used as 05A identity references.
            cases=[(n,c) for n,c in all_cases if c["partId"]==meta["partId"]]
            samples=[]
        else:
            cases=[(n,c) for n,c in all_cases if c["caseId"].rsplit("-",1)[0]==name]
            samples=base.read(folder/"summary.json")["samples"]
        ev=events_for(processes,unknown,originals,cases,samples,tb)
        bs=[content["window"] for content in originals.values()]
        score=dict(clip=name,stages=stages,
            baseline=media(bs,bounds,tb),
            selected=media(windows,bounds,tb),unknown=media(back,bounds,tb),
            fallback=media(windows+back,bounds,tb),unknownHigh=len({k for (k,i),m in maxima.items() if m["unknownHigh"] and k in unknown}),
            links=sum(len(p["links"]) for p in processes),merged=sum(len(p["candidateIds"])>1 for p in processes),
            multiplayer=sum(len(p["participants"])>2 for p in processes),
            addedSeconds=float(sum(p["bridgedPts"] for p in processes)*tb),
            endReasons=dict(Counter(p["endReason"] for p in processes)),events=ev)
        if region:
            rb=(region["startPts"],region["endPts"])
            score["roi"]=dict(seconds=float((rb[1]-rb[0])*tb),
                              selected=media(windows,rb,tb),unknown=media(back,rb,tb),
                              fallback=media(windows+back,rb,tb))
        base.write(target/f"{name}-processes.json",processes)
        base.write(target/f"{name}-episodes.json",[
            dict(uid=u,**m,admitted=u in admitted) for u,m in maxima.items()])
        base.write(target/f"{name}-unknown.json",sorted(unknown))
        results.append(score)
        print(name,stages,score["selected"],flush=True)
    base.write(target/"summary.json",dict(config=rules,A=cfg,results=results,seconds=time.perf_counter()-start))
    if not full:
        base.write(target/"event-comparison.json",development_comparison(results))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group",choices=("development","full"))
    parser.add_argument("--out",type=Path,default=OUT)
    args=parser.parse_args()
    run(args.out,args.group)
