"""02B-1 independent offline window, grouping and priority comparisons."""
import argparse
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
import csv
import hashlib
import importlib
import math
from statistics import median

s = importlib.import_module("v34-01d-score")
p, base = s.pipeline, s.base
features = importlib.import_module("app.contact_candidates")
OUT = base.STORE / "v34-02b-1"
PRIORITY = .50
SHORT = {"before_ms":750, "after_ms":1000}
VARIANTS = ("W0","W1","W2","grouped","priority")


@dataclass(frozen=True)
class Window:
    start: int
    end: int
    entries: tuple


def usable(track, config):
    g,m=config["geometry"],config["motion"]
    x,y,xx,yy=(track[k] for k in ("x1","y1","x2","y2"))
    raw=track["detectionBbox"]
    h=yy-y
    point=((x+xx)/2,yy)
    if h<g["min_height_px"] or track["confidence"]<m["min_confidence"]:
        return None
    if math.dist(point,((raw[0]+raw[2])/2,raw[3]))/h>m["max_filter_disagreement_heights"]:
        return None
    return point,h


class Observations:
    def __init__(self,frames,config):
        self.frames={f["frameIndex"]:f for f in frames}
        self.tracks={f["frameIndex"]:{t["trackKey"]:(t,usable(t,config)) for t in f["tracks"]} for f in self.frames.values()}
        self.config=config

    def supported_pair(self,index,pair,previous):
        frame=self.frames.get(index)
        m,g=self.config["motion"],self.config["geometry"]
        if frame is None or frame["segmentId"]!=previous["segmentId"] or abs(frame["timeMs"]-previous["timeMs"])>m["max_step_ms"]:
            return None
        actors=self.tracks[index]
        prior=self.tracks[previous["frameIndex"]]
        if any(key not in actors or key not in prior or not actors[key][1] or not prior[key][1] for key in pair):
            return None
        a,b=(actors[t] for t in pair)
        if max(a[1][1],b[1][1])/min(a[1][1],b[1][1])>g["max_height_ratio"] or features._iou(a[0],b[0])>=g["duplicate_iou"]:
            return None
        for k in pair:
            location,h=actors[k][1]
            old,oh=prior[k][1]
            speed=math.dist(location,old)/((h+oh)/2)/(abs(frame["timeMs"]-previous["timeMs"])/1000)
            if speed>m["max_step_speed_heights_s"] or max(h,oh)/min(h,oh)>m["max_height_step_ratio"]:
                return None
        return frame,math.dist(a[1][0],b[1][0])/((a[1][1]+b[1][1])/2)


def observed_boundary(obs,anchor,step,pair,fallback):
    current=obs.frames[anchor]
    near=obs.config["scoring"]["near_distance"]
    separation=obs.config["motion"]["window_ms"]/2
    first=None
    while True:
        item=obs.supported_pair(current["frameIndex"]+step,pair,current)
        if item is None:
            return fallback,"uncertain"
        current,distance=item
        pts=current["sourcePts"]
        if step*(pts-fallback)>0:
            return fallback,"no_separation"
        if distance<=near:
            first=None
        else:
            if first is None:
                first=current["timeMs"]
            if abs(current["timeMs"]-first)+1e-6>=separation:
                return pts,"separation"


def support_bounds(event,tb):
    spans=[r for e in event["pairEpisodes"] for r in e["evidenceIntervals"]]
    return (min(round(Fraction(str(r["startTimeMs"]))/(1000*tb)) for r in spans),
            max(round(Fraction(str(r["endTimeMs"]))/(1000*tb)) for r in spans))


def adaptive(entry,clip,obs,padding):
    event=entry["candidate"]
    tb=Fraction(event["sourceTimeBase"])
    left,right=[],[]
    for ep in event["pairEpisodes"]:
        spans=ep["evidenceIntervals"]
        w0=s.bounds(dict(startTimeMs=ep["startTimeMs"],endTimeMs=ep["endTimeMs"],
                          sourceTimeBase=event["sourceTimeBase"]),clip,padding)
        left.append(observed_boundary(obs,spans[0]["startFrameIndex"],-1,ep["pairTrackKeys"],w0[0]))
        right.append(observed_boundary(obs,spans[-1]["endFrameIndex"],1,ep["pairTrackKeys"],w0[1]))
    lo,hi=min(left)[0],max(right)[0]
    core=support_bounds(event,tb)
    assert entry["startPts"]<=lo<=core[0]<=core[1]<=hi<=entry["endPts"]
    return Window(lo,hi,(entry,)), Counter(reason for _,reason in left+right)


