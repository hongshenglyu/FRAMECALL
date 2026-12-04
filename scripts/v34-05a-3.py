"""Prepare score-free review packets from the frozen 05A-2 artifacts."""
import csv
import argparse
import base64
import importlib
import json
from fractions import Fraction
from statistics import mean

s = importlib.import_module("v34-01d-score")
base, root = s.base, s.base.STORE
out = root / "v34-05a-3"


def prepare():
    index = {r["name"]: r for r in base.read(root/"v34-03b/index.json")}
    follow = root/"v34-03b-2a/owner-roi-followup"
    known = {r["clip"]: r for r in base.read(follow/"summary.json")}
    verified = root/"v34-05a-2/verified/development"
    parts = {}
    for m in index.values():
        parts[m["partId"]] = {k:m[k] for k in ("matchId","partId","timeBase","width","height")}
    ranges = [{"id":name,"partId": index[name]["partId"],"window":r["pts"]} for name,r in known.items()]
    with (root/"mde-01a/mde01a-32events-index.csv").open(encoding="utf-8-sig") as f:
        history=[]
        for i,row in enumerate(csv.DictReader(f),1):
            if row["visibility"]!="VISIBLE_CONTACT":
                continue
            a,b,c=(int(row[k]) for k in ("startPts","endPts","firstContactPts"))
            scope=known.get(row["caseId"].rsplit("-",1)[0],{}).get("pts")
            history.append(dict(id=f"H{i:02}",partId=row["partId"],window=[int(row["fromPts"]),int(row["throughPts"])],
                                startPts=a,contactPts=c,endPts=b,scope=bool(scope and scope[0]<=a<=c<=b<scope[1])))
    extra=[]
    for k,(clip,a,b) in enumerate([("152F-design",67353869,67425869),("74AA-check",73624912,73759912)],1):
        extra.append(dict(id=f"X{k:02}",partId=index[clip]["partId"],window=[a-135000,b+180000]))
    selected=[]
    workload={k:[] for k in ("A","P1","selected")}
    for span in ranges:
        name,part=span["id"],span["partId"]
        lo,hi=span["window"]
        tb=Fraction(parts[part]["timeBase"])
        cached=base.read(follow/f"{name}.json")["entries"]
        for row in cached:
            if row["kind"]!="CONTEXT_ONLY":
                item = (name, row["id"],row["startPts"],row["endPts"],lo,hi,tb)
                workload["A"].append(item)
                if row["kind"]!="OTHER_PLAY":
                    workload["P1"].append(item)
        processes=base.read(verified/f"{name}-processes.json")
        for p in processes:
            x,y=p["window"]
            key=f"S{len(selected)+1:02}"
            selected.append(dict(id=key,partId=part,window=[x,y],
                                 trigger={k:p["seed"][k] for k in ("pts","points")}))
            workload["selected"].append((name,key,x,y,lo,hi,tb))
    assert [len(workload[k]) for k in workload]==[723,297,37] and len(history)==20
    out.mkdir()
    base.write(out/"blind.json",dict(parts=parts,ranges=ranges,history=history,extra=extra))
    base.write(out/"selected.json",selected)
    for (name,part) in [(r["id"],r["partId"]) for r in ranges]:
        items=[p for p in selected if p["partId"]==part]
        procs=base.read(verified/f"{name}-processes.json")
        base.write(out/f"{name}-mapping.json",[dict(id=item["id"],process=p["id"],candidateIds=p["candidateIds"],
                   triggerEpisode=p["seed"]["uid"],pair=p["seed"]["pair"],triggerPts=p["seed"]["pts"])
                   for item,p in zip(items,procs,strict=True)])
    stats={}
    for method,rows in workload.items():
        windows={}
        lengths=[]
        for name,_,x,y,a,b,tb in rows:
            windows.setdefault(name,[]).append((max(x,a),min(y,b)))
            lengths.append(float((y-x)*tb))
        watch=sum(s.interval_union(v)*Fraction(index[k]["timeBase"]) for k,v in windows.items())
        stats[method]=dict(entries=len(rows),watchSeconds=float(watch),meanW0=mean(lengths),maxW0=max(lengths))
    base.write(out/"workload.json",stats)
    base.write(out/"comparison-inputs.json",{k:[list(r[:-1])+[str(r[-1])] for r in rows] for k,rows in workload.items()})


