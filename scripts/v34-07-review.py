"""Read-only V3.4-07 development diagnostics and deterministic review manifest."""
from collections import Counter, defaultdict
from fractions import Fraction
import argparse
import hashlib
import importlib
import json
import random
from statistics import median, mean
from types import SimpleNamespace

v=importlib.import_module("v34-07")
b,root=v.b,v.root
REVIEW=root/"v34-05a-3"
TAGS=("V1","V2")


def tracked(path, pts):
    found={}
    for f in v.j.s.pipeline.rows(path):
        if f["sourcePts"] in pts:
            found[f["sourcePts"]]=f["tracks"]
        if f["sourcePts"]>=max(pts):
            break
    return found


def reference_cases():
    ref=b.read(REVIEW/"referee-self-reported-48c159c9.json")
    owner=b.read(REVIEW/"owner-preliminary-complete.json")
    cases={x["id"]:dict(x,priorPair=None,ownerValue=owner["decisions"][x["id"]]["reviewValue"])
           for x in ref["decisions"].values()
           if x["id"].startswith("S") or x["id"] in ("H15","H24","X01","X02")}
    for case in cases.values():
        related=ref["events"].get(case.get("linkedEvent"))
        if related and related["partId"]==case["partId"]:
            case.update(startPts=related["startPts"],endPts=related["endPts"])
    p2=b.read(root/"v34-03b-2b/verified/pilot.json")["cases"]
    for path in REVIEW.glob("*-mapping.json"):
        clip=path.name.removesuffix("-mapping.json")
        rows=b.read(path)
        if clip=="152F-design":
            rows += [dict(id="H24",triggerPts=cases["H24"]["contactPts"],pair=[1649,1785])]
        for key in ("X01","X02"):
            anchor=next((x["edge"]["p"] for x in p2 if x["clip"]==clip and
                         cases[key]["window"][0]<=x["edge"]["p"]["last"]<cases[key]["window"][1]),None)
            if anchor:
                rows.append(dict(id=key,triggerPts=anchor["last"],pair=anchor["pair"]))
        wanted={x["triggerPts"] for x in rows}
        frames={}
        for f,refs in v.frames_with_scale(v.j.s.OUT/"D2/association"/clip/"tracks.jsonl"):
            if f["sourcePts"] in wanted:
                frames[f["sourcePts"]]=(f["tracks"],refs)
            if f["sourcePts"]>=max(wanted):
                break
        for row in rows:
            case=cases[row["id"]]
            pts=row["triggerPts"]
            tracks,refs=frames[pts]
            keys={str(k).split(":T")[-1] for k in row["pair"]}
            selected=[t for t in tracks if str(t["trackId"]) in keys and t.get("detectionBbox")]
            boxes=[t["detectionBbox"] for t in selected]
            scales=[refs[t["trackKey"]] for t in selected]
            case.update(anchor=pts,priorPair=boxes if len(boxes)==2 else None,
                        pilotScale=sorted(x[0] for x in scales) if len(scales)==2 and all(scales) else None)
    return cases


def current_truth(mid):
    path=root.parent/"annotations/full-match/INITIAL"/f"owner-{mid}.json"
    state=b.read(path)
    integrity=b.read(root/"v34-06b-1/initial-integrity"/f"owner-{mid}-mapping.json")
    assert hashlib.sha256(path.read_bytes()).hexdigest()==integrity["sha256"]
    groups={g["originalId"]:g for g in integrity["groups"]}
    result=[]
    pending=0
    for i,event in enumerate(state["events"],1):
        if event["visibility"]!="VISIBLE_CONTACT":
            continue
        pair=groups.get(event["id"])
        if pair and pair["status"] in {"SAME_CONTEST_NOTE_REVISION","EXACT_DUPLICATE"}:
            if i!=max(r["row"] for r in pair["records"]):
                continue
        if pair and pair["status"]=="PENDING_HUMAN":
            pending+=1
        result.append(dict(event,row=i,pending=bool(pair and pair["status"]=="PENDING_HUMAN")))
    return result,dict(raw=sum(e["visibility"]=="VISIBLE_CONTACT" for e in state["events"]),
                       historical=len({e["id"] for e in state["events"] if e["visibility"]=="VISIBLE_CONTACT"}),
                       current=len(result),pending=pending,revision=state["revision"])


