"""02A read-only replay of the original BYTETracker, recording its real assignment calls."""
from collections import Counter
import importlib
import os
from unittest.mock import patch

s = importlib.import_module("v34-01d-score")
p, base, q = s.pipeline, s.base, s.q
ROOT = p.OUT
OUT = base.STORE / "v34-02a"
CASES = {"74AA-design-01", "0587-design-01", "152F-check-03"}


def snapshot(track):
    return dict(id=track.track_id, idx=int(track.idx), state=int(track.state),
                active=bool(track.is_activated), box=track.xyxy.tolist(),
                score=float(track.score), last=track.end_frame)


def replay():
    os.environ["YOLO_CONFIG_DIR"] = str(base.OUT / "settings")
    os.environ["YOLO_AUTOINSTALL"] = "false"
    from ultralytics.trackers.byte_tracker import BYTETracker, matching

    OUT.mkdir(exist_ok=True)
    clips = base.read(ROOT / "clips.json")
    refs, _, _ = q.references(q.OUT / "owner-reference.json")
    refs = {(r["caseId"], r["sourcePts"]):r for r in refs}
    update0, iou0, assign0 = BYTETracker.update, matching.iou_distance, matching.linear_assignment
    verified = []
    for group in ("D2", "D3"):
        association = ROOT / group / "association"
        config = base.read(association / "complete.json")["trackerConfig"]
        for clip in clips:
            folder = association / clip["purpose"]
            summary = base.read(folder / "summary.json")
            targets = [r for r in summary["samples"] if r["caseId"] in CASES or
                       r["detection"].keys() - r["tracks"].keys()]
            if not targets:
                continue
            frames = clip["frames"]
            wanted = {r["frameIndex"]+offset for r in targets for offset in range(-2,3)}
            source = (ROOT/"D3-pilot"/"detections.jsonl" if group=="D3" and clip==clips[0]
                      else p.detection_path(group))
            boxes = q.records(source, {q.key(r) for r in frames})
            original = p.rows(folder / "tracks.jsonl")
            tracing = {}
            current = None
            emitted = 0

            def update(tracker, results, *args, **kwargs):
                nonlocal current
                frame = frames[tracker.frame_id]["frameIndex"]
                if frame in wanted:
                    current = tracing[frame] = dict(stages=[], raw=results.data.tolist(),
                        before={key: [snapshot(t) for t in getattr(tracker,key+"_stracks")]
                                for key in ("tracked","lost")})
                value = update0(tracker, results, *args, **kwargs)
                if current is not None:
                    current["after"] = {key: [snapshot(t) for t in getattr(tracker,key+"_stracks")
                                             if key!="removed" or t.track_id in tracked_before()]
                                        for key in ("tracked","lost","removed")}
                current = None
                return value

            def tracked_before():
                return {t["id"] for tracks in current["before"].values() for t in tracks}

            def distances(tracks, detections):
                costs = iou0(tracks,detections)
                if current is not None and len(current["stages"]) < 3:
                    current["stages"].append(dict(track=[snapshot(t) for t in tracks],
                                       detection=[snapshot(t) for t in detections], rawCost=costs.tolist()))
                return costs

            def assign(costs, thresh, **kwargs):
                import numpy as np
                result = assign0(costs,thresh,**kwargs)
                if current is not None:
                    current["stages"][-1].update(cost=costs.tolist(), threshold=thresh,
                                 assigned=np.asarray(result[0]).tolist(),
                                 unmatchedTracks=np.asarray(result[1]).tolist(),
                                 unmatchedDetections=np.asarray(result[2]).tolist())
                return result

            def emit(frame):
                nonlocal emitted
                archived = next(original)
                assert frame == archived, (group,clip["purpose"],frame["frameIndex"])
                if frame["frameIndex"] in tracing:
                    tracing[frame["frameIndex"]]["output"] = frame["tracks"]
                emitted += 1

            with patch.object(BYTETracker,"update",update), patch.object(matching,"iou_distance",distances), \
                 patch.object(matching,"linear_assignment",assign):
                _,stats = s.contact.script("real-bytetrack").associate(
                         s.detection_rows(frames,boxes,clip), config, 1.0,
                         frame_rate=summary["tracker"]["frameRateForBufferScaling"],emit_frame=emit)
            assert next(original,None) is None and emitted==len(frames)
            assert stats["implementationSha256"]==summary["tracker"]["implementationSha256"]
            assert all(len(v["stages"])==3 for v in tracing.values())
            diagnoses = []
            for target in targets:
                trace = tracing[target["frameIndex"]]
                for label in sorted(target["detection"].keys()-target["tracks"].keys()):
                    index,iou = target["detection"][label]
                    det = trace["raw"][index]
                    high = [i for i,r in enumerate(trace["raw"]) if r[4]>=config["track_high_thresh"]]
                    low = [i for i,r in enumerate(trace["raw"]) if config["track_low_thresh"]<r[4]<config["track_high_thresh"]]
                    linked = [r for r in trace["output"] if r["detectionIndex"]==index]
                    ref = refs[(target["caseId"],target["sourcePts"])][label]
                    stages = []
                    hidden = []
                    for j,stage in enumerate(trace["stages"]):
                        pool = low if j==1 else high
                        selected = next((i for i,d in enumerate(stage["detection"]) if pool[d["idx"]]==index),None)
                        if selected is None:
                            continue
                        choices = sorted((stage["cost"][k][selected],k) for k in range(len(stage["track"])))
                        picked = next((k for k,i in stage["assigned"] if i==selected),None)
                        stages.append(dict(phase=j+1, threshold=stage["threshold"], eligible=sum(
                            value<=stage["threshold"] for value,_ in choices),
                            best=[(cost,stage["track"][k]["id"],stage["rawCost"][k][selected])
                                  for cost,k in choices[:3]],
                            selected=None if picked is None else stage["track"][picked]["id"]))
                    tracked = trace["after"]["tracked"]
                    if index in high:
                        hidden = [t for t in tracked if not t["active"] and t["idx"]==high.index(index) and
                                  t["last"]==target["frameIndex"]-frames[0]["frameIndex"]+1]
                    diagnoses.append(dict(caseId=target["caseId"], role=target["role"], label=label,
                           frame=target["frameIndex"], confidence=det[4], detIoU=iou, stages=stages,
                           linked=[(x["trackId"],q.iou(ref,[x[k] for k in s.FIELDS[:4]])) for x in linked],
                           unconfirmed=[t["id"] for t in hidden]))
            base.write(OUT/f"A-{group}-{clip['purpose']}.json",dict(frames=tracing,targets=targets,failures=diagnoses))
            verified.append(dict(group=group,clip=clip["purpose"],frames=emitted,failures=diagnoses))
            print(group,clip["purpose"],emitted, len(diagnoses),flush=True)
    assert Counter(x["group"] for x in verified for _ in x["failures"]) == {"D2":2,"D3":5}
    base.write(OUT/"A-verification.json",verified)


if __name__=="__main__":
    replay()
