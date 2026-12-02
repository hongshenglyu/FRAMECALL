"""Offline V3.2-01 diagnostics on fixed P001 development intervals."""
import argparse
from bisect import bisect_left
from collections import Counter
import csv
from fractions import Fraction
import json
import math
from pathlib import Path
from runpy import run_path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
pilot = run_path(str(ROOT / "scripts/probe-ball-led-contact.py"))
STORE = pilot["store"]
FOLDERS = ("v30-11b-960", "v30-11b-continuous", "v31-football-throw", "v32-extra")
EXTRA = (("74AA",301,307),("74AA",324,330),("74AA",793,802),
         ("0587",172,178),("0587",668,675),("152F",450,460),("152F",745,750))
CHECK = {("74AA",793), ("0587",668), ("152F",450)}


def load_windows(only=None):
    windows = {}
    for folder in FOLDERS:
        summary = pilot["read"](STORE / folder / "summary.json")
        assert (summary["weightsSha256"],summary["classId"],summary["imgsz"],summary["conf"]) == (
            "f59b3d833e2ff32e194b5bb8e08d211dc7c5bdf144b90d2c8412c47ccfc83b36",32,960,.10)
        for spec in summary["samples"]:
            mid, part = spec["partId"].rsplit("-",1)
            assert mid in pilot["runs"] and part == "P001"
            short = mid.split("-")[1][:4]
            lo, hi = int(spec["start"]), int(spec["end"])
            if folder == "v32-extra":
                assert (short,lo,hi) in EXTRA
            if only is not None and (short,lo) not in only:
                continue
            assert (short,lo) not in windows
            ball = list(pilot["rows"](STORE / folder / (spec["sample"] + ".jsonl")))
            windows[(short,lo)] = dict(mid=mid, part=spec["partId"], lo=lo, hi=hi,
                folder=folder, frames=[], ball=ball)
    for mid, cache in pilot["runs"].items():
        group = [w for w in windows.values() if w["mid"]==mid]
        if not group:
            continue
        end = max(w["hi"] for w in group)
        for frame in pilot["rows"](STORE / cache / group[0]["part"] / "tracks.jsonl"):
            t = frame["timeMs"]/1000
            if t >= end:
                break
            for w in group:
                if w["lo"] <= t < w["hi"]:
                    w["frames"].append(frame)
        for w in group:
            assert w["frames"] and len(w["frames"])==len(w["ball"])
            for f,b in zip(w["frames"],w["ball"],strict=True):
                assert all(f[k]==b[k] for k in ("sourcePts","sourceTimeBase","partId","matchId","segmentId","frameIndex"))
                assert abs(f["timeMs"]-1000*f["sourcePts"]*float(Fraction(f["sourceTimeBase"])))<.001
    return windows


def position_rows(frames):
    """Foot positions in a common image coordinate system within each shot."""
    rows, blocks, ages = [], [], []
    prev = {}
    offset = (0.,0.)
    block = 0
    for i,f in enumerate(frames):
        raw = {p["trackId"]: ((p["x1"]+p["x2"])/2,p["y2"],p["y2"]-p["y1"])
               for p in f["tracks"] if p["confidence"]>=.20 and p["y2"]-p["y1"]>=12}
        shared = raw.keys() & prev.keys()
        if (len(shared)<3 or f["frameIndex"]!=frames[i-1]["frameIndex"]+1 or
                f["timeMs"]-frames[i-1]["timeMs"]>160 or f["segmentId"]!=frames[i-1]["segmentId"]):
            block += 1
            offset = (0.,0.)
        else:
            offset = tuple(offset[a]+median(raw[k][a]-prev[k][a] for k in shared) for a in (0,1))
        row = {k:(x-offset[0],y-offset[1],h) for k,(x,y,h) in raw.items()}
        age = {}
        for key,p in row.items():
            old = rows[-1][0].get(key) if rows and blocks[-1]==block else None
            consistent = old and .65<=p[2]/old[2]<=1.55 and math.dist(p[:2],old[:2])<=.70*max(p[2],old[2])
            age[key] = ages[-1][key] if consistent else i
        rows.append((row,offset))
        ages.append(age)
        blocks.append(block)
        prev = raw
    return rows,blocks,ages


def ball_observation(row,offset):
    hits = []
    for h in row["football"]:
        a,b,c,d = h["bbox"]
        if h["confidence"]>=.16 and .55 <= (c-a)/max(d-b,1) <= 1.8:
            x,y = h["center"]
            hits.append(dict(x=x-offset[0],y=y-offset[1],size=max(c-a,d-b),box=h))
    hits.sort(key=lambda h:h["box"]["confidence"],reverse=True)
    if not hits:
        return None,"NO_BOX" if not row["football"] else "BOX_FILTERED"
    if len(hits)>1 and hits[1]["box"]["confidence"]>=.75*hits[0]["box"]["confidence"]:
        return None,"MULTIPLE_BALLS"
    return hits[0],None


