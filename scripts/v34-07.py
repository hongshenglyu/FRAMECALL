"""Offline V3.4-07 scale gate over original A support and frozen episode organization."""
import argparse
from collections import defaultdict, Counter, deque
from fractions import Fraction
import importlib
import math
from pathlib import Path
from statistics import median
import time

j=importlib.import_module("v34-05a-2")
q=importlib.import_module("v34-06b-3")
b,root=j.base,j.root
OUT=root/"v34-07"
A=j.s.contact.four_methods(b.read(j.s.SETTINGS/"contact-candidates.json"))
RULES=b.read(j.s.SETTINGS/"contact-joint.052.dev.json")
WINDOW=Fraction(3,2)
MIN_SPAN=Fraction(1,5)
SEED=3407


def percentile(values, f):
    x=sorted(values)
    at=(len(x)-1)*f
    i=int(at)
    return x[i]+(x[math.ceil(at)]-x[i])*(at-i)


def frames_with_scale(path):
    stream=j.h.features.FeatureStream(A)
    blocks=defaultdict(deque)
    frames=deque()
    last_real={}
    window=span=0

    def ready():
        f,t,current=frames.popleft()
        references={}
        for key,block in current.items():
            if block is None:
                references[key]=None
                continue
            values=blocks[block]
            while values and values[0][0]<t-window:
                values.popleft()
            relevant=[(ts,z,x,y) for ts,z,x,y in values if ts<=t+window]
            if len(relevant)<5 or relevant[-1][0]-relevant[0][0]<span:
                references[key]=None
                continue
            _,heights,xs,ys=zip(*relevant)
            size=percentile(heights,.85)
            references[key]=(size, math.hypot(max(xs)-min(xs),max(ys)-min(ys))<=.25*size)
        for block,values in list(blocks.items()):
            if values[-1][0]<t-window:
                del blocks[block]
        return f,references

    for f in j.s.pipeline.rows(path):
        scope=(f["partId"],f["segmentId"],f["sourceTimeBase"])
        if scope!=stream.scope:
            while frames:
                yield ready()
            blocks.clear()
            last_real.clear()
            stream.tracks.clear()
            stream.scope=scope
            tb=Fraction(f["sourceTimeBase"])
            window=math.floor(WINDOW/tb)
            span=math.ceil(MIN_SPAN/tb)
        t=f["sourcePts"]
        current={}
        while frames and frames[0][1]+window<t:
            yield ready()
        for track in f["tracks"]:
            state=stream._track(f,track)
            box=track.get("detectionBbox")
            block=None
            if state["eligible"] and box and track.get("detectionIndex") is not None:
                x,y,xx,yy=box
                if xx>x and yy>y:
                    key=track["trackKey"]
                    last,begin=last_real.get(key,(-2,-1))
                    i=f["frameIndex"]
                    block=(state["block"],begin if last==i-1 else i)
                    last_real[key]=(i,block[1])
                    blocks[block].append((t,max(xx-x,yy-y)/f["height"],(x+xx)/2/f["height"],yy/f["height"]))
            current[track["trackKey"]]=block
        frames.append((f,t,current))
    while frames:
        yield ready()


def supported_intervals(originals):
    starts=defaultdict(list)
    for key,content in originals.items():
        for i,ep in enumerate(content["event"]["pairEpisodes"]):
            for span in ep["evidenceIntervals"]:
                starts[span["startFrameIndex"]].append((tuple(ep["pairTrackKeys"]),(key,i),span["endFrameIndex"]))
    return starts


