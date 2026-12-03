"""V3.4-01D fixed 810-second development-only detector and tracking comparison."""
import argparse
import hashlib
import importlib
import json
import shutil
from fractions import Fraction

base = importlib.import_module("v34-01")
quality = importlib.import_module("v34-01c")
key = quality.key
OUT = base.OUT / "continuous-01d"
GROUPS = ("D0", "D1", "D2", "D3")
ENV = ("av", "torch", "cuda", "ultralytics", "gpu")
BOX_FIELDS = ("x1", "y1", "x2", "y2", "confidence", "classId")


def rows(path):
    with path.open(encoding="utf8") as f:
        yield from map(json.loads, f)


def history(short):
    return base.STORE / f"full-{short}" / (base.DEV[short] + "-P001")


def prepare():
    plan = base.read(base.ROOT / "config/contact-interaction.dev.json")["intervals"]
    assert sum(len(v) for v in plan.values()) == 6 and set(plan) == set(base.DEV)
    d0 = OUT / "D0"
    d0.mkdir(parents=True)
    clips = []
    for short, match in base.DEV.items():
        directory = history(short)
        metadata = base.read(directory / "detection-run.json")
        segments = base.read(directory / "segments.json")
        assert metadata["status"] == "COMPLETED" and metadata["device"] == "cuda:0"
        assert (metadata["weightsSha256"], metadata["imgsz"], metadata["confidenceThreshold"],
                metadata["classes"], metadata["batch"], metadata["stride"]) == (
                base.PLAN["weightsSha256"]["yolov8n"], 640, .10, [0], 1, 1)
        old = base.read(base.OUT / "D0/run.json")["environment"]
        assert all(metadata["versions"][v] == old[v] for v in ("av", "torch", "ultralytics"))
        assert metadata["torchCudaBuild"] == old["cuda"]
        windows = []
        for name, start, end in plan[short]:
            assert end - start == 135
            clip = dict(purpose=f"{short}-{name}", short=short, matchId=match, start=start, end=end,
                        frames=[], contiguous=True)
            clips.append(clip)
            windows.append(clip)
        with (d0 / f"{short}.jsonl").open("x", encoding="utf8") as out:
            for row in rows(directory / "detections.jsonl"):
                t = row["sourcePts"] * Fraction(row["sourceTimeBase"])
                if t >= windows[-1]["end"]:
                    break
                for clip in windows:
                    if clip["start"] <= t < clip["end"]:
                        frame = {k: row[k] for k in base.KEYS}
                        assert row["matchId"] == match and row["partId"] == match + "-P001"
                        clip["frames"].append(frame)
                        print(json.dumps(dict(frame, boxes=[[b[k] for k in BOX_FIELDS] for b in row["detections"]])), file=out)
        for clip in windows:
            frames = clip["frames"]
            a, b = frames[0], frames[-1]
            segment, = [s for s in segments if s["sourceStartPts"] <= a["sourcePts"] <= b["sourcePts"] < s["sourceEndPts"]]
            assert a["sourceTimeBase"] == b["sourceTimeBase"] == segment["timeBase"]
            assert all(x["frameIndex"] + 1 == y["frameIndex"] and x["sourcePts"] < y["sourcePts"]
                       for x, y in zip(frames, frames[1:]))
            clip["sourceSegmentId"] = segment["sourceSegmentId"]
            clip["segmentId"] = segment["segmentId"]
            print(clip["purpose"], len(frames), key(a), key(b), flush=True)
    assert sum(len(c["frames"]) for c in clips) == 20729
    base.write(OUT / "clips.json", clips)


def detect(group, pilot, resume=False):
    all_clips = base.read(OUT / "clips.json")
    clips = all_clips[:1] if pilot else (all_clips[1:] if group == "D3" else all_clips)
    stage = OUT / ("D3-pilot" if pilot else group)
    target = stage
    previous = []
    expected = [key(r) for c in clips for r in c["frames"]]
    if resume:
        assert not pilot and not (stage / "verified.json").exists()
        failed = base.read(stage / "run.json")
        previous = [key(r) for r in rows(stage / "detections.jsonl")]
        assert failed["status"] == "FAILED" and failed["frames"] == len(previous) < len(expected)
        assert previous == expected[:len(previous)]
        remaining = set(expected[len(previous):])
        clips = [dict(c, frames=[r for r in c["frames"] if key(r) in remaining]) for c in clips]
        clips = [c for c in clips if c["frames"]]
        target = OUT / f"{group}-resume"
    assert not pilot or group == "D3"
    if not pilot:
        passed = base.read(OUT / "D3-pilot/verified.json")
        assert passed["frames"] == len(all_clips[0]["frames"])
    needed = {key(r) for c in clips for r in c["frames"]}
    cached = {}
    early = base.read(base.OUT / group / "run.json")
    weight, imgsz, half = base.PLAN["models"][group]
    for root in (base.OUT, quality.OUT):
        cache = root / group
        run = base.read(cache / "run.json")
        assert (run["status"], run["model"], run["imgsz"], run["half"], run["sha256"]) == (
            "COMPLETED", weight, imgsz, half, base.PLAN["weightsSha256"][weight])
        assert all(run["environment"][v] == early["environment"][v] for v in ENV)
        found = quality.records(cache / "detections.jsonl", needed)
        assert not cached.keys() & found.keys()
        cached.update(found)
    # Do not use cached detections in the uninterrupted D3 resource gate.
    if pilot:
        cached = {}
    base.run(group, folder=target, clips=clips, cached=cached)
    run = base.read(target / "run.json")
    observed = [key(r) for r in rows(target / "detections.jsonl")]
    assert observed == [key(r) for c in clips for r in c["frames"]]
    assert run["inferred"] + run["reused"] == run["frames"] == len(observed)
    assert run["reused"] == len(cached)
    assert run["shapes"] == early["shapes"]
    assert all(run["environment"][v] == early["environment"][v] for v in ENV)
    if pilot:
        assert run["inferred"] == len(observed) and not run.get("error")
    result = {"frames": len(previous) + len(observed), "reused": len(cached)}
    assert previous + observed == expected
    if resume:
        merged = target / "merged.jsonl"
        with merged.open("xb") as out:
            for source in (stage / "detections.jsonl", target / "detections.jsonl"):
                with source.open("rb") as stream:
                    shutil.copyfileobj(stream, out)
        result.update(resume=target.name, reused=len(cached) + failed["reused"])
    base.write(stage / "verified.json", result)


def detection_path(group):
    stage = OUT / group
    run = base.read(stage / "verified.json")
    if "resume" in run:
        return OUT / run["resume"] / "merged.jsonl"
    return stage / "detections.jsonl"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "detect"])
    parser.add_argument("--group", choices=GROUPS[1:])
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.action == "prepare":
        prepare()
    else:
        detect(args.group, args.pilot, args.resume)
