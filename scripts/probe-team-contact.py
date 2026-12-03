"""Reuse the V3.3-01 development replay with locally sampled kit colour."""
import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
import csv
from fractions import Fraction
import json
from pathlib import Path
from runpy import run_path
import math
from time import perf_counter

import av
import cv2
import numpy as np

P = run_path(str(Path(__file__).with_name("probe-interaction-process.py")))
ROOT, read, rows = (P[k] for k in ("ROOT", "read", "rows"))
K = read(ROOT/"config/contact-team.dev.json")
UNKNOWN = "UNKNOWN"
TEAMS = {"TEAM_A", "TEAM_B"}


def sample_video(source, frames):
    """Match decoded PTS exactly to original cached tracking observations."""
    with av.open(str(source)) as video:
        stream = video.streams.video[0]
        stream.thread_count = 2
        assert stream.time_base == Fraction(frames[0]["sourceTimeBase"])
        video.seek(frames[0]["sourcePts"], stream=stream)
        wanted = iter(frames)
        current = next(wanted, None)
        for image in video.decode(stream):
            if image.pts < current["sourcePts"]:
                continue
            assert image.pts == current["sourcePts"]
            assert (image.width, image.height) == (current["width"], current["height"])
            yield current, image.to_ndarray(format="bgr24")
            current = next(wanted, None)
            if current is None:
                return
        assert current is None


def crop(im, track):
    x, y = track["x1"], track["y1"]
    w, h = track["x2"]-x, track["y2"]-y
    a,b,c,d = K["crop"]
    left,right = max(0, round(x+a*w)), min(im.shape[1], round(x+c*w))
    top,bottom = max(0, round(y+b*h)), min(im.shape[0], round(y+d*h))
    return im[top:bottom,left:right]


def colour(im, track):
    if track["confidence"] < .20 or track["y2"]-track["y1"] < K["minHeightPx"]:
        return None
    patch = crop(im,track)
    if patch.size < 48:
        return None
    lab = cv2.cvtColor(patch,cv2.COLOR_BGR2LAB).reshape(-1,3)
    return np.median(lab,axis=0)


def palette(source, frames, marks, output):
    records = {(pts,tid):role for role,items in marks.items() for pts,tid in items}
    imgs = []
    vectors = defaultdict(list)
    for f, im in sample_video(source, [f for f in frames if f["sourcePts"] in {p for p,t in records}]):
        for tr in f["tracks"]:
            key = (f["sourcePts"],tr["trackId"])
            if key not in records:
                continue
            role = records.pop(key)
            value = colour(im,tr)
            assert value is not None
            vectors[role].append(value)
            tile = cv2.resize(crop(im,tr),(100,90))
            cv2.putText(tile,f"{role} {tr['trackId']}",(1,87),0,.36,(0,0,255),1)
            imgs.append(tile)
    assert not records
    cv2.imencode(".jpg",np.hstack(imgs))[1].tofile(str(output))
    return {role:np.median(values,axis=0) for role,values in vectors.items()}


def classify(value, prototypes):
    if value is None:
        return UNKNOWN
    ranked = sorted((float(np.linalg.norm(value-proto)),role) for role,proto in prototypes.items())
    distance, role = ranked[0]
    if distance > K["maxLabDistance"] or ranked[1][0]-distance < K["minLabMargin"]:
        return UNKNOWN
    return role


