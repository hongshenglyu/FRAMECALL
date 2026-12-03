"""MDE-01A. Read the original three development caches, never run detection or tracking."""
import argparse
import csv
import gzip
import hashlib
import json
import subprocess
import tempfile
from array import array
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import zip_longest
from pathlib import Path
from runpy import run_path

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "storage/experiments"
ANNOT = ROOT / "storage/annotations/full-match"
OUT = STORE / "mde-01a"
TMP = ROOT / ".codex-work/mde01a"
MATCHES = {"74AA": ("E2026-74AA541E7B", 7332, 4548), "0587": ("E2026-05874991CE", 10733, 6455),
           "152F": ("E2025-152F696FA9", 8053, 4005)}
HIST = "af527c420707f7f2a322f97d38f53a4aafd941e8"
SCRIPTS = ROOT / "scripts"
original = run_path(str(SCRIPTS / "real-contact-match.py"))
audit = run_path(str(SCRIPTS / "audit-development-contact.py"))
read, rows = original["read"], original["rows"]
CLOSE, CHANGE = "closingSpeedHeightPerSecond", "relativeVelocityChangeHeightPerSecond"
CORE = ["ai-service/app/contact_candidates.py", "scripts/real-contact-match.py",
        "config/contact-candidates.json", "config/contact-clips.json", "docs/data/full-match-annotation.json"]


def save(name, data):
    (OUT / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")


def table(name, data):
    data = list(data)
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)


def sha(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(2**20), b""):
            h.update(block)
    return h.hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def inputs():
    docs = ["AGENTS.md", "吕红胜开题报告.docx", "docs/PROJECT_LOG.md", "docs/experiments/RESEARCH_HISTORY.md",
            "docs/contact-evaluation.md", "config/contact-interaction.dev.json", "scripts/probe-interaction-process.py",
            "scripts/audit-development-contact.py", "storage/experiments/v33-01/subjects.json",
            "storage/experiments/v33-01/final/summary.json"]
    reports = ["V2.9-开发集专项审查", "V2.9-核心接触候选算法审查", "V2.9-开发集候选AB对照",
               "V3.3-01-人物交互过程筛选", "V3.3-01B-球队归属辅助"]
    files = [ROOT / p for p in CORE + docs] + [ROOT / "docs/experiments" / (n + ".md") for n in reports]
    source_map = ROOT / ".codex-work/v30-11a-samples.json"
    if source_map.exists():
        files.append(source_map)
    for short, (mid, _, _) in MATCHES.items():
        folder = STORE / ("full-" + short)
        files.extend([folder / "run-config.json", folder / "complete.json", ANNOT / "INITIAL" / f"owner-{mid}.json"])
        for p in sorted(folder.glob(mid + "-P*")):
            files.extend(p / n for n in ("tracks.jsonl", "combined.jsonl", "segments.json", "scoring.json",
                                         "tracking-run.json", "detection-run.json"))
            files.append(ANNOT / "frame-index" / (p.name + ".json"))
    return files


def fingerprint(files):
    return [{"path": p.relative_to(ROOT).as_posix(), "bytes": p.stat().st_size, "sha256": sha(p)} for p in files]


def gate():
    OUT.mkdir(parents=True, exist_ok=False)
    TMP.mkdir(parents=True, exist_ok=True)
    versions = {}
    report = {"passed": False, "parts": [], "codeBlobs": versions, "absoluteTolerance": 0, "relativeTolerance": 0}
    try:
        for path in CORE:
            blob = git("rev-parse", HIST + ":" + path)
            assert blob == git("hash-object", "--path", path, path), path
            versions[path] = blob
        manifest = read(ROOT / CORE[-1])["matches"]
        locked = fingerprint(inputs())
        save("input-sha256.json", {"sourceCommit": HIST, "checkout": git("rev-parse", "HEAD"), "files": locked})
        for short, (mid, target, both_target) in MATCHES.items():
            folder = STORE / ("full-" + short)
            cfg = read(folder / "run-config.json")
            assert cfg["matchId"] == mid and read(folder / "complete.json") == {"stage": "full", "matchId": mid}
            source = next(m for m in manifest if m["matchId"] == mid)
            assert source["proposedMatchSplit"] == "DEVELOPMENT"
            count = both = 0
            ids = set()
            for part in source["parts"]:
                d = folder / part["partId"]
                with tempfile.TemporaryDirectory(dir=TMP) as temp:
                    dest = Path(temp)
                    original["score_part"](d, read(d / "segments.json"), dest, cfg["contact"],
                                           cfg["reviewWindows"], part["relativePath"])
                    old, new = d / "combined.jsonl", dest / "combined.jsonl"
                    result = {"part": d.name, "referenceSha256": sha(old), "replaySha256": sha(new)}
                    report["parts"].append(result)
                    n = missing = 0
                    for line, (a, b) in enumerate(zip_longest(rows(old), rows(new)), 1):
                        if a != b:
                            result["firstDifferentRecord"] = line
                            result["referenceAndReplay"] = [a, b]
                            raise ValueError(f"{d.name} record {line} differs")
                        c = a["candidate"]
                        assert c["eventId"] not in ids
                        ids.add(c["eventId"])
                        n += 1
                        missing += c["peakEvidence"][CLOSE] is None and c["peakEvidence"][CHANGE] is None
                    result.update(events=n, doubleMissing=missing)
                    assert read(d / "scoring.json") == read(dest / "scoring.json")
                    count += n
                    both += missing
                    print("exact replay", d.name, n, missing, flush=True)
            assert (count, both) == (target, both_target), (mid, count, both)
        report["passed"] = True
    except Exception as error:
        report["error"] = repr(error)
        raise
    finally:
        save("replay-consistency.json", report)


