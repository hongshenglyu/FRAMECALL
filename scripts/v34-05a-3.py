"""Prepare score-free review packets from the frozen 05A-2 artifacts."""
import csv
import importlib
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


if __name__=="__main__":
    prepare()