def distance_to_ball(player,ball,reach=0.):
    x,y,h = player
    dy = max(y-reach*h-ball["y"],ball["y"]-y,0.)
    return math.hypot(x-ball["x"],dy)/h


def hypotheses(i,j,players,ages,observed,times):
    """Two observed ball positions plus continuous participant motion; no annotation input."""
    ball,other = observed[i],observed[j]
    now = players[i][0]
    at_other = players[j][0]
    nearby = {k:p for k,p in now.items() if distance_to_ball(p,ball,1.1)<=1.25
              and .025<=ball["size"]/p[2]<=.65}
    # Control requires the same player's feet at two actual observations.
    holders = []
    for k,p in nearby.items():
        if k in at_other and ages[max(i,j)][k]<=min(i,j):
            d = max(distance_to_ball(p,ball,.30),distance_to_ball(at_other[k],other,.30))
            if d<=.90:
                holders.append((d,k))
    holders.sort()
    holder = holders[0][1] if holders and (len(holders)==1 or holders[1][0]-holders[0][0]>.15) else None
    proposals = []
    had_history = False
    for pos,a in enumerate(nearby):
        for b in list(nearby)[pos+1:]:
            p,q = now[a],now[b]
            scale = (p[2]+q[2])/2
            if max(p[2],q[2])>2*min(p[2],q[2]):
                continue
            k = max(ages[i][a],ages[i][b],bisect_left(times,times[i]-.48))
            if times[i]-times[k]<.12:
                continue
            had_history = True
            before_a,before_b = players[k][0][a],players[k][0][b]
            sep = math.dist(p[:2],q[:2])/scale
            closing = math.dist(before_a[:2],before_b[:2])/scale-sep
            if sep>1.8 or closing<.18:
                continue
            # Project the observed ball onto each player's reachable vertical span;
            # the ball does not need to be near a foot at the launch observation.
            arrival = [distance_to_ball(cur,ball,1.1) for cur in (p,q)]
            progress = [distance_to_ball(old,ball,1.1)-d for old,d in zip((before_a,before_b),arrival)]
            travel = math.hypot(ball["x"]-other["x"],ball["y"]-other["y"])/scale
            incoming = j<i and travel>=.8 and max(progress)>=.20 and all(
                gain>=.12 or dist<=.70 for gain,dist in zip(progress,arrival))
            if holder in (a,b):
                c = 1 if holder==a else 0
                if progress[c]<.12 or arrival[c]>1.10:
                    continue
                kind = "CONTROL"
            elif incoming:
                kind = "RECEPTION"
            else:
                continue
            proposals.append(dict(pair=sorted((a,b)),type=kind,holder=holder if kind=="CONTROL" else None,
                prior=k,closingHeights=round(closing,3),arrivalHeights=[round(x,3) for x in arrival],
                approachHeights=[round(x,3) for x in progress],ballTravelHeights=round(travel,3),
                motionTrackIds=[a,b],playerHeights=[round(p[2],1),round(q[2],1)],other=j))
    reason = "NO_LOCAL_PAIR" if len(nearby)<2 else "NO_CONTINUOUS_PAIR_TRACK" if not had_history else "NO_JOINT_INTERVENTION"
    return proposals,reason


def establish(frames,ballrows,propose=hypotheses):
    times = [f["timeMs"]/1000 for f in frames]
    players,blocks,ages = position_rows(frames)
    readings = [ball_observation(row,p[1]) for row,p in zip(ballrows,players,strict=True)]
    observed = [r[0] for r in readings]
    trace = []
    for i,(ball,reason) in enumerate(readings):
        rec = dict(pts=frames[i]["sourcePts"],block=blocks[i],reason=reason)
        trace.append(rec)
        if not ball:
            continue
        linked = []
        for j in range(bisect_left(times,times[i]-1.0),bisect_left(times,times[i]+1.0)):
            dt = abs(times[j]-times[i])
            q = observed[j]
            if not q or dt<.10 or blocks[j]!=blocks[i]:
                continue
            dist = math.hypot(q["x"]-ball["x"],q["y"]-ball["y"])
            if (max(q["size"],ball["size"])<=3*min(q["size"],ball["size"]) and
                    dist <= frames[i]["width"]*(.018+.55*dt) and
                    (dist>=.35*ball["size"] or min(q["box"]["confidence"],ball["box"]["confidence"])>=.55)):
                linked.append(j)
        if not linked:
            rec["reason"]="NO_CORROBORATING_BALL"
            continue
        opts,why = [],[]
        # Independent earlier and later evidence, at most one witness in each direction.
        for side in ([j for j in linked if j<i],[j for j in linked if j>i]):
            if side:
                j=min(side,key=lambda v:abs(abs(times[v]-times[i])-.36))
                proposals,reason=propose(i,j,players,ages,observed,times)
                opts.extend(proposals)
                why.append(reason)
        rec["anchor"]=ball["box"]
        if len({tuple(v["pair"]) for v in opts})>1:
            rec["reason"]="AMBIGUOUS_PARTICIPANTS"
        elif opts:
            h = min(opts,key=lambda v:(v["type"]!="CONTROL",abs(i-v["other"])))
            j=h.pop("other")
            k=h.pop("prior")
            rec.update(h,reason="PAIR",otherBall=observed[j]["box"],otherPts=frames[j]["sourcePts"],
                       motionStartPts=frames[k]["sourcePts"],establishedPts=frames[max(i,j)]["sourcePts"])
        else:
            rec["reason"]=why[0]
    return trace


