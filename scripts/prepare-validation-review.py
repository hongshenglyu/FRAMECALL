"""Build one local review page for all visible contests of the frozen validation match."""
import argparse
import json
import runpy
import shutil
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

import av

helpers = runpy.run_path(str(Path(__file__).with_name("contest-review-remainder.py")))
read, digest, marked_candidates = (helpers[name] for name in ("read", "digest", "marked_candidates"))


def prepare(root, verification, out, bundle=None, progress=None):
    bundle = bundle or root/"23A6-contact-review.json"
    receipt_info = read(verification) if verification else {}
    previous = {"rows": [], "reviewer": ""}
    if verification:
        receipt = verification.parent/receipt_info["receipt"]
        if digest(bundle) != receipt_info["fullBundleSha256"] or digest(receipt) != receipt_info["sha256"]:
            raise ValueError("Verified validation inputs differ")
        previous = read(receipt)
    match, = read(bundle)["matches"]
    match_id = match["matchId"]
    key = lambda e: (e["truthId"],e["method"],e["predictionId"])
    receipt_hash = receipt_info.get("sha256","")
    if progress:
        checked = read(progress)
        by_key = {key(row):row for row in checked["rows"]}
        if checked["reviewer"] != previous["reviewer"] or any(
                by_key.get(key(row)) != row for row in previous["rows"]):
            raise ValueError("Previously accepted judgments differ")
        previous, receipt_hash = checked, digest(progress)
    done = {key(row) for row in previous["rows"]}
    assert all(row["matchId"] == match_id for row in previous["rows"])
    assert len(done) == len(previous["rows"])
    edges = match["evidence"]
    assert len({key(e) for e in edges}) == len(edges) and done <= {key(e) for e in edges}
    sources = {p["segment"]["partId"]:p for p in read(root/"source-freeze-verified.json")["parts"]
               if p["matchId"] == match_id and p["split"] == match["split"]}
    truths = [t for t in match["truth"] if t["visibility"] == "VISIBLE_CONTACT"]
    out.mkdir(exist_ok=True, parents=True)
    events = []
    for number, truth in enumerate(truths,1):
        first = truth["firstContact"]
        part, segment = first["partId"], first["segmentId"]
        source = sources[part]
        tb = Fraction(first["timeBase"])
        video = Path(source["source"])
        if video.stat().st_size != source["bytes"] or source["segment"]["segmentId"] != segment:
            raise ValueError("Source differs from frozen manifest")
        groups = defaultdict(dict)
        for e in edges:
            if e["truthId"] != truth["id"] or key(e) in done:
                continue
            for p in [e["peak"],e["window"]["start"],e["window"]["end"],truth["start"],truth["end"]]:
                if (p["partId"],p["segmentId"]) != (part,segment):
                    raise ValueError("Review crosses a physical source boundary")
            proof = e["proof"]
            sig = tuple(sorted(zip(proof["pair"],map(tuple,proof["points"]),strict=True)))
            if len(sig) != 2 or sig[0][0] == sig[1][0]:
                raise ValueError("Incomplete pair")
            groups[e["peak"]["sourcePts"]].setdefault((e["method"] == "V1", sig),[]).append(e)
        folder = out/f"event-{number:03}"
        folder.mkdir(exist_ok=True)
        targets = set(groups) | {first["sourcePts"]}
        frames = []
        with av.open(str(video)) as container:
            stream = container.streams.video[0]
            if stream.time_base != tb:
                raise ValueError("Unexpected source time base")
            container.seek(min(targets),stream=stream)
            for frame in container.decode(stream):
                pts = frame.pts
                if pts > max(targets):
                    break
                if pts not in targets:
                    continue
                if pts == first["sourcePts"]:
                    frame.to_image().save(folder/"anchor.jpg",quality=89)
                if pts in groups:
                    pairs = groups[pts]
                    img = marked_candidates(frame, pairs)
                    filename = f"{pts}.jpg"
                    img.save(folder/filename,quality=89)
                    frames.append(dict(file=f"{folder.name}/{filename}",pts=pts,pairs=list(pairs.values())))
                targets.remove(pts)
                if not targets:
                    break
        if targets:
            raise ValueError(f"Missing review frames in event {number}")
        has_points = truth["id"] == receipt_info.get("truthId")
        if has_points:
            shutil.copyfile(verification.parent/"remainder"/"anchor.jpg",folder/"anchor.jpg")
        events.append(dict(frames=frames,identity=dict(matchId=match_id,truthId=truth["id"]),
                           anchor=first["sourcePts"],anchorFile=f"{folder.name}/anchor.jpg",hasPoints=has_points,
                           contest=[truth[k]["sourcePts"] for k in ("start","end")],scale=float(tb),
                           origin=source["mediaStartPts"],video=video.resolve().as_uri()))
    count = sum(len(p) for d in events for f in d["frames"] for p in f["pairs"])
    if count + len(done) != len(edges):
        raise ValueError("Incomplete coverage of time-eligible comparisons")
    payload = dict(events=events,previous=previous,matchId=match_id,bundleHash=digest(bundle),
                   receiptHash=receipt_hash)
    template = Path(__file__).parent/"match-annotation"/"contest-remainder.html"
    (out/"index.html").write_text(template.read_text(encoding="utf8").replace("__DATA__",json.dumps(payload).replace("<","\\u003c")),encoding="utf8")
    print(len(events),"contests,",count,"pending,",sum(len(d["frames"]) for d in events),"peak frames")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("verification", type=Path, nargs="?")
    cli.add_argument("out", type=Path)
    cli.add_argument("--bundle", type=Path)
    cli.add_argument("--progress", type=Path)
    prepare(**vars(cli.parse_args()))
