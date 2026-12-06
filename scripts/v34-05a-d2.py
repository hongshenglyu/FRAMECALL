"""Run the pinned 01D D2 profile on the indexed 74AA development source."""
import argparse
from collections import defaultdict
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import time
from fractions import Fraction
from statistics import mean, median

s = importlib.import_module("v34-01d-score")
base, match = s.base, s.contact
PART = base.DEV["74AA"] + "-P001"
OUT = base.STORE / "v34-05a-full-74AA"
INDEX = base.STORE.parent / "annotations/full-match/frame-index" / f"{PART}.json"


def configure_runtime(out):
    settings=out.resolve()/"settings"
    settings.mkdir(exist_ok=True)
    os.environ["YOLO_CONFIG_DIR"]=str(settings)
    os.environ.setdefault("YOLO_AUTOINSTALL","false")
    os.environ.setdefault("YOLO_OFFLINE","true")


def manifest():
    return next(p for m in base.read(base.ROOT/"docs/data/full-match-annotation.json")["matches"]
                for p in m["parts"] if p["partId"] == PART)


class FramePlan:
    def __init__(self, pts, first, time_base, width, height, start=0, part_id=PART):
        self.pts, self.first, self.start = pts, first, start
        self.fixed = dict(partId=part_id, sourceTimeBase=time_base, width=width, height=height)

    def __getitem__(self, i):
        i += self.start
        return dict(self.fixed, frameIndex=self.first+i, sourcePts=self.pts[i])

    def __iter__(self):
        for i in range(len(self.pts)-self.start):
            yield self[i]


def source_plan(context=None):
    import av
    part, source, index = context or (manifest(), base.source_path(PART), INDEX)
    part_id = part["partId"]
    stamp = source.stat()
    idx = base.read(index)
    mtime, size, start, end, trim = json.loads(idx["stamp"])
    assert abs(stamp.st_mtime_ns/1e6-mtime) <= 1 and stamp.st_size == size == part["sizeBytes"]
    assert (start,end,trim) == (part["startSeconds"],part["endSeconds"],part.get("trimEndPts"))
    frames = idx["frames"]
    pts, tb = frames["pts"], Fraction(frames["timeBase"])
    with av.open(str(source)) as video:
        stream = video.streams.video[0]
        assert stream.time_base == tb and frames["partId"] == part_id
        width,height = stream.width,stream.height
        duration = float(stream.duration*tb)
        end_pts = trim if trim is not None else (int(Fraction(str(end))/tb) if end is not None else frames["sourceEndPts"])
        if context:
            stream.thread_count = 2
            first = next(i for i, frame in enumerate(video.decode(stream)) if frame.pts == pts[0])
        else:
            first = next(s.pipeline.rows(s.pipeline.history("74AA")/"detections.jsonl"))["frameIndex"]
    assert start <= pts[0]*tb < pts[-1]*tb and pts[-1]<end_pts
    assert all(a<b for a,b in zip(pts,pts[1:]))
    plan=FramePlan(pts,first,str(tb),width,height,part_id=part_id)
    meta=dict(partId=part_id,matchId=part_id.rsplit("-",1)[0],width=width,height=height,timeBase=str(tb),frames=len(pts),
              startPts=int(start/tb),endPts=end_pts,first=plan[0],last=plan[len(pts)-1],rawVideoSeconds=duration,
              sourceSize=size,sourceMtimeNs=stamp.st_mtime_ns,indexSha256=hashlib.sha256(index.read_bytes()).hexdigest())
    return meta,plan


def verify_prefix(path,plan):
    count=0
    if path.exists():
        for row in s.pipeline.rows(path):
            if count>=len(plan.pts) or any(row[k]!=v for k,v in plan[count].items()):
                raise ValueError(f"Detection cache differs at row {count}")
            count+=1
    return count