def same_process_geometry(left,right,obs):
    e,f=(window.entries[0]["candidate"] for window in (left,right))
    pairs={tuple(ep["pairTrackKeys"]) for event in (e,f) for ep in event["pairEpisodes"]}
    if len(pairs)!=1 or left.end<right.start:
        return False
    gap=f["startTimeMs"]-e["endTimeMs"]
    if not 0<gap<=2*obs.config["merging"]["same_pair_gap_ms"]:
        return False
    end=max(i["endFrameIndex"] for ep in e["pairEpisodes"] for i in ep["evidenceIntervals"])
    start=min(i["startFrameIndex"] for ep in f["pairEpisodes"] for i in ep["evidenceIntervals"])
    current=obs.frames[end]
    pair,=pairs
    for index in range(end+1,start+1):
        item=obs.supported_pair(index,pair,current)
        if item is None or item[1]>obs.config["scoring"]["near_distance"]:
            return False
        current=item[0]
    return True


def overlapping(groups):
    edge=-1
    count=0
    for lo,hi in sorted((w.start,w.end) for w in groups):
        count+=lo<edge
        edge=max(hi,edge)
    return count


def organize(baseline,obs):
    ordered=sorted(baseline,key=lambda w:w.entries[0]["candidate"]["startTimeMs"])
    result=[]
    for w in ordered:
        prev=result[-1] if result else None
        if prev and len(prev.entries)==1 and same_process_geometry(prev,w,obs):
            result[-1]=Window(min(prev.start,w.start),max(prev.end,w.end),prev.entries+w.entries)
        else:
            result.append(w)
    return result


def event_coverage(groups,case,samples,tb):
    start,stop=int(case["startPts"]),int(case["endPts"])
    anchor=int(case["firstContactPts"] or start)
    result=Counter()
    for w in groups:
        full=w.start<=start<=stop<=w.end
        result["complete"] |= full
        for src in w.entries:
            event=src["candidate"]
            result["near"] |= abs(event["peakSourcePts"]-anchor)*tb<=2
            hit=w.start<=stop and w.end>=start and any(s.evidence_hit(event,x) for x in samples)
            result["samePair"] |= hit
            result["samePairComplete"] |= hit and full
    return {key:bool(result[key]) for key in ("near","complete","samePair","samePairComplete")}


def support_has_pair(event,pair,pts,tb):
    time=float(pts*tb*1000)
    return any(ep["pairTrackKeys"]==pair and any(r["startTimeMs"]-.001<=time<=r["endTimeMs"]+.001
                 for r in ep["evidenceIntervals"]) for ep in event["pairEpisodes"])


def inspect_owner(clip,receipt,entries,samples,window_sets,cases,tb):
    local={r["sourcePts"]:r for r in samples}
    output=[]
    for reviewed in receipt:
        pts=reviewed["sourcePts"]
        if pts not in local or reviewed["partId"]!=clip["frames"][0]["partId"]:
            continue
        reference=local[pts]
        assert reviewed["frameIndex"]==reference["frameIndex"] and reviewed["decision"]=="SAME_CONTEST"
        actual=reference["pair"]
        candidate=reviewed["candidate"]
        assert actual!=candidate
        matches={}
        case=next(c for c in cases if c["caseId"]==reference["caseId"])
        lo,hi=(int(case[k]) for k in ("startPts","endPts"))
        old=p.rows(base.STORE/"v34-02a"/f'C-rows-{clip["purpose"]}.jsonl')
        feature={tuple(r["pairTrackKeys"]):r["scores"]["combined"] for r in old if r["sourcePts"]==pts}
        for label,pair in (("reference",actual),("reviewed",candidate)):
            exact=[r for r in entries if support_has_pair(r["candidate"],pair,pts,tb)]
            within=[r["candidate"]["eventId"] for r in entries if any(ep["pairTrackKeys"]==pair and any(
                a["startTimeMs"]<=float(hi*tb*1000) and a["endTimeMs"]>=float(lo*tb*1000)
                for a in ep["evidenceIntervals"]) for ep in r["candidate"]["pairEpisodes"])]
            matches[label]=dict(anchorScore=feature[tuple(pair)], withinCase=within,
                hits=[dict(id=e["candidate"]["eventId"],score=e["candidate"]["candidateScore"],
                           priority=e["candidate"]["candidateScore"]>=PRIORITY,
                           childEpisodes=len(e["candidate"]["pairEpisodes"])) for e in exact])
        ids={r["id"] for side in matches.values() for r in side["hits"]}
        output.append(dict(event=reviewed["event"],decision=reviewed["decision"],
                           distinctTrackPairs=True,sharedTrackKeys=len(set(actual)&set(candidate)),
                           sameEntry=len(ids)==1 and all(side["hits"] for side in matches.values()),
                           groupedSizes=[len(w.entries) for w in window_sets["grouped"]
                                         if ids & {r["candidate"]["eventId"] for r in w.entries}],
                           matches=matches))
    return output


