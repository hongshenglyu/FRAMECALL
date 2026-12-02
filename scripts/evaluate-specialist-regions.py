"""Evaluate two football inputs on the fixed development clips; all intervals use source time."""
import argparse
import csv
import json
import math
from pathlib import Path
from runpy import run_path
from statistics import median

pilot = run_path(str(Path(__file__).with_name("probe-ball-led-contact.py")))
store = pilot["store"]


def bounded_path(points, times, blocks, gap, speed):
    """Interpolate between observed endpoints in the same camera block."""
    keys = [i for i, point in enumerate(points) if point is not None]
    out = list(points)
    for left, right in zip(keys, keys[1:]):
        dt = times[right] - times[left]
        if blocks[left] != blocks[right] or dt > gap:
            continue
        if math.dist(points[left][:2], points[right][:2]) > 3 + speed * dt:
            continue
        for i in range(left + 1, right):
            out[i] = pilot["interpolate"](points[left], points[right], (times[i] - times[left]) / dt)
    return out


def reconstruct(frames, balls, diagnostics):
    times = [f["timeMs"] / 1000 for f in frames]
    people = [pilot["feet"](f) for f in frames]
    shifts, blocks, hits = [], [], []
    dx = dy = 0.
    block = 0
    for i, frame in enumerate(frames):
        shared = people[i].keys() & people[i-1].keys() if i else set()
        if len(shared) < 3 or times[i]-times[i-1] > .15 or (i and frame["frameIndex"] != frames[i-1]["frameIndex"]+1):
            dx = dy = 0.
            block += 1
        else:
            dx += median(people[i][k][0]-people[i-1][k][0] for k in shared)
            dy += median(people[i][k][1]-people[i-1][k][1] for k in shared)
        shifts.append((dx, dy))
        blocks.append(block)
        row = balls[frame["sourcePts"]]
        assert all(row[k] == frame[k] for k in ("sourceTimeBase","matchId","partId","frameIndex","segmentId"))
        obs = []
        for h in row["football"]:
            a,b,c,d = h["bbox"]
            if h["confidence"] >= .25 and .5 <= (c-a)/max(d-b,1) <= 2:
                x,y = h["center"]
                obs.append((x*320/frame["width"]-dx, y*180/frame["height"]-dy))
        hits.append(obs)
    # A box can be an aerial ball. Verify motion without requiring a foot nearby.
    observed = []
    for i, candidates in enumerate(hits):
        supported = []
        for p in candidates:
            if all(any(blocks[j] == blocks[i] and abs(times[j]-times[i]) <= .18 and
                       any(math.dist(p,q) <= 2+140*abs(times[j]-times[i]) for q in hits[j])
                       for j in side) for side in (range(max(0,i-4),i), range(i+1,min(i+5,len(hits))))):
                supported.append(p)
        observed.append(supported[0] if len(supported)==1 else None)
    path = bounded_path(observed,times,blocks,.55,140)
    ground = []
    for i,p in enumerate(path):
        nearby = []
        if p is not None:
            x,y = (a+b for a,b in zip(p,shifts[i]))
            nearby = [q for q in people[i].values() if abs(x-q[0]) <= 1.2*q[2] and -.3*q[2]<=q[1]-y<=1.15*q[2]]
        if nearby:
            q = min(nearby,key=lambda q: math.dist((x,y),q[:2])/q[2])
            ground.append((p[0],q[1]-shifts[i][1],q[2]))
        else:
            ground.append(None)
    # Bridge projected launch and receiving locations only along a supported ball path.
    projection = bounded_path(ground,times,blocks,1.1,130)
    regions = []
    last = None
    for i,p in enumerate(projection):
        if path[i] is None:
            p = None
        if p is not None:
            last = i
        elif last is not None and blocks[last]==blocks[i] and times[i]-times[last]<=.55:
            x,y,h = projection[last]
            ids = [k for k,q in people[last].items() if k in people[i] and
                   .5*h<=q[2]<=2*h and math.dist(q[:2],(x+shifts[last][0],y+shifts[last][1]))<=1.3*h]
            group = [(people[i][k][0]-shifts[i][0],people[i][k][1]-shifts[i][1]) for k in ids]
            if len(group)>=2 and max(math.dist(q,(x,y)) for q in group)<=1.6*h:
                p = (median(q[0] for q in group),median(q[1] for q in group),h)
        if p is None:
            regions.append(None)
        else:
            x,y,h = p
            regions.append((blocks[i],(x+shifts[i][0],y+shifts[i][1],1.65*h,.95*h,h)))
    diagnostics.extend(path)
    return regions


def main(out, table, tiles):
    cfg = pilot["read"](pilot["ROOT"]/"config/ball-region-pilot.dev.json")
    samples = [dict(s) for s in cfg["samples"]]
    for s in pilot["read"](store/"v30-11b-continuous/summary.json")["samples"]:
        mid = s["partId"].removesuffix("-P001")
        samples.append(dict(case="continuous-"+mid,match=mid,start=s["start"],end=s["end"],
                            football="v30-11b-continuous/"+s["sample"]+".jsonl"))
    output, metrics = {}, []
    for sample in samples:
        short = sample["match"].split("-")[1][:4]
        start = {"ground":212,"occlusion":609}.get(sample["case"],int(sample["start"]))
        inputs = [("v8n",sample["football"]),("football11n",f"v312-football/{short}-{start}.jsonl")]
        if tiles and sample["case"] in ("aerial","occlusion"):
            inputs.append(("football11n-tiles",f"v312-tiles/{short}-{sample['start']}.jsonl"))
        for detector,file in inputs:
            for rule in ("old","recovery"):
                ball_unknown = []
                observations = {}
                def builder(frames,balls):
                    observations.update(frames=len(frames),boxedFrames=sum(bool(r["football"]) for r in balls.values()))
                    path = []
                    recovered = reconstruct(frames,balls,path)
                    gaps = pilot["ranges"](frames,path,sample["start"],sample["end"])
                    ball_unknown.extend(gaps)
                    return recovered if rule=="recovery" else pilot["auto_regions"](frames,balls)
                r = pilot["analyze"](dict(sample,football=file),"reference",builder)["D2"]
                key = (sample["case"],detector,rule)
                output["/".join(key)] = dict(r,ballUnknown=ball_unknown)
                metrics.append(dict(case=key[0],seconds=sample["end"]-sample["start"],detector=detector,region=rule,**observations,
                    peaks=r["peaks"],ballUnknown=round(pilot["length"](ball_unknown),5),
                    regionUnknown=round(r["unknownSeconds"],5),watch=round(r["watch"],5),
                    watchWithUnknown=round(r["watchWithUnknown"],5),initial=r["initial"],
                    near=len(r["near"]),full=len(r["complete"]),unknownAtContact=r["unknownAtContact"]))
    with out.open("x",encoding="utf8") as f:
        json.dump(output,f)
    with table.open("x",encoding="utf8",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=metrics[0])
        writer.writeheader()
        writer.writerows(metrics)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("detail",type=Path)
    parser.add_argument("table",type=Path)
    parser.add_argument("--tiles",action="store_true")
    args=parser.parse_args()
    main(args.detail,args.table,args.tiles)