class Votes:
    def __init__(self, source, frames, prototypes):
        engine = P["FeatureStream"](P["cfg"])
        self.index = {}
        picked = []
        next_sample = float("-inf")
        for f in frames:
            info = {}
            self.index[f["frameIndex"]] = (f["timeMs"]/1000,info)
            for tr in f["tracks"]:
                state = engine._track(f,tr)
                if state["eligible"]:
                    info[tr["trackKey"]] = state["block"]
            if f["timeMs"]/1000 >= next_sample:
                picked.append(f)
                next_sample = f["timeMs"]/1000+K["sampleSeconds"]
        self.votes = defaultdict(list)
        for f, im in sample_video(source,picked):
            t, blocks = self.index[f["frameIndex"]]
            for tr in f["tracks"]:
                block = blocks.get(tr["trackKey"])
                if block is not None:
                    self.votes[block].append((t,classify(colour(im,tr),prototypes)))

    def role(self, frame, key):
        if frame not in self.index:
            return UNKNOWN
        t, blocks = self.index[frame]
        values = self.votes.get(blocks.get(key),[])
        radius = K["supportSeconds"]
        nearby = values[bisect_left(values,(t-radius,"")):bisect_left(values,(t+radius,""))]
        counts = Counter(role for _,role in nearby)
        if not counts:
            return UNKNOWN
        role, n = counts.most_common(1)[0]
        return role if n >= K["minVotes"] and n >= K["minVoteShare"]*len(nearby) else UNKNOWN

    def relation(self, frame, pair):
        a,b = (self.role(frame,key) for key in pair)
        if a in TEAMS and b in TEAMS:
            return "SAME" if a == b else "OPPONENT"
        if (a == "REFEREE" and b in TEAMS) or (b == "REFEREE" and a in TEAMS):
            return "REF_PLAYER"
        return UNKNOWN


def process_policy(votes, allow_ref):
    def describe(row,seq):
        row["relation"] = votes.relation(row["peakFrame"],row["pair"])
        row["roles"] = [votes.role(row["peakFrame"],key) for key in row["pair"]]
        nearest = min(r["normalizedDistance"] for r in seq)
        row["refPass"] = (allow_ref and row["relation"]=="REF_PLAYER" and row["reason"]=="DYNAMIC"
                          and nearest>=K["passingMinDistance"]
                          and min(seq[0]["normalizedDistance"],seq[-1]["normalizedDistance"])-nearest
                          >= P["params"]["short"]["minDistanceExcursion"]
                          and seq[-1]["timeMs"]-seq[0]["timeMs"]<=K["passingMaxSpanMs"])
    return describe


def relax_short(votes):
    short = dict(P["params"]["short"],minSpanMs=K["shortMinSpanMs"],spanToleranceMs=.001,
                 maxDistance=K["shortMaxDistance"],minClosing=K["shortMinClosing"],minChange=math.inf)

    def classify_process(seq):
        result = P["classify"](seq)
        if result[0] != "SHORT_OR_FRAGMENTED" or len(seq)<3:
            return result
        # Opponents must have reliable evidence at the frame that triggers this exception.
        reason, support = P["classify"](seq,short)
        support = [r for r in support if votes.relation(r["frameIndex"],r["pairTrackKeys"])=="OPPONENT"]
        return (reason,support) if support else result
    return classify_process


def replay(frames, segment, lo, hi, votes, allow_ref, r_enabled):
    describe = process_policy(votes,allow_ref)
    processes, pq, _ = P["make_processes"](frames,segment,lo,hi,describe_process=describe)
    variants = {"P":(processes,pq),"T":(processes,pq)}
    if r_enabled:
        rp, rq, _ = P["make_processes"](frames,segment,lo,hi,classify_process=relax_short(votes),
                                         describe_process=describe)
        variants["R"] = rp,rq
    queues, kept, decisions = {}, {}, {}
    for method,(ps,qs) in variants.items():
        by_id = {p["id"]:p for p in ps if "peak" in p}
        decisions[method] = [dict(p,decision=("REFEREE_TRANSIENT_PASS" if method!="P" and p["refPass"]
                                  else "DEFER_SAME_TEAM" if method!="P" and p["relation"]=="SAME"
                                  else "KEEP")) for p in by_id.values()]
        by_id = {p["id"]:p for p in decisions[method]}
        kept[method] = [p for p in by_id.values() if p["decision"]!="REFEREE_TRANSIENT_PASS"]
        queues[method] = [dict(q,priority=by_id[q["id"]]["decision"]) for q in qs
                          if by_id[q["id"]]["decision"]!="REFEREE_TRANSIENT_PASS"]
        queues[method].sort(key=lambda q:q["priority"]=="DEFER_SAME_TEAM")
    return queues, kept, decisions