def evaluate():
    receipt=base.read(OUT/"owner-review.json")
    prior=(base.STORE/"v34-02a/C-hard-cases.json").read_bytes()
    assert hashlib.sha256(prior).hexdigest()==receipt["originalSHA256"]
    assert all(dict(a,decision="SAME_CONTEST")==b for a,b in zip(base.read(base.STORE/"v34-02a/C-hard-cases.json"),receipt["records"],strict=True))
    assert {r["event"] for r in receipt["records"]}=={4,29}
    cfg=base.read(s.SETTINGS/"contact-candidates.json")
    padding=base.read(s.SETTINGS/"contact-clips.json")
    allocations=Counter()
    segment_reports,case_reports,hard=[],[],[]
    distributions={k:[] for k in VARIANTS}
    scores={"all":Counter(),"priority":Counter()}
    all_cases=base.rows(base.STORE/"mde-01a/mde01a-32events-index.csv")
    numbered={r["caseId"]:i for i,r in enumerate(all_cases,1)}
    for clip in base.read(p.OUT/"clips.json"):
        folder=p.OUT/"D2/association"/clip["purpose"]
        entries=list(p.rows(folder/"combined.jsonl"))
        obs=Observations(p.rows(folder/"tracks.jsonl"),cfg)
        tb=Fraction(clip["frames"][0]["sourceTimeBase"])
        assert [(f["sourcePts"],f["frameIndex"]) for f in obs.frames.values()]==[
                (f["sourcePts"],f["frameIndex"]) for f in clip["frames"]]
        case_rows=base.read(folder/"summary.json")["cases"]
        segment_cases=[r for r in all_cases if any(c["caseId"]==r["caseId"] for c in case_rows)]
        samples=base.read(folder/"summary.json")["samples"]
        windows={k:[] for k in VARIANTS}
        support=[]
        for r in entries:
            e=r["candidate"]
            w0=s.bounds(e,clip,padding)
            assert w0==(r["startPts"],r["endPts"])
            w1=s.bounds(e,clip,SHORT)
            a,flags=adaptive(r,clip,obs,padding)
            allocations.update(flags)
            windows["W0"].append(Window(*w0,(r,)))
            windows["W1"].append(Window(*w1,(r,)))
            windows["W2"].append(a)
            peak=e["peakEvidence"]
            hold=e["candidateScore"]>=PRIORITY
            if hold:
                windows["priority"].append(Window(*w0,(r,)))
            components=peak["scoreComponents"]["combined"]
            close,change=(peak[k] for k in ("closingSpeedHeightPerSecond","relativeVelocityChangeHeightPerSecond"))
            fields=dict(distanceOnly=not (components["closing_speed"] or components["relative_velocity_change"]),
                        closingContribution=components["closing_speed"]>0,changeContribution=components["relative_velocity_change"]>0,
                        bothMissing=close is None and change is None,closingMissing=close is None,
                        changeMissing=change is None,observedHistory=peak["motionSupport"] is not None,
                        validLowClosing=close is not None and abs(close)<=.15,
                        validLowChange=change is not None and change<=.20,qualityFlags=bool(peak["qualityFlags"]))
            scores["all"].update(key for key,value in fields.items() if value)
            if hold: scores["priority"].update(key for key,value in fields.items() if value)
            for ep in e["pairEpisodes"]:
                for span in ep["evidenceIntervals"]:
                    support.append(tuple(round(Fraction(str(span[k]))/1000/tb) for k in ("startTimeMs","endTimeMs")))
        windows["grouped"]=organize(windows["W0"],obs)
        totals={}
        for variant,groups in windows.items():
            spans=[(w.start,w.end) for w in groups]
            distributions[variant].extend(float((b-a)*tb) for a,b in spans)
            totals[variant]=dict(entries=len(groups),cumulative=float(sum(b-a for a,b in spans)*tb),
                                 watch=float(s.interval_union(spans)*tb),overlappingInOrder=overlapping(groups))
        assert totals["grouped"]["watch"]==totals["W0"]["watch"]
        for case in segment_cases:
            relevant=[x for x in samples if x["caseId"]==case["caseId"] and "pair" in x]
            stats={k:event_coverage(v,case,relevant,tb) for k,v in windows.items()}
            archived=next(r["methods"]["combined"] for r in case_rows if r["caseId"]==case["caseId"])
            assert all(stats["W0"][k]==archived[k] for k in stats["W0"])
            case_reports.append(dict(event=numbered[case["caseId"]],visibility=case["visibility"],verified=bool(relevant),stats=stats))
        hard.extend(inspect_owner(clip,receipt["records"],entries,samples,windows,segment_cases,tb))
        segment_reports.append(dict(clip=clip["purpose"],totals=totals,frames=len(obs.frames),
                        episodes=sum(len(e["candidate"]["pairEpisodes"]) for e in entries),
                        support=float(s.interval_union(support)*tb)))
        base.write(OUT/f'local-windows-{clip["purpose"]}.json',{k:[
            dict(startPts=w.start,endPts=w.end,eventIds=[e["candidate"]["eventId"] for e in w.entries]) for w in v] for k,v in windows.items()})
        print(clip["purpose"],totals,flush=True)

    assert len(case_reports)==32 and sum(x["frames"] for x in segment_reports)==20729
    assert len(hard)==2 and sum(x["episodes"] for x in segment_reports)==2608
    summary={}
    for k in VARIANTS:
        dist=sorted(distributions[k])
        summary[k]={field:sum(r["totals"][k][field] for r in segment_reports)
                    for field in ("entries","watch","cumulative","overlappingInOrder")}
        summary[k]["length"]=dict(min=min(dist),median=median(dist),p90=dist[math.ceil(len(dist)*.9)-1],max=max(dist))
    assert summary["W0"]["entries"]==1390 and abs(summary["W0"]["watch"]-808.8333333333334)<1e-8
    assert abs(sum(x["support"] for x in segment_reports)-501.37806666666665)<1e-8
    base.write(OUT/"summary.json",dict(results=summary,segments=segment_reports,caseReports=case_reports,
                                      ownerCases=hard,episodeBoundaryReasons=allocations,composition=scores))
    with (OUT/"event-comparison.csv").open("x",encoding="utf8",newline="") as f:
        write=csv.writer(f)
        write.writerow(["event","initial_visibility","two_subject_reference","variant","near_peak","complete",
                        "same_pair_evidence","same_pair_complete"])
        for case in sorted(case_reports,key=lambda x:x["event"]):
            for variant,stats in case["stats"].items():
                write.writerow([case["event"],case["visibility"],int(case["verified"]),variant,
                                *(int(stats[k]) for k in ("near","complete","samePair","samePairComplete"))])


