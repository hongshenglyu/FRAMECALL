"""Compare a pinned football-only YOLO11n checkpoint on the V3.1 development ranges."""
import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace

import cv2
import torch
from ultralytics import YOLO, settings

probe = run_path(str(Path(__file__).with_name("real-football-probe.py")))
SHA256 = "fb37942448e7de08745e8aab148d0794f680a738ddd55e5f17abe9ab2d6313fb"
RANGES = (
    ("E2026-74AA541E7B", "74AA", 212, 257),
    ("E2026-05874991CE", "0587", 609, 654),
    ("E2025-152F696FA9", "152F", 758, 803),
    ("E2026-74AA541E7B", "74AA", 1246, 1251),
    ("E2025-152F696FA9", "152F", 750, 758),
    ("E2025-152F696FA9", "152F", 819, 826),
)

class TwoTiles:
    """Two overlapping full-height crops for the two distant-view diagnostics."""
    def __init__(self, model):
        self.model = model

    def predict(self, image, **kwargs):
        from torchvision.ops import nms
        width = image.shape[1]
        span = round(.57 * width)
        boxes = []
        for x in (0, width - span):
            pred = self.model.predict(image[:, x:x+span], **kwargs)[0].boxes.data.clone()
            pred[:, [0, 2]] += x
            boxes.append(pred)
        boxes = torch.cat(boxes)
        boxes = boxes[nms(boxes[:, :4], boxes[:, 4], .45)]
        return [SimpleNamespace(boxes=SimpleNamespace(data=boxes))]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("weights", "root2026", "root2025", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--tiles", action="store_true")
    args = parser.parse_args()
    if hashlib.sha256(args.weights.read_bytes()).hexdigest() != SHA256:
        parser.error("checkpoint digest mismatch")
    settings.update({"sync": False})
    torch.set_num_threads(2)
    cv2.setNumThreads(2)
    model = YOLO(str(args.weights)).to("cuda:0")
    assert model.names == {0: "ball"}, model.names
    args.output.mkdir(parents=True, exist_ok=False)
    stats = []
    ranges = RANGES
    if args.tiles:
        model = TwoTiles(model)
        ranges = (RANGES[3], ("E2026-05874991CE", "0587", 617, 623))
    for mid, short, start, end in ranges:
        pid = mid + "-P001"
        root = args.root2026 if mid.startswith("E2026") else args.root2025
        source, identity = probe["smoke"].manifest_source(SimpleNamespace(event_root=root, part_id=pid))
        cache = probe["ROOT"] / "storage/experiments" / ("full-" + short) / pid
        entry = probe["probe"](model, 0, source, identity, cache, args.output / f"{short}-{start}",
                               Fraction(start), Fraction(end), .10, 960, False)
        stats.append(entry)
        print(entry, flush=True)
    (args.output / "summary.json").write_text(json.dumps(stats, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
