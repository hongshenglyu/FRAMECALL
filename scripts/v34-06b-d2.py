"""Run 05A D2 per physical file, with one shared match evaluation timeline."""
import argparse
import importlib
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import av

d2 = importlib.import_module("v34-05a-d2")
base = d2.base


def seam(source, pts, count):
    with av.open(str(source)) as video:
        stream = video.streams.video[0]
        video.seek(pts, stream=stream, backward=True)
        selected = []
        for f in video.decode(stream):
            if f.pts is not None and f.pts >= pts:
                selected.append((f.pts, f.to_ndarray(format="gray")))
                if len(selected) == count:
                    break
    assert len(selected)==count and selected[0][0]==pts
    return selected


def run(match_id, root, index, out, check_only, resume):
    import numpy as np
    manifest = base.read(base.ROOT/"docs/data/full-match-annotation.json")["matches"]
    match = next(m for m in manifest if m["matchId"]==match_id)
    plans = []
    for part in match["parts"]:
        source, _ = d2.match.script("real-yolo-smoke").manifest_source(SimpleNamespace(
            event_root=root, part_id=part["partId"]))
        ctx = part, source, index/(part["partId"]+".json")
        plans.append((ctx,d2.source_plan(ctx)))
    seams = []
    for (a,(prev,pp)), (b,(nxt,np_)) in zip(plans,plans[1:]):
        left = seam(a[1],pp.pts[-1],1)[0][1]
        right = seam(b[1],np_.pts[0],1)[0][1]
        row = dict(left=prev["partId"],right=nxt["partId"],lastPts=pp.pts[-1],
                   firstPts=np_.pts[0],continuity=[a[0]["continuityId"],b[0]["continuityId"]])
        if row["continuity"][0]==row["continuity"][1]:
            tail, head = seam(a[1],prev["endPts"],5), seam(b[1],np_.pts[0],5)
            assert all(np.array_equal(x[1],y[1]) for x,y in zip(tail,head,strict=True))
            assert not np.array_equal(left,right)
            row.update(trimPts=prev["endPts"],identicalReplacedFrames=len(tail))
        seams.append(row)
    out.mkdir(parents=True,exist_ok=resume or check_only)
    proof = dict(parts=[p[1][0] for p in plans],seams=seams)
    proof_path=out/"source-check.json"
    if proof_path.exists():
        assert base.read(proof_path)==proof
    else:
        base.write(proof_path,proof)
    print(proof,flush=True)
    if check_only:
        return
    offset=Fraction(0)
    segments, summaries = [], []
    for (ctx,(meta,plan)) in plans:
        part_id = meta["partId"]
        local = out/part_id
        directory = local/part_id
        if not (directory/"detection-run.json").exists():
            d2.detect(local,local.exists(),ctx,(meta,plan))
        d2.configure_runtime(local)
        if not (directory/"tracking-run.json").exists():
            d2.track(local,ctx,(meta,plan),offset)
        segments.extend(base.read(directory/"segments.json"))
        offset += (meta["endPts"]-plan.pts[0])*Fraction(meta["timeBase"])*1000
        if not (local/"complete.json").exists():
            d2.score(local,ctx[0])
        summaries.append(base.read(local/"score/summary.json"))
    methods = {method:{key:sum(x["methods"][method][key] for x in summaries)
                      for key in ("entries","episodes","watch","seconds")}
               for method in summaries[0]["methods"]}
    base.write(out/"segments.json",segments)
    base.write(out/"complete.json",dict(status="COMPLETED",matchId=match_id,frames=sum(p[1][0]["frames"] for p in plans),
                                       durationSeconds=float(offset/1000),methods=methods))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--match-id",required=True)
    p.add_argument("--event-root",required=True,type=Path)
    p.add_argument("--index",type=Path,default=base.STORE.parent/"annotations/full-match/frame-index")
    p.add_argument("--out",required=True,type=Path)
    p.add_argument("--check-only",action="store_true")
    p.add_argument("--resume",action="store_true")
    a=p.parse_args()
    run(a.match_id,a.event_root,a.index,a.out,a.check_only,a.resume)
