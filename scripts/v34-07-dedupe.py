"""Development-only event duplication and shared playback diagnostics."""
from collections import Counter, defaultdict
from itertools import combinations
from fractions import Fraction
import importlib
from statistics import mean

v=importlib.import_module("v34-07")
b=v.b
TAG=("V1","V2")


def overlapping(windows):
    groups=[]
    for lo,hi in sorted(windows):
        if groups and lo<groups[-1][1]:
            groups[-1][1]=max(hi,groups[-1][1])
        else:
            groups.append([lo,hi])
    return groups


def relation(a,z):
    p,q=set(a["seed"]["pair"]),set(z["seed"]["pair"])
    if p==q:
        return "same_seed_pair"
    if p&q:
        return "one_shared_seed_actor"
    return "disjoint_seed_pairs"


def run():
    diagnostics=b.read(v.OUT/"diagnostics.json")
    # The 05A-3 exports contain no explicit duplicate linkage. Do not infer identity
    # from two correct pair judgements on a shared window.
    records=diagnostics["cases"]
    assert not any(x.get("duplicateOf") for x in records.values())
    owner=b.read(v.root/"v34-02b-1/owner-review.json")["records"]
    evidence_path=v.OUT/"event-link-audit.json"
    audit=b.read(evidence_path) if evidence_path.exists() else []
    results,examples=defaultdict(dict),{}
    for tag in TAG:
        for short in v.q.runs:
            parts=[]
            for f in (v.OUT/short).glob("*-summary.json"):
                summary=b.read(f)
                part=summary["part"]
                tb=Fraction(summary["segment"]["timeBase"])
                items=b.read(v.OUT/short/f"{part}-{tag}.json")["processes"]
                windows=[x["window"] for x in items]
                combined=overlapping(windows)
                by_id={x["id"]:x for x in items}
                used=set()
                applied,bridged=[],[]
                for x in audit:
                    if (x["part"],x["tag"],x["finding"])!=(part,tag,"SAME_LOCAL_CONTEST_VISUAL_CHECK"):
                        continue
                    left,right=x["processIds"]
                    assert not used.intersection((left,right))
                    a,z=by_id[left],by_id[right]
                    assert [a["seed"]["pts"],z["seed"]["pts"]]==x["seedPts"]
                    assert max(a["window"][0],z["window"][0])<min(a["window"][1],z["window"][1])
                    used.update((left,right))
                    bridged.append([min(a["window"][0],z["window"][0]),max(a["window"][1],z["window"][1])])
                    applied.append(dict(processIds=[left,right],episodes=[a["episodes"],z["episodes"]],
                        evidence=x["evidence"]))
                reviewed_windows=[x["window"] for x in items if x["id"] not in used]+bridged
                assert overlapping(reviewed_windows)==combined
                edges=Counter()
                paired=set()
                exact_evidence=0
                for a,z in combinations(items,2):
                    if max(a["window"][0],z["window"][0])>=min(a["window"][1],z["window"][1]):
                        continue
                    key=relation(a,z)
                    edges[key]+=1
                    paired.update((a["id"],z["id"]))
                    aa={(tuple(h["pair"]),h["pts"]) for h in a["accepted"]}
                    zz={(tuple(h["pair"]),h["pts"]) for h in z["accepted"]}
                    exact_evidence+=bool(aa&zz)
                    if tag=="V1" and key not in examples:
                        examples[key]=dict(part=part,processes=[a["id"],z["id"]],sameWindow=a["window"]==z["window"],
                            rows=[dict(pts=p["seed"]["pts"],points=p["seed"]["points"],window=p["window"]) for p in (a,z)])
                cases={}
                for k in ("S04","S05","S29","S31","S32","X01","X02"):
                    x=records[k]
                    if x["partId"]==part:
                        cases[k]=x[tag]["ids"]
                historic={}
                for x in owner:
                    if x["partId"]==part:
                        historic[x["event"]]=[p["id"] for p in items if any(
                            h["pts"]==x["sourcePts"] for h in p["accepted"])]
                parts.append(dict(part=part,processes=len(items),exact=len({tuple(w) for w in windows}),
                    oldShared=summary["variants"][tag]["playback"],overlapGroups=len(combined),
                    pairedProcesses=len(paired),isolatedWindows=len(items)-len(paired),edgeCounts=edges,
                    exactEvidenceOverlap=exact_evidence,knownCases=cases,ownerKnownTimeOnly=historic,
                    watch=float(sum(z-a for a,z in combined)*tb),
                    visualGrouping=dict(entries=len(reviewed_windows),applied=applied,
                        durations=[float((z-a)*tb) for a,z in reviewed_windows]),
                    groupDurations=[float((z-a)*tb) for a,z in combined]))
            observed=[d for p in parts for d in p["groupDurations"]]
            results[tag][short]=dict(parts=parts,meanGroupSeconds=mean(observed) if observed else 0,
                                     maxGroupSeconds=max(observed,default=0))
    b.write(v.OUT/("event-dedupe-visual.json" if audit else "event-dedupe.json"),
            dict(results=results,examples=examples,audit=audit))


if __name__=="__main__":
    run()