def detect(out, resume, context=None, planned=None):
    meta,plan=planned or source_plan(context)
    tb=Fraction(meta["timeBase"])
    name,size,half=base.PLAN["models"]["D2"]
    prior=base.read(s.OUT/"D2/run.json")
    profile=dict(base.PLAN["predict"],imgsz=size,half=half)
    assert (name,size,half,base.PLAN["weightsSha256"][name])==(
        prior["model"],prior["imgsz"],prior["half"],prior["sha256"])
    weights=base.OUT/"weights"/f"{name}.pt"
    with weights.open("rb") as f:
        digest=hashlib.file_digest(f,"sha256").hexdigest()
    if digest!=prior["sha256"]:
        raise ValueError("D2 weights hash differs from the 01D run")
    out.mkdir(parents=True,exist_ok=resume)
    directory=out/meta["partId"]
    directory.mkdir(exist_ok=resume)
    stamp=dict(source=meta,model=name,weightsSha256=digest,predict=profile)
    config=out/"run-config.json"
    if resume:
        assert base.read(config)==stamp and not (directory/"detection-run.json").exists()
    else:
        base.write(config,stamp)
    path=directory/"detections.jsonl"
    prefix=verify_prefix(path,plan)
    attempt=len(list(directory.glob("attempt-*.json")))+1
    configure_runtime(out)
    import av
    import psutil
    import torch
    import ultralytics
    torch.set_num_threads(2)
    env=dict(torch=torch.__version__,cuda=torch.version.cuda,av=av.__version__,ultralytics=ultralytics.__version__)
    assert torch.cuda.is_available() and all(prior["environment"][k]==v for k,v in env.items())
    proc=psutil.Process()
    device=torch.cuda.get_device_name()
    started=time.perf_counter()
    frames=prefix
    elapsed_gpu=total_boxes=0
    shapes=set()
    report=dict(status="FAILED",prefix=prefix,environment=env,gpu=device)
    def observe(_module, inputs):
        tensor=inputs[0]
        assert tensor.dtype==torch.float16 and tensor.is_cuda
        shapes.add(tuple(tensor.shape))
    try:
        torch.cuda.reset_peak_memory_stats()
        model=ultralytics.YOLO(str(weights)).to("cuda:0")
        model.model.register_forward_pre_hook(observe)
        start,stop=plan.pts[0],plan.pts[-1]
        plan.start=prefix
        next_poll=0
        mode="a" if resume else "x"
        with path.open(mode,encoding="utf8") as f,(out/"resources.jsonl").open("a",encoding="utf8") as resource:
            remaining=base.decode(plan,contiguous=True,source=context[1] if context else None) if prefix<len(plan.pts) else ()
            for row,image in remaining:
                torch.cuda.synchronize()
                tick=time.perf_counter()
                result=model.predict(image,**profile)[0]
                torch.cuda.synchronize()
                elapsed_gpu+=time.perf_counter()-tick
                assert result.boxes.data.is_cuda
                boxes=[dict(zip(s.pipeline.BOX_FIELDS,b)) for b in result.boxes.data.cpu().tolist()]
                print(json.dumps(dict(row,matchId=meta["matchId"],clipFrameIndex=frames,
                                      timeMs=float(row["sourcePts"]*1000*tb),detections=boxes)),file=f)
                frames+=1
                total_boxes+=len(boxes)
                now=time.perf_counter()
                if now>=next_poll:
                    f.flush()
                    cmd=["nvidia-smi","-i","0","--query-gpu=memory.used,temperature.gpu,utilization.gpu",
                         "--format=csv,noheader,nounits"]
                    try:
                        gpu=[float(v.strip()) for v in subprocess.check_output(cmd,text=True,timeout=5).strip().split(",")]
                    except (subprocess.SubprocessError,ValueError) as exc:
                        gpu=None
                        report["telemetryError"]=str(exc)
                    print(json.dumps(dict(attempt=attempt,frames=frames,sourcePts=row["sourcePts"],
                                          elapsed=now-started,gpu=gpu,rss=proc.memory_info().rss,
                                          available=psutil.virtual_memory().available)),file=resource,flush=True)
                    print(f"D2 {frames}/{len(plan.pts)} PTS={row['sourcePts']} elapsed={now-started:.1f}s",flush=True)
                    next_poll=now+15
        plan.start=0
        assert len(plan.pts)==frames==verify_prefix(path,plan)
        if frames>prefix:
            assert shapes and all(n==1 and channels==3 and max(h,w)==size and h%32==w%32==0
                                  for n,channels,h,w in shapes)
        report["status"]="COMPLETED"
    except BaseException as exc:
        report["error"]=f"{type(exc).__name__}: {exc}"
        raise
    finally:
        report.update(frames=frames,boxes=total_boxes,inferenceSeconds=elapsed_gpu,elapsedSeconds=time.perf_counter()-started,
                      shapes=sorted(shapes),allocatedMiB=torch.cuda.max_memory_allocated()/2**20,
                      reservedMiB=torch.cuda.max_memory_reserved()/2**20)
        base.write(directory/f"attempt-{attempt:02}.json",report)
    reports=[base.read(p) for p in sorted(directory.glob("attempt-*.json"))]
    base.write(directory/"detection-run.json",dict(stamp,status="COMPLETED",frames=frames,
        firstTimeMs=float(1000*start*tb),lastTimeMs=float(1000*stop*tb),
        attempts=reports,inferenceSeconds=sum(r["inferenceSeconds"] for r in reports)))


