"""Summarize MDE-01A-2 with owner-confirmed frames and cached evidence only."""
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
from statistics import median
import csv
import gzip
import json
import re

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "storage/experiments"
BASE, OUT = (STORE / n for n in ("mde-01a", "mde-01a-2"))
CLOSE = "closingSpeedHeightPerSecond"
CHANGE = "relativeVelocityChangeHeightPerSecond"
METRICS = ("score", "normalizedDistance", CLOSE, CHANGE)


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def pair(row):
    return tuple(sorted(int(t.rsplit(":T", 1)[1]) for t in row["pairTrackKeys"]))


def anchors(value, tb):
    for a, b, start, end in re.findall(r"(\d+)\s*\+\s*(\d+)\s*@\s*([\d.]+)(?:–([\d.]+))?s", value):
        yield tuple(sorted((int(a), int(b)))), round(Fraction(start)/tb), round(Fraction(end or start)/tb)


def union(ranges):
    end = float("-inf")
    total = 0
    for a, b in sorted(ranges):
        total += max(0, b-max(a, end))
        end = max(end, b)
    return total


def load_candidates(cases):
    config = json.loads((ROOT/"config/contact-interaction.dev.json").read_text(encoding="utf8"))
    queue, watch = {}, {}
    for method in ("combined", "distance-baseline"):
        queue[method] = {}
        seconds, count = 0, 0
        for part in sorted({c["partId"] for c in cases}):
            short = part.split("-")[1][:4]
            path = STORE/f"full-{short}"/part/f"{method}.jsonl"
            with path.open(encoding="utf8") as stream:
                records = list(map(json.loads, stream))
            tb, = {Fraction(r["candidate"]["sourceTimeBase"]) for r in records}
            for item in records:
                c, w = item["candidate"], item["window"]
                assert c["eventId"] == w["id"] and w["kind"] == "SOURCE"
                assert w["start"]["partId"] == w["end"]["partId"] == part
            for _, a, b in config["intervals"][short]:
                assert b-a == 135
                entries = [r for r in records if a <= r["candidate"]["peakSourcePts"]*tb < b]
                count += len(entries)
                seconds += union((max(a, r["window"]["start"]["sourcePts"]*tb),
                                  min(b, r["window"]["end"]["sourcePts"]*tb)) for r in entries)
            queue[method][part] = records
        watch[method] = dict(windows=count, seconds=float(seconds), pct=float(seconds/810*100))
    return queue, watch


def method_status(case, observations, records, tb):
    match, near, complete, peak = set(), set(), set(), set()
    episodes = []
    for entry in records:
        c, w = entry["candidate"], entry["window"]
        lo, hi = (int(case[k]) for k in ("startPts", "endPts"))
        if w["start"]["segmentId"] != case["segmentId"] or w["end"]["sourcePts"] < lo or w["start"]["sourcePts"] > hi:
            continue
        anchor = int(case["firstContactPts"] or case["startPts"])
        for e in c["pairEpisodes"]:
            key = tuple(e["pairTrackKeys"])
            refs = [r for r in observations if tuple(r["pairTrackKeys"]) == key and any(
                interval["startFrameIndex"] <= r["frameIndex"] <= interval["endFrameIndex"] for interval in e["evidenceIntervals"])]
            if not refs:
                continue
            match.add(c["eventId"])
            good = any(abs(r["sourcePts"]-anchor)*tb <= 2 for r in refs)
            if good:
                near.add(c["eventId"])
                if w["start"]["sourcePts"] <= lo <= hi <= w["end"]["sourcePts"]:
                    complete.add(c["eventId"])
            if any(r["sourcePts"] == c["peakSourcePts"] and
                   r["pairTrackKeys"] == c["peakEvidence"]["pairTrackKeys"] for r in refs):
                peak.add(c["eventId"])
            episodes.append((c["eventId"], key, e["startTimeMs"], e["endTimeMs"]))
    return dict(events=sorted(match), near=sorted(near), complete=sorted(complete), peak=sorted(peak), episodes=episodes)


def extremes(rows):
    return {key: choose(((r[key], r["timeMs"]) for r in rows if r[key] is not None),
                        key=lambda item:item[0], default=None)
            for key, choose in zip(METRICS, (max,min,max,max))}


