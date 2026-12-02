"""Compare post-generation score budgets for the three development matches."""
import argparse
import csv
import json
import math
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from pathlib import Path
from runpy import run_path
from statistics import mean, median, quantiles

base = run_path(str(Path(__file__).with_name("summarize-contact-development.py")))
ROOT, RUNS, read, rows, union, latest, seconds = (base[k] for k in
    ("ROOT", "RUNS", "read", "rows", "union", "latest", "seconds"))
CASES = {"CONTACT-8caceba2ca90a967", "CONTACT-08786185b8e3525d", "CONTACT-b886fecfb5548f6f",
         "CONTACT-a4d5c0c3a1f7c113", "CONTACT-3c395092225eef9b", "CONTACT-831114b066e64b5a"}
RULES = {"A": .30, "score40": .40, "score50": .50, "score60": .60, "score70": .70,
         "top10": .10, "top25": .25, "top50": .50}


def describe(group):
    if not group:
        return {}
    values = [r["score"] for r in group]
    return dict(n=len(group), quartiles=quantiles(values, n=4, method="inclusive") if len(values)>1 else values*3,
                scoreBins=[sum(a<=v<b for v in values) for a,b in zip((.3,.4,.5,.6,.7),(.4,.5,.6,.7,1.01))],
                meanContributions=[mean(r["terms"][j] for r in group) for j in range(3)],
                missing=Counter(r["missing"] for r in group), medianSupportMs=median(r["support"] for r in group))


def analyze(mid, folder):
    parts = sorted((ROOT/"storage/experiments"/folder).glob(mid+"-P*"))
    state = read(ROOT/"storage/annotations/full-match/INITIAL"/("owner-"+mid+".json"))
    segments = {s["segmentId"]:s for p in parts for s in read(p/"segments.json")}
    cover = defaultdict(list)
    for s in segments.values():
        for entry in state["coverage"]:
            if entry["partId"] != s["partId"]:
                continue
            assert entry["timeBase"] == s["timeBase"]
            a,b = entry["range"]
            a,b = max(a,s["sourceStartPts"]),min(b,s["sourceEndPts"])
            if a<b:
                cover[s["continuityId"]].append((seconds(s,a),seconds(s,b)))
    cover = {k:union(v) for k,v in cover.items()}
    duration = sum(b-a for spans in cover.values() for a,b in spans)
    candidates = []
    for part in parts:
        for row in rows(part/"combined.jsonl"):
            c,w = row["candidate"],row["window"]
            p = c["peakEvidence"]
            assert c["matchId"]==mid and w["id"]==c["eventId"] and c["partId"]==part.name
            s = segments[w["start"]["segmentId"]]
            assert w["kind"]=="SOURCE" and w["end"]["segmentId"]==s["segmentId"]
            assert s["sourceStartPts"]<=w["start"]["sourcePts"]<w["end"]["sourcePts"]<=s["sourceEndPts"]
            a,t,b = [seconds(s,x) for x in (w["start"]["sourcePts"],c["peakSourcePts"],w["end"]["sourcePts"])]
            terms = [p["scoreComponents"]["combined"][k] for k in ("distance","closing_speed","relative_velocity_change")]
            assert a<=t<b and math.isclose(sum(terms),c["candidateScore"],abs_tol=1e-9)
            support, = [i["endTimeMs"]-i["startTimeMs"] for ep in c["pairEpisodes"]
                        if ep["pairTrackKeys"]==p["pairTrackKeys"] for i in ep["evidenceIntervals"]
                        if i["startFrameIndex"]<=c["peakFrameIndex"]<=i["endFrameIndex"]]
            missing = "".join(str(int(p[k] is None)) for k in ("closingSpeedHeightPerSecond","relativeVelocityChangeHeightPerSecond"))
            candidates.append(dict(id=c["eventId"],score=c["candidateScore"],a=a,b=b,t=t,cid=s["continuityId"],
                                   support=support,terms=terms,missing=missing))
    candidates.sort(key=lambda r:(-r["score"],r["id"]))
    assert len(set(r["id"] for r in candidates))==len(candidates)
    groups = defaultdict(list)
    for r in candidates:
        if any(lo<=r["t"]<hi for lo,hi in cover.get(r["cid"],[])):
            groups[r["cid"]].append(r)
    for g in groups.values():
        g.sort(key=lambda r:r["t"])
    events, cohorts, cuts = [], defaultdict(list), []
    for e in latest(state):
        if e["visibility"] not in ("VISIBLE_CONTACT","NO_VISIBLE_CONTACT"):
            continue
        positive = e["visibility"]=="VISIBLE_CONTACT"
        timepoints = [e["start"],e["firstContact"] if positive else e["start"],e["end"]]
        segs = [segments[x["segmentId"]] for x in timepoints]
        cid = segs[0]["continuityId"]
        assert all(s["continuityId"]==cid for s in segs)
        a,t,b = [seconds(s,x["sourcePts"]) for s,x in zip(segs,timepoints)]
        if not any(lo<=a and b<=hi+1e-8 for lo,hi in cover[cid]):
            continue
        g = groups[cid]
        def between(lo,hi):
            key = lambda r:r["t"]
            return g[bisect_left(g,lo,key=key):bisect_right(g,hi,key=key)]
        inside = between(a,b)
        if inside:
            cohorts[e["visibility"]].append(max(inside,key=lambda r:r["score"]))
        near = between(t-2,t+2)
        full = [r for r in near if r["a"]<=a and r["b"]>=b]
        ref = dict(id=e["id"],part=timepoints[1]["partId"],pts=timepoints[1]["sourcePts"])
        if positive and near and not full:
            def deficits(r):
                return max(0,r["a"]-a),max(0,b-r["b"])
            best = min(near,key=lambda r:(sum(deficits(r)),abs(r["t"]-t),r["id"]))
            left,right = deficits(best)
            cuts.append(dict(**ref,left=left,right=right,window=best["id"],contestSeconds=b-a))
        events.append((positive,ref,{r["id"] for r in near},{r["id"] for r in full}))
    assert len(candidates)==len({r["id"] for r in candidates if r["score"]>=RULES["A"]})
    output, losses = [], {}
    for rule,value in RULES.items():
        kept = (candidates[:math.floor(len(candidates)*value)] if rule.startswith("top")
                else [r for r in candidates if r["score"]>=value])
        ids = {r["id"] for r in kept}
        spans = defaultdict(list)
        for r in kept:
            for lo,hi in cover.get(r["cid"],[]):
                a,b=max(lo,r["a"]),min(hi,r["b"])
                if a<b:
                    spans[r["cid"]].append((a,b))
        watch = sum(b-a for v in spans.values() for a,b in union(v))
        counts = Counter()
        lost = []
        for pos,ref,near,full in events:
            if pos:
                counts["near"] += bool(ids & near)
                counts["full"] += bool(ids & full)
                if (near and not ids & near) or (full and not ids & full):
                    lost.append(dict(**ref,lostNear=bool(near and not ids & near),lostFull=bool(full and not ids & full)))
            else:
                counts["difficultNear"] += bool(ids & near)
        losses[rule]=lost
        output.append(dict(match=mid,rule=rule,minKept=min(r["score"] for r in kept),kept=len(ids),total=len(candidates),
                           watchSeconds=round(watch,6),checkedSeconds=round(duration,6),watchPct=round(100*watch/duration,6),
                           visibleInitial=sum(pos for pos,*_ in events),difficultInitial=sum(not pos for pos,*_ in events),
                           **counts,lostNear=sum(x["lostNear"] for x in lost),lostFull=sum(x["lostFull"] for x in lost),
                           caseIds=" ".join(sorted(CASES & ids))))
    detail=dict(revision=state["revision"],all=describe(candidates),process={k:describe(v) for k,v in cohorts.items()},
                cuts=cuts,losses=losses,cases=[r for r in candidates if r["id"] in CASES])
    return output,detail


