"""Read-only V2.9 review: annotation progress and first development match evidence."""
import json
from bisect import bisect_left, bisect_right
from collections import Counter
from fractions import Fraction
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "storage/annotations/full-match"
MATCH = "E2026-74AA541E7B"
PART = MATCH + "-P001"
RUN = ROOT / "storage/experiments/full-74AA"
METHODS = ("distance-baseline", "combined", "without-closing-speed", "without-relative-velocity-change")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def union(ranges):
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1]:
            out[-1][1] = max(b, out[-1][1])
        else:
            out.append([a, b])
    return out


def length(ranges):
    return sum(b - a for a, b in ranges)


def clipped(ranges, lo, hi):
    return [(max(lo, a), min(hi, b)) for a, b in ranges if max(lo, a) < min(hi, b)]


def initial(match_id):
    path = STORE / "INITIAL" / f"owner-{match_id}.json"
    return read(path) if path.exists() else dict(events=[], coverage=[], revision=0)


def latest(state):
    return {e["id"]: e for e in state["events"]}.values()


def progress(match):
    # Only per-match counts leave this function, including for reserved matches.
    mid = match["matchId"]
    state = initial(mid)
    checked = Fraction()
    confirmed = 0
    for part in match["parts"]:
        pid = part["partId"]
        frame = read(STORE / "frame-index" / (pid + ".json"))["frames"]
        ranges = [c for c in state["coverage"] if c["partId"] == pid]
        if any(c["timeBase"] != frame["timeBase"] for c in ranges):
            raise ValueError("Coverage time base mismatch: " + pid)
        covered = clipped(union(c["range"] for c in ranges), frame["sourceStartPts"], frame["sourceEndPts"])
        checked += length(covered) * Fraction(frame["timeBase"])
        confirmed += bool(covered) and any(c.get("source") == "ANNOTATOR_CONFIRMED_FULL_MATCH" for c in ranges)
    counts = Counter(e["visibility"] for e in latest(state))
    return dict(match=mid, split=match["proposedMatchSplit"], revision=state["revision"],
                events=sum(counts.values()), counts=counts, seconds=round(float(checked), 3),
                confirmedParts=confirmed, parts=len(match["parts"]),
                refereeFiles=len(list((STORE / "REFEREE").glob(f"*-{mid}.json"))))


def audit(method, segment, checked, frame_pts, events):
    lo, hi = segment["sourceStartPts"], segment["sourceEndPts"]
    tb = Fraction(segment["timeBase"])
    windows, scores, peaks = [], [], []
    time_bins, score_bins, peak_missing, event_missing = Counter(), Counter(), Counter(), Counter()
    flags, flag_cases = Counter(), {}
    with (RUN / PART / (method + ".jsonl")).open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            c, w, p = row["candidate"], row["window"], row["prediction"]
            a, b, t = w["start"]["sourcePts"], w["end"]["sourcePts"], p["peak"]["sourcePts"]
            if not (c["matchId"] == MATCH and w["kind"] == "SOURCE" and
                    all(pt["partId"] == PART and pt["segmentId"] == segment["segmentId"]
                        for pt in (w["start"], w["end"], p["peak"])) and
                    lo <= a <= t < b <= hi and t == c["peakSourcePts"] and t in frame_pts and
                    p["id"] == w["id"] == c["eventId"] == p["playableClipId"]):
                raise ValueError("Candidate source mapping mismatch")
            windows.append((a, b))
            peaks.append((t, p["id"]))
            score = c["candidateScore"]
            scores.append(score)
            time_bins[int((t-lo)*tb // 600)] += 1
            score_bins[bisect_right([.4, .5, .7], score)] += 1
            peak = c["peakEvidence"]
            for counter, closing, change in (
                (peak_missing, peak["closingSpeedHeightPerSecond"], peak["relativeVelocityChangeHeightPerSecond"]),
                (event_missing, c["closingSpeedEvidence"]["value"], c["relativeVelocityChangeEvidence"]["value"])
            ):
                counter[(1 if closing is None else 0) + (2 if change is None else 0)] += 1
            for flag in c["qualityFlags"]:
                flags[flag] += 1
                flag_cases.setdefault(flag, (t, p["id"]))
    merged = union(windows)
    viewed = sum(length(clipped(merged, a, b)) for a, b in checked)
    ends = sorted(b for a, b in windows)
    starts = sorted(a for a, b in windows)
    # How many original windows overlap at least one OTHER window (positive duration)?
    overlap = sum(bisect_left(starts, b) - bisect_right(ends, a) > 1 for a, b in windows)
    result = dict(n=len(peaks), timeBins=[time_bins[i] for i in range(9)],
                  scoreBins=[score_bins[i] for i in range(4)], median=round(median(scores), 4),
                  peakMissing=[peak_missing[i] for i in range(4)], eventMissing=[event_missing[i] for i in range(4)],
                  overlap=overlap, unions=len(merged), sumSeconds=round(float(length(windows)*tb), 3),
                  unionSeconds=round(float(length(merged)*tb), 3), percent=round(100*length(merged)/(hi-lo), 3),
                  checkedUnionSeconds=round(float(viewed*tb), 3), checkedPercent=round(100*viewed/length(checked), 3))
    if method == "combined":
        peaks.sort()
        times = [p for p, _ in peaks]
        visible, negative = [], []
        for e in events:
            if e["visibility"] not in ("VISIBLE_CONTACT", "NO_VISIBLE_CONTACT"):
                continue
            mark = e.get("firstContact") or e["start"]
            t = mark["sourcePts"]
            if not any(a <= t < b for a, b in checked):
                continue
            i = bisect_left(times, t)
            near, identifier = min(peaks[max(0, i-1):i+1], key=lambda x: abs(x[0]-t))
            count = bisect_right(times, t+2/tb) - bisect_left(times, t-2/tb)
            case = (abs(t-near), t, near, identifier, count)
            (visible if e["visibility"] == "VISIBLE_CONTACT" else negative).append(case)
        result.update(flags=flags, flagCases=flag_cases, markedCases={
            "largestVisibleTimeGap": max(visible), "mostPeaksNearVisible": max(visible, key=lambda x:x[-1]),
            "nearestNegativeStart": min(negative)}, visibleWithPeak=sum(x[-1]>0 for x in visible),
            visibleChecked=len(visible))
    return result


if __name__ == "__main__":
    matches = read(ROOT / "docs/data/full-match-annotation.json")["matches"]
    progress_rows = [progress(m) for m in matches]
    assert next(m for m in matches if m["matchId"] == MATCH)["proposedMatchSplit"] == "DEVELOPMENT"
    assert read(RUN / "complete.json")["matchId"] == MATCH
    segment, = read(RUN / PART / "segments.json")
    frame = read(STORE / "frame-index" / (PART + ".json"))["frames"]
    frame_pts = set(frame["pts"])
    state = initial(MATCH)
    events = list(latest(state))
    for e in events:
        for pt in (e["start"], e.get("firstContact"), e["end"]):
            if pt and (pt["partId"] != PART or pt["timeBase"] != segment["timeBase"] or pt["sourcePts"] not in frame_pts):
                raise ValueError("Initial annotation source mapping mismatch")
    checked = clipped(union(c["range"] for c in state["coverage"]), segment["sourceStartPts"], segment["sourceEndPts"])
    print(json.dumps(dict(progress=progress_rows, checked=checked, methods={
        m:audit(m, segment, checked, frame_pts, events) for m in METHODS
    }), indent=2))