def read_match(out, short, path, mid, cases, samples, losses):
    target=out/short
    summaries=[b.read(p) for p in sorted(target.glob("*-summary.json"))]
    assert sum(x["frames"] for x in summaries)==b.read(root/path/"complete.json")["frames"]
    segments={x["part"]:x["segment"] for x in summaries}
    ticks={p:float(Fraction(s["timeBase"])) for p,s in segments.items()}
    regions={x["roi"]["partId"]:x["roi"]["region"] for x in b.read(v.q.out/"roi-reference/frozen-roi.json")["confirmed"]}
    configs=b.read(out/"frozen.json")["configs"]
    events,integrity=current_truth(mid)

    def position(part, pts):
        s=segments[part]
        return s["matchStartMs"]/1000+(pts-s["sourceStartPts"])*ticks[part]

    def timing(origin,start,end,queue):
        p=origin["partId"]
        anchor=position(p,origin["sourcePts"])
        cid=segments[p]["continuityId"]
        close=[(part,pts,w,payload) for part,pts,w,payload in queue
               if segments[part]["continuityId"]==cid and abs(position(part,pts)-anchor)<=2]
        a,z=position(start["partId"],start["sourcePts"]),position(end["partId"],end["sourcePts"])
        full=[r for r in close if position(r[0],r[2][0])<=a and position(r[0],r[2][1])>=z]
        return close,full

    totals={k:[] for k in ("A",*TAGS)}
    for s in summaries:
        part=s["part"]
        peaks=b.read(target/f"{part}-peaks.json")
        source=root/path
        score=source/"score" if (source/"score").exists() else source/part/"score"
        original=dict(v.j.source_rows(score/"combined/combined.jsonl"))
        totals["A"].extend((part,p["pts"],original[i]["window"],dict(p,id=i)) for i,p in peaks.items())
        matches=[c for c in cases.values() if c["partId"]==part]
        anchors={c["anchor"] for c in matches if c["priorPair"]}
        track_path=score.parent/part/"tracks.jsonl"
        frame_tracks=tracked(track_path,anchors) if anchors else {}
        for case in matches:
            if not case["priorPair"]:
                continue
            found=[]
            for box in case["priorPair"]:
                options=[t["trackKey"] for t in frame_tracks.get(case["anchor"],[]) if t["detectionBbox"]==box]
                if len(options)==1:
                    found+=options
            case["fullPair"]=sorted(found) if len(set(found))==2 else None
        for tag in TAGS:
            data=b.read(target/f"{part}-{tag}.json")
            proc=data["processes"]
            for c in matches:
                lo,hi=(c["window"] if c["id"].startswith("X") else
                       (c.get("startPts",c["window"][0]),c.get("endPts",c["window"][1])))
                overlap=[p for p in proc if p["window"][0]<hi and lo<p["window"][1]]
                full=[p for p in overlap if p["window"][0]<=lo and hi<=p["window"][1]]
                paired=[p for p in overlap if any(sorted(h["pair"])==c.get("fullPair") and
                    h["region"]=="NEAR_PLAY" and h["score"]>=v.RULES["triggerScore"] and
                    lo<=h["pts"]<hi for h in p["accepted"])]
                exact=sum(any(sorted(h["pair"])==c.get("fullPair") and h["pts"]==c.get("anchor") and
                          h["region"]=="NEAR_PLAY" and h["score"]>=v.RULES["triggerScore"]
                          for h in p["accepted"]) for p in paired)
                c[tag]=dict(overlap=len(overlap),full=len(full),match=len(paired),matchFull=sum(p in full for p in paired),
                            exactAnchor=exact,ids=[p["id"] for p in paired])
            for p in proc:
                seed=p["seed"]
                r=regions.get(part)
                kind=v.j.region_at(r,seed["pts"],seed["points"])
                if kind in ("OTHER_PLAY","UNKNOWN"):
                    samples[tag,kind].append(dict(part=part,pts=seed["pts"],window=p["window"],id=p["id"],
                                                  points=seed["points"],provenance=kind))
                totals[tag].append((part,p["peak"]["pts"],p["window"],p["id"]))
    coverage=[]
    for e in events:
        o,a,z=e["firstContact"],e["start"],e["end"]
        row=dict(id=e["id"],row=e["row"],pending=e["pending"],part=o["partId"],pts=o["sourcePts"])
        near,full=timing(o,a,z,totals["A"])
        row["A"]=[bool(near),bool(full)]
        p=min(near,key=lambda r:abs(position(r[0],r[1])-position(o["partId"],o["sourcePts"])))[-1] if near else {}
        size=p.get("size")
        row["scaleGroup"]="UNKNOWN" if not size else ("SMALL" if size[0]<configs["V1"]["minSize"] else
            ("MID" if size[0]<configs["V2"]["minSize"] else "LARGE"))
        for tag in TAGS:
            n,f=timing(o,a,z,totals[tag])
            row[tag]=[bool(n),bool(f)]
            causes=[r for r in near if r[-1]["good"] and r[-1]["score"]>=v.RULES["triggerScore"] and
                    v.outcome(r[-1]["size"],configs[tag]) in ("small","ratio")]
            if not n and causes and a["partId"]==z["partId"]==o["partId"] and not e["pending"]:
                losses[tag].append(dict(part=o["partId"],pts=o["sourcePts"],window=[a["sourcePts"],z["sourcePts"]],
                                        sourceRow=e["row"],provenance=row["scaleGroup"]))
        coverage.append(row)
    total=dict(frames=sum(x["frames"] for x in summaries),seconds=sum(x["seconds"] for x in summaries),
               elapsed=sum(x["elapsed"] for x in summaries),integrity=integrity,coverage=coverage,
               baseline=sum(x["baseline"]["entries"] for x in summaries),
               originalWatch=sum(x["baseline"]["watch"] for x in summaries),variants={})
    for tag in TAGS:
        rows=[s["variants"][tag] for s in summaries]
        lengths=[f for x in rows for f in x["lengths"]]
        total["variants"][tag]=dict(entries=len(lengths),watch=sum(x["selected"]["watch"] for x in rows),
            playback=sum(x["playback"] for x in rows),used=sum(x["sourceEntries"] for x in rows),
            exactMedia=len({(part,*w) for part,_,w,_ in totals[tag]}),
            unknown=sum(x["unknown"]["entries"] for x in rows),
            unknownWatch=sum(x["unknown"]["watch"] for x in rows),fallback=sum(x["fallback"]["watch"] for x in rows),
            lengths=[f(lengths) for f in (mean,median,max)] if lengths else None,
            supportFrames=sum((Counter(x["supportFrames"]) for x in rows),Counter()))
    return total