def plot_thresholds(table, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.family":"Microsoft YaHei","svg.fonttype":"none","svg.hashsalt":"framecall11c"})
    fig, ax = plt.subplots(figsize=(7.6, 3.8), layout="constrained")
    thresholds = list(RULES.values())[:5]
    points = [[r for r in table if r["rule"]==rule] for rule in list(RULES)[:5]]
    for key,label,color in [("watchPct","观看占比（三场等权）","#155976"),("near","有邻峰 / 264","#b44f24"),
                            ("full","完整单窗 / 264","#54723b")]:
        values = [mean(r[key] for r in group) if key=="watchPct" else
                  100*sum(r[key] for r in group)/sum(r["visibleInitial"] for r in group) for group in points]
        ax.plot(thresholds,values,"o-",label=label,color=color,linewidth=2)
    ax.set(xlabel="A 事件峰值分数下限",ylabel="占比（%）",ylim=(0,105),xticks=thresholds)
    ax.grid(axis="y",alpha=.22)
    ax.legend(loc="lower left",fontsize=8,framealpha=.9)
    fig.savefig(path,format="svg",metadata={"Date":None})
    plt.close(fig)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out",type=Path,help="New local output directory; details contain private study records")
    out=parser.parse_args().out
    out.mkdir(parents=True,exist_ok=False)
    table,details=[],{}
    for mid,folder in RUNS.items():
        result,details[mid]=analyze(mid,folder)
        table.extend(result)
    with (out/"review-budget.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=table[0].keys(),lineterminator="\n")
        writer.writeheader()
        writer.writerows(table)
    plot_thresholds(table,out/"thresholds.svg")
    (out/"details.json").write_text(json.dumps(details,indent=2),encoding="utf8")
