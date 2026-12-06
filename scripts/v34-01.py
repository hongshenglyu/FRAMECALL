"""V3.4-01: freeze development source frames, prepare blind review, or run one CUDA model."""
import csv
import hashlib
import importlib
import json
import os
import platform
import re
import subprocess
import sys
import time
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import av

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
STORE = ROOT / "storage/experiments"
OUT = STORE / "v34-01"
PLAN = json.loads((SCRIPTS / "v34-01.json").read_text(encoding="utf8"))
DEV = {"74AA": "E2026-74AA541E7B", "0587": "E2026-05874991CE", "152F": "E2025-152F696FA9"}
KEYS = ("partId", "frameIndex", "sourcePts", "sourceTimeBase", "width", "height")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, value):
    with path.open("x", encoding="utf8") as out:
        json.dump(value, out, ensure_ascii=False, indent=2)


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def source_path(part):
    assert part in {mid + "-P001" for mid in DEV.values()}, part
    mapping = read(ROOT / ".codex-work/v30-11a-samples.json")
    local = next(row for row in mapping if row["partId"] == part)
    locate = importlib.import_module("real-yolo-smoke").manifest_source
    path, _ = locate(SimpleNamespace(event_root=Path(local["eventRoot"]), part_id=part))
    manifest = read(ROOT / "docs/data/full-match-annotation.json")
    entry = next(p for m in manifest["matches"] if m["matchId"] in DEV.values()
                 for p in m["parts"] if p["partId"] == part)
    assert path.stat().st_size == entry["sizeBytes"], part
    return path


def decode(frames, contiguous=False, source=None):
    first = frames[0]
    path = source if source is not None else source_path(first["partId"])
    stat = path.stat()
    expected = iter(frames)
    row = next(expected)
    with av.open(str(path)) as video:
        stream = video.streams.video[0]
        stream.thread_count = 2
        assert str(stream.time_base) == first["sourceTimeBase"]
        video.seek(first["sourcePts"], stream=stream, backward=True)
        for frame in video.decode(stream):
            if frame.pts is None:
                raise ValueError("Missing source PTS")
            if frame.pts < row["sourcePts"]:
                assert not contiguous or row == first, (first, frame.pts)
                continue
            assert (frame.pts, str(frame.time_base), frame.width, frame.height) == (
                row["sourcePts"], row["sourceTimeBase"], row["width"], row["height"])
            yield row, frame.to_ndarray(format="bgr24")
            row = next(expected, None)
            if row is None:
                break
    assert row is None, row
    assert (path.stat().st_size, path.stat().st_mtime_ns) == (stat.st_size, stat.st_mtime_ns)


def freeze():
    intervals = read(ROOT / "config/contact-interaction.dev.json")["intervals"]
    clips = []
    for short, start, end, purpose in PLAN["clips"]:
        assert any(a <= start < end <= b for _, a, b in intervals[short])
        part = DEV[short] + "-P001"
        cache = STORE / f"full-{short}" / part
        frames = []
        with (cache / "detections.jsonl").open(encoding="utf8") as source:
            for line in source:
                row = json.loads(line)
                seconds = row["sourcePts"] * Fraction(row["sourceTimeBase"])
                if seconds >= end:
                    break
                if seconds >= start:
                    assert row["partId"] == part
                    frames.append({key: row[key] for key in KEYS})
        assert len(frames) == frames[-1]["frameIndex"] - frames[0]["frameIndex"] + 1
        digest = hashlib.sha256()
        for _, image in decode(frames, contiguous=True):
            digest.update(image)
        clips.append(dict(start=start, end=end, purpose=purpose, frames=frames, bgrSha256=digest.hexdigest()))
    write(OUT / "source-frames.json", clips)


def review():
    import cv2

    base = STORE / "mde-01a"
    old = STORE / "mde-01a-2"
    cases = rows(base / "mde01a-32events-index.csv")
    prior = {r["caseId"]: r for r in rows(old / "mde01a2-chat-review.csv")}
    indices = defaultdict(list)
    for row in rows(base / "mde01a-32events-frame-index.csv"):
        indices[row["caseId"]].append(row)
    assert len(cases) == len(prior) == len(indices) == 32
    folder = OUT / "review"
    folder.mkdir()
    packet = []
    pilot = []
    for number, case in enumerate(cases, 1):
        identifier = case["caseId"]
        manual = prior[identifier]
        tb = Fraction(case["timeBase"])
        assert all(manual[key] == case[key] for key in ("partId", "timeBase", "segmentId", "fromPts", "throughPts"))
        exact = re.findall(r"源PTS\s*(?:为\s*)?(\d+)", manual["note"])
        index = indices[identifier]
        pts = [int(r["sourcePts"]) for r in index]
        initial = int(case["firstContactPts"] or case["startPts"])
        anchor = int(exact[-1]) if exact else initial
        if exact:
            assert anchor in pts, (identifier, anchor)
        middle = min(range(len(pts)), key=lambda i: abs(pts[i] - anchor))
        before = min(range(middle), key=lambda i: abs(pts[i] - pts[middle] + Fraction("0.4") / tb))
        after = min(range(middle + 1, len(pts)), key=lambda i: abs(pts[i] - pts[middle] - Fraction("0.4") / tb))
        part = case["partId"]
        with av.open(str(source_path(part))) as source:
            stream = source.streams.video[0]
            width, height = stream.width, stream.height
        frames = []
        for role, i in zip(("before", "anchor", "after"), (before, middle, after)):
            row = index[i]
            assert (row["partId"], row["segmentId"], row["timeBase"]) == (part, case["segmentId"], str(tb))
            frames.append(dict(partId=part, frameIndex=int(row["frameIndex"]), sourcePts=pts[i],
                               sourceTimeBase=str(tb), width=width, height=height, role=role,
                               caseId=identifier, segmentId=case["segmentId"]))
        packet.append(dict(caseId=identifier, initial=case["visibility"], initialAnchorPts=initial,
                           priorRecord=manual, frames=frames))
        if number in PLAN["pilot"]:
            # The accepted no-overlay clip is context only. Exact stills decode from the physical source.
            preview = old / f"{identifier}-source.mp4"
            assert preview.is_file()
            for row, image in decode(frames):
                name = f'{identifier}-{row["role"]}.png'
                ok, png = cv2.imencode(".png", image)
                assert ok
                (folder / name).write_bytes(png.tobytes())
                pilot.append(dict(row, image=name, preview=f"../../mde-01a-2/{preview.name}",
                                  A=None, B=None, distance=None, occlusion=None))
    assert len(pilot) == 18
    write(OUT / "reference-frames.json", packet)
    write(folder / "blank.json", pilot)
    template = (SCRIPTS / "v34-01-review.html").read_text(encoding="utf8")
    (folder / "index.html").write_text(template.replace("__FRAMES__", json.dumps(pilot)), encoding="utf8")