def benchmark(w):
    fs,balls = w["frames"],w["ball"]
    trace = establish(fs,balls)
    old = pilot["auto_regions"](fs,{r["sourcePts"]:r for r in balls})
    times = [f["timeMs"]/1000 for f in fs]
    known = old_known = old_gap_empty = old_gap_boxed = anchor = 0.
    groups = []
    last = {}
    for i,(f,ball,r,reg) in enumerate(zip(fs,balls,trace,old,strict=True)):
        ids = []
        if reg:
            feet = pilot["feet"](f)
            ids = [p["trackId"] for p in f["tracks"] if p["trackKey"] in feet and
                   pilot["inside"](feet[p["trackKey"]],reg[1])]
        r.update(oldLocal=ids,oldRegion=bool(reg),frameIndex=f["frameIndex"])
        dt = (times[i+1] if i+1<len(fs) else w["hi"])-times[i]
        if reg:
            old_known += dt
        elif ball["football"]:
            old_gap_boxed += dt
        else:
            old_gap_empty += dt
        if "anchor" in r:
            anchor += dt
        if r["reason"]!="PAIR":
            continue
        known += dt
        key = (r["block"],r["type"],*r["pair"])
        g = last.get(key)
        if g is None or times[i]-g["lastTime"]>.5:
            g = dict(matchId=w["mid"],partId=f["partId"],segmentId=f["segmentId"],
                     timeBase=f["sourceTimeBase"],type=r["type"],pair=r["pair"],
                     firstEvidence=r,establishedPts=r["establishedPts"],samples=0)
            groups.append(g)
            last[key]=g
        g.update(lastTime=times[i],lastPts=r["pts"],samples=g["samples"]+1,
                 establishedPts=min(g["establishedPts"],r["establishedPts"]))
    duration = w["hi"]-w["lo"]
    stats = dict(seconds=duration,frames=len(fs),pairs=len(groups),
                 perMinute=round(len(groups)*60/duration,3),confirmedBallSeconds=round(anchor,4),
                 supportSeconds=round(known,4),unknownSeconds=round(duration-known,4),
                 oldRegionSeconds=round(old_known,4),oldUnknownNoBox=round(old_gap_empty,4),
                 oldUnknownWithBox=round(old_gap_boxed,4),beforeFirstFrame=round(times[0]-w["lo"],4),
                 allPairFrames=sum(math.comb(len(f["tracks"]),2) for f in fs),
                 oldPairFrames=sum(math.comb(len(r["oldLocal"]),2) for r in trace),
                 newPairFrames=sum(r["reason"]=="PAIR" for r in trace),
                 control=sum(g["type"]=="CONTROL" for g in groups),
                 reception=sum(g["type"]=="RECEPTION" for g in groups))
    return dict(stats=stats,groups=groups,trace=trace)