def track(out, context=None, planned=None, offset=0):
    import psutil
    import yaml
    meta,plan=planned or source_plan(context)
    part_id=meta["partId"]
    directory=out/part_id
    detected=base.read(directory/"detection-run.json")
    assert (detected["source"],detected["status"],detected["frames"])==(meta,"COMPLETED",len(plan.pts))
    cfg=yaml.safe_load((s.SETTINGS/"bytetrack-p2.yaml").read_text(encoding="utf8"))
    old=base.read(s.OUT/"D2/association/74AA-design/summary.json")["tracker"]
    from ultralytics.trackers.byte_tracker import BYTETracker
    import inspect
    assert hashlib.sha256(Path(inspect.getfile(BYTETracker)).read_bytes()).hexdigest()==old["implementationSha256"]
    assert cfg==base.read(base.STORE/"full-74AA/run-config.json")["tracker"]
    count=observations=0
    segments=[]
    tb=Fraction(meta["timeBase"])
    part=context[0] if context else manifest()
    proc=psutil.Process()
    resources=[]
    staged=directory/"tracks.partial.jsonl"
    final=directory/"tracks.jsonl"
    assert not final.exists()
    with staged.open("x",encoding="utf8") as stream:
        def emit(frame):
            nonlocal count,observations
            assert all(frame[k]==v for k,v in plan[count].items())
            n,pts=frame["segmentId"],frame["sourcePts"]
            if not segments or n!=segments[-1]["sourceSegmentId"]:
                if segments:
                    prior=segments[-1]
                    prior["sourceEndPts"]=prior["lastPts"]+1
                segments.append(dict(partId=part_id,segmentId=f"{part_id}:S{n}" if n else part_id,sourceSegmentId=n,
                    timeBase=str(tb),continuityId=f"{part_id}:gap-{n}" if n else part["continuityId"],
                    sourceStartPts=pts,matchStartMs=float(offset+(pts-plan.pts[0])*tb*1000)))
            segments[-1]["lastPts"]=pts
            print(json.dumps(frame),file=stream)
            count+=1
            observations+=len(frame["tracks"])
            if count%5000==0:
                resources.append(dict(frames=count,rss=proc.memory_info().rss,available=psutil.virtual_memory().available))
                print(f"TRACK {count}/{len(plan.pts)}",flush=True)
        stats=match.associate_file(directory/"detections.jsonl",detected,cfg,emit)
    assert count==len(plan.pts) and stats["implementationSha256"]==old["implementationSha256"]
    segments[-1]["sourceEndPts"]=meta["endPts"]
    staged.rename(final)
    base.write(directory/"segments.json",segments)
    base.write(directory/"tracking-run.json",dict(stats,status="COMPLETED",frames=count,observations=observations,
                                                   config=cfg,resources=resources))


def score(out, part=None):
    part=part or manifest()
    directory=out/part["partId"]
    detected=base.read(directory/"detection-run.json")
    track_run=base.read(directory/"tracking-run.json")
    assert detected["status"]==track_run["status"]=="COMPLETED" and detected["frames"]==track_run["frames"]
    segments=base.read(directory/"segments.json")
    by_id={seg["segmentId"]:seg for seg in segments}
    cfg=match.four_methods(base.read(s.SETTINGS/"contact-candidates.json"))
    windows=base.read(s.SETTINGS/"contact-clips.json")
    historical=base.read(base.STORE/"full-74AA/run-config.json")
    assert cfg==historical["contact"] and windows==historical["reviewWindows"]
    scored=out/"score"
    scored.mkdir()
    totals={}
    for name,features in cfg["methods"].items():
        folder=scored/name
        folder.mkdir()
        start=time.perf_counter()
        print(f"SCORE {name}",flush=True)
        match.score_part(directory,segments,folder,cfg,windows,part["relativePath"],methods=(name,))
        elapsed=time.perf_counter()-start
        lengths=[]
        intervals=defaultdict(list)
        episodes=0
        for row in s.pipeline.rows(folder/f"{name}.jsonl"):
            seg=by_id[row["window"]["start"]["segmentId"]]
            tb=Fraction(seg["timeBase"])
            lo,hi=(row["window"][k]["sourcePts"] for k in ("start","end"))
            assert lo<=row["prediction"]["peak"]["sourcePts"]<hi
            intervals[seg["segmentId"]].append((lo,hi))
            lengths.append(float((hi-lo)*tb))
            episodes+=len(row["candidate"]["pairEpisodes"])
        counts=base.read(folder/"scoring.json")["statistics"]
        assert counts["frames"]==detected["frames"] and counts["trackObservations"]==track_run["observations"]
        watch=sum(float(s.interval_union(span)*Fraction(by_id[seg]["timeBase"])) for seg,span in intervals.items())
        media=sum(float((seg["sourceEndPts"]-seg["sourceStartPts"])*Fraction(seg["timeBase"])) for seg in segments)
        weight=cfg["scoring"]["weights"]
        weight_sum=sum(weight[k] for k,v in features.items() if v)
        totals[name]=dict(status="COMPLETED",entries=len(lengths),episodes=episodes,
                          lengthSeconds={f.__name__:f(lengths) for f in (min,mean,median,max)} if lengths else None,
                          watch=watch,ratio=watch/media,
                          seconds=elapsed,statistics=counts,features=features,
                          enabledWeights={k:weight[k]/weight_sum for k,v in features.items() if v})
        base.write(folder/"summary.json",totals[name])
    base.write(scored/"summary.json",dict(methods=totals,contact=cfg,windows=windows,matchId=detected["source"]["matchId"]))
    base.write(out/"complete.json",dict(status="COMPLETED",matchId=detected["source"]["matchId"],frames=detected["frames"]))


