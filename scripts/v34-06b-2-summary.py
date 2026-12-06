"""Summarize existing development caches without loading tracks or truth."""
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from statistics import mean, median
import json
import math

STORE = Path(__file__).resolve().parents[1] / "storage/experiments"
RUNS = {
    "74AA": ("v34-05a-full-74AA", "E2026-74AA541E7B"),
    "0587": ("v34-06b-2", "E2026-05874991CE"),
    "152F": ("v34-06b-1", "E2025-152F696FA9"),
}
METHODS = ("distance-baseline", "combined", "without-closing-speed",
           "without-relative-velocity-change")


def load(path):
    return json.loads(path.read_bytes())


def union(ranges):
    total = edge = 0
    for lo, hi in sorted(ranges):
        total += max(0, hi - max(lo, edge))
        edge = max(edge, hi)
    return total


def distribution(values):
    ordered = sorted(values)
    return dict(min=ordered[0], mean=mean(ordered), median=median(ordered),
                p90=ordered[math.ceil(.9 * len(ordered)) - 1], max=ordered[-1])


def metrics(items, duration):
    watch = sum(x["watch"] for x in items)
    return dict(entries=sum(len(x["lengths"]) for x in items), episodes=sum(x["episodes"] for x in items),
                watchSeconds=float(watch), durationSeconds=float(duration), watchRatio=float(watch / duration),
                windowsSeconds=distribution([v for x in items for v in x["lengths"]]))


def collect(root, match_id):
    complete = load(root/"complete.json")
    assert complete["status"] == "COMPLETED" and complete["matchId"] == match_id
    scores = [root/"score"] if (root/"score").exists() else sorted(root.glob(f"{match_id}-P*/score"))
    assert scores
    totals = defaultdict(list)
    seen = defaultdict(set)
    duration, frames = Fraction(0), 0
    for score in scores:
        summary = load(score/"summary.json")
        segments = [s for path in score.parent.glob("*/segments.json") for s in load(path)]
        assert segments and summary["matchId"] == match_id
        by_id = {s["segmentId"]: s for s in segments}
        duration += sum((s["sourceEndPts"] - s["sourceStartPts"]) * Fraction(s["timeBase"]) for s in segments)
        frames += summary["methods"]["combined"]["statistics"]["frames"]
        for method in METHODS:
            lengths, spans, episodes = [], defaultdict(list), 0
            ref = summary["methods"][method]
            assert ref["status"] == "COMPLETED"
            assert ref["statistics"]["frames"] == summary["methods"]["combined"]["statistics"]["frames"]
            with (score/method/(method+".jsonl")).open(encoding="utf8") as f:
                for line in f:
                    row = json.loads(line)
                    peak, win = row["prediction"]["peak"], row["window"]
                    seg = by_id[peak["segmentId"]]
                    lo, hi = win["start"]["sourcePts"], win["end"]["sourcePts"]
                    assert all(x["partId"] == seg["partId"] and x["segmentId"] == seg["segmentId"]
                               for x in (peak, win["start"], win["end"]))
                    assert seg["sourceStartPts"] <= lo <= peak["sourcePts"] < hi <= seg["sourceEndPts"]
                    key = row["prediction"]["id"]
                    assert key not in seen[method] and row["prediction"]["playableClipId"] == win["id"]
                    seen[method].add(key)
                    lengths.append(float((hi-lo)*Fraction(seg["timeBase"])))
                    spans[seg["segmentId"]].append((lo,hi))
                    episodes += len(row["candidate"]["pairEpisodes"])
            watch = sum(union(w)*Fraction(by_id[k]["timeBase"]) for k,w in spans.items())
            assert (len(lengths), episodes) == (ref["entries"], ref["episodes"])
            assert abs(float(watch)-ref["watch"])<1e-6
            totals[method].append(dict(lengths=lengths, watch=watch, episodes=episodes))
    assert frames == complete["frames"]
    return frames,duration,totals


def main():
    rows, all_items, duration = {}, defaultdict(list), Fraction(0)
    for short, (folder, mid) in RUNS.items():
        frames, span, totals = collect(STORE/folder, mid)
        rows[short] = dict(frames=frames, durationSeconds=float(span),
                           methods={m:metrics(totals[m], span) for m in METHODS})
        duration += span
        for method in METHODS:
            all_items[method].extend(totals[method])
    rows["total"] = dict(frames=sum(r["frames"] for r in rows.values()), durationSeconds=float(duration),
                         methods={m:metrics(all_items[m], duration) for m in METHODS})
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
