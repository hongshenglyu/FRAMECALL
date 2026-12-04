"""Offline pilot. Keep full expansion gated by the three reference cases."""
import argparse
import hashlib
import importlib
from collections import Counter
from fractions import Fraction
from statistics import mean, median

h = importlib.import_module("v34-02b-1")
s, base = h.s, h.base
root = base.STORE
audit = root / "v34-03b-2a/owner-roi-followup"
CONFIG = s.SETTINGS / "contact-candidates.json"
CASES = {
    "74AA-check": {72252412: "unrelated", 73624912: "unrelated"},
    "152F-design": {67353869: "continuous_contest"},
}
MOTION_FIELDS = ("closingSpeedHeightPerSecond", "relativeVelocityChangeHeightPerSecond")


def sustained_separation(previous, timestamp, distance, limit, duration):
    if distance <= limit:
        return None, False
    onset = timestamp if previous is None else previous
    return onset, timestamp - onset + 1e-6 >= duration


def inspect_pair(obs, pair, start, target, stop, renewed_support=()):
    """The end may follow the last support. Score and W0 remain original."""
    cfg = obs.config
    duration = cfg["motion"]["window_ms"]
    near = cfg["scoring"]["near_distance"]
    trace = h.features.FeatureStream(cfg)
    warm = start
    while warm - 1 in obs.frames and obs.frames[start]["timeMs"] - obs.frames[warm - 1]["timeMs"] <= duration:
        warm -= 1
    onset = None
    connected = start == target
    samples = []
    for i in range(warm, stop + 1):
        frame = obs.frames[i]
        actors = [t for t in frame["tracks"] if t["trackKey"] in pair]
        feat = next(trace.process(dict(frame, tracks=actors)), {})
        if i <= start:
            continue
        item = obs.supported_pair(i, pair, obs.frames[i - 1])
        if item is None:
            return dict(connected=connected, reason="UNKNOWN_OBSERVATION", endPts=None, observed=samples)
        _, distance = item
        samples.append(dict(pts=frame["sourcePts"], distance=distance, points=feat.get("points"),
                            **{k:feat.get(k) for k in MOTION_FIELDS}))
        onset, separated = sustained_separation(onset, frame["timeMs"], distance, near, duration)
        if i in renewed_support:
            onset, separated = None, False
        if separated:
            end = next(r["sourcePts"] for r in obs.frames.values() if r["timeMs"] == onset)
            return dict(connected=connected, reason="SUSTAINED_SEPARATION", endPts=end, observed=samples)
        if i == target:
            connected = distance <= near
    return dict(connected=connected, reason="UNKNOWN_SCOPE_END", endPts=None, observed=samples)


def episode_samples(edge, side, originals):
    index = 0 if side == "p" else 1
    ep = edge[side]
    return originals[edge["ids"][index]]["episodes"][ep["i"]]["samples"]


def check_join(obs, frames, edge, originals):
    """Check the active outgoing pair and the arriving pair at the hand-off."""
    first, last = sorted(("p", "q"), key=lambda side: edge[side]["first"])
    out_pair, in_pair = (edge[side]["pair"] for side in (first,last))
    arrival = frames[edge[last]["first"]]
    last_out = max((i for _,i,_ in episode_samples(edge,first,originals) if i<=arrival), default=None)
    if last_out is None:
        return "NO_PRECEDING_SUPPORT", [], None
    gap = obs.frames[arrival]["timeMs"] - obs.frames[last_out]["timeMs"]
    if gap > obs.config["merging"]["shared_anchor_gap_ms"]:
        return "STALE_SHARED_ACTOR", [], None
    near = obs.config["merging"]["shared_anchor_distance_heights"]
    steps = range(last_out,arrival+1)
    if any(i-1 not in obs.frames for i in steps):
        return "UNKNOWN_OBSERVATION", [], None
    old = [obs.supported_pair(i,out_pair,obs.frames[i-1]) for i in steps]
    new = obs.supported_pair(arrival,in_pair,obs.frames[arrival-1])
    if new is None or any(row is None for row in old):
        return "UNKNOWN_OBSERVATION", [], None
    distances = [row[1] for row in old]
    if max(*distances, new[1]) > near:
        return "DETACHED_OR_SPATIALLY_DISTINCT", [], None
    return "LOCAL_JOIN_FOR_VISUAL_REVIEW", distances + [new[1]], arrival


def baseline(meta, kept):
    durations = [float((e["endPts"]-e["startPts"])*Fraction(meta["timeBase"])) for e in kept]
    return (len(kept),sum(len(e["episodes"]) for e in kept),durations,
            float(s.interval_union((e["startPts"],e["endPts"]) for e in kept)*Fraction(meta["timeBase"])))