from app.contact_candidates import FeatureStream, _score  # path set by the historical runner

PAIR_FLAGS = {"POSSIBLE_DUPLICATE_PERSON_TRACKS": "A", "PERSPECTIVE_SCALE_MISMATCH": "B"}
PERSON_FLAGS = {"LOW_CONFIDENCE_FOR_MOTION", "SMALL_BOX", "FILTER_DETECTION_DISAGREEMENT"}
JUMP_FLAGS = {"OBSERVATION_GAP", "SUSPECTED_ID_OR_POSITION_JUMP", "SCALE_JUMP"}


def time_pts(ms, tb):
    return round(Fraction(str(ms)) / (1000 * tb))


def endpoint(seg, pts):
    return seg["matchStartMs"] / 1000 + float((pts - seg["sourceStartPts"]) * Fraction(seg["timeBase"]))


def cases_for(short, mid, part, segments, state):
    if part != mid + "-P001":
        return []
    configured = read(ROOT / "config/contact-interaction.dev.json")["intervals"][short]
    result = []
    for tag, lo, hi in configured:
        counts = Counter()
        selected = []
        for event in audit["latest"](state):
            point = event.get("firstContact") or event["start"]
            if point["partId"] != part or event["visibility"] not in ("VISIBLE_CONTACT", "NO_VISIBLE_CONTACT"):
                continue
            tb = Fraction(point["timeBase"])
            if lo <= point["sourcePts"] * tb < hi:
                selected.append((event["start"]["sourcePts"], event["id"], event))
        for i, (_, _, ev) in enumerate(sorted(selected), 1):
            seg = segments[ev["start"]["segmentId"]]
            tb = Fraction(seg["timeBase"])
            for name in ("start", "end", "firstContact"):
                pt = ev.get(name)
                if pt:
                    assert (pt["partId"], pt["segmentId"], pt["timeBase"]) == (part, seg["segmentId"], str(tb))
            start, end = (ev[k]["sourcePts"] for k in ("start", "end"))
            assert seg["sourceStartPts"] <= start < end <= seg["sourceEndPts"]
            pad = Fraction(3, 5) / tb
            assert pad.denominator == 1
            a, z = max(seg["sourceStartPts"], start-int(pad)), min(seg["sourceEndPts"], end+int(pad))
            result.append(dict(caseId=f"{short}-{tag}-{i:02}", matchId=mid, partId=part, segmentId=seg["segmentId"],
                               initialId=ev["id"], visibility=ev["visibility"], timeBase=str(tb), startPts=start, endPts=end,
                               firstContactPts=(ev.get("firstContact") or {}).get("sourcePts"),
                               fromPts=a, throughPts=z, leftClippedPts=a-start+int(pad), rightClippedPts=end+int(pad)-z,
                               sourceSegmentId=seg["sourceSegmentId"], frames=0, pairRows=0, framesWithoutPairs=0))
            counts[ev["visibility"]] += 1
        expected = {"74AA": [(9, 1), (3, 2)], "0587": [(3, 1), (1, 1)], "152F": [(3, 2), (1, 5)]}
        assert (counts["VISIBLE_CONTACT"], counts["NO_VISIBLE_CONTACT"]) == expected[short][0 if tag == "design" else 1]
    return result


def candidate_index(directory, cases, by_name, windows, counters):
    peaks, watch, evidence = {}, set(), {}
    for item in rows(directory / "combined.jsonl"):
        c, w = item["candidate"], item["window"]
        s = by_name[w["start"]["segmentId"]]
        a, z = (w[k]["sourcePts"] for k in ("start", "end"))
        assert s["sourceStartPts"] <= a <= c["peakSourcePts"] < z <= s["sourceEndPts"]
        windows[s["continuityId"]].append((endpoint(s, a), endpoint(s, z)))
        r = c["peakEvidence"]
        pair = tuple(r["pairTrackKeys"])
        key = (c["segmentId"], pair)
        location = (key, r["frameIndex"])
        assert location not in peaks
        tb = Fraction(s["timeBase"])
        episodes = [e for e in c["pairEpisodes"] if tuple(e["pairTrackKeys"]) == pair and any(
            h["startFrameIndex"] <= r["frameIndex"] <= h["endFrameIndex"] for h in e["evidenceIntervals"])]
        ep, = episodes
        peaks[location] = (c["eventId"], time_pts(ep["startTimeMs"], tb), time_pts(ep["endTimeMs"], tb), r["evidenceId"])
        if r[CLOSE] is None and r[CHANGE] is None:
            watch.add(key)
        counters["episodes"] += len(c["pairEpisodes"])
        counters["mergedEvents"] += 1
        counters["retainedSupportFrames"] += sum(e["supportFrames"] for e in c["pairEpisodes"])
        if any(case["segmentId"] == s["segmentId"] and
               case["fromPts"] <= time_pts(c["endTimeMs"], tb) and time_pts(c["startTimeMs"], tb) <= case["throughPts"]
               for case in cases):
            for ref in c["evidenceRefs"]:
                assert ref not in evidence
                evidence[ref] = c["eventId"]
    return peaks, watch, evidence