def run(group, *, folder=None, clips=None, cached=None):
    (OUT / "settings").mkdir(exist_ok=True)
    os.environ["YOLO_CONFIG_DIR"] = str(OUT / "settings")
    os.environ.setdefault("YOLO_AUTOINSTALL", "false")
    import psutil
    import torch
    import ultralytics
    import numpy as np

    torch.set_num_threads(2)
    weights, size, half = PLAN["models"][group]
    path = (ROOT / "models/yolo/v8.3.0" if weights == "yolov8n" else OUT / "weights") / f"{weights}.pt"
    subset = clips is not None
    folder = folder or OUT / group
    if clips is None:
        clips = read(OUT / "source-frames.json")
    folder.mkdir()
    samples = []
    process = psutil.Process()
    query = "memory.used,temperature.gpu,utilization.gpu,clocks.gr,clocks.mem"

    def sample():
        values = subprocess.check_output(["nvidia-smi", "-i", "0", f"--query-gpu={query}",
                                          "--format=csv,noheader,nounits"], text=True).strip().split(", ")
        samples.append(dict(zip(query.split(","), values), rss=process.memory_info().rss,
                            available=psutil.virtual_memory().available))

    times, shapes, counts = [], set(), []
    cached = cached or {}
    reused = 0
    total_start = time.perf_counter()
    result = dict(status="FAILED", model=weights, imgsz=size, half=half)
    try:
        sample()
        assert torch.cuda.is_available()
        with path.open("rb") as stream:
            result["sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
        if result["sha256"] != PLAN["weightsSha256"][weights]:
            raise ValueError(f"WEIGHTS_HASH_MISMATCH: {path.name}")
        result.update(environment=dict(os=platform.platform(), python=platform.python_version(),
                      gpu=torch.cuda.get_device_name(), vram=torch.cuda.get_device_properties(0).total_memory,
                      ram=psutil.virtual_memory().total, torch=torch.__version__, cuda=torch.version.cuda,
                      av=av.__version__, ultralytics=ultralytics.__version__))
        torch.cuda.reset_peak_memory_stats()
        model = ultralytics.YOLO(str(path)).to("cuda:0")

        def observe(_module, inputs):
            tensor = inputs[0]
            assert tensor.device.type == "cuda" and tensor.dtype == (torch.float16 if half else torch.float32)
            shapes.add(tuple(tensor.shape))

        model.model.register_forward_pre_hook(observe)
        predict = dict(PLAN["predict"], imgsz=size, half=half)
        last_sample = 0
        with (folder / "detections.jsonl").open("x", encoding="utf8") as output:
            for clip in clips:
                digest = hashlib.sha256()
                for index, (row, image) in enumerate(decode(clip["frames"], contiguous=clip.get("contiguous", not subset))):
                    if index == 0 and not subset:
                        for _ in range(5):
                            model.predict(image, **predict)
                        sample()
                    digest.update(image)
                    frame_key = tuple(row[k] for k in KEYS)
                    if frame_key in cached:
                        boxes = cached[frame_key]["boxes"]
                        reused += 1
                    else:
                        torch.cuda.synchronize()
                        start = time.perf_counter()
                        prediction = model.predict(image, **predict)[0]
                        torch.cuda.synchronize()
                        times.append(time.perf_counter() - start)
                        assert prediction.boxes.data.is_cuda
                        boxes = prediction.boxes.data.cpu().tolist()
                    counts.append(len(boxes))
                    output.write(json.dumps(dict(row, boxes=boxes)) + "\n")
                    if time.perf_counter() - last_sample >= 1:
                        sample()
                        last_sample = time.perf_counter()
                if not subset:
                    assert digest.hexdigest() == clip["bgrSha256"], clip["purpose"]
                print(group, clip["purpose"], len(counts), flush=True)
        assert shapes
        result.update(status="COMPLETED", allocated=torch.cuda.max_memory_allocated(),
                      reserved=torch.cuda.max_memory_reserved())
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        result.update(frames=len(counts), inferred=len(times), reused=reused, boxes=sum(counts), zero=counts.count(0), seconds=sum(times),
                      elapsed=time.perf_counter()-total_start, shapes=sorted(shapes), samples=samples)
        if times:
            result.update(medianMs=float(np.median(times)*1000), p95Ms=float(np.percentile(times,95)*1000))
        write(folder / "run.json", result)


if __name__ == "__main__":
    command, = sys.argv[1:]
    if command == "freeze":
        freeze()
    elif command == "review":
        review()
    else:
        run(command)