def run(out):
    out.mkdir(exist_ok=True)
    cfg=base.read(CONFIG)
    kept=base.read(audit/"full-kept.json")
    metrics={k:[] for k in ("P0","P1")}
    p1_map={}
    checked, shared = [], []
    for meta in base.read(root/"v34-03b/index.json"):
        name=meta["name"]
        entries=base.read(root/"v34-03b"/f"{name}.json")["entries"]
        originals={e["candidate"]["eventId"]:e for e in entries}
        selected=set(kept[name])
        p1=[originals[k] for k in kept[name]]
        p1_map[name]=[dict(id=e["candidate"]["eventId"], start=e["startPts"], end=e["endPts"],
                           pairEpisodes=e["candidate"]["pairEpisodes"]) for e in p1]
        for k,rows in (("P0",entries),("P1",p1)):
            metrics[k].append(baseline(meta,rows))
        if name not in ("74AA-check","0587-design","152F-design"):
            continue
        local=base.read(audit/f"{name}.json")
        roi_path=root/"v34-03b-2a"/f"{name}-owner-roi.json"
        assert hashlib.sha256(roi_path.read_bytes()).hexdigest()==local["sha256"]
        lo,hi=local["pts"]
        roi=base.read(roi_path)["region"]["near"]
        obs=h.Observations(s.pipeline.rows(s.OUT/"D2/association"/name/"tracks.jsonl"),cfg)
        frames={f["sourcePts"]:i for i,f in obs.frames.items()}
        stop=max(i for p,i in frames.items() if lo<=p<hi)
        tb=Fraction(meta["timeBase"])
        for edge in local["edges"]:
            assert set(edge["ids"])<=selected
            if edge["shared"]==1:
                reason,distances,arrival=check_join(obs,frames,edge,originals)
                shared.append(dict(clip=name,reason=reason,distances=distances,arrivalFrame=arrival,edge=edge))
                continue
            earlier,later=sorted(("p","q"),key=lambda side:edge[side]["first"])
            prior,new=edge[earlier],edge[later]
            expected=CASES.get(name,{}).get(prior["last"])
            if expected is None:
                continue
            pair=prior["pair"]
            assert pair==new["pair"]
            x0,y0,x1,y1=roi
            seed=next((i for pts,i,points in episode_samples(edge,earlier,originals)
                       if lo<=pts<hi and all(x0<=x<=x1 and y0<=y<=y1 for x,y,_ in points)
                       and all(obs.tracks[i].get(k,(None,None))[1] for k in pair)), None)
            assert seed is not None
            renewal={i for pts,i,_ in episode_samples(edge,later,originals) if lo<=pts<hi}
            trace=inspect_pair(obs,pair,frames[prior["last"]],frames[new["first"]],stop,renewal)
            original_windows=[(originals[k]["startPts"],originals[k]["endPts"]) for k in edge["ids"]]
            start,end=min(a for a,b in original_windows),max(b for a,b in original_windows)
            ids=edge["ids"] if trace["connected"] else []
            process=dict(processId=f"{name}:{seed}", candidates=ids, startPts=obs.frames[seed]["sourcePts"],
                         lastSupportPts=new["last"] if ids else prior["last"], activePair=pair,
                         initialEpisode=dict(candidateId=edge["ids"][0 if earlier=="p" else 1],index=prior["i"]),
                         lastObserved=trace["observed"][-1] if trace["observed"] else None,
                         joinReason="CONTINUOUS_CLOSE_PAIR" if ids else "INSUFFICIENT_CONTINUITY",
                         endReason=trace["reason"], endPts=trace["endPts"],
                         windows=original_windows, mediaWindow=[start,end] if ids else None,
                         extraSeconds=float((end-start-s.interval_union(original_windows))*tb) if ids else 0)
            process["children"]=[dict(candidateId=k, episodes=originals[k]["candidate"]["pairEpisodes"],
                                      peaks=[p["peak"]["sourcePts"] for p in originals[k]["episodes"]]) for k in ids]
            checked.append(dict(clip=name,expected=expected,edge=edge,trace=trace,process=process))
    assert len(checked)==3 and len(shared)==205
    outcomes=Counter("UNKNOWN" if not r["trace"]["connected"] and r["expected"]=="continuous_contest" else
                     "CORRECT_JOIN" if r["trace"]["connected"] and r["expected"]=="continuous_contest" else
                     "WRONG_JOIN" if r["trace"]["connected"] else "CORRECT_SEPARATE" for r in checked)
    summary={}
    for k,rows in metrics.items():
        durations=[x for row in rows for x in row[2]]
        summary[k]=dict(entries=sum(r[0] for r in rows),episodes=sum(r[1] for r in rows),
                        watch=sum(r[3] for r in rows),mean=mean(durations),median=median(durations),maximum=max(durations))
    assert [summary[k]["entries"] for k in ("P0","P1")]==[1390,964]
    assert outcomes["WRONG_JOIN"] or outcomes["UNKNOWN"], "Pilot passed; review before extending P2"
    summary["P2"]=dict(full="NOT_RUN",outcomes=dict(outcomes),
                       endReasons=dict(Counter(r["trace"]["reason"] for r in checked)),
                       extraSeconds=sum(r["process"]["extraSeconds"] for r in checked),
                       joinsByReason=dict(Counter(r["reason"] for r in shared)))
    base.write(out/"pilot.json",dict(configSha256=hashlib.sha256(CONFIG.read_bytes()).hexdigest(),
                                    summary=summary,cases=checked,shared=shared))
    base.write(out/"p1-mapping.json",p1_map)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",default=root/"v34-03b-2b",type=type(root))
    run(parser.parse_args().out)