def quality_classes(flags):
    return {v for k, v in PAIR_FLAGS.items() if k in flags} | ({"C"} if PERSON_FLAGS.intersection(flags) else set())


def checks(history, motion):
    n = len(history)
    ts = [p["timeMs"] for p in history]
    def span(times):
        return times[-1] - times[0] if times else 0
    before, after = ts[:n//2], ts[n//2:]
    tests = {"E_samples": n < motion["min_samples"], "E_span": span(ts)+1e-6 < motion["min_span_ms"],
             "F_samples": n < motion["change_min_samples"], "F_span": span(ts)+1e-6 < motion["change_min_span_ms"],
             "F_before_samples": len(before) < 3, "F_after_samples": len(after) < 3,
             "F_before_span": span(before)+1e-6 < motion["half_min_span_ms"],
             "F_after_span": span(after)+1e-6 < motion["half_min_span_ms"]}
    return dict(samples=n, spanMs=span(ts), beforeSamples=len(before), afterSamples=len(after),
                beforeSpanMs=span(before), afterSpanMs=span(after), failedTests=[k for k, fail in tests.items() if fail])


def primary(reason, flags):
    if reason is None:
        return "AVAILABLE"
    if reason.startswith("QUALITY_BLOCKED:"):
        groups = sorted(quality_classes(flags))
        return groups[0] if len(groups) == 1 else ("MULTIPLE" if groups else "UNRESOLVED")
    if reason == "INSUFFICIENT_CONTIGUOUS_SAMPLES":
        return "E"  # The outer closing-history gate also guards the change calculation.
    if reason in ("INSUFFICIENT_BEFORE_AFTER_SPAN", "INSUFFICIENT_VELOCITY_CHANGE_WINDOW"):
        return "F"
    if reason == "COINCIDENT_REPRESENTATIVE_POINTS":
        return "OTHER_COINCIDENT_POINTS"
    return "UNRESOLVED"


def peak_detail(row, meta, history, motion, prior_pair, origin, continuity_clear, quality_clear):
    ident, a, z, expected_ref = meta
    assert row["evidenceId"] == expected_ref
    flags = row["qualityFlags"]
    blocked = sorted(quality_classes(flags))
    obs = prior_pair
    raw = dict(eventId=ident, matchId=row["matchId"], partId=row["partId"], segmentId=row["segmentId"],
               pairTrackKeys=row["pairTrackKeys"], frameIndex=row["frameIndex"], sourcePts=row["sourcePts"],
               timeMs=row["timeMs"], timeBase=row["sourceTimeBase"], episodeStartPts=a, episodeEndPts=z)
    for k in ("normalizedDistance", CLOSE, CHANGE, "closingUnavailableReason", "velocityChangeUnavailableReason",
              "qualityFlags", "trackBlocks", "motionSupport"):
        raw[k] = row[k]
    raw.update(blockingClasses=blocked, closingPrimary=primary(row["closingUnavailableReason"], flags),
               changePrimary=primary(row["velocityChangeUnavailableReason"], flags),
               priorPairFrame=obs[0] if obs else None, previousPairFlags=obs[3] if obs else None,
               changedBlocks=bool(obs and obs[1] != tuple(row["trackBlocks"])),
               discontinuousPairFrame=bool(obs and obs[0]+1 != row["frameIndex"]), historyOrigin=origin,
               clearedForContinuity=continuity_clear, clearedNonemptyAtQualityGate=quality_clear,
               **checks(history, motion))
    return raw


def record_case(case, frame, r, boxes, score, components, selected, event_id, detail, groups):
    ka, kb = r["pairTrackKeys"]
    box = [[boxes[k][axis] for axis in ("x1", "y1", "x2", "y2")] for k in (ka, kb)]
    h = [v[3]-v[1] for v in box]
    row = dict(caseId=case["caseId"], **r, timeBase=r["sourceTimeBase"], sourceSegmentId=r["segmentId"],
               boxes=box, heights=h, score=score, scoreComponents=components, selectedAFrame=selected,
               inACandidate=bool(event_id), eventId=event_id)
    row["segmentId"] = case["segmentId"]
    detail.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    key = (case["caseId"], ka, kb)
    if key not in groups:
        groups[key] = dict(first=r["timeMs"], last=r["timeMs"], frames=0, minDist=float("inf"), peak=-1,
                           heights=[0.,0.], scale=0., x=0., y=0., closing=0, change=0, blocks=set(),
                           flags=Counter(), ids=set(), thresholdFrames=0)
    g = groups[key]
    t = r["timeMs"]
    g.update(last=t, frames=g["frames"]+1)
    if r["normalizedDistance"] < g["minDist"]:
        g.update(minDist=r["normalizedDistance"], minAt=t, minPts=r["sourcePts"])
    if score > g["peak"]:
        g.update(peak=score, peakAt=t)
    for i in (0, 1):
        g["heights"][i] += h[i]
    g["scale"] += r["pairScalePx"]
    g["x"] += r["pairCenter"][0]/frame["width"]
    g["y"] += r["pairCenter"][1]/frame["height"]
    g["closing"] += r[CLOSE] is not None
    g["change"] += r[CHANGE] is not None
    g["blocks"].add(tuple(r["trackBlocks"]))
    g["flags"].update(r["qualityFlags"])
    g["thresholdFrames"] += selected
    if event_id:
        g["ids"].add(event_id)


def review_table(groups, cases):
    by_case = {c["caseId"]: c for c in cases}
    for (cid, ka, kb), g in sorted(groups.items(), key=lambda v:(v[0][0], v[1]["minDist"], v[0][1:])):
        c, n = by_case[cid], g["frames"]
        yield dict(caseId=cid, matchId=c["matchId"], partId=c["partId"], segmentId=c["segmentId"], visibility=c["visibility"],
                   eventStartPts=c["startPts"], firstVisibleContactPts=c["firstContactPts"], eventEndPts=c["endPts"],
                   timeBase=c["timeBase"], pairTrackKey1=ka, pairTrackKey2=kb, firstMs=g["first"], lastMs=g["last"],
                   spanMs=g["last"]-g["first"], observedFrames=n, minDistance=g["minDist"], minDistanceMs=g["minAt"],
                   maxScore=g["peak"], maxScoreMs=g["peakAt"], inACandidate=int(bool(g["ids"])),
                   eventIds="|".join(sorted(g["ids"])), selectedAFrames=g["thresholdFrames"],
                   meanHeight1=g["heights"][0]/n, meanHeight2=g["heights"][1]/n, meanPairScale=g["scale"]/n,
                   meanScreenX=g["x"]/n, meanScreenY=g["y"]/n, validClosingFrames=g["closing"],
                   validChangeFrames=g["change"], trackBlockPairs=len(g["blocks"]),
                   qualityFlags="|".join(f"{k}={v}" for k,v in g["flags"].most_common()),
                   sourceSeekSeconds=round(g["minAt"]/1000, 6), sourceSeekPts=g["minPts"],
                   human_relation="", participant_role="", human_confidence="", human_note="", review_status="")



def speed_neighbours(peak, times):
    pair = (peak["segmentId"], tuple(peak["pairTrackKeys"]))
    blocks = tuple(peak["trackBlocks"])
    t, tb = peak["sourcePts"], Fraction(peak["timeBase"])
    delta = Fraction(2, 5) / tb
    a, z = peak["episodeStartPts"], peak["episodeEndPts"]
    result = {k: peak[k] for k in ("eventId", "matchId", "partId", "segmentId", "frameIndex", "sourcePts",
                                    "timeBase", "pairTrackKeys", "trackBlocks", "episodeStartPts", "episodeEndPts")}
    for metric, label in [(CLOSE, "closing"), (CHANGE, "change")]:
        all_times = times.get((pair, None, metric), ())
        same = times.get((pair, blocks, metric), ())
        # Each individual block ID is monotone for its own track. The block tuple thus occurs in one run.
        l = bisect_left(all_times, same[0]) if same else 0
        h = bisect_right(all_times, same[-1]) if same else 0
        assert h-l == len(same)
        for prefix, seq, spans in [("", same, [(0, len(same))]),
                                   ("any_block_", all_times, [(0, len(all_times))]),
                                   ("different_block_", all_times, [(0, l), (h, len(all_times))])]:
            def exists(low, high):
                return any(bisect_left(seq, low, x, y) < bisect_right(seq, high, x, y) for x, y in spans)
            before, after = exists(t-delta, t-1), exists(t+1, t+delta)
            result[prefix+"same_episode_has_valid_"+label] = int(exists(a, z))
            result[prefix+"pm400ms_before_has_"+label] = int(before)
            result[prefix+"pm400ms_after_has_"+label] = int(after)
            result[prefix+"pm400ms_has_"+label] = int(before or after)
            nearest = []
            for x, y in spans:
                i = bisect_left(seq, t, x, y)
                nearest.extend(seq[j]-t for j in (i-1,i) if x <= j < y)
            d = min(nearest, key=lambda v:(abs(v),v)) if nearest else None
            result[prefix+"nearest_valid_"+label+"_delta_ms"] = float(d*tb*1000) if d is not None else None
    return result


def history_start(obs, flags, blocks, frame, motion):
    if quality_classes(flags):
        return "CURRENT_QUALITY:" + "+".join(sorted(quality_classes(flags)))
    if not obs:
        return "FIRST_PAIR_OBSERVATION"
    reasons = []
    if obs[0]+1 != frame["frameIndex"]:
        reasons.append("PAIR_FRAME_GAP")
    if obs[1] != blocks:
        reasons.append("TRACK_BLOCK_CHANGE")
    if frame["timeMs"]-obs[2] > motion["window_ms"]:
        reasons.append("HISTORY_EXPIRED")
    reasons += sorted(JUMP_FLAGS.intersection(flags))
    reasons += ["PREVIOUS_QUALITY_"+g for g in sorted(quality_classes(obs[3]))]
    return "+".join(reasons) or "NO_RECORDED_BREAK"


def scan_part(short, directory, cfg, by_name, cases, counts, windows, detail, peaks_file, human_groups, causes, reset, slice_counts):
    targets, watch, evidence = candidate_index(directory, cases, by_name, windows, counts)
    target_pairs = {key for key, frame in targets}
    expected = read(directory / "scoring.json")["statistics"]
    idx = read(ANNOT / "frame-index" / (directory.name + ".json"))["frames"]
    assert idx["partId"] == directory.name
    pts = idx["pts"]
    for c in cases:
        for point in ("startPts", "endPts", "firstContactPts"):
            value = c[point]
            if value is not None:
                pos = bisect_left(pts, value)
                assert pos < len(pts) and pts[pos] == value, (c["caseId"], point)
    segments = {s["sourceSegmentId"]: s for s in by_name.values()}
    intervals = read(ROOT / "config/contact-interaction.dev.json")["intervals"][short] if directory.name.endswith("P001") else []
    stream = FeatureStream(cfg)
    motion = cfg["motion"]
    times = defaultdict(lambda: array("q"))
    previous, both, measured = {}, [], Counter()
    current_scope = None
    frame_offset = {}
    for frame in rows(directory / "tracks.jsonl"):
        seg, t, fi, src_pts = frame["segmentId"], frame["timeMs"], frame["frameIndex"], frame["sourcePts"]
        s = segments[seg]
        j = bisect_left(pts, src_pts)
        assert (j < len(pts) and pts[j] == src_pts and idx["timeBase"] == s["timeBase"] == frame["sourceTimeBase"]
                and s["sourceStartPts"] <= src_pts < s["sourceEndPts"] and fi-j == frame_offset.setdefault(seg, fi-j))
        if seg != current_scope:
            previous.clear()
            current_scope = seg
            prior = {}
        else:
            prior = {p: v[-1] for p,v in stream.pairs.items() if v and t-v[-1]["timeMs"] <= motion["window_ms"]}
        for tag, lo, hi in intervals:
            slice_counts[(short, tag)] += lo*1000 <= t < hi*1000
        active = [c for c in cases if c["sourceSegmentId"] == seg and c["fromPts"] <= src_pts <= c["throughPts"]]
        boxes = {p["trackKey"]: p for p in frame["tracks"]}
        npairs = len(boxes)*(len(boxes)-1)//2
        measured["frames"] += 1
        measured["expectedPairs"] += npairs
        for case in active:
            case["frames"] += 1
            case["pairRows"] += npairs
            case["framesWithoutPairs"] += npairs == 0
        for r in stream.process(frame):
            measured["pairObservations"] += 1
            pair = tuple(r["pairTrackKeys"])
            key = (seg, pair)
            flags = r["qualityFlags"]
            blocks = tuple(r["trackBlocks"])
            history = stream.pairs[pair]
            near = r["normalizedDistance"] <= cfg["scoring"]["near_distance"]
            counts["withinDistance"] += near
            selected = False
            if near or active:
                score, components = _score(r, cfg, cfg["methods"]["combined"])
                selected = near and score >= cfg["scoring"]["minimum_score"]
                counts["selectedFrameEvidence"] += selected
            old = prior.get(pair)
            continuity_clear = bool(old and (old["frameIndex"]+1 != fi or old["blocks"] != blocks))
            quality_clear = bool(old and not continuity_clear and not history)
            reset["ALL_PAIRS", "clearedForBlockOrFrame"] += continuity_clear
            reset["ALL_PAIRS", "clearedForQualityAfterContinuityCheck"] += quality_clear
            bad = [k for k in PAIR_FLAGS if k in flags]
            if bad:
                for typ in ["A_OR_B"] + [PAIR_FLAGS[k] for k in bad]:
                    reset[typ, "observations"] += 1
                    reset[typ, "nonemptyOnEntry"] += bool(old)
                    reset[typ, "clearedForBlockOrFrame"] += continuity_clear
                    reset[typ, "clearedForQualityAfterContinuityCheck"] += quality_clear
                    reset[typ, "passedCombined"] += selected
                    reset[typ, "qualityClearAndPassedCombined"] += quality_clear and selected
            if active:
                event_id = evidence.get(r["evidenceId"])
                assert not event_id or selected
                for c in active:
                    record_case(c, frame, r, boxes, score, components, selected, event_id, detail, human_groups)
            if key not in target_pairs:
                continue
            obs = previous.get(key)
            origin = history_start(obs, flags, blocks, frame, motion) if len(history) <= 1 else obs[4]
            previous[key] = (fi, blocks, t, flags, origin)
            if key in watch:
                for metric in (CLOSE, CHANGE):
                    if r[metric] is not None:
                        times[key, None, metric].append(src_pts)
                        times[key, blocks, metric].append(src_pts)
            meta = targets.pop((key, fi), None)
            if meta is None:
                continue
            peak = peak_detail(r, meta, history, motion, obs, origin, continuity_clear, quality_clear)
            peak["combinedScore"], peak["components"] = score, components
            assert selected
            peaks_file.write(json.dumps(peak, ensure_ascii=False, separators=(",", ":")) + "\n")
            counts["peaksRead"] += 1
            missing_both = r[CLOSE] is None and r[CHANGE] is None
            if missing_both:
                both.append(peak)
            for subset, include in (("all_peaks", True), ("both_missing", missing_both),
                                    ("closing_missing", r[CLOSE] is None), ("change_missing", r[CHANGE] is None)):
                if not include:
                    continue
                def mark(group, value):
                    causes[subset, group, value] += 1
                mark("count", "peaks")
                for flag in flags:
                    mark("rawQualityFlag", flag)
                for name in ("closingPrimary", "changePrimary", "historyOrigin"):
                    mark(name, peak[name])
                mark("jointPrimary", peak["closingPrimary"]+"/"+peak["changePrimary"])
                for name in ("closingUnavailableReason", "velocityChangeUnavailableReason"):
                    mark(name, r[name] or "AVAILABLE")
                for name in ("changedBlocks", "discontinuousPairFrame", "clearedForContinuity", "clearedNonemptyAtQualityGate"):
                    if peak[name]:
                        mark("continuity", name)
                for test in peak["failedTests"]:
                    mark("rawFailedTest", test)
                for cls in peak["blockingClasses"]:
                    mark("qualityBlockClass", cls)
                if not flags:
                    mark("rawQualityFlag", "(none)")
            if bad:
                for typ in ["A_OR_B"]+[PAIR_FLAGS[k] for k in bad]:
                    reset[typ, "finalPeaks"] += 1
                    reset[typ, "finalPeaksWithActualQualityClear"] += quality_clear
    assert not targets
    assert measured["frames"] == expected["frames"] and measured["pairObservations"] == measured["expectedPairs"] == expected["pairObservations"]
    counts["frames"] += measured["frames"]
    counts["pairObservations"] += measured["pairObservations"]
    print("full diagnostic", directory.name, measured["frames"], len(both), flush=True)
    return [speed_neighbours(p, times) for p in both]



def watch_cost(parts, state, windows):
    checked, mapped = defaultdict(list), defaultdict(list)
    for s in parts:
        tick = lambda pts: endpoint(s, pts)
        a, z, cid = s["sourceStartPts"], s["sourceEndPts"], s["continuityId"]
        mapped[cid].append((tick(a), tick(z)))
        for entry in state["coverage"]:
            if entry["partId"] == s["partId"]:
                assert entry["timeBase"] == s["timeBase"]
                lo, hi = entry["range"]
                if max(lo, a) < min(hi, z):
                    checked[cid].append((tick(max(lo, a)), tick(min(hi, z))))
    def cost(coverage):
        spans = [v for cid, ranges in coverage.items() for v in audit["union"](
            (max(a, lo), min(z, hi)) for a,z in windows[cid] for lo,hi in audit["union"](ranges) if a < hi and lo < z)]
        return sum(z-a for a,z in spans), len(spans), sum(audit["length"](rs) for rs in coverage.values())
    total, n, duration = cost(mapped)
    review, m, checked_duration = cost(checked)
    return dict(watchSeconds=total, watchUnions=n, mappedSeconds=duration, checkedWatchSeconds=review,
                checkedWatchUnions=m, checkedSeconds=checked_duration)


def diagnostic():
    if not read(OUT / "replay-consistency.json")["passed"]:
        raise ValueError("A replay gate did not pass")
    assert fingerprint(inputs()) == read(OUT / "input-sha256.json")["files"], "Input changed since replay"
    if (OUT / "mde01a-32events-human-review.csv").exists():
        raise FileExistsError("Preserve the existing human review sheet. Use a separate run.")
    all_cases, review, neighbours, layers, reason_rows, neighbour_summary = [], [], [], [], [], []
    slice_counts = Counter()
    with gzip.open(OUT / "mde01a-32events-frames.jsonl.gz", "wt", compresslevel=2, encoding="utf8") as detail, \
         gzip.open(OUT / "mde01a-peak-causes.jsonl.gz", "wt", compresslevel=2, encoding="utf8") as peaks_file:
        for short, (mid, total, n_missing) in MATCHES.items():
            state = read(ANNOT / "INITIAL" / ("owner-"+mid+".json"))
            folder = STORE / ("full-"+short)
            cfg = read(folder / "run-config.json")["contact"]
            checked_peaks, segments = [], []
            windows, counts, causes, reset = defaultdict(list), Counter(), Counter(), Counter()
            for d in sorted(folder.glob(mid+"-P*")):
                by_name = {s["segmentId"]: s for s in read(d / "segments.json")}
                cases = cases_for(short, mid, d.name, by_name, state)
                groups = {}
                checked_peaks.extend(scan_part(short, d, cfg, by_name, cases, counts, windows, detail, peaks_file,
                                               groups, causes, reset, slice_counts))
                review.extend(review_table(groups, cases))
                segments.extend(by_name.values())
                all_cases.extend(cases)
            assert counts["peaksRead"] == counts["mergedEvents"] == total and len(checked_peaks) == n_missing
            assert counts["pairObservations"] >= counts["withinDistance"] >= counts["selectedFrameEvidence"] >= counts["retainedSupportFrames"]
            neighbours.extend(checked_peaks)
            layers.append(dict(match=short, **counts, **watch_cost(segments, state, windows)))
            ns = {k:sum(p[k] for p in checked_peaks) for k in checked_peaks[0] if "_has_" in k}
            neighbour_summary.append(dict(match=short, doubleMissing=n_missing, **ns))
            causes.update({("all_observations", k[0], k[1]): v for k,v in reset.items()})
            for (subset, section, key), n in sorted(causes.items()):
                reason_rows.append(dict(match=short, subset=subset, section=section, value=key, count=n))
    archived = read(STORE / "v33-01/final/summary.json")
    assert slice_counts == {(r["match"],r["split"]):r["frames"] for r in archived}
    assert sum(slice_counts.values()) == 20729, slice_counts
    assert len(all_cases) == len({c["caseId"] for c in all_cases}) == 32, len(all_cases)
    assert sum(c["pairRows"] for c in all_cases) == sum(g["observedFrames"] for g in review)
    assert len({p["eventId"] for p in neighbours}) == len(neighbours) == 15008
    assert all(c["frames"] and c["pairRows"] for c in all_cases)
    for dataset in (layers, neighbour_summary):
        dataset.append({"match":"ALL", **{k:sum(r[k] for r in dataset) for k in dataset[0] if k != "match"}})
    for r in layers:
        r["watchPct"] = 100*r["watchSeconds"]/r["mappedSeconds"]
        r["checkedWatchPct"] = 100*r["checkedWatchSeconds"]/r["checkedSeconds"]
    for r in neighbour_summary:
        for k in list(r):
            if "_has_" in k:
                r[k+"_pct"] = round(100*r[k]/r["doubleMissing"], 4)
    totals = Counter()
    for r in reason_rows:
        totals[r["subset"],r["section"],r["value"]] += r["count"]
    for (subset, section, value), n in sorted(totals.items()):
        reason_rows.append(dict(match="ALL", subset=subset, section=section, value=value, count=n))
    layer_columns = ("match", "frames", "pairObservations", "withinDistance", "selectedFrameEvidence",
                     "retainedSupportFrames", "episodes", "mergedEvents", "peaksRead", "watchUnions",
                     "watchSeconds", "mappedSeconds", "watchPct", "checkedWatchUnions", "checkedWatchSeconds",
                     "checkedSeconds", "checkedWatchPct")
    table("mde01a-five-layer.csv", ({k:r[k] for k in layer_columns} for r in layers))
    table("mde01a-causes-summary.csv", reason_rows)
    table("mde01a-neighbour-speed.csv", neighbours)
    table("mde01a-neighbour-speed-summary.csv", neighbour_summary)
    table("mde01a-32events-index.csv", all_cases)
    table("mde01a-32events-human-review.csv", review)



def case_frame_index(cases):
    """Inventory actual source frames, including the frames with zero observed pairs."""
    inventory = []
    for short,(mid,_,_) in MATCHES.items():
        selected = [c for c in cases if c["matchId"] == mid]
        stop = max(int(c["throughPts"]) for c in selected)
        for f in rows(STORE / ("full-"+short) / (mid+"-P001") / "tracks.jsonl"):
            if f["sourcePts"] > stop:
                break
            for c in selected:
                if (int(c["sourceSegmentId"]) == f["segmentId"]
                        and int(c["fromPts"]) <= f["sourcePts"] <= int(c["throughPts"])):
                    n = len(f["tracks"])
                    inventory.append(dict(caseId=c["caseId"], partId=f["partId"], segmentId=c["segmentId"],
                                          frameIndex=f["frameIndex"], sourcePts=f["sourcePts"], timeBase=f["sourceTimeBase"],
                                          timeMs=f["timeMs"], people=n, pairObservations=n*(n-1)//2))
    counts = Counter(r["caseId"] for r in inventory)
    assert counts == {c["caseId"]: int(c["frames"]) for c in cases}
    table("mde01a-32events-frame-index.csv", inventory)



def historical_controls(hints):
    """Two already documented unrelated runs in the six intervals, kept out of the 32-event denominator."""
    recorded = {(r["match"], s["case"]): s for r in read(STORE / "v33-01/final/summary.json") for s in r["subjects"]}
    results = []
    for h in hints:
        short, name = h["short"], h["case"]
        if h.get("type") != "UNRELATED" or not h["spans"] or (short, name) not in recorded:
            continue
        mid = MATCHES[short][0]
        run = STORE / ("full-"+short)
        cfg = read(run / "run-config.json")["contact"]
        stream = FeatureStream(cfg)
        spans = [(lo*1000, hi*1000, {a,b}) for lo,hi,a,b in h["spans"]]
        end = max(hi for _,hi,_ in spans)
        samples = defaultdict(list)
        for frame in rows(run / (mid+"-P001") / "tracks.jsonl"):
            if frame["timeMs"] > end:
                break
            active = [(i,keys) for i,(lo,hi,keys) in enumerate(spans,1) if lo <= frame["timeMs"] <= hi]
            for r in stream.process(frame):
                if active:
                    pair = {int(k.rsplit(":T",1)[1]) for k in r["pairTrackKeys"]}
                    for i, keys in active:
                        if keys == pair:
                            score, _ = _score(r, cfg, cfg["methods"]["combined"])
                            samples[i].append((r,score))
        for i,(lo,hi,keys) in enumerate(spans,1):
            rr = samples[i]
            results.append(dict(clue=name, match=short, hintSpan=i, fromMs=lo, throughMs=hi,
                                historicalA=recorded[short,name]["A"], frames=len(rr),
                                minDistance=min((r["normalizedDistance"] for r,_ in rr), default=None),
                                maxClosing=max((r[CLOSE] for r,_ in rr if r[CLOSE] is not None), default=None),
                                maxChange=max((r[CHANGE] for r,_ in rr if r[CHANGE] is not None), default=None),
                                maxScore=max((score for _,score in rr), default=None)))
    table("mde01a-historical-controls.csv", results)



def reference_diagnostics():
    """Measure timing in historical identity hints only. No writes to the manual columns."""
    from itertools import groupby
    from math import dist
    with (OUT / "mde01a-32events-index.csv").open(encoding="utf-8-sig") as f:
        cases = list(csv.DictReader(f))
    case_frame_index(cases)
    refs = defaultdict(list)
    hints = read(STORE / "v33-01/subjects.json")
    for hint in hints:
        if not hint["spans"] or hint["initial"] not in ("VISIBLE_CONTACT","NO_VISIBLE_CONTACT"):
            continue
        eligible = []
        for case in cases:
            if case["matchId"].split("-")[1][:4] != hint["short"] or case["visibility"] != hint["initial"]:
                continue
            point = int(case["firstContactPts"] or case["startPts"])*Fraction(case["timeBase"])
            if (case["initialId"] == hint["initialId"] if hint.get("initialId")
                    else abs(float(point)-hint["focus"]) <= .002):
                eligible.append(case)
        if not eligible:
            continue
        case, = eligible
        for i, (lo, hi, a, b) in enumerate(hint["spans"]):
            refs[case["caseId"]].append((hint["case"],hint.get("tier","SOURCE_CHECK"),i+1,
                                        frozenset((a,b)),lo*1000,hi*1000))
    series = defaultdict(list)
    comparisons = []
    # Overlapping cases can interleave on a frame. Group by physical frame before case.
    with gzip.open(OUT / "mde01a-32events-frames.jsonl.gz", "rt", encoding="utf8") as f:
        for _, batch in groupby(map(json.loads, f), lambda r:(r["partId"],r["segmentId"],r["frameIndex"])):
            frames = defaultdict(list)
            for r in batch:
                if r["caseId"] in refs:
                    frames[r["caseId"]].append(r)
            for cid, same_frame in frames.items():
                t = same_frame[0]["timeMs"]
                for name, tier, i, keys, lo, hi in refs[cid]:
                    if not lo <= t <= hi:
                        continue
                    for focus in same_frame:
                        pair = frozenset(int(k.rsplit(":T",1)[1]) for k in focus["pairTrackKeys"])
                        if pair != keys:
                            continue
                        series[cid,name,tier,i,tuple(focus["trackBlocks"])].append(focus)
                        nearby = [r for r in same_frame if r is not focus and
                                  dist(r["pairCenter"],focus["pairCenter"]) <= r["pairScalePx"]+focus["pairScalePx"]]
                        comparisons.append(dict(caseId=cid, clue=name, frame=focus["frameIndex"],
                                                referenceScore=focus["score"], alternatives=len(nearby),
                                                referenceDistance=focus["normalizedDistance"],
                                                closestAlternative=min((r["normalizedDistance"] for r in nearby), default=None),
                                                referenceClosing=focus[CLOSE], referenceChange=focus[CHANGE],
                                                maxAlternativeClosing=max((r[CLOSE] for r in nearby if r[CLOSE] is not None), default=None),
                                                maxAlternativeChange=max((r[CHANGE] for r in nearby if r[CHANGE] is not None), default=None),
                                                alternativeHigher=any(r["score"] > focus["score"] for r in nearby),
                                                alternativeCloser=any(r["normalizedDistance"] < focus["normalizedDistance"] for r in nearby),
                                                referenceInA=focus["inACandidate"]))
    summaries = []
    for (cid,name,tier,i,blocks), rr in series.items():
        case = next(c for c in cases if c["caseId"] == cid)
        anchor = float(int(case["firstContactPts"] or case["startPts"])*Fraction(case["timeBase"])*1000)
        s = dict(caseId=cid, initial=case["visibility"], clue=name, tier=tier, hintSpan=i, trackBlocks=blocks,
                 pairTrackKeys=rr[0]["pairTrackKeys"], frameCount=len(rr), anchorMs=anchor,
                 firstObservedMs=rr[0]["timeMs"], lastObservedMs=rr[-1]["timeMs"])
        for field, name2, select in (("normalizedDistance","distanceMin",min),(CLOSE,"closingMax",max),
                                     (CHANGE,"changeMax",max),("score","scoreMax",max)):
            valid = [r for r in rr if r[field] is not None]
            val = select((r[field] for r in valid), default=None)
            at = [r["timeMs"] for r in valid if r[field] == val]
            s.update({name2:val, name2+"FirstMs":min(at,default=None), name2+"LastMs":max(at,default=None),
                      name2+"Frames":len(valid)})
        summaries.append(s)
    table("mde01a-reference-timing.csv", summaries)
    table("mde01a-reference-nearby.csv", comparisons)
    mapped = {(c, name, i) for c,name,_,i,_ in series}
    missing = [(c,name,i) for c,rr in refs.items() for name,_,i,*_ in rr if (c,name,i) not in mapped]
    save("mde01a-reference-status.json", dict(casesWithHints=len(refs), spans=sum(map(len,refs.values())),
                                               observedSpans=len(mapped), unmatched=missing))
    historical_controls(hints)



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["gate", "diagnose"])
    parser.add_argument("--run-name", help="Optional fresh subdirectory under storage/experiments/mde-01a")
    args = parser.parse_args()
    if args.run_name:
        if Path(args.run_name).name != args.run_name or args.run_name in (".", ".."):
            parser.error("run-name must be one directory name")
        OUT = OUT / args.run_name
    if args.stage == "gate":
        gate()
    else:
        diagnostic()
        reference_diagnostics()
