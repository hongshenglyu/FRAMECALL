"""Development-only CONTACT B replay. A pair episodes specify the exact observations to rescore."""
import argparse
from bisect import bisect_right
from collections import Counter
from fractions import Fraction
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ai-service"))
from app.contact_candidates import FeatureStream, _score

RUNS = {"E2026-74AA541E7B": "full-74AA", "E2026-05874991CE": "full-0587",
        "E2025-152F696FA9": "full-152F"}
def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


# Independent of the online algorithm and of the archived A run configuration.
B = read(ROOT/"config/contact-candidates-b.dev.json")


def rows(path):
    with path.open(encoding="utf8") as stream:
        yield from map(json.loads, stream)


class PairReplay:
    def __init__(self, parent, index, episode):
        self.ref = f"{parent}/{index}"
        self.keys = episode["pairTrackKeys"]
        self.ranges = episode["evidenceIntervals"]
        self.start, self.end = episode["startTimeMs"], episode["endTimeMs"]
        self.expected = episode["supportFrames"]
        self.span = max(r["endTimeMs"] - r["startTimeMs"] for r in self.ranges)
        self.frames = {i for r in self.ranges for i in range(r["startFrameIndex"], r["endFrameIndex"] + 1)}
        self.before = self.after = self.separated = False
        self.movement = 0
        self.samples = []
        self.engine = None

    def observe(self, frame, tracks, config):
        if self.engine is None:
            self.engine = FeatureStream(config)
        pair = [tracks[k] for k in self.keys if k in tracks]
        for row in self.engine.process({**frame, "tracks": pair}):
            t = row["timeMs"]
            flags = row["qualityFlags"]
            duplicate = "POSSIBLE_DUPLICATE_PERSON_TRACKS" in flags
            if row["normalizedDistance"] >= B["separated_distance_heights"] and not duplicate and "PERSPECTIVE_SCALE_MISMATCH" not in flags:
                self.before |= t < self.start
                self.after |= t > self.end
                self.separated = True
            if row["frameIndex"] not in self.frames:
                continue
            score, comp = _score(row, config, config["methods"]["combined"])
            if score < config["scoring"]["minimum_score"] - 1e-9:
                raise ValueError("Cached support disagrees with replay: " + self.ref)
            self.movement = max(self.movement, comp["closing_speed"] + comp["relative_velocity_change"])
            sample = dict(t=t, pts=row["sourcePts"], xy=row["points"], scale=row["pairScalePx"],
                          duplicate=duplicate, distance=row["normalizedDistance"], score=score,
                          frame=row["frameIndex"], flags=flags)
            if not self.samples:
                self.first_keys = set(tracks)
            self.last_keys = set(tracks)
            self.samples.append(sample)

    def finish(self):
        self.engine = None
        self.frames.clear()
        s = self.samples
        if len(s) != self.expected:
            raise ValueError("Missing cached pair observations: " + self.ref)
        self.peak = max(s, key=lambda x: (x["score"], -x["distance"]))
        # Require sustained high IoU AND common displacement on one contiguous run.
        run = None
        previous = None
        comoving = False
        rule = B["duplicate"]
        for p in s:
            if not p["duplicate"]:
                run = None
            elif not run or p["frame"] != previous["frame"] + 1 or p["t"] - previous["t"] > 150:
                run = p
            elif p["t"] - run["t"] >= rule["continuous_ms"]:
                u, v = [[(a-b)/p["scale"] for a,b in zip(end, start)]
                        for end, start in zip(p["xy"], run["xy"])]
                comoving |= (min(math.hypot(*u), math.hypot(*v)) >= rule["min_displacement_heights"]
                             and math.dist(u,v) < rule["max_relative_displacement_heights"]
                             and sum(a*b for a,b in zip(u,v)) > 0)
            previous = p
        if comoving and not self.separated and sum(p["duplicate"] for p in s) >= rule["sample_share"]*len(s):
            self.reason = "PERSISTENT_COMOVING_OVERLAP"
        elif self.movement >= B["min_weighted_motion"]:
            self.reason = "MOTION_SUPPORT"
        elif self.span >= B["continuous_support_ms"]:
            self.reason = "CONTINUOUS_SUPPORT"
        elif self.before and self.after and min(p["distance"] for p in s) <= B["brief_close_distance_heights"]:
            self.reason = "APPROACH_AND_SEPARATION"
        else:
            self.reason = "BRIEF_WEAK_MOTION"
        self.first, self.last = s[:2], s[-2:]
        self.samples = None


def continuation(a, b):
    # Both old endpoints must independently predict both new endpoints. Competing
    # assignments, coexisting replacement IDs or endpoint observation breaks abstain.
    if a.keys == b.keys or a.reason == "PERSISTENT_COMOVING_OVERLAP" or b.reason == "PERSISTENT_COMOVING_OVERLAP":
        return False
    if (set(a.keys)-set(b.keys)) & b.first_keys or (set(b.keys)-set(a.keys)) & a.last_keys:
        return False
    prev, end = a.last
    start, nxt = b.first
    if not (0 < start["t"]-end["t"] <= B["continuation"]["max_gap_ms"] and end["frame"] == prev["frame"]+1
            and nxt["frame"] == start["frame"]+1 and max(end["t"]-prev["t"], nxt["t"]-start["t"]) <= 150):
        return False
    if any(set(p["flags"]) & {"SUSPECTED_ID_OR_POSITION_JUMP", "SCALE_JUMP", "FILTER_DETECTION_DISAGREEMENT"}
           for p in (prev,end,start,nxt)):
        return False
    scale = (end["scale"]+start["scale"])/2
    def projected(p, q, dt, i):
        return [v+(v-u)*dt/(q["t"]-p["t"]) for u,v in zip(p["xy"][i],q["xy"][i])]
    dt = start["t"]-end["t"]
    def fits(i,j):
        if a.keys[i] in b.keys and a.keys[i] != b.keys[j]:
            return False
        return max(math.dist(projected(prev,end,dt,i),start["xy"][j]),
                   math.dist(projected(nxt,start,-dt,j),end["xy"][i])) <= B["continuation"]["max_endpoint_error_heights"]*scale
    return sum(all(fits(i,j) for i,j in enumerate(order)) for order in [(0,1),(1,0)]) == 1


