"""Compare development-only queues with owner INITIAL for diagnostics, never formal scores."""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
import json
from runpy import run_path

replay = run_path(str(Path(__file__).with_name("compare-contact-development.py")))
ROOT, RUNS, read, rows = (replay[k] for k in ("ROOT","RUNS","read","rows"))
audit = run_path(str(Path(__file__).with_name("audit-development-contact.py")))
union, latest = audit["union"], audit["latest"]


def seconds(seg, pts):
    return seg["matchStartMs"]/1000 + (pts-seg["sourceStartPts"])*float(Fraction(seg["timeBase"]))


def summarize(mid, folder, output):
    run = ROOT/"storage/experiments"/folder
    parts = sorted(run.glob(mid+"-P*"))
    segments = {s["segmentId"]:s for p in parts for s in read(p/"segments.json")}
    state = read(ROOT/"storage/annotations/full-match/INITIAL"/("owner-"+mid+".json"))
    coverage = defaultdict(list)
    for s in segments.values():
        for c in state["coverage"]:
            if c["partId"] == s["partId"]:
                assert c["timeBase"] == s["timeBase"]
                a,b = c["range"]
                a,b = max(a,s["sourceStartPts"]),min(b,s["sourceEndPts"])
                if a < b:
                    coverage[s["continuityId"]].append((seconds(s,a),seconds(s,b)))
    coverage = {k:union(v) for k,v in coverage.items()}
    eligible = sum(b-a for spans in coverage.values() for a,b in spans)
    queues = {k:defaultdict(list) for k in ("A","Bfixed","Bcontext")}
    def add(method, seg_id, ident, pts, window):
        s = segments[seg_id]
        a,b = window
        assert s["sourceStartPts"] <= a <= pts < b <= s["sourceEndPts"]
        queues[method][s["continuityId"]].append((seconds(s,pts),ident,seconds(s,a),seconds(s,b)))
    a_ids = set()
    for p in parts:
        for row in rows(p/"combined.jsonl"):
            c,w = row["candidate"],row["window"]
            a_ids.add(c["eventId"])
            add("A",w["start"]["segmentId"],c["eventId"],c["peakSourcePts"],[w[k]["sourcePts"] for k in ("start","end")])
    reasons, dropped, links = Counter(),Counter(),defaultdict(list)
    merged = secondary = 0
    b_ids = set()
    for r in rows(output/(mid+".jsonl")):
        assert r["id"] not in b_ids
        b_ids.add(r["id"])
        merged += len(r["episodes"])-1
        secondary += not r["kept"]
        for e in r["episodes"]:
            parent = e["ref"].split("/")[0]
            links[parent].append([r["id"],r["kept"],e["reason"]])
            reasons[e["reason"]] += 1
            if not r["kept"]:
                dropped[e["reason"]] += 1
        if r["kept"]:
            for key,method in [("fixed","Bfixed"),("context","Bcontext")]:
                add(method,r["segmentId"],r["id"],r["peakPts"],r[key])
    assert a_ids == links.keys()
    totals, peaks = {},{}
    for method,groups in queues.items():
        duration = unions = count = intersecting = 0
        peaks[method] = {}
        for cid,entries in groups.items():
            entries.sort()
            spans = [(max(a,lo), min(b,hi)) for _,_,a,b in entries
                     for lo,hi in coverage.get(cid,[]) if a < hi and lo < b]
            merged_spans = union(spans)
            unions += len(merged_spans)
            duration += sum(b-a for a,b in merged_spans)
            count += len(entries)
            intersecting += sum(any(a<hi and lo<b for lo,hi in coverage.get(cid,[])) for t,i,a,b in entries)
            valid = [e for e in entries if any(lo<=e[0]<hi for lo,hi in coverage.get(cid,[]))]
            peaks[method][cid] = ([e[0] for e in valid],valid)
        totals[method] = dict(candidates=count,windowsMeetingCoverage=intersecting,unions=unions,
                              seconds=round(duration,3),percent=round(100*duration/eligible,4))
    for cid,entries in queues["Bfixed"].items():
        assert [e[:2] for e in entries] == [e[:2] for e in queues["Bcontext"][cid]]
    def point(p):
        s = segments[p["segmentId"]]
        assert s["partId"]==p["partId"] and s["timeBase"]==p["timeBase"]
        return s["continuityId"],seconds(s,p["sourcePts"])
    events = []
    for e in latest(state):
        origin = e.get("firstContact") or e["start"]
        cid,t = point(origin)
        start, end = point(e["start"]),point(e["end"])
        assert start[0] == cid == end[0]
        result = dict(event=e["id"],start=e["start"],end=e["end"],part=origin["partId"],sourcePts=origin["sourcePts"],
                      sourceSeconds=round(origin["sourcePts"]*float(Fraction(origin["timeBase"])),3),
                      visibility=e["visibility"],crossPart=e["start"]["partId"] != e["end"]["partId"],
                      eligible=any(lo<=start[1] and end[1]<=hi+1e-8 for lo,hi in coverage[cid]))
        for method in queues:
            times,entries = peaks[method].get(cid,([],[]))
            near = entries[bisect_left(times,t-2):bisect_right(times,t+2)]
            covering = [i for _,i,a,b in near if a<=start[1] and b>=end[1]]
            info = dict(near=len(near),completeAny=len(covering),coveringIds=covering)
            if method == "Bcontext":
                info["newCuts"] = [dict(id=i,startSeconds=round(max(0,a-start[1]),3),
                                        endSeconds=round(max(0,end[1]-b),3)) for _,i,a,b in near
                                   if i in result["Bfixed"]["coveringIds"] and i not in covering]
            if near:
                peak, ident, a, b = min(near,key=lambda x:(abs(x[0]-t),x[1]))
                info.update(nearest=ident,offset=round(peak-t,3),cutStart=round(max(0,a-start[1]),3),
                            cutEnd=round(max(0,end[1]-b),3))
            result[method] = info
        assert result["Bfixed"].get("nearest") == result["Bcontext"].get("nearest")
        if result["A"]["near"] and not result["Bfixed"]["near"]:
            result["descendantsOfNearestA"] = links[result["A"]["nearest"]]
        events.append(result)
    visible = [e for e in events if e["visibility"]=="VISIBLE_CONTACT" and e["eligible"]]
    for method in queues:
        totals[method].update(near=sum(bool(e[method]["near"]) for e in visible),
                              completeAny=sum(bool(e[method]["completeAny"]) for e in visible),
                              nearestStartCut=sum(e[method].get("cutStart",0)>0 for e in visible),
                              nearestEndCut=sum(e[method].get("cutEnd",0)>0 for e in visible))
    return dict(matchId=mid,revision=state["revision"],eligibleSeconds=round(eligible,3),
                initialVisibility=Counter(e["visibility"] for e in events),visibleEligible=len(visible),
                outsideChecked=[e["event"] for e in events if not e["eligible"]],
                totals=totals,episodeReasons=reasons,secondaryEpisodes=dropped,joinedBoundaries=merged,
                secondaryCandidates=secondary,events=events)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out",type=Path)
    args = parser.parse_args()
    results = [summarize(mid,folder,args.out) for mid,folder in RUNS.items()]
    (args.out/"comparison.json").write_text(json.dumps(results,indent=2),encoding="utf8")
    for result in results:
        print(json.dumps({k:v for k,v in result.items() if k!="events"}))
