"""Replay only the two V3.2-01B source windows with automatic or observed ball boxes."""
import argparse
import json
import math
from pathlib import Path
from runpy import run_path

probe = run_path(str(Path(__file__).with_name("probe-contest-relations.py")))
# Visible ball extents measured on decoded source frames. No participant labels.
CASES = {
    "C08": (("152F", 819), {74062771: [902, 642, 983, 723], 74077771: [831, 356, 912, 437]}),
    "C12": (("74AA", 793), {71824912: [665, 454, 679, 468], 71847412: [706, 450, 720, 464]}),
}


def observed_rows(ballrows, marks):
    assert marks.keys() <= {row["sourcePts"] for row in ballrows}
    rows = []
    for row in ballrows:
        box = marks.get(row["sourcePts"])
        hits = []
        if box:
            x1, y1, x2, y2 = box
            hits.append(dict(bbox=box, center=[(x1+x2)/2, (y1+y2)/2], confidence=1.0))
        rows.append(dict(row, football=hits))
    return rows


def replay(frames, ballrows, marks, timing):
    pts = [f["sourcePts"] for f in frames]
    attempts = []

    def propose(i, j, players, ages, balls, times):
        choices, reason = probe["hypotheses"](i, j, players, ages, balls, times)
        retained = []
        for choice in choices:
            initial_gap = None
            if j < i and choice["type"] == "CONTROL":
                a, b = [players[choice["prior"]][0][k] for k in choice["pair"]]
                initial_gap = math.dist(a[:2], b[:2]) / ((a[2]+b[2])/2)
            keep = not timing or initial_gap is None or initial_gap <= 1.10
            if keep:
                retained.append(choice)
            if pts[i] in marks or initial_gap is not None:
                attempts.append(dict(pts=pts[i], witnessPts=pts[j], pair=choice["pair"],
                                     holder=choice["holder"], type=choice["type"],
                                     motionStartPts=pts[choice["prior"]], initialGapHeights=initial_gap,
                                     retained=keep))
        if choices and not retained:
            reason = "NO_EARLY_CHALLENGE"
        return retained, reason

    trace = probe["establish"](frames, ballrows, propose)
    if not timing:
        assert trace == probe["establish"](frames, ballrows)
    decisions = [r for r in trace if r["pts"] in marks or "pair" in r]
    focus = [{"pts": row["sourcePts"], "boxes": row["football"]}
             for row in ballrows if row["sourcePts"] in marks]
    return dict(observations=focus, decisions=decisions, proposals=attempts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    windows = probe["load_windows"]({key for key, _ in CASES.values()})
    with args.output.open("x", encoding="utf8") as f:
        for case, (key, marks) in CASES.items():
            window = windows[key]
            frames = window["frames"]
            automatic = window["ball"]
            observed = observed_rows(automatic, marks)
            # Control for removing other frames independently of replacing the boxes.
            same_frames = [row if row["sourcePts"] in marks else dict(row, football=[])
                           for row in automatic]
            for mode, rows in (("automatic", automatic), ("automaticAtMarks", same_frames),
                               ("observed", observed)):
                for timing in (False, True):
                    record = dict(case=case, partId=window["part"], sourceTimeBase=frames[0]["sourceTimeBase"],
                                  mode=mode, timing=timing, **replay(frames, rows, marks, timing))
                    f.write(json.dumps(record, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
