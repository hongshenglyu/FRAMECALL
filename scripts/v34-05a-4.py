"""Reproduce local pair diagnostics from the 01D D2 and 05A-2 caches."""
from collections import defaultdict
import argparse
import importlib
from pathlib import Path

joint = importlib.import_module("v34-05a-2")
base, score = joint.base, joint.s
review = base.STORE / "v34-05a-3"
verified = joint.OUT / "verified/development"


def audit(name, case, window, pairs, anchors, detections):
    folder = score.OUT / "D2/association" / name
    region = base.read(base.STORE / "v34-03b-2a" / (name + "-owner-roi.json"))["region"]
    cfg = base.read(verified / "summary.json")["A"]
    stream = joint.h.features.FeatureStream(cfg)
    supports = defaultdict(list)
    for key, original in joint.source_rows(folder / "combined.jsonl"):
        for index, ep in enumerate(original["event"]["pairEpisodes"]):
            pair = tuple(sorted(int(k.split(":T")[-1]) for k in ep["pairTrackKeys"]))
            if pair in pairs:
                for span in ep["evidenceIntervals"]:
                    for i in range(span["startFrameIndex"], span["endFrameIndex"] + 1):
                        supports[pair, i].append([key, index])
    evidence, snapshots = [], []
    scene_peak = None
    for frame in score.pipeline.rows(folder / "tracks.jsonl"):
        pts, i = frame["sourcePts"], frame["frameIndex"]
        if pts > window[1]:
            break
        tracks = {t["trackId"]: t for t in frame["tracks"]}
        if pts in anchors:
            det = detections[frame["partId"], pts]
            assert all(frame[k] == det[k] for k in base.KEYS)
            for t in tracks.values():
                assert det["boxes"][t["detectionIndex"]][:4] == t["detectionBbox"]
            snapshots.append(dict(frame=i, pts=pts, tracks=list(tracks.values()), boxes=det["boxes"]))
        for row in stream.process(frame):
            pair = tuple(sorted(int(k.split(":T")[-1]) for k in row["pairTrackKeys"]))
            if pts < window[0] or (pair not in pairs and case != "H15"):
                continue
            value, parts = joint.h.features._score(row, cfg, cfg["methods"]["combined"])
            if case == "H15" and (scene_peak is None or scene_peak["A"] < value):
                scene_peak = dict(A=value, pair=pair, frame=i, pts=pts)
            if pair not in pairs:
                continue
            points = [(x/frame["width"], y/frame["height"]) for x,y in row["points"]]
            good = not joint.BAD.intersection(row["qualityFlags"]) and all(
                tracks[k]["detectionIndex"] is not None and tracks[k]["detectionBbox"] for k in pair)
            evidence.append(dict(pair=pair, pts=pts, frame=i, A=value, parts=parts,
                d=row["normalizedDistance"], closing=row[joint.MOTION[0]], change=row[joint.MOTION[1]],
                flags=row["qualityFlags"], history=row["motionSupport"], good=good,
                roi=joint.region_at(region,pts,points), feet=points, episodes=supports[pair,i]))
    assert {f["pts"] for f in snapshots} == set(anchors)
    return dict(case=case, window=window, evidence=evidence, snapshots=snapshots, scenePeak=scene_peak)


def main(out):
    out.mkdir(parents=True, exist_ok=True)
    history = base.read(review / "owner-preliminary-complete.json")["decisions"]
    referee = base.read(review / "referee-self-reported-48c159c9.json")["decisions"]
    selected = {x["id"]:x for x in base.read(review/"selected.json")}
    jobs = []
    for case, name, pairs, extra in [
        ("H15","74AA-check",[(3754,4108)],[77057062,77075062,77223562]),
        ("H24","152F-design",[(1649,1785),(1785,1903),(1948,1950),(1649,1775),(1775,1785)],
         [68430869,68487869,68541869,68682869,68910869])]:
        h = history[case]
        anchors = sorted({h["contactPts"],referee[case]["contactPts"],*extra})
        jobs.append((name,case,[h["startPts"],h["endPts"]],pairs,anchors))
    for name, ids in [("74AA-check",["S04","S05"]),("152F-design",["S29","S31","S32"])]:
        mapping = {m["id"]:m for m in base.read(review/(name+"-mapping.json"))}
        processes = {p["id"]:p for p in base.read(verified/(name+"-processes.json"))}
        pairs, anchors = set(), []
        for k in ids:
            m = mapping[k]
            p = processes[m["process"]]
            assert p["seed"]["pair"] == m["pair"] and p["seed"]["uid"] == m["triggerEpisode"]
            assert p["seed"]["pts"] == m["triggerPts"] == selected[k]["trigger"]["pts"]
            assert p["window"] == selected[k]["window"] == selected[ids[0]]["window"]
            pairs.add(tuple(sorted(int(t.split(":T")[-1]) for t in m["pair"])))
            anchors.append(m["triggerPts"])
        if name=="74AA-check":
            anchors.append(history["H14"]["contactPts"])
        jobs.append((name,ids[0]+"-shared",selected[ids[0]]["window"],pairs,anchors))
    wanted = {pts for *_,anchors in jobs for pts in anchors}
    detections = {(r["partId"],r["sourcePts"]):r for r in score.pipeline.rows(score.OUT/"D2/detections.jsonl")
                  if r["sourcePts"] in wanted}
    results = [audit(*job,detections) for job in jobs]
    for result in results:
        if "shared" not in result["case"]:
            continue
        name = "74AA-check" if result["case"].startswith("S04") else "152F-design"
        processes = base.read(verified/(name+"-processes.json"))
        for process in processes:
            seed = process["seed"]
            if seed["pts"] not in {f["pts"] for f in result["snapshots"]}:
                continue
            pair = tuple(sorted(int(k.split(":T")[-1]) for k in seed["pair"]))
            row = next(x for x in result["evidence"] if x["pts"]==seed["pts"] and x["pair"]==pair)
            assert abs(row["A"]-seed["score"])<1e-10 and seed["uid"] in row["episodes"]
            assert row["good"] and row["roi"]=="NEAR_PLAY"
    base.write(out/"case-evidence.json",results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=base.STORE/"v34-05a-4")
    main(parser.parse_args().out)