def trigger_stills():
    import cv2

    selected = base.read(out/"selected.json")
    clips = {c["purpose"]: c for c in base.read(s.OUT/"clips.json")}
    for span in base.read(out/"blind.json")["ranges"]:
        clip, part = span["id"], span["partId"]
        records = [r for r in selected if r["partId"] == part]
        mapping = {r["id"]: r for r in base.read(out/f"{clip}-mapping.json")}
        wanted = {r["trigger"]["pts"] for r in records}
        refs = {r["sourcePts"]: r for r in clips[clip]["frames"] if r["sourcePts"] in wanted}
        tracks = {r["sourcePts"]: r for r in s.pipeline.rows(s.OUT/"D2/association"/clip/"tracks.jsonl")
                  if r["sourcePts"] in wanted}
        for item in records:
            trigger = item["trigger"]
            pts = trigger["pts"]
            ref, tracked = refs[pts], tracks[pts]
            assert tracked["frameIndex"] == ref["frameIndex"] and mapping[item["id"]]["triggerPts"] == pts
            people = {t["trackKey"]: t for t in tracked["tracks"]}
            boxes = [[people[k][a] for a in ("x1","y1","x2","y2")] for k in mapping[item["id"]]["pair"]]
            _, raw = next(base.decode([ref]))
            height, width = raw.shape[:2]
            x0 = max(0, int(min(b[0] for b in boxes))-50)
            y0 = max(0, int(min(b[1] for b in boxes))-24)
            x1 = min(width, int(max(b[2] for b in boxes))+51)
            y1 = min(height, int(max(b[3] for b in boxes))+34)
            scale = min(620/(x1-x0), 420/(y1-y0))
            zoom = cv2.resize(raw[y0:y1, x0:x1], None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            for i, (box, point) in enumerate(zip(boxes, trigger["points"], strict=True)):
                bx, by, bz, bv = [round(scale*v) for v in (box[0]-x0,box[1]-y0,box[2]-x0,box[3]-y0)]
                foot = (round(scale*(point[0]*width-x0)), round(scale*(point[1]*height-y0)))
                assert abs(foot[0]-(bx+bz)/2)<=2 and abs(foot[1]-bv)<=2
                color = [(199,246,76),(114,203,255)][i]
                label = (18 if i==0 else zoom.shape[1]-42, zoom.shape[0]-12)
                cv2.rectangle(zoom,(bx,by),(bz,bv),color,2)
                cv2.arrowedLine(zoom,(label[0]+12,label[1]-27),foot,color,3,cv2.LINE_AA,tipLength=.15)
                cv2.putText(zoom,"AB"[i],label,cv2.FONT_HERSHEY_SIMPLEX,1.1,(15,20,15),6,cv2.LINE_AA)
                cv2.putText(zoom,"AB"[i],label,cv2.FONT_HERSHEY_SIMPLEX,1.1,color,2,cv2.LINE_AA)
            ok, jpg = cv2.imencode(".jpg", zoom)
            assert ok
            trigger["image"] = "data:image/jpeg;base64," + base64.b64encode(jpg).decode()
    assert len(selected) == 37 and all(r["trigger"].get("image") for r in selected)
    temp = out/"selected-with-stills.tmp"
    with temp.open("x", encoding="utf8") as f:
        json.dump(selected, f, ensure_ascii=False)
    temp.replace(out/"selected.json")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stills-only", action="store_true")
    if not parser.parse_args().stills_only:
        prepare()
    trigger_stills()
