"""Prepare local review payloads from the fixed D2 cache, without running models."""
import importlib
from fractions import Fraction
import cv2

s=importlib.import_module("v34-01d-score")
p,base=s.pipeline,s.base
engine=importlib.import_module("app.contact_candidates")
out=base.STORE/"v34-03b"
references={"74AA-check":750,"0587-design":620,"152F-design":790}

def prepare():
    out.mkdir(exist_ok=True)
    cfg=base.read(s.SETTINGS/"contact-candidates.json")
    index=[]
    for clip in base.read(p.OUT/"clips.json"):
        name=clip["purpose"]
        folder=p.OUT/"D2/association"/name
        entries=list(p.rows(folder/"combined.jsonl"))
        first=clip["frames"][0]
        part=first["partId"]
        tb=Fraction(first["sourceTimeBase"])
        source=base.source_path(part)
        stamp=source.stat()
        frame_map=base.read(base.ROOT/"storage/annotations/full-match/frame-index"/f"{part}.json")["frames"]
        assert frame_map["timeBase"]==str(tb)
        available=set(frame_map["pts"])
        frames=clip["frames"]
        expected={(f["frameIndex"],f["sourcePts"]) for f in frames}
        track_rows=list(p.rows(folder/"tracks.jsonl"))
        assert [(p.key(f)) for f in track_rows]==[p.key(f) for f in frames]
        assert all(f["sourcePts"] in available and f["partId"]==part and
                   (f["width"],f["height"])==(first["width"],first["height"]) for f in frames)
        supports={}
        for entry in entries:
            event=entry["candidate"]
            assert event["partId"]==part and event["sourceTimeBase"]==str(tb)
            assert (event["peakFrameIndex"],event["peakSourcePts"]) in expected
            entry["episodes"]=[]
            for ep in event["pairEpisodes"]:
                data=dict(samples=[],peak=None)
                entry["episodes"].append(data)
                for span in ep["evidenceIntervals"]:
                    for i in range(span["startFrameIndex"],span["endFrameIndex"]+1):
                        supports.setdefault((i,tuple(ep["pairTrackKeys"])),[]).append(data)
        stream=engine.FeatureStream(cfg)
        for f in track_rows:
            tracks={t["trackKey"]:t for t in f["tracks"]}
            for row in stream.process(f):
                targets=supports.get((f["frameIndex"],tuple(row["pairTrackKeys"])))
                if not targets: continue
                a,b=(tracks[k] for k in row["pairTrackKeys"])
                points=[[x/f["width"],y/f["height"],(t["y2"]-t["y1"])/f["height"]]
                        for t,(x,y) in zip((a,b),row["points"])]
                score,components=engine._score(row,cfg,cfg["methods"]["combined"])
                evidence=dict(row,score=score,components=components,boxIoU=engine._iou(a,b))
                for t in targets:
                    t["samples"].append([f["sourcePts"],f["frameIndex"],points])
                    prev=t["peak"]
                    if prev is None or (score,-row["normalizedDistance"])>(prev["score"],-prev["normalizedDistance"]):
                        t["peak"]=evidence
        for e in entries:
            for a,b in zip(e["candidate"]["pairEpisodes"],e["episodes"],strict=True):
                assert len(b["samples"])==a["supportFrames"] and b["peak"]
            assert max(x["peak"]["score"] for x in e["episodes"])==e["candidate"]["candidateScore"]
        meta=dict(name=name,matchId=clip["matchId"],partId=part,width=first["width"],height=first["height"],
                  timeBase=str(tb),startPts=int(clip["start"]/tb),endPts=int(clip["end"]/tb),
                  size=stamp.st_size,mtimeMs=stamp.st_mtime_ns/1e6,count=len(entries))
        if name in references:
            ref=next(f for f in frames if f["sourcePts"]*tb>=references[name])
            image=next(base.decode([ref]))[1]
            cv2.imencode(".jpg",image)[1].tofile(out/f"{name}.jpg")
            meta["reference"]={**ref,"status":"WAITING_OWNER"}
        base.write(out/f"{name}.json",dict(meta=meta,entries=entries,
                    frames=[[f["sourcePts"],f["frameIndex"]] for f in frames]))
        index.append(meta)
        print(name,len(entries),flush=True)
    assert sum(r["count"] for r in index)==1390
    base.write(out/"index.json",index)

if __name__=="__main__":
    prepare()