def evidence(path, originals, retain=None, check=None):
    starts=supported_intervals(originals)
    active=defaultdict(list)
    maxima=defaultdict(lambda:[0,0.])
    stream=j.h.features.FeatureStream(A)
    for frame,refs in frames_with_scale(path):
        if check:
            check()
        index=frame["frameIndex"]
        for pair,uid,last in starts.pop(index,()):
            active[pair].append((uid,last))
        active={p:[(u,z) for u,z in records if z>=index] for p,records in active.items()}
        active=defaultdict(list,{p:records for p,records in active.items() if records})
        if retain:
            retain(frame)
        tracks={t["trackKey"]:t for t in frame["tracks"]}
        scene=[v[0] for v in refs.values() if v]
        med=median(scene) if len(scene)>=5 else None
        for row in stream.process(frame):
            pair=tuple(row["pairTrackKeys"])
            if pair not in active:
                continue
            a,_=j.h.features._score(row,A,A["methods"]["combined"])
            assert a+1e-12>=A["scoring"]["minimum_score"]
            good=not j.BAD.intersection(row["qualityFlags"]) and all(
                tracks[k].get("detectionBbox") and tracks[k].get("detectionIndex") is not None for k in pair)
            feet=[(x/frame["width"],y/frame["height"]) for x,y in row["points"]]
            values=[refs[k] for k in pair]
            size=tuple(sorted(v[0] for v in values)) if all(values) else None
            risk=set()
            for v,(x,y) in zip(values,feet,strict=True):
                if v and med and v[0]>2.2*med:
                    risk.add("oversize")
                if v and v[1] and (y>=.97 or x<=.035 or x>=.965):
                    risk.add("edge_low_activity")
            for uid,_ in active[pair]:
                m=maxima[uid]
                m[0]+=1
                m[1]=max(m[1],a)
                yield dict(uid=uid,pair=pair,i=index,pts=frame["sourcePts"],score=a,points=feet,
                           minHeight=min((tracks[k]["y2"]-tracks[k]["y1"])/frame["height"] for k in pair),
                           **{k:row[k] for k in j.MOTION}),good,size,sorted(risk),sum(v is None for v in values)
    assert not starts
    for key,value in originals.items():
        scores=[]
        for i,ep in enumerate(value["event"]["pairEpisodes"]):
            n,a=maxima[key,i]
            assert n==ep["supportFrames"], (key,i,n,ep["supportFrames"])
            scores.append(a)
        assert abs(max(scores)-value["event"]["candidateScore"])<1e-10


def describe(samples):
    return dict(supports=len(samples),unknown=sum(x is None for x in samples),
        **{k:[round(percentile(v,f),5) for f in (.10,.25,.50,.75,.90)] if v else None
           for k,v in zip(("min","max","ratio"),[[x[i] for x in samples if x] for i in range(3)])})


def calibrate(out):
    results, near, flags={},[],Counter()
    for packet in b.read(q.out/"roi-reference/frozen-roi.json")["confirmed"]:
        name=packet["label"]
        folder=j.s.OUT/"D2/association"/name
        r=packet["roi"]["region"]
        samples=defaultdict(list)
        for hit,good,size,risk,_ in evidence(folder/"tracks.jsonl",dict(j.source_rows(folder/"combined.jsonl"))):
            region=j.region_at(r,hit["pts"],hit["points"])
            if region=="UNKNOWN":
                continue
            values=(*size,size[0]/size[1]) if size else None
            samples[region].append(values)
            flags.update((region,k) for k in risk)
            if good and values and region=="NEAR_PLAY":
                near.append(values)
        results[name]={k:describe(v) for k,v in samples.items()}
    result=dict(calibration=results,risk={f"{a}:{z}":n for (a,z),n in flags.items()},
                reliableNear=describe(near),sampleSeed=SEED,
                configs={f"V{i}":dict(minSize=percentile([x[0] for x in near],f),
                                      minRatio=percentile([x[2] for x in near],.10))
                         for i,f in enumerate((.25,.50),1)})
    if (out/"frozen.json").exists():
        assert result==b.read(out/"frozen.json")
    else:
        b.write(out/"frozen.json",result)
    print(result,flush=True)


def outcome(size, config):
    if size is None:
        return "missing_scale"
    if size[0]<config["minSize"]:
        return "small"
    if size[0]/size[1]<config["minRatio"]:
        return "ratio"
    return "pass"


def selection_hit(hit, good, size, config):
    if not good or size is None or hit["score"]<RULES["maintainScore"]:
        return None
    return dict(hit,region="NEAR_PLAY" if outcome(size,config)=="pass" else "OTHER_PLAY")


def select_v1(path, originals, config, check=None):
    from roi_intervals import ObservationFile
    with ObservationFile(A,j.h.usable,j.h.Observations) as obs:
        hits=[]
        unknown=set()
        for hit,good,size,_,missing in evidence(path,originals,obs.put,check):
            if missing:
                unknown.add(hit["uid"][0])
            accepted=selection_hit(hit,good,size,config)
            if accepted:
                hits.append(accepted)
        processes=j.organize(hits,obs,originals,RULES)
    return processes,sorted(unknown-{key for p in processes for key in p["candidateIds"]})