def source_frames(path, intervals, points):
    frames, seeds = defaultdict(list), []
    context = P["params"]["contextSeconds"]
    for f in rows(path):
        t = f["timeMs"]/1000
        if t>max(hi for _,lo,hi in intervals)+context:
            break
        if f["sourcePts"] in points:
            seeds.append(f)
        for name,lo,hi in intervals:
            if lo-context<=t<=hi+context:
                frames[name].append(f)
    return frames,seeds


def write_table(output, results):
    with (output/"comparison.csv").open("x",encoding="utf8",newline="") as f:
        fields = ("match","interval","start","end","method","windows","children","watchSeconds","watchPct",
                  "visible","visibleNear","visibleFull","noContact","noContactNear","noContactFull",
                  "OPPONENT","SAME","REF_PLAYER","UNKNOWN")
        writer = csv.DictWriter(f,fields,lineterminator="\n")
        writer.writeheader()
        for r in results:
            for method, m in sorted(r["methods"].items(),key=lambda x:"APTR".index(x[0])):
                row = {k:r[k] for k in ("match","interval","start","end")}
                row.update({k:m.get(k,0) for k in fields[5:15]})
                row.update({k:m["pairs"].get(k,0) for k in fields[15:]})
                row.update(method=method,watchPct=round(100*m["watchSeconds"]/(r["end"]-r["start"]),4))
                writer.writerow(row)


