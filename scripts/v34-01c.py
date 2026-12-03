"""V3.4-01C. Exact-frame evaluation of owner-marked subjects on the development pilot."""
import argparse
import csv
import hashlib
import importlib
import json
import statistics
import subprocess
import sys
from collections import Counter
from itertools import product
from pathlib import Path

base = importlib.import_module("v34-01")
OUT = base.OUT / "quality-01c"
LABELS = ("A", "B")
META = (*base.KEYS, "segmentId", "caseId", "role")


def key(row):
    return tuple(row[k] for k in base.KEYS)


def iou(a, b):
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    intersection = max(0, x2-x1) * max(0, y2-y1)
    union = (a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - intersection
    return intersection / union


def match(truth, boxes, *, threshold=.5):
    choices = []
    for label in LABELS:
        candidates = [None]
        if truth[label] != "UNKNOWN":
            for j, box in enumerate(boxes):
                overlap = iou(truth[label], box)
                if overlap >= threshold:
                    candidates.append((j, overlap))
        choices.append(candidates)
    best, score = {}, (0, 0)
    for pair in product(*choices):
        found = {label: edge for label, edge in zip(LABELS, pair) if edge is not None}
        if len({edge[0] for edge in found.values()}) != len(found):
            continue
        current = (len(found), sum(edge[1] for edge in found.values()))
        if current > score:
            best, score = found, current
    return best


def references(path):
    content = path.read_bytes()
    supplied = json.loads(content.decode("utf-8-sig"))
    blank = base.read(base.OUT / "review/blank.json")
    frozen = base.read(base.OUT / "reference-frames.json")
    pilot = base.PLAN["pilot"]
    chosen = [frozen[n-1] for n in pilot]
    expected = [row for case in chosen for row in case["frames"]]
    assert len(frozen) == 32 and pilot == [1, 4, 6, 16, 29, 30]
    assert len(supplied) == len(blank) == len(expected) == len({key(r) for r in expected}) == 18
    for row, empty, frame in zip(supplied, blank, expected):
        for field in META:
            assert row[field] == empty[field] == frame[field], (frame["caseId"], frame["role"], field)
        for label in LABELS:
            box = row[label]
            assert box == "UNKNOWN" or (
                isinstance(box, list) and len(box) == 4 and all(type(c) is int for c in box)
                and 0 <= box[0] < box[2] <= row["width"] and 0 <= box[1] < box[3] <= row["height"]
            ), (row["caseId"], row["role"], label)
        assert row["distance"] in ("NEAR", "FAR", "UNKNOWN"), (row["caseId"], row["role"], "distance")
        assert row["occlusion"] in ("CLEAR", "PARTIAL", "UNKNOWN"), (row["caseId"], row["role"], "occlusion")
    return supplied, dict(zip([case["caseId"] for case in chosen], pilot)), content


def records(path, requested):
    found = {}
    with path.open(encoding="utf8") as stream:
        for line in stream:
            row = json.loads(line)
            identity = key(row)
            if identity in requested:
                assert identity not in found, identity
                found[identity] = row
    return found


def metrics(rows):
    eligible = [row for row in rows if row["valid"] == 2]
    selected = [edge for row in rows for edge in row["matches"].values()]
    stats = lambda values: dict(zip(("min", "median", "max"), (min(values), statistics.median(values), max(values)))) if values else None
    return dict(subjects=sum(r["valid"] for r in rows), hits=len(selected), pairFrames=len(eligible),
                pairs=sum(len(r["matches"]) == 2 for r in eligible),
                anchorFrames=sum(r["role"] == "anchor" for r in eligible),
                anchorPairs=sum(r["role"] == "anchor" and len(r["matches"]) == 2 for r in eligible),
                gains=sum(len(r["gains"]) for r in rows), losses=sum(len(r["losses"]) for r in rows),
                iou=stats([e["iou"] for e in selected]), confidence=stats([e["confidence"] for e in selected]))


def evaluate(path):
    refs, event_numbers, content = references(path)
    OUT.mkdir(exist_ok=True)
    source_plan = base.read(base.OUT / "source-frames.json")
    cached_keys = {key(row) for clip in source_plan for row in clip["frames"]}
    needed = {key(row) for row in refs}
    supplements = [
        {"purpose": case, "frames": [{k: r[k] for k in META} for r in refs
                                     if r["caseId"] == case and key(r) not in cached_keys]}
        for case in event_numbers
    ]
    supplements = [clip for clip in supplements if clip["frames"]]
    with (OUT / "owner-reference.json").open("xb") as stream:
        stream.write(content)
    base.write(OUT / "supplements.json", supplements)
    details, summary = {}, {}
    for group, (weight, imgsz, half) in base.PLAN["models"].items():
        old = base.OUT / group
        run = base.read(old / "run.json")
        assert run["status"] == "COMPLETED" and run["frames"] == len(cached_keys) == 1109
        assert (run["model"], run["imgsz"], run["half"], run["sha256"]) == (
            weight, imgsz, half, base.PLAN["weightsSha256"][weight])
        cached = records(old / "detections.jsonl", needed)
        assert cached.keys() == needed & cached_keys
        if supplements:
            subprocess.run([sys.executable, "-B", __file__, "--supplement", group], check=True)
        fresh = records(OUT / group / "detections.jsonl", needed) if supplements else {}
        assert fresh.keys() == needed - cached_keys
        rows = []
        for ref in refs:
            identity = key(ref)
            prediction = (cached | fresh)[identity]
            boxes = prediction["boxes"]
            assert all(len(b) == 6 and b[5] == 0 for b in boxes)
            matches = {label: dict(index=index, iou=overlap, confidence=boxes[index][4])
                       for label, (index, overlap) in match(ref, boxes).items()}
            baseline = details["D0"][len(rows)]["matches"] if group != "D0" else matches
            rows.append(dict(**{field: ref[field] for field in META}, event=event_numbers[ref["caseId"]],
                             distance=ref["distance"], occlusion=ref["occlusion"],
                             valid=sum(ref[label] != "UNKNOWN" for label in LABELS),
                             matches=matches, gains=sorted(matches.keys()-baseline.keys()),
                             losses=sorted(baseline.keys()-matches.keys()), boxes=boxes))
        details[group] = rows
        summary[group] = dict(metrics(rows), reused=len(cached), supplemented=len(fresh),
                              strata={f"{field}/{value}": metrics([r for r in rows if r[field] == value])
                                      for field in ("distance", "occlusion") for value in sorted({r[field] for r in rows})})
    base.write(OUT / "summary.json", dict(referenceSHA256=hashlib.sha256(content).hexdigest(),
                frames=len(refs), unknown=Counter(label for r in refs for label in LABELS if r[label] == "UNKNOWN"),
                models=summary))
    base.write(OUT / "match-details.json", details)
    with (OUT / "events.csv").open("x", encoding="utf8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["event", "group", "before_hits", "before_valid", "anchor_hits", "anchor_valid",
                         "after_hits", "after_valid", "gains_vs_D0", "losses_vs_D0"])
        for n in event_numbers.values():
            for group, rows in details.items():
                case = [r for r in rows if r["event"] == n]
                writer.writerow([n, group, *(v for r in case for v in (len(r["matches"]), r["valid"])),
                                 sum(len(r["gains"]) for r in case), sum(len(r["losses"]) for r in case)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--reference", type=Path)
    mode.add_argument("--supplement", choices=base.PLAN["models"])
    args = parser.parse_args()
    if args.reference:
        evaluate(args.reference)
    else:
        base.run(args.supplement, folder=OUT / args.supplement, clips=base.read(OUT / "supplements.json"))