def compare_case(ref,w,result):
    """Only compare exact two IDs while the source audit actually identifies both."""
    detail = []
    heights = []
    fallback_heights = []
    witness_pairs = set()
    why = Counter()
    all_ref = old_ref = new_ref = 0
    anchors = raw_boxes = n = 0
    near,old_near = set(),set()
    for f,b,r in zip(w["frames"],w["ball"],result["trace"],strict=True):
        t = f["timeMs"]/1000
        if not ref["start"]<=t<=ref["end"]:
            continue
        n += 1
        raw_boxes += bool(b["football"])
        anchors += "anchor" in r
        why[r["reason"]] += 1
        ids = {p["trackId"]:p for p in f["tracks"]}
        fallback_heights.extend((p["y2"]-p["y1"])/f["height"] for p in ids.values())
        if r.get("pair"):
            near.add(tuple(r["pair"]))
        old_local = sorted(r["oldLocal"])
        old_near.update((a,b) for pos,a in enumerate(old_local) for b in old_local[pos+1:])
        target = {tuple(sorted((a,b))) for lo,hi,a,b in ref["spans"] if lo<=t<=hi and a in ids and b in ids}
        if not target:
            continue
        all_ref += 1
        old_ref += any(set(p).issubset(old_local) for p in target)
        for a,b in target:
            heights.extend((ids[k]["y2"]-ids[k]["y1"])/f["height"] for k in (a,b))
        if tuple(r.get("pair",())) in target:
            new_ref += 1
            witness_pairs.add(r["type"])
            detail.append(r)
    assert n and (not ref["spans"] or all_ref)
    if ref["tier"]=="UNRESOLVED":
        outcome = "IDENTITY_UNRESOLVED"
    elif ref["type"]=="UNRELATED":
        outcome = "CONTROL_EMITTED" if new_ref else "CONTROL_NOT_EMITTED"
    elif new_ref:
        outcome = "EXACT_PAIR_AT_AUDITED_TIME"
    else:
        outcome = "NO_EXACT_PAIR" if near else "NO_RELATION"
    row = dict(case=ref["case"],split="check" if (ref["short"],ref["lo"]) in CHECK else "design",
        match=ref["short"],initial=ref["initial"],reference=ref["tier"],
        opportunity=ref["type"],view=ref["view"],heightPct=round(median(heights or fallback_heights)*100,2)
        if (heights or fallback_heights) else "",heightBasis="target" if heights else "scene",
        focusFrames=n,rawBoxFrames=raw_boxes,anchorFrames=anchors,referencePairFrames=all_ref,
        oldEligiblePairFrames=old_ref,newExactPairFrames=new_ref,oldDistinctPairs=len(old_near),
        newDistinctPairs=len(near),observedTypes="|".join(sorted(witness_pairs)),outcome=outcome,
        frameReasons="|".join(f"{k}={v}" for k,v in sorted(why.items())))
    return row,detail


def write_csv(path,rows):
    with path.open("x",encoding="utf8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=rows[0],lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def group_row(group,source_start):
    r=group["firstEvidence"]
    row=dict(matchId=group["matchId"],partId=group["partId"],segmentId=group["segmentId"],
             sourceTimeBase=group["timeBase"],sourceStart=source_start,opportunity=r["type"],
             trackA=r["pair"][0],trackB=r["pair"][1],holder=r["holder"],supportPts=r["pts"],
             corroboratingPts=r["otherPts"],motionStartPts=r["motionStartPts"],
             establishedPts=r["establishedPts"],lastSupportPts=group["lastPts"],samples=group["samples"])
    for name,box in (("support",r["anchor"]),("corroborating",r["otherBall"])):
        row[name+"Box"]=json.dumps([round(v,2) for v in box["bbox"]])
        row[name+"Conf"]=round(box["confidence"],4)
    for name in ("motionTrackIds","playerHeights","arrivalHeights","approachHeights",
                 "closingHeights","ballTravelHeights"):
        row[name]=json.dumps(r[name])
    return row


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--references",type=Path,help="Optional private case and identity audit, evaluation only")
    args=parser.parse_args()
    windows=load_windows()
    results={k:benchmark(w) for k,w in windows.items()}
    refs=pilot["read"](args.references) if args.references else []
    rows,matched=[],{}
    for ref in refs:
        key=(ref["short"],ref["lo"])
        row,detail=compare_case(ref,windows[key],results[key])
        rows.append(row)
        matched[ref["case"]]=detail
    args.output.mkdir(parents=True,exist_ok=False)
    interval_rows=[dict(match=s,sourceStart=lo,group=w["folder"],**results[s,lo]["stats"])
                   for (s,lo),w in windows.items()]
    if rows:
        write_csv(args.output/"cases.csv",rows)
    write_csv(args.output/"intervals.csv",interval_rows)
    group_rows=[group_row(g,lo) for (s,lo),result in results.items() for g in result["groups"]]
    if group_rows:
        write_csv(args.output/"relations.csv",group_rows)
    private={f"{s}-{lo}":dict(matchId=w["mid"],partId=w["part"],segmentId=w["frames"][0]["segmentId"],
             timeBase=w["frames"][0]["sourceTimeBase"],**results[s,lo]) for (s,lo),w in windows.items()}
    (args.output/"evidence.json").write_text(json.dumps(dict(windows=private,caseMatches=matched)),
                                              encoding="utf8")


if __name__=="__main__":
    main()
