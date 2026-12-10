"""Prepare one original contest for independent participant pointing, or locate its observed tracks."""
import argparse
import hashlib
import json
from pathlib import Path

import av


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def prepare(args):
    match = next(m for m in read(args.bundle)["matches"] if m["matchId"] == args.match)
    events = [t for t in match["truth"] if t["visibility"] == "VISIBLE_CONTACT"]
    if not 1 <= args.event <= len(events):
        raise ValueError("Choose an existing event number")
    truth = events[args.event - 1]
    start, first, end = (truth[k] for k in ("start", "firstContact", "end"))
    part = start["partId"]
    if any((p["partId"], p["segmentId"]) != (part, start["segmentId"]) for p in (first, end)):
        raise ValueError("This single-part pilot cannot span a physical break")
    source = next(p for p in read(args.sources)["parts"] if p["matchId"] == args.match and p["segment"]["partId"] == part)
    index_path = args.index / (part + ".json")
    if hashlib.sha256(index_path.read_bytes()).hexdigest() != source["indexSha256"]:
        raise ValueError("Frame index differs from verified source")
    index = read(index_path)["frames"]
    pts = index["pts"]
    left, right = pts.index(start["sourcePts"]), pts.index(end["sourcePts"])
    expected = pts[left:right+1]
    anchor = expected.index(first["sourcePts"])
    video = Path(source["source"])
    if video.stat().st_size != source["bytes"] or index["timeBase"] != source["segment"]["timeBase"]:
        raise ValueError("Source manifest mismatch")
    args.out.mkdir(parents=True, exist_ok=True)
    identity = dict(matchId=args.match, truthId=truth["id"], partId=part, segmentId=start["segmentId"],
                    timeBase=index["timeBase"], sourceSha256=source["sourceSha256"])
    previous = args.out / "source.json"
    if previous.exists() and read(previous)["identity"] != identity:
        raise ValueError("Use a separate folder for a different event")
    images = []
    with av.open(str(video)) as container:
        stream = container.streams.video[0]
        if str(stream.time_base) != index["timeBase"]:
            raise ValueError("Unexpected stream time base")
        container.seek(expected[0], stream=stream, backward=True)
        for frame in container.decode(stream):
            if frame.pts < expected[0]:
                continue
            i = len(images)
            if frame.pts != expected[i]:
                raise ValueError("Source PTS mismatch")
            filename = f"frame-{i:04}.jpg"
            frame.to_image().save(args.out / filename, quality=91)
            images.append(dict(pts=frame.pts, file=filename, width=frame.width,height=frame.height))
            if len(images) == len(expected):
                break
    if len(images) != len(expected):
        raise ValueError("Incomplete contest")
    data = dict(identity=identity, number=args.event, frames=images, first=anchor, source=video.resolve().as_uri(),
                origin=source["mediaStartPts"], note=truth.get("note",""))
    write(previous, data)
    template = (Path(__file__).parent / "match-annotation" / "participant-point.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    (args.out / "index.html").write_text(template.replace("__SOURCE_DATA__",payload), encoding="utf-8")
    print(f'{len(images)} original frames, {args.out / "index.html"}')


def focused_page(path, data, review, match, anchor_hints):
    if review["firstStatus"] != "IDENTIFIED" or any(len(keys) != 1 for keys in anchor_hints):
        raise ValueError("Focused review requires two unambiguous point-to-box hints")
    pair = {keys[0] for keys in anchor_hints}
    if len(pair) != 2:
        raise ValueError("Both points lead to the same observed track")
    identity = data["identity"]
    truth = next(t for t in match["truth"] if t["id"] == identity["truthId"])
    all_edges = [e for e in match["evidence"] if e["truthId"] == truth["id"]]
    focus = [e for e in all_edges if e["peak"]["partId"] == identity["partId"] and pair.intersection(e["proof"]["pair"])]
    focus.sort(key=lambda e: (-len(pair.intersection(e["proof"]["pair"])), e["peak"]["sourcePts"]))
    if not focus:
        raise ValueError("No candidate shares either indicated track")
    part = identity["partId"]
    subset = dict(match, truth=[truth], evidence=focus)
    payload = dict(bundle={"methods": sorted({e["method"] for e in focus}), "matches": [subset]},
                   media={part:data["source"]}, total=len(all_edges), count=len(focus),
                   anchorImage=(path.parent / data["frames"][data["first"]]["file"]).resolve().as_uri(),
                   points=[p for p in review["points"] if p["role"]=="FIRST_CONTACT"])
    template = (Path(__file__).parent/"match-annotation"/"contact-review.html").read_text(encoding="utf-8")
    embedded = json.dumps(payload, ensure_ascii=False).replace("<","\\u003c")
    path.write_text(template.replace("<!--POINT_REVIEW_DATA-->",
                                     f'<script id="pointReviewData" type="application/json">{embedded}</script>'),encoding="utf-8")


def locate(args):
    data, review = read(args.out / "source.json"), read(args.review)
    if (review["identity"] != data["identity"] or review["schema"] != "framecall.contest-points.v1"
            or not review["reviewer"].strip() or not review["savedAt"]):
        raise ValueError("Invalid event reference or reviewer")
    ident = data["identity"]
    frames = {f["pts"]: f for f in data["frames"]}
    points = review["points"]
    first_pts = data["frames"][data["first"]]["pts"]
    if review["firstStatus"] not in ("IDENTIFIED", "UNCERTAIN"):
        raise ValueError("Unknown first-contact status")
    first = [p for p in points if p["role"] == "FIRST_CONTACT"]
    if review["firstStatus"] == "IDENTIFIED" and (len(first)!=2 or len({p["person"] for p in first})!=2):
        raise ValueError("First pair incomplete")
    for p in points:
        frame = frames[p["pts"]]
        if (not 0 <= p["x"] < frame["width"] or not 0 <= p["y"] < frame["height"] or
                p["role"] not in ("FIRST_CONTACT","PARTICIPANT") or
                (p["role"] == "FIRST_CONTACT" and p["pts"] != first_pts)):
            raise ValueError("Invalid source point")
    needed = {p["pts"] for p in points}
    observed = {}
    part = ident["partId"]
    with (args.run / part / part / "tracks.jsonl").open(encoding="utf-8") as tracks:
        for line in tracks:
            if len(observed)==len(needed):
                break
            row = json.loads(line)
            pts = row["sourcePts"]
            if pts in needed:
                if (row["partId"]!=part or row["matchId"]!=ident["matchId"] or row["sourceTimeBase"]!=ident["timeBase"] or
                        (row["width"],row["height"])!=(frames[pts]["width"],frames[pts]["height"])):
                    raise ValueError("Track/source mismatch")
                observed[pts]=row["tracks"]
    if observed.keys()!=needed:
        raise ValueError("Missing source frame in track cache")
    hints=[]
    for p in points:
        hits=[t["trackKey"] for t in observed[p["pts"]] if t["x1"]<=p["x"]<=t["x2"] and t["y1"]<=p["y"]<=t["y2"]]
        hints.append(dict(point=p,possibleTrackKeys=hits))
    match=next(m for m in read(args.bundle)["matches"] if m["matchId"]==ident["matchId"])
    edges=[{k:e[k] for k in ("method","predictionId","peak")}|{"trackPair":e["proof"]["pair"]} for e in match["evidence"] if e["truthId"]==ident["truthId"]]
    anchor_hints=[h["possibleTrackKeys"] for h in hints if h["point"]["role"]=="FIRST_CONTACT"]
    groups={}
    for edge in edges:
        pair=tuple(sorted(edge["trackPair"]))
        groups.setdefault(pair,[]).append(edge)
    suggestions=[]
    for pair,members in groups.items():
        relation="NO_CONFIRMED_ASSOCIATION"
        if review["firstStatus"]=="IDENTIFIED":
            a,b=anchor_hints
            if (pair[0] in a and pair[1] in b) or (pair[1] in a and pair[0] in b):
                relation="POSSIBLE_FIRST_PAIR"
        suggestions.append(dict(trackPair=pair,anchorHint=relation,edges=members))
    suggestions.sort(key=lambda g:g["anchorHint"]!="POSSIBLE_FIRST_PAIR")
    write(args.report,dict(identity=ident,reviewSha256=hashlib.sha256(args.review.read_bytes()).hexdigest(),
                           status="SUGGESTIONS_ONLY",pointHints=hints,groups=suggestions))
    if getattr(args,"focus_page",False):
        focused_page(args.out/"focus-review.html", data, review, match, anchor_hints)
    print(f"{len(hints)} observed points, {len(edges)} original candidate references; no formal decisions")


if __name__ == "__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    commands=cli.add_subparsers(dest="action",required=True)
    prep=commands.add_parser("prepare")
    prep.add_argument("--match",required=True)
    prep.add_argument("--event",type=int,required=True)
    prep.add_argument("--sources",type=Path,required=True)
    prep.add_argument("--index",type=Path,default=Path("storage/annotations/full-match/frame-index"))
    align=commands.add_parser("locate")
    align.add_argument("--focus-page", action="store_true", help="Prepare a separate partial review when both clicked tracks are unique.")
    for name in ("review","run","report"):
        align.add_argument("--"+name,type=Path,required=True)
    for cmd in (prep,align):
        cmd.add_argument("--bundle",type=Path,required=True)
        cmd.add_argument("--out",type=Path,required=True)
    args=cli.parse_args()
    (prepare if args.action=="prepare" else locate)(args)