def groups(episodes):
    ordered = sorted(episodes, key=lambda e: (e.start,e.ref))
    starts = [e.start for e in ordered]
    outgoing, incoming = {}, Counter()
    for a in ordered:
        stop = bisect_right(starts,a.end+B["continuation"]["max_gap_ms"])
        targets = [b for b in ordered[bisect_right(starts,a.end):stop] if continuation(a,b)]
        if len(targets) == 1:
            outgoing[a] = targets[0]
        incoming.update(targets)
    links = {a:b for a,b in outgoing.items() if incoming[b] == 1}
    children = set(links.values())
    for e in ordered:
        if e not in children:
            chain = [e]
            while chain[-1] in links:
                chain.append(links[chain[-1]])
            yield chain


def candidate(chain, seg, windows):
    best = max(chain, key=lambda e: (e.peak["score"], -e.peak["distance"]))
    peak = best.peak
    interval = next(r for r in best.ranges if r["startFrameIndex"] <= peak["frame"] <= r["endFrameIndex"])
    kept = any(e.reason not in ("BRIEF_WEAK_MOTION","PERSISTENT_COMOVING_OVERLAP") for e in chain)
    tb = float(Fraction(seg["timeBase"]))*1000
    start, end = chain[0].first[0]["pts"], chain[-1].last[-1]["pts"]
    before, after = windows["before_ms"], windows["after_ms"]
    def window(pre, post):
        return [max(seg["sourceStartPts"],start-round(pre/tb)), min(seg["sourceEndPts"],end+round(post/tb))]
    fixed = window(before,after)
    # Credit only uninterrupted evidence already visible on the same side of the peak.
    context = window(before-min(B["window"]["max_before_credit_ms"],peak["t"]-interval["startTimeMs"]),
                     after-min(B["window"]["max_after_credit_ms"],interval["endTimeMs"]-peak["t"]))
    return dict(id="B-"+chain[0].ref, segmentId=seg["segmentId"], partId=seg["partId"], timeBase=seg["timeBase"],
                peakPts=peak["pts"], peakPair=best.keys, score=peak["score"], kept=kept, fixed=fixed, context=context,
                episodes=[dict(ref=e.ref, keys=e.keys, reason=e.reason, supportMs=round(e.span,3),
                               motion=e.movement, startPts=e.first[0]["pts"], endPts=e.last[-1]["pts"]) for e in chain])


def replay(part, config, windows, output):
    segments = read(part/"segments.json")
    by_number = {seg["sourceSegmentId"]: [] for seg in segments}
    peaks = {}
    for row in rows(part/"combined.jsonl"):
        c = row["candidate"]
        peaks[c["eventId"]] = c["candidateScore"]
        by_number[c["segmentId"]].extend(PairReplay(c["eventId"],i,e) for i,e in enumerate(c["pairEpisodes"]))
    queues = {n:sorted(es,key=lambda e:e.start, reverse=True) for n,es in by_number.items()}
    active = []
    for frame in rows(part/"tracks.jsonl"):
        now, number = frame["timeMs"], frame["segmentId"]
        tracks = {t["trackKey"]:t for t in frame["tracks"]}
        queue = queues[number]
        while queue and queue[-1].start-B["context_ms"]-config["motion"]["max_step_ms"] <= now:
            active.append((number,queue.pop()))
        next_active = []
        for n,e in active:
            if n != number or now > e.end+B["context_ms"]:
                e.finish()
            else:
                e.observe(frame,tracks,config)
                next_active.append((n,e))
        active = next_active
    for _,e in active:
        e.finish()
    reproduced = {}
    for seg in segments:
        for chain in groups(by_number[seg["sourceSegmentId"]]):
            for e in chain:
                key = e.ref.split("/")[0]
                reproduced[key] = max(reproduced.get(key,0),e.peak["score"])
            output.write(json.dumps(candidate(chain,seg,windows),separators=(",",":"))+"\n")
    if peaks.keys() != reproduced.keys() or any(abs(v-reproduced[k])>1e-8 for k,v in peaks.items()):
        raise ValueError("A peak scores were not reproduced: "+part.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="New directory for private development-only outputs")
    args = parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=False)
    for mid, folder in RUNS.items():
        run = ROOT/"storage/experiments"/folder
        saved = read(run/"run-config.json")
        assert mid == saved["matchId"] == read(run/"complete.json")["matchId"]
        with (args.out/(mid+".jsonl")).open("x",encoding="utf8") as output:
            for part in sorted(run.glob(mid+"-P*")):
                replay(part,saved["contact"],saved["reviewWindows"],output)
                print("Replayed",part.name,flush=True)