def choose(samples,losses):
    rng=random.Random(v.SEED)
    chosen=[]
    pool=[(tag,s) for group in ("OTHER_PLAY","UNKNOWN") for tag in TAGS for s in samples[tag,group]]
    for group in ("OTHER_PLAY","UNKNOWN",None):
        rng.shuffle(pool)
        for tag,s in pool:
            if len(chosen)>=20 or group and sum(x["provenance"]==group for x in chosen)>=10:
                break
            if group and s["provenance"]!=group:
                continue
            if any(s["part"]==x["part"] and s["window"]==x["window"] for x in chosen):
                continue
            chosen.append(dict(s,tag=tag,group="SELECTED"))
    loss=[(tag,x) for tag in TAGS for x in losses[tag]]
    rng.shuffle(loss)
    for tag,s in loss:
        if sum(x["group"]=="SCALE_LOSS" for x in chosen)>=15:
            break
        if any(x["group"]=="SCALE_LOSS" and s["part"]==x["part"] and s["pts"]==x["pts"] for x in chosen):
            continue
        chosen.append(dict(s,tag=tag,group="SCALE_LOSS"))
    return [dict(r,reviewId=f"R{i:02}") for i,r in enumerate(chosen,1)]


def source(part):
    mid=part.rsplit("-",1)[0]
    assert mid in {match for _,match in v.q.runs.values()}
    mapping=b.read(b.ROOT/".codex-work/v30-11a-samples.json")
    event_root=next(x["eventRoot"] for x in mapping if x["partId"]==mid+"-P001")
    manifest=b.read(b.ROOT/"docs/data/full-match-annotation.json")["matches"]
    entry=next(p for m in manifest if m["matchId"]==mid for p in m["parts"] if p["partId"]==part)
    locate=importlib.import_module("real-yolo-smoke").manifest_source
    path,_=locate(SimpleNamespace(event_root=v.Path(event_root),part_id=part))
    assert path.stat().st_size==entry["sizeBytes"]
    return path