def audit():
    merged=[]
    overlap=Counter()
    structures=Counter()
    point_scores={"all":[],"priority":[]}
    for clip in base.read(p.OUT/"clips.json"):
        name=clip["purpose"]
        entries=list(p.rows(p.OUT/"D2/association"/name/"combined.jsonl"))
        tb=Fraction(clip["frames"][0]["sourceTimeBase"])
        windows=base.read(OUT/f"local-windows-{name}.json")
        events={r["candidate"]["eventId"]:r for r in entries}
        for group in windows["grouped"]:
            if len(group["eventIds"])==1:
                continue
            a,b=(events[k]["candidate"] for k in group["eventIds"])
            left=max(v["endFrameIndex"] for ep in a["pairEpisodes"] for v in ep["evidenceIntervals"])
            right=min(v["startFrameIndex"] for ep in b["pairEpisodes"] for v in ep["evidenceIntervals"])
            merged.append(dict(clip=name, gapMs=b["startTimeMs"]-a["endTimeMs"], observedBridgeFrames=right-left+1,
                               humanSameContest="UNKNOWN"))
        active=[]
        for row in sorted(entries,key=lambda r:r["startPts"]):
            active=[(end,pairs) for end,pairs in active if end>row["startPts"]]
            event=row["candidate"]
            ep=event["pairEpisodes"]
            pairs={tuple(e["pairTrackKeys"]) for e in ep}
            structures["multipleEpisodes"]+=len(ep)>1
            structures["multiplePairs"]+=len(pairs)>1
            structures["multipleEpisodesSamePair"]+=len(ep)>1 and len(pairs)==1
            for _,previous in active:
                kind=("sameSinglePair" if len(pairs)==1 and pairs==previous else
                      "sharedPairWithOtherPairs" if previous & pairs else "noSharedPair")
                overlap[kind]+=1
            active.append((row["endPts"],pairs))
            score=event["candidateScore"]
            point_scores["all"].append(score)
            if score>=PRIORITY:
                point_scores["priority"].append(score)
        for mode in ("W0","W1","W2"):
            assert len(windows[mode])==len(entries)
            for interval in windows[mode]:
                e,=(events[k] for k in interval["eventIds"])
                lo,hi=support_bounds(e["candidate"],tb)
                assert int(clip["start"]/tb)<=interval["startPts"]<=lo<=hi<=interval["endPts"]<=int(clip["end"]/tb)
    base.write(OUT/"organization-audit.json",dict(merges=merged,overlapEdges=overlap,structures=structures,
               scores={k:dict(min=min(a),median=median(a),max=max(a)) for k,a in point_scores.items()}))


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--audit",action="store_true")
    if cli.parse_args().audit:
        audit()
    else:
        evaluate()
