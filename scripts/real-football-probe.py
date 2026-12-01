"""Offline football-only probe on short source windows already indexed by A."""
import argparse
import hashlib
import json
import time
from contextlib import nullcontext
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

from importlib.util import module_from_spec, spec_from_file_location

import av
import cv2
import torch
from ultralytics import YOLO, __version__, settings

ROOT = Path(__file__).resolve().parents[1]
spec = spec_from_file_location("yolo_smoke", ROOT / "scripts/real-yolo-smoke.py")
smoke = module_from_spec(spec)
spec.loader.exec_module(smoke)


def probe(model, ball, source, identity, cache, output, start, end, conf, imgsz=640, render=True):
    started = time.perf_counter()
    before = source.stat()
    keys = ("matchId", "partId", "segmentId", "frameIndex", "sourcePts", "sourceTimeBase")
    expected = {}
    with (cache / "tracks.jsonl").open(encoding="utf-8") as rows:
        for line in rows:
            row = json.loads(line)
            if row["timeMs"] >= float(end * 1000):
                break
            if row["timeMs"] >= float(start * 1000):
                expected[row["sourcePts"]] = {key: row[key] for key in keys}
    if not expected:
        raise ValueError(f"No cached frames in {identity['partId']} [{start}, {end})")
    times = []
    boxes = []
    infer = 0.0
    preview_file = av.open(str(output.with_suffix(".mp4")), "w") if render else nullcontext()
    with av.open(str(source)) as video, output.with_suffix(".jsonl").open("x", encoding="utf-8") as data, preview_file as preview:
        stream = video.streams.video[0]
        stream.thread_count = 2
        video.seek(min(expected), stream=stream)
        if render:
            encoder = preview.add_stream("libx264", rate=round(stream.average_rate), options={"preset": "ultrafast"})
            encoder.width, encoder.height, encoder.pix_fmt = stream.width, stream.height, "yuv420p"
            encoder.codec_context.thread_count = 2
            encoder.codec_context.time_base = stream.time_base
        origin = min(expected)
        for frame in video.decode(stream):
            timestamp = frame.pts * frame.time_base
            if timestamp < start:
                continue
            if timestamp >= end:
                break
            row = expected.pop(frame.pts)
            assert row["sourceTimeBase"] == str(frame.time_base)
            assert (row["matchId"], row["partId"]) == (identity["matchId"], identity["partId"])
            image = frame.to_ndarray(format="bgr24")
            t = time.perf_counter()
            result = model.predict(image, device=0, imgsz=imgsz, conf=conf, batch=1, classes=[ball], verbose=False)[0]
            torch.cuda.synchronize()
            infer += time.perf_counter() - t
            assert result.boxes.data.is_cuda
            hits = []
            for x1, y1, x2, y2, score, cls in result.boxes.data.cpu().tolist():
                assert int(cls) == ball
                hits.append(dict(bbox=[x1, y1, x2, y2], center=[(x1+x2)/2, (y1+y2)/2], confidence=score))
                if render:
                    cv2.rectangle(image, (round(x1), round(y1)), (round(x2), round(y2)), (0, 255, 255), 2)
            print(json.dumps(dict(row, football=hits)), file=data)
            times.append(float(timestamp))
            boxes.append(len(hits))
            if render:
                cv2.putText(image, f"{float(timestamp):.3f}s F{row['frameIndex']} ball={len(hits)}", (12, 35),
                            cv2.FONT_HERSHEY_SIMPLEX, .8, (0, 255, 255), 2)
                rendered = av.VideoFrame.from_ndarray(image, format="bgr24")
                rendered.pts, rendered.time_base = frame.pts - origin, frame.time_base
                preview.mux(encoder.encode(rendered))
        if render:
            preview.mux(encoder.encode())
    after = source.stat()
    assert not expected and (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
    boundaries = [float(start)] + [t for t, n in zip(times, boxes) if n] + [float(end)]
    return dict(sample=output.name, frames=len(times), framesWithBoxes=sum(n > 0 for n in boxes), boxes=sum(boxes),
                multipleFrames=sum(n > 1 for n in boxes), maxGapSeconds=max(b-a for a, b in zip(boundaries, boundaries[1:])),
                inferenceSeconds=infer, elapsedSeconds=time.perf_counter()-started)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path, help="JSON array with partId, cache, eventRoot, start, end")
    parser.add_argument("output", type=Path)
    parser.add_argument("--conf", type=float, default=.10)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--no-preview", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    meta = json.loads((ROOT / "config/yolov8n.weights.json").read_text(encoding="utf-8"))
    weights = ROOT / meta["localPath"]
    assert hashlib.sha256(weights.read_bytes()).hexdigest() == meta["sha256"]
    torch.set_num_threads(2)
    cv2.setNumThreads(2)
    settings.update({"sync": False})
    model = YOLO(str(weights)).to("cuda:0")
    ball, = [key for key, name in model.names.items() if name == "sports ball"]
    torch.cuda.reset_peak_memory_stats()
    stats = dict(weightsSha256=meta["sha256"], classId=ball, className=model.names[ball], personClass=model.names[0],
                 torch=torch.__version__, ultralytics=__version__, gpu=torch.cuda.get_device_name(0),
                 imgsz=args.imgsz, conf=args.conf, samples=[])
    for i, sample in enumerate(json.loads(args.samples.read_text(encoding="utf-8-sig")), 1):
        source, identity = smoke.manifest_source(SimpleNamespace(event_root=Path(sample["eventRoot"]), part_id=sample["partId"]))
        start, end = (Fraction(str(sample[k])) for k in ("start", "end"))
        cache = Path(sample["cache"]) / sample["partId"]
        result = probe(model, ball, source, identity, cache, args.output / f"{i:02}", start, end, args.conf, args.imgsz, not args.no_preview)
        stats["samples"].append(dict(result, partId=sample["partId"], start=float(start), end=float(end)))
        print(stats["samples"][-1], flush=True)
    stats["peakAllocatedMiB"] = torch.cuda.max_memory_allocated() / 2**20
    stats["peakReservedMiB"] = torch.cuda.max_memory_reserved() / 2**20
    (args.output / "summary.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