def write_audit(output, results):
    summary = {}
    for match in sorted({r["match"] for r in results}):
        intervals = [r for r in results if r["match"]==match]
        audit = [a for r in intervals for a in r["audit"]]
        confusion = defaultdict(Counter)
        for a in audit:
            confusion[a["label"]][a["prediction"]] += 1
        summary[match] = dict(confusion=confusion,prototypes=intervals[0]["prototypes"],
                              subjects={k:[a for r in intervals for a in r["subjects"][k]]
                                        for k in intervals[0]["subjects"]},
                              subjectRelations={k:v for r in intervals for k,v in r["subjectRelations"].items()},
                              removed=sum(len(r["removed"]) for r in intervals))
    (output/"audit-summary.json").write_text(json.dumps(summary,indent=2),encoding="utf8")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("sources",type=Path,help="Local prior probe manifest with eventRoot and partId")
    cli.add_argument("output",type=Path)
    cli.add_argument("--references",type=Path,help="Private V3.3-01 subject audit (evaluation only)")
    cli.add_argument("--audit",type=Path,help="Private blind role audit indexed by sourcePts and trackId")
    cli.add_argument("--run-r",action="store_true")
    args = cli.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    refs = read(args.references) if args.references else []
    role_truth = read(args.audit) if args.audit else {}
    source_roots = {x["partId"]:Path(x["eventRoot"]) for x in read(args.sources)}
    with (ROOT/"docs/data/video-parts.csv").open(encoding="utf-8-sig") as f:
        paths = {r["partId"]:r["relativePath"] for r in csv.DictReader(f)}
    results = []
    for mid,folder in P["RUNS"].items():
        started = perf_counter()
        short, part = mid.split("-")[1][:4],mid+"-P001"
        src = ROOT/"storage/experiments"/folder/part
        source = source_roots[part]/paths[part]
        assert source.is_file()
        seg, = read(src/"segments.json")
        tb = Fraction(seg["timeBase"])
        intervals = P["params"]["intervals"][short]
        marks = K["anchors"][short]
        frames,seeds = source_frames(src/"tracks.jsonl",intervals,{pts for xs in marks.values() for pts,tid in xs})
        prototypes = palette(source,seeds,marks,args.output/(short+"-palette.jpg"))
        state = read(ROOT/"storage/annotations/full-match/INITIAL"/("owner-"+mid+".json"))
        cached = [c for c in rows(src/"combined.jsonl")
                  if any(lo<=c["candidate"]["peakSourcePts"]*tb<hi for _,lo,hi in intervals)]
        for name,lo,hi in intervals:
            fs = frames[name]
            votes = Votes(source,fs,prototypes)
            allow_ref = short in K["refereeExclusion"]
            qs,kept,decisions = replay(fs,seg,lo,hi,votes,allow_ref,args.run_r)
            qs["A"], originals = P["original"](cached,lo,hi,defaultdict(list),tb)
            initials = [e for e in P["latest"](state) if e["visibility"] in ("VISIBLE_CONTACT","NO_VISIBLE_CONTACT")
                        and e["start"]["partId"]==part and lo<=e[
                            "firstContact" if e["visibility"]=="VISIBLE_CONTACT" else "start"]["sourcePts"]*tb<hi]
            audit = []
            by_pts = {f["sourcePts"]:f for f in fs}
            for pts,tid,label,tag in role_truth.get(short,[]):
                if not lo<=pts*tb<hi:
                    continue
                f = by_pts[pts]
                tr, = [tr for tr in f["tracks"] if tr["trackId"]==tid]
                audit.append(dict(pts=pts,track=tid,label=label,tag=tag,
                                  prediction=votes.role(f["frameIndex"],tr["trackKey"])))
            summaries, coverage, subjects = {}, {}, {}
            relevant = [r for r in refs if r["short"]==short and lo<=r["focus"]<hi and r["spans"]]
            for method,queue in qs.items():
                summaries[method], c = P["evaluate"](queue,initials,tb)
                coverage[method] = [(e["id"],e["visibility"],(e.get("firstContact") or e["start"])["sourcePts"],hit)
                                    for e,hit in zip(initials,c,strict=True)]
                if method=="A":
                    peaks = {q["id"]:by_pts[q["peak"]]["frameIndex"] for q in queue}
                    def episode_vote(x):
                        i = peaks[x["id"].rsplit("/",1)[0]]
                        frame = min((max(a,min(b,i)) for a,b in x["ranges"]),key=lambda j:abs(i-j))
                        return votes.relation(frame,x["pair"])
                    summaries[method]["pairs"] = Counter(map(episode_vote,originals))
                else:
                    summaries[method]["pairs"] = Counter(x["relation"] for x in kept[method])
                    subjects[method] = P["subject_checks"](relevant,fs,originals,kept[method])
            tracks = defaultdict(Counter)
            for ref in relevant:
                for a,b,x,y in ref["spans"]:
                    for f in fs:
                        if a<=f["timeMs"]/1000<=b:
                            pair = [t["trackKey"] for t in f["tracks"] if t["trackId"] in (x,y)]
                            if len(pair)==2:
                                tracks[ref["case"]][votes.relation(f["frameIndex"],pair)]+=1
            result = dict(match=short,interval=name,start=lo,end=hi,methods=summaries,subjects=subjects,subjectRelations=tracks,
                          audit=audit,prototypes={k:v.tolist() for k,v in prototypes.items()},
                          removed=[x for x in decisions["T"] if x["decision"]=="REFEREE_TRANSIENT_PASS"])
            results.append(result)
            (args.output/(short+"-"+name+".json")).write_text(json.dumps(
                dict(queues=qs,decisions=decisions,coverage=coverage)),encoding="utf8")
            print(short,name,{k:v["windows"] for k,v in summaries.items()},flush=True)
        print(short,round(perf_counter()-started,2),"s",flush=True)
    (args.output/"results.json").write_text(json.dumps(results,indent=2),encoding="utf8")
    write_table(args.output,results)
    write_audit(args.output,results)


if __name__=="__main__":
    main()