def score_part(folder, score, target, configs):
    from roi_intervals import ObservationFile
    begun=time.perf_counter()
    assert b.read(score/"summary.json")["contact"]==A
    segments=b.read(folder/"segments.json")
    assert len(segments)==1
    seg=segments[0]
    tb=Fraction(seg["timeBase"])
    bounds=(seg["sourceStartPts"],seg["sourceEndPts"])
    part=folder.name
    originals=dict(j.source_rows(score/"combined/combined.jsonl"))
    originals_w={k:x["window"] for k,x in originals.items()}
    frames=0
    hits={k:[] for k in configs}
    unknown=set()
    stage={k:defaultdict(set) for k in configs}
    counts={k:Counter() for k in configs}
    peaks=defaultdict(dict)
    with ObservationFile(A,j.h.usable,j.h.Observations) as obs:
        def retain(frame):
            nonlocal frames
            frames+=1
            obs.put(frame)
        for hit,good,size,risk,missing in evidence(folder/"tracks.jsonl",originals,retain):
            uid=hit["uid"]
            if missing:
                unknown.add(uid[0])
            for tag,config in configs.items():
                key=outcome(size,config)
                counts[tag].update([key]+risk)
                stage[tag][key].add(uid)
                if not good:
                    stage[tag]["poor_quality"].add(uid)
                accepted=selection_hit(hit,good,size,config)
                if not accepted:
                    continue
                hits[tag].append(accepted)
                if key=="pass" and hit["score"]>=RULES["triggerScore"]:
                    stage[tag]["seed"].add(uid)
            if hit["score"]>peaks[uid[0]].get("score",-1):
                peaks[uid[0]]=dict(pts=hit["pts"],size=size,score=hit["score"],good=good)
        assert frames==b.read(score/"combined/scoring.json")["statistics"]["frames"]
        result=dict(part=part,frames=frames,segment=seg,seconds=float((bounds[1]-bounds[0])*tb),
                    baseline=j.media(list(originals_w.values()),bounds,tb),
                    episodes=sum(len(x["event"]["pairEpisodes"]) for x in originals.values()),variants={})
        for tag in configs:
            processes=j.organize(hits.pop(tag),obs,originals,RULES)
            used={i for p in processes for i in p["candidateIds"]}
            un=sorted(unknown-used)
            windows=[p["window"] for p in processes]
            back=[originals_w[i] for i in un]
            groups=q.play_groups(processes,originals,part)
            tallies={k:dict(episodes=len(v),entries=len({u[0] for u in v})) for k,v in stage[tag].items()}
            result["variants"][tag]=dict(selected=j.media(windows,bounds,tb),unknown=j.media(back,bounds,tb),
                fallback=j.media(windows+back,bounds,tb),playback=len(groups),sourceEntries=len(used),
                selectedEpisodes=len({tuple(u) for p in processes for u in p["episodes"]}),
                stages=tallies,supportFrames=counts[tag],lengths=[float((z-a)*tb) for a,z in windows])
            b.write(target/f"{part}-{tag}.json",dict(processes=processes,playback=groups,unknown=un))
            del processes
    b.write(target/f"{part}-peaks.json",peaks)
    result["elapsed"]=time.perf_counter()-begun
    b.write(target/f"{part}-summary.json",result)
    print(part,result["elapsed"],{k:(v["selected"]["entries"],v["selected"]["watch"],v["unknown"]["entries"])
                                  for k,v in result["variants"].items()},flush=True)


def run(out, match=None):
    configs=b.read(out/"frozen.json")["configs"]
    assert configs==b.read(j.s.SETTINGS/"contact-visibility.07.dev.json")
    for short,(path,mid) in q.runs.items():
        if match and short!=match:
            continue
        src=root/path
        target=out/short
        target.mkdir(exist_ok=True)
        scores=[src/"score"] if (src/"score").exists() else sorted(src.glob(f"{mid}-P*/score"))
        for score in scores:
            [folder]=[p.parent for p in score.parent.glob("*/segments.json")]
            if not (target/f"{folder.name}-summary.json").exists():
                score_part(folder,score,target,configs)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,default=OUT)
    p.add_argument("stage",choices=("calibrate","run"))
    p.add_argument("--match",choices=tuple(q.runs))
    a=p.parse_args()
    a.out.mkdir(parents=True,exist_ok=True)
    if a.stage=="calibrate":
        calibrate(a.out)
    else:
        run(a.out,a.match)