def roi_payload(out):
    from bisect import bisect_left
    directory=out/PART
    complete=base.read(out/"complete.json")
    meta,plan=source_plan()
    assert complete["matchId"]==meta["matchId"] and complete["frames"]==len(plan.pts)
    roi_file=base.STORE/"v34-03b-2a/74AA-check-owner-roi.json"
    owner=base.read(roi_file)
    audit=base.read(base.STORE/"v34-03b-2a/74AA-check-owner-roi-receipt.json")
    assert hashlib.sha256(roi_file.read_bytes()).hexdigest()==audit["sourceSha256"]
    assert all(owner[k]==meta[k] for k in ("matchId","partId","width","height"))
    region=owner["region"]
    lo,hi=region["startPts"],region["endPts"]
    assert owner["sourceTimeBase"]==meta["timeBase"] and region["confirmed"]
    assert plan[region["nearReference"][1]-plan.first]["sourcePts"]==region["nearReference"][0]
    left,right=(plan.first+bisect_left(plan.pts,p) for p in (lo,hi))
    obs={}
    w,h=meta["width"],meta["height"]
    for row in s.pipeline.rows(directory/"tracks.jsonl"):
        i=row["frameIndex"]
        if i>=right:
            break
        if left<=i:
            assert row["sourcePts"]==plan[i-plan.first]["sourcePts"]
            obs[i]={t["trackKey"]:[(t["x1"]+t["x2"])/(2*w),t["y2"]/h,(t["y2"]-t["y1"])/h] for t in row["tracks"]}
    assert len(obs)==right-left
    candidates=out/"score/combined/combined.jsonl"
    with (out/"roi-query.jsonl").open("x",encoding="utf8") as f:
        for row in s.pipeline.rows(candidates):
            candidate=row["candidate"]
            episodes=[]
            outside=False
            for ep in candidate["pairEpisodes"]:
                samples=[]
                for span in ep["evidenceIntervals"]:
                    a,b=(span[k] for k in ("startFrameIndex","endFrameIndex"))
                    outside|=a<left or b>=right
                    for i in range(max(a,left),min(b+1,right)):
                        samples.append([plan.pts[i-plan.first],i,[obs[i][k] for k in ep["pairTrackKeys"]]])
                episodes.append(dict(samples=samples))
            print(json.dumps(dict(id=candidate["eventId"],episodes=episodes,outsideScope=outside,
                startPts=row["window"]["start"]["sourcePts"],endPts=row["window"]["end"]["sourcePts"],
                peakPts=candidate["peakSourcePts"])),file=f)
    base.write(out/"roi-config.json",dict(meta=meta,region=region,roiSha256=audit["sourceSha256"]))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=OUT)
    parser.add_argument("--resume",action="store_true")
    parser.add_argument("--stage",choices=("detect","track","score","roi"),default="detect")
    args=parser.parse_args()
    if args.stage=="detect":
        detect(args.out,args.resume)
    else:
        configure_runtime(args.out)
        if args.stage=="track":
            track(args.out)
        elif args.stage=="score":
            score(args.out)
        else:
            roi_payload(args.out)
