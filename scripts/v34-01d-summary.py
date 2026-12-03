"""Aggregate the 01D local evidence without publishing any private positions or IDs."""
from collections import Counter
import csv
import importlib
import math
from statistics import median

pipeline = importlib.import_module("v34-01d")
base, OUT = pipeline.base, pipeline.OUT
scoring = importlib.import_module("v34-01d-score")


def distribution(values):
    if not values:
        return None
    ordered = sorted(values)
    return dict(min=ordered[0], median=median(ordered), p90=ordered[math.ceil(len(ordered)*.9)-1],
                max=ordered[-1], count=len(ordered))


def samples_summary(samples):
    counts = Counter()
    for r in samples:
        counts["unknown"] += 2-len(r["known"])
        counts["known"] += len(r["known"])
        counts["pairFrames"] += len(r["known"])==2
        counts["detectionPairs"] += len(r["detection"])==2
        counts["trackPairs"] += len(r["tracks"])==2
        counts["sampleClosing"] += bool(r.get("closing"))
        counts["sampleChange"] += bool(r.get("change"))
        for label in r["known"]:
            d, t = r["detection"].get(label), r["tracks"].get(label)
            category = "both" if d and t else "detectionOnly" if d else "trackOnly" if t else "neither"
            counts[category] += 1
            if d and t:
                counts["sameDetectionIndex"] += d[0]==t["detectionIndex"]
    return counts


def runtime(group):
    if group=="D0":
        return dict(reused=20729, inferred=0, status="CACHED", inferenceSeconds=None, totalSeconds=None)
    paths = [OUT/group] + ([OUT/"D3-pilot"] if group=="D3" else [])
    runs = [base.read(p/"run.json") for p in paths]
    verified = [base.read(path/"verified.json") for path in paths]
    assert sum(v["frames"] for v in verified) == 20729
    for v in verified:
        if "resume" in v:
            runs.append(base.read(OUT/v["resume"]/"run.json"))
    assert sum(r["frames"] for r in runs)==20729
    telemetry = [s for run in runs for s in run["samples"]]
    return dict(status="COMPLETED", reused=sum(r["reused"] for r in runs),
                inferred=sum(r["inferred"] for r in runs), inferenceSeconds=sum(r["seconds"] for r in runs),
                totalSeconds=sum(r["elapsed"] for r in runs),
                allocatedMiB=max(r["allocated"] for r in runs if "allocated" in r)/2**20,
                reservedMiB=max(r["reserved"] for r in runs if "reserved" in r)/2**20,
                cardMiB=max(float(s["memory.used"]) for s in telemetry),
                minRamMiB=min(s["available"] for s in telemetry)/2**20,
                maxTemp=max(float(s["temperature.gpu"]) for s in telemetry))


def aggregate():
    clips = base.read(OUT/"clips.json")
    report = {}
    clip_rows = []
    event_rows = []
    for group in pipeline.GROUPS:
        path = OUT/group/"association"
        done = base.read(path/"complete.json")
        assert done["frames"] == 20729
        stats = [base.read(path/c["purpose"]/"summary.json") for c in clips]
        costs = {m: {k:sum(s["costs"][m][k] for s in stats) for k in ("entries","seconds")}
                 for m in scoring.METHODS}
        samples = [row for s in stats for row in s["samples"]]
        cases = [row for s in stats for row in s["cases"]]
        hist = Counter(r["visibility"] for r in cases)
        assert hist == {"VISIBLE_CONTACT":20,"NO_VISIBLE_CONTACT":12}
        event_results = {
            k: {m: {f: sum(r["methods"][m][f] for r in cases if r["visibility"]==k)
                    for f in ("near","complete","sampleVerified","samePair","samePairNear","samePairComplete")}
                for m in scoring.METHODS} for k in hist
        }
        for s in stats:
            a,b = (s["costs"][m] for m in scoring.METHODS)
            clip_rows.append([group,s["clip"],s["frames"],sum(s["detBins"].get(k,0) for k in ("high","low","excluded")),
                              s["observations"],len(s["trackLengths"]),s["motion"]["observations"],
                              s["motion"]["closing"],s["motion"]["change"],s["motion"]["bothMissing"],
                              a["entries"],f'{a["seconds"]:.6f}',b["entries"],f'{b["seconds"]:.6f}'])
        for vis,methods in event_results.items():
            for method, values in methods.items():
                event_rows.append([group,vis,method,hist[vis],*values.values()])
        report[group] = dict(
            run=runtime(group), detBins=sum((Counter(s["detBins"]) for s in stats), Counter()),
            trackingObservations=sum(s["observations"] for s in stats),
            associationSeconds=sum(s["tracker"]["associationSeconds"] for s in stats),
            frameRates=[s["tracker"]["frameRateForBufferScaling"] for s in stats],
            maxTimeLost=[s["tracker"]["maxTimeLostFrames"] for s in stats],
            resets=sum(len(s["tracker"]["resetEvents"]) for s in stats),
            trackObservations=distribution([x for s in stats for x in s["trackLengths"]]),
            trackSpan=distribution([x for s in stats for x in s["trackSpans"]]),
            contiguous=distribution([x for s in stats for x in s["contiguousLengths"]]),
            motion=sum((Counter(s["motion"]) for s in stats),Counter()),
            costs=costs, subjects=samples_summary(samples), eventResults=event_results,
            eventCounts=hist, historyCompetitors=done["historicalCompetition"],
        )
    hist = base.read(pipeline.quality.OUT/"historical-evidence.json")
    report["historicalD0"] = dict(
        sampleDetections=sum(len(r["det"]) for r in hist), sampleTracks=sum(len(r["track"]) for r in hist),
        sampleDetectionPairs=sum(len(r["det"])==2 for r in hist), sampleTrackPairs=sum(len(r["track"])==2 for r in hist))
    base.write(OUT/"summary.json",report)
    for name, header, data in (
        ("clips.csv", ["model","window","frames","boxes","track_observations","scoped_ids","pair_observations",
                       "closing_available","change_available","both_missing","distance_entries","distance_view_seconds",
                       "A_entries","A_view_seconds"], clip_rows),
        ("events.csv", ["model","initial_visibility","method","initial_events","time_near_peak","full_window",
                        "two_subject_reference_events","same_pair_evidence","same_pair_near","same_pair_full_window"], event_rows)):
        with (OUT/name).open("x",encoding="utf8",newline="") as out:
            writer = csv.writer(out)
            writer.writerow(header)
            writer.writerows(data)


if __name__ == "__main__":
    aggregate()