def main():
    cases = read_csv(BASE/"mde01a-32events-index.csv")
    reviews = read_csv(OUT/"mde01a2-chat-review.csv")
    rivals = read_csv(OUT/"mde01a2-competitors-review.csv")
    assert len(cases) == len(reviews) == 32
    assert [r["caseId"] for r in reviews] == [c["caseId"] for c in cases]
    assert len(rivals) == 19 and all(r["human_decision"] for r in rivals)
    details = defaultdict(list)
    with gzip.open(BASE/"mde01a-32events-frames.jsonl.gz","rt",encoding="utf8") as stream:
        for row in map(json.loads, stream):
            details[row["caseId"]].append(row)
    assert sum(map(len, details.values())) == 196495
    queue, watch = load_candidates(cases)
    peak_causes = {}
    with gzip.open(BASE/"mde01a-peak-causes.jsonl.gz","rt",encoding="utf8") as stream:
        for row in map(json.loads, stream):
            peak_causes[row["eventId"]] = row
    result, pairs, counts = [], [], defaultdict(Counter)
    for n, (case, review) in enumerate(zip(cases, reviews), 1):
        tb = Fraction(case["timeBase"])
        key = case["caseId"]
        rows = details[key]
        named = list(anchors(review["true_pair_ids"], tb))
        confirmed = [r for r in rows if any(pair(r) == ids and a <= r["sourcePts"] <= b for ids,a,b in named)]
        assert all(any(pair(r)==ids and a<=r["sourcePts"]<=b for r in confirmed) for ids,a,b in named), n
        mappings = {(pair(r),tuple(r["trackBlocks"])) for r in confirmed}
        same_blocks = [r for r in rows if (pair(r),tuple(r["trackBlocks"])) in mappings]
        measures = {k: method_status(case, confirmed, records[case["partId"]], tb) for k,records in queue.items()}
        a = measures["combined"]
        assert bool(a["events"]) == any(r["inACandidate"] for r in confirmed), n
        kind = "two_ids" if confirmed else ("one_id" if "+" in review["true_pair_ids"] else "unknown")
        stratum = counts[case["visibility"]]
        stratum[kind] += 1
        for method, status in measures.items():
            for field in ("events", "near", "complete", "peak"):
                stratum[method+"_"+field] += bool(status[field])
        stratum["selectedAFrame"] += any(r["selectedAFrame"] for r in confirmed)
        near_phases = {}
        if confirmed:
            center = int(case["firstContactPts"] or case["startPts"])
            for field in (CLOSE, CHANGE):
                for phase, valid in (("before",lambda d:-.4<=d<0),("at",lambda d:d==0),("after",lambda d:0<d<=.4)):
                    near_phases[field+"_"+phase] = sum(r[field] is not None and valid(float((r["sourcePts"]-center)*tb))
                                                       for r in same_blocks)
                    stratum[field+"_"+phase] += bool(near_phases[field+"_"+phase])
        by_block = [extremes([r for r in same_blocks if (pair(r),tuple(r["trackBlocks"])) == k]) for k in sorted(mappings)]
        episode_rows = [r for r in same_blocks if any(tuple(r["pairTrackKeys"])==k and lo<=r["timeMs"]<=hi
                        for _,k,lo,hi in a["episodes"])]
        episode_speed = {}
        for field in (CLOSE, CHANGE):
            episode_speed[field] = sum(r[field] is not None for r in episode_rows)
        peaks = [peak_causes[k] for k in a["peak"]]
        result.append(dict(number=n, initial=case["visibility"], subject=kind, matchedFrames=len(confirmed),
                           AFrames=sum(r["inACandidate"] for r in confirmed), methods=measures,
                           motionAt=[{k:r[k] for k in ("sourcePts",CLOSE,CHANGE,"closingUnavailableReason",
                                       "velocityChangeUnavailableReason","qualityFlags","trackBlocks")} for r in confirmed],
                           phase=near_phases, extrema=by_block, episodeSpeed=episode_speed,
                           episodeExtrema=extremes(episode_rows),
                           trueCandidatePeaks=peaks))
        for rival in rivals:
            if rival["caseId"]!=key:
                continue
            pts=int(rival["sourcePts"])
            ids=tuple(sorted(int(v) for v in rival["pair"].split("+")))
            opp, = [r for r in rows if r["sourcePts"]==pts and pair(r)==ids]
            actual, = [r for r in confirmed if r["sourcePts"]==pts]
            pairs.append(dict(number=n, decision=rival["human_decision"],
                              target={k:actual[k] for k in METRICS}, other={k:opp[k] for k in METRICS}))
    stats = {}
    confirmed_negative = [r for r in pairs if r["decision"]=="CONFIRMED_UNRELATED"]
    for field in METRICS:
        by_event = defaultdict(list)
        for r in confirmed_negative:
            a,b=r["target"][field],r["other"][field]
            if a is not None and b is not None:
                by_event[r["number"]].append((b-a) if field=="normalizedDistance" else (a-b))
        stats[field] = dict(pairs=sum(map(len,by_event.values())), events=len(by_event),
                            wins=sum(all(v>0 for v in ds) for ds in by_event.values()),
                            ties=sum(min(ds)==0 for ds in by_event.values()),
                            top3=sum(sum(v<=0 for v in ds)<3 for ds in by_event.values()),
                            medianWorstMargin=median(map(min,by_event.values())) if by_event else None)
    doc = dict(cohorts=counts, watch=watch, competitors=Counter(r["decision"] for r in pairs),
               ranking=stats, records=result, comparisons=pairs)
    (OUT/"mde01a2-final-analysis.json").write_text(json.dumps(doc,ensure_ascii=False,indent=2),encoding="utf8")
    public = [{"section":section,"metric":kind,"measure":k,"value":v}
              for section in ("cohorts","watch","ranking") for kind,values in doc[section].items()
              for k,v in values.items()]
    public.extend({"section":"competitors","metric":k,"measure":"count","value":v}
                  for k,v in doc["competitors"].items())
    with (OUT/"mde01a2-aggregates.csv").open("w",encoding="utf-8-sig",newline="") as stream:
        writer = csv.DictWriter(stream,fieldnames=["section","metric","measure","value"])
        writer.writeheader()
        writer.writerows(public)
    print(json.dumps({k:doc[k] for k in ("cohorts","watch","competitors","ranking")},indent=2))


if __name__ == "__main__":
    main()