def review_page(out,batch,parts):
    tracks={part:source(part).resolve().as_uri() for part in {r["part"] for r in batch}}
    clips=[]
    for row in batch:
        part=row["part"]
        tb=Fraction(parts[part])
        clips.append(dict(id=row["reviewId"],kind=row["group"],src=tracks[part],
            start=float(row["window"][0]*tb),end=float(row["window"][1]*tb),anchor=float(row["pts"]*tb),
            points=row.get("points")))
    page="""<!doctype html><meta charset=utf-8><title>74AA 等三场｜视觉精选抽查</title>
<style>body{font:16px system-ui;color:#182820;max-width:900px;margin:24px auto;padding:0 16px}
button,select,textarea{font:inherit;margin:5px;padding:5px}video{width:100%;display:block}
#scene{position:relative}#points{position:absolute;inset:0;pointer-events:none}
#points i{position:absolute;background:#ffd56d;border-radius:100%;padding:2px 6px;transform:translate(-50%,-100%)}</style>
<h1>视觉精选抽查</h1><p>先看原片，再记录判断。遇到无法辨认的情况请选择「无法判断」。</p>
<select id=items></select><button id=replay>从片段开头播放</button><button id=anchor>暂停看触发帧</button>
<div id=scene><video id=video controls></video><div id=points hidden></div></div>
<p id=prompt></p><select id=answer></select><select id=value><option value="">复核价值</option>
<option>值得复核</option><option>无需重点复核</option><option>无法判断</option></select>
<textarea id=note rows=2 placeholder="补充说明（可选）"></textarea>
<button id=save>保存本条</button><button id=next>下一条</button><button id=export>导出 JSON</button><span id=status></span>
<script>
const itemsData=__CLIPS__, byId=id=>document.getElementById(id), list=byId('items'), video=byId('video'),
  answer=byId('answer'), value=byId('value'), note=byId('note'), points=byId('points'), store='framecall-07-review:'+location.href;
const records=JSON.parse(localStorage.getItem(store)||'{}');
let activeMs=Number(localStorage.getItem(store+':time')||0), activeSince=document.hidden?null:performance.now();
function clock(){if(activeSince!==null)activeMs+=performance.now()-activeSince;
  activeSince=document.hidden?null:performance.now();localStorage.setItem(store+':time',String(activeMs));}
document.addEventListener('visibilitychange',clock);window.addEventListener('pagehide',clock);
const options={SELECTED:['明显场边工作人员或替补','无关近景人员','比赛争抢','无法判断'],
  SCALE_LOSS:['近端清晰争抢','远端不可辨识','普通轻微接触','遮挡或证据缺失','无法判断']};
let row, seekTo, showPoints=false;
function seek(t){seekTo=t;if(video.readyState)video.currentTime=t;}
function load(){row=itemsData[list.selectedIndex];video.pause();showPoints=false;points.hidden=true;
  if(video.src!==row.src)video.src=row.src; seek(row.start);
  byId('prompt').textContent=row.kind==='SELECTED'?'判断片段及触发双方的复核价值。':'判断这条初标的画面和争抢价值。';
  answer.replaceChildren(new Option('请选择',''),...options[row.kind].map(x=>new Option(x,x)));
  answer.value=records[row.id]?.label||'';value.value=records[row.id]?.value||'';note.value=records[row.id]?.note||'';
  byId('status').textContent='已保存 '+Object.keys(records).length+' / '+itemsData.length;}
for(const r of itemsData)list.add(new Option(r.id,r.id));
list.onchange=load;video.onloadedmetadata=()=>seek(seekTo);
video.onplay=()=>{showPoints=false;points.hidden=true;};
video.ontimeupdate=()=>{if(!video.paused && video.currentTime>=row.end)video.pause();};
video.onseeked=()=>{points.hidden=!showPoints||!row.points;if(points.hidden)return;
  points.replaceChildren(...row.points.map(([x,y],i)=>{const dot=document.createElement('i');
  dot.style.left=x*100+'%';dot.style.top=y*100+'%';dot.textContent='AB'[i];return dot;}));};
byId('replay').onclick=()=>{seek(row.start);video.play();};
byId('anchor').onclick=()=>{video.pause();showPoints=Boolean(row.points);seek(row.anchor);};
byId('save').onclick=()=>{if(!answer.value||!value.value){byId('status').textContent='请填写画面判断与复核价值';return;}
  records[row.id]={label:answer.value,value:value.value,note:note.value};localStorage.setItem(store,JSON.stringify(records));
  byId('status').textContent='已保存 '+Object.keys(records).length+' / '+itemsData.length;};
byId('next').onclick=()=>{if(list.selectedIndex+1<itemsData.length){list.selectedIndex++;load();}};
byId('export').onclick=()=>{clock();const url=URL.createObjectURL(new Blob([JSON.stringify({schema:'framecall.v34-07-review.v1',activeMs:Math.round(activeMs),records},null,2)],{type:'application/json'}));
  const a=document.createElement('a');a.href=url;a.download='v34-07-review.json';a.click();};
load();</script>"""
    (out/"review.html").write_text(page.replace("__CLIPS__",json.dumps(clips).replace("<","\\u003c")),encoding="utf8")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=v.Path,default=v.OUT)
    p.add_argument("--page-only",action="store_true")
    a=p.parse_args()
    if a.page_only:
        batch=b.read(a.out/"review-manifest.json")
    else:
        cases=reference_cases()
        samples,losses=defaultdict(list),defaultdict(list)
        results={s:read_match(a.out,s,*args,cases,samples,losses) for s,args in v.q.runs.items()}
        batch=choose(samples,losses)
        b.write(a.out/"diagnostics.json",dict(matches=results,cases=cases))
        b.write(a.out/"review-manifest.json",batch)
    parts={x["part"]:x["segment"]["timeBase"] for s in v.q.runs for p in (a.out/s).glob("*-summary.json")
           for x in [b.read(p)]}
    review_page(a.out,batch,parts)


if __name__=="__main__":
    main()
